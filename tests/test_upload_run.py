"""Behavioural tests for uploading one record file and accounting for every record."""

import json

import click
import pytest

from bepress_importer import s3, upload_client
from bepress_importer.upload_client import BatchReport, MultipartSession
from bepress_importer.upload_run import record_outcomes, upload_file
from fake_kcworks import HOST, KEY, FakeKCWorks


def a_record(recid, title=None, files=None):
    identifiers = [{"identifier": recid, "scheme": "import-recid"}] if recid else []
    return {
        "metadata": {"title": title or f"Record {recid}", "identifiers": identifiers},
        "files": files or {"enabled": False},
    }


def receipt(recid, errors=()):
    ok = not errors
    return {
        "record_id": f"kc-{recid}" if ok else None,
        "record_url": f"{HOST}/records/kc-{recid}" if ok else None,
        "errors": list(errors),
    }


TITLE_MISSING = [{"field": "metadata.title", "message": "Required field missing."}]


def states(outcomes):
    return [(o.import_recid, o.state) for o in outcomes]


class TestRecordOutcomes:
    def test_an_accepted_batch_imports_every_record(self):
        records = [a_record("1"), a_record("2")]
        outcomes = record_outcomes(
            records, [BatchReport(1, 1, 1, 2, 201, "Imported.")],
            {"1": receipt("1"), "2": receipt("2")},
        )
        assert states(outcomes) == [("1", "imported"), ("2", "imported")]
        assert outcomes[0].record_url == f"{HOST}/records/kc-1"
        assert outcomes[0].title == "Record 1"

    def test_a_partly_accepted_batch_fails_only_the_records_with_errors(self):
        records = [a_record("1"), a_record("2"), a_record("3")]
        outcomes = record_outcomes(
            records, [BatchReport(1, 1, 1, 3, 207, "Some failed.")],
            {"1": receipt("1"), "2": receipt("2", TITLE_MISSING), "3": receipt("3")},
        )
        assert states(outcomes) == [("1", "imported"), ("2", "failed"), ("3", "imported")]
        assert "Required field missing." in outcomes[1].reason
        assert "metadata.title" in outcomes[1].reason

    def test_a_record_the_server_says_nothing_about_in_a_partly_accepted_batch_failed(self):
        outcomes = record_outcomes(
            [a_record("1"), a_record("2")], [BatchReport(1, 1, 1, 2, 207, "Some failed.")],
            {"1": receipt("1")},
        )
        assert states(outcomes) == [("1", "imported"), ("2", "failed")]
        assert outcomes[1].reason

    def test_one_bad_record_brings_down_a_whole_all_or_none_batch(self):
        records = [a_record("1"), a_record("2"), a_record("3")]
        outcomes = record_outcomes(
            records, [BatchReport(1, 1, 1, 3, 400, "Validation failed.")],
            {"1": receipt("1", []) | {"record_id": None, "record_url": None},
             "2": receipt("2", TITLE_MISSING),
             "3": receipt("3", []) | {"record_id": None, "record_url": None}},
        )
        assert states(outcomes) == [("1", "failed"), ("2", "failed"), ("3", "failed")]
        assert "Required field missing." in outcomes[1].reason
        assert "Required field missing." not in outcomes[0].reason
        assert "400" in outcomes[0].reason
        assert "Validation failed." in outcomes[2].reason

    def test_a_rejected_batch_with_no_receipts_fails_every_record_with_its_answer(self):
        outcomes = record_outcomes(
            [a_record("1"), a_record("2")],
            [BatchReport(1, 1, 1, 2, 504, "Gateway Timeout")], {},
        )
        assert states(outcomes) == [("1", "failed"), ("2", "failed")]
        assert all("504" in o.reason for o in outcomes)

    def test_a_batch_with_no_response_was_not_sent_as_far_as_we_know(self):
        outcomes = record_outcomes(
            [a_record("1"), a_record("2")],
            [BatchReport(1, 1, 1, 2, None, "connection reset")], {},
        )
        assert states(outcomes) == [("1", "not-sent"), ("2", "not-sent")]
        assert all("connection reset" in o.reason for o in outcomes)

    def test_a_batch_held_back_before_sending_was_not_sent(self):
        report = BatchReport(1, 1, 1, 1, None, "its files could not be made ready: x",
                             sent=False)
        outcomes = record_outcomes([a_record("1")], [report], {})
        assert states(outcomes) == [("1", "not-sent")]
        assert "could not be made ready" in outcomes[0].reason

    def test_each_record_takes_the_fate_of_its_own_batch(self):
        records = [a_record(str(n)) for n in range(1, 6)]
        reports = [
            BatchReport(1, 3, 1, 2, 201, "Imported."),
            BatchReport(2, 3, 3, 4, None, "timed out"),
            BatchReport(3, 3, 5, 5, 400, "Validation failed."),
        ]
        receipts = {"1": receipt("1"), "2": receipt("2"), "5": receipt("5", TITLE_MISSING)}
        assert states(record_outcomes(records, reports, receipts)) == [
            ("1", "imported"), ("2", "imported"), ("3", "not-sent"), ("4", "not-sent"),
            ("5", "failed"),
        ]

    def test_an_accepted_batch_that_leaves_a_record_out_of_its_answer_is_a_failure(self):
        outcomes = record_outcomes(
            [a_record("1"), a_record("2")], [BatchReport(1, 1, 1, 2, 201, "Imported.")],
            {"1": receipt("1")},
        )
        assert states(outcomes) == [("1", "imported"), ("2", "failed")]

    def test_a_record_with_no_import_recid_goes_by_its_batch(self):
        outcomes = record_outcomes(
            [a_record(""), a_record("2")], [BatchReport(1, 1, 1, 2, 201, "Imported.")],
            {"2": receipt("2")},
        )
        assert states(outcomes) == [("", "imported"), ("2", "imported")]
        failed = record_outcomes(
            [a_record("", title="Untitled thing")],
            [BatchReport(1, 1, 1, 1, 400, "Validation failed.")], {},
        )
        assert states(failed) == [("", "failed")]
        assert failed[0].title == "Untitled thing"

    def test_errors_given_as_plain_text_are_kept(self):
        outcomes = record_outcomes(
            [a_record("1")], [BatchReport(1, 1, 1, 1, 400, "Validation failed.")],
            {"1": receipt("1", ["the DOI is already registered"])},
        )
        assert "the DOI is already registered" in outcomes[0].reason

    def test_a_record_is_judged_by_its_own_batchs_answer(self):
        records = [a_record("1"), a_record("X", "first"), a_record("X", "second"),
                   a_record("4")]
        reports = [
            BatchReport(1, 2, 1, 2, 207, "Some failed.",
                        receipts={"1": receipt("1"), "X": receipt("X", TITLE_MISSING)}),
            BatchReport(2, 2, 3, 4, 201, "Imported.",
                        receipts={"X": receipt("X"), "4": receipt("4")}),
        ]
        merged = {"1": receipt("1"), "X": receipt("X"), "4": receipt("4")}
        outcomes = record_outcomes(records, reports, merged)
        assert [(o.title, o.state) for o in outcomes] == [
            ("Record 1", "imported"), ("first", "failed"), ("second", "imported"),
            ("Record 4", "imported"),
        ]

    def test_records_sharing_a_recid_in_one_batch_are_not_called_imported(self):
        records = [a_record("7", "a"), a_record("7", "b"), a_record("8")]
        outcomes = record_outcomes(
            records, [BatchReport(1, 1, 1, 3, 201, "Imported.")],
            {"7": receipt("7"), "8": receipt("8")},
        )
        assert [(o.title, o.state) for o in outcomes] == [
            ("a", "failed"), ("b", "failed"), ("Record 8", "imported"),
        ]
        assert "7" in outcomes[0].reason

    def test_an_empty_file_has_no_outcomes(self):
        assert record_outcomes([], [BatchReport(1, 1, 1, 0, 201, "Imported.")], {}) == []


@pytest.fixture
def server(monkeypatch, tmp_path):
    fake = FakeKCWorks().add_collection("coll")
    monkeypatch.setattr(upload_client, "make_session", lambda: fake.session(MultipartSession))

    def no_download(source, destination, client=None):
        raise AssertionError(f"nothing should be downloaded, but {source} was asked for")

    monkeypatch.setattr(s3, "download", no_download)
    monkeypatch.chdir(tmp_path)
    return fake


def write(tmp_path, records, name="articles.json"):
    path = tmp_path / "out" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(records), encoding="utf-8")
    return path


def upload(path, **kwargs):
    kwargs.setdefault("api_key", KEY)
    return upload_file(path, "coll", api_url=HOST, echo=lambda line: None, **kwargs)


FIVE = [a_record(str(n)) for n in range(1, 6)]


class TestUploadFile:
    def test_every_record_reaches_the_collection(self, server, tmp_path):
        result = upload(write(tmp_path, FIVE))
        assert server.recids("coll") == ["1", "2", "3", "4", "5"]
        assert result.success
        assert (result.records, result.imported, result.failed, result.not_sent) == (5, 5, 0, 0)
        assert states(result.outcomes) == [(str(n), "imported") for n in range(1, 6)]

    def test_receipts_are_written_beside_the_file_in_receipts(self, server, tmp_path):
        result = upload(write(tmp_path, FIVE))
        assert result.receipts_path == tmp_path / "out" / "receipts" / "articles.receipts.json"
        receipts = json.loads(result.receipts_path.read_text())
        assert receipts["3"]["record_url"] == f"{HOST}/records/kc-3"
        assert sorted(p.name for p in (tmp_path / "out").iterdir()) == [
            "articles.json", "receipts",
        ]

    def test_receipts_can_be_put_elsewhere(self, server, tmp_path):
        result = upload(write(tmp_path, FIVE), receipts=tmp_path / "r.json")
        assert result.receipts_path == tmp_path / "r.json"
        assert (tmp_path / "r.json").is_file()

    def test_an_earlier_runs_receipts_are_kept(self, server, tmp_path):
        path = write(tmp_path, FIVE)
        first = upload(path)
        before = first.receipts_path.read_bytes()
        second = upload(path)
        assert second.receipts_backup is not None
        assert second.receipts_backup.read_bytes() == before
        assert first.receipts_backup is None

    def test_batches_are_sent_separately(self, server, tmp_path):
        result = upload(write(tmp_path, FIVE), batch_size=2)
        assert server.received == [["1", "2"], ["3", "4"], ["5"]]
        assert server.recids("coll") == ["1", "2", "3", "4", "5"]
        assert result.batched
        assert result.imported == 5

    def test_a_rejected_record_fails_alone_without_all_or_none(self, server, tmp_path):
        server.reject = {"3": TITLE_MISSING}
        result = upload(write(tmp_path, FIVE), all_or_none=False, batch_size=2)
        assert server.recids("coll") == ["1", "2", "4", "5"]
        assert not result.success
        assert (result.imported, result.failed, result.not_sent) == (4, 1, 0)
        failed = [o for o in result.outcomes if o.state == "failed"]
        assert [o.import_recid for o in failed] == ["3"]
        assert "Required field missing." in failed[0].reason

    def test_a_rejected_record_takes_its_batch_with_it_under_all_or_none(self, server, tmp_path):
        server.reject = {"3": TITLE_MISSING}
        result = upload(write(tmp_path, FIVE), all_or_none=True, batch_size=2)
        assert server.recids("coll") == ["1", "2", "5"]
        assert states(result.outcomes) == [
            ("1", "imported"), ("2", "imported"), ("3", "failed"), ("4", "failed"),
            ("5", "imported"),
        ]

    def test_a_rejected_record_in_an_unbatched_upload(self, server, tmp_path):
        server.reject = {"3": TITLE_MISSING}
        result = upload(write(tmp_path, FIVE), all_or_none=False)
        assert not result.batched
        assert (result.imported, result.failed) == (4, 1)
        assert result.status_code == 207

    def test_a_batch_that_gets_no_response_leaves_its_records_not_sent(self, server, tmp_path):
        server.no_response_for = {"3"}
        result = upload(write(tmp_path, FIVE), batch_size=2)
        assert server.recids("coll") == ["1", "2", "5"]
        assert not result.success
        assert states(result.outcomes) == [
            ("1", "imported"), ("2", "imported"), ("3", "not-sent"), ("4", "not-sent"),
            ("5", "imported"),
        ]

    def test_no_response_to_an_unbatched_upload(self, server, tmp_path):
        server.no_response_for = {"3"}
        result = upload(write(tmp_path, FIVE))
        assert not result.success
        assert result.no_response
        assert result.not_sent == 5
        assert result.message

    def test_a_collection_that_is_not_there_fails_every_record(self, server, tmp_path):
        result = upload_file(
            write(tmp_path, FIVE), "absent", api_url=HOST, api_key=KEY,
            echo=lambda line: None,
        )
        assert not result.success
        assert result.failed == 5
        assert all("404" in o.reason for o in result.outcomes)

    def test_the_upload_flags_reach_the_server(self, server, tmp_path):
        upload(write(tmp_path, FIVE), all_or_none=False, notify_record_owners=True)
        assert server.forms[0]["all_or_none"] == "false"
        assert server.forms[0]["notify_record_owners"] == "true"

    def test_a_file_that_is_not_an_array_of_records_is_refused(self, server, tmp_path):
        path = tmp_path / "report.json"
        path.write_text(json.dumps({"issues": []}))
        with pytest.raises(click.ClickException):
            upload(path)
        assert server.requests == []

    def test_what_is_told_never_holds_the_key(self, server, tmp_path):
        lines = []
        upload_file(write(tmp_path, FIVE), "coll", api_url=HOST, api_key=KEY,
                    batch_size=2, echo=lines.append)
        assert lines
        assert not any(KEY in line for line in lines)


BASE = "s3://bkt/archive/site/"
WITH_FILES = [
    a_record("1", files={
        "enabled": True,
        "entries": {"Paper.pdf": {"key": "Paper.pdf", "size": 9,
                                  "source": BASE + "a/1/Paper.pdf"}},
        "held_back": [{"key": "Permission.pdf", "size": 6,
                       "source": BASE + "a/1/0-Permission.pdf"}],
    }),
    a_record("2", files={
        "enabled": True,
        "entries": {"Essay.pdf": {"key": "Essay.pdf", "size": 10,
                                  "source": BASE + "a/2/Essay.pdf"}},
    }),
    a_record("3"),
]


class TestRecordsSharingAnId:
    def test_one_rejected_and_one_accepted_are_told_apart(self, monkeypatch, tmp_path):
        class RejectsOnce(FakeKCWorks):
            def _import(self, request, slug):
                answer = super()._import(request, slug)
                self.reject = {}
                return answer

        fake = RejectsOnce().add_collection("coll")
        fake.reject = {"X": TITLE_MISSING}
        monkeypatch.setattr(
            upload_client, "make_session", lambda: fake.session(MultipartSession)
        )
        monkeypatch.chdir(tmp_path)
        records = [a_record("1"), a_record("X", "first"), a_record("X", "second"),
                   a_record("4")]
        result = upload(write(tmp_path, records), batch_size=2, all_or_none=False)
        assert [r["metadata"]["title"] for r in fake.imported["coll"]] == [
            "Record 1", "second", "Record 4",
        ]
        assert [(o.title, o.state) for o in result.outcomes] == [
            ("Record 1", "imported"), ("first", "failed"), ("second", "imported"),
            ("Record 4", "imported"),
        ]
        assert (result.imported, result.failed) == (3, 1)
        assert not result.success

    def test_the_shared_ids_are_named(self, server, tmp_path):
        records = [a_record("1"), a_record("X", "first"), a_record("X", "second")]
        assert upload(write(tmp_path, records), batch_size=1).duplicate_recids == ["X"]
        assert upload(write(tmp_path, FIVE), batch_size=2).duplicate_recids == []

    def test_a_dry_run_names_them_too(self, server, tmp_path):
        records = [a_record("X", "first"), a_record("X", "second")]
        assert upload(write(tmp_path, records), dry_run=True).duplicate_recids == ["X"]


class TestTheUploadClientCommand:
    def test_a_record_the_answer_leaves_out_is_named_when_the_command_fails(
        self, server, tmp_path
    ):
        from click.testing import CliRunner

        from bepress_importer.cli import cli

        server.dropped = {"2"}
        path = write(tmp_path, [a_record("1"), a_record("2", "The Quiet One")])
        result = CliRunner().invoke(
            cli, ["upload-client", str(path), "--collection-id", "coll", "--api-url", HOST],
            env={"KCWORKS_IMPORT_API_KEY": KEY},
        )
        assert result.exit_code == 1
        assert "The Quiet One" in result.output


class TestDryRun:
    def test_nothing_reaches_the_server_and_no_key_is_needed(self, server, tmp_path):
        result = upload(write(tmp_path, FIVE), dry_run=True, api_key=None)
        assert server.requests == []
        assert result.dry_run
        assert result.outcomes == []
        assert result.records == 5

    def test_no_receipts_are_written(self, server, tmp_path):
        result = upload(write(tmp_path, FIVE), dry_run=True)
        assert result.receipts_path is None
        assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["articles.json"]

    def test_it_says_how_many_batches_would_go(self, server, tmp_path):
        assert upload(write(tmp_path, FIVE), dry_run=True, batch_size=2).batches == 3
        assert upload(write(tmp_path, FIVE), dry_run=True).batches == 1

    def test_it_counts_the_files_without_fetching_them(self, server, tmp_path):
        result = upload(write(tmp_path, WITH_FILES), dry_run=True)
        assert (result.files, result.file_bytes, result.held_back) == (2, 19, 1)
        assert not (tmp_path / "file-cache").exists()
        assert not (tmp_path / "held-back-files").exists()

    def test_files_are_batched_by_size(self, server, tmp_path):
        result = upload(write(tmp_path, WITH_FILES), dry_run=True, batch_bytes="10")
        assert result.batches == 2


class TestWhyARecordIsNotIn:
    def test_an_imported_record_has_no_problem(self):
        (outcome,) = record_outcomes(
            [a_record("1")], [BatchReport(1, 1, 1, 1, 201, "Imported.")], {"1": receipt("1")}
        )
        assert outcome.problems == []

    def test_a_refused_record_has_a_problem_for_what_the_server_said(self):
        outcomes = record_outcomes(
            [a_record("1"), a_record("2")], [BatchReport(1, 1, 1, 2, 207, "Some failed.")],
            {"1": receipt("1"), "2": receipt("2", TITLE_MISSING)},
        )
        (problem,) = outcomes[1].problems
        assert "Required field missing." in f"{problem.title} {problem.why} {problem.detail}"

    def test_records_refused_for_the_same_thing_share_a_cause(self):
        outcomes = record_outcomes(
            [a_record("1"), a_record("2")], [BatchReport(1, 1, 1, 2, 400, "None imported.")],
            {"1": receipt("1", TITLE_MISSING), "2": receipt("2", TITLE_MISSING)},
        )
        assert outcomes[0].problems[0].key == outcomes[1].problems[0].key

    def test_a_record_of_a_refused_batch_has_the_batchs_problem(self):
        outcomes = record_outcomes(
            [a_record("1"), a_record("2")],
            [BatchReport(1, 1, 1, 2, 400, "Zip archive contains subfolders.")], {},
        )
        for outcome in outcomes:
            (problem,) = outcome.problems
            assert "Zip archive contains subfolders." in f"{problem.title} {problem.why}"
        assert outcomes[0].problems[0].key == outcomes[1].problems[0].key

    def test_a_record_the_answer_leaves_out_has_a_problem_of_its_own(self):
        outcomes = record_outcomes(
            [a_record("1"), a_record("2")], [BatchReport(1, 1, 1, 2, 201, "Imported.")],
            {"1": receipt("1")},
        )
        refused = record_outcomes(
            [a_record("2")], [BatchReport(1, 1, 1, 1, 400, "Refused.")], {}
        )
        assert len(outcomes[1].problems) == 1
        assert outcomes[1].problems[0].key != refused[0].problems[0].key

    def test_a_record_that_was_not_sent_has_a_problem(self):
        (unsent,) = record_outcomes(
            [a_record("1")], [BatchReport(1, 1, 1, 1, None, "no disk", sent=False)], {}
        )
        (unanswered,) = record_outcomes(
            [a_record("1")], [BatchReport(1, 1, 1, 1, None, "connection reset")], {}
        )
        assert len(unsent.problems) == 1
        assert unsent.problems[0].key != unanswered.problems[0].key

    def test_records_sharing_an_id_have_a_problem(self):
        outcomes = record_outcomes(
            [a_record("7"), a_record("7")], [BatchReport(1, 1, 1, 2, 201, "Imported.")],
            {"7": receipt("7")},
        )
        assert all(len(outcome.problems) == 1 for outcome in outcomes)

    def test_every_record_that_is_not_in_has_a_problem(self):
        records = [a_record(str(n)) for n in range(1, 7)]
        outcomes = record_outcomes(
            records,
            [BatchReport(1, 4, 1, 2, 207, "Some failed."),
             BatchReport(2, 4, 3, 4, 502, "Bad Gateway"),
             BatchReport(3, 4, 5, 5, None, "timed out"),
             BatchReport(4, 4, 6, 6, None, "no disk", sent=False)],
            {"1": receipt("1", ["bad"])},
        )
        assert all(outcome.problems for outcome in outcomes)

    def test_each_record_knows_the_batch_it_travelled_in(self):
        records = [a_record(str(n)) for n in range(1, 6)]
        outcomes = record_outcomes(
            records,
            [BatchReport(1, 2, 1, 3, 201, "Imported."), BatchReport(2, 2, 4, 5, 502, "Bad")],
            {str(n): receipt(str(n)) for n in range(1, 4)},
        )
        assert [outcome.batch for outcome in outcomes] == [1, 1, 1, 2, 2]


class TestTheFateOfEveryBatch:
    def test_a_batched_upload_keeps_what_happened_to_each_batch(self, server, tmp_path):
        server.no_response_for = {"5"}
        result = upload(write(tmp_path, FIVE), batch_size=2)
        assert [(b.number, b.first, b.last, b.status_code) for b in result.batch_reports] == [
            (1, 1, 2, 201), (2, 3, 4, 201), (3, 5, 5, None),
        ]

    def test_an_upload_sent_whole_is_one_batch(self, server, tmp_path):
        server.import_status = 502
        result = upload(write(tmp_path, FIVE))
        assert [(b.first, b.last, b.status_code) for b in result.batch_reports] == [(1, 5, 502)]

    def test_an_upload_that_got_no_response_at_all_is_one_batch_too(self, server, tmp_path):
        server.no_response_for = {"1"}
        result = upload(write(tmp_path, FIVE))
        assert [(b.first, b.last, b.status_code) for b in result.batch_reports] == [(1, 5, None)]


class TestARecordRefusedOnlyBecauseOfItsBatch:
    def outcomes(self):
        return record_outcomes(
            [a_record("1"), a_record("2")],
            [BatchReport(1, 1, 1, 2, 400, "Some records could not be imported.")],
            {"1": receipt("1", TITLE_MISSING),
             "2": {"record_id": None, "record_url": None, "errors": []}},
        )

    def test_it_has_a_cause_of_its_own(self):
        at_fault, companion = self.outcomes()
        assert len(companion.problems) == 1
        assert companion.problems[0].key != at_fault.problems[0].key

    def test_it_is_not_taken_for_a_request_refused_without_a_word_on_any_record(self):
        _, companion = self.outcomes()
        (wholesale,) = record_outcomes(
            [a_record("2")],
            [BatchReport(1, 1, 1, 1, 400, "Some records could not be imported.")], {},
        )
        assert companion.problems[0].key != wholesale.problems[0].key


def with_files(recid, *names, held_back=()):
    """A record whose files (each of seven bytes) are in the archive."""
    files = {"enabled": bool(names), "entries": {
        name: {"key": name, "size": 7, "source": f"s3://bkt/{recid}/{name}"} for name in names
    }}
    if held_back:
        files["held_back"] = [{"key": name, "size": 7, "source": f"s3://bkt/{recid}/0-{name}"}
                              for name in held_back]
    return a_record(recid, files=files)


@pytest.fixture
def archive(server, monkeypatch):
    """A server, and an archive every file can be fetched from."""
    def download(source, destination, client=None):
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"content")

    monkeypatch.setattr(s3, "download", download)
    return server


def said_of(outcome):
    return " ".join(f"{p.title} {p.why} {p.detail}" for p in outcome.problems)


class TestLookingOnTheServerAfterAGatewayError:
    def test_records_that_got_in_before_the_gateway_failed_are_imported(self, server, tmp_path):
        server.gateway_after = 2
        result = upload(write(tmp_path, FIVE))
        assert states(result.outcomes) == [
            ("1", "imported"), ("2", "imported"), ("3", "failed"), ("4", "failed"),
            ("5", "failed"),
        ]
        assert (result.imported, result.failed) == (2, 3)
        assert not result.success

    def test_a_record_found_there_has_its_address(self, server, tmp_path):
        server.gateway_after = 2
        result = upload(write(tmp_path, FIVE))
        assert result.outcomes[0].record_url == f"{HOST}/records/kc-1"

    def test_it_is_marked_as_found_rather_than_answered_for(self, server, tmp_path):
        server.gateway_after = 2
        result = upload(write(tmp_path, FIVE))
        assert [o.found_on_server for o in result.outcomes] == [True, True, False, False, False]
        assert result.outcomes[0].problems == []

    def test_an_upload_the_server_answered_for_has_nothing_found_afterwards(
        self, server, tmp_path
    ):
        result = upload(write(tmp_path, FIVE))
        assert not any(o.found_on_server or o.looked_for for o in result.outcomes)

    def test_a_whole_batch_that_got_in_makes_the_upload_a_success_of_records(
        self, server, tmp_path
    ):
        server.gateway_after = 5
        result = upload(write(tmp_path, FIVE))
        assert (result.imported, result.failed, result.not_sent) == (5, 0, 0)

    def test_each_batch_is_looked_into(self, server, tmp_path):
        server.gateway_after = 1
        result = upload(write(tmp_path, FIVE), batch_size=2)
        assert [o.import_recid for o in result.outcomes if o.state == "imported"] == [
            "1", "3", "5",
        ]

    def test_the_receipts_have_the_records_found(self, server, tmp_path):
        server.gateway_after = 1
        result = upload(write(tmp_path, FIVE))
        receipts = json.loads(result.receipts_path.read_text())
        assert receipts["1"]["record_id"] == "kc-1"
        assert receipts["1"]["record_url"] == f"{HOST}/records/kc-1"
        assert "2" not in receipts

    def test_a_record_that_is_not_there_says_it_was_looked_for(self, server, tmp_path):
        server.gateway_after = 1
        result = upload(write(tmp_path, FIVE))
        missing = result.outcomes[1]
        assert missing.looked_for
        before = record_outcomes(
            [a_record("2")], [BatchReport(1, 1, 1, 1, 502, "Bad Gateway")], {}
        )[0]
        assert said_of(missing) != said_of(before)

    def test_a_batch_with_no_response_is_looked_into_too(self, server, tmp_path):
        server.add_record("coll", "3", updated="2999-01-01T00:00:00+00:00")
        server.no_response_for = {"3"}
        result = upload(write(tmp_path, FIVE), batch_size=2)
        assert states(result.outcomes)[2:4] == [("3", "imported"), ("4", "not-sent")]


class TestARecordThatWasThereAlready:
    def test_it_is_not_counted_as_imported_by_this_run(self, server, tmp_path):
        server.add_record("coll", "3", updated="2020-01-01T00:00:00+00:00")
        server.import_status = 502
        result = upload(write(tmp_path, FIVE))
        assert result.imported == 0
        third = result.outcomes[2]
        assert third.state == "failed"
        assert not third.found_on_server

    def test_it_says_which_record_is_there(self, server, tmp_path):
        server.add_record("coll", "3", updated="2020-01-01T00:00:00+00:00")
        server.import_status = 502
        result = upload(write(tmp_path, FIVE))
        assert "kc-3" in said_of(result.outcomes[2])
        assert "kc-3" not in said_of(result.outcomes[1])

    def test_it_has_a_cause_of_its_own(self, server, tmp_path):
        server.add_record("coll", "3", updated="2020-01-01T00:00:00+00:00")
        server.import_status = 502
        result = upload(write(tmp_path, FIVE))
        assert result.outcomes[2].problems[0].key != result.outcomes[1].problems[0].key


class TestARecordOfThatIdInAnotherCollection:
    def test_it_is_not_taken_for_the_one_that_was_sent(self, server, tmp_path):
        server.add_collection("other").add_record(
            "other", "3", updated="2999-01-01T00:00:00+00:00")
        server.import_status = 502
        result = upload(write(tmp_path, FIVE))
        assert result.imported == 0
        assert "kc-3" not in said_of(result.outcomes[2])


class TestARecordFoundWithoutItsFiles:
    def test_a_record_with_all_its_files_is_imported(self, archive, tmp_path):
        archive.gateway_after = 1
        result = upload(write(tmp_path, [with_files("1", "Paper.pdf", "Data.csv"),
                                         with_files("2", "Essay.pdf")]))
        assert states(result.outcomes) == [("1", "imported"), ("2", "failed")]

    def test_a_record_that_lost_its_files_is_not(self, archive, tmp_path):
        archive.gateway_after = 1
        archive.lose_files = {"1"}
        result = upload(write(tmp_path, [with_files("1", "Paper.pdf"), with_files("2")]))
        first = result.outcomes[0]
        assert first.state == "failed"
        assert not first.found_on_server
        assert "kc-1" in said_of(first)

    def test_it_has_a_cause_of_its_own(self, archive, tmp_path):
        archive.gateway_after = 1
        archive.lose_files = {"1"}
        result = upload(write(tmp_path, [with_files("1", "Paper.pdf"), with_files("2")]))
        assert result.outcomes[0].problems[0].key != result.outcomes[1].problems[0].key


class TestARecordTheAnswerLeftOut:
    def test_one_that_is_on_the_server_is_imported(self, server, tmp_path):
        server.silent_about = {"2"}
        result = upload(write(tmp_path, FIVE))
        assert result.imported == 5
        assert result.outcomes[1].found_on_server
        assert result.outcomes[1].record_url == f"{HOST}/records/kc-2"

    def test_one_that_is_not_there_stays_failed_and_says_it_was_looked_for(
        self, server, tmp_path
    ):
        server.dropped = {"2"}
        result = upload(write(tmp_path, FIVE))
        assert states(result.outcomes)[1] == ("2", "failed")
        assert result.outcomes[1].looked_for


class TestRecordsThatAreNotLookedFor:
    def test_a_batch_the_server_refused_is_taken_at_its_word(self, server, tmp_path):
        server.add_record("coll", "3", updated="2999-01-01T00:00:00+00:00")
        server.import_status = 400
        result = upload(write(tmp_path, FIVE))
        assert result.imported == 0
        assert not any(o.looked_for for o in result.outcomes)

    def test_a_record_the_server_refused_is_taken_at_its_word(self, server, tmp_path):
        server.add_record("coll", "3", updated="2999-01-01T00:00:00+00:00")
        server.reject = {"3": TITLE_MISSING}
        result = upload(write(tmp_path, FIVE), all_or_none=False)
        assert states(result.outcomes)[2] == ("3", "failed")
        assert not result.outcomes[2].looked_for


class TestAServerThatCannotBeSearchedAfterwards:
    def test_the_records_stay_as_they_were_and_say_they_could_not_be_looked_for(
        self, server, tmp_path
    ):
        server.gateway_after = 2
        server.search_status = 500
        result = upload(write(tmp_path, FIVE))
        assert result.imported == 0
        assert not any(o.looked_for for o in result.outcomes)
        server.search_status = None
        looked = upload(write(tmp_path, FIVE, name="again.json"))
        assert said_of(result.outcomes[4]) != said_of(looked.outcomes[4])

    def test_the_upload_still_finishes_with_its_receipts(self, server, tmp_path):
        import requests

        server.gateway_after = 2
        server.search_error = requests.ConnectionError("no route to host")
        result = upload(write(tmp_path, FIVE))
        assert result.receipts_path.is_file()
        assert result.failed == 5


class TestHeldBackFilesOfARecordFoundAfterwards:
    def test_they_are_matched_to_the_record_that_was_found(self, archive, tmp_path):
        import csv

        archive.gateway_after = 1
        upload(write(tmp_path, [with_files("1", "Paper.pdf", held_back=["Permission.pdf"])]),
               held_back_dir=str(tmp_path / "held"), file_cache=str(tmp_path / "cache"))
        with open(tmp_path / "held" / "index.csv", newline="", encoding="utf-8") as handle:
            (row,) = list(csv.DictReader(handle))
        assert row["kcworks_record_id"] == "kc-1"
        assert row["kcworks_record_url"] == f"{HOST}/records/kc-1"
