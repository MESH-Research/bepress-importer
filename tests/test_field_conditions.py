"""Behavioural tests for field mappings that apply to some rows only.

A `[[sheet.field]]` may carry `when = { column, values }` (it applies only to
rows whose column holds one of the values) and `otherwise = true` (it applies
only when no mapping of the same source column above it took the value).
One mapping group can then send a column to different fields by item type.
"""

import pytest

from bepress_importer.convert import convert_workbook
from bepress_importer.profiles import ProfileError, load_profile
from bepress_importer.readers import Table, Workbook
from bepress_importer.transforms import known_transforms

AS_OF = "2026-08-25"

PROFILE = """
[profile]
name = "conditional"
schema_version = 1

[defaults]
record_id.column = "context_key"

[[sheet]]
match = "*"
collection = "things"

  [sheet.resource_type]
  constant = "textDocument-other"

  [[sheet.field]]
  source = "title"
  target = "/metadata/title"
  required = true

  [[sheet.field]]
  source = "source_publication"
  target = "/custom_fields/journal:journal/title"
  transform = "plain_text"
  args = { unless_link = true }
  when = { column = "document_type", values = ["article", "review"] }

  [[sheet.field]]
  source = "source_publication"
  target = "/custom_fields/imprint:imprint/title"
  transform = "plain_text"
  args = { unless_link = true }
  when = { column = "document_type", values = ["chapter"] }

  [[sheet.field]]
  source = "source_publication"
  target = "/metadata/identifiers"
  transform = "bare_link"
  args = { scheme = "url" }
  append = true

  [[sheet.field]]
  source = "source_publication"
  target = "/metadata/additional_descriptions"
  transform = "additional_description"
  args = { label = "Source" }
  otherwise = true
"""

COLUMNS = ("context_key", "title", "document_type", "source_publication", "isbn")


@pytest.fixture(scope="module")
def profile(tmp_path_factory):
    path = tmp_path_factory.mktemp("profiles") / "conditional.toml"
    path.write_text(PROFILE)
    return load_profile(path, known_transforms=known_transforms())


def convert(profile, **cells):
    row = {column: "" for column in COLUMNS}
    row.update(context_key="1", title="A thing", **cells)
    table = Table(name="Sheet", columns=COLUMNS, rows=(row,))
    result = convert_workbook(Workbook(tables=(table,)), profile, as_of=AS_OF)
    (record,) = result.collections["things"]
    return record, result


class TestWhen:
    def test_a_mapping_applies_to_rows_holding_one_of_its_values(self, profile):
        record, _ = convert(profile, document_type="article", source_publication="Antipode")
        assert record["custom_fields"] == {"journal:journal": {"title": "Antipode"}}
        record, _ = convert(profile, document_type="review", source_publication="Antipode")
        assert record["custom_fields"] == {"journal:journal": {"title": "Antipode"}}

    def test_another_value_sends_the_column_to_another_field(self, profile):
        record, _ = convert(profile, document_type="chapter", source_publication="A Book")
        assert record["custom_fields"] == {"imprint:imprint": {"title": "A Book"}}

    def test_the_value_is_matched_exactly_but_for_surrounding_space(self, profile):
        record, _ = convert(profile, document_type=" article ", source_publication="Antipode")
        assert record["custom_fields"] == {"journal:journal": {"title": "Antipode"}}
        record, _ = convert(profile, document_type="articles", source_publication="Antipode")
        assert "custom_fields" not in record

    def test_a_mapping_that_does_not_apply_records_no_change(self, profile):
        _, result = convert(profile, document_type="chapter", source_publication="<i>A Book</i>")
        assert [change.target for change in result.value_changes] == [
            "/custom_fields/imprint:imprint/title"
        ]


class TestOtherwise:
    def test_it_takes_a_value_no_mapping_above_took(self, profile):
        record, _ = convert(profile, document_type="film", source_publication="Onion City")
        assert "custom_fields" not in record
        assert record["metadata"]["additional_descriptions"] == [
            {"description": "Source: Onion City", "type": {"id": "other"}}
        ]

    def test_it_stands_aside_when_a_mapping_above_took_the_value(self, profile):
        record, _ = convert(profile, document_type="article", source_publication="Antipode")
        assert "additional_descriptions" not in record["metadata"]

    def test_a_link_goes_to_the_links_whatever_the_type(self, profile):
        for kind in ("article", "chapter", "film"):
            record, _ = convert(
                profile, document_type=kind, source_publication="https://example.org/show"
            )
            assert "custom_fields" not in record
            assert "additional_descriptions" not in record["metadata"]
            assert {"identifier": "https://example.org/show", "scheme": "url"} in (
                record["metadata"]["identifiers"]
            )

    def test_an_empty_cell_yields_nothing(self, profile):
        record, result = convert(profile, document_type="film", source_publication="")
        assert "additional_descriptions" not in record["metadata"]
        assert result.issues == []


class TestRequiredWithWhen:
    PROFILE = PROFILE + """
  [[sheet.field]]
  source = "isbn"
  target = "/custom_fields/imprint:imprint/isbn"
  required = true
  when = { column = "document_type", values = ["chapter"] }
"""

    @pytest.fixture
    def strict(self, tmp_path):
        path = tmp_path / "strict.toml"
        path.write_text(self.PROFILE)
        return load_profile(path, known_transforms=known_transforms())

    def test_it_is_required_of_the_rows_it_applies_to(self, strict):
        _, result = convert(strict, document_type="chapter", source_publication="A Book")
        assert [issue.record_id for issue in result.issues] == ["1"]

    def test_it_is_not_required_of_the_others(self, strict):
        _, result = convert(strict, document_type="article", source_publication="Antipode")
        assert result.issues == []


class TestTheLogDescribesTheCondition:
    def test_each_mapping_says_which_rows_it_applies_to(self, profile):
        _, result = convert(profile, document_type="article", source_publication="Antipode")
        (doc,) = result.sheet_docs
        by_target = {m["target"]: m for m in doc["mappings"]}
        assert by_target["/custom_fields/journal:journal/title"]["when"] == {
            "column": "document_type", "values": ["article", "review"]
        }
        assert by_target["/metadata/additional_descriptions"]["otherwise"] is True
        assert "when" not in by_target["/metadata/title"]
        assert "otherwise" not in by_target["/metadata/title"]


class TestProfileErrors:
    @pytest.mark.parametrize(
        "condition",
        [
            'when = { column = "document_type" }',
            'when = { values = ["article"] }',
            'when = { column = "document_type", values = [] }',
            'when = { column = "document_type", values = "article" }',
            'when = "article"',
            'otherwise = "yes"',
        ],
    )
    def test_a_malformed_condition_is_refused(self, tmp_path, condition):
        path = tmp_path / "bad.toml"
        path.write_text(PROFILE.replace("otherwise = true", condition))
        with pytest.raises(ProfileError):
            load_profile(path, known_transforms=known_transforms())
