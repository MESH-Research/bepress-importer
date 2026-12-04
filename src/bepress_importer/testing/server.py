"""Every record of a collection, read from the server."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

import requests

# Records asked for in one request, and how long the server is given to answer.
PAGE_SIZE = 100
TIMEOUT_SECONDS = 60
# How far into a collection the server lets a listing page: asked for
# anything past this many records, it answers HTTP 400.
LISTING_WINDOW = 10_000


class ServerReadFailed(Exception):
    """The collection's records could not be read; the message says why.
    The API key is never in the message."""


class ReadRefused(ServerReadFailed):
    """The server will not list the collection for this reader (HTTP 401 or
    403): it is not one the public may see, and no key that may was given."""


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
    GET <api_url>/api/communities/<slug>/records, page by page, oldest first.

    Only GET requests are sent. Raises ServerReadFailed when the server
    cannot be reached, answers anything but 200, holds more records than a
    listing reaches, or the pages do not add up to the total it reports;
    ReadRefused when it will not list the collection for this reader.
    """
    session = session or requests.Session()
    url = f"{api_url.rstrip('/')}/api/communities/{quote(slug, safe='')}/records"
    where = f"collection {slug!r} on {api_url}"
    key_refused = None
    try:
        if api_key:
            try:
                return CollectionRecords(_every_record(session, url, api_key, where), True)
            except _Refused as refusal:
                # A key made for importing may not be let into the listing.
                # Without it only what the public can see is listed.
                key_refused = refusal.status
        try:
            return CollectionRecords(_every_record(session, url, None, where), False)
        except _Refused as refusal:
            refused, unreachable = refusal.status, None
    except requests.RequestException as exc:
        refused, unreachable = None, _scrubbed(exc, api_key)
    # Raised out here, not in a handler: the original exception holds the
    # request, and with it the key, and must not ride along as the context.
    if unreachable is not None:
        raise ServerReadFailed(f"{where} could not be read ({unreachable})")
    message = (f"{where} cannot be read without a key that may see it: the server "
               f"answered HTTP {refused}")
    if key_refused:
        message += f", and it refused the API key for reading (HTTP {key_refused})"
    raise ReadRefused(message)


class _Refused(Exception):
    """The server would not list the collection for this reader (HTTP 401 or 403)."""

    def __init__(self, status: int) -> None:
        super().__init__(f"HTTP {status}")
        self.status = status


def _every_record(session: requests.Session, url: str, api_key: str | None,
                  where: str) -> tuple[dict, ...]:
    """Every record the listing at `url` shows this reader, each once."""
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    # By id: a record the server changes while it is being read can turn up
    # on two pages.
    records: dict[str, dict] = {}
    total = 0
    page = 1
    while page * PAGE_SIZE <= LISTING_WINDOW:
        # Oldest first: a record added while the pages are read goes on the
        # end, and moves no other record from one page to the next.
        response = session.get(
            url, params={"size": str(PAGE_SIZE), "page": str(page), "sort": "oldest"},
            headers=headers, timeout=TIMEOUT_SECONDS,
        )
        if response.status_code in (401, 403):
            raise _Refused(response.status_code)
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
        except (ValueError, KeyError, TypeError):
            hits = None
        if hits is None:
            raise ServerReadFailed(
                f"{where} could not be read: the server's answer was not a list of records"
            )
        if total > LISTING_WINDOW:
            raise ServerReadFailed(
                f"{where} cannot be read in full: the server says it holds {total:,} "
                f"records, and that is larger than the server lets a listing reach "
                f"(its first {LISTING_WINDOW:,})"
            )
        if not hits or len(records) >= total:
            break
        page += 1
    if len(records) < total:
        raise ServerReadFailed(
            f"{where} could not be read in full: the server says it holds {total:,} "
            f"records but listed {len(records):,}"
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
