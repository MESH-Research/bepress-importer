"""Every record of a collection, read from the server."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

import requests

# Records asked for in one request, and how long the server is given to answer.
PAGE_SIZE = 100
TIMEOUT_SECONDS = 60


class ServerReadFailed(Exception):
    """The collection's records could not be read; the message says why.
    The API key is never in the message."""


@dataclass(frozen=True)
class CollectionRecords:
    """What the server lists for one collection."""

    # The records as the API gives them, each once.
    records: tuple[dict, ...]
    # Whether they were read with the key. False when there was none or the
    # server refused it for reading (401/403) and the read was made again
    # without: then only what the public can see is here.
    with_key: bool


def collection_records(api_url: str, slug: str, api_key: str | None = None,
                       session: requests.Session | None = None) -> CollectionRecords:
    """Every record of the collection `slug`, from
    GET <api_url>/api/communities/<slug>/records, page by page.

    Only GET requests are sent. Raises ServerReadFailed when the server
    cannot be reached, answers anything but 200, or the pages do not add up
    to the total it reports.
    """
    session = session or requests.Session()
    url = f"{api_url.rstrip('/')}/api/communities/{quote(slug, safe='')}/records"
    where = f"collection {slug!r} on {api_url}"
    try:
        if api_key:
            try:
                return CollectionRecords(_every_record(session, url, api_key, where), True)
            except _KeyRefused:
                # A key made for importing may not be let into the listing.
                # Without it only what the public can see is listed.
                pass
        return CollectionRecords(_every_record(session, url, None, where), False)
    except requests.RequestException as exc:
        reason = f"{type(exc).__name__}: {exc}"
        if api_key:
            reason = reason.replace(api_key, "[the API key]")
        raise ServerReadFailed(f"{where} could not be read ({reason})") from exc


class _KeyRefused(Exception):
    """The server would not take the key for the listing (HTTP 401 or 403)."""


def _every_record(session: requests.Session, url: str, api_key: str | None,
                  where: str) -> tuple[dict, ...]:
    """Every record the listing at `url` shows this reader, each once."""
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    # By id: a record the server changes while it is being read can turn up
    # on two pages.
    records: dict[str, dict] = {}
    page = 1
    while True:
        response = session.get(url, params={"size": str(PAGE_SIZE), "page": str(page)},
                               headers=headers, timeout=TIMEOUT_SECONDS)
        if response.status_code in (401, 403) and api_key:
            raise _KeyRefused
        if response.status_code == 404:
            raise ServerReadFailed(f"{where} was not found (HTTP 404)")
        if response.status_code != 200:
            raise ServerReadFailed(
                f"{where} could not be read: the server answered "
                f"HTTP {response.status_code}"
            )
        try:
            found = response.json()["hits"]
            hits = list(found["hits"])
            total = int(found["total"])
            for hit in hits:
                records.setdefault(str(hit["id"]), hit)
        except (ValueError, KeyError, TypeError) as exc:
            raise ServerReadFailed(
                f"{where} could not be read: the server's answer was not a list of records"
            ) from exc
        if not hits or len(records) >= total:
            break
        page += 1
    if len(records) < total:
        raise ServerReadFailed(
            f"{where} could not be read in full: the server says it holds {total} "
            f"records but listed {len(records)}"
        )
    return tuple(records.values())


def record(api_url: str, record_id: str, api_key: str | None = None,
           session: requests.Session | None = None) -> dict | None:
    """One record by itself, from GET <api_url>/api/records/<record_id>, or
    None if the server does not give it (anything but HTTP 200 with a record).

    Read with the key, a record whose files are restricted comes with its
    file list, which the listing of a collection leaves out. Only a GET
    request is sent. Raises ServerReadFailed when the server cannot be
    reached.
    """
    session = session or requests.Session()
    url = f"{api_url.rstrip('/')}/api/records/{quote(record_id, safe='')}"
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    unreachable = None
    try:
        response = session.get(url, headers=headers, timeout=TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        unreachable = _scrubbed(exc, api_key)
    # Raised out here, not in the handler: the original exception holds the
    # request, and with it the key, and must not ride along as the context.
    if unreachable is not None:
        raise ServerReadFailed(
            f"record {record_id!r} on {api_url} could not be read ({unreachable})"
        )
    if response.status_code != 200:
        return None
    try:
        found = response.json()
    except ValueError:
        return None
    return found if isinstance(found, dict) else None


def _scrubbed(exc: Exception, api_key: str | None) -> str:
    """What went wrong, with the key taken out of it."""
    reason = f"{type(exc).__name__}: {exc}"
    return reason.replace(api_key, "[the API key]") if api_key else reason
