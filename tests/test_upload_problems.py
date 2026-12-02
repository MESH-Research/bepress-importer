"""Behavioural tests for turning the server's answers into causes a person can act on."""

from bepress_importer.upload_client import BatchReport
from bepress_importer.upload_problems import (
    batch_problem,
    companion_problem,
    record_problems,
    shared_id_problem,
    unanswered_problem,
)


def a_record(recid, title="A Title", identifiers=(), files=(), embargo=None):
    record = {
        "metadata": {
            "title": title,
            "identifiers": [{"identifier": recid, "scheme": "import-recid"}, *identifiers],
        },
        "files": {"enabled": bool(files), "entries": {name: {"key": name} for name in files}},
    }
    if embargo:
        record["access"] = {"embargo": {"active": True, "until": embargo}}
    return record


def invalid(field, message="Invalid ISBN identifier."):
    return {"validation_error": [{"field": field, "messages": [message]}]}


def file_failed(name, message):
    return {"file_upload_error": {"file upload failures": {
        name: {"messages": [message.format(name=name)], "status": "failed"},
    }}}


NOT_FOUND = "File {name} not found in list of files."
NO_CONTENT = "No source file content or file path found for file {name}."
DELETED = ("A deleted record (id=gwbd6-x2m44) already exists with the same import-recid "
           "('11337072') (removal date: 2026-11-23T16:36:54.401033). Restore that record "
           "before re-importing if you intend to update it.")


def said(problem):
    """Everything a problem tells the reader."""
    return f"{problem.title} {problem.why} {problem.detail}"


class TestAValueTheServerRejects:
    def test_the_value_the_record_sent_is_shown(self):
        record = a_record("1", identifiers=[{"identifier": "ASIN: B07YX45DT9", "scheme": "isbn"}])
        (problem,) = record_problems([invalid("metadata.identifiers.1.identifier")], record)
        assert "ASIN: B07YX45DT9" in problem.detail

    def test_the_field_and_what_the_server_said_of_it_are_told(self):
        record = a_record("1", identifiers=[{"identifier": "12", "scheme": "isbn"}])
        (problem,) = record_problems([invalid("metadata.identifiers.1.identifier")], record)
        assert "metadata.identifiers.1.identifier" in said(problem)
        assert "Invalid ISBN identifier." in said(problem)

    def test_the_same_fault_at_another_place_in_a_list_is_the_same_cause(self):
        first = a_record("1", identifiers=[{"identifier": "12", "scheme": "isbn"}])
        second = a_record("2", identifiers=[{"identifier": "x", "scheme": "url"},
                                             {"identifier": "34", "scheme": "isbn"}])
        (one,) = record_problems([invalid("metadata.identifiers.1.identifier")], first)
        (two,) = record_problems([invalid("metadata.identifiers.2.identifier")], second)
        assert one.key == two.key
        assert one.why == two.why

    def test_another_field_is_another_cause(self):
        record = a_record("1", identifiers=[{"identifier": "12", "scheme": "isbn"}])
        (isbn,) = record_problems([invalid("metadata.identifiers.1.identifier")], record)
        (title,) = record_problems(
            [invalid("metadata.title", "Missing data for required field.")], record
        )
        assert isbn.key != title.key

    def test_a_field_the_record_has_nothing_in_is_said_to_be_empty(self):
        record = a_record("1", title="")
        del record["metadata"]["title"]
        (problem,) = record_problems(
            [invalid("metadata.title", "Missing data for required field.")], record
        )
        assert problem.detail

    def test_an_error_that_names_its_field_without_a_wrapper_is_read_too(self):
        record = a_record("1", title="Kept")
        (problem,) = record_problems(
            [{"field": "metadata.title", "message": "Required field missing."}], record
        )
        assert "Required field missing." in said(problem)
        assert "Kept" in problem.detail

    def test_each_field_of_one_answer_is_its_own_problem(self):
        record = a_record("1", identifiers=[{"identifier": "12", "scheme": "isbn"}])
        problems = record_problems([{"validation_error": [
            {"field": "metadata.title", "messages": ["Missing data for required field."]},
            {"field": "metadata.identifiers.1.identifier", "messages": ["Invalid ISBN identifier."]},
        ]}], record)
        assert len({problem.key for problem in problems}) == 2


class TestAFileTheServerDidNotTake:
    def test_the_file_is_named(self):
        record = a_record("1", files=["survey.zip"])
        (problem,) = record_problems([file_failed("survey.zip", NO_CONTENT)], record)
        assert "survey.zip" in problem.detail

    def test_a_name_the_server_changed_is_shown_beside_the_records_own(self):
        record = a_record("1", files=["cover.pdf", "La_Frida_no_Envejeció._Yo_Soy.pdf"])
        (problem,) = record_problems(
            [file_failed("La_Frida_no_Envejecio._Yo_Soy.pdf", NOT_FOUND)], record
        )
        assert "La_Frida_no_Envejecio._Yo_Soy.pdf" in problem.detail
        assert "La_Frida_no_Envejeció._Yo_Soy.pdf" in problem.detail
        assert "cover.pdf" not in problem.detail

    def test_the_same_complaint_about_different_files_is_one_cause(self):
        (one,) = record_problems([file_failed("a.pdf", NOT_FOUND)], a_record("1", files=["a.pdf"]))
        (two,) = record_problems([file_failed("b.pdf", NOT_FOUND)], a_record("2", files=["b.pdf"]))
        assert one.key == two.key
        assert one.why == two.why

    def test_a_different_complaint_is_a_different_cause(self):
        record = a_record("1", files=["a.pdf"])
        (missing,) = record_problems([file_failed("a.pdf", NOT_FOUND)], record)
        (empty,) = record_problems([file_failed("a.pdf", NO_CONTENT)], record)
        assert missing.key != empty.key

    def test_two_files_of_one_record_with_the_same_complaint_are_both_named(self):
        record = a_record("1", files=["a.pdf", "b.pdf"])
        error = {"file_upload_error": {"file upload failures": {
            "a.pdf": {"messages": ["File a.pdf not found in list of files."], "status": "failed"},
            "b.pdf": {"messages": ["File b.pdf not found in list of files."], "status": "failed"},
        }}}
        (problem,) = record_problems([error], record)
        assert "a.pdf" in problem.detail
        assert "b.pdf" in problem.detail


class TestADeletedRecordInTheWay:
    def test_the_deleted_record_is_named(self):
        (problem,) = record_problems([{"deleted_record_error": DELETED}], a_record("11337072"))
        assert "gwbd6-x2m44" in problem.detail
        assert "2026-11-23" in problem.detail

    def test_every_such_record_has_the_same_cause(self):
        other = DELETED.replace("gwbd6-x2m44", "tphpk-k9v46").replace("11337072", "11342067")
        (one,) = record_problems([{"deleted_record_error": DELETED}], a_record("11337072"))
        (two,) = record_problems([{"deleted_record_error": other}], a_record("11342067"))
        assert one.key == two.key
        assert one.detail != two.detail

    def test_a_message_of_another_shape_is_passed_on_whole(self):
        (problem,) = record_problems(
            [{"deleted_record_error": "It was removed."}], a_record("1")
        )
        assert "It was removed." in problem.detail


class TestAnErrorOfAnUnknownKind:
    def test_what_the_server_said_is_passed_on(self):
        (problem,) = record_problems([{"quota_error": {"left": 0}}], a_record("1"))
        assert "quota_error" in said(problem)
        assert "left" in problem.detail

    def test_plain_text_is_passed_on(self):
        (problem,) = record_problems(["The record is cursed."], a_record("1"))
        assert "The record is cursed." in said(problem)

    def test_kinds_are_kept_apart(self):
        (one,) = record_problems([{"quota_error": {}}], a_record("1"))
        (two,) = record_problems([{"owner_error": {}}], a_record("1"))
        assert one.key != two.key


class TestEveryProblemExplainsItself:
    def test_each_has_a_title_and_an_explanation(self):
        record = a_record("1", files=["a.pdf"], embargo="2027-05-13")
        problems = [
            *record_problems([invalid("metadata.title"), file_failed("a.pdf", NOT_FOUND),
                              {"deleted_record_error": DELETED}, {"quota_error": {}}, "text"],
                             record),
            batch_problem(BatchReport(1, 2, 1, 100, 400, "Zip archive contains subfolders.")),
            batch_problem(BatchReport(1, 2, 1, 100, 502, "<html>Bad Gateway</html>")),
            batch_problem(BatchReport(1, 2, 1, 100, None, "connection reset")),
            batch_problem(BatchReport(1, 2, 1, 100, None, "no disk", sent=False)),
            unanswered_problem(BatchReport(1, 2, 1, 100, 201, "Imported."), record),
            shared_id_problem("1", 2),
            companion_problem(BatchReport(1, 2, 1, 100, 400, "Some records failed.")),
        ]
        for problem in problems:
            assert problem.key
            assert problem.title.strip()
            assert len(problem.why) > len(problem.title)


class TestAWholeBatch:
    def test_a_refusal_passes_on_what_the_server_said(self):
        problem = batch_problem(
            BatchReport(1, 2, 1, 100, 400, "400 Bad Request: Zip archive contains subfolders.")
        )
        assert "Zip archive contains subfolders." in said(problem)
        assert "400" in said(problem)

    def test_the_same_refusal_of_two_batches_is_one_cause(self):
        one = batch_problem(BatchReport(1, 3, 1, 100, 400, "Too big."))
        two = batch_problem(BatchReport(3, 3, 201, 250, 400, "Too big."))
        assert one.key == two.key

    def test_refusals_for_different_reasons_are_different_causes(self):
        one = batch_problem(BatchReport(1, 3, 1, 100, 400, "Zip has subfolders. Found: a/b.css"))
        two = batch_problem(BatchReport(2, 3, 101, 200, 400, "Zip has subfolders. Found: c/d.csv"))
        assert one.key != two.key

    def test_a_gateways_answer_is_one_cause_whatever_its_page_says(self):
        one = batch_problem(BatchReport(1, 3, 1, 100, 502, "<html>502 Bad Gateway nginx/1</html>"))
        two = batch_problem(BatchReport(2, 3, 101, 200, 502, "<html>502 Bad Gateway nginx/2</html>"))
        assert one.key == two.key

    def test_refused_answered_by_the_gateway_unanswered_and_unsent_are_told_apart(self):
        keys = {
            batch_problem(BatchReport(1, 1, 1, 9, 400, "Refused.")).key,
            batch_problem(BatchReport(1, 1, 1, 9, 502, "Bad Gateway")).key,
            batch_problem(BatchReport(1, 1, 1, 9, 504, "Gateway Time-out")).key,
            batch_problem(BatchReport(1, 1, 1, 9, None, "connection reset")).key,
            batch_problem(BatchReport(1, 1, 1, 9, None, "no disk", sent=False)).key,
        }
        assert len(keys) == 5

    def test_a_batch_not_sent_says_what_stopped_it(self):
        problem = batch_problem(BatchReport(1, 1, 1, 9, None, "its files could not be made "
                                                               "ready: no space", sent=False))
        assert "no space" in said(problem)


class TestARecordTheAnswerLeavesOut:
    ACCEPTED = BatchReport(1, 1, 1, 9, 201, "All records were successfully imported")

    def test_an_embargo_is_pointed_out(self):
        problem = unanswered_problem(self.ACCEPTED, a_record("1", embargo="2027-05-13"))
        assert "2027-05-13" in problem.detail

    def test_embargoed_records_are_a_cause_of_their_own(self):
        embargoed = unanswered_problem(self.ACCEPTED, a_record("1", embargo="2027-05-13"))
        later = unanswered_problem(self.ACCEPTED, a_record("2", embargo="2030-01-01"))
        plain = unanswered_problem(self.ACCEPTED, a_record("3"))
        assert embargoed.key == later.key
        assert embargoed.key != plain.key

    def test_an_embargo_that_is_not_active_is_not_one(self):
        record = a_record("1")
        record["access"] = {"embargo": {"active": False, "until": "2020-01-01"}}
        assert unanswered_problem(self.ACCEPTED, record).key == unanswered_problem(
            self.ACCEPTED, a_record("2")).key


class TestASharedId:
    def test_the_id_is_named(self):
        assert "77" in said(shared_id_problem("77", 3))


class TestARecordRefusedWithItsBatch:
    REFUSED = BatchReport(2, 3, 101, 200, 400, "Some records could not be imported.")

    def test_it_is_not_the_cause_of_a_request_refused_whole(self):
        assert companion_problem(self.REFUSED).key != batch_problem(self.REFUSED).key

    def test_only_a_whole_batchs_fate_is_marked_as_one(self):
        record = a_record("1")
        assert batch_problem(self.REFUSED).whole_batch
        assert companion_problem(self.REFUSED).whole_batch
        assert not unanswered_problem(BatchReport(1, 1, 1, 9, 201, "ok"), record).whole_batch
        assert not record_problems(["bad"], record)[0].whole_batch
