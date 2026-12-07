"""Behavioural tests for testing.describe: a record as the server's API gives
it in → labelled, readable fields and a list of files out.

Every record here is invented.
"""

import copy

import pytest

from bepress_importer.testing.describe import describe_record, label_for, resource_type_label

PAGE = "https://works.example.org/records/abcde-12345"
ROR = "0abcde012"
ORCID = "0000-0002-1825-0097"


def full_record():
    return {
        "id": "abcde-12345",
        "created": "2026-11-20T10:00:00+00:00",
        "updated": "2026-11-21T10:00:00+00:00",
        "revision_id": 4,
        "is_published": True,
        "status": "published",
        "links": {
            "self": "https://works.example.org/api/records/abcde-12345",
            "self_html": PAGE,
        },
        "parent": {"id": "zzzzz-00000", "communities": {"ids": ["c1"]}},
        "versions": {"index": 1, "is_latest": True},
        "stats": {"this_version": {"views": 3, "downloads": 1}},
        "pids": {
            "doi": {"identifier": "10.5555/example.1", "provider": "external"},
            "oai": {"identifier": "oai:works.example.org:abcde-12345", "provider": "oai"},
        },
        "metadata": {
            "resource_type": {
                "id": "textDocument-journalArticle", "title": {"en": "Journal article"},
            },
            "creators": [
                {
                    "person_or_org": {
                        "type": "personal", "name": "Okafor, Ngozi", "given_name": "Ngozi",
                        "family_name": "Okafor",
                    },
                    "role": {"id": "author", "title": {"en": "Author"}},
                    "affiliations": [
                        {
                            "id": ROR, "name": "Example University",
                            "identifiers": [{"scheme": "ror", "identifier": ROR}],
                        }
                    ],
                },
                {
                    "person_or_org": {
                        "type": "personal", "name": "Lindqvist, Tove", "given_name": "Tove",
                        "family_name": "Lindqvist",
                        "identifiers": [{"scheme": "orcid", "identifier": ORCID}],
                    },
                    "role": {"id": "author", "title": {"en": "Author"}},
                    "affiliations": [{"name": "Institute of Invented Studies"}],
                },
                {
                    "person_or_org": {"type": "organizational", "name": "The Mapping Collective"},
                    "role": {"id": "author", "title": {"en": "Author"}},
                },
            ],
            "contributors": [
                {
                    "person_or_org": {
                        "type": "personal", "name": "Haddad, Samir", "given_name": "Samir",
                        "family_name": "Haddad",
                    },
                    "role": {"id": "editor", "title": {"en": "Editor"}},
                },
            ],
            "title": "Rivers that were never there",
            "publisher": "Example Press",
            "publication_date": "2019-03",
            "identifiers": [
                {"identifier": "424242", "scheme": "import-recid"},
                {"identifier": "https://publisher.example.org/articles/7", "scheme": "url"},
                {"identifier": "9780000000002", "scheme": "isbn"},
                {"identifier": "10.5555/other.2", "scheme": "doi"},
            ],
            "rights": [
                {
                    "id": "cc-by-4.0",
                    "title": {"en": "Creative Commons Attribution 4.0 International"},
                    "description": {"en": "Share and adapt with credit."},
                    "props": {
                        "url": "https://creativecommons.org/licenses/by/4.0/legalcode",
                        "scheme": "spdx",
                    },
                }
            ],
            "description": "<p>An <b>invented</b> abstract.</p>",
            "additional_descriptions": [
                {
                    "description": "First given as a talk.",
                    "type": {"id": "other", "title": {"en": "Other"}},
                },
            ],
            "languages": [{"id": "eng", "title": {"en": "English"}}],
            "subjects": [
                {"id": "http://id.example.org/subjects/12", "subject": "Imaginary rivers",
                 "scheme": "FAST-topical"},
                {"subject": "Cartography"},
            ],
            "copyright": "© 2019 The Authors",
        },
        "custom_fields": {
            "kcr:user_defined_tags": ["maps", "rivers"],
            "kcr:discipline": "Geography, History",
            "kcr:institution_department": "Department of Invention",
            "journal:journal": {
                "title": "Journal of Unreal Places", "volume": "12", "issue": "3",
                "pages": "101-120", "issn": "1234-5679",
            },
            "imprint:imprint": {
                "title": "Collected Unreal Places", "isbn": "9780000000002",
                "place": "Springfield", "pages": "240",
            },
        },
        "access": {
            "record": "public", "files": "public",
            "embargo": {"active": False, "reason": None}, "status": "open",
        },
        "files": {
            "enabled": True, "count": 2, "total_bytes": 1536,
            "entries": {
                "rivers.pdf": {
                    "key": "rivers.pdf", "size": 1024, "mimetype": "application/pdf",
                    "ext": "pdf", "checksum": "md5:0123",
                    "links": {"self": "https://works.example.org/api/records/abcde-12345/files/rivers.pdf"},
                },
                "map 1.png": {
                    "key": "map 1.png", "size": 512, "mimetype": "image/png", "ext": "png",
                    "checksum": "md5:4567", "links": {},
                },
            },
        },
    }


def fields_of(record):
    return describe_record(record)["fields"]


def field(record, pointer):
    found = [f for f in fields_of(record) if f["pointer"] == pointer]
    assert len(found) == 1, f"{pointer}: {len(found)} fields"
    return found[0]


def texts(record, pointer):
    return [value["text"] for value in field(record, pointer)["values"]]


def pointers(record):
    return [f["pointer"] for f in fields_of(record)]


# --- labels ----------------------------------------------------------------


@pytest.mark.parametrize(
    "pointer, label",
    [
        ("/metadata/title", "Title"),
        ("/metadata/resource_type", "Record type"),
        ("/metadata/creators", "Creators"),
        ("/metadata/contributors", "Contributors"),
        ("/metadata/publication_date", "Publication date"),
        ("/metadata/publisher", "Publisher"),
        ("/metadata/description", "Description"),
        ("/metadata/additional_descriptions", "Additional descriptions"),
        ("/metadata/identifiers", "Identifiers"),
        ("/metadata/identifiers/import-recid", "Import id"),
        ("/pids/doi", "DOI"),
        ("/metadata/rights", "Rights"),
        ("/metadata/copyright", "Copyright"),
        ("/metadata/languages", "Languages"),
        ("/metadata/subjects", "Subjects"),
        ("/custom_fields/journal:journal", "Journal"),
        ("/custom_fields/imprint:imprint", "Imprint"),
        ("/custom_fields/kcr:user_defined_tags", "Tags"),
        ("/custom_fields/kcr:discipline", "Discipline"),
        ("/custom_fields/kcr:institution_department", "Department"),
        ("/files", "Files"),
        ("/access", "Access"),
    ],
)
def test_the_usual_fields_have_labels_of_their_own(pointer, label):
    assert label_for(pointer) == label


@pytest.mark.parametrize(
    "pointer, label",
    [
        ("/custom_fields/kcr:some_field", "Some field"),
        ("/custom_fields/thesis:thesis", "Thesis"),
        ("/custom_fields/kcr:book_series", "Book series"),
        ("/metadata/related_identifiers", "Related identifiers"),
        ("/metadata/sizes", "Sizes"),
        ("/pids/handle", "Handle"),
    ],
)
def test_any_other_pointer_is_labelled_from_its_last_part(pointer, label):
    assert label_for(pointer) == label


def test_resource_type_label_is_the_english_name():
    assert resource_type_label(full_record()) == "Journal article"


def test_resource_type_label_falls_back_to_the_id():
    record = {"metadata": {"resource_type": {"id": "textDocument-thesis"}}}
    assert resource_type_label(record) == "textDocument-thesis"


@pytest.mark.parametrize("record", [{}, {"metadata": {}}, {"metadata": {"resource_type": None}}])
def test_resource_type_label_of_a_record_without_a_type_is_empty(record):
    assert resource_type_label(record) == ""


# --- shape and order -------------------------------------------------------


def test_the_description_has_fields_files_and_a_files_note():
    described = describe_record(full_record())
    assert set(described) == {"fields", "files", "files_note"}
    assert isinstance(described["files_note"], str)


def test_every_field_has_a_pointer_its_label_and_values_of_text_and_url():
    for described in fields_of(full_record()):
        assert set(described) == {"pointer", "label", "values"}
        assert described["label"] == label_for(described["pointer"])
        assert described["values"], described["pointer"]
        for value in described["values"]:
            assert set(value) == {"text", "url"}
            assert isinstance(value["text"], str) and value["text"]
            assert value["url"] is None or isinstance(value["url"], str)


def test_fields_come_in_a_fixed_reading_order():
    assert [f["label"] for f in fields_of(full_record())] == [
        "Title", "Record type", "Creators", "Contributors", "Publication date", "Created",
        "Publisher", "Description", "Additional descriptions", "Journal", "Imprint", "Identifiers", "DOI",
        "Import id", "Rights", "Copyright", "Languages", "Subjects", "Tags", "Discipline",
        "Department", "Access",
    ]


def test_the_order_does_not_depend_on_the_order_the_server_gives_the_keys_in():
    record = full_record()
    reversed_record = full_record()
    for part in ("metadata", "custom_fields"):
        reversed_record[part] = dict(reversed(list(record[part].items())))
    assert describe_record(reversed_record) == describe_record(record)


def test_fields_nobody_has_named_come_after_the_known_ones_and_before_access():
    record = full_record()
    record["metadata"]["sizes"] = ["24 pages"]
    record["custom_fields"]["kcr:mystery"] = "something"
    found = pointers(record)
    assert found[-1] == "/access"
    assert found.index("/metadata/sizes") > found.index("/custom_fields/kcr:institution_department")
    assert found.index("/custom_fields/kcr:mystery") > found.index(
        "/custom_fields/kcr:institution_department"
    )


def test_describing_a_record_twice_gives_the_same_and_leaves_it_as_it_was():
    record = full_record()
    before = copy.deepcopy(record)
    assert describe_record(record) == describe_record(record)
    assert record == before


def test_everything_under_metadata_and_custom_fields_is_a_field():
    record = full_record()
    found = pointers(record)
    for key in record["metadata"]:
        assert f"/metadata/{key}" in found, key
    for key in record["custom_fields"]:
        assert f"/custom_fields/{key}" in found, key


def test_the_server_s_machinery_is_not_a_field():
    found = pointers(full_record())
    assert not [
        p for p in found
        if p.split("/")[1] not in ("metadata", "custom_fields", "pids", "access", "created")
    ]
    assert "/pids/oai" not in found


# --- the usual fields ------------------------------------------------------


def test_plain_fields_read_as_they_are():
    record = full_record()
    assert texts(record, "/metadata/title") == ["Rivers that were never there"]
    assert texts(record, "/metadata/publication_date") == ["2019-03"]
    assert texts(record, "/metadata/publisher") == ["Example Press"]
    assert texts(record, "/metadata/copyright") == ["© 2019 The Authors"]
    assert field(record, "/metadata/publisher")["values"][0]["url"] is None


def test_the_record_type_reads_in_english():
    assert texts(full_record(), "/metadata/resource_type") == ["Journal article"]


def test_html_in_a_description_is_passed_through_unchanged():
    assert texts(full_record(), "/metadata/description") == [
        "<p>An <b>invented</b> abstract.</p>"
    ]


def test_a_creator_reads_name_role_affiliation():
    values = field(full_record(), "/metadata/creators")["values"]
    assert len(values) == 3
    assert values[0]["text"] == "Okafor, Ngozi — Author — Example University"


def test_a_creator_s_affiliation_with_a_ror_id_gives_a_link():
    values = field(full_record(), "/metadata/creators")["values"]
    assert values[0]["url"] == f"https://ror.org/{ROR}"


def test_an_affiliation_whose_id_is_a_ror_id_gives_a_link_too():
    record = full_record()
    record["metadata"]["creators"][0]["affiliations"] = [{"id": ROR, "name": "Example University"}]
    assert field(record, "/metadata/creators")["values"][0]["url"] == f"https://ror.org/{ROR}"


def test_a_creator_with_an_orcid_links_to_it_and_shows_it():
    value = field(full_record(), "/metadata/creators")["values"][1]
    assert value["url"] == f"https://orcid.org/{ORCID}"
    assert value["text"] == (
        f"Lindqvist, Tove — Author — Institute of Invented Studies — ORCID {ORCID}"
    )


def test_an_organisation_and_a_creator_without_affiliation_have_no_link():
    value = field(full_record(), "/metadata/creators")["values"][2]
    assert value == {"text": "The Mapping Collective — Author", "url": None}


def test_several_affiliations_are_all_named():
    record = full_record()
    record["metadata"]["creators"][0]["affiliations"].append({"name": "Second Place"})
    assert texts(record, "/metadata/creators")[0] == (
        "Okafor, Ngozi — Author — Example University; Second Place"
    )


def test_a_creator_with_only_name_parts_is_named_from_them():
    record = full_record()
    record["metadata"]["creators"] = [
        {"person_or_org": {"type": "personal", "given_name": "Ada", "family_name": "Cole"}},
        {"person_or_org": {"type": "personal", "family_name": "Solo"}, "role": {"id": "editor"}},
    ]
    assert texts(record, "/metadata/creators") == ["Cole, Ada", "Solo — editor"]


def test_contributors_read_as_creators_do():
    assert texts(full_record(), "/metadata/contributors") == ["Haddad, Samir — Editor"]


def test_identifiers_read_scheme_and_value_and_links_are_links():
    values = field(full_record(), "/metadata/identifiers")["values"]
    assert values == [
        {
            "text": "url: https://publisher.example.org/articles/7",
            "url": "https://publisher.example.org/articles/7",
        },
        {"text": "isbn: 9780000000002", "url": None},
        {"text": "doi: 10.5555/other.2", "url": "https://doi.org/10.5555/other.2"},
    ]


def test_the_import_id_is_a_field_of_its_own():
    record = full_record()
    assert field(record, "/metadata/identifiers/import-recid")["values"] == [
        {"text": "424242", "url": None}
    ]
    assert "424242" not in " ".join(texts(record, "/metadata/identifiers"))


def test_a_record_whose_only_identifier_is_the_import_id_has_no_identifiers_field():
    record = full_record()
    record["metadata"]["identifiers"] = [{"identifier": "424242", "scheme": "import-recid"}]
    found = pointers(record)
    assert "/metadata/identifiers/import-recid" in found
    assert "/metadata/identifiers" not in found


DOI_VALUE = {"text": "10.5555/example.1", "url": "https://doi.org/10.5555/example.1"}


def test_the_doi_is_a_link_to_its_resolver():
    assert field(full_record(), "/pids/doi")["values"][0] == DOI_VALUE


@pytest.mark.parametrize(
    "more",
    [
        {},
        {"provider": "datacite", "client": "datacite"},
        {"provider": "datacite", "client": "datacite", "something_new": "unusual"},
    ],
)
def test_a_doi_the_server_registered_shows_the_doi_and_nothing_else(more):
    record = full_record()
    record["pids"]["doi"] = {"identifier": "10.5555/example.1", **more}
    assert field(record, "/pids/doi")["values"] == [DOI_VALUE]


def test_a_doi_kept_from_elsewhere_says_so_after_the_doi():
    record = full_record()
    record["pids"]["doi"] = {"identifier": "10.5555/example.1", "provider": "external"}
    values = field(record, "/pids/doi")["values"]
    assert len(values) == 2
    assert values[0] == DOI_VALUE
    assert "elsewhere" in values[1]["text"]
    assert values[1]["url"] is None
    assert "provider" not in " ".join(value["text"] for value in values).lower()


def test_a_doi_table_without_a_doi_is_still_shown():
    record = full_record()
    record["pids"]["doi"] = {"provider": "external", "status": "reserved"}
    joined = " | ".join(texts(record, "/pids/doi"))
    assert "external" in joined
    assert "reserved" in joined


def test_a_pid_nobody_has_seen_is_shown_too():
    record = full_record()
    record["pids"]["handle"] = {"identifier": "20.500.1/77", "provider": "local"}
    assert "20.500.1/77" in " ".join(texts(record, "/pids/handle"))


def test_rights_use_the_english_title_and_link_to_the_licence():
    assert field(full_record(), "/metadata/rights")["values"] == [
        {
            "text": "Creative Commons Attribution 4.0 International",
            "url": "https://creativecommons.org/licenses/by/4.0/legalcode",
        }
    ]


def test_rights_without_a_title_fall_back_to_the_id():
    record = full_record()
    record["metadata"]["rights"] = [{"id": "arr"}]
    assert field(record, "/metadata/rights")["values"] == [{"text": "arr", "url": None}]


def test_the_journal_gives_one_value_for_each_part():
    assert texts(full_record(), "/custom_fields/journal:journal") == [
        "Title: Journal of Unreal Places", "Volume: 12", "Issue: 3", "Pages: 101-120",
        "ISSN: 1234-5679",
    ]


def test_the_imprint_gives_one_value_for_each_part():
    assert texts(full_record(), "/custom_fields/imprint:imprint") == [
        "Title: Collected Unreal Places", "ISBN: 9780000000002", "Place: Springfield",
        "Pages: 240",
    ]


def test_a_journal_with_only_some_parts_gives_only_those():
    record = full_record()
    record["custom_fields"]["journal:journal"] = {"volume": "12", "edition": "2nd"}
    assert texts(record, "/custom_fields/journal:journal") == ["Volume: 12", "Edition: 2nd"]


def test_additional_descriptions_say_what_kind_they_are():
    assert texts(full_record(), "/metadata/additional_descriptions") == [
        "Other: First given as a talk."
    ]


def test_languages_subjects_and_tags_give_one_value_each():
    record = full_record()
    assert texts(record, "/metadata/languages") == ["English"]
    assert texts(record, "/metadata/subjects") == ["Imaginary rivers", "Cartography"]
    assert texts(record, "/custom_fields/kcr:user_defined_tags") == ["maps", "rivers"]
    assert texts(record, "/custom_fields/kcr:discipline") == ["Geography, History"]
    assert texts(record, "/custom_fields/kcr:institution_department") == [
        "Department of Invention"
    ]


def test_a_subject_with_an_address_for_an_id_links_to_it():
    values = field(full_record(), "/metadata/subjects")["values"]
    assert values[0]["url"] == "http://id.example.org/subjects/12"
    assert values[1]["url"] is None


# --- access ----------------------------------------------------------------


def test_access_says_who_may_see_the_record_and_its_files():
    found = texts(full_record(), "/access")
    assert "Record: public" in found
    assert "Files: public" in found
    assert "Embargo: none" in found


def test_access_gives_an_active_embargo_s_date_and_reason():
    record = full_record()
    record["access"] = {
        "record": "public", "files": "restricted",
        "embargo": {"active": True, "until": "2031-06-01", "reason": "Publisher's terms"},
        "status": "embargoed",
    }
    found = texts(record, "/access")
    assert "Files: restricted" in found
    assert "Embargo: until 2031-06-01" in found
    assert any("Publisher's terms" in text for text in found)


def test_access_is_the_last_field_and_holds_everything_the_server_says():
    record = full_record()
    record["access"]["something_new"] = "unusual"
    described = fields_of(record)
    assert described[-1]["pointer"] == "/access"
    joined = " | ".join(value["text"] for value in described[-1]["values"])
    assert "open" in joined
    assert "unusual" in joined


# --- parts nobody has seen ---------------------------------------------------


def test_an_unknown_custom_field_is_labelled_from_its_key_and_flattened():
    record = full_record()
    record["custom_fields"]["kcr:some_field"] = {
        "first_part": "one", "second": ["two", "three"], "nested": {"deep": 4},
    }
    described = field(record, "/custom_fields/kcr:some_field")
    assert described["label"] == "Some field"
    joined = " | ".join(value["text"] for value in described["values"])
    for piece in ("First part", "one", "two", "three", "4"):
        assert piece in joined


def test_an_unknown_metadata_key_is_labelled_from_its_key_and_flattened():
    record = full_record()
    record["metadata"]["funding"] = [
        {"funder": {"name": "The Invented Fund"}, "award": {"number": "A-17"}},
    ]
    described = field(record, "/metadata/funding")
    assert described["label"] == "Funding"
    assert len(described["values"]) == 1
    assert "The Invented Fund" in described["values"][0]["text"]
    assert "A-17" in described["values"][0]["text"]


# A table with a title in English is only "just a name" when the rest of it
# is a vocabulary's bookkeeping; anything else it holds is shown with the name.

AWARD_PAGE = "https://fund.example.org/awards/755021"


def funded_record(**award):
    record = full_record()
    record["metadata"]["funding"] = [
        {
            "funder": {"id": "00k4n6c32", "name": "The Invented Fund"},
            "award": {"title": {"en": "Mapping Unreal Rivers"}, **award},
        },
    ]
    return record


def test_an_award_with_a_title_keeps_its_number_and_identifiers():
    record = funded_record(
        number="755021", identifiers=[{"scheme": "url", "identifier": AWARD_PAGE}]
    )
    values = field(record, "/metadata/funding")["values"]
    assert len(values) == 1
    for piece in ("The Invented Fund", "Mapping Unreal Rivers", "755021", AWARD_PAGE):
        assert piece in values[0]["text"], piece


def test_an_award_from_a_vocabulary_keeps_its_number_too():
    record = funded_record(id="00k4n6c32::755021", number="755021")
    text = texts(record, "/metadata/funding")[0]
    assert "Mapping Unreal Rivers" in text
    assert "Number: 755021" in text


def test_an_award_with_only_a_title_reads_as_the_title():
    text = texts(funded_record(), "/metadata/funding")[0]
    assert "Award: Mapping Unreal Rivers" in text


def test_a_titled_table_that_is_a_field_gives_its_title_then_its_other_parts():
    record = full_record()
    record["custom_fields"]["kcr:award"] = {
        "number": "755021", "title": {"en": "Mapping Unreal Rivers"},
    }
    assert texts(record, "/custom_fields/kcr:award") == [
        "Title: Mapping Unreal Rivers", "Number: 755021",
    ]


def test_a_vocabulary_entry_reads_as_its_name_alone_wherever_it_is():
    record = full_record()
    entry = {
        "id": "cc-by-4.0", "title": {"en": "Creative Commons Attribution 4.0 International"},
        "description": {"en": "Share and adapt with credit."}, "icon": "cc-by-icon",
        "props": {"url": "https://creativecommons.org/licenses/by/4.0/legalcode"},
        "tags": ["recommended"],
    }
    record["custom_fields"]["kcr:chosen"] = entry
    record["custom_fields"]["kcr:choices"] = [entry, {"id": "eng", "title": {"en": "English"}}]
    name = "Creative Commons Attribution 4.0 International"
    assert texts(record, "/custom_fields/kcr:chosen") == [name]
    assert texts(record, "/custom_fields/kcr:choices") == [name, "English"]


def test_a_text_given_only_in_english_reads_as_the_text():
    record = full_record()
    record["custom_fields"]["kcr:note"] = {"en": "Just this."}
    record["custom_fields"]["kcr:thing"] = {"summary": {"en": "In short."}, "size": "small"}
    assert texts(record, "/custom_fields/kcr:note") == ["Just this."]
    assert texts(record, "/custom_fields/kcr:thing") == ["Size: small", "Summary: In short."]


def test_a_vocabulary_licence_with_an_icon_still_reads_as_its_title_alone():
    record = full_record()
    record["metadata"]["rights"][0]["icon"] = "cc-by-icon"
    assert field(record, "/metadata/rights")["values"] == [
        {
            "text": "Creative Commons Attribution 4.0 International",
            "url": "https://creativecommons.org/licenses/by/4.0/legalcode",
        }
    ]


def test_a_licence_of_the_depositor_s_own_keeps_its_description_and_link():
    record = full_record()
    record["metadata"]["rights"] = [
        {
            "title": {"en": "Open Thing Licence"},
            "description": {"en": "Reuse with thanks."},
            "link": "https://licences.example.org/open-thing",
        }
    ]
    values = field(record, "/metadata/rights")["values"]
    assert len(values) == 1
    assert values[0]["url"] == "https://licences.example.org/open-thing"
    assert values[0]["text"].startswith("Open Thing Licence")
    assert "Description: Reuse with thanks." in values[0]["text"]
    assert "https://licences.example.org/open-thing" in values[0]["text"]


def test_a_licence_of_the_depositor_s_own_with_only_a_title_reads_as_the_title():
    record = full_record()
    record["metadata"]["rights"] = [{"title": {"en": "Open Thing Licence"}}]
    assert field(record, "/metadata/rights")["values"] == [
        {"text": "Open Thing Licence", "url": None}
    ]


def test_a_list_gives_one_value_for_each_item():
    record = full_record()
    record["metadata"]["sizes"] = ["24 pages", "3 maps"]
    assert texts(record, "/metadata/sizes") == ["24 pages", "3 maps"]


def test_a_value_that_is_an_address_is_a_link():
    record = full_record()
    record["custom_fields"]["kcr:project_page"] = "https://project.example.org/rivers"
    record["custom_fields"]["meeting:meeting"] = {
        "title": "Unreal Places 2019", "url": "https://meeting.example.org/2019",
    }
    assert field(record, "/custom_fields/kcr:project_page")["values"] == [
        {"text": "https://project.example.org/rivers", "url": "https://project.example.org/rivers"}
    ]
    assert field(record, "/custom_fields/meeting:meeting")["values"] == [
        {"text": "Title: Unreal Places 2019", "url": None},
        {"text": "URL: https://meeting.example.org/2019", "url": "https://meeting.example.org/2019"},
    ]


def test_related_identifiers_say_how_they_are_related():
    record = full_record()
    record["metadata"]["related_identifiers"] = [
        {
            "identifier": "https://data.example.org/sets/9", "scheme": "url",
            "relation_type": {"id": "issupplementedby", "title": {"en": "Is supplemented by"}},
        }
    ]
    values = field(record, "/metadata/related_identifiers")["values"]
    assert values == [
        {
            "text": "Is supplemented by — url: https://data.example.org/sets/9",
            "url": "https://data.example.org/sets/9",
        }
    ]


def test_numbers_and_truths_are_shown_as_text():
    record = full_record()
    record["custom_fields"]["kcr:count"] = 3
    record["custom_fields"]["kcr:peer_reviewed"] = True
    assert texts(record, "/custom_fields/kcr:count") == ["3"]
    assert texts(record, "/custom_fields/kcr:peer_reviewed") == ["yes"]


def test_empty_parts_are_not_fields():
    record = full_record()
    record["metadata"]["description"] = ""
    record["metadata"]["contributors"] = []
    record["metadata"]["subjects"] = None
    record["custom_fields"]["journal:journal"] = {}
    found = pointers(record)
    for pointer in ("/metadata/description", "/metadata/contributors", "/metadata/subjects",
                    "/custom_fields/journal:journal"):
        assert pointer not in found


# --- records with parts missing or unexpected --------------------------------


@pytest.mark.parametrize(
    "record",
    [
        {},
        {"id": "x"},
        {"metadata": {}},
        {"metadata": None, "custom_fields": None, "pids": None, "access": None, "files": None},
        {"metadata": {"creators": [], "identifiers": []}, "custom_fields": {}, "pids": {}},
    ],
)
def test_a_record_with_almost_nothing_is_described_without_error(record):
    described = describe_record(record)
    assert described["fields"] == []
    assert described["files"] == []
    assert isinstance(described["files_note"], str)


def test_parts_of_an_unexpected_shape_are_still_shown():
    record = {
        "metadata": {
            "title": ["A title", "in a list"],
            "creators": ["Just a name", {"person_or_org": "not a table"}, {"role": {"id": "author"}}],
            "identifiers": ["bare", {"identifier": "no scheme"}, {"scheme": "url"}],
            "rights": ["All rights reserved"],
            "resource_type": "plain-id",
        },
        "custom_fields": {"journal:journal": "A journal named as text"},
        "pids": {"doi": "10.5555/bare"},
        "access": "public",
    }
    described = describe_record(record)
    everything = " | ".join(
        value["text"] for f in described["fields"] for value in f["values"]
    )
    for piece in ("A title", "in a list", "Just a name", "not a table", "author", "bare",
                  "no scheme", "All rights reserved", "plain-id", "A journal named as text",
                  "10.5555/bare", "public"):
        assert piece in everything, piece


# --- files -------------------------------------------------------------------


def test_files_have_name_size_type_address_and_kind():
    described = describe_record(full_record())
    assert described["files"] == [
        {
            "name": "map 1.png", "size": 512, "mimetype": "image/png",
            "url": f"{PAGE}/files/map%201.png", "kind": "image",
        },
        {
            "name": "rivers.pdf", "size": 1024, "mimetype": "application/pdf",
            "url": f"{PAGE}/files/rivers.pdf", "kind": "document",
        },
    ]
    assert described["files_note"] == ""


def test_a_file_name_is_percent_encoded_in_its_address():
    record = full_record()
    record["files"]["entries"] = {
        "50% of #1 (final)?.pdf": {"key": "50% of #1 (final)?.pdf", "size": 1,
                                   "mimetype": "application/pdf"},
        "séance.pdf": {"key": "séance.pdf", "size": 1, "mimetype": "application/pdf"},
    }
    urls = [entry["url"] for entry in describe_record(record)["files"]]
    assert urls == [
        f"{PAGE}/files/50%25%20of%20%231%20%28final%29%3F.pdf",
        f"{PAGE}/files/s%C3%A9ance.pdf",
    ]


@pytest.mark.parametrize(
    "mimetype, kind",
    [
        ("image/jpeg", "image"),
        ("image/svg+xml", "image"),
        ("audio/mpeg", "audio"),
        ("video/mp4", "video"),
        ("application/pdf", "document"),
        ("text/plain", "document"),
        ("text/csv", "document"),
        ("application/msword", "document"),
        ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "document"),
        ("application/vnd.openxmlformats-officedocument.presentationml.presentation", "document"),
        ("application/vnd.ms-excel", "document"),
        ("application/vnd.ms-powerpoint", "document"),
        ("application/vnd.oasis.opendocument.text", "document"),
        ("application/rtf", "document"),
        ("application/zip", "other"),
        ("application/octet-stream", "other"),
        ("", "other"),
        (None, "other"),
    ],
)
def test_a_file_s_kind_comes_from_its_type(mimetype, kind):
    record = full_record()
    record["files"]["entries"] = {"thing.bin": {"key": "thing.bin", "size": 9,
                                                "mimetype": mimetype}}
    assert describe_record(record)["files"][0]["kind"] == kind


def test_files_come_in_name_order_whatever_order_the_server_gives():
    record = full_record()
    record["files"]["entries"] = {
        name: {"key": name, "size": 1, "mimetype": "text/plain"}
        for name in ("b.txt", "C.txt", "a.txt")
    }
    assert [entry["name"] for entry in describe_record(record)["files"]] == [
        "a.txt", "b.txt", "C.txt",
    ]


def test_entries_given_as_a_list_are_read_too():
    record = full_record()
    record["files"]["entries"] = [
        {"key": "one.pdf", "size": 10, "mimetype": "application/pdf"},
    ]
    assert describe_record(record)["files"] == [
        {"name": "one.pdf", "size": 10, "mimetype": "application/pdf",
         "url": f"{PAGE}/files/one.pdf", "kind": "document"},
    ]


def test_an_entry_with_parts_missing_is_still_listed():
    record = full_record()
    record["files"]["entries"] = {"bare.dat": {}}
    assert describe_record(record)["files"] == [
        {"name": "bare.dat", "size": None, "mimetype": "", "url": f"{PAGE}/files/bare.dat",
         "kind": "other"},
    ]


def test_a_file_of_a_record_without_a_page_address_has_no_address():
    record = full_record()
    del record["links"]
    assert [entry["url"] for entry in describe_record(record)["files"]] == ["", ""]


def test_restricted_files_the_server_does_not_list_give_a_note():
    record = full_record()
    record["access"]["files"] = "restricted"
    record["files"] = {"enabled": True}
    described = describe_record(record)
    assert described["files"] == []
    assert "restricted" in described["files_note"]
    assert "login" in described["files_note"]


def test_restricted_files_the_server_does_list_are_listed_with_the_note():
    record = full_record()
    record["access"]["files"] = "restricted"
    described = describe_record(record)
    assert [entry["name"] for entry in described["files"]] == ["map 1.png", "rivers.pdf"]
    assert described["files"] == describe_record(full_record())["files"]
    assert "restricted" in described["files_note"]
    assert "login" in described["files_note"]


def test_the_note_on_listed_restricted_files_does_not_say_they_are_not_listed():
    listed = full_record()
    listed["access"]["files"] = "restricted"
    unlisted = full_record()
    unlisted["access"]["files"] = "restricted"
    unlisted["files"] = {"enabled": True}
    assert describe_record(listed)["files_note"] != describe_record(unlisted)["files_note"]
    assert "not listed" not in describe_record(listed)["files_note"]


def test_restricted_files_given_as_an_empty_list_give_the_note_for_unlisted_files():
    record = full_record()
    record["access"]["files"] = "restricted"
    record["files"] = {"enabled": True, "entries": {}}
    unlisted = full_record()
    unlisted["access"]["files"] = "restricted"
    unlisted["files"] = {"enabled": True}
    assert describe_record(record)["files_note"] == describe_record(unlisted)["files_note"]


def test_a_record_whose_files_are_switched_off_says_it_has_none():
    record = full_record()
    record["files"] = {"enabled": False}
    described = describe_record(record)
    assert described["files"] == []
    assert "no files" in described["files_note"]


def test_public_files_with_no_entries_say_the_record_has_none():
    record = full_record()
    record["files"] = {"enabled": True, "count": 0, "entries": {}}
    described = describe_record(record)
    assert described["files"] == []
    assert "no files" in described["files_note"]


def test_a_record_with_no_files_table_at_all_gives_no_files_and_says_so():
    record = full_record()
    del record["files"]
    described = describe_record(record)
    assert described["files"] == []
    assert described["files_note"]


# --- the day the record was made ------------------------------------------------------


def test_the_created_date_is_a_field():
    record = {**full_record(), "created": "2018-02-27T08:26:11.000000+00:00"}

    assert label_for("/created") == "Created"
    assert texts(record, "/created") == ["2018-02-27T08:26:11.000000+00:00"]


def test_the_created_date_comes_straight_after_the_publication_date():
    record = {**full_record(), "created": "2018-02-27T08:26:11.000000+00:00"}

    found = pointers(record)

    assert found.index("/created") == found.index("/metadata/publication_date") + 1


def test_a_record_without_a_created_date_has_no_such_field():
    record = {key: value for key, value in full_record().items() if key != "created"}

    assert "/created" not in pointers(record)


# --- notes -----------------------------------------------------------------

def noted(text):
    record = full_record()
    record["custom_fields"]["kcr:notes"] = text
    return record


def test_notes_kept_as_json_give_one_value_for_each_key():
    record = noted('{"disciplines": "Geography, History", "manuscript_id": "1321"}')
    assert texts(record, "/custom_fields/kcr:notes") == [
        "disciplines: Geography, History", "manuscript_id: 1321",
    ]


def test_notes_that_are_plain_text_are_shown_as_written():
    record = noted("Checked against the print edition.")
    assert texts(record, "/custom_fields/kcr:notes") == ["Checked against the print edition."]


def test_notes_that_only_look_like_json_are_shown_as_written():
    assert texts(noted("{not json"), "/custom_fields/kcr:notes") == ["{not json"]
    assert texts(noted("[1, 2]"), "/custom_fields/kcr:notes") == ["[1, 2]"]
