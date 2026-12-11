"""Behavioural tests for attaching archive files from the convert command.
S3 is never contacted: the archive comes from a listing file or a fake."""

import json

import pytest
from click.testing import CliRunner

from bepress_importer import s3
from bepress_importer.archive import ArchiveObject
from bepress_importer.cli import cli

SITE = "https://dc.example.edu"
CSV = (
    "context_key,title,front_end_url,has_fulltext,native_filename,supplemental_filenames,"
    "author1_fname,author1_lname\n"
    f"1,First,{SITE}/fac_journ/1,TRUE,Paper.pdf,[Permission.pdf],Ada,Lovelace\n"
    f"2,Second,{SITE}/fac_journ/2,TRUE,Film.mov,,Grace,Hopper\n"
    f"3,Third,{SITE}/fac_journ/3,FALSE,,,Alan,Turing\n"
)
PROFILE = """
[profile]
name = "p"
[defaults.author_columns]
prefix = "author"
max = 1
{files}
[[sheet]]
match = "*"
collection = "articles"
[sheet.resource_type]
constant = "textDocument-journalArticle"
[[sheet.field]]
source = "title"
target = "/metadata/title"
"""
FILES = '[files]\ns3 = "s3://bkt/archive/site/"\n'
OBJECTS = {
    "archive/site/fac_journ/1/Paper.pdf": 10,
    "archive/site/fac_journ/1/stamped.pdf": 12,
    "archive/site/fac_journ/1/0-Permission.pdf": 4,
    "archive/site/fac_journ/1/metadata.xml": 3,
    "archive/site/fac_journ/2/Film.mov": 5_000_000,
    "archive/site/fac_journ/3/metadata.xml": 3,
}
LISTING = "".join(
    f"2026-09-09 01:44:19 {size:>10} {key}\n" for key, size in OBJECTS.items()
)


def forbidden(url, client=None):
    raise AssertionError("S3 must not be contacted")


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    (tmp_path / "in.csv").write_text(CSV)
    (tmp_path / "p.toml").write_text(PROFILE.format(files=FILES))
    (tmp_path / "listing.txt").write_text(LISTING)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(s3, "list_objects", forbidden)
    return tmp_path


def convert(*extra, out="out", listing=True):
    args = ["convert", "in.csv", "--profile", "p.toml", "-o", out, "--as-of", "2026-01-01"]
    if listing:
        args += ["--files-listing", "listing.txt"]
    return CliRunner().invoke(cli, [*args, *extra])


def records(workspace, out="out"):
    data = json.loads((workspace / out / "articles.json").read_text())
    return {r["metadata"]["identifiers"][0]["identifier"]: r for r in data}


class TestFilesFromAListing:
    def test_each_records_files_are_written_into_the_import_file(self, workspace):
        result = convert()
        assert result.exit_code == 0, result.output
        files = records(workspace)["1"]["files"]
        assert files["enabled"] is True
        assert files["entries"] == {
            "Paper.pdf": {
                "key": "Paper.pdf", "size": 10,
                "source": "s3://bkt/archive/site/fac_journ/1/Paper.pdf",
            }
        }
        assert [item["key"] for item in files["held_back"]] == ["Permission.pdf"]
        assert records(workspace)["3"]["files"] == {"enabled": False}

    def test_no_files_leaves_every_record_metadata_only(self, workspace):
        result = convert("--no-files", listing=False)
        assert result.exit_code == 0, result.output
        assert all(r["files"] == {"enabled": False} for r in records(workspace).values())

    def test_cover_page_pdfs_take_the_place_of_the_originals(self, workspace):
        assert convert("--cover-page-pdfs").exit_code == 0
        entry = records(workspace)["1"]["files"]["entries"]["Paper.pdf"]
        assert entry == {
            "key": "Paper.pdf", "size": 12,
            "source": "s3://bkt/archive/site/fac_journ/1/stamped.pdf",
        }

    def test_two_runs_write_the_same_bytes(self, workspace):
        convert(out="a")
        convert(out="b")
        for name in ("articles.json", "logs/conversion-log.txt", "logs/conversion-log.json",
                     "logs/report.json"):
            assert (workspace / "a" / name).read_bytes() == (workspace / "b" / name).read_bytes()

    def test_a_listing_that_is_not_a_listing_is_refused(self, workspace):
        (workspace / "listing.txt").write_text("An error occurred (AccessDenied)\n")
        result = convert()
        assert result.exit_code != 0 and "listing.txt" in result.output

    def test_a_profile_without_files_converts_as_before(self, workspace):
        (workspace / "p.toml").write_text(PROFILE.format(files=""))
        result = convert(listing=False)
        assert result.exit_code == 0, result.output
        assert all(r["files"] == {"enabled": False} for r in records(workspace).values())


class TestSizeLimit:
    def test_a_file_over_the_limit_is_left_out_and_recorded(self, workspace):
        result = convert("--size-limit", "1MB")
        assert result.exit_code == 0, result.output
        files = records(workspace)["2"]["files"]
        assert files["enabled"] is False
        assert [(item["key"], item["size"]) for item in files["skipped"]] == [
            ("Film.mov", 5_000_000)
        ]
        assert records(workspace)["1"]["files"]["enabled"] is True

    def test_the_skipped_files_are_called_out_on_the_terminal(self, workspace):
        output = convert("--size-limit", "1MB").output
        assert "Film.mov" in output and "2" in output  # the file, on its record

    def test_the_conversion_log_opens_with_them(self, workspace):
        convert("--size-limit", "1MB")
        text = (workspace / "out" / "logs" / "conversion-log.txt").read_text()
        assert text.index("Film.mov") < text.index("=== Sheet")
        payload = json.loads((workspace / "out" / "logs" / "conversion-log.json").read_text())
        assert payload["size_limit"] == 1_000_000
        assert [item["key"] for item in payload["skipped_files"]] == ["Film.mov"]

    def test_without_a_limit_nothing_is_skipped(self, workspace):
        result = convert()
        assert "Film.mov" not in result.output
        assert "skipped" not in records(workspace)["2"]["files"]

    def test_a_limit_that_is_not_a_size_is_refused(self, workspace):
        result = convert("--size-limit", "banana")
        assert result.exit_code != 0 and "banana" in result.output


class TestFilesFromS3:
    def test_without_a_listing_file_the_archive_is_listed_from_s3(self, workspace, monkeypatch):
        asked = []

        def listing(url, client=None):
            asked.append(url)
            return [ArchiveObject(key, size) for key, size in OBJECTS.items()]

        monkeypatch.setattr(s3, "list_objects", listing)
        result = convert(listing=False)
        assert result.exit_code == 0, result.output
        assert asked == ["s3://bkt/archive/site/"]
        assert records(workspace)["1"]["files"]["enabled"] is True

    def test_s3_out_of_reach_stops_the_run_and_says_what_can_be_done(
        self, workspace, monkeypatch
    ):
        def unreachable(url, client=None):
            raise s3.S3Unavailable("could not list: Unable to locate credentials")

        monkeypatch.setattr(s3, "list_objects", unreachable)
        result = convert(listing=False)
        assert result.exit_code != 0
        assert "--files-listing" in result.output and "--no-files" in result.output
        assert not (workspace / "out" / "articles.json").exists()

    def test_no_files_never_contacts_s3(self, workspace):
        assert convert("--no-files", listing=False).exit_code == 0


EMBARGO_CSV = (
    "context_key,title,front_end_url,has_fulltext,native_filename,supplemental_filenames,"
    "author1_fname,author1_lname,download_url,embargo_date\n"
    f"1,First,{SITE}/fac_journ/1,TRUE,Paper.pdf,,Ada,Lovelace,{SITE}/download/1,2030-06-01\n"
    f"2,Second,{SITE}/fac_journ/2,TRUE,Film.mov,,Grace,Hopper,,\n"
)
EMBARGO_FIELD = """
[[sheet.field]]
source = "embargo_date"
target = "/access"
transform = "embargo"
args = { fulltext_column = "has_fulltext" }
"""


class TestWhyFilesAreRestricted:
    """The command says how many records have their files restricted, and
    why: a running embargo is not the want of a download link."""

    @pytest.fixture
    def embargoed(self, workspace):
        (workspace / "in.csv").write_text(EMBARGO_CSV)
        (workspace / "p.toml").write_text(PROFILE.format(files=FILES) + EMBARGO_FIELD)
        result = convert()
        assert result.exit_code == 0, result.output
        return result.output

    def test_a_record_under_embargo_is_not_counted_as_lacking_a_download_link(self, embargoed):
        assert "restricted on 1 record(s) with no download link" in embargoed

    def test_the_records_under_a_running_embargo_are_counted_apart(self, embargoed):
        assert "restricted on 1 record(s) under a running embargo" in embargoed
