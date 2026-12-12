"""Behavioural tests for conversion provenance: value-change capture and log rendering."""

import json
from pathlib import Path
from types import MappingProxyType

from click.testing import CliRunner

from bepress_importer.cli import cli
from bepress_importer.convert import convert_workbook
from bepress_importer.profiles import load_profile
from bepress_importer.readers import Table, Workbook, read_workbook
from bepress_importer.transforms import known_transforms

FIXTURES = Path(__file__).parent / "fixtures"
AS_OF = "2026-07-28"


def convert_golden():
    workbook = read_workbook(FIXTURES / "journal.csv")
    profile = load_profile(FIXTURES / "golden_profile.toml")
    return convert_workbook(workbook, profile, as_of=AS_OF)


def changes_for(result, record_id, source):
    return [
        c for c in result.value_changes if c.record_id == record_id and c.source == source
    ]


class TestValueChangeCapture:
    def test_doi_normalization_is_recorded(self):
        change = changes_for(convert_golden(), "2404130", "doi")[0]
        assert change.action == "transformed"
        assert change.raw == "https://doi.org/10.3138/jsp.43.4.347"
        assert change.result == {"identifier": "10.3138/jsp.43.4.347", "scheme": "doi"}
        assert change.target == "/metadata/identifiers"

    def test_edtf_season_change_names_the_season(self):
        change = changes_for(convert_golden(), "2404130", "publication_date")[0]
        assert change.raw == "2012-01-01"
        assert change.result == "2012-23"
        assert "Fall" in change.reason

    def test_keyword_split_is_recorded(self):
        change = changes_for(convert_golden(), "2404130", "keywords")[0]
        assert change.result == ["open access", "publishing"]

    def test_expired_embargo_drop_is_recorded_with_as_of(self):
        change = changes_for(convert_golden(), "2404130", "embargo_date")[0]
        assert change.action == "dropped"
        assert AS_OF in change.reason

    def test_active_embargo_is_recorded_as_transformed(self):
        change = changes_for(convert_golden(), "2404131", "embargo_date")[0]
        assert change.action == "transformed"
        assert change.result == {"embargo": {"active": True, "until": "2029-06-01"}}

    def test_verbatim_copies_are_not_logged(self):
        assert changes_for(convert_golden(), "2404130", "title") == []

    def test_capture_is_deterministic(self):
        assert convert_golden().value_changes == convert_golden().value_changes


class TestConversionLogFiles:
    def run_convert(self, tmp_path):
        out = tmp_path / "out"
        result = CliRunner().invoke(
            cli,
            ["convert", str(FIXTURES / "journal.csv"),
             "--profile", str(FIXTURES / "golden_profile.toml"),
             "-o", str(out), "--as-of", AS_OF],
        )
        assert result.exit_code == 0, result.output
        return out

    def test_json_log_documents_mappings_and_changes(self, tmp_path):
        out = self.run_convert(tmp_path)
        log = json.loads((out / "logs" / "conversion-log.json").read_text())
        assert log["profile"] == "golden"
        assert log["as_of"] == AS_OF
        sheet = log["sheets"][0]
        assert sheet["collection"] == "fac_journ"
        sources = {m["source"] for m in sheet["mappings"]}
        assert {"title", "publication_date", "doi", "keywords"} <= sources
        title = next(m for m in sheet["mappings"] if m["source"] == "title")
        assert title["target"] == "/metadata/title"
        assert log["value_changes"]  # per-record diffs present

    def test_text_log_is_written_and_covers_mappings_and_changes(self, tmp_path):
        out = self.run_convert(tmp_path)
        text = (out / "logs" / "conversion-log.txt").read_text()
        # every mapped source column is explained
        for source in ("title", "publication_date", "abstract", "doi", "keywords"):
            assert source in text
        # builders and identifiers are explained
        assert "creators" in text
        assert "import-recid" in text
        # per-record value changes appear with record ids
        assert "2404130" in text
        assert "10.3138/jsp.43.4.347" in text

    def test_unmapped_nonempty_columns_are_called_out(self, tmp_path):
        csv = tmp_path / "journal.csv"
        csv.write_text(
            "title,publication_date,document_type,context_key,issue,mystery_column\n"
            "T,2001-01-01,article,42,coll,secret data\n"
        )
        out = tmp_path / "out"
        result = CliRunner().invoke(
            cli,
            ["convert", str(csv), "--profile", str(FIXTURES / "golden_profile.toml"),
             "-o", str(out), "--as-of", AS_OF],
        )
        assert result.exit_code == 0, result.output
        log = json.loads((out / "logs" / "conversion-log.json").read_text())
        assert "mystery_column" in log["sheets"][0]["unmapped_columns"]
        assert "mystery_column" in (out / "logs" / "conversion-log.txt").read_text()

    def test_row_filter_appears_in_text_log(self, tmp_path):
        csv = tmp_path / "inv.csv"
        csv.write_text(
            "title,state,context_key,issue\n"
            "Keep,published,1,coll\nGone,withdrawn,2,coll\n"
        )
        profile_toml = tmp_path / "p.toml"
        profile_toml.write_text(
            '[profile]\nname = "p"\n[[sheet]]\nmatch = "*"\n'
            '[sheet.filter]\ncolumn = "state"\nkeep = ["published"]\n'
            '[[sheet.field]]\nsource = "title"\ntarget = "/metadata/title"\n'
        )
        out = tmp_path / "out"
        result = CliRunner().invoke(
            cli, ["convert", str(csv), "--profile", str(profile_toml),
                  "-o", str(out), "--as-of", AS_OF],
        )
        assert result.exit_code == 0, result.output
        text = (out / "logs" / "conversion-log.txt").read_text()
        assert "state" in text
        assert "published" in text
        assert "1" in text  # excluded count
        assert "2" in text  # excluded record id

    def test_log_files_are_byte_deterministic(self, tmp_path):
        out1 = self.run_convert(tmp_path / "a")
        out2 = self.run_convert(tmp_path / "b")
        for name in ("conversion-log.json", "conversion-log.txt"):
            assert (out1 / "logs" / name).read_bytes() == (out2 / "logs" / name).read_bytes()


class TestIssuesInTheLog:
    def payload_with_issue(self):
        from bepress_importer.conversion_log import build_payload
        from bepress_importer.convert import Issue

        result = convert_golden()
        return build_payload(
            input_name="journal.csv",
            profile_name="golden",
            as_of=AS_OF,
            sheet_docs=result.sheet_docs,
            value_changes=result.value_changes,
            issues=[Issue(sheet="journal", record_id="900", message="required field 'title' is missing")],
        )

    def test_payload_carries_the_issues(self):
        payload = self.payload_with_issue()
        assert payload["issues"] == [
            {"sheet": "journal", "record_id": "900",
             "message": "required field 'title' is missing"}
        ]

    def test_issues_render_before_the_sheet_documentation(self):
        from bepress_importer.conversion_log import render_text

        text = render_text(self.payload_with_issue())
        assert text.index("required field 'title' is missing") < text.index("=== Sheet")

    def test_a_clean_conversion_renders_without_an_issue_list(self):
        from bepress_importer.conversion_log import build_payload, render_text

        result = convert_golden()
        payload = build_payload(
            input_name="journal.csv", profile_name="golden", as_of=AS_OF,
            sheet_docs=result.sheet_docs, value_changes=result.value_changes,
            issues=[],
        )
        assert payload["issues"] == []
        assert "required field" not in render_text(payload)


class TestSkippedFilesInTheLog:
    SKIPPED = (
        ("theses", "662", "A Film Thesis", "Film.mov", 7_235_000_000,
         "s3://bkt/a/honors_theses/662/0-Film.mov"),
        ("articles", "12", "A Talk", "Talk.wav", 547_000_000, "s3://bkt/a/occupied/2/Talk.wav"),
    )

    def payload(self, skipped=SKIPPED, size_limit=500_000_000, issues=()):
        from bepress_importer.conversion_log import build_payload
        from bepress_importer.convert import SkippedFile

        result = convert_golden()
        return build_payload(
            input_name="journal.csv", profile_name="golden", as_of=AS_OF,
            sheet_docs=result.sheet_docs, value_changes=result.value_changes,
            issues=list(issues),
            skipped_files=[
                SkippedFile(*item, reason="larger than the size limit of 500 MB")
                for item in skipped
            ],
            size_limit=size_limit,
        )

    def test_the_payload_carries_the_limit_and_the_files(self):
        payload = self.payload()
        assert payload["size_limit"] == 500_000_000
        assert [(item["collection"], item["record_id"], item["key"], item["size"])
                for item in payload["skipped_files"]] == [
            ("theses", "662", "Film.mov", 7_235_000_000), ("articles", "12", "Talk.wav", 547_000_000)
        ]

    def test_skipped_files_open_the_log_ahead_of_issues_and_sheets(self):
        from bepress_importer.conversion_log import render_text
        from bepress_importer.convert import Issue

        text = render_text(self.payload(
            issues=[Issue(sheet="journal", record_id="900", message="required field missing")]
        ))
        assert (
            text.index("Film.mov") < text.index("Talk.wav")
            < text.index("required field missing") < text.index("=== Sheet")
        )

    def test_each_skipped_file_is_shown_with_its_record_and_where_it_is(self):
        from bepress_importer.conversion_log import render_text

        text = render_text(self.payload())
        for wanted in ("662", "A Film Thesis", "7.2 GB", "s3://bkt/a/honors_theses/662/0-Film.mov"):
            assert wanted in text

    def test_the_total_and_the_limit_are_given_ahead_of_the_files(self):
        from bepress_importer.conversion_log import render_text

        text = render_text(self.payload())
        assert text.index("7.8 GB") < text.index("Film.mov")
        assert text.index("500 MB") < text.index("Film.mov")


class TestFileRulesInTheLog:
    def describe(self, files):
        from bepress_importer.conversion_log import describe_sheet
        from bepress_importer.profiles import Defaults, SheetProfile
        from bepress_importer.readers import Table

        table = Table(
            name="Inventory",
            columns=("context_key", "front_end_url", "has_fulltext", "native_filename",
                     "supplemental_filenames", "left_over"),
            rows=({"context_key": "1", "front_end_url": "u", "has_fulltext": "TRUE",
                   "native_filename": "a.pdf", "supplemental_filenames": "b.pdf",
                   "left_over": "x"},),
        )
        return describe_sheet(table, SheetProfile(match="*"), Defaults(), "c", files=files)

    def test_a_sheet_whose_files_are_attached_says_where_they_come_from(self):
        from bepress_importer.conversion_log import render_text
        from bepress_importer.profiles import FileSettings

        doc = self.describe(FileSettings(s3="s3://bkt/archive/site/"))
        assert doc["files"]["s3"] == "s3://bkt/archive/site/"
        assert doc["files"]["url_column"] == "front_end_url"
        payload = {"input": "i", "profile": "p", "as_of": AS_OF, "issues": [],
                   "sheets": [doc], "value_changes": []}
        assert "s3://bkt/archive/site/" in render_text(payload)

    def test_the_columns_that_locate_files_count_as_used(self):
        from bepress_importer.profiles import FileSettings

        doc = self.describe(FileSettings(s3="s3://bkt/archive/site/"))
        assert doc["unmapped_columns"] == ["left_over"]

    def payload(self, doc):
        return {"input": "i", "profile": "p", "as_of": AS_OF, "issues": [],
                "sheets": [doc], "value_changes": []}

    def test_the_column_that_marks_a_cover_image_is_recorded_and_its_rule_given(self):
        from bepress_importer.conversion_log import render_text
        from bepress_importer.profiles import FileSettings

        doc = self.describe(
            FileSettings(s3="s3://bkt/archive/site/", cover_column="upload_cover_image"))
        assert doc["files"]["cover_column"] == "upload_cover_image"
        assert "upload_cover_image" in render_text(self.payload(doc))

    def test_without_one_the_log_gives_no_rule_for_covers(self):
        from bepress_importer.conversion_log import render_text
        from bepress_importer.profiles import FileSettings

        doc = self.describe(FileSettings(s3="s3://bkt/archive/site/"))
        assert "cover_column" not in doc["files"]
        assert "cover image" not in render_text(self.payload(doc))

    def test_a_sheet_converted_without_files_says_nothing_about_them(self):
        doc = self.describe(None)
        assert "files" not in doc
        assert "front_end_url" in doc["unmapped_columns"]


def test_the_log_shows_the_prefix_put_before_each_rows_id(tmp_path):
    from bepress_importer.conversion_log import build_payload, render_text

    csv = tmp_path / "s.csv"
    csv.write_text("title,context_key\nT,1234\n")
    profile_toml = tmp_path / "p.toml"
    profile_toml.write_text(
        '[profile]\nname = "p"\n[defaults]\nrecord_id.prefix = "bisonworks"\n'
        '[[sheet]]\nmatch = "*"\ncollection = "coll"\n'
        '[[sheet.field]]\nsource = "title"\ntarget = "/metadata/title"\n'
    )
    result = convert_workbook(read_workbook(csv), load_profile(profile_toml), as_of=AS_OF)
    text = render_text(build_payload(
        input_name="s.csv", profile_name="p", as_of=AS_OF,
        sheet_docs=result.sheet_docs, value_changes=result.value_changes,
    ))
    assert "bisonworks" in text


EMBARGO_PROFILE = """
[profile]
name = "p"

[[sheet]]
match = "*"
collection = "theses"
[sheet.resource_type]
constant = "textDocument-thesis"
[[sheet.field]]
source = "title"
target = "/metadata/title"
[[sheet.field]]
source = "embargo_date"
target = "/access"
transform = "embargo"
args = { expired = "inactive", deposit_column = "submission_date", fulltext_column = "has_fulltext" }
"""


# every work was deposited on 1 May 2019
EMBARGO_ROWS = MappingProxyType({
    "never": {"embargo_date": "2019-05-01", "has_fulltext": "TRUE"},
    "lifted": {"embargo_date": "2020-05-01", "has_fulltext": "TRUE"},
    "running": {"embargo_date": "2030-05-01", "has_fulltext": "TRUE"},
    "nothing-to-hold": {"embargo_date": "2030-05-01", "has_fulltext": "FALSE"},
})


class TestWhatBecameOfAnEmbargoDate:
    def changes(self, tmp_path):
        path = tmp_path / "p.toml"
        path.write_text(EMBARGO_PROFILE)
        profile = load_profile(path, known_transforms=known_transforms())
        rows = tuple(
            {"context_key": key, "title": key, "submission_date": "2019-05-01 09:00:00", **cells}
            for key, cells in EMBARGO_ROWS.items()
        )
        columns = ("context_key", "title", "submission_date", "embargo_date", "has_fulltext")
        table = Table(name="Inventory", columns=columns, rows=rows)
        result = convert_workbook(Workbook(tables=(table,)), profile, as_of=AS_OF)
        return {key: changes_for(result, key, "embargo_date")[0] for key in EMBARGO_ROWS}

    def test_a_date_that_was_never_an_embargo_is_recorded_as_dropped(self, tmp_path):
        assert self.changes(tmp_path)["never"].action == "dropped"

    def test_a_lifted_embargo_is_recorded_as_carried_over(self, tmp_path):
        change = self.changes(tmp_path)["lifted"]
        assert change.action == "transformed"
        assert change.result["embargo"] == {"active": False, "until": "2020-05-01"}

    def test_an_embargo_with_no_full_text_to_hold_back_is_recorded_as_dropped(self, tmp_path):
        assert self.changes(tmp_path)["nothing-to-hold"].action == "dropped"

    def test_each_outcome_gives_its_own_reason(self, tmp_path):
        reasons = {change.reason for change in self.changes(tmp_path).values()}
        assert len(reasons) == 4

    def test_no_reason_says_a_date_has_passed_when_it_has_not(self, tmp_path):
        assert "passed" not in self.changes(tmp_path)["nothing-to-hold"].reason


FLAG_PROFILE = """
[profile]
name = "p"
[defaults]
record_id.column = "context_key"
[[sheet]]
match = "*"
collection = "theses"
[sheet.resource_type]
constant = "textDocument-thesis"
[[sheet.field]]
source = "title"
target = "/metadata/title"
[[sheet.field]]
source = "comments"
target = "/metadata/additional_descriptions"
transform = "additional_description"
args = { ignore = ["PUBLIC"] }
"""


class TestACommentThatIsOnlyAFlag:
    def changes(self, tmp_path):
        path = tmp_path / "p.toml"
        path.write_text(FLAG_PROFILE)
        profile = load_profile(path, known_transforms=known_transforms())
        rows = (
            {"context_key": "flag", "title": "One", "comments": "PUBLIC"},
            {"context_key": "note", "title": "Two", "comments": "<p>With thanks.</p>"},
        )
        table = Table(name="Inventory", columns=("context_key", "title", "comments"), rows=rows)
        result = convert_workbook(Workbook(tables=(table,)), profile, as_of=AS_OF)
        return {key: changes_for(result, key, "comments")[0] for key in ("flag", "note")}

    def test_it_is_recorded_as_dropped(self, tmp_path):
        assert self.changes(tmp_path)["flag"].action == "dropped"

    def test_the_reason_is_not_the_one_given_for_a_note_that_was_kept(self, tmp_path):
        changes = self.changes(tmp_path)
        assert changes["flag"].reason != changes["note"].reason
        assert "PUBLIC" in changes["flag"].reason


EXTENT_PROFILE = """
[profile]
name = "p"
[defaults]
record_id.column = "context_key"
[[sheet]]
match = "*"
collection = "books"
[sheet.resource_type]
constant = "textDocument-book"
[[sheet.field]]
source = "title"
target = "/metadata/title"
[[sheet.field]]
source = "extent"
target = "/custom_fields/imprint:imprint/pages"
transform = "page_count"
"""


class TestAPageCountReadOutOfABooksExtent:
    def changes(self, tmp_path):
        path = tmp_path / "p.toml"
        path.write_text(EXTENT_PROFILE)
        profile = load_profile(path, known_transforms=known_transforms())
        rows = (
            {"context_key": "counted", "title": "One", "extent": "text; 184 pages"},
            {"context_key": "uncounted", "title": "Two", "extent": "text and images"},
        )
        table = Table(name="Inventory", columns=("context_key", "title", "extent"), rows=rows)
        result = convert_workbook(Workbook(tables=(table,)), profile, as_of=AS_OF)
        return {key: changes_for(result, key, "extent")[0] for key in ("counted", "uncounted")}

    def test_the_log_says_the_count_was_read_out_of_the_cell(self, tmp_path):
        change = self.changes(tmp_path)["counted"]
        assert (change.action, change.result) == ("transformed", "184")
        assert "number of pages" in change.reason

    def test_a_cell_with_no_count_is_recorded_as_dropped_and_why(self, tmp_path):
        change = self.changes(tmp_path)["uncounted"]
        assert change.action == "dropped"
        assert "no page count" in change.reason


ADDRESS_PROFILE = """
[profile]
name = "p"
[defaults]
record_id.column = "context_key"
[[sheet]]
match = "*"
collection = "articles"
[sheet.resource_type]
constant = "textDocument-journalArticle"
[[sheet.field]]
source = "title"
target = "/metadata/title"
[[sheet.field]]
source = "front_end_url"
target = "/custom_fields/journal:journal/volume"
transform = "path_number"
args = { after = "vol" }
"""


class TestAVolumeReadOutOfAnAddress:
    def changes(self, tmp_path):
        path = tmp_path / "p.toml"
        path.write_text(ADDRESS_PROFILE)
        profile = load_profile(path, known_transforms=known_transforms())
        site = "https://dc.example.edu"
        rows = (
            {"context_key": "issue", "title": "One", "front_end_url": f"{site}/review/vol2/iss1/4"},
            {"context_key": "plain", "title": "Two", "front_end_url": f"{site}/fac_journ/364"},
        )
        table = Table(name="Inventory", columns=("context_key", "title", "front_end_url"), rows=rows)
        result = convert_workbook(Workbook(tables=(table,)), profile, as_of=AS_OF)
        return {key: changes_for(result, key, "front_end_url") for key in ("issue", "plain")}

    def test_the_log_says_where_the_number_was_found(self, tmp_path):
        (change,) = self.changes(tmp_path)["issue"]
        assert (change.action, change.result) == ("transformed", "2")
        assert "address" in change.reason

    def test_an_address_that_holds_no_number_is_not_a_loss(self, tmp_path):
        assert self.changes(tmp_path)["plain"] == []


NOTE_PROFILE = """
[profile]
name = "p"
[defaults]
record_id.column = "context_key"
[[sheet]]
match = "*"
collection = "books"
[sheet.resource_type]
constant = "textDocument-book"
[[sheet.field]]
source = "title"
target = "/metadata/title"
[[sheet.field]]
source = "comments"
target = "/metadata/description"
transform = "fallback_description"
args = { unless_columns = ["abstract"] }
append = true
[[sheet.field]]
source = "abstract"
target = "/metadata/description"
append = true
"""
LONG_NOTE = (
    "Brings together twenty essays on how the river towns were settled, worked and "
    "remembered. The contributors draw on parish registers, company ledgers and oral "
    "history to follow three families across four generations of the valley."
)


class TestACommentUsedAsTheDescription:
    def changes(self, tmp_path):
        path = tmp_path / "p.toml"
        path.write_text(NOTE_PROFILE)
        profile = load_profile(path, known_transforms=known_transforms())
        rows = (
            {"context_key": "bare", "title": "One", "comments": LONG_NOTE, "abstract": ""},
            {"context_key": "abstracted", "title": "Two", "comments": LONG_NOTE,
             "abstract": "About rivers."},
        )
        columns = ("context_key", "title", "comments", "abstract")
        table = Table(name="Inventory", columns=columns, rows=rows)
        result = convert_workbook(Workbook(tables=(table,)), profile, as_of=AS_OF)
        return {key: changes_for(result, key, "comments") for key in ("bare", "abstracted")}

    def test_the_log_says_why_the_comment_is_the_description(self, tmp_path):
        (change,) = self.changes(tmp_path)["bare"]
        assert (change.target, change.action) == ("/metadata/description", "transformed")
        assert "no abstract" in change.reason

    def test_a_comment_beside_an_abstract_is_not_logged_as_lost(self, tmp_path):
        assert self.changes(tmp_path)["abstracted"] == []


DROP_PROFILE = """
[profile]
name = "p"
[defaults]
record_id.column = "context_key"
[[sheet]]
match = "*"
collection = "episodes"
[sheet.resource_type]
constant = "audiovisual-podcastEpisode"
[[sheet.field]]
source = "title"
target = "/metadata/title"
[[sheet.field]]
source = "keywords"
target = "/custom_fields/kcr:user_defined_tags"
transform = "split"
args = { sep = ",", drop = ["The Series"] }
"""


class TestAnItemLeftOutOfAList:
    def reasons(self, tmp_path):
        path = tmp_path / "p.toml"
        path.write_text(DROP_PROFILE)
        profile = load_profile(path, known_transforms=known_transforms())
        rows = (
            {"context_key": "with", "title": "One", "keywords": "The Series, protest, campus"},
            {"context_key": "without", "title": "Two", "keywords": "protest, campus"},
        )
        table = Table(name="Inventory", columns=("context_key", "title", "keywords"), rows=rows)
        result = convert_workbook(Workbook(tables=(table,)), profile, as_of=AS_OF)
        return {key: changes_for(result, key, "keywords")[0].reason for key in ("with", "without")}

    def test_the_log_names_the_item_that_was_left_out(self, tmp_path):
        assert '"The Series"' in self.reasons(tmp_path)["with"]

    def test_a_list_that_did_not_hold_it_is_not_said_to_have_lost_it(self, tmp_path):
        assert "The Series" not in self.reasons(tmp_path)["without"]


LINK_PROFILE = """
[profile]
name = "p"
[defaults]
record_id.column = "context_key"
[[sheet]]
match = "*"
collection = "press"
[sheet.resource_type]
constant = "textDocument-book"
[[sheet.field]]
source = "title"
target = "/metadata/title"
[[sheet.field]]
source = "buy_link"
target = "/metadata/related_identifiers"
transform = "related_identifier"
args = { scheme = "url", relation = "isdescribedby", drop_spaced_parts = true }
"""


class TestALinkRepairedByLeavingOutItsTitle:
    def reasons(self, tmp_path):
        path = tmp_path / "p.toml"
        path.write_text(LINK_PROFILE)
        profile = load_profile(path, known_transforms=known_transforms())
        rows = (
            {"context_key": "typed", "title": "One",
             "buy_link": "https://press.example.org/imprint/A Title/9781234567897"},
            {"context_key": "clean", "title": "Two",
             "buy_link": "https://press.example.org/imprint/a-title/9781234567897"},
        )
        table = Table(name="Inventory", columns=("context_key", "title", "buy_link"), rows=rows)
        result = convert_workbook(Workbook(tables=(table,)), profile, as_of=AS_OF)
        return {key: changes_for(result, key, "buy_link") for key in ("typed", "clean")}

    def test_the_log_says_a_part_of_the_address_was_left_out(self, tmp_path):
        (change,) = self.reasons(tmp_path)["typed"]
        assert "held spaces" in change.reason

    def test_a_link_kept_as_written_is_not_said_to_have_been_repaired(self, tmp_path):
        assert all("spaces" not in c.reason for c in self.reasons(tmp_path)["clean"])


VENUE_PROFILE = """
[profile]
name = "p"
[defaults]
record_id.column = "context_key"
[[sheet]]
match = "*"
collection = "exhibitions"
[sheet.resource_type]
constant = "other-event"
[[sheet.field]]
source = "title"
target = "/metadata/title"
[[sheet.field]]
source = "venue"
target = "/custom_fields/meeting:meeting/dates"
transform = "event_venue"
args = { part = "dates" }
[[sheet.field]]
source = "venue"
target = "/custom_fields/meeting:meeting/title"
transform = "event_venue"
args = { part = "title" }
[[sheet.field]]
source = "venue"
target = "/custom_fields/meeting:meeting/place"
transform = "event_venue"
args = { part = "place" }
[[sheet.field]]
source = "venue"
target = "/metadata/contributors"
transform = "event_venue"
args = { part = "curators", role = "organizer" }
"""


class TestAVenueSpreadOverTheEvent:
    def changes(self, tmp_path):
        path = tmp_path / "p.toml"
        path.write_text(VENUE_PROFILE)
        profile = load_profile(path, known_transforms=known_transforms())
        rows = (
            {"context_key": "read", "title": "One", "venue": (
                "May 28-June 20, 2014, exhibition curated by Petra Lindqvist. Quarry Lane "
                "Gallery, Eastmere, Vermont."
            )},
            {"context_key": "named", "title": "Two", "venue": "Quarry Lane Gallery"},
            {"context_key": "whole", "title": "Three", "venue": (
                "Quarry Lane Gallery, Eastmere, Vermont, press release"
            )},
        )
        table = Table(name="Inventory", columns=("context_key", "title", "venue"), rows=rows)
        result = convert_workbook(Workbook(tables=(table,)), profile, as_of=AS_OF)
        return {
            key: {change.target.rsplit("/", 1)[-1]: change
                  for change in changes_for(result, key, "venue")}
            for key in ("read", "named", "whole")
        }

    def test_the_log_says_what_each_part_of_the_cell_is(self, tmp_path):
        read = self.changes(tmp_path)["read"]
        assert sorted(read) == ["contributors", "dates", "place", "title"]
        assert read["dates"].result == "2014-05-28/2014-06-20"
        assert "dates" in read["dates"].reason
        assert read["title"].result == "Quarry Lane Gallery"
        assert "name of the venue" in read["title"].reason
        assert read["place"].result == "Eastmere, Vermont"
        assert "place" in read["place"].reason
        assert "'organizer'" in read["contributors"].reason

    def test_parts_the_cell_does_not_have_are_not_logged_as_lost(self, tmp_path):
        named = self.changes(tmp_path)["named"]
        assert sorted(named) == ["title"]
        assert named["title"].action == "transformed"

    def test_the_log_says_a_cell_that_cannot_be_told_apart_is_kept_whole(self, tmp_path):
        whole = self.changes(tmp_path)["whole"]
        assert sorted(whole) == ["place"]
        assert whole["place"].result == "Quarry Lane Gallery, Eastmere, Vermont, press release"
        assert "kept whole" in whole["place"].reason
