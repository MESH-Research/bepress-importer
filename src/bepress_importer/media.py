"""The media a record links to: what each link turned out to be, and a
cache that remembers it and holds the files downloaded.

See docs/superpowers/specs/2026-12-02-multimedia-links-design.md.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import mimetypes
import re
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from bepress_importer.profiles import KalturaSettings
from bepress_importer.tools import ToolError
from bepress_importer.ytdlp import YtDlpError, YtDlpNotRun

# What a link can turn out to be.
FILE = "file"            # downloaded: a file to attach
PAGE = "page"            # a web page: kept as a link
UNFETCHED = "unfetched"  # could not be reached or downloaded: kept as a link
GONE = "gone"            # the address answers 404: kept as a link
INVALID = "invalid"      # not a link at all: left out
# Not an answer about a link: what a conversion counts a downloaded file as
# when the record already has that very file from the archive.
ALREADY_HELD = "already-held"


@dataclass(frozen=True)
class MediaOutcome:
    """What a media link turned out to be."""

    kind: str
    name: str = ""    # FILE: the file's name
    size: int = 0     # FILE: its size in bytes
    via: str = ""     # FILE: how it was fetched
    detail: str = ""  # why it is a link, or gone


# fetch(link, directory): find out what a link is, downloading a file into
# `directory` when it is one.
Fetcher = Callable[[str, Path], MediaOutcome]


def is_link(text: str) -> bool:
    """Whether a cell holds one web address and nothing else."""
    return re.fullmatch(r"https?://[^\s/?#]+\S*", text.strip(), flags=re.IGNORECASE) is not None


class MediaCache:
    """What every link turned out to be, and the files downloaded, on disk.

    <root>/index.json has an entry per link; a link's file is at
    <root>/<digest of the link>/<name>. The index is written whenever an
    answer is added, so a run that is interrupted keeps what it has.
    """

    def __init__(self, root: Path) -> None:
        self._root = Path(root)
        self._links: dict[str, dict] | None = None

    def _index(self) -> dict[str, dict]:
        if self._links is None:
            self._links = {}
            try:
                data = json.loads((self._root / "index.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = None
            links = data.get("links") if isinstance(data, dict) else None
            if isinstance(links, dict):
                self._links = {
                    link: entry for link, entry in links.items() if isinstance(entry, dict)
                }
        return self._links

    def directory(self, link: str) -> Path:
        """Where a link's file is kept."""
        return self._root / hashlib.sha256(link.encode("utf-8")).hexdigest()[:16]

    def _outcome(self, link: str) -> MediaOutcome | None:
        entry = self._index().get(link)
        if entry is None:
            return None
        try:
            return MediaOutcome(
                kind=str(entry["kind"]), name=str(entry.get("name", "")),
                size=int(entry.get("size", 0)), via=str(entry.get("via", "")),
                detail=str(entry.get("detail", "")),
            )
        except (KeyError, TypeError, ValueError):
            return None

    def file_of(self, link: str) -> Path | None:
        """The file downloaded for a link, if there is one and it is whole."""
        outcome = self._outcome(link)
        if outcome is None or outcome.kind != FILE:
            return None
        directory = self.directory(link)
        path = directory / outcome.name
        if path.parent != directory or not path.is_file():
            return None  # a name that is not a plain file name is not ours
        return path if path.stat().st_size == outcome.size else None

    def drop_broken_file(self, link: str) -> None:
        """Remove a link's file if it is no longer the size that was
        recorded. yt-dlp leaves a file that is already there alone, so one
        that was cut short would otherwise be taken as it is. (A download
        still under way has another name and is left to be resumed.)"""
        outcome = self._outcome(link)
        if outcome is None or outcome.kind != FILE or self.file_of(link) is not None:
            return
        directory = self.directory(link)
        path = directory / outcome.name
        if path.parent == directory and path.is_file():
            path.unlink()

    def get(self, link: str) -> MediaOutcome | None:
        """What a link turned out to be, if it has been asked about. A file
        answer counts only while the file is there, at its recorded size."""
        outcome = self._outcome(link)
        if outcome is not None and outcome.kind == FILE and self.file_of(link) is None:
            return None
        return outcome

    def put(self, link: str, outcome: MediaOutcome, checked: str = "") -> None:
        """Remember what a link turned out to be (and when it was asked)."""
        entry = {name: value for name, value in vars(outcome).items() if value or name == "kind"}
        if checked:
            entry["checked"] = checked
        if outcome.kind == FILE:
            entry["folder"] = self.directory(link).name  # for a person looking for it
        self._index()[link] = entry
        self._root.mkdir(parents=True, exist_ok=True)
        path = self._root / "index.json"
        part = path.with_name(path.name + ".part")
        part.write_text(
            json.dumps({"links": self._index()}, indent=2, sort_keys=True, ensure_ascii=False)
            + "\n",
            encoding="utf-8",
        )
        part.replace(path)


class MediaResolver:
    """Says what each media link is: from the cache, or by fetching.

    Without `fetch` nothing is contacted. With `recheck`, links that did not
    end in a file are asked about again.
    """

    def __init__(self, cache: MediaCache, fetch: Fetcher | None = None,
                 recheck: bool = False, today: str = "") -> None:
        self._cache = cache
        self._fetch = fetch
        self._recheck = recheck
        self._today = today
        self._asked: dict[str, MediaOutcome] = {}  # this run's answers

    def resolve(self, text: str) -> MediaOutcome:
        """What the link in a cell is. Never raises: a link that cannot be
        sorted out is UNFETCHED, with the reason.

        What the fetcher answers is remembered. What it raises is not: that
        is a failure of this machine (yt-dlp could not be had or started,
        the disk is full), which says nothing about the link, so the link is
        asked about again on the next run."""
        link = text.strip()
        if not is_link(link):
            return MediaOutcome(INVALID, detail="not a link")
        if link in self._asked:
            return self._asked[link]
        known = self._cache.get(link)
        again = self._recheck and self._fetch is not None and (
            known is None or known.kind != FILE
        )
        if known is not None and not again:
            return known
        if self._fetch is None:
            return MediaOutcome(UNFETCHED, detail="not checked yet: media fetching is off")
        try:
            if known is None:
                self._cache.drop_broken_file(link)
            outcome = self._fetch(link, self._cache.directory(link))
            self._cache.put(link, outcome, checked=self._today)
        except Exception as exc:  # noqa: BLE001 - one link must not stop a conversion
            outcome = MediaOutcome(UNFETCHED, detail=f"{type(exc).__name__}: {exc}")
        self._asked[link] = outcome
        return outcome


class WebError(Exception):
    """An address could not be reached, or may not be asked."""


class WebRefused(WebError):
    """An address may not be asked: it is not a plain public address."""


@dataclass(frozen=True)
class Page:
    """What an address answers with."""

    status: int
    content_type: str = ""
    filename: str = ""  # the name the server gives the file, if it gives one
    url: str = ""       # where redirects ended


_WEB_PAGE_TYPES = ("", "text/html", "application/xhtml+xml")
_NAME_LIMIT = 150


def file_name(page: Page, link: str) -> str:
    """A safe name for a file fetched from an address: the name the server
    gives it, else the last part of the address it was served from, with an
    extension for its type when it has none."""
    name = page.filename.strip()
    if not name:
        path = urllib.parse.urlsplit(page.url or link).path
        name = urllib.parse.unquote(path.rstrip("/").rsplit("/", 1)[-1])
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name.replace("\\", "/")).strip("._")
    stem, dot, extension = name.rpartition(".")
    if not dot or not extension.isalnum() or len(extension) > 8:
        stem, extension = name, (mimetypes.guess_extension(page.content_type) or "").lstrip(".")
    stem = stem or "media"
    suffix = f".{extension}" if extension else ""
    return stem[: _NAME_LIMIT - len(suffix)] + suffix


def _public_addresses(host: str) -> list[str]:
    import socket

    return [info[4][0] for info in socket.getaddrinfo(host, None)]


def _is_public(address: str) -> bool:
    import ipaddress

    try:
        return ipaddress.ip_address(address.split("%", 1)[0]).is_global
    except ValueError:
        return False


def _why(exc: Exception) -> str:
    """Why an address could not be reached, in words a person can read.
    `requests` words a failure with its pool, its retries and the connection
    object's place in memory, which also differs from run to run."""
    import requests

    if isinstance(exc, requests.exceptions.SSLError):
        return "the site's certificate could not be verified"
    if isinstance(exc, requests.Timeout):
        return "the site did not answer in time"
    text = str(exc)
    caused = re.search(r"\(Caused by (.*)\)\s*$", text, re.DOTALL)
    if caused:
        text = caused.group(1)
    text = re.sub(r"<[^<>]*\bat 0x[0-9a-fA-F]+>:?\s*", "", text)
    text = re.sub(r"^\w+\((.*)\)$", r"\1", text, flags=re.DOTALL).strip("'\" ")
    text = re.sub(r"^\w+\(host=[^)]*\):\s*", "", text)  # the connection it was tried on
    return text or type(exc).__name__


def _public_only_session():
    """A `requests` session that connects only to public addresses.

    A name is looked up once for each connection, every address it has must
    be public, and the connection is made to one of exactly those addresses,
    so a name cannot be public when checked and something else when
    connected to. No proxy is used: a proxy looks names up itself.
    """
    import socket

    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.connection import HTTPConnection, HTTPSConnection
    from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
    from urllib3.exceptions import ConnectTimeoutError, NewConnectionError
    from urllib3.util import connection

    def connect(conn):
        host = conn._dns_host
        try:
            found = socket.getaddrinfo(host, conn.port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise NewConnectionError(conn, f"{host} could not be found: {exc}") from exc
        addresses = list(dict.fromkeys(str(info[4][0]) for info in found))
        if not addresses or not all(_is_public(address) for address in addresses):
            raise NewConnectionError(
                conn, f"{host} is not a public address; it is not connected to"
            )
        failure: OSError | None = None
        for address in addresses:
            try:
                return connection.create_connection(
                    (address, conn.port), conn.timeout,
                    source_address=conn.source_address, socket_options=conn.socket_options,
                )
            except OSError as exc:
                failure = exc
        if isinstance(failure, TimeoutError):
            raise ConnectTimeoutError(conn, f"Connection to {host} timed out") from failure
        raise NewConnectionError(
            conn, f"Failed to establish a new connection: {failure}"
        ) from failure

    class PublicHTTP(HTTPConnection):
        def _new_conn(self):
            return connect(self)

    class PublicHTTPS(HTTPSConnection):
        def _new_conn(self):
            return connect(self)

    class PublicHTTPPool(HTTPConnectionPool):
        ConnectionCls = PublicHTTP

    class PublicHTTPSPool(HTTPSConnectionPool):
        ConnectionCls = PublicHTTPS

    class PublicOnly(HTTPAdapter):
        def init_poolmanager(self, *args, **kwargs):
            super().init_poolmanager(*args, **kwargs)
            self.poolmanager.pool_classes_by_scheme = {
                "http": PublicHTTPPool, "https": PublicHTTPSPool,
            }

    session = requests.Session()
    session.trust_env = False
    session.mount("http://", PublicOnly())
    session.mount("https://", PublicOnly())
    return session


class RequestsWeb:
    """The web, through `requests`.

    Only public addresses are asked: what an address serves may end up
    attached to a public record, so a link (or a redirect) into the
    operator's own network is refused.
    """

    USER_AGENT = (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0 Safari/537.36"
    )
    TIMEOUT = (15, 120)
    REDIRECTS = 10

    def __init__(self, session=None, addresses: Callable[[str], list[str]] | None = None) -> None:
        self._session = session
        self._addresses = addresses or _public_addresses

    def _check_public(self, url: str) -> None:
        """Refuse an address that is not plainly one public host.

        The host checked is the one `requests` would connect to (urllib3
        reads the address for both), and an address that could be read two
        ways (a login before the host, a backslash, a control character) is
        refused outright.
        """
        from urllib3.exceptions import LocationParseError
        from urllib3.util import parse_url

        if "\\" in url or any(
            ord(character) < 33 or ord(character) == 127 for character in url
        ):
            raise WebRefused(f"{url!r} is not a plain web address; it is not asked")
        try:
            parsed = parse_url(url)
        except LocationParseError as exc:
            raise WebRefused(f"{url!r} is not a web address: {exc}") from exc
        host = (parsed.host or "").strip("[]")
        if not host or parsed.auth:
            raise WebRefused(f"{url!r} is not a plain web address; it is not asked")
        try:
            addresses = self._addresses(host)
        except OSError as exc:
            raise WebError(f"{host} could not be found: {exc}") from exc
        if not addresses:
            raise WebError(f"{host} could not be found")
        for address in addresses:
            if not _is_public(address):
                raise WebRefused(
                    f"{host} is not a public address ({address}); it is not asked"
                )

    def _check_peer(self, response, url: str, read: bool) -> None:
        """Refuse an answer that did not come from a public address: a name
        can be public when looked up and something else when connected to.

        Checked before any of the answer is read. An answer that will be
        read (`read`) must be seen to come from a public address; one that
        is only a refusal or a redirect is let through when its connection
        can no longer be seen, since nothing of it is used.
        """
        try:
            peer = str(response.raw.connection.sock.getpeername()[0])
        except (AttributeError, IndexError, OSError, TypeError):
            peer = None
        if peer is None and not read:
            return
        if peer is None or not _is_public(peer):
            response.close()
            raise WebRefused(
                f"{url} was answered from {peer or 'an address that cannot be seen'}, "
                "not from a public address for certain; the answer is not read"
            )

    def _open(self, url: str):
        """The answer of an address, redirects followed; (response, final url)."""
        import requests

        if self._session is None:
            self._session = _public_only_session()
        for _ in range(self.REDIRECTS + 1):
            self._check_public(url)
            try:
                response = self._session.get(
                    url, stream=True, allow_redirects=False, timeout=self.TIMEOUT,
                    headers={"User-Agent": self.USER_AGENT},
                )
            except requests.RequestException as exc:
                raise WebError(_why(exc)) from exc
            location = response.headers.get("Location")
            redirect = response.status_code in (301, 302, 303, 307, 308) and bool(location)
            self._check_peer(
                response, url, read=not redirect and 200 <= response.status_code < 300
            )
            if redirect:
                response.close()
                url = urllib.parse.urljoin(url, location)
                if not is_link(url):
                    raise WebError(f"redirected to {url}, which is not a web address")
                continue
            return response, url
        raise WebError(f"more than {self.REDIRECTS} redirects")

    def look(self, url: str) -> Page:
        """What an address answers with, without reading its content."""
        response, final = self._open(url)
        try:
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0]
            disposition = response.headers.get("Content-Disposition", "")
            named = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", disposition, re.IGNORECASE)
            return Page(
                status=response.status_code,
                content_type=content_type.strip().lower(),
                filename=urllib.parse.unquote(named.group(1)).strip() if named else "",
                url=final,
            )
        finally:
            response.close()

    def save(self, url: str, destination: Path) -> None:
        """Download an address to a path. The bytes go to a ".part" file
        first, so a failed download leaves nothing under the real name.
        Raises WebError when the address fails, and OSError when the file
        cannot be written here."""
        import requests

        response, _ = self._open(url)
        destination = Path(destination)
        part = destination.with_name(destination.name + ".part")
        try:
            if response.status_code != 200:
                raise WebError(f"the address answers {response.status_code}")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with open(part, "wb") as handle:
                handle.writelines(response.iter_content(chunk_size=1 << 20))
            part.replace(destination)
        except requests.RequestException as exc:
            raise WebError(_why(exc)) from exc
        finally:
            response.close()
            with contextlib.suppress(OSError):
                part.unlink(missing_ok=True)


class MediaFetcher:
    """Finds out what a media link is, downloading it when it is a file or a
    recording yt-dlp can take.

    `ytdlp` makes yt-dlp ready (downloading it if need be); it is called only
    when a link needs it, and once.
    """

    def __init__(self, web, ytdlp: Callable[[], object],
                 kaltura: KalturaSettings | None = None) -> None:
        self._web = web
        self._make_ytdlp = ytdlp
        self._ytdlp = None
        self._unavailable: ToolError | None = None  # yt-dlp could not be had
        self._kaltura = kaltura

    def _kaltura_target(self, link: str) -> str | None:
        """`kaltura:<partner>:<entry>` for a recording on one of the
        profile's Kaltura hosts."""
        if self._kaltura is None:
            return None
        parts = urllib.parse.urlsplit(link)
        if (parts.hostname or "").lower() not in self._kaltura.hosts:
            return None
        entry = re.search(r"/([0-9]_[a-z0-9]{8})(?:/|$)", parts.path)
        return f"kaltura:{self._kaltura.partner_id}:{entry.group(1)}" if entry else None

    def _record(self, target: str, directory: Path) -> MediaOutcome:
        """Put a link to yt-dlp: a FILE when it is one recording of a site
        yt-dlp knows, a PAGE when it is not, UNFETCHED when yt-dlp fails on
        it. Raises when yt-dlp cannot be had or started, or the recording
        cannot be written: those say nothing about the link."""
        if self._unavailable is not None:
            raise self._unavailable
        if self._ytdlp is None:
            try:
                self._ytdlp = self._make_ytdlp()
            except ToolError as exc:
                self._unavailable = exc
                raise
        try:
            info = self._ytdlp.describe(target)
            extractor = str((info or {}).get("extractor") or "")
            # Of several recordings on a page none can be called the work.
            if (
                info is None or extractor.lower() in ("", "generic")
                or info.get("_type", "video") != "video"
            ):
                return MediaOutcome(PAGE, detail="a web page")
            written = Path(self._ytdlp.download(target, directory))
            if written.parent.resolve() != Path(directory).resolve():
                raise YtDlpError(f"yt-dlp wrote {written}, outside the media cache")
            via = f"yt-dlp ({extractor})"
            if not getattr(self._ytdlp, "joins", True):
                via += ", best single file: no ffmpeg"
            return MediaOutcome(FILE, name=written.name, size=written.stat().st_size, via=via)
        except YtDlpNotRun:
            raise
        except YtDlpError as exc:
            return MediaOutcome(UNFETCHED, detail=f"yt-dlp could not download it: {exc}")

    def _despite(self, reason: str, link: str, directory: Path) -> MediaOutcome:
        """A link whose page refused a plain request or could not be reached:
        a site may still give its recording to the reader yt-dlp has for it.
        (yt-dlp contacts only sites it knows, so any other link costs
        nothing.) When it is of no such site, `reason` is why it is kept."""
        outcome = self._record(link, directory)
        return MediaOutcome(UNFETCHED, detail=reason) if outcome.kind == PAGE else outcome

    def __call__(self, link: str, directory: Path) -> MediaOutcome:
        target = self._kaltura_target(link)
        if target is not None:
            return self._record(target, directory)
        try:
            page = self._web.look(link)
        except WebRefused as exc:
            return MediaOutcome(UNFETCHED, detail=f"not asked: {exc}")
        except WebError as exc:
            return self._despite(f"could not be reached: {exc}", link, directory)
        if page.status in (404, 410):
            return MediaOutcome(GONE, detail=f"the address answers {page.status}")
        if not 200 <= page.status < 300:
            return self._despite(f"the address answers {page.status}", link, directory)
        if page.content_type not in _WEB_PAGE_TYPES:
            name = file_name(page, link)
            try:
                self._web.save(page.url or link, Path(directory) / name)
            except WebError as exc:
                return MediaOutcome(UNFETCHED, detail=f"could not be downloaded: {exc}")
            size = (Path(directory) / name).stat().st_size
            return MediaOutcome(FILE, name=name, size=size, via="direct download")
        outcome = self._record(link, directory)
        if outcome.kind == PAGE and page.url and page.url != link:
            # a short link: what it leads to may be a recording
            outcome = self._record(page.url, directory)
        return outcome
