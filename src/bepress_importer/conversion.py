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
    # What became of the media links: kind of outcome -> number of cells.
    media: dict[str, int] = field(default_factory=dict)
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


def make_ytdlp(tools_dir: str | Path, echo: Callable[[str], None],
               ensure_ytdlp=None, ensure_ffmpeg=None, ensure_deno=None):
    """yt-dlp, ready to run, with the ffmpeg and deno it works with.

    Each is in the tools directory at its release's current build (see
    bepress_importer.tools), unless the machine has its own ffmpeg or deno.
    Raises ToolError when yt-dlp itself cannot be had; goes without ffmpeg
    or deno, and says so, when one of those cannot.
    """
    from functools import partial

    from bepress_importer import tools
    from bepress_importer.ytdlp import YtDlp

    directory = Path(tools_dir)
    command = (ensure_ytdlp or partial(tools.ensure_ytdlp, say=echo))(directory)

    def helper(name: str, ensure) -> tuple[Path | None, str]:
        try:
            return ensure(directory), (
                f"there is no {name} on this machine and no build of it to download"
            )
        except tools.ToolError as exc:
            return None, f"{name} could not be had ({exc})"

    ffmpeg, missing = helper("ffmpeg", ensure_ffmpeg or partial(tools.ensure_ffmpeg, say=echo))
    if ffmpeg is None:
        echo(
            f"media: {missing}. Recordings whose picture and sound come separately "
            "(YouTube) are downloaded as the best single file instead, at a lower "
            "resolution. To take a better one later: install ffmpeg, delete the "
            "recording's folder from the media cache (index.json there names each "
            "link's folder, and marks these recordings \"no ffmpeg\"), and convert again."
        )
    deno, missing = helper("deno", ensure_deno or partial(tools.ensure_deno, say=echo))
    if deno is None:
        echo(
            f"media: {missing}. yt-dlp needs it to run YouTube's JavaScript: without "
            "it YouTube may offer fewer renditions of a recording, or none. Installing "
            "deno puts that right for links fetched from then on."
        )
    return YtDlp(command, ffmpeg, deno=deno)


def _media_resolver(profile, cache_dir: str, *, fetch: bool, recheck: bool, tools_dir: str,
                    fetcher, echo: Callable[[str], None]):
    """The resolver that says what each media link is, or None when the
    profile names no media column. Each link fetched is told through `echo`."""
    from bepress_importer import media
    from bepress_importer.record_files import format_size

    if profile.media is None:
        return None
    if not fetch:
        return media.MediaResolver(media.MediaCache(Path(cache_dir)), recheck=recheck)
    if fetcher is None:
        fetcher = media.MediaFetcher(
            media.RequestsWeb(), lambda: make_ytdlp(tools_dir, echo), profile.media.kaltura
        )

    def told(link: str, directory: Path):
        echo(f"media: {link}")
        outcome = fetcher(link, directory)
        echo("media:   " + {
            media.FILE: f"downloaded {outcome.name} ({format_size(outcome.size)}) — attached",
            media.PAGE: "a web page — kept as a link",
            media.UNFETCHED: f"not fetched ({outcome.detail}) — kept as a link",
            media.GONE: f"dead ({outcome.detail}) — kept as a link",
        }.get(outcome.kind, outcome.kind))
        return outcome

    return media.MediaResolver(
        media.MediaCache(Path(cache_dir)), fetch=told, recheck=recheck,
        today=datetime.date.today().isoformat(),  # noqa: DTZ011
    )


def _echo_media(counts: dict[str, int], echo: Callable[[str], None]) -> None:
    from bepress_importer import media

    dead = counts.get(media.GONE, 0)
    kept = counts.get(media.PAGE, 0) + counts.get(media.UNFETCHED, 0) + dead
    left_out = counts.get(media.INVALID, 0)
    held = counts.get(media.ALREADY_HELD, 0)
    echo(
        f"media: {counts.get(media.FILE, 0)} link(s) downloaded and attached; "
        + (f"{held} downloaded but already among the record's files; " if held else "")
        + f"{kept} kept "
        f"as links only ({counts.get(media.UNFETCHED, 0)} of them could not be fetched and "
        f"{dead} are dead: see the conversion issues); {left_out} left out (not a link)"
        + (
            ". To ask again about the links that gave no file, run with --recheck-media "
            "(media_recheck in a manifest)"
            if counts.get(media.UNFETCHED, 0) else ""
        )
    )


def _echo_files(result, size_limit: int | None, echo: Callable[[str], None],
                restricted_by_request: int = 0) -> None:
    """Say how many files were attached, and call out any left out for size."""
    from bepress_importer.record_files import format_size

    blocks = [record["files"] for records in result.collections.values() for record in records]
    attached = sum(len(block.get("entries", {})) for block in blocks)
    with_files = sum(1 for block in blocks if block.get("entries"))
    held_back = sum(len(block.get("held_back", [])) for block in blocks)
    closed = [
        record["access"] for records in result.collections.values() for record in records
        if (record.get("access") or {}).get("files") == "restricted"
    ]
    embargoed = sum(1 for access in closed if (access.get("embargo") or {}).get("active"))
    unlinked = len(closed) - embargoed - restricted_by_request
    echo(
        f"files: {attached} attached to {with_files} record(s), {held_back} held back "
        "(hidden files, saved on disk at upload)"
    )
    if unlinked > 0:
        echo(
            f"files restricted on {unlinked} record(s) with no download link on the "
            "source site"
        )
    if embargoed:
        echo(f"files restricted on {embargoed} record(s) under a running embargo")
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
    media_cache: str = "media-cache",
    media_fetch: bool = True,
    media_recheck: bool = False,
    tools_dir: str = "tools",
    media_fetcher=None,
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
    media_resolver = None if no_files else _media_resolver(
        profile, media_cache, fetch=media_fetch, recheck=media_recheck, tools_dir=tools_dir,
        fetcher=media_fetcher, echo=echo,
    )
    result = convert_workbook(
        workbook, profile, as_of=as_of, ror=resolver, files=file_options,
        media=media_resolver,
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
    if media_resolver is not None:
        _echo_media(result.media, echo)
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
    run.media = dict(result.media)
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
