"""Deterministic conversion: normalized workbook + profile → KC Works records."""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field

from bepress_importer import conversion_log
from bepress_importer.builders import (
    build_contributors,
    build_creators,
    build_imprint,
    build_journal,
    creator_positions,
    implausible_journal_values,
)
from bepress_importer.doi import is_resolver_address
from bepress_importer.media import (
    ALREADY_HELD,
    FILE,
    GONE,
    INVALID,
    PAGE,
    UNFETCHED,
    MediaOutcome,
    is_link,
)
from bepress_importer.pids import doi_claim, keep_doi_as_link, promote_doi_pid
from bepress_importer.profiles import (
    NOTES,
    Defaults,
    DoiPid,
    FileSettings,
    MediaSettings,
    Profile,
    RowSelect,
    SheetProfile,
)
from bepress_importer.readers import Table, Workbook
from bepress_importer.record_files import (
    FileOptions,
    FileRef,
    RecordFiles,
    add_media,
    files_block,
    make_keys_unique,
    plan_record_files,
    record_folder,
)
from bepress_importer.ror import RorResolver
from bepress_importer.transforms import (
    apply_transform,
    derives_value,
    embargo_outcome,
    held_back,
    is_opportunistic,
    names_a_series,
    names_an_asin,
    publisher_evidence,
    reads_as_venue,
)


@dataclass(frozen=True)
class Issue:
    """A conversion problem worth reporting; the record is still emitted."""

    sheet: str
    record_id: str
    message: str


@dataclass(frozen=True)
class ValueChange:
    """One value that left the spreadsheet altered (or omitted), and why."""

    collection: str
    record_id: str
    source: str
    target: str
    raw: str
    result: object
    action: str  # "transformed" | "dropped"
    reason: str


@dataclass(frozen=True)
class SkippedFile:
    """A file left out of the import for its size, and the record it belongs to."""

    collection: str
    record_id: str
    title: str
    key: str
    size: int
    source: str
    reason: str


@dataclass
class ConversionResult:
    collections: dict[str, list[dict]] = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)
    unmatched_sheets: list[str] = field(default_factory=list)
    value_changes: list[ValueChange] = field(default_factory=list)
    sheet_docs: list[dict] = field(default_factory=list)
    skipped_files: list[SkippedFile] = field(default_factory=list)
    # Rows no section of the profile takes: they are in no collection. Each
    # is also among `issues`.
    dropped_rows: list[Issue] = field(default_factory=list)
    # What became of the media links: kind of outcome -> number of cells.
    media: dict[str, int] = field(default_factory=dict)


def set_pointer(obj: dict, pointer: str, value: object) -> None:
    """Set value at a JSON pointer, creating intermediate dicts.

    Lists at the target are extended/appended; dicts are shallow-merged.
    """
    parts = pointer.lstrip("/").split("/")
    node = obj
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    last = parts[-1]
    existing = node.get(last)
    if isinstance(existing, list):
        if isinstance(value, list):
            existing.extend(value)
        else:
            existing.append(value)
    elif isinstance(existing, dict) and isinstance(value, dict):
        existing.update(value)
    else:
        node[last] = value


def add_note(record: dict, key: str, value: object) -> None:
    """Keep `value` in the record's notes under `key`.

    The notes field holds text, and that text is a JSON object: the first
    note makes the object, each later one adds its key to it (or replaces
    the value of a key already there).
    """
    held = get_pointer(record, NOTES)
    try:
        notes = json.loads(held) if isinstance(held, str) else None
    except ValueError:
        notes = None
    if not isinstance(notes, dict):
        notes = {}
    notes[key] = value
    record.setdefault("custom_fields", {})["kcr:notes"] = json.dumps(notes, ensure_ascii=False)


def get_pointer(obj: dict, pointer: str) -> object | None:
    node: object = obj
    for part in pointer.lstrip("/").split("/"):
        if isinstance(node, list):
            try:
                node = node[int(part)]
            except (ValueError, IndexError):
                return None
        elif isinstance(node, dict):
            if part not in node:
                return None
            node = node[part]
        else:
            return None
    return node


def _slugify(name: str) -> str:
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9]", "_", name.lower())).strip("_")


def _sort_key(record_id: str) -> tuple:
    """Ids in the order of their numbers (9 before 10), whatever prefix they
    carry; an id that is not a number comes after those that are."""
    prefix, _, number = record_id.rpartition(":")
    return (0, prefix, int(number), "") if number.isdigit() else (1, "", 0, record_id)


def convert_workbook(
    workbook: Workbook, profile: Profile, as_of: str, ror: RorResolver | None = None,
    files: FileOptions | None = None, media=None,
) -> ConversionResult:
    """Convert every profile-matched sheet to a per-collection list of KC Works records.

    as_of: ISO date used for embargo-activity decisions; an explicit input so
    output is reproducible.
    ror: resolves affiliation text to ROR ids when the profile asks for them;
    left out, only the ids the profile itself fixes are used (no lookups).
    media: says what each media link is (a MediaResolver) when the profile
    names a media column; left out, every link is kept as a link.
    """
    result = ConversionResult()
    origin: dict[int, str] = {}  # record → the sheet it came from, for late issues
    rows_of: dict[int, dict[str, str]] = {}  # record → its row, for locating files
    # record → the embargo left out of it because its row is flagged as having
    # no full text: (column, cell). It is put back if the record gets a file.
    unheld: dict[int, tuple[str, str]] = {}
    if profile.defaults.affiliations is None:
        ror = None
    elif ror is None:
        ror = offline_ror_resolver(profile.defaults)
    for table in workbook.tables:
        blocks = profile.match_sheets(table.name, columns=table.columns)
        if not blocks:
            result.unmatched_sheets.append(table.name)
            continue
        routed = _route_rows(
            table, blocks, profile.defaults, result.issues, result.dropped_rows
        )
        for block, block_table in _by_collection(routed):
            slug = _collection_slug(block_table, block)
            block_table, filter_doc = _apply_row_filter(block_table, block, profile.defaults)
            records = _convert_sheet(
                block_table, block, profile.defaults, as_of, result.issues,
                slug, result.value_changes, ror=ror, unheld=unheld,
            )
            origin.update((id(record), table.name) for record in records)
            rows_of.update(
                (id(record), source_row)
                for record, source_row in zip(records, block_table.rows, strict=True)
            )
            if records or block.collection_column is None:
                # A column-named collection with nothing left after the row
                # filter is not written: there is no such collection to import.
                result.collections.setdefault(slug, []).extend(records)
                result.collections[slug].sort(key=lambda r: _sort_key(_record_id(r)))
            doc = conversion_log.describe_sheet(
                block_table, block, profile.defaults, slug,
                files=profile.files if files is not None else None,
                media=profile.media,
            )
            if filter_doc:
                doc["row_filter"] = filter_doc
            result.sheet_docs.append(doc)
    if profile.defaults.doi_pid is not None:
        _register_doi_pids(result, profile.defaults.doi_pid, origin)
    media_files: dict[int, list[FileRef]] = {}
    if profile.media is not None:
        media_files = _apply_media(result, rows_of, origin, profile.media, media)
    archive = profile.files if files is not None else None
    if archive is not None or media_files:
        _attach_files(result, rows_of, origin, archive, files, profile.media, media_files,
                      profile.defaults, unheld)
    return result


_MEDIA_REASONS = {
    PAGE: "a web page, not a file that can be downloaded — kept as a link to the work",
    UNFETCHED: "the media could not be fetched ({detail}) — kept as a link to the work",
    GONE: "the link is dead ({detail}) — kept as a link to where the work was",
    INVALID: "the cell does not hold a link — left out",
}


def _apply_media(
    result: ConversionResult, rows_of: dict[int, dict[str, str]], origin: dict[int, str],
    settings: MediaSettings, resolver,
) -> dict[int, list[FileRef]]:
    """Put each record's media link where it belongs, and return the files
    downloaded for it (record → files), which join the record's other files.

    A link is recorded as a link to the work whether or not its media was
    downloaded, and whether or not it still answers: a dead link is the only
    trace left of where the work was. A cell that holds no link is left out.
    """
    downloaded: dict[int, list[FileRef]] = {}
    for collection, records in result.collections.items():
        for record in records:
            cell = rows_of[id(record)].get(settings.column, "").strip()
            if not cell:
                continue
            record_id = _record_id(record)
            if resolver is not None:
                outcome = resolver.resolve(cell)
            elif is_link(cell):
                outcome = None  # nobody to ask: the link is kept as it is
            else:
                outcome = MediaOutcome(INVALID)
            if outcome is not None:
                result.media[outcome.kind] = result.media.get(outcome.kind, 0) + 1
            if outcome is None or outcome.kind in (FILE, PAGE, UNFETCHED, GONE):
                link = {"identifier": cell, "scheme": "url"}
                if link not in record["metadata"]["identifiers"]:
                    record["metadata"]["identifiers"].append(link)
            if outcome is None:
                continue
            if outcome.kind == FILE:
                downloaded.setdefault(id(record), []).append(
                    FileRef(outcome.name, outcome.size, cell, "media")
                )
                continue
            reason = _MEDIA_REASONS[outcome.kind].format(detail=outcome.detail or "no reason given")
            kept = outcome.kind in (PAGE, UNFETCHED, GONE)
            result.value_changes.append(
                ValueChange(
                    collection=collection,
                    record_id=record_id,
                    source=settings.column,
                    target="/metadata/identifiers",
                    raw=cell,
                    result={"identifier": cell, "scheme": "url"} if kept else None,
                    action="transformed" if kept else "dropped",
                    reason=reason,
                )
            )
            if outcome.kind == UNFETCHED:
                result.issues.append(
                    Issue(
                        origin[id(record)], record_id,
                        f"the media at {cell} could not be fetched "
                        f"({outcome.detail or 'no reason given'}); kept as a link",
                    )
                )
            if outcome.kind == GONE:
                result.issues.append(
                    Issue(
                        origin[id(record)], record_id,
                        f"the media link {cell} is dead "
                        f"({outcome.detail or 'no reason given'}); kept as a link",
                    )
                )
    return downloaded


def _attach_files(
    result: ConversionResult, rows_of: dict[int, dict[str, str]], origin: dict[int, str],
    settings: FileSettings | None, options: FileOptions | None,
    media: MediaSettings | None = None,
    media_files: dict[int, list[FileRef]] | None = None,
    defaults: Defaults | None = None,
    unheld: dict[int, tuple[str, str]] | None = None,
) -> None:
    """Write each record's files into its `files` field: those the archive
    holds for it (when `settings` names an archive) and the media downloaded
    for it.

    A record in `unheld` had a running embargo left out because its row is
    flagged as having no full text. If it is given a file all the same, the
    embargo is put back and holds the file back.

    Runs once every collection is complete: a file name is told apart from
    the others of its collection, and a folder two rows share is divided
    between them by the file each names.
    """
    media_files = media_files or {}
    folders = Counter(
        folder for row in rows_of.values()
        if settings is not None and (folder := record_folder(row, settings))
    )
    limit = options.size_limit if options is not None else None
    for collection, records in result.collections.items():
        plans = [
            plan_record_files(
                rows_of[id(record)], settings, options,
                shared_folder=folders[record_folder(rows_of[id(record)], settings)] > 1,
            )
            if settings is not None and options is not None
            else RecordFiles()
            for record in records
        ]
        for record, plan in zip(records, plans, strict=True):
            # a file's name is told apart by the row's own id: the profile's
            # prefix, and its colon, stay out of the names of files
            plan.record_id = (defaults or Defaults()).source_id(_record_id(record))
            for ref in media_files.get(id(record), []):
                if add_media(plan, ref, limit):
                    continue
                for kind, change in ((FILE, -1), (ALREADY_HELD, 1)):
                    result.media[kind] = result.media.get(kind, 0) + change
                    if not result.media[kind]:
                        del result.media[kind]
                result.value_changes.append(
                    ValueChange(
                        collection=collection,
                        record_id=_record_id(record),
                        source=media.column if media is not None else "",
                        target="/files/entries",
                        raw=ref.source,
                        result=None,
                        action="dropped",
                        reason=_ALREADY_HELD,
                    )
                )
        make_keys_unique(plans)
        for record, plan in zip(records, plans, strict=True):
            if settings is None and id(record) not in media_files:
                continue  # no archive, no media: the record's files are as they were
            record_id = _record_id(record)
            record["files"] = files_block(plan)
            result.issues.extend(
                Issue(origin[id(record)], record_id, message) for message in plan.issues
            )
            if plan.entries and id(record) in (unheld or {}):
                column, cell = unheld[id(record)]
                record["access"] = held_back(cell)
                result.value_changes.append(
                    ValueChange(
                        collection=collection,
                        record_id=record_id,
                        source=column,
                        target="/access",
                        raw=cell,
                        result=record["access"],
                        action="transformed",
                        reason=_HELD_AFTER_ALL,
                    )
                )
            if plan.restricted:
                access = record.get("access") or {}
                record["access"] = {
                    "record": access.get("record", "public"), "files": "restricted",
                    **{name: value for name, value in access.items()
                       if name not in ("record", "files")},
                }
                result.value_changes.append(
                    ValueChange(
                        collection=collection,
                        record_id=record_id,
                        source=settings.download_column if settings else "",
                        target="/access/files",
                        raw="",
                        result="restricted",
                        action="transformed",
                        reason=_RESTRICTED,
                    )
                )
            placed = [("entries", ref) for ref in plan.entries]
            placed += [("held_back", ref) for ref in plan.held_back]
            result.value_changes.extend(
                ValueChange(
                    collection=collection,
                    record_id=record_id,
                    source=(
                        media.column if ref.kind == "media" and media is not None
                        else settings.url_column if settings is not None else ""
                    ),
                    target=f"/files/{where}/{ref.key}",
                    raw=ref.source,
                    result={"key": ref.key, "size": ref.size},
                    action="transformed",
                    reason=_FILE_REASONS[where, ref.kind],
                )
                for where, ref in placed
            )
            result.skipped_files.extend(
                SkippedFile(
                    collection=collection,
                    record_id=record_id,
                    title=str(record["metadata"].get("title", "")),
                    key=ref.key,
                    size=ref.size,
                    source=ref.source,
                    reason=reason,
                )
                for ref, reason in plan.skipped
            )
    result.skipped_files.sort(
        key=lambda item: (-item.size, item.collection, _sort_key(item.record_id), item.key)
    )


_HELD_BACK = "kept back from KC Works and saved on disk at upload"
_ALREADY_HELD = (
    "the media the record links to was downloaded, and the record already has that "
    "file from the archive (as many bytes, the same kind of file) — not attached a "
    "second time; the link is kept"
)
_HELD_AFTER_ALL = (
    "the row is flagged as having no full text, but the record has a file — the "
    "running embargo is carried over and the record's files are restricted"
)
_RESTRICTED = (
    "the record has a file but no download link on the source site, which does not "
    "offer it to the public — the file is attached and the record's files are restricted"
)
_FILE_REASONS = {
    ("entries", "original"): "the file the depositor uploaded, from the record's archive folder",
    ("entries", "cover page"): (
        "the archive's cover-page PDF (stamped.pdf), in place of the original file"
    ),
    ("entries", "supplemental"): "a supplemental file the inventory lists as public",
    ("entries", "media"): "the media the record links to, downloaded and attached",
    ("held_back", "hidden supplemental"): (
        f"a supplemental file the inventory marks as hidden — {_HELD_BACK}"
    ),
    ("held_back", "unnamed supplemental"): (
        f"a supplemental file the inventory does not name — {_HELD_BACK}"
    ),
    ("held_back", "ambiguous supplemental"): (
        f"a supplemental file that fits a hidden and a public name alike — {_HELD_BACK}"
    ),
}


def offline_ror_resolver(defaults: Defaults) -> RorResolver | None:
    """A resolver for the ROR ids the profile itself fixes: no cache, no lookups."""
    if defaults.affiliations is None:
        return None
    return RorResolver(known=defaults.affiliations.ror_ids)


def _use_ror_ids(
    creators: list[dict], positions: list[int], prefix: str, ror: RorResolver,
    collection: str, record_id: str,
) -> list[ValueChange]:
    """Replace each affiliation the resolver is sure of by its ROR id, in
    place, and return one logged change per replacement."""
    changes = []
    for index, (creator, n) in enumerate(zip(creators, positions, strict=True)):
        for slot, affiliation in enumerate(creator.get("affiliations", [])):
            text = affiliation.get("name", "")
            match = ror.resolve(text)
            if match is None:
                continue
            creator["affiliations"][slot] = {"id": match.ror_id}
            if match.evidence == "profile":
                reason = (
                    f"affiliation replaced by its ROR id — {match.name or text} is fixed "
                    f"as {match.ror_id} in the profile"
                )
            else:
                found_in = (
                    "its name and its place together"
                    if match.detail == "name and place"
                    else "its name"
                )
                reason = (
                    f"affiliation replaced by its ROR id — matched to "
                    f"{match.name or match.ror_id}, a ROR API result with every word "
                    f"of the text in {found_in}"
                )
            changes.append(
                ValueChange(
                    collection=collection,
                    record_id=record_id,
                    source=f"{prefix}{n}_institution",
                    target=f"/metadata/creators/{index}/affiliations/{slot}",
                    raw=text,
                    result={"id": match.ror_id},
                    action="transformed",
                    reason=reason,
                )
            )
    return changes


def _register_doi_pids(
    result: ConversionResult, settings: DoiPid, origin: dict[int, str]
) -> None:
    """Move each record's existing DOI into its `pids` block.

    A DOI identifies one work, and KC Works matches incoming records on it —
    so a DOI that several records in this conversion claim is registered for
    none of them (it stays as a link on each) and every claimant is reported.
    """
    claimants: dict[str, list[str]] = {}
    for records in result.collections.values():
        for record in records:
            claim = doi_claim(record)
            if claim:
                claimants.setdefault(claim.lower(), []).append(_record_id(record))

    for collection, records in result.collections.items():
        for record in records:
            claim = doi_claim(record)
            if claim is None:
                continue
            record_id = _record_id(record)
            sheet = origin.get(id(record), collection)
            others = [other for other in claimants[claim.lower()] if other != record_id]
            if others:
                outcome = keep_doi_as_link(record)
                target = "/metadata/identifiers"
                value: object = {"identifier": f"https://doi.org/{claim}", "scheme": "url"}
                reason = (
                    f"DOI also given for record(s) {', '.join(others)} — one DOI cannot "
                    "identify several records, so it is kept as a link and not registered"
                )
                result.issues.append(
                    Issue(
                        sheet,
                        record_id,
                        f"DOI {claim} is also given for record(s) {', '.join(others)} — "
                        "not registered as this record's DOI (kept as a link); "
                        "check which record it belongs to",
                    )
                )
            else:
                outcome = promote_doi_pid(
                    record,
                    provider=settings.provider,
                    keep_identifiers=settings.keep_identifiers,
                )
                target = "/pids/doi"
                value = dict(record["pids"]["doi"])
                reason = (
                    "existing DOI registered as the record's own "
                    f"({settings.provider}) DOI, in bare form"
                )
                for other_doi in outcome.conflicting:
                    result.issues.append(
                        Issue(
                            sheet,
                            record_id,
                            f"two different DOIs given: {claim} is registered as the "
                            f"record's DOI, {other_doi} is kept as a link",
                        )
                    )
            result.value_changes.append(
                ValueChange(
                    collection=collection,
                    record_id=record_id,
                    source="DOI",
                    target=target,
                    raw="; ".join(
                        f"{entry.get('scheme')}: {entry.get('identifier')}"
                        for entry in outcome.consumed
                    ),
                    result=value,
                    action="transformed",
                    reason=reason,
                )
            )


def _route_rows(
    table: Table, blocks: tuple[SheetProfile, ...], defaults: Defaults, issues: list[Issue],
    dropped: list[Issue] | None = None,
) -> list[tuple[SheetProfile, Table]]:
    """Send each row to the first block whose `select` matches it.

    A block without a select is the catch-all. Blocks that receive no rows are
    skipped; rows no block selects are reported as issues (they would
    otherwise vanish silently).
    """
    if len(blocks) == 1 and blocks[0].select is None:
        return [(blocks[0], table)]
    routed: dict[int, list[dict]] = {i: [] for i in range(len(blocks))}
    for row in table.rows:
        for i, block in enumerate(blocks):
            select = block.select
            if select is None or row.get(select.column, "").strip() in select.values:
                routed[i].append(row)
                break
        else:
            record_id = defaults.import_id(row.get(defaults.record_id_column, "").strip()) or "?"
            selectors = ", ".join(
                sorted({b.select.column for b in blocks if b.select})
            )
            issue = Issue(
                table.name,
                record_id,
                f"row not covered by any profile section (no select on "
                f"{selectors} matches it)",
            )
            issues.append(issue)
            if dropped is not None:
                dropped.append(issue)
    return [
        (blocks[i], Table(name=table.name, columns=table.columns, rows=tuple(rows)))
        for i, rows in routed.items()
        if rows
    ]


def _apply_row_filter(
    table: Table, sheet: SheetProfile, defaults: Defaults
) -> tuple[Table, dict | None]:
    """Drop rows excluded by the sheet's filter, documenting who was excluded."""
    if sheet.filter is None:
        return table, None
    kept, excluded_ids = [], []
    for row in table.rows:
        if row.get(sheet.filter.column, "") in sheet.filter.keep:
            kept.append(row)
        else:
            excluded_ids.append(
                defaults.import_id(row.get(defaults.record_id_column, "").strip()) or "?"
            )
    filter_doc = {
        "column": sheet.filter.column,
        "keep": list(sheet.filter.keep),
        "excluded": len(excluded_ids),
        "excluded_ids": excluded_ids,
    }
    return Table(name=table.name, columns=table.columns, rows=tuple(kept)), filter_doc


def _record_id(record: dict) -> str:
    for ident in record.get("metadata", {}).get("identifiers", []):
        if ident.get("scheme") == "import-recid":
            return ident["identifier"]
    return ""


def _named_collection(row: dict[str, str], sheet_profile: SheetProfile) -> str:
    """The collection a row's own column names, as a safe file name ("" if none)."""
    value = row.get(sheet_profile.collection_column or "", "")
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip()).strip("._")


def _by_collection(
    routed: list[tuple[SheetProfile, Table]],
) -> list[tuple[SheetProfile, Table]]:
    """Divide the rows of a block that names collections from a column, one
    table per collection, in name order. Other blocks pass through whole."""
    divided = []
    for block, table in routed:
        if block.collection_column is None:
            divided.append((block, table))
            continue
        groups: dict[str, list[dict]] = {}
        for row in table.rows:
            groups.setdefault(_named_collection(row, block), []).append(row)
        divided += [
            (block, Table(name=table.name, columns=table.columns, rows=tuple(groups[name])))
            for name in sorted(groups)
        ]
    return divided


def _collection_slug(table: Table, sheet_profile: SheetProfile) -> str:
    if sheet_profile.collection_column:
        for row in table.rows:
            if named := _named_collection(row, sheet_profile):
                return named
    if sheet_profile.collection:
        return sheet_profile.collection
    if "issue" in table.columns:
        for row in table.rows:
            if row.get("issue"):
                return row["issue"]
    return _slugify(table.name)


def _no_isbn(raw: str) -> str:
    """Why a cell meant to hold an ISBN was left out."""
    if names_an_asin(raw):
        return "an ASIN, not an ISBN — value omitted"
    return "no valid ISBN in this cell — value omitted"


def _needs_review(
    source: str, transform: str, args: dict, raw: str, value: object, row: dict[str, str]
) -> str | None:
    """A message for the issue list when a value was left out for a reason a
    person should look at (as opposed to routine normalization)."""
    if not raw or value is not None:
        return None
    if transform == "isbn" or (transform == "identifier" and args.get("scheme") == "isbn"):
        if names_an_asin(raw):
            return f"{source} value {raw!r} is an ASIN, not an ISBN — omitted"
        return f"{source} value {raw!r} holds no valid ISBN — omitted"
    if transform == "book_series":
        return f"{source} value {raw!r} is a number, not the title of a series — omitted"
    if transform == "work_volume" and not names_a_series(
        row.get(args.get("series_column", ""), "")
    ):
        excerpt = raw if len(raw) <= 60 else raw[:60] + "…"
        return f"{source} value {excerpt!r} is not a volume number — omitted"
    if transform == "identifier" and args.get("normalize") == "doi":
        return f"{source} value {raw!r} is not a readable DOI — omitted"
    if transform == "rights_statement":
        excerpt = raw if len(raw) <= 60 else raw[:60] + "…"
        return (
            f"{source} text does not read as a copyright or rights statement — "
            f"not imported as copyright: {excerpt!r}"
        )
    return None


def _describe_change(
    transform: str, args: dict, raw: str, value: object, row: dict[str, str], as_of: str
) -> str:
    """Human explanation for why a transformed value differs from its source."""
    if transform == "edtf_date":
        if not raw:
            used = next(
                (c for c in args.get("fallback_columns", []) if row.get(c, "").strip()), "?"
            )
            return f"no date in this column — taken from {used} instead"
        season = row.get(args.get("season_column", ""), "").strip()
        if isinstance(value, str) and season and "-2" in value[4:]:
            return f"Bepress year-placeholder date refined to EDTF season using {season!r}"
        if isinstance(value, str) and len(value) == 4:
            return "Bepress placeholder date (1 January) reduced to the year alone"
        return "date normalized to EDTF"
    if transform == "identifier":
        scheme = args.get("scheme", "identifier")
        result_scheme = value.get("scheme") if isinstance(value, dict) else None
        if args.get("normalize") == "doi":
            if value is None:
                return "no readable DOI in this cell — value omitted"
            if result_scheme == "url":
                if value.get("identifier") != raw:
                    return "a PubMed id, not a DOI — linked as a PubMed URL"
                return "a link, not a DOI — kept as a url identifier"
            if value.get("identifier") != raw:
                return f"DOI normalized to bare form and recorded as a {scheme} identifier"
        if scheme == "isbn":
            if value is None:
                return _no_isbn(raw)
            if isinstance(value, list):
                return (
                    f"{len(value)} ISBNs read out of the cell, each recorded as an "
                    "isbn identifier"
                )
            if value.get("identifier") != raw:
                return "the ISBN read out of the cell and recorded as an isbn identifier"
        if scheme == "url":
            if value is None:
                if args.get("doi_references") and is_resolver_address(raw):
                    return "DOI link whose DOI cannot be read — value omitted"
                return "not a valid http(s) URL — value omitted"
            if result_scheme == "doi":
                return "link to a DOI — recorded as the bare DOI"
            if value.get("identifier") != raw:
                return "first web link recovered from the cell and recorded as a url identifier"
        return f"recorded as a {scheme} identifier"
    if transform == "split":
        if "join" in args:
            return f"list separated by {args.get('sep', ',')!r} rejoined with {args['join']!r}"
        reason = f"split into separate items on {args.get('sep', ',')!r}"
        kept = {str(item).casefold() for item in value} if isinstance(value, list) else set()
        left_out = [
            item for item in args.get("drop", [])
            if item.casefold() in raw.casefold() and item.casefold() not in kept
        ]
        if left_out:
            listed = ", ".join(f'"{item}"' for item in left_out)
            reason += f"; {listed} left out, as the profile says"
        return reason
    if transform == "strip_html":
        return "HTML markup removed"
    if transform == "rights_statement":
        if value is None:
            return (
                "does not read as a copyright or rights statement — kept out of the "
                "copyright field"
            )
        return "HTML markup removed"
    if transform == "misplaced_description":
        return (
            "descriptive text found in a rights column, and the record has no abstract "
            "of its own — used as the description"
        )
    if transform == "fallback_description":
        return (
            "a note that describes the work, and the record has no abstract of its "
            "own — used as the description"
        )
    if transform == "additional_description":
        if value is None:
            ignored = ", ".join(f'"{flag}"' for flag in args.get("ignore", []))
            return (
                f"the cell holds only a word the profile says is a flag, not a note "
                f"({ignored}) — left out"
            )
        return "HTML removed; stored as an additional description"
    if transform == "url":
        return f"not a valid http(s) URL — value omitted (as of {as_of})" \
            if value is None else "URL kept"
    if transform == "embargo":
        outcome = embargo_outcome(raw, row, {**args, "as_of": as_of})
        if outcome == "never":
            return (
                "the date is on or before the day the work was deposited — never an "
                "embargo, none carried over"
            )
        if outcome == "nothing-to-hold":
            return (
                "embargo still running, but the record has no full text for it to hold "
                "back — no embargo carried over"
            )
        if outcome == "ended" and value is not None:
            return f"embargo had run out as of {as_of} — carried over as lifted"
        if value is None:
            return f"embargo date has already passed as of {as_of} — no embargo carried over"
        return "future embargo converted to a KC Works access embargo"
    if transform == "language_list":
        return "parsed into standard language-code entries"
    if transform == "constant_if_present":
        return "presence of source text mapped to a fixed entry (see profile)"
    if transform == "related_identifier":
        if value is None:
            return "not a valid http(s) URL — value omitted"
        linked = f"linked as a related identifier ({args.get('relation', 'related')})"
        if args.get("drop_spaced_parts") and value[0]["identifier"] != raw:
            return f"a part of the address that held spaces left out — {linked}"
        return linked
    if transform == "prefixed_tag":
        return f"imported as a namespaced tag ({args.get('prefix', '')})"
    if transform == "author_institution":
        return "taken from the first non-empty author institution column"
    if transform == "doi_mention":
        return "a DOI was written into this cell — recorded as the work's DOI"
    if transform == "publisher":
        match = publisher_evidence(row, args)
        if match is None and not raw:
            return (
                "no publisher given in the export and nothing in the row identifies "
                "one — the profile's fallback publisher is used"
            )
        if match is None:
            return "publisher as given in the export"
        clue = {
            "statement": f"the copyright statement names {match.detail!r}",
            "doi": f"the DOI prefix {match.detail} belongs to this publisher",
            "link": f"the link points at this publisher's site ({match.detail})",
        }[match.evidence]
        return f"no publisher given in the export — inferred: {clue}"
    if transform == "license_url":
        if value is None:
            return "license URL not recognized — value omitted"
        return "Creative Commons URL mapped to the matching KC Works rights id"
    if transform == "plain_text" and value is None:
        return "a link, not a title — left to the mapping that records links"
    if transform == "bare_link":
        return "the cell holds a link and nothing else — recorded as a link"
    if transform == "name_list":
        return f"names read out of the cell and recorded with the role {args.get('role')!r}"
    if transform == "isbn":
        if value is None:
            return _no_isbn(raw)
        return "the ISBN read out of the cell"
    if transform == "page_range":
        last = args.get("last_column", "")
        if not raw:
            return f"no first page — the page given in {last} used alone"
        return f"joined with the last page in {last}"
    if transform == "book_series":
        if value is None:
            return "a number, not the title of a series — value omitted"
        return "recorded as the series the book belongs to, with its number in the series"
    if transform == "work_volume":
        return "recorded as the volume of a work in several volumes"
    if transform == "path_number":
        return (
            f"the number after {args.get('after')!r} in the address of the item — "
            "no column of the export holds it"
        )
    if transform == "page_count":
        if value is None:
            return "no page count in this cell — value omitted"
        return "the number of pages read out of the cell"
    if transform == "event_venue":
        if args.get("part") == "curators":
            return (
                "the people the cell says curated the event — recorded with the role "
                f"{args.get('role')!r}"
            )
        if not reads_as_venue(raw):
            return (
                "the cell does not read as dates, a venue and its place — kept whole "
                "as the event's place"
            )
        return {
            "dates": "the dates of the event read out of the cell",
            "title": "the name of the venue read out of the cell — recorded as the event's title",
            "place": "the place of the event read out of the cell",
        }[args["part"]]
    return f"transform {transform!r} applied"


def _convert_sheet(
    table: Table,
    sheet: SheetProfile,
    defaults: Defaults,
    as_of: str,
    issues: list[Issue],
    collection: str,
    value_changes: list[ValueChange],
    ror: RorResolver | None = None,
    unheld: dict[int, tuple[str, str]] | None = None,
) -> list[dict]:
    records = []
    for row in table.rows:
        # the id the record carries: the row's own, behind the profile's prefix
        record_id = defaults.import_id(row.get(defaults.record_id_column, "").strip())
        record: dict = {"metadata": {"identifiers": []}, "files": {"enabled": defaults.files_enabled}}

        if record_id:
            record["metadata"]["identifiers"].append(
                {"identifier": record_id, "scheme": "import-recid"}
            )
        else:
            issues.append(Issue(table.name, "", f"missing record id ({defaults.record_id_column})"))
        url_value = row.get(defaults.url_column, "").strip() if defaults.url_column else ""
        if url_value:
            record["metadata"]["identifiers"].append({"identifier": url_value, "scheme": "url"})

        _apply_resource_type(record, row, sheet, table.name, record_id, issues)

        taken: set[str] = set()  # source columns a mapping has taken a value from
        for mapping in sheet.fields:
            if mapping.when is not None and (
                row.get(mapping.when.column, "").strip() not in mapping.when.values
            ):
                continue
            if mapping.otherwise and mapping.source in taken:
                continue
            raw = row.get(mapping.source, "").strip()
            args = dict(mapping.args)
            if mapping.transform == "embargo":
                args.setdefault("as_of", as_of)
            if mapping.transform:
                value = apply_transform(mapping.transform, raw, row, args)
                if (
                    mapping.transform == "embargo" and raw and unheld is not None
                    and embargo_outcome(raw, row, args) == "nothing-to-hold"
                ):
                    unheld[id(record)] = (mapping.source, raw)
                derived = not raw and value is not None and derives_value(mapping.transform)
                opportunistic = is_opportunistic(mapping.transform)
                passed_over = value is None and opportunistic
                # a value an opportunistic transform does pick up has been
                # re-routed, which is worth recording even if unaltered
                changed = value != raw or (opportunistic and value is not None)
                if (raw or derived) and changed and not passed_over:
                    value_changes.append(
                        ValueChange(
                            collection=collection,
                            record_id=record_id,
                            source=mapping.source,
                            target=mapping.target,
                            raw=raw,
                            result=value,
                            action="dropped" if value is None else "transformed",
                            reason=_describe_change(
                                mapping.transform, args, raw, value, row, as_of
                            ),
                        )
                    )
                concern = _needs_review(
                    mapping.source, mapping.transform, args, raw, value, row
                )
                if concern:
                    issues.append(Issue(table.name, record_id, concern))
            else:
                value = raw or None
            if value is not None:
                if mapping.target == NOTES:
                    add_note(record, mapping.source, value)
                else:
                    set_pointer(record, mapping.target, value)
                taken.add(mapping.source)
            if mapping.required and not get_pointer(record, mapping.target):
                issues.append(
                    Issue(table.name, record_id, f"required field {mapping.source!r} is missing")
                )

        creators = build_creators(row, defaults.authors)
        if creators:
            record["metadata"]["creators"] = creators
            if ror is not None:
                value_changes.extend(
                    _use_ror_ids(
                        creators, creator_positions(row, defaults.authors),
                        defaults.authors.prefix, ror, collection, record_id,
                    )
                )
        if sheet.contributors:
            contributors = build_contributors(row, sheet.contributors)
            if contributors:
                # after any a field mapping has already named
                set_pointer(record, "/metadata/contributors", contributors)
        if sheet.journal and not _left_alone(row, sheet.journal.unless):
            journal = build_journal(row, sheet.journal)
            if journal:
                set_pointer(record, "/custom_fields/journal:journal", journal)
            for column, cell in implausible_journal_values(row, sheet.journal):
                excerpt = cell if len(cell) <= 60 else cell[:60] + "…"
                issues.append(
                    Issue(
                        table.name,
                        record_id,
                        f"{column} value {excerpt!r} is not a volume, issue or page "
                        "reference — omitted",
                    )
                )
                value_changes.append(
                    ValueChange(
                        collection=collection,
                        record_id=record_id,
                        source=column,
                        target="/custom_fields/journal:journal",
                        raw=cell,
                        result=None,
                        action="dropped",
                        reason="not a volume, issue or page reference — value omitted",
                    )
                )
        if sheet.imprint:
            imprint = build_imprint(row, sheet.imprint)
            if imprint:
                set_pointer(record, "/custom_fields/imprint:imprint", imprint)
        for pointer, constant in sheet.constants.items():
            set_pointer(record, pointer, constant)
        record["metadata"]["identifiers"] = _without_repeats(record["metadata"]["identifiers"])
        tags = get_pointer(record, "/custom_fields/kcr:user_defined_tags")
        if isinstance(tags, list):
            record["custom_fields"]["kcr:user_defined_tags"] = _without_repeated_tags(tags)

        records.append(record)
    return records


def _without_repeats(identifiers: list[dict]) -> list[dict]:
    """The identifier list with exact repeats removed (the same link given in
    two columns is still one identifier)."""
    unique: list[dict] = []
    for entry in identifiers:
        if entry not in unique:
            unique.append(entry)
    return unique


def _without_repeated_tags(tags: list[str]) -> list[str]:
    """The tags without those that repeat an earlier one, case disregarded.

    Keywords and disciplines both become tags and often name the same thing
    ("Public Policy", "Public policy"); the first spelling is the one kept.
    """
    first_spellings: dict[str, str] = {}
    for tag in tags:
        first_spellings.setdefault(tag.casefold(), tag)
    return list(first_spellings.values())


def _left_alone(row: dict[str, str], unless: RowSelect | None) -> bool:
    """Whether a builder is to leave this row alone: its column holds a listed value."""
    return unless is not None and row.get(unless.column, "").strip() in unless.values


def _apply_resource_type(
    record: dict,
    row: dict[str, str],
    sheet: SheetProfile,
    sheet_name: str,
    record_id: str,
    issues: list[Issue],
) -> None:
    rt = sheet.resource_type
    if rt is None:
        return
    if rt.constant:
        record["metadata"]["resource_type"] = {"id": rt.constant}
        return
    raw = row.get(rt.column, "").strip()
    mapped = rt.map.get(raw)
    if mapped:
        record["metadata"]["resource_type"] = {"id": mapped}
    elif not raw and rt.default:
        record["metadata"]["resource_type"] = {"id": rt.default}
    elif raw:
        # keep the raw value visible so the wrangler can propose a vocabulary fix
        record["metadata"]["resource_type"] = {"id": raw}
        issues.append(
            Issue(sheet_name, record_id, f"unmapped {rt.column} value {raw!r} kept verbatim")
        )
    else:
        issues.append(Issue(sheet_name, record_id, f"no {rt.column} value and no default"))
