"""Which of the archive's objects are a record's files, and under what names.

Works from the record's row and an index of the archive; nothing is
downloaded. See docs/superpowers/specs/2026-11-29-s3-files-design.md.
"""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath

from bepress_importer.archive import (
    COVER_PAGE_PDF,
    ArchiveIndex,
    classify,
    sanitise,
    supplemental_standing,
)
from bepress_importer.profiles import FileSettings


@dataclass(frozen=True)
class FileRef:
    """One file: the name it will have, its size, where it is in S3, and
    what it is to the record ("original", "cover page", "supplemental",
    "hidden supplemental", "unnamed supplemental", or "media": downloaded
    from the record's media link, which is then its source)."""

    key: str
    size: int
    source: str
    kind: str = ""


@dataclass
class RecordFiles:
    """A record's files: those to upload (entries), those kept back from
    KC Works (held_back), those left out for their size (skipped, each with
    the reason), and anything a person should look at (issues)."""

    entries: list[FileRef] = field(default_factory=list)
    held_back: list[FileRef] = field(default_factory=list)
    skipped: list[tuple[FileRef, str]] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    folder: str | None = None
    record_id: str = ""
    # The record's own file is not offered to the public on the source site:
    # its files are to be restricted on KC Works.
    restricted: bool = False


@dataclass(frozen=True)
class FileOptions:
    """How files are chosen for one conversion run."""

    index: ArchiveIndex
    cover_page_pdfs: bool = False
    size_limit: int | None = None


_UNITS = {
    "": 1, "b": 1,
    "k": 10**3, "kb": 10**3, "m": 10**6, "mb": 10**6,
    "g": 10**9, "gb": 10**9, "t": 10**12, "tb": 10**12,
    "kib": 2**10, "mib": 2**20, "gib": 2**30, "tib": 2**40,
}


# What a cover image is kept as.
_IMAGES = (".jpg", ".jpeg", ".png", ".gif", ".tif", ".tiff", ".webp")


def _is_its_cover(row: dict[str, str], settings: FileSettings, main: dict[str, int]) -> bool:
    """Whether the record's own files are the cover image it shows: the row
    is marked in the profile's cover column and each of them is an image."""
    column = settings.cover_column
    return (
        column is not None and bool(row.get(column, "").strip()) and bool(main)
        and all(name.lower().endswith(_IMAGES) for name in main)
    )


def _folder_of(url: str) -> str | None:
    """The record's archive folder: the path of its URL."""
    return urllib.parse.urlparse(url.strip()).path.strip("/") or None


def record_folder(row: dict[str, str], settings: FileSettings) -> str | None:
    """The archive folder of the record a row describes, if its URL gives one."""
    return _folder_of(row.get(settings.url_column, ""))


def _key(object_name: str) -> str:
    """The name a file has on KC Works: the archive's, decoded."""
    return urllib.parse.unquote(object_name).replace("/", "_")


def plan_record_files(
    row: dict[str, str], settings: FileSettings, options: FileOptions,
    shared_folder: bool = False,
) -> RecordFiles:
    """The files of the record a row describes.

    Every file the depositor uploaded is an entry, with the public
    supplementals; hidden supplementals are held back. A record with a file
    of its own but no download link on the source site is marked restricted,
    unless that file is the cover image the row says it shows. With
    options.cover_page_pdfs the folder's stamped.pdf stands in for the main
    file(s). shared_folder says another row has the same folder, so only the
    main file this row names is its own.
    """
    plan = RecordFiles(folder=_folder_of(row.get(settings.url_column, "")))
    has_fulltext = row.get(settings.fulltext_column, "").strip().upper() == "TRUE"
    listed = row.get(settings.supplemental_column, "").strip()
    claims = "a full text" if has_fulltext else "supplemental files" if listed else None
    if plan.folder is None:
        if claims:
            plan.issues.append(
                f"the row says it has {claims} but has no {settings.url_column}, so "
                "its files cannot be located in the archive"
            )
        return plan
    objects = options.index.folder(plan.folder)
    if objects is None:
        if claims:
            plan.issues.append(
                f"the row says it has {claims} but the archive has no folder "
                f"{plan.folder!r}"
            )
        return plan
    folder = classify(objects)
    source = f"{settings.s3}{plan.folder}/"

    # No download link: the source site does not offer the record's file to
    # the public. The file is attached all the same, and the record's files
    # are restricted. An export without the column says nothing either way.
    # A record whose own file is its cover image is another matter: it has
    # no link because there was nothing to download, and its cover is shown.
    no_link = (
        settings.download_column in row and not row[settings.download_column].strip()
        and not _is_its_cover(row, settings, folder.main)
    )
    fate = "attached, restricted" if no_link else "attached"
    main = dict(sorted(folder.main.items()))
    if shared_folder and main:
        named = sanitise(row.get(settings.original_column, "").strip())
        if named in main:
            main = {named: main[named]}
        else:
            plan.issues.append(
                "another record has the same archive folder and none of its files "
                f"is the one this row names ({sorted(main)} all {fate})"
            )
    if len(main) > 1:
        plan.issues.append(
            f"the archive folder has {len(main)} main files, all {fate}: {sorted(main)}"
        )
    if main and not has_fulltext:
        plan.issues.append(
            f"the row says it has no full text but the archive folder holds {sorted(main)} "
            f"({fate})"
        )
    chosen: list[FileRef] = []
    if main:
        chosen = [
            FileRef(_key(name), size, source + name, "original") for name, size in main.items()
        ]
        if folder.stamped is not None and options.cover_page_pdfs:
            # The cover-page PDF was made from one file. It stands in for
            # that file alone: a record's other files (a recording beside
            # its transcript, slides beside their PDF) are still attached.
            pdfs = [n for n, ref in enumerate(chosen) if ref.key.lower().endswith(".pdf")]
            stands_for = pdfs[0] if len(pdfs) == 1 else 0 if len(chosen) == 1 else None
            if stands_for is None:
                plan.issues.append(
                    f"the cover-page PDF is not used: the archive folder has {len(chosen)} "
                    "main files and it cannot be told which of them it was made from"
                )
            else:
                key = chosen[stands_for].key
                stem = key.rpartition(".")[0] or key
                chosen[stands_for] = FileRef(
                    f"{stem}.pdf", folder.stamped, source + COVER_PAGE_PDF, "cover page"
                )
    elif folder.stamped is not None:
        key = plan.folder.replace("/", "_") + ".pdf"
        chosen.append(FileRef(key, folder.stamped, source + COVER_PAGE_PDF, "cover page"))
        plan.issues.append(
            "the archive folder has a cover-page PDF but no original file; the "
            "cover-page PDF is attached"
        )
    elif has_fulltext:
        plan.issues.append(
            f"the row says it has a full text but the archive folder {plan.folder!r} "
            "holds no file for it"
        )

    plan.restricted = no_link and bool(chosen)
    held: list[FileRef] = []
    taken = {ref.key for ref in chosen}
    numbered = sorted(folder.supplementals, key=lambda name: int(name.split("-", 1)[0]))
    for name in numbered:
        key = _key(name.split("-", 1)[1])
        if key in taken:
            key = _key(name)
        taken.add(key)
        standing = supplemental_standing(name, listed)
        if standing == "public":
            chosen.append(FileRef(key, folder.supplementals[name], source + name, "supplemental"))
            continue
        kind = "hidden supplemental" if standing == "hidden" else f"{standing} supplemental"
        held.append(FileRef(key, folder.supplementals[name], source + name, kind))
        if standing == "unnamed":
            plan.issues.append(
                f"the archive has a supplemental file the inventory does not name "
                f"({name}); it is held back, not uploaded"
            )
        elif standing == "ambiguous":
            plan.issues.append(
                f"the supplemental file {name} fits a hidden and a public name of the "
                "inventory alike; it is held back, not uploaded"
            )

    limit = options.size_limit
    for ref in chosen:
        _place(plan, ref, plan.entries, limit)
    for ref in held:
        _place(plan, ref, plan.held_back, limit)
    return plan


def _place(plan: RecordFiles, ref: FileRef, where: list[FileRef], limit: int | None) -> None:
    if limit is not None and ref.size > limit:
        plan.skipped.append((ref, f"larger than the size limit of {format_size(limit)}"))
    else:
        where.append(ref)


def _same_file(one: FileRef, other: FileRef) -> bool:
    """As many bytes, and the same kind of file (its extension, whatever the
    case): the names a media site and a depositor give one file differ."""
    return one.size == other.size and (
        PurePosixPath(one.key).suffix.casefold() == PurePosixPath(other.key).suffix.casefold()
    )


def add_media(plan: RecordFiles, ref: FileRef, limit: int | None = None) -> bool:
    """Add a file downloaded from the record's media link to its files, and
    say whether it was added: a download that is a file the record already
    has (or would have, were it not too large) is left out. A name the
    record already uses gets "media_" in front."""
    if any(_same_file(ref, other) for other in plan.entries + [ref for ref, _ in plan.skipped]):
        return False
    taken = {
        other.key.casefold()
        for other in plan.entries + plan.held_back + [skipped for skipped, _ in plan.skipped]
    }
    key = ref.key
    while key.casefold() in taken:
        key = f"media_{key}"
    _place(plan, replace(ref, key=key), plan.entries, limit)
    return True


def _uploadable(kind: str) -> bool:
    return kind in ("original", "cover page", "supplemental", "media")


def make_keys_unique(plans: list[RecordFiles]) -> None:
    """Within one collection, give every file its own name on KC Works.

    KC Works matches uploaded files to records by name. A name that more
    than one record uses, whatever its case, gets the record's folder in
    front of it ("honors_theses_662_VIEW.pdf"). Should that still leave two
    records with one name (two records in one folder, or a file already
    named like that), the record's id goes in front as well. Files skipped
    for their size count, so a name does not change when the size limit does.
    """

    def shared() -> set[str]:
        users: dict[str, set[int]] = {}
        for number, plan in enumerate(plans):
            for ref in plan.entries + [ref for ref, _ in plan.skipped]:
                if _uploadable(ref.kind):
                    users.setdefault(ref.key.casefold(), set()).add(number)
        return {key for key, records in users.items() if len(records) > 1}

    def tell_apart(prefix: Callable[[int, RecordFiles], str]) -> bool:
        """Put a prefix on every shared name; False when none is shared."""
        clashing = shared()
        for number, plan in enumerate(plans):

            def renamed(ref: FileRef, start: str = prefix(number, plan)) -> FileRef:
                if ref.key.casefold() not in clashing or not _uploadable(ref.kind) or not start:
                    return ref  # (a record with no folder is told apart by its id)
                return replace(ref, key=f"{start}_{ref.key}")

            plan.entries = [renamed(ref) for ref in plan.entries]
            plan.skipped = [(renamed(ref), reason) for ref, reason in plan.skipped]
        return bool(clashing)

    if not tell_apart(lambda _, plan: (plan.folder or "").replace("/", "_")):
        return
    if not tell_apart(lambda number, plan: plan.record_id or str(number + 1)):
        return
    for _ in range(3):  # ids that repeat: the record's place in the file settles it
        if not tell_apart(lambda number, _: str(number + 1)):
            return


def _listed(ref: FileRef) -> dict:
    return {"key": ref.key, "size": ref.size, "source": ref.source}


def files_block(plan: RecordFiles) -> dict:
    """The record's `files` value.

    entries is what KC Works receives; each entry's source, and the
    held_back and skipped lists, are for the uploader and are not sent.
    """
    block: dict = {"enabled": bool(plan.entries)}
    if plan.entries:
        block["entries"] = {ref.key: _listed(ref) for ref in plan.entries}
    if plan.held_back:
        block["held_back"] = [_listed(ref) for ref in plan.held_back]
    if plan.skipped:
        block["skipped"] = [{**_listed(ref), "reason": reason} for ref, reason in plan.skipped]
    return block


def parse_size(text: str) -> int:
    """A size such as "500MB", "2GB", "1.5GiB" or a number of bytes.

    KB, MB, GB and TB are decimal; KiB, MiB, GiB and TiB are binary.
    """
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([A-Za-z]*)\s*", text)
    unit = match.group(2).lower() if match else None
    if match is None or unit not in _UNITS:
        raise ValueError(
            f"{text!r} is not a size (expected a number of bytes or e.g. 500MB, 2GB, 1.5GiB)"
        )
    return int(float(match.group(1)) * _UNITS[unit])


def format_size(size: int) -> str:
    """A size for people: "7.2 GB", "591 KB"."""
    if size < 1000:
        return f"{size} bytes"
    if size < 10**6:
        return f"{round(size / 1000)} KB"
    for unit, scale in (("TB", 10**12), ("GB", 10**9), ("MB", 10**6)):
        if size >= scale:
            return f"{size / scale:.1f}".removesuffix(".0") + f" {unit}"
    raise AssertionError("unreachable")
