"""Behavioural tests for writing archive files into converted records."""

from bepress_importer.archive import ArchiveIndex, ArchiveObject
from bepress_importer.convert import convert_workbook
from bepress_importer.profiles import load_profile
from bepress_importer.readers import Table, Workbook
from bepress_importer.record_files import FileOptions
from bepress_importer.transforms import known_transforms

COLUMNS = (
    "context_key", "title", "publication", "front_end_url", "has_fulltext",
    "native_filename", "supplemental_filenames", "author1_fname", "author1_lname",
)
FILES = """
[files]
s3 = "s3://bkt/archive/site/"
"""
PROFILE = """
[profile]
name = "p"
{files}
[[sheet]]
match = "*"
collection = "theses"
select = {{ column = "publication", values = ["theses"] }}
[sheet.resource_type]
constant = "textDocument-thesis"
[[sheet.field]]
source = "title"
target = "/metadata/title"

[[sheet]]
match = "*"
collection = "articles"
[sheet.resource_type]
constant = "textDocument-journalArticle"
[[sheet.field]]
source = "title"
target = "/metadata/title"
"""
SITE = "https://dc.example.edu"
PREFIX = "archive/site/"


def profile(tmp_path, files=FILES):
    path = tmp_path / "p.toml"
    path.write_text(PROFILE.format(files=files))
    return load_profile(path, known_transforms=known_transforms())


def row(key, folder="", **cells):
    cells.setdefault("publication", "articles")
    base = {column: "" for column in COLUMNS}
    base.update(
        context_key=key, title=f"Title {key}", has_fulltext="TRUE" if folder else "FALSE",
        front_end_url=f"{SITE}/{folder}" if folder else "", author1_fname="A", author1_lname="B",
    )
    base.update(cells)
    return base


def options(objects, **settings):
    index = ArchiveIndex(
        (ArchiveObject(PREFIX + path, size) for path, size in objects.items()), PREFIX
    )
    return FileOptions(index=index, **settings)


def convert(tmp_path, rows, files, profile_files=FILES):
    table = Table(name="Inventory", columns=COLUMNS, rows=tuple(rows))
    return convert_workbook(
        Workbook(tables=(table,)), profile(tmp_path, profile_files), as_of="2026-01-01",
        files=files,
    )


def by_id(result):
    return {
        record["metadata"]["identifiers"][0]["identifier"]: record
        for records in result.collections.values() for record in records
    }


ARCHIVE = {
    "fac_journ/1/Paper.pdf": 10, "fac_journ/1/stamped.pdf": 12, "fac_journ/1/metadata.xml": 3,
    "fac_journ/2/metadata.xml": 3,
}


class TestFilesField:
    def test_a_record_with_a_file_in_the_archive_names_it(self, tmp_path):
        result = convert(tmp_path, [row("1", "fac_journ/1")], options(ARCHIVE))
        assert by_id(result)["1"]["files"] == {
            "enabled": True,
            "entries": {
                "Paper.pdf": {
                    "key": "Paper.pdf", "size": 10,
                    "source": "s3://bkt/archive/site/fac_journ/1/Paper.pdf",
                }
            },
        }

    def test_a_record_without_files_stays_metadata_only(self, tmp_path):
        rows = [row("1", "fac_journ/1"), row("2", "fac_journ/2", has_fulltext="FALSE")]
        result = convert(tmp_path, rows, options(ARCHIVE))
        assert by_id(result)["2"]["files"] == {"enabled": False}

    def test_without_file_options_nothing_is_attached(self, tmp_path):
        result = convert(tmp_path, [row("1", "fac_journ/1")], None)
        assert by_id(result)["1"]["files"] == {"enabled": False}
        assert result.issues == []

    def test_a_profile_without_a_files_section_ignores_the_archive(self, tmp_path):
        result = convert(tmp_path, [row("1", "fac_journ/1")], options(ARCHIVE), profile_files="")
        assert by_id(result)["1"]["files"] == {"enabled": False}

    def test_the_cover_page_option_reaches_the_records(self, tmp_path):
        result = convert(
            tmp_path, [row("1", "fac_journ/1")], options(ARCHIVE, cover_page_pdfs=True)
        )
        entry = by_id(result)["1"]["files"]["entries"]["Paper.pdf"]
        assert entry["source"].endswith("/stamped.pdf") and entry["size"] == 12

    def test_hidden_files_are_held_back_on_the_record(self, tmp_path):
        archive = {**ARCHIVE, "fac_journ/1/0-Permission.pdf": 4}
        rows = [row("1", "fac_journ/1", supplemental_filenames="[Permission.pdf]")]
        files = by_id(convert(tmp_path, rows, options(archive)))["1"]["files"]
        assert list(files["entries"]) == ["Paper.pdf"]
        assert [item["key"] for item in files["held_back"]] == ["Permission.pdf"]


VIEWS = {"theses/1/VIEW.pdf": 10, "theses/2/VIEW.pdf": 11, "fac_journ/3/VIEW.pdf": 12}


class TestNamesWithinACollection:
    def test_records_sharing_a_file_name_get_their_folder_in_front(self, tmp_path):
        rows = [
            row("1", "theses/1", publication="theses"), row("2", "theses/2", publication="theses"),
        ]
        records = by_id(convert(tmp_path, rows, options(VIEWS)))
        assert list(records["1"]["files"]["entries"]) == ["theses_1_VIEW.pdf"]
        assert list(records["2"]["files"]["entries"]) == ["theses_2_VIEW.pdf"]
        entry = records["1"]["files"]["entries"]["theses_1_VIEW.pdf"]
        assert entry["key"] == "theses_1_VIEW.pdf"

    def test_two_records_of_one_folder_are_told_apart_by_their_rows_ids(self, tmp_path):
        rows = [
            row("101", "theses/1", publication="theses"),
            row("102", "theses/1", publication="theses"),
        ]
        records = by_id(convert(tmp_path, rows, options(VIEWS)))
        assert list(records["101"]["files"]["entries"]) == ["101_theses_1_VIEW.pdf"]
        assert list(records["102"]["files"]["entries"]) == ["102_theses_1_VIEW.pdf"]

    def test_a_profiles_prefix_is_not_put_in_a_files_name(self, tmp_path):
        rows = [
            row("101", "theses/1", publication="theses"),
            row("102", "theses/1", publication="theses"),
        ]
        prefixed = '[defaults]\nrecord_id.prefix = "bisonworks"\n' + FILES
        records = by_id(convert(tmp_path, rows, options(VIEWS), profile_files=prefixed))
        assert list(records["bisonworks:101"]["files"]["entries"]) == ["101_theses_1_VIEW.pdf"]
        assert list(records["bisonworks:102"]["files"]["entries"]) == ["102_theses_1_VIEW.pdf"]

    def test_the_same_name_in_another_collection_is_left_alone(self, tmp_path):
        rows = [row("1", "theses/1", publication="theses"), row("3", "fac_journ/3")]
        records = by_id(convert(tmp_path, rows, options(VIEWS)))
        assert list(records["1"]["files"]["entries"]) == ["VIEW.pdf"]
        assert list(records["3"]["files"]["entries"]) == ["VIEW.pdf"]

    def test_two_rows_with_one_folder_each_take_the_file_they_name(self, tmp_path):
        archive = {"fac_conf/2/ASLE2011.pdf": 10, "fac_conf/2/Sirsi2005.ppt": 20}
        rows = [
            row("1", "fac_conf/2", native_filename="Sirsi2005.ppt"),
            row("2", "fac_conf/2", native_filename="ASLE2011.pdf"),
        ]
        records = by_id(convert(tmp_path, rows, options(archive)))
        assert list(records["1"]["files"]["entries"]) == ["Sirsi2005.ppt"]
        assert list(records["2"]["files"]["entries"]) == ["ASLE2011.pdf"]

    def test_two_rows_with_one_folder_naming_neither_file_do_not_share_a_name(self, tmp_path):
        archive = {"fac_conf/2/ASLE2011.pdf": 10, "fac_conf/2/Sirsi2005.ppt": 11}
        rows = [row("1", "fac_conf/2", native_filename="Lost.pdf"),
                row("2", "fac_conf/2", native_filename="Gone.pdf")]
        records = by_id(convert(tmp_path, rows, options(archive)))
        names = [name for recid in ("1", "2") for name in records[recid]["files"]["entries"]]
        assert len(names) == 4 and len({name.casefold() for name in names}) == 4



class TestRecordsWithNoDownloadLink:
    COLUMNS = (*COLUMNS, "download_url", "embargo_date")
    EMBARGO = """
[[sheet.field]]
source = "embargo_date"
target = "/access"
transform = "embargo"
"""

    def convert(self, tmp_path, rows, **settings):
        path = tmp_path / "p.toml"
        path.write_text(PROFILE.format(files=FILES) + self.EMBARGO)
        made = load_profile(path, known_transforms=known_transforms())
        table = Table(name="Inventory", columns=self.COLUMNS, rows=tuple(rows))
        archive = {**ARCHIVE, "fac_journ/2/Essay.pdf": 20, "fac_journ/1/0-Permission.pdf": 4}
        return convert_workbook(
            Workbook(tables=(table,)), made, as_of="2026-01-01",
            files=options(archive, **settings),
        )

    def row(self, key, folder, **cells):
        cells.setdefault("embargo_date", "")
        return row(key, folder, **cells)

    def test_the_file_is_attached_and_the_records_files_are_restricted(self, tmp_path):
        records = by_id(self.convert(tmp_path, [self.row("1", "fac_journ/1", download_url="")]))
        assert list(records["1"]["files"]["entries"]) == ["Paper.pdf"]
        assert records["1"]["access"] == {"record": "public", "files": "restricted"}

    def test_a_record_with_a_download_link_is_left_as_it_was(self, tmp_path):
        link = f"{SITE}/cgi/viewcontent.cgi?article=2"
        records = by_id(self.convert(tmp_path, [self.row("2", "fac_journ/2", download_url=link)]))
        assert records["2"]["files"]["enabled"] is True and "access" not in records["2"]

    def test_an_embargo_on_the_record_is_kept_beside_it(self, tmp_path):
        rows = [self.row("1", "fac_journ/1", download_url="", embargo_date="2030-06-01")]
        records = by_id(self.convert(tmp_path, rows))
        assert records["1"]["access"] == {
            "record": "public", "files": "restricted",
            "embargo": {"active": True, "until": "2030-06-01"},
        }

    def test_a_record_with_no_file_gets_no_restriction(self, tmp_path):
        records = by_id(self.convert(tmp_path, [self.row("9", "fac_journ/9", download_url="")]))
        assert "access" not in records["9"]

    def test_a_record_whose_file_was_left_out_for_its_size_is_still_restricted(self, tmp_path):
        rows = [self.row("1", "fac_journ/1", download_url="")]
        records = by_id(self.convert(tmp_path, rows, size_limit=5))
        assert records["1"]["access"]["files"] == "restricted"

    def test_a_hidden_supplemental_is_still_held_back(self, tmp_path):
        rows = [self.row("1", "fac_journ/1", download_url="",
                         supplemental_filenames="[Permission.pdf]")]
        files = by_id(self.convert(tmp_path, rows))["1"]["files"]
        assert list(files["entries"]) == ["Paper.pdf"]
        assert [item["key"] for item in files["held_back"]] == ["Permission.pdf"]

    def test_the_log_records_the_restriction_and_why(self, tmp_path):
        result = self.convert(tmp_path, [self.row("1", "fac_journ/1", download_url="")])
        changes = [c for c in result.value_changes if c.target == "/access/files"]
        assert [(c.record_id, c.result) for c in changes] == [("1", "restricted")]
        assert changes[0].reason

    def test_the_download_column_is_not_reported_as_unmapped(self, tmp_path):
        from bepress_importer.conversion_log import mapped_columns

        made = profile(tmp_path)
        assert "download_url" in mapped_columns(made.sheets[0], made.defaults, made.files)


BOOKS = {"books/1/Cover.jpg": 10, "books/2/Book.pdf": 20}


HELD_BACK = {
    "record": "public", "files": "restricted",
    "embargo": {"active": True, "until": "2030-06-01"},
}


class TestRunningEmbargoHoldsBackWhateverFilesTheRecordGets:
    """The profile says which column flags a full text, and an embargo is
    left out of a row flagged as having none. The flag is not the last word:
    the archive may hold a file for the row all the same."""

    COLUMNS = (*COLUMNS, "download_url", "embargo_date")
    EMBARGO = """
[[sheet.field]]
source = "embargo_date"
target = "/access"
transform = "embargo"
args = { fulltext_column = "has_fulltext" }
"""
    LINK = f"{SITE}/cgi/viewcontent.cgi?article=1"

    def convert(self, tmp_path, archive, **cells):
        path = tmp_path / "p.toml"
        path.write_text(PROFILE.format(files=FILES) + self.EMBARGO)
        made = load_profile(path, known_transforms=known_transforms())
        cells = {"download_url": self.LINK, "embargo_date": "2030-06-01", **cells}
        table = Table(
            name="Inventory", columns=self.COLUMNS, rows=(row("1", "fac_journ/1", **cells),)
        )
        result = convert_workbook(
            Workbook(tables=(table,)), made, as_of="2026-01-01", files=options(archive),
        )
        return by_id(result)["1"], result

    def test_a_file_the_flag_did_not_promise_is_held_back(self, tmp_path):
        record, _ = self.convert(tmp_path, ARCHIVE, has_fulltext="FALSE")
        assert list(record["files"]["entries"]) == ["Paper.pdf"]
        assert record["access"] == HELD_BACK

    def test_a_supplemental_file_alone_is_held_back(self, tmp_path):
        archive = {"fac_journ/1/0-Data.csv": 5, "fac_journ/1/metadata.xml": 3}
        record, _ = self.convert(
            tmp_path, archive, has_fulltext="FALSE", supplemental_filenames="Data.csv",
        )
        assert list(record["files"]["entries"]) == ["Data.csv"]
        assert record["access"] == HELD_BACK

    def test_a_record_that_gets_no_file_has_no_embargo(self, tmp_path):
        record, _ = self.convert(tmp_path, {"fac_journ/1/metadata.xml": 3}, has_fulltext="FALSE")
        assert "access" not in record

    def test_a_file_the_flag_did_promise_is_held_back_as_before(self, tmp_path):
        record, _ = self.convert(tmp_path, ARCHIVE, has_fulltext="TRUE")
        assert record["access"] == HELD_BACK

    def test_the_embargo_kept_after_all_is_recorded(self, tmp_path):
        _, result = self.convert(tmp_path, ARCHIVE, has_fulltext="FALSE")
        kept = [
            change for change in result.value_changes
            if change.target == "/access" and change.action == "transformed"
        ]
        assert [change.result for change in kept] == [HELD_BACK]

    def test_an_embargo_that_has_run_out_holds_nothing_back(self, tmp_path):
        record, _ = self.convert(
            tmp_path, ARCHIVE, has_fulltext="FALSE", embargo_date="2020-06-01",
        )
        assert "access" not in record


class TestACoverImageWithNoDownloadLink:
    COLUMNS = (*COLUMNS, "download_url", "upload_cover_image")
    FILES = FILES + 'cover_column = "upload_cover_image"\n'

    def convert(self, tmp_path, rows):
        made = profile(tmp_path, files=self.FILES)
        table = Table(name="Inventory", columns=self.COLUMNS, rows=tuple(rows))
        return convert_workbook(
            Workbook(tables=(table,)), made, as_of="2026-01-01", files=options(BOOKS),
        )

    def cover(self):
        return row("1", "books/1", download_url="", upload_cover_image="upload_image")

    def test_the_image_is_attached_and_the_record_is_left_public(self, tmp_path):
        records = by_id(self.convert(tmp_path, [self.cover()]))
        assert list(records["1"]["files"]["entries"]) == ["Cover.jpg"]
        assert "access" not in records["1"]

    def test_nothing_is_logged_as_restricted(self, tmp_path):
        result = self.convert(tmp_path, [self.cover()])
        assert [c for c in result.value_changes if c.target == "/access/files"] == []

    def test_a_text_with_no_download_link_is_restricted_all_the_same(self, tmp_path):
        rows = [row("2", "books/2", download_url="", upload_cover_image="use_pdf")]
        records = by_id(self.convert(tmp_path, rows))
        assert records["2"]["access"] == {"record": "public", "files": "restricted"}

    def test_the_cover_column_is_not_reported_as_unmapped(self, tmp_path):
        from bepress_importer.conversion_log import mapped_columns

        made = profile(tmp_path, files=self.FILES)
        assert "upload_cover_image" in mapped_columns(made.sheets[0], made.defaults, made.files)

    def test_a_profile_without_one_reports_no_such_column(self, tmp_path):
        from bepress_importer.conversion_log import mapped_columns

        made = profile(tmp_path)
        assert None not in mapped_columns(made.sheets[0], made.defaults, made.files)


class TestWhatIsReported:
    def test_a_full_text_that_cannot_be_found_is_an_issue_on_its_record(self, tmp_path):
        result = convert(tmp_path, [row("1", "fac_journ/999")], options(ARCHIVE))
        assert [(issue.sheet, issue.record_id) for issue in result.issues] == [("Inventory", "1")]

    def test_every_attached_and_held_back_file_is_in_the_log(self, tmp_path):
        archive = {**ARCHIVE, "fac_journ/1/0-Permission.pdf": 4, "fac_journ/1/1-Data.csv": 5}
        rows = [row("1", "fac_journ/1", supplemental_filenames="[Permission.pdf], Data.csv")]
        changes = convert(tmp_path, rows, options(archive)).value_changes
        logged = {
            (change.record_id, change.target, change.raw) for change in changes
            if change.target.startswith("/files/")
        }
        base = "s3://bkt/archive/site/fac_journ/1/"
        assert logged == {
            ("1", "/files/entries/Paper.pdf", base + "Paper.pdf"),
            ("1", "/files/entries/Data.csv", base + "1-Data.csv"),
            ("1", "/files/held_back/Permission.pdf", base + "0-Permission.pdf"),
        }

    def test_files_over_the_size_limit_are_listed_largest_first(self, tmp_path):
        archive = {
            "fac_journ/1/Film.mov": 500, "fac_journ/2/Talk.wav": 900, "fac_journ/3/Paper.pdf": 10,
        }
        rows = [row("1", "fac_journ/1"), row("2", "fac_journ/2"), row("3", "fac_journ/3")]
        result = convert(tmp_path, rows, options(archive, size_limit=100))
        assert [
            (s.collection, s.record_id, s.title, s.key, s.size, s.source)
            for s in result.skipped_files
        ] == [
            ("articles", "2", "Title 2", "Talk.wav", 900,
             "s3://bkt/archive/site/fac_journ/2/Talk.wav"),
            ("articles", "1", "Title 1", "Film.mov", 500,
             "s3://bkt/archive/site/fac_journ/1/Film.mov"),
        ]
        assert all(s.reason for s in result.skipped_files)
        records = by_id(result)
        assert records["1"]["files"]["enabled"] is False
        assert [item["key"] for item in records["1"]["files"]["skipped"]] == ["Film.mov"]
        assert records["3"]["files"]["enabled"] is True

    def test_nothing_is_skipped_without_a_limit(self, tmp_path):
        result = convert(tmp_path, [row("1", "fac_journ/1")], options(ARCHIVE))
        assert result.skipped_files == []


def test_converting_twice_gives_the_same_records(tmp_path):
    archive = {**ARCHIVE, "theses/1/VIEW.pdf": 10, "theses/2/VIEW.pdf": 11}
    rows = [
        row("1", "fac_journ/1"), row("2", "theses/2", publication="theses"),
        row("3", "theses/1", publication="theses"),
    ]
    first = convert(tmp_path, rows, options(archive))
    second = convert(tmp_path, rows, options(archive))
    assert first.collections == second.collections
    assert first.value_changes == second.value_changes


class TestSheetDocumentation:
    def test_the_file_rules_are_documented_when_files_are_attached(self, tmp_path):
        result = convert(tmp_path, [row("1", "fac_journ/1")], options(ARCHIVE))
        assert result.sheet_docs[0]["files"]["s3"] == "s3://bkt/archive/site/"

    def test_they_are_not_when_files_are_left_out(self, tmp_path):
        result = convert(tmp_path, [row("1", "fac_journ/1")], None)
        assert "files" not in result.sheet_docs[0]
