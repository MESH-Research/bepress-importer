"""Behavioural tests for sending records' files through kcworks-import-client.

The real library and session run against a fake transport that reads the
request as a server would; S3 is a dictionary. Nothing touches the network.
"""

import csv
import json
from email import message_from_bytes

import requests
from requests.adapters import BaseAdapter

from bepress_importer.upload_client import (
    MultipartSession,
    split_batches,
    upload_batches_via_client,
)
from bepress_importer.upload_files import FileCache, HeldBackStore

BASE = "s3://bkt/archive/site/"


class Remote:
    def __init__(self, objects):
        self.objects = dict(objects)

    def __call__(self, source, destination):
        from bepress_importer.s3 import S3Unavailable

        if source not in self.objects:
            raise S3Unavailable(f"could not download {source}: Not Found")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(self.objects[source])


def record(recid, entries=(), held_back=(), skipped=()):
    """A record whose files are (name, bytes) pairs stored under its own folder."""
    files = {"enabled": bool(entries)}
    if entries:
        files["entries"] = {
            name: {"key": name, "size": len(data), "source": f"{BASE}r/{recid}/{name}"}
            for name, data in entries
        }
    if held_back:
        files["held_back"] = [
            {"key": name, "size": len(data), "source": f"{BASE}r/{recid}/0-{name}"}
            for name, data in held_back
        ]
    if skipped:
        files["skipped"] = [
            {"key": name, "size": size, "source": f"{BASE}r/{recid}/{name}", "reason": "too big"}
            for name, size in skipped
        ]
    return {
        "metadata": {
            "title": f"Record {recid}",
            "identifiers": [{"identifier": recid, "scheme": "import-recid"}],
        },
        "files": files,
    }


def remote_for(records, missing=()):
    objects = {}
    for item in records:
        files = item["files"]
        recid = item["metadata"]["identifiers"][0]["identifier"]
        for name, entry in files.get("entries", {}).items():
            objects[entry["source"]] = CONTENT[recid, name]
        for held in files.get("held_back", []):
            objects[held["source"]] = CONTENT[recid, held["key"]]
    for source in missing:
        objects.pop(source)
    return Remote(objects)


CONTENT = {
    ("1", "Paper.pdf"): b"paper one", ("1", "Data.csv"): b"a;b",
    ("1", "Permission.pdf"): b"signed", ("2", "Essay.pdf"): b"essay two",
    ("3", "Notes.txt"): b"notes",
}


def a_record(recid, *names, held_back=(), skipped=()):
    return record(
        recid, [(name, CONTENT[recid, name]) for name in names],
        [(name, CONTENT[recid, name]) for name in held_back], skipped,
    )


class Part:
    def __init__(self, message):
        self.name = message.get_param("name", header="content-disposition")
        self.filename = message.get_param("filename", header="content-disposition")
        self.content_type = message.get_content_type()
        self.data = message.get_payload(decode=True)


class ServerTransport(BaseAdapter):
    """Reads each request the way a server would, body included, and imports
    every record it carried (or answers `status` for the listed request numbers)."""

    def __init__(self, replies=None):
        super().__init__()
        self.replies = replies or {}
        self.requests = []  # (request, parts) per request received

    def send(self, request, **kwargs):
        streamed = not isinstance(request.body, bytes | str)
        body = request.body.read() if streamed else request.body
        body = body if isinstance(body, bytes) else body.encode("utf-8")
        header = f"Content-Type: {request.headers['Content-Type']}\r\n\r\n".encode()
        parts = [Part(m) for m in message_from_bytes(header + body).get_payload()]
        self.requests.append((request, parts, streamed, len(body)))
        status = self.replies.get(len(self.requests), 201)
        metadata = json.loads(next(p.data for p in parts if p.name == "metadata"))
        rows = [
            {
                "item_index": index,
                "record_id": f"kc-{r['metadata']['identifiers'][0]['identifier']}",
                "source_id": r["metadata"]["identifiers"][0]["identifier"],
                "record_url": "https://works.example.org/records/kc-"
                              + r["metadata"]["identifiers"][0]["identifier"],
                "errors": [],
            }
            for index, r in enumerate(metadata)
        ]
        response = requests.Response()
        response.status_code = status
        response.headers["Content-Type"] = "application/json"
        response._content = json.dumps({
            "status": "success" if status == 201 else "error",
            "message": "Imported." if status == 201 else "Rejected.",
            "imported_records": rows if status == 201 else [],
            "errors": [] if status == 201 else [
                {**row, "record_id": None, "record_url": None,
                 "errors": [{"field": "title", "message": "Rejected."}]}
                for row in rows
            ],
        }).encode("utf-8")
        response.request = request
        response.url = request.url
        return response

    def close(self):
        pass

    def metadata(self, number):
        parts = self.requests[number - 1][1]
        return json.loads(next(p.data for p in parts if p.name == "metadata"))

    def files(self, number):
        return [
            (p.filename, p.data, p.content_type)
            for p in self.requests[number - 1][1] if p.name == "files"
        ]


def upload(tmp_path, records, transport, remote=None, **kwargs):
    session = MultipartSession()
    session.mount("https://", transport)
    cache = FileCache(tmp_path / "cache", remote or remote_for(records))
    kwargs.setdefault("batch_size", None)
    return upload_batches_via_client(
        records, "coll-1", api_key="sekrit", session=session, cache=cache,
        held_back=HeldBackStore(tmp_path / "held"), collection="articles", **kwargs
    )


class TestSplitBatchesBySize:
    def test_a_batch_closes_before_it_would_exceed_the_byte_limit(self):
        records = [record(str(n), [("f.bin", b"x" * 400)]) for n in range(3)]
        assert [len(b) for b in split_batches(records, None, batch_bytes=1000)] == [2, 1]

    def test_a_record_over_the_limit_travels_alone(self):
        records = [
            record("1", [("a", b"x" * 10)]), record("2", [("big", b"x" * 5000)]),
            record("3", [("c", b"x" * 10)]), record("4", [("d", b"x" * 10)]),
        ]
        assert [len(b) for b in split_batches(records, None, batch_bytes=1000)] == [1, 1, 2]

    def test_the_record_limit_still_applies(self):
        records = [record(str(n), [("f.bin", b"x")]) for n in range(5)]
        assert [len(b) for b in split_batches(records, 2, batch_bytes=10**9)] == [2, 2, 1]

    def test_records_without_files_do_not_count_towards_the_bytes(self):
        records = [record(str(n)) for n in range(4)]
        assert [len(b) for b in split_batches(records, None, batch_bytes=1)] == [4]

    def test_no_limits_is_one_batch_and_order_is_kept(self):
        records = [record(str(n)) for n in range(3)]
        assert split_batches(records, None) == [records]


class TestSendingFiles:
    def test_each_file_travels_under_its_key_with_its_bytes(self, tmp_path):
        transport = ServerTransport()
        result = upload(tmp_path, [a_record("1", "Paper.pdf", "Data.csv")], transport)
        assert result.success
        assert [(name, data) for name, data, _ in transport.files(1)] == [
            ("Paper.pdf", b"paper one"), ("Data.csv", b"a;b")
        ]

    def test_a_file_says_what_kind_it_is(self, tmp_path):
        transport = ServerTransport()
        upload(tmp_path, [a_record("1", "Paper.pdf"), a_record("3", "Notes.txt")], transport)
        assert [kind for _, _, kind in transport.files(1)] == ["application/pdf", "text/plain"]

    def test_the_records_are_sent_without_our_own_fields(self, tmp_path):
        transport = ServerTransport()
        records = [a_record("1", "Paper.pdf", held_back=("Permission.pdf",),
                            skipped=(("Film.mov", 9000),))]
        upload(tmp_path, records, transport)
        assert transport.metadata(1)[0]["files"] == {
            "enabled": True, "entries": {"Paper.pdf": {"key": "Paper.pdf", "size": 9}}
        }

    def test_held_back_files_are_never_sent(self, tmp_path):
        transport = ServerTransport()
        upload(tmp_path, [a_record("1", "Paper.pdf", held_back=("Permission.pdf",))], transport)
        assert [name for name, _, _ in transport.files(1)] == ["Paper.pdf"]

    def test_the_request_is_streamed_and_says_how_long_it_is(self, tmp_path):
        transport = ServerTransport()
        upload(tmp_path, [a_record("1", "Paper.pdf")], transport)
        request, _, streamed, length = transport.requests[0]
        assert streamed
        assert int(request.headers["Content-Length"]) == length

    def test_each_batch_carries_only_its_own_files(self, tmp_path):
        transport = ServerTransport()
        records = [a_record("1", "Paper.pdf"), a_record("2", "Essay.pdf")]
        upload(tmp_path, records, transport, batch_size=1)
        assert [[name for name, _, _ in transport.files(n)] for n in (1, 2)] == [
            ["Paper.pdf"], ["Essay.pdf"]
        ]

    def test_batches_are_cut_by_bytes(self, tmp_path):
        transport = ServerTransport()
        records = [a_record("1", "Paper.pdf"), a_record("2", "Essay.pdf")]
        upload(tmp_path, records, transport, batch_bytes=10)
        assert len(transport.requests) == 2

    def test_a_record_with_no_files_among_them_is_still_sent(self, tmp_path):
        transport = ServerTransport()
        result = upload(tmp_path, [a_record("1", "Paper.pdf"), record("9")], transport)
        assert set(result.receipts) == {"1", "9"}
        assert transport.metadata(1)[1]["files"] == {"enabled": False}

    def test_the_token_is_sent_with_the_files(self, tmp_path):
        transport = ServerTransport()
        upload(tmp_path, [a_record("1", "Paper.pdf")], transport)
        assert transport.requests[0][0].headers["Authorization"] == "Bearer sekrit"


class TestFilesThatCannotBeFetched:
    def test_the_batch_is_not_sent_and_the_run_carries_on(self, tmp_path):
        transport = ServerTransport()
        records = [a_record("1", "Paper.pdf"), a_record("2", "Essay.pdf")]
        remote = remote_for(records, missing=[f"{BASE}r/1/Paper.pdf"])
        reports = []
        result = upload(tmp_path, records, transport, remote=remote, batch_size=1,
                        on_batch=reports.append)
        assert not result.success
        assert len(transport.requests) == 1
        assert [p.name for p in transport.requests[0][1] if p.name == "files"] == ["files"]
        assert set(result.receipts) == {"2"}
        assert [report.success for report in reports] == [False, True]
        assert "Paper.pdf" in reports[0].message

    def test_a_held_back_file_that_cannot_be_fetched_also_stops_its_batch(self, tmp_path):
        transport = ServerTransport()
        records = [a_record("1", "Paper.pdf", held_back=("Permission.pdf",))]
        remote = remote_for(records, missing=[f"{BASE}r/1/0-Permission.pdf"])
        result = upload(tmp_path, records, transport, remote=remote)
        assert not result.success and transport.requests == []

    def test_a_hidden_file_that_cannot_be_saved_holds_its_batch_and_no_other(self, tmp_path):
        (tmp_path / "held").mkdir()
        (tmp_path / "held" / "articles").write_text("in the way")  # a file, not a directory
        transport = ServerTransport()
        records = [a_record("1", "Paper.pdf", held_back=("Permission.pdf",)),
                   a_record("2", "Essay.pdf")]
        reports = []
        result = upload(tmp_path, records, transport, batch_size=1, on_batch=reports.append)
        assert not result.success
        assert [report.sent for report in reports] == [False, True]
        assert set(result.receipts) == {"2"}

    def test_a_file_with_no_source_holds_its_batch_and_no_other(self, tmp_path):
        broken = a_record("1", "Paper.pdf")
        del broken["files"]["entries"]["Paper.pdf"]["source"]
        good = a_record("2", "Essay.pdf")
        transport = ServerTransport()
        reports = []
        result = upload(tmp_path, [broken, good], transport, remote=remote_for([good]),
                        batch_size=1, on_batch=reports.append)
        assert not result.success
        assert [report.sent for report in reports] == [False, True]
        assert set(result.receipts) == {"2"}

    def test_a_cache_that_cannot_be_written_holds_the_batch(self, tmp_path):
        (tmp_path / "cache").write_text("in the way")  # a file where the cache should be
        transport = ServerTransport()
        reports = []
        result = upload(tmp_path, [a_record("1", "Paper.pdf")], transport,
                        on_batch=reports.append)
        assert not result.success and transport.requests == []
        assert [report.sent for report in reports] == [False]


def index_rows(tmp_path):
    with open(tmp_path / "held" / "index.csv", newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


class TestHeldBackFiles:
    def test_they_are_on_disk_and_indexed_with_the_kc_works_record(self, tmp_path):
        records = [a_record("1", "Paper.pdf", held_back=("Permission.pdf",))]
        upload(tmp_path, records, ServerTransport())
        saved = tmp_path / "held" / "articles" / "1" / "Permission.pdf"
        assert saved.read_bytes() == b"signed"
        assert [(r["import_recid"], r["key"], r["kcworks_record_id"], r["kcworks_record_url"])
                for r in index_rows(tmp_path)] == [
            ("1", "Permission.pdf", "kc-1", "https://works.example.org/records/kc-1")
        ]

    def test_a_rejected_batch_still_keeps_them_without_a_kc_works_record(self, tmp_path):
        records = [a_record("1", "Paper.pdf", held_back=("Permission.pdf",))]
        upload(tmp_path, records, ServerTransport(replies={1: 400}))
        assert (tmp_path / "held" / "articles" / "1" / "Permission.pdf").exists()
        assert [r["kcworks_record_id"] for r in index_rows(tmp_path)] == [""]


class TestBatchReportOfAnUnsentBatch:
    def test_a_batch_held_for_its_files_is_reported_as_not_sent(self, tmp_path):
        records = [a_record("1", "Paper.pdf")]
        reports = []
        upload(tmp_path, records, ServerTransport(), on_batch=reports.append,
               remote=remote_for(records, missing=[f"{BASE}r/1/Paper.pdf"]))
        assert reports[0].sent is False

    def test_a_batch_that_reached_the_server_was_sent(self, tmp_path):
        reports = []
        upload(tmp_path, [a_record("1", "Paper.pdf")], ServerTransport(),
               on_batch=reports.append)
        assert reports[0].sent is True


class TestWhatABatchCarried:
    def test_a_batch_says_how_many_files_it_sent_and_how_big(self, tmp_path):
        reports = []
        records = [a_record("1", "Paper.pdf", "Data.csv"), a_record("2", "Essay.pdf"),
                   a_record("3")]
        upload(tmp_path, records, ServerTransport(), on_batch=reports.append, batch_size=1)
        assert [(r.files, r.file_bytes) for r in reports] == [
            (2, len(b"paper one") + len(b"a;b")), (1, len(b"essay two")), (0, 0),
        ]

    def test_held_back_files_are_not_counted_as_sent(self, tmp_path):
        reports = []
        records = [a_record("1", "Paper.pdf", held_back=["Permission.pdf"])]
        upload(tmp_path, records, ServerTransport(), on_batch=reports.append)
        assert reports[0].files == 1

    def test_a_batch_that_was_sent_says_how_long_its_request_took(self, tmp_path):
        reports = []
        upload(tmp_path, [a_record("1", "Paper.pdf")], ServerTransport({1: 400}),
               on_batch=reports.append)
        assert reports[0].seconds is not None
        assert reports[0].seconds >= 0

    def test_a_batch_that_was_never_sent_took_no_time(self, tmp_path):
        records = [a_record("1", "Paper.pdf")]
        reports = []
        upload(tmp_path, records, ServerTransport(), on_batch=reports.append,
               remote=remote_for(records, missing=[f"{BASE}r/1/Paper.pdf"]))
        assert reports[0].seconds is None
