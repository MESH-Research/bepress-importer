"""Behavioural tests for rows a sheet's journal builder leaves alone: a
contribution to a book filed among the journal articles appeared in a book,
not in a journal."""

import pytest

from bepress_importer.convert import convert_workbook
from bepress_importer.profiles import ProfileError, load_profile
from bepress_importer.readers import Table, Workbook
from bepress_importer.transforms import known_transforms

COLUMNS = (
    "context_key", "title", "document_type", "src_journal", "volnum", "issnum", "fpage", "lpage",
)
PROFILE = """
[profile]
name = "p"
[defaults]
record_id.column = "context_key"
[[sheet]]
match = "*"
collection = "articles"
[sheet.resource_type]
constant = "textDocument-journalArticle"
[[sheet.field]]
source = "title"
target = "/metadata/title"
[[sheet.field]]
source = "src_journal"
target = "/custom_fields/imprint:imprint/title"
when = { column = "document_type", values = ["chapter"] }
[sheet.journal]
title = "src_journal"
volume = "volnum"
issue = "issnum"
pages = { first = "fpage", last = "lpage" }
"""
UNLESS = 'unless = { column = "document_type", values = ["chapter"] }\n'


def convert(tmp_path, profile=PROFILE + UNLESS, **cells):
    path = tmp_path / "p.toml"
    path.write_text(profile)
    row = {column: "" for column in COLUMNS} | {"context_key": "1", "title": "T"} | cells
    table = Table(name="Sheet", columns=COLUMNS, rows=(row,))
    loaded = load_profile(path, known_transforms=known_transforms())
    return convert_workbook(Workbook(tables=(table,)), loaded, as_of="2026-11-26")


def custom_fields(result):
    return result.collections["articles"][0].get("custom_fields", {})


CELLS = {"src_journal": "A Book of Essays", "volnum": "4", "fpage": "10", "lpage": "20"}


class TestARowTheJournalBuilderLeavesAlone:
    def test_a_row_of_a_listed_kind_is_given_no_journal(self, tmp_path):
        fields = custom_fields(convert(tmp_path, document_type="chapter", **CELLS))
        assert "journal:journal" not in fields
        assert fields["imprint:imprint"] == {"title": "A Book of Essays"}

    def test_any_other_row_is_given_its_journal_as_before(self, tmp_path):
        fields = custom_fields(convert(tmp_path, document_type="article", **CELLS))
        assert fields["journal:journal"] == {
            "title": "A Book of Essays", "volume": "4", "pages": "10-20",
        }

    def test_without_the_setting_every_row_is_given_a_journal(self, tmp_path):
        result = convert(tmp_path, profile=PROFILE, document_type="chapter", **CELLS)
        assert custom_fields(result)["journal:journal"]["title"] == "A Book of Essays"

    def test_a_cell_the_builder_did_not_read_is_not_reported_as_implausible(self, tmp_path):
        cells = CELLS | {"volnum": "Online; print edition forthcoming"}
        assert convert(tmp_path, document_type="chapter", **cells).issues == []
        assert convert(tmp_path, document_type="article", **cells).issues != []


class TestTheSettingIsChecked:
    @pytest.mark.parametrize(
        "setting",
        ['unless = "chapter"\n', 'unless = { column = "document_type" }\n',
         'unless = { column = "document_type", values = [] }\n'],
    )
    def test_it_needs_a_column_and_some_values(self, tmp_path, setting):
        path = tmp_path / "p.toml"
        path.write_text(PROFILE + setting)
        with pytest.raises(ProfileError):
            load_profile(path, known_transforms=known_transforms())
