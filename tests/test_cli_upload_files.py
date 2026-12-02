"""Behavioural tests for the upload commands when records have files.

The real client library and session run against a fake server; S3 is a
dictionary behind bepress_importer.s3.download. Nothing touches the network.
"""

import csv
import json
from email import message_from_bytes

import pytest
import requests
from click.testing import CliRunner
from requests.adapters import BaseAdapter

from bepress_importer import s3, upload_client
from bepress_importer import upload as upload_module
from bepress_importer.cli import cli
from bepress_importer.upload import PostResponse
from bepress_importer.upload_client import MultipartSession

BASE = "s3://bkt/archive/site/"
OBJECTS = {
    BASE + "a/1/Paper.pdf": b"paper one",
    BASE + "a/1/0-Permission.pdf": b"signed",
    BASE + "a/2/Essay.pdf": b"essay two!",
}


def a_record(recid, title="A", entries=(), held_back=(), skipped=()):
    files = {"enabled": bool(entries)}
    if entries:
        files["entries"] = {
            key: {"key": key, "size": len(OBJECTS[source]), "source": source}
            for key, source in entries
        }
    if held_back:
        files["held_back"] = [
            {"key": key, "size": len(OBJECTS[source]), "source": source}
            for key, source in held_back
        ]
    if skipped:
        files["skipped"] = [
            {"key": key, "size": size, "source": BASE + "a/9/" + key,
             "reason": "larger than the size limit of 1 KB"}
            for key, size in skipped
        ]
    return {
        "metadata": {
            "title": title, "identifiers": [{"identifier": recid, "scheme": "import-recid"}],
        },
        "files": files,
    }


WITH_FILES = [
    a_record("1", "First", [("Paper.pdf", BASE + "a/1/Paper.pdf")],
             [("Permission.pdf", BASE + "a/1/0-Permission.pdf")]),
    a_record("2", "Second", [("Essay.pdf", BASE + "a/2/Essay.pdf")]),
]
METADATA_ONLY = [a_record("1"), a_record("2")]


class Server(BaseAdapter):
    """Reads each request as a server would and imports every record in it."""

    def __init__(self):
        super().__init__()
        self.received = []  # per request: {"recids": [...], "files": {name: bytes}, "records": [...]}

    def send(self, request, **kwargs):
        body = request.body if isinstance(request.body, bytes | str) else request.body.read()
        body = body if isinstance(body, bytes) else body.encode("utf-8")
        header = f"Content-Type: {request.headers['Content-Type']}\r\n\r\n".encode()
        records, files = [], {}
        for part in message_from_bytes(header + body).get_payload():
            name = part.get_param("name", header="content-disposition")
            if name == "metadata":
                records = json.loads(part.get_payload(decode=True))
            elif name == "files":
                filename = part.get_param("filename", header="content-disposition")
                files[filename] = part.get_payload(decode=True)
        recids = [r["metadata"]["identifiers"][0]["identifier"] for r in records]
        self.received.append({"recids": recids, "files": files, "records": records})
        response = requests.Response()
        response.status_code = 201
        response.headers["Content-Type"] = "application/json"
        response._content = json.dumps({
            "status": "success", "message": "Imported.", "errors": [],
            "imported_records": [
                {"item_index": index, "record_id": f"kc-{recid}", "source_id": recid,
                 "record_url": f"https://works.example.org/records/kc-{recid}", "errors": []}
                for index, recid in enumerate(recids)
            ],
        }).encode("utf-8")
        response.request = request
        response.url = request.url
        return response

    def close(self):
        pass


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A working directory, a fake server and a fake S3 that counts its downloads."""
    server = Server()

    def session():
        made = MultipartSession()
        made.mount("https://", server)
        return made

    downloads = []

    def download(source, destination, client=None):
        if source not in OBJECTS:
            raise s3.S3Unavailable(f"could not download {source}: Not Found")
        downloads.append(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(OBJECTS[source])

    monkeypatch.setattr(upload_client, "make_session", session)
    monkeypatch.setattr(s3, "download", download)
    monkeypatch.chdir(tmp_path)
    server.downloads = downloads
    return server


def run(command, records, *extra, name="articles.json"):
    with open(name, "w", encoding="utf-8") as handle:
        json.dump(records, handle)
    return CliRunner().invoke(
        cli,
        [command, name, "--collection-id", "coll-1", "--receipts", "receipts.json",
         *map(str, extra)],
        env={"KCWORKS_IMPORT_API_URL": "", "KCWORKS_IMPORT_API_KEY": "sekrit"},
    )


class TestUploadClientWithFiles:
    def test_the_files_reach_the_server_with_their_records(self, world, tmp_path):
        result = run("upload-client", WITH_FILES)
        assert result.exit_code == 0, result.output
        assert [request["files"] for request in world.received] == [
            {"Paper.pdf": b"paper one", "Essay.pdf": b"essay two!"}
        ]
        receipts = json.loads((tmp_path / "receipts.json").read_text())
        assert {recid: receipt["record_id"] for recid, receipt in receipts.items()} == {
            "1": "kc-1", "2": "kc-2"
        }

    def test_fetched_files_are_kept_in_the_cache_directory(self, world, tmp_path):
        run("upload-client", WITH_FILES, "--file-cache", "my-cache")
        cached = [path.name for path in (tmp_path / "my-cache").rglob("*") if path.is_file()]
        assert sorted(cached) == ["0-Permission.pdf", "Essay.pdf", "Paper.pdf"]

    def test_the_cache_is_in_file_cache_unless_told_otherwise(self, world, tmp_path):
        run("upload-client", WITH_FILES)
        assert (tmp_path / "file-cache").is_dir()

    def test_a_second_run_needs_nothing_from_s3(self, world, monkeypatch):
        assert run("upload-client", WITH_FILES).exit_code == 0

        def gone(source, destination, client=None):
            raise s3.S3Unavailable("S3 is out of reach")

        monkeypatch.setattr(s3, "download", gone)
        result = run("upload-client", WITH_FILES)
        assert result.exit_code == 0, result.output
        assert world.received[1]["files"] == world.received[0]["files"]

    def test_hidden_files_are_kept_on_disk_and_matched_to_their_record(self, world, tmp_path):
        run("upload-client", WITH_FILES, "--held-back", "hidden")
        kept = tmp_path / "hidden" / "articles" / "1" / "Permission.pdf"
        assert kept.read_bytes() == b"signed"
        with open(tmp_path / "hidden" / "index.csv", newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        assert [(r["collection"], r["import_recid"], r["key"], r["kcworks_record_id"])
                for r in rows] == [("articles", "1", "Permission.pdf", "kc-1")]
        assert all("Permission.pdf" not in request["files"] for request in world.received)

    def test_hidden_files_go_to_held_back_files_unless_told_otherwise(self, world, tmp_path):
        run("upload-client", WITH_FILES)
        assert (tmp_path / "held-back-files" / "index.csv").is_file()

    def test_the_server_is_not_sent_our_own_fields(self, world):
        run("upload-client", WITH_FILES)
        assert world.received[0]["records"][0]["files"] == {
            "enabled": True, "entries": {"Paper.pdf": {"key": "Paper.pdf", "size": 9}}
        }

    def test_batches_are_cut_by_bytes(self, world):
        result = run("upload-client", WITH_FILES, "--batch-bytes", "10")
        assert result.exit_code == 0, result.output
        assert [request["recids"] for request in world.received] == [["1"], ["2"]]

    def test_batches_are_cut_by_records_too(self, world):
        run("upload-client", WITH_FILES, "--batch", "1")
        assert [sorted(request["files"]) for request in world.received] == [
            ["Paper.pdf"], ["Essay.pdf"]
        ]

    def test_a_batch_size_that_is_not_a_size_is_refused(self, world):
        result = run("upload-client", WITH_FILES, "--batch-bytes", "banana")
        assert result.exit_code != 0 and world.received == []

    def test_a_file_that_cannot_be_fetched_fails_the_run_and_sends_nothing(self, world):
        missing = [a_record("1", entries=[("Paper.pdf", BASE + "a/1/Paper.pdf")])]
        missing[0]["files"]["entries"]["Paper.pdf"]["source"] = BASE + "a/1/Gone.pdf"
        result = run("upload-client", missing)
        assert result.exit_code != 0
        assert world.received == [] and "Gone.pdf" in result.output


class TestSkippedNotice:
    def test_files_skipped_at_conversion_are_called_out_before_sending(self, world):
        records = [*WITH_FILES, a_record("3", "Big One", skipped=[("Film.mov", 9000)])]
        result = run("upload-client", records)
        assert result.exit_code == 0, result.output
        assert "Film.mov" in result.output and "Big One" in result.output

    def test_a_record_whose_only_file_was_skipped_is_still_imported(self, world):
        run("upload-client", [a_record("3", skipped=[("Film.mov", 9000)])])
        assert world.received[0]["records"][0]["files"] == {"enabled": False}


class TestDryRun:
    def test_it_fetches_nothing_sends_nothing_and_leaves_no_directory(self, world, tmp_path):
        result = run("upload-client", WITH_FILES, "--dry-run")
        assert result.exit_code == 0, result.output
        assert world.downloads == [] and world.received == []
        assert not (tmp_path / "file-cache").exists()
        assert not (tmp_path / "held-back-files").exists()


class TestMetadataOnlyFiles:
    def test_they_go_in_one_request_and_touch_no_directory(self, world, tmp_path):
        result = run("upload-client", METADATA_ONLY)
        assert result.exit_code == 0, result.output
        assert [request["recids"] for request in world.received] == [["1", "2"]]
        assert world.received[0]["files"] == {}
        assert not (tmp_path / "file-cache").exists()
        assert not (tmp_path / "held-back-files").exists()


class TestUploadRefusesFiles:
    @pytest.fixture
    def posted(self, monkeypatch):
        calls = []

        def post(url, headers, data):
            calls.append(data)
            payload = {"status": "success", "message": "ok", "imported_records": [], "errors": []}
            return PostResponse(status_code=201, payload=payload, headers={},
                                text=json.dumps(payload))

        monkeypatch.setattr(upload_module, "_http_post", post)
        return calls

    def test_records_with_files_are_refused_and_pointed_at_upload_client(self, world, posted):
        result = run("upload", WITH_FILES)
        assert result.exit_code != 0
        assert "upload-client" in result.output and posted == []

    def test_a_dry_run_is_refused_too(self, world, posted):
        assert run("upload", WITH_FILES, "--dry-run").exit_code != 0

    def test_records_with_only_hidden_files_are_refused(self, world, posted):
        hidden = [a_record("1", held_back=[("Permission.pdf", BASE + "a/1/0-Permission.pdf")])]
        result = run("upload", hidden)
        assert result.exit_code != 0 and "upload-client" in result.output and posted == []

    def test_metadata_only_records_are_sent_as_before(self, world, posted):
        result = run("upload", METADATA_ONLY)
        assert result.exit_code == 0, result.output
        assert json.loads(posted[0]["metadata"]) == METADATA_ONLY

    def test_a_skipped_list_is_not_sent_to_the_server(self, world, posted):
        result = run("upload", [a_record("3", skipped=[("Film.mov", 9000)])])
        assert result.exit_code == 0, result.output
        assert json.loads(posted[0]["metadata"])[0]["files"] == {"enabled": False}


LINK = "https://media.example.org/media/talk/1_abcdefgh"


def with_media(root, content=b"the recording"):
    """A record with an archive file and a recording, and the media cache
    conversion would have left for it."""
    from bepress_importer.media import FILE, MediaCache, MediaOutcome

    cache = MediaCache(root)
    directory = cache.directory(LINK)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "Talk.mp4").write_bytes(content)
    cache.put(LINK, MediaOutcome(FILE, name="Talk.mp4", size=len(content), via="yt-dlp"))
    talk = a_record("1", "A talk", [("Paper.pdf", BASE + "a/1/Paper.pdf")])
    talk["files"]["entries"]["Talk.mp4"] = {
        "key": "Talk.mp4", "size": len(content), "source": LINK,
    }
    return [talk]


class TestUploadClientWithMedia:
    def test_the_recording_reaches_the_server_with_the_records_other_files(self, world, tmp_path):
        result = run("upload-client", with_media(tmp_path / "media-cache"))
        assert result.exit_code == 0, result.output
        assert [request["files"] for request in world.received] == [
            {"Paper.pdf": b"paper one", "Talk.mp4": b"the recording"}
        ]

    def test_the_media_cache_can_be_somewhere_else(self, world, tmp_path):
        result = run(
            "upload-client", with_media(tmp_path / "elsewhere"), "--media-cache", "elsewhere"
        )
        assert result.exit_code == 0, result.output
        assert world.received[0]["files"]["Talk.mp4"] == b"the recording"

    def test_the_link_is_not_sent_as_part_of_the_file(self, world, tmp_path):
        run("upload-client", with_media(tmp_path / "media-cache"))
        (sent,) = world.received[0]["records"]
        assert sent["files"]["entries"]["Talk.mp4"] == {"key": "Talk.mp4", "size": 13}

    def test_a_recording_missing_from_the_cache_stops_its_batch(self, world, tmp_path):
        result = run("upload-client", with_media(tmp_path / "media-cache"), "--media-cache", "empty")
        assert result.exit_code != 0
        assert world.received == []
        assert LINK in result.output

    def test_a_dry_run_counts_the_recording_among_the_files(self, world, tmp_path):
        result = run("upload-client", with_media(tmp_path / "media-cache"), "--dry-run")
        assert result.exit_code == 0, result.output
        assert "2 file(s)" in result.output
        assert world.received == []
