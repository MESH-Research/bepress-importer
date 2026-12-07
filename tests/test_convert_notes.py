"""Behavioural tests for the notes of a record.

`kcr:notes` holds text, and what the importer keeps there is a JSON object:
every column a profile maps to the field becomes a key of it, named for the
column, with the mapped value as its value.
"""

import json

import pytest

from bepress_importer.convert import convert_workbook
from bepress_importer.profiles import ProfileError, load_profile
from bepress_importer.readers import Table, Workbook
from bepress_importer.transforms import known_transforms

COLUMNS = ("context_key", "title", "disciplines", "manuscript_id", "state")
HEAD = """
[profile]
name = "p"
[[sheet]]
match = "*"
collection = "articles"
[sheet.resource_type]
constant = "textDocument-journalArticle"
[[sheet.field]]
source = "title"
target = "/metadata/title"
"""
DISCIPLINES = """
[[sheet.field]]
source = "disciplines"
target = "/custom_fields/kcr:notes"
transform = "split"
args = { sep = ";", join = ", " }
"""
MANUSCRIPT = """
[[sheet.field]]
source = "manuscript_id"
target = "/custom_fields/kcr:notes"
"""


def profile(tmp_path, body):
    path = tmp_path / "p.toml"
    path.write_text(HEAD + body)
    return load_profile(path, known_transforms=known_transforms())


def convert(tmp_path, body=DISCIPLINES + MANUSCRIPT, **cells):
    row = {column: "" for column in COLUMNS} | {"context_key": "1", "title": "T"} | cells
    table = Table(name="Inventory", columns=COLUMNS, rows=(row,))
    result = convert_workbook(Workbook(tables=(table,)), profile(tmp_path, body),
                              as_of="2026-01-01")
    [record] = [record for records in result.collections.values() for record in records]
    return record


def held(record):
    """What the record's notes field holds, as it would be sent."""
    return record.get("custom_fields", {}).get("kcr:notes")


def notes(record):
    """The record's notes read as JSON; the field as it stands if they are not."""
    text = held(record)
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return text


class TestOneColumnMappedToTheNotes:
    def test_it_is_a_key_named_for_its_column(self, tmp_path):
        record = convert(tmp_path, MANUSCRIPT, manuscript_id="1321")
        assert notes(record) == {"manuscript_id": "1321"}

    def test_the_field_is_sent_as_text(self, tmp_path):
        record = convert(tmp_path, MANUSCRIPT, manuscript_id="1321")
        assert isinstance(held(record), str)

    def test_the_value_is_what_the_mapping_makes_of_the_cell(self, tmp_path):
        record = convert(tmp_path, DISCIPLINES, disciplines="Physics; Optics")
        assert notes(record) == {"disciplines": "Physics, Optics"}

    def test_a_blank_cell_leaves_the_record_without_notes(self, tmp_path):
        assert held(convert(tmp_path, MANUSCRIPT, manuscript_id="  ")) is None

    def test_letters_outside_ascii_are_kept_as_written(self, tmp_path):
        record = convert(tmp_path, DISCIPLINES, disciplines="Études françaises")
        assert "Études françaises" in held(record)
        assert notes(record) == {"disciplines": "Études françaises"}


class TestSeveralColumnsMappedToTheNotes:
    def test_each_adds_its_key_to_the_same_notes(self, tmp_path):
        record = convert(tmp_path, disciplines="Physics; Optics", manuscript_id="1321")
        assert notes(record) == {"disciplines": "Physics, Optics", "manuscript_id": "1321"}

    def test_the_keys_come_in_the_order_the_profile_maps_them(self, tmp_path):
        record = convert(tmp_path, MANUSCRIPT + DISCIPLINES,
                         disciplines="Physics", manuscript_id="1321")
        assert list(notes(record)) == ["manuscript_id", "disciplines"]

    def test_a_blank_cell_adds_no_key(self, tmp_path):
        record = convert(tmp_path, disciplines="", manuscript_id="1321")
        assert notes(record) == {"manuscript_id": "1321"}

    def test_with_every_cell_blank_there_are_no_notes(self, tmp_path):
        assert held(convert(tmp_path)) is None

    def test_a_mapping_whose_condition_does_not_hold_adds_no_key(self, tmp_path):
        only_drafts = MANUSCRIPT + 'when = { column = "state", values = ["draft"] }\n'
        record = convert(tmp_path, DISCIPLINES + only_drafts, disciplines="Physics",
                         manuscript_id="1321", state="published")
        assert notes(record) == {"disciplines": "Physics"}

    def test_a_value_with_quotes_and_braces_survives(self, tmp_path):
        cell = 'He said "no" {twice}, \\ and left'
        record = convert(tmp_path, disciplines=cell, manuscript_id="1321")
        assert notes(record) == {"disciplines": cell, "manuscript_id": "1321"}


class TestTheProfile:
    def test_columns_can_share_the_notes_without_saying_they_append(self, tmp_path):
        made = profile(tmp_path, DISCIPLINES + MANUSCRIPT)
        assert [f.source for f in made.sheets[0].fields] == [
            "title", "disciplines", "manuscript_id"]

    def test_any_other_field_shared_this_way_is_still_refused(self, tmp_path):
        twice = (
            '[[sheet.field]]\nsource = "disciplines"\ntarget = "/metadata/description"\n'
            '[[sheet.field]]\nsource = "manuscript_id"\ntarget = "/metadata/description"\n'
        )
        with pytest.raises(ProfileError, match="append"):
            profile(tmp_path, twice)
