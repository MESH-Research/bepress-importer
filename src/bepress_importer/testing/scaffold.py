"""Copying the base testing app into a folder of its own."""

from __future__ import annotations

from pathlib import Path

# The file that marks a folder as one this command made.
MARKER = ".testing-framework"
# Where the data file goes inside the folder.
DATA_FILE = "data/testing.sqlite3"


class ScaffoldError(Exception):
    """The folder cannot be used; the message says why. Nothing was written."""


def template_dir() -> Path:
    """Where the base app lives in this package."""
    raise NotImplementedError


def check_target(directory: str | Path) -> None:
    """Raise ScaffoldError unless `directory` can be written to: it does not
    exist, is an empty directory, or holds a MARKER file."""
    raise NotImplementedError


def write_app(directory: str | Path, *, name: str, details: dict[str, str]) -> Path:
    """Copy the base app into `directory` and return where the data file goes.

    Every file of the template is written (replacing an earlier copy), with
    nothing of the template's caches (`__pycache__`). Files of an earlier
    copy that the template no longer has are removed; anything else in the
    folder (`.git`, `.env`, …) is left as it is. `name` is the manifest's
    name: it replaces the placeholder `__NAME__` wherever the template's
    text files have it. `details` is written, as JSON, to the MARKER file.
    The `data/` directory is made; the data file itself is not written here.
    """
    raise NotImplementedError
