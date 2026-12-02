"""Looking on the server for records whose fate an upload did not learn.

A gateway error, a lost connection, or an answer that leaves a record out
says nothing about what the server did. The server's own search does.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote

import requests

# Recids asked for in one request, and how long the server is given to answer.
CHUNK = 20
TIMEOUT_SECONDS = 60


class LookupFailed(Exception):
    """The server could not be searched."""


@dataclass(frozen=True)
class ServerRecord:
    """A record as the server's search shows it."""

    record_id: str
    record_url: str
    # When the server last changed it.
    updated: datetime | None
    # Its files, and their size together; None where the server does not say.
    files: int | None
    file_bytes: int | None


def _when(text: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text))
    except ValueError:
        return None


def _record(hit: dict, api_url: str) -> ServerRecord:
    files = hit.get("files") if isinstance(hit.get("files"), dict) else {}
    record_id = str(hit.get("id") or "")
    return ServerRecord(
        record_id=record_id,
        record_url=(hit.get("links") or {}).get("self_html")
        or f"{api_url.rstrip('/')}/records/{record_id}",
        updated=_when(hit.get("updated")),
        files=files.get("count") if isinstance(files.get("count"), int) else None,
        file_bytes=(
            files.get("total_bytes") if isinstance(files.get("total_bytes"), int) else None
        ),
    )


class _Search:
    """The server's search of its records, with the key while it is welcome."""

    def __init__(self, api_url: str, collection_id: str, api_key: str | None,
                 session: requests.Session) -> None:
        # Within the one collection: a record with the same id elsewhere on
        # the server is not the record that was sent.
        self._url = f"{api_url.rstrip('/')}/api/communities/{quote(collection_id, safe='')}/records"
        self._key = api_key
        self._secret = api_key
        self._session = session

    def hits(self, recids: list[str], size: int) -> tuple[list[dict], int]:
        """The hits for records carrying one of these values, and how many there are."""
        quoted = " OR ".join('"' + recid.replace("\\", "").replace('"', "") + '"'
                             for recid in recids)
        params = {"q": f"metadata.identifiers.identifier:({quoted})", "size": str(size)}
        try:
            response = self._get(params)
            if response.status_code in (401, 403) and self._key:
                # A key made for importing may not be let into the search.
                # Without it only public records of the collection show, so
                # fewer may be found, never one that should not be.
                self._key = None
                response = self._get(params)
        except requests.RequestException as exc:
            raise LookupFailed(self._scrub(f"{type(exc).__name__}: {exc}")) from exc
        if response.status_code != 200:
            raise LookupFailed(f"the search answered HTTP {response.status_code}")
        try:
            found = response.json()["hits"]
            return list(found["hits"]), int(found.get("total") or 0)
        except (ValueError, KeyError, TypeError) as exc:
            raise LookupFailed("the search's answer could not be read") from exc

    def _get(self, params: dict) -> requests.Response:
        headers = {"Accept": "application/json"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        return self._session.get(self._url, params=params, headers=headers,
                                 timeout=TIMEOUT_SECONDS)

    def _scrub(self, text: str) -> str:
        return text.replace(self._secret, "[the API key]") if self._secret else text


def find_records(recids: list[str], api_url: str, collection_id: str,
                 api_key: str | None = None,
                 session: requests.Session | None = None) -> dict[str, ServerRecord]:
    """The records of one collection that carry one of these import-recids, by recid.

    A recid with no record in the collection is not in the answer; of several
    records with one recid, the one the server changed last is given. Raises
    LookupFailed when the collection cannot be searched.
    """
    search = _Search(api_url, collection_id, api_key, session or requests.Session())
    wanted = list(dict.fromkeys(recid for recid in recids if recid))
    found: dict[str, ServerRecord] = {}

    def take(hits: list[dict], asked: set[str]) -> None:
        for hit in hits:
            for identifier in (hit.get("metadata") or {}).get("identifiers") or []:
                recid = str(identifier.get("identifier", ""))
                # The search matches the value under any scheme: only an
                # import-recid makes the hit the record that was sent.
                if identifier.get("scheme") != "import-recid" or recid not in asked:
                    continue
                record = _record(hit, api_url)
                earlier = found.get(recid)
                if earlier is None or (record.updated and earlier.updated
                                       and record.updated > earlier.updated):
                    found[recid] = record

    for start in range(0, len(wanted), CHUNK):
        chunk = wanted[start:start + CHUNK]
        hits, total = search.hits(chunk, size=len(chunk) * 5)
        if total > len(hits):
            # More matches than one page holds: ask for each record by itself.
            for recid in chunk:
                take(search.hits([recid], size=25)[0], {recid})
        else:
            take(hits, set(chunk))
    return found
