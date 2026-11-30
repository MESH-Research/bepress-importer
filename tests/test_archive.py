"""Behavioural tests for the Bepress Archive layout: listings and naming rules."""

import pytest

from bepress_importer.archive import (
    ArchiveIndex,
    ArchiveObject,
    classify,
    parse_listing,
    sanitise,
    supplemental_standing,
)

PREFIX = "archive/site/"


def index(*names_and_sizes):
    return ArchiveIndex(
        (ArchiveObject(PREFIX + name, size) for name, size in names_and_sizes), PREFIX
    )


class TestParseListing:
    def test_each_line_is_an_object_with_its_key_and_size(self):
        text = (
            "2026-09-09 01:44:19     591212 archive/x/fac_journ/1293/Paper.pdf\n"
            "2026-09-09 01:04:03       4231 archive/x/fac_journ/1293/metadata.xml\n"
        )
        assert parse_listing(text) == [
            ArchiveObject("archive/x/fac_journ/1293/Paper.pdf", 591212),
            ArchiveObject("archive/x/fac_journ/1293/metadata.xml", 4231),
        ]

    def test_a_key_with_spaces_comes_back_whole(self):
        text = "2026-09-09 01:44:19     591212 archive/x/fac_journ/1293/a b  c.pdf\n"
        assert parse_listing(text) == [
            ArchiveObject("archive/x/fac_journ/1293/a b  c.pdf", 591212)
        ]

    def test_blank_lines_are_passed_over(self):
        text = "\n2026-09-09 01:44:19 10 a/b.pdf\n\n"
        assert parse_listing(text) == [ArchiveObject("a/b.pdf", 10)]

    def test_an_empty_listing_has_no_objects(self):
        assert parse_listing("") == []

    def test_windows_line_endings_do_not_end_up_in_the_key(self):
        assert parse_listing("2026-09-09 01:44:19 10 a/b.pdf\r\n") == [
            ArchiveObject("a/b.pdf", 10)
        ]

    def test_a_line_that_is_not_a_listing_line_is_reported_with_its_number(self):
        text = "2026-09-09 01:44:19 10 a/b.pdf\nAccess Denied\n"
        with pytest.raises(ValueError, match="line 2"):
            parse_listing(text)

    def test_a_folder_summary_line_is_not_an_object(self):
        # `aws s3 ls` without --recursive prints "PRE name/" lines
        with pytest.raises(ValueError, match="line 1"):
            parse_listing("                           PRE fac_journ/\n")


class TestArchiveIndex:
    def test_a_folder_gives_its_own_objects_by_name(self):
        archive = index(
            ("fac_journ/1293/Paper.pdf", 10), ("fac_journ/1293/metadata.xml", 2),
            ("fac_journ/12930/Other.pdf", 7), ("fac_journ/1293/posters/1/Poster.pdf", 9),
        )
        assert archive.folder("fac_journ/1293") == {"Paper.pdf": 10, "metadata.xml": 2}

    def test_nested_folders_are_found_by_their_whole_path(self):
        archive = index(("chr/vol2/iss1/7/CHR2_7.pdf", 5))
        assert archive.folder("chr/vol2/iss1/7") == {"CHR2_7.pdf": 5}

    def test_a_path_with_no_objects_is_not_a_folder(self):
        archive = index(("fac_journ/1293/Paper.pdf", 10))
        assert archive.folder("fac_journ/9") is None
        assert archive.folder("fac_journ") is None

    def test_slashes_around_the_path_do_not_matter(self):
        archive = index(("fac_journ/1293/Paper.pdf", 10))
        assert archive.folder("/fac_journ/1293/") == {"Paper.pdf": 10}

    def test_objects_outside_the_prefix_are_ignored(self):
        archive = ArchiveIndex(
            [
                ArchiveObject("archive/site/fac_journ/1/Paper.pdf", 10),
                ArchiveObject("archive/other-site/fac_journ/1/Stray.pdf", 11),
                ArchiveObject("fac_journ/1/Stray.pdf", 12),
            ],
            PREFIX,
        )
        assert archive.folder("fac_journ/1") == {"Paper.pdf": 10}

    def test_an_object_at_the_top_of_the_archive_belongs_to_no_record(self):
        archive = index(("archive_manifest.json", 99), ("fac_journ/1/Paper.pdf", 10))
        assert archive.folder("") is None

    def test_a_prefix_given_without_its_slash_is_the_same_prefix(self):
        archive = ArchiveIndex(
            [ArchiveObject("archive/site/fac_journ/1/Paper.pdf", 10)], "archive/site"
        )
        assert archive.folder("fac_journ/1") == {"Paper.pdf": 10}

    def test_a_bucket_with_no_prefix_is_indexed_from_its_root(self):
        archive = ArchiveIndex([ArchiveObject("fac_journ/1/Paper.pdf", 10)], "")
        assert archive.folder("fac_journ/1") == {"Paper.pdf": 10}


class TestSanitise:
    @pytest.mark.parametrize(
        "name, expected",
        [
            ("Law, Culture-2013 (1).pdf", "Law__Culture_2013__1_.pdf"),
            ("Listen Rama's Wife.pdf", "Listen_Rama_s_Wife.pdf"),
            ("Sealfie 5.0#1 (1).docx", "Sealfie_5.0_1__1_.docx"),
            ("already_fine.v2.PDF", "already_fine.v2.PDF"),
        ],
    )
    def test_characters_the_archive_does_not_keep_become_underscores(self, name, expected):
        assert sanitise(name) == expected

    @pytest.mark.parametrize(
        "name",
        [
            "http://host/physics/papers/aj_730_1_39.pdf",
            "https://www.host.edu/tlt014/aj_730_1_39.pdf",
        ],
    )
    def test_a_file_given_as_a_link_is_known_by_its_last_segment(self, name):
        assert sanitise(name) == "aj_730_1_39.pdf"


class TestClassify:
    def test_a_folders_objects_are_sorted_by_what_their_names_say(self):
        files = classify(
            {
                "metadata.xml": 1, "stamped.pdf": 2, "auto_convert.pdf": 3,
                "Thesis.docx": 4, "0-Data.xlsx": 5, "1_viruses.pdf": 6,
            }
        )
        assert files.main == {"Thesis.docx": 4, "1_viruses.pdf": 6}
        assert files.stamped == 2
        assert files.supplementals == {"0-Data.xlsx": 5}

    def test_a_folder_with_only_its_metadata_has_no_files(self):
        files = classify({"metadata.xml": 1})
        assert (files.main, files.stamped, files.supplementals) == ({}, None, {})

    def test_supplementals_with_long_numbers_are_still_supplementals(self):
        assert classify({"22-23_Subject_Index.pdf": 9}).supplementals == {
            "22-23_Subject_Index.pdf": 9
        }


HANSEL = "[Hansel, Cianfrocca 2023 - Permission.pdf], Hansel, Cianfrocca 2023 - Report.pdf"
LONG = (
    "[Permissions - Analyzing Transportation Amenities in the City of Shamokin.pdf], "
    "Research Symposium Poster - Analyzing Transportation Amenities, Shamokin.pdf"
)


class TestSupplementalStanding:
    def test_a_name_the_inventory_brackets_is_hidden(self):
        name = "0-Hansel__Cianfrocca_2023___Permission.pdf"
        assert supplemental_standing(name, HANSEL) == "hidden"

    def test_a_name_the_inventory_lists_plainly_is_public(self):
        name = "1-Hansel__Cianfrocca_2023___Report.pdf"
        assert supplemental_standing(name, HANSEL) == "public"

    def test_a_long_name_the_archive_cut_short_is_still_recognised(self):
        hidden = "0-Permissions___Analyzing_Transportation_Amenities_in.pdf"
        public = "1-Research_Symposium_Poster___Analyzing_Transportat.pdf"
        assert supplemental_standing(hidden, LONG) == "hidden"
        assert supplemental_standing(public, LONG) == "public"

    def test_a_short_name_is_never_taken_for_the_start_of_a_longer_one(self):
        # archive names are only cut when they are long
        assert supplemental_standing("0-Report.pdf", "[Report - Permission.pdf]") == "unnamed"
        assert supplemental_standing("0-Report.pdf", "Report - Final.pdf") == "unnamed"

    def test_a_file_the_inventory_does_not_name_is_unnamed(self):
        assert supplemental_standing("2-Something_Else.pdf", HANSEL) == "unnamed"
        assert supplemental_standing("0-Anything.pdf", "") == "unnamed"

    def test_part_of_another_files_name_is_not_a_name(self):
        column = "[Final Report.pdf], My Report.pdf"
        assert supplemental_standing("0-Report.pdf", column) == "unnamed"
        assert supplemental_standing("0-My.pdf", column) == "unnamed"

    def test_the_extension_has_to_agree(self):
        assert supplemental_standing("0-Report.pdf", "[Report.docx], Report.pdf") == "public"
        cut = "0-Permissions___Analyzing_Transportation_Amenities_in.docx"
        assert supplemental_standing(cut, LONG) == "unnamed"

    def test_the_position_in_the_column_is_not_the_number_on_the_object(self):
        column = "Tables.xlsx, [Permission.pdf]"
        assert supplemental_standing("0-Permission.pdf", column) == "hidden"
        assert supplemental_standing("1-Tables.xlsx", column) == "public"

    def test_several_hidden_names_are_each_recognised(self):
        column = "[23 Subject Index.pdf], [22 Author Index.pdf], 01 Cover.pdf"
        assert supplemental_standing("21-22_Author_Index.pdf", column) == "hidden"
        assert supplemental_standing("0-01_Cover.pdf", column) == "public"

    def test_a_public_name_with_commas_in_it_is_one_name(self):
        column = "Chen 2017, The State, the Gentry, and Local Institutions.pdf, [Form.pdf]"
        name = "0-Chen_2017__The_State__the_Gentry__and_Local_Institutions.pdf"
        assert supplemental_standing(name, column) == "public"

    def test_a_public_file_is_not_hidden_by_a_hidden_file_whose_name_begins_the_same(self):
        column = "[Report - Permission.pdf], Report.pdf"
        assert supplemental_standing("1-Report.pdf", column) == "public"
        assert supplemental_standing("0-Report___Permission.pdf", column) == "hidden"

    def test_a_name_listed_both_hidden_and_public_cannot_be_told_apart(self):
        column = "[Music Social Justice.mp3], Music Social Justice.mp3"
        assert supplemental_standing("0-Music_Social_Justice.mp3", column) == "ambiguous"

    def test_a_cut_name_that_begins_a_hidden_and_a_public_name_cannot_be_told_apart(self):
        column = (
            "201602GEOG218_01 - Permission to share your work on Community Cohesion - 2.pdf, "
            "[201602GEOG218_01 - Permission to share your work on Community Cohesion - 1.pdf]"
        )
        name = "0-201602GEOG218_01___Permission_to_share_your_.pdf"
        assert supplemental_standing(name, column) == "ambiguous"

    def test_a_whole_public_name_that_also_begins_a_longer_hidden_name_cannot_be_told_apart(self):
        # the hidden file's name may have been cut down to exactly the public one
        column = (
            "[Analyzing Transportation Amenities in Shamokin - Permission.pdf], "
            "Analyzing Transportation Amenities in Shamokin.pdf"
        )
        name = "0-Analyzing_Transportation_Amenities_in_Shamokin.pdf"
        assert supplemental_standing(name, column) == "ambiguous"
