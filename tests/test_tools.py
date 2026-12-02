"""Behavioural tests for fetching yt-dlp and ffmpeg for the machine at hand.

Nothing is downloaded: a fake stands in for the release server.
"""

import hashlib
import io
import os
import platform
import sys
import tarfile
import zipfile

import pytest
import requests

from bepress_importer.tools import (
    Platform,
    ToolError,
    download,
    ensure_ffmpeg,
    ensure_ytdlp,
    ffmpeg_asset,
    this_platform,
    ytdlp_asset,
)

YTDLP = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/"
FFMPEG = "https://github.com/yt-dlp/FFmpeg-Builds/releases/latest/download/"
LINUX = Platform("Linux", "x86_64")
MAC = Platform("Darwin", "arm64")
WINDOWS = Platform("Windows", "AMD64")
PROGRAM = b"#!/bin/sh\necho yt-dlp\n"


def sums(**files: bytes) -> bytes:
    return "".join(
        f"{hashlib.sha256(content).hexdigest()}  {name}\n" for name, content in files.items()
    ).encode()


class Release:
    """A release server: the files it has, and what was asked of it."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files
        self.asked: list[str] = []

    def __call__(self, url, destination) -> None:
        self.asked.append(url)
        if url not in self.files:
            raise OSError(f"404 for {url}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(self.files[url])


def no_fetch(url, destination):
    raise AssertionError(f"nothing should be fetched, but {url} was")


def ytdlp_release(asset: str = "yt-dlp_linux", listed: bytes = PROGRAM) -> Release:
    return Release({
        YTDLP + asset: PROGRAM,
        YTDLP + "SHA2-256SUMS": sums(**{"yt-dlp.tar.gz": b"other", asset: listed}),
    })


class TestWhichBuildFitsTheMachine:
    @pytest.mark.parametrize(
        "machine_platform, asset",
        [
            (Platform("Linux", "x86_64"), "yt-dlp_linux"),
            (Platform("Linux", "aarch64"), "yt-dlp_linux_aarch64"),
            (Platform("Linux", "arm64"), "yt-dlp_linux_aarch64"),
            (Platform("Linux", "x86_64", musl=True), "yt-dlp_musllinux"),
            (Platform("Linux", "aarch64", musl=True), "yt-dlp_musllinux_aarch64"),
            (Platform("Darwin", "arm64"), "yt-dlp_macos"),
            (Platform("Darwin", "x86_64"), "yt-dlp_macos"),
            (Platform("Windows", "AMD64"), "yt-dlp.exe"),
            (Platform("Windows", "ARM64"), "yt-dlp_arm64.exe"),
            (Platform("Windows", "x86"), "yt-dlp_x86.exe"),
            (Platform("Linux", "riscv64"), "yt-dlp"),
            (Platform("FreeBSD", "amd64"), "yt-dlp"),
        ],
    )
    def test_yt_dlp(self, machine_platform, asset):
        assert ytdlp_asset(machine_platform) == asset

    @pytest.mark.parametrize(
        "machine_platform, asset",
        [
            (Platform("Linux", "x86_64"), "ffmpeg-master-latest-linux64-gpl.tar.xz"),
            (Platform("Linux", "aarch64"), "ffmpeg-master-latest-linuxarm64-gpl.tar.xz"),
            (Platform("Windows", "AMD64"), "ffmpeg-master-latest-win64-gpl.zip"),
            (Platform("Windows", "ARM64"), "ffmpeg-master-latest-winarm64-gpl.zip"),
            (Platform("Darwin", "arm64"), None),
            (Platform("Linux", "riscv64"), None),
        ],
    )
    def test_ffmpeg(self, machine_platform, asset):
        assert ffmpeg_asset(machine_platform) == asset

    def test_this_machine_is_described(self):
        assert this_platform().system == platform.system()
        assert this_platform().machine == platform.machine()


class TestYtDlpIsFetchedOnce:
    def test_the_build_for_the_machine_is_put_in_the_tools_folder(self, tmp_path):
        command = ensure_ytdlp(tmp_path / "tools", fetch=ytdlp_release(), platform=LINUX)
        program = tmp_path / "tools" / "yt-dlp_linux"
        assert command == [str(program)]
        assert program.read_bytes() == PROGRAM
        assert os.access(program, os.X_OK)

    def test_nothing_else_is_left_in_the_tools_folder(self, tmp_path):
        ensure_ytdlp(tmp_path / "tools", fetch=ytdlp_release(), platform=LINUX)
        assert [path.name for path in (tmp_path / "tools").iterdir()] == ["yt-dlp_linux"]

    def test_a_machine_with_no_build_runs_the_python_application(self, tmp_path):
        command = ensure_ytdlp(
            tmp_path, fetch=ytdlp_release("yt-dlp"), platform=Platform("Linux", "riscv64")
        )
        assert command == [sys.executable, str(tmp_path / "yt-dlp")]

    def test_a_build_already_there_is_used_as_it_is(self, tmp_path):
        (tmp_path / "yt-dlp_linux").write_bytes(b"an older release")
        command = ensure_ytdlp(tmp_path, fetch=no_fetch, platform=LINUX)
        assert command == [str(tmp_path / "yt-dlp_linux")]
        assert (tmp_path / "yt-dlp_linux").read_bytes() == b"an older release"

    def test_a_download_that_does_not_match_its_checksum_is_refused(self, tmp_path):
        release = ytdlp_release(listed=b"what the release really holds")
        with pytest.raises(ToolError, match="checksum"):
            ensure_ytdlp(tmp_path, fetch=release, platform=LINUX)
        assert list(tmp_path.iterdir()) == []

    def test_a_build_the_release_has_no_checksum_for_is_refused(self, tmp_path):
        release = Release({
            YTDLP + "yt-dlp_linux": PROGRAM, YTDLP + "SHA2-256SUMS": sums(**{"yt-dlp": b"x"}),
        })
        with pytest.raises(ToolError, match="yt-dlp_linux"):
            ensure_ytdlp(tmp_path, fetch=release, platform=LINUX)
        assert list(tmp_path.iterdir()) == []

    @pytest.mark.parametrize(
        "error", [OSError("disk full"), requests.ConnectionError("no network")]
    )
    def test_a_download_that_fails_says_what_could_not_be_had(self, tmp_path, error):
        def failing(url, destination):
            raise error

        with pytest.raises(ToolError, match="yt-dlp"):
            ensure_ytdlp(tmp_path, fetch=failing, platform=LINUX)


def tar_xz(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:xz") as archive:
        for name, content in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def zipped(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def ffmpeg_release(asset: str, archive: bytes) -> Release:
    return Release({FFMPEG + asset: archive, FFMPEG + "checksums.sha256": sums(**{asset: archive})})


LINUX_BUILD = "ffmpeg-master-latest-linux64-gpl.tar.xz"
WINDOWS_BUILD = "ffmpeg-master-latest-win64-gpl.zip"


def nowhere(name):
    return None


class TestFfmpeg:
    def test_one_already_installed_is_used(self, tmp_path):
        found = ensure_ffmpeg(
            tmp_path, fetch=no_fetch, platform=LINUX, which=lambda name: "/usr/bin/ffmpeg"
        )
        assert str(found) == "/usr/bin/ffmpeg"
        assert not tmp_path.joinpath("ffmpeg").exists()

    def test_the_static_build_is_unpacked_into_the_tools_folder(self, tmp_path):
        archive = tar_xz({
            "ffmpeg-master-latest-linux64-gpl/bin/ffmpeg": b"FFMPEG",
            "ffmpeg-master-latest-linux64-gpl/bin/ffprobe": b"FFPROBE",
            "ffmpeg-master-latest-linux64-gpl/doc/ffmpeg.html": b"<html>",
        })
        found = ensure_ffmpeg(
            tmp_path, fetch=ffmpeg_release(LINUX_BUILD, archive), platform=LINUX, which=nowhere
        )
        assert found == tmp_path / "ffmpeg"
        assert found.read_bytes() == b"FFMPEG"
        assert os.access(found, os.X_OK)
        assert (tmp_path / "ffprobe").read_bytes() == b"FFPROBE"
        assert sorted(path.name for path in tmp_path.iterdir()) == ["ffmpeg", "ffprobe"]

    def test_the_windows_build_is_a_zip(self, tmp_path):
        archive = zipped({
            "ffmpeg-master-latest-win64-gpl/bin/ffmpeg.exe": b"FFMPEG",
            "ffmpeg-master-latest-win64-gpl/bin/ffprobe.exe": b"FFPROBE",
        })
        found = ensure_ffmpeg(
            tmp_path, fetch=ffmpeg_release(WINDOWS_BUILD, archive), platform=WINDOWS,
            which=nowhere,
        )
        assert found == tmp_path / "ffmpeg.exe"
        assert found.read_bytes() == b"FFMPEG"

    def test_one_already_in_the_tools_folder_is_used(self, tmp_path):
        (tmp_path / "ffmpeg").write_bytes(b"FFMPEG")
        found = ensure_ffmpeg(tmp_path, fetch=no_fetch, platform=LINUX, which=nowhere)
        assert found == tmp_path / "ffmpeg"

    def test_a_machine_with_no_build_goes_without(self, tmp_path):
        assert ensure_ffmpeg(tmp_path, fetch=no_fetch, platform=MAC, which=nowhere) is None

    def test_nothing_is_written_outside_the_tools_folder(self, tmp_path):
        tools = tmp_path / "deep" / "tools"
        archive = tar_xz({
            "../../ffmpeg": b"ESCAPED", "../../evil": b"EVIL", "build/bin/ffmpeg": b"FFMPEG",
        })
        ensure_ffmpeg(
            tools, fetch=ffmpeg_release(LINUX_BUILD, archive), platform=LINUX, which=nowhere
        )
        outside = [
            path for path in tmp_path.rglob("*") if path.is_file() and tools not in path.parents
        ]
        assert outside == []

    def test_a_build_that_does_not_match_its_checksum_is_refused(self, tmp_path):
        archive = tar_xz({"build/bin/ffmpeg": b"FFMPEG"})
        release = Release({
            FFMPEG + LINUX_BUILD: archive,
            FFMPEG + "checksums.sha256": sums(**{LINUX_BUILD: b"something else"}),
        })
        with pytest.raises(ToolError, match="checksum"):
            ensure_ffmpeg(tmp_path, fetch=release, platform=LINUX, which=nowhere)
        assert list(tmp_path.iterdir()) == []

    def test_an_archive_without_the_program_is_refused(self, tmp_path):
        archive = tar_xz({"build/doc/readme.txt": b"hello"})
        with pytest.raises(ToolError, match="ffmpeg"):
            ensure_ffmpeg(
                tmp_path, fetch=ffmpeg_release(LINUX_BUILD, archive), platform=LINUX,
                which=nowhere,
            )
        assert list(tmp_path.iterdir()) == []

    def test_an_archive_that_cannot_be_read_is_refused(self, tmp_path):
        with pytest.raises(ToolError, match="ffmpeg"):
            ensure_ffmpeg(
                tmp_path, fetch=ffmpeg_release(LINUX_BUILD, b"not an archive"),
                platform=LINUX, which=nowhere,
            )
        assert list(tmp_path.iterdir()) == []


class FakeResponse:
    def __init__(self, chunks, status=200, fail_after=None):
        self._chunks, self._status, self._fail_after = chunks, status, fail_after

    def raise_for_status(self):
        if self._status >= 400:
            raise requests.HTTPError(f"{self._status} for url")

    def iter_content(self, chunk_size=None):
        for number, chunk in enumerate(self._chunks):
            if self._fail_after is not None and number >= self._fail_after:
                raise requests.ConnectionError("connection lost")
            yield chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeSession:
    def __init__(self, response):
        self._response = response

    def get(self, url, **kwargs):
        return self._response


class TestDownload:
    def test_the_file_is_saved_whole(self, tmp_path):
        target = tmp_path / "sub" / "file.bin"
        download("https://x.example/file", target, session=FakeSession(FakeResponse([b"ab", b"cd"])))
        assert target.read_bytes() == b"abcd"
        assert [path.name for path in target.parent.iterdir()] == ["file.bin"]

    def test_a_refusal_leaves_no_file(self, tmp_path):
        target = tmp_path / "file.bin"
        with pytest.raises(requests.HTTPError):
            download("https://x.example/file", target, session=FakeSession(FakeResponse([], 404)))
        assert list(tmp_path.iterdir()) == []

    def test_a_download_cut_short_leaves_no_file(self, tmp_path):
        target = tmp_path / "file.bin"
        response = FakeResponse([b"ab", b"cd"], fail_after=1)
        with pytest.raises(requests.ConnectionError):
            download("https://x.example/file", target, session=FakeSession(response))
        assert list(tmp_path.iterdir()) == []
