"""Behavioural tests for the data file of a testing framework: rows and
records in, a SQLite file as recordcheck/schema.sql describes it out."""

import hashlib
import json
import os
import sqlite3
import stat
from pathlib import Path

import openpyxl
import pytest

from bepress_importer.manifest import CollectionSpec
from bepress_importer.profiles import load_profile
from bepress_importer.readers import read_workbook
from bepress_importer.testing.describe import label_for
from bepress_importer.testing.rows import kept_rows
from bepress_importer.testing.scaffold import template_dir
from bepress_importer.testing.snapshot import (
    CollectionData,
    Unmatched,
    match,
    write_snapshot,
)

HOST = "https://works.example.org"

PROFILE = """
[profile]
name = "check"

[defaults]
record_id.column = "context_key"

[defaults.author_columns]
prefix = "author"
max = 2

[[sheet]]
match = "*"
collection = "works"
select = { column = "publication", values = ["fac_journ", "theses"] }

  [sheet.filter]
  column = "state"
  keep = ["published"]

  [sheet.resource_type]
  column = "document_type"
  map = { article = "textDocument-journalArticle", thesis = "textDocument-thesis" }

  [[sheet.field]]
  source = "title"
  target = "/metadata/title"

  [[sheet.field]]
  source = "abstract"
  target = "/metadata/description"

  [[sheet.field]]
  source = "university"
  target = "/custom_fields/thesis:thesis/university"
"""

FILES = """
[files]
s3 = "s3://an-archive/of/files/"
url_column = "front_end_url"
fulltext_column = "has_fulltext"
original_column = "native_filename"
supplemental_column = "supplemental_filenames"
download_column = "download_url"
"""

COLUMNS = ("title,abstract,publication,state,document_type,author1_fname,author1_lname,"
           "author1_email,submitted_by,context_key,university,spare")


def sheet(*rows: str) -> str:
    """A csv file of these rows under the header."""
    return "\n".join((COLUMNS, *rows)) + "\n"


WORKS = sheet(
    # row 2
    ("On Bison,<p>Grazing &amp; herds</p>,fac_journ,published,article,Ada,Okafor,"
     "ada@example.edu,A. Clerk,101,,"),
    # row 3: a thesis
    ("Prairie Séance,,theses,published,thesis,Bo,Lindqvist,bo@example.edu,,201,"
     "Example University,"),
    # row 4: not imported
    "Withdrawn,,fac_journ,withdrawn,article,Cy,Marsh,,,102,,",
    # row 5
    "Herd Memory,,fac_journ,published,article,Di,Novak,,,103,,",
    # row 6
    "Winter Range,,fac_journ,published,article,Ed,Pryor,,,9,,",
)


def record(recid, kc_id=None, title="A title", kind="textDocument-journalArticle",
           kind_name="Journal article", updated="2026-11-01T00:00:00+00:00",
           scheme="import-recid", **metadata):
    """A record as the server's API gives it."""
    kc_id = kc_id or f"kc-{recid}"
    found = {
        "id": kc_id, "created": "2026-10-01T00:00:00+00:00", "updated": updated,
        "links": {"self_html": f"{HOST}/records/{kc_id}"},
        "metadata": {
            "resource_type": {"id": kind, "title": {"en": kind_name}},
            "identifiers": [{"identifier": recid, "scheme": scheme}],
            "creators": [{"person_or_org": {"type": "personal", "name": "Okafor, Ada",
                                            "given_name": "Ada", "family_name": "Okafor"}}],
            "publication_date": "2020",
            **metadata,
        },
        "custom_fields": {},
        "access": {"record": "public", "files": "public"},
        "files": {"enabled": False},
        "parent": {"communities": {"default": "uuid-inst-works"}},
    }
    if title is not None:
        found["metadata"]["title"] = title
    return found


def collection(tmp_path, records=(), text=WORKS, profile=PROFILE, slug="inst-works",
               name="Works", parent="inst", file="works.csv"):
    """One collection of a manifest, its workbook read and its records given."""
    (tmp_path / file).write_text(text, encoding="utf-8")
    (tmp_path / "profile.toml").write_text(profile, encoding="utf-8")
    loaded = load_profile(tmp_path / "profile.toml")
    return CollectionData(
        spec=CollectionSpec(name=name, slug=slug, parent=parent,
                            file=str(tmp_path / file)),
        server_url=f"{HOST}/collections/{slug}",
        profile=loaded,
        rows=kept_rows(read_workbook(tmp_path / file), loaded),
        records=tuple(records),
    )


def parent_collection(slug="inst", name="Institution"):
    return CollectionData(spec=CollectionSpec(name=name, slug=slug),
                          server_url=f"{HOST}/collections/{slug}")


META = {"title": "Inst import check", "manifest": "inst", "server_url": HOST,
        "generated_at": "2026-12-04T10:00:00+00:00", "per_kind": "3", "percent": "10.0",
        "seed": "inst", "importer_version": "1.2.3"}


def written(tmp_path, collections, withhold=(), meta=META, name="testing.sqlite3"):
    """Write the data file and open it."""
    path = tmp_path / name
    write_snapshot(path, meta, collections, withhold=withhold)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def matched_and_sampled(tmp_path, records, **kwargs):
    """A collection whose every matched pair is in the sample."""
    data = collection(tmp_path, records, **kwargs)
    match(data)
    data.sampled = list(data.matched)
    return data


def rows_of(connection, table, order="rowid"):
    return [dict(row) for row in connection.execute(f"SELECT * FROM {table} ORDER BY {order}")]


def record_row(connection, key):
    (row,) = connection.execute("SELECT * FROM records WHERE key = ?", (key,)).fetchall()
    return dict(row)


def source_of(connection, key):
    return json.loads(record_row(connection, key)["source_json"])


def imported_of(connection, key):
    return json.loads(record_row(connection, key)["imported_json"])


def cell(source, column):
    (found,) = [entry for entry in source if entry["column"] == column]
    return found


def field_at(imported, pointer):
    (found,) = [entry for entry in imported["fields"] if entry["pointer"] == pointer]
    return found


class TestMatching:
    def test_a_row_pairs_with_the_record_carrying_its_id(self, tmp_path):
        data = collection(tmp_path, [record("103"), record("101"), record("201"),
                                     record("9")])
        match(data)
        assert [(row.source_id, found["id"]) for row, found in data.matched] == [
            ("101", "kc-101"), ("201", "kc-201"), ("103", "kc-103"), ("9", "kc-9"),
        ]
        assert data.unmatched == []

    def test_the_pairs_carry_the_rows_place_in_the_spreadsheet(self, tmp_path):
        data = collection(tmp_path, [record("101"), record("103")])
        match(data)
        assert [(row.source_id, row.row_number) for row, _ in data.matched] == [
            ("101", 2), ("103", 5),
        ]

    def test_the_same_value_under_another_scheme_is_not_a_match(self, tmp_path):
        data = collection(tmp_path, [record("101", scheme="isbn")])
        match(data)
        assert data.matched == []
        kinds = [(u.kind, u.source_id or u.server_id) for u in data.unmatched]
        assert ("row-without-record", "101") in kinds
        assert ("record-without-row", "kc-101") in kinds

    def test_of_two_records_with_one_id_the_one_changed_last_is_taken(self, tmp_path):
        data = collection(tmp_path, [
            record("101", kc_id="kc-new", updated="2026-12-01T09:30:00+00:00"),
            record("101", kc_id="kc-old", updated="2026-11-01T09:30:00+00:00"),
            record("103", kc_id="kc-b-old", updated="2026-11-01T09:30:00+00:00"),
            record("103", kc_id="kc-b-new", updated="2026-12-01T09:30:00+00:00"),
        ])
        match(data)
        assert [found["id"] for _, found in data.matched] == ["kc-new", "kc-b-new"]

    def test_the_record_passed_over_is_listed_as_having_no_row(self, tmp_path):
        data = collection(tmp_path, [
            record("101", kc_id="kc-new", updated="2026-12-01T09:30:00+00:00"),
            record("101", kc_id="kc-old", updated="2026-11-01T09:30:00+00:00"),
        ])
        match(data)
        assert [u.server_id for u in data.unmatched if u.kind == "record-without-row"] == [
            "kc-old",
        ]

    def test_a_row_with_no_record_is_listed_with_where_it_is(self, tmp_path):
        data = collection(tmp_path, [record("101"), record("201"), record("9")])
        match(data)
        assert data.unmatched == [
            Unmatched(kind="row-without-record", source_id="103", sheet="works",
                      row_number=5),
        ]

    def test_a_record_with_no_row_is_listed_with_its_id_address_and_title(self, tmp_path):
        data = collection(tmp_path, [
            record("101"), record("201"), record("103"), record("9"),
            record("777", title="Nobody's Record"),
        ])
        match(data)
        assert data.unmatched == [
            Unmatched(kind="record-without-row", source_id="777", server_id="kc-777",
                      server_url=f"{HOST}/records/kc-777", title="Nobody's Record"),
        ]

    def test_a_record_of_a_row_the_profile_drops_has_no_row(self, tmp_path):
        data = collection(tmp_path, [record("102")])
        match(data)
        assert data.matched == []
        assert [u.server_id for u in data.unmatched if u.kind == "record-without-row"] == [
            "kc-102",
        ]

    def test_a_record_with_no_identifiers_or_title_is_listed_without_error(self, tmp_path):
        bare = {"id": "kc-bare", "metadata": {}}
        data = collection(tmp_path, [bare, {"id": "kc-barer"}])
        match(data)
        assert [(u.server_id, u.title, u.server_url) for u in data.unmatched
                if u.kind == "record-without-row"] == [("kc-bare", "", ""), ("kc-barer", "", "")]

    def test_a_blank_id_does_not_crash_and_is_a_row_without_a_record(self, tmp_path):
        text = sheet(
            "Has An Id,,fac_journ,published,article,,,,,101,,",
            "Has None,,fac_journ,published,article,,,,,,,",
            "Has Spaces,,fac_journ,published,article,,,,,   ,,",
        )
        data = collection(tmp_path, [record("101"), record("", kc_id="kc-blank")], text=text)
        match(data)
        assert [(row.source_id, found["id"]) for row, found in data.matched] == [
            ("101", "kc-101"),
        ]
        assert [(u.kind, u.source_id, u.row_number) for u in data.unmatched
                if u.kind == "row-without-record"] == [
            ("row-without-record", "", 3), ("row-without-record", "", 4),
        ]
        assert [u.server_id for u in data.unmatched if u.kind == "record-without-row"] == [
            "kc-blank",
        ]

    def test_of_rows_repeating_an_id_the_first_is_paired(self, tmp_path):
        text = sheet(
            "The First,,fac_journ,published,article,,,,,101,,",
            "The Second,,fac_journ,published,article,,,,,101,,",
            "The Third,,theses,published,thesis,,,,,101,,",
        )
        data = collection(tmp_path, [record("101")], text=text)
        match(data)
        assert [(row.row_number, found["id"]) for row, found in data.matched] == [
            (2, "kc-101"),
        ]
        assert data.unmatched == [
            Unmatched(kind="row-without-record", source_id="101", sheet="works",
                      row_number=3),
            Unmatched(kind="row-without-record", source_id="101", sheet="works",
                      row_number=4),
        ]

    def test_matching_again_starts_afresh(self, tmp_path):
        data = collection(tmp_path, [record("101")])
        match(data)
        match(data)
        assert len(data.matched) == 1
        assert len(data.unmatched) == 3

    def test_a_collection_with_no_workbook_has_only_records_without_rows(self):
        data = parent_collection()
        data.records = (record("101"),)
        match(data)
        assert data.matched == []
        assert [u.kind for u in data.unmatched] == ["record-without-row"]


class TestTheFile:
    def test_it_has_the_tables_of_the_schema(self, tmp_path):
        connection = written(tmp_path, [parent_collection()])
        expected = sqlite3.connect(":memory:")
        expected.executescript(
            (template_dir() / "recordcheck" / "schema.sql").read_text(encoding="utf-8")
        )
        listing = "SELECT type, name, sql FROM sqlite_master ORDER BY name"
        assert [tuple(row) for row in connection.execute(listing)] == (
            expected.execute(listing).fetchall()
        )

    def test_meta_holds_what_it_was_given(self, tmp_path):
        connection = written(tmp_path, [parent_collection()])
        assert dict(connection.execute("SELECT key, value FROM meta").fetchall()) == META

    def test_the_folder_it_goes_in_is_made(self, tmp_path):
        write_snapshot(tmp_path / "a" / "data" / "testing.sqlite3", META, [parent_collection()])
        assert (tmp_path / "a" / "data" / "testing.sqlite3").is_file()

    def test_a_path_given_as_text_is_taken(self, tmp_path):
        write_snapshot(str(tmp_path / "testing.sqlite3"), META, [parent_collection()])
        assert (tmp_path / "testing.sqlite3").is_file()

    def test_writing_over_a_file_replaces_it(self, tmp_path):
        first = matched_and_sampled(tmp_path, [record("101"), record("103")])
        written(tmp_path, [parent_collection(), first]).close()
        second = matched_and_sampled(tmp_path, [record("201", kind="textDocument-thesis")])
        connection = written(tmp_path, [parent_collection(), second],
                             meta={**META, "seed": "other"})
        assert [row["key"] for row in rows_of(connection, "records")] == ["inst-works:201"]
        assert connection.execute(
            "SELECT value FROM meta WHERE key = 'seed'").fetchone()[0] == "other"
        assert connection.execute("SELECT count(*) FROM collections").fetchone()[0] == 2

    def test_writing_over_something_that_is_no_data_file_replaces_it(self, tmp_path):
        (tmp_path / "testing.sqlite3").write_bytes(b"not a database at all")
        connection = written(tmp_path, [parent_collection()])
        assert len(rows_of(connection, "collections")) == 1

    @pytest.mark.parametrize("umask, mode", [(0o077, 0o600), (0o022, 0o644)])
    def test_it_has_the_permissions_the_umask_asks_for(self, tmp_path, umask, mode):
        before = os.umask(umask)
        try:
            write_snapshot(tmp_path / "testing.sqlite3", META, [parent_collection()])
            after = os.umask(umask)
        finally:
            os.umask(before)
        assert stat.S_IMODE((tmp_path / "testing.sqlite3").stat().st_mode) == mode
        assert after == umask

    def test_a_write_that_fails_leaves_the_earlier_file_and_nothing_else(self, tmp_path):
        folder = tmp_path / "data"
        write_snapshot(folder / "testing.sqlite3", META, [parent_collection()])
        before = (folder / "testing.sqlite3").read_bytes()
        twice = [parent_collection(), parent_collection()]  # one slug, two rows
        with pytest.raises(sqlite3.IntegrityError):
            write_snapshot(folder / "testing.sqlite3", META, twice)
        assert (folder / "testing.sqlite3").read_bytes() == before
        assert [path.name for path in folder.iterdir()] == ["testing.sqlite3"]

    def test_nothing_else_is_left_beside_it(self, tmp_path):
        folder = tmp_path / "data"
        write_snapshot(folder / "testing.sqlite3", META,
                       [parent_collection(), matched_and_sampled(tmp_path, [record("101")])])
        assert [path.name for path in folder.iterdir()] == ["testing.sqlite3"]


class TestCollections:
    @pytest.fixture
    def connection(self, tmp_path):
        data = collection(tmp_path, [record("101"), record("103"), record("9"),
                                     record("777")])
        match(data)
        data.sampled = data.matched[:2]
        return written(tmp_path, [parent_collection(), data])

    def test_there_is_a_row_for_each_in_the_order_given(self, connection):
        assert [(row["slug"], row["name"], row["position"])
                for row in rows_of(connection, "collections", "position")] == [
            ("inst", "Institution", 0), ("inst-works", "Works", 1),
        ]

    def test_a_collection_with_a_workbook_carries_its_counts(self, connection):
        row = rows_of(connection, "collections", "position")[1]
        assert (row["rows_read"], row["rows_kept"], row["server_records"], row["matched"],
                row["sampled"]) == (5, 4, 4, 3, 2)

    def test_it_names_its_workbook_by_file_name_only(self, connection):
        row = rows_of(connection, "collections", "position")[1]
        assert row["workbook"] == "works.csv"

    def test_it_names_its_parent_and_its_page_on_the_server(self, connection):
        row = rows_of(connection, "collections", "position")[1]
        assert row["parent_slug"] == "inst"
        assert row["server_url"] == f"{HOST}/collections/inst-works"

    def test_a_parent_has_no_workbook_and_zero_counts(self, connection):
        row = rows_of(connection, "collections", "position")[0]
        assert row["parent_slug"] is None
        assert row["workbook"] is None
        assert (row["rows_read"], row["rows_kept"], row["server_records"], row["matched"],
                row["sampled"]) == (0, 0, 0, 0, 0)

    def test_what_is_left_over_is_listed(self, connection):
        assert [
            {key: row[key] for key in ("collection_slug", "kind", "source_id", "sheet",
                                       "row_number", "server_id", "server_url", "title")}
            for row in rows_of(connection, "unmatched", "id")
        ] == [
            {"collection_slug": "inst-works", "kind": "row-without-record",
             "source_id": "201", "sheet": "works", "row_number": 3, "server_id": "",
             "server_url": "", "title": ""},
            {"collection_slug": "inst-works", "kind": "record-without-row",
             "source_id": "777", "sheet": "", "row_number": None, "server_id": "kc-777",
             "server_url": f"{HOST}/records/kc-777", "title": "A title"},
        ]


class TestRecords:
    @pytest.fixture
    def connection(self, tmp_path):
        data = matched_and_sampled(tmp_path, [
            record("101", title="On Bison", description="<p>Grazing &amp; herds</p>"),
            record("201", title="Prairie Séance", kind="textDocument-thesis",
                   kind_name="Thesis"),
            record("103", title="Herd Memory"),
            record("9", title="Winter Range"),
        ])
        return written(tmp_path, [parent_collection(), data])

    def test_only_the_sampled_pairs_are_in_the_file(self, tmp_path):
        data = collection(tmp_path, [record("101"), record("103"), record("9")])
        match(data)
        data.sampled = [data.matched[1]]
        connection = written(tmp_path, [data])
        assert [row["key"] for row in rows_of(connection, "records")] == ["inst-works:103"]

    def test_a_record_says_what_it_is_and_where_it_came_from(self, connection):
        row = record_row(connection, "inst-works:201")
        assert {key: row[key] for key in (
            "collection_slug", "series", "resource_type", "resource_type_label", "title",
            "source_id", "workbook", "sheet", "row_number", "server_id", "server_url",
        )} == {
            "collection_slug": "inst-works", "series": "theses",
            "resource_type": "textDocument-thesis", "resource_type_label": "Thesis",
            "title": "Prairie Séance", "source_id": "201", "workbook": "works.csv",
            "sheet": "works", "row_number": 3, "server_id": "kc-201",
            "server_url": f"{HOST}/records/kc-201",
        }

    def test_they_are_by_series_and_type_then_in_spreadsheet_order(self, connection):
        ordered = rows_of(connection, "records", "position")
        # Rows 2, 5 and 6 of the sheet, then the thesis on row 3.
        assert [row["key"] for row in ordered] == [
            "inst-works:101", "inst-works:103", "inst-works:9", "inst-works:201",
        ]
        assert [row["row_number"] for row in ordered] == [2, 5, 6, 3]
        positions = [row["position"] for row in ordered]
        assert positions == sorted(set(positions))

    def test_the_order_does_not_depend_on_the_order_of_the_sample(self, tmp_path):
        data = matched_and_sampled(tmp_path, [record("101"), record("103"), record("9")])
        data.sampled.reverse()
        connection = written(tmp_path, [data])
        assert [row["key"] for row in rows_of(connection, "records", "position")] == [
            "inst-works:101", "inst-works:103", "inst-works:9",
        ]

    def test_rows_of_several_sheets_go_by_sheet_name_then_row(self, tmp_path):
        book = openpyxl.Workbook()
        cells = {
            "Later": [("Late One", "30"), ("Late Two", "10")],
            "Earlier": [("Early One", "40"), ("Early Two", "20")],
        }
        for name, rows in cells.items():
            page = book.create_sheet(name)
            page.append(COLUMNS.split(","))
            for title, recid in rows:
                page.append([title, "", "fac_journ", "published", "article", "Ada",
                             "Okafor", "", "", recid, "", ""])
        del book["Sheet"]
        book.save(tmp_path / "works.xlsx")
        (tmp_path / "profile.toml").write_text(PROFILE, encoding="utf-8")
        profile = load_profile(tmp_path / "profile.toml")
        data = CollectionData(
            spec=CollectionSpec(name="Works", slug="inst-works", parent="inst",
                                file=str(tmp_path / "works.xlsx")),
            profile=profile,
            rows=kept_rows(read_workbook(tmp_path / "works.xlsx"), profile),
            records=tuple(record(recid) for recid in ("10", "20", "30", "40")),
        )
        match(data)
        data.sampled = list(data.matched)
        ordered = rows_of(written(tmp_path, [data]), "records", "position")
        assert [(row["sheet"], row["row_number"], row["source_id"]) for row in ordered] == [
            ("Earlier", 2, "40"), ("Earlier", 3, "20"), ("Later", 2, "30"), ("Later", 3, "10"),
        ]

    def test_positions_run_on_from_one_collection_to_the_next(self, tmp_path):
        (tmp_path / "one").mkdir()
        (tmp_path / "two").mkdir()
        one = matched_and_sampled(tmp_path / "one", [record("101"), record("103")],
                                  slug="inst-one")
        two = matched_and_sampled(tmp_path / "two", [record("101"), record("103")],
                                  slug="inst-two")
        connection = written(tmp_path, [one, two])
        assert [row["key"] for row in rows_of(connection, "records", "position")] == [
            "inst-one:101", "inst-one:103", "inst-two:101", "inst-two:103",
        ]

    def test_a_record_with_no_title_says_so(self, tmp_path):
        data = matched_and_sampled(tmp_path, [record("101", title=None)])
        connection = written(tmp_path, [data])
        assert record_row(connection, "inst-works:101")["title"] == "(no title)"

    def test_a_record_with_no_type_or_address_is_written_without_error(self, tmp_path):
        bare = {"id": "kc-101",
                "metadata": {"identifiers": [{"identifier": "101",
                                              "scheme": "import-recid"}]}}
        data = matched_and_sampled(tmp_path, [bare])
        connection = written(tmp_path, [data])
        row = record_row(connection, "inst-works:101")
        assert (row["resource_type"], row["server_url"], row["server_id"]) == (
            "", "", "kc-101")


class TestTheRowAsItIsShown:
    @pytest.fixture
    def connection(self, tmp_path):
        data = matched_and_sampled(tmp_path, [
            record("101", title="On Bison"),
            record("201", title="Prairie Séance", kind="textDocument-thesis",
                   kind_name="Thesis"),
        ])
        return written(tmp_path, [data])

    def test_only_filled_cells_are_listed_in_spreadsheet_order(self, connection):
        assert [entry["column"] for entry in source_of(connection, "inst-works:101")] == [
            "title", "abstract", "publication", "state", "document_type", "author1_fname",
            "author1_lname", "author1_email", "submitted_by", "context_key",
        ]
        assert [entry["column"] for entry in source_of(connection, "inst-works:201")] == [
            "title", "publication", "state", "document_type", "author1_fname",
            "author1_lname", "author1_email", "context_key", "university",
        ]

    def test_each_cell_has_its_columns_letter(self, connection):
        source = source_of(connection, "inst-works:201")
        assert [(entry["column"], entry["letter"]) for entry in source] == [
            ("title", "A"), ("publication", "C"), ("state", "D"), ("document_type", "E"),
            ("author1_fname", "F"), ("author1_lname", "G"), ("author1_email", "H"),
            ("context_key", "J"), ("university", "K"),
        ]

    def test_each_cell_has_its_value_as_the_spreadsheet_holds_it(self, connection):
        source = source_of(connection, "inst-works:101")
        assert cell(source, "title")["value"] == "On Bison"
        assert cell(source, "abstract")["value"] == "<p>Grazing &amp; herds</p>"

    def test_a_cell_names_the_field_its_column_feeds(self, connection):
        source = source_of(connection, "inst-works:101")
        assert cell(source, "title")["targets"] == [
            {"pointer": "/metadata/title", "label": "Title"},
        ]
        assert cell(source, "title")["role"] is None

    def test_a_target_is_labelled_as_the_record_labels_that_field(self, connection):
        source = source_of(connection, "inst-works:201")
        assert cell(source, "university")["targets"] == [
            {"pointer": "/custom_fields/thesis:thesis",
             "label": label_for("/custom_fields/thesis:thesis")},
        ]
        assert {"pointer": "/metadata/creators", "label": label_for("/metadata/creators")} in (
            cell(source, "author1_fname")["targets"]
        )

    def test_a_column_feeding_several_fields_names_each(self, tmp_path):
        twice = PROFILE + """
  [[sheet.field]]
  source = "abstract"
  target = "/metadata/copyright"
"""
        data = matched_and_sampled(tmp_path, [record("101", title="On Bison")],
                                   profile=twice)
        connection = written(tmp_path, [data])
        targets = cell(source_of(connection, "inst-works:101"), "abstract")["targets"]
        assert targets == [
            {"pointer": "/metadata/description", "label": label_for("/metadata/description")},
            {"pointer": "/metadata/copyright", "label": label_for("/metadata/copyright")},
        ]

    def test_a_column_that_is_not_imported_has_no_targets(self, connection):
        entry = cell(source_of(connection, "inst-works:101"), "submitted_by")
        assert entry["targets"] == []
        assert entry["role"] is None

    def test_a_column_that_steers_the_import_says_what_it_does(self, connection):
        source = source_of(connection, "inst-works:101")
        for column in ("publication", "state"):
            assert isinstance(cell(source, column)["role"], str)
            assert cell(source, column)["role"].strip()
            assert cell(source, column)["targets"] == []

    def test_nothing_is_withheld_unless_asked(self, connection):
        source = source_of(connection, "inst-works:101")
        assert [entry["withheld"] for entry in source] == [False] * len(source)
        assert cell(source, "author1_email")["value"] == "ada@example.edu"

    def test_text_is_kept_as_text_not_as_escapes(self, connection):
        assert "Prairie Séance" in record_row(connection, "inst-works:201")["source_json"]
        assert "Prairie Séance" in record_row(connection, "inst-works:201")["imported_json"]


class TestTheRecordAsItIsShown:
    @pytest.fixture
    def connection(self, tmp_path):
        thesis = record("201", title="Prairie Séance", kind="textDocument-thesis",
                        kind_name="Thesis", description="Written in by hand")
        thesis["custom_fields"] = {"thesis:thesis": {"university": "Example University"}}
        data = matched_and_sampled(tmp_path, [
            record("101", title="On Bison", description="<p>Grazing &amp; herds</p>"),
            thesis,
        ])
        return written(tmp_path, [data])

    def test_it_has_the_fields_the_files_and_a_note(self, connection):
        imported = imported_of(connection, "inst-works:101")
        assert {"fields", "files", "files_note", "files_columns"} <= set(imported)
        assert isinstance(imported["files"], list)
        assert isinstance(imported["files_note"], str)

    def test_each_field_has_its_label_values_and_columns(self, connection):
        for entry in imported_of(connection, "inst-works:101")["fields"]:
            assert set(entry) >= {"pointer", "label", "values", "columns"}, entry
            assert isinstance(entry["columns"], list)

    def test_the_fields_are_the_records_own(self, connection):
        title = field_at(imported_of(connection, "inst-works:101"), "/metadata/title")
        assert title["label"] == "Title"
        assert [value["text"] for value in title["values"]] == ["On Bison"]

    def test_a_field_names_the_columns_that_feed_it(self, connection):
        imported = imported_of(connection, "inst-works:101")
        assert field_at(imported, "/metadata/title")["columns"] == ["title"]
        assert field_at(imported, "/metadata/description")["columns"] == ["abstract"]

    def test_a_field_fed_by_several_columns_names_them_in_spreadsheet_order(self, connection):
        creators = field_at(imported_of(connection, "inst-works:101"), "/metadata/creators")
        assert creators["columns"] == ["author1_fname", "author1_lname"]

    def test_a_column_that_is_blank_in_this_row_is_still_named(self, connection):
        # Row 3 has no abstract, and the record has a description all the same.
        assert "abstract" not in [
            entry["column"] for entry in source_of(connection, "inst-works:201")
        ]
        description = field_at(imported_of(connection, "inst-works:201"),
                               "/metadata/description")
        assert description["columns"] == ["abstract"]

    def test_a_field_deep_in_the_record_names_its_column(self, connection):
        thesis = field_at(imported_of(connection, "inst-works:201"),
                          "/custom_fields/thesis:thesis")
        assert thesis["columns"] == ["university"]

    def test_a_field_no_column_feeds_has_none(self, connection):
        date = field_at(imported_of(connection, "inst-works:101"),
                        "/metadata/publication_date")
        assert date["columns"] == []

    def test_without_file_columns_none_are_named(self, connection):
        assert imported_of(connection, "inst-works:101")["files_columns"] == []

    def test_the_columns_the_files_came_from_are_named(self, tmp_path):
        text = "title,context_key,publication,state,front_end_url,native_filename,spare\n" \
               "On Bison,101,fac_journ,published,https://dc.example.edu/fac_journ/1," \
               "bison.pdf,\n"
        with_files = record("101", title="On Bison")
        with_files["files"] = {
            "enabled": True, "count": 1, "total_bytes": 2048,
            "entries": {"bison.pdf": {"key": "bison.pdf", "size": 2048,
                                      "mimetype": "application/pdf"}},
        }
        data = matched_and_sampled(tmp_path, [with_files], text=text,
                                   profile=PROFILE + FILES)
        imported = imported_of(written(tmp_path, [data]), "inst-works:101")
        assert imported["files_columns"] == ["front_end_url", "native_filename"]
        assert [found["name"] for found in imported["files"]] == ["bison.pdf"]


class TestTheFingerprint:
    def fingerprints(self, tmp_path, records, text=WORKS, withhold=(), name="a.sqlite3"):
        data = matched_and_sampled(tmp_path, records, text=text)
        connection = written(tmp_path, [data], withhold=withhold, name=name)
        return {row["key"]: row["fingerprint"] for row in rows_of(connection, "records")}

    def test_it_is_the_start_of_the_hash_of_what_is_shown(self, tmp_path):
        data = matched_and_sampled(tmp_path, [record("101")])
        row = record_row(written(tmp_path, [data]), "inst-works:101")
        shown = (row["source_json"] + row["imported_json"]).encode("utf-8")
        assert row["fingerprint"] == hashlib.sha256(shown).hexdigest()[:16]

    def test_the_same_input_gives_the_same_fingerprints(self, tmp_path):
        records = [record("101"), record("103"), record("201")]
        assert self.fingerprints(tmp_path, records, name="a.sqlite3") == (
            self.fingerprints(tmp_path, records, name="b.sqlite3")
        )

    def test_a_changed_cell_changes_its_records_fingerprint_only(self, tmp_path):
        records = [record("101"), record("103")]
        before = self.fingerprints(tmp_path, records)
        after = self.fingerprints(tmp_path, records, name="b.sqlite3",
                                  text=WORKS.replace("A. Clerk", "B. Clerk"))
        assert after["inst-works:101"] != before["inst-works:101"]
        assert after["inst-works:103"] == before["inst-works:103"]

    def test_a_changed_field_changes_its_records_fingerprint_only(self, tmp_path):
        before = self.fingerprints(tmp_path, [record("101"), record("103")])
        after = self.fingerprints(
            tmp_path, [record("101"), record("103", title="A better title")],
            name="b.sqlite3",
        )
        assert after["inst-works:103"] != before["inst-works:103"]
        assert after["inst-works:101"] == before["inst-works:101"]

    def test_when_the_server_last_touched_a_record_does_not_change_it(self, tmp_path):
        before = self.fingerprints(tmp_path, [record("101")])
        after = self.fingerprints(
            tmp_path, [record("101", updated="2027-01-01T00:00:00+00:00")],
            name="b.sqlite3",
        )
        assert after == before

    def test_withholding_a_column_changes_it(self, tmp_path):
        before = self.fingerprints(tmp_path, [record("101")])
        after = self.fingerprints(tmp_path, [record("101")], name="b.sqlite3",
                                  withhold=("author*_email",))
        assert after != before


PREFIXED = PROFILE.replace(
    'record_id.column = "context_key"',
    'record_id.column = "context_key"\nrecord_id.prefix = "bisonworks"',
)


class TestAProfileWithAPrefix:
    """Records carry the profile's prefix on their id; rows, and everything
    the data file keeps of them, have the id the spreadsheet has."""

    IMPORT_ID = "/metadata/identifiers/import-recid"

    def fingerprint(self, folder, found, profile):
        folder.mkdir()
        data = matched_and_sampled(folder, [found], profile=profile)
        return record_row(written(folder, [data]), "inst-works:101")["fingerprint"]

    def test_a_row_pairs_with_the_record_carrying_its_id_behind_the_prefix(self, tmp_path):
        data = collection(tmp_path, [record("bisonworks:103"), record("bisonworks:9")],
                          profile=PREFIXED)
        match(data)
        assert [(row.source_id, found["id"]) for row, found in data.matched] == [
            ("103", "kc-bisonworks:103"), ("9", "kc-bisonworks:9"),
        ]

    def test_a_record_still_carrying_the_bare_id_is_not_the_rows(self, tmp_path):
        data = collection(tmp_path, [record("101")], profile=PREFIXED)
        match(data)
        assert data.matched == []
        kinds = [(u.kind, u.source_id) for u in data.unmatched]
        assert ("row-without-record", "101") in kinds
        assert ("record-without-row", "101") in kinds

    def test_a_record_under_another_prefix_is_not_the_rows(self, tmp_path):
        data = collection(tmp_path, [record("other:101")], profile=PREFIXED)
        match(data)
        assert data.matched == []

    def test_the_key_and_the_rows_id_are_as_the_spreadsheet_has_them(self, tmp_path):
        data = matched_and_sampled(tmp_path, [record("bisonworks:101")], profile=PREFIXED)
        (row,) = rows_of(written(tmp_path, [data]), "records")
        assert (row["key"], row["source_id"]) == ("inst-works:101", "101")

    def test_the_import_id_is_shown_as_the_server_holds_it(self, tmp_path):
        data = matched_and_sampled(tmp_path, [record("bisonworks:101")], profile=PREFIXED)
        imported = imported_of(written(tmp_path, [data]), "inst-works:101")
        shown = field_at(imported, self.IMPORT_ID)
        assert [value["text"] for value in shown["values"]] == ["bisonworks:101"]
        assert shown["columns"] == ["context_key"]

    def test_the_prefix_by_itself_does_not_change_the_fingerprint(self, tmp_path):
        before = self.fingerprint(tmp_path / "before", record("101", kc_id="kc"), PROFILE)
        after = self.fingerprint(
            tmp_path / "after", record("bisonworks:101", kc_id="kc"), PREFIXED
        )
        assert after == before

    def test_a_record_changed_in_something_else_as_well_has_another_fingerprint(
            self, tmp_path):
        before = self.fingerprint(tmp_path / "before", record("101", kc_id="kc"), PROFILE)
        after = self.fingerprint(
            tmp_path / "after",
            record("bisonworks:101", kc_id="kc", title="A better title"), PREFIXED,
        )
        assert after != before


class TestWithholding:
    @pytest.fixture
    def path(self, tmp_path):
        data = matched_and_sampled(tmp_path, [record("101"), record("201"), record("103")])
        path = tmp_path / "withheld.sqlite3"
        write_snapshot(path, META, [data], withhold=("author*_email", "submitted_by"))
        return path

    def source(self, path, key):
        connection = sqlite3.connect(path)
        connection.row_factory = sqlite3.Row
        return source_of(connection, key)

    def test_a_filled_cell_of_such_a_column_is_listed_without_its_value(self, path):
        entry = cell(self.source(path, "inst-works:101"), "author1_email")
        assert entry["withheld"] is True
        assert entry["value"] == ""
        assert entry["letter"] == "H"

    def test_every_pattern_is_applied(self, path):
        entry = cell(self.source(path, "inst-works:101"), "submitted_by")
        assert (entry["withheld"], entry["value"]) == (True, "")

    def test_its_text_is_nowhere_in_the_file(self, path):
        content = Path(path).read_bytes()
        for held_back in (b"ada@example.edu", b"bo@example.edu", b"A. Clerk"):
            assert held_back not in content
        assert b"On Bison" in content

    def test_other_columns_keep_their_values(self, path):
        source = self.source(path, "inst-works:101")
        assert cell(source, "author1_fname") == {
            **cell(source, "author1_fname"), "withheld": False, "value": "Ada",
        }

    def test_a_blank_cell_of_such_a_column_is_still_not_listed(self, path):
        # Row 5 has no e-mail address and nobody submitted it.
        columns = [entry["column"] for entry in self.source(path, "inst-works:103")]
        assert "author1_email" not in columns
        assert "submitted_by" not in columns
