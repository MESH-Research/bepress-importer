"""Behavioural tests for conversion: workbook + profile in → KC Works records out."""

import json
from pathlib import Path

from bepress_importer.convert import convert_workbook
from bepress_importer.profiles import load_profile
from bepress_importer.readers import read_workbook
from bepress_importer.serialize import canonical_dumps

FIXTURES = Path(__file__).parent / "fixtures"
AS_OF = "2026-07-28"


def convert_golden():
    workbook = read_workbook(FIXTURES / "journal.csv")
    profile = load_profile(FIXTURES / "golden_profile.toml")
    return convert_workbook(workbook, profile, as_of=AS_OF)


def test_golden_conversion_matches_expected_records():
    result = convert_golden()
    expected = json.loads((FIXTURES / "golden" / "fac_journ.expected.json").read_text())
    assert result.collections == {"fac_journ": expected}


def test_conversion_is_byte_deterministic():
    first = canonical_dumps(convert_golden().collections)
    second = canonical_dumps(convert_golden().collections)
    assert first == second


def test_records_are_sorted_by_record_id(tmp_path):
    csv = tmp_path / "s.csv"
    csv.write_text(
        "title,publication_date,document_type,author1_fname,author1_lname,context_key,issue\n"
        "B,2001-01-01,article,A,B,900,coll\n"
        "A,2000-01-01,article,A,B,200,coll\n"
    )
    workbook = read_workbook(csv)
    profile_toml = tmp_path / "p.toml"
    profile_toml.write_text(
        '[profile]\nname = "p"\n[[sheet]]\nmatch = "*"\n'
        '[sheet.resource_type]\nconstant = "textDocument-other"\n'
        '[[sheet.field]]\nsource = "title"\ntarget = "/metadata/title"\n'
    )
    result = convert_workbook(workbook, load_profile(profile_toml), as_of=AS_OF)
    titles = [r["metadata"]["title"] for r in result.collections["coll"]]
    assert titles == ["A", "B"]


def test_unmatched_sheets_are_reported():
    workbook = read_workbook(FIXTURES / "mini.csv")
    profile = load_profile(FIXTURES / "golden_profile.toml")
    result = convert_workbook(workbook, profile, as_of=AS_OF)
    assert result.unmatched_sheets == ["mini"]
    assert result.collections == {}


def test_missing_required_field_is_reported_but_record_emitted(tmp_path):
    csv = tmp_path / "journal.csv"
    csv.write_text(
        "title,publication_date,document_type,context_key,issue\n"
        ",2001-01-01,article,42,coll\n"
    )
    profile = load_profile(FIXTURES / "golden_profile.toml")
    result = convert_workbook(read_workbook(csv), profile, as_of=AS_OF)
    assert len(result.collections["coll"]) == 1
    assert any(i.record_id == "42" and "title" in i.message for i in result.issues)


def test_unmapped_document_type_keeps_raw_value_and_reports(tmp_path):
    csv = tmp_path / "journal.csv"
    csv.write_text(
        "title,publication_date,document_type,context_key,issue\n"
        "T,2001-01-01,weird_type,42,coll\n"
    )
    profile = load_profile(FIXTURES / "golden_profile.toml")
    result = convert_workbook(read_workbook(csv), profile, as_of=AS_OF)
    record = result.collections["coll"][0]
    assert record["metadata"]["resource_type"] == {"id": "weird_type"}
    assert any("weird_type" in i.message for i in result.issues)


def test_collection_slug_falls_back_to_sheet_name(tmp_path):
    csv = tmp_path / "My Sheet!.csv"
    csv.write_text("title,context_key\nT,1\n")
    profile_toml = tmp_path / "p.toml"
    profile_toml.write_text(
        '[profile]\nname = "p"\n[[sheet]]\nmatch = "*"\n'
        '[[sheet.field]]\nsource = "title"\ntarget = "/metadata/title"\n'
    )
    result = convert_workbook(read_workbook(csv), load_profile(profile_toml), as_of=AS_OF)
    assert list(result.collections) == ["my_sheet"]


FILTER_PROFILE = (
    '[profile]\nname = "p"\n[[sheet]]\nmatch = "*"\n'
    '[sheet.filter]\ncolumn = "state"\nkeep = ["published"]\n'
    '[[sheet.field]]\nsource = "title"\ntarget = "/metadata/title"\n'
)


def test_row_filter_excludes_rows_and_documents_them(tmp_path):
    csv = tmp_path / "inv.csv"
    csv.write_text(
        "title,state,context_key,issue\n"
        "Keep Me,published,1,coll\n"
        "Withdrawn Item,withdrawn,2,coll\n"
        "Pending Item,pending,3,coll\n"
    )
    profile_toml = tmp_path / "p.toml"
    profile_toml.write_text(FILTER_PROFILE)
    result = convert_workbook(read_workbook(csv), load_profile(profile_toml), as_of=AS_OF)
    titles = [r["metadata"]["title"] for r in result.collections["coll"]]
    assert titles == ["Keep Me"]
    doc = result.sheet_docs[0]
    assert doc["row_filter"]["column"] == "state"
    assert doc["row_filter"]["excluded"] == 2
    assert set(doc["row_filter"]["excluded_ids"]) == {"2", "3"}


def test_explicit_collection_overrides_issue_column(tmp_path):
    csv = tmp_path / "journal.csv"
    csv.write_text("title,context_key,issue\nT,1,ignored_slug\n")
    profile_toml = tmp_path / "p.toml"
    profile_toml.write_text(
        '[profile]\nname = "p"\n[[sheet]]\nmatch = "*"\ncollection = "override"\n'
        '[[sheet.field]]\nsource = "title"\ntarget = "/metadata/title"\n'
    )
    result = convert_workbook(read_workbook(csv), load_profile(profile_toml), as_of=AS_OF)
    assert list(result.collections) == ["override"]


def test_mapped_contributors_and_contributor_columns_are_both_kept(tmp_path):
    csv = tmp_path / "s.csv"
    csv.write_text(
        "title,author1_fname,author1_lname,context_key,issue,course_instructor,advisor1\n"
        "A,A,B,200,coll,Amanda Wooden,Andrew Stuhl\n"
        "B,A,B,300,coll,Amanda Wooden,\n"
        "C,A,B,400,coll,,Andrew Stuhl\n"
    )
    profile_toml = tmp_path / "p.toml"
    profile_toml.write_text(
        '[profile]\nname = "p"\n[[sheet]]\nmatch = "*"\n'
        '[sheet.resource_type]\nconstant = "textDocument-other"\n'
        '[sheet.contributors]\nprefix = "advisor"\nmax = 1\nrole = "committeeMember"\n'
        '[[sheet.field]]\nsource = "title"\ntarget = "/metadata/title"\n'
        '[[sheet.field]]\nsource = "course_instructor"\ntarget = "/metadata/contributors"\n'
        'transform = "name_list"\nargs = { role = "supervisor" }\n'
    )

    result = convert_workbook(read_workbook(csv), load_profile(profile_toml), as_of=AS_OF)

    people = {
        record["metadata"]["title"]: [
            (entry["person_or_org"]["name"], entry["role"]["id"])
            for entry in record["metadata"].get("contributors", [])
        ]
        for record in result.collections["coll"]
    }
    assert people == {
        "A": [("Wooden, Amanda", "supervisor"), ("Stuhl, Andrew", "committeeMember")],
        "B": [("Wooden, Amanda", "supervisor")],
        "C": [("Stuhl, Andrew", "committeeMember")],
    }


PREFIXED_PROFILE = (
    '[profile]\nname = "p"\n[defaults]\nrecord_id.prefix = "bisonworks"\n'
    '[[sheet]]\nmatch = "*"\ncollection = "coll"\n{select}'
    '[sheet.filter]\ncolumn = "state"\nkeep = ["published"]\n'
    '[[sheet.field]]\nsource = "title"\ntarget = "/metadata/title"\nrequired = true\n'
)


class TestRecordIdPrefix:
    """A profile's record_id.prefix on the ids its records carry."""

    def converted(self, tmp_path, *rows, select=""):
        csv = tmp_path / "s.csv"
        csv.write_text("title,state,context_key,series\n" + "".join(f"{row}\n" for row in rows))
        profile_toml = tmp_path / "p.toml"
        profile_toml.write_text(PREFIXED_PROFILE.format(select=select))
        return convert_workbook(read_workbook(csv), load_profile(profile_toml), as_of=AS_OF)

    def import_ids(self, record):
        return [i["identifier"] for i in record["metadata"]["identifiers"]
                if i["scheme"] == "import-recid"]

    def test_a_record_carries_its_rows_id_behind_the_prefix(self, tmp_path):
        result = self.converted(tmp_path, "T,published,1234,a")
        assert self.import_ids(result.collections["coll"][0]) == ["bisonworks:1234"]

    def test_a_row_with_no_id_gets_no_import_id_and_is_reported(self, tmp_path):
        result = self.converted(tmp_path, "T,published,,a")
        assert self.import_ids(result.collections["coll"][0]) == []
        assert any("missing record id" in issue.message for issue in result.issues)

    def test_an_issue_names_the_record_by_the_id_it_carries(self, tmp_path):
        result = self.converted(tmp_path, ",published,1234,a")
        assert [issue.record_id for issue in result.issues if "title" in issue.message] == [
            "bisonworks:1234"
        ]

    def test_a_row_no_section_selects_is_reported_under_the_same_id(self, tmp_path):
        result = self.converted(
            tmp_path, "T,published,1,a", "U,published,2,b",
            select='select = { column = "series", values = ["a"] }\n',
        )
        assert [row.record_id for row in result.dropped_rows] == ["bisonworks:2"]

    def test_rows_a_filter_leaves_out_are_listed_by_the_same_id(self, tmp_path):
        result = self.converted(tmp_path, "T,published,1,a", "U,withdrawn,2,a")
        assert result.sheet_docs[0]["row_filter"]["excluded_ids"] == ["bisonworks:2"]

    def test_records_stay_in_the_order_of_their_numbers(self, tmp_path):
        result = self.converted(
            tmp_path, "T,published,10,a", "T,published,9,a", "T,published,abc-7,a",
            "T,published,2,a",
        )
        assert [self.import_ids(record) for record in result.collections["coll"]] == [
            ["bisonworks:2"], ["bisonworks:9"], ["bisonworks:10"], ["bisonworks:abc-7"],
        ]

    def test_the_conversion_log_says_what_the_prefix_is(self, tmp_path):
        result = self.converted(tmp_path, "T,published,1,a")
        assert result.sheet_docs[0]["record_id"]["prefix"] == "bisonworks"


def test_a_profile_with_no_prefix_says_nothing_of_one_in_the_log(tmp_path):
    csv = tmp_path / "inv.csv"
    csv.write_text("title,state,context_key,issue\nKeep Me,published,1,coll\n")
    profile_toml = tmp_path / "p.toml"
    profile_toml.write_text(FILTER_PROFILE)
    result = convert_workbook(read_workbook(csv), load_profile(profile_toml), as_of=AS_OF)
    assert "prefix" not in result.sheet_docs[0]["record_id"]
