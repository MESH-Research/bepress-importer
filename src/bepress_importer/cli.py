"""bepress-importer command line interface."""

from __future__ import annotations

import datetime
from pathlib import Path

import click

from bepress_importer import ror as ror_api
from bepress_importer.convert import convert_workbook
from bepress_importer.layout import logs_dir
from bepress_importer.layout import receipts_path as default_receipts_path
from bepress_importer.profiles import ProfileError, detect_profile, load_profile
from bepress_importer.readers import Workbook, read_workbook
from bepress_importer.serialize import backup_existing, write_json
from bepress_importer.transforms import known_transforms


@click.group()
@click.version_option(package_name="bepress-importer")
def cli() -> None:
    """Convert Bepress batch exports to KC Works import JSON, wrangle and upload them."""


@cli.command()
@click.argument("input_file", type=click.Path(exists=True, dir_okay=False))
@click.option("--profile", "profile_path", type=click.Path(exists=True, dir_okay=False),
              help="Show mapping coverage against this profile.")
@click.option("--scaffold", is_flag=True, help="Print a starter profile inferred from the headers.")
def inspect(input_file: str, profile_path: str | None, scaffold: bool) -> None:
    """List sheets, row counts and columns of a Bepress export."""
    workbook = read_workbook(input_file)
    if scaffold:
        click.echo(_scaffold_profile(workbook))
        return
    profile = _load_profile_or_fail(profile_path) if profile_path else None
    for table in workbook.tables:
        click.echo(f"Sheet {table.name!r}: {len(table.rows)} rows, {len(table.columns)} columns")
        if profile is None:
            click.echo("  columns: " + ", ".join(table.columns))
            continue
        sheet = profile.match_sheet(table.name, columns=table.columns)
        if sheet is None:
            click.echo("  (no profile match)")
            continue
        from bepress_importer.conversion_log import column_is_empty, mapped_columns

        mapped = mapped_columns(sheet, profile.defaults)
        unmapped = [
            c for c in table.columns if c not in mapped and not column_is_empty(table, c)
        ]
        empty = [c for c in table.columns if column_is_empty(table, c)]
        click.echo(f"  mapped: {sum(1 for c in table.columns if c in mapped)}"
                   f" / unmapped (non-empty): {len(unmapped)} / empty: {len(empty)}")
        if unmapped:
            click.echo("  unmapped columns: " + ", ".join(unmapped))


def _scaffold_profile(workbook: Workbook) -> str:
    lines = ['[profile]', 'name = "CHANGEME"', "schema_version = 1", ""]
    lines += ["[defaults]", 'record_id.column = "context_key"',
              'url_identifier.column = "calc_url"', "files_enabled = false", ""]
    for table in workbook.tables:
        lines += ["[[sheet]]", f'match = "{table.name}"', ""]
        for column in table.columns:
            lines += [
                "  [[sheet.field]]",
                f'  source = "{column}"',
                f'  target = "/CHANGEME/{column}"',
                "",
            ]
    return "\n".join(lines)


def _load_profile_or_fail(profile_path: str):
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


def _echo_files(result, size_limit: int | None) -> None:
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
    click.echo(
        f"files: {attached} attached to {with_files} record(s), {held_back} held back "
        "(hidden files, saved on disk at upload)"
    )
    if restricted:
        click.echo(
            f"files restricted on {restricted} record(s) with no download link on "
            "the source site"
        )
    skipped = result.skipped_files
    if not skipped:
        return
    total = format_size(sum(item.size for item in skipped))
    limit = f", larger than the size limit of {format_size(size_limit)}" if size_limit else ""
    click.echo("")
    click.echo(f"FILES SKIPPED: {len(skipped)} file(s), {total}{limit}")
    for item in skipped:
        click.echo(
            f"  [{item.collection} {item.record_id}] {item.key} ({format_size(item.size)})"
        )
    click.echo("  These files are not in the import files and will not be uploaded.")
    click.echo("")


@cli.command()
@click.argument("input_file", type=click.Path(exists=True, dir_okay=False))
@click.option("--profile", "profile_path", required=True,
              type=click.Path(exists=True, dir_okay=False),
              help="Mapping profile; must fit the export's format (a Content "
                   "Inventory export needs an inventory profile).")
@click.option("-o", "--output", "output_dir", required=True, type=click.Path(file_okay=False))
@click.option("--sheet", "sheets", multiple=True,
              help="Convert only these sheets (repeatable; default: all matched).")
@click.option("--as-of", default=None,
              help="ISO date for embargo-activity decisions (default: today; "
                   "pass explicitly for reproducible output).")
@click.option("--ror-cache", "ror_cache", default="ror-cache.sqlite3", show_default=True,
              type=click.Path(dir_okay=False),
              help="SQLite file remembering every affiliation looked up in the ROR "
                   "API, so each text is only ever asked about once.")
@click.option("--no-ror-lookup", is_flag=True,
              help="Do not contact the ROR API: use only the ROR ids the profile "
                   "fixes and answers already in the cache.")
@click.option("--files-listing", "files_listing", default=None,
              type=click.Path(exists=True, dir_okay=False),
              help="A saved `aws s3 ls --recursive` listing of the profile's file "
                   "archive, used instead of listing it from S3.")
@click.option("--no-files", is_flag=True,
              help="Leave every record metadata-only, even when the profile names a "
                   "file archive.")
@click.option("--cover-page-pdfs", is_flag=True,
              help="Attach the archive's cover-page PDF (stamped.pdf) in place of the "
                   "author's original file, where one exists.")
@click.option("--size-limit", "size_limit", default=None, metavar="SIZE",
              help="Leave out files larger than this (e.g. 500MB, 2GB, 1.5GiB); they "
                   "are listed at the top of the conversion log.")
def convert(
    input_file: str, profile_path: str, output_dir: str, sheets: tuple[str, ...],
    as_of: str | None, ror_cache: str, no_ror_lookup: bool, files_listing: str | None,
    no_files: bool, cover_page_pdfs: bool, size_limit: str | None,
) -> None:
    """Convert an export to per-collection KC Works JSON.

    Writes one JSON file per matched sheet (each targets one KC Works
    collection). The conversion log and report.json, the list of conversion
    issues, go into the output directory's logs/ sub-directory.

    When the profile turns on ROR lookups, creators' affiliations are matched
    against the ROR API (a result is used only when it has every word of the
    affiliation text) and the answers cached in --ror-cache.

    When the profile names a file archive ([files]), each record's files are
    looked up in it and written into the record's `files` field; nothing is
    downloaded until upload. The archive is listed from S3 (AWS credentials
    needed) unless --files-listing gives a saved listing.
    """
    workbook = read_workbook(input_file)
    if sheets:
        available = {t.name for t in workbook.tables}
        missing = [s for s in sheets if s not in available]
        if missing:
            raise click.ClickException(f"Sheets not found in input: {', '.join(missing)}")
        workbook = Workbook(tables=tuple(t for t in workbook.tables if t.name in sheets))
    profile = _load_profile_or_fail(profile_path)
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
    resolver = _ror_resolver(profile, ror_cache, lookup=not no_ror_lookup)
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

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    for slug, records in result.collections.items():
        write_json(out / f"{slug}.json", records)
        click.echo(f"{slug}: {len(records)} records → {out / f'{slug}.json'}")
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
        click.echo(
            f"ROR: {len(set(resolver.failures))} affiliation(s) could not be looked up "
            "(the ROR API did not answer) — left as text; they will be asked about "
            "again on the next run"
        )
    if result.unmatched_sheets:
        click.echo(f"unmatched sheets: {', '.join(result.unmatched_sheets)}")
    if file_options is not None:
        _echo_files(result, file_options.size_limit)
    click.echo(f"{len(result.issues)} conversion issue(s) → {logs / 'report.json'}")
    click.echo(
        f"conversion log ({len(result.value_changes)} value changes) → "
        f"{logs / 'conversion-log.txt'} (+ .json)"
    )


@cli.command()
@click.argument("input_file", type=click.Path(exists=True, dir_okay=False))
@click.option("--profile", "profile_path", required=True,
              type=click.Path(exists=True, dir_okay=False),
              help="Mapping profile (collection or inventory).")
@click.option("--record", "record_id", required=True,
              help="The record id (e.g. context_key) of the row to dump.")
@click.option("--as-of", default=None,
              help="ISO date for embargo-activity decisions (default: today).")
@click.option("--plain", is_flag=True,
              help="Machine-readable output: no pretty-printing, no color.")
def show(input_file: str, profile_path: str, record_id: str, as_of: str | None,
         plain: bool) -> None:
    """Dump one record's converted metadata straight from an export.

    Converts the row on the fly — it need not appear in any conversion
    output — and prints its KC Works JSON to stdout, with required-but-empty
    fields marked "MISSING" (highlighted red unless --plain).
    """
    from bepress_importer.show import annotate_missing, explain_record, render

    workbook = read_workbook(input_file)
    profile = _load_profile_or_fail(profile_path)
    as_of = as_of or datetime.date.today().isoformat()  # noqa: DTZ011
    view = explain_record(workbook, profile, record_id, as_of=as_of)
    if view is None:
        raise click.ClickException(
            f"no row with {profile.defaults.record_id_column} = {record_id!r} "
            "in any profile-matched sheet"
        )
    if view.excluded:
        click.echo(f"note: {view.excluded}", err=True)
    if view.record is None:
        raise click.ClickException(f"row cannot be converted: {view.excluded}")
    click.echo(render(annotate_missing(view.record, view.missing), plain=plain))


def _current_state(data_dir, log_path):
    """Load collections and replay the log (if given) so we work on current values."""
    from bepress_importer.wrangle.changelog import ChangeLog
    from bepress_importer.wrangle.session import load_collections, replayed_state

    collections = load_collections(data_dir)
    log = ChangeLog.load(log_path) if log_path else ChangeLog()
    wrangled, conflicts = replayed_state(collections, log)
    if conflicts:
        for c in conflicts:
            click.echo(
                f"conflict: Change {c.change_id} on record {c.record_id} {c.field}: "
                f"expected {c.expected!r}, found {c.found!r}", err=True
            )
        raise click.ClickException(
            "wrangling log does not replay cleanly over this data (see conflicts above)"
        )
    return collections, log, wrangled


def _findings_for(wrangled, rule_names, record_id, as_of):
    from bepress_importer.wrangle.rules import run_rules
    from bepress_importer.wrangle.session import flatten

    findings = run_rules(
        flatten(wrangled), names=list(rule_names) or None,
        as_of=as_of or datetime.date.today().isoformat(),  # noqa: DTZ011
        collections=wrangled,
    )
    if record_id:
        findings = [f for f in findings if f.record_id == record_id]
    return findings


@cli.command()
@click.argument("data_dir", type=click.Path(exists=True, file_okay=False))
@click.option("--log", "log_path", type=click.Path(dir_okay=False),
              help="Wrangling log to replay before checking (checks current state).")
@click.option("--rule", "rule_names", multiple=True)
@click.option("--record", "record_id", default=None)
@click.option("--as-of", default=None)
def check(data_dir, log_path, rule_names, record_id, as_of) -> None:
    """Run validation rules read-only; exit 1 if there are findings."""
    from bepress_importer.wrangle.session import render_finding

    _, _, wrangled = _current_state(data_dir, log_path)
    findings = _findings_for(wrangled, rule_names, record_id, as_of)
    for finding in findings:
        click.echo(render_finding(finding))
        click.echo()
    click.echo(f"{len(findings)} finding(s)")
    if findings:
        raise SystemExit(1)


@cli.command()
@click.argument("data_dir", type=click.Path(exists=True, file_okay=False))
@click.option("--log", "log_path", required=True, type=click.Path(dir_okay=False))
@click.option("-o", "--output", "output_dir", required=True, type=click.Path(file_okay=False))
@click.option("--rule", "rule_names", multiple=True)
@click.option("--record", "record_id", default=None)
@click.option("--yes", is_flag=True, help="Accept every proposed fix without prompting.")
@click.option("--as-of", default=None)
def fix(data_dir, log_path, output_dir, rule_names, record_id, yes, as_of) -> None:
    """Interactively accept or reject proposed fixes.

    Accepted changes are appended to the wrangling log and the wrangled
    output directory is regenerated by replay.
    """
    from bepress_importer.wrangle.session import (
        now_iso,
        run_fix_session,
        save_log,
        titles_of,
        write_outputs,
    )

    collections, log, wrangled = _current_state(data_dir, log_path)
    findings = _findings_for(wrangled, rule_names, record_id, as_of)
    accepted, skipped = run_fix_session(findings, log, at=now_iso(), accept_all=yes)
    save_log(log_path, log, titles_of(collections))
    write_outputs(output_dir, collections, log)
    click.echo(f"{accepted} change(s) applied, {skipped} skipped → {output_dir}")


@cli.command()
@click.argument("data_dir", type=click.Path(exists=True, file_okay=False))
@click.option("--log", "log_path", required=True, type=click.Path(dir_okay=False))
@click.option("-o", "--output", "output_dir", required=True, type=click.Path(file_okay=False))
@click.option("--record", "record_id", required=True)
@click.option("--field", "field_pointer", required=True)
@click.option("--set", "set_value", default=None, help="New string value.")
@click.option("--set-json", "set_json", default=None, help="New value as JSON.")
@click.option("--unset", is_flag=True, help="Remove the field.")
@click.option("--note", default=None)
def edit(data_dir, log_path, output_dir, record_id, field_pointer, set_value, set_json,
         unset, note) -> None:
    """Make one logged manual change to one record."""
    import json as json_module

    from bepress_importer.convert import get_pointer
    from bepress_importer.wrangle.rules import record_id_of
    from bepress_importer.wrangle.session import (
        flatten,
        now_iso,
        save_log,
        titles_of,
        write_outputs,
    )

    if sum(bool(x) for x in (set_value is not None, set_json is not None, unset)) != 1:
        raise click.ClickException("Provide exactly one of --set, --set-json or --unset")
    collections, log, wrangled = _current_state(data_dir, log_path)
    record = next(
        (r for r in flatten(wrangled) if record_id_of(r) == record_id), None
    )
    if record is None:
        raise click.ClickException(f"No record with import-recid {record_id!r}")
    before = get_pointer(record, field_pointer)
    if unset:
        after = None
    elif set_json is not None:
        try:
            after = json_module.loads(set_json)
        except json_module.JSONDecodeError as exc:
            raise click.ClickException(f"--set-json is not valid JSON: {exc}") from exc
    else:
        after = set_value
    change = log.append_change(
        record_id, field_pointer, before=before, after=after, at=now_iso(),
        rule="manual", note=note,
    )
    save_log(log_path, log, titles_of(collections))
    write_outputs(output_dir, collections, log)
    click.echo(f"Change {change.id} recorded: {record_id} {field_pointer}")


@cli.command()
@click.argument("data_dir", type=click.Path(exists=True, file_okay=False))
@click.option("--log", "log_path", required=True, type=click.Path(dir_okay=False))
@click.option("-o", "--output", "output_dir", required=True, type=click.Path(file_okay=False))
def apply(data_dir, log_path, output_dir) -> None:
    """Replay the wrangling log over converter output.

    Regenerates the wrangled output directory; exits 1 if any logged
    change no longer matches the data (conflict).
    """
    from bepress_importer.wrangle.session import write_outputs

    collections, log, _ = _current_state(data_dir, log_path)
    write_outputs(output_dir, collections, log)
    click.echo(f"{len(log.changes)} event(s) replayed → {output_dir}")


@cli.command()
@click.option("--log", "log_path", required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--record", "record_id", default=None)
@click.option("--field", "field_pointer", default=None)
def history(log_path, record_id, field_pointer) -> None:
    """Show the change history, optionally for one record or field."""
    from bepress_importer.wrangle.changelog import ChangeLog, summarize

    log = ChangeLog.load(log_path)
    changes = log.changes
    if record_id:
        changes = [c for c in changes if c.record_id == record_id]
    if field_pointer:
        changes = [c for c in changes if c.field == field_pointer]
    filtered = ChangeLog(changes=list(changes), schema_version=log.schema_version)
    output = summarize(filtered)
    click.echo(output if output else "(no changes)")


@cli.command()
@click.option("--log", "log_path", required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--change", "change_id", type=int, default=None)
@click.option("--cascade", is_flag=True)
@click.option("--record", "record_id", default=None)
def undo(log_path, change_id, cascade, record_id) -> None:
    """Revert one change (by id) or every live change on a record.

    Appends revert events; run `apply` afterwards to regenerate output files.
    """
    from bepress_importer.wrangle.changelog import ChangeLog, UndoError, summarize
    from bepress_importer.wrangle.session import now_iso

    if (change_id is None) == (record_id is None):
        raise click.ClickException("Provide exactly one of --change or --record")
    log = ChangeLog.load(log_path)
    try:
        if change_id is not None:
            reverts = log.undo_change(change_id, at=now_iso(), cascade=cascade)
        else:
            reverts = log.undo_record(record_id, at=now_iso())
    except UndoError as exc:
        raise click.ClickException(str(exc)) from exc
    log.save(log_path)
    summary_path = Path(log_path).with_suffix(".log")
    summary_path.write_text(summarize(log), encoding="utf-8")
    click.echo(f"{len(reverts)} revert event(s) appended; run `apply` to regenerate output")


@cli.group()
def vocab() -> None:
    """Vocabulary snapshot management."""


@vocab.command("sync")
@click.option("--api-url", default="https://works.hcommons.org", show_default=True)
@click.option("--dest", "dest_dir", default=None,
              help="Write snapshots here instead of the packaged vocab directory.")
def vocab_sync_cmd(api_url, dest_dir) -> None:
    """Refresh vocabulary snapshots from a live KC Works instance."""
    from bepress_importer.vocab import VOCAB_DIR
    from bepress_importer.vocab_sync import sync_vocabularies

    counts = sync_vocabularies(api_url, vocab_dir=dest_dir or VOCAB_DIR)
    for name, count in counts.items():
        click.echo(f"{name}: {count} ids")


_UPLOAD_OPTIONS = [
    click.argument("metadata_file", type=click.Path(exists=True, dir_okay=False)),
    click.option("--collection-id", required=True),
    click.option("--api-url", default=None,
                 help="Base URL (default: $KCWORKS_IMPORT_API_URL or "
                      "https://works.hcommons.org)."),
    click.option("--api-key-env", default=None,
                 help="Environment variable holding the bearer token "
                      "(default: KCWORKS_IMPORT_API_KEY)."),
    click.option("--api-key-file", type=click.Path(exists=True, dir_okay=False), default=None,
                 help="Read the bearer token from this file instead."),
    click.option("--receipts", "receipts_path", type=click.Path(dir_okay=False), default=None,
                 help="Where to write per-record receipts (default: "
                      "receipts/<metadata>.receipts.json beside the metadata file)."),
    click.option("--dry-run", is_flag=True,
                 help="Validate and describe the request; POST nothing."),
    click.option("--debug", "debug_mode", is_flag=True,
                 help="Narrate every step to stderr: the full request (token redacted), "
                      "all submitted JSON, the full server response, and a curl replay "
                      "command. Redirect with 2>debug.log for a shareable transcript."),
    click.option("--notify-record-owners", is_flag=True),
    click.option("--all-or-none/--no-all-or-none", "all_or_none", default=True,
                 show_default=True,
                 help="Reject the whole file if any record fails; with "
                      "--no-all-or-none the records that pass are still imported."),
]


def _upload_options(command):
    """The arguments and options `upload` and `upload-client` have in common."""
    for decorator in reversed(_UPLOAD_OPTIONS):
        command = decorator(command)
    return command


def _debug_reporter(debug_mode: bool):
    from bepress_importer.debug import DebugReporter

    return DebugReporter(lambda line: click.echo(line, err=True)) if debug_mode else None


def _load_upload_records(metadata_file: str, reporter) -> list[dict]:
    import json as json_module

    if reporter:
        reporter.say("Debug mode on: full transcript follows (API docs: "
                     "https://mesh-research.github.io/kcworks-import-client/import_api.html)")
        reporter.say(f"Reading metadata records from {metadata_file}")
    records = json_module.loads(Path(metadata_file).read_text(encoding="utf-8"))
    if not isinstance(records, list):
        raise click.ClickException(
            f"{metadata_file} must contain a JSON array of records "
            "(the Import API requires an array even for one record)"
        )
    return records


def _resolve_upload_target(api_url, collection_id: str, records: list[dict],
                           reporter) -> tuple[str, str]:
    """The instance base URL and the import endpoint for this collection."""
    import os

    from bepress_importer.upload import API_URL_ENV, DEFAULT_API_URL

    if api_url:
        url_source = "--api-url"
    elif os.environ.get(API_URL_ENV):
        url_source = f"${API_URL_ENV}"
    else:
        url_source = "built-in default"
    api_url = api_url or os.environ.get(API_URL_ENV) or DEFAULT_API_URL
    target = f"{api_url.rstrip('/')}/api/import/{collection_id}"
    if reporter:
        recids = [
            identifier.get("identifier")
            for record in records
            for identifier in record.get("metadata", {}).get("identifiers", [])
            if identifier.get("scheme") == "import-recid"
        ]
        reporter.say(f"Loaded {len(records)} record(s); import-recids: "
                     f"{', '.join(recids) if recids else '(none found)'}")
        reporter.say(f"Target instance {api_url} (from {url_source}); "
                     f"import endpoint {target}")
    return api_url, target


def _read_api_key(api_key_env, api_key_file, reporter, default_env=None) -> str:
    import os

    from bepress_importer.upload import API_KEY_ENV

    if api_key_file:
        api_key = Path(api_key_file).read_text(encoding="utf-8").strip()
        if reporter:
            reporter.say(f"Bearer token read from file {api_key_file} "
                         f"({len(api_key)} chars; value never shown)")
        return api_key
    env_name = api_key_env or default_env or API_KEY_ENV
    api_key = os.environ.get(env_name, "").strip()
    if not api_key:
        raise click.ClickException(
            f"No API key: set the {env_name} environment variable "
            "or pass --api-key-file"
        )
    if reporter:
        reporter.say(f"Bearer token read from ${env_name} "
                     f"({len(api_key)} chars; value never shown)")
    return api_key


def _echo_skipped_at_conversion(records: list[dict]) -> None:
    """Remind the operator of the files conversion left out for their size."""
    from bepress_importer.record_files import format_size
    from bepress_importer.upload_files import skipped_files

    skipped = skipped_files(records)
    if not skipped:
        return
    total = format_size(sum(int(item.get("size", 0)) for item in skipped))
    click.echo("")
    click.echo(f"FILES SKIPPED AT CONVERSION: {len(skipped)} file(s), {total}")
    for item in skipped:
        click.echo(
            f"  [{item['import_recid']}] {item.get('key')} "
            f"({format_size(int(item.get('size', 0)))}) — {item['title']} — "
            f"{item.get('reason', '')}"
        )
    click.echo("  These files are not in the import file and will not be uploaded.")
    click.echo("")


def _finish_upload(result, metadata_file: str, receipts_path, reporter,
                   batched: bool = False) -> None:
    """Write receipts, print the summary, and exit non-zero on failure.

    A batched run has no single HTTP status; its message is the summary.
    """
    headline = result.message if batched else f"HTTP {result.status_code}: {result.message}"
    failure = result.message if batched else f"HTTP {result.status_code}"
    receipts_path = Path(receipts_path or default_receipts_path(metadata_file))
    receipts_path.parent.mkdir(parents=True, exist_ok=True)
    backup = backup_existing(receipts_path)
    write_json(receipts_path, result.receipts)
    if reporter:
        if backup:
            reporter.say(f"Kept the receipts of the previous run as {backup}")
        if result.success:
            reporter.say("Import reported success (HTTP 201); every record should now "
                         "have a record_url in the receipts file")
        else:
            reporter.say(f"Import FAILED ({failure}); the response body "
                         "above and the per-record errors in the receipts file are what "
                         "the KCWorks maintainer will need")
        reporter.say(f"Writing per-record receipts to {receipts_path}")
    click.echo(headline)
    if backup:
        click.echo(f"previous receipts kept → {backup}")
    click.echo(f"receipts → {receipts_path}")
    if not result.success:
        raise SystemExit(1)


@cli.command()
@_upload_options
@click.option("--review-required/--no-review-required", "review_required", default=None)
@click.option("--strict-validation/--no-strict-validation", "strict_validation", default=None)
def upload(metadata_file, collection_id, api_url, api_key_env, api_key_file, receipts_path,
           dry_run, debug_mode, notify_record_owners, all_or_none, review_required,
           strict_validation) -> None:
    """Upload a finished collection JSON file to KC Works.

    POSTs the records to /api/import/<collection-id> (the streamlined
    Import API) and writes per-record receipts mapping each import-recid
    to its created record URL.
    """
    from bepress_importer.upload import build_form, upload_collection
    from bepress_importer.upload_files import for_sending

    reporter = _debug_reporter(debug_mode)
    records = _load_upload_records(metadata_file, reporter)
    with_files = sum(
        1 for record in records
        if isinstance(record.get("files"), dict)
        and (record["files"].get("enabled") or record["files"].get("held_back"))
    )
    if with_files:
        raise click.ClickException(
            f"{with_files} record(s) in {metadata_file} have files, and `upload` sends "
            "metadata only. Use `upload-client`, which fetches each record's files "
            "and sends them with it."
        )
    _echo_skipped_at_conversion(records)
    records = for_sending(records)
    api_url, target = _resolve_upload_target(api_url, collection_id, records, reporter)
    form = build_form(
        records,
        notify_record_owners=notify_record_owners,
        review_required=review_required,
        strict_validation=strict_validation,
        all_or_none=all_or_none,
    )

    if dry_run:
        if reporter:
            reporter.say("Dry run: showing the exact request that would be sent; "
                         "no token needed and nothing will be POSTed")
            headers = {
                "Accept": "application/json",
                "Authorization": "Bearer $KCWORKS_IMPORT_API_KEY",
            }
            reporter.show_request("POST", target, headers, form)
            reporter.show_replay(target, form, metadata_file=metadata_file)
        click.echo(f"dry run: would POST {len(records)} record(s) to {target}")
        return

    api_key = _read_api_key(api_key_env, api_key_file, reporter)
    if reporter:
        reporter.show_replay(target, form, metadata_file=metadata_file)
    result = upload_collection(
        records,
        collection_id,
        api_key=api_key,
        api_url=api_url,
        notify_record_owners=notify_record_owners,
        review_required=review_required,
        strict_validation=strict_validation,
        all_or_none=all_or_none,
        debug=reporter,
    )
    _finish_upload(result, metadata_file, receipts_path, reporter)


@cli.command("upload-client")
@_upload_options
@click.option("--batch", "batch_size", type=click.IntRange(min=1), default=None,
              help="Send the records this many at a time, one request per batch "
                   "(default: the whole file in one request; with files, as many "
                   "records as fit in --batch-bytes).")
@click.option("--file-cache", "file_cache", default="file-cache", show_default=True,
              type=click.Path(file_okay=False),
              help="Where files fetched from the archive are kept, so each is "
                   "downloaded once however many times the upload is run.")
@click.option("--held-back", "held_back_dir", default="held-back-files", show_default=True,
              type=click.Path(file_okay=False),
              help="Where hidden files are saved instead of being sent; index.csv in "
                   "it matches each file to its record.")
@click.option("--batch-bytes", "batch_bytes", default="1GB", show_default=True,
              metavar="SIZE",
              help="Send at most this much file content in one request (e.g. 500MB, "
                   "2GB). A record whose files are larger travels in a request of its own.")
def upload_client_command(metadata_file, collection_id, api_url, api_key_env, api_key_file,
                          receipts_path, dry_run, debug_mode, notify_record_owners,
                          all_or_none, batch_size, file_cache, held_back_dir,
                          batch_bytes) -> None:
    """Upload a collection JSON file via kcworks-import-client.

    Same route and receipts as `upload`, but the request is built and sent
    by MESH's client library rather than by this tool. The library cannot
    send review_required or strict_validation, so the server defaults apply.

    Records that name files have them fetched from the archive (AWS
    credentials needed) into --file-cache and sent with the record. Hidden
    files are not sent: they are saved under --held-back.
    """
    from kcworks_import_client import ImportRequestError

    from bepress_importer import s3
    from bepress_importer.record_files import format_size, parse_size
    from bepress_importer.upload_client import (
        split_batches,
        upload_batches_via_client,
        upload_collection_via_client,
    )
    from bepress_importer.upload_files import FileCache, HeldBackStore, record_bytes

    try:
        byte_limit = parse_size(batch_bytes)
    except ValueError as exc:
        raise click.BadParameter(str(exc), param_hint="--batch-bytes") from exc
    reporter = _debug_reporter(debug_mode)
    records = _load_upload_records(metadata_file, reporter)
    api_url, target = _resolve_upload_target(api_url, collection_id, records, reporter)
    blocks = [r["files"] for r in records if isinstance(r.get("files"), dict)]
    sending = sum(len(b.get("entries") or {}) for b in blocks if b.get("enabled"))
    holding = sum(len(b.get("held_back") or []) for b in blocks)
    has_files = bool(sending or holding)
    _echo_skipped_at_conversion(records)

    if dry_run:
        batches = ""
        if batch_size is not None or has_files:
            count = len(split_batches(records, batch_size, byte_limit if has_files else None))
            limits = [f"{batch_size} record(s)"] if batch_size is not None else []
            limits += [format_size(byte_limit)] if has_files else []
            batches = f" in {count} batch(es) of up to {' and '.join(limits)}"
        if has_files:
            total = format_size(sum(record_bytes(record) for record in records))
            batches += (f"; {sending} file(s), {total}, would be fetched and sent, "
                        f"{holding} held back (saved on disk, not sent)")
        if reporter:
            reporter.say("Dry run: no token needed and nothing will be POSTed. The client "
                         "library builds the request at send time; it would be given "
                         f"all_or_none={str(all_or_none).lower()} and notify_record_owners="
                         f"{str(notify_record_owners).lower()}{batches}")
        click.echo(f"dry run: would POST {len(records)} record(s) to {target} "
                   f"via kcworks-import-client{batches}")
        return

    api_key = _read_api_key(api_key_env, api_key_file, reporter)
    if batch_size is not None or has_files:
        result = upload_batches_via_client(
            records,
            collection_id,
            api_key=api_key,
            batch_size=batch_size,
            api_url=api_url,
            notify_record_owners=notify_record_owners,
            all_or_none=all_or_none,
            debug=reporter,
            metadata_file=metadata_file,
            on_batch=lambda report: click.echo(report.describe()),
            batch_bytes=byte_limit if has_files else None,
            cache=FileCache(Path(file_cache), s3.download) if has_files else None,
            held_back=HeldBackStore(Path(held_back_dir)) if holding else None,
            collection=Path(metadata_file).stem,
        )
        if holding:
            click.echo(f"held-back files → {held_back_dir} "
                       f"(matched to records in {Path(held_back_dir) / 'index.csv'})")
        _finish_upload(result, metadata_file, receipts_path, reporter, batched=True)
        return
    try:
        result = upload_collection_via_client(
            records,
            collection_id,
            api_key=api_key,
            api_url=api_url,
            notify_record_owners=notify_record_owners,
            all_or_none=all_or_none,
            debug=reporter,
            metadata_file=metadata_file,
        )
    except ImportRequestError as exc:
        raise click.ClickException(str(exc)) from exc
    _finish_upload(result, metadata_file, receipts_path, reporter)


@cli.command("hard-delete")
@click.argument("collection_slug")
@click.option("--yes-i-want-to-run-this", "confirmed", is_flag=True,
              help="Required. Without it nothing is contacted and nothing is deleted.")
@click.option("--yes-i-want-to-run-this-on-production", "production_confirmed", is_flag=True,
              help="Also required when the target is works.hcommons.org.")
@click.option("--cascade/--no-cascade", default=False, show_default=True,
              help="Also delete the records of every sub-collection, at any depth.")
@click.option("--api-url", default=None,
              help="Base URL (default: $KCWORKS_IMPORT_API_URL or "
                   "https://works.hcommons.org).")
@click.option("--api-key-env", default=None,
              help="Environment variable holding the hard-delete bearer token "
                   "(default: KCWORKS_HARD_DELETE_API_KEY).")
@click.option("--api-key-file", type=click.Path(exists=True, dir_okay=False), default=None,
              help="Read the hard-delete bearer token from this file instead.")
@click.option("--note", default=None,
              help="Ops note for the server's audit log (default: names the collection).")
@click.option("--batch-size", type=click.IntRange(1, 100), default=25, show_default=True,
              help="Records per hard-delete request (the server accepts at most 100).")
@click.option("--dry-run", is_flag=True,
              help="List the records that would be deleted, and delete nothing. "
                   "Needs no confirmation flag.")
def hard_delete_command(collection_slug, confirmed, production_confirmed, cascade, api_url,
                        api_key_env, api_key_file, note, batch_size, dry_run) -> None:
    """Permanently delete every record in a KC Works collection.

    Meant for clearing test imports on dev and staging. Uses the REST
    hard-delete API with its own key, and logs each record to stdout.

    With --dry-run the collection is only listed: each record that would be
    deleted is named, and nothing is deleted.
    """
    import os

    from bepress_importer.hard_delete import (
        HARD_DELETE_KEY_ENV,
        HardDeleteError,
        hard_delete_collection,
        is_production,
    )
    from bepress_importer.upload import API_URL_ENV, DEFAULT_API_URL

    api_url = api_url or os.environ.get(API_URL_ENV) or DEFAULT_API_URL
    target = f"every record in collection {collection_slug!r} on {api_url}"
    if not confirmed and not dry_run:
        raise click.ClickException(
            f"This would permanently delete {target}. Pass --yes-i-want-to-run-this "
            "to go ahead, or --dry-run to list the records without deleting them. "
            "Nothing was contacted or deleted."
        )
    if is_production(api_url) and not production_confirmed and not dry_run:
        raise click.ClickException(
            f"{api_url} is the PRODUCTION instance. To permanently delete {target}, "
            "also pass --yes-i-want-to-run-this-on-production; for dev or staging, "
            f"set --api-url or ${API_URL_ENV}. Nothing was contacted or deleted."
        )
    api_key = _read_api_key(api_key_env, api_key_file, None, default_env=HARD_DELETE_KEY_ENV)
    try:
        result = hard_delete_collection(
            collection_slug,
            api_key=api_key,
            api_url=api_url,
            cascade=cascade,
            note=note,
            batch_size=batch_size,
            log=click.echo,
            dry_run=dry_run,
        )
    except HardDeleteError as exc:
        raise click.ClickException(str(exc)) from exc
    if not result.success:
        raise SystemExit(1)
