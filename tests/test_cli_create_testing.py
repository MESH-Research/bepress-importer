"""Behavioural tests for the `create-testing` command: a manifest in, a
folder to check the import with out."""

import pytest
import requests
from click.testing import CliRunner

from bepress_importer import kc_collections
from bepress_importer.cli import cli
from bepress_importer.testing.scaffold import DATA_FILE, MARKER
from fake_kcworks import HOST, KEY
from test_testing_create import (
    ARTICLE,
    data,
    imported,
    keys,
    kinds,
    make_world,
    meta,
    restrict_files,
    tree,
    write_manifest,
)


@pytest.fixture
def world(tmp_path, monkeypatch):
    made = make_world(tmp_path, monkeypatch)
    monkeypatch.setattr(kc_collections, "make_session", made.server.session)
    monkeypatch.chdir(tmp_path)
    return made


def invoke(world, *args, env=None, manifest=None, target=True):
    env = {"KCWORKS_IMPORT_API_KEY": KEY, "KCWORKS_IMPORT_API_URL": "", **(env or {})}
    where = ["--app-directory", str(world.target)] if target else []
    return CliRunner().invoke(
        cli, ["create-testing", *where, str(manifest or world.manifest), *map(str, args)],
        env=env,
    )


def untouched(world) -> bool:
    return world.server.requests == [] and not world.target.exists()


class TestCreating:
    def test_a_run_writes_the_folder(self, world):
        result = invoke(world)
        assert result.exit_code == 0, result.output
        assert (world.target / MARKER).is_file()
        assert (world.target / DATA_FILE).is_file()
        assert meta(world.target)["title"] == "Inst import check"
        assert len(keys(world.target)) == 13

    def test_it_says_what_it_read_for_each_collection(self, world):
        result = invoke(world)
        journal = next(line for line in result.output.splitlines()
                       if "inst-journal" in line and "sampled" in line)
        mini = next(line for line in result.output.splitlines()
                    if "inst-mini" in line and "sampled" in line)
        for word in ("rows", "records", "matched", "sampled"):
            assert word in journal
        for number in ("52", "50", "10"):
            assert number in journal.replace(",", " ").split(), journal
        for number in ("4", "3"):
            assert number in mini.replace(",", " ").split(), mini

    def test_it_says_what_did_not_pair_up(self, world):
        result = invoke(world)
        assert [line for line in result.output.splitlines()
                if "inst-mini" in line and "without" in line], result.output

    def test_it_ends_with_what_to_do_next(self, world):
        result = invoke(world)
        closing = result.output[result.output.index("sampled"):]
        assert f"cd {world.target}" in closing
        assert "TESTING_PASSWORD" in closing
        assert "docker compose up" in closing
        assert "README.md" in closing

    def test_nothing_on_the_server_is_changed(self, world):
        invoke(world)
        assert world.server.requests
        assert world.server.writes == []

    def test_the_folder_is_made_where_the_command_was_run(self, world, tmp_path):
        result = CliRunner().invoke(
            cli, ["create-testing", "--app-directory=test-framework-inst",
                  str(world.manifest)],
            env={"KCWORKS_IMPORT_API_KEY": KEY},
        )
        assert result.exit_code == 0, result.output
        assert (tmp_path / "test-framework-inst" / DATA_FILE).is_file()

    def test_production_can_be_read_without_a_confirmation(self, world):
        manifest = write_manifest(world.files, host="https://works.hcommons.org")
        result = invoke(world, manifest=manifest)
        assert result.exit_code == 0, result.output
        assert meta(world.target)["server_url"] == "https://works.hcommons.org"
        assert world.server.writes == []


class TestOptions:
    def test_the_folder_must_be_named(self, world):
        result = invoke(world, target=False)
        assert result.exit_code == 2
        assert "--app-directory" in result.output
        assert world.server.requests == []

    def test_per_kind_and_percent(self, world):
        result = invoke(world, "--per-kind", "1", "--percent", "0")
        assert result.exit_code == 0, result.output
        assert set(kinds(world.target).values()) == {1}
        assert int(meta(world.target)["per_kind"]) == 1
        assert float(meta(world.target)["percent"]) == 0

    def test_a_share_with_a_fraction_in_it(self, world):
        result = invoke(world, "--percent", "12.5")
        assert result.exit_code == 0, result.output
        assert kinds(world.target)[("inst-journal", "fac_journ", ARTICLE)] == 5
        assert float(meta(world.target)["percent"]) == 12.5

    @pytest.mark.parametrize("option, value", [
        ("--per-kind", "-1"), ("--per-kind", "several"), ("--percent", "101"),
        ("--percent", "-5"),
    ])
    def test_a_number_that_cannot_be_meant_is_refused(self, world, option, value):
        result = invoke(world, option, value)
        assert result.exit_code == 2
        assert option in result.output
        assert untouched(world)

    def test_seed(self, world):
        invoke(world)
        first = keys(world.target)
        result = invoke(world, "--seed", "another")
        assert result.exit_code == 0, result.output
        assert keys(world.target) != first
        assert meta(world.target)["seed"] == "another"

    def test_only_limits_the_collections_read(self, world):
        result = invoke(world, "--only", "inst-mini")
        assert result.exit_code == 0, result.output
        rows = data(world.target).execute(
            "SELECT slug, rows_read, sampled FROM collections ORDER BY position").fetchall()
        assert [tuple(row) for row in rows] == [
            ("inst-top", 0, 0), ("inst-journal", 0, 0), ("inst-mini", 4, 3),
        ]

    def test_only_with_a_slug_the_manifest_does_not_have(self, world):
        result = invoke(world, "--only", "mini")
        assert result.exit_code != 0
        assert "inst-mini" in result.output
        assert "Nothing was contacted or written." in result.output
        assert untouched(world)

    def test_only_with_a_collection_that_has_no_workbook(self, world):
        result = invoke(world, "--only", "inst-top")
        assert result.exit_code != 0
        assert "--only inst-top" in result.output
        assert "no workbook" in result.output
        assert "inst-journal" in result.output and "inst-mini" in result.output
        assert "Nothing was contacted or written." in result.output
        assert untouched(world)

    def test_only_with_a_slug_the_manifest_does_not_have_is_named_once(self, world):
        result = invoke(world, "--only", "nowhere")
        assert result.output.count("--only nowhere") == 1

    def test_only_into_a_folder_made_earlier_says_what_becomes_of_the_data(self, world):
        invoke(world)
        result = invoke(world, "--only", "inst-mini")
        assert result.exit_code == 0, result.output
        assert [line for line in result.output.splitlines() if line.startswith("--only")]
        assert {key.split(":")[0] for key in keys(world.target)} == {"inst-mini"}

    def test_withhold_keeps_a_columns_values_out_of_the_folder(self, world):
        result = invoke(world, "--per-kind", "40", "--withhold", "author*_email",
                        "--withhold", "author1_lname")
        assert result.exit_code == 0, result.output
        content = (world.target / DATA_FILE).read_bytes()
        assert b"@example.edu" not in content
        assert b"Lindqvist" not in content

    def test_the_command_line_overrides_the_manifests_server(self, world):
        manifest = write_manifest(world.files, host="https://elsewhere.example.org")
        result = invoke(world, "--api-url", HOST, manifest=manifest)
        assert result.exit_code == 0, result.output
        assert all(request.url.startswith(HOST) for request in world.server.requests)
        assert meta(world.target)["server_url"] == HOST


class TestTheKey:
    def test_a_key_at_hand_is_used(self, world):
        world.server.restricted = {"kc-inst-journal-2010"}
        result = invoke(world)
        assert result.exit_code == 0, result.output
        assert all(request.headers.get("Authorization") == f"Bearer {KEY}"
                   for request in world.server.requests)
        assert data(world.target).execute(
            "SELECT server_records FROM collections WHERE slug = 'inst-journal'"
        ).fetchone()[0] == 50

    def test_no_key_is_needed(self, world):
        world.server.restricted = {"kc-inst-journal-2010"}
        result = invoke(world, env={"KCWORKS_IMPORT_API_KEY": ""})
        assert result.exit_code == 0, result.output
        assert all("Authorization" not in request.headers
                   for request in world.server.requests)
        assert "restricted" in result.output
        assert data(world.target).execute(
            "SELECT server_records FROM collections WHERE slug = 'inst-journal'"
        ).fetchone()[0] == 49

    def test_a_key_the_server_refuses_for_reading_does_not_stop_the_run(self, world):
        world.server.search_refuses_key = True
        result = invoke(world)
        assert result.exit_code == 0, result.output
        assert "restricted records" in result.output
        assert "files" in result.output[result.output.index("restricted records"):]

    def test_with_the_key_nothing_is_said_to_be_missing(self, world):
        result = invoke(world)
        assert "restricted records" not in result.output

    def test_with_the_key_the_files_of_a_restricted_record_are_listed(self, world):
        restrict_files(world.server, "kc-inst-mini-2")
        result = invoke(world)
        assert result.exit_code == 0, result.output
        assert [file["name"] for file in imported(world.target, "inst-mini:2")["files"]] == [
            "thesis.pdf",
        ]
        assert [line for line in result.output.splitlines()
                if "file list" in line and "1 " in line], result.output
        assert world.server.writes == []

    def test_without_a_key_they_are_not_and_the_run_says_so(self, world):
        restrict_files(world.server, "kc-inst-mini-2")
        result = invoke(world, env={"KCWORKS_IMPORT_API_KEY": ""})
        assert result.exit_code == 0, result.output
        assert imported(world.target, "inst-mini:2")["files"] == []
        assert [line for line in result.output.splitlines()
                if "file list" in line and "1 " in line and "key" in line], result.output

    def test_the_key_file_named_in_the_manifest(self, world, tmp_path):
        (tmp_path / "key.txt").write_text(f"{KEY}\n")
        manifest = write_manifest(world.files, server=f'api_key_file = "{tmp_path}/key.txt"')
        result = invoke(world, manifest=manifest, env={"KCWORKS_IMPORT_API_KEY": ""})
        assert result.exit_code == 0, result.output
        assert all(request.headers.get("Authorization") == f"Bearer {KEY}"
                   for request in world.server.requests)

    def test_the_environment_variable_named_in_the_manifest(self, world):
        manifest = write_manifest(world.files, server='api_key_env = "STAGING_KEY"')
        result = invoke(world, manifest=manifest,
                        env={"KCWORKS_IMPORT_API_KEY": "", "STAGING_KEY": KEY})
        assert result.exit_code == 0, result.output
        assert all(request.headers.get("Authorization") == f"Bearer {KEY}"
                   for request in world.server.requests)

    def test_a_key_file_on_the_command_line_wins_over_the_manifest(self, world, tmp_path):
        (tmp_path / "right.txt").write_text(KEY)
        manifest = write_manifest(
            world.files, server=f'api_key_file = "{tmp_path}/absent.txt"')
        result = invoke(world, "--api-key-file", tmp_path / "right.txt", manifest=manifest,
                        env={"KCWORKS_IMPORT_API_KEY": ""})
        assert result.exit_code == 0, result.output
        assert all(request.headers.get("Authorization") == f"Bearer {KEY}"
                   for request in world.server.requests)

    def test_an_environment_variable_on_the_command_line_wins(self, world):
        result = invoke(world, "--api-key-env", "OTHER_KEY",
                        env={"KCWORKS_IMPORT_API_KEY": "not-the-key", "OTHER_KEY": KEY})
        assert result.exit_code == 0, result.output
        assert all(request.headers.get("Authorization") == f"Bearer {KEY}"
                   for request in world.server.requests)

    def test_a_key_file_that_is_not_there_is_refused(self, world, tmp_path):
        result = invoke(world, "--api-key-file", tmp_path / "absent.txt")
        assert result.exit_code != 0
        assert "absent.txt" in result.output
        assert untouched(world)

    def test_a_key_file_with_more_than_the_key_in_it_is_refused(self, world, tmp_path):
        (tmp_path / "two-lines.txt").write_text(f"{KEY}\nstaging, made in November\n")
        result = invoke(world, "--api-key-file", tmp_path / "two-lines.txt")
        assert result.exit_code != 0
        assert "two-lines.txt" in result.output
        assert KEY not in result.output
        assert untouched(world)

    def test_the_key_is_never_printed_or_written(self, world):
        result = invoke(world)
        assert KEY not in result.output
        for content in tree(world.target).values():
            assert KEY.encode() not in content

    def test_the_key_is_not_printed_when_the_server_cannot_be_reached(self, world):
        world.server.search_error = requests.ConnectionError(f"bad header Bearer {KEY}")
        result = invoke(world)
        assert result.exit_code == 1
        assert KEY not in result.output
        assert "inst-journal" in result.output


class TestRefusals:
    def test_a_folder_holding_something_else_is_refused(self, world):
        world.target.mkdir()
        (world.target / "notes.txt").write_text("mine")
        result = invoke(world)
        assert result.exit_code != 0
        assert str(world.target) in result.output
        assert "Nothing was contacted or written." in result.output
        assert tree(world.target) == {"notes.txt": b"mine"}
        assert world.server.requests == []

    def test_a_link_to_nothing_in_the_folders_place_is_refused(self, world, tmp_path):
        world.target.symlink_to(tmp_path / "gone")
        result = invoke(world)
        assert result.exit_code != 0
        assert str(world.target) in result.output
        assert "Nothing was contacted or written." in result.output
        assert world.server.requests == []
        assert not (tmp_path / "gone").exists()

    def test_a_manifest_problem_and_a_missing_workbook_are_both_named(self, world):
        manifest = write_manifest(world.files, server="colour = 3")
        (world.files / "mini.csv").unlink()
        result = invoke(world, manifest=manifest)
        assert result.exit_code != 0
        assert "colour" in result.output
        assert "mini.csv" in result.output
        assert "Nothing was contacted or written." in result.output
        assert untouched(world)

    def test_every_problem_is_named_at_once(self, world):
        (world.files / "mini.csv").unlink()
        world.target.mkdir()
        (world.target / "notes.txt").write_text("mine")
        result = invoke(world, "--only", "nowhere")
        assert result.exit_code != 0
        for named in ("mini.csv", str(world.target), "nowhere"):
            assert named in result.output
        assert world.server.requests == []

    def test_no_server_anywhere_is_refused(self, world):
        manifest = write_manifest(world.files, **{f'url = "{HOST}"': ""})
        result = invoke(world, manifest=manifest, env={"KCWORKS_IMPORT_API_URL": HOST})
        assert result.exit_code != 0
        assert "[server]" in result.output
        assert untouched(world)

    def test_a_manifest_that_is_not_there(self, world, tmp_path):
        result = invoke(world, manifest=tmp_path / "nope.toml")
        assert result.exit_code != 0
        assert untouched(world)

    def test_a_server_failure_exits_non_zero_and_leaves_no_folder(self, world):
        del world.server.collections["inst-mini"]
        result = invoke(world)
        assert result.exit_code == 1
        assert "inst-mini" in result.output
        assert "Nothing was written." in result.output
        assert not world.target.exists()

    def test_a_workbook_of_the_wrong_kind_exits_non_zero_and_leaves_no_folder(self, world):
        (world.files / "mini.csv").write_text("title,price\nA thing,3\n", encoding="utf-8")
        result = invoke(world)
        assert result.exit_code == 1
        assert "mini" in result.output
        assert untouched(world)


class TestMakingItAgain:
    def test_a_folder_made_earlier_is_refreshed_and_keeps_what_was_added(self, world):
        invoke(world)
        (world.target / ".git").mkdir()
        (world.target / ".git" / "config").write_text("[core]\n")
        (world.target / ".env").write_text("TESTING_PASSWORD=hunter2\n")
        first = keys(world.target)
        result = invoke(world, "--per-kind", "5")
        assert result.exit_code == 0, result.output
        assert (world.target / ".git" / "config").read_text() == "[core]\n"
        assert (world.target / ".env").read_text() == "TESTING_PASSWORD=hunter2\n"
        assert set(first) < set(keys(world.target))
