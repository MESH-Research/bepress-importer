# Media behind `multimedia_url` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `convert` downloads the media a record's `multimedia_url` points to and attaches it as a file, keeps the link on the record, and drops links that are dead.

**Architecture:** A `MediaResolver` (cache + optional fetcher) is handed to `convert_workbook`, as the ROR resolver is. The fetcher sorts a link into file / page / unfetched / gone using an HTTP look and yt-dlp, which `tools.py` downloads for the platform. Downloaded files live in a media cache that `upload-client` reads for entries whose `source` is not `s3://`.

**Tech Stack:** Python 3.12, click, requests, pytest, uv. yt-dlp and ffmpeg are external programs fetched at run time, never Python dependencies.

**Spec:** `docs/superpowers/specs/2026-12-02-multimedia-links-design.md`

## Global Constraints

- Red/green TDD: every test is run and seen to fail before the code that passes it. Stubs raise `NotImplementedError` so a test fails on behaviour, not on import.
- Tests fake HTTP, yt-dlp (the subprocess runner) and tool downloads; nothing touches the network.
- Tests assert behaviour (return values, files written, records produced), never call counts or log wording.
- `uv run pytest -q` and `uv run ruff check .` pass before every commit. Conventional commits, no attribution lines.
- A profile without `[media]` converts exactly as before; the existing 1882 tests keep passing.
- With a filled cache, conversion output is byte-identical between runs.
- `media-cache/` and `tools/` are git-ignored.

## Review Focus

- A cell with surrounding white space or two links: only one clean `http(s)://` address is a link; anything else is left out and reported, never fetched.
- A cached file deleted or truncated on disk: it is fetched again, not attached at the stale size.
- yt-dlp exits non-zero with something other than "Unsupported URL" (login needed, video removed, network): the link is kept and reported, conversion carries on.
- The tool download arrives corrupt (checksum mismatch): nothing is left in `tools/` under the real name, and the links that needed it are reported as unfetched.
- Two records of a collection whose media has the same file name, and media named like a file the record already has: every entry key stays unique.

---

## File structure

| File | Responsibility |
|---|---|
| `src/bepress_importer/profiles/__init__.py` | `[media]` settings (`MediaSettings`, `KalturaSettings`) |
| `src/bepress_importer/tools.py` (new) | Fetch yt-dlp and ffmpeg for this platform into a tools directory |
| `src/bepress_importer/ytdlp.py` (new) | Run yt-dlp: describe a link, download it |
| `src/bepress_importer/media.py` (new) | `MediaOutcome`, `MediaCache`, `MediaResolver`, `MediaFetcher`, `RequestsWeb` |
| `src/bepress_importer/convert.py`, `record_files.py`, `conversion_log.py` | Put outcomes on records and in the log |
| `src/bepress_importer/conversion.py`, `cli.py` | Options, building the resolver, progress |
| `src/bepress_importer/upload_files.py`, `upload_run.py` | Media-cache sources at upload |
| `src/bepress_importer/manifest.py`, `pipeline.py` | Manifest settings |
| `profiles/inventory-bucknell.toml`, `README.md`, `.gitignore`, `manifests/bucknell.toml` | Bucknell configuration and documentation |

---

### Task 1: `[media]` in a profile

**Files:** Modify `src/bepress_importer/profiles/__init__.py`; Test `tests/test_profiles.py`

**Produces:**
```python
@dataclass(frozen=True)
class KalturaSettings:
    partner_id: str
    hosts: tuple[str, ...]

@dataclass(frozen=True)
class MediaSettings:
    column: str
    kaltura: KalturaSettings | None = None

Profile.media: MediaSettings | None = None
```

- [ ] Tests (`class TestMediaSettings`): a profile with `[media] column = "multimedia_url"` gives `profile.media.column == "multimedia_url"` and `kaltura is None`; `[media.kaltura] partner_id = "662741"`, `hosts = ["mediaspace.bucknell.edu"]` are read (an integer partner id is accepted and becomes `"662741"`); no `[media]` gives `media is None`; `[media]` without `column`, `[media.kaltura]` without `partner_id`, or with `hosts` not a list of strings, each raise `ProfileError` matching `r"\[media"`.
- [ ] Run, see them fail (`Profile` has no `media`).
- [ ] Implement `_parse_media(raw, path)`; hosts are lower-cased.
- [ ] Run, pass, lint, commit `feat(profiles): read the [media] settings`.

### Task 2: tools for this machine

**Files:** Create `src/bepress_importer/tools.py`; Test `tests/test_tools.py`

**Produces:**
```python
class ToolError(Exception): ...
Fetch = Callable[[str, Path], None]          # download a URL to a path
@dataclass(frozen=True)
class Platform:
    system: str    # "Linux" | "Darwin" | "Windows" | ...
    machine: str   # "x86_64", "aarch64", "AMD64", "ARM64", ...
    musl: bool = False
def this_platform() -> Platform
def ytdlp_asset(platform: Platform) -> str               # "yt-dlp" (the zip application) when no build fits
def ffmpeg_asset(platform: Platform) -> str | None
def ensure_ytdlp(tools_dir: Path, *, fetch: Fetch = download, platform: Platform | None = None) -> list[str]
def ensure_ffmpeg(tools_dir: Path, *, fetch: Fetch = download, platform: Platform | None = None,
                  which: Callable[[str], str | None] = shutil.which) -> Path | None
def download(url: str, destination: Path) -> None        # requests, streamed to ".part", then renamed
```
Release addresses: `https://github.com/yt-dlp/yt-dlp/releases/latest/download/<asset>` and its `SHA2-256SUMS` (lines `<hex>  <name>`); `https://github.com/yt-dlp/FFmpeg-Builds/releases/latest/download/<asset>` and its `checksums.sha256`.

Assets: Linux x86_64 → `yt-dlp_linux`; Linux aarch64/arm64 → `yt-dlp_linux_aarch64`; musl → `yt-dlp_musllinux`, `yt-dlp_musllinux_aarch64`; Darwin → `yt-dlp_macos`; Windows AMD64 → `yt-dlp.exe`, ARM64 → `yt-dlp_arm64.exe`, x86 → `yt-dlp_x86.exe`; anything else → `yt-dlp`. ffmpeg: Linux x86_64 → `ffmpeg-master-latest-linux64-gpl.tar.xz`, Linux aarch64 → `…-linuxarm64-gpl.tar.xz`, Windows AMD64 → `…-win64-gpl.zip`, Windows ARM64 → `…-winarm64-gpl.zip`, else `None`.

- [ ] Tests, with a fake `fetch` that writes given bytes for a URL (and a matching sums file):
  - `ytdlp_asset` / `ffmpeg_asset` for each platform above (parametrised).
  - `ensure_ytdlp` on Linux x86_64 returns `[str(tools/"yt-dlp_linux")]`, the file holds the bytes fetched and is executable.
  - on an unknown platform returns `[sys.executable, str(tools/"yt-dlp")]`.
  - a tool already in the directory is returned without fetching (fake `fetch` raises).
  - a checksum mismatch raises `ToolError`, and no `yt-dlp_linux` is left in the directory.
  - a release with no line for the asset in its sums raises `ToolError`.
  - a `fetch` that raises `OSError`/`requests.RequestException` surfaces as `ToolError`.
  - `ensure_ffmpeg`: `which` finding one returns that path; otherwise a fake `.tar.xz` holding `ffmpeg-x/bin/ffmpeg` and `ffprobe` is fetched and `tools/ffmpeg` is returned, executable, with the member's bytes; a `.zip` likewise gives `tools/ffmpeg.exe`; already in tools → no fetch; no build for the platform (Darwin) → `None`; a member path such as `../../evil` is never written outside `tools_dir` (only members named `ffmpeg`/`ffprobe`[`.exe`] are taken, by base name).
- [ ] Stub the functions (`raise NotImplementedError`), run, see fail.
- [ ] Implement.
- [ ] Run, pass, lint, commit `feat(tools): fetch yt-dlp and ffmpeg for the machine running the import`.

### Task 3: running yt-dlp

**Files:** Create `src/bepress_importer/ytdlp.py`; Test `tests/test_ytdlp.py`

**Produces:**
```python
class YtDlpError(Exception): ...                # yt-dlp knows the site and failed; str() is its ERROR line
class YtDlp:
    def __init__(self, command: list[str], ffmpeg: Path | None = None, run=subprocess.run) -> None
    def describe(self, target: str) -> dict | None      # yt-dlp's JSON; None for "Unsupported URL"
    def download(self, target: str, directory: Path) -> Path
```
`describe` runs `command + ["--dump-single-json", "--no-playlist", "--no-warnings", target]`. `download` runs with `--no-playlist --no-progress --no-warnings --restrict-filenames -P <directory> -o "%(title).120B.%(ext)s" --print after_move:filepath`, plus `--ffmpeg-location <ffmpeg's directory>` when there is an ffmpeg, or `-f b` when there is none; the file is the last line printed. `run` is called as `run(args, capture_output=True, text=True)`.

- [ ] Tests with a fake `run` returning `SimpleNamespace(returncode, stdout, stderr)`:
  - `describe` returns the parsed JSON on success.
  - returns `None` when stderr's last ERROR line says `Unsupported URL`.
  - raises `YtDlpError` carrying `"[youtube] abc: Video unavailable"` for any other failure (prefix `ERROR: ` removed).
  - raises `YtDlpError` when the output is not JSON, and when the program cannot be started (`run` raises `OSError`).
  - `download` returns the path yt-dlp prints (fake `run` creates the file); raises `YtDlpError` on a non-zero exit, and when the path printed does not exist.
  - with no ffmpeg the fake `run` is asked for format `b` (assert `"-f", "b"` in the args it received: this is the contract with yt-dlp, not an implementation detail); with one, for `--ffmpeg-location`.
- [ ] Stub, run, fail. Implement. Pass, lint, commit `feat(ytdlp): describe and download a link with yt-dlp`.

### Task 4: outcomes, the cache, the resolver

**Files:** Create `src/bepress_importer/media.py`; Test `tests/test_media.py`

**Produces:**
```python
FILE, PAGE, UNFETCHED, GONE, INVALID = "file", "page", "unfetched", "gone", "invalid"

@dataclass(frozen=True)
class MediaOutcome:
    kind: str
    name: str = ""      # FILE: the file's name
    size: int = 0       # FILE
    via: str = ""       # FILE: "yt-dlp (Kaltura)" | "direct download"
    detail: str = ""    # why it is a link, or gone

def is_link(text: str) -> bool            # exactly one http(s):// address, no white space inside
Fetcher = Callable[[str, Path], MediaOutcome]   # (link, directory to put a file in)

class MediaCache:
    def __init__(self, root: Path) -> None
    def get(self, link: str) -> MediaOutcome | None      # a FILE answer only while its file is there at that size
    def put(self, link: str, outcome: MediaOutcome, checked: str = "") -> None   # writes index.json at once
    def directory(self, link: str) -> Path               # <root>/<sha256(link)[:16]>
    def file_of(self, link: str) -> Path | None          # the cached file, if it is a FILE and present

class MediaResolver:
    def __init__(self, cache: MediaCache | None = None, fetch: Fetcher | None = None,
                 recheck: bool = False, today: str = "") -> None
    def resolve(self, text: str) -> MediaOutcome
```
`resolve`: not a link → `INVALID`. Cached → that answer, unless `recheck` and a fetcher are given and the answer is not a FILE. Otherwise fetch, store, return. No fetcher and not cached → `MediaOutcome(UNFETCHED, detail="not checked yet: media fetching is off")`, not stored. A fetcher that raises any `Exception` → `UNFETCHED` with the error as detail, not stored. Within one resolver a link is fetched at most once.

- [ ] Tests:
  - `is_link`: true for `https://a.org/x`, `http://a.org`; false for `07/14/2023`, `Author`, `Clip from Vimeo.`, `https://a.org/x https://b.org/y`, `""`; surrounding white space is ignored by `resolve`.
  - a link is fetched once and answered from the cache by a second resolver over the same directory (the second has a fetcher that raises).
  - a FILE answer whose file is missing, or of another size, is fetched again.
  - PAGE, GONE and UNFETCHED answers are remembered; with `recheck=True` they are asked again and a FILE answer is not.
  - no fetcher: cached answers are given, an unknown link is UNFETCHED with "not checked yet".
  - a fetcher that raises gives UNFETCHED with the message, and the next resolver asks again.
  - `index.json` survives: after two `put`s, a new `MediaCache` reads both; an index that is not valid JSON is treated as empty (and replaced on the next `put`).
  - `file_of` gives the path for a present FILE, `None` otherwise; `directory` differs for two links and stays inside the root.
- [ ] Stub, run, fail. Implement. Pass, lint, commit `feat(media): remember what each media link turned out to be`.

### Task 5: sorting a link (the fetcher)

**Files:** Modify `src/bepress_importer/media.py`; Test `tests/test_media_fetch.py`

**Consumes:** `YtDlp`, `YtDlpError` (Task 3); `KalturaSettings` (Task 1); `ToolError` (Task 2).

**Produces:**
```python
class WebError(Exception): ...            # the address could not be reached
@dataclass(frozen=True)
class Page:
    status: int
    content_type: str = ""
    filename: str = ""                    # from Content-Disposition, if any
    url: str = ""                         # where redirects ended
class Web(Protocol):
    def look(self, url: str) -> Page: ...
    def save(self, url: str, destination: Path) -> None: ...
class RequestsWeb:                         # the real one: browser User-Agent, timeout (15, 120)
    ...
class MediaFetcher:
    def __init__(self, web: Web, ytdlp: Callable[[], YtDlp], kaltura: KalturaSettings | None = None) -> None
    def __call__(self, link: str, directory: Path) -> MediaOutcome
def file_name(page: Page, link: str) -> str   # sanitised; an extension from the content type if it has none
```
Order (spec, "What a link becomes"): Kaltura host with an entry id (`re.search(r"/([0-9]_[a-z0-9]{8})(?:[/?#]|$)", path)`) → yt-dlp target `kaltura:<partner>:<entry>`, no HTTP look. Else `web.look`: `WebError` → UNFETCHED "could not be reached: …"; 404/410 → GONE "the address answers 404"; other non-2xx → UNFETCHED "the address answers 403"; 2xx and content type not `text/html`/`application/xhtml+xml` (and not empty) → `web.save` → FILE via "direct download". Else yt-dlp `describe(link)`: `None`, extractor `generic`, or `_type` not `video` → PAGE; `YtDlpError`/`ToolError` → UNFETCHED "yt-dlp could not download it: …"; else `download` → FILE via `yt-dlp (<extractor>)`. `ytdlp()` is called only when yt-dlp is needed. A file's `size` is its size on disk.

- [ ] Tests with a fake `Web` (a dict of link → `Page` or `WebError`, `save` writing bytes) and a fake yt-dlp object (`describe`/`download` driven by a dict):
  - 404 and 410 → GONE; 403, 500 → UNFETCHED naming the status; `WebError` → UNFETCHED.
  - `application/pdf` → FILE, file in `directory`, `size` its length, name from the address's last segment (`a366c5.pdf`); from `Content-Disposition` when given; `%20` and spaces become `_`; an address with no extension and `image/jpeg` gets `.jpg`.
  - HTML + describe extractor `youtube` → FILE via `yt-dlp (youtube)`, with the name and size of the file yt-dlp wrote.
  - HTML + `None` → PAGE; extractor `generic` → PAGE; `_type == "playlist"` → PAGE.
  - HTML + `YtDlpError("[vimeo] 1: needs login")` → UNFETCHED with that text; `download` raising → UNFETCHED.
  - the tool cannot be had (`ytdlp` factory raises `ToolError`) → UNFETCHED, and a direct PDF is still a FILE without the factory being used (factory raises if called).
  - Kaltura: `https://mediaspace.bucknell.edu/media/t/1_8mfw2kki` and `…/media/Some+Title/1_8es8iutm/54390551` are described as `kaltura:662741:1_8mfw2kki` / `…:1_8es8iutm` (the fake records the target it was asked about and answers only for that one); a link on that host with no entry id, and a link on another host, go the ordinary way; the web is not consulted for a Kaltura target (fake `Web` raises).
  - `RequestsWeb` against a fake `requests`-style session: `look` reports status, content type without parameters, `Content-Disposition` filename and final URL; a `requests.RequestException` becomes `WebError`; `save` writes the body and leaves no `.part` file, and none of either when the stream fails.
- [ ] Stub, run, fail. Implement. Pass, lint, commit `feat(media): tell files, recordings, pages and dead links apart`.

### Task 6: media on the record

**Files:** Modify `src/bepress_importer/convert.py`, `record_files.py`, `conversion_log.py`; Test `tests/test_convert_media.py`

**Consumes:** `MediaResolver`, `MediaOutcome`, kinds, `is_link` (Task 4); `Profile.media` (Task 1).

**Produces:** `convert_workbook(workbook, profile, as_of, ror=None, files=None, media: MediaResolver | None = None)`; `ConversionResult.media: dict[str, int]` (kind → number of cells, plus `"attached"`); `FileRef.kind == "media"`; `conversion_log.describe_sheet(..., media: MediaSettings | None = None)` adding `doc["media"] = {"column": …}` and counting the column as mapped.

Behaviour (profile has `[media]`; a row's cell is non-empty):
- `media is None`: a link is added to `metadata.identifiers` as `{"identifier": link, "scheme": "url"}`; a non-link is left out with a "dropped" value change.
- FILE: entry `{"key", "size", "source": link}` joins the record's files (after its archive files, before names are made unique, subject to `options.size_limit`); `files.enabled` is true; the link identifier is added too; value change targets `/files/entries/<key>`.
- PAGE: identifier only. UNFETCHED: identifier, plus an `Issue` "… could not be fetched (<detail>); kept as a link".
- GONE, INVALID: nothing on the record; a "dropped" value change with the reason.
- An identifier the record already has is not repeated. A key the record already uses gets `media_` in front. Works with and without `[files]`/a file index.

- [ ] Tests (a small profile written to `tmp_path` with one sheet and `[media]`; a stub resolver class with `resolve` answering from a dict):
  - one test per bullet above, asserting the record's `files`, its url identifiers, `result.issues`, and the action of the value change for the column.
  - two records whose media has one name: both keys differ after conversion (no `[files]`, so the record id tells them apart).
  - media named like the record's archive file (`Paper.pdf` in a faked index): entries are `Paper.pdf` and `media_Paper.pdf`.
  - `size_limit` below the media's size: it is in `files.skipped`, not `entries`.
  - a profile without `[media]` ignores the column and never consults a resolver (one that raises).
  - `result.media` counts: e.g. `{"file": 1, "page": 1, "gone": 1}`.
  - conversion log: `describe_sheet(..., media=settings)["media"]["column"] == "multimedia_url"` and the column is not in `unmapped_columns`; `render_text` of a payload with it mentions the column.
- [ ] Run, fail (`convert_workbook` takes no `media`): add the parameter first as accepted-and-ignored so the failures are behavioural. Implement. Pass (whole suite), lint, commit `feat(convert): attach downloaded media and keep its link`.

### Task 7: `convert` options and the real resolver

**Files:** Modify `src/bepress_importer/conversion.py`, `cli.py`; Test `tests/test_conversion_media.py`, `tests/test_cli_convert.py`

**Produces:** `run_conversion(..., media_cache: str = "media-cache", media_fetch: bool = True, media_recheck: bool = False, tools_dir: str = "tools", media_fetcher: Fetcher | None = None)`; `convert --media-cache DIR --no-media-fetch --recheck-media --tools DIR`; `ConversionRun.media: dict[str, int]`.

`media_fetcher` lets a caller (and the tests) supply the fetcher; left out, `run_conversion` builds `MediaFetcher(RequestsWeb(), lambda: YtDlp(ensure_ytdlp(tools), ensure_ffmpeg(tools)), profile.media.kaltura)` lazily, with the yt-dlp object made once. No resolver at all when the profile has no `[media]` or `no_files` is set. Each fetch is echoed (`media: <link> … <kind>`), and a summary line when the profile has `[media]`. Without ffmpeg the run says once that the best single file is used.

- [ ] Tests (profile + CSV in `tmp_path`, a fake fetcher writing a file):
  - the fetched file is in `<media_cache>/…`, the record file has the entry with its size, and a second `run_conversion` with a fetcher that raises writes byte-identical record files.
  - `media_fetch=False` on an empty cache: the link is kept, an issue says it is not checked yet, nothing is fetched.
  - `media_recheck=True` asks again about a link cached as a page.
  - `no_files=True`: link kept, no fetch, no cache directory made.
  - `ConversionRun.media` carries the counts; the echo output has the summary line.
  - CLI: `convert --help` lists the four options; `--no-media-fetch` on the golden fixture changes nothing.
- [ ] Run, fail. Implement. Pass, lint, commit `feat(convert): fetch media through a cache while converting`.

### Task 8: sending cached media

**Files:** Modify `src/bepress_importer/upload_files.py`, `upload_run.py`, `cli.py`; Test `tests/test_upload_files.py`, `tests/test_cli_upload_files.py`

**Produces:** `FileCache(root, download, media: MediaCache | None = None)`; `upload_file(..., media_cache: str = "media-cache")`; `upload-client --media-cache DIR`.

- [ ] Tests: `fetch("https://…", size)` returns the media cache's file when present at that size; raises `FileFetchError` naming the link when it is absent, when its size differs, and when no media cache was given; an `s3://` source behaves as before. `batch_files` over a record with one archive entry and one media entry returns both. `upload_file` dry run counts media entries among the files; a real run (faked server, as in `tests/test_cli_upload_files.py`) sends the media file's bytes under its key.
- [ ] Run, fail. Implement. Pass, lint, commit `feat(upload-client): send media from the media cache`.

### Task 9: manifest settings

**Files:** Modify `src/bepress_importer/manifest.py`, `pipeline.py`; Test `tests/test_manifest.py`, `tests/test_pipeline.py`

**Produces:** `ConvertSettings.media_cache: str = "media-cache"`, `media_fetch: bool = True`, `media_recheck: bool = False`, `tools: str = "tools"`; the pipeline passes them to `run_conversion` and `media_cache` to `upload_file`.

- [ ] Tests: the four settings are read from `[convert]` and from a sub-collection's own `[collection.subcollection.convert]`; a wrong type is a manifest problem; a manifest run whose profile has `[media]` and whose cache already holds a file (seeded in `tmp_path`, `media_fetch = false`) uploads that file to the fake server.
- [ ] Run, fail. Implement. Pass, lint, commit `feat(import): media settings in the manifest`.

### Task 10: Bucknell profile and documentation

**Files:** Modify `profiles/inventory-bucknell.toml`, `tests/test_inventory_profile.py`, `README.md`, `.gitignore`, `manifests/bucknell.toml` (comment lines for the new settings only; the user's uncommitted edits to that file stay unstaged — commit with `git add -p` or leave the manifest out of the commit if hunks cannot be separated)

- [ ] Tests in `tests/test_inventory_profile.py`: `profile.media.column == "multimedia_url"`, Kaltura partner `"662741"` with hosts including `mediaspace.bucknell.edu`; no group maps `multimedia_url` as a field any more; with a stub resolver, a `fac_coll` row whose link is a FILE gets the entry and the link, a `honors_theses` row whose link is GONE gets neither, an `art-faculty-exhibitions` row (catch-all) whose link is a PAGE gets the identifier; the existing `test_links_to_the_paper_and_its_media` still passes unchanged.
- [ ] Run, fail. Add `[media]` to the profile, remove the five `multimedia_url` field mappings (fac_conf, fac_coll, fac_pubs, dssrf, bucknell-occupied), update the header comments. Pass.
- [ ] `.gitignore`: `media-cache/`, `tools/`. README: a "Media links" section (what a link becomes, the cache, the options, the tools folder, ffmpeg and deno notes) and the new options in the convert/upload-client/manifest references.
- [ ] Full suite, lint, commit `feat(profile): download the media behind Bucknell's multimedia_url`.

### Task 11: against the real thing

- [ ] `uv run bepress-importer convert "Data/Bucknell Final/Student Scholarship.xlsx" --profile profiles/inventory-bucknell.toml -o $CLAUDE_JOB_DIR/tmp/media-check --files-listing Data/recursive.txt --as-of 2026-11-26 --no-ror-lookup --media-cache $CLAUDE_JOB_DIR/tmp/media-cache --tools $CLAUDE_JOB_DIR/tmp/tools` (the smallest workbook with media: a few YouTube videos, pages and dead links). Check: tools fetched and checksummed, YouTube files attached with real sizes, pages kept as links, 404s left out, issues listed; a second run is offline and byte-identical.
- [ ] Fix what it shows, with a test first for each fix.
