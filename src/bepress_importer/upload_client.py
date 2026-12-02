"""Upload finished KC Works JSON through MESH's kcworks-import-client library.

An alternative to `upload.py`, which builds the request itself. Both reach
the same streamlined Import API route (POST /api/import/<collection-id>).
The bearer token is never logged.
"""

from __future__ import annotations

import mimetypes
import time
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

import requests
from kcworks_import_client import ImportClient, ImportRequestError
from requests_toolbelt import MultipartEncoder

from bepress_importer.layout import payload_path
from bepress_importer.s3 import S3Unavailable
from bepress_importer.upload import DEFAULT_API_URL, UploadResult, response_receipts
from bepress_importer.upload_files import (
    FileCache,
    FileFetchError,
    HeldBackStore,
    batch_files,
    for_sending,
    record_bytes,
)

TIMEOUT_SECONDS = 600


class MultipartSession(requests.Session):
    """A session that sends form fields as multipart even with no files.

    The Import API only parses multipart/form-data, but our records carry no
    files, and with an empty file list the client library's request goes out
    form-urlencoded. Here the library's own fields travel as multipart parts
    instead. The library sets no timeout, so one is applied too. The last
    form and response are kept for the debug transcript.
    """

    def __init__(self) -> None:
        super().__init__()
        self.last_form: dict[str, str] = {}
        self.last_response: requests.Response | None = None

    def post(self, url, data=None, json=None, **kwargs):
        if isinstance(data, Mapping):
            self.last_form = dict(data)
            fields = [
                (name, (None, value, "application/json") if name == "metadata" else value)
                for name, value in data.items()
            ]
            if kwargs.get("files"):
                # With files the body is streamed from disk: requests would
                # otherwise read every file into memory to build it.
                encoder = MultipartEncoder(fields=fields + list(kwargs.pop("files")))
                kwargs["headers"] = {
                    **(kwargs.get("headers") or {}), "Content-Type": encoder.content_type
                }
                data = encoder
            else:
                kwargs["files"] = {
                    name: value if isinstance(value, tuple) else (None, value)
                    for name, value in fields
                }
                data = None
        kwargs.setdefault("timeout", TIMEOUT_SECONDS)
        self.last_response = super().post(url, data=data, json=json, **kwargs)
        return self.last_response


def make_session() -> MultipartSession:
    """The session handed to the client library."""
    return MultipartSession()


@dataclass
class BatchReport:
    """What happened to one batch of a batched upload."""

    number: int
    total: int
    # 1-based positions of the batch's first and last record in the input file.
    first: int
    last: int
    # None when no response was received at all.
    status_code: int | None
    message: str
    # False when the batch was held back before any request was made.
    sent: bool = True
    # The server's answer for this batch's records alone, by import-recid.
    receipts: dict | None = None
    # The files sent with the batch, and their size together.
    files: int = 0
    file_bytes: int = 0
    # How long the request took; None when none was made.
    seconds: float | None = None

    @property
    def success(self) -> bool:
        return self.status_code == 201

    @property
    def outcome(self) -> str:
        if not self.sent:
            return f"NOT SENT: {self.message}"
        if self.status_code is None:
            return f"no response: {self.message}"
        return f"HTTP {self.status_code}: {self.message}"

    def describe(self) -> str:
        """One line for the progress log."""
        span = f"records {self.first}-{self.last}" if self.last >= self.first else "no records"
        return f"batch {self.number}/{self.total} ({span}): {self.outcome}"


def split_batches(
    records: list[dict], batch_size: int | None, batch_bytes: int | None = None
) -> list[list[dict]]:
    """The records in file order, cut into batches.

    A batch closes before it would hold more than `batch_size` records or
    more than `batch_bytes` of files; a record whose files alone exceed
    `batch_bytes` travels by itself. Either limit may be None. An empty list
    is still one (empty) batch, so the server answers for it as it would for
    an unbatched upload.
    """
    if batch_size is not None and batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    batches: list[list[dict]] = []
    current: list[dict] = []
    held = 0
    for record in records:
        size = record_bytes(record)
        full = batch_size is not None and len(current) >= batch_size
        heavy = batch_bytes is not None and held + size > batch_bytes
        if current and (full or heavy):
            batches.append(current)
            current, held = [], 0
        current.append(record)
        held += size
    batches.append(current)
    return batches


def upload_batches_via_client(
    records: list[dict],
    collection_id: str,
    api_key: str,
    batch_size: int | None,
    api_url: str = DEFAULT_API_URL,
    notify_record_owners: bool = False,
    all_or_none: bool = True,
    session: requests.Session | None = None,
    debug=None,
    metadata_file: str | None = None,
    on_batch: Callable[[BatchReport], None] | None = None,
    batch_bytes: int | None = None,
    cache: FileCache | None = None,
    held_back: HeldBackStore | None = None,
    collection: str | None = None,
) -> UploadResult:
    """POST one collection's records a batch at a time, in file order.

    Batches are cut by `batch_size` records and `batch_bytes` of files (see
    split_batches). With a `cache`, each batch's files are fetched into it
    and sent with the records; with a `held_back` store, the batch's hidden
    files are saved under `collection` and indexed against the records KC
    Works creates. A batch whose files cannot be fetched is not sent.

    Each batch is its own request, so `all_or_none` holds within a batch, not
    across the file. Every batch is sent whatever happened to the ones before
    it, so one run collects the errors of every batch that fails.

    Returns one result for the whole run: receipts merged from every batch
    that got a response, success only if every batch returned 201, a message
    summarising the run, and the status of the first batch that was not a
    plain success (0 if that batch got no response). `on_batch` is called
    with a BatchReport as each batch finishes. With `debug` and
    `metadata_file`, each batch saves its own curl replay payload.
    """
    session = session or make_session()
    batches = split_batches(records, batch_size, batch_bytes)
    width = len(str(len(batches)))
    receipts: dict[str, dict] = {}
    reports: list[BatchReport] = []
    sent = 0
    for number, batch in enumerate(batches, start=1):
        first, sent = sent + 1, sent + len(batch)
        if debug:
            debug.say(f"Batch {number} of {len(batches)}: {len(batch)} record(s), "
                      f"up to record {sent} of {len(records)}")
        payload_file = None
        if metadata_file:
            payload_file = str(payload_path(metadata_file, batch=number, width=width))
        files = None
        started = None
        try:
            try:
                files = batch_files(batch, cache) if cache else None
                if cache and held_back:
                    for record in batch:
                        held_back.keep(collection or "", record, cache)
            except (OSError, KeyError, TypeError, ValueError) as exc:
                # A full disk, an unwritable directory, a file entry with no
                # source or size: the batch cannot be made ready, and the
                # run must still reach its other batches and its receipts.
                raise FileFetchError(f"{type(exc).__name__}: {exc}") from exc
            started = time.monotonic()
            result = upload_collection_via_client(
                batch,
                collection_id,
                api_key=api_key,
                api_url=api_url,
                notify_record_owners=notify_record_owners,
                all_or_none=all_or_none,
                session=session,
                debug=debug,
                metadata_file=metadata_file,
                payload_file=payload_file,
                files=files,
            )
        except (FileFetchError, S3Unavailable) as exc:
            report = BatchReport(
                number, len(batches), first, sent, None,
                f"its files could not be made ready: {exc}", sent=False,
            )
        except ImportRequestError as exc:
            report = BatchReport(number, len(batches), first, sent, None, str(exc))
        else:
            receipts.update(result.receipts)
            if held_back:
                held_back.note_receipts(result.receipts)
            report = BatchReport(
                number, len(batches), first, sent, result.status_code, result.message,
                receipts=dict(result.receipts),
            )
        if started is not None:
            report.seconds = time.monotonic() - started
            report.files = len(files or [])
            report.file_bytes = sum(path.stat().st_size for _, path in files or [])
        if held_back:
            held_back.write_index()
        reports.append(report)
        if on_batch:
            on_batch(report)

    troubled = next((report for report in reports if not report.success), None)
    return UploadResult(
        status_code=201 if troubled is None else troubled.status_code or 0,
        success=troubled is None,
        message=_summarise(reports, len(records)),
        receipts=receipts,
    )


def _summarise(reports: list[BatchReport], record_count: int) -> str:
    imported = sum(1 for report in reports if report.success)
    parts = [f"{imported} of {len(reports)} batch(es) imported"]
    partly = [report for report in reports if report.status_code == 207]
    if partly:
        parts.append(f"{len(partly)} partly imported "
                     f"(batch {_ranges(report.number for report in partly)})")
    failed = [report for report in reports if report.status_code not in (201, 207)]
    if failed:
        records = sum(report.last - report.first + 1 for report in failed)
        parts.append(f"{len(failed)} failed (batch {_ranges(r.number for r in failed)}, "
                     f"{records} of {record_count} record(s); first: {failed[0].outcome})")
    return "; ".join(parts)


def _ranges(numbers) -> str:
    """Batch numbers with runs collapsed: 1, 2, 3, 7 -> "1-3, 7"."""
    runs: list[list[int]] = []
    for number in numbers:
        if runs and number == runs[-1][1] + 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


def upload_collection_via_client(
    records: list[dict],
    collection_id: str,
    api_key: str,
    api_url: str = DEFAULT_API_URL,
    notify_record_owners: bool = False,
    all_or_none: bool = True,
    session: requests.Session | None = None,
    debug=None,
    metadata_file: str | None = None,
    payload_file: str | None = None,
    files: list[tuple[str, Path]] | None = None,
) -> UploadResult:
    """POST one collection's records via kcworks-import-client.

    `files` are (key, local path) pairs sent with the records, each under
    its key. The records go out without this tool's own fields (the S3
    source of each file, and the held-back and skipped lists).

    Returns the same result shape as `upload.upload_collection`. Raises the
    library's ImportRequestError when no response was received. With a
    DebugReporter in `debug`, dumps the request the library sent and the
    server's response; given `metadata_file` too, it also saves a curl replay
    payload next to that file (or at `payload_file`, when given).
    """
    session = session or make_session()
    # base_url is always passed, so the library never applies its own reading
    # of KCWORKS_IMPORT_API_URL (which would also switch TLS verification off).
    client = ImportClient(
        api_key, base_url=f"{api_url.rstrip('/')}/api/import", session=session
    )
    if debug:
        debug.say(f"Submitting {len(records)} record(s) through kcworks-import-client "
                  f"to {client.import_url(collection_id)}")
        debug.say(f"POSTing now; large imports can take a while (timeout {TIMEOUT_SECONDS}s)...")
    with ExitStack() as opened:
        result = client.import_works(
            collection_id,
            for_sending(records),
            files=[
                (
                    key,
                    opened.enter_context(open(path, "rb")),
                    mimetypes.guess_type(key)[0] or "application/octet-stream",
                )
                for key, path in files or []
            ],
            notify_owners=notify_record_owners,
            all_or_none=all_or_none,
        )
    response = getattr(session, "last_response", None)
    if debug and response is not None:
        debug.say("Request as the client library sent it:")
        debug.show_request(
            response.request.method,
            response.request.url,
            dict(response.request.headers),
            getattr(session, "last_form", {}),
        )
        if metadata_file:
            debug.show_replay(
                response.request.url, getattr(session, "last_form", {}),
                metadata_file=metadata_file, payload_file=payload_file,
            )
        debug.say("Server replied; full response follows:")
        debug.show_response(response)

    # Read from the body itself: the library's own `data` looks for a key the
    # server does not send, so it never holds the records that were imported.
    receipts = response_receipts(result.body)
    if debug:
        debug.say(f"Parsed {len(receipts)} per-record receipt(s) from the response's "
                  "imported_records/errors arrays")
    message = result.message
    if not message and isinstance(result.body, str):
        message = result.body[:500]
    return UploadResult(
        status_code=result.status_code,
        success=result.status_code == 201,
        message=message,
        receipts=receipts,
    )
