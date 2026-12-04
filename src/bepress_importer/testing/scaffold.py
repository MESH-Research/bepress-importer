"""Copying the base testing app into a folder of its own."""

from __future__ import annotations

import json
import shutil
from fnmatch import fnmatch
from pathlib import Path

# The file that marks a folder as one this command made.
MARKER = ".testing-framework"
# Where the data file goes inside the folder.
DATA_FILE = "data/testing.sqlite3"
# What `name` replaces, and the only files it is replaced in.
PLACEHOLDER = "__NAME__"
_NAMED = ("README.md", "docker-compose.yml", ".env.example")
# What a template that has been run where it lies gathers: none of it is the
# app, and some of it is somebody's data or password. The data folder is the
# one at the template's root, where the app looks for its data file.
_SKIPPED_DIRECTORIES = ("__pycache__", ".venv")
_DATA_DIRECTORY = DATA_FILE.split("/")[0]
_SKIPPED_FILES = ("*.pyc", "*.sqlite3", "*.sqlite3-*", ".env", MARKER)


class ScaffoldError(Exception):
    """The folder cannot be used; the message says why. Nothing was written."""


def template_dir() -> Path:
    """Where the base app lives in this package."""
    return Path(__file__).resolve().parent.parent / "testing_template"


def check_target(directory: str | Path) -> None:
    """Raise ScaffoldError unless `directory` can be written to: it does not
    exist, is an empty directory, or holds a MARKER file."""
    directory = Path(directory)
    if not directory.exists():
        return
    if not directory.is_dir():
        raise ScaffoldError(f"{directory} is a file, not a folder")
    _refuse_links(directory, [MARKER])
    if (directory / MARKER).is_file() or not any(directory.iterdir()):
        return
    raise ScaffoldError(
        f"{directory} already holds other things and was not made by this command "
        f"(it has no {MARKER} file): name a new or empty folder"
    )


def _refuse_links(directory: Path, names: list[str]) -> None:
    """Raise ScaffoldError if writing any of `names` (paths from `directory`)
    would go through a symbolic link: the file itself or a folder on the way
    to it. Whatever a link points at is not this command's to write to.
    `directory` itself may be a link to a folder."""
    for name in names:
        path = directory
        for part in Path(name).parts:
            path = path / part
            if path.is_symlink():
                raise ScaffoldError(
                    f"{path} is a symbolic link, and nothing is written through one: "
                    "remove it, or name another folder"
                )


def _template_files(template: Path) -> list[str]:
    """The files of the app, by their path from the template's root."""
    found = []
    for path in sorted(template.rglob("*")):
        relative = path.relative_to(template)
        folders = relative.parts[:-1]
        if not path.is_file() or any(part in _SKIPPED_DIRECTORIES for part in folders):
            continue
        if folders[:1] == (_DATA_DIRECTORY,):
            continue
        if any(fnmatch(path.name, pattern) for pattern in _SKIPPED_FILES):
            continue
        found.append(relative.as_posix())
    return found


def _earlier_files(directory: Path) -> list[str]:
    """The files an earlier copy wrote into `directory`, as its marker lists them."""
    try:
        marker = json.loads((directory / MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    files = marker.get("files") if isinstance(marker, dict) else None
    return [name for name in files or [] if isinstance(name, str)]


def _remove(directory: Path, name: str) -> None:
    """Take one file of an earlier copy away, and the folders that leaves empty."""
    path = directory / name
    # Only what lies inside the folder: the marker is a file anyone can edit.
    if directory.resolve() not in path.resolve().parents or not path.is_file():
        return
    path.unlink()
    for parent in path.parents:
        if parent == directory or any(parent.iterdir()):
            break
        parent.rmdir()


def write_app(directory: str | Path, *, name: str, details: dict[str, str],
              template: Path | None = None) -> Path:
    """Copy the base app into `directory` and return where the data file goes.

    Every file of the template is written (replacing an earlier copy), with
    nothing of the template's caches (`__pycache__`). Files of an earlier
    copy that the template no longer has are removed; anything else in the
    folder (`.git`, `.env`, …) is left as it is. `name` is the manifest's
    name: it replaces the placeholder `__NAME__` in the folder's README.md,
    docker-compose.yml and .env.example. `details` is written, as JSON, to
    the MARKER file. The `data/` directory is made; the data file itself is
    not written here. `template` is the base app to copy (default: the one
    in this package).

    Raises ScaffoldError, with nothing written, if the folder cannot be used
    or anything that would be written is, or lies behind, a symbolic link.
    """
    directory = Path(directory)
    check_target(directory)
    template = template or template_dir()
    files = _template_files(template)
    # Every place that will be written is checked before the first is.
    _refuse_links(directory, [*files, MARKER, _DATA_DIRECTORY])
    for stale in set(_earlier_files(directory)) - set(files):
        _remove(directory, stale)
    for relative in files:
        destination = directory / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        if relative in _NAMED:
            text = (template / relative).read_text(encoding="utf-8")
            destination.write_text(text.replace(PLACEHOLDER, name), encoding="utf-8")
        else:
            shutil.copyfile(template / relative, destination)
        shutil.copymode(template / relative, destination)
    (directory / MARKER).write_text(
        json.dumps({**details, "files": files}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    data_file = directory / DATA_FILE
    data_file.parent.mkdir(parents=True, exist_ok=True)
    return data_file
