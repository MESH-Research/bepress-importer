"""Behavioural tests for the whole of `create-testing`: a manifest, its
workbooks and a server in, a folder with the app and its data file out."""

import csv
import importlib.metadata
import json
import os
import sqlite3
import stat
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import pytest
import requests

from bepress_importer.manifest import load_manifest
from bepress_importer.testing import scaffold
from bepress_importer.testing.create import CreateReport, create_testing
from bepress_importer.testing.scaffold import DATA_FILE, MARKER
from fake_kcworks import HOST, KEY, FakeKCWorks

ARTICLE = "textDocument-journalArticle"
CHAPTER = "textDocument-bookSection"
THESIS = "textDocument-thesis"
KINDS = {ARTICLE: "Journal article", CHAPTER: "Book section", THESIS: "Thesis"}

PROFILE = """
[profile]
name = "check"

[defaults]
record_id.column = "context_key"

[defaults.author_columns]
prefix = "author"
max = 1

[[sheet]]
match = "*"
collection = "works"
require_columns = ["context_key", "publication"]
select = { column = "publication", values = ["fac_journ", "theses"] }

  [sheet.filter]
  column = "state"
  keep = ["published"]

  [sheet.resource_type]
  column = "document_type"
  map = { article = "textDocument-journalArticle", thesis = "textDocument-thesis" }

  [[sheet.field]]
  source = "title"
  target = "/metadata/title"
"""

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
profile = "{files}/profile.toml"

[[collection]]
name = "Top"
slug = "top"

  [[collection.subcollection]]
  name = "Journal"
  slug = "journal"
  file = "{files}/journal.csv"
{journal}

  [[collection.subcollection]]
  name = "Mini"
  slug = "mini"
  file = "{files}/mini.csv"
"""

HEADER = "title,publication,state,document_type,author1_lname,author1_email,context_key"


def journal_csv() -> str:
    """Forty published articles, a blank row, two withdrawn articles and ten
    published theses."""
    lines = [HEADER]
    lines += [
        f"Article {n},fac_journ,published,article,Okafor,writer{n}@example.edu,{1000 + n}"
        for n in range(1, 41)
    ]
    lines.append(",,,,,,")
    lines += [
        f"Withdrawn {n},fac_journ,withdrawn,article,Marsh,,{3000 + n}" for n in (1, 2)
    ]
    lines += [
        f"Thesis {n},theses,published,thesis,Lindqvist,,{2000 + n}" for n in range(1, 11)
    ]
    return "\n".join(lines) + "\n"


MINI_CSV = HEADER + "\n" + "\n".join(
    f"Small {n},fac_journ,published,article,Novak,,{n}" for n in (1, 2, 3, 4)
) + "\n"


def put_record(server, slug, recid, kind=ARTICLE, title=None):
    """A whole record on the fake server, as its API lists one."""
    kc_id = f"kc-{slug}-{recid}"
    server.records[kc_id] = {
        "id": kc_id, "created": "2026-11-01T00:00:00+00:00",
        "updated": "2026-11-01T00:00:00+00:00",
        "links": {"self_html": f"{HOST}/records/{kc_id}"},
        "metadata": {
            "title": title or f"Record {recid}",
            "resource_type": {"id": kind, "title": {"en": KINDS[kind]}},
            "identifiers": [{"identifier": str(recid), "scheme": "import-recid"}],
            "creators": [{"person_or_org": {"type": "personal", "name": "Okafor, Ada",
                                            "given_name": "Ada", "family_name": "Okafor"}}],
            "publication_date": "2020",
        },
        "custom_fields": {},
        "access": {"record": "public", "files": "public"},
        "files": {"enabled": False},
        "parent": {"communities": {"default": f"uuid-{slug}"}},
    }
    return kc_id


def restrict_files(server, kc_id, name="thesis.pdf", size=1234):
    """Make the files of a record on the fake server restricted, with one file."""
    server.records[kc_id]["access"] = {"record": "public", "files": "restricted"}
    server.records[kc_id]["files"] = {
        "enabled": True, "count": 1, "total_bytes": size,
        "entries": {name: {"key": name, "size": size, "mimetype": "application/pdf"}},
    }


@dataclass
class World:
    server: FakeKCWorks
    files: Path
    manifest: Path
    target: Path


def write_manifest(files: Path, host=HOST, server="", journal="", **replacements) -> Path:
    text = (MANIFEST.replace("{host}", host).replace("{server}", server)
            .replace("{journal}", journal).replace("{files}", str(files)))
    for old, new in replacements.items():
        text = text.replace(old, new)
    path = files / "manifest.toml"
    path.write_text(text, encoding="utf-8")
    return path


def make_world(tmp_path, monkeypatch) -> World:
    """The manifest's files on disk, the imported records on a fake server,
    and a small base app standing in for the packaged one."""
    files = tmp_path / "files"
    files.mkdir()
    (files / "profile.toml").write_text(PROFILE, encoding="utf-8")
    (files / "journal.csv").write_text(journal_csv(), encoding="utf-8")
    (files / "mini.csv").write_text(MINI_CSV, encoding="utf-8")

    template = tmp_path / "template"
    (template / "recordcheck").mkdir(parents=True)
    (template / "README.md").write_text("# __NAME__ import check\n", encoding="utf-8")
    (template / "Dockerfile").write_text("FROM python:3.12-slim\n", encoding="utf-8")
    (template / "recordcheck" / "app.py").write_text("APP = 1\n", encoding="utf-8")
    monkeypatch.setattr(scaffold, "template_dir", lambda: template)

    server = FakeKCWorks()
    for slug in ("inst-top", "inst-journal", "inst-mini"):
        server.add_collection(slug)
    for n in range(1, 41):
        # The server holds the last five articles as book sections.
        put_record(server, "inst-journal", 1000 + n, CHAPTER if n > 35 else ARTICLE,
                   title=f"Article {n}")
    for n in range(1, 11):
        put_record(server, "inst-journal", 2000 + n, THESIS, title=f"Thesis {n}")
    for recid in (1, 2, 3, 99):  # row 4 has no record; record 99 has no row
        put_record(server, "inst-mini", recid, title=f"Small {recid}")
    return World(server=server, files=files, manifest=write_manifest(files),
                 target=tmp_path / "check")


@pytest.fixture
def world(tmp_path, monkeypatch):
    return make_world(tmp_path, monkeypatch)


def run(world, key=KEY, manifest=None, **options) -> tuple[CreateReport, str]:
    """Make the framework; the report and everything it said."""
    said: list[str] = []
    report = create_testing(
        load_manifest(manifest or world.manifest), api_url=HOST, api_key=key,
        app_directory=world.target, session=world.server.session(), echo=said.append,
        **options,
    )
    return report, "\n".join(said)


def data(target: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(target / DATA_FILE)
    connection.row_factory = sqlite3.Row
    return connection


def keys(target: Path) -> list[str]:
    return [row["key"] for row in data(target).execute(
        "SELECT key FROM records ORDER BY position")]


def kinds(target: Path) -> Counter:
    """How many records of each (collection, series, record type) are in the file."""
    return Counter(
        (row["collection_slug"], row["series"], row["resource_type"])
        for row in data(target).execute("SELECT * FROM records")
    )


def meta(target: Path) -> dict[str, str]:
    return dict(data(target).execute("SELECT key, value FROM meta").fetchall())


def imported(target: Path, key: str) -> dict:
    """One record of the data file as the app shows it."""
    row = data(target).execute(
        "SELECT imported_json FROM records WHERE key = ?", (key,)).fetchone()
    return json.loads(row["imported_json"])


def read_by_themselves(server) -> set[str]:
    """The ids of the records the server was asked for one by one."""
    return {request.url.rsplit("/", 1)[1] for request in server.requests
            if "/api/records/" in request.url}


def sampled_ids(target: Path) -> set[str]:
    """The server's ids of the records in the data file."""
    return {row["server_id"] for row in data(target).execute("SELECT server_id FROM records")}


def field(target: Path, key: str, pointer: str) -> list[str]:
    """What the app shows for one field of a record."""
    found = [f for f in imported(target, key)["fields"] if f["pointer"] == pointer]
    return [value["text"] for value in found[0]["values"]] if found else []


def behind(server, as_it_was):
    """Make the server's listing of a collection lag behind its records, as
    a search index does: each record is listed as `as_it_was` makes it,
    where the record read by itself is as it stands."""
    listing = server._list

    def lagging(request, collection, page, size):
        status, found = listing(request, collection, page, size)
        if status == 200:
            found["hits"]["hits"] = [as_it_was(hit) for hit in found["hits"]["hits"]]
        return status, found

    server._list = lagging


def tree(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*")) if path.is_file()
    }


class TestTheFolder:
    def test_the_app_and_its_data_file_are_written(self, world):
        report, _ = run(world)
        assert report.success, report.problems
        assert report.directory == world.target
        assert (world.target / "Dockerfile").is_file()
        assert (world.target / "recordcheck" / "app.py").is_file()
        assert (world.target / DATA_FILE).is_file()

    def test_the_folder_is_named_for_the_manifest(self, world):
        run(world)
        assert (world.target / "README.md").read_text() == "# inst import check\n"

    def test_the_marker_says_what_made_it(self, world):
        run(world)
        marker = json.loads((world.target / MARKER).read_text(encoding="utf-8"))
        assert marker["manifest"] == "inst"
        assert marker["server_url"] == HOST
        assert marker["importer_version"] == importlib.metadata.version("bepress-importer")
        assert marker["generated_at"] == meta(world.target)["generated_at"]

    def test_only_the_data_file_is_in_its_folder(self, world):
        run(world)
        assert [path.name for path in (world.target / "data").iterdir()] == [
            "testing.sqlite3",
        ]

    @pytest.mark.parametrize("umask, mode", [
        (0o077, 0o600), (0o022, 0o644), (0o027, 0o640), (0o002, 0o664),
    ])
    def test_the_data_file_has_the_permissions_the_umask_asks_for(self, world, umask, mode):
        before = os.umask(umask)
        try:
            run(world)
            after = os.umask(umask)
        finally:
            os.umask(before)
        assert stat.S_IMODE((world.target / DATA_FILE).stat().st_mode) == mode
        assert after == umask  # the run leaves the umask as it found it

    def test_a_data_file_made_again_takes_the_umask_of_the_day(self, world):
        before = os.umask(0o022)
        try:
            run(world)
            os.umask(0o077)
            run(world)
        finally:
            os.umask(before)
        assert stat.S_IMODE((world.target / DATA_FILE).stat().st_mode) == 0o600

    def test_nothing_on_the_server_is_changed(self, world):
        run(world)
        assert world.server.requests
        assert world.server.writes == []


class TestTheDataFile:
    def test_every_collection_of_the_manifest_has_a_row(self, world):
        run(world)
        rows = data(world.target).execute(
            "SELECT slug, name, parent_slug, workbook, server_url FROM collections "
            "ORDER BY position").fetchall()
        assert [tuple(row) for row in rows] == [
            ("inst-top", "Top", None, None, f"{HOST}/collections/inst-top"),
            ("inst-journal", "Journal", "inst-top", "journal.csv",
             f"{HOST}/collections/inst-journal"),
            ("inst-mini", "Mini", "inst-top", "mini.csv", f"{HOST}/collections/inst-mini"),
        ]

    def test_the_counts_of_each_collection(self, world):
        run(world)
        rows = data(world.target).execute(
            "SELECT slug, rows_read, rows_kept, server_records, matched, sampled "
            "FROM collections ORDER BY position").fetchall()
        assert [tuple(row) for row in rows] == [
            ("inst-top", 0, 0, 0, 0, 0),
            ("inst-journal", 52, 50, 50, 50, 10),
            ("inst-mini", 4, 4, 4, 3, 3),
        ]

    def test_by_default_three_or_a_tenth_of_every_kind_whichever_is_more(self, world):
        run(world)
        assert kinds(world.target) == {
            ("inst-journal", "fac_journ", ARTICLE): 4,  # a tenth of 35, rounded up
            ("inst-journal", "fac_journ", CHAPTER): 3,
            ("inst-journal", "theses", THESIS): 3,
            ("inst-mini", "fac_journ", ARTICLE): 3,
        }

    def test_each_record_is_beside_the_row_it_came_from(self, world):
        run(world)
        for name in ("journal.csv", "mini.csv"):
            with open(world.files / name, newline="", encoding="utf-8") as handle:
                lines = list(csv.reader(handle))  # lines[0] is row 1, the header
            rows = data(world.target).execute(
                "SELECT * FROM records WHERE workbook = ?", (name,)).fetchall()
            assert rows
            for row in rows:
                in_sheet = dict(zip(lines[0], lines[row["row_number"] - 1], strict=True))
                assert in_sheet["context_key"] == row["source_id"]
                assert in_sheet["publication"] == row["series"]
                assert row["sheet"] == Path(name).stem
                assert row["server_id"] == f"kc-{row['collection_slug']}-{row['source_id']}"
                assert row["key"] == f"{row['collection_slug']}:{row['source_id']}"
                shown = {cell["column"]: cell["value"]
                         for cell in json.loads(row["source_json"])}
                assert shown["title"] == in_sheet["title"]

    def test_rows_after_a_blank_one_keep_their_spreadsheet_numbers(self, world):
        run(world, per_kind=10, percent=0)
        numbers = {row["source_id"]: row["row_number"] for row in data(world.target).execute(
            "SELECT source_id, row_number FROM records WHERE series = 'theses'")}
        # 1 header, 40 articles, a blank row and 2 withdrawn rows come first.
        assert numbers == {str(2000 + n): 44 + n for n in range(1, 11)}

    def test_what_did_not_pair_up_is_listed(self, world):
        run(world)
        rows = data(world.target).execute(
            "SELECT collection_slug, kind, source_id, row_number, server_id FROM unmatched "
            "ORDER BY id").fetchall()
        assert [tuple(row) for row in rows] == [
            ("inst-mini", "row-without-record", "4", 5, ""),
            ("inst-mini", "record-without-row", "99", None, "kc-inst-mini-99"),
        ]

    def test_it_says_what_it_is_and_how_it_was_made(self, world):
        run(world)
        found = meta(world.target)
        assert found["title"] == "Inst import check"
        assert found["manifest"] == "inst"
        assert found["server_url"] == HOST
        assert found["seed"] == "inst"
        assert int(found["per_kind"]) == 3
        assert float(found["percent"]) == 10
        assert found["importer_version"] == importlib.metadata.version("bepress-importer")
        assert found["generated_at"].startswith("20")
        assert set(found) == {"title", "manifest", "server_url", "generated_at", "per_kind",
                              "percent", "seed", "importer_version"}


class TestTheReport:
    def test_it_counts_every_collection_that_was_read(self, world):
        report, _ = run(world)
        counts = {count.slug: count for count in report.counts}
        journal, mini = counts["inst-journal"], counts["inst-mini"]
        assert (journal.rows_read, journal.rows_kept, journal.server_records,
                journal.matched, journal.sampled) == (52, 50, 50, 50, 10)
        assert (journal.rows_without_record, journal.records_without_row) == (0, 0)
        assert (mini.rows_read, mini.rows_kept, mini.server_records, mini.matched,
                mini.sampled) == (4, 4, 4, 3, 3)
        assert (mini.rows_without_record, mini.records_without_row) == (1, 1)

    def test_what_it_says_ends_with_the_counts_and_what_to_do_next(self, world):
        _, said = run(world)
        journal = next(line for line in said.splitlines() if "inst-journal" in line
                       and "sampled" in line)
        for number in ("52", "50", "10"):
            assert number in journal.split() or f"{number}," in journal.split(), journal
        assert "TESTING_PASSWORD" in said
        assert "docker compose up" in said
        assert str(world.target) in said

    def test_what_did_not_pair_up_is_said(self, world):
        _, said = run(world)
        unmatched = [line for line in said.splitlines()
                     if "inst-mini" in line and "without" in line]
        assert unmatched, said


class TestTheSample:
    def test_the_same_run_twice_gives_the_same_records(self, world):
        run(world)
        first = keys(world.target)
        run(world)
        assert keys(world.target) == first
        assert len(first) == 13

    def test_fewer_of_every_kind_can_be_asked_for(self, world):
        run(world, per_kind=1, percent=0)
        assert set(kinds(world.target).values()) == {1}

    def test_a_bigger_share_can_be_asked_for(self, world):
        run(world, percent=50)
        assert kinds(world.target) == {
            ("inst-journal", "fac_journ", ARTICLE): 18,
            ("inst-journal", "fac_journ", CHAPTER): 3,
            ("inst-journal", "theses", THESIS): 5,
            ("inst-mini", "fac_journ", ARTICLE): 3,
        }

    def test_a_wider_sample_holds_the_narrower_one(self, world):
        run(world)
        narrow = set(keys(world.target))
        run(world, per_kind=5, percent=40)
        assert narrow < set(keys(world.target))

    def test_another_seed_draws_other_records(self, world):
        run(world)
        first = keys(world.target)
        run(world, seed="another")
        assert keys(world.target) != first
        assert len(keys(world.target)) == len(first)
        assert meta(world.target)["seed"] == "another"

    def test_the_settings_are_kept_with_the_data(self, world):
        run(world, per_kind=5, percent=40)
        assert int(meta(world.target)["per_kind"]) == 5
        assert float(meta(world.target)["percent"]) == 40

    def test_only_limits_the_collections_that_are_read(self, world):
        report, _ = run(world, only=("inst-mini",))
        assert report.success, report.problems
        rows = data(world.target).execute(
            "SELECT slug, rows_read, server_records, sampled FROM collections "
            "ORDER BY position").fetchall()
        assert [tuple(row) for row in rows] == [
            ("inst-top", 0, 0, 0), ("inst-journal", 0, 0, 0), ("inst-mini", 4, 4, 3),
        ]
        assert [count.slug for count in report.counts] == ["inst-mini"]
        assert not [request for request in world.server.requests
                    if "inst-journal" in request.url]


class TestAProfileWithAPrefix:
    """After an import whose records carry the profile's prefix, the same
    rows are sampled under the same keys, so sign-offs made before it still
    belong to their records."""

    def test_the_same_records_are_sampled_under_the_same_keys(self, world):
        run(world)
        before = keys(world.target)

        (world.files / "profile.toml").write_text(
            PROFILE.replace('record_id.column = "context_key"',
                            'record_id.prefix = "bisonworks"'),
            encoding="utf-8",
        )
        for found in world.server.records.values():
            for identifier in found["metadata"]["identifiers"]:
                identifier["identifier"] = f"bisonworks:{identifier['identifier']}"
        run(world)

        assert before
        assert keys(world.target) == before


class TestOnly:
    @pytest.mark.parametrize("slug", ["inst-top", "nowhere"])
    def test_a_collection_with_nothing_to_read_is_refused_before_anything_is_asked(
        self, world, slug
    ):
        report, _ = run(world, only=(slug,))
        assert not report.success
        (problem,) = report.problems
        assert slug in problem
        assert "inst-journal" in problem and "inst-mini" in problem
        assert world.server.requests == []
        assert not world.target.exists()

    def test_a_parent_is_said_to_have_no_workbook(self, world):
        report, _ = run(world, only=("inst-top",))
        assert "no workbook" in "\n".join(report.problems)

    def test_one_such_among_others_still_stops_the_run(self, world):
        report, _ = run(world, only=("inst-mini", "inst-top"))
        assert not report.success
        assert world.server.requests == []
        assert not world.target.exists()

    def test_into_a_folder_made_earlier_the_data_holds_those_collections_alone(self, world):
        run(world)
        report, said = run(world, only=("inst-mini",))
        assert report.success, report.problems
        assert {key.split(":")[0] for key in keys(world.target)} == {"inst-mini"}
        (notice,) = [line for line in said.splitlines() if line.startswith("--only")]
        assert "inst-mini" in notice and str(world.target) in notice

    def test_into_a_new_folder_there_is_no_notice(self, world):
        _, said = run(world, only=("inst-mini",))
        assert not [line for line in said.splitlines() if line.startswith("--only")]

    def test_without_it_there_is_no_notice(self, world):
        run(world)
        _, said = run(world)
        assert not [line for line in said.splitlines() if line.startswith("--only")]


class TestWithholding:
    def test_the_values_of_a_withheld_column_are_not_in_the_data_file(self, world):
        run(world, per_kind=40, percent=0, withhold=("author*_email",))
        assert b"@example.edu" not in (world.target / DATA_FILE).read_bytes()
        row = data(world.target).execute(
            "SELECT source_json FROM records WHERE key = 'inst-journal:1001'").fetchone()
        (email,) = [cell for cell in json.loads(row["source_json"])
                    if cell["column"] == "author1_email"]
        assert (email["withheld"], email["value"]) == (True, "")

    def test_without_it_they_are(self, world):
        run(world, per_kind=40, percent=0)
        assert b"writer1@example.edu" in (world.target / DATA_FILE).read_bytes()


class TestTheKey:
    @pytest.fixture
    def restricted(self, world):
        world.server.restricted = {"kc-inst-journal-2010"}
        return world

    def test_with_a_key_restricted_records_are_read(self, restricted):
        report, _ = run(restricted)
        assert report.with_key is True
        assert {count.slug: count.server_records for count in report.counts} == {
            "inst-journal": 50, "inst-mini": 4,
        }
        assert all(request.headers.get("Authorization") == f"Bearer {KEY}"
                   for request in restricted.server.requests)

    def test_without_a_key_only_what_the_public_sees_is_read(self, restricted):
        report, said = run(restricted, key=None)
        assert report.success, report.problems
        assert report.with_key is False
        journal = next(count for count in report.counts if count.slug == "inst-journal")
        assert (journal.server_records, journal.matched, journal.rows_without_record) == (
            49, 49, 1)
        assert "restricted" in said

    def test_a_key_the_server_refuses_for_reading_is_gone_without(self, restricted):
        restricted.server.search_refuses_key = True
        report, said = run(restricted)
        assert report.success, report.problems
        assert report.with_key is False
        journal = next(count for count in report.counts if count.slug == "inst-journal")
        assert journal.server_records == 49
        assert "restricted" in said
        assert "refused" in said

    def test_the_key_is_never_said_or_written(self, restricted):
        _, said = run(restricted)
        assert KEY not in said
        for content in tree(restricted.target).values():
            assert KEY.encode() not in content

    def test_the_key_is_not_in_a_failure_either(self, world):
        world.server.search_error = requests.ConnectionError(f"bad header Bearer {KEY}")
        report, said = run(world)
        assert not report.success
        assert KEY not in said
        assert KEY not in "\n".join(report.problems)


class TestRestrictedFileLists:
    """The listing of a collection leaves out the file list of a record
    whose files are restricted; with the key, the record is read by itself."""

    @pytest.fixture
    def world(self, world):
        # Every matched record of inst-mini is in the sample.
        restrict_files(world.server, "kc-inst-mini-2")
        return world

    def said_of_file_lists(self, said: str) -> str:
        return "\n".join(line for line in said.splitlines() if "file list" in line)

    def test_with_the_key_a_sampled_records_files_are_listed(self, world):
        report, _ = run(world)
        assert report.success, report.problems
        files = imported(world.target, "inst-mini:2")["files"]
        assert [(file["name"], file["size"], file["mimetype"]) for file in files] == [
            ("thesis.pdf", 1234, "application/pdf"),
        ]
        assert files[0]["url"] == f"{HOST}/records/kc-inst-mini-2/files/thesis.pdf"

    def test_it_says_how_many_file_lists_it_read(self, world):
        report, said = run(world)
        assert (report.file_lists_read, report.file_lists_missing) == (1, 0)
        assert "1 " in self.said_of_file_lists(said), said

    def test_without_a_key_the_files_are_not_listed_and_it_says_so(self, world):
        report, said = run(world, key=None)
        assert report.success, report.problems
        assert imported(world.target, "inst-mini:2")["files"] == []
        assert (report.file_lists_read, report.file_lists_missing) == (0, 1)
        about = self.said_of_file_lists(said)
        assert "1 " in about and "key" in about, said

    def test_a_key_refused_for_the_listing_is_not_tried_on_the_records(self, world):
        world.server.search_refuses_key = True
        report, said = run(world)
        assert report.success, report.problems
        assert imported(world.target, "inst-mini:2")["files"] == []
        assert (report.file_lists_read, report.file_lists_missing) == (0, 1)
        assert not any(request.headers.get("Authorization") for request in world.server.requests
                       if "/api/records/" in request.url)
        assert "refused" in self.said_of_file_lists(said), said

    def test_a_record_the_server_will_not_give_keeps_what_the_listing_gave(self, world):
        world.server.record_status = 403
        report, said = run(world)
        assert report.success, report.problems
        assert imported(world.target, "inst-mini:2")["files"] == []
        assert (report.file_lists_read, report.file_lists_missing) == (0, 1)
        assert "1 " in self.said_of_file_lists(said), said

    def test_every_sampled_record_with_restricted_files_gets_its_file_list(self, world):
        for n in range(1, 36):  # every article of the journal; four are sampled
            restrict_files(world.server, f"kc-inst-journal-{1000 + n}")
        report, _ = run(world)
        assert (report.file_lists_read, report.file_lists_missing) == (5, 0)

    def test_with_nothing_restricted_nothing_is_said_of_file_lists(self, world):
        world.server.records["kc-inst-mini-2"]["access"]["files"] = "public"
        report, said = run(world)
        assert (report.file_lists_read, report.file_lists_missing) == (0, 0)
        assert self.said_of_file_lists(said) == ""

    def test_nothing_on_the_server_is_changed(self, world):
        run(world)
        assert read_by_themselves(world.server)
        assert world.server.writes == []

    def test_a_server_that_stops_answering_leaves_no_folder(self, world):
        world.server.record_error = requests.ConnectionError(f"bad header Bearer {KEY}")
        report, said = run(world)
        assert not report.success
        assert "kc-inst-" in "\n".join(report.problems)
        assert KEY not in said + "\n".join(report.problems)
        assert not world.target.exists()


class TestRecordsAsTheyStand:
    """A collection's listing comes from the server's search index, which
    can be behind the records themselves: a record changed by an import may
    still be listed as it was before. What is shown for a sampled record is
    what the server gives for that record by itself."""

    CREATED = "/created"
    LISTED = "2026-12-04T01:20:11.739510+00:00"
    ITSELF = "2012-07-18T10:56:32+00:00"

    @pytest.fixture
    def world(self, world):
        for record in world.server.records.values():
            record["created"] = self.ITSELF
        behind(world.server, lambda hit: {**hit, "created": self.LISTED})
        return world

    def test_a_sampled_record_is_shown_as_the_server_gives_it_by_itself(self, world):
        report, _ = run(world)
        assert report.success, report.problems
        assert field(world.target, "inst-mini:2", self.CREATED) == [self.ITSELF]

    def test_so_is_every_record_of_the_sample(self, world):
        run(world)
        for key in keys(world.target):
            assert field(world.target, key, self.CREATED) == [self.ITSELF], key

    def test_what_the_record_holds_wins_over_the_listing_everywhere(self, world):
        behind(world.server, lambda hit: {
            **hit, "metadata": {**hit["metadata"], "title": "As it was"}})
        run(world)
        row = data(world.target).execute(
            "SELECT title FROM records WHERE key = 'inst-mini:2'").fetchone()
        assert row["title"] == "Small 2"

    def test_without_a_key_it_is_the_same(self, world):
        report, _ = run(world, key=None)
        assert report.success, report.problems
        assert field(world.target, "inst-mini:2", self.CREATED) == [self.ITSELF]

    def test_a_key_refused_for_the_listing_changes_nothing_of_it(self, world):
        world.server.search_refuses_key = True
        report, _ = run(world)
        assert report.success, report.problems
        assert field(world.target, "inst-mini:2", self.CREATED) == [self.ITSELF]

    def test_only_the_records_of_the_sample_are_read_by_themselves(self, world):
        run(world)
        assert read_by_themselves(world.server) == sampled_ids(world.target)
        assert len(sampled_ids(world.target)) < len(world.server.records)

    def test_a_record_the_server_will_not_give_is_shown_as_it_was_listed(self, world):
        world.server.record_status = 403
        report, _ = run(world)
        assert report.success, report.problems
        assert field(world.target, "inst-mini:2", self.CREATED) == [self.LISTED]

    def test_it_counts_the_records_shown_as_they_were_listed(self, world):
        world.server.record_status = 403
        report, _ = run(world)
        assert report.shown_as_listed == len(sampled_ids(world.target))

    def test_none_is_counted_when_every_record_was_given(self, world):
        report, _ = run(world)
        assert report.shown_as_listed == 0

    def test_nothing_on_the_server_is_changed(self, world):
        run(world)
        assert world.server.writes == []

    def test_a_server_that_stops_answering_leaves_no_folder(self, world):
        world.server.record_error = requests.ConnectionError(f"bad header Bearer {KEY}")
        report, said = run(world)
        assert not report.success
        assert KEY not in said + "\n".join(report.problems)
        assert not world.target.exists()


class TestRefusals:
    def test_a_folder_holding_something_else_is_refused_before_anything_is_asked(
        self, world
    ):
        world.target.mkdir()
        (world.target / "notes.txt").write_text("mine")
        report, _ = run(world)
        assert not report.success
        assert str(world.target) in "\n".join(report.problems)
        assert tree(world.target) == {"notes.txt": b"mine"}
        assert world.server.requests == []

    def test_a_link_to_nothing_in_the_folders_place_is_refused_before_anything_is_asked(
        self, world, tmp_path
    ):
        world.target.symlink_to(tmp_path / "gone")
        report, _ = run(world)
        assert not report.success
        assert str(world.target) in "\n".join(report.problems)
        assert world.server.requests == []
        assert world.target.is_symlink()
        assert not (tmp_path / "gone").exists()

    def test_a_collection_the_server_cannot_list_stops_the_run(self, world):
        del world.server.collections["inst-mini"]
        report, _ = run(world)
        assert not report.success
        assert "inst-mini" in "\n".join(report.problems)
        assert not world.target.exists()

    def test_a_server_that_fails_leaves_no_folder(self, world):
        world.server.search_status = 500
        report, _ = run(world)
        assert not report.success
        assert "inst-journal" in "\n".join(report.problems)
        assert "inst-mini" in "\n".join(report.problems)
        assert not world.target.exists()

    def test_a_collection_that_cannot_be_read_without_a_key_names_a_way_round(self, world):
        world.server.search_status = 403
        report, _ = run(world, key=None)
        assert not report.success
        assert len(report.problems) == 2
        for slug, problem in zip(("inst-journal", "inst-mini"), report.problems, strict=True):
            assert slug in problem
            assert "without a key that may see it" in problem
            assert "--only" in problem
        assert not world.target.exists()

    def test_a_server_error_does_not_speak_of_only(self, world):
        world.server.search_status = 500
        report, _ = run(world)
        assert "--only" not in "\n".join(report.problems)

    def test_a_server_that_cannot_be_reached_leaves_no_folder(self, world):
        world.server.search_error = requests.ConnectionError("no route to host")
        report, _ = run(world)
        assert not report.success
        assert not world.target.exists()

    def test_a_workbook_that_is_not_the_profiles_kind_stops_the_run(self, world):
        (world.files / "mini.csv").write_text("title,price\nA thing,3\n", encoding="utf-8")
        report, _ = run(world)
        assert not report.success
        assert "mini" in "\n".join(report.problems)
        assert not world.target.exists()
        assert world.server.requests == []

    def test_a_sheet_the_manifest_names_that_is_not_there_stops_the_run(self, world):
        manifest = write_manifest(
            world.files,
            journal='\n    [collection.subcollection.convert]\n    sheets = ["absent"]\n',
        )
        report, _ = run(world, manifest=manifest)
        assert not report.success
        assert "absent" in "\n".join(report.problems)
        assert not world.target.exists()
        assert world.server.requests == []

    def test_a_workbook_that_cannot_be_read_stops_the_run(self, world):
        (world.files / "journal.csv").unlink()
        report, _ = run(world)
        assert not report.success
        assert "journal.csv" in "\n".join(report.problems)
        assert not world.target.exists()
        assert world.server.requests == []

    def test_a_profile_that_cannot_be_read_stops_the_run(self, world):
        (world.files / "profile.toml").write_text("[profile\n", encoding="utf-8")
        report, _ = run(world)
        assert not report.success
        assert "profile.toml" in "\n".join(report.problems)
        assert not world.target.exists()
        assert world.server.requests == []


class TestMakingItAgain:
    @pytest.fixture
    def made(self, world):
        """A folder made once and then put to use."""
        run(world)
        (world.target / ".git").mkdir()
        (world.target / ".git" / "config").write_text("[core]\n")
        (world.target / ".env").write_text("TESTING_PASSWORD=hunter2\n")
        return world

    def test_what_the_owner_added_survives_and_the_data_is_replaced(self, made):
        put_record(made.server, "inst-mini", 4, title="Small 4")
        report, _ = run(made)
        assert report.success, report.problems
        assert (made.target / ".git" / "config").read_text() == "[core]\n"
        assert (made.target / ".env").read_text() == "TESTING_PASSWORD=hunter2\n"
        assert "inst-mini:4" in keys(made.target)

    def test_a_run_that_fails_leaves_the_earlier_folder_as_it_was(self, made):
        before = tree(made.target)
        made.server.search_status = 500
        report, _ = run(made)
        assert not report.success
        assert tree(made.target) == before

    def test_a_data_file_that_is_a_link_is_not_written_through(self, made, tmp_path):
        outside = tmp_path / "precious.txt"
        outside.write_text("not the folder's\n")
        (made.target / DATA_FILE).unlink()
        (made.target / DATA_FILE).symlink_to(outside)
        report, _ = run(made)
        assert not report.success
        assert outside.read_text() == "not the folder's\n"
