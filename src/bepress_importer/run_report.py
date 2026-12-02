"""The report of an import run, for reading: REPORT-<date>.md in the run's logs.

Short tables first (what went in, what is left to fix and why, where the
gateway failed), then every record that did not get in, grouped by cause.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from bepress_importer.record_files import format_size
from bepress_importer.serialize import backup_existing
from bepress_importer.upload_client import BatchReport
from bepress_importer.upload_problems import GATEWAY_STATUSES, Problem
from bepress_importer.upload_run import IMPORTED, RecordOutcome

if TYPE_CHECKING:
    from bepress_importer.pipeline import RunReport


@dataclass
class Totals:
    """One collection's line of the summary table."""

    slug: str
    converted: int = 0
    not_converted: int = 0
    imported: int = 0
    not_imported: int = 0


@dataclass
class Place:
    """Where records failed for one cause: a file, or one batch of it."""

    collection: str
    file: str
    count: int
    # The batch, when the cause is the fate of a whole batch.
    batch: BatchReport | None = None
    outcomes: list[RecordOutcome] = field(default_factory=list)


@dataclass
class Cause:
    """One cause and every record it kept out."""

    problem: Problem
    places: list[Place] = field(default_factory=list)

    @property
    def count(self) -> int:
        return sum(place.count for place in self.places)


@dataclass
class TroubledBatch:
    """A batch that got no answer from KC Works itself."""

    collection: str
    file: str
    batch: BatchReport
    # How many of its records the server was searched for afterwards, and how
    # many of those are counted as imported on the strength of the search.
    looked_for: int = 0
    found: int = 0


def _day(stamp: str) -> date:
    return date(int(stamp[:4]), int(stamp[4:6]), int(stamp[6:8]))


def report_path(logs: Path, stamp: str) -> Path:
    """Where the report of the run stamped `stamp` (YYYYMMDD-HHMMSS) goes."""
    return Path(logs) / f"REPORT-{_day(stamp):%Y-%m-%d}.md"


def collection_totals(report: RunReport) -> list[Totals]:
    """The summary table: one line for each collection of the manifest."""
    return [
        Totals(
            slug=entry.spec.slug,
            converted=entry.conversion.records if entry.conversion else 0,
            not_converted=len(entry.conversion.dropped) if entry.conversion else 0,
            imported=sum(upload.imported for upload in entry.uploads),
            not_imported=sum(upload.failed + upload.not_sent for upload in entry.uploads),
        )
        for entry in report.collections
    ]


def _main_problem(outcome: RecordOutcome) -> Problem:
    if outcome.problems:
        return outcome.problems[0]
    return Problem(
        key=f"unexplained:{outcome.reason}",
        title="Not imported",
        why=f"The upload gave this as the reason and no more: “{outcome.reason}”",
    )


def causes(report: RunReport) -> list[Cause]:
    """Every cause that kept a record out, the one that kept out most first.

    A record with several problems is counted under its first.
    """
    found: dict[str, Cause] = {}
    places: dict[tuple, Place] = {}
    for entry in report.collections:
        for upload in entry.uploads:
            batches = {batch.number: batch for batch in upload.batch_reports}
            for outcome in upload.outcomes:
                if outcome.state == IMPORTED:
                    continue
                problem = _main_problem(outcome)
                cause = found.setdefault(problem.key, Cause(problem=problem))
                batch = batches.get(outcome.batch) if problem.whole_batch else None
                where = (problem.key, entry.spec.slug, upload.metadata_file.name,
                         batch.number if batch else None)
                if where not in places:
                    places[where] = Place(entry.spec.slug, upload.metadata_file.name, 0, batch)
                    cause.places.append(places[where])
                places[where].count += 1
                places[where].outcomes.append(outcome)
    return sorted(found.values(), key=lambda cause: -cause.count)


def troubled_batches(report: RunReport) -> list[TroubledBatch]:
    """The batches answered by the gateway alone (HTTP 502, 503, 504) or not at all."""
    return [
        TroubledBatch(
            entry.spec.slug, upload.metadata_file.name, batch,
            looked_for=sum(1 for o in upload.outcomes
                           if o.batch == batch.number and o.looked_for),
            found=sum(1 for o in upload.outcomes
                      if o.batch == batch.number and o.found_on_server),
        )
        for entry in report.collections
        for upload in entry.uploads
        for batch in upload.batch_reports
        if batch.sent and (batch.status_code is None or batch.status_code in GATEWAY_STATUSES)
    ]


def found_afterwards(report: RunReport) -> list[tuple[str, str, RecordOutcome]]:
    """The records counted as imported because the server was searched and has
    them, with the collection and file of each."""
    return [
        (entry.spec.slug, upload.metadata_file.name, outcome)
        for entry in report.collections
        for upload in entry.uploads
        for outcome in upload.outcomes
        if outcome.found_on_server
    ]


def _line(text: object) -> str:
    return " ".join(str(text).split())


def _cell(text: object) -> str:
    """Text that stays inside one cell of a Markdown table."""
    return _line(text).replace("|", "\\|")


def _table(header: list[str], rows: list[list[str]], numeric: tuple[int, ...] = ()) -> list[str]:
    rule = ["---:" if index in numeric else "---" for index in range(len(header))]
    return [
        "| " + " | ".join(_cell(cell) for cell in row) + " |"
        for row in [header, rule, *rows]
    ] + [""]


def _took(seconds: float | None) -> str:
    if seconds is None:
        return "not known"
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes} min {rest} s" if minutes else f"{rest} s"


def _span(batch: BatchReport) -> str:
    return f"{batch.first}–{batch.last}" if batch.last > batch.first else str(batch.first)


def _where(place: Place) -> str:
    text = f"`{place.collection}/{place.file}`"
    if place.batch:
        text += f", batch {place.batch.number} of {place.batch.total} (records {_span(place.batch)})"
    return text


def _records(count: int) -> str:
    return f"{count} record{'' if count == 1 else 's'}"


def _sentence(text: str) -> str:
    return text if text.endswith((".", "?", "!")) else f"{text}."


def _answer(batch: BatchReport) -> str:
    if batch.status_code is None:
        return f"no answer: {_line(batch.message)[:160]}"
    said = _line(re.sub(r"<[^>]+>", " ", batch.message))[:160]
    return f"HTTP {batch.status_code}" + (f": {said}" if said else "")


def _record_lines(outcome: RecordOutcome) -> list[str]:
    first, *others = outcome.problems or [_main_problem(outcome)]
    title = _line(outcome.title) or "(no title)"
    lines = [f"- **[{outcome.import_recid or 'no import-recid'}]** {title}"
             + (f" — {first.detail}" if first.detail else "")]
    lines += [f"    - Also: {_sentence(other.title)} {other.detail}".rstrip() for other in others]
    return lines


def render_report(report: RunReport, manifest_name: str, api_url: str, stamp: str) -> str:
    """The report as Markdown."""
    totals = collection_totals(report)
    found = causes(report)
    troubled = troubled_batches(report)
    converted = sum(t.converted for t in totals)
    imported = sum(t.imported for t in totals)
    left = sum(t.not_imported for t in totals)
    dropped = sum(t.not_converted for t in totals)
    day = _day(stamp)

    out = [f"# Import report: {manifest_name}, {day.day} {day:%B %Y}", ""]
    out += [
        f"- Server: {api_url}",
        f"- Records converted: {converted}; imported: {imported}; not imported: {left}"
        + (f"; rows not converted: {dropped}" if dropped else ""),
        f"- Run log: `{report.log_path}`",
        f"- Failures as a spreadsheet: `{report.failures_path}`",
        "",
    ]
    if report.interrupted:
        out += [("**The run was stopped before it finished.** What it did until then is "
                "below; anything after the point where it stopped was not attempted."), ""]

    out += ["## What went in", ""]
    header = ["Collection", "Converted", "Imported", "Not imported"]
    if dropped:
        header.insert(2, "Not converted")

    def numbers(converted_: int, dropped_: int, imported_: int, left_: int) -> list[str]:
        cells = [str(converted_), str(imported_), str(left_)]
        if dropped:
            cells.insert(1, str(dropped_))
        return cells

    rows = [[f"`{t.slug}`", *numbers(t.converted, t.not_converted, t.imported, t.not_imported)]
            for t in totals]
    rows.append(["**Total**", *numbers(converted, dropped, imported, left)])
    out += _table(header, rows, numeric=tuple(range(1, len(header))))

    out += ["## What is left to fix, and why", ""]
    if found:
        out += [("One line for each cause, the one that kept out most records first. Every "
                "record behind each line is listed further down, under the same heading."), ""]
        out += _table(
            ["Records", "Where", "Why"],
            [[str(cause.count),
              "<br>".join(_where(place) + (f": {place.count}" if len(cause.places) > 1 else "")
                          for place in cause.places),
              f"**{_sentence(cause.problem.title)}** {cause.problem.why}"] for cause in found],
            numeric=(0,),
        )
    else:
        out += ["Nothing: every record that was sent was imported.", ""]

    out += ["## Where the gateway failed, or no answer came", ""]
    if troubled:
        out += [
            ("These are the requests that KC Works itself never answered. An HTTP 502, 503 "
            "or 504 is the answer of the web server (nginx) in front of KC Works when KC "
            "Works stops responding or takes too long while it is working on a request; "
            "“no answer” means the connection ended or timed out on this side first. In "
            "both cases the request had been sent in full, and KC Works may have imported "
            "part of the batch before it failed. So once the file's upload was over, the "
            "server was searched for every record of these batches: the last column says "
            "how many were found there, changed since the upload began and with all "
            "their files. Those are counted as imported and listed in the next section; "
            "the rest are among the records left to fix."), "",
        ]
        out += _table(
            ["Collection", "File", "Batch", "Records", "Files sent with it", "Request took",
             "What came back", "Found on the server afterwards"],
            [[f"`{t.collection}`", f"`{t.file}`", f"{t.batch.number} of {t.batch.total}",
              f"{_span(t.batch)} ({t.batch.last - t.batch.first + 1})",
              f"{t.batch.files} ({format_size(t.batch.file_bytes)})" if t.batch.files else "none",
              _took(t.batch.seconds), _answer(t.batch),
              f"{t.found} of {t.batch.last - t.batch.first + 1}" if t.looked_for
              else "not known: the server could not be searched"] for t in troubled],
        )
    else:
        out += ["None: every request that was sent got an answer from KC Works itself.", ""]

    confirmed = found_afterwards(report)
    if confirmed:
        out += ["## Counted as imported after searching the server", "",
                ("The server gave no answer of its own for these records: their batch got a "
                 "gateway error or no answer, or its answer left them out. The upload then "
                 "searched the server for each by its import-recid and found it, changed "
                 "since the upload began and with every file that was sent. They are "
                 "counted as imported in the tables above."), ""]
        placed: dict[tuple[str, str], list[RecordOutcome]] = {}
        for collection, file, outcome in confirmed:
            placed.setdefault((collection, file), []).append(outcome)
        for (collection, file), outcomes in placed.items():
            out += [f"### `{collection}/{file}` ({_records(len(outcomes))})", ""]
            out += [f"- **[{o.import_recid}]** {_line(o.title) or '(no title)'} — "
                    f"{o.record_url}" for o in outcomes]
            out += [""]

    if report.failures:
        out += ["## Steps that failed as a whole", "",
                ("These are not single records: a collection that could not be made ready, "
                "a workbook that could not be converted, or a file that could not be "
                "uploaded at all. Nothing that depended on the step was done."), ""]
        out += _table(
            ["Collection", "File", "What failed", "Why"],
            [[f"`{f.collection}`" if f.collection else "", f"`{f.file}`" if f.file else "",
              f.state, f.reason] for f in report.failures],
        )

    if dropped:
        out += ["## Rows that were not converted", "",
                ("These rows of the export matched no section of the profile, so they are "
                "in no record file and were never sent."), ""]
        for entry in report.collections:
            if entry.conversion and entry.conversion.dropped:
                out += [f"### `{entry.spec.slug}`, from `{Path(entry.spec.file).name}`", ""]
                out += [f"- **[{row.record_id or 'no id'}]** sheet “{_line(row.sheet)}” — "
                        f"{_line(row.message)}" for row in entry.conversion.dropped]
                out += [""]

    out += ["## Everything that went wrong, record by record", ""]
    if not found:
        out += ["No record that was sent failed to be imported.", ""]
    for cause in found:
        out += [f"### {cause.problem.title} ({_records(cause.count)})", "",
                cause.problem.why, ""]
        for place in cause.places:
            out += [f"#### {_where(place)} ({_records(place.count)})", ""]
            if place.batch:
                took = (f"took {_took(place.batch.seconds)} and "
                        if place.batch.seconds is not None else "")
                carried = (f"{place.batch.files} file(s), {format_size(place.batch.file_bytes)}"
                           if place.batch.files else "no files")
                out += [(f"The request for this batch {took}carried {carried}. "
                        f"What came back: {_answer(place.batch)}"), ""]
            for outcome in place.outcomes:
                out += _record_lines(outcome)
            out += [""]
    return "\n".join(out).rstrip() + "\n"


def write_report(report: RunReport, manifest_name: str, api_url: str, logs: Path, stamp: str,
                 scrub: Callable[[str], str] = lambda text: text) -> Path:
    """Write the report into `logs`, keeping an earlier one of the same day."""
    path = report_path(logs, stamp)
    text = scrub(render_report(report, manifest_name, api_url, stamp))
    path.parent.mkdir(parents=True, exist_ok=True)
    backup_existing(path)
    path.write_text(text, encoding="utf-8")
    return path
