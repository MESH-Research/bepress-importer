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
from datetime import UTC, datetime, timedelta
from pathlib import Path

import click

from bepress_importer.layout import receipts_path as default_receipts_path
from bepress_importer.record_files import format_size, parse_size
from bepress_importer.serialize import backup_existing, write_json
from bepress_importer.server_check import LookupFailed, ServerRecord, find_records
from bepress_importer.upload import UploadResult
from bepress_importer.upload_client import BatchReport
from bepress_importer.upload_files import record_bytes, skipped_files
from bepress_importer.upload_problems import (
    Problem,
    batch_problem,
    companion_problem,
    found_incomplete_problem,
    found_older_problem,
    record_problems,
    shared_id_problem,
    unanswered_problem,
    with_note,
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
    # The server was searched for it after the upload, its fate being unknown.
    looked_for: bool = False
    # It is imported on the strength of that search, not of the server's answer.
    found_on_server: bool = False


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


# How far the server's clock and this one may disagree about "since the upload began".
CLOCK_SLACK = timedelta(minutes=5)


def _not_as_sent(there: ServerRecord, record: dict, started: datetime) -> Problem | None:
    """Why a record found on the server does not count as imported by this
    upload; None when it does."""
    if there.updated is None or there.updated < started - CLOCK_SLACK:
        changed = f"{there.updated:%Y-%m-%d %H:%M} UTC" if there.updated else "at a time unknown"
        return found_older_problem(there.record_id, there.record_url, changed)
    block = record.get("files") if isinstance(record.get("files"), dict) else {}
    entries = (block.get("entries") or {}) if block.get("enabled") else {}
    if not entries:
        return None
    sizes = [entry.get("size") for entry in entries.values()]
    sent_bytes = sum(sizes) if all(isinstance(size, int) for size in sizes) else None
    if there.files is None:
        files = f"the server does not show its files ({len(entries)} were sent)"
    elif there.files != len(entries):
        files = f"it has {there.files} of the {len(entries)} file(s) that were sent"
    elif None not in (sent_bytes, there.file_bytes) and there.file_bytes != sent_bytes:
        files = (f"its files come to {format_size(there.file_bytes)}, where "
                 f"{format_size(sent_bytes)} were sent")
    else:
        return None
    return found_incomplete_problem(there.record_id, there.record_url, files)


def look_on_server(upload: FileUpload, records: list[dict], receipts: dict[str, dict],
                   api_url: str, api_key: str | None, started: datetime,
                   session=None) -> dict[str, dict]:
    """Search the server for the records whose fate the upload did not learn.

    A record found there, changed since `started` and with the files that
    were sent, becomes imported, and a receipt for it is added to `receipts`
    and returned. Every other record says what the search came to.
    """
    counted = Counter(_recid(record) for record in records)
    doubtful = [
        (outcome, record) for outcome, record in zip(upload.outcomes, records, strict=True)
        if outcome.state != IMPORTED and outcome.problems
        and outcome.problems[0].look_on_server
        # Records that share an id cannot be told apart on the server either.
        and outcome.import_recid and counted[outcome.import_recid] == 1
    ]
    if not doubtful:
        return {}
    try:
        on_server = find_records([outcome.import_recid for outcome, _ in doubtful],
                                 api_url, upload.collection_id, api_key, session=session)
    except LookupFailed as exc:
        for outcome, _ in doubtful:
            outcome.problems[0] = with_note(
                outcome.problems[0],
                f"The server could not be searched for it afterwards ({exc}), so "
                "whether it is there is not known.",
            )
        return {}
    confirmed: dict[str, dict] = {}
    for outcome, record in doubtful:
        outcome.looked_for = True
        there = on_server.get(outcome.import_recid)
        if there is None:
            outcome.problems[0] = with_note(
                outcome.problems[0], "Searched for on the server afterwards: it is not there."
            )
            continue
        problem = _not_as_sent(there, record, started)
        if problem is not None:
            outcome.problems.insert(0, problem)
            continue
        outcome.state, outcome.reason, outcome.problems = IMPORTED, "", []
        outcome.record_url, outcome.found_on_server = there.record_url, True
        confirmed[outcome.import_recid] = {
            "record_id": there.record_id, "record_url": there.record_url, "errors": [],
            "found_by_search": True,
        }
    receipts.update(confirmed)
    return confirmed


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
        make_session,
        split_batches,
        upload_batches_via_client,
        upload_collection_via_client,
    )
    from bepress_importer.upload_files import FileCache, HeldBackStore

    began = datetime.now(UTC)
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

    def search(receipts: dict[str, dict]) -> dict[str, dict]:
        found = look_on_server(outcome, records, receipts, api_url, api_key, began,
                               session=make_session())
        if found:
            echo(f"found on the server after the upload, and counted as imported: "
                 f"{len(found)} record(s) whose batch got no answer of its own")
        return found

    reports: list[BatchReport] = []
    store = HeldBackStore(Path(held_back_dir)) if holding else None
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
            held_back=store,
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
            search({})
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
    found = search(result.receipts)
    if found and store:
        store.note_receipts(found)
        store.write_index()
    # An upload whose batches were not all answered for is still a success
    # when every record turned out to be on the server.
    outcome.success = (result.success or bool(found)) and outcome.imported == len(records)
    outcome.receipts_path, outcome.receipts_backup = finish_upload(
        result, metadata_file, receipts, reporter, batched=batched, echo=echo
    )
    return outcome
