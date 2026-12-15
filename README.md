# bepress-importer

Convert Bepress (Digital Commons) batch exports into KC Works (InvenioRDM)
import JSON, clean the metadata through an auditable wrangling workflow, and
upload the result to the KC Works Import API.

## Install

Requires Python ≥ 3.12 and [uv](https://docs.astral.sh/uv/):

```sh
uv sync
uv run bepress-importer --help
```

## Pipeline overview

```
export.xls ──convert──▶ converted/*.json ──check/fix/edit──▶ wrangled/*.json ──upload──▶ KC Works
                              ▲                   │
                              │             wrangling.json  (append-only change log)
                              └────apply──────────┘ wrangling.log (human-readable summary)
```

For a whole institution (several workbooks, each for its own collection),
`import` runs conversion and upload from a manifest and makes the
collections: see "Importing from a manifest".

The converter output is **immutable**; every correction is an event in
`wrangling.json` and the wrangled output is **derived** by replaying that log.
Nothing is ever silently erased: undo appends *revert* events, and the full
history of every field survives for audit.

## Runbook

```sh
# 1. See what is in the export and how well the profile covers it
uv run bepress-importer inspect "Data/Export.xls" --profile profiles/bucknell.toml

# 2. Convert to per-collection KC Works JSON (one file per sheet/collection).
#    Pass --as-of for byte-reproducible output (embargo decisions).
uv run bepress-importer convert "Data/Export.xls" \
    --profile profiles/bucknell.toml -o converted --as-of 2026-07-28

# 2b. Content Inventory exports need an inventory profile. The converter
#     checks the profile against the export's columns and refuses a mismatch
#     (pointing at the sibling profile that does match), so passing a
#     collection profile for an inventory export fails loudly instead of
#     silently converting nothing.
uv run bepress-importer convert "Data/Inventory.xlsx" \
    --profile profiles/inventory-bucknell.toml -o converted --as-of 2026-07-28

# 2c. Inspect one record straight from the export — e.g. an id from the
#     issues at the top of logs/report.json / logs/conversion-log.txt. Prints the
#     record's KC Works JSON with required-but-empty fields marked "MISSING"
#     (highlighted red in a terminal); --plain emits one line of unstyled
#     JSON for piping. Works even for rows the conversion excludes
#     (withdrawn/pending), with the reason on stderr.
uv run bepress-importer show "Data/Inventory.xlsx" \
    --profile profiles/inventory-bucknell.toml --record 5523024

# 3. Validate against KC Works vocabularies and field rules (read-only)
uv run bepress-importer check converted --as-of 2026-07-28

# 4. Interactively accept proposed fixes (y/n/a=all for rule/s=skip rule/q=quit).
#    Accepted changes are appended to wrangling.json and wrangled/ is regenerated.
uv run bepress-importer fix converted --log wrangling.json -o wrangled --as-of 2026-07-28

# 5. Fix the stragglers by hand — equally logged
uv run bepress-importer edit converted --log wrangling.json -o wrangled \
    --record bisonworks:11805300 --field /metadata/identifiers/2 --unset --note "junk DOI"

# 6. Review the history at any time
uv run bepress-importer history --log wrangling.json [--record ID] [--field PTR]
cat wrangling.log        # the same story as plaintext, one line per change

# 7. Undo, if needed (appends revert events; then re-apply)
uv run bepress-importer undo --log wrangling.json --change 7            # head of its chain
uv run bepress-importer undo --log wrangling.json --change 3 --cascade  # + everything above it
uv run bepress-importer undo --log wrangling.json --record bisonworks:11805300  # whole record
uv run bepress-importer apply converted --log wrangling.json -o wrangled

# 8. Upload one collection at a time (each file targets one KC Works collection).
#    Records with files need `upload-client`: see "Files from the S3 archive".
export KCWORKS_IMPORT_API_KEY=...   # never passed on the command line
uv run bepress-importer upload wrangled/fac_journ.json --collection-id <id> --dry-run
uv run bepress-importer upload wrangled/fac_journ.json --collection-id <id>
```

`upload` writes `receipts/<file>.receipts.json`, beside the metadata file,
mapping each record's `import-recid` to the created KC Works record URL (or
its per-field errors on failure). `--receipts FILE` names another place.
A receipts file left by an earlier run is never overwritten: it is first
renamed with the time it was written, e.g.
`fac_journ.receipts.20261126-143210.json`, and the new run then writes its own.

The root of a conversion directory holds record files only, so that every
JSON file in it is one to upload:

```
converted/
├── fac_journ.json        record files, and nothing else
├── logs/                 conversion-log.json, conversion-log.txt, report.json
├── payloads/             replay payloads saved by --debug
└── receipts/             fac_journ.receipts.json, and earlier runs' receipts
```

`upload-client` is a drop-in alternative that sends the same file through
MESH's [`kcworks-import-client`](https://github.com/MESH-Research/kcworks-import-client)
library instead of this tool's own request code:

```sh
uv run bepress-importer upload-client wrangled/fac_journ.json --collection-id <id>
```

It takes the same options as `upload` except `--review-required` and
`--strict-validation`, which the library cannot send (the server defaults,
both true, apply). The library also always sends `id_scheme=import-recid`
and `no_updates=false`, which `upload` leaves to the server.

`upload-client` can also split a large file across several requests:

```sh
uv run bepress-importer upload-client wrangled/fac_journ.json --collection-id <id> --batch 20
```

`--batch N` sends the records `N` at a time, in file order, one request per
batch (the last batch carries whatever is left). Without it the whole file
goes in one request, unless its records have files: those are always sent in
batches of at most `--batch-bytes` of files (see "Files from the S3
archive"), so `--all-or-none` then holds within each batch.

- Each batch is a separate import, so `--all-or-none` holds within a batch
  and not across the file: batches that have already gone through stay
  imported if a later one fails.
- Every batch is sent whatever happened to the ones before it, so a single
  run surfaces the validation errors of every batch that fails. A rejected
  batch, or one that gets no response, leaves gaps: the other batches are
  still imported.
- One line is printed per batch, then a summary. The receipts file covers
  every batch that got a response (a batch with no response leaves no entries
  for its records), and the exit code is non-zero unless every batch was
  imported in full.
- With `--debug`, each batch saves its own replay payload
  (`payloads/<file>.batch-N.payload.json`, beside the metadata file).

## Importing from a manifest

One command carries out an institution's whole import from a manifest file:
it makes the collections and sub-collections that are missing on the server,
converts each collection's workbook, and uploads every converted record file
into its collection.

```sh
uv run bepress-importer import manifests/bucknell.toml --dry-run
uv run bepress-importer import manifests/bucknell.toml --api-key-file ~/staging.key
uv run bepress-importer import manifests/bucknell.toml --only bucknell-bu-press
```

### The manifest

A manifest is TOML (`manifests/bucknell.toml` is a complete, commented one):

```toml
[manifest]
name = "bucknell"
schema_version = 1
slug_prefix = "bucknell"              # bu-press → bucknell-bu-press
output = "converted/bucknell"         # one directory per collection, plus logs/

[server]
url = "https://works.hcommons-staging.org"
api_key_file = "~/kcworks-staging.key"    # or api_key_env = "NAME"

[convert]                             # the options of `convert`, for every collection
profile = "profiles/inventory-bucknell.toml"
files_listing = "Data/recursive.txt"
as_of = "2026-11-26"

[upload]                              # the options of `upload-client`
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

    [collection.subcollection.upload]     # overrides [upload] for this collection
    batch = 20
```

- **Paths** are relative to the directory the command is run from; `~` is
  the home directory.
- **Server.** `url` must be given, in the manifest or as `--api-url`: a
  manifest import never falls back to a default server. A real run against
  `works.hcommons.org` also needs `--yes-i-want-to-run-this-on-production`.
- **The key** is never in the manifest. It is read from `api_key_file`, or
  from the environment variable `api_key_env` names (default
  `KCWORKS_IMPORT_API_KEY`); `--api-key-file` and `--api-key-env` override
  both. It needs the scopes `communities:read`, `communities:write` and
  `records:import`, and its user must own the collections it imports into.
  The file must hold the key and nothing else: a key with white space in it
  (a second line, a comment) is refused before anything is contacted. The
  key is taken out of anything the run writes or prints.
- **Slugs.** `slug_prefix` goes in front of every slug, with a hyphen, to
  keep one institution's slugs clear of another's. A slug that is the prefix
  itself, or already starts with `<prefix>-`, is left as written, so an
  existing collection can be named as it is. Slugs are lower-case letters,
  digits, hyphens and underscores, at most 100 characters.
- **Collections.** `[[collection]]` is a top-level collection and
  `[[collection.subcollection]]` one below it; sub-collections can be nested
  further (`[[collection.subcollection.subcollection]]`). `file` is the
  workbook to convert and upload into the collection; a collection without
  one is only created.
- **`[convert]`**: `profile`, `as_of`, `files_listing`, `no_files`,
  `cover_page_pdfs`, `size_limit`, `sheets`, `ror_cache`, `ror_lookup`
  (`false` is `--no-ror-lookup`), and for [media links](#media-links)
  `media_cache`, `media_fetch` (`false` is `--no-media-fetch`),
  `media_recheck` and `tools`. The defaults are `convert`'s: without
  `size_limit`, no file is left out for its size. The upload stage sends
  media from the same `media_cache`.
- **`[upload]`**: `all_or_none`, `notify_record_owners`, `batch`,
  `batch_bytes`, `file_cache`, `held_back`, `debug`. The defaults are
  `upload-client`'s, except `batch`, which is 100: the server takes at most
  10 MiB of metadata in one request, and a whole collection can exceed it.
- A collection's own `convert` and `upload` tables override the top-level
  ones key by key.
- **`access`** of a collection: `visibility` and `members_visibility`
  (`public` or `restricted`), `member_policy` and `record_submission_policy`
  (`open` or `closed`), `review_policy` (`open`, `closed` or `members`).
  Without the table a collection is created public, with closed membership,
  submission and review.
- **`files = "restricted"`** in `access` is about the collection's records,
  not the collection: every record converted for it has its files restricted
  and its metadata left public. KC Works does not restrict the records of a
  restricted collection, so a collection that must not offer its files needs
  this as well as `visibility = "restricted"`. There is no setting to
  restrict the records themselves, because the Import API refuses a
  restricted record (no DOI can be registered for it).
- A mistyped key, a slug used twice, or a file that is not there stops the
  run before anything is contacted or written, with every problem named.

### What a run does

1. **Collections**, parents first. One that exists is used as it is: its
   name and access are never changed (a difference from the manifest is
   noted in the log). One that does not is created. A sub-collection with no
   parent is put under the manifest's parent, which is first made to allow
   sub-collections; the run then reads the sub-collection back to confirm
   the link. If the server does not link it at once, the log says the
   request is waiting in the parent's Requests inbox. A sub-collection that
   is already under a different parent is an error: it is left where it is,
   and nothing is created, linked or uploaded below it.
2. **Conversion** of every workbook into `<output>/<slug>/`, exactly as
   `convert` does it. All conversions run before any upload.
3. **Upload** of each record file the conversion wrote, into its collection,
   exactly as `upload-client` does it (files fetched through the cache,
   hidden files held back). A JSON file left in the directory by an earlier
   run is named in the log and not uploaded.

One failure never stops the rest. A collection that cannot be found or
created fails, and so does everything below it; a conversion or an upload
that fails is logged, with a traceback if it crashed, and the run goes on to
the next. The exit status is non-zero unless every collection is there,
every conversion ran, every row of every workbook was converted and every
record was imported.

A run that is stopped (Ctrl-C, a kill) still writes its failures list and
summary for what it had done, marked as interrupted, with a row saying
which file it stopped at. Receipts are written when a file's last batch is
done, so the file being uploaded at that moment has none: check its records
on the server before sending it again.

`--only SLUG` (repeatable; the slug with its prefix) converts and uploads
only those collections, for re-running one that failed. Every collection is
still checked on the server.

### What a run leaves behind

```
converted/bucknell/
├── logs/
│   ├── import-20261201-101500.log             every step, time-stamped
│   ├── import-20261201-101500.failures.csv    everything that did not get in
│   ├── import-20261201-101500.summary.json    the same, for programs
│   └── REPORT-2026-12-01.md                   the run, for reading
└── bucknell-bu-press/
    ├── bucknell-press.json                    record files, and nothing else
    ├── logs/        conversion-log.json, conversion-log.txt, report.json,
    │                <file>.debug.log (with debug = true)
    ├── payloads/    replay payloads (with debug = true)
    └── receipts/    <file>.receipts.json
```

- **The run log** is also printed. It ends with a table: for each
  collection, whether it existed or was created, and how many records were
  converted, imported, failed and not sent.
- **`REPORT-<date>.md`** is the one to read. It opens with three short
  tables: what went in, collection by collection; what is left to fix, one
  line for each cause with where it struck and why; and the requests the
  gateway answered in place of KC Works (HTTP 502, 503, 504) or that got no
  answer, with the file, the batch, its records, the files sent with it,
  how long the request took and how many of its records were found on the
  server afterwards. The records counted as imported on the strength of
  that search are listed with their addresses. Then every record that did
  not get in is
  listed under its cause, with what is particular to it: the value the
  server rejected, the file it could not find and the name it looked for,
  the deleted record in the way. It is named for the day of the run; a
  second run on the same day keeps the earlier report, time-stamped. A dry
  run writes none.
- **`failures.csv`** has a row for every record that is not on the server:
  `collection`, `file`, `import_recid`, `title`, `state` and `reason`. The
  state is `failed` (the server answered and did not import it; the reason
  is the record's own errors, or the batch's answer when another record
  brought the batch down under `all_or_none`) or `not-sent` (its batch got
  no response, or its files could not be fetched). A row of a workbook
  that no section of the profile takes is `not-converted`: it is in no
  record file, and `file` names the workbook. Steps that failed as a whole
  are rows too: `collection-failed`, `conversion-failed`, `upload-failed`,
  and `interrupted` for the file a stopped run was on. The file is written
  even when it has only its header.
- When an upload does not learn what became of a record (its batch got a
  gateway error, HTTP 502, 503 or 504, or no answer at all, or the batch
  was accepted and the answer leaves the record out), it searches the
  server for the record by its `import-recid`, within the collection it
  was sent to, once the file's upload is over. A record that is there, changed since the upload began and with
  every file that was sent, is counted as imported: it is in the receipts
  (marked `found_by_search`), and its held-back files are matched to it.
  One that is there from an earlier import, or without all its files, is
  listed as not imported and says which record was found. One that is not
  there, or could not be searched for, stays `failed` or `not-sent` and
  says what the search came to. The search is made with the import key,
  or without it if the server turns the key away.
- The server's answer is matched to records by `import-recid`. Records that
  share one are named in the log and the summary (`duplicate_recids`); two
  sent in the same request cannot be told apart, and are listed as `failed`
  with that reason rather than counted as imported.
- **`summary.json`** has, for each collection, how many rows were converted
  and not converted, the sheets that matched nothing in the profile, the
  files attached, held back and skipped for size, and where the conversion
  report is.

### Dry run

`--dry-run` creates, changes and uploads nothing, and needs no key:

- the manifest is checked, and every file it names must exist;
- the collections are looked up, and the log says which exist, which would
  be created and which would be linked. With a key they are looked up as
  its user; without one, anonymously, so a restricted collection that
  exists looks missing (the log says the lookup was made without a key);
- conversion runs in full and writes its output, which is the only way to
  see what would be sent. It fetches no [media](#media-links), though: a
  media link whose file is already in the media cache is attached, and any
  other is kept as a link, so before the first real run a dry run shows
  fewer files than that run will send;
- for each record file the log says how many records, batches and files
  would be sent and how many held back. Nothing is downloaded.

Its three log files have `-dry-run` in their names.

## Checking an import

That the records went in does not show that their metadata is right. Once a
manifest has been imported, `create-testing` makes a small web app in which
people work through a sample of the records, each beside the spreadsheet row
it came from, and sign off what they have checked.

```sh
uv run bepress-importer create-testing --app-directory=test-framework-bucknell manifests/bucknell.toml
```

The command reads each collection's workbook as `convert` reads it (the same
sheets, the same rows), reads every record of the collection from the server,
and pairs a row with the record that carries its id as `import-recid`
(behind the profile's `record_id.prefix`, when it has one). It then draws the sample, and reads each record of the sample again by itself:
that is what the app shows. The listing of a collection comes from the
server's search index, which can be behind the records (a record an import
has changed in place may still be listed with its old created date), and it
leaves out the file list of a record whose files are restricted, even for a
key that may see it. A record read by itself is as it stands, and read with
the key it has that file list. One the server will not give by itself is
shown as it was listed, and the command says how many. It sends only GET
requests: nothing on the server changes. It then writes a folder holding:

- the app (Flask, with a `Dockerfile` and a `docker-compose.yml`), copied
  from this package;
- `data/testing.sqlite3`, the sampled records and their rows;
- `.testing-framework`, which marks the folder as one this command made;
- a `README.md` of its own, saying how to run it and how to deploy it.

It ends by printing, for each collection, the rows read, the rows the profile
keeps, the records on the server, how many were paired and how many are in
the sample; then any rows without a record and records without a row;
whether the server was read with the key; how many file lists of records
with restricted files were read one by one, and how many such records still
have none; then what to do next. The exit status is non-zero, and no folder
is written, if a workbook or a collection could not be read.

The server lets a listing reach a collection's first 10,000 records and no
further. A collection that holds more cannot be read in full, so the run
stops and says so.

### Options

- **`--app-directory DIR`** (required) is the folder to write. One that does
  not exist, or is empty, is created and filled. One that the command made
  earlier is refreshed: the app and the data file are replaced, and anything
  else in it (`.git`, `.env`) is left alone. Any other folder that is not
  empty is refused, with nothing written, as is a file or a symbolic link
  that points at nothing.
- **`--per-kind N`** (default 3) and **`--percent P`** (default 10) set the
  size of the sample. A kind is a collection, a Bepress series and a record
  type together. From each kind, `N` records or `P` per cent of them are
  taken, whichever is more; a kind with fewer than that gives all it has.
- **`--seed TEXT`** (default: the manifest's name) decides which records are
  drawn. Every record is ranked by a hash of the seed, its kind and its id
  in the workbook, and the lowest ranked of each kind are taken. So the same
  manifest, data and seed give the same sample; a larger `--per-kind` or
  `--percent` only adds records to what a smaller one draws; and a record
  added to the import, or removed from it, leaves the rest of the sample as
  it was.
- **`--only SLUG`** (repeatable; the slug with its prefix) reads only those
  collections. The others are listed in the app with nothing to check. A
  collection with no workbook (a parent) cannot be named: it has no records
  of its own, and the command refuses it before anything is contacted. On a
  folder made earlier, `--only` replaces the whole data file with one that
  holds those collections alone: the records of the others are gone from it
  until the command is run again without `--only`. The command says so when
  it does this.
- **`--withhold PATTERN`** (repeatable) keeps the values of matching columns
  out of the data file: see [Personal data](#personal-data).
- **`--api-url`**, **`--api-key-env`** and **`--api-key-file`** are as for
  `import`. The key is optional, as it is for `import --dry-run`: one that
  is at hand is used, and the server is read anonymously otherwise. Without
  a key that may see them, restricted records are not in what the server
  answers, so they show as rows without a record; and the file list of a
  record whose files are restricted cannot be read, so the app says its
  files are restricted and lists none. If the server turns the key away for
  reading, the collection is read again without it, and the key is not
  tried on single records either. The command says which of these happened,
  and how many sampled records are left without a file list. A collection
  the server will not list without a key that may see it stops the run;
  `--only` can leave such a collection out.

The manifest is checked as `import` checks it: every problem is named before
anything is contacted or written.

### What a tester sees

- An overview: progress for the whole import and for each collection, and
  who has signed how many.
- A collection's sampled records, grouped by series and record type and,
  within a group, in the order of the spreadsheet (sheet, then row), each
  with its status.
- A record: on the left its spreadsheet row (workbook, sheet, row number,
  and each filled cell with its column letter and name), on the right the
  record as the server holds it, with a link to the live record. Each cell
  says which field of the record it feeds, or that it is not imported; each
  field says which columns it came from. The record's files are listed and
  linked on the server, not copied.
- A tester types their initials once, then marks a record "Checked" or
  "Problem found" with a note. Several people can sign one record. The
  problems are listed on a page of their own, and every sign-off can be
  exported as CSV.
- A tester withdraws their own sign-off; anyone else can set it aside, with
  the button beside it: "Mark as resolved" on a problem that has been put
  right, "Remove this check" on a check that should not stand. It stays on
  the record's page, with who did that and when, and no longer counts: a
  record whose problem was resolved is green once somebody has checked it
  as it now is. Who set what aside is in the export.
- A coverage page: the counts for each collection, and the rows and records
  that did not pair up.

One password, set as `TESTING_PASSWORD`, lets everybody in. There are no
accounts.

### Regenerating

Run the command again on the same folder after a fix and a re-import. The
app and the data file are replaced; the sign-offs are not in the folder at
all, but in a second SQLite file on the container's volume, and are kept.

Each record in the data file has a fingerprint of what a tester is shown:
its row and its imported form. A sign-off remembers the fingerprint it was
made on. A record that has not changed keeps its sign-offs. On one whose row
or record has changed, a reported problem still stands and stays in the list
of problems, marked as reported on an earlier version, until its tester
signs again or somebody else marks it as resolved; a check is cancelled,
though still shown, and the record is "check again" (yellow) until it is
checked as it now is. A sign-off that was set aside stays set aside: a
resolved problem does not come back when the record changes.

A sign-off belongs to a record by its collection and the id its row has in
the spreadsheet, and the sample is drawn on that id too. Neither takes the
profile's `record_id.prefix`, so giving a profile a prefix, deleting the
records and importing them again leaves every sign-off with its record. The
prefix is shown in the record's "Import id" but is not counted in its
fingerprint, so the prefix does not by itself make a record a changed one.

A record that was deleted and imported again is a new record to the server,
with a new id of its own, and that id is in two things a tester is shown:
the DOI the server gave the record, and the address of each of its files.
Such a record counts as changed, and a check made on it before is to be made
again; a problem reported on it still stands. Only a record that has a DOI
of its own from elsewhere, or none, and no files keeps its checks through a
delete and a new import.

Keep the seed, and do not make the sample smaller, and the sample stays as
it was. Each record added to the import or removed from it since can change
at most one place in the sample; the rest of it is as it was.

### Client data

The folder holds the client's data: rows of their workbooks and the records
made from them. It is never committed to this repository (`test-framework*/`
is in `.gitignore`). To deploy it, push it to a private repository of its
own and nowhere else.

### Personal data

The workbooks have columns that are not imported and that name people
(`submitted_by`, `author1_email`). They are shown by default: the app is for
seeing the whole row, behind a password, and the data is the client's own.
To leave them out, name the columns:

```sh
uv run bepress-importer create-testing --app-directory=test-framework-bucknell \
    --withhold 'author*_email' --withhold submitted_by manifests/bucknell.toml
```

A pattern is a column name with `*` for any run of characters. A filled cell
of a withheld column is still listed, as "withheld", so a tester knows it
was filled; its value is not in the data file.

## Clearing a test import (hard delete)

`hard-delete` permanently removes every record in a collection, through KC
Works' REST
[hard-delete API](https://mesh-research.github.io/knowledge-commons-works/admin_guide/record_hard_delete.html).
It is meant for emptying a collection on dev or staging between test imports.
Hard-deleted records cannot be restored.

```sh
export KCWORKS_HARD_DELETE_API_KEY=...   # not the import key; see below
export KCWORKS_IMPORT_API_URL=https://works.hcommons-staging.org

uv run bepress-importer hard-delete <collection-slug> --dry-run                  # list only
uv run bepress-importer hard-delete <collection-slug> --yes-i-want-to-run-this
```

- **Dry run.** `--dry-run` lists the collection exactly as a real run would
  and writes a `WOULD DELETE` line for each record, a `SKIPPED` line for each
  one a real run would leave alone, and a count. It sends no delete request,
  so it needs neither confirmation flag, on any instance; it does still read
  the hard-delete key, so that restricted records are listed too. Combine it
  with `--cascade` to see what that would add. On a collection larger than
  the server will list in one pass (10,000 records) the count is a minimum,
  and the output says so.
- **Confirmation.** Without `--yes-i-want-to-run-this` the command refuses and
  contacts nothing.
- **Production.** When the instance is `works.hcommons.org` (which is also the
  default when neither `--api-url` nor `$KCWORKS_IMPORT_API_URL` is set), it
  refuses unless `--yes-i-want-to-run-this-on-production` is given as well.
- **Its own key.** The token is read from `KCWORKS_HARD_DELETE_API_KEY` (or
  `--api-key-env` / `--api-key-file`); the import key is never used. Create a
  separate token carrying the `records:delete` and `records:read` scopes,
  owned by an account with the administration role, and keep one per instance.
- **Soft-deleted records.** Records that were deleted earlier in the ordinary
  way (and left a tombstone) are removed too. A collection's own listing never
  shows them, so they are found through the record search, which only shows
  them to an administrator's key with the `records:read` scope. With a key
  that lacks it, the published records are still deleted, and a `NOTE` line
  says that soft-deleted records could not be listed and are still there.
- **Sub-collections.** By default only records that sit in the collection
  itself are deleted; a record that also belongs to one of its sub-collections
  is skipped and logged. `--cascade` deletes the records of every
  sub-collection too, at any depth. The collections themselves are never
  removed.
- **Log.** Each record is written to stdout as `DELETED`, `FAILED` (with the
  server's reason) or `SKIPPED`, followed by a summary line; the exit status is
  non-zero if any record failed. Redirect stdout to keep the log.

A record that is also filed in an unrelated collection is deleted from there
too, since it is the record itself that is removed. Records are sent
`--batch-size` at a time (default 25, server maximum 100).

## The conversion log

`convert` writes a client-inspectable provenance log into the `logs/`
sub-directory of its output, in two forms: `conversion-log.json` (precise)
and `conversion-log.txt` (human readable). Conversion issues (missing
required fields, unmapped document types, unrouted rows) appear **at the
top** of the log — and first in `logs/report.json` — so problems are visible
before the mapping documentation.
The log then records, per sheet, every mapping rule applied — which column
went to which KC Works field, how, and why — including the columns
deliberately **not** imported; and then, per record, every value that left
the spreadsheet in a different form than it arrived (dates normalized to
EDTF, DOIs stripped to bare form, keywords split, expired embargoes omitted,
…) with the reason. Both files are deterministic: re-running the same
conversion produces byte-identical logs, so a log can be re-verified at any
time.

## The change log

`wrangling.json` is an ordered, append-only event log. Each change carries:

- `id` — monotonic integer
- `record_id` — the record's `import-recid` (Bepress `context_key`)
- `field` — JSON pointer to the changed value
- `before` / `after` — the values at that pointer only (diffs, never full records)
- `parent` — the previous change to the same field, forming a per-field history
  chain (you cannot revert the middle of a chain without `--cascade`)
- `rule` / `note` / `at` — provenance

`apply` verifies each event's `before` against the current value, so if the
converter improves and you re-convert, drift is reported as conflicts instead
of silently corrupting data. `wrangling.log` is a derived plaintext summary —
one scannable line per change, with explicit wording for removals and reverts.

## Files from the S3 archive

A profile can name the Bepress Archive export that holds its records' files:

```toml
[files]
s3 = "s3://bucknell-digital-commons-archive/archive/digitalcommons.bucknell.edu/"
url_column = "front_end_url"                   # these five are the defaults
fulltext_column = "has_fulltext"
original_column = "native_filename"
supplemental_column = "supplemental_filenames"
download_column = "download_url"               # empty → the record's files are restricted
cover_column = "upload_cover_image"            # optional: marks a record that shows a cover image
```

`convert` then finds each record's files and writes them into the record's
`files` field. It **downloads nothing**: it only reads the archive's listing.
The files are fetched when `upload-client` runs.

A record's files are in the folder named by the path of its URL
(`https://digitalcommons.bucknell.edu/fac_journ/1293` → `fac_journ/1293/`).
In that folder:

| Object | What it is | What happens to it |
| --- | --- | --- |
| `metadata.xml` | Bepress's metadata | never a file of the record |
| `stamped.pdf` | the PDF with Bepress's cover page | attached only with `--cover-page-pdfs` |
| `auto_convert.pdf` | Bepress's own PDF rendition | not attached |
| `<n>-<name>` | a supplemental file | attached, unless the inventory lists it in `[brackets]` (hidden from the public): then held back |
| anything else | the file the author deposited | attached |

A record with a file of its own but an empty `download_url` is one the
source site does not let the public download ("This document is currently
not available here"). Its files are attached all the same, and the record
is given `"access": {"record": "public", "files": "restricted"}`: the
metadata is public on KC Works and the files are not. The restriction is the
record's, so it covers every file sent with it. A hidden supplemental is
still held back, since KC Works cannot hide one file of a record. An export
with no such column restricts nothing.

There is one exception, for a profile that names a `cover_column`. A book
with no text deposited can have its cover image as its own file: it has no
download link because there was nothing to download, not because a file was
withheld. Where the row's `cover_column` cell is filled and every file of
the record's own is an image (`.jpg`, `.jpeg`, `.png`, `.gif`, `.tif`,
`.tiff`, `.webp`), the cover is attached and the record is not restricted.
A text with no download link is restricted as before, whatever that cell
says.

A record whose `has_fulltext` is not `TRUE` is expected to have no main
file. If its folder holds one all the same, the file **is attached** and the
record is listed in the conversion issues, so check those before uploading
if a `FALSE` can mean a withdrawn full text. A file name
that two records of a collection share gets the record's folder in front of
it (`honors_theses_662_VIEW.pdf`), because KC Works matches files to records
by name.

### `convert` options

```sh
uv run bepress-importer convert "Data/Export.xlsx" --profile profiles/inventory-bucknell.toml \
    -o converted --as-of 2026-11-26 --files-listing Data/recursive.txt --size-limit 2GB
```

- `--files-listing FILE` reads the archive's contents from a saved
  `aws s3 ls --recursive s3://…` listing. Without it the archive is listed
  from S3, which needs AWS credentials (environment, `~/.aws`, SSO or an
  instance role).
- `--no-files` leaves every record metadata-only.
- `--cover-page-pdfs` attaches Bepress's cover-page PDF in place of the
  author's PDF, where the archive has one. A record's other files (a
  recording beside its transcript, slides beside their PDF) stay attached.
- `--size-limit SIZE` (`500MB`, `2GB`, `1.5GiB`, or a number of bytes) leaves
  out any file larger than this. The skipped files are printed in a
  `FILES SKIPPED` block on the terminal, open `conversion-log.txt` in a
  ruled-off block of their own, and are in `conversion-log.json` as
  `skipped_files`. `upload-client` repeats the list before it sends anything.
- `--media-cache`, `--no-media-fetch`, `--recheck-media` and `--tools` are
  for profiles with a media column: see [Media links](#media-links).

### What a record's `files` looks like

```json
"files": {
  "enabled": true,
  "entries": {
    "Paper.pdf": {"key": "Paper.pdf", "size": 591233,
                  "source": "s3://bucket/archive/site/fac_journ/1293/Paper.pdf"}
  },
  "held_back": [
    {"key": "Permission.pdf", "size": 40312,
     "source": "s3://bucket/archive/site/fac_journ/1293/0-Permission.pdf"}
  ],
  "skipped": [
    {"key": "Film.mov", "size": 7235101572, "source": "s3://…/0-Film.mov",
     "reason": "larger than the size limit of 2 GB"}
  ]
}
```

`entries` is what KC Works receives. `source`, `held_back` and `skipped` are
this tool's own and are removed before the records are sent. The `source` of
a file downloaded from a [media link](#media-links) is that link. A record with
no files is `{"enabled": false}`. `check` has a `files` rule that reports a
file with no key, size or source, and a name used twice in a collection.

### Uploading

Only `upload-client` sends files; `upload` refuses a file whose records have
them. It needs AWS credentials for the archive.

```sh
uv run bepress-importer upload-client converted/honors_theses.json --collection-id <id> --dry-run
uv run bepress-importer upload-client converted/honors_theses.json --collection-id <id>
```

- `--file-cache DIR` (default `file-cache/`): files are downloaded here, laid
  out as in the archive, and reused by later runs. A cached file is used only
  when its size is the listed one, so an interrupted download is fetched again.
- `--media-cache DIR` (default `media-cache/`): where `convert` downloaded the
  records' [media](#media-links). Media files are sent from here and are
  never downloaded at upload: one that is missing, or of another size than
  the record says, stops its batch, and running `convert` again puts it right.
- `--held-back DIR` (default `held-back-files/`): hidden files are **not sent
  to KC Works**. They are saved as `<DIR>/<collection>/<import-recid>/<name>`
  (the id as the record carries it, prefix and all: `bisonworks:6523974`),
  and `<DIR>/index.csv` has one row per file: `collection`, `import_recid`,
  `title`, `key`, `size`, `source`, and the `kcworks_record_id` and
  `kcworks_record_url` the record was given. Later runs add to the index.
- `--batch-bytes SIZE` (default `1GB`): the most file content sent in one
  request. Records are batched to fit; a record whose own files are larger
  goes in a request by itself. `--batch N` still caps the records per batch.

Files are streamed from disk, so a multi-gigabyte file is never held in
memory. A batch one of whose files cannot be fetched is not sent (`NOT SENT`
on its progress line); the other batches still go, and the run exits
non-zero. `--dry-run` reports the number and size of the files it would send
and downloads nothing.

## Media links

A profile can name the column that holds the link a work was played or
embedded from (Bepress's `multimedia_url`):

```toml
[media]
column = "multimedia_url"

  # Optional. Recordings on these hosts are asked of Kaltura itself, by
  # partner id and the entry id in the link (…/media/…/1_8es8iutm). This
  # reaches recordings whose MediaSpace page now asks for a login.
  [media.kaltura]
  partner_id = "662741"
  hosts = ["mediaspace.bucknell.edu", "watchbucknell.mediaspace.kaltura.com"]
```

`convert` then asks each link what it is, and the first of these that fits
decides what becomes of it:

| The link | What happens |
| --- | --- |
| is not a link (a date, a name, a sentence) | left out |
| is a recording on a Kaltura host of the profile | downloaded with yt-dlp, attached |
| answers 404 or 410 | kept as a link, and listed in the conversion issues: it is the only trace of where the work was |
| answers with a file (a PDF, an image, a media file) | downloaded, attached |
| is a recording on a site [yt-dlp](https://github.com/yt-dlp/yt-dlp) knows (YouTube, Kaltura, Vimeo, …) | downloaded with yt-dlp, attached |
| is a web page | kept as a link |
| cannot be reached, refuses the request, or fails in yt-dlp | kept as a link, and listed in the conversion issues with the reason |

A site that refuses a plain request (403, 429) or cannot be reached by one
is still put to yt-dlp, which may have a reader for it; only when it has
none is the link kept for that reason.

A downloaded file joins the record's `files.entries` beside its archive
files, under the same `--size-limit` and unique-name rule; a name the record
already uses gets `media_` in front. A download that is a file the record
already has from the archive (as many bytes, with the same extension) is not
attached a second time: Digital Commons often holds the recording itself
beside the link to it. The conversion log names each one, and the summary
counts them apart. Every link is also
recorded in `metadata.identifiers` (scheme `url`), whether or not its media
was attached and whether or not it still answers, so the record still says
where the work was shown. A page
that merely embeds a player is a web page: only a link to the recording
itself is downloaded. The best rendition on offer is taken, which for
Kaltura is the file that was uploaded: a recorded talk can be several
gigabytes, and the Bucknell workbooks come to about 150 GB.

Unlike archive files, media is **downloaded during `convert`**, because a
file's exact size goes into the record. It is downloaded once:

- `--media-cache DIR` (default `media-cache/`): the downloads, and
  `index.json`, which remembers what every link turned out to be. A link in
  it is not asked about again, so a second run contacts nothing and writes
  the same records. A file answer is trusted only while its file is there at
  the recorded size. The index is written after every link, so an
  interrupted run keeps what it has. Give `upload-client` the same directory.
- `--recheck-media`: ask again about every link that did not end in a file
  (pages, links that could not be reached, dead links). Use it after fixing
  whatever stopped a download. What is remembered is what was learnt about
  the link: a failure of the machine itself (yt-dlp could not be downloaded
  or started, the disk filled up) is reported but not remembered, so the
  next ordinary run asks again.
- To download one file again, delete its folder from the media cache
  (`index.json` names it as the link's `folder`) and run `convert` again. A
  file found at another size than was recorded is replaced by itself.
- `--no-media-fetch`: contact nothing. Answers come from the cache; a link
  not in it is kept as a link and reported as not checked.
- `--no-files` leaves media alone as well: every link is kept as a link.
- `--tools DIR` (default `tools/`): where yt-dlp, ffmpeg and deno are
  downloaded to, for the machine running the import (Linux, macOS or
  Windows; elsewhere yt-dlp is the release's Python application), each
  checked against its release's checksums.

The tools are **kept current**. Sites change and yt-dlp follows them, so in
every run that has a link to fetch, each tool's release is asked for the
checksum of its current build (three small requests): a tool that is that
build is kept, and one that is not is downloaded again. When a release
cannot be asked, or a newer build does not arrive whole, the build already
in `--tools` is used and the run says so. A run that fetches nothing (every
link already in the media cache, or `--no-media-fetch`) contacts no release.

yt-dlp joins separately served picture and sound (YouTube's better
renditions) with **ffmpeg**. An `ffmpeg` on `PATH` is used; without one, a
static build is downloaded into `--tools` (Linux and Windows). Where there
is neither (macOS without ffmpeg installed), the best single file is taken
instead, which on YouTube is a lower resolution; the run says so, and
`index.json` marks those recordings `no ffmpeg`. To take the better
rendition later, install ffmpeg, delete those recordings' folders and run
`convert` again. yt-dlp is run without the machine's own yt-dlp
configuration, so the same links give the same files everywhere.

For YouTube, yt-dlp has to run the site's JavaScript, which it does with
**deno**. A `deno` on `PATH` is used; without one, the current release is
downloaded into `--tools` (Linux, macOS and Windows) and yt-dlp is pointed
at it. Where there is none to be had, the run says so and YouTube may offer
fewer renditions. The static ffmpeg builds are remade daily, so on a day
with links to fetch the first run downloads ffmpeg again (about 130 MB).

Only public addresses are contacted for media: a link (or a redirect) into
the machine's own network is refused and kept as a link, and no environment
proxy is used for direct file downloads. yt-dlp is run with its generic
page reader switched off, so it contacts only sites it has a reader for.

`convert` prints each link as it is fetched and a one-line total at the end;
`conversion-log.txt` has a `Media:` section and one line for every link.

## Profiles

All sheet→KC Works mapping lives in a TOML profile (see
`profiles/bucknell.toml`). Profiles contain **no logic** — only column names,
JSON-pointer targets, transform names and value maps — so a new client export
means a new profile, not new code.

```sh
uv run bepress-importer inspect "Data/NewClient.xls" --scaffold > profiles/newclient.toml
```

Two Bucknell profiles live in `profiles/`: `bucknell.toml` (multi-sheet
collection export) and `inventory-bucknell.toml` (site-wide Content
Inventory report: one flattened table of every collection keyed on
`context_key`, arriving either as a cp1252 CSV or as a "Content Inventory"
.xlsx workbook whose "Field Names" legend sheet is skipped).

A record's `import-recid` is the value of its row in the profile's
`record_id.column`. A profile can put a prefix before it, so that ids from
one source cannot be taken for another's on a server that holds both:

```toml
[defaults]
record_id.column = "context_key"
record_id.prefix = "bisonworks"     # 11658341 → bisonworks:11658341
```

The prefix is one word of letters, digits, dots, dashes and underscores, and
is joined to the id with a colon. Both Bucknell profiles say `bisonworks`. A profile without
one leaves ids as the spreadsheet has them. Reports name a record by the id
it carries; `show --record` takes the id either way, and the `--record` of
`check`, `fix`, `edit`, `history` and `undo` takes it as the record carries
it (`bisonworks:11805300`). The names of files never take the prefix.

Three things are left from before a profile had its prefix, and none of
them is carried over:

- A record on a server carries the bare id and is another record to it.
  Delete such records ([hard delete](#clearing-a-test-import-hard-delete))
  before importing again, or there will be two of each.
- The held-back files' folders and the rows of their `index.csv` are named
  by the bare id, and those rows point at the deleted records. Move the
  held-back directory aside (or delete it) before the new import, which
  writes it afresh.
- A change log (`wrangling.json`) names records by the bare id, and its
  changes find no record in files converted with the prefix: `apply` leaves
  them out without saying so. Make the changes again on the new files.

An inventory export mixes every collection in one table, so
`inventory-bucknell.toml` routes rows to per-collection mapping groups with
a `select` declared on each `[[sheet]]` block — pure profile data, nothing
hardcoded:

```toml
[[sheet]]
match = "*"
collection = "masters_theses"
select = { column = "publication", values = ["masters_theses"] }
```

Rows go to the first block whose select matches; a block without a select is
the catch-all. This is how the collection-specific mappings agreed for the
Bucknell collection export (thesis fields, journal groups, press constants,
podcasts…) apply equally to inventory rows, with output split into the same
per-collection files.

A block can also name each row's collection from a column, so that the rows
sharing one mapping are written as one file per value:

```toml
[[sheet]]
match = "*"
collection = "inventory"            # the name for rows with nothing in the column
collection_column = "publication"   # fac_books.json, fac_conf.json, ...
```

The Bucknell catch-all does this: every Bepress collection without a mapping
group of its own gets the generic mapping and a file of its own, ready to be
sent to its own KC Works collection. A value whose rows are all filtered out
writes no file. `convert` does not remove files left in the output directory
by an earlier run, so clear the directory (or delete the old `inventory.json`)
when the set of collections changes.

An inventory profile also declares `signature_columns`
(`context_key`/`state`/`document_type`); `convert` refuses to run a profile
whose signature the export doesn't carry, and when a profile matches no
sheet at all it fails with a hint at the sibling profile whose signature does
match. Inventory exports include unpublished material, so every group uses a
row filter —

```toml
[sheet.filter]
column = "state"
keep = ["published"]
```

— and the conversion log lists every excluded record id. Several sources may
accumulate into one list target (e.g. `doi` and `isbn` both appending to
`/metadata/identifiers`) by declaring `append = true` on each field.

The target `/custom_fields/kcr:notes` is read differently from every other.
KC Works holds a record's notes as text, and what the importer keeps there
is a JSON object: a field mapped to the notes adds one key to it, named for
its source column, with the mapped value as the value. The first such field
with a value makes the object and each later one adds its key, so any number
of columns can be mapped to the notes, with no `append`, and a record whose
mapped cells are all blank has no notes. Mapping `disciplines` and
`manuscript_id` gives:

```json
"kcr:notes": "{\"disciplines\": \"Jewish Studies, Near Eastern Languages and Societies\", \"manuscript_id\": \"1321\"}"
```

Transforms available to profiles: `edtf_date` (with season support and
fallback columns for empty cells, e.g. an event's `start_date`),
`identifier` (DOI normalization, segment splitting; `doi_references` turns a
resolver link into a DOI, `find_url` recovers the link from a messy cell,
`unproxy` strips a library proxy from the host, `unescape` reads a link
exported with `&amp;` for `&` as it was written; with `scheme = "isbn"` the
ISBNs written in the cell are read out of it, each its own identifier, so
"9780814212851 ; 9780814252161" gives two and "13: 978-9004748293" gives
one, and a cell without a valid ISBN, such as an ASIN or a number that fails
its check digit, is left out and reported), `doi_mention` (a DOI typed
into some other cell), `publisher`, `rights_statement`,
`misplaced_description`, `fallback_description` (a note that describes the
work is the record's description when none of `unless_columns`, the row's
abstract, is filled: it must be prose of at least `min_length` characters,
200 unless set, that opens with no label such as "Editors:" and is not a
short note on rights; any other cell is passed over, for a later mapping
marked `otherwise` to keep as a note), `plain_text`, `split` (one separator
or several;
`keep` names a list of names that are not to be broken, see below; `drop`
lists items to leave out of the list, whatever their case),
`strip_html`, `additional_description` (`label` is written before the note;
a cell that is nothing but one of the words in `ignore`, such as a flag a
batch load left behind, is left out), `url`, `embargo`, `language_list`,
`license_url`, and for works that appeared inside a book: `name_list` (a
free-text list of names, "A. Smith, B. Jones and C. Lee, editors", read into
separate contributors with the role in `args.role`), `isbn` (the valid ISBN
in a messy cell; KC Works refuses one whose check digit fails, so a cell
without a valid ISBN is left out and reported), `page_range` (first page
joined with the last page in `args.last_column`), `page_count` (how many
pages a book has, out of a cell such as "text, 6 b-w illus.; 214 pages": the
number before "pages", "p" or "pp", or else the number that ends the cell),
`related_identifier` (a link or other identifier of a related work, with the
relation in `args.relation`; with `drop_spaced_parts` a part of a link's
address that holds a space, such as a book's title typed in where the site
has a slug, is left out as long as a later part still says which work is
meant, since such a link opens nothing as written),
`event_venue` (reads a cell that says when and where a work was shown,
"dates, [exhibition at | curated by NAMES] venue, town, state", and gives the
part named by `args.part`: `dates`, an EDTF date or interval when the cell
has a year, a bare year, otherwise as written; `title`, the venue's name;
`place`, what follows the name; or `curators`, the people after "curated by",
as contributors with the role `args.role`. A cell that does not read that way
as a whole gives no dates or title and its place is the whole cell with
markup removed, while its curators are still read),
`path_number` (the number after `args.after` in a part of a link's path:
Digital Commons writes a journal's volume and issue into the address of each
item, ".../vol2/iss1/4", and into no column; an address with no such part
gives nothing), `book_series` (a series
title for `kcr:book_series`, numbered from `args.volume_column`) and
`work_volume` (the volume of a work in several volumes, unless the row names
a series in `args.series_column`). `name_list` with `args.affiliations` reads
an institution written straight after a name ("Adam Goodman, University of
Illinois") as that person's affiliation, and someone described as anonymous
is kept as described. Three more: `timestamp` (a date and time, "2018-02-27
08:26:11", as the UTC timestamp KC Works takes for a record's `created`: map
it to the target `/created`; the time is sent as written, since an export
does not say which zone it is in), `joined` (the cell and the cells of
`args.also_columns` as one value, joined by `args.sep`) and `places` (a list
of places, separated by `args.sep`, as `metadata.locations` features: map it
to `/metadata/locations/features`).

`embargo` reads an embargo date as the record's access on the day of
conversion (`--as-of`). An embargo still running is sent as active; one that
has run out is left out. Three arguments say more:

```toml
[[sheet.field]]
source = "embargo_date"
target = "/access"
transform = "embargo"
args = { expired = "inactive", deposit_column = "submission_date", fulltext_column = "has_fulltext" }
```

- `fulltext_column`: a running embargo is sent with `record: "public"` and
  `files: "restricted"` beside it. KC Works leaves out an embargo that comes
  with neither. On a row the column flags as having no full text the embargo
  is left out, since an embargo on a record with no files holds nothing
  back; but if the record is given a file all the same (one the archive
  holds for it, or a recording its media link leads to), the embargo is put
  back and holds that file back.
- `expired = "inactive"`: an embargo that has run out is carried as lifted
  (`active: false`, with its date), the record and its files public.
- `deposit_column`: a date on or before the day the work was deposited is
  not an embargo and is left out. Digital Commons fills the embargo date in
  with the day of deposit on a work that was never embargoed.

`split` breaks a cell at every separator, which is wrong where a value holds
the separator itself. Digital Commons joins a work's disciplines with a comma
and a space, and some discipline names have commas of their own: a plain
split of "History, Race, Ethnicity and Post-Colonial Studies" gives "Race"
and "Ethnicity and Post-Colonial Studies" as two values. `args.keep` names a
list of names that are kept whole:

```toml
[[sheet.field]]
source = "disciplines"
target = "/custom_fields/kcr:user_defined_tags"
transform = "split"
args = { sep = ", ", keep = "dc-disciplines" }
append = true
```

`dc-disciplines` is the Digital Commons list of academic disciplines
(`src/bepress_importer/vocab/dc_disciplines.txt`, one name to a line). A
name on the list that holds the separator is one item. It counts only where
it is an item from end to end, beginning at the start of the cell or straight
after a separator and ending at the end of the cell or straight before a
separator, so it is never found inside a longer value; where two names fit,
the longer is taken. A name is known whatever its case and however much space
is between its words, and the item is the name as the cell spells it. A value
that is not on the list is an item of its own, and `also_columns` and `join`
work as they do without `keep`. A list of another name is a file beside that
one: `keep = "my-names"` reads `vocab/my_names.txt`, and a list that does not
exist stops the conversion with an error that names it.

Whatever columns feed them, a record's tags (`kcr:user_defined_tags`) hold
each tag once. When all the fields of a record have been applied, a tag that
repeats an earlier tag of the same record, compared without regard to case,
is left out: "Public Policy" among the keywords and "Public policy" among the
disciplines are one tag, in the first spelling, and the order of the others
is unchanged.

A field can target a single key of a custom field, so a chapter's book is
described with ordinary field mappings:

```toml
[[sheet.field]]
source = "source_publication"
target = "/custom_fields/imprint:imprint/title"

[[sheet.field]]
source = "fpage"
target = "/custom_fields/imprint:imprint/pages"
transform = "page_range"
args = { last_column = "lpage" }

[[sheet.field]]
source = "ed_name"
target = "/metadata/contributors"
transform = "name_list"
args = { role = "editor" }
```

`inventory-bucknell.toml` does this for `fac_books`, the faculty
contributions to books.

A field mapping can be limited to some rows. `when` names a column and the
values it must hold; `otherwise = true` applies the mapping only when no
mapping of the same source column above it took the row's value. One group
can then send a column to different fields by kind of item:

```toml
[[sheet.field]]
source = "source_publication"
target = "/custom_fields/journal:journal/title"
transform = "plain_text"
args = { unless_link = true }          # a bare link is not a title
when = { column = "document_type", values = ["article", "bookreview"] }

[[sheet.field]]
source = "source_publication"
target = "/metadata/identifiers"
append = true
transform = "bare_link"                # a cell that is only a link
args = { scheme = "url" }

[[sheet.field]]
source = "source_publication"
target = "/metadata/additional_descriptions"
transform = "additional_description"
args = { label = "Source" }            # "Source: Albany Records"
append = true
otherwise = true
```

A mapping whose `when` does not hold is skipped for that row altogether:
nothing is recorded, and `required` is not asked of it. `fac_pubs` (a mixed
collection) is mapped this way; `fac_conf` sends the source publication to
the record's meeting details.
Composite builders: `authorN_*` columns → `creators` (corporate detection
included; `json_column` names a JSON author list to read corporate authors
from; `emails = true` writes each `authorN_email` as an identifier of scheme
`email` on that creator, leaving out anything KC Works would not accept as an
address; `organizations` lists names that were keyed as a person's given and
family name but are a body, such as "Editorial Staff", and such an author is
given as an organization), advisor columns → `contributors` (each cell read as one person's
name: a title or a degree is left out, a suffix is kept apart, a cell that
says only "N/A" names nobody and a name an earlier column gave is not given
twice), journal/imprint column groups →
`journal:journal` / `imprint:imprint` custom fields (page, volume and issue
cells that hold remarks instead of numbers are left out and reported; with
`unless = { column = "document_type", values = ["book_contribution"] }` under
`[sheet.journal]` the journal leaves alone the rows whose column holds a
listed value, so that fields with a matching `when` can say what such a row
appeared in instead).

### Existing DOIs and publishers

KC Works registers a DOI for every imported record that does not bring one,
and refuses to do so without `metadata.publisher`. Two profile features
address this:

```toml
[defaults.doi_pid]
provider = "external"       # keep_identifiers = true also leaves the entries in identifiers
```

moves each record's own DOI out of `metadata.identifiers` into
`pids.doi` (`{"identifier": "10.…", "provider": "external"}`), in bare form.
A DOI claimed by several records is registered for none of them and reported.

```toml
[[sheet.field]]
source = "publisher"
target = "/metadata/publisher"
transform = "publisher"
args = { statement_columns = ["pub_statement"], doi_columns = ["doi"], link_columns = ["pub_link"] }
```

fills an empty publisher from a copyright statement that names one, the
DOI's prefix or the link's host, using the list in
`src/bepress_importer/vocab/publishers.toml` (add publishers there, not in
code). `fallback = "…"` names a publisher for rows nothing identifies.

### ROR ids for affiliations

```toml
[defaults.affiliations]
ror_lookup = true            # look the others up in the ROR API

  [defaults.affiliations.ror_ids]
  "00fc1qt65" = ["Bucknell University", "Bucknell", "Bucknell U"]
```

A creator's affiliation is written as `{"id": "<ror id>"}` in place of
`{"name": "…"}` when an organisation can be settled on:

- **ids fixed in the profile** (`ror_ids`) are applied without any lookup, to
  an affiliation that is one of the listed names or has one as a
  comma-separated part (`Biology Department, Bucknell University`);
- **every other affiliation**, when `ror_lookup` is on, is put to the ROR
  API's [affiliation matcher](https://ror.readme.io/v2/docs/api-affiliation).
  Of the organisations it returns (up to ten), one is taken when **every
  word of the affiliation text is in its name**, or when the text is its
  whole name followed by words from its place (city, region, country):
  `University of Minnesota - Duluth` → University of Minnesota, Duluth;
  `Colorado State University - Fort Collins` → Colorado State University.
  A text no result answers to stays as text.

The details of that rule:

- words are compared without case, accents or punctuation, and `&` is "and";
- `the`, `at`, `main` and `campus` are passed over, in the text and in the
  name (`The Pennsylvania State University`, `University of Illinois at
  Urbana-Champaign`, `University of Pittsburgh - Main Campus`);
- a single word is taken only when it is the organisation's whole name
  (`TRIUMF`). `Exeter` is not enough to pick Phillips Exeter Academy by;
- a name is the organisation's display name or a label in another language.
  Aliases and acronyms do not count, because organisations share them
  (`NC State` is an alias of North Central State College);
- ROR's own `chosen` flag and score are not used: its first choice for
  `University of Minnesota - Duluth` is the Twin Cities university;
- when several results have all the words, the name with the fewest other
  words wins (`Miami University` is not the University of Miami);
- two results that match equally well (ROR has two organisations called
  `University of Georgia`) are not chosen between: the text stays;
- a place cannot stand in for part of the name (`NC State` is not
  Appalachian State University, although NC is where it is).

Each replacement is one line in the conversion log, with the original text
and the organisation it was matched to. An institution the rule leaves as
text can be confirmed by hand and added to `ror_ids`.

Lookups are remembered in a SQLite file (`--ror-cache`, default
`ror-cache.sqlite3`; table `affiliation_lookup`). The whole answer is kept,
including answers with no organisation, so each text is asked about once, a
re-run is offline and byte-identical, and the rule can change without asking
again. A lookup that fails (network down, rate limit that does not clear) is
reported, left as text and tried again on the next run.
`convert --no-ror-lookup` never contacts the API: it uses the profile's ids
and whatever the cache already holds. Only the affiliation text is sent to
ROR.

`rights_statement` keeps a statement out of `metadata.copyright` unless it
reads as one; `misplaced_description` can route such prose to the
description instead. `profiles/bucknell_import_readiness.MD` records how
these were applied to the Bucknell inventory and what the output looks like
before and after.

## Vocabularies

Validation runs offline against committed snapshots in
`src/bepress_importer/vocab/`. Refresh them from a live instance (the diff is
reviewable before it changes validation behaviour):

```sh
uv run bepress-importer vocab sync --api-url https://works.hcommons.org
```

`dc_disciplines.txt` in the same directory is not one of these snapshots:
it is the Digital Commons list of academic disciplines, kept for the `split`
transform's `keep` argument. Its first lines name the edition it was taken
from and where that is published; replace it when a new edition appears.

## Development

Red/green TDD throughout; tests are behavioural (input → output, no
implementation coupling).

```sh
uv run pytest
uv run ruff check
```

## Known caveats

- EDTF level-1 seasons (`2015-21`) are emitted for season-qualified dates; if
  the target instance rejects them, set `season_style = "year-only"` in the
  profile's `[defaults]`.
- The `thesis:university` custom field and `kcr:discipline` cardinality should
  be confirmed against the live instance before a production import.
- Uploads send `all_or_none=true` explicitly by default rather than relying on
  the Import API's default, so one bad record rejects the whole file: drive
  `check` findings to zero before uploading; per-collection files keep the blast
  radius contained. Pass `--no-all-or-none` to `upload` or `upload-client` to
  import the records that pass and get per-record errors for the rest.
- The Import API states no request-size limit. `upload-client` keeps each
  request to `--batch-bytes` of files (1 GB), but a single file larger than
  that still goes in one request; try one on staging before a production run.
- With files, the `--debug` replay command of `upload-client` reproduces the
  metadata only: it does not attach the files.
- `convert` restricts the files of a record with no download link (above)
  and, where the profile's `embargo` field names a `fulltext_column`, of a
  record under a running embargo. A manifest import can also restrict the
  files of every record of a collection (`files = "restricted"`). A single
  record the client wants restricted for another reason would have its
  files public on import, and so would one under embargo in a profile whose
  `embargo` field names no `fulltext_column`.
- Media links: the first `convert` of a profile with a `[media]` column
  downloads every recording it can (about 150 GB for the Bucknell workbooks),
  and `upload-client` then sends them; `size_limit` leaves out any file above
  a limit. A record that has a recording both in the archive and behind its
  link (the Bucknell podcasts) gets both copies.
- `access.files: "restricted"` is not in the Import API reference; confirm on
  staging that the server accepts it and hides the files.
