"""Behavioural tests for validation rules: records in → findings (with proposals) out."""

import pytest

from bepress_importer.wrangle.rules import Proposal, available_rules, run_rules


def record(record_id="1", **overrides):
    base = {
        "metadata": {
            "identifiers": [{"identifier": record_id, "scheme": "import-recid"}],
            "title": "A Title",
            "publication_date": "2015",
            "resource_type": {"id": "textDocument-journalArticle"},
            "creators": [
                {
                    "person_or_org": {
                        "type": "personal",
                        "name": "Smith, Jane",
                        "given_name": "Jane",
                        "family_name": "Smith",
                    },
                    "role": {"id": "author"},
                }
            ],
        },
        "files": {"enabled": False},
    }
    base["metadata"].update(overrides)
    return base


def findings_for(rule, records, **kwargs):
    return [f for f in run_rules(records, **kwargs) if f.rule == rule]


class TestRegistry:
    def test_all_planned_rules_are_available(self):
        names = available_rules()
        for expected in [
            "required-fields", "resource-type-vocab", "edtf-date", "doi-format",
            "rights-vocab", "language-code", "name-sanity", "duplicate-recid", "embargo-past",
        ]:
            assert expected in names

    def test_names_filter_limits_rules_run(self):
        bad = record(resource_type={"id": "bogus"}, publication_date="Spring 2015")
        findings = run_rules([bad], names=["edtf-date"])
        assert {f.rule for f in findings} == {"edtf-date"}

    def test_clean_record_yields_no_findings(self):
        assert run_rules([record()], as_of="2026-07-28") == []


class TestRequiredFields:
    def test_missing_title_flagged(self):
        rec = record()
        del rec["metadata"]["title"]
        findings = findings_for("required-fields", [rec])
        assert any(f.field == "/metadata/title" for f in findings)

    def test_missing_creators_flagged(self):
        rec = record(creators=[])
        findings = findings_for("required-fields", [rec])
        assert any(f.field == "/metadata/creators" for f in findings)


class TestResourceTypeVocab:
    def test_unknown_type_proposes_nearest_match(self):
        rec = record(resource_type={"id": "textDocument-journalArticl"})
        findings = findings_for("resource-type-vocab", [rec])
        assert len(findings) == 1
        assert findings[0].field == "/metadata/resource_type/id"
        assert findings[0].proposal == Proposal("textDocument-journalArticle")

    def test_raw_bepress_value_proposes_match(self):
        rec = record(resource_type={"id": "masters_thesis"})
        findings = findings_for("resource-type-vocab", [rec])
        assert findings[0].proposal == Proposal("textDocument-thesis")

    def test_valid_type_passes(self):
        assert findings_for("resource-type-vocab", [record()]) == []


class TestEdtfDate:
    def test_season_word_proposes_edtf(self):
        rec = record(publication_date="Spring 2015")
        findings = findings_for("edtf-date", [rec])
        assert findings[0].field == "/metadata/publication_date"
        assert findings[0].proposal == Proposal("2015-21")

    def test_month_name_proposes_year_month(self):
        rec = record(publication_date="April 2015")
        assert findings_for("edtf-date", [rec])[0].proposal == Proposal("2015-04")

    def test_slash_date_proposes_iso(self):
        rec = record(publication_date="2015/04/01")
        assert findings_for("edtf-date", [rec])[0].proposal == Proposal("2015-04-01")

    def test_unparseable_is_flag_only(self):
        rec = record(publication_date="unknown era")
        findings = findings_for("edtf-date", [rec])
        assert findings[0].proposal is None


class TestDoiFormat:
    def test_bad_doi_with_url_prefix_proposes_extraction(self):
        rec = record(
            identifiers=[
                {"identifier": "1", "scheme": "import-recid"},
                {"identifier": "https://doi.org/10.1000/xyz", "scheme": "doi"},
            ]
        )
        findings = findings_for("doi-format", [rec])
        assert findings[0].field == "/metadata/identifiers/1/identifier"
        assert findings[0].proposal == Proposal("10.1000/xyz")

    def test_pmid_is_recognised_and_converted_to_pubmed_url(self):
        # PubMed IDs are not DOIs; propose an entry KC Works can accept
        rec = record(
            identifiers=[
                {"identifier": "1", "scheme": "import-recid"},
                {"identifier": "PMID: 21506449", "scheme": "doi"},
            ]
        )
        findings = findings_for("doi-format", [rec])
        assert len(findings) == 1
        assert findings[0].field == "/metadata/identifiers/1"
        assert findings[0].proposal == Proposal(
            {"identifier": "https://pubmed.ncbi.nlm.nih.gov/21506449/", "scheme": "url"}
        )
        assert "PubMed" in findings[0].note

    def test_bare_pmid_prefix_variants_are_recognised(self):
        for raw in ("PMID:2969942", "pmid: 2969942", "PMID 2969942"):
            rec = record(
                identifiers=[
                    {"identifier": "1", "scheme": "import-recid"},
                    {"identifier": raw, "scheme": "doi"},
                ]
            )
            findings = findings_for("doi-format", [rec])
            assert findings[0].proposal == Proposal(
                {"identifier": "https://pubmed.ncbi.nlm.nih.gov/2969942/", "scheme": "url"}
            ), raw

    def test_clean_doi_passes(self):
        rec = record(
            identifiers=[
                {"identifier": "1", "scheme": "import-recid"},
                {"identifier": "10.1000/xyz", "scheme": "doi"},
            ]
        )
        assert findings_for("doi-format", [rec]) == []


class TestRightsVocab:
    def test_unknown_rights_id_flagged(self):
        rec = record(rights=[{"id": "all-rights-reserved-custom"}])
        findings = findings_for("rights-vocab", [rec])
        assert findings[0].field == "/metadata/rights/0/id"

    def test_known_cc_id_passes(self):
        rec = record(rights=[{"id": "cc-by-nc-4.0"}])
        assert findings_for("rights-vocab", [rec]) == []


class TestLanguageCode:
    def test_bad_code_flagged(self):
        rec = record(languages=[{"id": "english"}])
        assert findings_for("language-code", [rec])[0].field == "/metadata/languages/0/id"

    def test_iso639_3_passes(self):
        rec = record(languages=[{"id": "eng"}, {"id": "spa"}])
        assert findings_for("language-code", [rec]) == []


class TestNameSanity:
    def test_trailing_punctuation_proposes_cleanup(self):
        rec = record(
            creators=[
                {
                    "person_or_org": {
                        "type": "personal",
                        "name": "Smith, Jane,",
                        "given_name": "Jane",
                        "family_name": "Smith,",
                    },
                    "role": {"id": "author"},
                }
            ]
        )
        findings = findings_for("name-sanity", [rec])
        cleaned = [f for f in findings if f.field.endswith("family_name")]
        assert cleaned[0].proposal == Proposal("Smith")

    def test_trailing_periods_are_not_flagged(self):
        # initials and suffixes legitimately end with a period
        rec = record(
            creators=[
                {
                    "person_or_org": {
                        "type": "personal",
                        "name": "Shields, George C.",
                        "given_name": "George C.",
                        "family_name": "Shields",
                    },
                    "role": {"id": "author"},
                }
            ]
        )
        assert findings_for("name-sanity", [rec]) == []

    def test_personal_creator_without_family_name_flagged(self):
        rec = record(
            creators=[
                {"person_or_org": {"type": "personal", "name": "Cher"}, "role": {"id": "author"}}
            ]
        )
        assert findings_for("name-sanity", [rec]) != []


class TestDuplicateRecid:
    def test_colliding_ids_flagged_on_both(self):
        findings = findings_for("duplicate-recid", [record("7"), record("7")])
        assert len(findings) == 2

    def test_distinct_ids_pass(self):
        assert findings_for("duplicate-recid", [record("1"), record("2")]) == []


class TestEmbargoPast:
    def test_expired_embargo_proposes_removal(self):
        rec = record()
        rec["access"] = {"embargo": {"active": True, "until": "2012-01-01"}}
        findings = findings_for("embargo-past", [rec], as_of="2026-07-28")
        assert findings[0].field == "/access/embargo"
        assert findings[0].proposal == Proposal(None)

    def test_future_embargo_passes(self):
        rec = record()
        rec["access"] = {"embargo": {"active": True, "until": "2030-01-01"}}
        assert findings_for("embargo-past", [rec], as_of="2026-07-28") == []


S3 = "s3://bkt/archive/site/"


def with_files(record_id="1", entries=None, **more):
    made = record(record_id)
    entries = (
        {"Paper.pdf": {"key": "Paper.pdf", "size": 10, "source": S3 + f"a/{record_id}/Paper.pdf"}}
        if entries is None else entries
    )
    made["files"] = {"enabled": bool(entries), **({"entries": entries} if entries else {}), **more}
    return made


class TestFiles:
    def test_a_well_formed_record_has_no_findings(self):
        held = [{"key": "Permission.pdf", "size": 4, "source": S3 + "a/1/0-Permission.pdf"}]
        skipped = [{"key": "Film.mov", "size": 9000, "source": S3 + "a/1/Film.mov",
                    "reason": "larger than the size limit of 1 KB"}]
        assert findings_for("files", [with_files(held_back=held, skipped=skipped)]) == []

    def test_a_record_without_files_has_no_findings(self):
        assert findings_for("files", [record()]) == []

    @pytest.mark.parametrize("missing", ["key", "size", "source"])
    def test_an_entry_must_say_its_key_size_and_source(self, missing):
        entry = {"key": "Paper.pdf", "size": 10, "source": S3 + "a/1/Paper.pdf"}
        del entry[missing]
        found = findings_for("files", [with_files(entries={"Paper.pdf": entry})])
        assert [(f.record_id, f.field) for f in found] == [("1", "/files/entries/Paper.pdf")]
        assert missing in found[0].note

    @pytest.mark.parametrize("kind", ["held_back", "skipped"])
    @pytest.mark.parametrize("missing", ["key", "size", "source"])
    def test_held_back_and_skipped_files_must_too(self, kind, missing):
        item = {"key": "X.pdf", "size": 10, "source": S3 + "a/1/X.pdf"}
        del item[missing]
        found = findings_for("files", [with_files(**{kind: [item]})])
        assert len(found) == 1 and found[0].field.startswith(f"/files/{kind}")
        assert missing in found[0].note

    def test_an_entry_filed_under_another_name_is_reported(self):
        entry = {"key": "Paper.pdf", "size": 10, "source": S3 + "a/1/Paper.pdf"}
        found = findings_for("files", [with_files(entries={"Other.pdf": entry})])
        assert [f.field for f in found] == ["/files/entries/Other.pdf"]

    def test_a_key_used_by_two_records_is_reported_on_both(self):
        found = findings_for("files", [with_files("1"), with_files("2"), with_files("3", {})])
        assert sorted(f.record_id for f in found) == ["1", "2"]
        assert all("Paper.pdf" in f.note for f in found)

    def test_keys_that_differ_only_by_case_count_as_the_same(self):
        other = {"paper.PDF": {"key": "paper.PDF", "size": 3, "source": S3 + "a/2/paper.PDF"}}
        found = findings_for("files", [with_files("1"), with_files("2", other)])
        assert sorted(f.record_id for f in found) == ["1", "2"]

    def test_enabled_with_no_entries_is_reported(self):
        broken = record()
        broken["files"] = {"enabled": True}
        found = findings_for("files", [broken])
        assert [(f.record_id, f.field) for f in found] == [("1", "/files")]

    def test_a_size_that_is_not_a_whole_number_is_reported(self):
        entry = {"key": "Paper.pdf", "size": "big", "source": S3 + "a/1/Paper.pdf"}
        assert len(findings_for("files", [with_files(entries={"Paper.pdf": entry})])) == 1

    def test_a_source_that_is_not_an_s3_address_is_reported(self):
        entry = {"key": "Paper.pdf", "size": 10, "source": "/etc/passwd"}
        assert len(findings_for("files", [with_files(entries={"Paper.pdf": entry})])) == 1


class TestFileNamesAcrossCollections:
    def test_one_name_in_two_collections_is_not_a_finding(self):
        first, second = with_files("1"), with_files("2")
        found = run_rules(
            [first, second], names=["files"],
            collections={"articles": [first], "theses": [second]},
        )
        assert found == []

    def test_one_name_twice_in_a_collection_still_is(self):
        first, second, third = with_files("1"), with_files("2"), with_files("3")
        found = run_rules(
            [first, second, third], names=["files"],
            collections={"articles": [first, second], "theses": [third]},
        )
        assert sorted(f.record_id for f in found) == ["1", "2"]

    def test_other_rules_still_see_every_collection_together(self):
        first, second = record("7"), record("7")
        found = run_rules(
            [first, second], names=["duplicate-recid"],
            collections={"articles": [first], "theses": [second]},
        )
        assert sorted(f.record_id for f in found) == ["7", "7"]
