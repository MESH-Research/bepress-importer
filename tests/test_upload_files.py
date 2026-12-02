"""Behavioural tests for preparing a batch's files. No S3: downloads are faked."""

import copy
import csv

import pytest

from bepress_importer.upload_files import (
    FileCache,
    FileFetchError,
    HeldBackStore,
    batch_files,
    for_sending,
    record_bytes,
    skipped_files,
)

BASE = "s3://bkt/archive/site/"
REMOTE = {
    BASE + "fac_journ/1/Paper.pdf": b"paper bytes",
    BASE + "fac_journ/1/0-Data.csv": b"a,b",
    BASE + "fac_journ/1/0-Permission.pdf": b"signed",
    BASE + "fac_journ/2/Essay.pdf": b"essay",
}


class Remote:
    """Stands in for S3: serves known objects, and can be switched off."""

    def __init__(self, objects=REMOTE):
        self.objects = dict(objects)
        self.available = True

    def __call__(self, source, destination):
        if not self.available:
            raise AssertionError(f"unexpected download of {source}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(self.objects[source])


def entry(name, source=None):
    source = source or BASE + "fac_journ/1/" + name
    return {"key": name, "size": len(REMOTE[source]), "source": source}


def record(recid="1", title="First", entries=("Paper.pdf",), held_back=(), skipped=()):
    files = {"enabled": bool(entries)}
    if entries:
        files["entries"] = {name: entry(name) for name in entries}
    if held_back:
        files["held_back"] = [
            {**entry(name, BASE + "fac_journ/1/0-" + name)} for name in held_back
        ]
    if skipped:
        files["skipped"] = list(skipped)
    return {
        "metadata": {
            "title": title, "identifiers": [{"identifier": recid, "scheme": "import-recid"}],
        },
        "files": files,
    }


class TestFileCache:
    def test_a_file_is_fetched_into_the_cache(self, tmp_path):
        cache = FileCache(tmp_path / "cache", Remote())
        path = cache.fetch(BASE + "fac_journ/1/Paper.pdf", 11)
        assert path.read_bytes() == b"paper bytes"
        assert tmp_path / "cache" in path.parents

    def test_a_file_already_in_the_cache_is_not_fetched_again(self, tmp_path):
        remote = Remote()
        cache = FileCache(tmp_path / "cache", remote)
        first = cache.fetch(BASE + "fac_journ/1/Paper.pdf", 11)
        remote.available = False
        assert cache.fetch(BASE + "fac_journ/1/Paper.pdf", 11) == first
        assert first.read_bytes() == b"paper bytes"

    def test_the_cache_outlives_the_run_that_filled_it(self, tmp_path):
        FileCache(tmp_path / "cache", Remote()).fetch(BASE + "fac_journ/1/Paper.pdf", 11)
        offline = Remote()
        offline.available = False
        path = FileCache(tmp_path / "cache", offline).fetch(BASE + "fac_journ/1/Paper.pdf", 11)
        assert path.read_bytes() == b"paper bytes"

    def test_a_cached_file_of_the_wrong_size_is_fetched_again(self, tmp_path):
        cache = FileCache(tmp_path / "cache", Remote())
        path = cache.fetch(BASE + "fac_journ/1/Paper.pdf", 11)
        path.write_bytes(b"pap")  # an interrupted download
        assert cache.fetch(BASE + "fac_journ/1/Paper.pdf", 11).read_bytes() == b"paper bytes"

    def test_a_download_of_the_wrong_size_is_not_served(self, tmp_path):
        cache = FileCache(tmp_path / "cache", Remote())
        with pytest.raises(FileFetchError):
            cache.fetch(BASE + "fac_journ/1/Paper.pdf", 9999)

    def test_same_named_files_of_different_records_do_not_collide(self, tmp_path):
        remote = Remote({"s3://bkt/a/1/VIEW.pdf": b"one", "s3://bkt/a/2/VIEW.pdf": b"two!"})
        cache = FileCache(tmp_path / "cache", remote)
        first = cache.fetch("s3://bkt/a/1/VIEW.pdf", 3)
        second = cache.fetch("s3://bkt/a/2/VIEW.pdf", 4)
        assert (first.read_bytes(), second.read_bytes()) == (b"one", b"two!")

    @pytest.mark.parametrize(
        "source",
        ["s3://bkt/../../outside.pdf", "s3://bkt/a/../../../outside.pdf", "https://x/y.pdf",
         "/etc/passwd", "s3://../x"],
    )
    def test_an_address_that_would_leave_the_cache_is_refused(self, tmp_path, source):
        remote = Remote({source: b"x"})
        with pytest.raises(FileFetchError):
            FileCache(tmp_path / "cache", remote).fetch(source, 1)
        assert not (tmp_path / "outside.pdf").exists()


class TestForSending:
    def test_our_own_fields_are_removed(self):
        prepared = for_sending([record(held_back=("Permission.pdf",), skipped=({"key": "x"},))])
        assert prepared[0]["files"] == {
            "enabled": True, "entries": {"Paper.pdf": {"key": "Paper.pdf", "size": 11}}
        }

    def test_the_records_given_are_left_as_they_were(self):
        original = [record(held_back=("Permission.pdf",))]
        before = copy.deepcopy(original)
        for_sending(original)
        assert original == before

    def test_the_rest_of_the_record_is_untouched(self):
        assert for_sending([record()])[0]["metadata"] == record()["metadata"]

    def test_a_record_without_files_is_passed_through(self):
        plain = {"metadata": {"title": "T"}, "files": {"enabled": False}}
        assert for_sending([plain]) == [plain]
        assert for_sending([{"metadata": {"title": "T"}}]) == [{"metadata": {"title": "T"}}]

    def test_a_record_whose_files_were_all_skipped_is_sent_without_files(self):
        skipped = record(entries=(), skipped=({"key": "Film.mov", "size": 9, "source": "s"},))
        assert for_sending([skipped])[0]["files"] == {"enabled": False}

    def test_a_record_with_only_hidden_files_is_sent_without_files(self):
        hidden = record(entries=(), held_back=("Permission.pdf",))
        assert for_sending([hidden])[0]["files"] == {"enabled": False}


class TestBatchFiles:
    def test_every_file_the_records_send_is_made_ready_in_order(self, tmp_path):
        second = record("2", entries=())
        second["files"] = {
            "enabled": True,
            "entries": {"Essay.pdf": entry("Essay.pdf", BASE + "fac_journ/2/Essay.pdf")},
        }
        files = batch_files([_with_data(), second], FileCache(tmp_path / "cache", Remote()))
        assert [key for key, _ in files] == ["Paper.pdf", "Data.csv", "Essay.pdf"]
        assert [path.read_bytes() for _, path in files] == [b"paper bytes", b"a,b", b"essay"]

    def test_held_back_and_skipped_files_are_not_sent(self, tmp_path):
        files = batch_files(
            [record(held_back=("Permission.pdf",))], FileCache(tmp_path / "cache", Remote())
        )
        assert [key for key, _ in files] == ["Paper.pdf"]

    def test_records_without_files_need_none(self, tmp_path):
        offline = Remote()
        offline.available = False
        assert batch_files([{"metadata": {}, "files": {"enabled": False}}, {"metadata": {}}],
                           FileCache(tmp_path / "cache", offline)) == []


def _with_data():
    made = record()
    made["files"]["entries"]["Data.csv"] = entry("Data.csv", BASE + "fac_journ/1/0-Data.csv")
    return made


class TestSizes:
    def test_a_records_bytes_are_those_of_the_files_it_sends(self):
        assert record_bytes(_with_data()) == 11 + 3
        assert record_bytes(record(held_back=("Permission.pdf",))) == 11
        assert record_bytes({"metadata": {}, "files": {"enabled": False}}) == 0
        assert record_bytes({"metadata": {}}) == 0


class TestSkippedFiles:
    def test_they_are_listed_with_their_record_largest_first(self):
        small = {"key": "A.mov", "size": 5, "source": "s3://b/a", "reason": "too big"}
        large = {"key": "B.mov", "size": 9, "source": "s3://b/b", "reason": "too big"}
        found = skipped_files([
            record("1", "First", skipped=(small,)), record("2", "Second", skipped=(large,)),
            record("3", "Third"),
        ])
        assert [(f["import_recid"], f["title"], f["key"], f["size"], f["source"], f["reason"])
                for f in found] == [
            ("2", "Second", "B.mov", 9, "s3://b/b", "too big"),
            ("1", "First", "A.mov", 5, "s3://b/a", "too big"),
        ]

    def test_a_file_with_nothing_skipped_has_none(self):
        assert skipped_files([record(), {"metadata": {}}]) == []


def index_rows(root):
    with open(root / "index.csv", newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


class TestHeldBackStore:
    def test_a_hidden_file_is_saved_under_its_collection_and_record(self, tmp_path):
        store = HeldBackStore(tmp_path / "held")
        store.keep("articles", record("123", held_back=("Permission.pdf",)),
                   FileCache(tmp_path / "cache", Remote()))
        saved = tmp_path / "held" / "articles" / "123" / "Permission.pdf"
        assert saved.read_bytes() == b"signed"

    def test_the_index_matches_each_file_to_its_record(self, tmp_path):
        store = HeldBackStore(tmp_path / "held")
        store.keep("articles", record("123", "First", held_back=("Permission.pdf",)),
                   FileCache(tmp_path / "cache", Remote()))
        assert store.write_index() == tmp_path / "held" / "index.csv"
        assert index_rows(tmp_path / "held") == [
            {
                "collection": "articles", "import_recid": "123", "title": "First",
                "key": "Permission.pdf", "size": "6",
                "source": BASE + "fac_journ/1/0-Permission.pdf",
                "kcworks_record_id": "", "kcworks_record_url": "",
            }
        ]

    def test_the_kc_works_record_is_filled_in_from_the_receipts(self, tmp_path):
        store = HeldBackStore(tmp_path / "held")
        store.keep("articles", record("123", held_back=("Permission.pdf",)),
                   FileCache(tmp_path / "cache", Remote()))
        store.note_receipts({
            "123": {"record_id": "abc-de", "record_url": "https://x/records/abc-de", "errors": []},
            "999": {"record_id": "zzz", "record_url": "https://x/records/zzz", "errors": []},
        })
        store.write_index()
        row = index_rows(tmp_path / "held")[0]
        assert (row["kcworks_record_id"], row["kcworks_record_url"]) == (
            "abc-de", "https://x/records/abc-de"
        )

    def test_a_record_that_failed_keeps_its_row_without_a_kc_works_record(self, tmp_path):
        store = HeldBackStore(tmp_path / "held")
        store.keep("articles", record("123", held_back=("Permission.pdf",)),
                   FileCache(tmp_path / "cache", Remote()))
        store.note_receipts({"123": {"record_id": None, "record_url": None, "errors": ["bad"]}})
        store.write_index()
        assert index_rows(tmp_path / "held")[0]["kcworks_record_id"] == ""

    def test_a_later_run_keeps_the_rows_of_an_earlier_one(self, tmp_path):
        cache = FileCache(tmp_path / "cache", Remote())
        first = HeldBackStore(tmp_path / "held")
        first.keep("articles", record("123", held_back=("Permission.pdf",)), cache)
        first.note_receipts({"123": {"record_id": "abc", "record_url": "u", "errors": []}})
        first.write_index()
        second = HeldBackStore(tmp_path / "held")
        second.keep("theses", record("7", "Thesis", held_back=("Permission.pdf",)), cache)
        second.write_index()
        rows = index_rows(tmp_path / "held")
        assert [(r["collection"], r["import_recid"], r["kcworks_record_id"]) for r in rows] == [
            ("articles", "123", "abc"), ("theses", "7", "")
        ]

    def test_running_a_record_again_replaces_its_row(self, tmp_path):
        cache = FileCache(tmp_path / "cache", Remote())
        for record_id in ("old", "new"):
            store = HeldBackStore(tmp_path / "held")
            store.keep("articles", record("123", held_back=("Permission.pdf",)), cache)
            store.note_receipts({"123": {"record_id": record_id, "record_url": "u", "errors": []}})
            store.write_index()
        assert [r["kcworks_record_id"] for r in index_rows(tmp_path / "held")] == ["new"]

    def test_a_later_run_that_fails_does_not_forget_the_kc_works_record(self, tmp_path):
        cache = FileCache(tmp_path / "cache", Remote())
        first = HeldBackStore(tmp_path / "held")
        first.keep("articles", record("123", held_back=("Permission.pdf",)), cache)
        first.note_receipts({"123": {"record_id": "abc", "record_url": "u", "errors": []}})
        first.write_index()
        for receipts in (None, {"123": {"record_id": None, "record_url": None, "errors": ["x"]}}):
            again = HeldBackStore(tmp_path / "held")
            again.keep("articles", record("123", held_back=("Permission.pdf",)), cache)
            if receipts:
                again.note_receipts(receipts)
            again.write_index()
            row = index_rows(tmp_path / "held")[0]
            assert (row["kcworks_record_id"], row["kcworks_record_url"]) == ("abc", "u")

    def test_a_record_with_nothing_held_back_leaves_no_trace(self, tmp_path):
        store = HeldBackStore(tmp_path / "held")
        store.keep("articles", record("123"), FileCache(tmp_path / "cache", Remote()))
        store.write_index()
        assert index_rows(tmp_path / "held") == []
        assert not (tmp_path / "held" / "articles").exists()

    @pytest.mark.parametrize("key", ["../../escape.pdf", "/abs/escape.pdf", "a/../../escape.pdf"])
    def test_a_name_cannot_put_a_file_outside_the_records_directory(self, tmp_path, key):
        source = BASE + "fac_journ/1/0-Permission.pdf"
        hostile = record("123")
        hostile["files"]["held_back"] = [{"key": key, "size": 6, "source": source}]
        store = HeldBackStore(tmp_path / "held")
        store.keep("articles", hostile, FileCache(tmp_path / "cache", Remote()))
        inside = tmp_path / "held" / "articles" / "123"
        assert [path.read_bytes() for path in inside.iterdir()] == [b"signed"]
        assert not (tmp_path / "escape.pdf").exists()

    def test_a_record_id_cannot_put_files_outside_the_store(self, tmp_path):
        store = HeldBackStore(tmp_path / "held")
        store.keep("../articles", record("../../123", held_back=("Permission.pdf",)),
                   FileCache(tmp_path / "cache", Remote()))
        saved = [path for path in (tmp_path / "held").rglob("Permission.pdf")]
        assert len(saved) == 1
        assert len(list(tmp_path.rglob("Permission.pdf"))) == 1

    @pytest.mark.parametrize("title", ['=HYPERLINK("http://x","y")', "+1", "-1", "@SUM(A1)"])
    def test_a_title_cannot_be_read_as_a_spreadsheet_formula(self, tmp_path, title):
        store = HeldBackStore(tmp_path / "held")
        store.keep("articles", record("123", title, held_back=("Permission.pdf",)),
                   FileCache(tmp_path / "cache", Remote()))
        store.write_index()
        cell = index_rows(tmp_path / "held")[0]["title"]
        assert cell[0] not in "=+-@" and cell.endswith(title)

    def test_such_a_row_is_still_one_row_after_a_second_run(self, tmp_path):
        cache = FileCache(tmp_path / "cache", Remote())
        for _ in range(2):
            store = HeldBackStore(tmp_path / "held")
            store.keep("=articles", record("-5", "=A1", held_back=("Permission.pdf",)), cache)
            store.write_index()
        assert len(index_rows(tmp_path / "held")) == 1


LINK = "https://media.example.org/media/talk/1_abcdefgh"


def media_cache(root, link=LINK, name="Talk.mp4", content=b"video"):
    """A media cache as conversion leaves it: the link's file, and what it is."""
    from bepress_importer.media import FILE, MediaCache, MediaOutcome

    cache = MediaCache(root)
    directory = cache.directory(link)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_bytes(content)
    cache.put(link, MediaOutcome(FILE, name=name, size=len(content), via="yt-dlp (Kaltura)"))
    return cache


class TestMediaFiles:
    """An entry whose source is a link was downloaded at conversion; it is
    sent from the media cache."""

    def offline(self):
        remote = Remote()
        remote.available = False
        return remote

    def test_the_file_downloaded_for_a_link_is_the_one_sent(self, tmp_path):
        cache = FileCache(tmp_path / "cache", self.offline(), media_cache(tmp_path / "media"))
        assert cache.fetch(LINK, 5).read_bytes() == b"video"

    def test_a_link_the_media_cache_does_not_know_fails(self, tmp_path):
        cache = FileCache(tmp_path / "cache", self.offline(), media_cache(tmp_path / "media"))
        with pytest.raises(FileFetchError, match="other.example"):
            cache.fetch("https://other.example/talk", 5)

    def test_a_file_that_has_gone_from_the_media_cache_fails(self, tmp_path):
        media = media_cache(tmp_path / "media")
        (media.directory(LINK) / "Talk.mp4").unlink()
        with pytest.raises(FileFetchError, match="media.example.org"):
            FileCache(tmp_path / "cache", self.offline(), media).fetch(LINK, 5)

    def test_a_file_of_another_size_than_the_record_says_fails(self, tmp_path):
        cache = FileCache(tmp_path / "cache", self.offline(), media_cache(tmp_path / "media"))
        with pytest.raises(FileFetchError, match="media.example.org"):
            cache.fetch(LINK, 9)

    def test_without_a_media_cache_a_link_fails(self, tmp_path):
        with pytest.raises(FileFetchError, match="media.example.org"):
            FileCache(tmp_path / "cache", self.offline()).fetch(LINK, 5)

    def test_archive_files_are_fetched_as_before(self, tmp_path):
        cache = FileCache(tmp_path / "cache", Remote(), media_cache(tmp_path / "media"))
        assert cache.fetch(BASE + "fac_journ/1/Paper.pdf", 11).read_bytes() == b"paper bytes"

    def test_a_record_sends_its_archive_files_and_its_media(self, tmp_path):
        talk = record()
        talk["files"]["entries"]["Talk.mp4"] = {"key": "Talk.mp4", "size": 5, "source": LINK}
        files = batch_files(
            [talk], FileCache(tmp_path / "cache", Remote(), media_cache(tmp_path / "media"))
        )
        assert [(key, path.read_bytes()) for key, path in files] == [
            ("Paper.pdf", b"paper bytes"), ("Talk.mp4", b"video"),
        ]
