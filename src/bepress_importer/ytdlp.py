"""Running yt-dlp: what it makes of a link, and downloading it."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

# How long yt-dlp may take to say what a link is. A download has no limit:
# a recording can be many gigabytes.
DESCRIBE_TIMEOUT = 180

# yt-dlp's generic reader fetches whatever address it is given and looks for
# a player in it. Without it, an address is contacted only by the reader of
# the site it belongs to, so a link to somewhere else is never fetched here.
# --ignore-config: a yt-dlp configuration file on the machine (a format cap,
# an archive of earlier downloads) must not change what is fetched.
KNOWN_SITES_ONLY = ("--ignore-config", "--use-extractors", "default,-generic")


class YtDlpError(Exception):
    """yt-dlp failed on a link of a site it knows, or could not be run.
    The message is its own."""


def _error_line(stderr: str) -> str:
    """The last error yt-dlp reported, without its "ERROR: " label."""
    lines = [line.strip() for line in (stderr or "").splitlines() if line.strip()]
    errors = [line for line in lines if line.startswith("ERROR:")]
    last = (errors or lines or [""])[-1]
    return last.removeprefix("ERROR:").strip()


class YtDlpNotRun(YtDlpError):
    """yt-dlp could not be started on this machine: nothing was learnt about
    the link."""


class YtDlp:
    """yt-dlp as a program: `command` starts it, `ffmpeg` is the ffmpeg it
    may join separate picture and sound with (None when there is none), and
    `deno` the JavaScript runtime it may use."""

    def __init__(self, command: list[str], ffmpeg: Path | None = None,
                 run=subprocess.run, deno: Path | None = None) -> None:
        self._command = list(command)
        self._ffmpeg = ffmpeg
        self._run = run
        self._deno = deno

    @property
    def deno(self) -> Path | None:
        """The deno it runs a site's JavaScript with (YouTube needs one);
        None leaves yt-dlp to find one on the machine, or go without."""
        return self._deno

    @property
    def joins(self) -> bool:
        """Whether separately served picture and sound can be joined."""
        return self._ffmpeg is not None

    def _call(self, arguments: list[str], timeout: int | None):
        # Callers end `arguments` with "--" and the link: a link comes from a
        # spreadsheet cell and must never be read as an option.
        runtime = ["--js-runtimes", f"deno:{self._deno}"] if self._deno else []
        try:
            return self._run(
                [*self._command, *runtime, *arguments],
                capture_output=True, text=True, timeout=timeout,
            )
        except OSError as exc:
            raise YtDlpNotRun(f"yt-dlp could not be run: {exc}") from exc
        except subprocess.SubprocessError as exc:
            raise YtDlpError(f"yt-dlp did not finish: {exc}") from exc

    def describe(self, target: str) -> dict | None:
        """What yt-dlp makes of a link, as its own JSON; None when the link
        is of no site it knows. Raises YtDlpError when it knows the site and
        fails all the same (a removed video, a login it does not have)."""
        result = self._call(
            [*KNOWN_SITES_ONLY, "--dump-single-json", "--no-playlist", "--no-warnings",
             "--", target],
            DESCRIBE_TIMEOUT,
        )
        if result.returncode != 0:
            message = _error_line(result.stderr)
            if message.startswith(("Unsupported URL", "No suitable extractor")):
                return None
            raise YtDlpError(message or f"yt-dlp exited with status {result.returncode}")
        try:
            info = json.loads(result.stdout)
        except ValueError as exc:
            raise YtDlpError(f"yt-dlp did not describe {target}: {exc}") from exc
        if not isinstance(info, dict):
            raise YtDlpError(f"yt-dlp did not describe {target}")
        return info

    def download(self, target: str, directory: Path) -> Path:
        """Download a link's best rendition into `directory`; the file written.

        Without ffmpeg, yt-dlp is asked for the best single file: picture and
        sound that come separately could not be joined.
        """
        quality = (
            ["--ffmpeg-location", str(self._ffmpeg)] if self._ffmpeg is not None
            else ["-f", "b/ba"]
        )
        result = self._call(
            [
                *KNOWN_SITES_ONLY,
                "--no-playlist", "--no-progress", "--no-warnings", "--restrict-filenames",
                "-P", str(directory), "-o", "%(title).120B.%(ext)s",
                "--print", "after_move:filepath", *quality, "--", target,
            ],
            None,
        )
        if result.returncode != 0:
            raise YtDlpError(
                _error_line(result.stderr) or f"yt-dlp exited with status {result.returncode}"
            )
        printed = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        if not printed:
            raise YtDlpError(f"yt-dlp did not say what it wrote for {target}")
        written = Path(printed[-1])
        if not written.is_file():
            raise YtDlpError(f"yt-dlp names {written.name} but did not write it")
        return written
