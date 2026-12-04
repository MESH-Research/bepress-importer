"""An in-memory KC Works for tests: collections, parent links and imports.

Mounted on a requests session as a transport adapter, so the real request
code runs and nothing touches the network. Tests assert on what is left on
this "server" afterwards.
"""

import json
import re
from datetime import UTC, datetime
from email import message_from_bytes
from urllib.parse import parse_qs, urlparse

import requests
from requests.adapters import BaseAdapter

KEY = "sekrit-import-key"
HOST = "https://works.example.org"


class FakeKCWorks(BaseAdapter):
    def __init__(self):
        super().__init__()
        self.collections = {}  # slug -> {id, slug, title, access, children_allow, parent, ...}
        self.imported = {}  # slug -> the records imported into it, in order
        self.files = {}  # slug -> {file name: bytes}
        self.forms = []  # the form fields of every import request, files left out
        self.received = []  # the import-recids each import request carried
        self.requests = []
        self.writes = []  # (method, path) of every request that is not a GET
        # knobs
        self.auto_accept = True  # link a child at once, as when one user owns both
        self.accept_without_linking = False  # say "accepted" but leave the child where it was
        self.fail_create = set()  # slugs the server will not create
        self.refuse_join = set()  # slugs the server will not put under a parent
        self.silent_about = set()  # recids imported but left out of the answer
        self.hidden = set()  # slugs the key may not see (HTTP 403)
        self.reject = {}  # import-recid -> the errors the server reports for it
        self.no_response_for = set()  # a request carrying one of these recids gets no reply
        self.import_status = None  # force this status on every import request
        self.import_message = "Refused."  # what the server says with a forced status
        self.error = None  # raise this on every request
        self.records = {}  # KC Works id -> the record as the search shows it
        self.searches = []  # the query of every search of the records
        self.dropped = set()  # recids neither imported nor mentioned in the answer
        self.gateway_after = None  # import this many records of a request, then HTTP 502
        self.lose_files = set()  # recids imported without their files
        self.search_status = None  # force this status on every search
        self.search_refuses_key = False  # the search turns away a request with a key
        self.search_error = None  # raise this on every search
        self.restricted = set()  # KC Works ids a listing shows only to the key
        self.unlisted = set()  # KC Works ids a listing counts but never shows
        self.listing_overlap = 0  # records each page of a listing repeats from the last
        self.listing_window = 10_000  # a listing reaches no further than this many records
        self.record_status = None  # force this status on every read of one record
        self.record_error = None  # raise this on every read of one record
        self._requests_made = 0

    # -- building the fixture -------------------------------------------------

    def add_collection(self, slug, title=None, parent=None, access=None,
                       children_allow=False):
        self.collections[slug] = {
            "id": f"uuid-{slug}", "slug": slug, "title": title or slug.title(),
            "access": dict(access or {
                "visibility": "public", "member_policy": "closed",
                "record_submission_policy": "closed", "review_policy": "closed",
                "members_visibility": "public",
            }),
            "children_allow": children_allow, "parent": parent, "revision": 1,
        }
        return self

    def add_record(self, slug, recid, updated="2020-01-01T00:00:00+00:00", files=(),
                   scheme="import-recid", title=None):
        """A record that is on the server already; `files` are sizes in bytes."""
        number = len(self.records) + 1
        kc_id = f"kc-{recid}" if f"kc-{recid}" not in self.records else f"kc-{recid}-{number}"
        self.records[kc_id] = {
            "id": kc_id, "created": updated, "updated": updated,
            "links": {"self_html": f"{HOST}/records/{kc_id}"},
            "metadata": {"title": title or f"Record {recid}",
                         "identifiers": [{"identifier": recid, "scheme": scheme}]},
            "files": {"enabled": bool(files), "count": len(files),
                      "total_bytes": sum(files)},
            "parent": {"communities": {"default": f"uuid-{slug}"}},
        }
        return self

    def session(self, cls=requests.Session):
        made = cls()
        made.mount("https://", self)
        made.mount("http://", self)
        return made

    def recids(self, slug):
        """The import-recids of the records in one collection."""
        return [
            identifier["identifier"]
            for record in self.imported.get(slug, [])
            for identifier in record["metadata"]["identifiers"]
            if identifier["scheme"] == "import-recid"
        ]

    # -- the HTTP surface -----------------------------------------------------

    def send(self, request, **kwargs):
        self.requests.append(request)
        path = urlparse(request.url).path
        if request.method != "GET":
            self.writes.append((request.method, path))
        if self.error is not None:
            raise self.error
        parts = path.strip("/").split("/")
        status, payload = 404, {"status": 404, "message": "Not found."}
        if parts[:2] == ["api", "communities"]:
            if request.method == "GET" and len(parts) == 4 and parts[3] == "records":
                status, payload = self._search(request, parts[2])
            elif request.method == "POST" and len(parts) == 2:
                status, payload = self._create(request)
            elif request.method == "GET" and len(parts) == 3:
                status, payload = self._get(parts[2])
            elif request.method == "PUT" and len(parts) == 3:
                status, payload = self._update(request, parts[2])
            elif request.method == "POST" and parts[3:] == ["actions", "join-request"]:
                status, payload = self._join(request, parts[2])
        elif request.method == "GET" and parts[:2] == ["api", "records"] and len(parts) == 3:
            status, payload = self._record(request, parts[2])
        elif request.method == "POST" and parts[:2] == ["api", "import"] and len(parts) == 3:
            status, payload = self._import(request, parts[2])
        return self._respond(request, status, payload)

    def close(self):
        pass

    def _search(self, request, slug_or_id):
        """The records of one collection with one of the quoted values among
        their identifiers, whatever the scheme, as the real search answers.
        Without a query, every record of the collection, a page at a time."""
        query = parse_qs(urlparse(request.url).query)
        if "q" in query:
            self.searches.append(query["q"][0])
        if self.search_error is not None:
            raise self.search_error
        if self.search_status is not None:
            return self.search_status, {"status": self.search_status, "message": "No."}
        if self.search_refuses_key and request.headers.get("Authorization"):
            return 403, {"status": 403, "message": "Permission denied."}
        collection = self._find(slug_or_id)
        if collection is None:
            return 404, {"status": 404, "message": "The persistent identifier does not exist."}
        size = int(query.get("size", ["10"])[0])
        if "q" not in query:
            return self._list(request, collection, int(query.get("page", ["1"])[0]), size)
        wanted = set(re.findall(r'"([^"]*)"', self.searches[-1]))
        hits = [
            record for record in self.records.values()
            if wanted & {i["identifier"] for i in record["metadata"]["identifiers"]}
            and record["parent"]["communities"]["default"] == collection["id"]
        ]
        return 200, {"hits": {"total": len(hits), "hits": hits[:size]}}

    def _list(self, request, collection, page, size):
        """One page of a collection's records: the one changed last first,
        or with sort=oldest the one made first. Restricted records are there
        only for a request that carries the key. A record whose files are
        restricted is listed without its file list, whoever asks: only a
        read of the record by itself gives that. Past the listing window the
        answer is HTTP 400."""
        if page * size > self.listing_window:
            return 400, {"status": 400, "message": "Result window is too large."}
        oldest = parse_qs(urlparse(request.url).query).get("sort") == ["oldest"]
        records = sorted(
            (
                record for record in self.records.values()
                if record["parent"]["communities"]["default"] == collection["id"]
                and (record["id"] not in self.restricted or self._authorised(request))
            ),
            key=lambda record: record["created" if oldest else "updated"],
            reverse=not oldest,
        )
        shown = [record for record in records if record["id"] not in self.unlisted]
        start = (page - 1) * max(size - self.listing_overlap, 1)
        url = f"{HOST}/api/communities/{collection['slug']}/records?size={size}"
        links = {"self": f"{url}&page={page}"}
        if start + size < len(shown):
            links["next"] = f"{url}&page={page + 1}"
        return 200, {
            "hits": {"total": len(records),
                     "hits": [self._without_restricted_files(record)
                              for record in shown[start:start + size]]},
            "links": links,
        }

    def _record(self, request, kc_id):
        """One record by itself. Restricted files are listed only for a
        request that carries the key; a restricted record is refused without."""
        if self.record_error is not None:
            raise self.record_error
        if self.record_status is not None:
            return self.record_status, {"status": self.record_status, "message": "No."}
        record = self.records.get(kc_id)
        if record is None:
            return 404, {"status": 404, "message": "The persistent identifier does not exist."}
        if self._authorised(request):
            return 200, record
        if kc_id in self.restricted:
            return 403, {"status": 403, "message": "Permission denied."}
        return 200, self._without_restricted_files(record)

    @staticmethod
    def _without_restricted_files(record):
        """The record as it is shown to a reader who may not see its files."""
        files = record.get("files") or {}
        if (record.get("access") or {}).get("files") != "restricted" or not files.get("enabled"):
            return record
        return {**record, "files": {"enabled": True}}

    def _respond(self, request, status, payload):
        response = requests.Response()
        response.status_code = status
        response.headers["Content-Type"] = "application/json"
        if isinstance(payload, str):
            response.headers["Content-Type"] = "text/html"
            response._content = payload.encode("utf-8")
            response.request = request
            response.url = request.url
            return response
        response._content = json.dumps(payload).encode("utf-8")
        response.request = request
        response.url = request.url
        return response

    def _authorised(self, request):
        return request.headers.get("Authorization") == f"Bearer {KEY}"

    def _find(self, slug_or_id):
        for collection in self.collections.values():
            if slug_or_id in (collection["slug"], collection["id"]):
                return collection
        return None

    def _json(self, collection):
        body = {
            "id": collection["id"],
            "slug": collection["slug"],
            "revision_id": collection["revision"],
            "metadata": {"title": collection["title"]},
            "access": dict(collection["access"]),
            "children": {"allow": collection["children_allow"]},
        }
        if collection["parent"]:
            parent = self.collections[collection["parent"]]
            body["parent"] = {
                "id": parent["id"], "slug": parent["slug"],
                "metadata": {"title": parent["title"]},
            }
        return body

    def _get(self, slug_or_id):
        collection = self._find(slug_or_id)
        if collection is None:
            return 404, {"status": 404, "message": "The persistent identifier does not exist."}
        if collection["slug"] in self.hidden:
            return 403, {"status": 403, "message": "Permission denied."}
        return 200, self._json(collection)

    def _create(self, request):
        if not self._authorised(request):
            return 403, {"status": 403, "message": "Permission denied."}
        body = json.loads(request.body)
        slug = body.get("slug")
        if slug in self.fail_create:
            return 500, {"status": 500, "message": "Internal server error."}
        if not slug or not body.get("metadata", {}).get("title") or "access" not in body:
            return 400, {"status": 400, "message": "A validation error occurred."}
        if slug in self.collections:
            return 400, {"status": 400, "message": "A community with this identifier "
                                                   "already exists."}
        self.add_collection(slug, title=body["metadata"]["title"], access=body["access"])
        return 201, self._json(self.collections[slug])

    def _update(self, request, slug_or_id):
        if not self._authorised(request):
            return 403, {"status": 403, "message": "Permission denied."}
        collection = self._find(slug_or_id)
        if collection is None:
            return 404, {"status": 404, "message": "The persistent identifier does not exist."}
        if request.headers.get("If-Match") not in (None, str(collection["revision"])):
            return 412, {"status": 412, "message": "Precondition failed."}
        body = json.loads(request.body)
        if not all(name in body for name in ("slug", "metadata", "access")):
            return 400, {"status": 400, "message": "A validation error occurred."}
        collection["title"] = body["metadata"]["title"]
        collection["access"] = dict(body["access"])
        if "children" in body:
            collection["children_allow"] = bool(body["children"].get("allow"))
        collection["revision"] += 1
        return 200, self._json(collection)

    def _join(self, request, parent_id):
        if not self._authorised(request):
            return 403, {"status": 403, "message": "Permission denied."}
        parent = next(
            (c for c in self.collections.values() if c["id"] == parent_id), None
        )  # the route takes the id only: a slug is not found
        if parent is None:
            return 404, {"status": 404, "message": "Not found."}
        if not parent["children_allow"]:
            return 400, {"status": 400,
                         "message": "Parent community does not accept subcommunities."}
        child = self._find(json.loads(request.body).get("community_id"))
        if child is None:
            return 400, {"status": 400, "message": "A validation error occurred."}
        if child["slug"] in self.refuse_join:
            return 403, {"status": 403, "message": "Permission denied."}
        if self.auto_accept and not self.accept_without_linking:
            child["parent"] = parent["slug"]
        return 201, {
            "id": f"request-{child['slug']}", "type": "subcommunity",
            "status": "accepted" if self.auto_accept else "submitted",
        }

    def _import(self, request, slug):
        body = request.body if isinstance(request.body, bytes | str) else request.body.read()
        body = body if isinstance(body, bytes) else body.encode("utf-8")
        header = f"Content-Type: {request.headers['Content-Type']}\r\n\r\n".encode()
        records, files, form = [], {}, {}
        for part in message_from_bytes(header + body).get_payload():
            name = part.get_param("name", header="content-disposition")
            if name == "metadata":
                records = json.loads(part.get_payload(decode=True))
            elif name == "files":
                filename = part.get_param("filename", header="content-disposition")
                files[filename] = part.get_payload(decode=True)
            else:
                form[name] = part.get_payload(decode=True).decode("utf-8")
        self.forms.append(form)
        recids = [
            next((i["identifier"] for i in record.get("metadata", {}).get("identifiers", [])
                  if i.get("scheme") == "import-recid"), "")
            for record in records
        ]
        self.received.append(recids)
        if self.no_response_for & set(recids):
            raise requests.ConnectionError("connection reset by peer")
        if not self._authorised(request):
            return 403, {"status": 403, "message": "Permission denied."}
        if self.import_status is not None:
            return self.import_status, {"status": self.import_status,
                                        "message": self.import_message}
        if self._find(slug) is None:
            return 404, {"status": 404, "message": f"Community {slug} not found."}
        bad = [recid for recid in recids if recid in self.reject]
        none_go_in = bool(bad) and form.get("all_or_none") == "true"
        data, errors = [], []
        for index, (recid, record) in enumerate(zip(recids, records, strict=True)):
            if self.gateway_after is not None and index >= self.gateway_after:
                return 502, "<html><head><title>502 Bad Gateway</title></head></html>"
            if recid in self.dropped:
                continue
            if recid in self.reject or none_go_in:
                errors.append({
                    "item_index": index, "record_id": None, "source_id": recid,
                    "record_url": None, "errors": self.reject.get(recid, []),
                })
                continue
            self.imported.setdefault(slug, []).append(record)
            entries = (record.get("files") or {}).get("entries") or {}
            for key in entries:
                self.files.setdefault(slug, {})[key] = files.get(key)
            kept = [] if recid in self.lose_files else [
                len(files.get(key) or b"") for key in entries
            ]
            now = datetime.now(UTC).isoformat()
            self.records[f"kc-{recid}"] = {
                "id": f"kc-{recid}", "created": now, "updated": now,
                "links": {"self_html": f"{HOST}/records/kc-{recid}"},
                "metadata": {"title": record.get("metadata", {}).get("title", ""),
                             "identifiers": record.get("metadata", {}).get("identifiers", [])},
                "files": {"enabled": bool(kept), "count": len(kept), "total_bytes": sum(kept)},
                "parent": {"communities": {"default": f"uuid-{slug}"}},
            }
            if recid in self.silent_about:
                continue
            data.append({
                "item_index": index, "record_id": f"kc-{recid}", "source_id": recid,
                "record_url": f"{HOST}/records/kc-{recid}", "errors": [],
            })
        if self.gateway_after is not None:
            return 502, "<html><head><title>502 Bad Gateway</title></head></html>"
        status = 201 if not errors else 400 if not data else 207
        return status, {
            "status": "success" if status == 201 else "error",
            "message": "Imported." if status == 201 else "Some records could not be imported.",
            "imported_records": data, "errors": errors,
        }
