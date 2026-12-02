# Media behind `multimedia_url`

Date: 2026-12-02

## Intent

The Content Inventory's `multimedia_url` column (TC in the Bucknell
workbooks) holds the link Digital Commons played or embedded a work from.
Today five mapping groups copy it into `metadata.identifiers` as a link and
the rest ignore it. Digital Commons is going away, and for most of these
records the link *is* the work (a recorded colloquium talk, a film, a
podcast episode). The media must come across with the record: downloaded
and attached as a file where that is possible, kept as a link where it is
not.

## What the column holds

Measured on the four Bucknell workbooks (215 published rows with a value)
by asking each link once, with yt-dlp 2026.11.23:

| What the link is | Rows | What happens to it |
|---|---|---|
| A video or recording yt-dlp reads: Kaltura 76, YouTube 12 | 88 | downloaded, attached; link kept |
| A MediaSpace page that now sends visitors to Bucknell's login, but whose recording Kaltura serves by partner id and entry id | 21 | downloaded, attached; link kept |
| A file (a PDF) | 1 | downloaded, attached; link kept |
| A web page (project sites, story maps, artists' pages, articles) | about 70 | kept as a link |
| Unreachable or refused: sites that time out or have a bad certificate (17), Cloudflare (4), YouTube videos whose uploader closed the account (6), a Vimeo video that needs a login (1), others | about 30 | kept as a link, listed |
| Answers 404 | 9 | left out, listed |
| Not a link (`07/14/2023`, `Author`, a sentence) | 5 | left out, listed |

Taking the best rendition on offer, the downloads come to about 150 GB:
Kaltura offers the original uploads, and a colloquium talk can be a 7.5 GB
`.mov`.

## Decided by the user

- Media is downloaded and uploaded to KC Works where possible, and stored as
  a link where not. Links that answer 404 are ignored.
- yt-dlp does the downloading for the sites it supports, Kaltura included.
  The release that fits the machine is downloaded into a `tools` folder.
- **Original source files**: the best rendition on offer, whatever its size.
- **MediaSpace recordings are fetched through Kaltura** with Bucknell's
  partner id (662741) and the entry id in the link.
- **Fetching happens during `convert`, through a cache** (below).
- **A link that neither downloads nor answers 404 is kept as a link** and
  listed in the conversion log with the reason. Only a definite 404/410, or
  a cell that is not a link, is dropped.
- **A record whose media was downloaded keeps the link as well**, beside the
  file.

## Approaches

A file entry carries its exact size, which is only known once the file has
been downloaded. So the media cannot wait for upload as the S3 files do.

1. **Fetch during conversion, through a cache (chosen).** `convert` asks a
   resolver about each link; the resolver keeps every answer, and every file
   it downloads, in a media cache directory. The first run does the
   downloading; later runs read the cache and are offline and
   deterministic. This is how ROR lookups already work, and `import` needs
   no new stage.
2. **A separate `fetch-media` command**, run before `convert`, which would
   then only read its results. Conversion would never touch the network, at
   the price of a step that is easy to forget and a stage added to `import`.
3. **Decide at upload.** The import files would not say what is uploaded,
   and sizes would be unknown when batches are cut. Rejected.

## Design

### Profile

```toml
[media]
column = "multimedia_url"

  # Recordings on these hosts are asked of Kaltura itself, by partner id and
  # the entry id in the link (…/media/…/1_8es8iutm).
  [media.kaltura]
  partner_id = "662741"
  hosts = ["mediaspace.bucknell.edu", "watchbucknell.mediaspace.kaltura.com"]
```

`[media]` applies to every mapping group. The five field mappings that send
`multimedia_url` to `metadata.identifiers` are removed: `[media]` now decides
what becomes of the column. A profile without `[media]` converts as today.

### What a link becomes

Asked in this order; the first that fits decides.

1. **Not a link** (the cell is not one `http(s)://` address): left out.
2. **On a Kaltura host of the profile, with an entry id**: yt-dlp is given
   `kaltura:<partner id>:<entry id>`.
3. **The address answers 404 or 410**: gone, left out.
4. **The address answers with something other than a web page** (a PDF, an
   image, a media file): downloaded as it is.
5. **yt-dlp recognises it as one video or recording of a site it knows**:
   downloaded with yt-dlp. A result from yt-dlp's *generic* reader is not
   accepted, nor is a page yielding several videos: the generic reader
   reports ordinary articles as videos (it does for `tif.ssrc.org`), and
   with several videos it cannot be told which is the work. Both are web
   pages. (Builder's call.)
6. **Anything else is a link**: a web page, or an address that could not be
   reached, refused the request, or that yt-dlp failed on. The reason is
   kept.

A downloaded file is added to the record's `files.entries` beside its
archive files, under the size limit and the unique-name rule that apply to
those. Its `source` is the link it came from:

```json
"2022-04-05-Faculty_Colloquium-Nikki_Young.mp4": {
  "key": "2022-04-05-Faculty_Colloquium-Nikki_Young.mp4",
  "size": 272708608,
  "source": "https://mediaspace.bucknell.edu/media/2022-04-05-Faculty+Colloquium-Nikki+Young/1_8es8iutm"
}
```

Every link that is not left out is recorded on the record, whether or not
its media was downloaded: it goes to `metadata.identifiers` with scheme
`url`, where the client's convention puts work-level links and where the
five groups put it today. (The place is the builder's call;
`kcr:publication_url` is reserved for the larger publication.)

File names (builder's call): yt-dlp's title of the recording, restricted to
plain ASCII without spaces, with the rendition's extension; for a plain
download, the name the server gives or the last part of the address. A name
the record already uses gets `media_` in front.

The record's access is untouched: a record whose files are restricted has
its media restricted with them.

### The media cache

`convert --media-cache DIR` (default `media-cache/`, ignored by git).
`index.json` in it has one entry per link: what it turned out to be, the
file's name and size, how it was fetched, the reason for a link, and the
date it was asked. Files sit at `<digest of the link>/<name>`.

- A link in the index is not asked again. A file answer is trusted only
  while its file is there at the recorded size; otherwise it is fetched
  again (yt-dlp resumes a partial download).
- The index is written after every link, so an interrupted run keeps what it
  has.
- `--recheck-media` asks again about every link that did not end in a file.
  (Builder's call: unlike ROR failures these are not retried on every run,
  because a dead host costs a timeout each time.)
- `--no-media-fetch` contacts nothing: answers come from the cache, and a
  link not in it is kept as a link and reported as not yet checked.
- `--no-files` leaves media alone too: every valid link is kept as a link.

Manifest `[convert]` settings: `media_cache`, `media_fetch` (default true),
`media_recheck`, `tools`.

### Upload

`upload-client` finds an entry whose `source` is not an `s3://` address in
the media cache (`--media-cache DIR`; a manifest run uses the convert
setting) and sends it like any other file. A file missing from the cache, or
of another size, fails its batch before anything is sent, as a failed S3
download does.

### Tools

`tools/` (ignored by git; `--tools DIR`) holds what is downloaded for the
machine running the import, on first need:

- **yt-dlp**: the latest release's standalone build for the platform
  (`yt-dlp_linux`, `yt-dlp_linux_aarch64`, the musl builds, `yt-dlp_macos`,
  `yt-dlp.exe`, `yt-dlp_arm64.exe`, `yt-dlp_x86.exe`). On any other platform
  the release's Python zip application is used, run with the interpreter
  running the importer. The download is checked against the release's
  `SHA2-256SUMS`. Deleting the file gets the next release.
- **ffmpeg** (builder's call): YouTube serves its best picture and sound as
  separate streams, which yt-dlp joins with ffmpeg. An `ffmpeg` on `PATH` is
  used; failing that, the yt-dlp project's static build is downloaded into
  `tools/` (Linux and Windows; there is none for macOS). Without ffmpeg,
  yt-dlp is asked for the best single file instead, which on YouTube is a
  low resolution, and the run says so.

### What conversion reports

- The conversion log documents the column like the file rules, and has a
  value change for every link: attached (with name and size), kept as a
  link only (with the reason), or left out (404, not a link).
- A link kept because it could not be reached, was refused, or failed in
  yt-dlp is also a conversion issue, so the list of them is in
  `report.json`.
- `convert` prints progress per link while fetching and a one-line total
  when it finishes.

## Constraints

- Strict red/green TDD. Tests fake HTTP, yt-dlp and the tool downloads, and
  never touch the network.
- No client data in git: the media cache and tools are ignored.
- With a filled cache, conversion output is byte-identical between runs.

## Not resolved here

- **Podcasts get a second copy.** 27 `bucknell-occupied` episodes have the
  WAV in the archive and a Kaltura link to the same interview. Both are
  attached, as asked; the Kaltura copy is an MP3 of about 70 MB each.
- **Size.** About 150 GB is downloaded on the first run and sent to KC
  Works. `size_limit` leaves out any file above a limit.
- **YouTube** warns that yt-dlp should have a JavaScript runtime (deno).
  Downloads work without one today; if that changes, installing deno is the
  remedy.

## Left to the builder

Module boundaries, the yt-dlp and HTTP interfaces, option spellings beyond
those named here, and log wording.
