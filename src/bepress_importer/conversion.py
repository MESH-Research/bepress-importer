"""Conversion as one stage: a workbook in, a directory of record files out.

The `convert` command and the manifest run both call `run_conversion`, so a
manifest run converts exactly as the command does.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import click

from bepress_importer import ror as ror_api
from bepress_importer.convert import ConversionResult, ValueChange, convert_workbook
from bepress_importer.layout import logs_dir
from bepress_importer.profiles import ProfileError, detect_profile, load_profile
from bepress_importer.readers import Workbook, read_workbook
from bepress_importer.serialize import write_json
from bepress_importer.transforms import known_transforms

_RESTRICTED_BY_REQUEST = (
    "every record converted for this collection has its files restricted, as the "
    "import was asked to do"
)


@dataclass
class ConversionRun:
    """What one conversion wrote."""

    output_dir: Path
    # The record files, in the order they were written.
    written: list[Path] = field(default_factory=list)
    # File name -> the number of records in it.
    counts: dict[str, int] = field(default_factory=dict)
    issues: int = 0
    skipped_files: int = 0
    held_back: int = 0
    attached: int = 0
    # Records whose files are restricted (for whatever reason).
    restricted: int = 0
    unmatched_sheets: list[str] = field(default_factory=list)
    # Rows of the export that no section of the profile takes: they are in no
    # record file. Each is an Issue (sheet, record_id, message).
    dropped: list = field(default_factory=list)
    log_path: Path | None = None
    report_path: Path | None = None

    @property
    def records(self) -> int:
        return sum(self.counts.values())


def load_profile_or_fail(profile_path: str):
    try:
        return load_profile(profile_path, known_transforms=known_transforms())
    except ProfileError as exc:
        raise click.ClickException(str(exc)) from exc


def _ror_resolver(profile, cache_path: str, lookup: bool) -> ror_api.RorResolver | None:
    """The affiliation resolver the profile asks for: its fixed ROR ids, plus
    the lookup cache and (unless lookups are switched off) the ROR API."""
    settings = profile.defaults.affiliations
    if settings is None:
        return None
    if not settings.ror_lookup:
        return ror_api.RorResolver(known=settings.ror_ids)
    cache = None
    if lookup or Path(cache_path).exists():
        cache = ror_api.RorCache(cache_path)
    asked = 0

    def fetch(text: str) -> dict:
        nonlocal asked
        asked += 1
        if asked % 50 == 0:
            click.echo(f"ROR: {asked} affiliations looked up…", err=True)
        return ror_api.fetch_affiliation(text)

    return ror_api.RorResolver(
        known=settings.ror_ids, cache=cache, fetch=fetch if lookup else None
    )


def _file_options(profile, listing_path: str | None, *, no_files: bool,
                  cover_page_pdfs: bool, size_limit: str | None):
    """How this run attaches files, or None when it attaches none."""
    from bepress_importer import s3
    from bepress_importer.archive import ArchiveIndex, parse_listing
    from bepress_importer.record_files import FileOptions, parse_size

    limit = None
    if size_limit is not None:
        try:
            limit = parse_size(size_limit)
        except ValueError as exc:
            raise click.BadParameter(str(exc), param_hint="--size-limit") from exc
    if profile.files is None or no_files:
        return None
    if listing_path is not None:
        try:
            objects = parse_listing(Path(listing_path).read_text(encoding="utf-8"))
        except ValueError as exc:
            raise click.ClickException(f"{listing_path}: {exc}") from exc
    else:
        try:
            objects = s3.list_objects(profile.files.s3)
        except s3.S3Unavailable as exc:
            raise click.ClickException(
                f"the file archive {profile.files.s3} could not be listed ({exc}). "
                "Make AWS credentials for it available, or pass --files-listing FILE "
                "with a saved `aws s3 ls --recursive` listing of it, or pass "
                "--no-files to convert without files."
            ) from exc
    _, prefix = s3.parse_s3_url(profile.files.s3)
    return FileOptions(
        index=ArchiveIndex(objects, prefix), cover_page_pdfs=cover_page_pdfs,
        size_limit=limit,
    )


def _echo_files(result, size_limit: int | None, echo: Callable[[str], None],
                restricted_by_request: int = 0) -> None:
    """Say how many files were attached, and call out any left out for size."""
    from bepress_importer.record_files import format_size

    blocks = [record["files"] for records in result.collections.values() for record in records]
    attached = sum(len(block.get("entries", {})) for block in blocks)
    with_files = sum(1 for block in blocks if block.get("entries"))
    held_back = sum(len(block.get("held_back", [])) for block in blocks)
    restricted = sum(
        1 for records in result.collections.values() for record in records
        if (record.get("access") or {}).get("files") == "restricted"
    )
    echo(
        f"files: {attached} attached to {with_files} record(s), {held_back} held back "
        "(hidden files, saved on disk at upload)"
    )
    if restricted - restricted_by_request > 0:
        echo(
            f"files restricted on {restricted - restricted_by_request} record(s) with "
            "no download link on the source site"
        )
    skipped = result.skipped_files
    if not skipped:
        return
    total = format_size(sum(item.size for item in skipped))
    limit = f", larger than the size limit of {format_size(size_limit)}" if size_limit else ""
    echo("")
    echo(f"FILES SKIPPED: {len(skipped)} file(s), {total}{limit}")
    for item in skipped:
        echo(
            f"  [{item.collection} {item.record_id}] {item.key} ({format_size(item.size)})"
        )
    echo("  These files are not in the import files and will not be uploaded.")
    echo("")


def _record_id(record: dict) -> str:
    for identifier in record.get("metadata", {}).get("identifiers", []):
        if identifier.get("scheme") == "import-recid":
            return str(identifier.get("identifier", ""))
    return ""


def _restrict_files(result: ConversionResult) -> int:
    """Restrict the files of every record, and say so in the conversion log.

    The record itself stays as public as it was: only its files are closed.
    Returns how many records were not restricted already.
    """
    changed = 0
    for collection, records in result.collections.items():
        for record in records:
            access = record.get("access") or {}
            if access.get("files") == "restricted":
                continue
            record["access"] = {
                "record": access.get("record", "public"), "files": "restricted",
                **{name: value for name, value in access.items()
                   if name not in ("record", "files")},
            }
            changed += 1
            result.value_changes.append(
                ValueChange(
                    collection=collection,
                    record_id=_record_id(record),
                    source="(access to the files)",
                    target="/access/files",
                    raw="",
                    result="restricted",
                    action="transformed",
                    reason=_RESTRICTED_BY_REQUEST,
                )
            )
    return changed


def run_conversion(
    input_file: str | Path,
    profile_path: str | Path,
    output_dir: str | Path,
    *,
    sheets: tuple[str, ...] = (),
    as_of: str | None = None,
    ror_cache: str = "ror-cache.sqlite3",
    ror_lookup: bool = True,
    files_listing: str | None = None,
    no_files: bool = False,
    cover_page_pdfs: bool = False,
    size_limit: str | None = None,
    restrict_files: bool = False,
    echo: Callable[[str], None] = click.echo,
) -> ConversionRun:
    """Convert an export to per-collection record files in `output_dir`.

    The record files go in the directory's root and the conversion log and
    report in its logs/ sub-directory. With `restrict_files`, every record's
    files are restricted. Progress is told through `echo`. Raises
    click.ClickException for a problem the operator can put right.
    """
    workbook = read_workbook(input_file)
    if sheets:
        available = {t.name for t in workbook.tables}
        missing = [s for s in sheets if s not in available]
        if missing:
            raise click.ClickException(f"Sheets not found in input: {', '.join(missing)}")
        workbook = Workbook(tables=tuple(t for t in workbook.tables if t.name in sheets))
    profile = load_profile_or_fail(profile_path)
    if profile.signature_columns:
        signature = set(profile.signature_columns)
        if not any(signature <= set(t.columns) for t in workbook.tables):
            raise click.ClickException(
                f"profile {profile.name!r} expects an export carrying the columns "
                f"{', '.join(profile.signature_columns)}, but no sheet in "
                f"{input_file} has them — this is not that export format"
            )
    as_of = as_of or datetime.date.today().isoformat()  # noqa: DTZ011

    file_options = _file_options(
        profile, files_listing, no_files=no_files, cover_page_pdfs=cover_page_pdfs,
        size_limit=size_limit,
    )
    resolver = _ror_resolver(profile, ror_cache, lookup=ror_lookup)
    result = convert_workbook(
        workbook, profile, as_of=as_of, ror=resolver, files=file_options
    )
    if not result.collections:
        message = (
            f"no sheet in the input matched profile {profile.name!r} "
            f"(sheets: {', '.join(result.unmatched_sheets)})"
        )
        sibling = detect_profile(
            workbook, Path(profile_path).parent, known_transforms=known_transforms()
        )
        if sibling is not None and Path(profile_path).resolve() != sibling.resolve():
            message += (
                f"; the input's columns match the format of {sibling} — "
                f"try --profile {sibling}"
            )
        raise click.ClickException(message)

    by_request = _restrict_files(result) if restrict_files else 0

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    run = ConversionRun(output_dir=out)
    for slug, records in result.collections.items():
        write_json(out / f"{slug}.json", records)
        run.written.append(out / f"{slug}.json")
        run.counts[f"{slug}.json"] = len(records)
        echo(f"{slug}: {len(records)} records → {out / f'{slug}.json'}")
    logs = logs_dir(out)
    logs.mkdir(parents=True, exist_ok=True)
    write_json(
        logs / "report.json",
        {
            "issues": [vars(issue) for issue in result.issues],
            "as_of": as_of,
            "unmatched_sheets": result.unmatched_sheets,
        },
        sort_keys=False,
    )
    from bepress_importer.conversion_log import build_payload, render_text

    payload = build_payload(
        input_name=Path(input_file).name,
        profile_name=profile.name,
        as_of=as_of,
        sheet_docs=result.sheet_docs,
        value_changes=result.value_changes,
        issues=result.issues,
        skipped_files=result.skipped_files,
        size_limit=file_options.size_limit if file_options else None,
    )
    write_json(logs / "conversion-log.json", payload)
    (logs / "conversion-log.txt").write_text(render_text(payload), encoding="utf-8")

    if resolver is not None and resolver.failures:
        echo(
            f"ROR: {len(set(resolver.failures))} affiliation(s) could not be looked up "
            "(the ROR API did not answer) — left as text; they will be asked about "
            "again on the next run"
        )
    if result.unmatched_sheets:
        echo(f"unmatched sheets: {', '.join(result.unmatched_sheets)}")
    if file_options is not None:
        _echo_files(result, file_options.size_limit, echo, restricted_by_request=by_request)
    if restrict_files:
        echo(
            f"files restricted on {by_request} more record(s), as asked: every record "
            "of this conversion has its files restricted"
        )
    echo(f"{len(result.issues)} conversion issue(s) → {logs / 'report.json'}")
    echo(
        f"conversion log ({len(result.value_changes)} value changes) → "
        f"{logs / 'conversion-log.txt'} (+ .json)"
    )

    blocks = [
        record.get("files") or {}
        for records in result.collections.values() for record in records
    ]
    run.issues = len(result.issues)
    run.skipped_files = len(result.skipped_files)
    run.attached = sum(len(block.get("entries") or {}) for block in blocks)
    run.held_back = sum(len(block.get("held_back") or []) for block in blocks)
    run.restricted = sum(
        1 for records in result.collections.values() for record in records
        if (record.get("access") or {}).get("files") == "restricted"
    )
    run.unmatched_sheets = list(result.unmatched_sheets)
    run.dropped = list(result.dropped_rows)
    if run.dropped:
        echo(
            f"NOT CONVERTED: {len(run.dropped)} row(s) no section of the profile takes; "
            "they are in no record file"
        )
    run.log_path = logs / "conversion-log.txt"
    run.report_path = logs / "report.json"
    return run
