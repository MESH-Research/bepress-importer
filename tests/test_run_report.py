"""Behavioural tests for the report an import run leaves for reading.

A whole run is carried out against a fake KC Works, as in test_pipeline; the
tests look at what the report counts and names, not at how it words things.
"""

import re
from dataclasses import replace
from pathlib import Path

import pytest

from bepress_importer import kc_collections, s3, upload_client
from bepress_importer.manifest import CollectionSpec, ConvertSettings, Manifest, UploadSettings
from bepress_importer.pipeline import run_manifest
from bepress_importer.run_report import (
    causes,
    collection_totals,
    render_report,
    report_path,
    troubled_batches,
)
from bepress_importer.upload_client import MultipartSession
from fake_kcworks import HOST, KEY, FakeKCWorks

FIXTURES = Path(__file__).parent / "fixtures"
TITLE_MISSING = [{"field": "metadata.title", "message": "Required field missing."}]
PARTIAL = UploadSettings(all_or_none=False)

TOP = CollectionSpec(name="Top", slug="inst-top")
JOURNAL = CollectionSpec(
    name="Journal", slug="inst-journal", parent="inst-top",
    file=str(FIXTURES / "journal.csv"),
    convert=ConvertSettings(profile=str(FIXTURES / "golden_profile.toml"), as_of="2026-07-28"),
)
MINI = CollectionSpec(
    name="Mini", slug="inst-mini", parent="inst-top",
    file=str(FIXTURES / "mini.csv"),
    convert=ConvertSettings(profile=str(FIXTURES / "mini_profile.toml"), as_of="2026-07-28"),
)


@pytest.fixture
def server(monkeypatch, tmp_path):
    fake = FakeKCWorks()
    monkeypatch.setattr(kc_collections, "make_session", fake.session)
    monkeypatch.setattr(upload_client, "make_session", lambda: fake.session(MultipartSession))

    def no_download(source, destination, client=None):
        raise AssertionError(f"nothing should be downloaded, but {source} was asked for")

    monkeypatch.setattr(s3, "download", no_download)
    monkeypatch.chdir(tmp_path)
    return fake


def run(tmp_path, *collections, **kwargs):
    kwargs.setdefault("stamp", "20261201-101500")
    manifest = Manifest(name="inst", output=str(tmp_path / "out"),
                        collections=collections or (TOP, JOURNAL, MINI))
    return run_manifest(manifest, api_url=HOST, api_key=KEY, echo=lambda line: None, **kwargs)


def text_of(report):
    return report.report_path.read_text(encoding="utf-8")


def tables(text):
    """The Markdown tables of a text, each as its rows of cells."""
    found, rows = [], []
    for line in [*text.splitlines(), ""]:
        if line.startswith("|"):
            rows.append([cell.strip() for cell in re.split(r"(?<!\\)\|", line)[1:-1]])
        elif rows:
            found.append(rows)
            rows = []
    return found


def row_for(text, first_cell):
    for table in tables(text):
        for row in table:
            if row[0].strip("`*") == first_cell:
                return row
    raise AssertionError(f"no table row starts with {first_cell!r}")


class TestWhereTheReportGoes:
    def test_it_is_in_the_runs_logs_under_the_day_of_the_run(self, server, tmp_path):
        report = run(tmp_path)
        assert report.report_path == tmp_path / "out" / "logs" / "REPORT-2026-12-01.md"
        assert report.report_path.is_file()

    def test_a_run_on_another_day_has_its_own(self, server, tmp_path):
        first = run(tmp_path)
        second = run(tmp_path, stamp="20261202-090000")
        assert second.report_path.name == "REPORT-2026-12-02.md"
        assert first.report_path.is_file()

    def test_an_earlier_report_of_the_same_day_is_kept(self, server, tmp_path):
        server.import_status = 502
        first = run(tmp_path)
        before = text_of(first)
        server.import_status = None
        second = run(tmp_path, stamp="20261201-111500")
        assert second.report_path == first.report_path
        kept = [p for p in second.report_path.parent.glob("REPORT-*.md")
                if p != second.report_path]
        assert [p.read_text(encoding="utf-8") for p in kept] == [before]
        assert text_of(second) != before

    def test_a_dry_run_writes_none(self, server, tmp_path):
        report = run(tmp_path, dry_run=True)
        assert report.report_path is None
        assert list((tmp_path / "out" / "logs").glob("REPORT-*")) == []

    def test_a_run_with_nothing_wrong_still_has_one(self, server, tmp_path):
        report = run(tmp_path)
        assert report.success
        assert text_of(report).strip()

    def test_the_path_is_named_for_the_day_of_the_stamp(self, tmp_path):
        assert report_path(tmp_path, "20270305-235959") == tmp_path / "REPORT-2027-03-05.md"


class TestCollectionTotals:
    def totals(self, report):
        return {t.slug: (t.converted, t.not_converted, t.imported, t.not_imported)
                for t in collection_totals(report)}

    def test_every_collection_of_the_manifest_has_a_line(self, server, tmp_path):
        assert self.totals(run(tmp_path)) == {
            "inst-top": (0, 0, 0, 0), "inst-journal": (2, 0, 2, 0), "inst-mini": (2, 0, 2, 0),
        }

    def test_a_refused_record_is_not_imported(self, server, tmp_path):
        server.reject = {"2404130": TITLE_MISSING}
        found = self.totals(run(tmp_path, TOP, replace(JOURNAL, upload=PARTIAL)))
        assert found["inst-journal"] == (2, 0, 1, 1)

    def test_a_record_that_was_not_sent_is_not_imported_either(self, server, tmp_path):
        server.no_response_for = {"2404131"}
        found = self.totals(run(tmp_path, TOP, replace(JOURNAL, upload=UploadSettings(batch=1))))
        assert found["inst-journal"] == (2, 0, 1, 1)

    def test_a_row_that_was_not_converted_is_counted(self, server, tmp_path):
        found = self.totals(run(tmp_path, TOP, choosy_mini(tmp_path)))
        assert found["inst-mini"] == (1, 1, 1, 0)


def choosy_mini(tmp_path):
    """The mini collection with a profile that takes only one of its two rows."""
    text = (FIXTURES / "mini_profile.toml").read_text(encoding="utf-8").replace(
        'collection = "mini_collection"',
        'collection = "mini_collection"\nselect = { column = "note", values = ["padded"] }',
        1,
    )
    path = tmp_path / "choosy.toml"
    path.write_text(text, encoding="utf-8")
    return replace(MINI, convert=replace(MINI.convert, profile=str(path)))


class TestCauses:
    def test_a_clean_run_has_none(self, server, tmp_path):
        assert causes(run(tmp_path)) == []

    def test_a_refused_record_is_under_its_cause_with_where_it_was(self, server, tmp_path):
        server.reject = {"2404130": TITLE_MISSING}
        (cause,) = causes(run(tmp_path, TOP, replace(JOURNAL, upload=PARTIAL)))
        assert cause.count == 1
        (place,) = cause.places
        assert (place.collection, place.file, place.count) == (
            "inst-journal", "fac_journ.json", 1,
        )
        assert [o.import_recid for o in place.outcomes] == ["2404130"]
        assert place.batch is None

    def test_one_cause_in_two_collections_is_one_cause_with_two_places(self, server, tmp_path):
        server.reject = {"2404130": TITLE_MISSING}
        (cause,) = causes(run(tmp_path, TOP, replace(JOURNAL, upload=PARTIAL),
                              replace(MINI, upload=PARTIAL)))
        assert cause.count == 2
        assert [(p.collection, p.count) for p in cause.places] == [
            ("inst-journal", 1), ("inst-mini", 1),
        ]

    def test_a_refused_batch_is_a_place_of_its_own(self, server, tmp_path):
        server.import_status = 400
        (cause,) = causes(run(tmp_path, TOP, replace(JOURNAL, upload=UploadSettings(batch=1))))
        assert cause.count == 2
        assert [(p.file, p.batch.number, p.batch.first, p.batch.last, p.count)
                for p in cause.places] == [
            ("fac_journ.json", 1, 1, 1, 1), ("fac_journ.json", 2, 2, 2, 1),
        ]

    def test_the_cause_that_kept_out_most_comes_first(self, server, tmp_path):
        server.reject = {"2404130": TITLE_MISSING}
        server.no_response_for = {"2404131"}
        batch = UploadSettings(batch=1, all_or_none=False)
        found = causes(run(tmp_path, TOP, replace(JOURNAL, upload=batch),
                           replace(MINI, upload=batch)))
        assert [cause.count for cause in found] == sorted(
            (cause.count for cause in found), reverse=True)
        assert sum(cause.count for cause in found) == 4

    def test_every_record_that_is_not_in_is_under_exactly_one_cause(self, server, tmp_path):
        server.reject = {"2404130": [*TITLE_MISSING, "and it is cursed"]}
        report = run(tmp_path, TOP, replace(JOURNAL, upload=PARTIAL))
        listed = [o.import_recid for cause in causes(report) for place in cause.places
                  for o in place.outcomes]
        assert listed == ["2404130"]


class TestTroubledBatches:
    def test_a_clean_run_has_none(self, server, tmp_path):
        assert troubled_batches(run(tmp_path)) == []

    def test_a_batch_the_gateway_answered_is_one(self, server, tmp_path):
        server.import_status = 502
        found = troubled_batches(run(tmp_path, TOP, replace(JOURNAL,
                                                            upload=UploadSettings(batch=1))))
        assert [(t.collection, t.file, t.batch.number, t.batch.first, t.batch.last,
                 t.batch.status_code) for t in found] == [
            ("inst-journal", "fac_journ.json", 1, 1, 1, 502),
            ("inst-journal", "fac_journ.json", 2, 2, 2, 502),
        ]

    @pytest.mark.parametrize("status", [503, 504])
    def test_other_answers_of_a_gateway_count_too(self, server, tmp_path, status):
        server.import_status = status
        assert len(troubled_batches(run(tmp_path, TOP, JOURNAL))) == 1

    def test_a_batch_that_got_no_answer_is_one(self, server, tmp_path):
        server.no_response_for = {"2404131"}
        (found,) = troubled_batches(run(tmp_path, TOP, replace(JOURNAL,
                                                               upload=UploadSettings(batch=1))))
        assert (found.batch.number, found.batch.status_code) == (2, None)

    @pytest.mark.parametrize("status", [400, 403])
    def test_a_batch_kc_works_itself_refused_is_not(self, server, tmp_path, status):
        server.import_status = status
        assert troubled_batches(run(tmp_path, TOP, JOURNAL)) == []


class TestTheReport:
    def test_the_summary_table_has_each_collection_and_a_total(self, server, tmp_path):
        server.reject = {"2404131": TITLE_MISSING}
        server.dropped = {"2404130"}
        text = text_of(run(tmp_path, TOP, replace(JOURNAL, upload=PARTIAL), MINI))
        # The journal takes its records one by one; mini is sent all-or-none.
        assert row_for(text, "inst-journal")[1:] == ["2", "0", "2"]
        assert row_for(text, "inst-mini")[1:] == ["2", "0", "2"]
        assert row_for(text, "Total")[1:] == ["4", "0", "4"]

    def test_the_summary_table_counts_what_went_in(self, server, tmp_path):
        server.reject = {"2404130": TITLE_MISSING}
        text = text_of(run(tmp_path, TOP, replace(JOURNAL, upload=PARTIAL)))
        assert row_for(text, "inst-journal")[1:] == ["2", "1", "1"]
        assert row_for(text, "inst-top")[1:] == ["0", "0", "0"]
        assert row_for(text, "Total")[1:] == ["2", "1", "1"]

    def test_rows_that_were_not_converted_have_a_column_when_there_are_any(
        self, server, tmp_path
    ):
        text = text_of(run(tmp_path, TOP, choosy_mini(tmp_path)))
        assert row_for(text, "inst-mini")[1:] == ["1", "1", "1", "0"]

    def test_every_record_that_is_not_in_is_named_with_its_title(self, server, tmp_path):
        server.reject = {"2404130": TITLE_MISSING}
        text = text_of(run(tmp_path, TOP, replace(JOURNAL, upload=PARTIAL)))
        assert "2404130" in text
        assert "Giving It Away" in text

    def test_records_that_went_in_are_not_listed(self, server, tmp_path):
        server.reject = {"2404130": TITLE_MISSING}
        text = text_of(run(tmp_path, TOP, replace(JOURNAL, upload=PARTIAL)))
        assert "Second Paper" not in text
        assert "2404131" not in text

    def test_what_the_server_said_of_a_record_is_there(self, server, tmp_path):
        server.reject = {"2404130": TITLE_MISSING}
        text = text_of(run(tmp_path, TOP, replace(JOURNAL, upload=PARTIAL)))
        assert "Required field missing." in text

    def test_a_cause_is_in_the_table_of_what_is_left_with_its_count_and_place(
        self, server, tmp_path
    ):
        server.import_status = 400
        server.import_message = "Zip archive contains subfolders."
        text = text_of(run(tmp_path, TOP, JOURNAL))
        (row,) = [row for table in tables(text) for row in table
                  if "Zip archive contains subfolders." in row[-1]]
        assert row[0] == "2"
        assert "fac_journ.json" in row[1]

    def test_a_gateway_failure_is_shown_with_its_file_and_records(self, server, tmp_path):
        server.import_status = 502
        text = text_of(run(tmp_path, TOP, replace(JOURNAL, upload=UploadSettings(batch=2))))
        (row,) = [row for table in tables(text) for row in table
                  if "502" in " ".join(row) and "inst-journal" in row[0]]
        assert "fac_journ.json" in " ".join(row)
        assert "1–2" in " ".join(row)

    def test_what_the_server_says_cannot_break_a_table(self, server, tmp_path):
        server.import_status = 400
        server.import_message = "a | b\nc || d"
        text = text_of(run(tmp_path, TOP, JOURNAL))
        for table in tables(text):
            assert len({len(row) for row in table}) == 1, table
        assert "a \\| b" in text

    def test_a_collection_that_could_not_be_made_is_in_it(self, server, tmp_path):
        server.fail_create = {"inst-top"}
        text = text_of(run(tmp_path))
        assert "inst-top" in text
        assert "inst-mini" in text

    def test_a_row_that_was_not_converted_is_in_it(self, server, tmp_path):
        text = text_of(run(tmp_path, TOP, choosy_mini(tmp_path)))
        assert "2404131" in text
        assert "mini.csv" in text

    def test_it_can_be_rendered_for_any_day(self, server, tmp_path):
        report = run(tmp_path)
        assert render_report(report, "inst", HOST, "20270305-120000") != ""

    def test_the_key_is_not_in_it(self, server, tmp_path):
        server.import_status = 400
        server.import_message = f"Bad token {KEY}"
        text = text_of(run(tmp_path, TOP, JOURNAL))
        assert KEY not in text


class TestRecordsFoundOnTheServerAfterwards:
    def test_they_are_counted_as_imported(self, server, tmp_path):
        server.gateway_after = 1
        report = run(tmp_path, TOP, JOURNAL)
        (journal,) = [t for t in collection_totals(report) if t.slug == "inst-journal"]
        assert (journal.converted, journal.imported, journal.not_imported) == (2, 1, 1)

    def test_the_batch_says_how_many_of_its_records_were_found(self, server, tmp_path):
        server.gateway_after = 1
        (batch,) = troubled_batches(run(tmp_path, TOP, JOURNAL))
        assert (batch.looked_for, batch.found) == (2, 1)

    def test_a_batch_that_could_not_be_looked_into_says_so(self, server, tmp_path):
        server.gateway_after = 1
        server.search_status = 500
        (batch,) = troubled_batches(run(tmp_path, TOP, JOURNAL))
        assert (batch.looked_for, batch.found) == (0, 0)

    def test_only_the_ones_that_are_not_there_are_left_to_fix(self, server, tmp_path):
        server.gateway_after = 1
        (cause,) = causes(run(tmp_path, TOP, JOURNAL))
        assert [o.import_recid for place in cause.places for o in place.outcomes] == ["2404131"]

    def test_the_report_lists_them_with_where_they_are(self, server, tmp_path):
        server.gateway_after = 1
        text = text_of(run(tmp_path, TOP, JOURNAL))
        assert "Giving It Away" in text
        assert f"{HOST}/records/kc-2404130" in text

    def test_the_summary_table_counts_them_in(self, server, tmp_path):
        server.gateway_after = 1
        text = text_of(run(tmp_path, TOP, JOURNAL))
        assert row_for(text, "inst-journal")[1:] == ["2", "1", "1"]
