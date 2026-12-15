"""The record-checking app: reading the data file and keeping sign-offs."""

from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, datetime

import pytest

import testing_app_data as fixtures
from bepress_importer.testing_template.recordcheck.data import (
    DataFile,
    DataFileMissing,
    DataFileUnusable,
    neighbours,
)
from bepress_importer.testing_template.recordcheck.signoffs import (
    Progress,
    SignoffError,
    Signoffs,
    clean_initials,
)

FACULTY = fixtures.FACULTY
THESES = fixtures.THESES
PRESS = fixtures.PRESS


@pytest.fixture
def data(tmp_path) -> DataFile:
    return DataFile(fixtures.small_data_file(tmp_path / "data" / "testing.sqlite3"))


@pytest.fixture
def store(tmp_path) -> Signoffs:
    return Signoffs(tmp_path / "volume" / "signoffs.sqlite3")


def by_key(data: DataFile) -> dict:
    return {record.key: record for record in data.records()}


def changed_data(tmp_path, source_id="7002") -> DataFile:
    """The small file made again after one record's row was corrected."""
    records = fixtures.small_records()
    for record in records:
        if record["source_id"] == source_id:
            record["source"][0]["value"] = record["source"][0]["value"] + " (corrected)"
    return DataFile(
        fixtures.small_data_file(tmp_path / "again" / "testing.sqlite3", records=records)
    )


# --- the data file --------------------------------------------------------------


def test_meta_is_read_as_keys_and_values(data):
    meta = data.meta()

    assert meta["title"] == "Larkspur import check"
    assert meta["server_url"] == fixtures.SERVER
    assert meta["generated_at"] == "2026-11-30T09:15:00+00:00"


def test_collections_come_in_manifest_order_with_their_counts(data):
    collections = data.collections()

    assert [c.slug for c in collections] == [fixtures.PARENT, FACULTY, THESES, PRESS]
    parent, faculty = collections[0], collections[1]
    assert parent.workbook is None and parent.parent_slug is None and parent.sampled == 0
    assert faculty.parent_slug == fixtures.PARENT
    assert faculty.workbook == "faculty.xlsx"
    assert (faculty.rows_read, faculty.rows_kept) == (62, 57)
    assert (faculty.server_records, faculty.matched, faculty.sampled) == (58, 56, 4)


def test_one_collection_is_found_by_its_slug(data):
    assert data.collection(THESES).name == "Theses and dissertations"
    assert data.collection("no-such-collection") is None


def test_records_come_in_reading_order(data):
    records = data.records()

    assert [r.source_id for r in records] == [
        "7001",
        "7002",
        "7003",
        "7004",
        "8001",
        "8002",
        "9001",
    ]
    assert [r.position for r in records] == sorted(r.position for r in records)


def test_records_of_one_collection_only(data):
    records = data.records(THESES)

    assert [r.key for r in records] == [f"{THESES}:8001", f"{THESES}:8002"]
    assert data.records("no-such-collection") == []


def test_a_listed_record_says_where_its_row_is(data):
    record = by_key(data)[fixtures.RICH_KEY]

    assert record.title == "Tidal marsh birds of the northern estuary"
    assert (record.workbook, record.sheet, record.row_number) == ("faculty.xlsx", "Sheet1", 14)
    assert (record.series, record.resource_type_label) == ("fac_journ", "Journal article")
    assert record.server_url == f"{fixtures.SERVER}/records/lty7001-x9k2m"
    assert len(record.fingerprint) == 16


def test_a_record_carries_its_row_and_its_fields(data):
    summary = by_key(data)[fixtures.RICH_KEY]

    record = data.record(summary.id)

    assert record.key == fixtures.RICH_KEY
    assert record.fingerprint == summary.fingerprint
    assert [c["letter"] for c in record.cells][:3] == ["A", "B", "C"]
    assert record.cells[0]["targets"] == [{"pointer": "/metadata/title", "label": "Title"}]
    withheld = next(c for c in record.cells if c["column"] == "author1_email")
    assert withheld["withheld"] is True and withheld["value"] == ""
    steering = next(c for c in record.cells if c["column"] == "publication")
    assert steering["role"] == fixtures.SERIES_ROLE
    assert [f["label"] for f in record.fields][:3] == ["Title", "Record type", "Creators"]
    assert record.fields[2]["values"][0]["url"] == "https://orcid.example/0000-0001"
    assert record.fields[2]["columns"] == ["author1_fname", "author1_lname", "author1_institution"]
    assert [f["kind"] for f in record.files] == ["document", "image", "audio", "video"]
    assert record.files_note == ""
    assert record.files_columns == ("fulltext_url",)


def test_a_record_without_files_columns_has_none(data):
    summary = by_key(data)[f"{THESES}:8001"]

    record = data.record(summary.id)

    assert record.files == ()
    assert record.files_columns == ()
    assert "restricted" in record.files_note


def test_lists_left_out_of_a_record_or_given_as_null_are_read_as_empty(tmp_path):
    data = DataFile(fixtures.sparse_data_file(tmp_path / "sparse" / "testing.sqlite3"))

    record = data.record(1)

    assert [cell["targets"] for cell in record.cells] == [
        [],
        [],
        [{"pointer": "/metadata/publication_date", "label": "/metadata/publication_date"}],
    ]
    assert [(f["label"], f["values"], f["columns"]) for f in record.fields] == [
        ("Title", [], []),
        ("/metadata/publication_date", [{"text": "1999"}], []),
        ("/metadata/subjects", [], ["keywords"]),
    ]
    assert [f["name"] for f in record.files] == ["no-type.bin", "no-size.bin", "bare.bin"]
    assert record.files_columns == ()
    assert record.cells[1]["value"] == "kept by hand"


def test_an_unknown_record_id_gives_nothing(data):
    assert data.record(999) is None


def test_unmatched_rows_and_records_are_listed(data):
    unmatched = data.unmatched()

    assert [u.kind for u in unmatched] == ["row-without-record", "record-without-row"]
    assert (unmatched[0].collection_slug, unmatched[0].row_number) == (FACULTY, 61)
    assert unmatched[0].title == "An essay that never arrived"
    assert unmatched[1].server_url == f"{fixtures.SERVER}/records/zz999-qq111"
    assert unmatched[1].row_number is None


def test_the_data_file_cannot_be_written_through_the_app(data, tmp_path):
    data.records()  # the file is opened and closed again

    with sqlite3.connect(data.path) as conn:
        before = conn.execute("SELECT count(*) FROM records").fetchone()[0]
    assert before == 7
    assert not (tmp_path / "data" / "testing.sqlite3-wal").exists()
    assert not (tmp_path / "data" / "testing.sqlite3-journal").exists()


def test_a_missing_data_file_is_said_to_be_missing_and_is_not_created(tmp_path):
    missing = tmp_path / "nowhere" / "testing.sqlite3"

    with pytest.raises(DataFileMissing) as raised:
        DataFile(missing).meta()

    assert str(missing) in str(raised.value)
    assert not missing.exists()


@pytest.mark.parametrize("how", fixtures.UNUSABLE)
@pytest.mark.parametrize(
    "ask",
    [
        lambda data: data.collections(),
        lambda data: data.collection(FACULTY),
        lambda data: data.records(),
        lambda data: data.record(1),
        lambda data: data.unmatched(),
        lambda data: (data.meta(), data.records()),  # one table may be as expected
    ],
)
def test_a_data_file_that_cannot_be_used_is_said_to_be_unusable(tmp_path, how, ask):
    if fixtures.permissions_are_not_enforced(how):
        pytest.skip("this user reads files whatever their permissions say")
    with (
        fixtures.unusable_data_file(tmp_path / "data" / "testing.sqlite3", how) as path,
        pytest.raises(DataFileUnusable) as raised,
    ):
        ask(DataFile(path))

    assert str(path) in str(raised.value)


def test_a_record_id_too_large_for_the_file_gives_nothing(data):
    assert data.record(99999999999999999999999) is None
    assert data.record(-99999999999999999999999) is None


# --- neighbours -----------------------------------------------------------------


def test_neighbours_are_the_records_before_and_after_in_the_collection(data):
    records = data.records(FACULTY)

    found = neighbours(records, records[1].id, {})

    assert (found.index, found.total) == (2, 4)
    assert found.previous.source_id == "7001"
    assert found.next.source_id == "7003"


def test_the_first_and_last_records_have_one_neighbour_each(data):
    records = data.records(FACULTY)

    first = neighbours(records, records[0].id, {})
    last = neighbours(records, records[-1].id, {})

    assert first.previous is None and first.next.source_id == "7002"
    assert last.next is None and last.previous.source_id == "7003"


def test_next_to_do_skips_records_already_signed(data):
    records = data.records(FACULTY)
    statuses = {records[1].key: "checked", records[2].key: "problem"}

    found = neighbours(records, records[0].id, statuses)

    assert found.next.source_id == "7002"
    assert found.next_todo.source_id == "7004"


def test_next_to_do_starts_again_from_the_top(data):
    records = data.records(FACULTY)
    statuses = {records[1].key: "checked", records[3].key: "checked"}

    found = neighbours(records, records[2].id, statuses)

    assert found.next_todo.source_id == "7001"


def test_a_record_to_be_checked_again_is_one_still_to_do(data):
    records = data.records(FACULTY)
    statuses = {records[1].key: "checked", records[2].key: "recheck"}

    found = neighbours(records, records[0].id, statuses)

    assert found.next_todo.source_id == "7003"


def test_next_to_do_is_nothing_when_all_the_others_are_signed(data):
    records = data.records(FACULTY)
    statuses = {record.key: "checked" for record in records[1:]}

    found = neighbours(records, records[0].id, statuses)

    assert found.next_todo is None


# --- initials -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("typed", "stored"),
    [("mpe", "MPE"), ("  jq ", "JQ"), ("a", "A"), ("Rd2", "RD2"), ("abcdef", "ABCDEF")],
)
def test_initials_are_stored_in_upper_case(typed, stored):
    assert clean_initials(typed) == stored


@pytest.mark.parametrize("typed", ["", "   ", "abcdefg", "m.p.e", "m e", "<b>", "a-b", "a;b"])
def test_initials_that_are_not_one_to_six_letters_or_digits_are_refused(typed):
    with pytest.raises(SignoffError):
        clean_initials(typed)


# --- sign-offs ------------------------------------------------------------------


def test_the_sign_offs_file_and_its_directory_are_made_on_first_use(data, store):
    assert not store.path.parent.exists()

    store.add(data.records()[0], "MPE", "checked")

    assert store.path.is_file()


def test_reading_before_anything_is_signed_gives_everything_to_do(data, store):
    view = store.view(data.records())

    assert view.progress() == Progress(total=7, checked=0, problem=0, todo=7)
    assert view.testers() == []
    assert view.problems() == []
    assert view.rows() == []
    assert view.status(fixtures.RICH_KEY) == "todo"
    assert view.current(fixtures.RICH_KEY) == []


def test_a_sign_off_stores_the_record_and_its_fingerprint(data, store):
    record = by_key(data)[fixtures.RICH_KEY]

    made = store.add(record, "mpe", "checked", "  looks right ")

    assert made.record_key == fixtures.RICH_KEY
    assert made.initials == "MPE"
    assert made.status == "checked"
    assert made.note == "looks right"
    assert made.fingerprint == record.fingerprint
    assert made.in_date is True
    when = datetime.fromisoformat(made.created_at)
    assert when.utcoffset().total_seconds() == 0
    assert abs((datetime.now(UTC) - when).total_seconds()) < 60
    assert store.view(data.records()).current(fixtures.RICH_KEY) == [made]


def test_a_checked_record_is_checked(data, store):
    record = by_key(data)[fixtures.RICH_KEY]

    store.add(record, "MPE", "checked")

    view = store.view(data.records())
    assert view.status(record.key) == "checked"
    assert view.statuses()[record.key] == "checked"
    assert view.statuses()[f"{FACULTY}:7002"] == "todo"


def test_a_problem_needs_a_note(data, store):
    record = data.records()[0]

    with pytest.raises(SignoffError):
        store.add(record, "MPE", "problem")
    with pytest.raises(SignoffError):
        store.add(record, "MPE", "problem", "   ")

    assert store.view(data.records()).rows() == []


def test_bad_initials_and_unknown_statuses_are_refused(data, store):
    record = data.records()[0]

    with pytest.raises(SignoffError):
        store.add(record, "not initials", "checked")
    with pytest.raises(SignoffError):
        store.add(record, "MPE", "approved")
    with pytest.raises(SignoffError):
        store.add(record, "MPE", "todo")

    assert store.view(data.records()).rows() == []


def test_two_testers_on_one_record_are_both_kept(data, store):
    record = by_key(data)[fixtures.RICH_KEY]

    store.add(record, "MPE", "checked")
    store.add(record, "JQ", "checked", "dates agree")

    view = store.view(data.records())
    assert [(s.initials, s.status, s.note) for s in view.current(record.key)] == [
        ("MPE", "checked", ""),
        ("JQ", "checked", "dates agree"),
    ]
    assert view.status(record.key) == "checked"
    assert view.progress().checked == 1


def test_one_problem_outweighs_any_number_of_checks(data, store):
    record = by_key(data)[fixtures.RICH_KEY]

    store.add(record, "MPE", "checked")
    store.add(record, "JQ", "problem", "the date is a year out")
    store.add(record, "RD", "checked")

    view = store.view(data.records())
    assert view.status(record.key) == "problem"
    assert view.progress() == Progress(total=7, checked=0, problem=1, todo=6)


def test_a_change_of_mind_replaces_the_earlier_sign_off(data, store):
    record = by_key(data)[fixtures.RICH_KEY]

    store.add(record, "MPE", "problem", "no abstract")
    store.add(record, "MPE", "checked", "the abstract is there after all")

    view = store.view(data.records())
    assert [(s.status, s.note) for s in view.current(record.key)] == [
        ("checked", "the abstract is there after all")
    ]
    assert view.status(record.key) == "checked"
    assert view.problems() == []
    assert len(view.rows()) == 2


def test_withdrawing_ends_a_testers_sign_off_and_nobody_elses(data, store):
    record = by_key(data)[fixtures.RICH_KEY]
    store.add(record, "MPE", "problem", "wrong journal")
    store.add(record, "JQ", "checked")

    store.add(record, "mpe", "withdrawn")

    view = store.view(data.records())
    assert [s.initials for s in view.current(record.key)] == ["JQ"]
    assert view.status(record.key) == "checked"
    assert [t.initials for t in view.testers()] == ["JQ"]


def test_a_record_with_every_sign_off_withdrawn_is_to_do_again(data, store):
    record = by_key(data)[fixtures.RICH_KEY]
    store.add(record, "MPE", "checked")

    store.add(record, "MPE", "withdrawn")

    view = store.view(data.records())
    assert view.status(record.key) == "todo"
    assert view.progress().todo == 7


def test_signing_again_after_withdrawing_counts_again(data, store):
    record = by_key(data)[fixtures.RICH_KEY]
    store.add(record, "MPE", "checked")
    store.add(record, "MPE", "withdrawn")

    store.add(record, "MPE", "problem", "second thoughts")

    assert store.view(data.records()).status(record.key) == "problem"


def test_progress_is_counted_overall_and_for_each_collection(data, store):
    records = by_key(data)
    store.add(records[f"{FACULTY}:7001"], "MPE", "checked")
    store.add(records[f"{FACULTY}:7002"], "MPE", "problem", "title truncated")
    store.add(records[f"{THESES}:8001"], "JQ", "checked")

    view = store.view(data.records())

    assert view.progress() == Progress(total=7, checked=2, problem=1, todo=4)
    assert view.progress(FACULTY) == Progress(total=4, checked=1, problem=1, todo=2)
    assert view.progress(THESES) == Progress(total=2, checked=1, problem=0, todo=1)
    assert view.progress(PRESS) == Progress(total=1, checked=0, problem=0, todo=1)
    assert view.progress(fixtures.PARENT) == Progress(total=0, checked=0, problem=0, todo=0)


def test_each_testers_standing_sign_offs_are_counted(data, store):
    records = by_key(data)
    store.add(records[f"{FACULTY}:7001"], "MPE", "checked")
    store.add(records[f"{FACULTY}:7002"], "MPE", "problem", "title truncated")
    store.add(records[f"{FACULTY}:7003"], "MPE", "checked")
    store.add(records[f"{FACULTY}:7003"], "MPE", "withdrawn")
    store.add(records[f"{FACULTY}:7001"], "JQ", "checked")
    store.add(records[f"{THESES}:8001"], "JQ", "checked")

    testers = store.view(data.records()).testers()

    assert [(t.initials, t.checked, t.problem) for t in testers] == [("JQ", 2, 0), ("MPE", 1, 1)]


def test_the_problem_list_names_the_record_the_tester_and_the_note(data, store):
    records = by_key(data)
    store.add(records[f"{THESES}:8002"], "JQ", "problem", "advisor missing")
    store.add(records[f"{FACULTY}:7002"], "MPE", "problem", "title truncated")
    store.add(records[f"{FACULTY}:7002"], "RD", "problem", "and the year is wrong")
    store.add(records[f"{FACULTY}:7001"], "RD", "checked")

    problems = store.view(data.records()).problems()

    assert [(record.key, signoff.initials, signoff.note) for record, signoff in problems] == [
        (f"{FACULTY}:7002", "MPE", "title truncated"),
        (f"{FACULTY}:7002", "RD", "and the year is wrong"),
        (f"{THESES}:8002", "JQ", "advisor missing"),
    ]


def test_every_action_is_kept_for_the_export(data, store):
    record = by_key(data)[fixtures.RICH_KEY]
    store.add(record, "MPE", "problem", "no abstract")
    store.add(record, "MPE", "checked")
    store.add(record, "MPE", "withdrawn")

    rows = store.view(data.records()).rows()

    assert [signoff.status for signoff, _ in rows] == ["problem", "checked", "withdrawn"]
    assert all(found.key == record.key for _, found in rows)
    assert [signoff.id for signoff, _ in rows] == sorted(signoff.id for signoff, _ in rows)


# --- sign-offs for records that have changed or gone ----------------------------------


def test_a_problem_reported_on_an_earlier_version_still_stands_and_is_marked(
    data, store, tmp_path
):
    records = by_key(data)
    store.add(records[f"{FACULTY}:7002"], "MPE", "problem", "title truncated")
    store.add(records[f"{FACULTY}:7001"], "MPE", "checked")

    again = changed_data(tmp_path, "7002")
    view = store.view(again.records())

    [stale] = view.current(f"{FACULTY}:7002")
    assert (stale.initials, stale.status, stale.note) == ("MPE", "problem", "title truncated")
    assert stale.in_date is False
    assert view.status(f"{FACULTY}:7002") == "problem"
    assert [(found.key, signoff.note) for found, signoff in view.problems()] == [
        (f"{FACULTY}:7002", "title truncated")
    ]
    assert view.progress() == Progress(total=7, checked=1, problem=1, todo=5)
    assert [(t.initials, t.checked, t.problem) for t in view.testers()] == [("MPE", 1, 1)]


def test_a_checked_record_is_to_be_checked_again_when_it_changes(data, store, tmp_path):
    store.add(by_key(data)[f"{FACULTY}:7002"], "MPE", "checked", "all in order")

    view = store.view(changed_data(tmp_path, "7002").records())

    assert view.status(f"{FACULTY}:7002") == "recheck"
    assert view.statuses()[f"{FACULTY}:7002"] == "recheck"
    [cancelled] = view.current(f"{FACULTY}:7002")  # still there to be read
    assert (cancelled.initials, cancelled.status, cancelled.note, cancelled.in_date) == (
        "MPE", "checked", "all in order", False,
    )
    assert view.progress() == Progress(total=7, checked=0, problem=0, todo=6, recheck=1)
    assert view.progress(FACULTY) == Progress(total=4, checked=0, problem=0, todo=3, recheck=1)
    assert view.testers() == []


def test_a_record_checked_again_by_someone_else_is_checked(data, store, tmp_path):
    store.add(by_key(data)[f"{FACULTY}:7002"], "MPE", "checked")
    again = changed_data(tmp_path, "7002")
    store.add(by_key(again)[f"{FACULTY}:7002"], "JQ", "checked")

    view = store.view(again.records())

    assert view.status(f"{FACULTY}:7002") == "checked"
    assert view.progress() == Progress(total=7, checked=1, problem=0, todo=6)
    assert [(t.initials, t.checked, t.problem) for t in view.testers()] == [("JQ", 1, 0)]


def test_a_problem_outweighs_a_check_that_has_been_cancelled(data, store, tmp_path):
    record = by_key(data)[f"{FACULTY}:7002"]
    store.add(record, "MPE", "checked")
    store.add(record, "JQ", "problem", "title truncated")

    view = store.view(changed_data(tmp_path, "7002").records())

    assert view.status(f"{FACULTY}:7002") == "problem"
    assert view.progress() == Progress(total=7, checked=0, problem=1, todo=6)


def test_only_records_signed_before_they_changed_are_marked_as_changed(
    data, store, tmp_path
):
    records = by_key(data)
    store.add(records[f"{FACULTY}:7002"], "MPE", "problem", "title truncated")
    store.add(records[f"{FACULTY}:7001"], "MPE", "checked")

    view = store.view(changed_data(tmp_path, "7002").records())

    assert view.changed(f"{FACULTY}:7002") is True
    assert view.changed(f"{FACULTY}:7001") is False  # signed, and the same as it was
    assert view.changed(f"{FACULTY}:7003") is False  # never signed


def test_a_withdrawn_sign_off_does_not_mark_a_record_as_changed(data, store, tmp_path):
    record = by_key(data)[f"{FACULTY}:7002"]
    store.add(record, "MPE", "problem", "title truncated")
    store.add(record, "MPE", "withdrawn")

    view = store.view(changed_data(tmp_path, "7002").records())

    assert view.changed(f"{FACULTY}:7002") is False
    assert view.status(f"{FACULTY}:7002") == "todo"
    assert view.progress() == Progress(total=7, checked=0, problem=0, todo=7)


def test_a_record_that_has_not_changed_keeps_its_sign_offs(data, store, tmp_path):
    records = by_key(data)
    store.add(records[f"{FACULTY}:7001"], "MPE", "checked")

    view = store.view(changed_data(tmp_path, "7002").records())

    [kept] = view.current(f"{FACULTY}:7001")
    assert kept.in_date is True
    assert view.status(f"{FACULTY}:7001") == "checked"


def test_signing_the_new_version_replaces_the_out_of_date_sign_off(data, store, tmp_path):
    store.add(by_key(data)[f"{FACULTY}:7002"], "MPE", "problem", "title truncated")
    again = changed_data(tmp_path, "7002")

    store.add(by_key(again)[f"{FACULTY}:7002"], "MPE", "checked", "fixed")

    view = store.view(again.records())
    [current] = view.current(f"{FACULTY}:7002")
    assert (current.status, current.in_date) == ("checked", True)
    assert view.status(f"{FACULTY}:7002") == "checked"
    assert view.changed(f"{FACULTY}:7002") is False
    assert view.progress() == Progress(total=7, checked=1, problem=0, todo=6)


def test_an_out_of_date_sign_off_beside_a_new_one_from_someone_else(data, store, tmp_path):
    store.add(by_key(data)[f"{FACULTY}:7002"], "MPE", "problem", "title truncated")
    again = changed_data(tmp_path, "7002")
    store.add(by_key(again)[f"{FACULTY}:7002"], "JQ", "checked")

    view = store.view(again.records())

    assert [(s.initials, s.in_date) for s in view.current(f"{FACULTY}:7002")] == [
        ("MPE", False),
        ("JQ", True),
    ]
    # the problem stands until the tester who reported it signs again
    assert view.status(f"{FACULTY}:7002") == "problem"
    assert view.progress(FACULTY) == Progress(total=4, checked=0, problem=1, todo=3)


def test_the_export_says_which_actions_are_out_of_date(data, store, tmp_path):
    records = by_key(data)
    store.add(records[f"{FACULTY}:7002"], "MPE", "problem", "title truncated")
    store.add(records[f"{FACULTY}:7001"], "MPE", "checked")

    rows = store.view(changed_data(tmp_path, "7002").records()).rows()

    assert [(found.key, signoff.in_date) for signoff, found in rows] == [
        (f"{FACULTY}:7002", False),
        (f"{FACULTY}:7001", True),
    ]


def test_only_a_testers_latest_action_on_a_record_counts(data, store):
    records = by_key(data)
    store.add(records[fixtures.RICH_KEY], "MPE", "checked")
    store.add(records[fixtures.RICH_KEY], "MPE", "problem", "no abstract")
    store.add(records[fixtures.RICH_KEY], "JQ", "checked")
    store.add(records[f"{FACULTY}:7002"], "MPE", "checked")

    view = store.view(data.records())

    assert [(s.initials, s.status, view.counts(s)) for s, _ in view.rows()] == [
        ("MPE", "checked", False),
        ("MPE", "problem", True),
        ("JQ", "checked", True),
        ("MPE", "checked", True),
    ]


def test_nothing_counts_once_a_sign_off_is_withdrawn(data, store):
    record = by_key(data)[fixtures.RICH_KEY]
    store.add(record, "MPE", "checked")
    store.add(record, "MPE", "withdrawn")

    view = store.view(data.records())

    assert [view.counts(s) for s, _ in view.rows()] == [False, False]


def test_a_check_on_an_earlier_version_or_on_a_record_that_has_gone_does_not_count(
    data, store, tmp_path
):
    records = by_key(data)
    store.add(records[f"{FACULTY}:7002"], "MPE", "checked")
    store.add(records[f"{FACULTY}:7003"], "MPE", "checked")
    store.add(records[f"{PRESS}:9001"], "MPE", "checked")
    remade = [r for r in fixtures.small_records() if r["collection_slug"] != PRESS]
    remade[1]["source"][0]["value"] = "Lichens on slate roofs and walls"
    again = DataFile(
        fixtures.small_data_file(tmp_path / "again" / "testing.sqlite3", records=remade)
    )

    view = store.view(again.records())

    assert [(s.record_key, view.counts(s)) for s, _ in view.rows()] == [
        (f"{FACULTY}:7002", False),
        (f"{FACULTY}:7003", True),
        (f"{PRESS}:9001", False),
    ]


def test_a_problem_reported_on_an_earlier_version_counts(data, store, tmp_path):
    store.add(by_key(data)[f"{FACULTY}:7002"], "MPE", "problem", "title truncated")

    view = store.view(changed_data(tmp_path, "7002").records())

    assert [view.counts(s) for s, _ in view.rows()] == [True]


def test_sign_offs_for_records_no_longer_in_the_data_file_are_kept_and_ignored(
    data, store, tmp_path
):
    records = by_key(data)
    store.add(records[f"{PRESS}:9001"], "MPE", "problem", "wrong press")
    store.add(records[f"{PRESS}:9001"], "JQ", "checked")
    store.add(records[f"{FACULTY}:7001"], "JQ", "checked")

    fewer = [r for r in fixtures.small_records() if r["collection_slug"] != PRESS]
    again = DataFile(
        fixtures.small_data_file(tmp_path / "fewer" / "testing.sqlite3", records=fewer)
    )
    view = store.view(again.records())

    assert view.progress() == Progress(total=6, checked=1, problem=0, todo=5)
    assert view.progress(PRESS) == Progress(total=0, checked=0, problem=0, todo=0)
    assert view.problems() == []
    assert [(t.initials, t.checked, t.problem) for t in view.testers()] == [("JQ", 1, 0)]
    assert f"{PRESS}:9001" not in view.statuses()
    rows = view.rows()
    assert [(signoff.record_key, found is None) for signoff, found in rows] == [
        (f"{PRESS}:9001", True),
        (f"{PRESS}:9001", True),
        (f"{FACULTY}:7001", False),
    ]
    assert [signoff.in_date for signoff, _ in rows] == [False, False, True]


# --- the file itself -------------------------------------------------------------


# --- setting aside another tester's sign-off ------------------------------------------


def set_aside_rows(store: Signoffs) -> list[tuple]:
    with sqlite3.connect(store.path) as conn:
        return conn.execute(
            "SELECT signoff_id, initials, note FROM set_aside ORDER BY id"
        ).fetchall()


def test_a_resolved_problem_no_longer_outweighs_a_check(data, store):
    record = by_key(data)[fixtures.RICH_KEY]
    problem = store.add(record, "IS", "problem", "wrong date")
    store.add(record, "MPE", "checked")

    store.set_aside(record, problem.id, "MPE", "date corrected")

    view = store.view(data.records())
    assert view.status(record.key) == "checked"
    assert view.statuses()[record.key] == "checked"
    assert view.problems() == []
    assert view.progress() == Progress(total=7, checked=1, problem=0, todo=6)
    assert [(t.initials, t.checked, t.problem) for t in view.testers()] == [("MPE", 1, 0)]


def test_a_sign_off_set_aside_is_still_shown_with_who_did_it(data, store):
    record = by_key(data)[fixtures.RICH_KEY]
    problem = store.add(record, "IS", "problem", "wrong date")
    before = datetime.now(UTC).replace(microsecond=0)

    made = store.set_aside(record, problem.id, "mpe", "  date corrected ")

    [shown] = store.view(data.records()).current(record.key)
    assert (shown.initials, shown.status, shown.note) == ("IS", "problem", "wrong date")
    assert shown.aside == made
    assert (shown.aside.initials, shown.aside.note) == ("MPE", "date corrected")
    when = datetime.fromisoformat(shown.aside.created_at)
    assert when.tzinfo is not None
    assert when >= before


def test_a_record_whose_only_sign_off_is_set_aside_is_to_do(data, store):
    record = by_key(data)[fixtures.RICH_KEY]
    problem = store.add(record, "IS", "problem", "wrong date")

    store.set_aside(record, problem.id, "MPE")

    view = store.view(data.records())
    assert view.status(record.key) == "todo"
    assert view.progress() == Progress(total=7, checked=0, problem=0, todo=7)


def test_anothers_check_can_be_removed(data, store):
    record = by_key(data)[fixtures.RICH_KEY]
    check = store.add(record, "IS", "checked")

    store.set_aside(record, check.id, "MPE", "checked against the wrong row")

    view = store.view(data.records())
    assert view.status(record.key) == "todo"
    assert view.testers() == []
    assert [s.aside.initials for s in view.current(record.key)] == ["MPE"]


def test_it_stays_set_aside_when_the_record_changes(data, store, tmp_path):
    record = by_key(data)[f"{FACULTY}:7002"]
    problem = store.add(record, "IS", "problem", "title truncated")
    store.add(record, "MPE", "checked")
    store.set_aside(record, problem.id, "MPE")

    view = store.view(changed_data(tmp_path, "7002").records())

    assert view.status(record.key) == "recheck"
    assert view.problems() == []
    assert view.progress(FACULTY) == Progress(total=4, checked=0, problem=0, todo=3, recheck=1)


def test_a_record_whose_only_out_of_date_sign_off_is_set_aside_is_not_marked_changed(
    data, store, tmp_path
):
    record = by_key(data)[f"{FACULTY}:7002"]
    problem = store.add(record, "IS", "problem", "title truncated")
    store.set_aside(record, problem.id, "MPE")

    view = store.view(changed_data(tmp_path, "7002").records())

    assert view.changed(record.key) is False
    assert view.status(record.key) == "todo"


def test_the_tester_can_sign_again_and_that_counts(data, store):
    record = by_key(data)[fixtures.RICH_KEY]
    problem = store.add(record, "IS", "problem", "wrong date")
    store.set_aside(record, problem.id, "MPE")

    store.add(record, "IS", "problem", "still wrong")

    view = store.view(data.records())
    assert view.status(record.key) == "problem"
    [standing] = view.current(record.key)
    assert (standing.note, standing.aside) == ("still wrong", None)
    assert [signoff.note for _, signoff in view.problems()] == ["still wrong"]


def test_a_sign_off_is_set_aside_once(data, store):
    record = by_key(data)[fixtures.RICH_KEY]
    problem = store.add(record, "IS", "problem", "wrong date")
    store.set_aside(record, problem.id, "MPE", "date corrected")

    with pytest.raises(SignoffError):
        store.set_aside(record, problem.id, "JQ", "me too")

    assert set_aside_rows(store) == [(problem.id, "MPE", "date corrected")]
    [shown] = store.view(data.records()).current(record.key)
    assert shown.aside.initials == "MPE"


@pytest.mark.parametrize("which", ["another record's", "replaced", "withdrawn", "unknown"])
def test_only_a_standing_sign_off_of_that_record_can_be_set_aside(data, store, which):
    records = by_key(data)
    record = records[fixtures.RICH_KEY]
    other = store.add(records[f"{FACULTY}:7002"], "IS", "problem", "title truncated")
    first = store.add(record, "IS", "problem", "wrong date")
    if which == "replaced":
        store.add(record, "IS", "problem", "wrong date and wrong journal")
    if which == "withdrawn":
        store.add(record, "IS", "withdrawn")
    signoff_id = {"another record's": other.id, "unknown": 9999}.get(which, first.id)

    with pytest.raises(SignoffError):
        store.set_aside(record, signoff_id, "MPE")

    assert set_aside_rows(store) == []


def test_a_testers_own_sign_off_is_not_set_aside(data, store):
    record = by_key(data)[fixtures.RICH_KEY]
    problem = store.add(record, "IS", "problem", "wrong date")

    with pytest.raises(SignoffError):
        store.set_aside(record, problem.id, "is")

    assert set_aside_rows(store) == []
    assert store.view(data.records()).status(record.key) == "problem"


@pytest.mark.parametrize("typed", ["", "toolong7", "m-e"])
def test_bad_initials_are_refused_when_setting_aside(data, store, typed):
    record = by_key(data)[fixtures.RICH_KEY]
    problem = store.add(record, "IS", "problem", "wrong date")

    with pytest.raises(SignoffError):
        store.set_aside(record, problem.id, typed)

    assert set_aside_rows(store) == []


def test_a_sign_offs_file_from_before_gains_the_table(data, tmp_path):
    record = by_key(data)[fixtures.RICH_KEY]
    path = tmp_path / "volume" / "signoffs.sqlite3"
    path.parent.mkdir()
    with sqlite3.connect(path) as conn:  # the file as the app made it before
        conn.executescript(
            "CREATE TABLE signoffs (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "record_key TEXT NOT NULL, initials TEXT NOT NULL, status TEXT NOT NULL "
            "CHECK (status IN ('checked', 'problem', 'withdrawn')), "
            "note TEXT NOT NULL DEFAULT '', fingerprint TEXT NOT NULL, "
            "created_at TEXT NOT NULL);"
        )
        conn.execute(
            "INSERT INTO signoffs (record_key, initials, status, note, fingerprint, created_at)"
            " VALUES (?, 'IS', 'problem', 'wrong date', ?, '2026-12-08T09:00:00+00:00')",
            (record.key, record.fingerprint),
        )
    store = Signoffs(path)

    [problem] = store.view(data.records()).current(record.key)
    assert (problem.initials, problem.note, problem.in_date, problem.aside) == (
        "IS", "wrong date", True, None,
    )
    store.set_aside(record, problem.id, "MPE")
    assert store.view(data.records()).status(record.key) == "todo"


def test_nothing_is_changed_by_setting_aside(data, store):
    record = by_key(data)[fixtures.RICH_KEY]
    problem = store.add(record, "IS", "problem", "wrong date")
    store.add(record, "MPE", "checked")
    with sqlite3.connect(store.path) as conn:
        before = conn.execute("SELECT * FROM signoffs ORDER BY id").fetchall()

    store.set_aside(record, problem.id, "MPE")

    with sqlite3.connect(store.path) as conn:
        assert conn.execute("SELECT * FROM signoffs ORDER BY id").fetchall() == before


def test_the_export_rows_carry_who_set_them_aside(data, store):
    record = by_key(data)[fixtures.RICH_KEY]
    store.add(record, "IS", "checked")
    problem = store.add(record, "IS", "problem", "wrong date")
    store.add(record, "MPE", "checked")
    store.set_aside(record, problem.id, "MPE", "date corrected")

    view = store.view(data.records())

    assert [
        (signoff.initials, signoff.status, signoff.aside and signoff.aside.initials)
        for signoff, _ in view.rows()
    ] == [("IS", "checked", None), ("IS", "problem", "MPE"), ("MPE", "checked", None)]
    assert [view.counts(signoff) for signoff, _ in view.rows()] == [False, False, True]


def test_two_testers_setting_the_same_sign_off_aside_at_once_leave_one_row(data, store):
    record = by_key(data)[fixtures.RICH_KEY]
    problem = store.add(record, "IS", "problem", "wrong date")
    start = threading.Barrier(8)
    refused = []

    def press(number: int) -> None:
        start.wait()
        try:
            store.set_aside(record, problem.id, f"T{number}")
        except SignoffError:
            refused.append(number)

    threads = [threading.Thread(target=press, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(set_aside_rows(store)) == 1
    assert len(refused) == 7


# --- the sign-offs file ---------------------------------------------------------------


def test_sign_offs_survive_the_store_being_opened_again(data, store):
    record = by_key(data)[fixtures.RICH_KEY]
    store.add(record, "MPE", "checked")

    reopened = Signoffs(store.path)

    assert reopened.view(data.records()).status(record.key) == "checked"


def test_actions_are_appended_and_none_is_changed(data, store):
    record = by_key(data)[fixtures.RICH_KEY]
    store.add(record, "MPE", "problem", "no abstract")
    store.add(record, "MPE", "checked")

    with sqlite3.connect(store.path) as conn:
        rows = conn.execute("SELECT initials, status, note FROM signoffs ORDER BY id").fetchall()

    assert rows == [("MPE", "problem", "no abstract"), ("MPE", "checked", "")]


def test_someone_reading_the_sign_offs_does_not_keep_a_tester_from_signing(data, store):
    first, second = data.records()[:2]
    store.add(first, "MPE", "checked")
    # A reader part-way through the file: a long export, or a copy being taken.
    reader = sqlite3.connect(store.path, isolation_level=None)
    try:
        reader.execute("BEGIN")
        before = reader.execute("SELECT record_key FROM signoffs ORDER BY id").fetchall()

        store.add(second, "JQ", "checked")

        during = reader.execute("SELECT record_key FROM signoffs ORDER BY id").fetchall()
        reader.execute("COMMIT")
        after = reader.execute("SELECT record_key FROM signoffs ORDER BY id").fetchall()
    finally:
        reader.close()

    assert before == during == [(first.key,)]  # what the reader sees does not shift under it
    assert after == [(first.key,), (second.key,)]
    assert store.view(data.records()).status(second.key) == "checked"


def test_several_threads_can_sign_at_once(data, store):
    records = data.records()
    failures = []

    def sign(number: int) -> None:
        try:
            for record in records:
                store.add(record, f"T{number}", "checked")
        except Exception as error:  # noqa: BLE001 - the test reports whatever went wrong
            failures.append(error)

    threads = [threading.Thread(target=sign, args=(number,)) for number in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert failures == []
    view = store.view(records)
    assert len(view.rows()) == 8 * len(records)
    assert view.progress() == Progress(total=7, checked=7, problem=0, todo=0)
    assert len(view.testers()) == 8
