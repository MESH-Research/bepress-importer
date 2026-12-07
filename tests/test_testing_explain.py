"""Behavioural tests for testing.explain: a profile and one row in → which
columns feed which field of the record, and which only steer the import."""

from bepress_importer.profiles import load_profile
from bepress_importer.testing.explain import (
    ACCESS,
    CONTRIBUTORS,
    CREATORS,
    DOI,
    FILES,
    IDENTIFIERS,
    IMPORT_ID,
    IMPRINT,
    JOURNAL,
    RESOURCE_TYPE,
    Explanation,
    explain_row,
)
from bepress_importer.testing.rows import KeptRow

HEAD = """
[profile]
name = "p"

[defaults]
record_id.column = "context_key"
"""

SHEET = """
[[sheet]]
match = "*"
collection = "things"
"""


def profile_of(tmp_path, body, head=HEAD):
    path = tmp_path / "profile.toml"
    path.write_text(head + body)
    return load_profile(path)


def row_of(profile, cells, block=0):
    """A kept row of the profile's block, holding `cells` (column → value)."""
    return KeptRow(
        sheet="Sheet1",
        row_number=2,
        columns=tuple(cells),
        cells=dict(cells),
        block=profile.sheets[block],
        series="things",
        source_id=cells.get("context_key", ""),
    )


def explain(tmp_path, body, cells, head=HEAD, block=0):
    profile = profile_of(tmp_path, body, head)
    return explain_row(profile, row_of(profile, cells, block))


def test_a_plain_field_feeds_its_target(tmp_path):
    found = explain(
        tmp_path,
        SHEET + """
  [[sheet.field]]
  source = "title"
  target = "/metadata/title"
""",
        {"title": "A title"},
    )
    assert isinstance(found, Explanation)
    assert found.feeds["title"] == ("/metadata/title",)


def test_a_column_feeding_two_targets_keeps_both_in_profile_order(tmp_path):
    found = explain(
        tmp_path,
        SHEET + """
  [[sheet.field]]
  source = "pub_statement"
  target = "/metadata/description"
  transform = "misplaced_description"
  append = true

  [[sheet.field]]
  source = "abstract"
  target = "/metadata/description"
  transform = "strip_html"
  append = true

  [[sheet.field]]
  source = "pub_statement"
  target = "/metadata/copyright"
  transform = "rights_statement"
""",
        {"pub_statement": "© 2020 The Authors", "abstract": "About it."},
    )
    assert found.feeds["pub_statement"] == ("/metadata/description", "/metadata/copyright")
    assert found.feeds["abstract"] == ("/metadata/description",)


def test_a_target_reached_twice_by_one_column_is_named_once(tmp_path):
    found = explain(
        tmp_path,
        SHEET + """
  [[sheet.field]]
  source = "comments"
  target = "/metadata/additional_descriptions"
  transform = "additional_description"
  append = true

  [[sheet.field]]
  source = "comments"
  target = "/metadata/additional_descriptions"
  transform = "additional_description"
  append = true
  otherwise = true
""",
        {"comments": "A remark"},
    )
    assert found.feeds["comments"] == ("/metadata/additional_descriptions",)


ARGUMENT_COLUMNS = SHEET + """
  [[sheet.field]]
  source = "publication_date"
  target = "/metadata/publication_date"
  transform = "edtf_date"
  args = { season_column = "season", fallback_columns = ["start_date", "date_posted"] }

  [[sheet.field]]
  source = "pub_statement"
  target = "/metadata/description"
  transform = "misplaced_description"
  args = { unless_columns = ["abstract"] }

  [[sheet.field]]
  source = "publisher"
  target = "/metadata/publisher"
  transform = "publisher"
  args = { statement_columns = ["pub_statement"], doi_columns = ["doi", "volnum"], link_columns = ["pub_link"], fallback = "Unspecified" }

  [[sheet.field]]
  source = "keywords"
  target = "/custom_fields/kcr:user_defined_tags"
  transform = "split"
  args = { sep = ",", also_columns = ["more_keywords"] }

  [[sheet.field]]
  source = "fpage"
  target = "/custom_fields/imprint:imprint/pages"
  transform = "page_range"
  args = { last_column = "lpage" }

  [[sheet.field]]
  source = "series"
  target = "/custom_fields/kcr:book_series"
  transform = "book_series"
  args = { volume_column = "series_number" }

  [[sheet.field]]
  source = "volume"
  target = "/custom_fields/kcr:volumes/volume"
  transform = "work_volume"
  args = { series_column = "series" }
"""

ARGUMENT_CELLS = {
    name: "x"
    for name in (
        "publication_date", "season", "start_date", "date_posted", "pub_statement",
        "abstract", "publisher", "doi", "volnum", "pub_link", "keywords", "more_keywords",
        "fpage", "lpage", "series", "series_number", "volume",
    )
}


def test_the_design_s_argument_columns_feed_the_mapping_s_target(tmp_path):
    found = explain(tmp_path, ARGUMENT_COLUMNS, ARGUMENT_CELLS)
    assert found.feeds["season"] == ("/metadata/publication_date",)
    assert found.feeds["abstract"] == ("/metadata/description",)
    assert found.feeds["pub_statement"] == ("/metadata/description", "/metadata/publisher")
    assert found.feeds["doi"] == ("/metadata/publisher",)
    assert found.feeds["volnum"] == ("/metadata/publisher",)
    assert found.feeds["pub_link"] == ("/metadata/publisher",)


def test_any_other_argument_naming_columns_counts_the_same_way(tmp_path):
    found = explain(tmp_path, ARGUMENT_COLUMNS, ARGUMENT_CELLS)
    assert found.feeds["start_date"] == ("/metadata/publication_date",)
    assert found.feeds["date_posted"] == ("/metadata/publication_date",)
    assert found.feeds["more_keywords"] == ("/custom_fields/kcr:user_defined_tags",)
    assert found.feeds["lpage"] == (IMPRINT,)
    assert found.feeds["series_number"] == ("/custom_fields/kcr:book_series",)
    assert found.feeds["series"] == (
        "/custom_fields/kcr:book_series", "/custom_fields/kcr:volumes",
    )


def test_an_argument_that_names_no_column_feeds_nothing(tmp_path):
    found = explain(tmp_path, ARGUMENT_COLUMNS, {**ARGUMENT_CELLS, "Unspecified": "x", ",": "x"})
    assert "Unspecified" not in found.feeds
    assert "," not in found.feeds


def test_a_target_inside_a_field_is_named_as_the_field(tmp_path):
    found = explain(
        tmp_path,
        SHEET + """
  [[sheet.field]]
  source = "source_publication"
  target = "/custom_fields/journal:journal/title"

  [[sheet.field]]
  source = "book_title"
  target = "/custom_fields/imprint:imprint/title"

  [[sheet.field]]
  source = "degree_name"
  target = "/custom_fields/thesis:thesis/type"

  [[sheet.field]]
  source = "embargo_date"
  target = "/access"
  transform = "embargo"
""",
        {"source_publication": "x", "book_title": "x", "degree_name": "x",
         "embargo_date": "2030-01-01"},
    )
    assert found.feeds["source_publication"] == (JOURNAL,)
    assert found.feeds["book_title"] == (IMPRINT,)
    assert found.feeds["degree_name"] == ("/custom_fields/thesis:thesis",)
    assert found.feeds["embargo_date"] == (ACCESS,)


WHEN = SHEET + """
  [[sheet.field]]
  source = "source_publication"
  target = "/custom_fields/journal:journal/title"
  when = { column = "document_type", values = ["article", "review"] }

  [[sheet.field]]
  source = "source_publication"
  target = "/custom_fields/imprint:imprint/title"
  when = { column = "document_type", values = ["book_contribution"] }
"""


def test_a_mapping_whose_when_does_not_hold_feeds_nothing(tmp_path):
    found = explain(
        tmp_path, WHEN, {"source_publication": "A journal", "document_type": "article"}
    )
    assert found.feeds["source_publication"] == (JOURNAL,)


def test_the_other_mapping_applies_when_its_when_holds(tmp_path):
    found = explain(
        tmp_path, WHEN,
        {"source_publication": "A book", "document_type": " book_contribution "},
    )
    assert found.feeds["source_publication"] == (IMPRINT,)


def test_a_column_no_mapping_takes_for_this_row_is_not_fed_anywhere(tmp_path):
    found = explain(
        tmp_path, WHEN, {"source_publication": "A talk", "document_type": "presentation"}
    )
    assert "source_publication" not in found.feeds


# A mapping marked `otherwise` is passed over for a row whose value an earlier
# mapping of the same column took, as the conversion passes it over.

DESCRIPTIONS = "/metadata/additional_descriptions"

LINK_OR_NOTE = SHEET + """
  [[sheet.field]]
  source = "source_publication"
  target = "/metadata/identifiers"
  append = true
  transform = "bare_link"
  args = { scheme = "url" }

  [[sheet.field]]
  source = "source_publication"
  target = "/metadata/additional_descriptions"
  transform = "additional_description"
  args = { label = "Source" }
  append = true
  otherwise = true
"""


def test_a_cell_the_first_mapping_takes_does_not_feed_the_otherwise_mapping(tmp_path):
    found = explain(
        tmp_path, LINK_OR_NOTE, {"source_publication": "https://journal.example.org/7"}
    )
    assert found.feeds["source_publication"] == (IDENTIFIERS,)


def test_a_cell_the_first_mapping_passes_over_feeds_the_otherwise_mapping(tmp_path):
    found = explain(tmp_path, LINK_OR_NOTE, {"source_publication": "Journal of Unreal Places"})
    assert DESCRIPTIONS in found.feeds["source_publication"]


def test_a_mapping_that_is_not_otherwise_is_named_whether_or_not_it_kept_the_value(tmp_path):
    # what the profile does with the column, not whether the value survived
    found = explain(tmp_path, LINK_OR_NOTE, {"source_publication": "Journal of Unreal Places"})
    assert found.feeds["source_publication"] == (IDENTIFIERS, DESCRIPTIONS)


def test_a_blank_cell_nobody_took_still_names_the_otherwise_mapping(tmp_path):
    found = explain(tmp_path, LINK_OR_NOTE, {"source_publication": "  "})
    assert found.feeds["source_publication"] == (IDENTIFIERS, DESCRIPTIONS)


TITLE_LINK_OR_NOTE = SHEET + """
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
  when = { column = "document_type", values = ["book_contribution"] }
""" + LINK_OR_NOTE.removeprefix(SHEET)


def test_a_journal_title_taken_for_an_article_is_not_also_a_note(tmp_path):
    found = explain(
        tmp_path, TITLE_LINK_OR_NOTE,
        {"source_publication": "Journal of Unreal Places", "document_type": "article"},
    )
    assert found.feeds["source_publication"] == (JOURNAL, IDENTIFIERS)


def test_a_link_where_a_journal_title_goes_is_not_also_a_note(tmp_path):
    found = explain(
        tmp_path, TITLE_LINK_OR_NOTE,
        {"source_publication": "https://journal.example.org/7", "document_type": "article"},
    )
    assert found.feeds["source_publication"] == (JOURNAL, IDENTIFIERS)


def test_a_title_no_mapping_takes_for_this_kind_of_row_is_a_note(tmp_path):
    found = explain(
        tmp_path, TITLE_LINK_OR_NOTE,
        {"source_publication": "A talk somewhere", "document_type": "presentation"},
    )
    assert found.feeds["source_publication"] == (IDENTIFIERS, DESCRIPTIONS)


def test_with_doi_registration_a_taken_title_is_still_not_a_note(tmp_path):
    found = explain(
        tmp_path, TITLE_LINK_OR_NOTE,
        {"source_publication": "Journal of Unreal Places", "document_type": "article"},
        head=DOI_HEAD,
    )
    assert found.feeds["source_publication"] == (JOURNAL, IDENTIFIERS, DOI)


PLAIN_THEN_OTHERWISE = SHEET + """
  [[sheet.field]]
  source = "comments"
  target = "/metadata/description"

  [[sheet.field]]
  source = "comments"
  target = "/metadata/additional_descriptions"
  transform = "additional_description"
  append = true
  otherwise = true

  [[sheet.field]]
  source = "notes"
  target = "/metadata/additional_descriptions"
  transform = "additional_description"
  append = true
  otherwise = true
"""


def test_a_mapping_without_a_transform_takes_a_filled_cell(tmp_path):
    found = explain(tmp_path, PLAIN_THEN_OTHERWISE, {"comments": "A remark", "notes": ""})
    assert found.feeds["comments"] == ("/metadata/description",)


def test_a_mapping_without_a_transform_does_not_take_a_blank_cell(tmp_path):
    found = explain(tmp_path, PLAIN_THEN_OTHERWISE, {"comments": " ", "notes": ""})
    assert found.feeds["comments"] == ("/metadata/description", DESCRIPTIONS)


def test_an_otherwise_mapping_is_only_passed_over_for_its_own_column(tmp_path):
    found = explain(
        tmp_path, PLAIN_THEN_OTHERWISE, {"comments": "A remark", "notes": "Another"}
    )
    assert found.feeds["notes"] == (DESCRIPTIONS,)


EMBARGO_OR_NOTE = SHEET + """
  [[sheet.field]]
  source = "embargo_date"
  target = "/access"
  transform = "embargo"

  [[sheet.field]]
  source = "embargo_date"
  target = "/metadata/additional_descriptions"
  transform = "additional_description"
  append = true
  otherwise = true
"""


def test_an_embargo_far_in_the_future_is_taken_as_an_embargo(tmp_path):
    found = explain(tmp_path, EMBARGO_OR_NOTE, {"embargo_date": "2999-01-01"})
    assert found.feeds["embargo_date"] == (ACCESS,)


def test_an_embargo_long_past_is_passed_over(tmp_path):
    found = explain(tmp_path, EMBARGO_OR_NOTE, {"embargo_date": "1999-01-01"})
    assert found.feeds["embargo_date"] == (ACCESS, DESCRIPTIONS)


def test_explaining_a_row_leaves_it_as_it_was(tmp_path):
    profile = profile_of(tmp_path, TITLE_LINK_OR_NOTE)
    cells = {"source_publication": "Journal of Unreal Places", "document_type": "article"}
    row = row_of(profile, cells)
    explain_row(profile, row)
    assert row.cells == cells


# A column that only decides which mappings apply steers the import.


def test_a_column_only_a_when_reads_has_a_role_and_feeds_nothing(tmp_path):
    found = explain(
        tmp_path, WHEN, {"source_publication": "A journal", "document_type": "article"}
    )
    assert "document_type" not in found.feeds
    assert found.roles["document_type"].strip()
    assert "source_publication" not in found.roles


def test_a_when_column_has_its_role_whichever_mapping_holds_for_the_row(tmp_path):
    article = explain(
        tmp_path, WHEN, {"source_publication": "A journal", "document_type": "article"}
    )
    talk = explain(
        tmp_path, WHEN, {"source_publication": "A talk", "document_type": "presentation"}
    )
    assert talk.roles["document_type"] == article.roles["document_type"]


def test_a_when_column_that_is_also_imported_has_no_role(tmp_path):
    found = explain(
        tmp_path,
        WHEN + '''
  [sheet.resource_type]
  column = "document_type"
''',
        {"source_publication": "A journal", "document_type": "article"},
    )
    assert found.feeds["document_type"] == (RESOURCE_TYPE,)
    assert "document_type" not in found.roles


def test_a_when_column_that_already_steers_keeps_that_role_alone(tmp_path):
    steered = """
[[sheet]]
match = "*"
collection = "things"
select = { column = "document_type", values = ["article"] }
"""
    cells = {"source_publication": "A journal", "document_type": "article"}
    without = explain(tmp_path, steered, cells)
    with_when = explain(tmp_path, steered + WHEN.removeprefix(SHEET), cells)
    assert with_when.roles["document_type"] == without.roles["document_type"]


def test_a_when_column_the_sheet_does_not_have_has_no_role(tmp_path):
    found = explain(tmp_path, WHEN, {"source_publication": "A journal"})
    assert found.roles == {}


def test_the_resource_type_column_feeds_the_record_type(tmp_path):
    found = explain(
        tmp_path,
        SHEET + """
  [sheet.resource_type]
  column = "document_type"
  map = { article = "textDocument-journalArticle" }
""",
        {"document_type": "article"},
    )
    assert found.feeds["document_type"] == (RESOURCE_TYPE,)


def test_a_constant_resource_type_reads_no_column(tmp_path):
    found = explain(
        tmp_path,
        SHEET + """
  [sheet.resource_type]
  constant = "textDocument-thesis"
""",
        {"document_type": "article"},
    )
    assert "document_type" not in found.feeds


AUTHORS_HEAD = HEAD + """
[defaults.author_columns]
prefix = "author"
max = 3
json_column = "authors"
"""

PEOPLE = SHEET + """
  [sheet.contributors]
  prefix = "advisor"
  max = 2
  role = "supervisor"
"""

PEOPLE_CELLS = {
    "author1_fname": "Ada", "author1_mname": "B", "author1_lname": "Cole",
    "author1_suffix": "Jr", "author1_institution": "Example University",
    "author1_is_corporate": "FALSE", "author1_email": "ada@example.org",
    "author2_institution": "Another Place", "author3_lname": "Third",
    "author4_lname": "Beyond the last", "authors": "[]",
    "advisor1": "Dee Evans", "advisor2": "", "advisor3": "Past the last",
    "advisor1_note": "x", "coauthor1_fname": "x",
}


def test_author_columns_and_the_authors_json_column_feed_creators(tmp_path):
    found = explain(tmp_path, PEOPLE, PEOPLE_CELLS, head=AUTHORS_HEAD)
    for column in (
        "author1_fname", "author1_mname", "author1_lname", "author1_suffix",
        "author1_institution", "author1_is_corporate", "author2_institution",
        "author3_lname", "authors",
    ):
        assert found.feeds[column] == (CREATORS,), column


def test_author_columns_the_profile_does_not_read_feed_nothing(tmp_path):
    found = explain(tmp_path, PEOPLE, PEOPLE_CELLS, head=AUTHORS_HEAD)
    # an address is not part of a creator; author 4 is past the profile's last
    for column in ("author1_email", "author4_lname", "coauthor1_fname"):
        assert column not in found.feeds, column


def test_contributor_columns_feed_contributors(tmp_path):
    found = explain(tmp_path, PEOPLE, PEOPLE_CELLS, head=AUTHORS_HEAD)
    assert found.feeds["advisor1"] == (CONTRIBUTORS,)
    assert found.feeds["advisor2"] == (CONTRIBUTORS,)  # blank in this row, read all the same
    assert "advisor3" not in found.feeds
    assert "advisor1_note" not in found.feeds


def test_without_a_contributors_table_advisor_columns_feed_nothing(tmp_path):
    found = explain(tmp_path, SHEET, PEOPLE_CELLS, head=AUTHORS_HEAD)
    assert "advisor1" not in found.feeds


def test_the_institution_columns_a_transform_looks_through_feed_its_target(tmp_path):
    found = explain(
        tmp_path,
        SHEET + """
  [[sheet.field]]
  source = "author1_institution"
  target = "/custom_fields/thesis:thesis/university"
  transform = "author_institution"
  args = { prefix = "author", max = 2, default = "Example University" }
""",
        {"author1_institution": "", "author2_institution": "Another Place",
         "author3_institution": "A third"},
        head=AUTHORS_HEAD,
    )
    assert found.feeds["author1_institution"] == (
        "/custom_fields/thesis:thesis", CREATORS,
    )
    assert found.feeds["author2_institution"] == (
        "/custom_fields/thesis:thesis", CREATORS,
    )
    assert found.feeds["author3_institution"] == (CREATORS,)


def test_journal_and_imprint_columns_feed_those_fields(tmp_path):
    found = explain(
        tmp_path,
        SHEET + """
  [sheet.journal]
  title = "src_journal"
  volume = "volnum"
  issue = "issnum"
  issn = "issn"
  pages = { first = "fpage", last = "lpage" }

  [sheet.imprint]
  title = "book_title"
  isbn = "isbn"
  place = "city"
  pages = "extent"
""",
        {name: "1" for name in (
            "src_journal", "volnum", "issnum", "issn", "fpage", "lpage", "book_title",
            "isbn", "city", "extent",
        )},
    )
    for column in ("src_journal", "volnum", "issnum", "issn", "fpage", "lpage"):
        assert found.feeds[column] == (JOURNAL,), column
    for column in ("book_title", "isbn", "city", "extent"):
        assert found.feeds[column] == (IMPRINT,), column


def test_the_record_id_column_feeds_the_import_id_alone(tmp_path):
    # a tester sees the row's id as a field of its own, not among the identifiers
    found = explain(tmp_path, SHEET, {"context_key": "42", "title": "T"})
    assert found.feeds["context_key"] == (IMPORT_ID,)


def test_a_record_id_column_a_mapping_also_reads_feeds_that_mapping_s_target_too(tmp_path):
    found = explain(
        tmp_path,
        SHEET + """
  [[sheet.field]]
  source = "context_key"
  target = "/metadata/identifiers"
  transform = "identifier"
  args = { scheme = "other" }
  append = true
""",
        {"context_key": "42", "title": "T"},
    )
    assert set(found.feeds["context_key"]) == {IMPORT_ID, IDENTIFIERS}


def test_the_record_id_column_is_the_one_the_profile_names(tmp_path):
    found = explain(
        tmp_path, SHEET, {"context_key": "42", "article_id": "7"},
        head='[profile]\nname = "p"\n[defaults]\nrecord_id.column = "article_id"\n',
    )
    assert found.feeds["article_id"] == (IMPORT_ID,)
    assert "context_key" not in found.feeds


def test_the_url_column_feeds_the_identifiers(tmp_path):
    found = explain(
        tmp_path, SHEET, {"context_key": "42", "calc_url": "https://example.org/42"},
        head=HEAD + 'url_identifier.column = "calc_url"\n',
    )
    assert found.feeds["calc_url"] == (IDENTIFIERS,)


def test_without_a_url_column_setting_no_url_column_is_read(tmp_path):
    found = explain(tmp_path, SHEET, {"context_key": "42", "calc_url": "https://example.org"})
    assert "calc_url" not in found.feeds


DOI_HEAD = HEAD + """
[defaults.doi_pid]
provider = "external"
"""

IDENTIFIER_FIELDS = SHEET + """
  [[sheet.field]]
  source = "doi"
  target = "/metadata/identifiers"
  transform = "identifier"
  args = { scheme = "doi", normalize = "doi" }
  append = true

  [[sheet.field]]
  source = "pub_link"
  target = "/metadata/identifiers"
  transform = "identifier"
  args = { scheme = "url", doi_references = true }
  append = true

  [[sheet.field]]
  source = "volnum"
  target = "/metadata/identifiers"
  transform = "doi_mention"
  append = true

  [[sheet.field]]
  source = "isbn"
  target = "/metadata/identifiers"
  transform = "identifier"
  args = { scheme = "isbn" }
  append = true

  [[sheet.field]]
  source = "title"
  target = "/metadata/title"
"""

IDENTIFIER_CELLS = {
    "context_key": "42", "doi": "10.1234/x", "pub_link": "https://doi.org/10.1234/x",
    "volnum": "doi:10.1234/x", "isbn": "9780000000002", "title": "T",
}


def test_with_doi_registration_a_column_mapped_to_identifiers_also_feeds_the_doi(tmp_path):
    found = explain(tmp_path, IDENTIFIER_FIELDS, IDENTIFIER_CELLS, head=DOI_HEAD)
    assert found.feeds["doi"] == (IDENTIFIERS, DOI)
    assert found.feeds["pub_link"] == (IDENTIFIERS, DOI)
    assert found.feeds["volnum"] == (IDENTIFIERS, DOI)
    assert found.feeds["title"] == ("/metadata/title",)


def test_the_record_id_never_feeds_the_doi(tmp_path):
    found = explain(tmp_path, IDENTIFIER_FIELDS, IDENTIFIER_CELLS, head=DOI_HEAD)
    assert DOI not in found.feeds["context_key"]


def test_an_identifier_of_another_scheme_cannot_be_the_doi(tmp_path):
    found = explain(tmp_path, IDENTIFIER_FIELDS, IDENTIFIER_CELLS, head=DOI_HEAD)
    assert found.feeds["isbn"] == (IDENTIFIERS,)


def test_without_doi_registration_nothing_feeds_the_doi(tmp_path):
    found = explain(tmp_path, IDENTIFIER_FIELDS, IDENTIFIER_CELLS)
    assert found.feeds["doi"] == (IDENTIFIERS,)
    assert found.feeds["pub_link"] == (IDENTIFIERS,)


FILES_TABLE = """
[files]
s3 = "s3://example-archive/site/"
url_column = "front_end_url"
fulltext_column = "has_fulltext"
original_column = "native_filename"
supplemental_column = "supplemental_filenames"
download_column = "download_url"
"""

FILE_CELLS = {
    "front_end_url": "https://example.org/things/1", "has_fulltext": "TRUE",
    "native_filename": "paper.pdf", "supplemental_filenames": "data.csv",
    "download_url": "https://example.org/things/1/download",
    "multimedia_url": "https://example.org/watch/1",
}


def test_the_five_file_columns_feed_the_files(tmp_path):
    found = explain(tmp_path, SHEET, FILE_CELLS, head=HEAD + FILES_TABLE)
    for column in (
        "front_end_url", "has_fulltext", "native_filename", "supplemental_filenames",
        "download_url",
    ):
        assert found.feeds[column] == (FILES,), column
    assert "multimedia_url" not in found.feeds


def test_a_cover_column_feeds_the_files_too(tmp_path):
    found = explain(
        tmp_path, SHEET, {**FILE_CELLS, "upload_cover_image": "upload_image"},
        head=HEAD + FILES_TABLE + 'cover_column = "upload_cover_image"\n',
    )
    assert found.feeds["upload_cover_image"] == (FILES,)


def test_without_a_cover_column_that_cell_feeds_nothing(tmp_path):
    found = explain(
        tmp_path, SHEET, {**FILE_CELLS, "upload_cover_image": "upload_image"},
        head=HEAD + FILES_TABLE,
    )
    assert "upload_cover_image" not in found.feeds


def test_the_media_column_feeds_the_files_and_the_identifiers(tmp_path):
    found = explain(
        tmp_path, SHEET, FILE_CELLS, head=HEAD + '[media]\ncolumn = "multimedia_url"\n'
    )
    assert found.feeds["multimedia_url"] == (FILES, IDENTIFIERS)
    assert "native_filename" not in found.feeds


STEERED = """
[[sheet]]
match = "*"
collection = "journals"
select = { column = "publication", values = ["fac_journ"] }

  [sheet.filter]
  column = "state"
  keep = ["published"]

  [[sheet.field]]
  source = "title"
  target = "/metadata/title"

[[sheet]]
match = "*"
collection = "inventory"
collection_column = "publication"

  [sheet.filter]
  column = "state"
  keep = ["published", "restricted"]

  [[sheet.field]]
  source = "title"
  target = "/metadata/title"

  [[sheet.field]]
  source = "state"
  target = "/custom_fields/kcr:user_defined_tags"
  transform = "prefixed_tag"
  args = { prefix = "state" }
"""

STEERED_CELLS = {"title": "T", "publication": "fac_journ", "state": "published"}


def test_the_select_and_filter_columns_have_roles_and_feed_nothing(tmp_path):
    found = explain(tmp_path, STEERED, STEERED_CELLS)
    assert set(found.roles) == {"publication", "state"}
    assert "publication" not in found.feeds
    assert "state" not in found.feeds


def test_a_role_says_in_words_what_the_column_does(tmp_path):
    found = explain(tmp_path, STEERED, STEERED_CELLS)
    assert "mapping rules" in found.roles["publication"]
    assert "published" in found.roles["state"]
    assert found.roles["publication"] != found.roles["state"]


def test_the_column_a_block_names_its_collections_from_has_a_role(tmp_path):
    found = explain(tmp_path, STEERED, {**STEERED_CELLS, "publication": "posters"}, block=1)
    assert "series" in found.roles["publication"]
    assert "publication" not in found.feeds


def test_a_steering_column_a_mapping_also_reads_is_in_both(tmp_path):
    found = explain(tmp_path, STEERED, {**STEERED_CELLS, "publication": "posters"}, block=1)
    assert found.feeds["state"] == ("/custom_fields/kcr:user_defined_tags",)
    assert "restricted" in found.roles["state"]


def test_a_row_is_explained_by_the_block_it_is_routed_to(tmp_path):
    profile = profile_of(tmp_path, STEERED)
    first = explain_row(profile, row_of(profile, STEERED_CELLS, block=0))
    second = explain_row(profile, row_of(profile, STEERED_CELLS, block=1))
    assert "state" not in first.feeds
    assert "state" in second.feeds


EVERYTHING = SHEET + """
  [sheet.resource_type]
  column = "document_type"

  [[sheet.field]]
  source = "title"
  target = "/metadata/title"

  [[sheet.field]]
  source = "publication_date"
  target = "/metadata/publication_date"
  transform = "edtf_date"
  args = { season_column = "season" }

  [sheet.journal]
  title = "src_journal"

  [sheet.contributors]
  prefix = "advisor"
  max = 3
  role = "supervisor"
"""


def test_a_column_the_sheet_does_not_have_is_named_nowhere(tmp_path):
    found = explain(
        tmp_path, EVERYTHING + '  [sheet.filter]\n  column = "state"\n  keep = ["published"]\n',
        {"title": "T", "context_key": "1"}, head=AUTHORS_HEAD + FILES_TABLE,
    )
    assert set(found.feeds) == {"title", "context_key"}
    assert found.roles == {}


def test_a_filled_column_nothing_reads_is_named_nowhere(tmp_path):
    found = explain(
        tmp_path, EVERYTHING,
        {"title": "T", "submitted_by": "someone@example.org", "notes": "private"},
    )
    assert "submitted_by" not in found.feeds
    assert "notes" not in found.feeds
    assert "submitted_by" not in found.roles
    assert "notes" not in found.roles


def test_a_blank_cell_s_column_is_still_named(tmp_path):
    # what the profile does with a column, not whether this row has a value
    found = explain(tmp_path, EVERYTHING, {"title": "", "season": "", "src_journal": ""})
    assert found.feeds["title"] == ("/metadata/title",)
    assert found.feeds["season"] == ("/metadata/publication_date",)
    assert found.feeds["src_journal"] == (JOURNAL,)


EMAILS_HEAD = HEAD + """
[defaults.author_columns]
prefix = "author"
max = 2
emails = true
"""


def test_an_authors_address_feeds_the_creators_when_the_profile_imports_it(tmp_path):
    cells = {"context_key": "1", "author1_lname": "Kell", "author1_email": "a@b.edu"}

    found = explain(tmp_path, SHEET, cells, head=EMAILS_HEAD)

    assert found.feeds["author1_email"] == (CREATORS,)


def test_an_authors_address_feeds_nothing_when_the_profile_leaves_it_out(tmp_path):
    cells = {"context_key": "1", "author1_lname": "Kell", "author1_email": "a@b.edu"}

    found = explain(tmp_path, SHEET, cells)

    assert "author1_email" not in found.feeds
