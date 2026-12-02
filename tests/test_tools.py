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
    deno_asset,
    download,
    ensure_deno,
    ensure_ffmpeg,
    ensure_ytdlp,
    ffmpeg_asset,
    this_platform,
    ytdlp_asset,
)

YTDLP = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/"
FFMPEG = "https://github.com/yt-dlp/FFmpeg-Builds/releases/latest/download/"
DENO = "https://github.com/denoland/deno/releases/latest/download/"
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

    @pytest.mark.parametrize(
        "machine_platform, asset",
        [
            (Platform("Linux", "x86_64"), "deno-x86_64-unknown-linux-gnu.zip"),
            (Platform("Linux", "aarch64"), "deno-aarch64-unknown-linux-gnu.zip"),
            (Platform("Darwin", "arm64"), "deno-aarch64-apple-darwin.zip"),
            (Platform("Darwin", "x86_64"), "deno-x86_64-apple-darwin.zip"),
            (Platform("Windows", "AMD64"), "deno-x86_64-pc-windows-msvc.zip"),
            (Platform("Windows", "ARM64"), "deno-aarch64-pc-windows-msvc.zip"),
            (Platform("Linux", "x86_64", musl=True), None),
            (Platform("Linux", "riscv64"), None),
            (Platform("FreeBSD", "amd64"), None),
        ],
    )
    def test_deno(self, machine_platform, asset):
        assert deno_asset(machine_platform) == asset

    def test_this_machine_is_described(self):
        assert this_platform().system == platform.system()
        assert this_platform().machine == platform.machine()


class TestYtDlpIsFetched:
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


def offline(url, destination):
    raise requests.ConnectionError("no network")


class TestYtDlpIsKeptUpToDate:
    """Sites change and yt-dlp follows them, so every run that needs it asks
    the release what its current build is."""

    def test_the_releases_build_is_not_downloaded_again(self, tmp_path):
        ensure_ytdlp(tmp_path, fetch=ytdlp_release(), platform=LINUX)
        again = ytdlp_release()
        command = ensure_ytdlp(tmp_path, fetch=again, platform=LINUX)
        assert command == [str(tmp_path / "yt-dlp_linux")]
        assert YTDLP + "yt-dlp_linux" not in again.asked

    def test_an_older_build_is_replaced_by_the_releases(self, tmp_path):
        (tmp_path / "yt-dlp_linux").write_bytes(b"an older release")
        ensure_ytdlp(tmp_path, fetch=ytdlp_release(), platform=LINUX)
        assert (tmp_path / "yt-dlp_linux").read_bytes() == PROGRAM
        assert os.access(tmp_path / "yt-dlp_linux", os.X_OK)
        assert [path.name for path in tmp_path.iterdir()] == ["yt-dlp_linux"]

    def test_it_says_when_it_has_taken_a_newer_build(self, tmp_path):
        (tmp_path / "yt-dlp_linux").write_bytes(b"an older release")
        said = []
        ensure_ytdlp(tmp_path, fetch=ytdlp_release(), platform=LINUX, say=said.append)
        assert any("yt-dlp" in line for line in said)

    def test_when_the_release_cannot_be_asked_the_build_there_is_used(self, tmp_path):
        (tmp_path / "yt-dlp_linux").write_bytes(b"an older release")
        said = []
        command = ensure_ytdlp(tmp_path, fetch=offline, platform=LINUX, say=said.append)
        assert command == [str(tmp_path / "yt-dlp_linux")]
        assert (tmp_path / "yt-dlp_linux").read_bytes() == b"an older release"
        assert any("yt-dlp" in line for line in said)

    def test_a_newer_build_that_arrives_damaged_does_not_replace_the_one_there(self, tmp_path):
        (tmp_path / "yt-dlp_linux").write_bytes(b"an older release")
        release = ytdlp_release(listed=b"what the release really holds")
        said = []
        command = ensure_ytdlp(tmp_path, fetch=release, platform=LINUX, say=said.append)
        assert command == [str(tmp_path / "yt-dlp_linux")]
        assert (tmp_path / "yt-dlp_linux").read_bytes() == b"an older release"
        assert [path.name for path in tmp_path.iterdir()] == ["yt-dlp_linux"]
        assert said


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
        programs = sorted(p.name for p in tmp_path.iterdir() if not p.name.endswith(".release"))
        assert programs == ["ffmpeg", "ffprobe"]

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

    def build(self, content: bytes = b"FFMPEG") -> bytes:
        return tar_xz({"build/bin/ffmpeg": content, "build/bin/ffprobe": b"FFPROBE"})

    def test_the_releases_build_is_not_downloaded_again(self, tmp_path):
        ensure_ffmpeg(
            tmp_path, fetch=ffmpeg_release(LINUX_BUILD, self.build()), platform=LINUX,
            which=nowhere,
        )
        again = ffmpeg_release(LINUX_BUILD, self.build())
        found = ensure_ffmpeg(tmp_path, fetch=again, platform=LINUX, which=nowhere)
        assert found == tmp_path / "ffmpeg"
        assert FFMPEG + LINUX_BUILD not in again.asked

    def test_a_newer_build_replaces_the_one_there(self, tmp_path):
        ensure_ffmpeg(
            tmp_path, fetch=ffmpeg_release(LINUX_BUILD, self.build()), platform=LINUX,
            which=nowhere,
        )
        newer = ffmpeg_release(LINUX_BUILD, self.build(b"NEWER FFMPEG"))
        found = ensure_ffmpeg(tmp_path, fetch=newer, platform=LINUX, which=nowhere)
        assert found.read_bytes() == b"NEWER FFMPEG"
        assert os.access(found, os.X_OK)

    def test_one_whose_build_is_not_known_is_replaced(self, tmp_path):
        (tmp_path / "ffmpeg").write_bytes(b"put here by an earlier version")
        release = ffmpeg_release(LINUX_BUILD, self.build())
        found = ensure_ffmpeg(tmp_path, fetch=release, platform=LINUX, which=nowhere)
        assert found.read_bytes() == b"FFMPEG"

    def test_when_the_release_cannot_be_asked_the_one_there_is_used(self, tmp_path):
        (tmp_path / "ffmpeg").write_bytes(b"FFMPEG")
        said = []
        found = ensure_ffmpeg(
            tmp_path, fetch=offline, platform=LINUX, which=nowhere, say=said.append
        )
        assert found == tmp_path / "ffmpeg"
        assert found.read_bytes() == b"FFMPEG"
        assert any("ffmpeg" in line for line in said)

    def test_a_newer_build_that_cannot_be_unpacked_leaves_the_one_there(self, tmp_path):
        ensure_ffmpeg(
            tmp_path, fetch=ffmpeg_release(LINUX_BUILD, self.build()), platform=LINUX,
            which=nowhere,
        )
        broken = ffmpeg_release(LINUX_BUILD, b"not an archive")
        found = ensure_ffmpeg(tmp_path, fetch=broken, platform=LINUX, which=nowhere)
        assert found.read_bytes() == b"FFMPEG"
        assert (tmp_path / "ffprobe").read_bytes() == b"FFPROBE"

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


LINUX_DENO = "deno-x86_64-unknown-linux-gnu.zip"
WINDOWS_DENO = "deno-x86_64-pc-windows-msvc.zip"


def deno_release(asset: str = LINUX_DENO, program: bytes = b"DENO", name: str = "deno",
                 listed: bytes | None = None) -> Release:
    archive = zipped({name: program})
    return Release({
        DENO + asset: archive,
        DENO + asset + ".sha256sum": sums(**{asset: archive if listed is None else listed}),
    })


class TestDeno:
    """The JavaScript runtime yt-dlp needs for YouTube."""

    def test_one_already_installed_is_used(self, tmp_path):
        found = ensure_deno(
            tmp_path, fetch=no_fetch, platform=LINUX, which=lambda name: "/usr/bin/deno"
        )
        assert str(found) == "/usr/bin/deno"
        assert list(tmp_path.iterdir()) == []

    def test_the_releases_build_is_unpacked_into_the_tools_folder(self, tmp_path):
        found = ensure_deno(tmp_path, fetch=deno_release(), platform=LINUX, which=nowhere)
        assert found == tmp_path / "deno"
        assert found.read_bytes() == b"DENO"
        assert os.access(found, os.X_OK)
        programs = [p.name for p in tmp_path.iterdir() if not p.name.endswith(".release")]
        assert programs == ["deno"]

    def test_the_windows_release_words_its_checksum_differently(self, tmp_path):
        archive = zipped({"deno.exe": b"DENO"})
        digest = hashlib.sha256(archive).hexdigest().upper()
        listing = (
            f"\r\nAlgorithm : SHA256\r\nHash      : {digest}\r\n"
            f"Path      : C:\\a\\deno\\deno\\target\\release\\{WINDOWS_DENO}\r\n\r\n"
        ).encode()
        release = Release({
            DENO + WINDOWS_DENO: archive, DENO + WINDOWS_DENO + ".sha256sum": listing,
        })
        found = ensure_deno(tmp_path, fetch=release, platform=WINDOWS, which=nowhere)
        assert found == tmp_path / "deno.exe"
        assert found.read_bytes() == b"DENO"

    def test_a_machine_with_no_build_goes_without(self, tmp_path):
        found = ensure_deno(
            tmp_path, fetch=no_fetch, platform=Platform("Linux", "riscv64"), which=nowhere
        )
        assert found is None

    def test_a_build_that_does_not_match_its_checksum_is_refused(self, tmp_path):
        release = deno_release(listed=b"something else")
        with pytest.raises(ToolError, match="checksum"):
            ensure_deno(tmp_path, fetch=release, platform=LINUX, which=nowhere)
        assert list(tmp_path.iterdir()) == []

    def test_an_archive_without_the_program_is_refused(self, tmp_path):
        release = deno_release(name="readme.txt")
        with pytest.raises(ToolError, match="deno"):
            ensure_deno(tmp_path, fetch=release, platform=LINUX, which=nowhere)
        assert list(tmp_path.iterdir()) == []

    def test_nothing_is_written_outside_the_tools_folder(self, tmp_path):
        tools = tmp_path / "deep" / "tools"
        archive = zipped({"../../deno": b"ESCAPED", "bin/deno": b"DENO"})
        release = Release({
            DENO + LINUX_DENO: archive,
            DENO + LINUX_DENO + ".sha256sum": sums(**{LINUX_DENO: archive}),
        })
        ensure_deno(tools, fetch=release, platform=LINUX, which=nowhere)
        outside = [
            path for path in tmp_path.rglob("*") if path.is_file() and tools not in path.parents
        ]
        assert outside == []

    def test_the_releases_build_is_not_downloaded_again(self, tmp_path):
        ensure_deno(tmp_path, fetch=deno_release(), platform=LINUX, which=nowhere)
        again = deno_release()
        found = ensure_deno(tmp_path, fetch=again, platform=LINUX, which=nowhere)
        assert found == tmp_path / "deno"
        assert DENO + LINUX_DENO not in again.asked

    def test_a_newer_build_replaces_the_one_there(self, tmp_path):
        ensure_deno(tmp_path, fetch=deno_release(), platform=LINUX, which=nowhere)
        newer = deno_release(program=b"NEWER DENO")
        found = ensure_deno(tmp_path, fetch=newer, platform=LINUX, which=nowhere)
        assert found.read_bytes() == b"NEWER DENO"

    def test_when_the_release_cannot_be_asked_the_one_there_is_used(self, tmp_path):
        ensure_deno(tmp_path, fetch=deno_release(), platform=LINUX, which=nowhere)
        said = []
        found = ensure_deno(
            tmp_path, fetch=offline, platform=LINUX, which=nowhere, say=said.append
        )
        assert found.read_bytes() == b"DENO"
        assert any("deno" in line for line in said)

    def test_with_none_there_and_no_release_to_ask_there_is_none_to_be_had(self, tmp_path):
        with pytest.raises(ToolError, match="deno"):
            ensure_deno(tmp_path, fetch=offline, platform=LINUX, which=nowhere)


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
