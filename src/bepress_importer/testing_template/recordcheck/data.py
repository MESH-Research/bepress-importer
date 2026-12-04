"""Reading the data file: the sampled records of one import.

The file is written once, by `bepress-importer create-testing`, as
`schema.sql` describes it. The app only reads it.
"""

from __future__ import annotations

import json
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path


class DataFileMissing(Exception):
    """There is no data file where the app was told to look."""


class DataFileUnusable(Exception):
    """There is a data file, and it cannot be read as one; the message says why."""


@dataclass(frozen=True)
class Collection:
    slug: str
    name: str
    parent_slug: str | None
    position: int
    workbook: str | None
    server_url: str | None
    rows_read: int
    rows_kept: int
    server_records: int
    matched: int
    sampled: int


@dataclass(frozen=True)
class RecordSummary:
    """A record without its row and its fields: enough to list it."""

    id: int
    key: str
    collection_slug: str
    series: str
    resource_type: str
    resource_type_label: str
    title: str
    source_id: str
    workbook: str
    sheet: str
    row_number: int
    server_id: str
    server_url: str
    position: int
    fingerprint: str


@dataclass(frozen=True)
class Record(RecordSummary):
    """A record with its spreadsheet row and what the server holds."""

    cells: tuple[dict, ...]
    fields: tuple[dict, ...]
    files: tuple[dict, ...]
    files_note: str
    files_columns: tuple[str, ...]


@dataclass(frozen=True)
class Unmatched:
    collection_slug: str
    kind: str
    source_id: str | None
    sheet: str | None
    row_number: int | None
    server_id: str | None
    server_url: str | None
    title: str | None


@dataclass(frozen=True)
class Neighbours:
    """Where a record sits among the records of its collection."""

    index: int
    total: int
    previous: RecordSummary | None
    next: RecordSummary | None
    next_todo: RecordSummary | None


_COLLECTION_COLUMNS = (
    "slug, name, parent_slug, position, workbook, server_url,"
    " rows_read, rows_kept, server_records, matched, sampled"
)
_SUMMARY_COLUMNS = (
    "id, key, collection_slug, series, resource_type, resource_type_label, title,"
    " source_id, workbook, sheet, row_number, server_id, server_url, position, fingerprint"
)


def _listed(value) -> list:
    """A list as the JSON gives it; nothing, where it is left out or null."""
    return list(value) if isinstance(value, list | tuple) else []


def _named(part: dict) -> dict:
    """A field, or a cell's target, with a label: its pointer if it has none."""
    return {**part, "label": part.get("label") or part.get("pointer") or ""}


def _cell(cell: dict) -> dict:
    """A cell as the pages are given it: its targets always a list."""
    return {**cell, "targets": [_named(target) for target in _listed(cell.get("targets"))]}


def _field(field: dict) -> dict:
    """A field as the pages are given it: its values and columns always lists."""
    return {
        **_named(field),
        "values": _listed(field.get("values")),
        "columns": _listed(field.get("columns")),
    }


class DataFile:
    """The data file, opened read-only for each question asked of it."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def _unusable(self, why) -> DataFileUnusable:
        return DataFileUnusable(f"The data file at {self.path} cannot be used: {why}.")

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        """The file, open for reading. Whatever keeps it from being read, when
        it is opened or when it is asked something, is said in one way."""
        try:
            is_a_file = stat.S_ISREG(self.path.stat().st_mode)
        except (FileNotFoundError, NotADirectoryError):
            is_a_file = False
        except OSError as error:
            raise self._unusable(error.strerror or error) from error
        if not is_a_file:
            raise DataFileMissing(f"There is no data file at {self.path}.")
        try:
            conn = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True)
        except (OSError, sqlite3.Error) as error:
            raise self._unusable(error) from error
        try:
            yield conn
        except sqlite3.Error as error:
            raise self._unusable(error) from error
        finally:
            conn.close()

    def meta(self) -> dict[str, str]:
        with self._open() as conn:
            return dict(conn.execute("SELECT key, value FROM meta"))

    def collections(self) -> list[Collection]:
        """Every collection, in manifest order."""
        with self._open() as conn:
            rows = conn.execute(
                f"SELECT {_COLLECTION_COLUMNS} FROM collections ORDER BY position, slug"
            )
            return [Collection(*row) for row in rows]

    def collection(self, slug: str) -> Collection | None:
        with self._open() as conn:
            row = conn.execute(
                f"SELECT {_COLLECTION_COLUMNS} FROM collections WHERE slug = ?", (slug,)
            ).fetchone()
        return Collection(*row) if row else None

    def records(self, collection_slug: str | None = None) -> list[RecordSummary]:
        """The sampled records, of one collection or of all, in reading order."""
        query = f"SELECT {_SUMMARY_COLUMNS} FROM records"
        values: tuple = ()
        if collection_slug is not None:
            query += " WHERE collection_slug = ?"
            values = (collection_slug,)
        with self._open() as conn:
            rows = conn.execute(query + " ORDER BY position, id", values)
            return [RecordSummary(*row) for row in rows]

    def record(self, record_id: int) -> Record | None:
        with self._open() as conn:
            try:
                row = conn.execute(
                    f"SELECT {_SUMMARY_COLUMNS}, source_json, imported_json FROM records"
                    " WHERE id = ?",
                    (record_id,),
                ).fetchone()
            except OverflowError:  # a number no id in the file can be
                row = None
        if row is None:
            return None
        *summary, source_json, imported_json = row
        imported = json.loads(imported_json)
        return Record(
            *summary,
            cells=tuple(_cell(cell) for cell in _listed(json.loads(source_json))),
            fields=tuple(_field(field) for field in _listed(imported.get("fields"))),
            files=tuple(_listed(imported.get("files"))),
            files_note=imported.get("files_note") or "",
            files_columns=tuple(_listed(imported.get("files_columns"))),
        )

    def unmatched(self) -> list[Unmatched]:
        with self._open() as conn:
            rows = conn.execute(
                "SELECT collection_slug, kind, source_id, sheet, row_number, server_id,"
                " server_url, title FROM unmatched ORDER BY id"
            )
            return [Unmatched(*row) for row in rows]


def neighbours(
    records: list[RecordSummary], record_id: int, statuses: dict[str, str]
) -> Neighbours:
    """The records before and after one, and the next one still to do.

    `records` are those of one collection in reading order; `statuses` gives
    each record key's status. The next record to do is looked for after this
    one first, then from the top.
    """
    at = next(index for index, record in enumerate(records) if record.id == record_id)
    later_then_earlier = records[at + 1 :] + records[:at]
    return Neighbours(
        index=at + 1,
        total=len(records),
        previous=records[at - 1] if at > 0 else None,
        next=records[at + 1] if at + 1 < len(records) else None,
        next_todo=next(
            (
                r for r in later_then_earlier
                if statuses.get(r.key, "todo") in ("todo", "recheck")
            ),
            None,
        ),
    )
