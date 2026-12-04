"""Behavioural tests for testing.rows: a workbook and a profile in → the rows
the profile imports, each with where it is in the spreadsheet."""

import pytest

from bepress_importer.convert import convert_workbook
from bepress_importer.profiles import load_profile
from bepress_importer.readers import Table, Workbook, read_workbook
from bepress_importer.testing.rows import KeptRow, WorkbookRows, column_letter, kept_rows

AS_OF = "2026-12-04"

# Two selected groups, each keeping only published rows; no catch-all.
ROUTED = """
[profile]
name = "routed"

[defaults]
record_id.column = "context_key"

[[sheet]]
match = "*"
collection = "journals"
require_columns = ["context_key", "publication"]
select = { column = "publication", values = ["fac_journ", "tnp_journ"] }

  [sheet.filter]
  column = "state"
  keep = ["published"]

  [sheet.resource_type]
  constant = "textDocument-journalArticle"

  [[sheet.field]]
  source = "title"
  target = "/metadata/title"

[[sheet]]
match = "*"
collection = "theses"
require_columns = ["context_key", "publication"]
select = { column = "publication", values = ["masters_theses"] }

  [sheet.filter]
  column = "state"
  keep = ["published"]

  [sheet.resource_type]
  constant = "textDocument-thesis"

  [[sheet.field]]
  source = "title"
  target = "/metadata/title"
"""

# One selected group and a catch-all that names its collections from a column.
CATCH_ALL = """
[profile]
name = "catch-all"

[[sheet]]
match = "*"
collection = "journals"
select = { column = "publication", values = ["fac_journ"] }

  [[sheet.field]]
  source = "title"
  target = "/metadata/title"

[[sheet]]
match = "*"
collection = "inventory"
collection_column = "publication"

  [sheet.filter]
  column = "state"
  keep = ["published"]

  [[sheet.field]]
  source = "title"
  target = "/metadata/title"
"""

# A block with neither a select nor a collection column.
PLAIN = """
[profile]
name = "plain"

[[sheet]]
match = "*"
{collection}

  [[sheet.field]]
  source = "title"
  target = "/metadata/title"
"""

INVENTORY_CSV = (
    "title,publication,state,context_key\n"  # row 1
    "An article,fac_journ,published,101\n"  # row 2
    "A thesis,masters_theses,published,201\n"  # row 3
    "A withdrawn article,fac_journ,withdrawn,102\n"  # row 4
    ",,,\n"  # row 5, blank
    "Another article,tnp_journ,published, 103 \n"  # row 6
    "Nobody's row,student_work,published,301\n"  # row 7, no block takes it
    "A pending thesis,masters_theses,pending,202\n"  # row 8
    "A last article,fac_journ,published,104\n"  # row 9
)


def profile_from(tmp_path, text, name="profile.toml"):
    path = tmp_path / name
    path.write_text(text)
    return load_profile(path)


def workbook_from(tmp_path, text, name="inventory.csv"):
    path = tmp_path / name
    path.write_text(text)
    return read_workbook(path)


def converted_ids(workbook, profile):
    result = convert_workbook(workbook, profile, as_of=AS_OF)
    return sorted(
        identifier["identifier"]
        for records in result.collections.values()
        for record in records
        for identifier in record["metadata"]["identifiers"]
        if identifier["scheme"] == "import-recid"
    )


@pytest.mark.parametrize(
    "index, letter",
    [(0, "A"), (1, "B"), (25, "Z"), (26, "AA"), (27, "AB"), (51, "AZ"), (52, "BA"),
     (584, "VM"), (701, "ZZ"), (702, "AAA")],
)
def test_column_letter_counts_as_a_spreadsheet_does(index, letter):
    assert column_letter(index) == letter


def test_kept_rows_are_the_rows_convert_makes_records_of(tmp_path):
    workbook = workbook_from(tmp_path, INVENTORY_CSV)
    profile = profile_from(tmp_path, ROUTED)
    found = kept_rows(workbook, profile)
    assert isinstance(found, WorkbookRows)
    assert sorted(row.source_id for row in found.kept) == converted_ids(workbook, profile)
    assert sorted(row.source_id for row in found.kept) == ["101", "103", "104", "201"]


def test_each_kept_row_has_its_true_row_number_and_sheet(tmp_path):
    found = kept_rows(workbook_from(tmp_path, INVENTORY_CSV), profile_from(tmp_path, ROUTED))
    assert [(row.source_id, row.row_number) for row in found.kept] == [
        ("101", 2), ("201", 3), ("103", 6), ("104", 9),
    ]
    assert {row.sheet for row in found.kept} == {"inventory"}


def test_kept_rows_come_in_workbook_order_whatever_block_takes_them(tmp_path):
    found = kept_rows(workbook_from(tmp_path, INVENTORY_CSV), profile_from(tmp_path, ROUTED))
    numbers = [row.row_number for row in found.kept]
    assert numbers == sorted(numbers)


def test_each_kept_row_names_the_block_it_is_routed_to(tmp_path):
    profile = profile_from(tmp_path, ROUTED)
    found = kept_rows(workbook_from(tmp_path, INVENTORY_CSV), profile)
    blocks = {row.source_id: row.block for row in found.kept}
    assert blocks["101"] is profile.sheets[0]
    assert blocks["103"] is profile.sheets[0]
    assert blocks["201"] is profile.sheets[1]


def test_a_kept_row_carries_every_column_and_its_cells(tmp_path):
    found = kept_rows(workbook_from(tmp_path, INVENTORY_CSV), profile_from(tmp_path, ROUTED))
    row = found.kept[0]
    assert isinstance(row, KeptRow)
    assert row.columns == ("title", "publication", "state", "context_key")
    assert row.cells == {
        "title": "An article", "publication": "fac_journ", "state": "published",
        "context_key": "101",
    }


def test_rows_read_counts_the_dropped_rows_but_not_blank_ones(tmp_path):
    found = kept_rows(workbook_from(tmp_path, INVENTORY_CSV), profile_from(tmp_path, ROUTED))
    # seven rows hold something: four kept, two filtered out, one no block
    # takes; the blank one is no row at all
    assert found.rows_read == 7
    assert len(found.kept) == 4


def test_series_is_the_value_the_select_routes_on(tmp_path):
    found = kept_rows(workbook_from(tmp_path, INVENTORY_CSV), profile_from(tmp_path, ROUTED))
    assert {row.source_id: row.series for row in found.kept} == {
        "101": "fac_journ", "201": "masters_theses", "103": "tnp_journ", "104": "fac_journ",
    }


CATCH_ALL_CSV = (
    "title,publication,state,context_key\n"
    "An article,fac_journ,published,1\n"
    "A poster,student_posters,published,2\n"
    "A stray,,published,3\n"
    "A talk,fac_talks,published,4\n"
    "A hidden talk,fac_talks,withdrawn,5\n"
)


def test_series_of_a_catch_all_row_is_its_collection_column(tmp_path):
    workbook = workbook_from(tmp_path, CATCH_ALL_CSV)
    profile = profile_from(tmp_path, CATCH_ALL)
    found = kept_rows(workbook, profile)
    series = {row.source_id: row.series for row in found.kept}
    assert series["1"] == "fac_journ"
    assert series["2"] == "student_posters"
    assert series["4"] == "fac_talks"
    assert sorted(series) == converted_ids(workbook, profile)


def test_series_falls_back_to_the_collection_name_when_the_cell_is_blank(tmp_path):
    found = kept_rows(
        workbook_from(tmp_path, CATCH_ALL_CSV), profile_from(tmp_path, CATCH_ALL)
    )
    series = {row.source_id: row.series for row in found.kept}
    assert series["3"] == "inventory"


def test_series_of_a_plain_block_is_its_collection_name(tmp_path):
    profile = profile_from(tmp_path, PLAIN.format(collection='collection = "everything"'))
    found = kept_rows(workbook_from(tmp_path, CATCH_ALL_CSV), profile)
    assert {row.series for row in found.kept} == {"everything"}
    assert len(found.kept) == 5


def test_series_is_empty_when_the_block_names_nothing(tmp_path):
    profile = profile_from(tmp_path, PLAIN.format(collection=""))
    found = kept_rows(workbook_from(tmp_path, CATCH_ALL_CSV), profile)
    assert {row.series for row in found.kept} == {""}


def test_a_row_without_an_id_is_kept_with_an_empty_source_id(tmp_path):
    workbook = workbook_from(
        tmp_path,
        "title,publication,state,context_key\n"
        "No id,fac_journ,published,\n"
        "Has one,fac_journ,published,7\n",
    )
    found = kept_rows(workbook, profile_from(tmp_path, ROUTED))
    assert [(row.source_id, row.row_number) for row in found.kept] == [("", 2), ("7", 3)]


def two_sheet_workbook(tmp_path):
    import openpyxl

    book = openpyxl.Workbook()
    first = book.active
    first.title = "Content Inventory"
    first.append(["title", "publication", "state", "context_key"])
    first.append(["An article", "fac_journ", "published", 11])
    first.append([None, None, None, None])
    first.append(["A thesis", "masters_theses", "published", 12])
    legend = book.create_sheet("Field Names")
    legend.append(["field", "meaning"])
    legend.append(["title", "The title of the work"])
    legend.append(["state", "published or withdrawn"])
    second = book.create_sheet("More")
    second.append(["context_key", "publication", "state", "title"])
    second.append([21, "fac_journ", "published", "A later article"])
    path = tmp_path / "inventory.xlsx"
    book.save(str(path))
    return read_workbook(path)


def test_a_sheet_no_block_matches_contributes_nothing(tmp_path):
    workbook = two_sheet_workbook(tmp_path)
    found = kept_rows(workbook, profile_from(tmp_path, ROUTED))
    assert [(row.sheet, row.source_id, row.row_number) for row in found.kept] == [
        ("Content Inventory", "11", 2), ("Content Inventory", "12", 4), ("More", "21", 2),
    ]
    # the legend sheet's two rows are not counted
    assert found.rows_read == 3


def test_columns_are_those_of_the_rows_own_sheet(tmp_path):
    found = kept_rows(two_sheet_workbook(tmp_path), profile_from(tmp_path, ROUTED))
    assert found.kept[0].columns == ("title", "publication", "state", "context_key")
    assert found.kept[2].columns == ("context_key", "publication", "state", "title")


def test_sheets_limits_the_rows_to_the_sheets_named(tmp_path):
    workbook = two_sheet_workbook(tmp_path)
    found = kept_rows(workbook, profile_from(tmp_path, ROUTED), sheets=("More",))
    assert [(row.sheet, row.source_id) for row in found.kept] == [("More", "21")]
    assert found.rows_read == 1


def test_a_workbook_the_profile_matches_nothing_of_is_empty(tmp_path):
    workbook = workbook_from(tmp_path, "field,meaning\ntitle,The title\n")
    found = kept_rows(workbook, profile_from(tmp_path, ROUTED))
    assert found == WorkbookRows(rows_read=0, kept=())


def test_a_table_without_row_numbers_is_numbered_from_its_header(tmp_path):
    # a table put together in code, not read from a file
    table = Table(
        name="t",
        columns=("title", "context_key"),
        rows=({"title": "A", "context_key": "1"}, {"title": "B", "context_key": "2"}),
    )
    profile = profile_from(tmp_path, PLAIN.format(collection='collection = "c"'))
    found = kept_rows(Workbook(tables=(table,)), profile)
    assert [(row.source_id, row.row_number) for row in found.kept] == [("1", 2), ("2", 3)]
