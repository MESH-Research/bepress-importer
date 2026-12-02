"""A whole import from a manifest: collections, then conversions, then uploads.

One failure never stops the rest: every step is tried, everything that went
wrong is logged and counted, and the run's files say exactly which records
did not get in. The API key is never written anywhere.
"""

from __future__ import annotations

import csv
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import click

from bepress_importer.conversion import ConversionRun, run_conversion
from bepress_importer.debug import DebugReporter
from bepress_importer.kc_collections import (
    FAILED,
    CollectionOutcome,
    ensure_collections,
)
from bepress_importer.layout import logs_dir
from bepress_importer.manifest import CollectionSpec, Manifest, expand
from bepress_importer.run_report import write_report
from bepress_importer.serialize import write_json
from bepress_importer.upload_files import csv_cell
from bepress_importer.upload_run import IMPORTED, FileUpload, upload_file

COLLECTION_FAILED = "collection-failed"
CONVERSION_FAILED = "conversion-failed"
UPLOAD_FAILED = "upload-failed"
NOT_CONVERTED = "not-converted"
INTERRUPTED = "interrupted"
FAILURE_COLUMNS = ("collection", "file", "import_recid", "title", "state", "reason")


@dataclass
class StepFailure:
    """A step that failed as a whole (not one record of an upload)."""

    collection: str
    file: str
    state: str
    reason: str


@dataclass
class CollectionReport:
    """Everything that happened for one collection of the manifest."""

    spec: CollectionSpec
    outcome: CollectionOutcome | None = None
    # Left out of this run by --only.
    skipped: bool = False
    output_dir: Path | None = None
    conversion: ConversionRun | None = None
    uploads: list[FileUpload] = field(default_factory=list)
    # JSON files in the output directory that this run's conversion did not
    # write; they are not uploaded.
    stale: list[str] = field(default_factory=list)


@dataclass
class RunReport:
    collections: list[CollectionReport]
    failures: list[StepFailure]
    dry_run: bool
    log_path: Path
    failures_path: Path
    summary_path: Path
    # The report for reading; a dry run writes none.
    report_path: Path | None = None
    # The run was stopped before it finished.
    interrupted: bool = False
    # The collection and file being worked on, for saying where a run stopped.
    at: tuple[str, str] = ("", "")

    @property
    def success(self) -> bool:
        """Every collection is there, every conversion ran, every record got in."""
        return (
            not self.interrupted
            and not self.failures
            and all(upload.success for entry in self.collections for upload in entry.uploads)
            and not any(entry.conversion.dropped for entry in self.collections
                        if entry.conversion)
        )


class _RunLog:
    """The run log: every line goes to the log file, time-stamped, and to the screen."""

    def __init__(self, path: Path, echo: Callable[[str], None],
                 secret: str | None = None) -> None:
        self.path = path
        self._echo = echo
        self._secret = secret
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")

    def scrub(self, value):
        """`value` with the API key taken out, wherever it is in it."""
        return _scrub(value, self._secret)

    def problem(self, exc: BaseException) -> str:
        """An exception as one line for the failures list."""
        if isinstance(exc, click.ClickException):
            return self.scrub(exc.format_message())
        return self.scrub(f"{type(exc).__name__}: {exc}")

    def traceback(self) -> None:
        """The traceback of the exception being handled, into the log."""
        self(traceback.format_exc())

    def __call__(self, text: str = "") -> None:
        text = self.scrub(str(text))
        stamp = time.strftime("%H:%M:%S")
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.writelines(
                f"{stamp}  {line}\n" for line in str(text).splitlines() or [""]
            )
        self._echo(text)

    def indented(self, text: str = "") -> None:
        """A line told by one of the stages."""
        self("\n".join(f"    {line}" for line in str(text).splitlines()) if text else "")

    def heading(self, text: str) -> None:
        self("")
        self(f"=== {text} ===")


def _scrub(value, secret: str | None):
    """`value` (text, or lists and dicts of it) with `secret` taken out."""
    if not secret:
        return value
    if isinstance(value, str):
        return value.replace(secret, "[the API key]")
    if isinstance(value, list):
        return [_scrub(item, secret) for item in value]
    if isinstance(value, dict):
        return {key: _scrub(item, secret) for key, item in value.items()}
    return value


def _unusable_key(api_key: str) -> bool:
    """Whether the key has characters no bearer token has (white space, control
    characters): a sign that more than the key was read."""
    return any(ch.isspace() or not ch.isprintable() for ch in api_key)


def run_manifest(
    manifest: Manifest,
    *,
    api_url: str,
    api_key: str | None,
    dry_run: bool = False,
    only: tuple[str, ...] = (),
    echo: Callable[[str], None] = click.echo,
    stamp: str | None = None,
) -> RunReport:
    """Carry out the manifest against one server; see the module docstring.

    `only` limits conversion and upload to those collections (by full slug);
    the whole tree is still checked on the server. `stamp` names the run's
    log files (default: the time now). A dry run needs no key.
    """
    if not dry_run and not api_key:
        raise ValueError("an API key is needed for anything but a dry run")
    if api_key and _unusable_key(api_key):
        raise ValueError(
            "the API key has white space or control characters in it, which no key "
            "has: was more than the key read?"
        )
    known = {spec.slug for spec in manifest.collections}
    unknown = [slug for slug in only if slug not in known]
    if unknown:
        raise ValueError(
            f"not in the manifest: {', '.join(unknown)} "
            f"(its collections are {', '.join(sorted(known))})"
        )

    output = expand(manifest.output)
    stamp = stamp or time.strftime("%Y%m%d-%H%M%S")
    name = f"import-{stamp}{'-dry-run' if dry_run else ''}"
    logs = logs_dir(output)
    log = _RunLog(logs / f"{name}.log", echo, secret=api_key)
    report = RunReport(
        collections=[CollectionReport(spec=spec) for spec in manifest.collections],
        failures=[],
        dry_run=dry_run,
        log_path=log.path,
        failures_path=logs / f"{name}.failures.csv",
        summary_path=logs / f"{name}.summary.json",
    )
    log(f"{'DRY RUN of the import' if dry_run else 'Import'} of manifest "
        f"{manifest.name!r} on {api_url}")
    if dry_run:
        log("Nothing will be created, changed or uploaded on the server. Conversion "
            "runs and writes its output.")
    if only:
        log(f"Only these collections are converted and uploaded: {', '.join(only)}")

    try:
        _collections_stage(report, api_url, api_key, dry_run, log)
        _conversion_stage(report, output, only, log, dry_run)
        _upload_stage(report, api_url, api_key, dry_run, log)
    except BaseException as exc:
        # Stopped (Ctrl-C, a kill, or a crash outside a stage): what was done
        # so far is still reported, and then the stop is passed on.
        report.interrupted = True
        collection, file = report.at
        where = f" while working on {file or collection}" if file or collection else ""
        report.failures.append(StepFailure(
            collection, file, INTERRUPTED,
            f"the run was stopped here ({log.problem(exc)}); nothing after this "
            "point was done",
        ))
        try:
            log(f"STOPPED{where}: {log.problem(exc)}")
            if not isinstance(exc, KeyboardInterrupt | SystemExit):
                log.traceback()
            _write_reports(report, manifest, api_url, log, stamp)
        except Exception:  # noqa: BLE001, S110 - the stop itself is what must surface
            pass
        raise
    _write_reports(report, manifest, api_url, log, stamp)
    return report


def _collections_stage(report: RunReport, api_url: str, api_key: str | None,
                       dry_run: bool, log: _RunLog) -> None:
    log.heading("Collections")
    try:
        outcomes = ensure_collections(
            [entry.spec for entry in report.collections], api_url, api_key,
            dry_run=dry_run, log=log.indented,
        )
    except Exception as exc:  # noqa: BLE001 - the run must end with its reports
        log(f"CRASH while seeing to the collections: {log.problem(exc)}")
        log.traceback()
        outcomes = [
            CollectionOutcome(entry.spec.slug, entry.spec.name, FAILED,
                              message=f"the collections stage crashed: {log.problem(exc)}")
            for entry in report.collections
        ]
    for entry, outcome in zip(report.collections, outcomes, strict=True):
        outcome.message = log.scrub(outcome.message)
        outcome.notes = log.scrub(outcome.notes)
        entry.outcome = outcome
        if not outcome.ok:
            report.failures.append(
                StepFailure(entry.spec.slug, "", COLLECTION_FAILED, outcome.message)
            )


def _conversion_stage(report: RunReport, output: Path, only: tuple[str, ...],
                      log: _RunLog, dry_run: bool = False) -> None:
    log.heading("Conversion")
    for entry in report.collections:
        spec = entry.spec
        if not spec.file:
            continue
        if only and spec.slug not in only:
            entry.skipped = True
            log(f"SKIPPED {spec.slug}: left out of this run")
            continue
        if entry.outcome is None or not entry.outcome.ok:
            log(f"SKIPPED {spec.slug}: its collection is not there to upload into")
            continue
        entry.output_dir = output / spec.slug
        report.at = (spec.slug, Path(spec.file).name)
        log(f"Converting {spec.file} → {entry.output_dir} (collection {spec.slug})")
        settings = spec.convert
        if dry_run and settings.media_fetch:
            log("    dry run: no media is fetched; a media link that is not in "
                f"{settings.media_cache} yet is kept as a link")
        try:
            entry.conversion = run_conversion(
                expand(spec.file),
                expand(settings.profile),
                entry.output_dir,
                sheets=settings.sheets,
                as_of=settings.as_of,
                ror_cache=str(expand(settings.ror_cache)),
                ror_lookup=settings.ror_lookup,
                files_listing=(
                    str(expand(settings.files_listing)) if settings.files_listing else None
                ),
                no_files=settings.no_files,
                cover_page_pdfs=settings.cover_page_pdfs,
                size_limit=settings.size_limit,
                restrict_files=spec.access.files == "restricted",
                media_cache=str(expand(settings.media_cache)),
                media_fetch=settings.media_fetch and not dry_run,
                media_recheck=settings.media_recheck,
                tools_dir=str(expand(settings.tools)),
                echo=log.indented,
            )
        except Exception as exc:  # noqa: BLE001 - one failure must not stop the rest
            reason = log.problem(exc)
            log(f"FAILED  conversion for {spec.slug}: {reason}")
            if not isinstance(exc, click.ClickException):
                log.traceback()
            report.failures.append(
                StepFailure(spec.slug, Path(spec.file).name, CONVERSION_FAILED, reason)
            )
            continue
        run = entry.conversion
        log(f"Converted {spec.slug}: {run.records} record(s) in {len(run.written)} file(s); "
            f"{run.issues} conversion issue(s) (see {run.report_path}); "
            f"{run.attached} file(s) attached, {run.held_back} held back, "
            f"{run.skipped_files} skipped for size; {run.restricted} record(s) with "
            "restricted files")
        for row in run.dropped:
            log(f"    NOT CONVERTED [{row.record_id or '?'}] sheet {row.sheet!r} — "
                f"{row.message}")
        if run.unmatched_sheets:
            log(f"NOTE    {spec.slug}: sheet(s) of {Path(spec.file).name} that match "
                f"nothing in the profile, and so were not converted: "
                f"{', '.join(run.unmatched_sheets)}")


def _upload_stage(report: RunReport, api_url: str, api_key: str | None, dry_run: bool,
                  log: _RunLog) -> None:
    log.heading("Upload (described only: this is a dry run)" if dry_run else "Upload")
    for entry in report.collections:
        run, spec = entry.conversion, entry.spec
        if run is None:
            continue
        entry.stale = sorted(
            path.name for path in run.output_dir.glob("*.json") if path not in run.written
        )
        for stale in entry.stale:
            log(f"NOTE    {run.output_dir / stale} was not written by this conversion "
                "and is not uploaded; delete it if it is left over from an earlier run")
        for path in run.written:
            if not run.counts.get(path.name):
                log(f"SKIPPED {path}: it has no records")
                continue
            report.at = (spec.slug, path.name)
            log(f"Uploading {path} → collection {spec.slug}")
            try:
                entry.uploads.append(_upload_one(path, spec, api_url, api_key, dry_run, log))
            except Exception as exc:  # noqa: BLE001 - one failure must not stop the rest
                reason = log.problem(exc)
                log(f"FAILED  upload of {path} into {spec.slug}: {reason}")
                if not isinstance(exc, click.ClickException):
                    log.traceback()
                report.failures.append(
                    StepFailure(spec.slug, path.name, UPLOAD_FAILED, reason)
                )
                continue
            upload = entry.uploads[-1]
            if upload.duplicate_recids:
                log(f"NOTE    {path.name}: import-recids carried by more than one "
                    f"record: {', '.join(upload.duplicate_recids)}")
            if dry_run:
                continue
            log(f"Uploaded {path.name} into {spec.slug}: {upload.imported} imported, "
                f"{upload.failed} failed, {upload.not_sent} not sent, of {upload.records}")
            for outcome in upload.outcomes:
                if outcome.state != IMPORTED:
                    log(f"    {outcome.state.upper():8} [{outcome.import_recid or '?'}] "
                        f"{outcome.title} — {outcome.reason}")


def _upload_one(path: Path, spec: CollectionSpec, api_url: str, api_key: str | None,
                dry_run: bool, log: _RunLog) -> FileUpload:
    settings = spec.upload
    transcript = None
    reporter = None
    if settings.debug:
        debug_path = logs_dir(path.parent) / f"{path.stem}.debug.log"
        debug_path.parent.mkdir(parents=True, exist_ok=True)
        transcript = open(debug_path, "w", encoding="utf-8")  # noqa: SIM115
        reporter = DebugReporter(lambda line: transcript.write(f"{line}\n"))
        log(f"    debug transcript → {debug_path}")
    try:
        return upload_file(
            path,
            spec.slug,
            api_url=api_url,
            api_key=api_key,
            all_or_none=settings.all_or_none,
            notify_record_owners=settings.notify_record_owners,
            batch_size=settings.batch,
            batch_bytes=settings.batch_bytes,
            file_cache=str(expand(settings.file_cache)),
            media_cache=str(expand(spec.convert.media_cache)),
            held_back_dir=str(expand(settings.held_back)),
            dry_run=dry_run,
            reporter=reporter,
            echo=log.indented,
        )
    finally:
        if transcript is not None:
            transcript.close()


def _failure_rows(report: RunReport) -> list[dict[str, str]]:
    """Every step and every record that did not make it, as rows of the failures list."""
    rows = [
        {"collection": failure.collection, "file": failure.file, "import_recid": "",
         "title": "", "state": failure.state, "reason": failure.reason}
        for failure in report.failures
    ]
    for entry in report.collections:
        if entry.conversion:
            rows += [
                {"collection": entry.spec.slug, "file": Path(entry.spec.file).name,
                 "import_recid": row.record_id, "title": "", "state": NOT_CONVERTED,
                 "reason": f"sheet {row.sheet!r}: {row.message}"}
                for row in entry.conversion.dropped
            ]
        for upload in entry.uploads:
            missed = [
                {"collection": entry.spec.slug, "file": upload.metadata_file.name,
                 "import_recid": outcome.import_recid, "title": outcome.title,
                 "state": outcome.state, "reason": outcome.reason}
                for outcome in upload.outcomes if outcome.state != IMPORTED
            ]
            if not missed and not upload.success and not upload.dry_run:
                # Unsuccessful with no record to show for it: still a row.
                missed = [
                    {"collection": entry.spec.slug, "file": upload.metadata_file.name,
                     "import_recid": "", "title": "", "state": UPLOAD_FAILED,
                     "reason": upload.message or "the upload was not a success"}
                ]
            rows += missed
    return rows


def _summary(report: RunReport, manifest: Manifest, api_url: str) -> dict:
    collections = []
    for entry in report.collections:
        outcome, run = entry.outcome, entry.conversion
        files = [
            {
                "file": upload.metadata_file.name,
                "records": upload.records,
                "imported": upload.imported,
                "failed": upload.failed,
                "not_sent": upload.not_sent,
                "batches": upload.batches,
                "files_to_send": upload.files,
                "held_back": upload.held_back,
                "duplicate_recids": list(upload.duplicate_recids),
                "receipts": str(upload.receipts_path) if upload.receipts_path else None,
                "message": upload.message,
            }
            for upload in entry.uploads
        ]
        collections.append({
            "slug": entry.spec.slug,
            "name": entry.spec.name,
            "parent": entry.spec.parent,
            "state": outcome.state if outcome else FAILED,
            "link": outcome.link if outcome else "",
            "id": outcome.id if outcome else None,
            "message": outcome.message if outcome else "",
            "notes": list(outcome.notes) if outcome else [],
            "workbook": entry.spec.file,
            "skipped": entry.skipped,
            "output": str(entry.output_dir) if entry.output_dir else None,
            "converted": run.records if run else 0,
            "not_converted": len(run.dropped) if run else 0,
            "unmatched_sheets": list(run.unmatched_sheets) if run else [],
            "issues": run.issues if run else 0,
            "conversion_report": str(run.report_path) if run and run.report_path else None,
            "files_attached": run.attached if run else 0,
            "files_held_back": run.held_back if run else 0,
            "files_skipped_for_size": run.skipped_files if run else 0,
            "imported": sum(f["imported"] for f in files),
            "failed": sum(f["failed"] for f in files),
            "not_sent": sum(f["not_sent"] for f in files),
            "files": files,
            "stale": list(entry.stale),
        })
    return {
        "manifest": manifest.name,
        "server": api_url,
        "dry_run": report.dry_run,
        "success": report.success,
        "interrupted": report.interrupted,
        "failures": len(_failure_rows(report)),
        "collections": collections,
    }


def _write_reports(report: RunReport, manifest: Manifest, api_url: str,
                   log: _RunLog, stamp: str) -> None:
    rows = log.scrub(_failure_rows(report))
    with open(report.failures_path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FAILURE_COLUMNS, lineterminator="\n")
        writer.writeheader()
        # Titles come from the client's export and reasons from the server: a
        # value a spreadsheet would run as a formula is written as text.
        writer.writerows(
            {column: csv_cell(value) for column, value in row.items()} for row in rows
        )
    summary = log.scrub(_summary(report, manifest, api_url))
    write_json(report.summary_path, summary, sort_keys=False)
    if not report.dry_run:
        # A dry run uploads nothing, and must not displace the report of a real run.
        report.report_path = write_report(
            report, manifest.name, api_url, report.log_path.parent, stamp, scrub=log.scrub
        )

    log.heading("Summary")
    header = ("collection", "state", "link", "converted", "not converted", "imported",
              "failed", "not sent")
    table = [header] + [
        (c["slug"], c["state"], c["link"] or "-", str(c["converted"]),
         str(c["not_converted"]), str(c["imported"]), str(c["failed"]), str(c["not_sent"]))
        for c in summary["collections"]
    ]
    widths = [max(len(row[column]) for row in table) for column in range(len(header))]
    for row in table:
        log("  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip())
    noted: dict[str, list[str]] = {}
    for collection in summary["collections"]:
        for note in collection["notes"]:
            noted.setdefault(note, []).append(collection["slug"])
    for note, slugs in noted.items():
        log(f"NOTE    {', '.join(slugs)}: {note}")
    log("")
    if report.interrupted:
        log("THE RUN WAS STOPPED BEFORE IT FINISHED: what it did until then is above.")
    if rows:
        log(f"{len(rows)} failure(s): every one is listed in {report.failures_path}")
    elif not report.success:
        log("The run was not a success: see the log above.")
    elif report.dry_run:
        log("Dry run finished with nothing in the way of a real run.")
    else:
        log("Everything was imported.")
    log(f"run log → {report.log_path}")
    log(f"failures → {report.failures_path}")
    log(f"summary → {report.summary_path}")
    if report.report_path:
        log(f"report → {report.report_path}")
