"""Writing the data file the testing app reads (recordcheck/schema.sql)."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path

from bepress_importer.manifest import CollectionSpec
from bepress_importer.profiles import Profile
from bepress_importer.testing.describe import (
    describe_record,
    label_for,
    resource_type_label,
)
from bepress_importer.testing.explain import FILES, IMPORT_ID, explain_row
from bepress_importer.testing.rows import KeptRow, WorkbookRows, column_letter
from bepress_importer.testing.scaffold import template_dir

# The one definition of the data file, shared with the app that reads it.
SCHEMA = template_dir() / "recordcheck" / "schema.sql"
# What a record with no title is called.
NO_TITLE = "(no title)"

# The scheme under which a record carries the id of the row it was made from.
IMPORT_RECID = "import-recid"
ROW_WITHOUT_RECORD = "row-without-record"
RECORD_WITHOUT_ROW = "record-without-row"


@dataclass(frozen=True)
class Unmatched:
    """A kept row with no record on the server, or a record with no row."""

    kind: str  # "row-without-record" or "record-without-row"
    source_id: str = ""
    sheet: str = ""
    row_number: int | None = None
    server_id: str = ""
    server_url: str = ""
    title: str = ""


@dataclass
class CollectionData:
    """Everything known about one collection of the manifest."""

    spec: CollectionSpec
    # The page of the collection on the server.
    server_url: str = ""
    # None for a collection with no workbook (a parent).
    profile: Profile | None = None
    rows: WorkbookRows | None = None
    # The records the server lists for it.
    records: tuple[dict, ...] = ()
    # Filled by `match`: (row, record) for every kept row that has a record,
    # in workbook order, and whatever is left over on either side.
    matched: list[tuple[KeptRow, dict]] = field(default_factory=list)
    unmatched: list[Unmatched] = field(default_factory=list)
    # Filled by the caller: the pairs chosen for the data file.
    sampled: list[tuple[KeptRow, dict]] = field(default_factory=list)


def match(data: CollectionData) -> None:
    """Pair each kept row with the record carrying its id as an `import-recid`
    identifier, behind the profile's prefix when it has one; fills
    `data.matched` and `data.unmatched`.

    Of several records with one id, the one the server changed last is taken.
    Of several rows with one id, the first is paired. Every other row and
    record, and a row with no id, is left over.
    """
    by_recid: dict[str, dict] = {}
    for record in data.records:
        for recid in _import_recids(record):
            earlier = by_recid.get(recid)
            if earlier is None or _changed(record) > _changed(earlier):
                by_recid[recid] = record

    matched: list[tuple[KeptRow, dict]] = []
    unmatched: list[Unmatched] = []
    paired: set[int] = set()
    for row in data.rows.kept if data.rows else ():
        # only to find its record does a row's id take the prefix: the row is
        # known by its own id everywhere else
        carried = (data.profile.defaults.import_id(row.source_id) if data.profile
                   else row.source_id)
        record = by_recid.get(carried) if carried else None
        if record is None or id(record) in paired:
            unmatched.append(Unmatched(
                kind=ROW_WITHOUT_RECORD, source_id=row.source_id, sheet=row.sheet,
                row_number=row.row_number,
            ))
            continue
        paired.add(id(record))
        matched.append((row, record))
    for record in data.records:
        if id(record) not in paired:
            unmatched.append(Unmatched(
                kind=RECORD_WITHOUT_ROW,
                source_id=next(iter(_import_recids(record)), ""),
                server_id=_server_id(record), server_url=_server_url(record),
                title=_title(record),
            ))
    data.matched = matched
    data.unmatched = unmatched


def _metadata(record: dict) -> dict:
    metadata = record.get("metadata")
    return metadata if isinstance(metadata, dict) else {}


def _import_recids(record: dict) -> list[str]:
    """The ids the record carries from its row: an identifier of any other
    scheme with the same value does not make it the row's record."""
    identifiers = _metadata(record).get("identifiers")
    return [
        recid
        for identifier in (identifiers if isinstance(identifiers, list) else [])
        if isinstance(identifier, dict) and identifier.get("scheme") == IMPORT_RECID
        and (recid := str(identifier.get("identifier") or "").strip())
    ]


def _changed(record: dict) -> datetime:
    """When the server last changed the record; the beginning of time if it
    does not say."""
    try:
        when = datetime.fromisoformat(str(record.get("updated")))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _server_id(record: dict) -> str:
    return str(record.get("id") or "")


def _server_url(record: dict) -> str:
    links = record.get("links")
    return str((links if isinstance(links, dict) else {}).get("self_html") or "")


def _title(record: dict) -> str:
    return str(_metadata(record).get("title") or "")


def usual_mode() -> int:
    """The permissions a file made in the ordinary way gets: what the umask
    leaves of read and write for everybody. A file made by `tempfile` is its
    owner's alone, and is given these when it is finished."""
    # The umask can only be read by setting it: it is put back at once.
    umask = os.umask(0)
    os.umask(umask)
    return 0o666 & ~umask


def write_snapshot(path: str | Path, meta: dict[str, str],
                   collections: list[CollectionData],
                   withhold: tuple[str, ...] = ()) -> None:
    """Write the data file at `path` (replacing one that is there).

    One `collections` row per entry, in order; one `records` row per sampled
    pair, with `source_json` and `imported_json` as schema.sql describes
    them; one `unmatched` row per leftover. `withhold` are column name
    patterns (as `fnmatch` reads them, e.g. "author*_email"): a filled cell
    of such a column is listed with "withheld": true and no value.

    The file is made beside `path` and moved into its place when it is whole,
    so a failure leaves whatever was there.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, scratch = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.",
                                       suffix=".tmp")
    os.close(handle)
    try:
        connection = sqlite3.connect(scratch)
        try:
            # The file is thrown away unless it is finished, so it is put on
            # the disk once, at the end, not after every statement.
            connection.executescript(
                "PRAGMA journal_mode = MEMORY; PRAGMA synchronous = OFF;"
                + SCHEMA.read_text(encoding="utf-8")
            )
            with connection:
                _fill(connection, meta, collections, withhold)
        finally:
            connection.close()
        with open(scratch, "rb") as written:
            os.fsync(written.fileno())
        os.chmod(scratch, usual_mode())
        os.replace(scratch, path)
    finally:
        Path(scratch).unlink(missing_ok=True)


def _fill(connection: sqlite3.Connection, meta: dict[str, str],
          collections: list[CollectionData], withhold: tuple[str, ...]) -> None:
    connection.executemany("INSERT INTO meta (key, value) VALUES (?, ?)", meta.items())
    position = 0
    for number, data in enumerate(collections):
        spec = data.spec
        workbook = Path(spec.file).name if spec.file else None
        connection.execute(
            "INSERT INTO collections (slug, name, parent_slug, position, workbook, "
            "server_url, rows_read, rows_kept, server_records, matched, sampled) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (spec.slug, spec.name, spec.parent, number, workbook, data.server_url,
             data.rows.rows_read if data.rows else 0,
             len(data.rows.kept) if data.rows else 0,
             len(data.records), len(data.matched), len(data.sampled)),
        )
        for row, record in sorted(data.sampled, key=_reading_order):
            position += 1
            source = _json(_source(data.profile, row, withhold))
            shown = _imported(data.profile, row, record)
            imported = _json(shown)
            connection.execute(
                "INSERT INTO records (key, collection_slug, series, resource_type, "
                "resource_type_label, title, source_id, workbook, sheet, row_number, "
                "server_id, server_url, position, source_json, imported_json, "
                "fingerprint) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (f"{spec.slug}:{row.source_id}", spec.slug, row.series,
                 resource_type(record), resource_type_label(record),
                 _title(record) or NO_TITLE, row.source_id, workbook or "", row.sheet,
                 row.row_number, _server_id(record), _server_url(record), position,
                 source, imported, _fingerprint(data.profile, source, shown)),
            )
        connection.executemany(
            "INSERT INTO unmatched (collection_slug, kind, source_id, sheet, row_number, "
            "server_id, server_url, title) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(spec.slug, left.kind, left.source_id, left.sheet, left.row_number,
              left.server_id, left.server_url, left.title) for left in data.unmatched],
        )


def _fingerprint(profile: Profile, source: str, shown: dict) -> str:
    """What tells one version of a record from the next: the start of the
    hash of the row and the record as they are shown.

    The import id is counted as the row has it, without the profile's
    prefix, so that giving a profile a prefix does not by itself make every
    record a changed one.
    """
    counted = {
        **shown,
        "fields": [
            {**found, "values": [
                {**value, "text": profile.defaults.source_id(value["text"])}
                for value in found["values"]
            ]} if found["pointer"] == IMPORT_ID else found
            for found in shown["fields"]
        ],
    }
    return hashlib.sha256((source + _json(counted)).encode("utf-8")).hexdigest()[:16]


def _json(value: object) -> str:
    """Text that is the same for the same value every time: a record's
    fingerprint is made from it."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def resource_type(record: dict) -> str:
    """The id of the record's type ("textDocument-journalArticle"), or ""."""
    kind = _metadata(record).get("resource_type")
    if isinstance(kind, dict):
        return str(kind.get("id") or "")
    return kind if isinstance(kind, str) else ""


def source_order(source_id: str) -> tuple[int, int, str]:
    """A key that puts source ids in the order a person expects: numbers by
    their size (9 before 10), anything else after them, by its letters."""
    if source_id.isascii() and source_id.isdigit():
        return (0, int(source_id), "")
    return (1, 0, source_id)


def _reading_order(pair: tuple[KeptRow, dict]) -> tuple:
    """Series and record type first; within them, the order of the
    spreadsheet (sheet, then row), which a tester has open beside the app."""
    row, record = pair
    return (row.series, resource_type(record), row.sheet, row.row_number,
            source_order(row.source_id))


def _source(profile: Profile, row: KeptRow, withhold: tuple[str, ...]) -> list[dict]:
    """The row's filled cells, in spreadsheet order, each with where it goes."""
    explanation = explain_row(profile, row)
    cells = []
    for index, column in enumerate(row.columns):
        value = row.cells.get(column, "")
        if not str(value).strip():
            continue
        withheld = any(fnmatchcase(column, pattern) for pattern in withhold)
        cells.append({
            "column": column,
            "letter": column_letter(index),
            "value": "" if withheld else value,
            "targets": [
                {"pointer": pointer, "label": label_for(pointer)}
                for pointer in explanation.feeds.get(column, ())
            ],
            "role": explanation.roles.get(column),
            "withheld": withheld,
        })
    return cells


def _imported(profile: Profile, row: KeptRow, record: dict) -> dict:
    """The record as the app shows it, each field with the columns that feed it."""
    feeds = explain_row(profile, row).feeds

    def columns(pointer: str) -> list[str]:
        return [column for column in row.columns if pointer in feeds.get(column, ())]

    described = describe_record(record)
    return {
        **described,
        "fields": [
            {**found, "columns": columns(found["pointer"])} for found in described["fields"]
        ],
        "files_columns": columns(FILES),
    }
