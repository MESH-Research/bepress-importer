"""Behavioural tests for readers: any supported input → normalized string tables."""

from pathlib import Path

import pytest

from bepress_importer.readers import read_workbook

FIXTURES = Path(__file__).parent / "fixtures"

EXPECTED_COLUMNS = ("title", "publication_date", "context_key", "price", "empty_col", "note")
EXPECTED_ROWS = (
    {
        "title": "First Item",
        "publication_date": "2015-04-01",
        "context_key": "2404130",
        "price": "3.5",
        "empty_col": "",
        "note": "padded",
    },
    {
        "title": 'Second, "quoted"',
        "publication_date": "1998-01-01",
        "context_key": "2404131",
        "price": "12",
        "empty_col": "",
        "note": "unicode: séance—ok",
    },
)


@pytest.mark.parametrize("filename", ["mini.csv", "mini.xls", "mini.xlsx"])
def test_reads_normalized_rows_from_any_format(filename):
    workbook = read_workbook(FIXTURES / filename)
    assert len(workbook.tables) == 1
    table = workbook.tables[0]
    assert table.name == "mini"
    assert table.columns == EXPECTED_COLUMNS
    assert table.rows == EXPECTED_ROWS


def test_xls_and_csv_read_identically():
    assert read_workbook(FIXTURES / "mini.xls") == read_workbook(FIXTURES / "mini.csv")


def test_all_cell_values_are_strings():
    workbook = read_workbook(FIXTURES / "mini.xls")
    for row in workbook.tables[0].rows:
        assert all(isinstance(v, str) for v in row.values())


def test_excel_integer_cells_have_no_decimal_suffix():
    workbook = read_workbook(FIXTURES / "mini.xls")
    assert workbook.tables[0].rows[0]["context_key"] == "2404130"  # not "2404130.0"


def test_excel_date_cells_become_iso_dates():
    workbook = read_workbook(FIXTURES / "mini.xls")
    assert workbook.tables[0].rows[0]["publication_date"] == "2015-04-01"


def test_whitespace_is_stripped():
    workbook = read_workbook(FIXTURES / "mini.xls")
    assert workbook.tables[0].rows[0]["note"] == "padded"


def test_empty_trailing_rows_are_skipped():
    workbook = read_workbook(FIXTURES / "mini.xls")
    assert len(workbook.tables[0].rows) == 2


def test_duplicate_headers_are_disambiguated():
    workbook = read_workbook(FIXTURES / "dup_headers.csv")
    table = workbook.tables[0]
    assert table.columns == ("a", "a_2", "b")
    assert table.rows[0] == {"a": "1", "a_2": "2", "b": "3"}


def test_cp1252_csv_is_read_with_encoding_fallback(tmp_path):
    # Bepress inventory exports are Windows-1252; 0x92 is a curly apostrophe
    path = tmp_path / "legacy.csv"
    path.write_bytes(b"title,context_key\nIt\x92s a title,42\n")
    workbook = read_workbook(path)
    assert workbook.tables[0].rows[0]["title"] == "It’s a title"


def test_utf8_bom_csv_still_reads(tmp_path):
    path = tmp_path / "bom.csv"
    path.write_bytes(b"\xef\xbb\xbftitle,context_key\ns\xc3\xa9ance,42\n")
    workbook = read_workbook(path)
    assert workbook.tables[0].columns == ("title", "context_key")
    assert workbook.tables[0].rows[0]["title"] == "séance"


def test_unknown_extension_is_an_error(tmp_path):
    weird = tmp_path / "data.parquet"
    weird.write_text("nope")
    with pytest.raises(ValueError, match="parquet"):
        read_workbook(weird)


# Row numbers: each row keeps the number a spreadsheet shows for it (the
# header is row 1), so a blank row leaves a gap.

GAP_ROWS = [
    ["title", "context_key"],
    ["First", "1"],
    ["Second", "2"],
    ["", ""],
    ["Fourth", "4"],
]


def _gap_csv(tmp_path):
    path = tmp_path / "gap.csv"
    path.write_text("title,context_key\nFirst,1\nSecond,2\n,\nFourth,4\n")
    return path


def _gap_xlsx(tmp_path):
    import openpyxl

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "gap"
    for r, row in enumerate(GAP_ROWS, start=1):
        for c, value in enumerate(row, start=1):
            if value:
                sheet.cell(row=r, column=c).value = value
    path = tmp_path / "gap.xlsx"
    book.save(str(path))
    return path


def _gap_xls(tmp_path):
    import xlwt

    book = xlwt.Workbook()
    sheet = book.add_sheet("gap")
    for r, row in enumerate(GAP_ROWS):
        for c, value in enumerate(row):
            if value:
                sheet.write(r, c, value)
    path = tmp_path / "gap.xls"
    book.save(str(path))
    return path


@pytest.mark.parametrize("make", [_gap_csv, _gap_xlsx, _gap_xls])
def test_row_numbers_are_the_spreadsheets_own_and_skip_blank_rows(make, tmp_path):
    table = read_workbook(make(tmp_path)).tables[0]
    assert [row["title"] for row in table.rows] == ["First", "Second", "Fourth"]
    assert table.row_numbers == (2, 3, 5)


# Blank rows between the header and the first data row: rows 2 and 3 are
# empty, so the data starts at row 4.

LATE_ROWS = [
    ["title", "context_key"],
    ["", ""],
    ["", ""],
    ["Fourth", "4"],
    ["Fifth", "5"],
]


def _late_csv(tmp_path):
    path = tmp_path / "late.csv"
    path.write_text("title,context_key\n,\n,\nFourth,4\nFifth,5\n")
    return path


def _late_csv_with_empty_lines(tmp_path):
    path = tmp_path / "late.csv"
    path.write_text("title,context_key\n\n\nFourth,4\nFifth,5\n")
    return path


def _late_xlsx(tmp_path):
    import openpyxl

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "late"
    for r, row in enumerate(LATE_ROWS, start=1):
        for c, value in enumerate(row, start=1):
            if value:
                sheet.cell(row=r, column=c).value = value
    path = tmp_path / "late.xlsx"
    book.save(str(path))
    return path


def _late_xls(tmp_path):
    import xlwt

    book = xlwt.Workbook()
    sheet = book.add_sheet("late")
    for r, row in enumerate(LATE_ROWS):
        for c, value in enumerate(row):
            if value:
                sheet.write(r, c, value)
    path = tmp_path / "late.xls"
    book.save(str(path))
    return path


@pytest.mark.parametrize(
    "make", [_late_csv, _late_csv_with_empty_lines, _late_xlsx, _late_xls]
)
def test_blank_rows_before_the_first_data_row_are_counted_in_the_numbering(make, tmp_path):
    table = read_workbook(make(tmp_path)).tables[0]
    assert [row["title"] for row in table.rows] == ["Fourth", "Fifth"]
    assert table.row_numbers == (4, 5)


@pytest.mark.parametrize("filename", ["mini.csv", "mini.xls", "mini.xlsx"])
def test_first_data_row_is_row_two(filename):
    table = read_workbook(FIXTURES / filename).tables[0]
    assert table.row_numbers == (2, 3)


def test_a_csv_cell_holding_line_breaks_is_still_one_row(tmp_path):
    path = tmp_path / "lines.csv"
    path.write_text('title,context_key\n"One\nand a half",1\nTwo,2\n')
    table = read_workbook(path).tables[0]
    assert table.row_numbers == (2, 3)


def test_every_sheet_of_a_workbook_is_numbered_from_its_own_header(tmp_path):
    import openpyxl

    book = openpyxl.Workbook()
    first = book.active
    first.title = "one"
    first.append(["title"])
    first.append(["A"])
    second = book.create_sheet("two")
    second.append(["title"])
    second.append([None])
    second.append(["B"])
    path = tmp_path / "two.xlsx"
    book.save(str(path))
    tables = read_workbook(path).tables
    assert [table.row_numbers for table in tables] == [(2,), (3,)]


def test_an_empty_file_has_no_row_numbers(tmp_path):
    path = tmp_path / "empty.csv"
    path.write_text("")
    assert read_workbook(path).tables[0].row_numbers == ()


def test_a_table_made_without_row_numbers_has_none():
    from bepress_importer.readers import Table

    table = Table(name="t", columns=("a",), rows=({"a": "1"},))
    assert table.row_numbers == ()
