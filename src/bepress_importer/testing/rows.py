"""The rows of a workbook that the profile imports, each with where it is in
the spreadsheet."""

from __future__ import annotations

from dataclasses import dataclass

from bepress_importer.profiles import Profile, SheetProfile
from bepress_importer.readers import Workbook


@dataclass(frozen=True)
class KeptRow:
    """One row the profile imports."""

    sheet: str
    # As a spreadsheet shows it: the header is row 1, the first data row 2.
    row_number: int
    # Every column of the sheet, in order, and the row's value for each.
    columns: tuple[str, ...]
    cells: dict[str, str]
    # The profile block the row is routed to.
    block: SheetProfile
    # The Bepress series: the row's value in the column the block's `select`
    # routes on, else in the block's `collection_column`; when the block has
    # neither, or the cell is blank, the block's `collection` name ("" if none).
    series: str
    # The value of the profile's record id column, stripped.
    source_id: str


@dataclass(frozen=True)
class WorkbookRows:
    """What a workbook holds for one profile."""

    # Data rows in the sheets the profile matches (blank rows are not rows).
    rows_read: int
    # The rows that are imported: routed to a block and kept by its filter,
    # in workbook order.
    kept: tuple[KeptRow, ...]


def column_letter(index: int) -> str:
    """The spreadsheet letter of a column: 0 → "A", 25 → "Z", 26 → "AA"."""
    raise NotImplementedError


def kept_rows(workbook: Workbook, profile: Profile,
              sheets: tuple[str, ...] = ()) -> WorkbookRows:
    """The rows `convert` would make records of, with their row numbers.

    The same sheets (`sheets` limits them by name, as the manifest's `sheets`
    setting does), the same routing of rows to blocks and the same row filter
    as `convert.convert_workbook`.
    """
    raise NotImplementedError
