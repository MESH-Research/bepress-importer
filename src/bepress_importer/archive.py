"""The Bepress Archive layout: what is in the bucket, and what each object is.

The archive keeps one folder per record, at the path of the record's URL
(`fac_journ/1293/`, `chr/vol2/iss1/7/`). Nothing here talks to S3: it works
from a list of the bucket's objects.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ArchiveObject:
    """One object in the bucket: its full key and its size in bytes."""

    key: str
    size: int


@dataclass(frozen=True)
class FolderFiles:
    """A record folder's objects, sorted by what the archive's names say.

    main: files the depositor uploaded as the work itself. stamped: the size
    of stamped.pdf, Bepress's PDF with its cover page, if there is one.
    supplementals: additional files, under their "<n>-<name>" object names.
    """

    main: dict[str, int] = field(default_factory=dict)
    stamped: int | None = None
    supplementals: dict[str, int] = field(default_factory=dict)


_LISTING_LINE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} +(\d+) (.+)")
_SUPPLEMENTAL = re.compile(r"\d+-")
_BRACKETED = re.compile(r"\[([^\]]*)\]")

METADATA = "metadata.xml"
COVER_PAGE_PDF = "stamped.pdf"
RENDITION = "auto_convert.pdf"


def parse_listing(text: str) -> list[ArchiveObject]:
    """The objects in the output of `aws s3 ls --recursive`.

    Each line is a date, a time, a size and a key; the key is everything
    after the single space that follows the size, spaces included.
    """
    objects = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        match = _LISTING_LINE.fullmatch(line.rstrip("\r"))
        if match is None:
            raise ValueError(
                f"line {number} is not a line of `aws s3 ls --recursive` output: {line!r}"
            )
        objects.append(ArchiveObject(match.group(2), int(match.group(1))))
    return objects


class ArchiveIndex:
    """The archive's objects, by record folder."""

    def __init__(self, objects: Iterable[ArchiveObject], prefix: str) -> None:
        prefix = prefix.strip("/")
        prefix = f"{prefix}/" if prefix else ""
        self._folders: dict[str, dict[str, int]] = {}
        for item in objects:
            if not item.key.startswith(prefix):
                continue
            folder, _, name = item.key[len(prefix):].rpartition("/")
            if folder and name:
                self._folders.setdefault(folder, {})[name] = item.size

    def folder(self, path: str) -> dict[str, int] | None:
        """{object name: size} for the objects directly in a record's folder."""
        found = self._folders.get(path.strip("/"))
        return dict(found) if found else None


def sanitise(name: str) -> str:
    """A file name as the archive writes it.

    Every character outside A-Z a-z 0-9 . _ becomes an underscore; a file
    that was given as a link is known by the link's last segment.
    """
    if re.match(r"https?://", name):
        name = name.rstrip("/").rsplit("/", 1)[-1]
    return re.sub(r"[^A-Za-z0-9._]", "_", name)


def classify(objects: dict[str, int]) -> FolderFiles:
    """Sort a folder's objects into main files, cover-page PDF and supplementals.

    metadata.xml (Bepress's record) and auto_convert.pdf (its PDF rendition
    of a non-PDF original) are neither. A main file never starts with
    "<n>-": the archive turns the hyphens of main-file names into underscores.
    """
    files = FolderFiles(stamped=objects.get(COVER_PAGE_PDF))
    for name, size in objects.items():
        if name in (METADATA, COVER_PAGE_PDF, RENDITION):
            continue
        if _SUPPLEMENTAL.match(name):
            files.supplementals[name] = size
        else:
            files.main[name] = size
    return files


def supplemental_standing(object_name: str, column: str) -> str:
    """Whether the inventory shows a supplemental as "hidden" or "public",
    or does not name it at all ("unnamed").

    The inventory's column lists the names with the hidden ones in square
    brackets. Names contain commas, the order is not the archive's, and the
    archive cuts long names short, so each side is compared after sanitising:
    a whole name first, then a name that begins with the object's stem.
    """
    bare = _SUPPLEMENTAL.sub("", object_name, count=1)
    stem, _, extension = bare.rpartition(".")
    hidden = [sanitise(name) for name in _BRACKETED.findall(column)]
    public = sanitise(_BRACKETED.sub("", column))
    if bare in hidden:
        return "hidden"
    if bare and bare in public:
        return "public"
    for name in hidden:
        hidden_stem, _, hidden_extension = name.rpartition(".")
        if hidden_extension.lower() == extension.lower() and hidden_stem.startswith(stem):
            return "hidden"
    return "public" if stem and stem in public else "unnamed"
