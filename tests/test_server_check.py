"""Behavioural tests for looking records up on the server by their import-recid."""

from datetime import UTC, datetime

import pytest
import requests

from bepress_importer.server_check import LookupFailed, find_records
from fake_kcworks import HOST, KEY, FakeKCWorks


@pytest.fixture
def server():
    return FakeKCWorks().add_collection("coll")


def find(server, recids, key=KEY, collection="coll"):
    return find_records(recids, HOST, collection, key, session=server.session())


class TestFindingRecords:
    def test_a_record_on_the_server_is_found_with_its_id_and_address(self, server):
        server.add_record("coll", "101")
        found = find(server, ["101"])
        assert found["101"].record_id == "kc-101"
        assert found["101"].record_url == f"{HOST}/records/kc-101"

    def test_it_says_when_the_server_last_changed_it(self, server):
        server.add_record("coll", "101", updated="2026-12-01T15:45:47.592115+00:00")
        assert find(server, ["101"])["101"].updated == datetime(
            2026, 12, 1, 15, 45, 47, 592115, tzinfo=UTC)

    def test_it_says_what_files_the_record_has(self, server):
        server.add_record("coll", "101", files=[10, 32])
        found = find(server, ["101"])["101"]
        assert (found.files, found.file_bytes) == (2, 42)

    def test_a_record_that_is_not_there_is_not_in_the_answer(self, server):
        server.add_record("coll", "101")
        assert set(find(server, ["101", "202"])) == {"101"}

    def test_nothing_asked_for_is_nothing_found(self, server):
        assert find(server, []) == {}

    def test_the_same_value_under_another_scheme_is_not_the_record(self, server):
        server.add_record("coll", "101", scheme="isbn")
        assert find(server, ["101"]) == {}

    def test_a_record_with_that_id_in_another_collection_is_not_the_record(self, server):
        server.add_collection("other").add_record("other", "101")
        assert find(server, ["101"]) == {}

    def test_of_the_same_id_in_two_collections_the_one_asked_about_is_given(self, server):
        server.add_collection("other")
        server.add_record("other", "101", updated="2026-12-01T00:00:00+00:00")
        server.add_record("coll", "101", updated="2026-11-01T00:00:00+00:00")
        assert find(server, ["101"])["101"].updated.month == 11
        assert find(server, ["101"], collection="other")["101"].updated.month == 12

    def test_a_collection_that_is_not_there_is_a_failed_lookup(self, server):
        with pytest.raises(LookupFailed):
            find(server, ["101"], collection="nowhere")

    def test_many_records_are_all_found(self, server):
        recids = [str(n) for n in range(1000, 1130)]
        for recid in recids:
            server.add_record("coll", recid)
        assert set(find(server, recids)) == set(recids)

    def test_of_two_records_with_one_id_the_one_changed_last_is_given(self, server):
        server.add_record("coll", "101", updated="2026-11-01T00:00:00+00:00")
        server.add_record("coll", "101", updated="2026-12-01T00:00:00+00:00")
        assert find(server, ["101"])["101"].updated.month == 12

    def test_it_works_without_a_key(self, server):
        server.add_record("coll", "101")
        assert set(find(server, ["101"], key=None)) == {"101"}

    def test_a_search_that_turns_the_key_away_is_made_without_it(self, server):
        server.add_record("coll", "101")
        server.search_refuses_key = True
        assert set(find(server, ["101"])) == {"101"}


class TestAServerThatCannotBeSearched:
    def test_an_error_from_the_server_is_a_failed_lookup(self, server):
        server.search_status = 500
        with pytest.raises(LookupFailed):
            find(server, ["101"])

    def test_a_server_that_cannot_be_reached_is_a_failed_lookup(self, server):
        server.search_error = requests.ConnectionError("no route to host")
        with pytest.raises(LookupFailed):
            find(server, ["101"])

    def test_the_failure_never_holds_the_key(self, server):
        server.search_error = requests.ConnectionError(f"bad header Bearer {KEY}")
        with pytest.raises(LookupFailed) as caught:
            find(server, ["101"])
        assert KEY not in str(caught.value)
