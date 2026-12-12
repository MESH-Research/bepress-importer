"""Behavioural tests for scalar transforms: raw cell value in → normalized value out."""

from types import MappingProxyType

import pytest

from bepress_importer.transforms import apply_transform


def apply(name, value, row=None, args=None):
    return apply_transform(name, value, row or {}, args or {})


class TestEmptyInput:
    @pytest.mark.parametrize(
        "name", ["edtf_date", "identifier", "split", "strip_html", "url", "embargo",
                 "language_list", "license_url"]
    )
    def test_empty_value_is_omitted(self, name):
        assert apply(name, "") is None
        assert apply(name, "   ") is None


class TestEdtfDate:
    def test_converts_date(self):
        assert apply("edtf_date", "2015-04-15") == "2015-04-15"

    def test_uses_season_column_from_row(self):
        result = apply(
            "edtf_date", "2015-01-01", row={"season": "Spring"}, args={"season_column": "season"}
        )
        assert result == "2015-21"

    def test_year_only_style(self):
        result = apply(
            "edtf_date",
            "2015-01-01",
            row={"season": "Spring"},
            args={"season_column": "season", "style": "year-only"},
        )
        assert result == "2015"

    def test_unparseable_value_passes_through_for_wrangler(self):
        assert apply("edtf_date", "Sometime 2015") == "Sometime 2015"

    def test_empty_value_falls_back_to_named_columns(self):
        result = apply(
            "edtf_date", "", row={"start_date": "2012-11-17"},
            args={"fallback_columns": ["start_date"]},
        )
        assert result == "2012-11-17"

    def test_fallback_scans_columns_in_order_skipping_empties(self):
        result = apply(
            "edtf_date", "", row={"start_date": "  ", "end_date": "2012-11-17"},
            args={"fallback_columns": ["start_date", "end_date"]},
        )
        assert result == "2012-11-17"

    def test_non_empty_value_ignores_fallback_columns(self):
        result = apply(
            "edtf_date", "2015-04-15", row={"start_date": "2012-11-17"},
            args={"fallback_columns": ["start_date"]},
        )
        assert result == "2015-04-15"

    def test_empty_value_with_empty_fallbacks_is_omitted(self):
        result = apply(
            "edtf_date", "", row={"start_date": ""}, args={"fallback_columns": ["start_date"]}
        )
        assert result is None


class TestIdentifier:
    def test_doi_url_is_normalized(self):
        assert apply(
            "identifier",
            "https://doi.org/10.1103/PhysRevE.83.011301",
            args={"scheme": "doi", "normalize": "doi"},
        ) == {"identifier": "10.1103/PhysRevE.83.011301", "scheme": "doi"}

    @pytest.mark.parametrize(
        "raw",
        ["10.1021/jp104865w", "http://dx.doi.org/10.1021/jp104865w", "doi:10.1021/jp104865w",
         "DOI: 10.1021/jp104865w"],
    )
    def test_doi_prefix_forms_normalize_identically(self, raw):
        result = apply("identifier", raw, args={"scheme": "doi", "normalize": "doi"})
        assert result == {"identifier": "10.1021/jp104865w", "scheme": "doi"}

    def test_plain_scheme_without_normalization(self):
        assert apply("identifier", "978-3-16-148410-0", args={"scheme": "isbn"}) == {
            "identifier": "978-3-16-148410-0",
            "scheme": "isbn",
        }

    def test_url_scheme_requires_a_real_url(self):
        assert apply("identifier", "Author", args={"scheme": "url"}) is None
        assert apply("identifier", "https://example.org/x", args={"scheme": "url"}) == {
            "identifier": "https://example.org/x",
            "scheme": "url",
        }

    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("http://dx.doi.org/10.17169/fqs-19.3.2661.", "10.17169/fqs-19.3.2661"),
            ("doi/10.1111/j.1527-2001.2003.tb01413.x/abstract", "10.1111/j.1527-2001.2003.tb01413.x"),
            ("https://doi.org/10.1016/ S2542-5196(21)00196-0", "10.1016/S2542-5196(21)00196-0"),
        ],
    )
    def test_doi_is_cleaned_of_punctuation_and_page_suffixes(self, raw, expected):
        result = apply("identifier", raw, args={"scheme": "doi", "normalize": "doi"})
        assert result == {"identifier": expected, "scheme": "doi"}

    @pytest.mark.parametrize(
        "raw",
        ["Unknown", "10.3390", "j.aime.2025.100161", "10.1007.s00709-017-1117-9",
         "doi:0.1016/j.appet.2017.01.013", "https://doi.org/10.1371/journal. pone.0247579"],
    )
    def test_doi_cell_without_a_readable_doi_is_omitted(self, raw):
        assert apply("identifier", raw, args={"scheme": "doi", "normalize": "doi"}) is None

    def test_pubmed_id_in_a_doi_cell_becomes_a_pubmed_link(self):
        result = apply("identifier", "PMID: 21506449", args={"scheme": "doi", "normalize": "doi"})
        assert result == {
            "identifier": "https://pubmed.ncbi.nlm.nih.gov/21506449/",
            "scheme": "url",
        }

    def test_plain_url_in_a_doi_cell_is_kept_as_a_link(self):
        result = apply(
            "identifier",
            "https://joi.pm-research.com/content/28/5/122",
            args={"scheme": "doi", "normalize": "doi"},
        )
        assert result == {
            "identifier": "https://joi.pm-research.com/content/28/5/122",
            "scheme": "url",
        }

    @pytest.mark.parametrize(
        "raw",
        [
            "https://doi.org/10.1016/j.jmps.2018.02.012",
            "http://dx.doi.org/10.1016/j.jmps.2018.02.012",
            "dx.doi.org/10.1016/j.jmps.2018.02.012",
            "doi.org/10.1016/j.jmps.2018.02.012",
            "DOI: 10.1016/j.jmps.2018.02.012",
        ],
    )
    def test_link_cell_holding_a_doi_reference_yields_a_doi_identifier(self, raw):
        result = apply("identifier", raw, args={"scheme": "url", "doi_references": True})
        assert result == {"identifier": "10.1016/j.jmps.2018.02.012", "scheme": "doi"}

    def test_landing_page_link_stays_a_url_even_when_dois_are_recognised(self):
        raw = "http://onlinelibrary.wiley.com/doi/10.1002/qua.560560711/abstract"
        result = apply("identifier", raw, args={"scheme": "url", "doi_references": True})
        assert result == {"identifier": raw, "scheme": "url"}

    def test_resolver_link_stays_a_url_unless_doi_references_is_set(self):
        raw = "https://doi.org/10.1016/j.jmps.2018.02.012"
        assert apply("identifier", raw, args={"scheme": "url"}) == {
            "identifier": raw,
            "scheme": "url",
        }

    @pytest.mark.parametrize(
        "raw, expected",
        [
            (
                "http://pennsci.org/JPAS-88-1.2.pdf https://www.jstor.org/stable/10.5325/x",
                "http://pennsci.org/JPAS-88-1.2.pdf",
            ),
            (
                "https://www.proquest.com/redirect; https://substance.org/issue/substance-166/",
                "https://www.proquest.com/redirect",
            ),
            (
                "http://www.jstor.org/stable/1 or http://www.jstor.org/stable/pdf/1.pdf",
                "http://www.jstor.org/stable/1",
            ),
            (
                "On-line early view available at: http://onlinelibrary.wiley.com/journal/1",
                "http://onlinelibrary.wiley.com/journal/1",
            ),
            (
                '< a href="http://link.aps.org/doi/10.1103/PhysRevD.83.052007">http://link.aps.org/x',
                "http://link.aps.org/doi/10.1103/PhysRevD.83.052007",
            ),
            (
                "\ufeff\ufeffhttps://iopscience.iop.org/article/10.3847/0004-637X/830/2/55/meta",
                "https://iopscience.iop.org/article/10.3847/0004-637X/830/2/55/meta",
            ),
            ("ttps://www.routledge.com/p/book/9780367632373", "https://www.routledge.com/p/book/9780367632373"),
            ("www.pnas.org/cgi/doi/10.1073/pnas.1919764117", "http://www.pnas.org/cgi/doi/10.1073/pnas.1919764117"),
            ("https://example.org/x", "https://example.org/x"),
        ],
    )
    def test_find_url_recovers_the_first_link_from_a_messy_cell(self, raw, expected):
        result = apply("identifier", raw, args={"scheme": "url", "find_url": True})
        assert result == {"identifier": expected, "scheme": "url"}

    @pytest.mark.parametrize(
        "raw",
        ["No online access", "Link to full text", "Bulletin of Mathematical Biology",
         "file:///Users/jrv010/Downloads/Paper.pdf", "IEEE Xplore - Abstract Page"],
    )
    def test_find_url_omits_cells_with_no_web_link(self, raw):
        assert apply("identifier", raw, args={"scheme": "url", "find_url": True}) is None

    def test_broken_resolver_link_is_omitted_rather_than_truncated(self):
        args = {"scheme": "url", "doi_references": True, "find_url": True}
        assert apply("identifier", "https://doi.org/10.1371/journal. pcbi.1011847", args=args) is None
        assert apply("identifier", "dx.doi.org/0.1093/oxfordhb/9780195396706.013.0020", args=args) is None

    def test_split_arg_takes_first_segment(self):
        # Bepress ISBN cells like "9781684480166; eISBN; PDF"
        assert apply(
            "identifier", "9781684480166; eISBN; PDF", args={"scheme": "isbn", "split": ";"}
        ) == {"identifier": "9781684480166", "scheme": "isbn"}


def isbn_identifiers(raw, **extra):
    """The ISBNs the cell yields as identifiers, in the order recorded."""
    result = apply("identifier", raw, args={"scheme": "isbn", **extra})
    entries = [] if result is None else result if isinstance(result, list) else [result]
    assert all(entry["scheme"] == "isbn" for entry in entries)
    return [entry["identifier"] for entry in entries]


class TestIsbnIdentifier:
    """A cell mapped to the isbn scheme is read for the ISBNs written in it:
    KC Works refuses a record carrying anything else under that scheme."""

    def test_each_of_several_isbns_is_its_own_identifier(self):
        assert isbn_identifiers("9780814212851 ; 9780814252161 ; 9780814275184") == [
            "9780814212851", "9780814252161", "9780814275184",
        ]

    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("13: 978-9004748293", "978-9004748293"),
            ("ISBN-13: 978-84-697-0762-3", "978-84-697-0762-3"),
            ("ISBN 10: 0826437524", "0826437524"),
            ("13\t978-0300135510", "978-0300135510"),
            ("ISBN 080442957X", "080442957X"),
            ("\u200d9780841296893", "9780841296893"),
            ("978-9949-19-623-4.", "978-9949-19-623-4"),
            ("9781501358715 (print)", "9781501358715"),
        ],
    )
    def test_a_label_or_stray_character_around_the_isbn_is_dropped(self, raw, expected):
        assert isbn_identifiers(raw) == [expected]

    def test_an_isbn_written_with_spaces_is_one_isbn(self):
        assert isbn_identifiers("978 1 85196 284 6") == ["978 1 85196 284 6"]

    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("978\u20110\u2011415\u201169423\u20110", "978-0-415-69423-0"),  # non-breaking hyphens
            ("978\u20130\u2013415\u201369423\u20130", "978-0-415-69423-0"),  # en dashes
            ("978\u00a00\u00a0415\u00a069423\u00a00", "978 0 415 69423 0"),  # no-break spaces
            ("080442957x", "080442957X"),
        ],
    )
    def test_an_isbn_is_recorded_in_the_characters_kc_works_reads(self, raw, expected):
        assert isbn_identifiers(raw) == [expected]

    def test_isbns_separated_only_by_spaces_are_told_apart(self):
        assert isbn_identifiers("0761949623 9780761949626 0761949631 9780761949633") == [
            "0761949623", "9780761949626", "0761949631", "9780761949633",
        ]

    @pytest.mark.parametrize("raw", ["978-684-480003-7", "978 684 480003 7"])
    def test_the_tail_of_an_isbn_is_not_read_as_a_second_isbn(self, raw):
        # 6844800037 happens to be a valid ISBN-10 in its own right
        assert isbn_identifiers(raw) == [raw]

    def test_the_tail_of_a_number_that_fails_its_check_digit_is_not_an_isbn(self):
        assert isbn_identifiers("979-684-480003-7") == []

    def test_an_isbn_written_twice_is_recorded_once(self):
        assert isbn_identifiers("9780367231705; 978-0-367-23170-5") == ["9780367231705"]

    def test_only_the_valid_isbns_of_a_cell_are_recorded(self):
        assert isbn_identifiers("9780814212851 ; 978956396075") == ["9780814212851"]

    @pytest.mark.parametrize(
        "raw",
        ["ASIN: \u200e B07YX45DT9", "ASIN: B07YX45DT9", "978956396075", "9788449269126",
         "forthcoming"],
    )
    def test_a_cell_with_no_valid_isbn_is_omitted(self, raw):
        assert apply("identifier", raw, args={"scheme": "isbn"}) is None

    def test_a_split_still_narrows_the_cell_to_its_first_segment(self):
        assert isbn_identifiers(
            "9781501358715 (print); 9781501358692 (epub)", split=";"
        ) == ["9781501358715"]


class TestLinkExportedWithEscapedAmpersands:
    LINK = "https://example.org/view?id=7&amp;part=2"

    def test_the_ampersands_are_read_as_written_when_asked(self):
        found = apply("identifier", self.LINK, args={"scheme": "url", "unescape": True})
        assert found == {"identifier": "https://example.org/view?id=7&part=2", "scheme": "url"}

    def test_a_doi_link_is_still_read_as_a_doi(self):
        found = apply(
            "identifier", "https://doi.org/10.1000/a&amp;b",
            args={"scheme": "url", "unescape": True, "doi_references": True},
        )
        assert found == {"identifier": "10.1000/a&b", "scheme": "doi"}

    def test_the_link_is_left_as_written_unless_asked(self):
        found = apply("identifier", self.LINK, args={"scheme": "url"})
        assert found == {"identifier": self.LINK, "scheme": "url"}


class TestSplit:
    def test_splits_and_strips_and_drops_empties(self):
        assert apply("split", "alpha, beta,, gamma ", args={"sep": ","}) == [
            "alpha",
            "beta",
            "gamma",
        ]

    def test_rejoins_when_join_given(self):
        assert apply("split", "a;b; c", args={"sep": ";", "join": ", "}) == "a, b, c"


class TestStripHtml:
    def test_removes_tags_and_unescapes_entities(self):
        assert (
            apply("strip_html", "<p>Hello <b>world</b> &amp; more</p>") == "Hello world & more"
        )

    def test_collapses_whitespace(self):
        assert apply("strip_html", "one\r\n  two\tthree") == "one two three"

    def test_plain_text_unchanged(self):
        assert apply("strip_html", "no markup here") == "no markup here"


class TestUrl:
    def test_valid_url_passes(self):
        assert apply("url", " https://example.org/x ") == "https://example.org/x"

    def test_non_url_is_omitted(self):
        assert apply("url", "not a url") is None


class TestEmbargo:
    def test_future_embargo_is_active(self):
        assert apply("embargo", "2029-01-01", args={"as_of": "2026-07-28"}) == {
            "embargo": {"active": True, "until": "2029-01-01"}
        }

    def test_past_embargo_is_omitted(self):
        assert apply("embargo", "2012-01-25", args={"as_of": "2026-07-28"}) is None

    def test_epoch_placeholder_is_omitted(self):
        assert apply("embargo", "1970-01-01", args={"as_of": "2026-07-28"}) is None


class TestEmbargoThatHasRunOut:
    ARGS = MappingProxyType({"as_of": "2026-07-28", "expired": "inactive"})

    def test_it_is_carried_as_lifted_with_the_record_and_its_files_open(self):
        assert apply("embargo", "2019-05-01", args=dict(self.ARGS)) == {
            "record": "public", "files": "public",
            "embargo": {"active": False, "until": "2019-05-01"},
        }

    def test_one_that_ends_on_the_day_of_conversion_has_run_out(self):
        result = apply("embargo", "2026-07-28", args=dict(self.ARGS))
        assert result["embargo"] == {"active": False, "until": "2026-07-28"}

    def test_a_time_of_day_in_the_cell_is_left_out_of_the_date(self):
        result = apply("embargo", "2019-05-01 00:00:00", args=dict(self.ARGS))
        assert result["embargo"]["until"] == "2019-05-01"

    def test_one_still_running_stays_active(self):
        result = apply("embargo", "2029-01-01", args=dict(self.ARGS))
        assert result == {"embargo": {"active": True, "until": "2029-01-01"}}


class TestEmbargoDateThatIsTheDayOfDeposit:
    """Digital Commons fills the embargo date in with the day of deposit on a
    work that was never embargoed."""

    ARGS = MappingProxyType(
        {"as_of": "2026-07-28", "expired": "inactive", "deposit_column": "submission_date"}
    )

    def embargo(self, value, deposited):
        return apply("embargo", value, row={"submission_date": deposited}, args=dict(self.ARGS))

    def test_a_date_that_is_the_day_of_deposit_is_no_embargo(self):
        assert self.embargo("2019-05-01", "2019-05-01 14:02:11") is None

    def test_a_date_before_the_day_of_deposit_is_no_embargo(self):
        assert self.embargo("1970-01-01", "2019-05-01 14:02:11") is None

    def test_a_date_after_the_day_of_deposit_is_an_embargo(self):
        assert self.embargo("2019-11-01", "2019-05-01 14:02:11") == {
            "record": "public", "files": "public",
            "embargo": {"active": False, "until": "2019-11-01"},
        }

    def test_a_row_with_no_day_of_deposit_is_judged_on_its_date_alone(self):
        assert self.embargo("2019-11-01", "")["embargo"]["active"] is False

    def test_a_running_embargo_is_kept_whenever_the_work_was_deposited(self):
        assert self.embargo("2029-01-01", "2019-05-01 14:02:11") == {
            "embargo": {"active": True, "until": "2029-01-01"}
        }


class TestRunningEmbargoHoldsBackTheFullText:
    ARGS = MappingProxyType({"as_of": "2026-07-28", "fulltext_column": "has_fulltext"})

    def embargo(self, value, has_fulltext):
        return apply("embargo", value, row={"has_fulltext": has_fulltext}, args=dict(self.ARGS))

    def test_the_files_of_a_record_with_full_text_are_restricted(self):
        assert self.embargo("2029-01-01", "TRUE") == {
            "record": "public", "files": "restricted",
            "embargo": {"active": True, "until": "2029-01-01"},
        }

    def test_the_full_text_flag_is_read_whatever_its_case(self):
        assert self.embargo("2029-01-01", "true")["files"] == "restricted"

    def test_a_record_with_no_full_text_has_nothing_to_embargo(self):
        assert self.embargo("2029-01-01", "FALSE") is None

    def test_an_empty_full_text_flag_means_no_full_text(self):
        assert self.embargo("2029-01-01", "") is None

    def test_an_embargo_that_has_run_out_is_still_omitted_unless_asked_for(self):
        assert self.embargo("2019-05-01", "TRUE") is None


class TestLanguageList:
    def test_single_code(self):
        assert apply("language_list", "eng") == [{"id": "eng"}]

    def test_multiple_codes(self):
        assert apply("language_list", "eng, spa") == [{"id": "eng"}, {"id": "spa"}]

    def test_codes_are_lowercased(self):
        assert apply("language_list", "ENG") == [{"id": "eng"}]


class TestAdditionalDescription:
    def test_wraps_cleaned_text_in_invenio_structure(self):
        assert apply("additional_description", "<p>Co-Author: Jane Doe</p>") == [
            {"description": "Co-Author: Jane Doe", "type": {"id": "other"}}
        ]

    def test_type_is_configurable(self):
        result = apply("additional_description", "Methods notes", args={"type": "methods"})
        assert result == [{"description": "Methods notes", "type": {"id": "methods"}}]


class TestConstantIfPresent:
    def test_returns_fixed_value_when_source_has_data(self):
        result = apply(
            "constant_if_present", "© 2019 Someone. All rights reserved.",
            args={"value": [{"id": "arr"}]},
        )
        assert result == [{"id": "arr"}]

    def test_each_call_returns_an_independent_copy(self):
        args = {"value": [{"id": "arr"}]}
        first = apply("constant_if_present", "text", args=args)
        second = apply("constant_if_present", "other", args=args)
        first[0]["id"] = "mutated"
        assert second == [{"id": "arr"}]


class TestRelatedIdentifier:
    def test_url_becomes_related_identifier_entry(self):
        result = apply(
            "related_identifier", "https://press.example.org/book/9781",
            args={"scheme": "url", "relation": "isdescribedby"},
        )
        assert result == [
            {
                "identifier": "https://press.example.org/book/9781",
                "scheme": "url",
                "relation_type": {"id": "isdescribedby"},
            }
        ]

    def test_non_url_is_omitted_when_scheme_is_url(self):
        assert apply(
            "related_identifier", "07/14/2023", args={"scheme": "url", "relation": "isdescribedby"}
        ) is None


class TestALinkWithATitleTypedIntoIt:
    """A purchase link may have the book's title typed into it, spaces and
    all, where the bookseller's site wants a slug. Such a link opens nothing;
    the same address without that part does."""

    ARGS = MappingProxyType(
        {"scheme": "url", "relation": "isdescribedby", "drop_spaced_parts": True}
    )

    def identifier(self, value, args=ARGS):
        entries = apply("related_identifier", value, args=args)
        return entries and [entry["identifier"] for entry in entries]

    def test_the_part_that_holds_spaces_is_left_out(self):
        link = "https://press.example.org/imprint/A Title : and its Subtitle/9781234567897"
        assert self.identifier(link) == ["https://press.example.org/imprint/9781234567897"]

    def test_a_link_with_no_spaces_is_kept_as_it_is(self):
        link = "https://press.example.org/imprint/a-title/9781234567897?format=paper"
        assert self.identifier(link) == [link]

    def test_the_link_is_dropped_as_before_where_the_profile_does_not_ask(self):
        link = "https://press.example.org/imprint/A Title/9781234567897"
        assert self.identifier(link, {"scheme": "url", "relation": "isdescribedby"}) is None

    def test_a_link_that_ends_in_the_spaced_part_is_not_a_link_to_the_work(self):
        assert self.identifier("https://press.example.org/imprint/A Title") is None

    def test_spaces_after_the_question_mark_are_not_repaired(self):
        link = "https://press.example.org/search?keyword=A Title and a pasted sentence"
        assert self.identifier(link) is None

    def test_text_that_is_not_a_link_is_still_omitted(self):
        assert self.identifier("A Bookshop") is None
        assert self.identifier("press.example.org/imprint/A Title/9781234567897") is None


class TestPrefixedTag:
    def test_value_becomes_namespaced_tag(self):
        assert apply("prefixed_tag", "text; 226 pages", args={"prefix": "bu_type"}) == [
            "bu_type: text; 226 pages"
        ]


class TestAuthorInstitution:
    def test_takes_first_nonempty_author_institution(self):
        row = {
            "author1_institution": "",
            "author2_institution": "Bucknell University",
            "author3_institution": "Elsewhere",
        }
        result = apply(
            "author_institution", "anything", row=row, args={"prefix": "author", "max": 5}
        )
        assert result == "Bucknell University"

    def test_default_when_no_author_has_institution(self):
        result = apply(
            "author_institution", "x", row={},
            args={"prefix": "author", "max": 5, "default": "Bucknell University"},
        )
        assert result == "Bucknell University"

    def test_no_default_and_no_institution_is_omitted(self):
        assert apply(
            "author_institution", "x", row={}, args={"prefix": "author", "max": 5}
        ) is None

    def test_runs_even_when_its_own_source_cell_is_empty(self):
        # author1_institution may be blank while author2 carries the university
        row = {"author1_institution": "", "author2_institution": "Bucknell University"}
        result = apply(
            "author_institution", "", row=row, args={"prefix": "author", "max": 5}
        )
        assert result == "Bucknell University"

    def test_default_applies_when_source_cell_is_empty(self):
        result = apply(
            "author_institution", "", row={},
            args={"prefix": "author", "max": 5, "default": "Bucknell University"},
        )
        assert result == "Bucknell University"


class TestSplitAlsoColumns:
    def test_sibling_column_values_are_merged(self):
        result = apply(
            "split", "History; Sociology",
            row={"concentration": "Literary Studies"},
            args={"sep": ";", "join": ", ", "also_columns": ["concentration"]},
        )
        assert result == "History, Sociology, Literary Studies"

    def test_empty_sibling_is_ignored(self):
        result = apply(
            "split", "History",
            row={"concentration": ""},
            args={"sep": ";", "also_columns": ["concentration"]},
        )
        assert result == ["History"]


class TestLicenseUrl:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("http://creativecommons.org/licenses/by-nc/4.0/", "cc-by-nc-4.0"),
            ("https://creativecommons.org/licenses/by/3.0/", "cc-by-3.0"),
            ("http://creativecommons.org/licenses/by-nc-nd/4.0/", "cc-by-nc-nd-4.0"),
            ("https://creativecommons.org/publicdomain/zero/1.0/", "cc0-1.0"),
        ],
    )
    def test_cc_urls_map_to_rights_ids(self, raw, expected):
        assert apply("license_url", raw) == [{"id": expected}]

    def test_unknown_url_is_omitted(self):
        assert apply("license_url", "https://example.org/my-license") is None


ABSTRACT_IN_THE_WRONG_COLUMN = (
    "Animals learn to prefer and increase consumption of flavors paired with postingestive "
    "nutrient sensing. Analogous effects have been difficult to observe in human studies. "
    "One possibility is experience with the modern, processed diet impairs learning."
)
ISSUE_BLURB = (
    "The second issue of Latin American Literature highlights the Caribbean and queer "
    "literature from across Latin America, featuring dossiers of two writers."
)


class TestRightsStatement:
    @pytest.mark.parametrize(
        "statement",
        [
            "Open Access",
            "© ASCE",
            "Copyright © 2010 American Physical Society",
            "Copyright 2012, Anna Kell",
            "(c) 2019 The Authors",
            "This article © 2012 Massachusetts Institute of Technology",
            ("If you would like to request permissions directly from Taylor & Francis, please "
            "email your request directly to permissionrequest@tandf.co.uk."),
            ("This is an open access article under the CC BY license "
            "(http://creativecommons.org/licenses/by/4.0/)."),
            'This is the "Submitted Version".',
            "The final publication is available at www.springerlink.com",
            ("First published in Mathematics of Computation in Vol. 81, No. 280, Oct. 2012, "
            "published by the American Mathematical Society."),
            ("This is an Accepted Manuscript of an article published by Taylor & Francis in "
            "Regional Studies on September 2022, available at: 10.1080/00343404.2022.2108543 ."),
            ("This pre-print represents the version of the article initially submitted to the "
            "publisher, before peer review or other editorial processes."),
            "The publisher does not allow for Open Access availability of the published article.",
            "Published in Politics & Gender, 2023 All rights reserved",
        ],
    )
    def test_rights_and_version_statements_are_kept(self, statement):
        assert apply("rights_statement", statement) == statement

    @pytest.mark.parametrize(
        "junk",
        [
            "Unsure",
            "Teaching Children Mathematics",
            ABSTRACT_IN_THE_WRONG_COLUMN,
            ISSUE_BLURB,
            "We compare (a) sweet, (b) salty and (c) bitter flavours across three cohorts.",
        ],
    )
    def test_text_that_is_not_a_rights_statement_is_omitted(self, junk):
        assert apply("rights_statement", junk) is None

    def test_a_long_passage_needs_more_than_a_passing_word_to_count(self):
        # an abstract that merely mentions a "published" study is still an abstract
        passage = (
            "Previously published studies disagree on this point. " * 9
            + "We therefore measured the effect directly in three cohorts."
        )
        assert apply("rights_statement", passage) is None

    def test_html_is_removed_from_a_kept_statement(self):
        assert apply("rights_statement", "<p>Copyright &copy; 2010 <b>APS</b></p>") == (
            "Copyright © 2010 APS"
        )


class TestMisplacedDescription:
    ARGS = {"unless_columns": ["abstract"]}  # noqa: RUF012

    def test_prose_in_a_rights_column_is_rescued_when_there_is_no_abstract(self):
        result = apply(
            "misplaced_description", ABSTRACT_IN_THE_WRONG_COLUMN,
            row={"abstract": ""}, args=dict(self.ARGS),
        )
        assert result == ABSTRACT_IN_THE_WRONG_COLUMN

    def test_the_real_abstract_is_never_displaced(self):
        result = apply(
            "misplaced_description", ABSTRACT_IN_THE_WRONG_COLUMN,
            row={"abstract": "The actual abstract."}, args=dict(self.ARGS),
        )
        assert result is None

    @pytest.mark.parametrize(
        "statement", ["Open Access", "Copyright © 2010 American Physical Society"]
    )
    def test_a_rights_statement_is_not_a_description(self, statement):
        assert apply("misplaced_description", statement, row={"abstract": ""},
                     args=dict(self.ARGS)) is None

    @pytest.mark.parametrize("remark", ["Unsure", "Teaching Children Mathematics"])
    def test_a_stray_remark_is_not_a_description(self, remark):
        assert apply("misplaced_description", remark, row={"abstract": ""},
                     args=dict(self.ARGS)) is None

    def test_the_length_that_counts_as_prose_is_adjustable(self):
        args = {"unless_columns": ["abstract"], "min_length": 10}
        assert apply("misplaced_description", "A short remark.", row={}, args=args) == (
            "A short remark."
        )

    def test_html_is_removed(self):
        result = apply("misplaced_description", f"<p>{ISSUE_BLURB}</p>", row={}, args={})
        assert result == ISSUE_BLURB


class TestPlainText:
    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("Characterizations of A<sub>2</sub> Matrix Power Weights",
             "Characterizations of A2 Matrix Power Weights"),
            ("Measuring H<sub>2</sub>S<sub>(g)</sub> Concentrations",
             "Measuring H2S(g) Concentrations"),
            ("pathogen in Nearctic <em>Myotis lucifugus</em> and Palearctic bats",
             "pathogen in Nearctic Myotis lucifugus and Palearctic bats"),
            ("<em>Baptisia australis</em> var. <em>australis</em> in Pennsylvania",
             "Baptisia australis var. australis in Pennsylvania"),
            ("Visions of Egypt in Midrash:  Pharaoh’s Birthday", "Visions of Egypt in Midrash: Pharaoh’s Birthday"),
            ("Intelligent Souls?  : Feminist Orientalism", "Intelligent Souls? : Feminist Orientalism"),
            ("<p>Part one</p><p>Part two</p>", "Part one Part two"),
            ("First line<br/>second line", "First line second line"),
            ("Research &amp; Practice", "Research & Practice"),
            ("  padded \n title ", "padded title"),
        ],
    )
    def test_markup_and_stray_whitespace_are_removed(self, raw, expected):
        assert apply("plain_text", raw) == expected

    @pytest.mark.parametrize(
        "title",
        ["Genetic Diversity & Connectivity of a Rare Species", "When a < b and b > c", "Plain"],
    )
    def test_ordinary_titles_are_untouched(self, title):
        assert apply("plain_text", title) == title

    def test_nothing_but_markup_is_omitted(self):
        assert apply("plain_text", "<p> </p>") is None


class TestSplitOnSeveralSeparators:
    def test_a_list_of_separators_splits_on_any_of_them(self):
        args = {"sep": [",", ";"]}
        assert apply("split", "aluminum alloys; cold spray; corrosion", args=args) == [
            "aluminum alloys", "cold spray", "corrosion",
        ]
        assert apply("split", "birds, development; estradiol", args=args) == [
            "birds", "development", "estradiol",
        ]

    def test_a_single_separator_still_works(self):
        assert apply("split", "a; b, c", args={"sep": ","}) == ["a; b", "c"]

    def test_several_separators_can_be_rejoined(self):
        assert apply("split", "a; b,c", args={"sep": [",", ";"], "join": ", "}) == "a, b, c"


class TestSplitKeepsTheNamesOfAList:
    """Digital Commons joins a work's disciplines with a comma and a space, and
    some discipline names hold commas of their own."""

    ARGS = MappingProxyType({"sep": ", ", "keep": "dc-disciplines"})

    def split(self, cell, row=None, **more):
        return apply("split", cell, row=row, args={**self.ARGS, **more})

    def test_a_name_holding_the_separator_is_one_item(self):
        cell = "Arts and Humanities, Race, Ethnicity and Post-Colonial Studies, History"
        assert self.split(cell) == [
            "Arts and Humanities", "Race, Ethnicity and Post-Colonial Studies", "History",
        ]

    def test_a_cell_that_is_one_such_name_is_one_item(self):
        assert self.split("Oil, Gas, and Energy") == ["Oil, Gas, and Energy"]

    def test_such_names_side_by_side_are_an_item_each(self):
        cell = (
            "Feminist, Gender, and Sexuality Studies, "
            "Lesbian, Gay, Bisexual, and Transgender Studies"
        )
        assert self.split(cell) == [
            "Feminist, Gender, and Sexuality Studies",
            "Lesbian, Gay, Bisexual, and Transgender Studies",
        ]

    def test_the_longer_of_two_names_that_begin_alike_is_taken(self):
        cell = "Literature in English, North America, Ethnic and Cultural Minority, History"
        assert self.split(cell) == [
            "Literature in English, North America, Ethnic and Cultural Minority", "History",
        ]

    def test_the_shorter_is_taken_where_the_longer_is_not_what_the_cell_holds(self):
        assert self.split("Literature in English, North America, History") == [
            "Literature in English, North America", "History",
        ]
        cell = "Literature in English, North America, Ethnic and Cultural Minority Rights"
        assert self.split(cell) == [
            "Literature in English, North America", "Ethnic and Cultural Minority Rights",
        ]

    def test_a_name_is_not_found_at_the_end_of_a_longer_item(self):
        assert self.split("Critical Race, Ethnicity and Post-Colonial Studies") == [
            "Critical Race", "Ethnicity and Post-Colonial Studies",
        ]

    def test_a_name_is_not_found_at_the_start_of_a_longer_item(self):
        assert self.split("Race, Ethnicity and Post-Colonial Studies Quarterly, History") == [
            "Race", "Ethnicity and Post-Colonial Studies Quarterly", "History",
        ]

    def test_a_value_that_is_not_on_the_list_is_an_item_of_its_own(self):
        assert self.split("Oil, Gas, and Energy, Underwater Basket Weaving, History") == [
            "Oil, Gas, and Energy", "Underwater Basket Weaving", "History",
        ]

    def test_a_name_is_known_whatever_its_case_and_keeps_the_cells_spelling(self):
        assert self.split("History, oil, gas, and energy, OIL, GAS, AND ENERGY") == [
            "History", "oil, gas, and energy", "OIL, GAS, AND ENERGY",
        ]

    def test_space_around_a_name_is_disregarded(self):
        assert self.split(" History,  Oil, Gas, and Energy , Law ") == [
            "History", "Oil, Gas, and Energy", "Law",
        ]

    def test_a_name_is_known_with_more_space_between_its_words(self):
        assert self.split("History, Oil,  Gas,\nand Energy, Law") == [
            "History", "Oil,  Gas,\nand Energy", "Law",
        ]

    def test_empty_items_are_still_dropped(self):
        assert self.split(", Oil, Gas, and Energy, , History") == [
            "Oil, Gas, and Energy", "History",
        ]

    def test_the_whole_names_are_what_is_rejoined(self):
        assert self.split("History, Oil, Gas, and Energy", join="; ") == (
            "History; Oil, Gas, and Energy"
        )

    def test_names_are_kept_whole_in_the_sibling_columns_too(self):
        row = {"more": "Oil, Gas, and Energy, Law"}
        assert self.split("History", row=row, also_columns=["more"]) == [
            "History", "Oil, Gas, and Energy", "Law",
        ]

    def test_names_are_kept_whole_under_any_of_several_separators(self):
        cell = "History; Oil, Gas, and Energy, Law; Feminist, Gender, and Sexuality Studies"
        assert self.split(cell, sep=[", ", "; "]) == [
            "History", "Oil, Gas, and Energy", "Law", "Feminist, Gender, and Sexuality Studies",
        ]

    def test_a_separator_without_its_space_keeps_them_whole_as_well(self):
        assert self.split("History,Oil, Gas, and Energy,Law", sep=",") == [
            "History", "Oil, Gas, and Energy", "Law",
        ]

    def test_a_list_that_does_not_exist_is_refused_by_name(self):
        with pytest.raises(ValueError, match="no-such-list"):
            apply("split", "History, Law", args={"sep": ", ", "keep": "no-such-list"})



class TestUnproxiedLinks:
    ARGS = {"scheme": "url", "unproxy": ["ezproxy.bucknell.edu"]}  # noqa: RUF012

    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("http://www.jstor.org.ezproxy.bucknell.edu/stable/10.5406/x", "http://www.jstor.org/stable/10.5406/x"),
            ("http://muse.jhu.edu.ezproxy.bucknell.edu/journals/a.html", "http://muse.jhu.edu/journals/a.html"),
            ("https://www-ams-org.ezproxy.bucknell.edu/journals/x", "https://www.ams.org/journals/x"),
            ("https://www.jstor.org/stable/1", "https://www.jstor.org/stable/1"),
            ("https://example.org/?u=http://x.ezproxy.bucknell.edu/", "https://example.org/?u=http://x.ezproxy.bucknell.edu/"),
        ],
    )
    def test_library_proxy_is_removed_from_the_link(self, raw, expected):
        assert apply("identifier", raw, args=dict(self.ARGS)) == {
            "identifier": expected, "scheme": "url",
        }

    def test_links_are_left_proxied_unless_asked(self):
        raw = "http://www.jstor.org.ezproxy.bucknell.edu/stable/1"
        assert apply("identifier", raw, args={"scheme": "url"})["identifier"] == raw


class TestDoiMention:
    @pytest.mark.parametrize(
        "cell, doi",
        [
            ("Online First: doi:10.1177/1468087411424376", "10.1177/1468087411424376"),
            ("DOI 10.1007/s10237-012-0461-0", "10.1007/s10237-012-0461-0"),
            ("https://doi.org/10.1038/s41551-018-0334-7", "10.1038/s41551-018-0334-7"),
        ],
    )
    def test_a_doi_written_into_another_cell_is_picked_up(self, cell, doi):
        assert apply("doi_mention", cell) == {"identifier": doi, "scheme": "doi"}

    @pytest.mark.parametrize("cell", ["12", "Special Issue 3", "Online", "10.5", "2010/11"])
    def test_ordinary_cells_are_passed_over(self, cell):
        assert apply("doi_mention", cell) is None


class TestFallbackPublisher:
    def test_a_fallback_is_used_when_nothing_identifies_the_publisher(self):
        assert apply("publisher", "", args={"fallback": "Example Repository"}) == (
            "Example Repository"
        )

    def test_a_publisher_given_or_inferred_beats_the_fallback(self):
        args = {"fallback": "Example Repository", "doi_columns": ["doi"]}
        assert apply("publisher", "Given Press", args=args) == "Given Press"
        assert apply("publisher", "", row={"doi": "10.1016/j.x.2018.02.012"}, args=args) == (
            "Elsevier"
        )

    def test_without_a_fallback_an_unknown_publisher_stays_empty(self):
        assert apply("publisher", "") is None


class TestNameList:
    def test_each_name_is_a_contributor_with_the_given_role(self):
        assert apply("name_list", "Hugh MacDougall and Ada Lovelace", args={"role": "editor"}) == [
            {
                "person_or_org": {
                    "type": "personal", "name": "MacDougall, Hugh",
                    "given_name": "Hugh", "family_name": "MacDougall",
                },
                "role": {"id": "editor"},
            },
            {
                "person_or_org": {
                    "type": "personal", "name": "Lovelace, Ada",
                    "given_name": "Ada", "family_name": "Lovelace",
                },
                "role": {"id": "editor"},
            },
        ]

    def test_a_cell_naming_nobody_is_omitted(self):
        assert apply("name_list", "et al.", args={"role": "editor"}) is None
        assert apply("name_list", "", args={"role": "editor"}) is None


class TestIsbn:
    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("9780295744292", "9780295744292"),
            ("978-0-415-69423-0", "978-0-415-69423-0"),
            ("0826437524", "0826437524"),
            ("080442957X", "080442957X"),
            ("13: 978-84-697-0762-3", "978-84-697-0762-3"),
            ("13\t978-0300135510", "978-0300135510"),
            ("‍9780841296893", "9780841296893"),
            ("978-9949-19-623-4.", "978-9949-19-623-4"),
            ("9781138335974 pub: 2019-12-09", "9781138335974"),
            ("9781684480760; eISBN; PDF", "9781684480760"),
        ],
    )
    def test_the_isbn_is_read_out_of_the_cell(self, raw, expected):
        assert apply("isbn", raw) == expected

    def test_the_first_of_several_is_used(self):
        assert apply("isbn", "9781501358715 (print); 9781501358692 (epub)") == "9781501358715"

    def test_a_thirteen_digit_isbn_is_preferred_to_a_ten_digit_one(self):
        assert apply("isbn", "0826437524, 9780826437525") == "9780826437525"

    @pytest.mark.parametrize(
        "raw", ["970310495734", "9780295744293", "forthcoming", "12345", "0826437525"]
    )
    def test_a_cell_with_no_valid_isbn_is_omitted(self, raw):
        assert apply("isbn", raw) is None


class TestPageRange:
    ARGS = MappingProxyType({"last_column": "lpage"})

    def test_first_and_last_page(self):
        assert apply("page_range", "69", {"lpage": "76"}, self.ARGS) == "69-76"

    def test_roman_numerals(self):
        assert apply("page_range", "vi", {"lpage": "xvi"}, self.ARGS) == "vi-xvi"

    def test_a_first_page_alone(self):
        assert apply("page_range", "69", {"lpage": ""}, self.ARGS) == "69"
        assert apply("page_range", "69", {}, self.ARGS) == "69"

    def test_a_last_page_alone(self):
        assert apply("page_range", "", {"lpage": "819"}, self.ARGS) == "819"

    def test_the_same_page_twice_is_one_page(self):
        assert apply("page_range", "12", {"lpage": "12"}, self.ARGS) == "12"

    def test_no_pages_at_all(self):
        assert apply("page_range", "", {"lpage": " "}, self.ARGS) is None

    def test_two_ranges_given_as_lists(self):
        assert apply("page_range", "251, 346", {"lpage": "265, 347"}, self.ARGS) == (
            "251-265, 346-347"
        )

    @pytest.mark.parametrize("junk", ["https://example.org/p/12", "see the note", "x" * 40])
    def test_a_cell_that_is_not_a_page_is_left_out(self, junk):
        assert apply("page_range", junk, {"lpage": "76"}, self.ARGS) == "76"
        assert apply("page_range", "69", {"lpage": junk}, self.ARGS) == "69"
        assert apply("page_range", junk, {"lpage": junk}, self.ARGS) is None


class TestBookSeries:
    ARGS = MappingProxyType({"volume_column": "volnum"})

    def test_a_series_with_a_number(self):
        assert apply(
            "book_series", "Papers from the Cooper Seminar", {"volnum": "17"}, self.ARGS
        ) == [{"series_title": "Papers from the Cooper Seminar", "series_volume": "17"}]

    def test_a_series_without_a_number(self):
        assert apply("book_series", "New Middle Ages", {"volnum": ""}, self.ARGS) == [
            {"series_title": "New Middle Ages"}
        ]
        assert apply("book_series", "New Middle Ages", {}, {}) == [
            {"series_title": "New Middle Ages"}
        ]

    @pytest.mark.parametrize(
        "raw, title, number",
        [
            ("Serie ACP ; v.10", "Serie ACP", "10"),
            ("Chinese Culture, v.6", "Chinese Culture", "6"),
            ("Hamburg Buddhist Studies : 13", "Hamburg Buddhist Studies", "13"),
            ("Digital Religion ; v. 4", "Digital Religion", "4"),
            ("Studies in Things, vol. 12", "Studies in Things", "12"),
            ("Studies in Things, volume 12", "Studies in Things", "12"),
            ("Handbook of Things, Volume: 2", "Handbook of Things", "2"),
        ],
    )
    def test_a_number_written_after_the_title_is_the_number_in_the_series(
        self, raw, title, number
    ):
        assert apply("book_series", raw, {"volnum": ""}, self.ARGS) == [
            {"series_title": title, "series_volume": number}
        ]

    def test_the_volume_column_wins_over_a_number_in_the_title(self):
        assert apply("book_series", "Serie ACP ; v.10", {"volnum": "11"}, self.ARGS) == [
            {"series_title": "Serie ACP", "series_volume": "11"}
        ]

    @pytest.mark.parametrize("raw", ["Class : Culture", "Sixteenth Century Essays & Studies",
                                     "Transits (Bucknell University)", "Studies of 1848"])
    def test_a_title_with_punctuation_or_a_year_is_left_whole(self, raw):
        assert apply("book_series", raw, {}, self.ARGS) == [{"series_title": raw}]

    def test_closing_punctuation_is_trimmed(self):
        assert apply("book_series", "The International Handbook,", {}, self.ARGS) == [
            {"series_title": "The International Handbook"}
        ]

    @pytest.mark.parametrize("raw", ["1", "3", " 12 "])
    def test_a_bare_number_is_not_a_series(self, raw):
        assert apply("book_series", raw, {"volnum": "25"}, self.ARGS) is None

    def test_a_volume_cell_that_is_not_a_number_is_left_out(self):
        assert apply(
            "book_series", "New Middle Ages",
            {"volnum": "Online Publication Date: Jan 2021"}, self.ARGS,
        ) == [{"series_title": "New Middle Ages"}]


class TestWorkVolume:
    ARGS = MappingProxyType({"series_column": "series_num"})

    def test_a_volume_of_a_work_in_several_volumes(self):
        assert apply("work_volume", "24", {"series_num": ""}, self.ARGS) == "24"
        assert apply("work_volume", "Volume III and Index", {}, self.ARGS) == (
            "Volume III and Index"
        )

    def test_the_number_belongs_to_the_series_when_the_row_names_one(self):
        assert apply(
            "work_volume", "17", {"series_num": "Papers from the Cooper Seminar"}, self.ARGS
        ) is None

    def test_a_bare_number_in_the_series_column_is_not_a_series(self):
        assert apply("work_volume", "25", {"series_num": "1"}, self.ARGS) == "25"

    @pytest.mark.parametrize(
        "junk", ["Online Publication Date: Jan 2021", "https://doi.org/10.1/x", "doi:10.1/x"]
    )
    def test_a_cell_that_is_not_a_volume_is_omitted(self, junk):
        assert apply("work_volume", junk, {}, self.ARGS) is None


class TestBareLink:
    @pytest.mark.parametrize("raw", ["https://example.org/a?b=1", "http://example.org/x"])
    def test_a_cell_that_is_a_link_gives_the_link(self, raw):
        assert apply("bare_link", raw) == raw

    def test_a_scheme_wraps_it_as_an_identifier(self):
        assert apply("bare_link", "https://example.org/a", args={"scheme": "url"}) == {
            "identifier": "https://example.org/a", "scheme": "url"
        }

    @pytest.mark.parametrize(
        "raw", ["Antipode", "Antipode, https://example.org/a", "see https://example.org/a",
                "example.org", "ftp://example.org/a", ""]
    )
    def test_any_other_cell_is_passed_over(self, raw):
        assert apply("bare_link", raw) is None
        assert apply("bare_link", raw, args={"scheme": "url"}) is None


class TestPlainTextUnlessLink:
    def test_a_cell_that_is_only_a_link_is_not_a_title(self):
        assert apply("plain_text", "https://example.org/a", args={"unless_link": True}) is None

    def test_a_title_that_mentions_a_link_is_kept(self):
        raw = "Critical Questions Series 3, https://tnyurl.com/yb58eyk4"
        assert apply("plain_text", raw, args={"unless_link": True}) == raw

    def test_a_link_is_kept_as_text_when_not_asked_otherwise(self):
        assert apply("plain_text", "https://example.org/a") == "https://example.org/a"


class TestAdditionalDescriptionLabel:
    def test_a_label_says_what_the_note_is(self):
        assert apply("additional_description", "<b>Albany Records</b>", args={"label": "Source"}) == [
            {"description": "Source: Albany Records", "type": {"id": "other"}}
        ]

    def test_no_label_leaves_the_note_as_it_is(self):
        assert apply("additional_description", "Albany Records") == [
            {"description": "Albany Records", "type": {"id": "other"}}
        ]


class TestAdditionalDescriptionIgnoresAFlag:
    """A cell that holds only a housekeeping word ("PUBLIC", left by a batch
    load) says nothing about the work."""

    ARGS = MappingProxyType({"ignore": ["PUBLIC"]})

    def test_a_cell_that_is_only_the_flag_is_left_out(self):
        assert apply("additional_description", "PUBLIC", args=self.ARGS) is None

    @pytest.mark.parametrize("cell", ["  PUBLIC ", "<p>PUBLIC</p>", "Public", "public"])
    def test_however_the_flag_is_written(self, cell):
        assert apply("additional_description", cell, args=self.ARGS) is None

    def test_a_note_that_only_uses_the_word_is_kept(self):
        note = "Given as a PUBLIC lecture in 2012."
        assert apply("additional_description", note, args=self.ARGS) == [
            {"description": note, "type": {"id": "other"}}
        ]

    def test_without_the_arg_the_word_is_a_note_like_any_other(self):
        assert apply("additional_description", "PUBLIC") == [
            {"description": "PUBLIC", "type": {"id": "other"}}
        ]


class TestSplitDropsItems:
    """An item the profile lists under `drop` is left out of the list: the
    name of a series typed among the keywords of each of its episodes."""

    ARGS = MappingProxyType({"sep": [",", ";"], "drop": ["The Series"]})

    def test_a_listed_item_is_left_out(self):
        assert apply("split", "The Series, protest; campus", args=self.ARGS) == [
            "protest", "campus",
        ]

    def test_it_is_left_out_whatever_its_case_and_wherever_it_stands(self):
        assert apply("split", "protest; THE SERIES ;campus", args=self.ARGS) == [
            "protest", "campus",
        ]

    def test_an_item_that_only_holds_the_words_is_kept(self):
        assert apply("split", "The Series of 1968, protest", args=self.ARGS) == [
            "The Series of 1968", "protest",
        ]

    def test_a_cell_that_holds_nothing_else_gives_nothing(self):
        assert apply("split", "The Series", args=self.ARGS) is None

    def test_a_joined_list_leaves_it_out_too(self):
        args = {"sep": ",", "join": "; ", "drop": ["The Series"]}
        assert apply("split", "The Series, protest, campus", args=args) == "protest; campus"


class TestPageCount:
    """How many pages a book has, out of a cell that describes its extent."""

    @pytest.mark.parametrize(
        "cell, pages",
        [
            ("text; 184 pages", "184"),
            ("184 pages", "184"),
            ("text; 230 p", "230"),
            ("text; 230 p.", "230"),
            ("text; 412 pp.", "412"),
            ("text; 1 page", "1"),
            ("292", "292"),
            ("text; 292", "292"),
        ],
    )
    def test_the_count_is_read_out_of_the_cell(self, cell, pages):
        assert apply("page_count", cell) == pages

    def test_a_count_of_illustrations_written_first_is_not_the_page_count(self):
        cell = "text, 6 b-w illus., 8 color illus.; 214 pages"
        assert apply("page_count", cell) == "214"

    def test_preliminary_pages_are_not_the_page_count(self):
        assert apply("page_count", "xii, 184 pages") == "184"

    @pytest.mark.parametrize("cell", ["text", "text and images", "6 b-w illus.", "2 volumes; text"])
    def test_a_cell_that_gives_no_page_count_is_left_out(self, cell):
        assert apply("page_count", cell) is None


ISSUE_ADDRESS = "https://dc.example.edu/humanities-review/vol2/iss1/4"


class TestPathNumber:
    """A number Digital Commons wrote into an item's address: the volume and
    issue of a journal it published are in no column of the export."""

    def test_the_volume_is_read_out_of_the_address(self):
        assert apply("path_number", ISSUE_ADDRESS, args={"after": "vol"}) == "2"

    def test_the_issue_is_read_out_of_the_address(self):
        assert apply("path_number", ISSUE_ADDRESS, args={"after": "iss"}) == "1"

    def test_a_number_of_several_digits_is_read_whole(self):
        address = "https://dc.example.edu/review/vol12/iss103/4"
        assert apply("path_number", address, args={"after": "iss"}) == "103"

    def test_the_last_part_of_the_address_can_hold_it(self):
        assert apply("path_number", "https://dc.example.edu/review/vol7", args={"after": "vol"}) == "7"

    @pytest.mark.parametrize(
        "address",
        [
            "https://dc.example.edu/fac_journ/364",
            "https://dc.example.edu/volumes/3",
            "https://dc.example.edu/revol2/5",
            "https://dc.example.edu/vol2a/5",
            "https://vol2.example.edu/review/5",
            "https://dc.example.edu/review/5?vol=vol2",
            "volume 2",
        ],
    )
    def test_an_address_with_no_such_part_gives_nothing(self, address):
        assert apply("path_number", address, args={"after": "vol"}) is None


PROSE = (
    "This essay examines how a playwright's theory of drama changed through the 1950s and "
    "1960s. It follows her writings on self-determination, on the artist's responsibility to "
    "the community, and on the theatre she hoped to see built."
)


class TestFallbackDescription:
    """A note that describes the work is the record's description when the
    row gives it no other."""

    ARGS = MappingProxyType({"unless_columns": ["abstract", "description"]})

    def test_prose_is_the_description_of_a_row_that_has_none(self):
        row = {"abstract": "", "description": ""}
        assert apply("fallback_description", f"<p>{PROSE}</p>", row, self.ARGS) == PROSE

    @pytest.mark.parametrize("column", ["abstract", "description"])
    def test_a_row_with_a_description_of_its_own_keeps_the_note_as_a_note(self, column):
        row = {"abstract": "", "description": "", column: "<p>What the work is about.</p>"}
        assert apply("fallback_description", PROSE, row, self.ARGS) is None

    @pytest.mark.parametrize(
        "remark",
        [
            "Co-Author: Jane Doe",
            "We do not have access to the full text version of this article.",
            "At the International Meeting of the Society, held at the University of Tartu, 2010.",
        ],
    )
    def test_a_remark_is_not_a_description(self, remark):
        assert apply("fallback_description", remark, {}, self.ARGS) is None

    def test_how_long_a_description_must_be_can_be_set(self):
        remark = "Final project for the 2018 summer research fellows programme."
        assert apply("fallback_description", remark, {}, {"min_length": 40}) == remark

    def test_a_note_on_rights_is_not_a_description(self):
        note = (
            "Author's Accepted Manuscript © 2020 Ada Lovelace, CC-BY-NC. First published in "
            "Discrete Geometry in 2020, published by the Mathematical Society. Also available "
            "from the preprint server, where the earlier versions of the paper are kept."
        )
        assert len(note) >= 200
        assert apply("fallback_description", note, {}, self.ARGS) is None

    def test_long_prose_that_happens_to_use_such_a_word_is_a_description(self):
        prose = PROSE + " " + PROSE.replace("theatre", "public domain") + " " + PROSE
        assert apply("fallback_description", prose, {}, self.ARGS) == prose

    def test_a_list_under_a_label_is_not_a_description(self):
        people = ", ".join(f"Person Number {n}, Example University" for n in range(1, 9))
        assert apply("fallback_description", f"Editors: {people}.", {}, self.ARGS) is None


class TestTimestamp:
    def test_a_date_and_time_becomes_a_utc_timestamp(self):
        assert apply("timestamp", "2018-02-27 08:26:11") == "2018-02-27T08:26:11Z"

    def test_one_already_written_with_a_t_is_kept(self):
        assert apply("timestamp", "2018-02-27T08:26:11") == "2018-02-27T08:26:11Z"
        assert apply("timestamp", "2018-02-27T08:26:11Z") == "2018-02-27T08:26:11Z"

    def test_a_date_alone_is_the_start_of_that_day(self):
        assert apply("timestamp", "2018-02-27") == "2018-02-27T00:00:00Z"

    @pytest.mark.parametrize(
        "cell", ["last spring", "2018-13-45 08:00:00", "2018-02-27 25:00:00", "27/02/2018"]
    )
    def test_anything_else_is_omitted(self, cell):
        assert apply("timestamp", cell) is None


class TestJoined:
    ARGS = MappingProxyType({"also_columns": ["department2"]})

    def test_the_cell_and_the_other_columns_are_joined(self):
        row = {"department": "English", "department2": "German Studies"}
        assert apply("joined", "English", row, dict(self.ARGS)) == "English; German Studies"

    def test_a_cell_alone_is_kept_as_it_is(self):
        assert apply("joined", "English", {"department2": " "}, dict(self.ARGS)) == "English"

    def test_the_other_column_alone_is_used(self):
        assert apply("joined", "", {"department2": "German Studies"}, dict(self.ARGS)) == (
            "German Studies"
        )

    def test_a_value_given_twice_is_written_once(self):
        row = {"department2": "English"}
        assert apply("joined", "English", row, dict(self.ARGS)) == "English"

    def test_the_separator_can_be_chosen(self):
        row = {"department2": "German Studies"}
        args = {"also_columns": ["department2"], "sep": " / "}
        assert apply("joined", "English", row, args) == "English / German Studies"

    def test_nothing_anywhere_is_omitted(self):
        assert apply("joined", "", {"department2": ""}, dict(self.ARGS)) is None


class TestPlaces:
    def test_each_place_is_a_location(self):
        assert apply("places", "Mount Carmel, PA; Centralia, PA") == [
            {"place": "Mount Carmel, PA"},
            {"place": "Centralia, PA"},
        ]

    def test_one_place_is_one_location(self):
        assert apply("places", " Shamokin, PA ") == [{"place": "Shamokin, PA"}]

    def test_the_separator_can_be_chosen(self):
        assert apply("places", "Alabama, Alaska, Arizona", args={"sep": ","}) == [
            {"place": "Alabama"}, {"place": "Alaska"}, {"place": "Arizona"},
        ]

    def test_a_place_given_twice_is_written_once(self):
        assert apply("places", "Lewisburg; Lewisburg") == [{"place": "Lewisburg"}]

    def test_a_cell_of_separators_is_omitted(self):
        assert apply("places", " ; ; ") is None


class TestNameListAffiliations:
    ARGS = MappingProxyType({"role": "speaker", "affiliations": True})

    def test_an_institution_after_a_name_is_that_persons_affiliation(self):
        assert apply(
            "name_list", "Adam Goodman, University of Illinois -- Chicago", args=dict(self.ARGS)
        ) == [
            {
                "person_or_org": {
                    "type": "personal", "name": "Goodman, Adam",
                    "given_name": "Adam", "family_name": "Goodman",
                },
                "role": {"id": "speaker"},
                "affiliations": [{"name": "University of Illinois -- Chicago"}],
            }
        ]

    def test_names_without_institutions_are_as_they_were(self):
        found = apply("name_list", "Miko Peled, Michael Drexler", args=dict(self.ARGS))
        assert [entry["person_or_org"]["name"] for entry in found] == [
            "Peled, Miko", "Drexler, Michael",
        ]
        assert all("affiliations" not in entry for entry in found)

    def test_an_institution_named_first_is_a_contributor_itself(self):
        found = apply("name_list", "Duquesne University, Elaine Parsons", args=dict(self.ARGS))
        assert [entry["person_or_org"]["name"] for entry in found] == [
            "Duquesne University", "Parsons, Elaine",
        ]

    def test_unless_asked_an_institution_is_a_contributor_of_its_own(self):
        found = apply(
            "name_list", "Elaine Parsons, Duquesne University", args={"role": "editor"}
        )
        assert [entry["person_or_org"]["name"] for entry in found] == [
            "Parsons, Elaine", "Duquesne University",
        ]


class TestNameListOfUnnamedPeople:
    @pytest.mark.parametrize(
        "cell, names",
        [
            ("Anonymous Wokenell representative", ["Anonymous Wokenell representative"]),
            (
                "Ellen Herman, Anonymous interviewee 1, Anonymous interviewee 2",
                ["Herman, Ellen", "Anonymous interviewee 1", "Anonymous interviewee 2"],
            ),
            (
                "Amanda Wooden and an anonymous member of the Bucknell community",
                ["Wooden, Amanda", "an anonymous member of the Bucknell community"],
            ),
        ],
    )
    def test_someone_described_as_anonymous_is_named_as_described(self, cell, names):
        found = apply("name_list", cell, args={"role": "speaker"})
        assert [entry["person_or_org"]["name"] for entry in found] == names
        assert all(entry["person_or_org"]["type"] == "personal" for entry in found)


def venue(cell):
    """The event's dates, title and place as the cell gives them."""
    return tuple(
        apply("event_venue", cell, args={"part": part}) for part in ("dates", "title", "place")
    )


def curators(cell, role="organizer"):
    found = apply("event_venue", cell, args={"part": "curators", "role": role})
    return found and [(entry["person_or_org"]["name"], entry["role"]["id"]) for entry in found]


class TestEventVenue:
    @pytest.mark.parametrize(
        "cell, dates",
        [
            ("April 3 - 19, 2015, Lantern Works, Port Halden, Oregon.", "2015-04-03/2015-04-19"),
            ("April 3-19, 2015, Lantern Works, Port Halden, Oregon.", "2015-04-03/2015-04-19"),
            ("April 3 \u2013 19, 2015, Lantern Works, Port Halden, Oregon.", "2015-04-03/2015-04-19"),
            ("April 3 to 19, 2015, Lantern Works, Port Halden, Oregon.", "2015-04-03/2015-04-19"),
            ("May 28-June 20, 2014, Lantern Works, Port Halden, Oregon.", "2014-05-28/2014-06-20"),
            ("May 28 - June 20, 2014, Lantern Works, Port Halden", "2014-05-28/2014-06-20"),
            ("November 30, 2016-January 8, 2017, Lantern Works", "2016-11-30/2017-01-08"),
            ("Sept. 4-28, 2012, Lantern Works, Port Halden, Oregon", "2012-09-04/2012-09-28"),
            ("June 9, 2016, Lantern Works, Port Halden, Oregon.", "2016-06-09"),
            ("June 9, 2016 Lantern Works, Port Halden, Oregon.", "2016-06-09"),
        ],
    )
    def test_a_date_or_a_range_with_a_year_is_written_as_edtf(self, cell, dates):
        assert apply("event_venue", cell, args={"part": "dates"}) == dates

    def test_the_name_after_the_dates_is_the_title_and_the_rest_is_the_place(self):
        assert venue("April 3 - 19, 2015, Lantern Works, Port Halden, Oregon.") == (
            "2015-04-03/2015-04-19", "Lantern Works", "Port Halden, Oregon",
        )

    def test_a_year_alone_stays_a_year(self):
        assert venue("2009 The Glass Shed, Marlow Bay, Maine.") == (
            "2009", "The Glass Shed", "Marlow Bay, Maine",
        )

    def test_a_range_with_no_year_is_kept_as_written(self):
        assert venue("July 2-18, Saltbox Gallery, Wren Harbor, Maine.") == (
            "July 2-18", "Saltbox Gallery", "Wren Harbor, Maine",
        )

    @pytest.mark.parametrize(
        "cell, dates",
        [
            ("February 30, 2015, Saltbox Gallery, Wren Harbor", "February 30, 2015"),
            ("June 20 - May 28, 2014, Saltbox Gallery, Wren Harbor", "June 20 - May 28, 2014"),
        ],
    )
    def test_dates_that_cannot_be_are_kept_as_written(self, cell, dates):
        assert venue(cell) == (dates, "Saltbox Gallery", "Wren Harbor")

    def test_a_name_with_no_date_is_the_title(self):
        assert venue("Saltbox Gallery") == (None, "Saltbox Gallery", None)

    def test_a_name_and_a_town_with_no_date(self):
        assert venue("Saltbox Gallery, Wren Harbor, ME") == (
            None, "Saltbox Gallery", "Wren Harbor, ME",
        )

    def test_a_number_that_opens_a_name_is_not_a_year(self):
        assert venue("1164 Gallery, Wren Harbor, Maine") == (
            None, "1164 Gallery", "Wren Harbor, Maine",
        )

    @pytest.mark.parametrize(
        "cell",
        [
            "April 3 - 19, 2015 exhibition at Lantern Works, Port Halden, Oregon.",
            "April 3 - 19, 2015, solo show at Lantern Works, Port Halden, Oregon.",
            "April 3 - 19, 2015 group exhibition, Lantern Works, Port Halden, Oregon.",
            (
                "April 3 - 19, 2015, exhibition curated by Petra Lindqvist, Lantern Works, "
                "Port Halden, Oregon."
            ),
            (
                "April 3 - 19, 2015, group show curated by Imogen R. Vale and Tobias Achterberg. "
                "Lantern Works, Port Halden, Oregon."
            ),
            (
                "April 3 - 19, 2015, curated by Dr. Petra Lindqvist. Lantern Works, Port Halden, "
                "Oregon."
            ),
        ],
    )
    def test_words_that_say_it_was_an_exhibition_or_who_curated_it_are_no_part_of_the_name(
        self, cell
    ):
        assert venue(cell) == ("2015-04-03/2015-04-19", "Lantern Works", "Port Halden, Oregon")

    def test_a_name_may_hold_small_joining_words_and_an_abbreviation(self):
        assert venue("Chapel Galleries at St. Aldric College of Art & Design, Dunmore, Iowa") == (
            None, "Chapel Galleries at St. Aldric College of Art & Design", "Dunmore, Iowa",
        )

    def test_a_full_stop_that_belongs_to_the_place_is_kept(self):
        assert venue("Tin Roof Arts, Washington, D.C.") == (
            None, "Tin Roof Arts", "Washington, D.C.",
        )

    @pytest.mark.parametrize(
        "cell",
        [
            # captions of links run on after the place
            "April 3 - 19, 2015, Lantern Works, Port Halden, Oregon, press release.",
            (
                "April 3 - 19, 2015 exhibition at Lantern Works, Port Halden, Oregon Lantern Works "
                "exhibit description Petra Lindqvist video"
            ),
            "April 3 - 19, 2015, Lantern Works, Port Halden, Oregon. Lantern Works Postcard",
            # more than one event, or more than one venue
            (
                "June 9, 2016 art event curated by Petra Lindqvist. June 12-30 exhibition at "
                "Lantern Works, Port Halden, Oregon."
            ),
            "Lantern Works, Port Halden, May 1-9, 2015, Saltbox Gallery, Wren Harbor",
            "Lantern Works, Port Halden, May 1-9, Saltbox Gallery, Wren Harbor",
            "Lantern Works, Port Halden, 2015, Saltbox Gallery, Wren Harbor",
            "Lantern Works, Port Halden; Saltbox Gallery, Wren Harbor",
            "The installation has been shown in the following venues",
            # a name glossed in brackets, with no comma before the town
            "LWK (Lantern Works Kollektiv) Port Halden, Norway",
            # who curated it written after the place
            (
                "Lantern Works, Port Halden, OR. curated by Petra Lindqvist & Tobias Achterberg, "
                "Video"
            ),
            "Lantern Works, Port Halden, Curated by Petra Lindqvist",
            # a clause that names nobody, a date with nothing after it, an empty part
            "April 3 - 19, 2015, exhibition curated by the artists, Lantern Works, Port Halden",
            "April 3 - 19, 2015.",
            "Lantern Works,, Port Halden",
            "Lantern Works, and Saltbox Gallery, Wren Harbor",
        ],
    )
    def test_a_cell_that_does_not_read_as_dates_name_and_place_is_kept_whole_as_the_place(
        self, cell
    ):
        assert venue(cell) == (None, None, cell)

    def test_markup_is_removed_from_a_cell_kept_whole(self):
        cell = '<p>Shown twice; see the <a href="https://example.org/a">press release</a></p>'
        assert venue(cell) == (None, None, "Shown twice; see the press release")

    def test_markup_is_removed_before_the_cell_is_read(self):
        assert venue("<p>Saltbox Gallery, <em>Wren Harbor</em>, Maine</p>") == (
            None, "Saltbox Gallery", "Wren Harbor, Maine",
        )


class TestEventVenueCurators:
    def test_the_people_named_after_curated_by_are_contributors(self):
        cell = (
            "May 28-June 20, 2014, exhibition curated by Imogen R. Vale and Tobias Achterberg. "
            "Quarry Lane Gallery, Eastmere, Vermont."
        )
        assert apply("event_venue", cell, args={"part": "curators", "role": "organizer"}) == [
            {
                "person_or_org": {
                    "type": "personal", "name": "Vale, Imogen R.",
                    "given_name": "Imogen R.", "family_name": "Vale",
                },
                "role": {"id": "organizer"},
            },
            {
                "person_or_org": {
                    "type": "personal", "name": "Achterberg, Tobias",
                    "given_name": "Tobias", "family_name": "Achterberg",
                },
                "role": {"id": "organizer"},
            },
        ]

    def test_the_role_is_the_one_the_profile_names(self):
        cell = "Curated by Petra Lindqvist, Quarry Lane Gallery, Eastmere"
        assert curators(cell, role="other") == [("Lindqvist, Petra", "other")]

    def test_a_comma_ends_the_names(self):
        cell = "June 9, 2016, group show curated by Petra Lindqvist, Quarry Lane Gallery, Eastmere."
        assert curators(cell) == [("Lindqvist, Petra", "organizer")]

    def test_a_title_before_a_name_does_not_end_the_names(self):
        cell = "June 9, 2016, curated by Dr. Petra Lindqvist. Quarry Lane Gallery, Eastmere."
        assert curators(cell) == [("Lindqvist, Petra", "organizer")]

    @pytest.mark.parametrize(
        "cell",
        [
            (
                "Quarry Lane Gallery, Eastmere, VT. curated by Petra Lindqvist & Tobias Achterberg, "
                "Video"
            ),
            (
                "June 9, 2016 art event curated by Petra Lindqvist and Tobias Achterberg. June 12-30 "
                "exhibition at Quarry Lane Gallery, Eastmere, Vermont. Curator's website"
            ),
            "Shown twice (curated by Petra Lindqvist & Tobias Achterberg)",
        ],
    )
    def test_curators_are_found_in_a_cell_that_is_otherwise_kept_whole(self, cell):
        assert venue(cell)[:2] == (None, None)
        assert curators(cell) == [
            ("Lindqvist, Petra", "organizer"), ("Achterberg, Tobias", "organizer"),
        ]

    def test_someone_who_curated_both_events_of_a_cell_is_named_once(self):
        cell = (
            "June 9, 2016 art event curated by Petra Lindqvist. June 12-30 exhibition curated by "
            "Petra Lindqvist and Tobias Achterberg, Quarry Lane Gallery, Eastmere, Vermont."
        )
        assert curators(cell) == [
            ("Lindqvist, Petra", "organizer"), ("Achterberg, Tobias", "organizer"),
        ]

    @pytest.mark.parametrize(
        "cell",
        [
            "April 3 - 19, 2015, Lantern Works, Port Halden, Oregon.",
            "Saltbox Gallery",
            "April 3 - 19, 2015, exhibition curated by the artists, Lantern Works, Port Halden",
            "Lantern Works, Port Halden, curated by",
        ],
    )
    def test_a_cell_that_names_no_curator_gives_none(self, cell):
        assert curators(cell) is None
