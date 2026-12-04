"""The whole of `create-testing`: read the workbooks and the server, draw the
sample, and write the folder."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import requests

from bepress_importer.manifest import Manifest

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
    raise NotImplementedError
