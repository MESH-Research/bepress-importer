# Record files from the Bepress S3 archive

Date: 2026-11-29

## Intent

Records converted from a Content Inventory export are metadata-only today
(`"files": {"enabled": false}`). The files themselves sit in an S3 bucket in
Bepress Archive layout. The converter must work out which archive objects
belong to each record and write them into the record's `files` field,
without downloading anything. The uploader then downloads them (through a
cache) and sends them to KC Works with the record.

Bucknell's archive is
`s3://bucknell-digital-commons-archive/archive/digitalcommons.bucknell.edu/`.
The location is profile data. Both the converter and the uploader may be
assumed to have AWS credentials for it.

## Goals

- Every record with files in the archive names them in `files.entries`.
- The author's original file is the record's file by default; a flag swaps
  in the Bepress cover-page PDF.
- Files that Digital Commons hid from the public are not uploaded to KC
  Works. They are downloaded, kept on disk, and easy to match to records.
- Embargoed records carry their files like any other record.
- Large files are uploaded too (the largest is 7.2 GB).
- Conversion stays deterministic and makes no download.

## Non-goals

- Access and embargo mapping, unless the user brings it in (see "Access to
  the files" below).
- Files for the older collection-export profile (`profiles/bucknell.toml`).
- The direct `upload` command. Only `upload-client` sends files; `upload`
  refuses a metadata file whose records have files and says to use
  `upload-client`.

## What the archive looks like

Measured against a recursive listing of the bucket (11,659 objects, 5,873
record folders) and the 4,388 published rows of the four Bucknell workbooks.

- A record's folder is the path of its `front_end_url`:
  `https://digitalcommons.bucknell.edu/fac_journ/1293` →
  `<prefix>fac_journ/1293/`; journals nest as `chr/vol2/iss1/7/`. All 4,381
  rows with a `front_end_url` have a folder. Seven rows have no
  `front_end_url`; six of those (collection `enst411`) say they have a full
  text, which cannot be located.
- Objects in a folder, by name:
  - `metadata.xml`: Bepress's record. Never a file of the record.
  - `stamped.pdf`: the PDF with Bepress's cover page (2,183 records).
  - `auto_convert.pdf`: Bepress's PDF rendition of a non-PDF original (49).
  - `<n>-<name>`: a supplemental file (143 objects on 84 records). A main
    file never starts this way, because the archive turns hyphens into
    underscores in main-file names.
  - anything else: a main file, uploaded by the depositor. 2,339 records
    have one and 25 have two (an original plus a second upload, such as a
    `.pptx` and its `.pdf`).
- Archive names are sanitised: every character outside `A-Z a-z 0-9 . _`
  becomes `_`, non-ASCII is percent-encoded, a `native_filename` given as a
  URL keeps its last segment, and supplemental names are cut short. So the
  inventory's file names cannot be used as object names; they can be
  compared after the same sanitising.
- Hidden supplementals are the ones the inventory's
  `supplemental_filenames` column writes in square brackets
  (`[… Permission.pdf], Report.pdf`). 64 archive supplementals are hidden
  and 79 public; none is unaccounted for.
- Main-file names repeat: `VIEW.pdf` is the file of 90 honors theses and 66
  master's theses. The Import API matches files to records by filename and
  requires names to be unique.
- Volume: 16.3 GB of main files, 11.2 GB of supplementals. Five objects
  exceed 500 MB; one is 7.2 GB.

## Approaches

1. **Classify from a listing, at conversion (chosen).** The converter gets
   the archive's object list (live from S3, or from a saved
   `aws s3 ls --recursive` file), finds each record's folder from its
   `front_end_url`, and sorts the folder's objects by the naming rules
   above. Needs one listing, no per-record request, and can be checked
   end to end against the listing we already hold.
2. **Read each folder's `metadata.xml`.** Bepress's own record of the files
   would be the most authoritative source for original names and hidden
   flags. It costs about 2,400 requests per conversion and its content has
   not been seen, so nothing could be verified before building. Kept in
   reserve should the naming rules prove wrong for another client.
3. **Resolve at upload time.** Simplest converter, but the import files
   would not say what will be uploaded, which is the opposite of what was
   asked.

Approach 1 was chosen as the builder's recommendation; the user has not
objected to it.

## Decided by the user

- Files are written into the record's `files` field at conversion and
  downloaded only at upload, through a cache.
- The archive location is configurable per profile.
- The author's original is the default; a flag uses the cover-page PDF
  instead.
- Hidden files are stored and kept on disk during the import, with an easy
  way to match them to records.
- Embargoed/restricted records have their files uploaded.
- Large files are uploaded.
- A `--size-limit` option sets a maximum file size; the log prominently
  shows which files were skipped because of it.

## Design

### Profile

```toml
[files]
s3 = "s3://bucknell-digital-commons-archive/archive/digitalcommons.bucknell.edu/"
url_column = "front_end_url"                    # its path is the record's folder
fulltext_column = "has_fulltext"                # "TRUE" when the row has a full text
original_column = "native_filename"
supplemental_column = "supplemental_filenames"  # [bracketed] names are hidden
```

A profile without `[files]` converts exactly as today.

### The record's `files` field

```json
"files": {
  "enabled": true,
  "entries": {
    "Law__Culture_and_the_Humanities_2013_Hong_libre.pdf": {
      "key": "Law__Culture_and_the_Humanities_2013_Hong_libre.pdf",
      "size": 591212,
      "source": "s3://bucknell-digital-commons-archive/archive/digitalcommons.bucknell.edu/fac_journ/1293/Law__Culture_and_the_Humanities_2013_Hong_libre.pdf"
    }
  },
  "held_back": [
    {"key": "Hansel__Cianfrocca__Varkaris_2023___Permission.pdf", "size": 453332,
     "source": "s3://…/coal-region-student/34/0-Hansel__Cianfrocca__Varkaris_2023___Permission.pdf"}
  ]
}
```

`entries` is what KC Works receives. `source` and `held_back` are ours: the
uploader removes them before the request. A record with no files keeps
`{"enabled": false}`.

### Which objects become entries

- **Main files**: every main file in the folder. When two rows share a
  folder (one case, `fac_conf/2`), each row takes the file its
  `native_filename` names, compared after sanitising.
- **Cover-page flag**: `convert --cover-page-pdfs`. Where the folder has a
  `stamped.pdf`, it stands in for the record's main file, or, where the
  record has several main files, for the one PDF among them; the others
  stay attached. Where it cannot be matched to one file (several PDFs, or
  several files and no PDF) it is not used, and that is reported. Records
  without one keep their original.
- **Public supplementals**: entries.
- **Hidden supplementals**: `held_back`, never entries.
- **Telling the two apart.** The column is not split on commas (names
  contain them) and the `<n>` is not the position in the column (the orders
  differ). Instead: the hidden names are the bracketed segments of the
  column, each sanitised like an archive name. An archive supplemental,
  with its `<n>-` removed, is hidden when a hidden name has the same
  extension and equals it or begins with its stem (archive names are cut
  short, at no fixed length). Otherwise it is public when its stem occurs
  in the sanitised rest of the column. A supplemental the column does not
  name at all is held back and raised as an issue, so that nothing hidden
  is published by mistake. (Builder's call; no such file exists today.)
- **A folder with `stamped.pdf` but no main file** (none today): the record
  takes `stamped.pdf`, keyed by its folder (`fac_journ_1293.pdf`), and an
  issue is raised.
- **`auto_convert.pdf` and `metadata.xml`**: left out. (Builder's call: the
  rendition is Bepress's, not the author's.)

### Size limit

`convert --size-limit SIZE` (`500MB`, `2GB`, `1.5GiB`, or a number of bytes;
MB and GB are decimal, MiB and GiB binary). Without the option there is no
limit. A file larger than the limit, whether it would have been an entry or
held back, is left out of both and recorded on the record instead:

```json
"files": {
  "enabled": true,
  "entries": { … },
  "skipped": [
    {"key": "FINAL_NabeelJan_DCP_4444_4K.mov", "size": 7235000000,
     "source": "s3://…/honors_theses/662/0-FINAL_NabeelJan_DCP_4444_4K.mov",
     "reason": "larger than the size limit of 2 GB"}
  ]
}
```

A record whose every uploadable file is skipped has `"enabled": false` and
keeps its `skipped` list. `skipped` is ours, like `source` and `held_back`:
the uploader removes it before the request.

(Builder's call: the limit is applied at conversion, not at upload, so that
the import file still says exactly what will be uploaded and the conversion
log is where skipped files are read. A different limit means converting
again, which makes no request when a listing file is used.)

Skipped files are shown prominently in three places:

- `conversion-log.txt` opens with a "FILES SKIPPED" section before anything
  else: the limit, the number of files and their total size, then one line
  per file with collection, record id, title, file, size and S3 source,
  largest first. `conversion-log.json` carries the same list.
- `convert` prints the count, total size and the list on the terminal when
  it finishes, set apart from the rest of its summary.
- `upload-client` says before it sends anything how many files of the
  metadata file were skipped at conversion, and lists them.

### File names on KC Works

(Builder's call.) The key is the archive's object name, percent-decoded,
with a supplemental's `<n>-` prefix removed. The cover-page PDF takes the
original's name with a `.pdf` extension, since `stamped.pdf` would repeat on
every record. Keys must be unique within a collection file: a key that two
or more records in the collection share is prefixed with the record's
folder, `honors_theses_662_VIEW.pdf`. Within one record, a repeated key
keeps its `<n>-` prefix. Naming is decided at conversion so keys are stable
across re-imports (KC Works compares re-imported files by key and size).

### Getting the listing

`convert` lists the archive prefix once through `boto3` (new dependency).
`convert --files-listing FILE` reads a saved `aws s3 ls --recursive` listing
instead, which keeps conversion offline and reproducible. `convert
--no-files` skips files altogether. With `[files]` in the profile and
neither credentials nor a listing file, `convert` stops with a message that
names the three options.

### What conversion reports

Each record's files appear in the conversion log. A row "says it has a full
text" when its `fulltext_column` is `TRUE`. Issues are raised for:

- a row that says it has a full text but has no `front_end_url`, no folder
  or no main file;
- a row that says it has none, whose folder holds a main file (the file is
  still attached);
- a supplemental the inventory does not name (held back, as above);
- a record with more than one main file (all are attached; listed so a
  person can look, 25 today).

A main file does not have to match `native_filename`: every main file in
the folder is attached. The name is consulted only when two rows share a
folder.

### Upload (`upload-client`)

For each batch:

1. Download every `entries` and `held_back` source the batch needs into the
   file cache (`--file-cache DIR`, default `file-cache/`, laid out like the
   archive). A cached file of the listed size is not downloaded again.
2. Copy the batch's held-back files to
   `--held-back DIR` (default `held-back-files/`) as
   `<collection>/<import-recid>/<key>`, and add a line per file to
   `held-back-files/index.csv`: collection, import-recid, record title, key,
   size, S3 source and, once the batch has been answered, the KC Works
   record id and URL.
3. Strip `source` and `held_back` from the records and send them with the
   cached files through the client library, each file under its key.

A batch closes at `--batch` records or `--batch-bytes` of files (default
1 GB), whichever comes first; a record larger than that travels alone. The
request body is streamed from disk rather than built in memory. A file that
cannot be downloaded fails its batch before anything is sent, and the run
carries on with the next batch, as it does for other batch failures.

`check` validates that every entry has a key, a size and a source, and that
keys are unique within the file. `skipped` and `held_back` entries need the
same three properties.

## Constraints

- Strict red/green TDD; tests exercise behaviour with S3 and HTTP faked, and
  never touch the network.
- No client data in git: listings, caches and held-back files are ignored.
- Conversion output stays byte-identical between runs on the same inputs.
- `uv` for everything; conventional commits.

## Access to the files — open, the user's to decide

Attaching files makes this urgent. The client's readme asks for these to be
"restricted to Bucknell access only": everything in the BU Press workbook
(135 records with files), `bucknell-occupied` (27), and theses typed
`honors_thesis_b` (293) and `masters_thesis_b` (155). The converter sets no
restriction on them today. Separately, 26 records with files are under an
active embargo, which the converter writes as
`{"embargo": {"active": true, "until": …}}` with no `files: "restricted"`
beside it. While records were metadata-only this exposed nothing. With
files attached, 610 restricted and 26 embargoed full texts would be public
unless the record says otherwise.

## Risks, not resolved here

- **Request size.** The Import API reference states no limit, and recommends
  a zip above three or four files. Whether the server accepts a multi-GB
  request is unknown. The first staging run should include one large file.
- **`auto_convert.pdf` is dropped**, so a `.docx` original has no PDF
  preview on KC Works.

## Left to the builder

Module boundaries, the S3 and cache interfaces, option spellings beyond the
ones named here, log wording, and how the streamed request is produced
through the client library's session.
