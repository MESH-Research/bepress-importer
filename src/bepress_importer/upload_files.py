"""Getting a batch's files ready to send: the cache, the held-back store,
and the records as KC Works should receive them.

Import files name each record's files with their S3 `source`. Nothing here
talks to S3 itself: a downloader is passed in (bepress_importer.s3.download
in the real run).
"""

from __future__ import annotations

import copy
import csv
import re
import shutil
from collections.abc import Callable
from pathlib import Path

from bepress_importer.media import MediaCache, is_link

# downloader(source, destination): fetch one s3:// object to a local path
Downloader = Callable[[str, Path], None]

INDEX_COLUMNS = (
    "collection", "import_recid", "title", "key", "size", "source",
    "kcworks_record_id", "kcworks_record_url",
)


_KCWORKS_COLUMNS = ("kcworks_record_id", "kcworks_record_url")


class FileFetchError(Exception):
    """A file could not be made ready: the wrong size arrived, or its
    address or name would put it outside the directory it belongs in."""


def _inside(root: Path, *parts: str) -> Path:
    """root/parts..., refused if that would be outside root."""
    path = root.joinpath(*parts).resolve()
    if root.resolve() not in path.parents:
        raise FileFetchError(f"{'/'.join(parts)!r} is not a place inside {root}")
    return path


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def csv_cell(value: str) -> str:
    """A value for a CSV file people open in a spreadsheet: one it would run
    as a formula is written with an apostrophe in front, which spreadsheets
    show as text."""
    return f"'{value}" if value.startswith(_FORMULA_START) else value


def _from_cell(value: str) -> str:
    return value[1:] if value.startswith("'") and value[1:].startswith(_FORMULA_START) else value


def _name(text: str) -> str:
    """Text as one safe directory or file name."""
    name = re.sub(r"[\\/]+", "_", text).strip()
    return name if name.strip(".") else "_"


class FileCache:
    """Files fetched from the archive, kept on disk so each is fetched once.

    A file sits at <root>/<bucket>/<key>, so the cache is laid out like the
    archive and two records' files of one name never meet.

    A file whose source is a link is media that conversion downloaded: it is
    read from the media cache (`media`), never fetched here.
    """

    def __init__(self, root: Path, download: Downloader,
                 media: MediaCache | None = None) -> None:
        self._root = Path(root)
        self._download = download
        self._media = media

    def _media_file(self, link: str, size: int) -> Path:
        found = self._media.file_of(link) if self._media is not None else None
        if found is None:
            raise FileFetchError(
                f"the media downloaded from {link} is not in the media cache"
                + ("" if self._media is not None else " (no media cache was given)")
                + ": run convert again with the same --media-cache, then upload its output"
            )
        if found.stat().st_size != size:
            raise FileFetchError(
                f"the media downloaded from {link} should be {size} bytes but the media "
                f"cache has {found.stat().st_size}: run convert again and upload its output"
            )
        return found

    def fetch(self, source: str, size: int) -> Path:
        """The local copy of a file of the given size: an s3:// object, or
        the media downloaded from a link.

        A cached copy is used only when its size is the listed one, so a
        download cut short is fetched again rather than sent.
        """
        if is_link(source):
            return self._media_file(source, size)
        match = re.fullmatch(r"s3://([^/]+)/(.+)", source)
        if match is None:
            raise FileFetchError(f"{source!r} is not an s3://bucket/key address")
        path = _inside(self._root, match.group(1), *match.group(2).split("/"))
        if path.is_file() and path.stat().st_size == size:
            return path
        self._download(source, path)
        found = path.stat().st_size if path.is_file() else None
        if found != size:
            raise FileFetchError(
                f"{source} should be {size} bytes but {found} arrived"
                if found is not None
                else f"{source} did not arrive"
            )
        return path


def _entries(record: dict) -> dict[str, dict]:
    files = record.get("files") or {}
    return (files.get("entries") or {}) if files.get("enabled") else {}


def _recid(record: dict) -> str:
    for identifier in record.get("metadata", {}).get("identifiers", []):
        if identifier.get("scheme") == "import-recid":
            return str(identifier.get("identifier", ""))
    return ""


def _title(record: dict) -> str:
    return str(record.get("metadata", {}).get("title", ""))


def for_sending(records: list[dict]) -> list[dict]:
    """The records as KC Works should receive them: without our own fields
    (each entry's `source`, and the `held_back` and `skipped` lists)."""
    prepared = copy.deepcopy(records)
    for record in prepared:
        files = record.get("files")
        if not isinstance(files, dict):
            continue
        files.pop("held_back", None)
        files.pop("skipped", None)
        entries = files.get("entries") or {}
        for entry in entries.values():
            entry.pop("source", None)
        if not entries:
            files.pop("entries", None)
            files["enabled"] = False
    return prepared


def batch_files(records: list[dict], cache: FileCache) -> list[tuple[str, Path]]:
    """(key, local path) for every file the records send, in record order."""
    return [
        (key, cache.fetch(entry["source"], entry["size"]))
        for record in records
        for key, entry in _entries(record).items()
    ]


def record_bytes(record: dict) -> int:
    """The size of the files a record sends."""
    return sum(int(entry.get("size", 0)) for entry in _entries(record).values())


def skipped_files(records: list[dict]) -> list[dict]:
    """Every file left out at conversion for its size, largest first."""
    found = [
        {"import_recid": _recid(record), "title": _title(record), **item}
        for record in records
        for item in (record.get("files") or {}).get("skipped", [])
    ]
    return sorted(found, key=lambda item: -int(item.get("size", 0)))


class HeldBackStore:
    """Hidden files, kept on disk beside an index that matches them to records.

    Files are at <root>/<collection>/<import-recid>/<key>; <root>/index.csv
    has a row per file with its record, its S3 source and, once the record
    has been imported, the id and URL KC Works gave it.
    """

    def __init__(self, root: Path) -> None:
        self._root = Path(root)
        self._rows: dict[tuple[str, str, str], dict[str, str]] = {}

    def keep(self, collection: str, record: dict, cache: FileCache) -> None:
        """Save a record's held-back files under <root>/<collection>/<record id>/."""
        recid = _recid(record)
        for item in (record.get("files") or {}).get("held_back", []):
            cached = cache.fetch(item["source"], item["size"])
            key = _name(Path(str(item["key"]).replace("\\", "/")).name)
            target = _inside(self._root, _name(collection), _name(recid), key)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(cached, target)
            self._rows[collection, recid, key] = {
                "collection": collection, "import_recid": recid, "title": _title(record),
                "key": key, "size": str(item["size"]), "source": item["source"],
                "kcworks_record_id": "", "kcworks_record_url": "",
            }

    def note_receipts(self, receipts: dict[str, dict]) -> None:
        """Record the KC Works id and URL each record was given."""
        for row in self._rows.values():
            receipt = receipts.get(row["import_recid"])
            if receipt:
                row["kcworks_record_id"] = receipt.get("record_id") or ""
                row["kcworks_record_url"] = receipt.get("record_url") or ""

    def write_index(self) -> Path:
        """Write <root>/index.csv, keeping the rows of earlier runs."""
        path = self._root / "index.csv"
        rows: dict[tuple[str, str, str], dict[str, str]] = {}
        if path.is_file():
            with open(path, newline="", encoding="utf-8") as handle:
                for line in csv.DictReader(handle):
                    row = {column: _from_cell(line.get(column) or "") for column in INDEX_COLUMNS}
                    rows[row["collection"], row["import_recid"], row["key"]] = row
        for key, row in self._rows.items():
            earlier = rows.get(key)
            if earlier and not row["kcworks_record_id"]:
                # A run that did not import the record says nothing about
                # the record an earlier run created.
                row = {**row, **{name: earlier[name] for name in _KCWORKS_COLUMNS}}
            rows[key] = row
        self._root.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=INDEX_COLUMNS)
            writer.writeheader()
            writer.writerows(
                {column: csv_cell(value) for column, value in rows[key].items()}
                for key in sorted(rows)
            )
        return path
