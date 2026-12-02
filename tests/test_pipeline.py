"""Behavioural tests for running a whole import from a manifest.

Everything real runs (conversion of the fixture exports, the client library,
the HTTP session) against a fake KC Works; the tests assert on what that
server ends up holding and on the files the run leaves behind.
"""

import csv
import json
from dataclasses import replace
from pathlib import Path

import pytest

from bepress_importer import kc_collections, pipeline, s3, upload_client
from bepress_importer.manifest import (
    CollectionAccess,
    CollectionSpec,
    ConvertSettings,
    Manifest,
    UploadSettings,
)
from bepress_importer.pipeline import run_manifest
from bepress_importer.upload_client import MultipartSession
from bepress_importer.upload_run import FileUpload, RecordOutcome
from fake_kcworks import HOST, KEY, FakeKCWorks

FIXTURES = Path(__file__).parent / "fixtures"
TITLE_MISSING = [{"field": "metadata.title", "message": "Required field missing."}]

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


def a_manifest(tmp_path, *collections):
    return Manifest(
        name="inst", output=str(tmp_path / "out"),
        collections=collections or (TOP, JOURNAL, MINI),
    )


def run(tmp_path, *collections, key=KEY, **kwargs):
    kwargs.setdefault("stamp", "20261201-101500")
    return run_manifest(
        a_manifest(tmp_path, *collections), api_url=HOST, api_key=key,
        echo=lambda line: None, **kwargs,
    )


def failure_rows(report):
    with open(report.failures_path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def summary(report):
    return json.loads(report.summary_path.read_text(encoding="utf-8"))


def by_slug(report_summary):
    return {entry["slug"]: entry for entry in report_summary["collections"]}


def titles(server, slug):
    return [record["metadata"]["title"] for record in server.imported.get(slug, [])]


class TestAFullRun:
    def test_the_collections_are_made_and_linked(self, server, tmp_path):
        run(tmp_path)
        assert sorted(server.collections) == ["inst-journal", "inst-mini", "inst-top"]
        assert server.collections["inst-journal"]["parent"] == "inst-top"
        assert server.collections["inst-mini"]["parent"] == "inst-top"
        assert server.collections["inst-top"]["title"] == "Top"

    def test_each_workbooks_records_are_in_its_own_collection(self, server, tmp_path):
        run(tmp_path)
        assert titles(server, "inst-journal") == ["Giving It Away", "Second Paper"]
        assert titles(server, "inst-mini") == ["First Item", 'Second, "quoted"']
        assert "inst-top" not in server.imported

    def test_the_run_succeeds(self, server, tmp_path):
        report = run(tmp_path)
        assert report.success
        assert report.failures == []
        assert not report.dry_run

    def test_a_conversion_directorys_root_holds_only_record_files(self, server, tmp_path):
        run(tmp_path)
        out = tmp_path / "out"
        assert sorted(p.name for p in out.iterdir()) == [
            "inst-journal", "inst-mini", "logs",
        ]
        assert sorted(p.name for p in (out / "inst-journal").iterdir()) == [
            "fac_journ.json", "logs", "receipts",
        ]
        for path in (out / "inst-journal").glob("*.json"):
            assert isinstance(json.loads(path.read_text()), list)

    def test_the_conversion_log_and_receipts_are_in_their_directories(self, server, tmp_path):
        run(tmp_path)
        journal = tmp_path / "out" / "inst-journal"
        assert sorted(p.name for p in (journal / "logs").iterdir()) == [
            "conversion-log.json", "conversion-log.txt", "report.json",
        ]
        receipts = json.loads((journal / "receipts" / "fac_journ.receipts.json").read_text())
        assert receipts["2404130"]["record_url"] == f"{HOST}/records/kc-2404130"

    def test_the_run_leaves_a_log_a_failures_list_and_a_summary(self, server, tmp_path):
        report = run(tmp_path)
        logs = tmp_path / "out" / "logs"
        assert report.log_path == logs / "import-20261201-101500.log"
        assert report.failures_path == logs / "import-20261201-101500.failures.csv"
        assert report.summary_path == logs / "import-20261201-101500.summary.json"
        assert report.log_path.read_text().strip()

    def test_the_failures_list_has_only_its_header_when_nothing_failed(self, server, tmp_path):
        report = run(tmp_path)
        assert failure_rows(report) == []
        header = report.failures_path.read_text().splitlines()[0]
        assert header == "collection,file,import_recid,title,state,reason"

    def test_the_summary_counts_every_collection(self, server, tmp_path):
        found = summary(run(tmp_path))
        assert found["success"] is True
        assert found["dry_run"] is False
        assert found["server"] == HOST
        collections = by_slug(found)
        assert collections["inst-top"]["state"] == "created"
        assert collections["inst-top"]["converted"] == 0
        journal = collections["inst-journal"]
        assert (journal["state"], journal["link"]) == ("created", "linked")
        assert (journal["converted"], journal["imported"], journal["failed"],
                journal["not_sent"]) == (2, 2, 0, 0)
        assert [f["file"] for f in journal["files"]] == ["fac_journ.json"]
        assert journal["files"][0]["imported"] == 2

    def test_a_second_run_uses_the_collections_that_are_there(self, server, tmp_path):
        run(tmp_path)
        again = run(tmp_path, stamp="20261201-111500")
        assert again.success
        assert sorted(server.collections) == ["inst-journal", "inst-mini", "inst-top"]
        assert by_slug(summary(again))["inst-journal"]["state"] == "existing"

    def test_two_runs_keep_their_own_logs(self, server, tmp_path):
        first = run(tmp_path)
        second = run(tmp_path, stamp="20261201-111500")
        assert first.log_path != second.log_path
        assert first.log_path.is_file()
        assert second.log_path.is_file()

    def test_the_key_is_in_no_file_the_run_writes(self, server, tmp_path):
        server.reject = {"2404130": TITLE_MISSING}
        manifest_upload = UploadSettings(debug=True, all_or_none=False)
        run(tmp_path, TOP, replace(JOURNAL, upload=manifest_upload),
            replace(MINI, upload=manifest_upload))
        for path in (tmp_path / "out").rglob("*"):
            if path.is_file():
                assert KEY not in path.read_text(encoding="utf-8", errors="replace"), path


class TestSettingsReachTheStages:
    def test_upload_settings_reach_the_server(self, server, tmp_path):
        upload = UploadSettings(all_or_none=False, notify_record_owners=True, batch=1)
        run(tmp_path, TOP, replace(JOURNAL, upload=upload))
        assert server.received == [["2404130"], ["2404131"]]
        assert all(form["all_or_none"] == "false" for form in server.forms)
        assert all(form["notify_record_owners"] == "true" for form in server.forms)

    def test_a_collection_that_restricts_files_sends_every_record_restricted(
        self, server, tmp_path
    ):
        restricted = replace(JOURNAL, access=CollectionAccess(files="restricted"))
        run(tmp_path, TOP, restricted, MINI)
        assert [r["access"]["files"] for r in server.imported["inst-journal"]] == [
            "restricted", "restricted",
        ]
        assert all(
            (r.get("access") or {}).get("files") != "restricted"
            for r in server.imported["inst-mini"]
        )

    def test_a_restricted_collection_is_created_restricted(self, server, tmp_path):
        restricted = replace(JOURNAL, access=CollectionAccess(visibility="restricted"))
        run(tmp_path, TOP, restricted)
        assert server.collections["inst-journal"]["access"]["visibility"] == "restricted"

    def test_debug_writes_a_transcript_and_payloads_out_of_the_root(self, server, tmp_path):
        run(tmp_path, TOP, replace(JOURNAL, upload=UploadSettings(debug=True)))
        journal = tmp_path / "out" / "inst-journal"
        assert sorted(p.name for p in journal.iterdir()) == [
            "fac_journ.json", "logs", "payloads", "receipts",
        ]
        assert (journal / "logs" / "fac_journ.debug.log").read_text().strip()
        assert list((journal / "payloads").glob("fac_journ*.payload.json"))

    def test_the_as_of_date_reaches_conversion(self, server, tmp_path):
        run(tmp_path)
        report = json.loads(
            (tmp_path / "out" / "inst-journal" / "logs" / "report.json").read_text()
        )
        assert report["as_of"] == "2026-07-28"


MEDIA_LINK = "https://media.example.org/media/talk/1_abcdefgh"


def a_talk_with_media(tmp_path, **convert):
    """A collection whose one row links to a recording, the profile that
    says so, and a media cache that already holds the recording."""
    from bepress_importer.media import FILE, MediaCache, MediaOutcome

    (tmp_path / "talks.csv").write_text(
        "context_key,title,multimedia_url,author1_fname,author1_lname\n"
        f"77,A talk,{MEDIA_LINK},Ada,Lovelace\n"
    )
    (tmp_path / "talks.toml").write_text('''
[profile]
name = "talks"
[media]
column = "multimedia_url"
[defaults]
record_id.column = "context_key"
[[sheet]]
match = "*"
collection = "talks"
[sheet.resource_type]
constant = "presentation-other"
[[sheet.field]]
source = "title"
target = "/metadata/title"
''')
    cache = MediaCache(tmp_path / "my-media")
    cache.directory(MEDIA_LINK).mkdir(parents=True)
    (cache.directory(MEDIA_LINK) / "Talk.mp4").write_bytes(b"the recording")
    cache.put(MEDIA_LINK, MediaOutcome(FILE, name="Talk.mp4", size=13, via="yt-dlp (Kaltura)"))
    settings = ConvertSettings(
        profile=str(tmp_path / "talks.toml"), as_of="2026-07-28",
        media_cache=str(tmp_path / "my-media"), tools=str(tmp_path / "tools"), **convert,
    )
    return CollectionSpec(
        name="Talks", slug="inst-talks", parent="inst-top",
        file=str(tmp_path / "talks.csv"), convert=settings,
    )


class TestMedia:
    def test_a_recording_in_the_media_cache_is_uploaded_with_its_record(self, server, tmp_path):
        run(tmp_path, TOP, a_talk_with_media(tmp_path, media_fetch=False))
        assert server.files["inst-talks"] == {"Talk.mp4": b"the recording"}
        (record,) = server.imported["inst-talks"]
        assert {"identifier": MEDIA_LINK, "scheme": "url"} in record["metadata"]["identifiers"]

    def test_with_fetching_off_an_unknown_link_is_kept_as_a_link(self, server, tmp_path):
        talks = a_talk_with_media(tmp_path, media_fetch=False)
        talks = replace(talks, convert=replace(talks.convert, media_cache=str(tmp_path / "empty")))
        run(tmp_path, TOP, talks)
        (record,) = server.imported["inst-talks"]
        assert {"identifier": MEDIA_LINK, "scheme": "url"} in record["metadata"]["identifiers"]
        assert "inst-talks" not in server.files
        assert not (tmp_path / "tools").exists()


class TestADryRunAndMedia:
    @pytest.fixture
    def asked(self, monkeypatch):
        """The addresses the importer tries to look at, none of which answers."""
        from bepress_importer import media, tools

        asked = []

        def look(self, url):
            asked.append(url)
            raise media.WebError("this test has no network")

        def no_tools(directory, **kwargs):
            raise tools.ToolError("this test has no network")

        monkeypatch.setattr(media.RequestsWeb, "look", look)
        monkeypatch.setattr(tools, "ensure_ytdlp", no_tools)
        monkeypatch.setattr(tools, "ensure_ffmpeg", no_tools)
        monkeypatch.setattr(tools, "ensure_deno", no_tools)
        return asked

    def talks(self, tmp_path):
        talks = a_talk_with_media(tmp_path)  # media_fetch as the manifest defaults it: on
        return replace(talks, convert=replace(talks.convert, media_cache=str(tmp_path / "empty")))

    def test_a_dry_run_fetches_no_media(self, server, tmp_path, asked):
        run(tmp_path, TOP, self.talks(tmp_path), dry_run=True)
        assert asked == []
        assert not (tmp_path / "tools").exists()

    def test_a_dry_run_uses_media_already_in_the_cache(self, server, tmp_path, asked):
        report = run(tmp_path, TOP, a_talk_with_media(tmp_path), dry_run=True)
        (talks,) = [e for e in summary(report)["collections"] if e["slug"] == "inst-talks"]
        records = json.loads(
            (tmp_path / "out" / "inst-talks" / "talks.json").read_text(encoding="utf-8")
        )
        assert list(records[0]["files"]["entries"]) == ["Talk.mp4"]
        assert asked == [] and talks

    def test_a_real_run_does_fetch(self, server, tmp_path, asked):
        run(tmp_path, TOP, self.talks(tmp_path))
        assert asked == [MEDIA_LINK]


class TestDryRun:
    def test_nothing_on_the_server_changes(self, server, tmp_path):
        report = run(tmp_path, dry_run=True)
        assert server.writes == []
        assert server.collections == {}
        assert server.imported == {}
        assert report.dry_run

    def test_no_key_is_needed(self, server, tmp_path):
        report = run(tmp_path, key=None, dry_run=True)
        assert report.success
        assert server.writes == []

    def test_conversion_still_runs_so_the_output_can_be_looked_at(self, server, tmp_path):
        run(tmp_path, dry_run=True)
        journal = tmp_path / "out" / "inst-journal"
        assert len(json.loads((journal / "fac_journ.json").read_text())) == 2
        assert not (journal / "receipts").exists()

    def test_the_summary_says_what_would_happen(self, server, tmp_path):
        found = summary(run(tmp_path, dry_run=True))
        assert found["dry_run"] is True
        journal = by_slug(found)["inst-journal"]
        assert (journal["state"], journal["link"]) == ("would-create", "would-link")
        assert journal["converted"] == 2
        assert journal["imported"] == 0
        assert journal["files"][0]["records"] == 2

    def test_its_files_are_named_as_a_dry_runs(self, server, tmp_path):
        report = run(tmp_path, dry_run=True)
        assert report.log_path.name == "import-20261201-101500-dry-run.log"
        assert report.failures_path.name == "import-20261201-101500-dry-run.failures.csv"
        assert report.summary_path.name == "import-20261201-101500-dry-run.summary.json"

    def test_a_dry_run_after_a_real_run_reports_existing_collections(self, server, tmp_path):
        run(tmp_path)
        before = json.dumps(server.imported, sort_keys=True)
        found = summary(run(tmp_path, dry_run=True, stamp="20261201-111500"))
        assert by_slug(found)["inst-journal"]["state"] == "existing"
        assert json.dumps(server.imported, sort_keys=True) == before

    def test_a_real_run_without_a_key_is_refused_before_anything_happens(
        self, server, tmp_path
    ):
        with pytest.raises(ValueError):
            run(tmp_path, key=None)
        assert server.requests == []


class TestFailures:
    def test_a_rejected_record_is_listed_and_the_rest_go_in(self, server, tmp_path):
        server.reject = {"2404130": TITLE_MISSING}
        upload = UploadSettings(all_or_none=False)
        report = run(tmp_path, TOP, replace(JOURNAL, upload=upload), MINI)
        assert not report.success
        assert titles(server, "inst-journal") == ["Second Paper"]
        rows = failure_rows(report)
        journal_rows = [row for row in rows if row["collection"] == "inst-journal"]
        assert len(journal_rows) == 1
        assert journal_rows[0]["import_recid"] == "2404130"
        assert journal_rows[0]["title"] == "Giving It Away"
        assert journal_rows[0]["state"] == "failed"
        assert journal_rows[0]["file"] == "fac_journ.json"
        assert "Required field missing." in journal_rows[0]["reason"]

    def test_a_title_a_spreadsheet_would_run_is_written_as_text(self, server, tmp_path):
        formula = '=HYPERLINK("https://evil.example","Click")'
        exported = tmp_path / "journal.csv"
        exported.write_text(
            (FIXTURES / "journal.csv").read_text(encoding="utf-8")
            .replace("Giving It Away", '"' + formula.replace('"', '""') + '"'),
            encoding="utf-8",
        )
        server.reject = {"2404130": ["+cmd|' /C calc'!A0"]}
        journal = replace(JOURNAL, file=str(exported), upload=UploadSettings(all_or_none=False))
        report = run(tmp_path, TOP, journal)
        (row,) = failure_rows(report)
        assert row["title"] == "'" + formula
        assert row["reason"].startswith("'+")
        for value in row.values():
            assert not value.startswith(("=", "+", "-", "@"))

    def test_the_summary_counts_the_failure(self, server, tmp_path):
        server.reject = {"2404130": TITLE_MISSING}
        upload = UploadSettings(all_or_none=False)
        found = summary(run(tmp_path, TOP, replace(JOURNAL, upload=upload)))
        journal = by_slug(found)["inst-journal"]
        assert found["success"] is False
        assert (journal["imported"], journal["failed"], journal["not_sent"]) == (1, 1, 0)

    def test_a_batch_with_no_response_lists_its_records_as_not_sent(self, server, tmp_path):
        server.no_response_for = {"2404131"}
        report = run(tmp_path, TOP, replace(JOURNAL, upload=UploadSettings(batch=1)))
        assert not report.success
        rows = failure_rows(report)
        assert [(row["import_recid"], row["state"]) for row in rows] == [
            ("2404131", "not-sent"),
        ]
        assert titles(server, "inst-journal") == ["Giving It Away"]

    def test_a_conversion_that_fails_does_not_stop_the_others(self, server, tmp_path):
        wrong = replace(
            JOURNAL,
            convert=ConvertSettings(profile=str(FIXTURES / "mini_profile.toml"),
                                    as_of="2026-07-28"),
        )
        report = run(tmp_path, TOP, wrong, MINI)
        assert not report.success
        assert "inst-journal" not in server.imported
        assert titles(server, "inst-mini") == ["First Item", 'Second, "quoted"']
        rows = failure_rows(report)
        assert [(row["collection"], row["state"]) for row in rows] == [
            ("inst-journal", "conversion-failed"),
        ]
        assert rows[0]["reason"]
        assert rows[0]["reason"] in report.log_path.read_text()

    def test_a_conversion_that_crashes_is_logged_with_its_traceback(
        self, server, tmp_path, monkeypatch
    ):
        from bepress_importer import pipeline

        real = pipeline.run_conversion

        def crashing(input_file, *args, **kwargs):
            if "journal" in str(input_file):
                raise RuntimeError("the workbook exploded")
            return real(input_file, *args, **kwargs)

        monkeypatch.setattr(pipeline, "run_conversion", crashing)
        report = run(tmp_path)
        assert not report.success
        assert titles(server, "inst-mini") == ["First Item", 'Second, "quoted"']
        rows = failure_rows(report)
        assert [(row["collection"], row["state"]) for row in rows] == [
            ("inst-journal", "conversion-failed"),
        ]
        assert "the workbook exploded" in rows[0]["reason"]
        log = report.log_path.read_text()
        assert "Traceback" in log
        assert "RuntimeError: the workbook exploded" in log

    def test_an_upload_that_crashes_does_not_stop_the_others(
        self, server, tmp_path, monkeypatch
    ):
        from bepress_importer import pipeline

        real = pipeline.upload_file

        def crashing(metadata_file, collection_id, **kwargs):
            if collection_id == "inst-journal":
                raise RuntimeError("the disk is full")
            return real(metadata_file, collection_id, **kwargs)

        monkeypatch.setattr(pipeline, "upload_file", crashing)
        report = run(tmp_path)
        assert not report.success
        assert titles(server, "inst-mini") == ["First Item", 'Second, "quoted"']
        rows = failure_rows(report)
        assert [(row["collection"], row["file"], row["state"]) for row in rows] == [
            ("inst-journal", "fac_journ.json", "upload-failed"),
        ]
        assert "Traceback" in report.log_path.read_text()

    def test_a_parent_that_cannot_be_made_stops_everything_below_it(self, server, tmp_path):
        server.fail_create = {"inst-top"}
        report = run(tmp_path)
        assert not report.success
        assert server.imported == {}
        assert server.collections == {}
        rows = failure_rows(report)
        assert [(row["collection"], row["state"]) for row in rows] == [
            ("inst-top", "collection-failed"),
            ("inst-journal", "collection-failed"),
            ("inst-mini", "collection-failed"),
        ]
        assert not (tmp_path / "out" / "inst-journal").exists()

    def test_another_tree_still_goes_in(self, server, tmp_path):
        server.fail_create = {"inst-top"}
        alone = replace(MINI, slug="inst-alone", parent=None)
        report = run(tmp_path, TOP, JOURNAL, alone)
        assert not report.success
        assert titles(server, "inst-alone") == ["First Item", 'Second, "quoted"']

    def test_a_server_that_cannot_be_reached_fails_the_run_and_still_reports(
        self, server, tmp_path
    ):
        import requests

        server.error = requests.ConnectionError("no route to host")
        report = run(tmp_path)
        assert not report.success
        assert len(failure_rows(report)) == 3
        assert summary(report)["success"] is False

    def test_a_link_waiting_for_acceptance_does_not_stop_the_import(self, server, tmp_path):
        server.auto_accept = False
        report = run(tmp_path)
        assert titles(server, "inst-journal") == ["Giving It Away", "Second Paper"]
        assert by_slug(summary(report))["inst-journal"]["link"] == "requested"
        assert by_slug(summary(report))["inst-journal"]["notes"]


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


class TestRowsThatAreNotConverted:
    def test_a_row_no_section_takes_is_in_the_failures_list(self, server, tmp_path):
        report = run(tmp_path, TOP, choosy_mini(tmp_path))
        assert titles(server, "inst-mini") == ["First Item"]
        (row,) = failure_rows(report)
        assert (row["collection"], row["file"], row["import_recid"], row["state"]) == (
            "inst-mini", "mini.csv", "2404131", "not-converted",
        )
        assert row["reason"]

    def test_the_run_is_not_a_success(self, server, tmp_path):
        report = run(tmp_path, TOP, choosy_mini(tmp_path))
        assert not report.success
        assert summary(report)["success"] is False

    def test_the_summary_counts_it(self, server, tmp_path):
        report = run(tmp_path, TOP, JOURNAL, choosy_mini(tmp_path))
        collections = by_slug(summary(report))
        assert collections["inst-mini"]["not_converted"] == 1
        assert collections["inst-journal"]["not_converted"] == 0

    def test_a_dry_run_lists_it_as_well(self, server, tmp_path):
        report = run(tmp_path, TOP, choosy_mini(tmp_path), dry_run=True)
        assert [row["state"] for row in failure_rows(report)] == ["not-converted"]
        assert not report.success


class TestTheSummaryOfAConversion:
    def test_it_says_what_conversion_left_out_and_where_its_report_is(self, server, tmp_path):
        entry = by_slug(summary(run(tmp_path)))["inst-journal"]
        assert entry["unmatched_sheets"] == []
        assert entry["files_attached"] == 0
        assert entry["files_held_back"] == 0
        assert entry["files_skipped_for_size"] == 0
        assert entry["conversion_report"] == str(
            tmp_path / "out" / "inst-journal" / "logs" / "report.json"
        )


class TestAnEndThatAgreesWithItself:
    def test_an_unsuccessful_upload_with_no_record_to_blame_has_a_row(
        self, server, tmp_path, monkeypatch
    ):
        def odd(path, collection_id, **kwargs):
            return FileUpload(
                metadata_file=Path(path), collection_id=collection_id, records=1,
                outcomes=[RecordOutcome("1", "Fine", "imported")], success=False,
                message="HTTP 207: something was not right",
            )

        monkeypatch.setattr(pipeline, "upload_file", odd)
        report = run(tmp_path, TOP, JOURNAL)
        assert not report.success
        (row,) = failure_rows(report)
        assert (row["collection"], row["file"], row["state"]) == (
            "inst-journal", "fac_journ.json", "upload-failed",
        )
        assert "something was not right" in row["reason"]
        assert summary(report)["failures"] == 1

    def test_shared_record_ids_are_in_the_summary(self, server, tmp_path, monkeypatch):
        real = pipeline.upload_file

        def with_duplicates(path, collection_id, **kwargs):
            result = real(path, collection_id, **kwargs)
            result.duplicate_recids = ["2404130"]
            return result

        monkeypatch.setattr(pipeline, "upload_file", with_duplicates)
        entry = by_slug(summary(run(tmp_path, TOP, JOURNAL)))["inst-journal"]
        assert entry["files"][0]["duplicate_recids"] == ["2404130"]


class TestAStoppedRun:
    def stop_at_mini(self, monkeypatch):
        real = pipeline.upload_file

        def stopped(path, collection_id, **kwargs):
            if Path(path).name == "mini_collection.json":
                raise KeyboardInterrupt
            return real(path, collection_id, **kwargs)

        monkeypatch.setattr(pipeline, "upload_file", stopped)

    def reports(self, tmp_path):
        logs = tmp_path / "out" / "logs"
        with open(logs / "import-20261201-101500.failures.csv", newline="") as handle:
            rows = list(csv.DictReader(handle))
        return rows, json.loads((logs / "import-20261201-101500.summary.json").read_text())

    def test_it_still_leaves_its_failures_list_and_summary(
        self, server, tmp_path, monkeypatch
    ):
        self.stop_at_mini(monkeypatch)
        with pytest.raises(KeyboardInterrupt):
            run(tmp_path)
        _, told = self.reports(tmp_path)
        assert told["success"] is False
        assert told["interrupted"] is True
        assert by_slug(told)["inst-journal"]["imported"] == 2
        assert by_slug(told)["inst-mini"]["imported"] == 0

    def test_the_failures_list_says_where_it_stopped(self, server, tmp_path, monkeypatch):
        self.stop_at_mini(monkeypatch)
        with pytest.raises(KeyboardInterrupt):
            run(tmp_path)
        rows, _ = self.reports(tmp_path)
        assert [(r["collection"], r["file"], r["state"]) for r in rows] == [
            ("inst-mini", "mini_collection.json", "interrupted"),
        ]

    def test_a_run_that_finishes_is_not_marked_interrupted(self, server, tmp_path):
        assert summary(run(tmp_path))["interrupted"] is False


class TestTheKeyStaysOut:
    def everything_written(self, tmp_path):
        return "\n".join(
            path.read_text(encoding="utf-8", errors="replace")
            for path in (tmp_path / "out").rglob("*") if path.is_file()
        )

    def test_an_error_that_quotes_the_key_does_not_put_it_in_a_file_or_on_screen(
        self, server, tmp_path, monkeypatch
    ):
        def leaky(path, collection_id, **kwargs):
            raise RuntimeError(f"Invalid header value b'Bearer {KEY}'")

        monkeypatch.setattr(pipeline, "upload_file", leaky)
        shown = []
        report = run_manifest(
            a_manifest(tmp_path), api_url=HOST, api_key=KEY, echo=shown.append,
            stamp="20261201-101500",
        )
        assert not report.success
        assert [row["state"] for row in failure_rows(report)] == [
            "upload-failed", "upload-failed",
        ]
        assert KEY not in self.everything_written(tmp_path)
        assert KEY not in "\n".join(shown)

    def test_a_key_with_a_line_break_in_it_is_refused_before_anything_happens(
        self, server, tmp_path
    ):
        with pytest.raises(ValueError, match="API key") as refused:
            run(tmp_path, key=f"{KEY}\nsecond-line")
        assert KEY not in str(refused.value)
        assert server.requests == []
        assert not (tmp_path / "out").exists()

    def test_a_dry_run_refuses_such_a_key_too(self, server, tmp_path):
        with pytest.raises(ValueError, match="API key"):
            run(tmp_path, key=f"{KEY} trailing words", dry_run=True)
        assert server.requests == []


class TestStaleFiles:
    def test_a_file_left_by_an_earlier_run_is_not_uploaded(self, server, tmp_path):
        journal = tmp_path / "out" / "inst-journal"
        journal.mkdir(parents=True)
        stale = [{"metadata": {"title": "Old", "identifiers": [
            {"identifier": "999", "scheme": "import-recid"}]}, "files": {"enabled": False}}]
        (journal / "stale.json").write_text(json.dumps(stale))
        report = run(tmp_path)
        assert titles(server, "inst-journal") == ["Giving It Away", "Second Paper"]
        assert "999" not in server.recids("inst-journal")
        journal_report = next(c for c in report.collections if c.spec.slug == "inst-journal")
        assert journal_report.stale == ["stale.json"]
        assert by_slug(summary(report))["inst-journal"]["stale"] == ["stale.json"]

    def test_a_stale_file_is_left_on_disk(self, server, tmp_path):
        journal = tmp_path / "out" / "inst-journal"
        journal.mkdir(parents=True)
        (journal / "stale.json").write_text("[]")
        run(tmp_path)
        assert (journal / "stale.json").read_text() == "[]"


class TestOnly:
    def test_only_the_named_collection_is_converted_and_uploaded(self, server, tmp_path):
        report = run(tmp_path, only=("inst-mini",))
        assert report.success
        assert "inst-journal" not in server.imported
        assert titles(server, "inst-mini") == ["First Item", 'Second, "quoted"']
        assert not (tmp_path / "out" / "inst-journal").exists()

    def test_every_collection_is_still_seen_to_on_the_server(self, server, tmp_path):
        run(tmp_path, only=("inst-mini",))
        assert sorted(server.collections) == ["inst-journal", "inst-mini", "inst-top"]

    def test_a_slug_the_manifest_does_not_have_is_refused(self, server, tmp_path):
        with pytest.raises(ValueError):
            run(tmp_path, only=("inst-nope",))
        assert server.requests == []
