# `create-testing`: a spot-checking tool for an import

Date: 2026-12-04

## Intent

The Bucknell import now runs end to end: 4,388 records in four
sub-collections of `bucknell-bisonworks` on staging. That the records went in
does not show that their metadata is right, or that it is what Bucknell
expects. Non-technical testers (ours and the client's) need to work through a
sample of the records, see each one's original spreadsheet row beside the
record as it was imported, and sign off what they have checked.

One command makes the whole thing from a manifest:

```
uv run --env-file=.env bepress-importer create-testing \
    --app-directory=test-framework-bucknell manifests/bucknell.toml
```

It writes a self-contained folder: a small web app, a Dockerfile and compose
file for Coolify, and a SQLite file holding the sampled records. The base app
lives in this repository; the command copies it and fills in the data.

## Goals

- A sample of several records of every kind in every sub-collection.
- For each sampled record: the spreadsheet row it came from (workbook, sheet,
  row number, column letters, blank cells left out) beside the record as the
  server holds it (metadata, files, links), and a link to the live record.
- Which spreadsheet columns fed which imported field, and which filled
  columns were not imported at all.
- A tester marks a record "Checked" or "Problem found" (with a note) under
  their initials. Several testers can sign one record.
- Runs anywhere a browser does. One password for everybody; initials are
  typed, not accounts.
- SQLite only. Docker and compose files that deploy on Coolify from a private
  Git repository.

## Non-goals

- Editing or re-importing records from the tool.
- Showing every record of the import: the data file holds the sample only.
- Copying the records' files into the tool: they are linked on the server.
- Accounts, roles, or any check that initials belong to the person typing.
- Automatic comparison of the row with the record ("this field is wrong"):
  a person judges.

## Anti-goals

- Client data in this repository. The generated folder and its data file are
  never committed here.
- A tool a tester needs instructions to use.
- Sign-offs lost when the app is redeployed or the data is regenerated.

## Approaches

1. **A small Flask app over a generated SQLite file (chosen).** The importer
   reads the manifest, the workbooks and the server, and writes everything a
   page needs into one read-only data file. The app is a few server-rendered
   pages and a second, writable SQLite file for sign-offs. Simple to deploy,
   easy to test, and the app needs no knowledge of Bepress or KC Works.
2. **A static site plus a tiny sign-off API.** Fewer moving parts at run
   time, but filters, progress counts and the problem list all have to be
   done in browser JavaScript, and the sign-off API is most of an app anyway.
3. **Datasette over the data file.** Almost no code, but the side-by-side
   view and sign-off are the whole point and would be plugins and custom
   templates; testers would be looking at a database browser.

Martin left the how to the builder; (1) is the builder's call.

## Decisions made with Martin

- **Sampling:** from every sub-collection × Bepress series × record type, at
  least 3 records and at least 10% of its records, whichever is more (about
  561 records for Bucknell: 400 faculty and staff, 104 theses, 43 student, 14
  BU Press). Martin first chose a flat 3 per kind, then asked for a much
  bigger proportion of the bigger groups. Both numbers are options.
- **Sign-off:** "Checked" or "Problem found" with a note, initials on each;
  several signers per record; a problem list with CSV export.
- **Deployment:** the generated folder is pushed to a private Git repository
  that Coolify builds. The data file is built into the image; sign-offs live
  on a persistent volume.
- **Git:** branch `feature/create-testing`, no issue number.

## Builder's calls

Everything below is the builder's call unless it is listed above.

### Where things live

```
src/bepress_importer/testing/            the generator (new package)
    rows.py        workbook rows with their row numbers and column letters
    explain.py     which columns feed which field, for one row
    describe.py    a server record as labelled, readable fields
    server.py      every record of a collection, from the server
    sampling.py    the stratified sample
    snapshot.py    writes the data file
    scaffold.py    copies the app and tailors it
    create.py      the whole run, called by the CLI
src/bepress_importer/testing_template/   the base app (copied as it is)
    Dockerfile  docker-compose.yml  pyproject.toml  uv.lock
    .env.example  .dockerignore  .gitignore  README.md
    recordcheck/                         the Flask app (a Python package)
        __init__.py  app.py  data.py  signoffs.py  auth.py
        schema.sql  signoffs.sql
        templates/  static/
tests/test_testing_*.py                  tests of both, in this repository
```

`testing_template` has no `__init__.py` of its own (a namespace directory),
so the tests here can import `bepress_importer.testing_template.recordcheck`
and the copied folder can import `recordcheck`. The app uses relative imports
only and never imports `bepress_importer`. `recordcheck/schema.sql` is the one
definition of the data file: the generator executes it to make the file, and
the app's tests execute it to make their fixtures.

The generated folder adds `data/testing.sqlite3` and a marker file
`.testing-framework` (JSON: manifest name, server, when generated, importer
version).

### The command

```
bepress-importer create-testing MANIFEST_FILE --app-directory DIR
    [--per-kind 3] [--percent 10] [--seed TEXT] [--only SLUG]... [--withhold PATTERN]...
    [--api-url URL] [--api-key-env NAME] [--api-key-file FILE]
```

- Manifest problems, missing workbooks and a missing server are all reported
  before anything is contacted or written, as `import` does.
- The key is found as `import --dry-run` finds it: used if one is at hand,
  and the server is read anonymously otherwise. If the server refuses the key
  for reading (401/403), the read is retried without it. Without a key that
  may see them, restricted records and the file lists of restricted files are
  not in the answer; the command says so.
- `DIR` that does not exist, or is empty, is created and filled. `DIR` that
  holds a `.testing-framework` marker is refreshed: the app files and the
  data file are replaced, everything else in it (`.git`, `.env`) is left
  alone. Any other non-empty `DIR` is refused, with nothing written.
- Only GET requests are sent. Nothing on the server changes.
- It ends by printing, per sub-collection: rows read, records on the server,
  matched, sampled; then anything unmatched; then the next steps (set
  `TESTING_PASSWORD`, `docker compose up`).
- Exit status is non-zero if a sub-collection could not be read from the
  server or its workbook could not be read; the folder is not written then.

### What is read, and how rows meet records

For each sub-collection of the manifest that has a workbook:

1. The workbook is read with the collection's profile, as `convert` reads it:
   the same sheets, the same routing of rows to profile blocks (`select`),
   the same row filter (`state = published`). Each kept row has its sheet
   name and spreadsheet row number (the header is row 1).
2. Every record of the collection is read from
   `GET /api/communities/<slug>/records`, page by page.
3. A row and a record are the same work when the record carries the row's id
   (`record_id.column`, `context_key` for Bucknell) as its `import-recid`
   identifier.

A kept row with no record, and a record with no row, are each counted and
listed in the data file; the app shows them on a coverage page. Rows the
profile's filter drops are counted, not listed.

`readers.Table` gains `row_numbers` (one per row, the spreadsheet's own
numbering, blank rows skipped as now), default empty so nothing else changes.

### The sample

A stratum is (sub-collection slug, series, record type). The series is the
row's value in the column the block's `select` routes on (`publication`),
else in the block's `collection_column` (the catch-all block names its
collections from `publication` too), else the block's `collection` name. The record type is
the server record's `metadata.resource_type.id`.

From a stratum of n records, `--per-kind` records or `--percent` per cent of
n (rounded up) are taken, whichever is more; a stratum with fewer gives all
it has. Which ones is decided by ranking every record by a hash of `--seed`
(default: the manifest name), the stratum's name and the record's source id,
and taking the lowest. So the same manifest, data and seed give the same
sample; a larger `--per-kind` or `--percent` only adds records; and adding
or removing a record (after a fix and a re-import) changes the sample by at
most that record's place, so sign-offs keep meaning what they meant.

Every sampled record is then read by itself, and that is what the app shows.
The collection listing is the server's search index: it can be behind the
record (seen on staging, where records an import had changed in place were
still listed with the created date of their first import), and it leaves out
the file list of a record whose files are restricted, even for a key that
may see it. A record the server will not give by itself is shown as listed,
and the run says how many there were.

### The data file (`data/testing.sqlite3`)

Read-only at run time. Tables (`schema.sql` is authoritative):

- `meta(key, value)`: `title` ("Bucknell import check"), `manifest`,
  `server_url`, `generated_at`, `per_kind`, `percent`, `seed`, `importer_version`.
- `collections(slug, name, parent_slug, position, workbook, rows_read,
  rows_kept, server_records, matched, sampled, server_url)`; the parent
  collection (no workbook) is a row too, with zero counts.
- `records(id, key, collection_slug, series, resource_type,
  resource_type_label, title, source_id, workbook, sheet, row_number,
  server_id, server_url, position, source_json, imported_json)`.
  `key` is `<collection_slug>:<source_id>` and is what sign-offs refer to.
  `fingerprint` is a hash of `source_json` and `imported_json`: it changes
  whenever what a tester is shown changes.
- `unmatched(collection_slug, kind, source_id, sheet, row_number, server_id,
  server_url, title)`, `kind` being `row-without-record` or
  `record-without-row`.

`source_json`: the row's filled cells in spreadsheet order,
`[{"column": "title", "letter": "A", "value": "…", "targets": [{"pointer":
"/metadata/title", "label": "Title"}], "role": null}]`.
`targets` names the imported fields the column feeds (empty: not imported);
a column that only steers the import (the series, the state filter) carries
a `"role"` saying so instead.

`imported_json`: the record as labelled fields, in a fixed reading order,
`[{"pointer": "/metadata/title", "label": "Title", "values": [{"text": "…",
"url": null}], "columns": ["title"]}]`, plus the files:
`{"fields": [...], "files": [{"name", "size", "mimetype", "url",
"kind"}], "files_note": "…"}`. `columns` are the spreadsheet
columns that feed that field. The describing code knows the usual fields
(title, creators and contributors with affiliations and identifiers, dates,
record type, publisher, description, additional descriptions, identifiers,
DOI, rights, copyright, languages, subjects, journal, imprint, tags,
discipline, department, access and embargo) and renders anything else
generically, so nothing the server holds is hidden. Values that are links
carry `url`.

The app renders these two lists and nothing more: all knowledge of profiles
and of KC Works' record shape stays in the generator.

### Which columns feed which field

`explain.py` answers, for one row and its profile block, without converting:

- each `[[sheet.field]]` whose `when` holds: `source`, and the columns its
  transform's arguments name (`season_column`, `unless_columns`,
  `statement_columns`, `doi_columns`, `link_columns`), feed `target`;
- the resource type column feeds the record type;
- `author<N>_*` columns and the authors JSON column feed creators; the
  contributor prefix's columns feed contributors;
- journal and imprint columns feed those custom fields;
- the record id column feeds the import identifier; the url column, when
  set, feeds identifiers;
- the file columns feed the files; the media column feeds files and
  identifiers;
- the select column and the filter column steer the import (a `role`).

Any other argument of a transform whose name ends in `_column` or
`_columns` counts the same way. Every other filled column is "not imported". This says what the profile
does with a column, not whether a value survived its transform: a tester
seeing a filled source column beside an empty imported field is exactly the
finding the tool is for.

### Files and media

Files are not copied. Each is listed with its name, size and type and linked
to the server (`<record page>/files/<name>`, opened in a new tab). Public
images are shown inline, and public audio and video get a player that loads
nothing until pressed. Where the record's files are restricted, the tool
says so and says the links need a staging login. The record page itself
cannot be embedded (the server forbids framing), so it is a link.

### The app

Flask, Jinja templates, no build step, no JavaScript framework. Run by
gunicorn with one worker and several threads.

Pages:

- **Overview** `/`: progress overall and for each sub-collection (checked,
  problems, still to do), and who has signed how many.
- **Sub-collection** `/c/<slug>`: its sampled records grouped by series and
  record type, each with its status; filters for status, series and type.
- **Record** `/r/<id>`: spreadsheet row on the left (workbook, sheet, row
  number; each filled cell with its column letter and name and where it
  went), imported record on the right (each field with the columns it came
  from; files; link to the live record). Pointing at a column highlights the
  fields it fed and the other way round. Below: sign-off, and the sign-offs
  already made. Previous, next and "next unchecked" links.
- **Problems** `/problems`: every record with a problem and its notes;
  `/export.csv` gives every sign-off as CSV.
- **Coverage** `/coverage`: the counts per sub-collection and the unmatched
  rows and records.
- `/healthz`: answers without a password, for the container health check.

Sign-off: the tester's initials are asked for once (1 to 6 letters or
digits, shown in capitals) and kept in a cookie; a "not you?" link changes
them. "Checked" needs nothing more; "Problem found" needs a note. A tester
can change or withdraw their own sign-off on a record. Every action is
appended to `signoffs(id, record_key, initials, status, note, created_at)`
in the sign-offs file; a tester's sign-off on a record is their latest row
(`withdrawn` ends it). A record is "problem" if anyone's current sign-off is
a problem, else "checked" if anyone's is checked, else "to do".

Sign-offs for record keys no longer in the data file are kept and not shown.

Each sign-off stores the fingerprint of the record it was made on. When the
data is regenerated after a fix and a re-import, a record whose row or
imported form has changed has a new fingerprint. Revised 2026-12-04 (a fix
to the import changes most records, and the problems reported on them must
stay listed so that they can be returned to and signed off):

- a problem reported on an earlier version still stands, and stays in the
  problem list marked as such, until its tester signs the record again;
- a check made on an earlier version is cancelled: still listed on the
  record's page, counting for nothing. The record has a status of its own,
  "check again", between "to do" and "checked", unless someone has checked
  it as it now is.

A record that has not changed keeps its sign-offs.

### Personal data in the rows

The workbooks hold columns that are not imported and name people
(`submitted_by`, `author<N>_email`). They are shown by default: the tool is
for seeing the whole original row, behind a password, and the data is the
client's own. `--withhold PATTERN` (repeatable, a column name pattern such
as `author*_email`) keeps the values of matching columns out of the data
file; the cell is still listed, as "withheld", so a tester knows it was
filled.

Configuration, all by environment variable:

- `TESTING_PASSWORD` (required: without it every page answers 503 and says
  why). HTTP Basic; any user name is accepted unless `TESTING_USERNAME` is
  set.
- `TESTING_DATA` (default `data/testing.sqlite3`), `TESTING_SIGNOFFS`
  (default `/data/signoffs.sqlite3`).

### Docker

- `Dockerfile`: a slim Python image, dependencies installed with uv from the
  folder's own `pyproject.toml` and `uv.lock`, the app and `data/` copied in,
  run as a non-root user, port 8000, `/data` owned by that user.
- `docker-compose.yml`: one service, built from the folder,
  `TESTING_PASSWORD` required from the environment, a named volume on
  `/data`, a health check on `/healthz`. Port handling follows what Coolify
  expects of a compose deployment (to be confirmed from Coolify's
  documentation when building); running locally is documented in the README.
- The folder's `README.md` says how to run it locally, how to deploy it on
  Coolify, and that the folder holds client data and belongs only in a
  private repository.

### This repository

- `.gitignore` gains `test-framework*/`.
- Flask is added to the `dev` dependency group (for the app's tests);
  the importer itself gains no dependency.
- README gains a "Checking an import" section.

## Testing

Red/green throughout: stubs that raise `NotImplementedError`, tests that
fail for the right reason, then the code. Tests exercise behaviour: a
workbook fixture and a fake server in, a data file out; a data file in, pages
and sign-offs out. No test touches the network. The generator is tested with
the existing `FakeKCWorks` (taught to list a collection's records page by
page); the app with Flask's test client and data files made from
`schema.sql`.

The whole thing is then run against staging for Bucknell, the container is
built and started, and the pages are looked at in a browser at desktop and
phone widths.

## Left to the builder

- The exact wording and look of the pages (clear, calm, readable by someone
  who has never seen the tool).
- The labels for fields and the reading order of the imported record.
- How the fake server paginates.
