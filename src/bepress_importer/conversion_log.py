"""Conversion provenance: what was mapped where, why, and what changed.

Produces the client-facing conversion log in two forms: a precise JSON payload
and a human-readable plaintext narrative. Both are deterministic (no
timestamps) so re-running a conversion yields byte-identical logs.
"""

from __future__ import annotations

import json

from bepress_importer.profiles import (
    Defaults,
    FileSettings,
    ImprintMapping,
    JournalMapping,
    MediaSettings,
    SheetProfile,
)
from bepress_importer.readers import Table
from bepress_importer.record_files import format_size

AUTHOR_PARTS = ("fname", "mname", "lname", "suffix", "email", "institution", "is_corporate")


def mapped_columns(
    sheet: SheetProfile, defaults: Defaults, files: FileSettings | None = None,
    media: MediaSettings | None = None,
) -> set[str]:
    """Every source column consumed by a sheet's mapping rules."""
    mapped = {f.source for f in sheet.fields}
    if media is not None:
        mapped.add(media.column)
    if files is not None:
        mapped |= {
            files.url_column, files.fulltext_column, files.original_column,
            files.supplemental_column, files.download_column,
        }
        if files.cover_column is not None:
            mapped.add(files.cover_column)
    for f in sheet.fields:
        if f.when is not None:
            mapped.add(f.when.column)
        for arg, value in f.args.items():
            if arg.endswith("_column") and isinstance(value, str):
                mapped.add(value)
            elif arg.endswith("_columns") and isinstance(value, list):
                mapped.update(value)
    if sheet.resource_type and sheet.resource_type.column:
        mapped.add(sheet.resource_type.column)
    mapped |= {defaults.record_id_column, "issue"}
    if defaults.url_column:
        mapped.add(defaults.url_column)
    for n in range(1, defaults.authors.max + 1):
        for part in AUTHOR_PARTS:
            mapped.add(f"{defaults.authors.prefix}{n}_{part}")
    if defaults.authors.json_column:
        mapped.add(defaults.authors.json_column)
    if sheet.contributors:
        for n in range(1, sheet.contributors.max + 1):
            mapped.add(f"{sheet.contributors.prefix}{n}")
    for composite in (sheet.journal, sheet.imprint):
        if composite:
            mapped.update(_composite_columns(composite).values())
    if sheet.journal and sheet.journal.unless is not None:
        mapped.add(sheet.journal.unless.column)
    return mapped


def _composite_columns(composite: JournalMapping | ImprintMapping) -> dict[str, str]:
    """The source column each part of a journal or imprint is read from.

    A setting of the builder that is not a column (the rows a journal leaves
    alone) is not among them.
    """
    return {
        part: column for part, column in vars(composite).items()
        if column and isinstance(column, str)
    }


def column_is_empty(table: Table, column: str) -> bool:
    return all(not row.get(column, "") for row in table.rows)


_TRANSFORM_NOTES = {
    "edtf_date": "date normalized to EDTF",
    "identifier": "wrapped as a work identifier",
    "split": "delimited text split into items",
    "strip_html": "HTML markup removed, entities unescaped",
    "additional_description": "HTML removed; wrapped as an additional description",
    "url": "kept only if a valid http(s) URL",
    "embargo": "emitted as an access embargo only if still active",
    "language_list": "parsed into a list of language codes",
    "license_url": "license URL mapped to a KC Works rights id",
    "constant_if_present": "presence of a value maps to a fixed entry",
    "related_identifier": "linked as a related identifier",
    "prefixed_tag": "imported as a namespaced user-defined tag",
    "author_institution": "first non-empty author institution column",
    "rights_statement": "HTML removed; kept only if it reads as a copyright, "
                        "licence, permission or version statement",
    "misplaced_description": "descriptive prose found in a rights column, used as "
                             "the description when the record has no abstract",
    "publisher": "publisher as given, else inferred from a copyright statement "
                 "naming it, the DOI's registrant prefix or a link to its site",
    "doi_mention": "a DOI typed into this cell is recorded as the work's DOI; "
                   "any other value is left to the column's ordinary mapping",
    "plain_text": "markup removed, whitespace collapsed",
    "bare_link": "a cell holding a link and nothing else, recorded as a link; "
                 "any other value is left to the column's other mappings",
    "name_list": "a free-text list of names read into separate contributors",
    "isbn": "the valid ISBN in the cell; a cell without one is omitted",
    "page_range": "first and last page joined into a page range",
    "book_series": "series title, with the book's number in the series",
    "work_volume": "volume of a work in several volumes, when the row names no series",
}


def describe_sheet(
    table: Table, sheet: SheetProfile, defaults: Defaults, collection: str,
    files: FileSettings | None = None, media: MediaSettings | None = None,
) -> dict:
    """A client-inspectable description of every mapping rule applied to a sheet.

    files: the archive settings, when the records' files are being attached.
    media: the media settings, when the profile names a media column.
    """
    mappings = []
    for f in sheet.fields:
        entry: dict = {"source": f.source, "target": f.target}
        if f.transform:
            entry["transform"] = f.transform
            entry["how"] = _TRANSFORM_NOTES.get(f.transform, f"transform {f.transform!r}")
            if f.args:
                entry["args"] = dict(f.args)
        else:
            entry["how"] = "copied unchanged"
        if f.required:
            entry["required"] = True
        if f.when is not None:
            entry["when"] = {"column": f.when.column, "values": list(f.when.values)}
        if f.otherwise:
            entry["otherwise"] = True
        mappings.append(entry)

    doc: dict = {
        "sheet": table.name,
        "collection": collection,
        "records": len(table.rows),
    }
    if sheet.select is not None:
        doc["select"] = {
            "column": sheet.select.column,
            "values": list(sheet.select.values),
        }
    doc |= {
        "record_id": {
            "column": defaults.record_id_column,
            **({"prefix": defaults.record_id_prefix} if defaults.record_id_prefix else {}),
            "target": "metadata.identifiers (scheme import-recid)",
            "why": "stable per-record key: correlates each KC Works record back "
                   "to its Bepress source row, and prevents duplicate imports",
        },
        "mappings": mappings,
    }
    if defaults.url_column:
        doc["source_url"] = {
            "column": defaults.url_column,
            "target": "metadata.identifiers (scheme url)",
            "why": "preserves the canonical Bepress landing page",
        }
    if defaults.doi_pid:
        doc["doi_pid"] = {
            "provider": defaults.doi_pid.provider,
            "keep_identifiers": defaults.doi_pid.keep_identifiers,
            "target": "pids.doi",
            "why": "a work that already has a DOI keeps it as its KC Works DOI "
                   "instead of being issued a second one; a DOI that several "
                   "records claim is registered for none of them",
        }
    if sheet.resource_type:
        rt = sheet.resource_type
        doc["resource_type"] = (
            {"constant": rt.constant}
            if rt.constant
            else {"column": rt.column, "map": dict(rt.map), "default": rt.default}
        )

    builders: dict = {}
    prefix = defaults.authors.prefix
    if any(c.startswith(f"{prefix}1_") for c in table.columns):
        builders["creators"] = (
            f"{prefix}1..{prefix}{defaults.authors.max} name/institution columns → "
            "metadata.creators (personal names assembled as 'Family, Given'; "
            "is_corporate rows become organizational creators)"
        )
        if defaults.authors.json_column:
            builders["creators"] += (
                f"; corporate authors listed only in the {defaults.authors.json_column} "
                "JSON column are added at their position"
            )
        if defaults.affiliations is not None:
            fixed = ", ".join(
                f"{names[0]} = {ror_id}"
                for ror_id, names in defaults.affiliations.ror_ids.items()
                if names
            )
            builders["creators"] += (
                "; an affiliation is replaced by its ROR id ({\"id\": …}) when the "
                f"profile fixes the institution's id ({fixed or 'none fixed'})"
            )
            if defaults.affiliations.ror_lookup:
                builders["creators"] += (
                    ", or when the ROR API returns an organisation with every word of "
                    "the affiliation text in its name, or in its name and its place "
                    "together (aliases and acronyms do not count; \"the\", \"at\", "
                    "\"main\" and \"campus\" are passed over; a single word must be "
                    "the whole name; two organisations matching equally well are not "
                    "chosen between) — every other affiliation stays as text"
                )
    if sheet.contributors:
        builders["contributors"] = (
            f"{sheet.contributors.prefix}1..{sheet.contributors.prefix}"
            f"{sheet.contributors.max} → metadata.contributors "
            f"(role {sheet.contributors.role})"
        )
    if sheet.journal:
        builders["journal"] = _composite_columns(sheet.journal)
        if sheet.journal.unless is not None:
            builders["journal"]["unless"] = {
                "column": sheet.journal.unless.column,
                "values": list(sheet.journal.unless.values),
            }
        builders["journal"]["target"] = "custom_fields.journal:journal"
    if sheet.imprint:
        builders["imprint"] = _composite_columns(sheet.imprint) | {
            "target": "custom_fields.imprint:imprint"
        }
    if builders:
        doc["builders"] = builders
    if sheet.constants:
        doc["constants"] = dict(sheet.constants)

    if files is not None:
        doc["files"] = {
            "s3": files.s3,
            "url_column": files.url_column,
            "fulltext_column": files.fulltext_column,
            "original_column": files.original_column,
            "supplemental_column": files.supplemental_column,
            "download_column": files.download_column,
        }
        if files.cover_column is not None:
            doc["files"]["cover_column"] = files.cover_column

    if media is not None:
        doc["media"] = {"column": media.column}

    mapped = mapped_columns(sheet, defaults, files, media)
    doc["unmapped_columns"] = [
        c for c in table.columns if c not in mapped and not column_is_empty(table, c)
    ]
    doc["empty_columns"] = [c for c in table.columns if column_is_empty(table, c)]
    return doc


def build_payload(
    input_name: str,
    profile_name: str,
    as_of: str,
    sheet_docs: list[dict],
    value_changes: list,
    issues: list = (),
    skipped_files: list = (),
    size_limit: int | None = None,
) -> dict:
    return {
        "input": input_name,
        "profile": profile_name,
        "as_of": as_of,
        "size_limit": size_limit,
        "skipped_files": [vars(item) for item in skipped_files],
        "issues": [vars(issue) for issue in issues],
        "sheets": sheet_docs,
        "value_changes": [vars(change) for change in value_changes],
    }


def _render_value(value: object) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(", ", ": "))


def render_text(payload: dict) -> str:
    """The human-readable conversion log."""
    lines = [
        "Conversion log",
        "==============",
        f"input:   {payload['input']}",
        f"profile: {payload['profile']}",
        f"embargo decisions made as of: {payload['as_of']}",
        "",
        "This log records every mapping rule applied during conversion and every",
        "place a value was altered or omitted, so the transformation from the",
        "Bepress export to KC Works records is fully inspectable.",
    ]

    skipped = payload.get("skipped_files", [])
    if skipped:
        total = format_size(sum(item["size"] for item in skipped))
        limit = payload.get("size_limit")
        over = f" — larger than the size limit of {format_size(limit)}" if limit else ""
        lines += [
            "",
            "#" * 78,
            f"=== FILES SKIPPED ({len(skipped)} file(s), {total}){over} ===",
            "These files are NOT in the import files and will NOT be uploaded.",
            "#" * 78,
            "",
        ]
        for item in skipped:
            record = item["record_id"] or "?"
            lines.append(
                f"[{item['collection']} {record}] {item['key']} "
                f"({format_size(item['size'])}) — {item['title']} — {item['source']}"
            )

    issues = payload.get("issues", [])
    if issues:
        lines += [
            "",
            f"=== CONVERSION ISSUES ({len(issues)}) — review these first ===",
            "",
        ]
        for issue in issues:
            record = issue["record_id"] or "?"
            lines.append(f"[{issue['sheet']} {record}] {issue['message']}")

    for doc in payload["sheets"]:
        lines += [
            "",
            (
                f"=== Sheet {doc['sheet']!r} → collection {doc['collection']!r} "
                f"({doc['records']} records) ==="
            ),
            "",
            "Record identity:",
            f"  {doc['record_id']['column']} → {doc['record_id']['target']}",
            *([f"    with the prefix {doc['record_id']['prefix']!r} and a colon before it"]
              if doc["record_id"].get("prefix") else []),
            f"    why: {doc['record_id']['why']}",
        ]
        if "source_url" in doc:
            lines += [
                f"  {doc['source_url']['column']} → {doc['source_url']['target']}",
                f"    why: {doc['source_url']['why']}",
            ]
        if "doi_pid" in doc:
            dp = doc["doi_pid"]
            kept = "kept in" if dp["keep_identifiers"] else "removed from"
            lines += [
                "Existing DOIs:",
                (
                    "  a record's DOI (a doi identifier, or a link to doi.org / "
                    f"dx.doi.org) → {dp['target']} (provider {dp['provider']}), in bare "
                    f"form; the DOI entries are {kept} metadata.identifiers"
                ),
                f"    why: {dp['why']}",
            ]
        if "select" in doc:
            sel = doc["select"]
            lines += [
                "Row selection:",
                (
                    f"  this group covers rows whose {sel['column']} is in "
                    f"{sel['values']}"
                ),
            ]
        if "row_filter" in doc:
            rf = doc["row_filter"]
            lines += [
                "Row filter:",
                (
                    f"  only rows with {rf['column']} in {rf['keep']} were imported; "
                    f"{rf['excluded']} row(s) excluded"
                ),
            ]
            if rf["excluded_ids"]:
                lines.append(
                    "  excluded record ids: " + ", ".join(rf["excluded_ids"])
                )
        if "resource_type" in doc:
            rt = doc["resource_type"]
            lines.append("Resource type:")
            if "constant" in rt:
                lines.append(f"  every record → {rt['constant']}")
            else:
                for raw, target in rt["map"].items():
                    lines.append(f"  {rt['column']} = {raw!r} → {target}")
                if rt.get("default"):
                    lines.append(f"  (blank {rt['column']}) → {rt['default']} (default)")
        if "files" in doc:
            fl = doc["files"]
            lines += [
                "Files:",
                (
                    f"  each record's files are taken from {fl['s3']}<path of "
                    f"{fl['url_column']}>/ — nothing is downloaded at conversion"
                ),
                (
                    "  the file(s) the depositor uploaded are attached (or, when "
                    "cover-page PDFs were asked for, the archive's stamped.pdf in their "
                    "place); metadata.xml and auto_convert.pdf never are"
                ),
                (
                    f"  supplemental files (\"<n>-<name>\") are attached unless "
                    f"{fl['supplemental_column']} lists them in [square brackets]: those "
                    "are hidden files, kept back from KC Works and saved on disk at upload"
                ),
                (
                    f"  a record with a file of its own but no "
                    f"{fl.get('download_column', 'download link')} is not downloadable on "
                    "the source site: the file is attached and the record's files are "
                    "restricted (access.files)"
                ),
                *(
                    [(
                        f"  unless that file is the cover image the record shows "
                        f"({fl['cover_column']} is filled and every file of its own is "
                        "an image): there was nothing to download, and the cover "
                        "stays public"
                    )] if fl.get("cover_column") else []
                ),
                (
                    "  a file name that several records of the collection share gets "
                    "the record's folder in front of it"
                ),
                (
                    f"    why: {fl['fulltext_column']} says whether a row has a full "
                    f"text; {fl['original_column']} names it"
                ),
            ]
        if "media" in doc:
            column = doc["media"]["column"]
            lines += [
                "Media:",
                (
                    f"  {column} is the link the work was played or shown from. "
                    "Each link is asked once what it is:"
                ),
                (
                    "  a file, or a recording of a site yt-dlp can download from, is "
                    "downloaded and attached to the record as a file"
                ),
                (
                    "  a web page, or a link that could not be reached or downloaded, or "
                    "that answers 404, is not attached; one that could not be fetched, or "
                    "is dead, is a conversion issue"
                ),
                (
                    "  every link is recorded on the record (metadata.identifiers, "
                    "scheme url), whether or not it was downloaded or still answers"
                ),
                (
                    "  a cell that holds no link is left out"
                ),
            ]
        lines.append("Field mappings:")
        for m in doc["mappings"]:
            flags = " [required]" if m.get("required") else ""
            lines.append(f"  {m['source']} → {m['target']}{flags}")
            how = m["how"]
            if m.get("args"):
                how += f" (settings: {json.dumps(m['args'], sort_keys=True)})"
            lines.append(f"    how: {how}")
            if m.get("when"):
                lines.append(
                    f"    only for rows whose {m['when']['column']} is "
                    + ", ".join(m["when"]["values"])
                )
            if m.get("otherwise"):
                lines.append(
                    f"    only when no mapping of {m['source']} above took the value"
                )
        for name, description in doc.get("builders", {}).items():
            lines.append(f"Built {name}:")
            if isinstance(description, dict):
                target = description.pop("target", "")
                unless = description.pop("unless", None)
                cols = ", ".join(f"{k} ← {v}" for k, v in description.items())
                lines.append(f"  {cols} → {target}")
                if unless:
                    lines.append(
                        f"    not for rows whose {unless['column']} is "
                        + ", ".join(unless["values"])
                    )
            else:
                lines.append(f"  {description}")
        for pointer, value in doc.get("constants", {}).items():
            lines.append(f"Constant: {pointer} = {value!r} on every record")
        if doc["unmapped_columns"]:
            lines += [
                "Columns NOT imported (contain data; deliberately unmapped):",
                "  " + ", ".join(doc["unmapped_columns"]),
            ]
        if doc["empty_columns"]:
            lines.append(
                f"Columns empty in this export (nothing to import): "
                f"{len(doc['empty_columns'])}"
            )

    changes = payload["value_changes"]
    lines += [
        "",
        f"=== Per-record value changes ({len(changes)}) ===",
        "",
        "Every entry below is a value that left the spreadsheet in a different",
        "form than it arrived (or was omitted), and why.",
        "",
    ]
    for c in changes:
        rendered_raw = _render_value(c["raw"])
        if c["action"] == "dropped":
            lines.append(
                f"[{c['collection']} {c['record_id']}] {c['source']}: "
                f"{rendered_raw} omitted — {c['reason']}"
            )
        else:
            lines.append(
                f"[{c['collection']} {c['record_id']}] {c['source']}: "
                f"{rendered_raw} -> {_render_value(c['result'])} — {c['reason']}"
            )
    return "\n".join(lines) + "\n"
