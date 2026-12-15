"""Behavioural tests for what a record's media link becomes at conversion.

A stand-in says what each link is; nothing is fetched.
"""

from bepress_importer.archive import ArchiveIndex, ArchiveObject
from bepress_importer.conversion_log import build_payload, describe_sheet, render_text
from bepress_importer.convert import convert_workbook
from bepress_importer.media import (
    ALREADY_HELD,
    FILE,
    GONE,
    INVALID,
    PAGE,
    UNFETCHED,
    MediaOutcome,
)
from bepress_importer.profiles import load_profile
from bepress_importer.readers import Table, Workbook
from bepress_importer.record_files import FileOptions, parse_size
from bepress_importer.transforms import known_transforms

COLUMNS = (
    "context_key", "title", "front_end_url", "has_fulltext", "native_filename",
    "supplemental_filenames", "multimedia_url", "pub_link", "author1_fname", "author1_lname",
)
FILES = """
[files]
s3 = "s3://bkt/archive/site/"
"""
MEDIA = """
[media]
column = "multimedia_url"
"""
PROFILE = """
[profile]
name = "p"
{settings}
[[sheet]]
match = "*"
collection = "talks"
[sheet.resource_type]
constant = "presentation-other"
[[sheet.field]]
source = "title"
target = "/metadata/title"
[[sheet.field]]
source = "pub_link"
target = "/metadata/identifiers"
transform = "identifier"
args = {{ scheme = "url" }}
append = true
"""
SITE = "https://dc.example.edu"
PREFIX = "archive/site/"
TALK = "https://media.example.org/media/talk/1_abcdefgh"
ARTICLE = "https://blog.example.org/2020/12/07/an-article/"
RECORDING = MediaOutcome(FILE, name="Talk.mp4", size=500, via="yt-dlp (Kaltura)")


class Media:
    """Says what each link is, as a resolver would."""

    def __init__(self, answers: dict):
        self.answers = answers

    def resolve(self, text):
        return self.answers[text.strip()]


class NoMedia:
    def resolve(self, text):
        raise AssertionError("media should not be asked about")


def profile(tmp_path, settings=MEDIA):
    path = tmp_path / "p.toml"
    path.write_text(PROFILE.format(settings=settings))
    return load_profile(path, known_transforms=known_transforms())


def row(key, link="", folder="", **cells):
    base = {column: "" for column in COLUMNS}
    base.update(
        context_key=key, title=f"Title {key}", multimedia_url=link,
        has_fulltext="TRUE" if folder else "FALSE",
        front_end_url=f"{SITE}/{folder}" if folder else "",
        author1_fname="A", author1_lname="B",
    )
    base.update(cells)
    return base


def convert(made, rows, media=None, files=None):
    table = Table(name="Inventory", columns=COLUMNS, rows=tuple(rows))
    return convert_workbook(
        Workbook(tables=(table,)), made, as_of="2026-12-02", files=files, media=media
    )


def one(result):
    (record,) = result.collections["talks"]
    return record


def links(record):
    return [i["identifier"] for i in record["metadata"]["identifiers"] if i["scheme"] == "url"]


def changes(result, source="multimedia_url"):
    return [change for change in result.value_changes if change.source == source]


class TestADownloadedRecording:
    def test_it_is_a_file_of_the_record(self, tmp_path):
        result = convert(profile(tmp_path), [row("1", TALK)], Media({TALK: RECORDING}))
        assert one(result)["files"] == {
            "enabled": True,
            "entries": {"Talk.mp4": {"key": "Talk.mp4", "size": 500, "source": TALK}},
        }

    def test_the_record_keeps_the_link_as_well(self, tmp_path):
        result = convert(profile(tmp_path), [row("1", TALK)], Media({TALK: RECORDING}))
        assert links(one(result)) == [TALK]

    def test_the_log_says_where_the_file_came_from(self, tmp_path):
        result = convert(profile(tmp_path), [row("1", TALK)], Media({TALK: RECORDING}))
        (change,) = changes(result)
        assert (change.target, change.raw, change.action) == (
            "/files/entries/Talk.mp4", TALK, "transformed"
        )
        assert change.result == {"key": "Talk.mp4", "size": 500}

    def test_it_joins_the_files_the_record_has_in_the_archive(self, tmp_path):
        index = ArchiveIndex([ArchiveObject(PREFIX + "talks/3/Slides.pdf", 100)], PREFIX)
        result = convert(
            profile(tmp_path, FILES + MEDIA), [row("1", TALK, folder="talks/3")],
            Media({TALK: RECORDING}), files=FileOptions(index=index),
        )
        assert list(one(result)["files"]["entries"]) == ["Slides.pdf", "Talk.mp4"]

    def test_media_named_like_a_file_the_record_has_is_told_apart(self, tmp_path):
        index = ArchiveIndex([ArchiveObject(PREFIX + "talks/3/Talk.mp4", 100)], PREFIX)
        result = convert(
            profile(tmp_path, FILES + MEDIA), [row("1", TALK, folder="talks/3")],
            Media({TALK: RECORDING}), files=FileOptions(index=index),
        )
        entries = one(result)["files"]["entries"]
        assert {key: entry["size"] for key, entry in entries.items()} == {
            "Talk.mp4": 100, "media_Talk.mp4": 500,
        }

    def test_two_records_whose_media_has_one_name_get_names_of_their_own(self, tmp_path):
        other = "https://media.example.org/media/talk/1_zzzzzzzz"
        media = Media({TALK: RECORDING, other: RECORDING})
        result = convert(profile(tmp_path), [row("1", TALK), row("2", other)], media)
        keys = [list(record["files"]["entries"]) for record in result.collections["talks"]]
        assert keys == [["1_Talk.mp4"], ["2_Talk.mp4"]]

    def test_records_in_archive_folders_get_the_folder_in_front(self, tmp_path):
        other = "https://media.example.org/media/talk/1_zzzzzzzz"
        index = ArchiveIndex(
            [ArchiveObject(PREFIX + "talks/3/a.pdf", 1), ArchiveObject(PREFIX + "talks/4/b.pdf", 1)],
            PREFIX,
        )
        result = convert(
            profile(tmp_path, FILES + MEDIA),
            [row("1", TALK, folder="talks/3"), row("2", other, folder="talks/4")],
            Media({TALK: RECORDING, other: RECORDING}), files=FileOptions(index=index),
        )
        keys = [list(record["files"]["entries"]) for record in result.collections["talks"]]
        assert keys == [["a.pdf", "talks_3_Talk.mp4"], ["b.pdf", "talks_4_Talk.mp4"]]

    def test_media_above_the_size_limit_is_left_out_and_listed(self, tmp_path):
        index = ArchiveIndex([ArchiveObject(PREFIX + "talks/3/Slides.pdf", 100)], PREFIX)
        result = convert(
            profile(tmp_path, FILES + MEDIA), [row("1", TALK, folder="talks/3")],
            Media({TALK: RECORDING}),
            files=FileOptions(index=index, size_limit=parse_size("200")),
        )
        files = one(result)["files"]
        assert list(files["entries"]) == ["Slides.pdf"]
        assert [item["key"] for item in files["skipped"]] == ["Talk.mp4"]
        assert [item.key for item in result.skipped_files] == ["Talk.mp4"]

    def test_the_records_access_is_left_as_it_was(self, tmp_path):
        result = convert(profile(tmp_path), [row("1", TALK)], Media({TALK: RECORDING}))
        assert "access" not in one(result)


def held_in_the_archive(name, size=500):
    """The files of a record whose archive folder holds one file."""
    index = ArchiveIndex([ArchiveObject(PREFIX + "talks/3/" + name, size)], PREFIX)
    return FileOptions(index=index)


class TestARecordingTheRecordAlreadyHas:
    """Digital Commons often holds the recording the link leads to as a file
    of the record. The download is then the same file a second time: as many
    bytes, of the same kind, under whatever name the media site gave it."""

    def convert(self, tmp_path, held="Episode 4.mp4", size=500):
        return convert(
            profile(tmp_path, FILES + MEDIA), [row("1", TALK, folder="talks/3")],
            Media({TALK: RECORDING}), files=held_in_the_archive(held, size),
        )

    def test_it_is_not_attached_a_second_time(self, tmp_path):
        entries = one(self.convert(tmp_path))["files"]["entries"]
        assert list(entries) == ["Episode 4.mp4"]

    def test_the_case_of_the_extension_does_not_tell_two_files_apart(self, tmp_path):
        entries = one(self.convert(tmp_path, held="Episode 4.MP4"))["files"]["entries"]
        assert list(entries) == ["Episode 4.MP4"]

    def test_the_record_still_keeps_the_link(self, tmp_path):
        assert links(one(self.convert(tmp_path))) == [TALK]

    def test_a_file_of_the_same_size_and_another_kind_is_another_file(self, tmp_path):
        entries = one(self.convert(tmp_path, held="Slides.pdf"))["files"]["entries"]
        assert list(entries) == ["Slides.pdf", "Talk.mp4"]

    def test_a_recording_of_another_size_is_another_file(self, tmp_path):
        entries = one(self.convert(tmp_path, size=499))["files"]["entries"]
        assert list(entries) == ["Episode 4.mp4", "Talk.mp4"]

    def test_the_log_says_why_the_download_was_left_out(self, tmp_path):
        (change,) = changes(self.convert(tmp_path))
        assert (change.raw, change.action, change.result) == (TALK, "dropped", None)
        assert "already" in change.reason

    def test_it_is_counted_apart_from_the_recordings_attached(self, tmp_path):
        assert self.convert(tmp_path).media == {ALREADY_HELD: 1}


class TestAWebPage:
    def test_it_is_kept_as_a_link_to_the_work(self, tmp_path):
        result = convert(profile(tmp_path), [row("1", ARTICLE)], Media({ARTICLE: MediaOutcome(PAGE)}))
        record = one(result)
        assert links(record) == [ARTICLE]
        assert record["files"] == {"enabled": False}
        assert result.issues == []

    def test_a_link_the_record_already_has_is_not_repeated(self, tmp_path):
        result = convert(
            profile(tmp_path), [row("1", ARTICLE, pub_link=ARTICLE)],
            Media({ARTICLE: MediaOutcome(PAGE)}),
        )
        assert links(one(result)) == [ARTICLE]

    def test_it_comes_after_the_records_other_links(self, tmp_path):
        result = convert(
            profile(tmp_path), [row("1", ARTICLE, pub_link="https://publisher.example/a")],
            Media({ARTICLE: MediaOutcome(PAGE)}),
        )
        assert links(one(result)) == ["https://publisher.example/a", ARTICLE]


class TestALinkThatCouldNotBeFetched:
    OUTCOME = MediaOutcome(UNFETCHED, detail="could not be reached: timed out")

    def test_it_is_kept_as_a_link(self, tmp_path):
        result = convert(profile(tmp_path), [row("1", TALK)], Media({TALK: self.OUTCOME}))
        assert links(one(result)) == [TALK]
        assert one(result)["files"] == {"enabled": False}

    def test_it_is_raised_with_the_reason(self, tmp_path):
        result = convert(profile(tmp_path), [row("1", TALK)], Media({TALK: self.OUTCOME}))
        (issue,) = result.issues
        assert (issue.sheet, issue.record_id) == ("Inventory", "1")
        assert "could not be reached: timed out" in issue.message
        assert TALK in issue.message


class TestADeadLink:
    """A link that answers 404 leads nowhere now, and is still the only
    trace of where the work was: it is kept as a link, not left out."""

    OUTCOME = MediaOutcome(GONE, detail="the address answers 404")

    def test_it_is_kept_as_a_link(self, tmp_path):
        result = convert(profile(tmp_path), [row("1", TALK)], Media({TALK: self.OUTCOME}))
        assert links(one(result)) == [TALK]
        assert one(result)["files"] == {"enabled": False}

    def test_a_link_the_record_already_has_is_not_repeated(self, tmp_path):
        result = convert(
            profile(tmp_path), [row("1", TALK, pub_link=TALK)], Media({TALK: self.OUTCOME})
        )
        assert links(one(result)) == [TALK]

    def test_the_log_says_it_was_kept_and_how_it_answered(self, tmp_path):
        result = convert(profile(tmp_path), [row("1", TALK)], Media({TALK: self.OUTCOME}))
        (change,) = changes(result)
        assert (change.raw, change.action, change.result) == (
            TALK, "transformed", {"identifier": TALK, "scheme": "url"},
        )
        assert "404" in change.reason

    def test_it_is_raised_with_how_it_answered(self, tmp_path):
        result = convert(profile(tmp_path), [row("1", TALK)], Media({TALK: self.OUTCOME}))
        (issue,) = result.issues
        assert (issue.sheet, issue.record_id) == ("Inventory", "1")
        assert "the address answers 404" in issue.message
        assert TALK in issue.message


class TestWhatIsLeftOut:
    def test_a_cell_that_is_no_link_leaves_nothing(self, tmp_path):
        cell = "07/14/2023"
        outcome = MediaOutcome(INVALID, detail="not a link")
        result = convert(profile(tmp_path), [row("1", cell)], Media({cell: outcome}))
        record = one(result)
        assert links(record) == []
        assert record["files"] == {"enabled": False}
        (change,) = changes(result)
        assert (change.raw, change.action, change.result) == (cell, "dropped", None)
        assert result.issues == []

    def test_a_row_with_no_media_link_is_not_asked_about(self, tmp_path):
        result = convert(profile(tmp_path), [row("1", "")], NoMedia())
        assert links(one(result)) == []
        assert changes(result) == []


class TestWithoutAResolver:
    def test_a_link_is_kept_as_a_link(self, tmp_path):
        result = convert(profile(tmp_path), [row("1", TALK)])
        assert links(one(result)) == [TALK]
        assert one(result)["files"] == {"enabled": False}
        assert result.issues == []

    def test_a_cell_that_is_no_link_is_left_out(self, tmp_path):
        result = convert(profile(tmp_path), [row("1", "Author")])
        assert links(one(result)) == []
        (change,) = changes(result)
        assert change.action == "dropped"


class TestAProfileThatSaysNothingAboutMedia:
    def test_the_column_is_left_alone(self, tmp_path):
        result = convert(profile(tmp_path, settings=""), [row("1", TALK)], NoMedia())
        assert links(one(result)) == []
        assert one(result)["files"] == {"enabled": False}
        assert result.media == {}


def test_what_became_of_the_links_is_counted(tmp_path):
    media = Media({
        TALK: RECORDING, ARTICLE: MediaOutcome(PAGE),
        "https://gone.example/x": MediaOutcome(GONE, detail="the address answers 404"),
    })
    rows = [row("1", TALK), row("2", ARTICLE), row("3", "https://gone.example/x"),
            row("4", ARTICLE), row("5", "")]
    result = convert(profile(tmp_path), rows, media)
    assert result.media == {FILE: 1, PAGE: 2, GONE: 1}


class TestTheConversionLog:
    def test_the_media_column_is_documented_and_counts_as_mapped(self, tmp_path):
        made = profile(tmp_path)
        table = Table(name="Inventory", columns=COLUMNS, rows=(row("1", TALK),))
        doc = describe_sheet(table, made.sheets[0], made.defaults, "talks", media=made.media)
        assert doc["media"] == {"column": "multimedia_url"}
        assert "multimedia_url" not in doc["unmapped_columns"]

    def test_without_media_settings_the_column_is_unmapped(self, tmp_path):
        made = profile(tmp_path, settings="")
        table = Table(name="Inventory", columns=COLUMNS, rows=(row("1", TALK),))
        doc = describe_sheet(table, made.sheets[0], made.defaults, "talks")
        assert "media" not in doc
        assert "multimedia_url" in doc["unmapped_columns"]

    def test_a_conversion_describes_what_it_does_with_the_column(self, tmp_path):
        result = convert(profile(tmp_path), [row("1", TALK)], Media({TALK: RECORDING}))
        assert result.sheet_docs[0]["media"] == {"column": "multimedia_url"}
        payload = build_payload(
            input_name="in.xlsx", profile_name="p", as_of="2026-12-02",
            sheet_docs=result.sheet_docs, value_changes=result.value_changes,
            issues=result.issues,
        )
        text = render_text(payload)
        assert "Media:" in text
        assert "multimedia_url" in text


EMBARGO = """
[[sheet.field]]
source = "embargo_date"
target = "/access"
transform = "embargo"
args = { fulltext_column = "has_fulltext" }
"""


class TestARecordingUnderARunningEmbargo:
    """A record whose row is flagged as having no full text can still be
    given a file: the recording its link leads to."""

    def convert(self, tmp_path, media):
        path = tmp_path / "p.toml"
        path.write_text(PROFILE.format(settings=MEDIA) + EMBARGO)
        made = load_profile(path, known_transforms=known_transforms())
        table = Table(
            name="Inventory", columns=(*COLUMNS, "embargo_date"),
            rows=(row("1", TALK, embargo_date="2030-06-01"),),
        )
        result = convert_workbook(
            Workbook(tables=(table,)), made, as_of="2026-12-02", media=media
        )
        return one(result)

    def test_a_downloaded_recording_is_held_back(self, tmp_path):
        record = self.convert(tmp_path, Media({TALK: RECORDING}))
        assert list(record["files"]["entries"]) == ["Talk.mp4"]
        assert record["access"] == {
            "record": "public", "files": "restricted",
            "embargo": {"active": True, "until": "2030-06-01"},
        }

    def test_a_link_that_is_only_a_page_leaves_nothing_to_hold_back(self, tmp_path):
        record = self.convert(tmp_path, Media({TALK: MediaOutcome(PAGE)}))
        assert "access" not in record
