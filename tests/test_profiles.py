"""Behavioural tests for TOML profile loading, validation and sheet matching."""

from pathlib import Path

import pytest

from bepress_importer.profiles import ProfileError, load_profile

FIXTURES = Path(__file__).parent / "fixtures"
MINI = FIXTURES / "mini_profile.toml"


def write_profile(tmp_path, body: str) -> Path:
    path = tmp_path / "p.toml"
    path.write_text(body)
    return path


def test_loads_profile_name_and_defaults():
    profile = load_profile(MINI)
    assert profile.name == "mini"
    assert profile.defaults.record_id_column == "context_key"
    assert profile.defaults.url_column == "calc_url"
    assert profile.defaults.files_enabled is False
    assert profile.defaults.season_style == "edtf-season"
    assert profile.defaults.authors.prefix == "author"
    assert profile.defaults.authors.max == 5


def test_exact_sheet_matching():
    profile = load_profile(MINI)
    sheet = profile.match_sheet("mini")
    assert sheet is not None
    assert sheet.collection == "mini_collection"


def test_glob_sheet_matching():
    profile = load_profile(MINI)
    assert profile.match_sheet("Theses 2024") is not None
    assert profile.match_sheet("Theses 2024").resource_type.constant == "textDocument-thesis"


def test_unmatched_sheet_returns_none():
    profile = load_profile(MINI)
    assert profile.match_sheet("Unknown Sheet") is None


def test_field_mappings_parsed_in_order():
    sheet = load_profile(MINI).match_sheet("mini")
    assert [f.source for f in sheet.fields] == ["title", "abstract", "publication_date"]
    title = sheet.fields[0]
    assert title.target == "/metadata/title"
    assert title.required is True
    assert title.transform is None
    date = sheet.fields[2]
    assert date.transform == "edtf_date"
    assert date.args == {"season_column": "season"}


def test_resource_type_map_and_default():
    sheet = load_profile(MINI).match_sheet("mini")
    assert sheet.resource_type.column == "document_type"
    assert sheet.resource_type.map["article"] == "textDocument-journalArticle"
    assert sheet.resource_type.default == "textDocument-journalArticle"


def test_journal_composite_parsed():
    sheet = load_profile(MINI).match_sheet("mini")
    assert sheet.journal.title == "src_journal"
    assert sheet.journal.volume == "volnum"
    assert sheet.journal.pages_first == "fpage"
    assert sheet.journal.pages_last == "lpage"


def test_contributors_parsed():
    sheet = load_profile(MINI).match_sheet("Theses 2024")
    assert sheet.contributors.prefix == "advisor"
    assert sheet.contributors.max == 3
    assert sheet.contributors.role == "committeeMember"


def test_constants_parsed():
    sheet = load_profile(MINI).match_sheet("mini")
    assert sheet.constants == {"/custom_fields/kcr:sponsoring_institution": "Test University"}


def test_missing_profile_name_is_an_error(tmp_path):
    path = write_profile(tmp_path, '[[sheet]]\nmatch = "x"\n')
    with pytest.raises(ProfileError, match="name"):
        load_profile(path)


def test_target_without_leading_slash_is_an_error(tmp_path):
    path = write_profile(
        tmp_path,
        '[profile]\nname = "p"\n[[sheet]]\nmatch = "x"\n'
        '[[sheet.field]]\nsource = "title"\ntarget = "metadata/title"\n',
    )
    with pytest.raises(ProfileError, match="metadata/title"):
        load_profile(path)


def test_duplicate_targets_are_an_error(tmp_path):
    path = write_profile(
        tmp_path,
        '[profile]\nname = "p"\n[[sheet]]\nmatch = "x"\n'
        '[[sheet.field]]\nsource = "a"\ntarget = "/metadata/title"\n'
        '[[sheet.field]]\nsource = "b"\ntarget = "/metadata/title"\n',
    )
    with pytest.raises(ProfileError, match="/metadata/title"):
        load_profile(path)


def test_unknown_transform_is_an_error_when_registry_given(tmp_path):
    path = write_profile(
        tmp_path,
        '[profile]\nname = "p"\n[[sheet]]\nmatch = "x"\n'
        '[[sheet.field]]\nsource = "a"\ntarget = "/metadata/title"\ntransform = "no_such"\n',
    )
    with pytest.raises(ProfileError, match="no_such"):
        load_profile(path, known_transforms={"edtf_date", "split"})


def test_unknown_transform_allowed_without_registry(tmp_path):
    path = write_profile(
        tmp_path,
        '[profile]\nname = "p"\n[[sheet]]\nmatch = "x"\n'
        '[[sheet.field]]\nsource = "a"\ntarget = "/metadata/title"\ntransform = "no_such"\n',
    )
    profile = load_profile(path)
    assert profile.sheets[0].fields[0].transform == "no_such"


def test_duplicate_targets_allowed_when_all_declare_append(tmp_path):
    path = write_profile(
        tmp_path,
        '[profile]\nname = "p"\n[[sheet]]\nmatch = "x"\n'
        '[[sheet.field]]\nsource = "doi"\ntarget = "/metadata/identifiers"\nappend = true\n'
        '[[sheet.field]]\nsource = "isbn"\ntarget = "/metadata/identifiers"\nappend = true\n',
    )
    sheet = load_profile(path).sheets[0]
    assert [f.source for f in sheet.fields] == ["doi", "isbn"]


def test_duplicate_targets_rejected_when_append_missing_on_one(tmp_path):
    path = write_profile(
        tmp_path,
        '[profile]\nname = "p"\n[[sheet]]\nmatch = "x"\n'
        '[[sheet.field]]\nsource = "doi"\ntarget = "/metadata/identifiers"\nappend = true\n'
        '[[sheet.field]]\nsource = "isbn"\ntarget = "/metadata/identifiers"\n',
    )
    with pytest.raises(ProfileError, match="append"):
        load_profile(path)


def test_row_filter_parsed(tmp_path):
    path = write_profile(
        tmp_path,
        '[profile]\nname = "p"\n[[sheet]]\nmatch = "x"\n'
        '[sheet.filter]\ncolumn = "state"\nkeep = ["published"]\n',
    )
    sheet = load_profile(path).sheets[0]
    assert sheet.filter.column == "state"
    assert sheet.filter.keep == ("published",)


def test_row_filter_requires_column_and_keep(tmp_path):
    path = write_profile(
        tmp_path,
        '[profile]\nname = "p"\n[[sheet]]\nmatch = "x"\n[sheet.filter]\ncolumn = "state"\n',
    )
    with pytest.raises(ProfileError, match="filter"):
        load_profile(path)


def test_resource_type_requires_column_or_constant(tmp_path):
    path = write_profile(
        tmp_path,
        '[profile]\nname = "p"\n[[sheet]]\nmatch = "x"\n[sheet.resource_type]\ndefault = "d"\n',
    )
    with pytest.raises(ProfileError, match="resource_type"):
        load_profile(path)


AFFILIATION_PROFILE = """
[profile]
name = "p"
[defaults.affiliations]
ror_lookup = true
[defaults.affiliations.ror_ids]
"00fc1qt65" = ["Bucknell University", "Bucknell"]
[[sheet]]
match = "x"
"""


class TestAffiliationSettings:
    def test_fixed_ror_ids_and_lookup_settings_are_read(self, tmp_path):
        settings = load_profile(write_profile(tmp_path, AFFILIATION_PROFILE)).defaults.affiliations
        assert dict(settings.ror_ids) == {"00fc1qt65": ("Bucknell University", "Bucknell")}
        assert settings.ror_lookup is True

    def test_lookups_are_off_unless_stated(self, tmp_path):
        body = AFFILIATION_PROFILE.replace("ror_lookup = true\n", "")
        settings = load_profile(write_profile(tmp_path, body)).defaults.affiliations
        assert settings.ror_lookup is False

    def test_a_profile_that_says_nothing_about_affiliations_has_no_settings(self, tmp_path):
        path = write_profile(tmp_path, '[profile]\nname = "p"\n[[sheet]]\nmatch = "x"\n')
        assert load_profile(path).defaults.affiliations is None

    def test_a_ror_id_needs_a_list_of_names(self, tmp_path):
        body = AFFILIATION_PROFILE.replace(
            '["Bucknell University", "Bucknell"]', '"Bucknell University"'
        )
        with pytest.raises(ProfileError):
            load_profile(write_profile(tmp_path, body))


FILES_PROFILE = """
[profile]
name = "p"

[files]
s3 = "s3://bucket/a/b/"

[[sheet]]
match = "x"
"""


class TestFileSettings:
    def test_the_archive_location_is_read_with_the_usual_columns(self, tmp_path):
        files = load_profile(write_profile(tmp_path, FILES_PROFILE)).files
        assert files.s3 == "s3://bucket/a/b/"
        assert (
            files.url_column, files.fulltext_column, files.original_column,
            files.supplemental_column,
        ) == ("front_end_url", "has_fulltext", "native_filename", "supplemental_filenames")
        assert files.download_column == "download_url"

    def test_no_column_marks_a_cover_image_unless_one_is_named(self, tmp_path):
        assert load_profile(write_profile(tmp_path, FILES_PROFILE)).files.cover_column is None

    @pytest.mark.parametrize(
        "setting",
        ["url_column", "fulltext_column", "original_column", "supplemental_column",
         "download_column", "cover_column"],
    )
    def test_each_column_can_be_named(self, tmp_path, setting):
        body = FILES_PROFILE.replace("[[sheet]]", "").replace(
            's3 = "s3://bucket/a/b/"', f's3 = "s3://bucket/a/b/"\n{setting} = "other"'
        ) + '[[sheet]]\nmatch = "x"\n'
        assert getattr(load_profile(write_profile(tmp_path, body)).files, setting) == "other"

    def test_a_profile_that_says_nothing_about_files_has_no_settings(self, tmp_path):
        path = write_profile(tmp_path, '[profile]\nname = "p"\n[[sheet]]\nmatch = "x"\n')
        assert load_profile(path).files is None

    def test_the_location_always_ends_in_a_slash(self, tmp_path):
        body = FILES_PROFILE.replace("s3://bucket/a/b/", "s3://bucket/a/b")
        assert load_profile(write_profile(tmp_path, body)).files.s3 == "s3://bucket/a/b/"

    def test_a_bucket_alone_is_a_location(self, tmp_path):
        body = FILES_PROFILE.replace("s3://bucket/a/b/", "s3://bucket")
        assert load_profile(write_profile(tmp_path, body)).files.s3 == "s3://bucket/"

    @pytest.mark.parametrize(
        "line", ['s3 = "https://bucket.example/a/"', 's3 = "s3://"', 'url_column = "x"', "s3 = 3"]
    )
    def test_a_location_that_is_not_an_s3_address_is_refused(self, tmp_path, line):
        body = FILES_PROFILE.replace('s3 = "s3://bucket/a/b/"', line)
        with pytest.raises(ProfileError, match=r"\[files\]"):
            load_profile(write_profile(tmp_path, body))


MEDIA_PROFILE = """
[profile]
name = "p"

[media]
column = "multimedia_url"

[[sheet]]
match = "x"
"""

KALTURA = """
  [media.kaltura]
  partner_id = "662741"
  hosts = ["MediaSpace.bucknell.edu", "watch.example.org"]
"""


def with_kaltura(table: str = KALTURA) -> str:
    return MEDIA_PROFILE.replace("[[sheet]]", table + "\n[[sheet]]")


class TestMediaSettings:
    def test_the_column_holding_media_links_is_read(self, tmp_path):
        media = load_profile(write_profile(tmp_path, MEDIA_PROFILE)).media
        assert media.column == "multimedia_url"
        assert media.kaltura is None

    def test_a_profile_that_says_nothing_about_media_has_no_settings(self, tmp_path):
        path = write_profile(tmp_path, '[profile]\nname = "p"\n[[sheet]]\nmatch = "x"\n')
        assert load_profile(path).media is None

    def test_kaltura_hosts_are_read_with_the_partner_they_belong_to(self, tmp_path):
        kaltura = load_profile(write_profile(tmp_path, with_kaltura())).media.kaltura
        assert kaltura.partner_id == "662741"
        assert kaltura.hosts == ("mediaspace.bucknell.edu", "watch.example.org")

    def test_a_partner_id_written_as_a_number_is_accepted(self, tmp_path):
        body = with_kaltura(KALTURA.replace('"662741"', "662741"))
        assert load_profile(write_profile(tmp_path, body)).media.kaltura.partner_id == "662741"

    @pytest.mark.parametrize(
        "body",
        [
            MEDIA_PROFILE.replace('column = "multimedia_url"', ""),
            MEDIA_PROFILE.replace('"multimedia_url"', "3"),
            MEDIA_PROFILE.replace('"multimedia_url"', '""'),
            with_kaltura(KALTURA.replace('partner_id = "662741"', "")),
            with_kaltura(KALTURA.replace('"662741"', "true")),
            with_kaltura(KALTURA.replace('["MediaSpace.bucknell.edu", "watch.example.org"]',
                                         '"mediaspace.bucknell.edu"')),
            with_kaltura(KALTURA.replace('["MediaSpace.bucknell.edu", "watch.example.org"]',
                                         "[1, 2]")),
            with_kaltura(KALTURA.replace('["MediaSpace.bucknell.edu", "watch.example.org"]',
                                         "[]")),
        ],
    )
    def test_settings_that_cannot_be_used_are_refused(self, tmp_path, body):
        with pytest.raises(ProfileError, match=r"\[media"):
            load_profile(write_profile(tmp_path, body))


class TestAuthorEmailSetting:
    BODY = """
[profile]
name = "p"

[defaults.author_columns]
prefix = "author"
max = 3
{setting}

[[sheet]]
match = "*"
"""

    def test_a_profile_can_ask_for_authors_addresses(self, tmp_path):
        path = write_profile(tmp_path, self.BODY.format(setting="emails = true"))
        assert load_profile(path).defaults.authors.emails is True

    def test_they_are_left_out_unless_it_does(self, tmp_path):
        path = write_profile(tmp_path, self.BODY.format(setting=""))
        assert load_profile(path).defaults.authors.emails is False

    def test_a_profile_can_name_authors_that_are_bodies(self, tmp_path):
        setting = 'organizations = ["Editorial Staff", "The Editors"]'
        path = write_profile(tmp_path, self.BODY.format(setting=setting))
        assert load_profile(path).defaults.authors.organizations == (
            "Editorial Staff", "The Editors",
        )

    def test_a_profile_that_names_none_has_none(self, tmp_path):
        path = write_profile(tmp_path, self.BODY.format(setting=""))
        assert load_profile(path).defaults.authors.organizations == ()


def prefixed_profile(tmp_path, record_id: str):
    body = f'[profile]\nname = "p"\n[defaults]\n{record_id}\n[[sheet]]\nmatch = "x"\n'
    return load_profile(write_profile(tmp_path, body))


class TestRecordIdPrefix:
    def test_a_rows_id_takes_the_prefix_and_a_colon(self, tmp_path):
        defaults = prefixed_profile(tmp_path, 'record_id.prefix = "bisonworks"').defaults
        assert defaults.import_id("1234") == "bisonworks:1234"

    def test_the_prefix_is_read_beside_the_column(self, tmp_path):
        defaults = prefixed_profile(
            tmp_path, 'record_id.column = "key"\nrecord_id.prefix = "bisonworks"'
        ).defaults
        assert defaults.record_id_column == "key"
        assert defaults.record_id_prefix == "bisonworks"

    def test_a_row_with_no_id_has_no_import_id(self, tmp_path):
        defaults = prefixed_profile(tmp_path, 'record_id.prefix = "bisonworks"').defaults
        assert defaults.import_id("") == ""

    def test_the_rows_id_is_what_follows_the_prefix(self, tmp_path):
        defaults = prefixed_profile(tmp_path, 'record_id.prefix = "bisonworks"').defaults
        assert defaults.source_id("bisonworks:1234") == "1234"

    @pytest.mark.parametrize("other", ["1234", "other:1234", "bisonworks", "bisonworks1234", ""])
    def test_an_id_without_the_prefix_is_left_as_it_is(self, tmp_path, other):
        defaults = prefixed_profile(tmp_path, 'record_id.prefix = "bisonworks"').defaults
        assert defaults.source_id(other) == other

    @pytest.mark.parametrize("written", ["bisonworks", "bison-works", "bison_works2", "hc.a"])
    def test_letters_digits_dots_dashes_and_underscores_make_a_prefix(self, tmp_path, written):
        defaults = prefixed_profile(tmp_path, f'record_id.prefix = "{written}"').defaults
        assert defaults.import_id("1") == f"{written}:1"

    def test_a_profile_with_no_prefix_leaves_ids_alone(self, tmp_path):
        defaults = prefixed_profile(tmp_path, 'record_id.column = "context_key"').defaults
        assert defaults.record_id_prefix == ""
        assert defaults.import_id("1234") == "1234"
        assert defaults.source_id("1234") == "1234"
        assert defaults.source_id("bisonworks:1234") == "bisonworks:1234"

    @pytest.mark.parametrize("written", [
        '"bisonworks:"', '"bison works"', '""', '" "', "7",
        # what a file name, an address or a search of the server cannot hold
        "'bison\"works'", "'bison/works'", "'bison\\works'", '".."', '"bison?works"',
    ])
    def test_a_prefix_that_is_not_one_plain_word_is_an_error(self, tmp_path, written):
        with pytest.raises(ProfileError, match=r"record_id\.prefix"):
            prefixed_profile(tmp_path, f"record_id.prefix = {written}")
