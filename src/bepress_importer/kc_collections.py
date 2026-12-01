"""Collections on a KC Works instance: finding them, creating the ones that
are missing, and linking sub-collections under their parents.

Uses the communities REST API, as MESH's own client library does. A
collection that exists is never changed. The bearer token is never logged.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from urllib.parse import quote

import requests

from bepress_importer.manifest import CollectionSpec

TIMEOUT_SECONDS = 60

# CollectionOutcome.state
EXISTING, CREATED, WOULD_CREATE, FAILED = "existing", "created", "would-create", "failed"
# CollectionOutcome.link ("" for a top-level collection)
ALREADY_LINKED, LINKED, REQUESTED, WOULD_LINK = (
    "already-linked", "linked", "requested", "would-link",
)


@dataclass
class CollectionOutcome:
    """What was found or done for one collection of the manifest."""

    slug: str
    name: str
    state: str
    id: str | None = None
    link: str = ""
    # Why it failed.
    message: str = ""
    # Things the operator should know that are not failures.
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """Whether records can be imported into it."""
        return FAILED not in (self.state, self.link)


def make_session() -> requests.Session:
    """The HTTP session used for every request."""
    return requests.Session()


class CollectionError(Exception):
    """One step could not be carried out; the message says which and why."""


class _Api:
    """The communities REST calls, against one instance with one key (or none)."""

    def __init__(self, session: requests.Session, api_url: str, api_key: str | None) -> None:
        self.session = session
        self.instance = api_url.strip().rstrip("/")
        self.base = f"{self.instance}/api/communities"
        self.api_key = api_key

    def _send(self, method: str, path: str, what: str, body: dict | None = None,
              headers: dict | None = None) -> requests.Response:
        sent = {"Accept": "application/json", **(headers or {})}
        if self.api_key:
            sent["Authorization"] = f"Bearer {self.api_key}"
        if body is not None:
            sent["Content-Type"] = "application/json"
        try:
            return self.session.request(
                method, f"{self.base}{path}", headers=sent, json=body,
                timeout=TIMEOUT_SECONDS,
            )
        except requests.RequestException as exc:
            raise CollectionError(
                f"could not {what}: {self.instance} could not be reached ({exc})"
            ) from exc

    def _refused(self, response: requests.Response, what: str) -> CollectionError:
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        message = payload.get("message") if isinstance(payload, dict) else None
        text = f"could not {what} (HTTP {response.status_code}: {message or response.text[:300]})"
        if response.status_code in (401, 403):
            text += (
                ". The key needs the communities:read and communities:write scopes, "
                "and its user must be allowed to see and manage the collection"
            )
        return CollectionError(text)

    def get(self, slug_or_id: str) -> dict | None:
        """The collection, or None when the server has none of that slug."""
        what = f"look up collection {slug_or_id!r}"
        response = self._send("GET", f"/{quote(slug_or_id, safe='')}", what)
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise self._refused(response, what)
        return response.json()

    def create(self, spec: CollectionSpec) -> dict:
        what = f"create collection {spec.slug!r}"
        response = self._send("POST", "", what, body={
            "slug": spec.slug,
            "metadata": {"title": spec.name},
            "access": spec.access.for_server(),
        })
        if response.status_code not in (200, 201):
            raise self._refused(response, what)
        return response.json()

    def allow_children(self, collection: dict) -> dict:
        """Switch on `children.allow`, leaving everything else as the server has it."""
        slug = collection.get("slug") or collection["id"]
        what = f"let collection {slug!r} have sub-collections"
        fresh = self.get(collection["id"])
        if fresh is None:
            raise CollectionError(f"could not {what}: it is no longer on the server")
        body = {
            "slug": fresh["slug"],
            "metadata": fresh["metadata"],
            "access": fresh["access"],
            "children": {"allow": True},
        }
        if "custom_fields" in fresh:
            body["custom_fields"] = fresh["custom_fields"]
        headers = {}
        if fresh.get("revision_id") is not None:
            headers["If-Match"] = str(fresh["revision_id"])
        response = self._send(
            "PUT", f"/{quote(str(fresh['id']), safe='')}", what, body=body, headers=headers
        )
        if response.status_code != 200:
            raise self._refused(response, what)
        return response.json()

    def join(self, child: dict, parent: dict) -> dict:
        """Ask for `child` to be put under `parent`; the server's request object."""
        what = f"link collection {child.get('slug')!r} under {parent.get('slug')!r}"
        response = self._send(
            "POST", f"/{quote(str(parent['id']), safe='')}/actions/join-request", what,
            body={"community_id": str(child["id"])},
        )
        if response.status_code not in (200, 201):
            raise self._refused(response, what)
        return response.json()


def _access_differences(spec: CollectionSpec, collection: dict) -> list[str]:
    """Where the server's access settings are not the manifest's."""
    found = collection.get("access") or {}
    if "record_submission_policy" not in found and "record_policy" in found:
        found = {**found, "record_submission_policy": found["record_policy"]}
    return [
        f"{name} is {found[name]!r} on the server and {wanted!r} in the manifest"
        for name, wanted in spec.access.for_server().items()
        if name in found and found[name] != wanted
    ]


def ensure_collections(
    specs: Sequence[CollectionSpec],
    api_url: str,
    api_key: str | None,
    dry_run: bool = False,
    session: requests.Session | None = None,
    log: Callable[[str], None] | None = None,
) -> list[CollectionOutcome]:
    """Find each collection, create the missing ones and link sub-collections.

    `specs` come parents first. Returns one outcome per spec, in order. A
    collection that cannot be found or made fails, and so does everything
    below it; the others carry on. With `dry_run` only GET requests are
    sent, and the outcomes say what a real run would do. Without a key
    (a dry run only) collections are looked up anonymously.
    """
    log = log or (lambda line: None)
    api = _Api(session or make_session(), api_url, api_key)
    outcomes: dict[str, CollectionOutcome] = {}
    # What the server holds for each slug; None for one a real run would create.
    on_server: dict[str, dict | None] = {}

    for spec in specs:
        outcome = CollectionOutcome(slug=spec.slug, name=spec.name, state=FAILED)
        outcomes[spec.slug] = outcome
        parent = outcomes.get(spec.parent) if spec.parent else None
        if spec.parent and (parent is None or not parent.ok):
            outcome.message = (
                f"its parent collection {spec.parent!r} could not be found, created "
                "or put in its place"
            )
            log(f"FAILED  {spec.slug}: {outcome.message}")
            continue
        try:
            _ensure_one(api, spec, outcome, on_server, dry_run, log)
        except CollectionError as exc:
            outcome.message = str(exc)
            if outcome.state in (EXISTING, CREATED):
                outcome.link = FAILED
            log(f"FAILED  {spec.slug}: {outcome.message}")
    return list(outcomes.values())


def _ensure_one(api: _Api, spec: CollectionSpec, outcome: CollectionOutcome,
                on_server: dict[str, dict | None], dry_run: bool,
                log: Callable[[str], None]) -> None:
    """Find or create one collection and see to its parent link; fills `outcome`."""
    collection = api.get(spec.slug)
    if collection is not None:
        outcome.state, outcome.id = EXISTING, collection.get("id")
        log(f"EXISTS  {spec.slug} (id {outcome.id}); used as it is")
        differences = _access_differences(spec, collection)
        if differences:
            outcome.notes.append(
                "its access differs from the manifest and was not changed: "
                + "; ".join(differences)
            )
            log(f"NOTE    {spec.slug}: {outcome.notes[-1]}")
    elif dry_run:
        outcome.state = WOULD_CREATE
        log(f"WOULD CREATE {spec.slug} ({spec.name!r}, {spec.access.visibility})")
        if api.api_key is None:
            outcome.notes.append(
                "looked up without a key: a restricted collection that exists "
                "would look missing"
            )
    else:
        collection = api.create(spec)
        outcome.state, outcome.id = CREATED, collection.get("id")
        log(f"CREATED {spec.slug} ({spec.name!r}, {spec.access.visibility}; id {outcome.id})")
    on_server[spec.slug] = collection
    if not spec.parent:
        return

    parent = on_server.get(spec.parent)
    current = (collection or {}).get("parent") or {}
    if current.get("id") and parent is not None and str(current["id"]) == str(parent["id"]):
        outcome.link = ALREADY_LINKED
        log(f"LINKED  {spec.slug} is already under {spec.parent}")
        return
    if current.get("id"):
        outcome.link = FAILED
        other = current.get("slug") or current["id"]
        raise CollectionError(
            f"it is already a sub-collection of {other!r}, not of {spec.parent!r}; "
            "nothing was changed"
        )
    if dry_run:
        outcome.link = WOULD_LINK
        log(f"WOULD LINK {spec.slug} under {spec.parent}")
        return
    outcome.link = FAILED  # until the link is made
    if not (parent.get("children") or {}).get("allow"):
        parent = api.allow_children(parent)
        on_server[spec.parent] = parent
        log(f"UPDATED {spec.parent}: it may now have sub-collections")
    request = api.join(collection, parent)
    if request.get("status") == "accepted":
        # The server's word is checked: the collection must now show its parent.
        shown = ((api.get(str(collection["id"])) or {}).get("parent") or {}).get("id")
        if shown is not None and str(shown) == str(parent["id"]):
            outcome.link = LINKED
            log(f"LINKED  {spec.slug} under {spec.parent} (confirmed on the server)")
        else:
            outcome.link = REQUESTED
            outcome.notes.append(
                f"the server accepted the request to put it under {spec.parent!r} "
                f"(request id {request.get('id')}), but the collection does not show "
                "that parent; check the collection on the server"
            )
            log(f"NOTE    {spec.slug}: {outcome.notes[-1]}")
    else:
        outcome.link = REQUESTED
        outcome.notes.append(
            f"the request to put it under {spec.parent!r} was not accepted at once "
            f"(status {request.get('status')!r}, request id {request.get('id')}); "
            "accept it in the parent collection's Requests inbox"
        )
        log(f"NOTE    {spec.slug}: {outcome.notes[-1]}")
