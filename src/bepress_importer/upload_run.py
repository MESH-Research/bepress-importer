"""Uploading one record file as a stage, with an outcome for every record.

The `upload-client` command and the manifest run both call `upload_file`.
What it adds to the batch uploader is the answer to "which records did not
get in, and why", worked out from each batch's fate and the receipts.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import click

from bepress_importer.layout import receipts_path as default_receipts_path
from bepress_importer.record_files import format_size, parse_size
from bepress_importer.serialize import backup_existing, write_json
from bepress_importer.upload import UploadResult
from bepress_importer.upload_client import BatchReport
from bepress_importer.upload_files import record_bytes, skipped_files
from bepress_importer.upload_problems import (
    Problem,
    batch_problem,
    companion_problem,
    record_problems,
    shared_id_problem,
    unanswered_problem,
)

IMPORTED, FAILED, NOT_SENT = "imported", "failed", "not-sent"


@dataclass
class RecordOutcome:
    """What happened to one record of an upload."""

    import_recid: str
    title: str
    # imported | failed (the server answered and did not import it) |
    # not-sent (its batch got no response, or its files could not be made ready)
    state: str
    reason: str = ""
    record_url: str = ""
    # Why it is not imported, for the run's report; the first is the main one.
    problems: list[Problem] = field(default_factory=list)
    # The number of the batch it travelled in.
    batch: int = 0


@dataclass
class FileUpload:
    """What happened to one record file."""

    metadata_file: Path
    collection_id: str
    records: int
    outcomes: list[RecordOutcome] = field(default_factory=list)
    success: bool = False
    message: str = ""
    status_code: int | None = None
    receipts_path: Path | None = None
    receipts_backup: Path | None = None
    dry_run: bool = False
    # What a dry run would send.
    batches: int = 0
    files: int = 0
    file_bytes: int = 0
    held_back: int = 0
    # No response came back for an upload sent as one request.
    no_response: bool = False
    batched: bool = False
    # Import-recids that more than one record of the file carries.
    duplicate_recids: list[str] = field(default_factory=list)
    # What happened to each batch, in order.
    batch_reports: list[BatchReport] = field(default_factory=list)

    def _count(self, state: str) -> int:
        return sum(1 for outcome in self.outcomes if outcome.state == state)

    @property
    def imported(self) -> int:
        return self._count(IMPORTED)

    @property
    def failed(self) -> int:
        return self._count(FAILED)

    @property
    def not_sent(self) -> int:
        return self._count(NOT_SENT)


def _recid(record: dict) -> str:
    for identifier in record.get("metadata", {}).get("identifiers", []):
        if identifier.get("scheme") == "import-recid":
            return str(identifier.get("identifier", ""))
    return ""


def _errors_text(errors: list) -> str:
    """The server's errors for one record, as one line."""
    parts = []
    for error in errors:
        if isinstance(error, dict):
            field_name = error.get("field")
            message = error.get("message") or error.get("messages") or error
            if isinstance(message, list):
                message = "; ".join(str(item) for item in message)
            parts.append(f"{field_name}: {message}" if field_name else str(message))
        else:
            parts.append(str(error))
    return "; ".join(parts)


def record_outcomes(records: list[dict], reports: list[BatchReport],
                    receipts: dict[str, dict]) -> list[RecordOutcome]:
    """One outcome per record, in file order, from the batches and the receipts.

    A record is judged by its own batch's answer where the batch carries one
    (`receipts`, merged over the whole run, is used otherwise). The answer
    is matched to records by import-recid, so records that share one within
    a batch cannot be told apart and are never called imported.
    """
    outcomes: list[RecordOutcome] = []
    for report in reports:
        batch = records[report.first - 1:report.last]
        answers = report.receipts if report.receipts is not None else receipts
        shared = Counter(_recid(record) for record in batch)
        for record in batch:
            recid = _recid(record)
            title = str(record.get("metadata", {}).get("title", ""))
            receipt = answers.get(recid) if recid else None
            errors = (receipt or {}).get("errors") or []
            url = (receipt or {}).get("record_url") or ""
            accepted = report.status_code == 201
            partly = report.status_code == 207
            if not report.sent or report.status_code is None:
                outcome = RecordOutcome(recid, title, NOT_SENT, reason=report.outcome,
                                        problems=[batch_problem(report)])
            elif errors:
                outcome = RecordOutcome(recid, title, FAILED, reason=_errors_text(errors),
                                        problems=record_problems(errors, record))
            elif (accepted or partly) and recid and shared[recid] > 1:
                outcome = RecordOutcome(
                    recid, title, FAILED,
                    reason=f"{shared[recid]} records sent together share the import-recid "
                           f"{recid!r}, so the server's answer cannot be matched to this "
                           "one; look for it on the server",
                    problems=[shared_id_problem(recid, shared[recid])],
                )
            elif (accepted or partly) and receipt and receipt.get("record_id"):
                outcome = RecordOutcome(recid, title, IMPORTED, record_url=url)
            elif accepted and not recid:
                # Nothing to match a receipt by: the batch's answer is all there is.
                outcome = RecordOutcome(recid, title, IMPORTED)
            elif accepted or partly:
                outcome = RecordOutcome(
                    recid, title, FAILED,
                    reason=f"{report.outcome} — but the server's answer has no result "
                           "for this record",
                    problems=[unanswered_problem(report, record)],
                )
            else:
                # A record the server names without an error fell with its batch.
                problem = companion_problem(report) if receipt else batch_problem(report)
                outcome = RecordOutcome(recid, title, FAILED, reason=report.outcome,
                                        problems=[problem])
            outcome.batch = report.number
            outcomes.append(outcome)
    return outcomes


def load_records(metadata_file: str | Path, reporter=None) -> list[dict]:
    """The records of a metadata file, which must be a JSON array."""
    import json

    if reporter:
        reporter.say("Debug mode on: full transcript follows (API docs: "
                     "https://mesh-research.github.io/kcworks-import-client/import_api.html)")
        reporter.say(f"Reading metadata records from {metadata_file}")
    records = json.loads(Path(metadata_file).read_text(encoding="utf-8"))
    if not isinstance(records, list):
        raise click.ClickException(
            f"{metadata_file} must contain a JSON array of records "
            "(the Import API requires an array even for one record)"
        )
    return records


def echo_skipped_at_conversion(records: list[dict],
                               echo: Callable[[str], None] = click.echo) -> None:
    """Remind the operator of the files conversion left out for their size."""
    skipped = skipped_files(records)
    if not skipped:
        return
    total = format_size(sum(int(item.get("size", 0)) for item in skipped))
    echo("")
    echo(f"FILES SKIPPED AT CONVERSION: {len(skipped)} file(s), {total}")
    for item in skipped:
        echo(
            f"  [{item['import_recid']}] {item.get('key')} "
            f"({format_size(int(item.get('size', 0)))}) — {item['title']} — "
            f"{item.get('reason', '')}"
        )
    echo("  These files are not in the import file and will not be uploaded.")
    echo("")


def finish_upload(result: UploadResult, metadata_file: str | Path, receipts, reporter,
                  batched: bool = False,
                  echo: Callable[[str], None] = click.echo) -> tuple[Path, Path | None]:
    """Write the receipts and tell the summary; where they went, and where an
    earlier run's were kept.

    A batched run has no single HTTP status; its message is the summary.
    """
    headline = result.message if batched else f"HTTP {result.status_code}: {result.message}"
    failure = result.message if batched else f"HTTP {result.status_code}"
    receipts_path = Path(receipts or default_receipts_path(metadata_file))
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
    echo(headline)
    if backup:
        echo(f"previous receipts kept → {backup}")
    echo(f"receipts → {receipts_path}")
    return receipts_path, backup


def upload_file(
    metadata_file: str | Path,
    collection_id: str,
    *,
    api_url: str,
    api_key: str | None,
    all_or_none: bool = True,
    notify_record_owners: bool = False,
    batch_size: int | None = None,
    batch_bytes: str = "1GB",
    file_cache: str = "file-cache",
    media_cache: str = "media-cache",
    held_back_dir: str = "held-back-files",
    receipts: str | Path | None = None,
    dry_run: bool = False,
    reporter=None,
    records: list[dict] | None = None,
    echo: Callable[[str], None] = click.echo,
) -> FileUpload:
    """Upload one record file into a collection through kcworks-import-client.

    Files the records name are fetched into `file_cache` and sent with them
    (media that conversion downloaded is read from `media_cache`);
    hidden files are saved under `held_back_dir` instead. Receipts are
    written (an earlier run's are kept, time-stamped). With `dry_run`
    nothing is fetched, sent or written, and the result says what would be
    sent. `records` may be passed when the caller has already read the file.
    Raises click.ClickException when the file is not an array of records.
    """
    from kcworks_import_client import ImportRequestError

    from bepress_importer import s3
    from bepress_importer.media import MediaCache
    from bepress_importer.upload_client import (
        split_batches,
        upload_batches_via_client,
        upload_collection_via_client,
    )
    from bepress_importer.upload_files import FileCache, HeldBackStore

    byte_limit = parse_size(batch_bytes)
    if records is None:
        records = load_records(metadata_file, reporter)
    metadata_file = Path(metadata_file)
    target = f"{api_url.rstrip('/')}/api/import/{collection_id}"
    blocks = [r["files"] for r in records if isinstance(r.get("files"), dict)]
    sending = sum(len(b.get("entries") or {}) for b in blocks if b.get("enabled"))
    holding = sum(len(b.get("held_back") or []) for b in blocks)
    has_files = bool(sending or holding)
    batched = batch_size is not None or has_files
    outcome = FileUpload(
        metadata_file=metadata_file, collection_id=collection_id, records=len(records),
        dry_run=dry_run, batched=batched, files=sending, held_back=holding,
        file_bytes=sum(record_bytes(record) for record in records),
    )
    echo_skipped_at_conversion(records, echo)
    counted = Counter(_recid(record) for record in records)
    outcome.duplicate_recids = sorted(r for r, n in counted.items() if r and n > 1)
    if outcome.duplicate_recids:
        echo(
            f"WARNING: {len(outcome.duplicate_recids)} import-recid(s) are carried by "
            f"more than one record of {metadata_file.name}: "
            f"{', '.join(outcome.duplicate_recids[:20])}"
            f"{' …' if len(outcome.duplicate_recids) > 20 else ''}. The server matches "
            "records by this id, so one may replace another."
        )

    if dry_run:
        outcome.batches = 1
        described = ""
        if batched:
            outcome.batches = len(
                split_batches(records, batch_size, byte_limit if has_files else None)
            )
            limits = [f"{batch_size} record(s)"] if batch_size is not None else []
            limits += [format_size(byte_limit)] if has_files else []
            described = f" in {outcome.batches} batch(es) of up to {' and '.join(limits)}"
        if has_files:
            described += (f"; {sending} file(s), {format_size(outcome.file_bytes)}, would "
                          f"be fetched and sent, {holding} held back (saved on disk, not sent)")
        if reporter:
            reporter.say("Dry run: no token needed and nothing will be POSTed. The client "
                         "library builds the request at send time; it would be given "
                         f"all_or_none={str(all_or_none).lower()} and notify_record_owners="
                         f"{str(notify_record_owners).lower()}{described}")
        outcome.success = True
        outcome.message = (f"dry run: would POST {len(records)} record(s) to {target} "
                           f"via kcworks-import-client{described}")
        echo(outcome.message)
        return outcome

    reports: list[BatchReport] = []
    if batched:
        def on_batch(report: BatchReport) -> None:
            reports.append(report)
            echo(report.describe())

        result = upload_batches_via_client(
            records,
            collection_id,
            api_key=api_key,
            batch_size=batch_size,
            api_url=api_url,
            notify_record_owners=notify_record_owners,
            all_or_none=all_or_none,
            debug=reporter,
            metadata_file=str(metadata_file),
            on_batch=on_batch,
            batch_bytes=byte_limit if has_files else None,
            cache=(
                FileCache(Path(file_cache), s3.download, MediaCache(Path(media_cache)))
                if has_files else None
            ),
            held_back=HeldBackStore(Path(held_back_dir)) if holding else None,
            collection=metadata_file.stem,
        )
        if holding:
            echo(f"held-back files → {held_back_dir} "
                 f"(matched to records in {Path(held_back_dir) / 'index.csv'})")
    else:
        started = time.monotonic()
        try:
            result = upload_collection_via_client(
                records,
                collection_id,
                api_key=api_key,
                api_url=api_url,
                notify_record_owners=notify_record_owners,
                all_or_none=all_or_none,
                debug=reporter,
                metadata_file=str(metadata_file),
            )
        except ImportRequestError as exc:
            outcome.no_response = True
            outcome.message = str(exc)
            outcome.batch_reports = [BatchReport(1, 1, 1, len(records), None, str(exc),
                                                 seconds=time.monotonic() - started)]
            outcome.outcomes = record_outcomes(records, outcome.batch_reports, {})
            return outcome
        reports.append(
            BatchReport(1, 1, 1, len(records), result.status_code, result.message,
                        receipts=dict(result.receipts), seconds=time.monotonic() - started)
        )

    outcome.batches = len(reports)
    outcome.batch_reports = reports
    outcome.status_code = result.status_code
    outcome.message = result.message
    outcome.outcomes = record_outcomes(records, reports, result.receipts)
    outcome.success = result.success and outcome.imported == len(records)
    outcome.receipts_path, outcome.receipts_backup = finish_upload(
        result, metadata_file, receipts, reporter, batched=batched, echo=echo
    )
    return outcome
