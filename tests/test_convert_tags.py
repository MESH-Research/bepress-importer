"""Behavioural tests for the tags of a record.

Several columns can feed `kcr:user_defined_tags` (an author's keywords, the
disciplines a work was filed under), and the same word often comes from two
of them. A record carries each tag once.
"""

from bepress_importer.convert import convert_workbook
from bepress_importer.profiles import load_profile
from bepress_importer.readers import Table, Workbook
from bepress_importer.transforms import known_transforms

COLUMNS = ("context_key", "title", "keywords", "disciplines", "genre")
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
KEYWORDS = """
[[sheet.field]]
source = "keywords"
target = "/custom_fields/kcr:user_defined_tags"
transform = "split"
args = { sep = ";" }
append = true
"""
DISCIPLINES = """
[[sheet.field]]
source = "disciplines"
target = "/custom_fields/kcr:user_defined_tags"
transform = "split"
args = { sep = ", ", keep = "dc-disciplines" }
append = true
"""
GENRE_ALONE = """
[[sheet.field]]
source = "genre"
target = "/custom_fields/kcr:user_defined_tags"
"""


def convert(tmp_path, body=KEYWORDS + DISCIPLINES, **cells):
    row = {column: "" for column in COLUMNS} | {"context_key": "1", "title": "T"} | cells
    path = tmp_path / "p.toml"
    path.write_text(HEAD + body)
    profile = load_profile(path, known_transforms=known_transforms())
    table = Table(name="Inventory", columns=COLUMNS, rows=(row,))
    result = convert_workbook(Workbook(tables=(table,)), profile, as_of="2026-01-01")
    [record] = [record for records in result.collections.values() for record in records]
    return record


def tags(record):
    return record.get("custom_fields", {}).get("kcr:user_defined_tags")


class TestARepeatedTag:
    def test_a_tag_two_columns_both_give_is_kept_once(self, tmp_path):
        record = convert(tmp_path, keywords="Elections; History", disciplines="History")
        assert tags(record) == ["Elections", "History"]

    def test_case_is_disregarded_and_the_first_spelling_is_kept(self, tmp_path):
        record = convert(
            tmp_path,
            keywords="Public Policy; Elections",
            disciplines="Public policy, History",
        )
        assert tags(record) == ["Public Policy", "Elections", "History"]

    def test_a_tag_one_column_gives_twice_is_kept_once(self, tmp_path):
        record = convert(tmp_path, keywords="Law; Elections; law; LAW")
        assert tags(record) == ["Law", "Elections"]

    def test_the_other_tags_stay_in_their_order(self, tmp_path):
        record = convert(
            tmp_path,
            keywords="Zoning; Housing; Cities",
            disciplines="Urban Studies, housing, Oil, Gas, and Energy, Zoning",
        )
        assert tags(record) == [
            "Zoning", "Housing", "Cities", "Urban Studies", "Oil, Gas, and Energy",
        ]

    def test_a_name_with_commas_of_its_own_is_matched_as_one_tag(self, tmp_path):
        record = convert(
            tmp_path,
            keywords="oil, gas, and energy; Gas",
            disciplines="Oil, Gas, and Energy, History",
        )
        assert tags(record) == ["oil, gas, and energy", "Gas", "History"]


class TestTagsThatOnlyLookAlike:
    def test_words_that_differ_by_more_than_case_are_both_kept(self, tmp_path):
        record = convert(tmp_path, keywords="Art; Arts; Art History", disciplines="art  ")
        assert tags(record) == ["Art", "Arts", "Art History"]

    def test_tags_without_repeats_are_left_as_they_are(self, tmp_path):
        record = convert(tmp_path, keywords="Rivers; Maps", disciplines="Geography")
        assert tags(record) == ["Rivers", "Maps", "Geography"]


class TestARecordWithoutAListOfTags:
    def test_no_tags_means_no_tag_field(self, tmp_path):
        assert tags(convert(tmp_path)) is None

    def test_a_single_tag_that_is_not_a_list_is_left_as_it_is(self, tmp_path):
        record = convert(tmp_path, body=GENRE_ALONE, genre="Essays")
        assert tags(record) == "Essays"
