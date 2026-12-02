"""The media a record links to: what each link turned out to be, and a
cache that remembers it and holds the files downloaded.

See docs/superpowers/specs/2026-12-02-multimedia-links-design.md.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

# What a link can turn out to be.
FILE = "file"            # downloaded: a file to attach
PAGE = "page"            # a web page: kept as a link
UNFETCHED = "unfetched"  # could not be reached or downloaded: kept as a link
GONE = "gone"            # the address answers 404: left out
INVALID = "invalid"      # not a link at all: left out


@dataclass(frozen=True)
class MediaOutcome:
    """What a media link turned out to be."""

    kind: str
    name: str = ""    # FILE: the file's name
    size: int = 0     # FILE: its size in bytes
    via: str = ""     # FILE: how it was fetched
    detail: str = ""  # why it is a link, or gone


# fetch(link, directory): find out what a link is, downloading a file into
# `directory` when it is one.
Fetcher = Callable[[str, Path], MediaOutcome]


def is_link(text: str) -> bool:
    """Whether a cell holds one web address and nothing else."""
    return re.fullmatch(r"https?://[^\s/?#]+\S*", text.strip(), flags=re.IGNORECASE) is not None


class MediaCache:
    """What every link turned out to be, and the files downloaded, on disk.

    <root>/index.json has an entry per link; a link's file is at
    <root>/<digest of the link>/<name>. The index is written whenever an
    answer is added, so a run that is interrupted keeps what it has.
    """

    def __init__(self, root: Path) -> None:
        self._root = Path(root)
        self._links: dict[str, dict] | None = None

    def _index(self) -> dict[str, dict]:
        if self._links is None:
            self._links = {}
            try:
                data = json.loads((self._root / "index.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = None
            links = data.get("links") if isinstance(data, dict) else None
            if isinstance(links, dict):
                self._links = {
                    link: entry for link, entry in links.items() if isinstance(entry, dict)
                }
        return self._links

    def directory(self, link: str) -> Path:
        """Where a link's file is kept."""
        return self._root / hashlib.sha256(link.encode("utf-8")).hexdigest()[:16]

    def _outcome(self, link: str) -> MediaOutcome | None:
        entry = self._index().get(link)
        if entry is None:
            return None
        try:
            return MediaOutcome(
                kind=str(entry["kind"]), name=str(entry.get("name", "")),
                size=int(entry.get("size", 0)), via=str(entry.get("via", "")),
                detail=str(entry.get("detail", "")),
            )
        except (KeyError, TypeError, ValueError):
            return None

    def file_of(self, link: str) -> Path | None:
        """The file downloaded for a link, if there is one and it is whole."""
        outcome = self._outcome(link)
        if outcome is None or outcome.kind != FILE:
            return None
        directory = self.directory(link)
        path = directory / outcome.name
        if path.parent != directory or not path.is_file():
            return None  # a name that is not a plain file name is not ours
        return path if path.stat().st_size == outcome.size else None

    def get(self, link: str) -> MediaOutcome | None:
        """What a link turned out to be, if it has been asked about. A file
        answer counts only while the file is there, at its recorded size."""
        outcome = self._outcome(link)
        if outcome is not None and outcome.kind == FILE and self.file_of(link) is None:
            return None
        return outcome

    def put(self, link: str, outcome: MediaOutcome, checked: str = "") -> None:
        """Remember what a link turned out to be (and when it was asked)."""
        entry = {name: value for name, value in vars(outcome).items() if value or name == "kind"}
        if checked:
            entry["checked"] = checked
        self._index()[link] = entry
        self._root.mkdir(parents=True, exist_ok=True)
        path = self._root / "index.json"
        part = path.with_name(path.name + ".part")
        part.write_text(
            json.dumps({"links": self._index()}, indent=2, sort_keys=True, ensure_ascii=False)
            + "\n",
            encoding="utf-8",
        )
        part.replace(path)


class MediaResolver:
    """Says what each media link is: from the cache, or by fetching.

    Without `fetch` nothing is contacted. With `recheck`, links that did not
    end in a file are asked about again.
    """

    def __init__(self, cache: MediaCache, fetch: Fetcher | None = None,
                 recheck: bool = False, today: str = "") -> None:
        self._cache = cache
        self._fetch = fetch
        self._recheck = recheck
        self._today = today
        self._asked: dict[str, MediaOutcome] = {}  # this run's answers

    def resolve(self, text: str) -> MediaOutcome:
        """What the link in a cell is. Never raises: a link that cannot be
        sorted out is UNFETCHED, with the reason."""
        link = text.strip()
        if not is_link(link):
            return MediaOutcome(INVALID, detail="not a link")
        if link in self._asked:
            return self._asked[link]
        known = self._cache.get(link)
        again = self._recheck and self._fetch is not None and (
            known is None or known.kind != FILE
        )
        if known is not None and not again:
            return known
        if self._fetch is None:
            return MediaOutcome(UNFETCHED, detail="not checked yet: media fetching is off")
        try:
            outcome = self._fetch(link, self._cache.directory(link))
            self._cache.put(link, outcome, checked=self._today)
        except Exception as exc:  # noqa: BLE001 - one link must not stop a conversion
            outcome = MediaOutcome(UNFETCHED, detail=f"{type(exc).__name__}: {exc}")
        self._asked[link] = outcome
        return outcome
