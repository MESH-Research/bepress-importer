"""The whole of `create-testing`: read the workbooks and the server, draw the
sample, and write the folder."""

from __future__ import annotations

import importlib.metadata
import os
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import requests

from bepress_importer.manifest import CollectionSpec, Manifest, expand
from bepress_importer.profiles import Profile, ProfileError, load_profile
from bepress_importer.readers import read_workbook
from bepress_importer.testing.rows import WorkbookRows, kept_rows
from bepress_importer.testing.sampling import sample
from bepress_importer.testing.scaffold import (
    DATA_FILE,
    ScaffoldError,
    check_target,
    write_app,
)
from bepress_importer.testing.server import (
    ReadRefused,
    ServerReadFailed,
    collection_records,
    record,
)
from bepress_importer.testing.snapshot import (
    CollectionData,
    match,
    resource_type,
    usual_mode,
    write_snapshot,
)
from bepress_importer.transforms import known_transforms

DEFAULT_PER_KIND = 3
DEFAULT_PERCENT = 10.0


@dataclass
class CollectionCount:
    slug: str
    rows_read: int = 0
    rows_kept: int = 0
    server_records: int = 0
    matched: int = 0
    sampled: int = 0
    rows_without_record: int = 0
    records_without_row: int = 0


@dataclass
class CreateReport:
    """What a run did."""

    directory: Path | None = None
    counts: list[CollectionCount] = field(default_factory=list)
    # One line for each thing that stopped the run. Empty: the folder was written.
    problems: list[str] = field(default_factory=list)
    # Whether every collection was read with the key.
    with_key: bool = False
    # Sampled records whose files are restricted: how many had their file
    # list read from the record by itself, and how many still have none.
    file_lists_read: int = 0
    file_lists_missing: int = 0
    # Sampled records the server did not give by themselves: they are shown
    # as the collection's listing gave them, which can be behind the record.
    shown_as_listed: int = 0

    @property
    def success(self) -> bool:
        return not self.problems


def create_testing(
    manifest: Manifest,
    *,
    api_url: str,
    api_key: str | None,
    app_directory: str | Path,
    per_kind: int = DEFAULT_PER_KIND,
    percent: float = DEFAULT_PERCENT,
    seed: str | None = None,
    only: tuple[str, ...] = (),
    withhold: tuple[str, ...] = (),
    session: requests.Session | None = None,
    echo: Callable[[str], None] = print,
) -> CreateReport:
    """Make the testing framework for `manifest` in `app_directory`.

    Reads every collection that has a workbook (or only those named in
    `only`, by full slug), reads its records from the server, pairs rows with
    records, draws a sample of every (collection, series, record type) (at
    least `per_kind` records and at least `percent` per cent of them), and
    writes the app and its data file. `seed` defaults to the manifest's name.
    `withhold` are column name patterns whose values are kept out of the data
    file (see `snapshot.write_snapshot`).
    Progress and the closing summary are told through `echo`.

    If the target folder cannot be used, a workbook cannot be read or a
    collection cannot be read from the server, nothing is written: the
    report's `problems` say why.
    """
    directory = Path(app_directory)
    report = CreateReport(directory=directory)
    try:
        check_target(directory)
    except ScaffoldError as exc:
        report.problems.append(str(exc))
        return report
    report.problems += only_problems(manifest, only)
    if report.problems:
        return report
    if only and (directory / DATA_FILE).is_file():
        echo(
            f"--only: the data file already in {directory} is replaced by one holding "
            f"only {', '.join(only)}; the records of the other collections will no "
            "longer be in it."
        )
    api_url = api_url.rstrip("/")
    seed = manifest.name if seed is None else seed
    collections = [
        CollectionData(spec=spec, server_url=f"{api_url}/collections/{spec.slug}")
        for spec in manifest.collections
    ]
    wanted = [
        data for data in collections
        if data.spec.file and (not only or data.spec.slug in only)
    ]

    # Every workbook before the server is asked anything: what is wrong on
    # this machine is found without a request.
    for data in wanted:
        echo(f"Reading {data.spec.file} for {data.spec.slug}…")
        try:
            data.profile, data.rows = _read_rows(data.spec)
        except _Unreadable as exc:
            report.problems.append(f"{data.spec.slug}: {exc}")
    if report.problems:
        return report

    session = session or requests.Session()
    read_with_key = []
    for data in wanted:
        echo(f"Reading the records of {data.spec.slug} from {api_url}…")
        try:
            found = collection_records(api_url, data.spec.slug, api_key, session)
        except ReadRefused as exc:
            report.problems.append(
                f"{exc} (--only reads just the collections it names, so it can leave "
                "this one out)"
            )
            continue
        except ServerReadFailed as exc:
            report.problems.append(str(exc))
            continue
        read_with_key.append(found.with_key)
        data.records = found.records
        match(data)
        data.sampled = sample(
            data.matched,
            stratum=lambda pair, slug=data.spec.slug: (
                slug, pair[0].series, resource_type(pair[1])),
            order=lambda pair: pair[0].source_id,
            per_kind=per_kind, seed=seed, percent=percent,
        )
        report.counts.append(_count(data))
        # The listing is the server's search index, which can be behind the
        # records: one an import has changed may be listed as it was before.
        # It also leaves out the file list of a record whose files are
        # restricted, even for the key. The record by itself is as it stands,
        # and read with the key it has that file list.
        echo(f"Reading the {_plural(len(data.sampled), 'record', 'records')} drawn from "
             f"{data.spec.slug} one by one, as they stand now…")
        unlisted = sum(1 for _, listed in data.sampled if _file_list_left_out(listed))
        key = api_key if found.with_key else None
        as_they_stand = []
        try:
            for row, listed in data.sampled:
                alone = record(api_url, str(listed.get("id") or ""), key, session)
                if alone is None:
                    report.shown_as_listed += 1
                as_they_stand.append((row, listed if alone is None else alone))
        except ServerReadFailed as exc:
            report.problems.append(str(exc))
            continue
        data.sampled = as_they_stand
        missing = sum(1 for _, shown in data.sampled if _file_list_left_out(shown))
        report.file_lists_read += unlisted - missing
        report.file_lists_missing += missing
    if report.problems:
        return report
    report.with_key = bool(api_key) and all(read_with_key)

    version = importlib.metadata.version("bepress-importer")
    generated_at = datetime.now(UTC).isoformat(timespec="seconds")
    meta = {
        "title": f"{manifest.name.title()} import check",
        "manifest": manifest.name,
        "server_url": api_url,
        "generated_at": generated_at,
        "per_kind": str(per_kind),
        "percent": f"{percent:g}",
        "seed": seed,
        "importer_version": version,
    }
    details = {"manifest": manifest.name, "server_url": api_url,
               "generated_at": generated_at, "importer_version": version}
    # The data file is made whole, somewhere else, before the folder is
    # touched: whatever goes wrong in making it leaves the folder as it was.
    with tempfile.TemporaryDirectory(prefix="create-testing-") as scratch:
        made = Path(scratch) / "testing.sqlite3"
        write_snapshot(made, meta, collections, withhold=withhold)
        try:
            data_file = write_app(directory, name=manifest.name, details=details)
        except ScaffoldError as exc:
            report.problems.append(str(exc))
            return report
        _move_in(made, data_file)

    _say_what_was_done(report, echo, had_key=bool(api_key))
    return report


def only_problems(manifest: Manifest, only: tuple[str, ...]) -> list[str]:
    """One line for each slug of `only` there is nothing to read for: one the
    manifest does not have, or a collection with no workbook (a parent)."""
    known = {spec.slug: spec for spec in manifest.collections}
    readable = ", ".join(spec.slug for spec in manifest.collections if spec.file)
    problems = []
    for slug in only:
        if slug not in known:
            problems.append(
                f"--only {slug}: not a collection of the manifest "
                f"(the collections with a workbook are {readable})"
            )
        elif not known[slug].file:
            problems.append(
                f"--only {slug}: that collection has no workbook, so it has no records "
                f"to check (the collections with a workbook are {readable})"
            )
    return problems


class _Unreadable(Exception):
    """A collection's workbook or profile cannot be used; the message says why."""


def _read_rows(spec: CollectionSpec) -> tuple[Profile, WorkbookRows]:
    """The collection's profile and the rows of its workbook that are
    imported, read as `conversion.run_conversion` reads them."""
    settings = spec.convert
    try:
        profile = load_profile(expand(settings.profile),
                               known_transforms=known_transforms())
    except (ProfileError, OSError) as exc:
        raise _Unreadable(f"the profile {settings.profile} cannot be used ({exc})") from exc
    try:
        workbook = read_workbook(expand(spec.file))
    except Exception as exc:  # whatever a reader makes of a file it cannot read
        raise _Unreadable(
            f"the workbook {spec.file} cannot be read ({type(exc).__name__}: {exc})"
        ) from exc
    available = {table.name for table in workbook.tables}
    missing = [name for name in settings.sheets if name not in available]
    if missing:
        raise _Unreadable(
            f"the workbook {spec.file} has no sheet named {', '.join(missing)}"
        )
    tables = [t for t in workbook.tables if not settings.sheets or t.name in settings.sheets]
    if profile.signature_columns and not any(
        set(profile.signature_columns) <= set(table.columns) for table in tables
    ):
        raise _Unreadable(
            f"profile {profile.name!r} expects an export carrying the columns "
            f"{', '.join(profile.signature_columns)}, but no sheet in {spec.file} has "
            "them: this is not that export format"
        )
    rows = kept_rows(workbook, profile, sheets=settings.sheets)
    if not rows.rows_read:
        raise _Unreadable(
            f"the profile {profile.name!r} takes no row of the workbook {spec.file}: "
            "no sheet of it matches the profile, or the sheets are empty"
        )
    return profile, rows


def _file_list_left_out(listed: dict) -> bool:
    """Whether the record has restricted files that the server did not list."""
    access, files = listed.get("access"), listed.get("files")
    return (
        isinstance(access, dict) and access.get("files") == "restricted"
        and isinstance(files, dict) and files.get("enabled") is True
        and not files.get("entries")
    )


def _count(data: CollectionData) -> CollectionCount:
    return CollectionCount(
        slug=data.spec.slug,
        rows_read=data.rows.rows_read if data.rows else 0,
        rows_kept=len(data.rows.kept) if data.rows else 0,
        server_records=len(data.records),
        matched=len(data.matched),
        sampled=len(data.sampled),
        rows_without_record=sum(
            1 for left in data.unmatched if left.kind == "row-without-record"),
        records_without_row=sum(
            1 for left in data.unmatched if left.kind == "record-without-row"),
    )


def _move_in(made: Path, data_file: Path) -> None:
    """Put the finished data file in its place: copied to a new file beside
    it and renamed over it, so nothing already there is ever written into."""
    handle, beside = tempfile.mkstemp(dir=data_file.parent, prefix=f".{data_file.name}.",
                                      suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as target, open(made, "rb") as source:
            shutil.copyfileobj(source, target)
            target.flush()
            os.fsync(target.fileno())
        # Made for its owner alone; given what a file made in the ordinary
        # way has. The container's build copies it for the user the app runs
        # as, so nothing wider is needed.
        os.chmod(beside, usual_mode())
        os.replace(beside, data_file)
    finally:
        Path(beside).unlink(missing_ok=True)


def _plural(count: int, one: str, many: str) -> str:
    return f"{count:,} {one if count == 1 else many}"


def _say_what_was_done(report: CreateReport, echo: Callable[[str], None],
                       had_key: bool) -> None:
    echo("")
    for count in report.counts:
        echo(
            f"{count.slug}: {_plural(count.rows_read, 'row', 'rows')} read, "
            f"{count.rows_kept:,} kept, "
            f"{_plural(count.server_records, 'record', 'records')} on the server, "
            f"{count.matched:,} matched, {count.sampled:,} sampled"
        )
    for count in report.counts:
        if count.rows_without_record or count.records_without_row:
            echo(
                f"Not matched in {count.slug}: "
                f"{_plural(count.rows_without_record, 'row', 'rows')} without a record, "
                f"{_plural(count.records_without_row, 'record', 'records')} without a "
                "row (listed on the app's coverage page)"
            )
    missing = ("restricted records and the files of records whose files are "
               "restricted may be missing from the data")
    if report.with_key:
        echo("The server was read with the API key.")
    elif had_key:
        echo(f"The server refused the API key for reading, so it was read without "
             f"one: {missing}.")
    else:
        echo(f"The server was read without an API key: {missing}.")
    if report.file_lists_read:
        one = report.file_lists_read == 1
        echo(
            f"The file {'list' if one else 'lists'} of "
            f"{_plural(report.file_lists_read, 'sampled record', 'sampled records')} "
            f"whose files are restricted {'was' if one else 'were'} read from the "
            f"{'record itself' if one else 'records themselves'}, with the key."
        )
    if report.file_lists_missing:
        one = report.file_lists_missing == 1
        it = "it" if one else "them"
        if not had_key:
            why = f"there was no API key to read {it} with"
        elif report.with_key:
            why = f"the server did not give {it} to the key"
        else:
            why = f"the server refused the key for reading, or did not give {it} to the key"
        echo(
            f"{_plural(report.file_lists_missing, 'sampled record', 'sampled records')} "
            f"whose files are restricted still {'has' if one else 'have'} no file "
            f"list: {why}."
        )
    if report.shown_as_listed:
        one = report.shown_as_listed == 1
        echo(
            f"{_plural(report.shown_as_listed, 'sampled record', 'sampled records')} "
            f"could not be read from the {'record itself' if one else 'records themselves'}: "
            f"{'it is' if one else 'they are'} shown as the collection's listing gave "
            f"{'it' if one else 'them'}, which can be behind the record."
        )
    sampled = sum(count.sampled for count in report.counts)
    echo(f"Wrote {report.directory} with {_plural(sampled, 'record', 'records')} to check.")
    echo("")
    echo("Next:")
    echo(f"  cd {report.directory}")
    echo("  set TESTING_PASSWORD (in the environment, or in a .env file there)")
    echo("  docker compose up --build")
    echo("README.md in that folder says how to run it and how to deploy it.")
