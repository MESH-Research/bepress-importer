"""Every record of a collection, read from the server."""

from __future__ import annotations

from dataclasses import dataclass

import requests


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
    raise NotImplementedError
