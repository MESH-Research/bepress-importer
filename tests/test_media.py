"""Behavioural tests for what a media link turned out to be, and for
remembering it. Fetching is faked: a function says what each link is."""

import pytest

from bepress_importer.media import (
    FILE,
    GONE,
    INVALID,
    PAGE,
    UNFETCHED,
    MediaCache,
    MediaOutcome,
    MediaResolver,
    is_link,
)

TALK = "https://media.example.org/media/talk/1_abcdefgh"
ARTICLE = "https://blog.example.org/2020/12/07/an-article/"


class Fetching:
    """A fetcher: it answers from what it was told about each link, writes
    the file of a FILE answer, and remembers what it was asked."""

    def __init__(self, answers: dict):
        self.answers = answers
        self.asked: list[str] = []

    def __call__(self, link, directory):
        self.asked.append(link)
        answer = self.answers[link]
        if isinstance(answer, Exception):
            raise answer
        if answer.kind == FILE:
            directory.mkdir(parents=True, exist_ok=True)
            (directory / answer.name).write_bytes(b"x" * answer.size)
        return answer


def never(link, directory):
    raise AssertionError(f"{link} should not be fetched again")


RECORDING = MediaOutcome(FILE, name="talk.mp4", size=5, via="yt-dlp (Kaltura)")
A_PAGE = MediaOutcome(PAGE)


class TestIsLink:
    @pytest.mark.parametrize(
        "text",
        ["https://a.org/x", "http://a.org", "https://a.org/x?y=1&z[q]=2#frag",
         "HTTPS://A.ORG/X"],
    )
    def test_one_web_address_is_a_link(self, text):
        assert is_link(text)

    @pytest.mark.parametrize(
        "text",
        ["07/14/2023", "Author", "Clip from Andrew on Vimeo.", "", "   ",
         "https://a.org/x https://b.org/y", "see https://a.org/x", "ftp://a.org/x",
         "https://", "www.a.org/x"],
    )
    def test_anything_else_is_not(self, text):
        assert not is_link(text)


class TestResolving:
    def test_a_cell_that_is_not_a_link_is_never_fetched(self, tmp_path):
        resolver = MediaResolver(MediaCache(tmp_path), fetch=never)
        assert resolver.resolve("07/14/2023").kind == INVALID

    def test_a_link_is_what_fetching_finds_it_to_be(self, tmp_path):
        resolver = MediaResolver(MediaCache(tmp_path), fetch=Fetching({TALK: RECORDING}))
        assert resolver.resolve(TALK) == RECORDING

    def test_white_space_around_a_link_is_not_part_of_it(self, tmp_path):
        fetching = Fetching({TALK: RECORDING})
        resolver = MediaResolver(MediaCache(tmp_path), fetch=fetching)
        assert resolver.resolve(f"  {TALK}\n") == RECORDING
        assert fetching.asked == [TALK]

    def test_a_link_is_fetched_once_however_often_it_is_asked_about(self, tmp_path):
        fetching = Fetching({TALK: RECORDING, ARTICLE: A_PAGE})
        resolver = MediaResolver(MediaCache(tmp_path), fetch=fetching)
        for _ in range(3):
            resolver.resolve(TALK)
            resolver.resolve(ARTICLE)
        assert sorted(fetching.asked) == sorted([TALK, ARTICLE])

    @pytest.mark.parametrize(
        "answer",
        [RECORDING, A_PAGE, MediaOutcome(GONE, detail="the address answers 404"),
         MediaOutcome(UNFETCHED, detail="could not be reached: timed out")],
    )
    def test_a_later_run_has_the_answer_without_fetching(self, tmp_path, answer):
        MediaResolver(MediaCache(tmp_path), fetch=Fetching({TALK: answer})).resolve(TALK)
        assert MediaResolver(MediaCache(tmp_path), fetch=never).resolve(TALK) == answer

    def test_a_file_that_has_gone_from_the_cache_is_fetched_again(self, tmp_path):
        cache = MediaCache(tmp_path)
        MediaResolver(cache, fetch=Fetching({TALK: RECORDING})).resolve(TALK)
        cache.file_of(TALK).unlink()
        fetching = Fetching({TALK: RECORDING})
        assert MediaResolver(MediaCache(tmp_path), fetch=fetching).resolve(TALK) == RECORDING
        assert fetching.asked == [TALK]
        assert MediaCache(tmp_path).file_of(TALK).read_bytes() == b"xxxxx"

    def test_a_file_of_the_wrong_size_is_fetched_again(self, tmp_path):
        cache = MediaCache(tmp_path)
        MediaResolver(cache, fetch=Fetching({TALK: RECORDING})).resolve(TALK)
        cache.file_of(TALK).write_bytes(b"xx")
        fetching = Fetching({TALK: RECORDING})
        MediaResolver(MediaCache(tmp_path), fetch=fetching).resolve(TALK)
        assert fetching.asked == [TALK]

    def test_rechecking_asks_again_about_what_gave_no_file(self, tmp_path):
        MediaResolver(MediaCache(tmp_path), fetch=Fetching({ARTICLE: A_PAGE})).resolve(ARTICLE)
        now = MediaOutcome(FILE, name="article.pdf", size=3, via="direct download")
        resolver = MediaResolver(
            MediaCache(tmp_path), fetch=Fetching({ARTICLE: now}), recheck=True
        )
        assert resolver.resolve(ARTICLE) == now
        assert MediaResolver(MediaCache(tmp_path), fetch=never).resolve(ARTICLE) == now

    def test_rechecking_leaves_a_file_alone(self, tmp_path):
        MediaResolver(MediaCache(tmp_path), fetch=Fetching({TALK: RECORDING})).resolve(TALK)
        resolver = MediaResolver(MediaCache(tmp_path), fetch=never, recheck=True)
        assert resolver.resolve(TALK) == RECORDING

    def test_without_fetching_a_known_link_has_its_answer(self, tmp_path):
        MediaResolver(MediaCache(tmp_path), fetch=Fetching({TALK: RECORDING})).resolve(TALK)
        assert MediaResolver(MediaCache(tmp_path)).resolve(TALK) == RECORDING

    def test_without_fetching_an_unknown_link_is_not_checked_yet(self, tmp_path):
        outcome = MediaResolver(MediaCache(tmp_path)).resolve(TALK)
        assert outcome.kind == UNFETCHED
        assert "not checked" in outcome.detail

    def test_not_checked_yet_is_not_an_answer_to_keep(self, tmp_path):
        MediaResolver(MediaCache(tmp_path)).resolve(TALK)
        resolver = MediaResolver(MediaCache(tmp_path), fetch=Fetching({TALK: RECORDING}))
        assert resolver.resolve(TALK) == RECORDING

    def test_rechecking_without_fetching_keeps_the_answers_there_are(self, tmp_path):
        MediaResolver(MediaCache(tmp_path), fetch=Fetching({ARTICLE: A_PAGE})).resolve(ARTICLE)
        assert MediaResolver(MediaCache(tmp_path), recheck=True).resolve(ARTICLE) == A_PAGE

    def test_fetching_that_breaks_leaves_the_link_unfetched(self, tmp_path):
        fetching = Fetching({TALK: OSError("No space left on device")})
        outcome = MediaResolver(MediaCache(tmp_path), fetch=fetching).resolve(TALK)
        assert outcome.kind == UNFETCHED
        assert "No space left on device" in outcome.detail

    def test_fetching_that_broke_is_tried_again_by_the_next_run(self, tmp_path):
        broken = Fetching({TALK: OSError("No space left on device")})
        MediaResolver(MediaCache(tmp_path), fetch=broken).resolve(TALK)
        resolver = MediaResolver(MediaCache(tmp_path), fetch=Fetching({TALK: RECORDING}))
        assert resolver.resolve(TALK) == RECORDING


class TestTheCache:
    def test_every_answer_is_kept_on_disk_as_it_is_given(self, tmp_path):
        cache = MediaCache(tmp_path)
        cache.put(ARTICLE, A_PAGE, checked="2026-12-02")
        cache.put(TALK, MediaOutcome(GONE, detail="the address answers 404"))
        again = MediaCache(tmp_path)
        assert again.get(ARTICLE) == A_PAGE
        assert again.get(TALK) == MediaOutcome(GONE, detail="the address answers 404")

    def test_a_link_never_asked_about_has_no_answer(self, tmp_path):
        assert MediaCache(tmp_path).get(TALK) is None
        assert MediaCache(tmp_path).file_of(TALK) is None

    def test_an_index_that_cannot_be_read_is_started_afresh(self, tmp_path):
        (tmp_path / "index.json").write_text("{ not json")
        cache = MediaCache(tmp_path)
        assert cache.get(TALK) is None
        cache.put(ARTICLE, A_PAGE)
        assert MediaCache(tmp_path).get(ARTICLE) == A_PAGE

    def test_an_index_of_the_wrong_shape_is_started_afresh(self, tmp_path):
        (tmp_path / "index.json").write_text('["a list"]')
        assert MediaCache(tmp_path).get(TALK) is None

    def test_the_cache_directory_need_not_exist(self, tmp_path):
        cache = MediaCache(tmp_path / "not" / "there")
        assert cache.get(TALK) is None
        cache.put(ARTICLE, A_PAGE)
        assert MediaCache(tmp_path / "not" / "there").get(ARTICLE) == A_PAGE

    def test_only_a_file_that_is_there_has_a_place(self, tmp_path):
        cache = MediaCache(tmp_path)
        cache.put(ARTICLE, A_PAGE)
        assert cache.file_of(ARTICLE) is None
        cache.directory(TALK).mkdir(parents=True)
        (cache.directory(TALK) / "talk.mp4").write_bytes(b"xxxxx")
        cache.put(TALK, RECORDING)
        assert cache.file_of(TALK) == cache.directory(TALK) / "talk.mp4"

    def test_each_link_has_a_directory_of_its_own_inside_the_cache(self, tmp_path):
        cache = MediaCache(tmp_path)
        assert cache.directory(TALK) != cache.directory(ARTICLE)
        assert cache.directory(TALK).parent == tmp_path
        assert cache.directory(TALK) == MediaCache(tmp_path).directory(TALK)

    def test_a_file_name_cannot_lead_out_of_the_cache(self, tmp_path):
        cache = MediaCache(tmp_path / "cache")
        (tmp_path / "secret.txt").write_bytes(b"xxxxx")
        cache.put(TALK, MediaOutcome(FILE, name="../../secret.txt", size=5))
        assert cache.file_of(TALK) is None
        assert cache.get(TALK) is None


class TestAFileCutShort:
    """yt-dlp leaves a file that is already there alone, so a file that was
    cut short must be out of the way before the link is fetched again."""

    @staticmethod
    def keeps_what_is_there(link, directory):
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "Talk.mp4"
        if not path.exists():
            path.write_bytes(b"v" * 1000)
        return MediaOutcome(FILE, name="Talk.mp4", size=path.stat().st_size, via="yt-dlp")

    def test_it_is_downloaded_afresh_and_not_taken_at_its_short_size(self, tmp_path):
        cache = MediaCache(tmp_path)
        assert MediaResolver(cache, self.keeps_what_is_there).resolve(TALK).size == 1000
        (cache.directory(TALK) / "Talk.mp4").write_bytes(b"v" * 10)
        again = MediaResolver(MediaCache(tmp_path), self.keeps_what_is_there).resolve(TALK)
        assert again.size == 1000
        assert (cache.directory(TALK) / "Talk.mp4").stat().st_size == 1000

    def test_a_download_still_under_way_is_left_to_be_resumed(self, tmp_path):
        cache = MediaCache(tmp_path)
        MediaResolver(cache, self.keeps_what_is_there).resolve(TALK)
        (cache.directory(TALK) / "Talk.mp4").write_bytes(b"v" * 10)
        (cache.directory(TALK) / "Other.mp4.part").write_bytes(b"half")
        MediaResolver(MediaCache(tmp_path), self.keeps_what_is_there).resolve(TALK)
        assert (cache.directory(TALK) / "Other.mp4.part").read_bytes() == b"half"


def test_the_index_says_which_folder_holds_a_links_file(tmp_path):
    import json

    cache = MediaCache(tmp_path)
    cache.put(TALK, MediaOutcome(FILE, name="Talk.mp4", size=5, via="yt-dlp"))
    entry = json.loads((tmp_path / "index.json").read_text())["links"][TALK]
    assert tmp_path / entry["folder"] == cache.directory(TALK)
