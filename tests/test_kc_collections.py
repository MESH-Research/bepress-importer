"""Behavioural tests for finding, creating and linking collections.

The real session runs against a fake KC Works, and the tests assert on what
is left on that server.
"""

import pytest
import requests

from bepress_importer.kc_collections import ensure_collections
from bepress_importer.manifest import CollectionAccess, CollectionSpec
from fake_kcworks import HOST, KEY, FakeKCWorks

PARENT = CollectionSpec(name="BisonWorks", slug="bu-bisonworks")
THESES = CollectionSpec(name="Thesis Collection", slug="bu-theses", parent="bu-bisonworks")
PRESS = CollectionSpec(
    name="BU Press", slug="bu-press", parent="bu-bisonworks",
    access=CollectionAccess(visibility="restricted", files="restricted"),
)
TREE = [PARENT, THESES, PRESS]


@pytest.fixture
def server():
    return FakeKCWorks()


def ensure(server, specs=TREE, key=KEY, **kwargs):
    return ensure_collections(specs, HOST, key, session=server.session(), **kwargs)


def summary(outcomes):
    return [(o.slug, o.state, o.link) for o in outcomes]


class TestNothingExists:
    def test_every_collection_is_created(self, server):
        outcomes = ensure(server)
        assert sorted(server.collections) == ["bu-bisonworks", "bu-press", "bu-theses"]
        assert summary(outcomes) == [
            ("bu-bisonworks", "created", ""),
            ("bu-theses", "created", "linked"),
            ("bu-press", "created", "linked"),
        ]
        assert all(outcome.ok for outcome in outcomes)

    def test_each_has_the_manifests_name(self, server):
        ensure(server)
        assert server.collections["bu-bisonworks"]["title"] == "BisonWorks"
        assert server.collections["bu-press"]["title"] == "BU Press"

    def test_each_has_the_manifests_access(self, server):
        ensure(server)
        assert server.collections["bu-press"]["access"]["visibility"] == "restricted"
        assert server.collections["bu-theses"]["access"] == {
            "visibility": "public", "member_policy": "closed",
            "record_submission_policy": "closed", "review_policy": "closed",
        }

    def test_the_setting_for_the_records_is_not_sent_as_collection_access(self, server):
        ensure(server)
        assert "files" not in server.collections["bu-press"]["access"]

    def test_sub_collections_are_under_their_parent(self, server):
        ensure(server)
        assert server.collections["bu-theses"]["parent"] == "bu-bisonworks"
        assert server.collections["bu-press"]["parent"] == "bu-bisonworks"
        assert server.collections["bu-bisonworks"]["parent"] is None

    def test_the_parent_is_made_to_allow_sub_collections(self, server):
        ensure(server)
        assert server.collections["bu-bisonworks"]["children_allow"] is True
        assert server.collections["bu-theses"]["children_allow"] is False

    def test_outcomes_carry_the_ids_the_server_gave(self, server):
        outcomes = ensure(server)
        assert [o.id for o in outcomes] == [
            "uuid-bu-bisonworks", "uuid-bu-theses", "uuid-bu-press",
        ]

    def test_a_third_level_is_linked_under_the_second(self, server):
        deep = CollectionSpec(name="Honors", slug="bu-honors", parent="bu-theses")
        outcomes = ensure(server, [PARENT, THESES, deep])
        assert server.collections["bu-honors"]["parent"] == "bu-theses"
        assert server.collections["bu-theses"]["children_allow"] is True
        assert summary(outcomes)[-1] == ("bu-honors", "created", "linked")

    def test_a_single_top_level_collection(self, server):
        outcomes = ensure(server, [PARENT])
        assert summary(outcomes) == [("bu-bisonworks", "created", "")]
        assert server.collections["bu-bisonworks"]["children_allow"] is False


class TestEverythingExists:
    @pytest.fixture
    def server(self):
        return (
            FakeKCWorks()
            .add_collection("bu-bisonworks", "BisonWorks", children_allow=True)
            .add_collection("bu-theses", "Thesis Collection", parent="bu-bisonworks")
            .add_collection("bu-press", "BU Press", parent="bu-bisonworks",
                            access={"visibility": "restricted", "member_policy": "closed",
                                    "record_submission_policy": "closed",
                                    "review_policy": "closed"})
        )

    def test_nothing_is_changed(self, server):
        outcomes = ensure(server)
        assert server.writes == []
        assert summary(outcomes) == [
            ("bu-bisonworks", "existing", ""),
            ("bu-theses", "existing", "already-linked"),
            ("bu-press", "existing", "already-linked"),
        ]
        assert all(outcome.ok for outcome in outcomes)

    def test_matching_collections_raise_no_notes(self, server):
        assert [o.notes for o in ensure(server)] == [[], [], []]

    def test_a_different_title_is_left_alone(self, server):
        server.collections["bu-theses"]["title"] = "Theses (old name)"
        ensure(server)
        assert server.collections["bu-theses"]["title"] == "Theses (old name)"
        assert server.writes == []

    def test_different_access_is_left_alone_and_noted(self, server):
        server.collections["bu-press"]["access"]["visibility"] = "public"
        outcomes = ensure(server)
        assert server.collections["bu-press"]["access"]["visibility"] == "public"
        assert server.writes == []
        assert outcomes[2].ok
        assert outcomes[2].notes
        assert outcomes[1].notes == []


class TestSomeExist:
    def test_only_the_missing_ones_are_created(self, server):
        server.add_collection("bu-bisonworks", "Existing Name")
        outcomes = ensure(server)
        assert server.collections["bu-bisonworks"]["title"] == "Existing Name"
        assert summary(outcomes) == [
            ("bu-bisonworks", "existing", ""),
            ("bu-theses", "created", "linked"),
            ("bu-press", "created", "linked"),
        ]
        assert server.collections["bu-bisonworks"]["children_allow"] is True

    def test_an_existing_child_with_no_parent_is_linked(self, server):
        server.add_collection("bu-bisonworks").add_collection("bu-theses")
        outcomes = ensure(server, [PARENT, THESES])
        assert server.collections["bu-theses"]["parent"] == "bu-bisonworks"
        assert summary(outcomes)[1] == ("bu-theses", "existing", "linked")

    def test_an_existing_parents_other_settings_survive_allowing_children(self, server):
        server.add_collection(
            "bu-bisonworks", "Existing Name",
            access={"visibility": "restricted", "member_policy": "open",
                    "record_submission_policy": "open", "review_policy": "members"},
        )
        ensure(server, [PARENT, THESES])
        parent = server.collections["bu-bisonworks"]
        assert parent["title"] == "Existing Name"
        assert parent["access"] == {
            "visibility": "restricted", "member_policy": "open",
            "record_submission_policy": "open", "review_policy": "members",
        }
        assert parent["children_allow"] is True

    def test_a_child_under_another_parent_fails_and_is_left_where_it_is(self, server):
        server.add_collection("elsewhere", children_allow=True)
        server.add_collection("bu-bisonworks").add_collection("bu-theses", parent="elsewhere")
        outcomes = ensure(server, [PARENT, THESES])
        assert server.collections["bu-theses"]["parent"] == "elsewhere"
        assert summary(outcomes)[1] == ("bu-theses", "existing", "failed")
        assert not outcomes[1].ok
        assert "elsewhere" in outcomes[1].message
        assert outcomes[0].ok

    def test_a_link_the_server_does_not_accept_at_once_is_a_request(self, server):
        server.auto_accept = False
        outcomes = ensure(server, [PARENT, THESES])
        assert summary(outcomes)[1] == ("bu-theses", "created", "requested")
        assert outcomes[1].ok
        assert outcomes[1].notes


HONORS = CollectionSpec(name="Honors Theses", slug="bu-honors", parent="bu-theses")


class TestBelowAFailedLink:
    def test_nothing_is_made_below_a_child_that_is_under_another_parent(self, server):
        server.add_collection("elsewhere", children_allow=True)
        server.add_collection("bu-bisonworks").add_collection("bu-theses", parent="elsewhere")
        outcomes = ensure(server, [PARENT, THESES, HONORS])
        assert "bu-honors" not in server.collections
        assert server.collections["bu-theses"]["children_allow"] is False
        assert server.writes == []
        assert not outcomes[2].ok
        assert "bu-theses" in outcomes[2].message

    def test_nothing_is_made_below_a_child_whose_link_is_refused(self, server):
        server.refuse_join = {"bu-theses"}
        outcomes = ensure(server, [PARENT, THESES, HONORS])
        assert not outcomes[1].ok
        assert "bu-honors" not in server.collections
        assert server.collections["bu-theses"]["children_allow"] is False
        assert not outcomes[2].ok

    def test_a_link_waiting_for_acceptance_does_not_stop_what_is_below(self, server):
        server.auto_accept = False
        outcomes = ensure(server, [PARENT, THESES, HONORS])
        assert "bu-honors" in server.collections
        assert outcomes[2].ok


class TestTheLinkIsChecked:
    def test_a_link_the_server_accepts_but_does_not_show_is_not_called_linked(self, server):
        server.accept_without_linking = True
        outcomes = ensure(server, [PARENT, THESES])
        assert server.collections["bu-theses"]["parent"] is None
        assert summary(outcomes)[1] == ("bu-theses", "created", "requested")
        assert outcomes[1].notes

    def test_a_link_that_shows_on_the_server_raises_no_note(self, server):
        outcomes = ensure(server, [PARENT, THESES])
        assert summary(outcomes)[1] == ("bu-theses", "created", "linked")
        assert outcomes[1].notes == []


class TestFailures:
    def test_a_parent_that_cannot_be_created_fails_everything_below_it(self, server):
        server.fail_create = {"bu-bisonworks"}
        outcomes = ensure(server)
        assert server.collections == {}
        assert [o.state for o in outcomes] == ["failed", "failed", "failed"]
        assert not any(o.ok for o in outcomes)
        assert all(o.message for o in outcomes)

    def test_another_tree_still_goes_ahead(self, server):
        server.fail_create = {"bu-bisonworks"}
        other = CollectionSpec(name="Other", slug="other")
        child = CollectionSpec(name="Child", slug="other-child", parent="other")
        outcomes = ensure(server, [*TREE, other, child])
        assert sorted(server.collections) == ["other", "other-child"]
        assert summary(outcomes)[3:] == [("other", "created", ""),
                                         ("other-child", "created", "linked")]

    def test_one_child_failing_leaves_its_sibling_alone(self, server):
        server.fail_create = {"bu-theses"}
        outcomes = ensure(server)
        assert summary(outcomes) == [
            ("bu-bisonworks", "created", ""),
            ("bu-theses", "failed", ""),
            ("bu-press", "created", "linked"),
        ]

    def test_a_collection_the_key_may_not_see_fails_and_is_not_created(self, server):
        server.add_collection("bu-bisonworks")
        server.hidden = {"bu-bisonworks"}
        outcomes = ensure(server, [PARENT])
        assert summary(outcomes) == [("bu-bisonworks", "failed", "")]
        assert server.writes == []
        assert "403" in outcomes[0].message

    def test_a_refused_key_fails_every_collection(self, server):
        outcomes = ensure(server, key="not-the-key")
        assert server.collections == {}
        assert not any(o.ok for o in outcomes)

    def test_a_server_that_cannot_be_reached_fails_every_collection(self, server):
        server.error = requests.ConnectionError("no route to host")
        outcomes = ensure(server)
        assert [o.state for o in outcomes] == ["failed", "failed", "failed"]
        assert "no route to host" in outcomes[0].message

    def test_the_key_is_in_no_message_or_note(self, server):
        server.fail_create = {"bu-theses"}
        server.auto_accept = False
        for outcome in ensure(server):
            assert KEY not in outcome.message
            assert not any(KEY in note for note in outcome.notes)

    def test_what_is_narrated_never_holds_the_key(self, server):
        lines = []
        ensure(server, log=lines.append)
        assert lines
        assert not any(KEY in line for line in lines)


class TestDryRun:
    def test_nothing_is_created_when_nothing_exists(self, server):
        outcomes = ensure(server, dry_run=True)
        assert server.collections == {}
        assert server.writes == []
        assert summary(outcomes) == [
            ("bu-bisonworks", "would-create", ""),
            ("bu-theses", "would-create", "would-link"),
            ("bu-press", "would-create", "would-link"),
        ]
        assert all(outcome.ok for outcome in outcomes)

    def test_existing_collections_are_reported_as_existing(self, server):
        server.add_collection("bu-bisonworks", children_allow=True)
        server.add_collection("bu-theses", parent="bu-bisonworks")
        outcomes = ensure(server, dry_run=True)
        assert server.writes == []
        assert summary(outcomes) == [
            ("bu-bisonworks", "existing", ""),
            ("bu-theses", "existing", "already-linked"),
            ("bu-press", "would-create", "would-link"),
        ]

    def test_an_unlinked_child_would_be_linked(self, server):
        server.add_collection("bu-bisonworks").add_collection("bu-theses")
        outcomes = ensure(server, [PARENT, THESES], dry_run=True)
        assert server.writes == []
        assert server.collections["bu-theses"]["parent"] is None
        assert server.collections["bu-bisonworks"]["children_allow"] is False
        assert summary(outcomes)[1] == ("bu-theses", "existing", "would-link")

    def test_a_child_under_another_parent_is_already_a_failure(self, server):
        server.add_collection("elsewhere", children_allow=True)
        server.add_collection("bu-bisonworks").add_collection("bu-theses", parent="elsewhere")
        outcomes = ensure(server, [PARENT, THESES], dry_run=True)
        assert summary(outcomes)[1] == ("bu-theses", "existing", "failed")

    def test_without_a_key_collections_are_looked_up_anonymously(self, server):
        server.add_collection("bu-bisonworks")
        outcomes = ensure(server, key=None, dry_run=True)
        assert not any("Authorization" in request.headers for request in server.requests)
        assert summary(outcomes)[0] == ("bu-bisonworks", "existing", "")
        assert summary(outcomes)[1] == ("bu-theses", "would-create", "would-link")

    def test_without_a_key_the_outcomes_say_so(self, server):
        outcomes = ensure(server, key=None, dry_run=True)
        assert any(outcome.notes for outcome in outcomes)


class TestTheAddress:
    def test_a_trailing_slash_on_the_server_address_is_tolerated(self, server):
        outcomes = ensure_collections(
            [PARENT], HOST + "/", KEY, session=server.session()
        )
        assert summary(outcomes) == [("bu-bisonworks", "created", "")]
