"""Writing the data file the testing app reads (recordcheck/schema.sql)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from bepress_importer.manifest import CollectionSpec
from bepress_importer.profiles import Profile
from bepress_importer.testing.rows import KeptRow, WorkbookRows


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
    identifier; fills `data.matched` and `data.unmatched`.

    Of several records with one id, the one the server changed last is taken.
    """
    raise NotImplementedError


def write_snapshot(path: str | Path, meta: dict[str, str],
                   collections: list[CollectionData],
                   withhold: tuple[str, ...] = ()) -> None:
    """Write the data file at `path` (replacing one that is there).

    One `collections` row per entry, in order; one `records` row per sampled
    pair, with `source_json` and `imported_json` as schema.sql describes
    them; one `unmatched` row per leftover. `withhold` are column name
    patterns (as `fnmatch` reads them, e.g. "author*_email"): a filled cell
    of such a column is listed with "withheld": true and no value.
    """
    raise NotImplementedError
