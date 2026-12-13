"""Behavioural tests for rows a sheet's journal builder leaves alone: a
contribution to a book filed among the journal articles appeared in a book,
not in a journal."""

import json

import pytest
from click.testing import CliRunner

from bepress_importer.cli import cli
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


def run_convert(tmp_path, profile=PROFILE + UNLESS, header="", cells=""):
    """Convert a one-row export from the command line; returns the output directory."""
    source = tmp_path / "articles.csv"
    source.write_text(
        f"context_key,title,document_type,src_journal,volnum,issnum,fpage,lpage{header}\n"
        f"1,T,chapter,A Book of Essays,4,,10,20{cells}\n"
    )
    path = tmp_path / "p.toml"
    path.write_text(profile)
    out = tmp_path / "out"
    result = CliRunner().invoke(
        cli, ["convert", str(source), "--profile", str(path), "-o", str(out),
              "--as-of", "2026-11-26"],
    )
    assert result.exit_code == 0, result.output
    return out


def journal_builder(out):
    log = json.loads((out / "logs" / "conversion-log.json").read_text())
    return log["sheets"][0]["builders"]["journal"]


def journal_lines(out):
    """What the text log says of the journal builder, up to the next heading."""
    lines = (out / "logs" / "conversion-log.txt").read_text().splitlines()
    start = lines.index("Built journal:") + 1
    end = next(n for n in range(start, len(lines)) if not lines[n].startswith(" "))
    return "\n".join(lines[start:end])


class TestTheConversionLogSaysWhichRowsAreLeftAlone:
    def test_a_conversion_with_the_setting_records_it_in_its_log(self, tmp_path):
        assert journal_builder(run_convert(tmp_path))["unless"] == {
            "column": "document_type", "values": ["chapter"],
        }

    def test_the_log_still_names_the_columns_the_journal_is_built_from(self, tmp_path):
        builder = journal_builder(run_convert(tmp_path))
        assert builder["title"] == "src_journal"
        assert builder["volume"] == "volnum"
        assert builder["target"] == "custom_fields.journal:journal"

    def test_the_text_log_says_which_rows_are_given_no_journal(self, tmp_path):
        text = journal_lines(run_convert(tmp_path))
        assert "document_type" in text
        assert "chapter" in text
        assert "RowSelect" not in text

    def test_the_text_log_still_says_where_the_journal_goes(self, tmp_path):
        text = journal_lines(run_convert(tmp_path))
        assert "title ← src_journal" in text
        assert "custom_fields.journal:journal" in text

    def test_without_the_setting_the_log_gives_no_such_rule(self, tmp_path):
        out = run_convert(tmp_path, profile=PROFILE)
        assert "unless" not in journal_builder(out)
        assert "document_type" not in journal_lines(out)

    def test_the_column_the_setting_reads_counts_as_used(self, tmp_path):
        unless = 'unless = { column = "filed_as", values = ["chapter"] }\n'
        out = run_convert(tmp_path, profile=PROFILE + unless, header=",filed_as", cells=",chapter")
        log = json.loads((out / "logs" / "conversion-log.json").read_text())
        assert "filed_as" not in log["sheets"][0]["unmapped_columns"]
