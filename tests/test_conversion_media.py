"""Behavioural tests for fetching media while converting: the cache, and the
options that say whether anything is fetched. A stand-in fetcher says what
each link is; nothing is downloaded."""

import json

from click.testing import CliRunner

from bepress_importer.cli import cli
from bepress_importer.conversion import make_ytdlp, run_conversion
from bepress_importer.media import FILE, PAGE, UNFETCHED, MediaOutcome
from bepress_importer.tools import ToolError
from bepress_importer.ytdlp import YtDlp

PROFILE = """
[profile]
name = "p"
{media}
[defaults]
record_id.column = "context_key"

[[sheet]]
match = "*"
collection = "talks"
[sheet.resource_type]
constant = "presentation-other"
[[sheet.field]]
source = "title"
target = "/metadata/title"
"""
MEDIA = """
[media]
column = "multimedia_url"
"""
TALK = "https://media.example.org/media/talk/1_abcdefgh"
ARTICLE = "https://blog.example.org/an-article/"
CSV = f"""context_key,title,multimedia_url,author1_fname,author1_lname
1,A talk,{TALK},Ada,Lovelace
2,An article,{ARTICLE},Ada,Lovelace
3,Nothing,,Ada,Lovelace
"""


class Fetching:
    def __init__(self, answers):
        self.answers = answers
        self.asked = []

    def __call__(self, link, directory):
        self.asked.append(link)
        answer = self.answers[link]
        if answer.kind == FILE:
            directory.mkdir(parents=True, exist_ok=True)
            (directory / answer.name).write_bytes(b"v" * answer.size)
        return answer


def never(link, directory):
    raise AssertionError(f"{link} should not be fetched")


ANSWERS = {
    TALK: MediaOutcome(FILE, name="Talk.mp4", size=7, via="yt-dlp (Kaltura)"),
    ARTICLE: MediaOutcome(PAGE, detail="a web page"),
}


def setup(tmp_path, media=MEDIA):
    (tmp_path / "p.toml").write_text(PROFILE.format(media=media))
    (tmp_path / "in.csv").write_text(CSV)


def convert(tmp_path, out="out", **options):
    said: list[str] = []
    options.setdefault("media_cache", str(tmp_path / "media-cache"))
    options.setdefault("tools_dir", str(tmp_path / "tools"))
    run = run_conversion(
        tmp_path / "in.csv", tmp_path / "p.toml", tmp_path / out, as_of="2026-12-02",
        echo=said.append, **options,
    )
    records = {
        record["metadata"]["title"]: record
        for record in json.loads((tmp_path / out / "talks.json").read_text())
    }
    return run, records, said


def links(record):
    return [i["identifier"] for i in record["metadata"]["identifiers"] if i["scheme"] == "url"]


class TestFetchingWhileConverting:
    def test_a_recording_is_downloaded_into_the_cache_and_attached(self, tmp_path):
        setup(tmp_path)
        _, records, _ = convert(tmp_path, media_fetcher=Fetching(ANSWERS))
        assert records["A talk"]["files"]["entries"] == {
            "Talk.mp4": {"key": "Talk.mp4", "size": 7, "source": TALK}
        }
        cached = [path for path in (tmp_path / "media-cache").rglob("Talk.mp4")]
        assert [path.read_bytes() for path in cached] == [b"vvvvvvv"]

    def test_a_web_page_is_kept_as_a_link(self, tmp_path):
        setup(tmp_path)
        _, records, _ = convert(tmp_path, media_fetcher=Fetching(ANSWERS))
        assert links(records["An article"]) == [ARTICLE]
        assert records["An article"]["files"] == {"enabled": False}

    def test_a_second_run_fetches_nothing_and_writes_the_same_records(self, tmp_path):
        setup(tmp_path)
        convert(tmp_path, out="first", media_fetcher=Fetching(ANSWERS))
        convert(tmp_path, out="second", media_fetcher=never)
        first = (tmp_path / "first" / "talks.json").read_bytes()
        assert (tmp_path / "second" / "talks.json").read_bytes() == first
        log = (tmp_path / "first" / "logs" / "conversion-log.json").read_bytes()
        assert (tmp_path / "second" / "logs" / "conversion-log.json").read_bytes() == log

    def test_the_run_says_what_became_of_the_links(self, tmp_path):
        setup(tmp_path)
        run, _, said = convert(tmp_path, media_fetcher=Fetching(ANSWERS))
        assert run.media == {FILE: 1, PAGE: 1}
        assert any(TALK in line for line in said)
        assert run.attached == 1


class TestWithFetchingOff:
    def test_an_unknown_link_is_kept_and_reported_as_not_checked(self, tmp_path):
        setup(tmp_path)
        run, records, _ = convert(tmp_path, media_fetch=False, media_fetcher=never)
        assert links(records["A talk"]) == [TALK]
        assert records["A talk"]["files"] == {"enabled": False}
        assert run.media == {UNFETCHED: 2}
        report = json.loads((tmp_path / "out" / "logs" / "report.json").read_text())
        assert any(TALK in issue["message"] for issue in report["issues"])

    def test_what_the_cache_has_is_used(self, tmp_path):
        setup(tmp_path)
        convert(tmp_path, out="first", media_fetcher=Fetching(ANSWERS))
        _, records, _ = convert(tmp_path, out="second", media_fetch=False, media_fetcher=never)
        assert list(records["A talk"]["files"]["entries"]) == ["Talk.mp4"]


class TestRechecking:
    def test_a_link_that_gave_no_file_is_asked_about_again(self, tmp_path):
        setup(tmp_path)
        convert(tmp_path, out="first", media_fetcher=Fetching(ANSWERS))
        now = {**ANSWERS, ARTICLE: MediaOutcome(FILE, name="article.pdf", size=3)}
        again = Fetching(now)
        _, records, _ = convert(tmp_path, out="second", media_recheck=True, media_fetcher=again)
        assert again.asked == [ARTICLE]
        assert list(records["An article"]["files"]["entries"]) == ["article.pdf"]


class TestWithoutFiles:
    def test_links_are_kept_and_nothing_is_fetched(self, tmp_path):
        setup(tmp_path)
        run, records, _ = convert(tmp_path, no_files=True, media_fetcher=never)
        assert links(records["A talk"]) == [TALK]
        assert records["A talk"]["files"] == {"enabled": False}
        assert not (tmp_path / "media-cache").exists()
        assert run.media == {}


class TestAProfileWithoutMedia:
    def test_nothing_is_fetched_or_made(self, tmp_path):
        setup(tmp_path, media="")
        run, records, said = convert(tmp_path, media_fetcher=never)
        assert links(records["A talk"]) == []
        assert not (tmp_path / "media-cache").exists()
        assert not (tmp_path / "tools").exists()
        assert run.media == {}
        assert not any(line.startswith("media") for line in said)


class TestTheCommand:
    def test_fetching_can_be_switched_off(self, tmp_path):
        setup(tmp_path)
        result = CliRunner().invoke(cli, [
            "convert", str(tmp_path / "in.csv"), "--profile", str(tmp_path / "p.toml"),
            "-o", str(tmp_path / "out"), "--as-of", "2026-12-02", "--no-media-fetch",
            "--media-cache", str(tmp_path / "cache"), "--tools", str(tmp_path / "tools"),
        ])
        assert result.exit_code == 0, result.output
        records = json.loads((tmp_path / "out" / "talks.json").read_text())
        assert links(records[0]) == [TALK]
        assert not (tmp_path / "tools").exists()

    def test_the_options_are_offered(self):
        text = CliRunner().invoke(cli, ["convert", "--help"]).output
        for option in ("--media-cache", "--no-media-fetch", "--recheck-media", "--tools"):
            assert option in text


def ready(tmp_path, said=None, **parts):
    """make_ytdlp with stand-ins for whatever the test does not name: yt-dlp,
    ffmpeg and deno are all to be had, and nothing is downloaded."""
    parts.setdefault("ensure_ytdlp", lambda tools: ["/tools/yt-dlp"])
    parts.setdefault("ensure_ffmpeg", lambda tools: tmp_path / "tools" / "ffmpeg")
    parts.setdefault("ensure_deno", lambda tools: tmp_path / "tools" / "deno")
    return make_ytdlp(tmp_path / "tools", [].append if said is None else said.append, **parts)


def unavailable(message):
    def ensure(tools):
        raise ToolError(message)

    return ensure


class TestGettingYtDlpReady:
    def test_it_is_made_from_the_tools_folder(self, tmp_path):
        asked = []

        def ytdlp(tools):
            asked.append(tools)
            return ["/tools/yt-dlp"]

        made = ready(tmp_path, ensure_ytdlp=ytdlp)
        assert isinstance(made, YtDlp)
        assert asked == [tmp_path / "tools"]

    def test_with_everything_to_hand_nothing_needs_saying(self, tmp_path):
        said = []
        made = ready(tmp_path, said)
        assert (made.joins, made.deno) == (True, tmp_path / "tools" / "deno")
        assert said == []

    def test_going_without_ffmpeg_is_said(self, tmp_path):
        said = []
        made = ready(tmp_path, said, ensure_ffmpeg=lambda tools: None)
        assert isinstance(made, YtDlp)
        assert any("ffmpeg" in line for line in said)
        # a link that ended in a file is never asked about again by --recheck-media
        assert not any("--recheck-media" in line for line in said)

    def test_ffmpeg_that_cannot_be_had_does_not_stop_yt_dlp(self, tmp_path):
        said = []
        made = ready(
            tmp_path, said, ensure_ffmpeg=unavailable("the ffmpeg build could not be unpacked")
        )
        assert isinstance(made, YtDlp)
        assert any("could not be unpacked" in line for line in said)

    def test_going_without_deno_is_said(self, tmp_path):
        said = []
        made = ready(tmp_path, said, ensure_deno=lambda tools: None)
        assert made.deno is None
        assert any("deno" in line for line in said)

    def test_deno_that_cannot_be_had_does_not_stop_yt_dlp(self, tmp_path):
        said = []
        made = ready(tmp_path, said, ensure_deno=unavailable("no build could be downloaded"))
        assert isinstance(made, YtDlp)
        assert made.deno is None
        assert any("no build could be downloaded" in line for line in said)

    def test_yt_dlp_that_cannot_be_had_is_an_error(self, tmp_path):
        import pytest

        with pytest.raises(ToolError):
            ready(tmp_path, ensure_ytdlp=unavailable("no network"))


SITE = "https://dc.example.edu"
FILES = '[files]\ns3 = "s3://bkt/archive/site/"\n'
EPISODE_CSV = (
    "context_key,title,multimedia_url,author1_fname,author1_lname,front_end_url,"
    "has_fulltext,native_filename,supplemental_filenames\n"
    f"1,A talk,{TALK},Ada,Lovelace,{SITE}/talks/1,TRUE,Episode.mp4,\n"
)
LISTING = "2026-09-09 01:44:19          7 archive/site/talks/1/Episode.mp4\n"


class TestARecordingTheArchiveAlreadyHolds:
    def test_the_run_says_it_was_not_attached_twice(self, tmp_path):
        (tmp_path / "p.toml").write_text(PROFILE.format(media=MEDIA + FILES))
        (tmp_path / "in.csv").write_text(EPISODE_CSV)
        (tmp_path / "listing.txt").write_text(LISTING)
        _, records, said = convert(
            tmp_path, media_fetcher=Fetching(ANSWERS), files_listing=str(tmp_path / "listing.txt"),
        )
        assert list(records["A talk"]["files"]["entries"]) == ["Episode.mp4"]
        (summary,) = [line for line in said if line.startswith("media: ") and "attached;" in line]
        assert "0 link(s) downloaded and attached" in summary
        assert "1 downloaded but already among the record's files" in summary
