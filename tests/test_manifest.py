"""Behavioural tests for reading an import manifest."""

import pytest

from bepress_importer.manifest import (
    CollectionAccess,
    ManifestError,
    full_slug,
    load_manifest,
    missing_paths,
)

EXAMPLE = """
[manifest]
name = "bucknell"
schema_version = 1
slug_prefix = "bucknell"
output = "converted/bucknell"

[server]
url = "https://works.hcommons-staging.org"
api_key_file = "~/kcworks-staging.key"

[convert]
profile = "profiles/inventory-bucknell.toml"
files_listing = "Data/recursive.txt"
as_of = "2026-11-26"

[upload]
all_or_none = false
batch = 100

[[collection]]
name = "BisonWorks"
slug = "bisonworks"

  [[collection.subcollection]]
  name = "BU Press"
  slug = "bu-press"
  file = "Data/Bucknell Final/BU Press.xlsx"

    [collection.subcollection.access]
    visibility = "restricted"
    files = "restricted"

    [collection.subcollection.upload]
    batch = 20
"""

MINIMAL = """
[manifest]
name = "m"
schema_version = 1
output = "out"

[[collection]]
name = "Top"
slug = "top"
"""


def load(tmp_path, text):
    path = tmp_path / "manifest.toml"
    path.write_text(text, encoding="utf-8")
    return load_manifest(path)


def problems(tmp_path, text):
    with pytest.raises(ManifestError) as caught:
        load(tmp_path, text)
    return caught.value.problems


def minimal_with(extra="", collection_extra=""):
    return MINIMAL + collection_extra + extra


class TestFullSlug:
    def test_the_prefix_goes_in_front_with_a_hyphen(self):
        assert full_slug("bu-press", "bucknell") == "bucknell-bu-press"

    def test_a_slug_that_is_the_prefix_is_left_alone(self):
        assert full_slug("bucknell", "bucknell") == "bucknell"

    def test_a_slug_that_already_has_the_prefix_is_left_alone(self):
        assert full_slug("bucknell-x", "bucknell") == "bucknell-x"

    def test_a_slug_that_merely_begins_with_the_same_letters_gets_the_prefix(self):
        assert full_slug("bucknella", "bucknell") == "bucknell-bucknella"

    def test_without_a_prefix_the_slug_is_unchanged(self):
        assert full_slug("bu-press", None) == "bu-press"


class TestTheExample:
    def test_names_the_server_and_where_its_key_is(self, tmp_path):
        manifest = load(tmp_path, EXAMPLE)
        assert manifest.name == "bucknell"
        assert manifest.output == "converted/bucknell"
        assert manifest.api_url == "https://works.hcommons-staging.org"
        assert manifest.api_key_file == "~/kcworks-staging.key"
        assert manifest.api_key_env is None

    def test_collections_come_parents_first_with_prefixed_slugs(self, tmp_path):
        top, press = load(tmp_path, EXAMPLE).collections
        assert (top.name, top.slug, top.parent, top.file) == (
            "BisonWorks", "bucknell-bisonworks", None, None,
        )
        assert (press.name, press.slug, press.parent) == (
            "BU Press", "bucknell-bu-press", "bucknell-bisonworks",
        )
        assert press.file == "Data/Bucknell Final/BU Press.xlsx"

    def test_a_collections_access_is_read(self, tmp_path):
        top, press = load(tmp_path, EXAMPLE).collections
        assert top.access == CollectionAccess()
        assert press.access.visibility == "restricted"
        assert press.access.files == "restricted"

    def test_a_collections_own_table_overrides_the_top_level_key_by_key(self, tmp_path):
        top, press = load(tmp_path, EXAMPLE).collections
        assert (top.upload.batch, top.upload.all_or_none) == (100, False)
        assert (press.upload.batch, press.upload.all_or_none) == (20, False)

    def test_top_level_convert_settings_reach_every_collection(self, tmp_path):
        _, press = load(tmp_path, EXAMPLE).collections
        assert press.convert.profile == "profiles/inventory-bucknell.toml"
        assert press.convert.files_listing == "Data/recursive.txt"
        assert press.convert.as_of == "2026-11-26"


class TestDefaults:
    def test_upload_defaults(self, tmp_path):
        upload = load(tmp_path, MINIMAL).collections[0].upload
        assert upload.batch == 100
        assert upload.batch_bytes == "1GB"
        assert upload.all_or_none is True
        assert upload.notify_record_owners is False
        assert upload.file_cache == "file-cache"
        assert upload.held_back == "held-back-files"
        assert upload.debug is False

    def test_there_is_no_size_limit_unless_one_is_given(self, tmp_path):
        convert = load(tmp_path, MINIMAL).collections[0].convert
        assert convert.size_limit is None
        assert convert.no_files is False
        assert convert.cover_page_pdfs is False
        assert convert.ror_lookup is True
        assert convert.ror_cache == "ror-cache.sqlite3"
        assert convert.sheets == ()

    def test_no_server_section_leaves_the_server_unnamed(self, tmp_path):
        manifest = load(tmp_path, MINIMAL)
        assert (manifest.api_url, manifest.api_key_file, manifest.api_key_env) == (
            None, None, None,
        )

    def test_without_a_prefix_slugs_are_as_written(self, tmp_path):
        assert load(tmp_path, MINIMAL).collections[0].slug == "top"

    def test_the_access_sent_to_the_server_has_the_library_defaults(self):
        assert CollectionAccess().for_server() == {
            "visibility": "public", "member_policy": "closed",
            "record_submission_policy": "closed", "review_policy": "closed",
        }

    def test_the_access_sent_to_the_server_leaves_out_the_records_settings(self):
        access = CollectionAccess(
            visibility="restricted", members_visibility="restricted", files="restricted"
        )
        assert access.for_server() == {
            "visibility": "restricted", "members_visibility": "restricted",
            "member_policy": "closed", "record_submission_policy": "closed",
            "review_policy": "closed",
        }


class TestSettings:
    def test_every_convert_setting_can_be_given(self, tmp_path):
        manifest = load(tmp_path, minimal_with('''
[convert]
profile = "p.toml"
as_of = "2026-01-02"
files_listing = "listing.txt"
no_files = true
cover_page_pdfs = true
size_limit = "2GB"
sheets = ["a", "b"]
ror_cache = "ror.sqlite3"
ror_lookup = false
'''))
        convert = manifest.collections[0].convert
        assert convert.profile == "p.toml"
        assert convert.as_of == "2026-01-02"
        assert convert.files_listing == "listing.txt"
        assert convert.no_files is True
        assert convert.cover_page_pdfs is True
        assert convert.size_limit == "2GB"
        assert convert.sheets == ("a", "b")
        assert convert.ror_cache == "ror.sqlite3"
        assert convert.ror_lookup is False

    def test_every_upload_setting_can_be_given(self, tmp_path):
        manifest = load(tmp_path, minimal_with('''
[upload]
all_or_none = false
notify_record_owners = true
batch = 7
batch_bytes = "500MB"
file_cache = "cache"
held_back = "hidden"
debug = true
'''))
        upload = manifest.collections[0].upload
        assert upload.all_or_none is False
        assert upload.notify_record_owners is True
        assert upload.batch == 7
        assert upload.batch_bytes == "500MB"
        assert upload.file_cache == "cache"
        assert upload.held_back == "hidden"
        assert upload.debug is True

    def test_an_unquoted_date_is_read_as_the_same_as_of(self, tmp_path):
        manifest = load(tmp_path, minimal_with("\n[convert]\nas_of = 2026-01-02\n"))
        assert manifest.collections[0].convert.as_of == "2026-01-02"

    def test_a_size_may_be_a_number_of_bytes(self, tmp_path):
        manifest = load(tmp_path, minimal_with("\n[convert]\nsize_limit = 5000\n"))
        assert manifest.collections[0].convert.size_limit == "5000"

    def test_a_collections_convert_table_overrides_one_key(self, tmp_path):
        manifest = load(tmp_path, minimal_with(
            '\n[convert]\nprofile = "p.toml"\nas_of = "2026-01-02"\n',
            collection_extra='\n  [collection.convert]\n  profile = "other.toml"\n',
        ))
        convert = manifest.collections[0].convert
        assert (convert.profile, convert.as_of) == ("other.toml", "2026-01-02")

    def test_every_access_setting_can_be_given(self, tmp_path):
        manifest = load(tmp_path, minimal_with(collection_extra='''
  [collection.access]
  visibility = "restricted"
  members_visibility = "restricted"
  member_policy = "open"
  record_submission_policy = "open"
  review_policy = "members"
  files = "restricted"
'''))
        assert manifest.collections[0].access == CollectionAccess(
            visibility="restricted", members_visibility="restricted", member_policy="open",
            record_submission_policy="open", review_policy="members", files="restricted",
        )


class TestTheTree:
    NESTED = MINIMAL + """
  [[collection.subcollection]]
  name = "A"
  slug = "a"

    [[collection.subcollection.subcollection]]
    name = "A1"
    slug = "a1"

  [[collection.subcollection]]
  name = "B"
  slug = "b"

[[collection]]
name = "Second"
slug = "second"
"""

    def test_three_levels_flatten_parents_first_in_manifest_order(self, tmp_path):
        collections = load(tmp_path, self.NESTED).collections
        assert [(c.slug, c.parent) for c in collections] == [
            ("top", None), ("a", "top"), ("a1", "a"), ("b", "top"), ("second", None),
        ]

    def test_a_parent_named_under_a_prefix_is_the_prefixed_parent(self, tmp_path):
        text = self.NESTED.replace('output = "out"', 'output = "out"\nslug_prefix = "inst"')
        collections = load(tmp_path, text).collections
        assert [(c.slug, c.parent) for c in collections][:3] == [
            ("inst-top", None), ("inst-a", "inst-top"), ("inst-a1", "inst-a"),
        ]


def mentions(found, *words):
    """Whether one of the problems has every one of the words."""
    return any(all(word in problem for word in words) for problem in found)


class TestRefusals:
    def test_a_file_that_is_not_toml(self, tmp_path):
        assert problems(tmp_path, "this is [not toml")

    def test_a_missing_file(self, tmp_path):
        with pytest.raises(ManifestError):
            load_manifest(tmp_path / "absent.toml")

    def test_no_collections(self, tmp_path):
        text = '[manifest]\nname = "m"\nschema_version = 1\noutput = "out"\n'
        assert mentions(problems(tmp_path, text), "collection")

    def test_another_schema_version(self, tmp_path):
        text = MINIMAL.replace("schema_version = 1", "schema_version = 2")
        assert mentions(problems(tmp_path, text), "schema_version")

    @pytest.mark.parametrize("key", ["name", "output"])
    def test_a_manifest_without_a_name_or_an_output(self, tmp_path, key):
        text = "\n".join(
            line for line in MINIMAL.splitlines()
            if not (line.startswith(f"{key} =") and "Top" not in line)
        )
        assert mentions(problems(tmp_path, text), key)

    def test_an_unknown_top_level_table(self, tmp_path):
        assert mentions(problems(tmp_path, minimal_with("\n[uplaod]\nbatch = 2\n")), "uplaod")

    def test_an_unknown_convert_key(self, tmp_path):
        found = problems(tmp_path, minimal_with('\n[convert]\nprofil = "p.toml"\n'))
        assert mentions(found, "profil", "convert")

    def test_an_unknown_upload_key(self, tmp_path):
        assert mentions(problems(tmp_path, minimal_with("\n[upload]\nbatchsize = 2\n")), "batchsize")

    def test_an_unknown_server_key(self, tmp_path):
        found = problems(tmp_path, minimal_with('\n[server]\napi_key = "sekrit"\n'))
        assert mentions(found, "api_key")
        assert not mentions(found, "sekrit")

    def test_an_unknown_collection_key(self, tmp_path):
        found = problems(tmp_path, minimal_with(collection_extra='xlsx = "a.xlsx"\n'))
        assert mentions(found, "xlsx", "Top")

    def test_an_unknown_access_key(self, tmp_path):
        found = problems(tmp_path, minimal_with(
            collection_extra='\n  [collection.access]\n  visible = "public"\n'
        ))
        assert mentions(found, "visible")

    @pytest.mark.parametrize("key", ["name", "slug"])
    def test_a_collection_without_a_name_or_a_slug(self, tmp_path, key):
        text = "\n".join(
            line for line in MINIMAL.splitlines()
            if not (line.startswith(f"{key} =") and ("Top" in line or "top" in line))
        )
        assert mentions(problems(tmp_path, text), key)

    @pytest.mark.parametrize("slug", ["bu press", "BU-Press", "bu/press", ""])
    def test_a_slug_that_is_not_a_slug(self, tmp_path, slug):
        text = MINIMAL.replace('slug = "top"', f'slug = "{slug}"')
        assert mentions(problems(tmp_path, text), "slug")

    def test_a_slug_too_long_once_it_has_its_prefix(self, tmp_path):
        text = MINIMAL.replace('slug = "top"', f'slug = "{"a" * 95}"').replace(
            'output = "out"', 'output = "out"\nslug_prefix = "bucknell"'
        )
        assert mentions(problems(tmp_path, text), "100")

    def test_two_collections_with_one_slug(self, tmp_path):
        text = MINIMAL + '\n[[collection]]\nname = "Again"\nslug = "top"\n'
        assert mentions(problems(tmp_path, text), "top")

    @pytest.mark.parametrize("setting", [
        'visibility = "secret"', 'files = "public"', 'review_policy = "sometimes"',
        'member_policy = "ajar"', 'record_submission_policy = 3',
        'members_visibility = "hidden"',
    ])
    def test_an_access_value_that_is_not_allowed(self, tmp_path, setting):
        found = problems(tmp_path, minimal_with(
            collection_extra=f"\n  [collection.access]\n  {setting}\n"
        ))
        assert mentions(found, setting.split(" = ")[0])

    def test_a_workbook_with_no_profile_anywhere(self, tmp_path):
        found = problems(tmp_path, minimal_with(collection_extra='file = "a.xlsx"\n'))
        assert mentions(found, "profile", "Top")

    @pytest.mark.parametrize("table, setting, key", [
        ("upload", "batch = 0", "batch"),
        ("upload", 'batch = "many"', "batch"),
        ("upload", "batch = true", "batch"),
        ("upload", 'batch_bytes = "lots"', "batch_bytes"),
        ("upload", 'all_or_none = "yes"', "all_or_none"),
        ("upload", "file_cache = 3", "file_cache"),
        ("convert", 'size_limit = "big"', "size_limit"),
        ("convert", 'no_files = "no"', "no_files"),
        ("convert", 'as_of = "last Tuesday"', "as_of"),
        ("convert", 'sheets = "one"', "sheets"),
        ("convert", "profile = 3", "profile"),
    ])
    def test_a_setting_of_the_wrong_kind(self, tmp_path, table, setting, key):
        found = problems(tmp_path, minimal_with(f"\n[{table}]\n{setting}\n"))
        assert mentions(found, key)

    def test_a_wrong_setting_in_a_collections_own_table_names_the_collection(self, tmp_path):
        found = problems(tmp_path, minimal_with(
            collection_extra="\n  [collection.upload]\n  batch = 0\n"
        ))
        assert mentions(found, "batch", "Top")

    def test_every_problem_is_reported_together(self, tmp_path):
        found = problems(tmp_path, minimal_with(
            "\n[upload]\nbatch = 0\n\n[convert]\nsize_limit = \"big\"\n",
            collection_extra='colour = "blue"\n',
        ))
        assert mentions(found, "batch")
        assert mentions(found, "size_limit")
        assert mentions(found, "colour")

    def test_the_error_reads_as_all_of_its_problems(self, tmp_path):
        with pytest.raises(ManifestError) as caught:
            load(tmp_path, minimal_with("\n[upload]\nbatch = 0\nbatch_bytes = \"lots\"\n"))
        for problem in caught.value.problems:
            assert problem in str(caught.value)
        assert len(caught.value.problems) == 2


class TestMissingPaths:
    TEXT = MINIMAL + '''file = "{root}/book.xlsx"

[server]
api_key_file = "{root}/key.txt"

[convert]
profile = "{root}/profile.toml"
files_listing = "{root}/listing.txt"
'''

    def manifest(self, tmp_path):
        return load(tmp_path, self.TEXT.replace("{root}", str(tmp_path)))

    def test_nothing_is_missing_when_everything_is_there(self, tmp_path):
        for name in ("book.xlsx", "key.txt", "profile.toml", "listing.txt"):
            (tmp_path / name).write_text("x")
        assert missing_paths(self.manifest(tmp_path)) == []

    @pytest.mark.parametrize("absent", ["book.xlsx", "key.txt", "profile.toml", "listing.txt"])
    def test_each_absent_file_is_named(self, tmp_path, absent):
        for name in ("book.xlsx", "key.txt", "profile.toml", "listing.txt"):
            if name != absent:
                (tmp_path / name).write_text("x")
        found = missing_paths(self.manifest(tmp_path))
        assert len(found) == 1
        assert absent in found[0]

    def test_a_file_named_by_several_collections_is_reported_once(self, tmp_path):
        text = self.TEXT.replace("{root}", str(tmp_path)) + (
            f'\n[[collection]]\nname = "Second"\nslug = "second"\n'
            f'file = "{tmp_path}/book.xlsx"\n'
        )
        for name in ("key.txt", "profile.toml", "listing.txt"):
            (tmp_path / name).write_text("x")
        assert len(missing_paths(load(tmp_path, text))) == 1

    def test_a_home_directory_path_is_expanded(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        (tmp_path / "key.txt").write_text("x")
        manifest = load(tmp_path, MINIMAL + '\n[server]\napi_key_file = "~/key.txt"\n')
        assert missing_paths(manifest) == []

    def test_a_directory_is_not_a_workbook(self, tmp_path):
        (tmp_path / "book.xlsx").mkdir()
        for name in ("key.txt", "profile.toml", "listing.txt"):
            (tmp_path / name).write_text("x")
        assert len(missing_paths(self.manifest(tmp_path))) == 1


class TestMediaSettings:
    def test_media_is_fetched_into_media_cache_unless_told_otherwise(self, tmp_path):
        convert = load(tmp_path, MINIMAL).collections[0].convert
        assert convert.media_cache == "media-cache"
        assert convert.media_fetch is True
        assert convert.media_recheck is False
        assert convert.tools == "tools"

    def test_every_media_setting_can_be_given(self, tmp_path):
        manifest = load(tmp_path, minimal_with('''
[convert]
media_cache = "/big/disk/media"
media_fetch = false
media_recheck = true
tools = "bin"
'''))
        convert = manifest.collections[0].convert
        assert convert.media_cache == "/big/disk/media"
        assert convert.media_fetch is False
        assert convert.media_recheck is True
        assert convert.tools == "bin"

    def test_a_collection_can_have_media_settings_of_its_own(self, tmp_path):
        manifest = load(tmp_path, minimal_with(
            '\n[convert]\nmedia_cache = "media"\n',
            collection_extra='\n  [collection.convert]\n  media_fetch = false\n',
        ))
        convert = manifest.collections[0].convert
        assert (convert.media_cache, convert.media_fetch) == ("media", False)

    @pytest.mark.parametrize(
        "line", ['media_fetch = "no"', "media_recheck = 1", "media_cache = true", "tools = 3"]
    )
    def test_a_setting_of_the_wrong_kind_is_a_problem(self, tmp_path, line):
        found = problems(tmp_path, minimal_with(f"\n[convert]\n{line}\n"))
        assert any(line.split(" ")[0] in problem for problem in found)
