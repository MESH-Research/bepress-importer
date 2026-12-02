"""Why a record did not get in, said so that it can be acted on.

The server's answers are terse and of several shapes. Each is turned into a
Problem: a cause that records can be grouped by, explained once, and what is
particular to the one record.
"""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass, replace

from bepress_importer.upload_client import BatchReport


@dataclass(frozen=True)
class Problem:
    """One reason a record was not imported."""

    # The same for every record that failed for the same cause.
    key: str
    # The cause in a few words.
    title: str
    # The cause explained in full; it does not depend on the record.
    why: str
    # What is particular to this record: the value, the file, the other record.
    detail: str = ""
    # The fate of a whole batch rather than a fault found in this record.
    whole_batch: bool = False
    # The upload did not learn what became of the record: the server may have it.
    look_on_server: bool = False


# Statuses that come from the gateway in front of KC Works, not from KC Works.
GATEWAY_STATUSES = (502, 503, 504)

# What the upload does about a record whose fate it did not learn.
_SEARCHED = (
    "When an upload does not learn what became of a record, it searches the server "
    "for it afterwards. A record it finds there, changed since the upload began and "
    "with all the files that were sent, is counted as imported and is not in this "
    "list. The records listed here were not found, or could not be looked for: what "
    "the search came to is said beside each. Those that are not there need sending "
    "again."
)

_DELETED = re.compile(r"\(id=([^)\s]+)\).*?removal date:\s*(\d{4}-\d{2}-\d{2})", re.DOTALL)


def _one_line(text: object, limit: int = 300) -> str:
    """Text on one line, cut to `limit` characters."""
    line = " ".join(str(text).split())
    return line if len(line) <= limit else f"{line[:limit].rstrip()}…"


def _quoted(said: str) -> str:
    """What the server said, in quotation marks, closing the sentence it is in."""
    return f"“{said}”" + ("" if said.endswith((".", "!", "?")) else ".")


def _value_at(record: dict, field: str) -> tuple[bool, object]:
    """Whether the record has something at a dotted field path, and what."""
    value: object = record
    for part in field.split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return False, None
    return True, value


def _invalid_field(field: str, messages: list[str], record: dict) -> Problem:
    said = "; ".join(messages)
    found, value = _value_at(record, field) if field else (False, None)
    if not field:
        detail = ""
    elif not found or value in ("", None, [], {}):
        detail = f"The record sent nothing in `{field}`."
    else:
        shown = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        # A long value says how long: a limit on length is a common cause.
        length = f" ({len(shown)} characters)" if len(shown) > 100 else ""
        detail = f"Value sent in `{field}`{length}: “{_one_line(shown)}”"
    # The same fault at another place in a list is the same fault.
    place = re.sub(r"\.\d+(?=\.|$)", ".N", field) if field else "the record"
    return Problem(
        key=f"invalid:{place}:{said}",
        title=f"KC Works rejected the value of `{place}`: {said}",
        why=(
            "KC Works checks every record against its metadata rules before it creates "
            f"it, and these records failed the check on `{place}`"
            + (" (N stands for the position in a list)" if ".N" in place else "")
            + f" with the message {_quoted(said)} A record that fails "
            "is not created at all, and nothing of it, files included, is on the server. "
            "The value each record sent is shown beside it in the list below. It has to "
            "be put right in the source spreadsheet, or in the way the profile maps that "
            "column, before the record is converted and sent again."
        ),
        detail=detail,
    )


def _file_problems(failures: dict, record: dict) -> list[Problem]:
    """One problem for each thing the server said about the record's files."""
    entries = list((record.get("files") or {}).get("entries") or {})
    grouped: dict[str, list[str]] = {}
    for name, result in failures.items():
        messages = result.get("messages") if isinstance(result, dict) else None
        said = "; ".join(str(m) for m in messages or []) or _one_line(result)
        grouped.setdefault(said.replace(name, "…"), []).append(name)
    problems = []
    for said, names in grouped.items():
        details = []
        for name in names:
            if name in entries or not entries:
                details.append(f"File `{name}`.")
                continue
            close = difflib.get_close_matches(name, entries, n=1, cutoff=0.6)
            details.append(
                f"The server looked for `{name}`; the record calls the file `{close[0]}`."
                if close else
                f"The server looked for `{name}`, which is not a file of the record "
                f"(its files: {', '.join(f'`{entry}`' for entry in entries)})."
            )
        missing = "not found in list of files" in said
        problems.append(Problem(
            key=f"file:{said}",
            title=(
                "A file was not found among those sent, under the name the server "
                "looked for" if missing else f"A file could not be uploaded: {said}"
            ),
            why=(
                "The server went through the files the record names and, for the file "
                f"shown beside each record, answered {_quoted(said)} Because one of its files "
                "failed, the whole record was refused: neither the record nor any of its "
                "other files is on the server. " + (
                    "Compare the two names given for each record. Where they differ, the "
                    "server has rewritten the name before looking for it (accented "
                    "letters lose their accents, a run of dots becomes one dot), while "
                    "the file itself travelled under the name in the record, so the two "
                    "no longer match. Giving the file a plain name (unaccented letters, "
                    "a single dot before the extension) in the record and sending it "
                    "again is the likely way round this."
                    if missing else
                    "The file was named in the record but the server ended up with no "
                    "content for it. Check that the file is in the file cache and is "
                    "what the record says it is, then send the record again."
                )
            ),
            detail=" ".join(details),
        ))
    return problems


def _deleted_record(message: object) -> Problem:
    match = _DELETED.search(str(message))
    return Problem(
        key="deleted-record",
        title="A deleted record with the same import-recid is in the way",
        why=(
            "KC Works matches an incoming record to what it already holds by its "
            "import-recid. For each of these it found a record with that id which has "
            "since been deleted (most likely by an earlier import that was removed "
            "afterwards). It will neither bring a deleted record back by itself nor "
            "create a second record with the same id, so it refused the new one. The "
            "deleted record is named beside each record below. Each has to be restored "
            "on the server (if the import is meant to update it) or removed for good "
            "with a hard delete, and then these records sent again."
        ),
        detail=(
            f"The deleted record is `{match.group(1)}`, removed on {match.group(2)}."
            if match else f"The server said: “{_one_line(message, 500)}”"
        ),
    )


def _other_error(kind: str, payload: object) -> Problem:
    said = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return Problem(
        key=f"other:{kind}",
        title=f"The server refused the record: {kind}" if kind else
              "The server refused the record",
        why=(
            "The server listed these records among those it did not import and gave "
            + (f"an error of the kind `{kind}`" if kind else "its reason as plain text")
            + ", which this report has no fuller explanation for. What the server said "
            "of each record is given beside it below, word for word. The records were "
            "not created."
        ),
        detail=f"The server said: “{_one_line(said, 500)}”",
    )


def record_problems(errors: list, record: dict) -> list[Problem]:
    """The problems behind the errors the server listed for one record."""
    problems: list[Problem] = []
    for error in errors:
        if not isinstance(error, dict):
            problems.append(_other_error("", str(error)))
            continue
        if "field" in error and ("message" in error or "messages" in error):
            error = {"validation_error": [error]}
        for kind, payload in error.items():
            if kind == "validation_error" and isinstance(payload, list):
                for item in payload:
                    if not isinstance(item, dict):
                        problems.append(_other_error(kind, item))
                        continue
                    messages = item.get("messages") or item.get("message") or []
                    if not isinstance(messages, list):
                        messages = [messages]
                    problems.append(_invalid_field(
                        str(item.get("field") or ""), [str(m) for m in messages], record
                    ))
            elif kind == "file_upload_error" and isinstance(payload, dict):
                failures = payload.get("file upload failures", payload)
                problems += _file_problems(failures if isinstance(failures, dict) else {},
                                           record) or [_other_error(kind, payload)]
            elif kind == "deleted_record_error":
                problems.append(_deleted_record(payload))
            else:
                problems.append(_other_error(kind, payload))
    return problems


def batch_problem(report: BatchReport) -> Problem:
    """The problem of a record whose whole batch was not imported: it was
    refused, got an answer from the gateway only, got no answer, or was not sent."""
    if not report.sent:
        return Problem(
            key=f"not-sent:{report.message}",
            title="The batch was never sent",
            why=(
                "Before a batch is sent, every file its records name is fetched and "
                "made ready. That failed for at least one file, so the request was not "
                f"made at all: {_one_line(report.message, 500)}. Nothing reached the "
                "server, and every record of the batch is waiting, not only the one "
                "whose file was the trouble. Once the file can be fetched, send the "
                "batch again."
            ),
            whole_batch=True,
        )
    if report.status_code is None:
        return Problem(
            key="no-response",
            title="No answer came back from the server",
            why=(
                "The request was sent, but the connection ended or timed out before "
                "any answer arrived. That says nothing about what the server did with "
                "the records: it may have imported all of them, some, or none. "
                + _SEARCHED
            ),
            detail=f"What happened to the request: {_one_line(report.message, 300)}",
            whole_batch=True,
            look_on_server=True,
        )
    if report.status_code in GATEWAY_STATUSES:
        return Problem(
            key=f"gateway:{report.status_code}",
            title=f"The gateway answered HTTP {report.status_code} in place of KC Works",
            why=(
                f"HTTP {report.status_code} is not an answer from KC Works. It comes "
                "from the web server (nginx) that stands in front of it, and means KC "
                "Works stopped answering, or took too long, while it was still working "
                "on the request. No word came back about any record, though KC Works "
                "may have created some of them before it failed, the earlier records "
                "of the batch first. " + _SEARCHED + " Each such request is in this "
                "report's table of gateway errors."
            ),
            whole_batch=True,
            look_on_server=True,
        )
    said = _one_line(report.message, 500)
    return Problem(
        key=f"refused:{report.status_code}:{report.message}",
        title=f"The whole request was refused (HTTP {report.status_code})",
        why=(
            f"KC Works answered the request as a whole with HTTP {report.status_code} "
            f"and the message {_quoted(said)} It did not go through the records one by one, "
            "so nothing of that request was imported: every record that travelled in "
            "it is counted here, although the cause is most likely one record, or one "
            "file, among them. What the message complains of has to be found and put "
            "right (or that record left out), and the batch sent again."
        ),
        whole_batch=True,
    )


def companion_problem(report: BatchReport) -> Problem:
    """The problem of a record with no fault listed, refused with its batch."""
    return Problem(
        key="companion",
        title="Refused along with its batch, with no fault of its own listed",
        why=(
            f"The server refused the batch these records travelled in (HTTP "
            f"{report.status_code}) and listed them among the records it did not "
            "import, but gave no error for them. That is what happens when a batch is "
            "sent all-or-none and another record of it is at fault: none of the batch "
            "goes in. The records at fault are listed under their own causes in this "
            "report. Once those are put right (or the batch is sent with all-or-none "
            "off), these should go in as they are."
        ),
        whole_batch=True,
    )


def unanswered_problem(report: BatchReport, record: dict) -> Problem:
    """The problem of a record that an accepted batch's answer leaves out."""
    embargo = (record.get("access") or {}).get("embargo") or {}
    embargoed = bool(embargo.get("active"))
    why = (
        f"The server accepted the batch (HTTP {report.status_code}), but its answer "
        "lists these records neither among those it imported nor among those it "
        "refused. " + _SEARCHED
    )
    if embargoed:
        # Seen on staging in December 2026: every embargoed record, and no other,
        # was left out of the answer and was not to be found on the server.
        why += (
            " Every record in this group carries an active embargo, and the server "
            "has been seen to leave out exactly the embargoed records of a batch "
            "without creating them or saying why. (An embargoed record may also be "
            "hidden from a search made without the right to see it.) The embargo, as "
            "it is sent (an "
            "`access.embargo` with no `access.record` or `access.files` setting beside "
            "it), is the most likely cause."
        )
    return Problem(
        key="unanswered:embargoed" if embargoed else "unanswered",
        title=(
            "Left out of the server's answer: embargoed records" if embargoed
            else "Left out of the server's answer"
        ),
        why=why,
        detail=f"Embargoed until {embargo.get('until')}." if embargoed else "",
        look_on_server=True,
    )


def shared_id_problem(recid: str, count: int) -> Problem:
    """The problem of a record that shares its import-recid within its batch."""
    return Problem(
        key="shared-id",
        title="Several records in one batch share an import-recid",
        why=(
            "The server's answer says what became of each record by its import-recid. "
            "When more than one record of a batch carries the same id, the answer "
            "cannot be matched to any one of them, and the server may have let one "
            "replace another. None of them is counted as imported. Look on the server "
            "for what is there under that id, and give the records ids of their own."
        ),
        detail=f"{count} records of the batch carry the import-recid `{recid}`.",
    )


def with_note(problem: Problem, note: str) -> Problem:
    """The problem with something more said of this record."""
    return replace(problem, detail=f"{problem.detail} {note}".strip())


def found_older_problem(record_id: str, record_url: str, changed: str) -> Problem:
    """The problem of a record that is on the server, but from before this upload."""
    return Problem(
        key="found-older",
        title="On the server already, but not changed by this upload",
        why=(
            "The upload did not learn what became of these records (their batch got a "
            "gateway error or no answer, or the server's answer left them out), so it "
            "searched the server for each. A record with the same import-recid is "
            "there, but the server last changed it before this upload began. It is "
            "therefore the work of an earlier import, and nothing shows that what was "
            "sent this time was applied to it, so these are counted as not imported. "
            "If the record already there is what is wanted, nothing more needs doing; "
            "otherwise send these again."
        ),
        detail=f"On the server as `{record_id}` ({record_url}), last changed {changed}.",
    )


def found_incomplete_problem(record_id: str, record_url: str, files: str) -> Problem:
    """The problem of a record that is on the server without all its files."""
    return Problem(
        key="found-incomplete",
        title="On the server, but without all of its files",
        why=(
            "The upload did not learn what became of these records, so it searched the "
            "server for each. The record was created by this upload, but the server "
            "does not show all the files that were sent with it: most likely the "
            "server failed while it was still storing them. A record without its files "
            "is not counted as imported. Each needs its files adding on the server, or "
            "removing there and sending again."
        ),
        detail=f"On the server as `{record_id}` ({record_url}): {files}.",
    )
