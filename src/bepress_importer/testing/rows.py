"""The rows of a workbook that the profile imports, each with where it is in
the spreadsheet."""

from __future__ import annotations

from dataclasses import dataclass

from bepress_importer.convert import _apply_row_filter, _route_rows
from bepress_importer.profiles import Profile, SheetProfile
from bepress_importer.readers import Table, Workbook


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
    letters = ""
    number = index + 1
    while number > 0:
        number, remainder = divmod(number - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def _row_numbers(table: Table) -> tuple[int, ...]:
    """The table's row numbers; a table that was not read from a file has
    none of its own and is numbered from its header."""
    if len(table.row_numbers) == len(table.rows):
        return table.row_numbers
    return tuple(range(2, len(table.rows) + 2))


def _series(row: dict[str, str], block: SheetProfile) -> str:
    columns = (block.select.column if block.select else None, block.collection_column)
    for column in columns:
        if column and (value := row.get(column, "").strip()):
            return value
    return block.collection or ""


def kept_rows(workbook: Workbook, profile: Profile,
              sheets: tuple[str, ...] = ()) -> WorkbookRows:
    """The rows `convert` would make records of, with their row numbers.

    The same sheets (`sheets` limits them by name, as the manifest's `sheets`
    setting does), the same routing of rows to blocks and the same row filter
    as `convert.convert_workbook`.
    """
    rows_read = 0
    kept: list[KeptRow] = []
    id_column = profile.defaults.record_id_column
    for table in workbook.tables:
        if sheets and table.name not in sheets:
            continue
        blocks = profile.match_sheets(table.name, columns=table.columns)
        if not blocks:
            continue
        rows_read += len(table.rows)
        # Routing and filtering hand the same row objects on, so a row is
        # known again by which object it is.
        number_of = {
            id(row): number
            for row, number in zip(table.rows, _row_numbers(table), strict=True)
        }
        found = []
        for block, routed in _route_rows(table, blocks, profile.defaults, []):
            imported, _ = _apply_row_filter(routed, block, profile.defaults)
            found += [
                KeptRow(
                    sheet=table.name,
                    row_number=number_of[id(row)],
                    columns=table.columns,
                    cells=row,
                    block=block,
                    series=_series(row, block),
                    source_id=row.get(id_column, "").strip(),
                )
                for row in imported.rows
            ]
        kept += sorted(found, key=lambda row: row.row_number)
    return WorkbookRows(rows_read=rows_read, kept=tuple(kept))
