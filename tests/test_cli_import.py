"""Behavioural tests for the `import` command: a manifest in, an import out."""

import csv
import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from bepress_importer import kc_collections, s3, upload_client
from bepress_importer.cli import cli
from bepress_importer.upload_client import MultipartSession
from fake_kcworks import HOST, KEY, FakeKCWorks

FIXTURES = Path(__file__).parent / "fixtures"
TITLE_MISSING = [{"field": "metadata.title", "message": "Required field missing."}]

MANIFEST = """
[manifest]
name = "inst"
schema_version = 1
slug_prefix = "inst"
output = "out"

[server]
url = "{host}"
{server}

[convert]
as_of = "2026-07-28"

[upload]
all_or_none = false
{upload}

[[collection]]
name = "Top"
slug = "top"

  [[collection.subcollection]]
  name = "Journal"
  slug = "journal"
  file = "{fixtures}/journal.csv"

    [collection.subcollection.convert]
    profile = "{fixtures}/golden_profile.toml"

  [[collection.subcollection]]
  name = "Mini"
  slug = "mini"
  file = "{fixtures}/mini.csv"

    [collection.subcollection.convert]
    profile = "{fixtures}/mini_profile.toml"

    [collection.subcollection.access]
    visibility = "restricted"
    files = "restricted"
"""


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


def write_manifest(tmp_path, text=MANIFEST, host=HOST, server="", upload="", **replacements):
    text = (text.replace("{host}", host).replace("{server}", server)
            .replace("{upload}", upload).replace("{fixtures}", str(FIXTURES)))
    for old, new in replacements.items():
        text = text.replace(old, new)
    path = tmp_path / "manifest.toml"
    path.write_text(text, encoding="utf-8")
    return path


def invoke(manifest, *args, env=None):
    env = {"KCWORKS_IMPORT_API_KEY": KEY, "KCWORKS_IMPORT_API_URL": "", **(env or {})}
    return CliRunner().invoke(cli, ["import", str(manifest), *map(str, args)], env=env)


def titles(server, slug):
    return [record["metadata"]["title"] for record in server.imported.get(slug, [])]


def only_file(directory, suffix):
    (path,) = [p for p in directory.iterdir() if p.name.endswith(suffix)]
    return path


class TestImport:
    def test_a_run_makes_the_collections_and_imports_the_records(self, server, tmp_path):
        result = invoke(write_manifest(tmp_path))
        assert result.exit_code == 0, result.output
        assert sorted(server.collections) == ["inst-journal", "inst-mini", "inst-top"]
        assert server.collections["inst-journal"]["parent"] == "inst-top"
        assert titles(server, "inst-journal") == ["Giving It Away", "Second Paper"]
        assert titles(server, "inst-mini") == ["First Item", 'Second, "quoted"']

    def test_a_restricted_collection_and_its_records_files(self, server, tmp_path):
        invoke(write_manifest(tmp_path))
        assert server.collections["inst-mini"]["access"]["visibility"] == "restricted"
        assert server.collections["inst-journal"]["access"]["visibility"] == "public"
        assert [r["access"]["files"] for r in server.imported["inst-mini"]] == [
            "restricted", "restricted",
        ]

    def test_the_output_goes_where_the_manifest_says(self, server, tmp_path):
        invoke(write_manifest(tmp_path))
        assert sorted(p.name for p in (tmp_path / "out").iterdir()) == [
            "inst-journal", "inst-mini", "logs",
        ]
        summary = json.loads(only_file(tmp_path / "out" / "logs", ".summary.json").read_text())
        assert summary["success"] is True
        assert summary["server"] == HOST

    def test_a_rejected_record_exits_non_zero_and_is_listed(self, server, tmp_path):
        server.reject = {"2404131": TITLE_MISSING}
        result = invoke(write_manifest(tmp_path))
        assert result.exit_code == 1
        with open(only_file(tmp_path / "out" / "logs", ".failures.csv"), newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert sorted((row["collection"], row["import_recid"]) for row in rows) == [
            ("inst-journal", "2404131"), ("inst-mini", "2404131"),
        ]
        assert titles(server, "inst-journal") == ["Giving It Away"]

    def test_upload_settings_in_the_manifest_reach_the_server(self, server, tmp_path):
        invoke(write_manifest(tmp_path, upload="batch = 1"))
        assert [len(batch) for batch in server.received] == [1, 1, 1, 1]

    def test_only_limits_the_run_to_one_collection(self, server, tmp_path):
        result = invoke(write_manifest(tmp_path), "--only", "inst-mini")
        assert result.exit_code == 0, result.output
        assert "inst-journal" not in server.imported
        assert titles(server, "inst-mini") == ["First Item", 'Second, "quoted"']

    def test_only_with_a_slug_the_manifest_does_not_have(self, server, tmp_path):
        result = invoke(write_manifest(tmp_path), "--only", "mini")
        assert result.exit_code != 0
        assert "inst-mini" in result.output
        assert server.requests == []


class TestDryRun:
    def test_changes_nothing_and_needs_no_key(self, server, tmp_path):
        result = invoke(write_manifest(tmp_path), "--dry-run",
                        env={"KCWORKS_IMPORT_API_KEY": ""})
        assert result.exit_code == 0, result.output
        assert server.writes == []
        assert server.collections == {}
        assert server.imported == {}

    def test_writes_the_converted_files_for_inspection(self, server, tmp_path):
        invoke(write_manifest(tmp_path), "--dry-run")
        assert (tmp_path / "out" / "inst-journal" / "fac_journ.json").is_file()

    def test_uses_a_key_when_there_is_one(self, server, tmp_path):
        invoke(write_manifest(tmp_path), "--dry-run")
        assert all(
            request.headers.get("Authorization") == f"Bearer {KEY}"
            for request in server.requests
        )
        assert server.requests


class TestTheKey:
    def test_no_key_on_a_real_run_is_refused_before_any_request(self, server, tmp_path):
        result = invoke(write_manifest(tmp_path), env={"KCWORKS_IMPORT_API_KEY": ""})
        assert result.exit_code != 0
        assert "KCWORKS_IMPORT_API_KEY" in result.output
        assert server.requests == []
        assert not (tmp_path / "out").exists()

    def test_the_key_file_named_in_the_manifest(self, server, tmp_path):
        (tmp_path / "key.txt").write_text(f"{KEY}\n")
        manifest = write_manifest(tmp_path, server=f'api_key_file = "{tmp_path}/key.txt"')
        result = invoke(manifest, env={"KCWORKS_IMPORT_API_KEY": ""})
        assert result.exit_code == 0, result.output
        assert titles(server, "inst-journal") == ["Giving It Away", "Second Paper"]

    def test_the_environment_variable_named_in_the_manifest(self, server, tmp_path):
        manifest = write_manifest(tmp_path, server='api_key_env = "STAGING_KEY"')
        result = invoke(manifest, env={"KCWORKS_IMPORT_API_KEY": "", "STAGING_KEY": KEY})
        assert result.exit_code == 0, result.output

    def test_a_key_file_on_the_command_line_wins_over_the_manifest(self, server, tmp_path):
        (tmp_path / "wrong.txt").write_text("not-the-key")
        (tmp_path / "right.txt").write_text(KEY)
        manifest = write_manifest(tmp_path, server=f'api_key_file = "{tmp_path}/wrong.txt"')
        result = invoke(manifest, "--api-key-file", tmp_path / "right.txt",
                        env={"KCWORKS_IMPORT_API_KEY": ""})
        assert result.exit_code == 0, result.output

    def test_a_key_file_on_the_command_line_excuses_a_missing_one_in_the_manifest(
        self, server, tmp_path
    ):
        (tmp_path / "right.txt").write_text(KEY)
        manifest = write_manifest(tmp_path, server=f'api_key_file = "{tmp_path}/absent.txt"')
        result = invoke(manifest, "--api-key-file", tmp_path / "right.txt")
        assert result.exit_code == 0, result.output

    def test_an_environment_variable_on_the_command_line_wins(self, server, tmp_path):
        (tmp_path / "wrong.txt").write_text("not-the-key")
        manifest = write_manifest(tmp_path, server=f'api_key_file = "{tmp_path}/wrong.txt"')
        result = invoke(manifest, "--api-key-env", "OTHER_KEY",
                        env={"KCWORKS_IMPORT_API_KEY": "", "OTHER_KEY": KEY})
        assert result.exit_code == 0, result.output

    def test_a_key_file_that_is_not_there_is_refused(self, server, tmp_path):
        result = invoke(write_manifest(tmp_path), "--api-key-file", tmp_path / "absent.txt")
        assert result.exit_code != 0
        assert server.requests == []

    def test_an_empty_key_file_is_refused_before_any_request(self, server, tmp_path):
        (tmp_path / "empty.txt").write_text("\n")
        result = invoke(write_manifest(tmp_path), "--api-key-file", tmp_path / "empty.txt")
        assert result.exit_code != 0
        assert "empty.txt" in result.output
        assert server.requests == []
        assert not (tmp_path / "out").exists()

    def test_a_key_file_with_more_than_the_key_in_it_is_refused(self, server, tmp_path):
        (tmp_path / "two-lines.txt").write_text(f"{KEY}\nstaging, made in November\n")
        result = invoke(write_manifest(tmp_path), "--api-key-file", tmp_path / "two-lines.txt")
        assert result.exit_code != 0
        assert "two-lines.txt" in result.output
        assert KEY not in result.output
        assert server.requests == []
        assert not (tmp_path / "out").exists()

    def test_a_dry_run_refuses_such_a_key_file_too(self, server, tmp_path):
        (tmp_path / "two-lines.txt").write_text(f"{KEY}\nstaging\n")
        result = invoke(write_manifest(tmp_path), "--dry-run",
                        "--api-key-file", tmp_path / "two-lines.txt")
        assert result.exit_code != 0
        assert KEY not in result.output
        assert server.requests == []

    def test_a_key_in_the_environment_with_a_space_in_it_is_refused(self, server, tmp_path):
        result = invoke(write_manifest(tmp_path),
                        env={"KCWORKS_IMPORT_API_KEY": f"{KEY} oops"})
        assert result.exit_code != 0
        assert "KCWORKS_IMPORT_API_KEY" in result.output
        assert KEY not in result.output
        assert server.requests == []

    def test_the_key_is_never_printed(self, server, tmp_path):
        server.reject = {"2404131": TITLE_MISSING}
        result = invoke(write_manifest(tmp_path, upload="debug = true"))
        assert KEY not in result.output


class TestTheServer:
    def test_the_command_line_overrides_the_manifests_server(self, server, tmp_path):
        manifest = write_manifest(tmp_path, host="https://elsewhere.example.org")
        result = invoke(manifest, "--api-url", HOST)
        assert result.exit_code == 0, result.output
        assert all(request.url.startswith(HOST) for request in server.requests)

    def test_no_server_anywhere_is_refused(self, server, tmp_path):
        manifest = write_manifest(tmp_path, **{f'url = "{HOST}"': ""})
        result = invoke(manifest, env={"KCWORKS_IMPORT_API_URL": HOST})
        assert result.exit_code != 0
        assert "[server]" in result.output
        assert server.requests == []

    def test_production_is_refused_without_its_own_confirmation(self, server, tmp_path):
        manifest = write_manifest(tmp_path, host="https://works.hcommons.org")
        result = invoke(manifest)
        assert result.exit_code != 0
        assert "--yes-i-want-to-run-this-on-production" in result.output
        assert server.requests == []

    def test_production_goes_ahead_when_confirmed(self, server, tmp_path):
        manifest = write_manifest(tmp_path, host="https://works.hcommons.org")
        result = invoke(manifest, "--yes-i-want-to-run-this-on-production")
        assert result.exit_code == 0, result.output
        assert titles(server, "inst-journal") == ["Giving It Away", "Second Paper"]

    def test_a_dry_run_on_production_needs_no_confirmation(self, server, tmp_path):
        manifest = write_manifest(tmp_path, host="https://works.hcommons.org")
        result = invoke(manifest, "--dry-run")
        assert result.exit_code == 0, result.output
        assert server.writes == []


class TestABadManifest:
    def test_every_problem_is_named_and_nothing_is_touched(self, server, tmp_path):
        manifest = write_manifest(
            tmp_path, upload="batchsize = 3",
            **{f"{FIXTURES}/journal.csv": f"{tmp_path}/absent.csv"},
        )
        result = invoke(manifest)
        assert result.exit_code != 0
        assert "batchsize" in result.output
        assert "absent.csv" in result.output
        assert server.requests == []
        assert not (tmp_path / "out").exists()

    def test_a_mistyped_key_and_no_server_are_both_named(self, server, tmp_path):
        manifest = write_manifest(
            tmp_path, upload="batchsize = 3", **{f'url = "{HOST}"': ""},
        )
        result = invoke(manifest)
        assert result.exit_code != 0
        assert "batchsize" in result.output
        assert "[server]" in result.output
        assert server.requests == []

    def test_a_missing_workbook_and_a_missing_profile_are_both_named(self, server, tmp_path):
        manifest = write_manifest(tmp_path, **{
            f"{FIXTURES}/journal.csv": f"{tmp_path}/absent.csv",
            f"{FIXTURES}/mini_profile.toml": f"{tmp_path}/absent.toml",
        })
        result = invoke(manifest)
        assert result.exit_code != 0
        assert "absent.csv" in result.output
        assert "absent.toml" in result.output
        assert server.requests == []
        assert not (tmp_path / "out").exists()

    def test_a_dry_run_checks_the_manifest_too(self, server, tmp_path):
        manifest = write_manifest(tmp_path, **{
            f"{FIXTURES}/journal.csv": f"{tmp_path}/absent.csv",
        })
        result = invoke(manifest, "--dry-run")
        assert result.exit_code != 0
        assert "absent.csv" in result.output

    def test_a_manifest_that_is_not_there(self, server, tmp_path):
        result = invoke(tmp_path / "nope.toml")
        assert result.exit_code != 0
