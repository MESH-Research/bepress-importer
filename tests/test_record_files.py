"""Behavioural tests for choosing a record's files from its archive folder."""

import pytest

from bepress_importer.archive import ArchiveIndex, ArchiveObject
from bepress_importer.profiles import FileSettings
from bepress_importer.record_files import (
    FileOptions,
    FileRef,
    RecordFiles,
    files_block,
    format_size,
    make_keys_unique,
    parse_size,
    plan_record_files,
)

PREFIX = "archive/site/"
S3 = "s3://bkt/archive/site/"
SETTINGS = FileSettings(s3=S3)
SITE = "https://digitalcommons.example.edu"


def plan(objects, shared_folder=False, cover_page_pdfs=False, size_limit=None,
         settings=SETTINGS, **cells):
    """Plan the files of one row; objects is {path under the archive: size}."""
    index = ArchiveIndex(
        (ArchiveObject(PREFIX + path, size) for path, size in objects.items()), PREFIX
    )
    row = {
        "front_end_url": f"{SITE}/fac_journ/1", "has_fulltext": "TRUE",
        "native_filename": "", "supplemental_filenames": "",
    }
    row.update(cells)
    options = FileOptions(index=index, cover_page_pdfs=cover_page_pdfs, size_limit=size_limit)
    return plan_record_files(row, settings, options, shared_folder=shared_folder)


def keys(refs):
    return [ref.key for ref in refs]


PAPER = {
    "fac_journ/1/Paper.pdf": 10, "fac_journ/1/stamped.pdf": 12, "fac_journ/1/metadata.xml": 3,
}


class TestTheMainFile:
    def test_the_authors_file_is_the_records_file(self):
        result = plan(PAPER)
        assert [(ref.key, ref.size, ref.source) for ref in result.entries] == [
            ("Paper.pdf", 10, "s3://bkt/archive/site/fac_journ/1/Paper.pdf")
        ]
        assert result.held_back == [] and result.skipped == [] and result.issues == []
        assert result.folder == "fac_journ/1"

    @pytest.mark.parametrize(
        "url",
        [
            f"{SITE}/fac_journ/1/", f"{SITE}/fac_journ/1?x=1", f"{SITE}/fac_journ/1#top",
            "http://other.host/fac_journ/1", f"  {SITE}/fac_journ/1  ",
        ],
    )
    def test_the_folder_is_the_path_of_the_records_url(self, url):
        assert keys(plan(PAPER, front_end_url=url).entries) == ["Paper.pdf"]

    def test_a_journal_articles_folder_is_nested(self):
        result = plan({"chr/vol2/iss1/7/CHR2_7.pdf": 5}, front_end_url=f"{SITE}/chr/vol2/iss1/7")
        assert [ref.source for ref in result.entries] == [
            "s3://bkt/archive/site/chr/vol2/iss1/7/CHR2_7.pdf"
        ]

    def test_bepress_own_files_are_not_the_records(self):
        objects = {
            "fac_journ/1/Thesis.docx": 10, "fac_journ/1/auto_convert.pdf": 9,
            "fac_journ/1/stamped.pdf": 12, "fac_journ/1/metadata.xml": 3,
        }
        assert keys(plan(objects).entries) == ["Thesis.docx"]

    def test_every_file_the_depositor_uploaded_is_attached_and_pointed_out(self):
        objects = {"fac_journ/1/Slides.pptx": 10, "fac_journ/1/Slides.pdf": 9}
        result = plan(objects)
        assert keys(result.entries) == ["Slides.pdf", "Slides.pptx"]
        assert len(result.issues) == 1

    def test_an_encoded_name_is_decoded_for_kc_works_but_fetched_as_it_is(self):
        result = plan({"fac_journ/1/M%C3%A4nner.pdf": 10})
        assert [(ref.key, ref.source) for ref in result.entries] == [
            ("Männer.pdf", "s3://bkt/archive/site/fac_journ/1/M%C3%A4nner.pdf")
        ]

    def test_a_record_with_no_files_has_none_and_nothing_to_report(self):
        result = plan({"fac_journ/1/metadata.xml": 3}, has_fulltext="FALSE")
        assert result.entries == [] and result.issues == []
        assert files_block(result) == {"enabled": False}



LINK = "https://digitalcommons.example.edu/cgi/viewcontent.cgi?article=1&context=fac_journ"


class TestARecordWithNoDownloadLink:
    """The source site offers no download for such a record: its file is
    still attached, and the record is marked as one whose files are restricted."""

    def test_its_file_is_attached_and_the_record_is_restricted(self):
        result = plan(PAPER, download_url="")
        assert [(ref.key, ref.size, ref.source) for ref in result.entries] == [
            ("Paper.pdf", 10, "s3://bkt/archive/site/fac_journ/1/Paper.pdf")
        ]
        assert result.restricted is True and result.held_back == []

    def test_a_link_of_only_spaces_is_no_link(self):
        assert plan(PAPER, download_url="   ").restricted is True

    def test_a_record_with_a_download_link_is_not_restricted(self):
        result = plan(PAPER, download_url=LINK)
        assert keys(result.entries) == ["Paper.pdf"] and result.restricted is False

    def test_an_export_without_the_column_restricts_nothing(self):
        result = plan(PAPER)
        assert keys(result.entries) == ["Paper.pdf"] and result.restricted is False

    def test_every_main_file_of_the_record_is_attached(self):
        objects = {"fac_journ/1/Interview.WAV": 10, "fac_journ/1/Transcription.pdf": 9}
        result = plan(objects, download_url="")
        assert sorted(keys(result.entries)) == ["Interview.WAV", "Transcription.pdf"]
        assert result.restricted is True

    def test_a_hidden_supplemental_is_still_held_back(self):
        objects = {**PAPER, "fac_journ/1/0-Permission.pdf": 4}
        result = plan(objects, download_url="", supplemental_filenames="[Permission.pdf]")
        assert keys(result.entries) == ["Paper.pdf"]
        assert keys(result.held_back) == ["Permission.pdf"]

    def test_a_file_in_a_folder_marked_as_having_no_full_text_is_restricted_too(self):
        result = plan(PAPER, has_fulltext="FALSE", download_url="")
        assert keys(result.entries) == ["Paper.pdf"] and result.restricted is True

    def test_a_record_with_no_file_is_not_restricted(self):
        result = plan({"fac_journ/1/metadata.xml": 3}, has_fulltext="FALSE", download_url="")
        assert result.entries == [] and result.restricted is False

    def test_a_record_with_only_supplementals_is_not_restricted(self):
        objects = {"fac_journ/1/metadata.xml": 3, "fac_journ/1/0-Data.xlsx": 4}
        result = plan(objects, has_fulltext="FALSE", download_url="",
                      supplemental_filenames="Data.xlsx")
        assert keys(result.entries) == ["Data.xlsx"] and result.restricted is False

    def test_the_cover_page_option_does_not_lift_the_restriction(self):
        result = plan(PAPER, download_url="", cover_page_pdfs=True)
        assert len(result.entries) == 1 and result.restricted is True

    def test_a_file_left_out_for_its_size_leaves_the_record_restricted(self):
        result = plan(PAPER, download_url="", size_limit=5)
        assert result.entries == [] and result.restricted is True

    def test_the_column_can_be_another_one(self):
        settings = FileSettings(s3=S3, download_column="public_link")
        index = ArchiveIndex(
            (ArchiveObject(PREFIX + path, size) for path, size in PAPER.items()), PREFIX
        )
        row = {"front_end_url": f"{SITE}/fac_journ/1", "has_fulltext": "TRUE",
               "native_filename": "", "supplemental_filenames": "", "public_link": "",
               "download_url": LINK}
        assert plan_record_files(row, settings, FileOptions(index=index)).restricted is True


COVERS = FileSettings(s3=S3, cover_column="upload_cover_image")
BOOK_URL = f"{SITE}/books/1"
COVER = {"books/1/Cover.jpg": 10, "books/1/metadata.xml": 3}


class TestARecordWhoseOwnFileIsItsCoverImage:
    """A book with no text deposited can have its cover image as its own
    file. The source site gave no download link because there was nothing to
    download, not because a file was withheld: the image stays public."""

    def cover(self, objects=COVER, settings=COVERS, **cells):
        cells.setdefault("download_url", "")
        cells.setdefault("upload_cover_image", "upload_image")
        return plan(objects, settings=settings, front_end_url=BOOK_URL, **cells)

    def test_the_image_is_attached_and_the_record_is_not_restricted(self):
        result = self.cover()
        assert keys(result.entries) == ["Cover.jpg"] and result.restricted is False
        assert result.issues == []

    @pytest.mark.parametrize("name", ["Cover.JPG", "cover.jpeg", "cover.png", "cover.gif",
                                      "cover.tif", "cover.tiff", "cover.webp"])
    def test_an_image_of_any_usual_kind_is_a_cover(self, name):
        result = self.cover({f"books/1/{name}": 10})
        assert keys(result.entries) == [name] and result.restricted is False

    def test_a_profile_that_names_no_cover_column_restricts_it_as_before(self):
        assert self.cover(settings=SETTINGS).restricted is True

    def test_a_row_the_column_does_not_mark_is_restricted(self):
        assert self.cover(upload_cover_image="").restricted is True
        assert self.cover(upload_cover_image="   ").restricted is True

    def test_an_export_without_the_column_is_restricted(self):
        result = plan(COVER, settings=COVERS, front_end_url=BOOK_URL, download_url="")
        assert result.restricted is True

    def test_a_text_with_no_download_link_is_still_restricted(self):
        result = self.cover({"books/1/Book.pdf": 10}, upload_cover_image="use_pdf")
        assert keys(result.entries) == ["Book.pdf"] and result.restricted is True

    def test_a_text_beside_the_image_is_still_restricted(self):
        result = self.cover({**COVER, "books/1/Book.pdf": 10})
        assert sorted(keys(result.entries)) == ["Book.pdf", "Cover.jpg"]
        assert result.restricted is True

    def test_a_cover_with_a_download_link_is_not_restricted_either(self):
        assert self.cover(download_url=LINK).restricted is False

    def test_a_hidden_supplemental_is_still_held_back(self):
        result = self.cover({**COVER, "books/1/0-Permission.pdf": 4},
                            supplemental_filenames="[Permission.pdf]")
        assert keys(result.entries) == ["Cover.jpg"]
        assert keys(result.held_back) == ["Permission.pdf"]
        assert result.restricted is False


class TestTheCoverPagePdf:
    def test_it_replaces_the_authors_file_under_the_authors_name(self):
        result = plan(PAPER, cover_page_pdfs=True)
        assert [(ref.key, ref.size, ref.source) for ref in result.entries] == [
            ("Paper.pdf", 12, "s3://bkt/archive/site/fac_journ/1/stamped.pdf")
        ]

    def test_it_is_a_pdf_whatever_the_original_was(self):
        objects = {"fac_journ/1/Thesis.docx": 10, "fac_journ/1/stamped.pdf": 12}
        assert keys(plan(objects, cover_page_pdfs=True).entries) == ["Thesis.pdf"]

    def test_a_record_without_one_keeps_its_original(self):
        result = plan({"fac_journ/1/Paper.pdf": 10}, cover_page_pdfs=True)
        assert [ref.source for ref in result.entries] == [
            "s3://bkt/archive/site/fac_journ/1/Paper.pdf"
        ]

    def test_it_replaces_only_the_pdf_of_a_two_file_record(self):
        objects = {
            "fac_journ/1/Interview.WAV": 10, "fac_journ/1/Transcription.pdf": 9,
            "fac_journ/1/stamped.pdf": 12,
        }
        result = plan(objects, cover_page_pdfs=True)
        assert sorted((ref.key, ref.size, ref.source.rsplit("/", 1)[1])
                      for ref in result.entries) == [
            ("Interview.WAV", 10, "Interview.WAV"),
            ("Transcription.pdf", 12, "stamped.pdf"),
        ]

    def test_the_other_file_keeps_its_name_when_it_shares_the_pdfs_stem(self):
        objects = {
            "fac_journ/1/Slides.pptx": 10, "fac_journ/1/Slides.pdf": 9,
            "fac_journ/1/stamped.pdf": 12,
        }
        result = plan(objects, cover_page_pdfs=True)
        assert sorted((ref.key, ref.size) for ref in result.entries) == [
            ("Slides.pdf", 12), ("Slides.pptx", 10)
        ]

    @pytest.mark.parametrize(
        "names", [("One.pdf", "Two.pdf"), ("Talk.pptx", "Notes.docx")]
    )
    def test_it_is_not_used_when_it_cannot_be_matched_to_one_of_several_files(self, names):
        objects = {f"fac_journ/1/{name}": 10 for name in names}
        objects["fac_journ/1/stamped.pdf"] = 12
        result = plan(objects, cover_page_pdfs=True)
        assert sorted(keys(result.entries)) == sorted(names)
        assert all(not ref.source.endswith("stamped.pdf") for ref in result.entries)
        assert result.issues

    def test_supplementals_are_still_attached(self):
        objects = {**PAPER, "fac_journ/1/0-Data.xlsx": 4}
        result = plan(objects, cover_page_pdfs=True, supplemental_filenames="Data.xlsx")
        assert keys(result.entries) == ["Paper.pdf", "Data.xlsx"]

    def test_it_is_used_when_it_is_the_only_file_there_is(self):
        result = plan({"fac_journ/1/stamped.pdf": 12, "fac_journ/1/metadata.xml": 3})
        assert [(ref.key, ref.source) for ref in result.entries] == [
            ("fac_journ_1.pdf", "s3://bkt/archive/site/fac_journ/1/stamped.pdf")
        ]
        assert len(result.issues) == 1


class TestSupplementals:
    def test_a_public_one_is_attached_without_its_number(self):
        objects = {**PAPER, "fac_journ/1/0-Data.xlsx": 4}
        result = plan(objects, supplemental_filenames="Data.xlsx")
        assert [(ref.key, ref.source) for ref in result.entries] == [
            ("Paper.pdf", "s3://bkt/archive/site/fac_journ/1/Paper.pdf"),
            ("Data.xlsx", "s3://bkt/archive/site/fac_journ/1/0-Data.xlsx"),
        ]
        assert result.held_back == []

    def test_a_hidden_one_is_held_back(self):
        objects = {**PAPER, "fac_journ/1/0-Permission.pdf": 4}
        result = plan(objects, supplemental_filenames="[Permission.pdf]")
        assert keys(result.entries) == ["Paper.pdf"]
        assert [(ref.key, ref.size, ref.source) for ref in result.held_back] == [
            ("Permission.pdf", 4, "s3://bkt/archive/site/fac_journ/1/0-Permission.pdf")
        ]
        assert result.issues == []

    def test_one_the_inventory_does_not_name_is_held_back_and_reported(self):
        objects = {**PAPER, "fac_journ/1/0-Mystery.pdf": 4}
        result = plan(objects)
        assert keys(result.entries) == ["Paper.pdf"]
        assert keys(result.held_back) == ["Mystery.pdf"]
        assert len(result.issues) == 1

    def test_one_listed_both_hidden_and_public_is_held_back_and_reported(self):
        objects = {**PAPER, "fac_journ/1/0-Talk.mp3": 4}
        result = plan(objects, supplemental_filenames="[Talk.mp3], Talk.mp3")
        assert keys(result.entries) == ["Paper.pdf"]
        assert keys(result.held_back) == ["Talk.mp3"]
        assert len(result.issues) == 1

    def test_supplementals_come_in_the_archives_order(self):
        objects = {f"fac_journ/1/{n}-Part{n}.pdf": 1 for n in (10, 2, 0)}
        result = plan(
            objects, has_fulltext="FALSE",
            supplemental_filenames="Part0.pdf, Part2.pdf, Part10.pdf",
        )
        assert keys(result.entries) == ["Part0.pdf", "Part2.pdf", "Part10.pdf"]

    def test_one_named_like_the_main_file_keeps_its_number(self):
        objects = {**PAPER, "fac_journ/1/0-Paper.pdf": 4}
        result = plan(objects, supplemental_filenames="Paper.pdf")
        assert keys(result.entries) == ["Paper.pdf", "0-Paper.pdf"]

    def test_two_of_the_same_name_do_not_overwrite_each_other(self):
        objects = {"fac_journ/1/0-Talk.mp3": 4, "fac_journ/1/1-Talk.mp3": 5}
        result = plan(objects, has_fulltext="FALSE", supplemental_filenames="[Talk.mp3], [Talk.mp3]")
        assert keys(result.held_back) == ["Talk.mp3", "1-Talk.mp3"]

    def test_a_record_with_only_supplementals_has_files(self):
        result = plan(
            {"fac_journ/1/0-Data.xlsx": 4}, has_fulltext="FALSE",
            supplemental_filenames="Data.xlsx",
        )
        assert keys(result.entries) == ["Data.xlsx"] and result.issues == []


class TestFilesThatCannotBeFound:
    def test_a_full_text_with_no_url_is_reported(self):
        result = plan(PAPER, front_end_url="")
        assert result.entries == [] and len(result.issues) == 1
        assert result.folder is None

    def test_a_full_text_with_no_folder_is_reported(self):
        result = plan(PAPER, front_end_url=f"{SITE}/fac_journ/999")
        assert result.entries == [] and len(result.issues) == 1

    def test_a_full_text_whose_folder_has_only_its_metadata_is_reported(self):
        result = plan({"fac_journ/1/metadata.xml": 3})
        assert result.entries == [] and len(result.issues) == 1

    def test_supplementals_that_cannot_be_located_are_reported(self):
        result = plan(PAPER, front_end_url="", has_fulltext="FALSE", supplemental_filenames="A.pdf")
        assert len(result.issues) == 1

    def test_a_record_claiming_nothing_and_having_no_url_is_fine(self):
        result = plan(PAPER, front_end_url="", has_fulltext="FALSE")
        assert result.issues == [] and files_block(result) == {"enabled": False}

    def test_a_file_in_the_folder_of_a_record_that_claims_none_is_attached_and_reported(self):
        result = plan(PAPER, has_fulltext="FALSE")
        assert keys(result.entries) == ["Paper.pdf"] and len(result.issues) == 1

    @pytest.mark.parametrize("claim", ["true", "True", " TRUE "])
    def test_the_full_text_claim_is_read_whatever_its_case(self, claim):
        assert len(plan({"fac_journ/1/metadata.xml": 3}, has_fulltext=claim).issues) == 1


SHARED = {"fac_conf/2/ASLE2011.pdf": 10, "fac_conf/2/Sirsi2005.ppt": 20}


class TestTwoRecordsInOneFolder:
    def test_each_takes_the_file_its_row_names(self):
        url = f"{SITE}/fac_conf/2"
        first = plan(SHARED, shared_folder=True, front_end_url=url,
                     native_filename="Sirsi2005.ppt")
        second = plan(SHARED, shared_folder=True, front_end_url=url,
                      native_filename="ASLE2011.pdf")
        assert keys(first.entries) == ["Sirsi2005.ppt"] and first.issues == []
        assert keys(second.entries) == ["ASLE2011.pdf"]

    def test_the_rows_name_is_compared_as_the_archive_writes_it(self):
        result = plan(
            {"fac_conf/2/My_Talk__1_.ppt": 10, "fac_conf/2/Other.pdf": 20}, shared_folder=True,
            front_end_url=f"{SITE}/fac_conf/2", native_filename="My Talk (1).ppt",
        )
        assert keys(result.entries) == ["My_Talk__1_.ppt"]

    def test_a_row_naming_none_of_the_files_gets_them_all_and_is_reported(self):
        result = plan(SHARED, shared_folder=True, front_end_url=f"{SITE}/fac_conf/2",
                      native_filename="Unknown.doc")
        assert keys(result.entries) == ["ASLE2011.pdf", "Sirsi2005.ppt"]
        assert result.issues


FILM = {"fac_journ/1/Film.mov": 150, "fac_journ/1/0-Notes.pdf": 50}


class TestSizeLimit:
    def test_a_file_over_the_limit_is_skipped_with_the_reason(self):
        result = plan(FILM, size_limit=100, supplemental_filenames="Notes.pdf")
        assert keys(result.entries) == ["Notes.pdf"]
        assert [(ref.key, ref.size, ref.source, reason) for ref, reason in result.skipped] == [
            ("Film.mov", 150, "s3://bkt/archive/site/fac_journ/1/Film.mov",
             "larger than the size limit of 100 bytes")
        ]

    def test_a_file_of_exactly_the_limit_is_kept(self):
        result = plan(FILM, size_limit=150, supplemental_filenames="Notes.pdf")
        assert keys(result.entries) == ["Film.mov", "Notes.pdf"] and result.skipped == []

    def test_no_limit_skips_nothing(self):
        assert plan(FILM, supplemental_filenames="Notes.pdf").skipped == []

    def test_a_hidden_file_over_the_limit_is_skipped_rather_than_held_back(self):
        objects = {"fac_journ/1/Paper.pdf": 10, "fac_journ/1/0-Raw.wav": 500}
        result = plan(objects, size_limit=100, supplemental_filenames="[Raw.wav]")
        assert result.held_back == [] and keys(ref for ref, _ in result.skipped) == ["Raw.wav"]

    def test_a_record_whose_every_file_is_skipped_is_sent_without_files(self):
        result = plan({"fac_journ/1/Film.mov": 150}, size_limit=100)
        block = files_block(result)
        assert block["enabled"] is False and "entries" not in block
        assert block["skipped"] == [
            {"key": "Film.mov", "size": 150, "source": "s3://bkt/archive/site/fac_journ/1/Film.mov",
             "reason": "larger than the size limit of 100 bytes"}
        ]

    def test_skipping_a_file_is_not_an_issue(self):
        assert plan({"fac_journ/1/Film.mov": 150}, size_limit=100).issues == []


def a_plan(folder, *names):
    return RecordFiles(
        entries=[FileRef(name, 1, f"{S3}{folder}/{name}", "original") for name in names],
        folder=folder,
    )


class TestMakeKeysUnique:
    def test_a_name_several_records_share_gets_each_records_folder(self):
        plans = [
            a_plan("honors_theses/1", "VIEW.pdf"), a_plan("honors_theses/2", "VIEW.pdf"),
            a_plan("honors_theses/3", "Other.pdf"),
        ]
        make_keys_unique(plans)
        assert [keys(p.entries) for p in plans] == [
            ["honors_theses_1_VIEW.pdf"], ["honors_theses_2_VIEW.pdf"], ["Other.pdf"]
        ]

    def test_the_source_and_size_are_untouched(self):
        plans = [a_plan("t/1", "VIEW.pdf"), a_plan("t/2", "VIEW.pdf")]
        make_keys_unique(plans)
        assert plans[0].entries[0].source == f"{S3}t/1/VIEW.pdf"
        assert plans[0].entries[0].size == 1

    def test_a_nested_folder_is_written_with_underscores(self):
        plans = [a_plan("chr/vol2/iss1/7", "Acknowledgements.pdf"),
                 a_plan("chr/vol3/iss1/2", "Acknowledgements.pdf")]
        make_keys_unique(plans)
        assert keys(plans[0].entries) == ["chr_vol2_iss1_7_Acknowledgements.pdf"]

    def test_names_that_differ_only_in_case_are_told_apart_too(self):
        plans = [a_plan("t/1", "View.pdf"), a_plan("t/2", "VIEW.pdf")]
        make_keys_unique(plans)
        assert [keys(p.entries) for p in plans] == [["t_1_View.pdf"], ["t_2_VIEW.pdf"]]

    def test_a_name_stays_told_apart_when_the_other_file_is_skipped_for_its_size(self):
        big = RecordFiles(
            skipped=[(FileRef("VIEW.pdf", 9, f"{S3}t/1/VIEW.pdf", "original"), "too big")],
            folder="t/1",
        )
        small = a_plan("t/2", "VIEW.pdf")
        make_keys_unique([big, small])
        assert keys(small.entries) == ["t_2_VIEW.pdf"]
        assert big.skipped[0][0].key == "t_1_VIEW.pdf"

    def test_files_held_back_keep_their_names(self):
        first = a_plan("t/1", "Paper.pdf")
        second = a_plan("t/2", "Essay.pdf")
        for held in (first, second):
            held.held_back.append(FileRef("Permission.pdf", 1, "s", "hidden supplemental"))
        make_keys_unique([first, second])
        assert keys(first.held_back) == ["Permission.pdf"]

    def test_two_records_in_one_folder_still_get_names_of_their_own(self):
        first = a_plan("fac_conf/2", "ASLE2011.pdf", "Sirsi2005.ppt")
        second = a_plan("fac_conf/2", "ASLE2011.pdf", "Sirsi2005.ppt")
        first.record_id, second.record_id = "101", "102"
        make_keys_unique([first, second])
        names = keys(first.entries) + keys(second.entries)
        assert len({name.casefold() for name in names}) == 4
        assert all(name.endswith(("ASLE2011.pdf", "Sirsi2005.ppt")) for name in names)

    def test_a_name_made_by_telling_two_apart_cannot_land_on_a_third_records(self):
        plans = [a_plan("a/1", "VIEW.pdf"), a_plan("a/2", "VIEW.pdf"),
                 a_plan("a/3", "a_1_VIEW.pdf")]
        for number, made in enumerate(plans):
            made.record_id = str(number + 1)
        make_keys_unique(plans)
        names = [name for made in plans for name in keys(made.entries)]
        assert len({name.casefold() for name in names}) == 3

    def test_records_without_an_id_are_still_told_apart(self):
        plans = [a_plan("t/1", "VIEW.pdf"), a_plan("t/1", "VIEW.pdf")]
        make_keys_unique(plans)
        assert len({keys(made.entries)[0].casefold() for made in plans}) == 2

    def test_telling_apart_gives_the_same_names_every_time(self):
        def made():
            plans = [a_plan("t/1", "VIEW.pdf"), a_plan("t/1", "VIEW.pdf")]
            plans[0].record_id, plans[1].record_id = "5", "6"
            make_keys_unique(plans)
            return [keys(one.entries) for one in plans]

        assert made() == made()


class TestFilesBlock:
    def test_entries_are_keyed_by_name_with_size_and_source(self):
        block = files_block(plan(PAPER))
        assert block == {
            "enabled": True,
            "entries": {
                "Paper.pdf": {
                    "key": "Paper.pdf", "size": 10,
                    "source": "s3://bkt/archive/site/fac_journ/1/Paper.pdf",
                }
            },
        }

    def test_held_back_files_are_listed_apart(self):
        objects = {**PAPER, "fac_journ/1/0-Permission.pdf": 4}
        block = files_block(plan(objects, supplemental_filenames="[Permission.pdf]"))
        assert block["held_back"] == [
            {"key": "Permission.pdf", "size": 4,
             "source": "s3://bkt/archive/site/fac_journ/1/0-Permission.pdf"}
        ]
        assert list(block["entries"]) == ["Paper.pdf"]

    def test_a_record_with_only_hidden_files_sends_none(self):
        block = files_block(plan(
            {"fac_journ/1/0-Permission.pdf": 4}, has_fulltext="FALSE",
            supplemental_filenames="[Permission.pdf]",
        ))
        assert block["enabled"] is False and "entries" not in block and block["held_back"]


class TestSizes:
    @pytest.mark.parametrize(
        "text, size",
        [
            ("500MB", 500_000_000), ("2GB", 2_000_000_000), ("1.5GiB", 1_610_612_736),
            ("100", 100), ("2 gb", 2_000_000_000), ("10kb", 10_000), ("1MiB", 1_048_576),
            ("3TB", 3_000_000_000_000), ("250M", 250_000_000), ("1G", 1_000_000_000),
            (" 7B ", 7),
        ],
    )
    def test_a_size_is_read_with_its_unit(self, text, size):
        assert parse_size(text) == size

    @pytest.mark.parametrize("text", ["big", "", "MB", "-5MB", "5XB", "1.2.3GB"])
    def test_anything_else_is_refused(self, text):
        with pytest.raises(ValueError):
            parse_size(text)

    @pytest.mark.parametrize(
        "size, text",
        [
            (7_235_000_000, "7.2 GB"), (591_212, "591 KB"), (2_000_000_000, "2 GB"),
            (100, "100 bytes"), (1_500_000, "1.5 MB"), (0, "0 bytes"),
            (500_000_000, "500 MB"), (3_000_000_000_000, "3 TB"),
        ],
    )
    def test_a_size_is_written_for_people(self, size, text):
        assert format_size(size) == text
