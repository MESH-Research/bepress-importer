"""Behavioural tests for reading every record of a collection from the server."""

from urllib.parse import parse_qs, urlparse

import pytest
import requests

from bepress_importer.testing.server import (
    CollectionRecords,
    ServerReadFailed,
    collection_records,
    record,
)
from fake_kcworks import HOST, KEY, FakeKCWorks


@pytest.fixture
def server():
    return FakeKCWorks().add_collection("coll")


def fill(server, count, slug="coll"):
    """`count` records, each changed at a minute of its own."""
    for number in range(count):
        server.add_record(
            slug, str(1000 + number),
            updated=f"2026-11-{1 + number // 1440:02d}T{number // 60 % 24:02d}:"
                    f"{number % 60:02d}:00+00:00",
        )
    return server


def read(server, key=KEY, slug="coll"):
    return collection_records(HOST, slug, key, session=server.session())


def ids(found):
    return sorted(found["id"] for found in found.records)


def restrict_files(server, kc_id, name="thesis.pdf", size=1234):
    """Make the files of a record on the server restricted, with one file."""
    server.records[kc_id]["access"] = {"record": "public", "files": "restricted"}
    server.records[kc_id]["files"] = {
        "enabled": True, "count": 1, "total_bytes": size,
        "entries": {name: {"key": name, "size": size, "mimetype": "application/pdf"}},
    }


def read_one(server, kc_id, key=KEY):
    return record(HOST, kc_id, key, session=server.session())


class TestReadingACollection:
    def test_every_record_comes_back_once_across_the_pages(self, server):
        fill(server, 250)
        found = read(server)
        assert isinstance(found, CollectionRecords)
        assert len(found.records) == 250
        assert ids(found) == sorted(server.records)

    def test_the_records_are_as_the_server_gives_them(self, server):
        server.add_record("coll", "101", title="On Bison")
        (record,) = read(server).records
        assert record["metadata"]["title"] == "On Bison"
        assert record["links"]["self_html"] == f"{HOST}/records/kc-101"

    def test_only_the_collection_asked_about_is_read(self, server):
        server.add_collection("other")
        server.add_record("coll", "101")
        server.add_record("other", "202")
        assert ids(read(server)) == ["kc-101"]
        assert ids(read(server, slug="other")) == ["kc-202"]

    def test_an_empty_collection_has_no_records(self, server):
        assert read(server).records == ()

    def test_a_record_repeated_on_the_next_page_is_kept_once(self, server):
        fill(server, 250)
        server.listing_overlap = 7
        found = read(server)
        assert len(found.records) == 250
        assert ids(found) == sorted(server.records)

    def test_nothing_is_sent_but_get_requests(self, server):
        fill(server, 120)
        read(server)
        assert server.requests
        assert server.writes == []

    def test_the_records_come_oldest_first(self, server):
        fill(server, 250)
        found = read(server)
        made = [listed["created"] for listed in found.records]
        assert made == sorted(made)

    def test_a_record_added_during_the_read_moves_no_other_off_its_page(self, server):
        fill(server, 250)
        listing = server._list

        def then_one_arrives(request, collection, page, size):
            answer = listing(request, collection, page, size)
            if "kc-late" not in server.records:
                server.add_record("coll", "late", updated="2026-12-01T00:00:00+00:00")
            return answer

        server._list = then_one_arrives
        found = read(server)
        assert set(ids(found)) >= set(server.records) - {"kc-late"}
        assert len(found.records) == len(set(ids(found)))


class TestTheListingWindow:
    """The server lets a listing reach its first 10,000 records and no further."""

    def asked_for(self, server):
        asked = [parse_qs(urlparse(request.url).query) for request in server.requests]
        return [int(query["page"][0]) * int(query["size"][0]) for query in asked]

    def test_a_collection_that_just_fits_is_read_whole(self, server):
        fill(server, 10_000)
        assert len(read(server).records) == 10_000

    def test_a_larger_collection_is_a_failed_read_that_says_so(self, server):
        fill(server, 10_050)
        with pytest.raises(ServerReadFailed, match="larger than") as failure:
            read(server)
        assert "10,050" in str(failure.value)
        assert "coll" in str(failure.value)

    def test_nothing_past_the_window_is_asked_for(self, server):
        fill(server, 10_050)
        with pytest.raises(ServerReadFailed):
            read(server)
        assert max(self.asked_for(server)) <= 10_000

    def test_pages_that_run_out_of_window_short_of_the_total_are_a_failed_read(self, server):
        fill(server, 10_000)
        server.listing_overlap = 1
        with pytest.raises(ServerReadFailed, match="10,000"):
            read(server)
        assert max(self.asked_for(server)) <= 10_000


class TestTheKey:
    def test_with_a_key_the_read_is_made_with_it(self, server):
        fill(server, 120)
        found = read(server)
        assert found.with_key is True
        assert all(
            request.headers.get("Authorization") == f"Bearer {KEY}"
            for request in server.requests
        )

    def test_with_a_key_restricted_records_are_read_too(self, server):
        server.add_record("coll", "101").add_record("coll", "102")
        server.restricted = {"kc-102"}
        assert ids(read(server)) == ["kc-101", "kc-102"]

    def test_without_a_key_only_public_records_are_read(self, server):
        server.add_record("coll", "101").add_record("coll", "102")
        server.restricted = {"kc-102"}
        found = read(server, key=None)
        assert found.with_key is False
        assert ids(found) == ["kc-101"]
        assert all("Authorization" not in request.headers for request in server.requests)

    def test_a_key_the_server_refuses_for_reading_is_left_out(self, server):
        fill(server, 120)
        server.restricted = {"kc-1003"}
        server.search_refuses_key = True
        found = read(server)
        assert found.with_key is False
        assert len(found.records) == 119
        assert "kc-1003" not in ids(found)


class TestFailures:
    def test_a_server_error_is_a_failed_read(self, server):
        fill(server, 3)
        server.search_status = 500
        with pytest.raises(ServerReadFailed, match="500"):
            read(server)

    @pytest.mark.parametrize("status", [401, 403])
    def test_a_refusal_without_a_key_says_a_key_that_may_see_it_is_needed(
        self, server, status
    ):
        server.search_status = status
        with pytest.raises(ServerReadFailed, match=str(status)) as failure:
            read(server, key=None)
        assert "without a key that may see it" in str(failure.value)
        assert "refused the API key" not in str(failure.value)

    def test_a_refusal_with_and_without_the_key_says_the_key_was_refused_too(self, server):
        server.search_status = 403
        with pytest.raises(ServerReadFailed, match="403") as failure:
            read(server)
        assert "without a key that may see it" in str(failure.value)
        assert "refused the API key" in str(failure.value)
        assert KEY not in str(failure.value)

    def test_another_failure_does_not_speak_of_a_key(self, server):
        server.search_status = 500
        with pytest.raises(ServerReadFailed) as failure:
            read(server)
        assert "key" not in str(failure.value)

    def test_a_server_that_cannot_be_reached_is_a_failed_read(self, server):
        server.search_error = requests.ConnectionError("no route to host")
        with pytest.raises(ServerReadFailed, match="no route to host"):
            read(server)

    def test_the_key_is_never_in_the_message(self, server):
        server.search_error = requests.ConnectionError(f"bad header Bearer {KEY}")
        with pytest.raises(ServerReadFailed) as failure:
            read(server)
        assert KEY not in str(failure.value)

    @pytest.mark.parametrize("refuses_key", [False, True])
    def test_nothing_that_could_hold_the_key_rides_along_with_the_failure(
        self, server, refuses_key
    ):
        failure = requests.ConnectionError(f"bad header Bearer {KEY}")
        if refuses_key:  # the read without the key is the one that fails
            def refuse_then_fail(request, slug_or_id):
                if request.headers.get("Authorization"):
                    return 403, {"status": 403, "message": "Permission denied."}
                raise failure

            server._search = refuse_then_fail
        else:
            server.search_error = failure
        with pytest.raises(ServerReadFailed) as raised:
            read(server)
        assert raised.value.__cause__ is None
        assert KEY not in repr(raised.value)
        assert KEY not in repr(raised.value.__context__)

    def test_an_answer_that_is_not_json_brings_nothing_along_either(self):
        class Maintenance(FakeKCWorks):
            def _search(self, request, slug_or_id):
                return 200, "<html><body>Back soon.</body></html>"

        with pytest.raises(ServerReadFailed) as raised:
            read(Maintenance().add_collection("coll"))
        assert raised.value.__cause__ is None
        assert raised.value.__context__ is None

    def test_pages_that_never_reach_the_reported_total_are_a_failed_read(self, server):
        fill(server, 250)
        server.unlisted = {"kc-1100", "kc-1200"}
        with pytest.raises(ServerReadFailed, match="250") as failure:
            read(server)
        assert "248" in str(failure.value)

    def test_a_collection_the_server_does_not_have_is_a_failed_read(self, server):
        with pytest.raises(ServerReadFailed, match="nowhere"):
            read(server, slug="nowhere")

    def test_a_failure_names_the_collection(self, server):
        server.search_status = 502
        with pytest.raises(ServerReadFailed, match="coll"):
            read(server)

    def test_an_answer_that_is_not_a_list_of_records_is_a_failed_read(self):
        class Maintenance(FakeKCWorks):
            def _search(self, request, slug_or_id):
                return 200, "<html><body>Back soon.</body></html>"

        server = Maintenance().add_collection("coll")
        with pytest.raises(ServerReadFailed, match="coll"):
            read(server)


class TestReadingOneRecord:
    @pytest.fixture
    def server(self, server):
        server.add_record("coll", "101", title="On Bison")
        restrict_files(server, "kc-101")
        return server

    def test_the_listing_leaves_restricted_files_out_even_for_the_key(self, server):
        (listed,) = read(server).records
        assert listed["files"] == {"enabled": True}

    def test_with_the_key_the_record_comes_with_its_files(self, server):
        found = read_one(server, "kc-101")
        assert found["id"] == "kc-101"
        assert found["metadata"]["title"] == "On Bison"
        assert found["files"]["count"] == 1
        assert found["files"]["total_bytes"] == 1234
        assert list(found["files"]["entries"]) == ["thesis.pdf"]

    def test_the_key_is_sent_and_json_asked_for(self, server):
        read_one(server, "kc-101")
        (request,) = server.requests
        assert request.headers["Authorization"] == f"Bearer {KEY}"
        assert request.headers["Accept"] == "application/json"

    def test_without_a_key_the_files_are_not_listed(self, server):
        found = read_one(server, "kc-101", key=None)
        assert found["metadata"]["title"] == "On Bison"
        assert "entries" not in found["files"]
        assert all("Authorization" not in request.headers for request in server.requests)

    def test_a_record_the_server_does_not_have_is_none(self, server):
        assert read_one(server, "kc-nowhere") is None

    def test_a_record_the_reader_may_not_see_is_none(self, server):
        server.restricted = {"kc-101"}
        assert read_one(server, "kc-101", key=None) is None

    @pytest.mark.parametrize("status", [401, 403, 429, 500, 502])
    def test_a_refusal_or_a_failure_of_the_server_is_none(self, server, status):
        server.record_status = status
        assert read_one(server, "kc-101") is None

    @pytest.mark.parametrize("answer", ["<html><body>Back soon.</body></html>", [1, 2]])
    def test_an_answer_that_is_not_a_record_is_none(self, answer):
        class Odd(FakeKCWorks):
            def _record(self, request, kc_id):
                return 200, answer

        assert read_one(Odd().add_collection("coll"), "kc-101") is None

    def test_an_id_with_a_slash_in_it_asks_for_no_other_address(self, server):
        assert read_one(server, "kc-101/../../communities/coll") is None

    def test_a_server_that_cannot_be_reached_is_a_failed_read(self, server):
        server.record_error = requests.ConnectionError("no route to host")
        with pytest.raises(ServerReadFailed, match="no route to host") as failure:
            read_one(server, "kc-101")
        assert "kc-101" in str(failure.value)

    def test_the_key_is_never_in_the_failure(self, server):
        server.record_error = requests.ConnectionError(f"bad header Bearer {KEY}")
        with pytest.raises(ServerReadFailed) as failure:
            read_one(server, "kc-101")
        assert KEY not in str(failure.value)
        assert KEY not in repr(failure.value)
        assert failure.value.__cause__ is None
        assert KEY not in repr(failure.value.__context__)

    def test_nothing_is_sent_but_a_get_request(self, server):
        read_one(server, "kc-101")
        assert server.requests
        assert server.writes == []
