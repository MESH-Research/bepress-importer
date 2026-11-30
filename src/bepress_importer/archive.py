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


#: The archive cuts long supplemental names short (seen from 39 characters
#: up); a shorter name is only ever a whole name.
_CUT_FROM = 30


def _public_names(column: str) -> set[str]:
    """Every name the unbracketed part of the column could be listing.

    Names are separated by commas and may contain commas, so each run of
    consecutive comma-separated pieces is a candidate.
    """
    pieces = _BRACKETED.sub("", column).split(",")
    names = set()
    for start in range(len(pieces)):
        for end in range(start + 1, len(pieces) + 1):
            name = ",".join(pieces[start:end]).strip()
            if name:
                names.add(sanitise(name))
    return names


def _begins(names, stem: str, extension: str) -> bool:
    """Whether one of the names starts with the stem and has the extension."""
    for name in names:
        name_stem, _, name_extension = name.rpartition(".")
        if name_extension.lower() == extension.lower() and name_stem.startswith(stem):
            return True
    return False


def supplemental_standing(object_name: str, column: str) -> str:
    """How the inventory shows a supplemental: "hidden", "public", "ambiguous"
    when it fits a hidden and a public name alike, or "unnamed" when the
    inventory does not list it. Only "public" files are safe to publish.

    The inventory's column lists the names with the hidden ones in square
    brackets. Its order is not the archive's, and the archive cuts long
    names short, so each side is compared after sanitising: whole names
    first, and for a name long enough to have been cut, names beginning
    with it. Part of a name is never a match.
    """
    bare = _SUPPLEMENTAL.sub("", object_name, count=1)
    stem, _, extension = bare.rpartition(".")
    hidden_names = {sanitise(name) for name in _BRACKETED.findall(column)}
    public_names = _public_names(column)
    hidden, public = bare in hidden_names, bare in public_names
    if len(stem) >= _CUT_FROM:
        # a long name may be a cut one even when it is also a whole name
        hidden = hidden or _begins(hidden_names, stem, extension)
        public = public or _begins(public_names, stem, extension)
    if hidden and public:
        return "ambiguous"
    if hidden:
        return "hidden"
    return "public" if public else "unnamed"
