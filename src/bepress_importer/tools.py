"""Programs the import needs but Python cannot provide: yt-dlp, and the
ffmpeg and deno it works with.

Each is downloaded for the machine running the import into a tools
directory, and kept current: whenever one is needed, its release is asked
what its current build is, and a newer build replaces the one in the
directory. This is the only module that fetches programs.
"""

from __future__ import annotations

import contextlib
import hashlib
import platform as platform_module
import re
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
DENO_RELEASE = "https://github.com/denoland/deno/releases/latest/download/"
# The release's Python zip application: runs wherever the importer does.
YTDLP_PYTHON = "yt-dlp"


class ToolError(Exception):
    """A tool could not be had: the download failed, was not the file the
    release lists, or did not hold the program."""


# fetch(url, destination): download one file to a local path
Fetch = Callable[[str, Path], None]
# say(line): tell the person running the import something
Say = Callable[[str], None]


def _quiet(line: str) -> None:
    pass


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


def deno_asset(platform: Platform) -> str | None:
    """The deno release's build for a machine, if it has one."""
    machine = platform.machine.lower()
    targets = {
        "Linux": "unknown-linux-gnu", "Darwin": "apple-darwin", "Windows": "pc-windows-msvc",
    }
    target = targets.get(platform.system)
    if target is None or platform.musl or machine not in _X64 + _ARM64:
        return None
    return f"deno-{'x86_64' if machine in _X64 else 'aarch64'}-{target}.zip"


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


def _digest_of(listing: str, asset: str, sole: bool) -> str | None:
    """The checksum a release lists for one of its files. `sole`: the
    listing is about that file alone, and may word itself in other ways
    (deno's Windows listings are a PowerShell table)."""
    for line in listing.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[1].strip().lstrip("*") == asset:
            return parts[0].lower()
    found = re.findall(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{64}(?![0-9A-Fa-f])", listing)
    return found[0].lower() if sole and len(found) == 1 else None


def _listed(release: str, sums: str, asset: str, tools_dir: Path, fetch: Fetch,
            sole: bool = False) -> str:
    """The checksum of a release's current build of a file. Raises ToolError
    when the release cannot be asked or lists none."""
    import requests

    tools_dir.mkdir(parents=True, exist_ok=True)
    listing = tools_dir / f"{sums}.fetching"
    try:
        fetch(release + sums, listing)
        expected = _digest_of(listing.read_text(errors="replace"), asset, sole)
    except (OSError, ValueError, requests.RequestException) as exc:
        raise ToolError(f"{asset} could not be downloaded from {release}: {exc}") from exc
    finally:
        listing.unlink(missing_ok=True)
    if expected is None:
        raise ToolError(f"the release at {release} lists no checksum for {asset}")
    return expected


def _fetched(release: str, asset: str, expected: str, tools_dir: Path, fetch: Fetch) -> Path:
    """Download a release's file and return where it is, under a temporary
    name. Nothing is left behind when it cannot be had or is not the file
    the release lists."""
    import requests

    fetched = tools_dir / f"{asset}.fetching"
    try:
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
    return fetched


def _kept(name: str, exc: ToolError, say: Say) -> None:
    say(
        f"tools: could not get the current {name} ({exc}); the one already in the tools "
        "folder is used"
    )


def _make_runnable(path: Path) -> None:
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def ensure_ytdlp(
    tools_dir: Path, *, fetch: Fetch = download, platform: Platform | None = None,
    say: Say | None = None,
) -> list[str]:
    """The command that runs yt-dlp: the latest release's build for this
    machine, in `tools_dir`.

    The release is asked what its current build is each time. A build
    already there is kept when it is that one and replaced when it is not;
    when the release cannot be asked, or its build does not arrive whole,
    the build already there is used and `say` is told. Raises ToolError
    when there is none to use.
    """
    tools_dir = Path(tools_dir)
    say = say or _quiet
    asset = ytdlp_asset(platform or this_platform())
    program = tools_dir / asset
    try:
        expected = _listed(YTDLP_RELEASE, "SHA2-256SUMS", asset, tools_dir, fetch)
        if not (program.is_file() and _sha256(program) == expected):
            newer = program.is_file()
            fetched = _fetched(YTDLP_RELEASE, asset, expected, tools_dir, fetch)
            _make_runnable(fetched)
            fetched.replace(program)
            if newer:
                say("tools: yt-dlp has a newer release; it has been downloaded")
    except ToolError as exc:
        if not program.is_file():
            raise
        _kept("yt-dlp", exc, say)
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


def _unpacked(archive: Path, wanted: set[str], required: str, tools_dir: Path,
              what: str) -> None:
    """Put the wanted programs of a downloaded archive into the tools
    directory, and remove the archive.

    Only those programs are taken, each under its bare name: nothing an
    archive says about paths decides where a file is written. They are
    written beside their final names first, so programs already there are
    only replaced once the new ones are whole.
    """
    staged: dict[Path, Path] = {}
    try:
        for name, content in _members(archive):
            base = name.replace("\\", "/").rsplit("/", 1)[-1]
            target = tools_dir / base
            if base not in wanted or target in staged:
                continue
            staging = tools_dir / f"{base}.unpacking"
            staged[target] = staging
            with open(staging, "wb") as handle:
                shutil.copyfileobj(content, handle)
            _make_runnable(staging)
        if tools_dir / required not in staged:
            raise ToolError(f"the {what} does not hold {required}")
        for target, staging in staged.items():
            staging.replace(target)
    except (OSError, tarfile.TarError, zipfile.BadZipFile, EOFError) as exc:
        raise ToolError(f"the {what} could not be unpacked: {exc}") from exc
    finally:
        for staging in staged.values():
            staging.unlink(missing_ok=True)
        archive.unlink(missing_ok=True)


def _current(
    name: str, release: str, sums: str, asset: str, wanted: set[str], program: Path,
    fetch: Fetch, say: Say, sole: bool = False,
) -> Path:
    """A program that comes inside a release's archive, kept current.

    The archive it was unpacked from is remembered beside it (in
    "<program>.release"), by checksum. The release is asked for its current
    archive's checksum each time: the program is kept when it came from that
    archive, and otherwise the archive is downloaded and unpacked over it.
    When that cannot be done, a program already there is used and `say` is
    told; with none there, ToolError is raised.
    """
    tools_dir = program.parent
    stamp = program.with_name(program.name + ".release")
    try:
        expected = _listed(release, sums, asset, tools_dir, fetch, sole)
        have = stamp.read_text().strip() if program.is_file() and stamp.is_file() else ""
        if have != expected:
            newer = program.is_file()
            archive = _fetched(release, asset, expected, tools_dir, fetch)
            _unpacked(archive, wanted, program.name, tools_dir, f"{name} build {asset}")
            stamp.write_text(expected + "\n")
            if newer:
                say(f"tools: {name} has a newer build; it has been downloaded")
    except (ToolError, OSError) as exc:
        problem = exc if isinstance(exc, ToolError) else ToolError(str(exc))
        if not program.is_file():
            raise problem from exc
        _kept(name, problem, say)
    return program


def ensure_ffmpeg(
    tools_dir: Path, *, fetch: Fetch = download, platform: Platform | None = None,
    which: Callable[[str], str | None] = shutil.which,
    say: Say | None = None,
) -> Path | None:
    """Where ffmpeg is: the one installed on this machine, or the yt-dlp
    project's current static build, in `tools_dir` (see `_current`). None
    when the machine has none and no build is made for it.
    """
    installed = which("ffmpeg")
    if installed:
        return Path(installed)
    platform = platform or this_platform()
    asset = ffmpeg_asset(platform)
    suffix = ".exe" if platform.system == "Windows" else ""
    program = Path(tools_dir) / f"ffmpeg{suffix}"
    if asset is None:
        return program if program.is_file() else None
    return _current(
        "ffmpeg", FFMPEG_RELEASE, "checksums.sha256", asset,
        {f"ffmpeg{suffix}", f"ffprobe{suffix}"}, program, fetch, say or _quiet,
    )


def ensure_deno(
    tools_dir: Path, *, fetch: Fetch = download, platform: Platform | None = None,
    which: Callable[[str], str | None] = shutil.which,
    say: Say | None = None,
) -> Path | None:
    """Where deno is (the JavaScript runtime yt-dlp needs for YouTube): the
    one installed on this machine, or the current release's build, in
    `tools_dir` (see `_current`). None when the machine has none and no
    build is made for it.
    """
    installed = which("deno")
    if installed:
        return Path(installed)
    platform = platform or this_platform()
    asset = deno_asset(platform)
    suffix = ".exe" if platform.system == "Windows" else ""
    program = Path(tools_dir) / f"deno{suffix}"
    if asset is None:
        return program if program.is_file() else None
    return _current(
        "deno", DENO_RELEASE, f"{asset}.sha256sum", asset, {program.name}, program,
        fetch, say or _quiet, sole=True,
    )
