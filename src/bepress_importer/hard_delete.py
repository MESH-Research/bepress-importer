"""Permanently remove every record in a KC Works collection (REST hard-delete).

Lists the collection's records through the communities REST API, and its
soft-deleted records (which that listing never shows) through the record
search, then sends them in batches to POST /api/records/hard-delete. The
bearer token is never logged.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import quote, urlsplit

import requests

HARD_DELETE_KEY_ENV = "KCWORKS_HARD_DELETE_API_KEY"
PRODUCTION_HOSTS = frozenset({"works.hcommons.org"})
BATCH_MAX = 100
DEFAULT_BATCH_SIZE = 25
PAGE_SIZE = 100
READ_TIMEOUT_SECONDS = 60
# One request deletes files, DOIs and index entries for a whole batch.
DELETE_TIMEOUT_SECONDS = 600


class HardDeleteError(Exception):
    """The hard delete could not be carried out (or had to stop part-way)."""


@dataclass
class DeleteOutcome:
    """What happened to one record."""

    recid: str
    title: str
    ok: bool
    message: str = ""


@dataclass
class HardDeleteResult:
    slug: str
    cascade: bool
    subcollections: list[str] = field(default_factory=list)
    outcomes: list[DeleteOutcome] = field(default_factory=list)
    # Records left alone because they also belong to a sub-collection.
    skipped: list[str] = field(default_factory=list)
    # A dry run: the records that would have been deleted, and whether the
    # server stopped listing before the end (so there are more than these).
    dry_run: bool = False
    planned: list[str] = field(default_factory=list)
    incomplete: bool = False
    # False when the server would not let this key list soft-deleted records,
    # so any the collection holds were not seen and are still there.
    soft_deleted_seen: bool = True

    @property
    def succeeded(self) -> int:
        return sum(1 for outcome in self.outcomes if outcome.ok)

    @property
    def failed(self) -> int:
        return sum(1 for outcome in self.outcomes if not outcome.ok)

    @property
    def success(self) -> bool:
        return self.failed == 0


def is_production(api_url: str) -> bool:
    """Whether this base URL points at the production KC Works instance."""
    host = urlsplit(_with_scheme(api_url)).hostname or ""
    return host.rstrip(".").lower() in PRODUCTION_HOSTS


def _with_scheme(api_url: str) -> str:
    api_url = api_url.strip()
    return api_url if "://" in api_url else f"https://{api_url}"


def make_session() -> requests.Session:
    """The HTTP session used for every request."""
    return requests.Session()


def hard_delete_collection(
    slug: str,
    api_key: str,
    api_url: str,
    cascade: bool = False,
    note: str | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    session: requests.Session | None = None,
    log: Callable[[str], None] | None = None,
    dry_run: bool = False,
) -> HardDeleteResult:
    """Hard-delete every record in the collection `slug`; returns per-record outcomes.

    Records that also belong to one of the collection's sub-collections are
    left alone unless `cascade` is set, in which case the records of every
    sub-collection (at any depth) go too. Records that were soft-deleted
    earlier (given a tombstone) go with the published ones; when the server
    will not let the key list those, the result's `soft_deleted_seen` is
    False. Every step is narrated through `log`. Raises HardDeleteError when
    the collection cannot be listed or the server refuses the key.

    With `dry_run`, the collection is listed in the same way and every record
    that would go is named in `planned`, but no delete request is sent.
    """
    log = log or (lambda line: None)
    batch_size = max(1, min(batch_size, BATCH_MAX))
    api = _Api(session or make_session(), api_url, api_key, log)
    note = note or f"bepress-importer hard-delete of collection {slug}"
    result = HardDeleteResult(slug=slug, cascade=cascade, dry_run=dry_run)

    log(f"{'DRY RUN of a hard delete' if dry_run else 'Hard delete'} on {api.instance}: "
        f"collection {slug!r}, sub-collections {'included' if cascade else 'not included'}")
    descendants = _descendants(api, slug)
    result.subcollections = [child_slug for _, child_slug in descendants]
    if descendants:
        log(f"Sub-collections of {slug!r}: {', '.join(result.subcollections)} "
            f"({'their records will be deleted too' if cascade else 'left alone'})")
    targets = [(_collection_id(api, slug), slug)] + (descendants if cascade else [])
    if dry_run:
        return _plan(api, targets, descendants, cascade, result, log)

    attempted: set[str] = set()
    skipped: set[str] = set()
    while True:
        listing = _gather(api, targets, descendants, cascade)
        cut_off = listing.cut_off
        for recid, title in listing.in_subcollections.items():
            if recid not in skipped:
                skipped.add(recid)
                result.skipped.append(recid)
                log(f"SKIPPED {recid}  {title}  (also in a sub-collection)")
        fresh = [
            (recid, title) for recid, title in listing.records.items()
            if recid not in attempted
        ]
        if not fresh:
            break
        log(f"Deleting {len(fresh)} record(s) in batches of up to {batch_size}")
        for start in range(0, len(fresh), batch_size):
            batch = fresh[start:start + batch_size]
            attempted.update(recid for recid, _ in batch)
            for outcome in _delete_batch(api, batch, note):
                result.outcomes.append(outcome)
                if outcome.ok:
                    log(f"DELETED {outcome.recid}  {outcome.title}")
                else:
                    log(f"FAILED  {outcome.recid}  {outcome.title}: {outcome.message}")
        if not cut_off:
            break
    if cut_off:
        log("NOTE the server stopped listing before the end of the collection; "
            "records may remain, so run this again to check")
    result.soft_deleted_seen = api.lists_soft_deleted
    log(f"Summary: total={len(result.outcomes)} succeeded={result.succeeded} "
        f"failed={result.failed} skipped={len(result.skipped)}")
    return result


def _plan(api: _Api, targets: list[tuple[str | None, str]],
          descendants: list[tuple[str, str]], cascade: bool,
          result: HardDeleteResult, log: Callable[[str], None]) -> HardDeleteResult:
    """The dry run: name what one listing of the collection would delete."""
    listing = _gather(api, targets, descendants, cascade)
    cut_off = listing.cut_off
    for recid, title in listing.in_subcollections.items():
        result.skipped.append(recid)
        log(f"SKIPPED {recid}  {title}  (also in a sub-collection)")
    for recid, title in listing.records.items():
        result.planned.append(recid)
        log(f"WOULD DELETE {recid}  {title}")
    result.incomplete = cut_off
    result.soft_deleted_seen = api.lists_soft_deleted
    if cut_off:
        log("NOTE the server stopped listing before the end of the collection; "
            "a real run would delete more records than are named here")
    log(f"Dry run summary: would delete={len(result.planned)}"
        f"{' or more' if cut_off else ''} skipped={len(result.skipped)}. "
        "Nothing was deleted.")
    return result


class _Api:
    """The handful of REST calls needed, against one instance with one key."""

    def __init__(self, session: requests.Session, api_url: str, api_key: str,
                 log: Callable[[str], None]) -> None:
        self.session = session
        self.instance = _with_scheme(api_url).rstrip("/")
        self.api_key = api_key
        self.log = log
        self.anonymous_reads = False
        # Cleared once the server has shown it will not list soft-deleted
        # records for this key.
        self.lists_soft_deleted = True

    def get(self, path: str, params: dict) -> requests.Response:
        """A listing request, as the key's owner so restricted records are seen.

        The key may be scoped so narrowly that the server will not take it
        for reads; public listings are then read without it.
        """
        if not self.anonymous_reads:
            response = self.read(path, params, with_key=True)
            if response.status_code not in (401, 403):
                return response
            self.anonymous_reads = True
            self.log(f"NOTE the server would not accept the key for listing "
                     f"(HTTP {response.status_code}); listing without it, so "
                     "restricted records will not be seen")
        return self.read(path, params, with_key=False)

    def read(self, path: str, params: dict, with_key: bool) -> requests.Response:
        """One GET, with the key or without; a refusal is the caller's to handle."""
        headers = {"Accept": "application/json"}
        if with_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return self._send("GET", path, headers, READ_TIMEOUT_SECONDS, params=params)

    def cannot_list_soft_deleted(self, why: str) -> None:
        """Note, once, that this run will not see soft-deleted records."""
        if self.lists_soft_deleted:
            self.lists_soft_deleted = False
            self.log(f"NOTE soft-deleted records could not be listed ({why}); any in "
                     "the collection are still there. Listing them takes a key that "
                     "also has the records:read scope, on an administrator's account")

    def post(self, path: str, body: dict) -> requests.Response:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }
        return self._send("POST", path, headers, DELETE_TIMEOUT_SECONDS, json=body)

    def _send(self, method: str, path: str, headers: dict, timeout: int,
              **kwargs) -> requests.Response:
        try:
            return self.session.request(
                method, f"{self.instance}/api{path}", headers=headers, timeout=timeout,
                **kwargs,
            )
        except requests.RequestException as exc:
            raise HardDeleteError(f"Could not reach {self.instance}: {exc}") from exc


def _payload(response: requests.Response) -> dict:
    try:
        payload = response.json()
    except ValueError:
        return {"message": response.text[:500]}
    return payload if isinstance(payload, dict) else {}


class _KeyRefused(Exception):
    """The server would not take the key for a listing (HTTP 401 or 403)."""


def _list_all(api: _Api, slug: str, kind: str, params: dict) -> tuple[list[dict], bool]:
    """Every hit of one collection listing, and whether the server cut it short."""
    return _every_page(
        lambda paging: api.get(
            f"/communities/{quote(slug, safe='')}/{kind}", {**params, **paging}
        ),
        what=f"the {kind} of collection {slug!r}",
        missing=f"No collection {slug!r} was found on {api.instance}",
    )


def _list_soft_deleted(api: _Api, collection_id: str | None,
                       slug: str) -> tuple[list[dict], bool]:
    """Every soft-deleted record of a collection, and whether cut short.

    A collection's own listing leaves these out, whoever asks. The record
    search shows them, but only to an administrator's key that may read
    records; with any other key nothing is listed and the run is marked as
    not having seen them.
    """
    if not api.lists_soft_deleted:
        return [], False
    if api.anonymous_reads:
        api.cannot_list_soft_deleted("the server does not accept the key for listing")
        return [], False
    if collection_id is None:
        api.cannot_list_soft_deleted(f"collection {slug!r} could not be looked up")
        return [], False

    def fetch(paging: dict) -> requests.Response:
        response = api.read(
            "/records",
            {
                "q": f'parent.communities.ids:"{collection_id}" AND NOT deletion_status:P',
                "include_deleted": "true",
                "allversions": "true",
                "sort": "oldest",
                **paging,
            },
            with_key=True,
        )
        if response.status_code in (401, 403):
            raise _KeyRefused(f"HTTP {response.status_code}")
        return response

    try:
        return _every_page(fetch, what=f"the soft-deleted records of collection {slug!r}")
    except _KeyRefused as refusal:
        api.cannot_list_soft_deleted(f"{refusal} for the key")
        return [], False


def _every_page(fetch: Callable[[dict], requests.Response], what: str,
                missing: str | None = None) -> tuple[list[dict], bool]:
    """Every hit of a paged listing, and whether the server cut it short.

    Search will not page past a fixed window (10,000 results), answering
    HTTP 400 beyond it; that is reported rather than treated as an error.
    """
    hits: list[dict] = []
    page = 1
    while True:
        response = fetch({"size": PAGE_SIZE, "page": page})
        if response.status_code == 400 and page > 1:
            return hits, True
        payload = _payload(response)
        if response.status_code == 404 and missing:
            raise HardDeleteError(missing)
        if response.status_code != 200:
            raise HardDeleteError(
                f"Could not list {what} "
                f"(HTTP {response.status_code}): {payload.get('message', '')}"
            )
        found = payload.get("hits", {})
        batch = found.get("hits", [])
        hits.extend(batch)
        total = found.get("total")
        if not batch or (total is not None and len(hits) >= total):
            return hits, False
        page += 1


def _collection_id(api: _Api, slug: str) -> str | None:
    """The id of the collection `slug`, or None when it cannot be read.

    Asked with the key and, if the key is not taken for this, without it:
    a refusal here says nothing about the listings, which need no scope.
    """
    path = f"/communities/{quote(slug, safe='')}"
    response = api.read(path, {}, with_key=not api.anonymous_reads)
    if response.status_code in (401, 403):
        response = api.read(path, {}, with_key=False)
    if response.status_code != 200:
        return None
    return _payload(response).get("id") or None


def _descendants(api: _Api, slug: str) -> list[tuple[str, str]]:
    """(id, slug) of every sub-collection below `slug`, at any depth."""
    found: dict[str, str] = {}
    queue = [slug]
    while queue:
        children, _ = _list_all(api, queue.pop(0), "subcommunities", {})
        for child in children:
            if child["id"] not in found and child["slug"] != slug:
                found[child["id"]] = child["slug"]
                queue.append(child["slug"])
    return list(found.items())


@dataclass
class _Listing:
    """One pass over the target collections."""

    # {recid: title} to delete, and to leave alone.
    records: dict[str, str] = field(default_factory=dict)
    in_subcollections: dict[str, str] = field(default_factory=dict)
    # Whether the server stopped a listing before its end.
    cut_off: bool = False


def _gather(api: _Api, targets: list[tuple[str | None, str]],
            descendants: list[tuple[str, str]], cascade: bool) -> _Listing:
    """The published and soft-deleted records of each (id, slug) in `targets`."""
    descendant_ids = {collection_id for collection_id, _ in descendants}
    listing = _Listing()
    for collection_id, target in targets:
        # allversions: superseded versions are records in their own right.
        published, published_cut_off = _list_all(
            api, target, "records", {"sort": "oldest", "allversions": "true"}
        )
        soft_deleted, soft_deleted_cut_off = _list_soft_deleted(api, collection_id, target)
        listing.cut_off = listing.cut_off or published_cut_off or soft_deleted_cut_off
        for hit in published + soft_deleted:
            title = hit.get("metadata", {}).get("title", "")
            member_of = set(hit.get("parent", {}).get("communities", {}).get("ids", []))
            if not cascade and member_of & descendant_ids:
                listing.in_subcollections[hit["id"]] = title
            else:
                listing.records[hit["id"]] = title
    return listing


def _delete_batch(api: _Api, batch: list[tuple[str, str]], note: str) -> list[DeleteOutcome]:
    """One bulk hard-delete request; an outcome for every record sent."""
    response = api.post(
        "/records/hard-delete",
        {"ids": [recid for recid, _ in batch], "id_type": "recid", "note": note},
    )
    payload = _payload(response)
    status = response.status_code
    if status in (401, 403):
        raise HardDeleteError(
            f"The server refused the hard-delete key (HTTP {status}: "
            f"{payload.get('message', '')}). The key needs the records:delete scope "
            "and must belong to an account with the administration role."
        )
    if status not in (200, 207):
        message = f"HTTP {status}: {payload.get('message', '')}"
        return [DeleteOutcome(recid, title, ok=False, message=message) for recid, title in batch]
    results: dict[str, dict] = {}
    for item in payload.get("results", []):
        for key in (item.get("recid"), item.get("id")):
            if key:
                results[key] = item
    outcomes = []
    for recid, title in batch:
        item = results.get(recid)
        if item is None:
            outcomes.append(DeleteOutcome(recid, title, ok=False,
                                          message="the server reported no result for it"))
        elif item.get("ok"):
            outcomes.append(DeleteOutcome(recid, title, ok=True))
        else:
            message = item.get("message") or item.get("error") or "the server gave no reason"
            outcomes.append(DeleteOutcome(recid, title, ok=False, message=message))
    return outcomes
