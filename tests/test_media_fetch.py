"""Behavioural tests for sorting a media link: a file, a recording yt-dlp
can take, a web page, a dead link. The web and yt-dlp are faked."""

from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

from bepress_importer.media import (
    FILE,
    GONE,
    PAGE,
    UNFETCHED,
    MediaFetcher,
    Page,
    RequestsWeb,
    WebError,
    WebRefused,
    file_name,
)
from bepress_importer.profiles import KalturaSettings
from bepress_importer.tools import ToolError
from bepress_importer.ytdlp import YtDlpError, YtDlpNotRun

HTML = "text/html"
BUCKNELL = KalturaSettings(partner_id="662741", hosts=("mediaspace.bucknell.edu",))


class TheWeb:
    """The web, as far as the fetcher can see it: what each address answers
    with, and the bytes it serves."""

    def __init__(self, pages: dict | None = None, bodies: dict | None = None):
        self.pages = pages or {}
        self.bodies = bodies or {}

    def look(self, url):
        answer = self.pages[url]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def save(self, url, destination):
        body = self.bodies[url]
        if isinstance(body, Exception):
            raise body
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(body)


class NoWeb:
    def look(self, url):
        raise AssertionError(f"the web should not be asked about {url}")

    save = look


class Recordings:
    """yt-dlp, as far as the fetcher can see it: what it makes of each
    target, and the file it writes for one."""

    def __init__(self, known: dict | None = None, files: dict | None = None):
        self.known = known or {}
        self.files = files or {}

    def describe(self, target):
        answer = self.known.get(target)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def download(self, target, directory):
        answer = self.files[target]
        if isinstance(answer, Exception):
            raise answer
        name, content = answer
        directory.mkdir(parents=True, exist_ok=True)
        (directory / name).write_bytes(content)
        return directory / name


def no_ytdlp():
    raise AssertionError("yt-dlp should not be needed")


def fetcher(web, recordings=None, kaltura=None):
    return MediaFetcher(web, (lambda: recordings) if recordings else no_ytdlp, kaltura)


def html(url):
    return Page(200, HTML, url=url)


LINK = "https://site.example.org/thing"


class TestDeadAndUnreachableLinks:
    @pytest.mark.parametrize("status", [404, 410])
    def test_an_address_that_is_not_there_is_gone(self, tmp_path, status):
        outcome = fetcher(TheWeb({LINK: Page(status, HTML)}))(LINK, tmp_path)
        assert outcome.kind == GONE
        assert str(status) in outcome.detail

    @pytest.mark.parametrize("status", [401, 403, 429, 500, 503])
    def test_an_address_that_refuses_is_kept_with_the_reason(self, tmp_path, status):
        web = TheWeb({LINK: Page(status, HTML)})
        outcome = fetcher(web, Recordings({LINK: None}))(LINK, tmp_path)
        assert outcome.kind == UNFETCHED
        assert str(status) in outcome.detail

    def test_an_address_that_cannot_be_reached_is_kept_with_the_reason(self, tmp_path):
        web = TheWeb({LINK: WebError("timed out")})
        outcome = fetcher(web, Recordings({LINK: None}))(LINK, tmp_path)
        assert outcome.kind == UNFETCHED
        assert "timed out" in outcome.detail

    def test_an_address_that_may_not_be_asked_is_not_put_to_yt_dlp_either(self, tmp_path):
        refused = WebRefused("10.0.0.5 is not a public address")
        outcome = fetcher(TheWeb({LINK: refused}))(LINK, tmp_path)  # yt-dlp would raise
        assert outcome.kind == UNFETCHED
        assert "public" in outcome.detail


class TestARecordingWhosePageRefusesUs:
    """A site may refuse a plain request, or be out of reach of one, and
    still give its recording to the reader yt-dlp has for it."""

    KNOWN = Recordings(
        {LINK: {"extractor": "vimeo", "_type": "video"}}, {LINK: ("Clip.mp4", b"clip")}
    )

    @pytest.mark.parametrize("status", [401, 403, 429, 503])
    def test_it_is_downloaded_all_the_same(self, tmp_path, status):
        outcome = fetcher(TheWeb({LINK: Page(status, HTML)}), self.KNOWN)(LINK, tmp_path)
        assert (outcome.kind, outcome.name, outcome.via) == (FILE, "Clip.mp4", "yt-dlp (vimeo)")

    def test_so_is_one_whose_page_cannot_be_reached(self, tmp_path):
        outcome = fetcher(TheWeb({LINK: WebError("timed out")}), self.KNOWN)(LINK, tmp_path)
        assert outcome.kind == FILE

    def test_when_yt_dlp_fails_on_it_too_its_reason_is_the_one_given(self, tmp_path):
        failing = Recordings({LINK: YtDlpError("[vimeo] 1: This video needs a login")})
        outcome = fetcher(TheWeb({LINK: Page(403, HTML)}), failing)(LINK, tmp_path)
        assert outcome.kind == UNFETCHED
        assert "needs a login" in outcome.detail

    def test_a_dead_link_is_dead_without_asking_yt_dlp(self, tmp_path):
        outcome = fetcher(TheWeb({LINK: Page(404, HTML)}))(LINK, tmp_path)  # yt-dlp would raise
        assert outcome.kind == GONE


class TestPlainFiles:
    PDF = "https://www.example.com/_files/ugd/a366c5_3174.pdf"

    def test_a_disk_that_cannot_take_the_file_is_not_an_answer_about_the_link(self, tmp_path):
        web = TheWeb(
            {self.PDF: Page(200, "application/pdf", url=self.PDF)},
            {self.PDF: OSError(28, "No space left on device")},
        )
        with pytest.raises(OSError, match="No space left"):
            fetcher(web)(self.PDF, tmp_path)

    def test_a_file_is_downloaded_as_it_is(self, tmp_path):
        web = TheWeb({self.PDF: Page(200, "application/pdf", url=self.PDF)}, {self.PDF: b"%PDF-1"})
        outcome = fetcher(web)(self.PDF, tmp_path / "d")
        assert (outcome.kind, outcome.name, outcome.size) == (FILE, "a366c5_3174.pdf", 6)
        assert outcome.via == "direct download"
        assert (tmp_path / "d" / "a366c5_3174.pdf").read_bytes() == b"%PDF-1"

    def test_it_is_taken_from_where_redirects_ended(self, tmp_path):
        ended = "https://cdn.example.com/files/report-final.pdf"
        web = TheWeb({LINK: Page(200, "application/pdf", url=ended)}, {ended: b"%PDF"})
        outcome = fetcher(web)(LINK, tmp_path)
        assert (outcome.kind, outcome.name) == (FILE, "report-final.pdf")

    @pytest.mark.parametrize(
        "content_type", ["image/jpeg", "video/mp4", "audio/mpeg", "application/octet-stream",
                         "text/plain", "application/zip"],
    )
    def test_anything_that_is_not_a_web_page_is_a_file(self, tmp_path, content_type):
        web = TheWeb({LINK: Page(200, content_type, url=LINK)}, {LINK: b"data"})
        assert fetcher(web)(LINK, tmp_path).kind == FILE

    def test_a_download_that_fails_leaves_the_link(self, tmp_path):
        web = TheWeb(
            {self.PDF: Page(200, "application/pdf", url=self.PDF)},
            {self.PDF: WebError("connection lost")},
        )
        outcome = fetcher(web)(self.PDF, tmp_path)
        assert outcome.kind == UNFETCHED
        assert "connection lost" in outcome.detail


class TestFileNames:
    @pytest.mark.parametrize(
        "page, link, name",
        [
            (Page(200, "application/pdf"), "https://a.org/x/Report%202020.pdf", "Report_2020.pdf"),
            (Page(200, "application/pdf", filename="Annual Report (final).pdf"),
             "https://a.org/download?id=7", "Annual_Report__final_.pdf"),
            (Page(200, "image/jpeg"), "https://a.org/images/12345", "12345.jpg"),
            (Page(200, "application/pdf"), "https://a.org/", "media.pdf"),
            (Page(200, "application/x-unheard-of"), "https://a.org/", "media"),
            (Page(200, "application/pdf", filename="../../etc/passwd"), "https://a.org/x",
             "etc_passwd.pdf"),
            (Page(200, "application/pdf", filename=".hidden.pdf"), "https://a.org/x",
             "hidden.pdf"),
            (Page(200, "application/pdf", url="https://b.org/final/paper-v2.pdf"),
             "https://a.org/go/1", "paper-v2.pdf"),
        ],
    )
    def test_a_name_that_is_safe_to_keep(self, page, link, name):
        assert file_name(page, link) == name

    def test_a_very_long_name_is_cut_and_keeps_its_extension(self):
        name = file_name(Page(200, "application/pdf"), f"https://a.org/{'x' * 400}.pdf")
        assert len(name) <= 150
        assert name.endswith(".pdf")


class TestRecordings:
    VIDEO = "https://www.youtube.com/watch?v=hieQLOQCuzk"

    def test_a_recording_yt_dlp_knows_is_downloaded(self, tmp_path):
        recordings = Recordings(
            {self.VIDEO: {"extractor": "youtube", "_type": "video"}},
            {self.VIDEO: ("Learn_Piano.mkv", b"12345678")},
        )
        outcome = fetcher(TheWeb({self.VIDEO: html(self.VIDEO)}), recordings)(self.VIDEO, tmp_path)
        assert (outcome.kind, outcome.name, outcome.size) == (FILE, "Learn_Piano.mkv", 8)
        assert outcome.via == "yt-dlp (youtube)"
        assert (tmp_path / "Learn_Piano.mkv").read_bytes() == b"12345678"

    def test_a_site_yt_dlp_does_not_know_is_a_web_page(self, tmp_path):
        outcome = fetcher(TheWeb({LINK: html(LINK)}), Recordings())(LINK, tmp_path)
        assert outcome.kind == PAGE

    def test_what_only_the_generic_reader_finds_is_a_web_page(self, tmp_path):
        recordings = Recordings(
            {LINK: {"extractor": "generic", "_type": "video", "ext": "org"}},
            {LINK: ("page.org", b"<html>")},
        )
        outcome = fetcher(TheWeb({LINK: html(LINK)}), recordings)(LINK, tmp_path)
        assert outcome.kind == PAGE
        assert not tmp_path.joinpath("page.org").exists()

    def test_a_page_of_several_recordings_is_a_web_page(self, tmp_path):
        recordings = Recordings(
            {LINK: {"extractor": "youtube:tab", "_type": "playlist", "entries": [{}, {}]}}
        )
        assert fetcher(TheWeb({LINK: html(LINK)}), recordings)(LINK, tmp_path).kind == PAGE

    def test_a_recording_yt_dlp_cannot_take_is_kept_with_its_reason(self, tmp_path):
        recordings = Recordings({self.VIDEO: YtDlpError("[youtube] x: Video unavailable")})
        outcome = fetcher(TheWeb({self.VIDEO: html(self.VIDEO)}), recordings)(self.VIDEO, tmp_path)
        assert outcome.kind == UNFETCHED
        assert "[youtube] x: Video unavailable" in outcome.detail

    def test_a_download_yt_dlp_fails_is_kept_with_its_reason(self, tmp_path):
        recordings = Recordings(
            {self.VIDEO: {"extractor": "youtube", "_type": "video"}},
            {self.VIDEO: YtDlpError("names A.mkv but did not write it")},
        )
        outcome = fetcher(TheWeb({self.VIDEO: html(self.VIDEO)}), recordings)(self.VIDEO, tmp_path)
        assert outcome.kind == UNFETCHED
        assert "did not write it" in outcome.detail

    def test_a_page_with_no_content_type_is_put_to_yt_dlp(self, tmp_path):
        recordings = Recordings(
            {LINK: {"extractor": "vimeo", "_type": "video"}}, {LINK: ("Clip.mp4", b"1")}
        )
        outcome = fetcher(TheWeb({LINK: Page(200, "", url=LINK)}), recordings)(LINK, tmp_path)
        assert outcome.kind == FILE

    def test_yt_dlp_that_cannot_be_had_is_not_an_answer_about_the_link(self, tmp_path):
        # it is raised, so that it is not remembered against the link
        def broken():
            raise ToolError("yt-dlp_linux does not match the release's checksum")

        with pytest.raises(ToolError, match="checksum"):
            MediaFetcher(TheWeb({LINK: html(LINK)}), broken)(LINK, tmp_path)

    def test_nor_is_yt_dlp_that_will_not_start(self, tmp_path):
        recordings = Recordings({LINK: YtDlpNotRun("yt-dlp could not be run: Exec format error")})
        with pytest.raises(YtDlpNotRun):
            fetcher(TheWeb({LINK: html(LINK)}), recordings)(LINK, tmp_path)

    def test_nor_is_a_disk_that_cannot_take_the_recording(self, tmp_path):
        recordings = Recordings(
            {LINK: {"extractor": "youtube", "_type": "video"}},
            {LINK: OSError(28, "No space left on device")},
        )
        with pytest.raises(OSError, match="No space left"):
            fetcher(TheWeb({LINK: html(LINK)}), recordings)(LINK, tmp_path)

    def test_a_recording_taken_without_ffmpeg_says_so(self, tmp_path):
        recordings = Recordings(
            {LINK: {"extractor": "youtube", "_type": "video"}}, {LINK: ("Talk.mp4", b"video")}
        )
        recordings.joins = False
        outcome = fetcher(TheWeb({LINK: html(LINK)}), recordings)(LINK, tmp_path)
        assert outcome.kind == FILE
        assert "ffmpeg" in outcome.via

    def test_a_short_link_is_followed_to_the_recording_it_leads_to(self, tmp_path):
        short, full = "https://media.example.org/tiny/l64mz", "https://media.example.org/entry/1"
        recordings = Recordings(
            {short: None, full: {"extractor": "Kaltura", "_type": "video"}},
            {full: ("Talk.mp4", b"video")},
        )
        outcome = fetcher(TheWeb({short: Page(200, HTML, url=full)}), recordings)(short, tmp_path)
        assert (outcome.kind, outcome.name, outcome.size) == (FILE, "Talk.mp4", 5)

    def test_a_short_link_that_leads_to_a_page_is_a_page(self, tmp_path):
        short, full = "https://sho.rt/x", "https://blog.example.org/article"
        web = TheWeb({short: Page(200, HTML, url=full)})
        assert fetcher(web, Recordings({short: None, full: None}))(short, tmp_path).kind == PAGE

    def test_yt_dlp_that_cannot_be_had_is_not_asked_for_again(self, tmp_path):
        tried = []

        def broken():
            tried.append(1)
            raise ToolError("no network")

        other = "https://site.example.org/other"
        fetch = MediaFetcher(TheWeb({LINK: html(LINK), other: html(other)}), broken)
        for link in (LINK, other):
            with pytest.raises(ToolError):
                fetch(link, tmp_path)
        assert len(tried) == 1

    def test_yt_dlp_is_made_ready_once(self, tmp_path):
        made = []

        def factory():
            made.append(1)
            return Recordings()

        fetch = MediaFetcher(TheWeb({LINK: html(LINK)}), factory)
        fetch(LINK, tmp_path)
        fetch(LINK, tmp_path)
        assert len(made) == 1


class TestKalturaHosts:
    @pytest.mark.parametrize(
        "link, entry",
        [
            ("https://mediaspace.bucknell.edu/media/t/1_8mfw2kki", "1_8mfw2kki"),
            ("https://mediaspace.bucknell.edu/media/1_yu57t5ru", "1_yu57t5ru"),
            ("https://MediaSpace.Bucknell.edu/media/Some+Talk+-+A+Name/1_8es8iutm/54390551",
             "1_8es8iutm"),
            ("https://mediaspace.bucknell.edu/media/Talk/0_ab12cd34?st=5", "0_ab12cd34"),
        ],
    )
    def test_a_recording_is_asked_of_kaltura_by_partner_and_entry(self, tmp_path, link, entry):
        target = f"kaltura:662741:{entry}"
        recordings = Recordings(
            {target: {"extractor": "Kaltura", "_type": "video"}}, {target: ("Talk.mp4", b"123")}
        )
        outcome = fetcher(NoWeb(), recordings, BUCKNELL)(link, tmp_path)
        assert (outcome.kind, outcome.name, outcome.size) == (FILE, "Talk.mp4", 3)
        assert outcome.via == "yt-dlp (Kaltura)"

    def test_a_recording_kaltura_will_not_give_is_kept_with_the_reason(self, tmp_path):
        link = "https://mediaspace.bucknell.edu/media/t/1_8mfw2kki"
        recordings = Recordings({"kaltura:662741:1_8mfw2kki": YtDlpError("[Kaltura] no access")})
        outcome = fetcher(NoWeb(), recordings, BUCKNELL)(link, tmp_path)
        assert outcome.kind == UNFETCHED
        assert "no access" in outcome.detail

    def test_a_link_on_that_host_with_no_entry_goes_the_ordinary_way(self, tmp_path):
        link = "https://mediaspace.bucknell.edu/channel/Faculty+Colloquium"
        outcome = fetcher(TheWeb({link: html(link)}), Recordings(), BUCKNELL)(link, tmp_path)
        assert outcome.kind == PAGE

    def test_a_link_on_another_host_goes_the_ordinary_way(self, tmp_path):
        link = "https://elsewhere.example.org/media/t/1_8mfw2kki"
        outcome = fetcher(TheWeb({link: Page(404, HTML)}), Recordings(), BUCKNELL)(link, tmp_path)
        assert outcome.kind == GONE

    def test_a_profile_with_no_kaltura_hosts_treats_every_link_alike(self, tmp_path):
        link = "https://mediaspace.bucknell.edu/media/t/1_8mfw2kki"
        outcome = fetcher(TheWeb({link: Page(404, HTML)}), Recordings())(link, tmp_path)
        assert outcome.kind == GONE


class Socket:
    def __init__(self, peer):
        self._peer = peer

    def getpeername(self):
        return (self._peer, 443)


class Answer:
    def __init__(self, status=200, headers=None, chunks=(b"",), fail=None,
                 peer="93.184.216.34"):
        self.status_code = status
        self.headers = headers or {}
        self._chunks, self._fail = chunks, fail
        self.closed = False
        if peer is not None:
            # where `requests` keeps the connection an answer came over
            self.raw = SimpleNamespace(connection=SimpleNamespace(sock=Socket(peer)))

    def iter_content(self, chunk_size=None):
        yield from self._chunks
        if self._fail:
            raise self._fail

    def close(self):
        self.closed = True


class Session:
    """An HTTP session answering from a dict of address → Answer."""

    def __init__(self, answers: dict):
        self.answers = answers

    def get(self, url, **kwargs):
        answer = self.answers[url]
        if isinstance(answer, Exception):
            raise answer
        return answer


PUBLIC = {"a.example": ["93.184.216.34"], "b.example": ["93.184.216.35"]}


def web(answers, addresses=None):
    known = {**PUBLIC, **(addresses or {})}

    def lookup(host):
        if host not in known:
            raise OSError(f"Name or service not known: {host}")
        return known[host]

    return RequestsWeb(session=Session(answers), addresses=lookup)


class TestTheRealWeb:
    def test_what_an_address_answers_with(self):
        answers = {"https://a.example/x": Answer(200, {
            "Content-Type": "application/pdf; charset=binary",
            "Content-Disposition": 'attachment; filename="Report 2020.pdf"',
        })}
        page = web(answers).look("https://a.example/x")
        assert page == Page(200, "application/pdf", "Report 2020.pdf", "https://a.example/x")

    def test_a_missing_address_is_an_answer_not_an_error(self):
        assert web({"https://a.example/x": Answer(404)}).look("https://a.example/x").status == 404

    def test_redirects_are_followed_to_where_they_end(self):
        answers = {
            "https://a.example/go": Answer(302, {"Location": "/moved"}),
            "https://a.example/moved": Answer(301, {"Location": "https://b.example/file.pdf"}),
            "https://b.example/file.pdf": Answer(200, {"Content-Type": "application/pdf"}),
        }
        page = web(answers).look("https://a.example/go")
        assert (page.status, page.url) == (200, "https://b.example/file.pdf")

    def test_redirects_that_never_end_are_an_error(self):
        answers = {"https://a.example/loop": Answer(302, {"Location": "/loop"})}
        with pytest.raises(WebError):
            web(answers).look("https://a.example/loop")

    @pytest.mark.parametrize(
        "error", [requests.ConnectionError("refused"), requests.Timeout("timed out"),
                  requests.exceptions.SSLError("bad certificate")],
    )
    def test_an_address_that_cannot_be_reached_is_an_error(self, error):
        with pytest.raises(WebError):
            web({"https://a.example/x": error}).look("https://a.example/x")

    def as_requests_words_it(self, kind, cause):
        """A failure worded the way `requests` words one: the pool, the
        retries, and the connection object with its address in memory."""
        return kind(
            "HTTPSConnectionPool(host='a.example', port=443): Max retries exceeded with "
            f"url: /x (Caused by {cause})"
        )

    @pytest.mark.parametrize(
        "kind, cause, said",
        [
            (requests.ConnectTimeout,
             ("ConnectTimeoutError(<HTTPSConnection(host='a.example', port=443) at "
             "0x7f1c2a3b4c50>, 'Connection to a.example timed out. (connect timeout=15)')"),
             "in time"),
            (requests.ReadTimeout, "ReadTimeoutError('Read timed out.')", "in time"),
            (requests.exceptions.SSLError,
             ("SSLError(SSLCertVerificationError(1, '[SSL: CERTIFICATE_VERIFY_FAILED] "
             "certificate verify failed'))"),
             "certificate"),
            (requests.ConnectionError,
             ("NewConnectionError('<HTTPSConnection(host='a.example', port=443) at "
             "0x7f1c2a3b4c50>: Failed to establish a new connection: [Errno 111] "
             "Connection refused')"),
             "Connection refused"),
            (requests.ConnectionError,
             ("NewConnectionError(\"HTTPSConnection(host='a.example', port=443): Failed to "
             "establish a new connection: [Errno 101] Network is unreachable\")"),
             "Network is unreachable"),
        ],
    )
    def test_why_an_address_could_not_be_reached_is_said_plainly(self, kind, cause, said):
        error = self.as_requests_words_it(kind, cause)
        with pytest.raises(WebError) as raised:
            web({"https://a.example/x": error}).look("https://a.example/x")
        message = str(raised.value)
        assert said in message
        # nothing of the machinery, and nothing that differs from run to run
        for noise in ("Max retries", "Pool(", "0x7f", "Caused by", "host="):
            assert noise not in message

    def test_a_host_that_does_not_exist_is_an_error(self):
        with pytest.raises(WebError):
            web({}).look("https://nowhere.example/x")

    @pytest.mark.parametrize(
        "address", ["127.0.0.1", "10.0.0.5", "192.168.1.10", "169.254.169.254", "::1"]
    )
    def test_an_address_inside_the_operators_network_is_never_asked(self, address):
        # what such an address serves would end up attached to a public record
        answers = {"http://inside.example/secrets": Answer(200, {"Content-Type": "text/plain"})}
        inside = web(answers, {"inside.example": [address]})
        with pytest.raises(WebError, match="public"):
            inside.look("http://inside.example/secrets")

    def test_a_redirect_into_the_operators_network_is_not_followed(self):
        answers = {
            "https://a.example/go": Answer(302, {"Location": "http://inside.example/secrets"}),
            "http://inside.example/secrets": Answer(200, {"Content-Type": "text/plain"}),
        }
        with pytest.raises(WebError, match="public"):
            web(answers, {"inside.example": ["169.254.169.254"]}).look("https://a.example/go")

    @pytest.mark.parametrize(
        "url",
        [
            "https://a.example@inside.example/secrets",
            "https://user:pw@a.example/x",
            "https://a.example\\@inside.example/secrets",
            "https://a.example/x\x00y",
            "https://a.example/x\x7fy",
        ],
    )
    def test_an_address_that_can_be_read_two_ways_is_never_asked(self, url):
        answers = {url: Answer(200, {"Content-Type": "text/plain"})}
        with pytest.raises(WebError):
            web(answers, {"inside.example": ["93.184.216.36"]}).look(url)

    def test_an_answer_that_came_from_inside_the_network_is_not_read(self):
        # the name was public when looked up, and something else when connected to
        answer = Answer(200, {"Content-Type": "text/plain"}, peer="169.254.169.254")
        with pytest.raises(WebError, match="public"):
            web({"https://a.example/x": answer}).look("https://a.example/x")
        assert answer.closed

    def test_an_answer_whose_origin_cannot_be_seen_is_not_read(self):
        answer = Answer(200, {"Content-Type": "text/plain"}, peer=None)
        with pytest.raises(WebError, match="public"):
            web({"https://a.example/x": answer}).look("https://a.example/x")
        assert answer.closed

    def test_a_file_whose_origin_cannot_be_seen_is_not_saved(self, tmp_path):
        answer = Answer(200, chunks=(b"secret",), peer=None)
        with pytest.raises(WebError, match="public"):
            web({"https://a.example/f": answer}).save("https://a.example/f", tmp_path / "f")
        assert list(tmp_path.iterdir()) == []

    def test_a_refusal_is_an_answer_wherever_it_came_from(self):
        # nothing of it is read, so a dead link is still known to be dead
        answers = {"https://a.example/x": Answer(404, peer=None)}
        assert web(answers).look("https://a.example/x").status == 404

    def test_a_redirect_is_followed_wherever_it_came_from(self):
        answers = {
            "https://a.example/go": Answer(302, {"Location": "/file.pdf"}, peer=None),
            "https://a.example/file.pdf": Answer(200, {"Content-Type": "application/pdf"}),
        }
        assert web(answers).look("https://a.example/go").url == "https://a.example/file.pdf"

    def test_an_answer_that_came_from_a_public_address_is_read(self):
        answer = Answer(200, {"Content-Type": "application/pdf"}, peer="93.184.216.34")
        assert web({"https://a.example/x": answer}).look("https://a.example/x").status == 200

    def test_a_file_from_inside_the_network_is_not_saved(self, tmp_path):
        answer = Answer(200, chunks=(b"secret",), peer="10.0.0.5")
        with pytest.raises(WebError, match="public"):
            web({"https://a.example/f": answer}).save("https://a.example/f", tmp_path / "f")
        assert list(tmp_path.iterdir()) == []

    @pytest.mark.parametrize(
        "url, addresses",
        [
            ("https://inside.example/x", {"inside.example": ["10.0.0.5"]}),
            ("https://user:pw@a.example/x", None),
        ],
    )
    def test_an_address_that_may_not_be_asked_is_refused_as_such(self, url, addresses):
        with pytest.raises(WebRefused):
            web({}, addresses).look(url)

    def test_an_address_that_only_cannot_be_reached_is_not_a_refusal(self):
        with pytest.raises(WebError) as raised:
            web({"https://a.example/x": requests.Timeout("timed out")}).look("https://a.example/x")
        assert not isinstance(raised.value, WebRefused)

    def test_a_file_that_cannot_be_written_is_the_disks_fault(self, tmp_path):
        (tmp_path / "taken").write_bytes(b"a file where the folder should be")
        answers = {"https://a.example/f.pdf": Answer(200, chunks=(b"ab",))}
        with pytest.raises(OSError):
            web(answers).save("https://a.example/f.pdf", tmp_path / "taken" / "f.pdf")

    def test_a_file_is_saved_whole(self, tmp_path):
        answers = {"https://a.example/f.pdf": Answer(200, chunks=(b"ab", b"cd"))}
        web(answers).save("https://a.example/f.pdf", tmp_path / "d" / "f.pdf")
        assert (tmp_path / "d" / "f.pdf").read_bytes() == b"abcd"
        assert [path.name for path in (tmp_path / "d").iterdir()] == ["f.pdf"]

    def test_a_download_cut_short_leaves_no_file(self, tmp_path):
        broken = Answer(200, chunks=(b"ab",), fail=requests.ConnectionError("lost"))
        with pytest.raises(WebError):
            web({"https://a.example/f.pdf": broken}).save(
                "https://a.example/f.pdf", tmp_path / "f.pdf"
            )
        assert list(tmp_path.iterdir()) == []

    def test_a_file_that_is_refused_is_not_saved(self, tmp_path):
        with pytest.raises(WebError):
            web({"https://a.example/f.pdf": Answer(403)}).save(
                "https://a.example/f.pdf", tmp_path / "f.pdf"
            )
        assert list(tmp_path.iterdir()) == []


def test_a_fetched_file_is_never_outside_its_directory(tmp_path):
    """Whatever yt-dlp says it wrote, only a file in the link's own directory
    is taken as the link's file."""

    class Astray(Recordings):
        def download(self, target, directory):
            elsewhere = Path(tmp_path / "elsewhere.mp4")
            elsewhere.write_bytes(b"1")
            return elsewhere

    recordings = Astray({LINK: {"extractor": "vimeo", "_type": "video"}})
    outcome = fetcher(TheWeb({LINK: html(LINK)}), recordings)(LINK, tmp_path / "d")
    assert outcome.kind == UNFETCHED


class TestANameThatChangesItsAddress:
    """A name can give a public address when it is checked and a private one
    when it is connected to. A stand-in for the name service does exactly
    that, pointing at a listener on this machine that must never be reached."""

    @pytest.fixture
    def inside(self):
        import http.server
        import threading

        reached = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                reached.append(self.path)
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        yield server.server_address[1], reached
        server.shutdown()
        server.server_close()

    def changing_name(self, monkeypatch):
        import socket

        real = socket.getaddrinfo
        asked = []

        def lookup(host, port, *args, **kwargs):
            if host != "rebind.example":
                return real(host, port, *args, **kwargs)
            asked.append(host)
            address = "93.184.216.34" if len(asked) == 1 else "127.0.0.1"
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port or 0))]

        monkeypatch.setattr(socket, "getaddrinfo", lookup)

    def test_the_private_address_is_never_connected_to(self, inside, monkeypatch):
        port, reached = inside
        self.changing_name(monkeypatch)
        with pytest.raises(WebError):
            RequestsWeb().look(f"http://rebind.example:{port}/secret")
        assert reached == []

    def test_nothing_is_saved_from_it(self, inside, monkeypatch, tmp_path):
        port, reached = inside
        self.changing_name(monkeypatch)
        with pytest.raises(WebError):
            RequestsWeb().save(f"http://rebind.example:{port}/secret", tmp_path / "f")
        assert reached == []
        assert list(tmp_path.iterdir()) == []

    def test_a_proxy_named_by_the_environment_is_not_used(self, inside, monkeypatch):
        # a proxy would look the name up itself, where it cannot be checked
        port, reached = inside
        self.changing_name(monkeypatch)
        for name in ("HTTP_PROXY", "http_proxy"):
            monkeypatch.setenv(name, f"http://127.0.0.1:{port}")
        with pytest.raises(WebError):
            RequestsWeb().look("http://rebind.example/secret")
        assert reached == []
