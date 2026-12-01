"""Behavioural tests for conversion as a stage the manifest run can call."""

import json
from pathlib import Path

import click
import pytest

from bepress_importer.conversion import run_conversion

FIXTURES = Path(__file__).parent / "fixtures"


def convert(out, **kwargs):
    lines = []
    run = run_conversion(
        FIXTURES / "journal.csv", FIXTURES / "golden_profile.toml", out,
        as_of="2026-07-28", echo=lines.append, **kwargs,
    )
    return run, lines


def records_in(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


class TestRowsNoSectionTakes:
    def profile(self, tmp_path):
        text = (FIXTURES / "mini_profile.toml").read_text(encoding="utf-8").replace(
            'collection = "mini_collection"',
            'collection = "mini_collection"\nselect = { column = "note", values = ["padded"] }',
            1,
        )
        path = tmp_path / "choosy.toml"
        path.write_text(text, encoding="utf-8")
        return path

    def test_they_are_named_in_the_result(self, tmp_path):
        run = run_conversion(
            FIXTURES / "mini.csv", self.profile(tmp_path), tmp_path / "out",
            as_of="2026-07-28", echo=lambda line: None,
        )
        assert run.records == 1
        assert [(row.record_id, row.sheet) for row in run.dropped] == [("2404131", "mini")]
        assert run.dropped[0].message

    def test_a_conversion_that_takes_every_row_names_none(self, tmp_path):
        run, _ = convert(tmp_path / "out")
        assert run.dropped == []


class TestRunConversion:
    def test_writes_the_same_records_as_the_convert_command(self, tmp_path):
        convert(tmp_path / "out")
        expected = json.loads((FIXTURES / "golden" / "fac_journ.expected.json").read_text())
        assert records_in(tmp_path / "out" / "fac_journ.json") == expected

    def test_says_which_record_files_it_wrote(self, tmp_path):
        run, _ = convert(tmp_path / "out")
        assert run.output_dir == tmp_path / "out"
        assert run.written == [tmp_path / "out" / "fac_journ.json"]
        assert run.counts == {"fac_journ.json": 2}
        assert run.records == 2

    def test_the_log_and_report_are_in_the_logs_directory(self, tmp_path):
        run, _ = convert(tmp_path / "out")
        assert run.log_path == tmp_path / "out" / "logs" / "conversion-log.txt"
        assert run.report_path == tmp_path / "out" / "logs" / "report.json"
        assert run.log_path.is_file()
        assert json.loads(run.report_path.read_text())["as_of"] == "2026-07-28"

    def test_counts_the_conversion_issues(self, tmp_path):
        run, _ = convert(tmp_path / "out")
        report = json.loads(run.report_path.read_text())
        assert run.issues == len(report["issues"])

    def test_progress_goes_to_the_callable_given(self, tmp_path, capsys):
        _, lines = convert(tmp_path / "out")
        assert lines
        assert capsys.readouterr().out == ""

    def test_a_profile_that_matches_no_sheet_is_a_problem_for_the_operator(self, tmp_path):
        with pytest.raises(click.ClickException):
            run_conversion(
                FIXTURES / "journal.csv", FIXTURES / "mini_profile.toml", tmp_path / "out",
                as_of="2026-07-28", echo=lambda line: None,
            )

    def test_a_sheet_that_is_not_in_the_workbook_is_a_problem_for_the_operator(self, tmp_path):
        with pytest.raises(click.ClickException):
            convert(tmp_path / "out", sheets=("nope",))

    def test_a_size_that_is_not_a_size_is_a_problem_for_the_operator(self, tmp_path):
        with pytest.raises(click.ClickException):
            convert(tmp_path / "out", size_limit="big")


class TestRestrictFiles:
    def test_without_it_no_record_is_restricted(self, tmp_path):
        run, _ = convert(tmp_path / "out")
        assert run.restricted == 0
        for record in records_in(run.written[0]):
            assert (record.get("access") or {}).get("files") != "restricted"

    def test_every_records_files_are_restricted_and_its_metadata_public(self, tmp_path):
        run, _ = convert(tmp_path / "out", restrict_files=True)
        records = records_in(run.written[0])
        assert len(records) == 2
        for record in records:
            assert record["access"]["files"] == "restricted"
            assert record["access"]["record"] == "public"
        assert run.restricted == 2

    def test_nothing_else_about_the_records_changes(self, tmp_path):
        plain, _ = convert(tmp_path / "plain")
        restricted, _ = convert(tmp_path / "restricted", restrict_files=True)
        for before, after in zip(
            records_in(plain.written[0]), records_in(restricted.written[0]), strict=True
        ):
            assert {k: v for k, v in after.items() if k != "access"} == {
                k: v for k, v in before.items() if k != "access"
            }

    def test_each_restriction_is_a_line_of_the_conversion_log(self, tmp_path):
        run, _ = convert(tmp_path / "out", restrict_files=True)
        log = json.loads((tmp_path / "out" / "logs" / "conversion-log.json").read_text())
        changes = [c for c in log["value_changes"] if c["target"] == "/access/files"]
        recids = {
            identifier["identifier"]
            for record in records_in(run.written[0])
            for identifier in record["metadata"]["identifiers"]
            if identifier["scheme"] == "import-recid"
        }
        assert {change["record_id"] for change in changes} == recids
        assert all(change["result"] == "restricted" for change in changes)

    def test_the_output_is_the_same_bytes_on_a_second_run(self, tmp_path):
        first, _ = convert(tmp_path / "a", restrict_files=True)
        second, _ = convert(tmp_path / "b", restrict_files=True)
        assert first.written[0].read_bytes() == second.written[0].read_bytes()
        assert first.log_path.read_bytes() == second.log_path.read_bytes()
