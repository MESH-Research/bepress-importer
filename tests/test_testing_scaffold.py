"""Behavioural tests for copying the base testing app into a folder of its own."""

import json
import shutil
from pathlib import Path

import pytest

from bepress_importer.testing import scaffold
from bepress_importer.testing.scaffold import (
    DATA_FILE,
    MARKER,
    ScaffoldError,
    check_target,
    template_dir,
    write_app,
)

DETAILS = {"manifest": "inst", "server_url": "https://works.example.org",
           "generated_at": "2026-12-04T10:00:00+00:00", "importer_version": "1.2.3"}
PNG = b"\x89PNG\r\n\x1a\n\x00\xff\xfe binary"


def put(root: Path, files: dict[str, str | bytes]) -> Path:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    return root


@pytest.fixture
def template(tmp_path):
    return put(tmp_path / "template", {
        "README.md": "# __NAME__ import check\n",
        "docker-compose.yml": "name: check-__NAME__\nservices: {}\n",
        ".env.example": "# the password for __NAME__\nTESTING_PASSWORD=\n",
        ".gitignore": ".env\n",
        "Dockerfile": "FROM python:3.12-slim\n",
        "pyproject.toml": '[project]\nname = "recordcheck"\n',
        "recordcheck/__init__.py": "",
        "recordcheck/app.py": 'PLACEHOLDER = "__NAME__"\n',
        "recordcheck/schema.sql": "CREATE TABLE meta (key TEXT);\n",
        "recordcheck/templates/base.html": "<title>{{ title }}</title>\n",
        "recordcheck/static/logo.png": PNG,
        # What a template that has been run in place gathers, and must not pass on.
        "recordcheck/__pycache__/app.cpython-312.pyc": b"\x00cache",
        "recordcheck/stray.pyc": b"\x00cache",
        ".venv/lib/site.py": "import this\n",
        ".env": "TESTING_PASSWORD=the-template-authors-own\n",
        "data/testing.sqlite3": b"somebody else's data",
        "signoffs.sqlite3": b"somebody else's sign-offs",
    })


def tree(root: Path) -> dict[str, bytes]:
    """Every file under `root`, by its path from there."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*")) if path.is_file()
    }


def write(target, template, name="inst", details=DETAILS):
    return write_app(target, name=name, details=details, template=template)


class TestTheTemplate:
    def test_the_base_app_is_in_the_package_beside_this_one(self):
        found = template_dir()
        assert found.is_dir()
        assert found.name == "testing_template"
        assert (found / "recordcheck" / "schema.sql").is_file()


class TestCheckingTheTarget:
    def test_a_folder_that_is_not_there_can_be_used(self, tmp_path):
        check_target(tmp_path / "new")
        assert not (tmp_path / "new").exists()

    def test_an_empty_folder_can_be_used(self, tmp_path):
        (tmp_path / "empty").mkdir()
        check_target(tmp_path / "empty")

    def test_a_folder_made_earlier_can_be_used(self, tmp_path):
        put(tmp_path / "made", {MARKER: "{}", "README.md": "x"})
        check_target(tmp_path / "made")

    def test_a_folder_holding_something_else_is_refused_untouched(self, tmp_path):
        target = put(tmp_path / "work", {"notes.txt": "mine", "src/main.py": "pass\n"})
        before = tree(target)
        with pytest.raises(ScaffoldError, match="work"):
            check_target(target)
        assert tree(target) == before

    def test_a_file_in_the_folders_place_is_refused(self, tmp_path):
        (tmp_path / "taken").write_text("a file")
        with pytest.raises(ScaffoldError, match="taken"):
            check_target(tmp_path / "taken")
        assert (tmp_path / "taken").read_text() == "a file"

    def test_a_path_given_as_text_is_taken(self, tmp_path):
        check_target(str(tmp_path / "new"))

    def test_a_link_to_nothing_in_the_folders_place_is_refused(self, tmp_path):
        (tmp_path / "dangling").symlink_to(tmp_path / "gone")
        with pytest.raises(ScaffoldError, match="dangling"):
            check_target(tmp_path / "dangling")
        assert (tmp_path / "dangling").is_symlink()
        assert not (tmp_path / "gone").exists()

    def test_a_link_to_a_file_in_the_folders_place_is_refused(self, tmp_path):
        (tmp_path / "a-file").write_text("a file")
        (tmp_path / "link").symlink_to(tmp_path / "a-file")
        with pytest.raises(ScaffoldError, match="link"):
            check_target(tmp_path / "link")
        assert (tmp_path / "a-file").read_text() == "a file"


class TestWritingTheApp:
    def test_every_file_of_the_template_is_copied(self, tmp_path, template):
        target = tmp_path / "out"
        write(target, template)
        copied = tree(target)
        for name in (".gitignore", "Dockerfile", "pyproject.toml", "recordcheck/__init__.py",
                     "recordcheck/schema.sql", "recordcheck/templates/base.html"):
            assert copied[name] == (template / name).read_bytes(), name

    def test_a_file_that_is_not_text_is_copied_as_it_is(self, tmp_path, template):
        write(tmp_path / "out", template)
        assert (tmp_path / "out" / "recordcheck/static/logo.png").read_bytes() == PNG

    def test_the_templates_caches_and_environment_are_not_copied(self, tmp_path, template):
        target = tmp_path / "out"
        write(target, template)
        assert not (target / "recordcheck/__pycache__").exists()
        assert not (target / "recordcheck/stray.pyc").exists()
        assert not (target / ".venv").exists()
        assert not (target / ".env").exists()

    def test_what_tools_leave_in_the_template_is_not_copied(self, tmp_path, template):
        put(template, {
            ".pytest_cache/v/cache/lastfailed": "{}",
            ".ruff_cache/0.8.0/1234": b"\x00",
            "recordcheck/.mypy_cache/3.12/app.data.json": "{}",
            "recordcheck.egg-info/PKG-INFO": "Name: recordcheck\n",
            ".git/config": "[core]\n",
        })
        target = tmp_path / "out"
        write(target, template)
        for name in (".pytest_cache", ".ruff_cache", "recordcheck/.mypy_cache",
                     "recordcheck.egg-info", ".git"):
            assert not (target / name).exists(), name
        assert (target / "recordcheck/app.py").is_file()

    def test_writing_to_a_link_to_nothing_is_refused(self, tmp_path, template):
        (tmp_path / "dangling").symlink_to(tmp_path / "gone")
        with pytest.raises(ScaffoldError, match="dangling"):
            write(tmp_path / "dangling", template)
        assert not (tmp_path / "gone").exists()

    def test_data_in_the_template_is_not_copied(self, tmp_path, template):
        target = tmp_path / "out"
        write(target, template)
        assert not (target / DATA_FILE).exists()
        assert not (target / "signoffs.sqlite3").exists()

    def test_a_data_folder_inside_the_app_is_part_of_the_app(self, tmp_path, template):
        put(template, {"recordcheck/static/data/shapes.json": "{}\n"})
        write(tmp_path / "out", template)
        assert (tmp_path / "out" / "recordcheck/static/data/shapes.json").is_file()

    def test_the_name_is_filled_in(self, tmp_path, template):
        target = tmp_path / "out"
        write(target, template, name="bucknell")
        assert (target / "README.md").read_text() == "# bucknell import check\n"
        assert (target / "docker-compose.yml").read_text().startswith("name: check-bucknell\n")
        assert "for bucknell" in (target / ".env.example").read_text()

    def test_the_name_is_filled_in_nowhere_else(self, tmp_path, template):
        write(tmp_path / "out", template, name="bucknell")
        assert (tmp_path / "out" / "recordcheck/app.py").read_text() == (
            'PLACEHOLDER = "__NAME__"\n'
        )

    def test_the_template_itself_is_left_as_it_was(self, tmp_path, template):
        before = tree(template)
        write(tmp_path / "out", template, name="bucknell")
        assert tree(template) == before

    def test_the_marker_holds_the_details(self, tmp_path, template):
        write(tmp_path / "out", template)
        marker = json.loads((tmp_path / "out" / MARKER).read_text(encoding="utf-8"))
        assert {key: marker[key] for key in DETAILS} == DETAILS

    def test_the_place_for_the_data_file_is_made_and_returned(self, tmp_path, template):
        target = tmp_path / "out"
        data_file = write(target, template)
        assert data_file == target / "data" / "testing.sqlite3"
        assert data_file.parent.is_dir()
        assert not data_file.exists()

    def test_a_folder_several_levels_down_is_made(self, tmp_path, template):
        write(tmp_path / "a" / "b" / "out", template)
        assert (tmp_path / "a" / "b" / "out" / "Dockerfile").is_file()

    def test_the_folder_can_be_written_to_again(self, tmp_path, template):
        write(tmp_path / "out", template)
        check_target(tmp_path / "out")

    def test_a_folder_holding_something_else_is_refused_untouched(self, tmp_path, template):
        target = put(tmp_path / "work", {"notes.txt": "mine"})
        with pytest.raises(ScaffoldError):
            write(target, template)
        assert tree(target) == {"notes.txt": b"mine"}

    def test_without_a_template_named_the_packages_own_is_copied(
        self, tmp_path, template, monkeypatch
    ):
        monkeypatch.setattr(scaffold, "template_dir", lambda: template)
        write_app(tmp_path / "out", name="inst", details=DETAILS)
        assert (tmp_path / "out" / "Dockerfile").read_text() == "FROM python:3.12-slim\n"


class TestWritingItAgain:
    @pytest.fixture
    def target(self, tmp_path, template):
        """A folder made once, then used: a repository, a password, sign-offs
        exported, and data."""
        target = tmp_path / "out"
        data_file = write(target, template)
        data_file.write_bytes(b"the first data")
        put(target, {
            ".git/config": "[core]\n",
            ".git/objects/ab/cdef": b"\x00blob",
            ".env": "TESTING_PASSWORD=hunter2\n",
            "notes/export.csv": "record,status\n",
        })
        return target

    def test_what_the_owner_added_survives(self, target, template):
        write(target, template)
        kept = tree(target)
        assert kept[".git/config"] == b"[core]\n"
        assert kept[".git/objects/ab/cdef"] == b"\x00blob"
        assert kept[".env"] == b"TESTING_PASSWORD=hunter2\n"
        assert kept["notes/export.csv"] == b"record,status\n"

    def test_a_changed_template_file_is_replaced(self, target, template):
        (template / "Dockerfile").write_text("FROM python:3.13-slim\n")
        (target / "recordcheck/app.py").write_text("# edited in the folder\n")
        write(target, template)
        assert (target / "Dockerfile").read_text() == "FROM python:3.13-slim\n"
        assert (target / "recordcheck/app.py").read_text() == 'PLACEHOLDER = "__NAME__"\n'

    def test_a_file_the_template_no_longer_has_is_removed(self, target, template):
        (template / "recordcheck/templates/base.html").unlink()
        (template / "recordcheck/templates").rmdir()
        (template / "Dockerfile").unlink()
        write(target, template)
        assert not (target / "Dockerfile").exists()
        assert not (target / "recordcheck/templates").exists()
        assert (target / "recordcheck/app.py").is_file()

    def test_removal_is_remembered_from_one_copy_to_the_next(self, target, template):
        put(template, {"recordcheck/extra.py": "X = 1\n"})
        write(target, template)
        assert (target / "recordcheck/extra.py").is_file()
        (template / "recordcheck/extra.py").unlink()
        write(target, template)
        assert not (target / "recordcheck/extra.py").exists()

    def test_a_folder_the_owner_shares_with_a_removed_file_stays(self, target, template):
        put(target, {"recordcheck/templates/mine.html": "<p>kept</p>\n"})
        (template / "recordcheck/templates/base.html").unlink()
        write(target, template)
        assert not (target / "recordcheck/templates/base.html").exists()
        assert (target / "recordcheck/templates/mine.html").read_text() == "<p>kept</p>\n"

    def test_nothing_outside_the_folder_is_removed(self, target, template, tmp_path):
        (tmp_path / "outside.txt").write_text("not the folder's")
        marker = json.loads((target / MARKER).read_text(encoding="utf-8"))
        marker["files"].append("../outside.txt")
        (target / MARKER).write_text(json.dumps(marker), encoding="utf-8")
        write(target, template)
        assert (tmp_path / "outside.txt").read_text() == "not the folder's"

    @pytest.mark.parametrize("listed", [
        ".env", "./.env", "recordcheck/../.env", ".git/config", ".git/objects/ab/cdef",
        "data/testing.sqlite3", "notes/../notes/export.csv", "{target}/notes/export.csv",
        "{target}/.env", MARKER,
    ])
    def test_a_marker_edited_by_hand_gets_nothing_of_the_owners_removed(
        self, target, template, listed
    ):
        marker = json.loads((target / MARKER).read_text(encoding="utf-8"))
        marker["files"].append(listed.replace("{target}", str(target)))
        (target / MARKER).write_text(json.dumps(marker), encoding="utf-8")
        before = tree(target)
        data_file = write(target, template)
        after = tree(target)
        for name in (".env", ".git/config", ".git/objects/ab/cdef", "notes/export.csv",
                     "data/testing.sqlite3"):
            assert after[name] == before[name], name
        assert data_file.read_bytes() == b"the first data"

    def test_what_no_copy_could_have_written_is_not_removed(self, target, template):
        kept = {
            "recordcheck/__pycache__/app.cpython-312.pyc": b"\x00cache",
            ".venv/lib/site.py": "import this\n",
            "signoffs.sqlite3": b"sign-offs",
            "data/signoffs.sqlite3": b"sign-offs",
        }
        put(target, kept)
        marker = json.loads((target / MARKER).read_text(encoding="utf-8"))
        marker["files"] += [*kept, "", 7, None]
        (target / MARKER).write_text(json.dumps(marker), encoding="utf-8")
        write(target, template)
        for name in kept:
            assert (target / name).is_file(), name

    def test_a_marker_that_cannot_be_read_does_not_stop_the_copy(self, target, template):
        (target / MARKER).write_text("not json", encoding="utf-8")
        write(target, template)
        assert json.loads((target / MARKER).read_text(encoding="utf-8"))["manifest"] == "inst"
        assert (target / ".env").is_file()

    def test_the_marker_holds_the_new_details(self, target, template):
        write(target, template, details={**DETAILS, "generated_at": "2027-01-01T00:00:00+00:00"})
        marker = json.loads((target / MARKER).read_text(encoding="utf-8"))
        assert marker["generated_at"] == "2027-01-01T00:00:00+00:00"

    def test_the_data_file_is_left_for_the_caller_to_replace(self, target, template):
        data_file = write(target, template)
        assert data_file.read_bytes() == b"the first data"


class TestSymlinksInTheFolder:
    """A refresh never writes through a link to somewhere else."""

    @pytest.fixture
    def target(self, tmp_path, template):
        target = tmp_path / "out"
        write(target, template)
        return target

    @pytest.fixture
    def outside(self, tmp_path):
        return put(tmp_path / "elsewhere", {
            "precious.txt": "not the folder's\n",
            "recordcheck/app.py": "# somebody else's app\n",
        })

    def test_a_file_that_is_a_link_is_refused_and_what_it_points_at_is_unchanged(
        self, target, template, outside
    ):
        (target / "README.md").unlink()
        (target / "README.md").symlink_to(outside / "precious.txt")
        with pytest.raises(ScaffoldError, match="README.md"):
            write(target, template, name="other")
        assert (outside / "precious.txt").read_text() == "not the folder's\n"

    def test_a_refusal_leaves_the_folder_as_it_was(self, target, template, outside):
        (target / "README.md").unlink()
        (target / "README.md").symlink_to(outside / "precious.txt")
        (template / "Dockerfile").write_text("FROM python:3.13-slim\n")
        put(template, {"recordcheck/new.py": "X = 1\n"})
        marker = (target / MARKER).read_text(encoding="utf-8")
        with pytest.raises(ScaffoldError):
            write(target, template, details={**DETAILS, "manifest": "other"})
        assert (target / "Dockerfile").read_text() == "FROM python:3.12-slim\n"
        assert not (target / "recordcheck/new.py").exists()
        assert (target / MARKER).read_text(encoding="utf-8") == marker
        assert (target / "README.md").is_symlink()

    def test_a_folder_of_the_app_that_is_a_link_is_refused(self, target, template, outside):
        shutil.rmtree(target / "recordcheck")
        (target / "recordcheck").symlink_to(outside / "recordcheck", target_is_directory=True)
        with pytest.raises(ScaffoldError, match="recordcheck"):
            write(target, template)
        assert tree(outside) == {
            "precious.txt": b"not the folder's\n",
            "recordcheck/app.py": b"# somebody else's app\n",
        }

    def test_a_data_folder_that_is_a_link_is_refused(self, target, template, outside):
        (target / "data").rmdir()
        (target / "data").symlink_to(outside, target_is_directory=True)
        with pytest.raises(ScaffoldError, match="data"):
            write(target, template)
        assert sorted(path.name for path in outside.iterdir()) == ["precious.txt", "recordcheck"]

    def test_a_data_file_that_is_a_link_is_refused(self, target, template, outside):
        (target / DATA_FILE).symlink_to(outside / "precious.txt")
        with pytest.raises(ScaffoldError, match="testing.sqlite3"):
            write(target, template)
        assert (outside / "precious.txt").read_text() == "not the folder's\n"
        assert (target / DATA_FILE).is_symlink()

    def test_a_marker_that_is_a_link_is_refused(self, target, template, outside):
        (outside / "marker.json").write_text("{}")
        (target / MARKER).unlink()
        (target / MARKER).symlink_to(outside / "marker.json")
        with pytest.raises(ScaffoldError, match=MARKER):
            check_target(target)
        with pytest.raises(ScaffoldError, match=MARKER):
            write(target, template)
        assert (outside / "marker.json").read_text() == "{}"

    def test_a_link_to_the_folder_itself_can_be_used(self, tmp_path, template):
        (tmp_path / "real").mkdir()
        (tmp_path / "link").symlink_to(tmp_path / "real", target_is_directory=True)
        data_file = write(tmp_path / "link", template)
        assert (tmp_path / "real" / "Dockerfile").is_file()
        assert data_file == tmp_path / "link" / "data" / "testing.sqlite3"
        write(tmp_path / "link", template)
