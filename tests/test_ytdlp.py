"""Behavioural tests for running yt-dlp. The program itself is faked: each
test says what it would print, and how it would exit."""

import itertools
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from bepress_importer.ytdlp import YtDlp, YtDlpError, YtDlpNotRun


class Program:
    """yt-dlp, as far as its caller can tell: it is given arguments, may
    write files, prints, and exits."""

    def __init__(self, returncode=0, stdout="", stderr="", writes=None, error=None):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr
        self.writes = writes or {}
        self.error = error
        self.arguments: list[str] = []

    def __call__(self, arguments, **kwargs):
        self.arguments = list(arguments)
        if self.error:
            raise self.error
        for path, content in self.writes.items():
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_bytes(content)
        return SimpleNamespace(
            returncode=self.returncode, stdout=self.stdout, stderr=self.stderr
        )


def ytdlp(program, ffmpeg=None):
    return YtDlp(["/tools/yt-dlp"], ffmpeg=ffmpeg, run=program)


class TestDescribe:
    def test_what_yt_dlp_knows_about_a_link(self):
        info = {"extractor": "youtube", "_type": "video", "title": "A talk"}
        program = Program(stdout=json.dumps(info) + "\n")
        assert ytdlp(program).describe("https://youtu.be/abc") == info

    def test_the_link_is_what_yt_dlp_is_asked_about(self):
        program = Program(stdout="{}")
        ytdlp(program).describe("kaltura:662741:1_8es8iutm")
        assert program.arguments[0] == "/tools/yt-dlp"
        assert program.arguments[-1] == "kaltura:662741:1_8es8iutm"

    def test_a_site_yt_dlp_does_not_know_is_nothing_to_it(self):
        program = Program(
            returncode=1,
            stderr="WARNING: falling back\nERROR: Unsupported URL: https://a.example/page\n",
        )
        assert ytdlp(program).describe("https://a.example/page") is None

    def test_an_address_no_reader_of_yt_dlp_takes_is_nothing_to_it(self):
        program = Program(
            returncode=1,
            stderr="ERROR: No suitable extractor found for URL https://a.example/page\n",
        )
        assert ytdlp(program).describe("https://a.example/page") is None

    def test_a_failure_on_a_site_it_knows_is_told_in_its_own_words(self):
        program = Program(
            returncode=1,
            stderr="WARNING: something\nERROR: [youtube] abc: Video unavailable\n",
        )
        with pytest.raises(YtDlpError) as raised:
            ytdlp(program).describe("https://youtu.be/abc")
        assert str(raised.value) == "[youtube] abc: Video unavailable"

    def test_a_failure_with_no_message_still_says_something(self):
        with pytest.raises(YtDlpError) as raised:
            ytdlp(Program(returncode=2)).describe("https://youtu.be/abc")
        assert str(raised.value)

    def test_output_that_is_not_a_description_is_a_failure(self):
        with pytest.raises(YtDlpError):
            ytdlp(Program(stdout="not json")).describe("https://youtu.be/abc")

    def test_a_description_that_is_not_an_object_is_a_failure(self):
        with pytest.raises(YtDlpError):
            ytdlp(Program(stdout="null")).describe("https://youtu.be/abc")

    def test_a_program_that_cannot_be_started_is_a_failure(self):
        program = Program(error=OSError("Exec format error"))
        with pytest.raises(YtDlpError, match="Exec format error"):
            ytdlp(program).describe("https://youtu.be/abc")

    def test_a_program_that_cannot_be_started_is_this_machines_fault_not_the_links(self):
        program = Program(error=OSError("Exec format error"))
        with pytest.raises(YtDlpNotRun):
            ytdlp(program).describe("https://youtu.be/abc")

    def test_a_failure_yt_dlp_reports_is_not_this_machines_fault(self):
        program = Program(returncode=1, stderr="ERROR: [youtube] abc: Video unavailable\n")
        with pytest.raises(YtDlpError) as raised:
            ytdlp(program).describe("https://youtu.be/abc")
        assert not isinstance(raised.value, YtDlpNotRun)

    def test_a_program_that_never_answers_is_a_failure(self):
        program = Program(error=subprocess.TimeoutExpired("yt-dlp", 180))
        with pytest.raises(YtDlpError):
            ytdlp(program).describe("https://youtu.be/abc")


class TestDownload:
    def test_the_file_yt_dlp_wrote(self, tmp_path):
        written = tmp_path / "media" / "A_talk.mp4"
        program = Program(stdout=f"{written}\n", writes={written: b"video"})
        assert ytdlp(program).download("https://youtu.be/abc", tmp_path / "media") == written
        assert written.read_bytes() == b"video"

    def test_it_is_told_where_to_write(self, tmp_path):
        written = tmp_path / "media" / "A_talk.mp4"
        program = Program(stdout=f"{written}\n", writes={written: b"video"})
        ytdlp(program).download("https://youtu.be/abc", tmp_path / "media")
        assert str(tmp_path / "media") in program.arguments
        assert program.arguments[-1] == "https://youtu.be/abc"

    def test_other_lines_it_prints_are_not_the_file(self, tmp_path):
        written = tmp_path / "A_talk.mp4"
        program = Program(stdout=f"[info] something\n{written}\n\n", writes={written: b"v"})
        assert ytdlp(program).download("https://youtu.be/abc", tmp_path) == written

    def test_a_failed_download_is_told_in_its_own_words(self, tmp_path):
        program = Program(returncode=1, stderr="ERROR: [vimeo] 1: needs a login\n")
        with pytest.raises(YtDlpError) as raised:
            ytdlp(program).download("https://vimeo.com/1", tmp_path)
        assert str(raised.value) == "[vimeo] 1: needs a login"

    def test_a_file_it_names_but_did_not_write_is_a_failure(self, tmp_path):
        # what happens when two streams could not be joined: yt-dlp exits
        # well and names a file that is not there
        program = Program(stdout=f"{tmp_path / 'A_talk.mkv'}\n")
        with pytest.raises(YtDlpError, match="A_talk.mkv"):
            ytdlp(program).download("https://youtu.be/abc", tmp_path)

    def test_naming_no_file_is_a_failure(self, tmp_path):
        with pytest.raises(YtDlpError):
            ytdlp(Program(stdout="")).download("https://youtu.be/abc", tmp_path)

    def test_a_program_that_cannot_be_started_is_a_failure(self, tmp_path):
        with pytest.raises(YtDlpError):
            ytdlp(Program(error=OSError("gone"))).download("https://youtu.be/abc", tmp_path)

    def test_without_ffmpeg_it_is_asked_for_a_single_file(self, tmp_path):
        # yt-dlp's contract: separate picture and sound need ffmpeg to join
        written = tmp_path / "A_talk.mp4"
        program = Program(stdout=f"{written}\n", writes={written: b"v"})
        ytdlp(program).download("https://youtu.be/abc", tmp_path)
        chosen = program.arguments[program.arguments.index("-f") + 1]
        assert "+" not in chosen
        assert "--ffmpeg-location" not in program.arguments

    def test_with_ffmpeg_it_is_told_where_ffmpeg_is_and_chooses_freely(self, tmp_path):
        written = tmp_path / "A_talk.mkv"
        program = Program(stdout=f"{written}\n", writes={written: b"v"})
        ytdlp(program, ffmpeg=Path("/tools/ffmpeg")).download("https://youtu.be/abc", tmp_path)
        at = program.arguments.index("--ffmpeg-location")
        assert program.arguments[at + 1] == "/tools/ffmpeg"
        assert "-f" not in program.arguments


class TestALinkIsNeverAnOption:
    """A link comes from a spreadsheet cell. Whatever it holds, yt-dlp must
    take it as the thing to fetch, not as one of its own options."""

    def test_when_describing(self):
        program = Program(stdout="{}")
        ytdlp(program).describe("--exec=rm")
        assert program.arguments[-2:] == ["--", "--exec=rm"]

    def test_when_downloading(self, tmp_path):
        written = tmp_path / "A_talk.mp4"
        program = Program(stdout=f"{written}\n", writes={written: b"v"})
        ytdlp(program).download("--exec=rm", tmp_path)
        assert program.arguments[-2:] == ["--", "--exec=rm"]


class TestOnlySitesYtDlpKnows:
    """yt-dlp's generic reader fetches any address it is given and looks for
    a player in it. It is switched off: an address is only ever contacted by
    the reader of the site it belongs to."""

    def switched_off(self, arguments):
        return any(
            option == "--use-extractors" and value == "default,-generic"
            for option, value in itertools.pairwise(arguments)
        )

    def test_describing(self):
        program = Program(stdout="{}")
        ytdlp(program).describe("https://a.example/page")
        assert self.switched_off(program.arguments)

    def test_downloading(self, tmp_path):
        written = tmp_path / "Talk.mp4"
        program = Program(stdout=f"{written}\n", writes={written: b"v"})
        ytdlp(program).download("https://youtu.be/abc", tmp_path)
        assert self.switched_off(program.arguments)


class TestTheOperatorsOwnSettingsAreLeftOut:
    """A yt-dlp configuration file on the machine (a format cap, an archive
    of what was downloaded before) would change what is fetched."""

    def test_describing(self):
        program = Program(stdout="{}")
        ytdlp(program).describe("https://youtu.be/abc")
        assert "--ignore-config" in program.arguments

    def test_downloading(self, tmp_path):
        written = tmp_path / "Talk.mp4"
        program = Program(stdout=f"{written}\n", writes={written: b"v"})
        ytdlp(program).download("https://youtu.be/abc", tmp_path)
        assert "--ignore-config" in program.arguments


class TestJoining:
    def test_with_ffmpeg_separate_picture_and_sound_can_be_joined(self):
        assert ytdlp(Program(), ffmpeg=Path("/tools/ffmpeg")).joins is True

    def test_without_ffmpeg_they_cannot(self):
        assert ytdlp(Program()).joins is False


class TestTheJavaScriptRuntime:
    """YouTube needs yt-dlp to run JavaScript, which it does with deno."""

    DENO = Path("/tools/deno")

    def given(self, arguments):
        return [
            value for option, value in itertools.pairwise(arguments)
            if option == "--js-runtimes"
        ]

    def test_describing_uses_the_deno_it_is_given(self):
        program = Program(stdout="{}")
        YtDlp(["/tools/yt-dlp"], run=program, deno=self.DENO).describe("https://youtu.be/abc")
        assert self.given(program.arguments) == ["deno:/tools/deno"]

    def test_downloading_uses_it_too(self, tmp_path):
        written = tmp_path / "Talk.mp4"
        program = Program(stdout=f"{written}\n", writes={written: b"v"})
        YtDlp(["/tools/yt-dlp"], run=program, deno=self.DENO).download(
            "https://youtu.be/abc", tmp_path
        )
        assert self.given(program.arguments) == ["deno:/tools/deno"]

    def test_without_one_yt_dlp_is_left_to_look_for_its_own(self):
        program = Program(stdout="{}")
        ytdlp(program).describe("https://youtu.be/abc")
        assert self.given(program.arguments) == []

    def test_it_says_which_it_has(self):
        assert YtDlp(["/tools/yt-dlp"], deno=self.DENO).deno == self.DENO
        assert ytdlp(Program()).deno is None
