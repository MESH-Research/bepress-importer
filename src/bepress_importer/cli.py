"""bepress-importer command line interface."""

from __future__ import annotations

import datetime
from pathlib import Path

import click

from bepress_importer.conversion import load_profile_or_fail as _load_profile_or_fail
from bepress_importer.conversion import run_conversion
from bepress_importer.readers import Workbook, read_workbook
from bepress_importer.upload_run import (
    IMPORTED,
    echo_skipped_at_conversion,
    finish_upload,
    load_records,
    upload_file,
)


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
              "# Put before each row's id, with a colon, on the record's import-recid:",
              '# record_id.prefix = "CHANGEME"',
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
@click.option("--media-cache", "media_cache", default="media-cache", show_default=True,
              type=click.Path(file_okay=False),
              help="Where the media behind the profile's media column is downloaded "
                   "to, and what every link turned out to be is remembered, so each "
                   "link is only ever asked about once.")
@click.option("--no-media-fetch", is_flag=True,
              help="Contact nothing for media: use only what --media-cache holds. A "
                   "link not in it is kept as a link and reported as not checked.")
@click.option("--recheck-media", is_flag=True,
              help="Ask again about every media link that did not end in a file "
                   "(pages, links that could not be reached, dead links).")
@click.option("--tools", "tools_dir", default="tools", show_default=True,
              type=click.Path(file_okay=False),
              help="Where yt-dlp (and ffmpeg and deno, if this machine has none) are "
                   "downloaded to. Each is checked against its latest release in every "
                   "run that has a media link to fetch, and replaced when it is older.")
def convert(
    input_file: str, profile_path: str, output_dir: str, sheets: tuple[str, ...],
    as_of: str | None, ror_cache: str, no_ror_lookup: bool, files_listing: str | None,
    no_files: bool, cover_page_pdfs: bool, size_limit: str | None, media_cache: str,
    no_media_fetch: bool, recheck_media: bool, tools_dir: str,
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

    When the profile names a media column ([media]), the link in it is
    fetched: a file, or a recording yt-dlp can download, is saved in
    --media-cache and attached to the record; a web page is kept as a link;
    a dead link is left out. The first run does the downloading, which can
    be many gigabytes; later runs read the cache.
    """
    run_conversion(
        input_file, profile_path, output_dir, sheets=sheets, as_of=as_of,
        ror_cache=ror_cache, ror_lookup=not no_ror_lookup, files_listing=files_listing,
        no_files=no_files, cover_page_pdfs=cover_page_pdfs, size_limit=size_limit,
        media_cache=media_cache, media_fetch=not no_media_fetch,
        media_recheck=recheck_media, tools_dir=tools_dir,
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
    """Dump a record's converted metadata straight from an export.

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
    """Run validation rules read-only; exit 1 on any finding."""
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


def _checked_api_key(api_key: str, source: str) -> str:
    """The key, refused (without showing it) when it cannot be one.

    A bearer token is one run of printable characters. White space or a
    control character inside it means more than the key was read (a second
    line in the file, a pasted comment), and an HTTP library that refuses
    such a header quotes it in its error.
    """
    if any(ch.isspace() or not ch.isprintable() for ch in api_key):
        raise click.ClickException(
            f"The API key read from {source} has white space or control characters "
            "in it, which no key has. It must hold the key and nothing else. "
            "Nothing was contacted or written."
        )
    return api_key


def _read_api_key(api_key_env, api_key_file, reporter, default_env=None) -> str:
    import os

    from bepress_importer.upload import API_KEY_ENV

    if api_key_file:
        api_key = _checked_api_key(
            Path(api_key_file).read_text(encoding="utf-8").strip(),
            f"the file {api_key_file}",
        )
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
    _checked_api_key(api_key, f"the environment variable {env_name}")
    if reporter:
        reporter.say(f"Bearer token read from ${env_name} "
                     f"({len(api_key)} chars; value never shown)")
    return api_key


def _finish_upload(result, metadata_file: str, receipts_path, reporter) -> None:
    """Write receipts, print the summary, and exit non-zero on failure."""
    finish_upload(result, metadata_file, receipts_path, reporter)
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
    records = load_records(metadata_file, reporter)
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
    echo_skipped_at_conversion(records)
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
@click.option("--media-cache", "media_cache", default="media-cache", show_default=True,
              type=click.Path(file_okay=False),
              help="Where convert downloaded the records' media to (its "
                   "--media-cache); media files are sent from there.")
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
                          all_or_none, batch_size, file_cache, media_cache,
                          held_back_dir, batch_bytes) -> None:
    """Upload a collection JSON file via kcworks-import-client.

    Same route and receipts as `upload`, but the request is built and sent
    by MESH's client library rather than by this tool. The library cannot
    send review_required or strict_validation, so the server defaults apply.

    Records that name files have them fetched from the archive (AWS
    credentials needed) into --file-cache and sent with the record. Media
    that convert downloaded is sent from --media-cache. Hidden files are
    not sent: they are saved under --held-back.
    """
    from bepress_importer.record_files import parse_size

    try:
        parse_size(batch_bytes)
    except ValueError as exc:
        raise click.BadParameter(str(exc), param_hint="--batch-bytes") from exc
    reporter = _debug_reporter(debug_mode)
    records = load_records(metadata_file, reporter)
    api_url, _ = _resolve_upload_target(api_url, collection_id, records, reporter)
    api_key = None if dry_run else _read_api_key(api_key_env, api_key_file, reporter)
    result = upload_file(
        metadata_file,
        collection_id,
        api_url=api_url,
        api_key=api_key,
        all_or_none=all_or_none,
        notify_record_owners=notify_record_owners,
        batch_size=batch_size,
        batch_bytes=batch_bytes,
        file_cache=file_cache,
        media_cache=media_cache,
        held_back_dir=held_back_dir,
        receipts=receipts_path,
        dry_run=dry_run,
        reporter=reporter,
        records=records,
    )
    if result.no_response:
        raise click.ClickException(result.message)
    if not result.success:
        missed = [o for o in result.outcomes if o.state != IMPORTED]
        if missed:
            click.echo(f"NOT IMPORTED: {len(missed)} of {result.records} record(s)")
        for outcome in missed[:50]:
            click.echo(f"  {outcome.state.upper()} [{outcome.import_recid or '?'}] "
                       f"{outcome.title} — {outcome.reason}")
        if len(missed) > 50:
            click.echo(f"  … and {len(missed) - 50} more; each is in the receipts file")
        raise SystemExit(1)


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


def _checked_manifest(manifest_file, api_url, api_key_env, api_key_file, only,
                      doing: str = "run", also=None):
    """The manifest of a command that works from one, checked before anything
    is contacted or written: (manifest, server, key file, key variable).

    Every problem is found before any is reported: the manifest's own, the
    files it names, the server and --only; then whatever `also` returns for
    the manifest (one line for each further thing in the command's way). Raises
    click.ClickException naming them all.
    """
    from dataclasses import replace

    from bepress_importer.manifest import (
        ManifestError,
        expand,
        load_manifest,
        missing_paths,
    )
    from bepress_importer.upload import API_KEY_ENV

    problems: list[str] = []
    try:
        manifest = load_manifest(manifest_file)
    except ManifestError as exc:
        problems += exc.problems
        manifest = exc.partial
        if manifest is None:  # it could not be read at all
            raise click.ClickException(
                f"{manifest_file} cannot be used:\n"
                + "\n".join(f"  - {problem}" for problem in problems)
                + "\nNothing was contacted or written."
            ) from exc

    # Where the key comes from: the command line before the manifest, a file
    # before an environment variable.
    if api_key_file or api_key_env:
        manifest = replace(manifest, api_key_file=None, api_key_env=None)
    key_file = api_key_file or (
        str(expand(manifest.api_key_file)) if manifest.api_key_file else None
    )
    key_env = api_key_env or manifest.api_key_env or API_KEY_ENV

    problems += missing_paths(manifest)
    if api_key_file and not Path(api_key_file).is_file():
        problems.append(f"the API key file is not a file: {api_key_file}")
    api_url = api_url or manifest.api_url
    if not api_url:
        problems.append(
            "no server is named: set url in the manifest's [server] table or pass "
            "--api-url (a manifest import never falls back to a default server)"
        )
    known = [spec.slug for spec in manifest.collections if spec.slug]
    for slug in only:
        if slug not in known:
            problems.append(
                f"--only {slug}: not a collection of the manifest "
                f"(they are {', '.join(known)})"
            )
    if also is not None:
        problems += also(manifest)
    if problems:
        raise click.ClickException(
            f"{manifest_file} cannot be {doing}:\n"
            + "\n".join(f"  - {problem}" for problem in problems)
            + "\nNothing was contacted or written."
        )
    return manifest, api_url, key_file, key_env


def _api_key_if_at_hand(key_file: str | None, key_env: str) -> str | None:
    """The key for a command that only reads: used if there is one, and done
    without otherwise."""
    import os

    if key_file:
        api_key = Path(key_file).read_text(encoding="utf-8").strip() or None
        source = f"the file {key_file}"
    else:
        api_key = os.environ.get(key_env, "").strip() or None
        source = f"the environment variable {key_env}"
    if api_key:
        _checked_api_key(api_key, source)
    return api_key


@cli.command("import")
@click.argument("manifest_file", type=click.Path(exists=True, dir_okay=False))
@click.option("--dry-run", is_flag=True,
              help="Create, change and upload nothing: look the collections up, run "
                   "the conversions, and say what would be sent. Needs no key.")
@click.option("--api-url", default=None,
              help="The KC Works instance (overrides [server] url in the manifest).")
@click.option("--api-key-env", default=None,
              help="Environment variable holding the bearer token (overrides the "
                   "manifest; default: KCWORKS_IMPORT_API_KEY).")
@click.option("--api-key-file", type=click.Path(dir_okay=False), default=None,
              help="Read the bearer token from this file (overrides the manifest).")
@click.option("--only", "only", multiple=True, metavar="SLUG",
              help="Convert and upload only this collection (repeatable; the slug as "
                   "it is on the server). Every collection is still checked.")
@click.option("--yes-i-want-to-run-this-on-production", "production_confirmed",
              is_flag=True,
              help="Required for a real run when the instance is works.hcommons.org.")
def import_command(manifest_file, dry_run, api_url, api_key_env, api_key_file, only,
                   production_confirmed) -> None:
    """Run a whole import from a manifest.

    Makes the collections and sub-collections that are missing on the
    server, converts each collection's workbook, and uploads every converted
    record file into its collection. Writes a run log, a list of everything
    that did not get in, and a summary under the manifest's output
    directory, and exits non-zero if anything failed.
    """
    from bepress_importer.hard_delete import is_production
    from bepress_importer.pipeline import run_manifest

    manifest, api_url, key_file, key_env = _checked_manifest(
        manifest_file, api_url, api_key_env, api_key_file, only,
    )
    if is_production(api_url) and not dry_run and not production_confirmed:
        raise click.ClickException(
            f"{api_url} is the PRODUCTION instance. To import into it, also pass "
            "--yes-i-want-to-run-this-on-production; --dry-run needs no confirmation. "
            "Nothing was contacted or written."
        )

    if dry_run:
        api_key = _api_key_if_at_hand(key_file, key_env)
    else:
        api_key = _read_api_key(key_env, key_file, None)
        if not api_key:
            raise click.ClickException(
                f"the API key file {key_file} is empty. Nothing was contacted or written."
            )

    report = run_manifest(
        manifest, api_url=api_url, api_key=api_key, dry_run=dry_run, only=tuple(only),
    )
    if not report.success:
        raise SystemExit(1)


@cli.command("create-testing")
@click.argument("manifest_file", type=click.Path(exists=True, dir_okay=False))
@click.option("--app-directory", "app_directory", required=True,
              type=click.Path(file_okay=False),
              help="The folder to write. A new or empty one is filled; one this "
                   "command made earlier is refreshed, keeping what was added to it.")
@click.option("--per-kind", "per_kind", type=click.IntRange(min=0), default=3,
              show_default=True,
              help="Records to sample of every kind (collection, series and record "
                   "type), at least.")
@click.option("--percent", type=click.FloatRange(0, 100), default=10, show_default=True,
              help="Share of every kind to sample, at least. The larger of this and "
                   "--per-kind is taken.")
@click.option("--seed", default=None,
              help="Decides which records are drawn (default: the manifest's name). "
                   "The same seed draws the same sample.")
@click.option("--only", "only", multiple=True, metavar="SLUG",
              help="Read only this collection (repeatable; the slug as it is on the "
                   "server).")
@click.option("--withhold", "withhold", multiple=True, metavar="PATTERN",
              help="Keep the values of these columns out of the folder (repeatable; "
                   "a column name, * for any run of characters: 'author*_email').")
@click.option("--api-url", default=None,
              help="The KC Works instance (overrides [server] url in the manifest).")
@click.option("--api-key-env", default=None,
              help="Environment variable holding the bearer token (overrides the "
                   "manifest; default: KCWORKS_IMPORT_API_KEY).")
@click.option("--api-key-file", type=click.Path(dir_okay=False), default=None,
              help="Read the bearer token from this file (overrides the manifest).")
def create_testing_command(manifest_file, app_directory, per_kind, percent, seed, only,
                           withhold, api_url, api_key_env, api_key_file) -> None:
    """Make a folder in which people check a sample of an import.

    Reads each collection's workbook and its records on the server, pairs
    every row with the record made from it, and writes a small web app (with
    a Dockerfile) that shows a sample of them side by side for people to
    sign off. Nothing on the server is changed, and no key is needed: one
    that is at hand is used, and without it restricted records are not seen.

    The folder holds the client's data: it belongs in a private repository
    of its own, never in this one.
    """
    from bepress_importer import kc_collections
    from bepress_importer.testing.create import create_testing, only_problems
    from bepress_importer.testing.scaffold import ScaffoldError, check_target

    def further_problems(manifest) -> list[str]:
        # A slug the manifest does not have has been named already.
        known = {spec.slug for spec in manifest.collections}
        problems = only_problems(manifest, tuple(slug for slug in only if slug in known))
        try:
            check_target(app_directory)
        except ScaffoldError as exc:
            problems.append(f"--app-directory: {exc}")
        return problems

    manifest, api_url, key_file, key_env = _checked_manifest(
        manifest_file, api_url, api_key_env, api_key_file, only, doing="used",
        also=further_problems,
    )
    report = create_testing(
        manifest, api_url=api_url, api_key=_api_key_if_at_hand(key_file, key_env),
        app_directory=app_directory, per_kind=per_kind, percent=percent, seed=seed,
        only=tuple(only), withhold=tuple(withhold),
        session=kc_collections.make_session(), echo=click.echo,
    )
    if not report.success:
        click.echo(
            "The folder was not made:\n"
            + "\n".join(f"  - {problem}" for problem in report.problems)
            + "\nNothing was written.",
            err=True,
        )
        raise SystemExit(1)
