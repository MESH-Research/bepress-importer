"""Behavioural tests for where logs, replay payloads and receipts are kept.

The root of a conversion directory must hold record files only.
"""

import json
from pathlib import Path

from click.testing import CliRunner

from bepress_importer import upload_client
from bepress_importer.cli import cli
from bepress_importer.layout import logs_dir, payload_path, receipts_path
from test_upload import RECORDS, SUCCESS_RESPONSE
from test_upload_client import FakeTransport, session_with

FIXTURES = Path(__file__).parent / "fixtures"


class TestPaths:
    def test_logs_are_in_a_logs_directory_of_the_output(self, tmp_path):
        assert logs_dir(tmp_path / "out") == tmp_path / "out" / "logs"

    def test_logs_dir_accepts_a_plain_string(self):
        assert logs_dir("out") == Path("out") / "logs"

    def test_a_payload_sits_in_payloads_beside_the_metadata_file(self, tmp_path):
        assert payload_path(tmp_path / "coll.json") == tmp_path / "payloads" / "coll.payload.json"

    def test_a_batch_payload_is_numbered(self, tmp_path):
        assert payload_path(tmp_path / "coll.json", batch=7) == (
            tmp_path / "payloads" / "coll.batch-07.payload.json"
        )

    def test_batch_numbers_are_padded_to_the_given_width(self, tmp_path):
        assert payload_path(tmp_path / "coll.json", batch=7, width=3).name == (
            "coll.batch-007.payload.json"
        )

    def test_receipts_sit_in_receipts_beside_the_metadata_file(self, tmp_path):
        assert receipts_path(tmp_path / "coll.json") == (
            tmp_path / "receipts" / "coll.receipts.json"
        )

    def test_a_dotted_file_name_keeps_all_but_its_extension(self, tmp_path):
        assert receipts_path(tmp_path / "a.b.json").name == "a.b.receipts.json"


def names(directory):
    return sorted(path.name for path in directory.iterdir())


class TestConvertLayout:
    def convert(self, out):
        return CliRunner().invoke(cli, [
            "convert", str(FIXTURES / "journal.csv"),
            "--profile", str(FIXTURES / "golden_profile.toml"),
            "-o", str(out), "--as-of", "2026-07-28",
        ])

    def test_the_root_holds_only_record_files_and_the_logs_directory(self, tmp_path):
        result = self.convert(tmp_path / "out")
        assert result.exit_code == 0, result.output
        assert names(tmp_path / "out") == ["fac_journ.json", "logs"]

    def test_the_log_and_the_report_are_in_logs(self, tmp_path):
        self.convert(tmp_path / "out")
        assert names(tmp_path / "out" / "logs") == [
            "conversion-log.json", "conversion-log.txt", "report.json",
        ]

    def test_every_json_file_in_the_root_is_an_array_of_records(self, tmp_path):
        self.convert(tmp_path / "out")
        for path in (tmp_path / "out").glob("*.json"):
            assert isinstance(json.loads(path.read_text()), list)


class TestUploadLayout:
    def upload(self, tmp_path, monkeypatch, *extra):
        metadata = tmp_path / "coll.json"
        metadata.write_text(json.dumps(RECORDS))
        transport = FakeTransport(201, SUCCESS_RESPONSE)
        monkeypatch.setattr(upload_client, "make_session", lambda: session_with(transport))
        return CliRunner().invoke(
            cli, ["upload-client", str(metadata), "--collection-id", "coll-1", *extra],
            env={"KCWORKS_IMPORT_API_KEY": "k", "KCWORKS_IMPORT_API_URL": ""},
        )

    def test_receipts_go_to_the_receipts_directory(self, tmp_path, monkeypatch):
        result = self.upload(tmp_path, monkeypatch)
        assert result.exit_code == 0, result.output
        assert names(tmp_path) == ["coll.json", "receipts"]
        receipts = json.loads((tmp_path / "receipts" / "coll.receipts.json").read_text())
        assert receipts["10"]["record_id"]

    def test_an_earlier_runs_receipts_are_kept_in_the_same_directory(self, tmp_path, monkeypatch):
        self.upload(tmp_path, monkeypatch)
        first = (tmp_path / "receipts" / "coll.receipts.json").read_bytes()
        self.upload(tmp_path, monkeypatch)
        assert names(tmp_path) == ["coll.json", "receipts"]
        kept = [p for p in (tmp_path / "receipts").iterdir() if p.name != "coll.receipts.json"]
        assert [path.read_bytes() for path in kept] == [first]

    def test_a_replay_payload_goes_to_the_payloads_directory(self, tmp_path, monkeypatch):
        result = self.upload(tmp_path, monkeypatch, "--debug")
        assert result.exit_code == 0, result.output
        assert names(tmp_path) == ["coll.json", "payloads", "receipts"]
        assert names(tmp_path / "payloads") == ["coll.payload.json"]

    def test_batch_payloads_go_to_the_payloads_directory(self, tmp_path, monkeypatch):
        result = self.upload(tmp_path, monkeypatch, "--debug", "--batch", "1")
        assert result.exit_code == 0, result.output
        assert names(tmp_path) == ["coll.json", "payloads", "receipts"]
        assert names(tmp_path / "payloads") == ["coll.batch-1.payload.json"]
