"""Programs the import needs but Python cannot provide: yt-dlp and ffmpeg.

Each is downloaded once, for the machine running the import, into a tools
directory. This is the only module that fetches programs.
"""

from __future__ import annotations

import contextlib
import hashlib
import platform as platform_module
import shutil
import stat
import sys
import tarfile
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

YTDLP_RELEASE = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/"
FFMPEG_RELEASE = "https://github.com/yt-dlp/FFmpeg-Builds/releases/latest/download/"
# The release's Python zip application: runs wherever the importer does.
YTDLP_PYTHON = "yt-dlp"


class ToolError(Exception):
    """A tool could not be had: the download failed, was not the file the
    release lists, or did not hold the program."""


# fetch(url, destination): download one file to a local path
Fetch = Callable[[str, Path], None]


@dataclass(frozen=True)
class Platform:
    """The machine a tool has to run on."""

    system: str
    machine: str
    musl: bool = False


def this_platform() -> Platform:
    """The machine running the importer."""
    system = platform_module.system()
    musl = (
        system == "Linux"
        and platform_module.libc_ver()[0] != "glibc"
        and any(Path("/lib").glob("ld-musl-*"))
    )
    return Platform(system, platform_module.machine(), musl)


_ARM64 = ("aarch64", "arm64")
_X64 = ("x86_64", "amd64")


def ytdlp_asset(platform: Platform) -> str:
    """The file of a yt-dlp release that runs on a machine: its standalone
    build, or the Python application where there is none."""
    machine = platform.machine.lower()
    if platform.system == "Linux" and machine in _X64 + _ARM64:
        name = "yt-dlp_musllinux" if platform.musl else "yt-dlp_linux"
        return f"{name}_aarch64" if machine in _ARM64 else name
    if platform.system == "Darwin":
        return "yt-dlp_macos"
    if platform.system == "Windows":
        if machine in _X64:
            return "yt-dlp.exe"
        if machine in _ARM64:
            return "yt-dlp_arm64.exe"
        if machine in ("x86", "i386", "i686"):
            return "yt-dlp_x86.exe"
    return YTDLP_PYTHON


def ffmpeg_asset(platform: Platform) -> str | None:
    """The static ffmpeg build for a machine, if the yt-dlp project makes one."""
    machine = platform.machine.lower()
    builds = {
        ("Linux", True): "linux64-gpl.tar.xz", ("Linux", False): "linuxarm64-gpl.tar.xz",
        ("Windows", True): "win64-gpl.zip", ("Windows", False): "winarm64-gpl.zip",
    }
    if platform.musl or machine not in _X64 + _ARM64:
        return None
    build = builds.get((platform.system, machine in _X64))
    return f"ffmpeg-master-latest-{build}" if build else None


def download(url: str, destination: Path, session=None) -> None:
    """Fetch a URL to a local path.

    The bytes go to a ".part" file first, so a download that fails never
    leaves a half-written file under the real name.
    """
    import requests

    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    part = destination.with_name(destination.name + ".part")
    try:
        with (session or requests).get(url, stream=True, timeout=(15, 120)) as response:
            response.raise_for_status()
            with open(part, "wb") as handle:
                handle.writelines(response.iter_content(chunk_size=1 << 20))
    except BaseException:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
        raise
    part.replace(destination)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _fetch_checked(release: str, sums: str, asset: str, tools_dir: Path, fetch: Fetch) -> Path:
    """Download a release's file beside its checksum list and return where it
    is, under a temporary name. Nothing is left behind when it cannot be had
    or is not the file the release lists."""
    import requests

    tools_dir.mkdir(parents=True, exist_ok=True)
    listing = tools_dir / f"{sums}.fetching"
    fetched = tools_dir / f"{asset}.fetching"
    try:
        fetch(release + sums, listing)
        expected = {
            name.lstrip("*"): digest.lower()
            for digest, name in (
                line.split(None, 1) for line in listing.read_text().splitlines() if line.strip()
            )
        }.get(asset)
        if expected is None:
            raise ToolError(f"the release at {release} lists no checksum for {asset}")
        fetch(release + asset, fetched)
        if _sha256(fetched) != expected:
            raise ToolError(
                f"{asset} from {release} does not match the release's checksum; "
                "the download is not used"
            )
    except (OSError, ValueError, requests.RequestException) as exc:
        fetched.unlink(missing_ok=True)
        raise ToolError(f"{asset} could not be downloaded from {release}: {exc}") from exc
    except ToolError:
        fetched.unlink(missing_ok=True)
        raise
    finally:
        listing.unlink(missing_ok=True)
    return fetched


def _make_runnable(path: Path) -> None:
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def ensure_ytdlp(
    tools_dir: Path, *, fetch: Fetch = download, platform: Platform | None = None
) -> list[str]:
    """The command that runs yt-dlp, downloading the latest release's build
    for this machine into `tools_dir` if it is not there yet.

    A build already there is used as it is: delete it to get a newer one.
    """
    tools_dir = Path(tools_dir)
    asset = ytdlp_asset(platform or this_platform())
    program = tools_dir / asset
    if not program.is_file():
        fetched = _fetch_checked(YTDLP_RELEASE, "SHA2-256SUMS", asset, tools_dir, fetch)
        _make_runnable(fetched)
        fetched.replace(program)
    return [sys.executable, str(program)] if asset == YTDLP_PYTHON else [str(program)]


def _members(archive: Path) -> Iterator[tuple[str, BinaryIO]]:
    """(name, content) of every regular file in a .zip or .tar.* archive."""
    if archive.name.removesuffix(".fetching").endswith(".zip"):
        with zipfile.ZipFile(archive) as opened:
            for info in opened.infolist():
                if not info.is_dir():
                    with opened.open(info) as content:
                        yield info.filename, content
        return
    with tarfile.open(archive) as opened:
        for member in opened:
            if member.isfile():
                content = opened.extractfile(member)
                if content is not None:
                    yield member.name, content


def ensure_ffmpeg(
    tools_dir: Path, *, fetch: Fetch = download, platform: Platform | None = None,
    which: Callable[[str], str | None] = shutil.which,
) -> Path | None:
    """Where ffmpeg is: the one installed on this machine, or the yt-dlp
    project's static build, downloaded into `tools_dir` if it is not there
    yet. None when the machine has none and no build is made for it.
    """
    installed = which("ffmpeg")
    if installed:
        return Path(installed)
    tools_dir = Path(tools_dir)
    platform = platform or this_platform()
    suffix = ".exe" if platform.system == "Windows" else ""
    program = tools_dir / f"ffmpeg{suffix}"
    if program.is_file():
        return program
    asset = ffmpeg_asset(platform)
    if asset is None:
        return None
    archive = _fetch_checked(FFMPEG_RELEASE, "checksums.sha256", asset, tools_dir, fetch)
    wanted = {f"ffmpeg{suffix}", f"ffprobe{suffix}"}
    written: list[Path] = []
    try:
        # Only the two programs are taken, each under its bare name: nothing
        # an archive says about paths decides where a file is written.
        for name, content in _members(archive):
            base = name.replace("\\", "/").rsplit("/", 1)[-1]
            target = tools_dir / base
            if base not in wanted or target in written:
                continue
            with open(target, "wb") as handle:
                shutil.copyfileobj(content, handle)
            _make_runnable(target)
            written.append(target)
        if program not in written:
            raise ToolError(f"the ffmpeg build {asset} does not hold {program.name}")
    except (OSError, tarfile.TarError, zipfile.BadZipFile, EOFError) as exc:
        for path in written:
            path.unlink(missing_ok=True)
        raise ToolError(f"the ffmpeg build {asset} could not be unpacked: {exc}") from exc
    except ToolError:
        for path in written:
            path.unlink(missing_ok=True)
        raise
    finally:
        archive.unlink(missing_ok=True)
    return program
