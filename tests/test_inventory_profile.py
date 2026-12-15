"""Behavioural tests for the Bucknell Content Inventory profile.

One flat inventory table carries every collection; the profile routes rows to
per-collection mapping groups via `select` on the `publication` column, so the
collections we remapped for the Bucknell collection export (theses, journal
articles, books, press, podcasts...) keep those mappings here too. Everything
else falls to a generic catch-all group.
"""

import json
from pathlib import Path
from types import MappingProxyType

import pytest

from bepress_importer.convert import convert_workbook
from bepress_importer.profiles import load_profile
from bepress_importer.readers import Table, Workbook
from bepress_importer.transforms import known_transforms

PROFILE = Path(__file__).parent.parent / "profiles" / "inventory-bucknell.toml"
AS_OF = "2026-08-25"


@pytest.fixture(scope="module")
def profile():
    return load_profile(PROFILE, known_transforms=known_transforms())


def block(profile, collection):
    matches = [s for s in profile.sheets if s.collection == collection]
    assert matches, f"no [[sheet]] block for collection {collection!r}"
    return matches[0]


def field(sheet, target):
    matches = [f for f in sheet.fields if f.target == target]
    assert matches, f"no field targeting {target!r}"
    return matches[0]


class TestProfileShape:
    def test_profile_is_the_bucknell_content_inventory_mapping(self, profile):
        assert profile.name == "inventory-bucknell"

    def test_declares_the_content_inventory_format_signature(self, profile):
        assert set(profile.signature_columns) == {"context_key", "state", "document_type"}

    def test_every_bucknell_collection_has_a_selected_group(self, profile):
        selected = {
            s.collection: s.select.values
            for s in profile.sheets
            if s.select is not None
        }
        assert selected == {
            "fac_journ": ("fac_journ",),
            "masters_theses": ("masters_theses",),
            "honors_theses": ("honors_theses",),
            "books": ("books",),
            "fac_books": ("fac_books",),
            "fac_conf": ("fac_conf",),
            "fac_coll": ("fac_coll",),
            "fac_pubs": ("fac_pubs",),
            "bucknell-press": ("bucknell-press",),
            "bucknell_digital_scholarship": ("bucknell_digital_scholarship",),
            "dssrf": ("dssrf",),
            "bucknell-occupied": ("bucknell-occupied",),
        }

    def test_selection_column_is_publication(self, profile):
        for sheet in profile.sheets:
            if sheet.select is not None:
                assert sheet.select.column == "publication"

    def test_the_last_group_is_the_catch_all(self, profile):
        assert profile.sheets[-1].select is None
        assert profile.sheets[-1].collection == "inventory"

    def test_only_published_rows_are_imported_in_every_group(self, profile):
        for sheet in profile.sheets:
            assert sheet.filter is not None, f"{sheet.collection}: missing state filter"
            assert sheet.filter.column == "state"
            assert sheet.filter.keep == ("published",)

    def test_record_identity_is_context_key_with_no_url_column(self, profile):
        assert profile.defaults.record_id_column == "context_key"
        assert profile.defaults.url_column is None

    def test_its_records_carry_the_bisonworks_prefix(self, profile):
        assert profile.defaults.import_id("11658341") == "bisonworks:11658341"

    def test_author_columns_cover_the_widest_inventory_rows(self, profile):
        # bnell.xlsx carries author1..author72 column groups
        assert profile.defaults.authors.max >= 72

    def test_legend_sheets_never_match(self, profile):
        assert profile.match_sheets("Field Names", columns=("Fields included",)) == ()


class TestJournalArticlesGroup:
    def test_document_types_follow_the_bucknell_mapping(self, profile):
        rt = block(profile, "fac_journ").resource_type
        assert rt.map["article"] == "textDocument-journalArticle"
        assert rt.map["book_contribution"] == "textDocument-bookSection"
        assert rt.map["popular_press"] == "textDocument-magazineArticle"
        assert rt.default == "textDocument-journalArticle"

    def test_journal_metadata_columns_build_the_journal_field(self, profile):
        journal = block(profile, "fac_journ").journal
        assert journal.title == "src_journal"
        assert journal.volume == "volnum"
        assert journal.issue == "issnum"
        assert journal.pages_first == "fpage"
        assert journal.pages_last == "lpage"

    def test_publication_statement_becomes_copyright(self, profile):
        mapping = field(block(profile, "fac_journ"), "/metadata/copyright")
        assert mapping.source == "pub_statement"

    def test_pub_link_and_doi_accumulate_into_identifiers(self, profile):
        sheet = block(profile, "fac_journ")
        sources = {
            f.source for f in sheet.fields if f.target == "/metadata/identifiers"
        }
        assert {"pub_link", "doi"} <= sources


class TestThesesGroups:
    @pytest.mark.parametrize("collection", ["masters_theses", "honors_theses"])
    def test_thesis_custom_fields_follow_the_bucknell_mapping(self, profile, collection):
        sheet = block(profile, collection)
        assert field(sheet, "/custom_fields/thesis:thesis/type").source == "degree_name"
        assert field(sheet, "/custom_fields/thesis:thesis/department").source == "department"
        assert (
            field(sheet, "/custom_fields/kcr:institution_department").source == "department2"
        )

    @pytest.mark.parametrize("collection", ["masters_theses", "honors_theses"])
    def test_university_defaults_to_bucknell(self, profile, collection):
        mapping = field(block(profile, collection), "/custom_fields/thesis:thesis/university")
        assert mapping.transform == "author_institution"
        assert mapping.args.get("default") == "Bucknell University"

    @pytest.mark.parametrize("collection", ["masters_theses", "honors_theses"])
    def test_the_concentration_is_the_thesiss_discipline(self, profile, collection):
        mapping = field(block(profile, collection), "/custom_fields/kcr:discipline")
        assert mapping.source == "concentration"

    @pytest.mark.parametrize("collection", ["masters_theses", "honors_theses"])
    def test_a_comment_that_is_only_the_word_public_is_not_a_note(self, profile, collection):
        record = converted(profile, publication=collection, comments="PUBLIC")
        assert "additional_descriptions" not in record["metadata"]

    @pytest.mark.parametrize("collection", ["masters_theses", "honors_theses"])
    def test_any_other_comment_on_a_thesis_is_kept(self, profile, collection):
        record = converted(
            profile, publication=collection, comments="Not for PUBLIC release before 2014.",
        )
        assert [
            note["description"] for note in record["metadata"]["additional_descriptions"]
        ] == ["Not for PUBLIC release before 2014."]

    @pytest.mark.parametrize("collection", ["masters_theses", "honors_theses"])
    def test_advisors_become_committee_members(self, profile, collection):
        contributors = block(profile, collection).contributors
        assert contributors.prefix == "advisor"
        assert contributors.role == "committeeMember"


class TestBooksAndPressGroups:
    def test_authored_books_are_books_with_an_imprint_place(self, profile):
        sheet = block(profile, "books")
        assert sheet.resource_type.constant == "textDocument-book"
        assert sheet.imprint.place == "city"
        assert field(sheet, "/metadata/publisher").source == "publisher"
        isbn = field(sheet, "/metadata/identifiers")
        assert isbn.source == "identifier"
        assert isbn.args.get("scheme") == "isbn"

    def test_press_records_get_the_press_publisher_constant(self, profile):
        sheet = block(profile, "bucknell-press")
        assert sheet.constants["/metadata/publisher"] == "Bucknell University Press"

    def test_a_press_books_page_count_is_its_pagination(self, profile):
        record = converted(profile, publication="bucknell-press", bu_type="text; 184 pages")
        assert custom(record, "imprint:imprint")["pages"] == "184"

    def test_how_a_press_book_is_described_is_kept_whole_in_the_notes(self, profile):
        cell = "text, 6 b-w illus., 8 color illus.; 214 pages"
        record = converted(profile, publication="bucknell-press", bu_type=cell)
        assert custom(record, "imprint:imprint")["pages"] == "214"
        assert other_notes(record) == {"bu_type": cell}

    def test_a_press_books_page_count_is_not_one_of_its_tags(self, profile):
        record = converted(
            profile, publication="bucknell-press", bu_type="text; 184 pages", keywords="poetry",
        )
        assert tags(record) == ["poetry"]

    def test_a_press_book_with_no_extent_has_no_pagination(self, profile):
        record = converted(profile, publication="bucknell-press")
        assert "pages" not in (custom(record, "imprint:imprint") or {})

    def test_press_all_rights_reserved_marker(self, profile):
        sheet = block(profile, "bucknell-press")
        rights = [f for f in sheet.fields if f.target == "/metadata/rights"]
        assert any(f.transform == "constant_if_present" for f in rights)


class TestPodcastsGroup:
    def test_bucknell_occupied_rows_are_podcast_episodes(self, profile):
        rt = block(profile, "bucknell-occupied").resource_type
        assert rt.map.get("interview") == "audiovisual-podcastEpisode"
        assert rt.default == "audiovisual-podcastEpisode"

    def test_duration_maps_to_sizes(self, profile):
        assert field(block(profile, "bucknell-occupied"), "/metadata/sizes").source == "duration"


class TestCatchAllGroup:
    def test_event_rows_fall_back_to_their_start_date(self, profile):
        mapping = field(block(profile, "inventory"), "/metadata/publication_date")
        assert mapping.args.get("fallback_columns")[0] == "start_date"

    def test_inventory_document_types_are_mapped(self, profile):
        rt = block(profile, "inventory").resource_type
        assert rt.map["poster"] == "presentation-conferencePoster"
        assert rt.map["conference_paper"] == "presentation-conferencePaper"
        assert rt.map["exhibition"] == "other-event"
        assert rt.map["abstracts"] == "textDocument-abstract"
        assert rt.map["installation"] == "image-visualArt"
        assert rt.default == "textDocument-other"

    def test_pub_link_is_a_work_level_url_identifier(self, profile):
        # odt convention: work URLs go to metadata.identifiers; the
        # kcr:publication_url custom field is reserved for series-level URLs
        mapping = next(
            f for f in block(profile, "inventory").fields if f.source == "pub_link"
        )
        assert mapping.target == "/metadata/identifiers"
        assert mapping.args.get("scheme") == "url"

    def test_no_group_maps_the_publication_url_custom_field(self, profile):
        for sheet in profile.sheets:
            targets = {f.target for f in sheet.fields}
            assert "/custom_fields/kcr:publication_url" not in targets, sheet.collection


def test_every_mapped_resource_type_exists_in_the_vocabulary(profile):
    vocab_path = (
        Path(__file__).parent.parent / "src" / "bepress_importer" / "vocab"
        / "resource_types.json"
    )
    known_ids = set(json.loads(vocab_path.read_text())["ids"])
    for sheet in profile.sheets:
        rt = sheet.resource_type
        assert set(rt.map.values()) <= known_ids, sheet.collection
        for constant in (rt.default, rt.constant):
            if constant:
                assert constant in known_ids, sheet.collection


COLUMNS = (
    "context_key", "state", "document_type", "publication", "title",
    "publication_date", "season", "start_date", "degree_name", "department",
    "department2", "concentration", "abstract", "keywords", "disciplines",
    "author1_fname", "author1_lname", "advisor1",
)


def inventory_row(**overrides):
    row = {column: "" for column in COLUMNS}
    row.update(state="published", author1_fname="Ada", author1_lname="Lovelace")
    row.update(overrides)
    return row


@pytest.fixture(scope="module")
def routed_result(profile):
    table = Table(
        name="Content Inventory",
        columns=COLUMNS,
        rows=(
            inventory_row(
                context_key="1", publication="fac_journ", document_type="article",
                title="A journal article", publication_date="2020-01-01",
            ),
            inventory_row(
                context_key="2", publication="masters_theses",
                document_type="masters_thesis", title="A thesis",
                publication_date="2019-05-01", degree_name="MSc",
                advisor1="Grace Hopper",
            ),
            inventory_row(
                context_key="3", publication="susquehanna-river-symposium",
                document_type="keynote", title="Opening keynote",
                start_date="2012-11-17",
            ),
            inventory_row(
                context_key="4", publication="fac_journ", document_type="article",
                title="Withdrawn", state="withdrawn",
            ),
        ),
    )
    legend = Table(name="Field Names", columns=("Fields included",), rows=())
    return convert_workbook(Workbook(tables=(table, legend)), profile, as_of=AS_OF)


class TestEndToEndRouting:
    def test_rows_are_routed_to_their_collections(self, routed_result):
        assert set(routed_result.collections) == {
            "fac_journ", "masters_theses", "susquehanna-river-symposium"
        }

    def test_thesis_rows_get_the_thesis_treatment(self, routed_result):
        thesis = routed_result.collections["masters_theses"][0]
        assert thesis["metadata"]["resource_type"] == {"id": "textDocument-thesis"}
        assert thesis["custom_fields"]["thesis:thesis"]["type"] == "MSc"
        assert thesis["custom_fields"]["thesis:thesis"]["university"] == "Bucknell University"
        assert thesis["metadata"]["contributors"][0]["person_or_org"]["name"] == "Hopper, Grace"

    def test_event_rows_fall_to_the_catch_all_with_their_start_date(self, routed_result):
        event = routed_result.collections["susquehanna-river-symposium"][0]
        assert event["metadata"]["title"] == "Opening keynote"
        assert event["metadata"]["publication_date"] == "2012-11-17"

    def test_unpublished_rows_are_filtered_and_legend_unmatched(self, routed_result):
        all_titles = [
            r["metadata"]["title"]
            for records in routed_result.collections.values()
            for r in records
        ]
        assert "Withdrawn" not in all_titles
        assert routed_result.unmatched_sheets == ["Field Names"]


IMPORT_COLUMNS = (
    *COLUMNS, "doi", "pub_link", "pub_statement", "publisher", "src_journal",
    "authors", "date_posted", "volnum", "issnum", "fpage", "lpage",
)


def import_row(**overrides):
    row = {column: "" for column in IMPORT_COLUMNS}
    row.update(
        state="published", author1_fname="Ada", author1_lname="Lovelace",
        publication="fac_journ", document_type="article", title="An article",
        publication_date="2020-01-01",
    )
    row.update(overrides)
    return row


def convert_rows(profile, *rows):
    table = Table(name="Content Inventory", columns=IMPORT_COLUMNS, rows=tuple(rows))
    return convert_workbook(Workbook(tables=(table,)), profile, as_of=AS_OF)


def import_id(record):
    """The id the record carries on the server."""
    return next(
        i["identifier"] for i in record["metadata"]["identifiers"] if i["scheme"] == "import-recid"
    )


def records_by_id(result):
    """Each converted record, by the id its row has in the spreadsheet."""
    return {
        import_id(r).removeprefix("bisonworks:"): r
        for records in result.collections.values()
        for r in records
    }


def test_a_converted_row_carries_its_context_key_behind_bisonworks(profile):
    result = convert_rows(profile, import_row(context_key="11658341"))
    assert [import_id(r) for records in result.collections.values() for r in records] == [
        "bisonworks:11658341"
    ]


class TestExistingDoisBecomePids:
    """KC Works must be told about a DOI a work already has, in `pids`."""

    @pytest.mark.parametrize(
        "cells",
        [
            {"doi": "10.1016/j.jmps.2018.02.012"},
            {"doi": "https://doi.org/10.1016/j.jmps.2018.02.012"},
            {"pub_link": "https://doi.org/10.1016/j.jmps.2018.02.012"},
            {"pub_link": "http://dx.doi.org/10.1016/j.jmps.2018.02.012"},
            {"pub_link": "https://dx.doi.org/10.1016/j.jmps.2018.02.012"},
            {"pub_link": "dx.doi.org/10.1016/j.jmps.2018.02.012"},
            {
                "doi": "10.1016/j.jmps.2018.02.012",
                "pub_link": "https://doi.org/10.1016/j.jmps.2018.02.012",
            },
        ],
    )
    def test_journal_article_doi_is_registered_as_an_external_pid(self, profile, cells):
        record = records_by_id(convert_rows(profile, import_row(context_key="1", **cells)))["1"]
        assert record["pids"] == {
            "doi": {"identifier": "10.1016/j.jmps.2018.02.012", "provider": "external"}
        }
        assert record["metadata"]["identifiers"] == [
            {"identifier": "bisonworks:1", "scheme": "import-recid"}
        ]

    def test_rows_outside_the_journal_group_get_the_same_treatment(self, profile):
        row = import_row(
            context_key="1", publication="fac_books", document_type="book",
            pub_link="https://doi.org/10.1093/oxfordhb/9780195396706.013.0020",
        )
        record = records_by_id(convert_rows(profile, row))["1"]
        assert record["pids"]["doi"] == {
            "identifier": "10.1093/oxfordhb/9780195396706.013.0020", "provider": "external",
        }

    def test_publisher_page_stays_an_identifier_and_no_pid_is_invented(self, profile):
        link = "https://www.sciencedirect.com/science/article/pii/S0195666317300491"
        record = records_by_id(
            convert_rows(profile, import_row(context_key="1", pub_link=link))
        )["1"]
        assert "pids" not in record
        assert {"identifier": link, "scheme": "url"} in record["metadata"]["identifiers"]

    def test_no_record_keeps_a_doi_scheme_identifier(self, profile):
        result = convert_rows(
            profile,
            import_row(context_key="1", doi="10.1016/j.jmps.2018.02.012"),
            import_row(context_key="2", doi="Unknown"),
            import_row(context_key="3", doi="PMID: 21506449"),
        )
        for record in records_by_id(result).values():
            assert all(i["scheme"] != "doi" for i in record["metadata"]["identifiers"])


class TestPublisherIsFilledIn:
    def test_copyright_naming_a_publisher_sets_the_publisher(self, profile):
        statement = (
            "If you would like to request permissions directly from Taylor & Francis, "
            "please email your request directly to permissionrequest@tandf.co.uk."
        )
        record = records_by_id(
            convert_rows(profile, import_row(context_key="1", pub_statement=statement))
        )["1"]
        assert record["metadata"]["publisher"] == "Taylor & Francis"
        assert record["metadata"]["copyright"] == statement

    @pytest.mark.parametrize(
        "cells, publisher",
        [
            ({"pub_statement": "© 2019 IEEE. Personal use is permitted."}, "IEEE"),
            ({"pub_statement": "in accordance with Wiley Terms and Conditions"}, "Wiley"),
            ({"doi": "10.1016/j.jmps.2018.02.012"}, "Elsevier"),
            ({"pub_link": "https://www.tandfonline.com/toc/rsgj20/current"}, "Taylor & Francis"),
        ],
    )
    def test_journal_article_publisher_is_inferred(self, profile, cells, publisher):
        record = records_by_id(convert_rows(profile, import_row(context_key="1", **cells)))["1"]
        assert record["metadata"]["publisher"] == publisher

    def test_a_publisher_named_in_the_export_is_kept(self, profile):
        row = import_row(
            context_key="1", publication="griot-books", document_type="book",
            publisher="Bucknell University Press", pub_link="https://doi.org/10.1016/x.1",
        )
        record = records_by_id(convert_rows(profile, row))["1"]
        assert record["metadata"]["publisher"] == "Bucknell University Press"


class TestCopyrightHoldsOnlyRightsStatements:
    ABSTRACT = (
        "Animals learn to prefer and increase consumption of flavors paired with "
        "postingestive nutrient sensing. Analogous effects have been difficult to observe."
    )

    def test_open_access_is_a_reasonable_copyright_value(self, profile):
        record = records_by_id(
            convert_rows(profile, import_row(context_key="1", pub_statement="Open Access"))
        )["1"]
        assert record["metadata"]["copyright"] == "Open Access"

    def test_an_abstract_never_lands_in_copyright(self, profile):
        result = convert_rows(profile, import_row(context_key="1", pub_statement=self.ABSTRACT))
        record = records_by_id(result)["1"]
        assert "copyright" not in record["metadata"]
        assert record["metadata"]["description"] == self.ABSTRACT
        assert [i.record_id for i in result.issues] == ["bisonworks:1"]

    def test_the_real_abstract_is_not_displaced(self, profile):
        row = import_row(
            context_key="1", pub_statement=self.ABSTRACT, abstract="The real abstract."
        )
        record = records_by_id(convert_rows(profile, row))["1"]
        assert record["metadata"]["description"] == "The real abstract."


class TestDescriptionColumnIsTheAbstract:
    """Some collections were described in `description`, with `abstract` left empty."""

    SUMMARY = "This article uses a rural-urban migrant survey to assess social disadvantage."

    def convert(self, profile, **cells):
        columns = (*IMPORT_COLUMNS, "description")
        row = {column: "" for column in columns}
        row.update(
            context_key="1", state="published", author1_fname="Ada", author1_lname="Lovelace",
            title="A title", publication_date="2019-01-01",
            publication="bipp-faculty-scholarship", document_type="journalarticle",
        )
        row.update(cells)
        table = Table(name="Content Inventory", columns=columns, rows=(row,))
        result = convert_workbook(Workbook(tables=(table,)), profile, as_of=AS_OF)
        return records_by_id(result)["1"]

    @pytest.mark.parametrize("publication,document_type", [
        ("bipp-faculty-scholarship", "journalarticle"),
        ("bipp-working-papers", "whitepaper"),
        ("art-faculty-exhibitions", "exhibition"),
        ("student-project-reports", "report"),
        ("bipp-student-scholarship", "report"),
    ])
    def test_a_description_is_imported_as_the_abstract(self, profile, publication, document_type):
        record = self.convert(
            profile, publication=publication, document_type=document_type,
            description=self.SUMMARY,
        )
        assert record["metadata"]["description"] == self.SUMMARY

    def test_markup_is_taken_out_of_it(self, profile):
        record = self.convert(profile, description=f"<p>{self.SUMMARY}</p>")
        assert record["metadata"]["description"] == self.SUMMARY

    def test_the_abstract_is_preferred_when_a_row_has_both(self, profile):
        record = self.convert(
            profile, description=self.SUMMARY, abstract="<p>The real abstract.</p>"
        )
        assert record["metadata"]["description"] == "The real abstract."

    def test_a_row_with_neither_has_no_description(self, profile):
        assert "description" not in self.convert(profile)["metadata"]


class TestCleanedDocumentTypes:
    """Bucknell's cleaned export names some types the way KC Works does."""

    @pytest.mark.parametrize("collection", ["fac_journ", "inventory"])
    @pytest.mark.parametrize(
        "document_type, resource_type",
        [
            ("poeticWork", "textDocument-poeticWork"),
            ("review", "textDocument-review"),
            ("essay", "textDocument-essay"),
            ("book", "textDocument-book"),
            ("bookSection", "textDocument-bookSection"),
            ("onlinePublication", "textDocument-onlinePublication"),
            ("interactiveResource", "other-interactiveResource"),
            ("videoRecording", "audiovisual-videoRecording"),
            ("musicalRecording", "audiovisual-musicalRecording"),
            ("patent", "other-patent"),
            ("proceedingsPaper", "textDocument-conferenceProceeding"),
            ("textDocument/other", "textDocument-other"),
        ],
    )
    def test_kc_works_style_type_names_are_understood(
        self, profile, collection, document_type, resource_type
    ):
        publication = "fac_journ" if collection == "fac_journ" else "fac_pubs"
        result = convert_rows(
            profile,
            import_row(context_key="1", publication=publication, document_type=document_type),
        )
        record = records_by_id(result)["1"]
        assert record["metadata"]["resource_type"] == {"id": resource_type}
        assert result.issues == []


class TestSensibleValues:
    """Things a reader of the imported record would otherwise trip over."""

    @pytest.mark.parametrize(
        "publication, document_type",
        [
            ("fac_journ", "article"), ("masters_theses", "masters_thesis"),
            ("honors_theses", "honors_thesis"), ("books", "book"),
            ("bucknell-press", "book"), ("dssrf", "digital_project"),
            ("bucknell-occupied", "interview"), ("fac_pubs", "article"),
            ("bucknell_digital_scholarship", "digital_project"),
        ],
    )
    def test_titles_are_plain_text_in_every_group(self, profile, publication, document_type):
        row = import_row(
            context_key="1", publication=publication, document_type=document_type,
            title="Measuring H<sub>2</sub>S over <em>Solanum</em>  sites",
        )
        record = records_by_id(convert_rows(profile, row))["1"]
        assert record["metadata"]["title"] == "Measuring H2S over Solanum sites"

    @pytest.mark.parametrize(
        "publication, document_type",
        [
            ("fac_journ", "article"), ("masters_theses", "masters_thesis"),
            ("honors_theses", "honors_thesis"), ("books", "book"),
            ("bucknell-press", "book"), ("dssrf", "digital_project"),
            ("bucknell-occupied", "interview"), ("fac_pubs", "article"),
            ("bucknell_digital_scholarship", "digital_project"),
        ],
    )
    def test_keywords_typed_with_semicolons_become_separate_tags(
        self, profile, publication, document_type
    ):
        row = import_row(
            context_key="1", publication=publication, document_type=document_type,
            keywords="aluminum alloys; cold spray; corrosion resistance",
        )
        record = records_by_id(convert_rows(profile, row))["1"]
        assert record["custom_fields"]["kcr:user_defined_tags"][:3] == [
            "aluminum alloys", "cold spray", "corrosion resistance",
        ]

    def test_library_proxy_links_are_made_public(self, profile):
        row = import_row(
            context_key="1",
            pub_link="http://www.jstor.org.ezproxy.bucknell.edu/stable/40157007",
        )
        record = records_by_id(convert_rows(profile, row))["1"]
        assert {"identifier": "http://www.jstor.org/stable/40157007", "scheme": "url"} in (
            record["metadata"]["identifiers"]
        )

    def test_corporate_authors_are_not_lost(self, profile):
        row = import_row(
            context_key="1", publication="newsletters", document_type="newsletters",
            author1_fname="", author1_lname="",
            authors='[{"CORPORATE_AUTHOR": "Bucknell University Environmental Center", '
                    '"IS_CORPORATE_AUTHOR": "1"}]',
        )
        record = records_by_id(convert_rows(profile, row))["1"]
        assert [c["person_or_org"] for c in record["metadata"]["creators"]] == [
            {"type": "organizational", "name": "Bucknell University Environmental Center"}
        ]

    def test_an_undated_item_takes_the_date_it_was_posted(self, profile):
        row = import_row(
            context_key="1", publication="humanities-review", document_type="journalArticle",
            publication_date="", date_posted="2017-10-23 06:30:18",
        )
        result = convert_rows(profile, row)
        assert records_by_id(result)["1"]["metadata"]["publication_date"] == "2017-10-23"
        assert result.issues == []

    def test_an_events_own_start_date_is_preferred_to_the_posting_date(self, profile):
        row = import_row(
            context_key="1", publication="lit_pubs", document_type="conference",
            publication_date="", start_date="2012-11-17", date_posted="2017-10-23 06:30:18",
        )
        record = records_by_id(convert_rows(profile, row))["1"]
        assert record["metadata"]["publication_date"] == "2012-11-17"

    def test_notes_in_volume_and_page_cells_are_left_out(self, profile):
        row = import_row(
            context_key="1", src_journal="J", volnum="Online; print edition forthcoming",
            issnum="2", fpage="062105", lpage="not applicable",
        )
        record = records_by_id(convert_rows(profile, row))["1"]
        assert record["custom_fields"]["journal:journal"] == {
            "title": "J", "issue": "2", "pages": "062105",
        }


class TestBucknellIsThePublisherOfItsOwnWork:
    """Theses and Bucknell's own digital projects have no outside publisher;
    KC Works needs one to register their DOIs."""

    @pytest.mark.parametrize(
        "publication, document_type",
        [
            ("masters_theses", "masters_thesis"), ("honors_theses", "honors_thesis_b"),
            ("dssrf", "digital_project"), ("bucknell-occupied", "interview"),
            ("bucknell_digital_scholarship", "digital_project"),
        ],
    )
    def test_publisher_is_bucknell_university(self, profile, publication, document_type):
        row = import_row(context_key="1", publication=publication, document_type=document_type)
        record = records_by_id(convert_rows(profile, row))["1"]
        assert record["metadata"]["publisher"] == "Bucknell University"

    def test_the_press_keeps_its_own_imprint(self, profile):
        row = import_row(context_key="1", publication="bucknell-press", document_type="book")
        record = records_by_id(convert_rows(profile, row))["1"]
        assert record["metadata"]["publisher"] == "Bucknell University Press"


BUCKNELLS_OWN_SERIES = (
    # student work
    "bipp-student-scholarship", "bucknell-farm", "chr", "coal-region-student", "enst411",
    "humanities-review", "student-posters", "student-project-reports", "sylvan-dell-student",
    # the series of Bucknell's centres and projects
    "bipp-working-papers", "cinematic", "election_data", "griot-projects", "newsletters",
    "nSF-SB-Cutoff-Wall-dataset", "nSF-SB-Cutoff-Wall-documents", "presentations",
    "technical-reports",
)
WORK_PUBLISHED_ELSEWHERE = (
    "art-faculty-exhibitions", "bipp-faculty-scholarship", "lit_pubs", "scholarly-publications",
    "staff-scholarship", "coal-region-professional",
)


class TestBucknellIsThePublisherOfItsOwnSeries:
    """The collections with no instructions of their own share one mapping.
    Some are series Bucknell itself brought out (student journals, course
    reports, a centre's working papers); the others gather work published
    elsewhere."""

    def publisher(self, profile, publication, **cells):
        row = import_row(context_key="1", publication=publication, **cells)
        return records_by_id(convert_rows(profile, row))["1"]["metadata"]["publisher"]

    @pytest.mark.parametrize("publication", BUCKNELLS_OWN_SERIES)
    def test_a_row_naming_no_publisher_is_bucknells(self, profile, publication):
        assert self.publisher(profile, publication) == "Bucknell University"

    @pytest.mark.parametrize("publication", WORK_PUBLISHED_ELSEWHERE)
    def test_work_published_elsewhere_is_not_called_bucknells(self, profile, publication):
        assert self.publisher(profile, publication) == "Unspecified"

    @pytest.mark.parametrize("publication", BUCKNELLS_OWN_SERIES)
    def test_a_publisher_the_row_names_is_kept(self, profile, publication):
        assert self.publisher(profile, publication, publisher="Bucknell Farm") == "Bucknell Farm"

    @pytest.mark.parametrize("publication", BUCKNELLS_OWN_SERIES)
    def test_a_publisher_the_rows_doi_shows_is_preferred(self, profile, publication):
        found = self.publisher(profile, publication, doi="10.1177/1468087411424376")
        assert found == "SAGE Publications"

    def test_a_publisher_the_rows_download_link_shows_is_preferred(self, profile):
        row = import_row(context_key="1", publication="chr")
        row["download_url"] = "https://link.springer.com/article/10.1007/s11109-020-09600-8"
        table = Table(
            name="Content Inventory", columns=(*IMPORT_COLUMNS, "download_url"), rows=(row,)
        )
        result = convert_workbook(Workbook(tables=(table,)), profile, as_of=AS_OF)
        assert records_by_id(result)["1"]["metadata"]["publisher"] == "Springer"

    def test_the_conversion_log_says_once_that_the_publisher_was_filled_in(self, profile):
        row = import_row(context_key="1", publication="enst411")
        changes = [
            change for change in convert_rows(profile, row).value_changes
            if change.target == "/metadata/publisher"
        ]
        assert [(change.raw, change.result) for change in changes] == [
            ("", "Bucknell University")
        ]


class TestNoRecordIsLeftWithoutAPublisher:
    """KC Works cannot register a DOI for a record with no publisher, so a
    record whose publisher is neither given nor inferable says "Unspecified"."""

    @pytest.mark.parametrize(
        "publication, document_type",
        [
            ("fac_journ", "article"), ("books", "book"),
            ("some-other-collection", "article"), ("stu_papers", "paper"),
        ],
    )
    def test_a_row_naming_no_publisher_is_unspecified(self, profile, publication, document_type):
        row = import_row(context_key="1", publication=publication, document_type=document_type)
        record = records_by_id(convert_rows(profile, row))["1"]
        assert record["metadata"]["publisher"] == "Unspecified"

    def test_a_row_with_an_outside_doi_and_no_publisher_is_unspecified_too(self, profile):
        row = import_row(context_key="1", doi="10.99999/unknown-registrant.1")
        record = records_by_id(convert_rows(profile, row))["1"]
        assert record["metadata"]["publisher"] == "Unspecified"

    @pytest.mark.parametrize("publication", ["fac_journ", "books", "some-other-collection"])
    def test_a_publisher_the_export_names_is_kept(self, profile, publication):
        row = import_row(context_key="1", publication=publication, publisher="Verso")
        record = records_by_id(convert_rows(profile, row))["1"]
        assert record["metadata"]["publisher"] == "Verso"

    def test_a_publisher_inferred_from_the_row_is_preferred(self, profile):
        row = import_row(context_key="1", doi="10.1177/1468087411424376")
        record = records_by_id(convert_rows(profile, row))["1"]
        assert record["metadata"]["publisher"] == "SAGE Publications"

    def test_the_conversion_log_says_the_publisher_was_filled_in(self, profile):
        row = import_row(context_key="1", publication="books", document_type="book")
        changes = [
            change for change in convert_rows(profile, row).value_changes
            if change.target == "/metadata/publisher"
        ]
        assert [(change.raw, change.result) for change in changes] == [("", "Unspecified")]

    def test_every_group_gives_its_records_a_publisher(self, profile):
        rows = [
            import_row(context_key=str(n), publication=sheet.select.values[0] if sheet.select else "x")
            for n, sheet in enumerate(profile.sheets)
        ]
        records = convert_rows(profile, *rows).collections
        assert all(
            record["metadata"].get("publisher")
            for collection in records.values() for record in collection
        )


class TestDoiStrandedInAVolumeCell:
    def test_it_is_registered_and_the_cell_is_not_used_as_a_volume(self, profile):
        row = import_row(
            context_key="1", src_journal="J",
            volnum="Online First: doi:10.1177/1468087411424376",
            issnum="Online First: doi:10.1177/1468087411424376",
        )
        record = records_by_id(convert_rows(profile, row))["1"]
        assert record["pids"]["doi"]["identifier"] == "10.1177/1468087411424376"
        assert record["custom_fields"]["journal:journal"] == {"title": "J"}
        assert record["metadata"]["publisher"] == "SAGE Publications"

    def test_the_doi_column_still_takes_precedence(self, profile):
        row = import_row(
            context_key="1", doi="10.1016/J.JMPS.2018.02.012",
            volnum="doi: 10.1016/j.jmps.2018.02.012",
        )
        record = records_by_id(convert_rows(profile, row))["1"]
        assert record["pids"]["doi"]["identifier"] == "10.1016/J.JMPS.2018.02.012"


BOOK_COLUMNS = (*IMPORT_COLUMNS, "identifier")


def convert_book(profile, identifier):
    row = import_row(
        context_key="16231008", publication="books", document_type="book",
        publisher="Ohio State University Press", identifier=identifier,
    )
    table = Table(name="Content Inventory", columns=BOOK_COLUMNS, rows=(row,))
    return convert_workbook(Workbook(tables=(table,)), profile, as_of=AS_OF)


def book_isbns(result):
    (record,) = result.collections["books"]
    return [
        entry["identifier"] for entry in record["metadata"]["identifiers"]
        if entry["scheme"] == "isbn"
    ]


class TestIsbnsOfBooks:
    """KC Works refuses a book whose isbn identifier is not a valid ISBN, so
    only the ISBNs written in the cell are sent."""

    def test_a_plain_isbn(self, profile):
        result = convert_book(profile, "9780814212851")
        assert book_isbns(result) == ["9780814212851"]
        assert result.issues == []

    def test_every_isbn_of_a_cell_listing_several(self, profile):
        result = convert_book(profile, "9780814212851 ; 9780814252161 ; 9780814275184")
        assert book_isbns(result) == ["9780814212851", "9780814252161", "9780814275184"]
        assert result.issues == []

    def test_an_isbn_labelled_with_its_length(self, profile):
        result = convert_book(profile, "13: 978-9004748293")
        assert book_isbns(result) == ["978-9004748293"]
        assert result.issues == []

    @pytest.mark.parametrize("cell", ["978956396075", "9788449269126"])
    def test_a_number_that_is_not_a_valid_isbn_is_left_out_and_reported(self, profile, cell):
        result = convert_book(profile, cell)
        assert book_isbns(result) == []
        assert [issue.record_id for issue in result.issues] == ["bisonworks:16231008"]

    def test_an_asin_is_left_out_and_reported_as_one(self, profile):
        cell = "ASIN: \u200e B07YX45DT9"
        result = convert_book(profile, cell)
        assert book_isbns(result) == []
        (issue,) = result.issues
        assert issue.record_id == "bisonworks:16231008"
        # said of the cell, beyond quoting it
        assert "ASIN" in issue.message.replace(repr(cell), "")

    def test_the_conversion_log_records_what_was_read_out_of_the_cell(self, profile):
        result = convert_book(profile, "13: 978-9004748293")
        (change,) = [c for c in result.value_changes if c.source == "identifier"]
        assert (change.action, change.raw, change.result) == (
            "transformed", "13: 978-9004748293",
            {"identifier": "978-9004748293", "scheme": "isbn"},
        )

    def test_the_conversion_log_records_a_cell_left_out(self, profile):
        result = convert_book(profile, "978956396075")
        (change,) = [c for c in result.value_changes if c.source == "identifier"]
        assert (change.action, change.result) == ("dropped", None)
        assert "isbn identifier" not in change.reason  # it was not recorded as one


class TestAffiliationRorIds:
    @pytest.mark.parametrize(
        "institution",
        [
            "Bucknell University", "Bucknell", "bucknell", "Bucknell U", "Bucknell U.",
            "Bucknell Univ", "Biology Department, Bucknell University",
        ],
    )
    def test_bucknell_always_carries_its_ror_id(self, profile, institution):
        row = import_row(context_key="1", author1_institution=institution)
        record = records_by_id(convert_rows(profile, row))["1"]
        assert record["metadata"]["creators"][0]["affiliations"] == [{"id": "00fc1qt65"}]

    def test_a_joint_institute_is_not_taken_for_bucknell(self, profile):
        name = "Geisinger-Bucknell Autism and Developmental Medicine Institute"
        row = import_row(context_key="1", author1_institution=name)
        record = records_by_id(convert_rows(profile, row))["1"]
        assert record["metadata"]["creators"][0]["affiliations"] == [{"name": name}]

    def test_other_institutions_are_looked_up_in_ror(self, profile):
        assert profile.defaults.affiliations.ror_lookup is True


ARCHIVE = "s3://bucknell-digital-commons-archive/archive/digitalcommons.bucknell.edu/"
FILE_COLUMNS = (
    *IMPORT_COLUMNS, "front_end_url", "has_fulltext", "native_filename",
    "supplemental_filenames", "download_url", "upload_cover_image",
)


class TestFilesComeFromTheArchive:
    def test_the_profile_names_bucknells_archive_and_columns(self, profile):
        files = profile.files
        assert files.s3 == ARCHIVE
        assert (files.url_column, files.fulltext_column, files.original_column,
                files.supplemental_column) == (
            "front_end_url", "has_fulltext", "native_filename", "supplemental_filenames"
        )
        assert files.download_column == "download_url"

    def test_a_record_gets_the_file_in_its_archive_folder(self, profile):
        from bepress_importer.archive import ArchiveIndex, ArchiveObject
        from bepress_importer.record_files import FileOptions

        prefix = "archive/digitalcommons.bucknell.edu/"
        index = ArchiveIndex(
            [
                ArchiveObject(prefix + "fac_journ/1293/Paper.pdf", 1234),
                ArchiveObject(prefix + "fac_journ/1293/stamped.pdf", 1300),
                ArchiveObject(prefix + "fac_journ/1293/metadata.xml", 50),
                ArchiveObject(prefix + "fac_journ/90/Withheld.pdf", 77),
            ],
            prefix,
        )
        row = {column: "" for column in FILE_COLUMNS}
        row.update(import_row(context_key="77"))
        row.update(
            front_end_url="https://digitalcommons.bucknell.edu/fac_journ/1293",
            has_fulltext="TRUE", native_filename="Paper.pdf",
            download_url="https://digitalcommons.bucknell.edu/cgi/viewcontent.cgi?article=2356",
        )
        hidden = dict(
            row, context_key="78", download_url="", native_filename="Withheld.pdf",
            front_end_url="https://digitalcommons.bucknell.edu/fac_journ/90",
        )
        table = Table(name="Content Inventory", columns=FILE_COLUMNS, rows=(row, hidden))
        result = convert_workbook(
            Workbook(tables=(table,)), profile, as_of=AS_OF, files=FileOptions(index=index)
        )
        restricted = records_by_id(result)["78"]
        assert list(restricted["files"]["entries"]) == ["Withheld.pdf"]
        assert restricted["access"]["files"] == "restricted"
        assert "access" not in records_by_id(result)["77"]
        assert records_by_id(result)["77"]["files"] == {
            "enabled": True,
            "entries": {
                "Paper.pdf": {
                    "key": "Paper.pdf", "size": 1234,
                    "source": ARCHIVE + "fac_journ/1293/Paper.pdf",
                }
            },
        }


class TestABookWhoseOnlyFileIsItsCover:
    """Two books have no text on Digital Commons, only the cover image, and
    so no download link. The cover is theirs to show: it is not restricted."""

    def test_the_profile_names_the_column_that_marks_a_cover(self, profile):
        assert profile.files.cover_column == "upload_cover_image"

    def records(self, profile, **cells):
        from bepress_importer.archive import ArchiveIndex, ArchiveObject
        from bepress_importer.record_files import FileOptions

        prefix = "archive/digitalcommons.bucknell.edu/"
        index = ArchiveIndex(
            [
                ArchiveObject(prefix + "books/151/Rogovin_Created.jpg", 18320),
                ArchiveObject(prefix + "books/151/metadata.xml", 50),
                ArchiveObject(prefix + "books/9/Withheld.pdf", 77),
            ],
            prefix,
        )
        row = {column: "" for column in FILE_COLUMNS}
        row.update(import_row(context_key="38443859", publication="books", document_type="book"))
        row.update(
            front_end_url="https://digitalcommons.bucknell.edu/books/151", has_fulltext="TRUE",
            native_filename="Rogovin Created.jpg", download_url="",
            upload_cover_image="upload_image",
        )
        row.update(cells)
        table = Table(name="Content Inventory", columns=FILE_COLUMNS, rows=(row,))
        result = convert_workbook(
            Workbook(tables=(table,)), profile, as_of=AS_OF, files=FileOptions(index=index)
        )
        return records_by_id(result)

    def test_its_cover_is_attached_and_public(self, profile):
        record = self.records(profile)["38443859"]
        assert list(record["files"]["entries"]) == ["Rogovin_Created.jpg"]
        assert (record.get("access") or {}).get("files") != "restricted"

    def test_a_book_whose_text_has_no_download_link_is_still_restricted(self, profile):
        record = self.records(
            profile, front_end_url="https://digitalcommons.bucknell.edu/books/9",
            native_filename="Withheld.pdf", upload_cover_image="use_pdf",
        )["38443859"]
        assert list(record["files"]["entries"]) == ["Withheld.pdf"]
        assert record["access"]["files"] == "restricted"


class TestEveryBepressCollectionGetsItsOwnFile:
    """Rows with no mapping group of their own share the generic mapping,
    and are written as one file per Bepress collection."""

    def test_the_catch_all_names_collections_from_the_publication_column(self, profile):
        assert profile.sheets[-1].collection_column == "publication"

    def test_each_publication_is_a_collection(self, profile):
        result = convert_rows(
            profile,
            import_row(context_key="1", publication="fac_books", document_type="book"),
            import_row(context_key="2", publication="fac_conf", document_type="presentation"),
            import_row(context_key="3", publication="fac_books", document_type="book"),
            import_row(context_key="4", publication="fac_journ"),
            import_row(context_key="5", publication="books", document_type="book"),
        )
        assert {name: len(records) for name, records in result.collections.items()} == {
            "fac_journ": 1, "books": 1, "fac_books": 2, "fac_conf": 1
        }


CHAPTER_COLUMNS = (
    *IMPORT_COLUMNS, "source_publication", "ed_name", "pub_name", "city_name",
    "series_num", "isbn_num", "ed_number", "comments", "custom_citation",
    "acknowledgements", "embargo_date",
)


def chapter_row(**overrides):
    """A faculty contribution to a book, as the Content Inventory describes one."""
    row = {column: "" for column in CHAPTER_COLUMNS}
    row.update(
        state="published", publication="fac_books", document_type="book_contribution",
        context_key="2433763", author1_fname="Paul", author1_lname="Siewers",
        title="Cooper's Green World", publication_date="2009-07-01",
        source_publication="James Fenimore Cooper, His Country and His Art",
        ed_name="Hugh MacDougall", fpage="69", lpage="76", volnum="17",
        series_num="Papers from the Cooper Seminar",
        pub_name="SUNY Oneonta and James Fenimore Cooper Society",
        city_name="Oneonta and Cooperstown, NY",
    )
    row.update(overrides)
    return row


def convert_chapters(profile, *rows):
    table = Table(name="Content Inventory", columns=CHAPTER_COLUMNS, rows=tuple(rows))
    return convert_workbook(Workbook(tables=(table,)), profile, as_of=AS_OF)


def chapter(profile, **overrides):
    result = convert_chapters(profile, chapter_row(**overrides))
    (record,) = result.collections["fac_books"]
    return record


class TestFacultyContributionsToBooks:
    """`fac_books` holds chapters faculty wrote for books: the record says
    which book, who edited it, who published it and where the chapter sits."""

    def test_a_chapter_is_a_book_section(self, profile):
        assert chapter(profile)["metadata"]["resource_type"] == {"id": "textDocument-bookSection"}

    def test_the_book_it_appeared_in(self, profile):
        imprint = chapter(profile)["custom_fields"]["imprint:imprint"]
        assert imprint["title"] == "James Fenimore Cooper, His Country and His Art"

    def test_the_pages_it_runs_over(self, profile):
        assert chapter(profile)["custom_fields"]["imprint:imprint"]["pages"] == "69-76"

    def test_the_place_of_publication(self, profile):
        imprint = chapter(profile)["custom_fields"]["imprint:imprint"]
        assert imprint["place"] == "Oneonta and Cooperstown, NY"

    def test_the_series_and_the_books_number_in_it(self, profile):
        assert chapter(profile)["custom_fields"]["kcr:book_series"] == [
            {"series_title": "Papers from the Cooper Seminar", "series_volume": "17"}
        ]

    def test_the_editor_of_the_book(self, profile):
        assert chapter(profile)["metadata"]["contributors"] == [
            {
                "person_or_org": {
                    "type": "personal", "name": "MacDougall, Hugh",
                    "given_name": "Hugh", "family_name": "MacDougall",
                },
                "role": {"id": "editor"},
            }
        ]

    def test_several_editors(self, profile):
        record = chapter(profile, ed_name="Lee B. Brown, David Goldblatt, and Ann Patridge")
        assert [
            (c["person_or_org"]["family_name"], c["role"]["id"])
            for c in record["metadata"]["contributors"]
        ] == [("Brown", "editor"), ("Goldblatt", "editor"), ("Patridge", "editor")]

    def test_the_publisher_of_the_book(self, profile):
        assert chapter(profile)["metadata"]["publisher"] == (
            "SUNY Oneonta and James Fenimore Cooper Society"
        )

    def test_the_author_is_still_the_creator(self, profile):
        (creator,) = chapter(profile)["metadata"]["creators"]
        assert creator["person_or_org"]["family_name"] == "Siewers"

    def test_nothing_is_filed_as_a_journal(self, profile):
        assert "journal:journal" not in chapter(profile)["custom_fields"]

    def test_the_isbn_of_the_book(self, profile):
        record = chapter(profile, isbn_num="13: 978-84-697-0762-3")
        assert record["custom_fields"]["imprint:imprint"]["isbn"] == "978-84-697-0762-3"

    def test_an_isbn_that_is_not_valid_is_left_out_and_reported(self, profile):
        result = convert_chapters(profile, chapter_row(isbn_num="970310495734"))
        (record,) = result.collections["fac_books"]
        assert "isbn" not in record["custom_fields"]["imprint:imprint"]
        assert [issue.record_id for issue in result.issues] == ["bisonworks:2433763"]

    def test_the_edition(self, profile):
        assert chapter(profile, ed_number="2nd edition")["custom_fields"]["kcr:edition"] == (
            "2nd edition"
        )

    def test_a_volume_of_a_work_in_several_volumes(self, profile):
        record = chapter(
            profile, series_num="", volnum="24",
            source_publication="Encyclopedia of the Bible and Its Reception",
        )
        assert record["custom_fields"]["kcr:volumes"] == {"volume": "24"}
        assert "kcr:book_series" not in record["custom_fields"]

    def test_a_number_in_a_series_is_not_also_a_volume_of_the_work(self, profile):
        assert "kcr:volumes" not in chapter(profile)["custom_fields"]

    def test_a_number_where_the_series_title_should_be_is_left_out_and_reported(self, profile):
        result = convert_chapters(profile, chapter_row(series_num="1", volnum="25"))
        (record,) = result.collections["fac_books"]
        assert "kcr:book_series" not in record["custom_fields"]
        assert record["custom_fields"]["kcr:volumes"] == {"volume": "25"}
        assert [issue.record_id for issue in result.issues] == ["bisonworks:2433763"]

    def test_a_volume_cell_that_is_not_a_volume_is_left_out_and_reported(self, profile):
        result = convert_chapters(
            profile, chapter_row(series_num="", volnum="Online Publication Date: Jan 2021")
        )
        (record,) = result.collections["fac_books"]
        assert "kcr:volumes" not in record["custom_fields"]
        assert [issue.record_id for issue in result.issues] == ["bisonworks:2433763"]

    def test_a_clean_chapter_raises_no_issue(self, profile):
        assert convert_chapters(profile, chapter_row()).issues == []

    def test_a_chapter_with_no_named_publisher_is_unspecified(self, profile):
        assert chapter(profile, pub_name="")["metadata"]["publisher"] == "Unspecified"

    def test_a_whole_book_in_the_collection_is_a_book(self, profile):
        record = chapter(
            profile, document_type="book", source_publication="", fpage="", lpage="",
            ed_name="",
        )
        assert record["metadata"]["resource_type"] == {"id": "textDocument-book"}
        assert "title" not in record["custom_fields"]["imprint:imprint"]
        assert "contributors" not in record["metadata"]

    def test_the_link_to_the_published_chapter(self, profile):
        record = chapter(profile, pub_link="http://external.oneonta.edu/cooper/x.html")
        assert {
            "identifier": "http://external.oneonta.edu/cooper/x.html", "scheme": "url"
        } in record["metadata"]["identifiers"]

    def test_notes_and_the_depositors_citation_are_kept(self, profile):
        record = chapter(
            profile, comments="<p>Reprinted with permission.</p>",
            custom_citation="Siewers, P. (2009). Cooper's Green World.",
            acknowledgements="Chapter 14.",
        )
        assert [d["description"] for d in record["metadata"]["additional_descriptions"]] == [
            "Reprinted with permission.", "Siewers, P. (2009). Cooper's Green World.",
            "Chapter 14.",
        ]

    def test_subject_details_are_carried(self, profile):
        record = chapter(
            profile, abstract="<p>About Cooper.</p>", keywords="Cooper, Ecocriticism",
            disciplines="Philosophy, Sustainability", department="English",
        )
        assert record["metadata"]["description"] == "About Cooper."
        assert record["custom_fields"]["kcr:user_defined_tags"] == [
            "Cooper", "Ecocriticism", "Philosophy", "Sustainability",
        ]
        assert other_notes(record) == {"disciplines": "Philosophy, Sustainability"}
        assert "kcr:discipline" not in record["custom_fields"]
        assert record["custom_fields"]["kcr:institution_department"] == "English"

    def test_every_column_the_group_reads_counts_as_mapped(self, profile):
        result = convert_chapters(profile, chapter_row())
        (doc,) = result.sheet_docs
        unmapped = {entry["column"] if isinstance(entry, dict) else entry
                    for entry in doc.get("unmapped_columns", [])}
        assert not unmapped & {
            "source_publication", "ed_name", "pub_name", "city_name", "series_num",
            "isbn_num", "ed_number", "volnum", "fpage", "lpage",
        }


SOURCED_COLUMNS = (*CHAPTER_COLUMNS, "multimedia_url")


def sourced(profile, publication, **overrides):
    """Convert one row of a collection whose items name a source publication."""
    row = {column: "" for column in SOURCED_COLUMNS}
    row.update(
        state="published", publication=publication, context_key="7",
        author1_fname="Ada", author1_lname="Lovelace", title="A work",
        publication_date="2020-01-01",
    )
    row.update(overrides)
    table = Table(name="Content Inventory", columns=SOURCED_COLUMNS, rows=(row,))
    result = convert_workbook(Workbook(tables=(table,)), profile, as_of=AS_OF)
    (record,) = result.collections[publication]
    return record, result


def link_identifiers(record):
    return [i["identifier"] for i in record["metadata"]["identifiers"] if i["scheme"] == "url"]


def notes(record):
    return [d["description"] for d in record["metadata"].get("additional_descriptions", [])]


class TestFacultyConferencePapers:
    """`fac_conf`: papers and presentations given at conferences. The source
    publication names the conference."""

    @pytest.mark.parametrize(
        "document_type, resource_type",
        [
            ("conference_paper", "presentation-conferencePaper"),
            ("presentation", "presentation-other"),
            ("proceedingsPaper", "textDocument-conferenceProceeding"),
            ("", "presentation-conferencePaper"),
        ],
    )
    def test_each_item_keeps_its_type(self, profile, document_type, resource_type):
        record, result = sourced(profile, "fac_conf", document_type=document_type)
        assert record["metadata"]["resource_type"] == {"id": resource_type}
        assert result.issues == []

    @pytest.mark.parametrize("document_type", ["article", "journalArticle"])
    def test_a_paper_typed_as_an_article_is_a_conference_paper(self, profile, document_type):
        record, result = sourced(profile, "fac_conf", document_type=document_type)
        assert record["metadata"]["resource_type"] == {"id": "presentation-conferencePaper"}
        assert result.issues == []

    def test_the_conference_it_was_given_at(self, profile):
        record, _ = sourced(
            profile, "fac_conf", document_type="conference_paper",
            source_publication="2005 ASEE Annual Conference and Exposition",
        )
        assert record["custom_fields"]["meeting:meeting"] == {
            "title": "2005 ASEE Annual Conference and Exposition"
        }

    def test_a_link_to_the_conference_is_its_address_not_its_name(self, profile):
        record, _ = sourced(
            profile, "fac_conf", document_type="conference_paper",
            source_publication="https://csl2025.github.io/",
        )
        assert record["custom_fields"]["meeting:meeting"] == {"url": "https://csl2025.github.io/"}

    def test_nothing_is_filed_as_a_journal_or_a_book(self, profile):
        record, _ = sourced(
            profile, "fac_conf", document_type="article", source_publication="DISC 2023",
        )
        assert set(fields_besides_notes(record)) == {"meeting:meeting"}

    def test_links_to_the_paper_and_its_media(self, profile):
        record, _ = sourced(
            profile, "fac_conf", document_type="conference_paper",
            pub_link="https://arxiv.org/abs/2501.15325",
            multimedia_url="https://www.youtube.com/watch?v=hieQLOQCuzk",
        )
        assert link_identifiers(record) == [
            "https://arxiv.org/abs/2501.15325", "https://www.youtube.com/watch?v=hieQLOQCuzk",
        ]

    def test_notes_are_kept(self, profile):
        record, _ = sourced(
            profile, "fac_conf", document_type="conference_paper",
            comments="Recorded in the Traditional Reading Room.",
            custom_citation="Lovelace, A. (2020).", acknowledgements="Best poster award.",
        )
        assert notes(record) == [
            "Recorded in the Traditional Reading Room.", "Lovelace, A. (2020).",
            "Best poster award.",
        ]

    @pytest.mark.parametrize(
        "statement",
        [
            "© 2022 IEEE",
            "ASEE holds the copyright on this document. It may be read by the public.",
            "This is a post-peer-review, pre-copyedit version of an article in CPAIOR 2020.",
        ],
    )
    def test_a_rights_statement_typed_as_a_comment_is_the_copyright(self, profile, statement):
        record, _ = sourced(
            profile, "fac_conf", document_type="conference_paper", comments=statement
        )
        assert record["metadata"].get("copyright") == statement
        assert notes(record) == []

    def test_a_comment_that_is_no_rights_statement_is_not_the_copyright(self, profile):
        record, _ = sourced(
            profile, "fac_conf", document_type="conference_paper",
            comments="Recorded in the Traditional Reading Room.",
        )
        assert "copyright" not in record["metadata"]

    def test_a_comment_that_is_only_a_link_is_still_a_link(self, profile):
        record, _ = sourced(
            profile, "fac_conf", document_type="conference_paper",
            comments="https://example.org/permission",
        )
        assert link_identifiers(record) == ["https://example.org/permission"]
        assert "copyright" not in record["metadata"]

    def test_the_rights_cell_is_still_the_copyright(self, profile):
        record, _ = sourced(
            profile, "fac_conf", document_type="conference_paper", rights="© 2021 Ada Lovelace"
        )
        assert record["metadata"].get("copyright") == "© 2021 Ada Lovelace"

    def test_subject_details_and_publisher(self, profile):
        record, _ = sourced(
            profile, "fac_conf", document_type="conference_paper", department="Biology",
            keywords="a, b", abstract="<p>About.</p>",
        )
        assert record["custom_fields"]["kcr:institution_department"] == "Biology"
        assert record["custom_fields"]["kcr:user_defined_tags"] == ["a", "b"]
        assert record["metadata"]["description"] == "About."
        assert record["metadata"]["publisher"] == "Unspecified"


class TestFacultyColloquia:
    """`fac_coll`: talks given at the faculty colloquium. They are mapped as
    the conference papers are. The export types every one as a video
    recording, and the recording is all the record holds."""

    def test_a_recorded_talk_is_a_video_recording(self, profile):
        record, result = sourced(profile, "fac_coll", document_type="videoRecording")
        assert record["metadata"]["resource_type"] == {"id": "audiovisual-videoRecording"}
        assert result.issues == []

    @pytest.mark.parametrize(
        "document_type", ["presentation", "conference_paper", "article", "keynote", ""]
    )
    def test_a_talk_of_any_other_type_is_a_presentation(self, profile, document_type):
        record, result = sourced(profile, "fac_coll", document_type=document_type)
        assert record["metadata"]["resource_type"] == {"id": "presentation-other"}
        assert result.issues == []

    def test_its_columns_go_where_a_conference_papers_do(self, profile):
        assert block(profile, "fac_coll").fields == block(profile, "fac_conf").fields

    def test_a_talk_is_converted_as_a_conference_paper_would_be(self, profile):
        row = {
            "document_type": "videoRecording", "title": "<i>Positrons</i>",
            "publication_date": "", "start_date": "2019-03-05", "abstract": "<p>About.</p>",
            "keywords": "a; b", "disciplines": "Physics; Optics", "department": "Physics",
            "source_publication": "Faculty Colloquium", "publisher": "",
            "pub_link": "https://ezproxy.bucknell.edu/login?url=https://example.org/talk",
            "comments": "Recorded in the Traditional Reading Room.",
            "custom_citation": "https://example.org/cite", "acknowledgements": "With thanks.",
        }
        talk, _ = sourced(profile, "fac_coll", **row)
        paper, _ = sourced(profile, "fac_conf", **row)
        for record in (talk, paper):
            record["metadata"].pop("resource_type")
            record["custom_fields"].pop("kcr:notes")  # each names its own series
        assert talk == paper

    def test_only_published_talks_are_imported(self, profile):
        row = {column: "" for column in SOURCED_COLUMNS}
        row.update(
            state="withdrawn", publication="fac_coll", context_key="9", title="A talk",
            author1_fname="Ada", author1_lname="Lovelace", publication_date="2020-01-01",
        )
        table = Table(name="Content Inventory", columns=SOURCED_COLUMNS, rows=(row,))
        result = convert_workbook(Workbook(tables=(table,)), profile, as_of=AS_OF)
        assert result.collections.get("fac_coll", []) == []


class TestOtherFacultyPublications:
    """`fac_pubs`: a mixed collection (reviews, articles, exhibitions, films,
    patents...). What the source publication is depends on the kind of item."""

    @pytest.mark.parametrize(
        "document_type",
        ["article", "bookreview", "popular_press", "editorial", "onlinePublication",
         "poeticWork", "response", "letter", "textDocument/other", "journalArticle", "review"],
    )
    def test_writing_in_a_periodical_names_the_periodical(self, profile, document_type):
        record, _ = sourced(
            profile, "fac_pubs", document_type=document_type, source_publication="Antipode",
        )
        assert fields_besides_notes(record) == {"journal:journal": {"title": "Antipode"}}
        assert notes(record) == []

    @pytest.mark.parametrize("document_type", ["book_contribution", "bookSection"])
    def test_a_contribution_to_a_book_names_the_book(self, profile, document_type):
        record, _ = sourced(
            profile, "fac_pubs", document_type=document_type,
            source_publication="The Encyclopedia of Religion and Film",
        )
        assert fields_besides_notes(record) == {
            "imprint:imprint": {"title": "The Encyclopedia of Religion and Film"}
        }

    @pytest.mark.parametrize("document_type", ["conference_paper", "performance"])
    def test_something_given_at_an_event_names_the_event(self, profile, document_type):
        record, _ = sourced(
            profile, "fac_pubs", document_type=document_type,
            source_publication="2013 NeuroMusic Conference",
        )
        assert fields_besides_notes(record) == {
            "meeting:meeting": {"title": "2013 NeuroMusic Conference"}
        }

    @pytest.mark.parametrize("document_type", ["exhibition", "presentation"])
    def test_an_exhibition_or_talk_names_where_it_was_held(self, profile, document_type):
        record, _ = sourced(
            profile, "fac_pubs", document_type=document_type,
            source_publication="Amos Eno Gallery, Brooklyn, NY",
        )
        assert fields_besides_notes(record) == {
            "meeting:meeting": {"place": "Amos Eno Gallery, Brooklyn, NY"}
        }

    @pytest.mark.parametrize(
        "document_type", ["film", "musicalRecording", "patent", "report", "book",
                          "interactiveResource", "unpublished_paper", "videoRecording"]
    )
    def test_the_source_of_any_other_kind_of_item_is_kept_as_a_note(self, profile, document_type):
        record, result = sourced(
            profile, "fac_pubs", document_type=document_type,
            source_publication="Albany Records",
        )
        assert fields_besides_notes(record) == {}
        (note,) = notes(record)
        assert "Albany Records" in note
        assert result.issues == []

    @pytest.mark.parametrize("document_type", ["article", "exhibition", "film", "bookSection"])
    def test_a_source_that_is_a_link_is_recorded_as_a_link(self, profile, document_type):
        record, _ = sourced(
            profile, "fac_pubs", document_type=document_type,
            source_publication="https://www.amoseno.org/tulu-bayar-2021",
        )
        assert fields_besides_notes(record) == {}
        assert notes(record) == []
        assert link_identifiers(record) == ["https://www.amoseno.org/tulu-bayar-2021"]

    @pytest.mark.parametrize(
        "document_type, resource_type",
        [
            ("exhibition", "other-event"),
            ("bookreview", "textDocument-review"),
            ("popular_press", "textDocument-magazineArticle"),
            ("patent", "other-patent"),
            ("film", "audiovisual-videoRecording"),
            ("unpublished_paper", "textDocument-workingPaper"),
            ("interactiveResource", "other-interactiveResource"),
            ("", "textDocument-other"),
        ],
    )
    def test_each_item_keeps_its_type(self, profile, document_type, resource_type):
        record, result = sourced(profile, "fac_pubs", document_type=document_type)
        assert record["metadata"]["resource_type"] == {"id": resource_type}
        assert result.issues == []

    def test_the_link_to_the_work_itself(self, profile):
        record, _ = sourced(
            profile, "fac_pubs", document_type="film",
            multimedia_url="https://youtu.be/2Rmd61WlwCU",
        )
        assert link_identifiers(record) == ["https://youtu.be/2Rmd61WlwCU"]

    def test_a_note_that_is_only_a_link_is_a_link_and_not_a_note(self, profile):
        record, _ = sourced(
            profile, "fac_pubs", document_type="exhibition",
            comments="http://museum.blogs.bucknell.edu/2014/08/19/20s-something/",
            custom_citation="2014 Young Painters Competition, Miami University.",
        )
        assert notes(record) == ["2014 Young Painters Competition, Miami University."]
        assert link_identifiers(record) == [
            "http://museum.blogs.bucknell.edu/2014/08/19/20s-something/"
        ]

    def test_the_same_link_given_three_times_is_one_link(self, profile):
        link = "https://www.artsy.net/show/amos-eno-gallery"
        record, _ = sourced(
            profile, "fac_pubs", document_type="exhibition",
            source_publication=link, comments=link, custom_citation=link,
        )
        assert link_identifiers(record) == [link]


class TestMediaLinks:
    """`multimedia_url` is the link Digital Commons played or embedded the
    work from. Its media is attached where it can be downloaded; a stand-in
    says here what each link turned out to be."""

    TALK = "https://mediaspace.bucknell.edu/media/2022-04-05-Faculty+Colloquium/1_8es8iutm"

    class Media:
        def __init__(self, outcome):
            self.outcome = outcome

        def resolve(self, text):
            return self.outcome

    def one(self, profile, publication, outcome, link=None, **cells):
        row = {column: "" for column in SOURCED_COLUMNS}
        row.update(
            state="published", publication=publication, context_key="7",
            author1_fname="Ada", author1_lname="Lovelace", title="A work",
            publication_date="2020-01-01", multimedia_url=link or self.TALK,
        )
        row.update(cells)
        table = Table(name="Content Inventory", columns=SOURCED_COLUMNS, rows=(row,))
        result = convert_workbook(
            Workbook(tables=(table,)), profile, as_of=AS_OF, media=self.Media(outcome)
        )
        ((record,),) = result.collections.values()
        return record, result

    def test_the_profile_names_the_column(self, profile):
        assert profile.media.column == "multimedia_url"

    def test_mediaspace_recordings_are_asked_of_kaltura(self, profile):
        assert profile.media.kaltura.partner_id == "662741"
        assert "mediaspace.bucknell.edu" in profile.media.kaltura.hosts

    def test_no_group_maps_the_column_as_a_field_of_its_own(self, profile):
        mapped = [
            sheet.collection for sheet in profile.sheets
            if any(f.source == "multimedia_url" for f in sheet.fields)
        ]
        assert mapped == []

    def test_a_colloquium_recording_is_attached_and_its_link_kept(self, profile):
        from bepress_importer.media import FILE, MediaOutcome

        recording = MediaOutcome(FILE, name="Colloquium.mp4", size=900, via="yt-dlp (Kaltura)")
        record, _ = self.one(profile, "fac_coll", recording, document_type="presentation")
        assert record["files"] == {
            "enabled": True,
            "entries": {
                "Colloquium.mp4": {"key": "Colloquium.mp4", "size": 900, "source": self.TALK}
            },
        }
        assert link_identifiers(record) == [self.TALK]

    def test_a_dead_link_on_a_thesis_is_kept_as_a_link_with_no_file(self, profile):
        from bepress_importer.media import GONE, MediaOutcome

        gone = MediaOutcome(GONE, detail="the address answers 404")
        record, _ = self.one(
            profile, "honors_theses", gone, link="https://www.amoseno.org/tulu-bayar",
            document_type="honors_thesis",
        )
        assert link_identifiers(record) == ["https://www.amoseno.org/tulu-bayar"]
        assert "entries" not in record["files"]

    def test_a_web_page_is_a_link_in_a_collection_with_no_group_of_its_own(self, profile):
        from bepress_importer.media import PAGE, MediaOutcome

        page = "https://www.annakell.com/exhibitions"
        record, _ = self.one(
            profile, "art-faculty-exhibitions", MediaOutcome(PAGE), link=page,
            document_type="exhibition",
        )
        assert link_identifiers(record) == [page]
        assert "entries" not in record["files"]

    def test_the_column_is_accounted_for_in_every_group(self, profile):
        from bepress_importer.media import PAGE, MediaOutcome

        _, result = self.one(profile, "honors_theses", MediaOutcome(PAGE))
        assert all(
            "multimedia_url" not in doc["unmapped_columns"] for doc in result.sheet_docs
        )


# --- fields that were being left behind ------------------------------------------------


def converted(profile, **cells):
    """The one record a row of `cells` becomes, whatever columns it uses."""
    columns = (*IMPORT_COLUMNS, *(name for name in cells if name not in IMPORT_COLUMNS))
    row = {column: "" for column in columns}
    row.update(import_row(context_key="900"))
    row.update(cells)
    table = Table(name="Content Inventory", columns=columns, rows=(row,))
    result = convert_workbook(Workbook(tables=(table,)), profile, as_of=AS_OF)
    [record] = [r for records in result.collections.values() for r in records]
    return record


def custom(record, name):
    return record.get("custom_fields", {}).get(name)


def record_notes(record):
    """The record's notes read as JSON; the field as it stands if they are not."""
    text = custom(record, "kcr:notes")
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return text


def fields_besides_notes(record):
    """The record's custom fields, but for its notes (every record has some)."""
    return {
        name: value for name, value in record.get("custom_fields", {}).items()
        if name != "kcr:notes"
    }


WHERE_IT_WAS_LISTED = ("publication", "group", "publications_collected_into")


def other_notes(record):
    """The record's notes, but for those that say where Digital Commons
    listed the work (every record has its series among them)."""
    held = record_notes(record) or {}
    return {key: value for key, value in held.items() if key not in WHERE_IT_WAS_LISTED}


def tags(record):
    return custom(record, "kcr:user_defined_tags") or []


def contributors(record):
    return [
        (entry["person_or_org"]["name"], entry["role"]["id"])
        for entry in record["metadata"].get("contributors", [])
    ]


def places(record):
    return [
        feature.get("place")
        for feature in record["metadata"].get("locations", {}).get("features", [])
    ]


EVERY_SECTION = (
    "fac_journ", "masters_theses", "honors_theses", "books", "bucknell-press",
    "bucknell_digital_scholarship", "dssrf", "bucknell-occupied", "fac_books", "fac_conf",
    "fac_coll", "fac_pubs", "art-faculty-exhibitions",
)


class TestSubmissionDateIsTheCreatedDate:
    @pytest.mark.parametrize("publication", EVERY_SECTION)
    def test_every_kind_of_record_is_created_on_the_day_it_was_submitted(
        self, profile, publication
    ):
        record = converted(
            profile, publication=publication, submission_date="2018-02-27 08:26:11"
        )
        assert record.get("created") == "2018-02-27T08:26:11Z"

    def test_a_row_without_one_has_no_created_date(self, profile):
        assert "created" not in converted(profile, publication="fac_journ", submission_date="")


DISCIPLINES = "Jewish Studies, Oil, Gas, and Energy, Near Eastern Languages and Societies"


@pytest.mark.parametrize("publication", EVERY_SECTION)
class TestEachDisciplineIsATag:
    """Digital Commons showed a work's disciplines to its readers. Its
    discipline names hold commas of their own ("Oil, Gas, and Energy"), so a
    cell is told apart by the list of those names, not at every comma."""

    def test_each_discipline_is_a_tag_of_its_own(self, profile, publication):
        record = converted(profile, publication=publication, disciplines=DISCIPLINES)
        assert tags(record) == [
            "Jewish Studies", "Oil, Gas, and Energy", "Near Eastern Languages and Societies",
        ]

    def test_they_come_after_the_authors_keywords(self, profile, publication):
        record = converted(
            profile, publication=publication, keywords="slate; lichens",
            disciplines="Geology, Botany",
        )
        assert tags(record) == ["slate", "lichens", "Geology", "Botany"]

    def test_a_discipline_that_repeats_a_keyword_is_one_tag(self, profile, publication):
        record = converted(
            profile, publication=publication, keywords="Public Policy; slate",
            disciplines="Public policy, Economics",
        )
        assert tags(record) == ["Public Policy", "slate", "Economics"]

    def test_a_row_with_no_disciplines_has_its_keywords_alone(self, profile, publication):
        record = converted(profile, publication=publication, keywords="slate; lichens")
        assert tags(record) == ["slate", "lichens"]


class TestDisciplinesAreKeptInTheNotes:
    """Once among the tags a discipline cannot be told from an author's
    keyword, so the cell is also kept whole in the record's notes."""

    CELL = DISCIPLINES

    @pytest.mark.parametrize("publication", EVERY_SECTION)
    def test_every_kind_of_record_keeps_the_cell_in_its_notes(self, profile, publication):
        record = converted(profile, publication=publication, disciplines=self.CELL)
        assert other_notes(record) == {"disciplines": self.CELL}

    @pytest.mark.parametrize("publication", EVERY_SECTION)
    def test_they_are_not_given_as_the_records_discipline(self, profile, publication):
        record = converted(profile, publication=publication, disciplines=self.CELL)
        assert custom(record, "kcr:discipline") is None

    @pytest.mark.parametrize("publication", ["masters_theses", "honors_theses"])
    def test_a_thesiss_concentration_is_its_discipline(self, profile, publication):
        record = converted(
            profile, publication=publication, disciplines=self.CELL,
            concentration="Mathematics",
        )
        assert custom(record, "kcr:discipline") == "Mathematics"
        assert other_notes(record) == {"disciplines": self.CELL}

    @pytest.mark.parametrize("publication", ["masters_theses", "honors_theses"])
    def test_a_concentration_alone_leaves_no_note(self, profile, publication):
        record = converted(profile, publication=publication, concentration="Mathematics")
        assert custom(record, "kcr:discipline") == "Mathematics"
        assert other_notes(record) == {}


class TestTheManuscriptIdIsKeptInTheNotes:
    @pytest.mark.parametrize("publication", EVERY_SECTION)
    def test_every_kind_of_record_keeps_it(self, profile, publication):
        record = converted(profile, publication=publication, manuscript_id="1321")
        assert other_notes(record) == {"manuscript_id": "1321"}

    @pytest.mark.parametrize("publication", EVERY_SECTION)
    def test_it_sits_beside_the_disciplines(self, profile, publication):
        record = converted(
            profile, publication=publication, manuscript_id="1321",
            disciplines="Jewish Studies, Near Eastern Languages and Societies",
        )
        assert other_notes(record) == {
            "disciplines": "Jewish Studies, Near Eastern Languages and Societies",
            "manuscript_id": "1321",
        }

    @pytest.mark.parametrize("publication", EVERY_SECTION)
    def test_a_row_with_neither_has_no_notes(self, profile, publication):
        record = converted(profile, publication=publication, manuscript_id="", disciplines="")
        assert other_notes(record) == {}


@pytest.mark.parametrize("publication", EVERY_SECTION)
class TestWhereDigitalCommonsListedAWork:
    """A work sat in a series (`publication`) of a community (`group`), and
    could be gathered into other lists as well. The KC Works collections are
    one to a workbook, so the record itself keeps where the work was."""

    def test_the_series_is_kept_in_the_notes(self, profile, publication):
        record = converted(profile, publication=publication)
        assert record_notes(record) == {"publication": publication}

    def test_the_community_and_the_other_lists_are_kept_beside_it(self, profile, publication):
        record = converted(
            profile, publication=publication, group="faculty-scholarship",
            publications_collected_into="sociology-anthropology-faculty",
        )
        assert record_notes(record) == {
            "publication": publication, "group": "faculty-scholarship",
            "publications_collected_into": "sociology-anthropology-faculty",
        }

    def test_they_sit_beside_the_disciplines_and_the_manuscript_id(self, profile, publication):
        record = converted(
            profile, publication=publication, group="faculty-scholarship",
            manuscript_id="1321", disciplines="Anthropology",
        )
        assert record_notes(record) == {
            "disciplines": "Anthropology", "manuscript_id": "1321",
            "publication": publication, "group": "faculty-scholarship",
        }


# bucknell-press has no comments column. In fac_books the comment is, three
# times in four, the publisher's account of the whole book, not of the
# contribution the record is: it stays a note there
SECTIONS_WITH_COMMENTS = tuple(
    name for name in EVERY_SECTION if name not in ("bucknell-press", "fac_books")
)
BLURB = (
    "Brings together twenty essays on how the river towns were settled, worked and "
    "remembered. The contributors draw on parish registers, company ledgers and oral "
    "history to follow three families across four generations of the valley."
)
REMARK = "We do not have access to the full text online."


def additional_descriptions(record):
    return [note["description"] for note in record["metadata"].get("additional_descriptions", [])]


class TestACommentThatDescribesTheWork:
    """The first description a row offers is the record's description: a
    comment in prose is, where the row has no abstract."""

    @pytest.mark.parametrize("publication", SECTIONS_WITH_COMMENTS)
    def test_it_is_the_description_of_a_record_that_has_no_abstract(self, profile, publication):
        record = converted(profile, publication=publication, comments=f"<p>{BLURB}</p>")
        assert record["metadata"]["description"] == BLURB

    @pytest.mark.parametrize("publication", SECTIONS_WITH_COMMENTS)
    def test_it_is_not_then_given_a_second_time_as_a_note(self, profile, publication):
        record = converted(profile, publication=publication, comments=BLURB)
        assert BLURB not in additional_descriptions(record)

    @pytest.mark.parametrize("publication", SECTIONS_WITH_COMMENTS)
    def test_beside_an_abstract_it_stays_a_note(self, profile, publication):
        record = converted(
            profile, publication=publication, comments=BLURB, abstract="<p>About rivers.</p>",
        )
        assert record["metadata"]["description"] == "About rivers."
        assert additional_descriptions(record) == [BLURB]

    @pytest.mark.parametrize("publication", SECTIONS_WITH_COMMENTS)
    def test_a_remark_is_a_note_and_the_record_has_no_description(self, profile, publication):
        record = converted(profile, publication=publication, comments=REMARK)
        assert "description" not in record["metadata"]
        assert additional_descriptions(record) == [REMARK]

    def test_a_comment_on_a_contribution_to_a_book_stays_a_note(self, profile):
        record = converted(profile, publication="fac_books", comments=BLURB)
        assert "description" not in record["metadata"]
        assert additional_descriptions(record) == [BLURB]

    def test_where_the_description_column_is_the_abstract_it_stays_a_note(self, profile):
        record = converted(
            profile, publication="art-faculty-exhibitions", comments=BLURB,
            description="Works on paper.",
        )
        assert record["metadata"]["description"] == "Works on paper."
        assert additional_descriptions(record) == [BLURB]


class TestAuthorsAddresses:
    @pytest.mark.parametrize("publication", EVERY_SECTION)
    def test_an_authors_address_is_an_identifier_of_theirs(self, profile, publication):
        record = converted(
            profile, publication=publication, author1_email="akk007@bucknell.edu"
        )
        [creator] = record["metadata"]["creators"]
        assert creator["person_or_org"].get("identifiers") == [
            {"scheme": "email", "identifier": "akk007@bucknell.edu"}
        ]


class TestArtExhibitions:
    def exhibition(self, profile, **cells):
        return converted(
            profile, publication="art-faculty-exhibitions", document_type="installation", **cells
        )

    def test_rights_are_the_copyright(self, profile):
        record = self.exhibition(profile, rights="Copyright 2012, Anna Kell")
        assert record["metadata"].get("copyright") == "Copyright 2012, Anna Kell"

    def test_the_venue_is_spread_over_the_event(self, profile):
        record = self.exhibition(
            profile, venue="April 3 - 19, 2015, Lantern Works, Port Halden, Oregon."
        )
        assert custom(record, "meeting:meeting") == {
            "dates": "2015-04-03/2015-04-19", "title": "Lantern Works",
            "place": "Port Halden, Oregon",
        }

    def test_a_venue_named_alone_is_the_title_of_the_event(self, profile):
        record = self.exhibition(profile, venue="Saltbox Gallery")
        assert custom(record, "meeting:meeting") == {"title": "Saltbox Gallery"}

    def test_a_venue_that_cannot_be_told_apart_is_kept_whole_as_the_place(self, profile):
        venue = "April 3 - 19, 2015, Lantern Works, Port Halden, Oregon, press release."
        record = self.exhibition(profile, venue=venue)
        assert custom(record, "meeting:meeting") == {"place": venue}

    def test_whoever_curated_the_exhibition_is_a_contributor(self, profile):
        record = self.exhibition(
            profile,
            venue="May 28-June 20, 2014, exhibition curated by Imogen R. Vale and Tobias "
            "Achterberg. Quarry Lane Gallery, Eastmere, Vermont.",
        )
        assert contributors(record) == [
            ("Vale, Imogen R.", "organizer"), ("Achterberg, Tobias", "organizer"),
        ]
        assert custom(record, "meeting:meeting") == {
            "dates": "2014-05-28/2014-06-20", "title": "Quarry Lane Gallery",
            "place": "Eastmere, Vermont",
        }

    def test_a_curator_is_a_contributor_even_when_the_venue_is_kept_whole(self, profile):
        venue = (
            "June 9, 2016 art event curated by Petra Lindqvist. June 12-30 exhibition at "
            "Quarry Lane Gallery, Eastmere, Vermont."
        )
        record = self.exhibition(profile, venue=venue)
        assert contributors(record) == [("Lindqvist, Petra", "organizer")]
        assert custom(record, "meeting:meeting") == {"place": venue}

    def test_an_exhibition_with_no_venue_has_no_event(self, profile):
        record = self.exhibition(profile, medium="found objects")
        assert custom(record, "meeting:meeting") is None
        assert contributors(record) == []

    def test_technique_and_medium_are_its_media(self, profile):
        record = self.exhibition(
            profile,
            technique="acrylic painting (technique);  assemblage (sculpture technique)",
            medium="found objects; acrylic paint",
            multimedia_format="embedly",
        )
        assert sorted(custom(record, "kcr:media") or []) == sorted([
            "acrylic painting (technique)", "assemblage (sculpture technique)",
            "found objects", "acrylic paint",
        ])

    def test_one_of_them_alone_is_still_a_list(self, profile):
        record = self.exhibition(profile, medium="found objects")
        assert custom(record, "kcr:media") == ["found objects"]

    def test_each_kind_of_work_is_a_tag(self, profile):
        record = self.exhibition(
            profile, visual_work_type="time-based work; installations (visual works)"
        )
        assert tags(record) == ["time-based work", "installations (visual works)"]

    def test_the_kind_of_work_is_not_among_its_media(self, profile):
        record = self.exhibition(
            profile, visual_work_type="found object sculpture", medium="found objects"
        )
        assert custom(record, "kcr:media") == ["found objects"]

    def test_the_kind_of_work_is_a_tag_beside_the_keywords(self, profile):
        record = self.exhibition(
            profile, visual_work_type="video art", keywords="paint, wood", exhibition_type="Solo"
        )
        assert sorted(tags(record)) == ["exhibition_type: Solo", "paint", "video art", "wood"]

    def test_the_kind_of_exhibition_is_a_tag_beside_the_keywords(self, profile):
        record = self.exhibition(profile, exhibition_type="Group", keywords="paint, wood")
        assert tags(record) == ["paint", "wood", "exhibition_type: Group"]

    def test_measurements_are_a_size(self, profile):
        record = self.exhibition(profile, measurements="9 x 12 x 10 feet")
        assert record["metadata"].get("sizes") == ["9 x 12 x 10 feet"]

    def test_the_statement_is_kept_as_a_labelled_note(self, profile):
        record = self.exhibition(profile, statement="This installation foregrounds growth.")
        assert notes(record) == ["Statement: This installation foregrounds growth."]

    def test_a_citation_is_kept_as_a_note(self, profile):
        record = self.exhibition(profile, custom_citation="Anna Kell, Gritty in Pink.")
        assert notes(record) == ["Anna Kell, Gritty in Pink."]


CINEMATIC_HEADINGS = {
    "film_date": "Date of creation",
    "inventors": "Inventor",
    "source": "Known origins",
    "notes": "Object narrative",
    "predecessors": "Predecessors",
    "audience": "Contemporaries",
    "successors": "Successors",
}


class TestCinematicObjects:
    @pytest.mark.parametrize("column", sorted(CINEMATIC_HEADINGS))
    def test_each_part_of_the_entry_is_a_note_under_the_name_bucknell_gave_it(
        self, profile, column
    ):
        record = converted(profile, publication="cinematic", **{column: "Joseph Plateau"})
        assert notes(record) == [f"{CINEMATIC_HEADINGS[column]}: Joseph Plateau"]

    def test_those_who_wrote_the_entry_are_contributors(self, profile):
        record = converted(
            profile, publication="cinematic", indexed_by="Jacob Anger, Lindsay Coffee"
        )
        assert contributors(record) == [
            ("Anger, Jacob", "researcher"), ("Coffee, Lindsay", "researcher"),
        ]


class TestFieldStationsCoursesAndPlaces:
    def test_the_field_station_is_a_tag(self, profile):
        record = converted(
            profile, publication="coal-region-student",
            fieldstation="Coal Region Field Station",
        )
        assert tags(record) == ["fieldstation: Coal Region Field Station"]

    def test_each_location_is_a_place(self, profile):
        record = converted(
            profile, publication="coal-region-student",
            location="Mount Carmel, PA; Centralia, PA",
        )
        assert places(record) == ["Mount Carmel, PA", "Centralia, PA"]

    def test_each_state_covered_is_a_place(self, profile):
        record = converted(
            profile, publication="election_data", geo_coverage="Alabama, Alaska, Arizona"
        )
        assert places(record) == ["Alabama", "Alaska", "Arizona"]

    def test_the_course_is_the_course_title(self, profile):
        record = converted(
            profile, publication="coal-region-student",
            project_coursename="Geography 218: Geographies of Justice",
        )
        assert custom(record, "kcr:course_title") == "Geography 218: Geographies of Justice"

    def test_the_course_instructor_is_a_contributor(self, profile):
        record = converted(profile, publication="enst411", course_instructor="Dr. Andrew Stuhl")
        assert contributors(record) == [("Stuhl, Andrew", "supervisor")]

    def test_an_instructor_is_kept_beside_an_advisor(self, profile):
        record = converted(
            profile, publication="enst411", course_instructor="Amanda Wooden",
            advisor1="Andrew Stuhl",
        )
        assert contributors(record) == [
            ("Wooden, Amanda", "supervisor"), ("Stuhl, Andrew", "committeeMember"),
        ]

    def test_what_bucknell_showed_as_rights_is_the_copyright(self, profile):
        record = converted(
            profile, publication="coal-region-student",
            comments="© 2019. Department of Management and Organization.",
        )
        assert record["metadata"].get("copyright") == (
            "© 2019. Department of Management and Organization."
        )
        assert notes(record) == []

    def test_comments_anywhere_else_are_a_note(self, profile):
        record = converted(
            profile, publication="lit_pubs",
            comments="A previous version of this project can be found on this website.",
        )
        assert notes(record) == [
            "A previous version of this project can be found on this website."
        ]
        assert "copyright" not in record["metadata"]

    @pytest.mark.parametrize("column", ["rights", "copyright"])
    def test_a_rights_or_copyright_cell_is_the_copyright(self, profile, column):
        record = converted(
            profile, publication="technical-reports", **{column: "©2015 Jeffrey Evans"}
        )
        assert record["metadata"].get("copyright") == "©2015 Jeffrey Evans"

    def test_peer_review_is_a_tag(self, profile):
        record = converted(profile, publication="humanities-review", peer_reviewed="1")
        assert tags(record) == ["Peer reviewed"]

    def test_a_row_not_marked_as_peer_reviewed_has_no_such_tag(self, profile):
        record = converted(profile, publication="humanities-review", peer_reviewed="0")
        assert tags(record) == []

    def test_a_link_to_the_work_elsewhere_is_an_identifier(self, profile):
        link = "https://en.calameo.com/read/006156564d73ad5217d47"
        record = converted(profile, publication="student-project-reports", calameo_url=link)
        assert {"identifier": link, "scheme": "url"} in record["metadata"]["identifiers"]

    def test_a_book_s_isbn_and_where_to_buy_it_are_kept(self, profile):
        record = converted(
            profile, publication="griot-books", document_type="book",
            identifier="978-1-61148-779-4",
            buy_link="https://rowman.com/ISBN/9781611487794/Postracial-America",
        )
        assert {"identifier": "978-1-61148-779-4", "scheme": "isbn"} in (
            record["metadata"]["identifiers"]
        )
        assert [
            (entry["identifier"], entry["relation_type"]["id"])
            for entry in record["metadata"].get("related_identifiers", [])
        ] == [("https://rowman.com/ISBN/9781611487794/Postracial-America", "isdescribedby")]

    def test_the_project_a_report_belongs_to_is_its_project_title(self, profile):
        record = converted(
            profile, publication="technical-reports",
            project_types="Sustainable Design - Campus Greening Council",
        )
        assert custom(record, "kcr:project_title") == (
            "Sustainable Design - Campus Greening Council"
        )

    def test_dates_written_in_words_are_a_labelled_note(self, profile):
        record = converted(profile, publication="griot-projects", custom_dates="06/2016-Present")
        assert notes(record) == ["Dates: 06/2016-Present"]


class TestSecondDepartment:
    @pytest.mark.parametrize(
        "publication", ["fac_journ", "books", "fac_books", "fac_conf", "fac_coll", "fac_pubs",
                        "bucknell_digital_scholarship", "lit_pubs"]
    )
    def test_a_second_department_is_written_after_the_first_with_a_pipe_between(
            self, profile, publication):
        record = converted(
            profile, publication=publication, department="English",
            department2="German Studies",
        )
        assert custom(record, "kcr:institution_department") == "English|German Studies"

    def test_a_second_department_that_repeats_the_first_is_written_once(self, profile):
        record = converted(
            profile, publication="fac_journ", department="English", department2="English",
        )
        assert custom(record, "kcr:institution_department") == "English"

    def test_one_department_is_as_it_was(self, profile):
        record = converted(profile, publication="fac_journ", department="English")
        assert custom(record, "kcr:institution_department") == "English"


class TestOpenAccess:
    @pytest.mark.parametrize("publication", ["fac_journ", "fac_books", "fac_pubs"])
    def test_how_the_work_is_open_is_a_tag_beside_the_keywords(self, profile, publication):
        record = converted(
            profile, publication=publication, keywords="lichens; slate",
            open_access="Link to OA full text",
        )
        assert tags(record) == ["lichens", "slate", "open_access: Link to OA full text"]


class TestTalksAndPapers:
    def test_the_rights_of_a_recorded_talk_are_its_copyright(self, profile):
        record = converted(profile, publication="fac_coll", rights="© 2017 Shaunna Barnhart")
        assert record["metadata"].get("copyright") == "© 2017 Shaunna Barnhart"



class TestHowDigitalCommonsShowedALinkIsNotWhatAWorkIsMadeOf:
    """`multimedia_format` names the player Digital Commons put a linked item
    in ("flash_audio" on a thesis that is a PDF), not a medium of the work."""

    @pytest.mark.parametrize("publication", [*EVERY_SECTION, "cinematic"])
    @pytest.mark.parametrize("player", ["flash_audio", "embedly", "youtube"])
    def test_no_kind_of_record_lists_the_player_among_its_media(
        self, profile, publication, player
    ):
        record = converted(profile, publication=publication, multimedia_format=player)
        assert custom(record, "kcr:media") is None


class TestPodcastEpisodesNameTheirPodcast:
    def test_an_episode_carries_the_title_of_its_series(self, profile):
        record = converted(profile, publication="bucknell-occupied", document_type="interview")
        assert custom(record, "kcr:project_title") == "Bucknell: Occupied"

    def test_it_does_so_whether_or_not_its_keywords_name_the_podcast(self, profile):
        record = converted(
            profile, publication="bucknell-occupied", document_type="interview",
            keywords="Bucknell: Occupied, protest",
        )
        assert custom(record, "kcr:project_title") == "Bucknell: Occupied"

    def test_the_podcasts_name_is_not_one_of_an_episodes_tags(self, profile):
        record = converted(
            profile, publication="bucknell-occupied", document_type="interview",
            keywords="Bucknell: Occupied, protest, Occupied Territories",
        )
        assert tags(record) == ["protest", "Occupied Territories"]

    def test_bucknell_is_still_its_publisher(self, profile):
        record = converted(profile, publication="bucknell-occupied", document_type="interview")
        assert record["metadata"]["publisher"] == "Bucknell University"

    def test_no_other_collection_is_given_the_podcasts_title(self, profile):
        record = converted(profile, publication="dssrf", document_type="digital_project")
        assert custom(record, "kcr:project_title") is None


class TestPodcastContributors:
    def test_each_person_named_is_a_contributor(self, profile):
        record = converted(
            profile, publication="bucknell-occupied",
            contributor="Maya McKeever and Ralph Corbelle",
        )
        assert contributors(record) == [
            ("McKeever, Maya", "speaker"), ("Corbelle, Ralph", "speaker"),
        ]

    def test_an_institution_after_a_name_is_that_persons_affiliation(self, profile):
        record = converted(
            profile, publication="bucknell-occupied",
            contributor="Elaine Parsons, Duquesne University",
        )
        [guest] = record["metadata"]["contributors"]
        assert guest["person_or_org"]["name"] == "Parsons, Elaine"
        assert guest.get("affiliations") == [{"name": "Duquesne University"}]


class TestEditorsOutsideTheBookCollections:
    def test_an_editor_is_a_contributor(self, profile):
        record = converted(profile, publication="newsletters", ed_name="Grace Hopper")
        assert contributors(record) == [("Hopper, Grace", "editor")]

    def test_an_editor_is_kept_beside_a_course_instructor(self, profile):
        record = converted(
            profile, publication="enst411", course_instructor="Amanda Wooden",
            ed_name="Grace Hopper",
        )
        assert contributors(record) == [("Wooden, Amanda", "supervisor"), ("Hopper, Grace", "editor")]


class TestReportsWrittenForEnst411:
    COURSE = "Environmental Studies 411 (ENST 411): Environmental Community Projects"

    def test_a_report_names_the_course_it_was_written_for(self, profile):
        record = converted(profile, publication="enst411", document_type="report")
        assert custom(record, "kcr:course_title") == self.COURSE

    def test_a_course_typed_into_the_row_is_kept(self, profile):
        record = converted(
            profile, publication="enst411", document_type="report",
            project_coursename="ENST 411: Spring 2019",
        )
        assert custom(record, "kcr:course_title") == "ENST 411: Spring 2019"

    def test_the_sylvan_dell_report_was_written_for_the_same_course(self, profile):
        record = converted(profile, publication="sylvan-dell-student", document_type="report")
        assert custom(record, "kcr:course_title") == self.COURSE

    def test_no_other_collection_is_given_the_course(self, profile):
        record = converted(profile, publication="coal-region-student", document_type="report")
        assert custom(record, "kcr:course_title") is None


GRANT_SENTENCE = "This material is based upon work supported by a foundation under Grant No. 7654321."
NSF = {"funder": {"id": "021nxhr62"}}


class TestWorkTheNationalScienceFoundationPaidFor:
    """The six items of the cutoff-wall project say so in a sentence; the
    funder is also said in the field KC Works has for it."""

    @pytest.mark.parametrize(
        "publication", ["nSF-SB-Cutoff-Wall-dataset", "nSF-SB-Cutoff-Wall-documents"]
    )
    def test_the_funder_is_the_national_science_foundation(self, profile, publication):
        record = converted(profile, publication=publication, comments=GRANT_SENTENCE)
        assert record["metadata"]["funding"] == [NSF]

    def test_the_sentence_is_still_a_note_since_it_holds_the_grant_number(self, profile):
        record = converted(
            profile, publication="nSF-SB-Cutoff-Wall-dataset", comments=GRANT_SENTENCE,
        )
        assert additional_descriptions(record) == [GRANT_SENTENCE]

    def test_an_item_that_does_not_say_so_names_no_funder(self, profile):
        record = converted(profile, publication="nSF-SB-Cutoff-Wall-dataset")
        assert "funding" not in record["metadata"]

    def test_a_grant_acknowledged_in_another_collection_is_only_a_note(self, profile):
        record = converted(profile, publication="technical-reports", comments=GRANT_SENTENCE)
        assert "funding" not in record["metadata"]


class TestStudentJournals:
    @pytest.mark.parametrize(
        "publication, journal",
        [
            ("humanities-review", "The Humanities Review"),
            ("chr", "Comparative Humanities Review"),
        ],
    )
    def test_an_article_names_the_journal_it_appeared_in(self, profile, publication, journal):
        record = converted(profile, publication=publication, document_type="article")
        assert (custom(record, "journal:journal") or {}).get("title") == journal

    def test_its_volume_and_issue_are_kept_beside_the_title(self, profile):
        record = converted(
            profile, publication="chr", document_type="article", volnum="3", issnum="1"
        )
        assert custom(record, "journal:journal") == {
            "title": "Comparative Humanities Review", "volume": "3", "issue": "1",
        }

    @pytest.mark.parametrize(
        "publication, journal",
        [
            ("humanities-review", "The Humanities Review"),
            ("chr", "Comparative Humanities Review"),
        ],
    )
    def test_its_volume_and_issue_are_read_from_its_digital_commons_address(
        self, profile, publication, journal
    ):
        record = converted(
            profile, publication=publication, document_type="article",
            front_end_url=f"https://digitalcommons.bucknell.edu/{publication}/vol2/iss1/5",
        )
        assert custom(record, "journal:journal") == {"title": journal, "volume": "2", "issue": "1"}

    def test_a_volume_and_issue_typed_into_the_row_are_the_ones_kept(self, profile):
        record = converted(
            profile, publication="chr", document_type="article", volnum="4", issnum="2",
            front_end_url="https://digitalcommons.bucknell.edu/chr/vol3/iss1/7",
        )
        assert custom(record, "journal:journal") == {
            "title": "Comparative Humanities Review", "volume": "4", "issue": "2",
        }

    def test_an_address_that_names_no_volume_gives_none(self, profile):
        record = converted(
            profile, publication="chr", document_type="article",
            front_end_url="https://digitalcommons.bucknell.edu/chr/12",
        )
        assert custom(record, "journal:journal") == {"title": "Comparative Humanities Review"}

    def test_what_its_editorial_staff_wrote_is_by_a_body_not_a_person(self, profile):
        record = converted(
            profile, publication="humanities-review", document_type="journalArticle",
            author1_fname="Editorial", author1_lname="Staff",
        )
        assert [creator["person_or_org"] for creator in record["metadata"]["creators"]] == [
            {"type": "organizational", "name": "Editorial Staff"}
        ]

    def test_a_journal_typed_into_the_row_is_kept(self, profile):
        record = converted(
            profile, publication="chr", document_type="article", src_journal="Another Review"
        )
        assert (custom(record, "journal:journal") or {}).get("title") == "Another Review"

    def test_no_other_collection_is_given_a_journal(self, profile):
        record = converted(profile, publication="lit_pubs", document_type="article")
        assert custom(record, "journal:journal") is None


SPRINGER_ARTICLE = "https://link.springer.com/article/10.1007/s11109-019-09579-0"
EVERY_GROUP_WITH_AN_OUTSIDE_LINK = ("bipp-faculty-scholarship", "fac_pubs", "fac_journ")


class TestAContributionToABookFiledAmongTheArticles:
    """A few rows of `fac_journ` are typed as contributions to books. What
    such a row appeared in is a book, and its title and pages are the
    imprint's, not a journal's."""

    CELLS = MappingProxyType({
        "src_journal": "A Book of Essays", "volnum": "4", "fpage": "10", "lpage": "20",
    })

    def work(self, profile, document_type, **cells):
        return converted(
            profile, publication="fac_journ", document_type=document_type,
            **{**self.CELLS, **cells},
        )

    def test_the_book_and_its_pages_are_the_imprints(self, profile):
        record = self.work(profile, "book_contribution")
        assert custom(record, "imprint:imprint") == {"title": "A Book of Essays", "pages": "10-20"}

    def test_its_volume_is_the_volume_of_the_book(self, profile):
        record = self.work(profile, "book_contribution")
        assert custom(record, "kcr:volumes") == {"volume": "4"}

    def test_it_is_given_no_journal(self, profile):
        record = self.work(profile, "book_contribution", issnum="2")
        assert custom(record, "journal:journal") is None

    def test_an_article_is_mapped_as_it_was(self, profile):
        record = self.work(profile, "article", issnum="2")
        assert custom(record, "journal:journal") == {
            "title": "A Book of Essays", "volume": "4", "issue": "2", "pages": "10-20",
        }
        assert custom(record, "imprint:imprint") is None
        assert custom(record, "kcr:volumes") is None


class TestAnArticleFiledAmongContributionsToBooks:
    """A few rows of `fac_books` are typed as articles. What such a row
    appeared in is a journal, and KC Works has its own fields for one."""

    CELLS = MappingProxyType({
        "source_publication": "A Journal of Things", "volnum": "12", "series_num": "3",
        "fpage": "10", "lpage": "20",
    })

    def work(self, profile, document_type, **cells):
        return converted(
            profile, publication="fac_books", document_type=document_type,
            **{**self.CELLS, **cells},
        )

    @pytest.mark.parametrize("document_type", ["article", "journalArticle"])
    def test_its_journal_volume_issue_and_pages_are_the_journals(self, profile, document_type):
        record = self.work(profile, document_type)
        assert custom(record, "journal:journal") == {
            "title": "A Journal of Things", "volume": "12", "issue": "3", "pages": "10-20",
        }

    def test_it_is_not_also_given_as_a_part_of_a_book(self, profile):
        record = self.work(profile, "article")
        assert custom(record, "imprint:imprint") is None
        assert custom(record, "kcr:volumes") is None
        assert custom(record, "kcr:book_series") is None

    def test_a_series_named_on_an_article_is_a_series_and_not_an_issue(self, profile):
        record = self.work(profile, "article", series_num="Studies in Things")
        assert custom(record, "journal:journal") == {
            "title": "A Journal of Things", "pages": "10-20",
        }
        assert custom(record, "kcr:book_series") == [
            {"series_title": "Studies in Things", "series_volume": "12"}
        ]

    def test_a_contribution_to_a_book_is_mapped_as_it_was(self, profile):
        record = self.work(profile, "book_contribution")
        assert custom(record, "journal:journal") is None
        assert custom(record, "imprint:imprint") == {
            "title": "A Journal of Things", "pages": "10-20",
        }
        assert custom(record, "kcr:volumes") == {"volume": "12"}

    def test_so_is_a_contribution_to_a_book_in_a_series(self, profile):
        record = self.work(profile, "book_contribution", series_num="Studies in Things")
        assert custom(record, "kcr:book_series") == [
            {"series_title": "Studies in Things", "series_volume": "12"}
        ]
        assert custom(record, "kcr:volumes") is None


class TestAPurchaseLinkWithTheTitleTypedIntoIt:
    def links(self, profile, **cells):
        record = converted(profile, publication="bucknell-press", **cells)
        return [
            (entry["identifier"], entry["relation_type"]["id"])
            for entry in record["metadata"].get("related_identifiers", [])
        ]

    def test_a_press_book_is_linked_at_the_address_without_the_title(self, profile):
        link = "https://press.example.org/imprint/A Title : and its Subtitle/9781234567897"
        assert self.links(profile, buy_link=link) == [
            ("https://press.example.org/imprint/9781234567897", "isdescribedby")
        ]

    def test_a_link_that_was_well_formed_is_unchanged(self, profile):
        link = "https://press.example.org/imprint/a-title/9781234567897"
        assert self.links(profile, buy_link=link) == [(link, "isdescribedby")]


class TestAPublisherNamedInWords:
    """A recording's label is typed where it was published, or in its
    citation, not in the publisher cell."""

    def work(self, profile, **cells):
        return converted(profile, publication="fac_pubs", **cells)["metadata"]["publisher"]

    def test_a_label_named_as_where_the_work_came_out_is_the_publisher(self, profile):
        cell = "Compact disc, New World Records 80999"
        assert self.work(profile, source_publication=cell) == "New World Records"

    def test_one_named_in_the_citation_is_the_publisher(self, profile):
        cell = "A. Player, Some Pieces. Albany Records, 2099."
        assert self.work(profile, custom_citation=cell) == "Albany Records"

    def test_a_publisher_typed_into_its_own_cell_still_stands(self, profile):
        published = self.work(profile, publisher="A Small Press", source_publication="Wiley")
        assert published == "A Small Press"

    def test_a_festival_the_list_does_not_know_is_no_publisher(self, profile):
        assert self.work(profile, source_publication="Riverside Film Festival") == "Unspecified"


class TestPublisherIsReadFromTheLinkToTheWork:
    """`download_url` holds the address readers were sent to when Digital
    Commons kept no file: often the only trace of the publisher on the row."""

    @pytest.mark.parametrize("publication", EVERY_GROUP_WITH_AN_OUTSIDE_LINK)
    def test_a_link_to_the_publishers_site_names_the_publisher(self, profile, publication):
        record = converted(profile, publication=publication, download_url=SPRINGER_ARTICLE)
        assert record["metadata"]["publisher"] == "Springer"

    @pytest.mark.parametrize("publication", EVERY_GROUP_WITH_AN_OUTSIDE_LINK)
    def test_a_doi_link_names_the_publisher_by_its_prefix(self, profile, publication):
        record = converted(
            profile, publication=publication,
            download_url="https://doi.org/10.1080/10670564.2019.1594103",
        )
        assert record["metadata"]["publisher"] == "Taylor & Francis"

    @pytest.mark.parametrize("publication", EVERY_GROUP_WITH_AN_OUTSIDE_LINK)
    def test_digital_commons_own_download_address_names_nobody(self, profile, publication):
        record = converted(
            profile, publication=publication,
            download_url=(
                "https://digitalcommons.bucknell.edu/cgi/viewcontent.cgi"
                "?article=1000&context=" + publication
            ),
        )
        assert record["metadata"]["publisher"] == "Unspecified"

    @pytest.mark.parametrize("publication", EVERY_GROUP_WITH_AN_OUTSIDE_LINK)
    def test_a_publisher_named_in_the_row_is_kept(self, profile, publication):
        record = converted(
            profile, publication=publication, publisher="Russell Sage Foundation",
            download_url=SPRINGER_ARTICLE,
        )
        assert record["metadata"]["publisher"] == "Russell Sage Foundation"


class TestStudentAuthorsClassYears:
    """Coal Region student projects give each author's class year in the
    name-suffix cells. It is no part of the name, and KC Works has no field
    for it."""

    def project(self, profile, **cells):
        return converted(profile, publication="coal-region-student", **cells)

    def test_each_authors_class_year_is_kept_in_the_notes(self, profile):
        record = self.project(
            profile, author1_suffix="'20", author2_fname="Grace", author2_lname="Hopper",
            author2_suffix="'18",
        )
        assert other_notes(record) == {"author1_suffix": "'20", "author2_suffix": "'18"}

    def test_a_third_authors_class_year_is_kept_too(self, profile):
        record = self.project(
            profile, author3_fname="Mary", author3_lname="Somerville", author3_suffix="'21"
        )
        assert other_notes(record) == {"author3_suffix": "'21"}

    def test_the_class_year_stays_out_of_the_name(self, profile):
        record = self.project(profile, author1_suffix="'20")
        [creator] = record["metadata"]["creators"]
        assert creator["person_or_org"]["name"] == "Lovelace, Ada"

    def test_a_name_suffix_in_another_collection_is_not_a_note(self, profile):
        record = converted(profile, publication="lit_pubs", author1_suffix="Jr.")
        assert other_notes(record) == {}


class TestADoiWrittenInAConferencePapersCitation:
    CITATION = (
        "A. Lovelace, \"Notes,\" 2017 IEEE Frontiers in Education Conference (FIE), "
        "2017, pp. 1-5, doi: 10.1109/FIE.2017.8190454."
    )

    def paper(self, profile, **cells):
        return sourced(profile, "fac_conf", document_type="conference_paper", **cells)

    def test_it_is_the_papers_own_doi(self, profile):
        record, result = self.paper(profile, custom_citation=self.CITATION)
        assert record["pids"] == {
            "doi": {"identifier": "10.1109/FIE.2017.8190454", "provider": "external"}
        }
        assert result.issues == []

    def test_the_citation_is_still_kept_as_a_note(self, profile):
        record, _ = self.paper(profile, custom_citation=self.CITATION)
        assert notes(record) == [self.CITATION]

    def test_a_citation_with_no_doi_gives_the_paper_none(self, profile):
        record, _ = self.paper(profile, custom_citation="Lovelace, A. (2020). Notes.")
        assert "pids" not in record

    def test_a_talk_at_the_colloquium_is_read_the_same_way(self, profile):
        record, _ = sourced(
            profile, "fac_coll", document_type="videoRecording", custom_citation=self.CITATION
        )
        assert record["pids"]["doi"]["identifier"] == "10.1109/FIE.2017.8190454"


def fast(number, subject, scheme):
    return {"id": f"http://id.worldcat.org/fast/{number}", "subject": subject, "scheme": scheme}


ART_EXHIBITIONS = fast(815239, "Art--Exhibitions", "FAST-topical")
INSTALLATION_WORKS = fast(2003978, "Installation works (Art)", "FAST-formgenre")
INSTALLATIONS = fast(974250, "Installations (Art)", "FAST-topical")
SOLO_EXHIBITIONS = fast(2008969, "Solo exhibitions (Art)", "FAST-topical")
PODCASTS = fast(1742480, "Podcasts", "FAST-topical")
INTERVIEWS = fast(1726298, "Interviews (Sound recordings)", "FAST-formgenre")


class TestSubjectHeadingsSayWhatTheTypeCannot:
    """KC Works has no exhibition or installation type, and its podcast
    episode does not say an episode is an interview: a FAST heading does."""

    def subjects(self, profile, **cells):
        return converted(profile, **cells)["metadata"].get("subjects", [])

    def test_an_exhibition_is_under_art_exhibitions(self, profile):
        found = self.subjects(
            profile, publication="art-faculty-exhibitions", document_type="exhibition"
        )
        assert found == [ART_EXHIBITIONS]

    def test_an_exhibition_among_the_faculty_publications_is_too(self, profile):
        found = self.subjects(profile, publication="fac_pubs", document_type="exhibition")
        assert found == [ART_EXHIBITIONS]

    def test_an_installation_has_the_two_headings_for_installations(self, profile):
        found = self.subjects(
            profile, publication="art-faculty-exhibitions", document_type="installation"
        )
        assert found == [INSTALLATION_WORKS, INSTALLATIONS]

    def test_a_solo_exhibition_says_so_as_well(self, profile):
        found = self.subjects(
            profile, publication="art-faculty-exhibitions", document_type="exhibition",
            exhibition_type="Solo",
        )
        assert found == [ART_EXHIBITIONS, SOLO_EXHIBITIONS]

    @pytest.mark.parametrize("kind", ["Group", "Two Person", "Juried", "Invitational"])
    def test_an_exhibition_of_another_kind_does_not(self, profile, kind):
        found = self.subjects(
            profile, publication="art-faculty-exhibitions", document_type="exhibition",
            exhibition_type=kind,
        )
        assert found == [ART_EXHIBITIONS]

    def test_the_kind_of_exhibition_is_still_a_tag(self, profile):
        record = converted(
            profile, publication="art-faculty-exhibitions", document_type="exhibition",
            exhibition_type="Solo",
        )
        assert "exhibition_type: Solo" in tags(record)

    def test_a_podcast_episode_is_a_podcast_and_an_interview(self, profile):
        found = self.subjects(profile, publication="bucknell-occupied", document_type="interview")
        assert found == [PODCASTS, INTERVIEWS]

    @pytest.mark.parametrize(("publication", "document_type"), [
        ("fac_journ", "article"), ("fac_pubs", "article"), ("fac_pubs", "performance"),
        ("art-faculty-exhibitions", "artwork"), ("dssrf", "digital_project"),
        ("masters_theses", "thesis"), ("student-posters", "poster"),
    ])
    def test_no_other_record_is_given_a_subject(self, profile, publication, document_type):
        assert self.subjects(profile, publication=publication, document_type=document_type) == []


EMBARGOED_SECTIONS = (
    "fac_journ", "masters_theses", "honors_theses", "fac_books", "fac_conf", "fac_coll",
    "fac_pubs", "art-faculty-exhibitions",
)


@pytest.mark.parametrize("publication", EMBARGOED_SECTIONS)
class TestEmbargoes:
    """Digital Commons fills `embargo_date` in on every deposit, with the day
    of deposit. Only a later date is an embargo."""

    def access(self, profile, publication, embargo_date, has_fulltext="TRUE"):
        record = converted(
            profile, publication=publication, embargo_date=embargo_date,
            submission_date="2019-05-01 09:30:00", has_fulltext=has_fulltext,
        )
        return record.get("access")

    def test_a_running_embargo_holds_back_the_files(self, profile, publication):
        assert self.access(profile, publication, "2030-06-01") == {
            "record": "public", "files": "restricted",
            "embargo": {"active": True, "until": "2030-06-01"},
        }

    def test_a_running_embargo_on_a_record_with_no_full_text_is_left_out(
        self, profile, publication
    ):
        assert self.access(profile, publication, "2030-06-01", has_fulltext="FALSE") is None

    def test_an_embargo_that_has_run_out_is_carried_as_lifted(self, profile, publication):
        assert self.access(profile, publication, "2020-05-01") == {
            "record": "public", "files": "public",
            "embargo": {"active": False, "until": "2020-05-01"},
        }

    def test_the_day_of_deposit_is_not_an_embargo(self, profile, publication):
        assert self.access(profile, publication, "2019-05-01") is None

    def test_a_date_before_the_deposit_is_not_an_embargo(self, profile, publication):
        assert self.access(profile, publication, "1970-01-01") is None


DIGITAL_COMMONS_DOWNLOAD = (
    "https://digitalcommons.bucknell.edu/cgi/viewcontent.cgi?article=1001&context=fac_pubs"
)
# one series of every group of the profile
GROUPS_THAT_KEEP_THE_OUTSIDE_LINK = (
    "fac_journ", "masters_theses", "honors_theses", "books", "bucknell-press",
    "bucknell_digital_scholarship", "dssrf", "bucknell-occupied", "fac_books", "fac_conf",
    "fac_coll", "fac_pubs", "bipp-faculty-scholarship",
)


@pytest.mark.parametrize("publication", GROUPS_THAT_KEEP_THE_OUTSIDE_LINK)
class TestTheLinkToAWorkKeptElsewhere:
    """Where Digital Commons holds no file for a work, `download_url` is the
    address readers were sent to: often the only pointer to the work itself."""

    def test_the_link_is_an_identifier_of_the_record(self, profile, publication):
        record = converted(
            profile, publication=publication, has_fulltext="FALSE",
            download_url=SPRINGER_ARTICLE,
        )
        assert link_identifiers(record) == [SPRINGER_ARTICLE]

    def test_a_link_to_a_doi_is_the_records_doi(self, profile, publication):
        record = converted(
            profile, publication=publication, has_fulltext="FALSE",
            download_url="https://doi.org/10.1007/s11109-019-09579-0",
        )
        assert record["pids"]["doi"]["identifier"] == "10.1007/s11109-019-09579-0"
        assert link_identifiers(record) == []

    def test_a_link_through_the_library_proxy_is_made_public(self, profile, publication):
        record = converted(
            profile, publication=publication, has_fulltext="FALSE",
            download_url="https://www-jstor-org.ezproxy.bucknell.edu/stable/1234",
        )
        assert link_identifiers(record) == ["https://www.jstor.org/stable/1234"]

    def test_a_link_exported_with_escaped_ampersands_is_kept_as_written(
        self, profile, publication
    ):
        record = converted(
            profile, publication=publication, has_fulltext="FALSE",
            download_url="https://example.org/view?id=7&amp;part=2",
        )
        assert link_identifiers(record) == ["https://example.org/view?id=7&part=2"]

    def test_digital_commons_own_download_address_is_not_kept(self, profile, publication):
        record = converted(
            profile, publication=publication, has_fulltext="TRUE",
            download_url=DIGITAL_COMMONS_DOWNLOAD,
        )
        assert link_identifiers(record) == []

    def test_a_link_the_row_gives_twice_is_one_identifier(self, profile, publication):
        record = converted(
            profile, publication=publication, has_fulltext="FALSE",
            pub_link=SPRINGER_ARTICLE, download_url=SPRINGER_ARTICLE,
        )
        assert link_identifiers(record) == [SPRINGER_ARTICLE]
