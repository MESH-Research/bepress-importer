# `create-testing` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `bepress-importer create-testing --app-directory DIR MANIFEST` writes a self-contained, dockerised web app in which testers compare sampled spreadsheet rows with the records imported from them and sign them off.

**Architecture:** A generator package (`src/bepress_importer/testing/`) reads the manifest's workbooks and the server's records, pairs and samples them, and writes one read-only SQLite data file. A base Flask app (`src/bepress_importer/testing_template/`) is copied beside it; the app renders what the data file holds and appends sign-offs to a second SQLite file on a volume. The two halves share only `recordcheck/schema.sql`.

**Tech Stack:** Python 3.12, click, requests, openpyxl (generator); Flask 3, Jinja, gunicorn, sqlite3 (app); Docker, uv.

**Spec:** `docs/superpowers/specs/2026-12-04-create-testing-design.md`

## Global Constraints

- Red/green: every function starts as a stub raising `NotImplementedError` (the generator's stubs are already in place); its tests are written and seen to fail for that reason before any body is written.
- Tests check behaviour (inputs in, values and files out). No call counts, no log assertions, no network. `uv run pytest -q` and `uv run ruff check` pass before every commit.
- Conventional commits, no issue footer, no attribution lines of any kind. Each track commits only its own files: `git add <paths> && git commit -m "…" -- <paths>`; on `index.lock`, wait and retry.
- Everything is run through `uv`. `pyproject.toml` and `uv.lock` at the repository root are already updated (Flask in the dev group): no track changes them.
- The app (`testing_template/recordcheck/`) uses relative imports only and never imports `bepress_importer`. `testing_template/` has no `__init__.py`.
- `recordcheck/schema.sql` and `recordcheck/signoffs.sql` are the contract between the halves and are already written. A track that needs them changed stops and reports instead of changing them.
- Spreadsheet content is trusted: no defences against crafted cells. Values are still shown as text, never as markup.
- Client data never enters the repository: fixtures are invented.
- Only GET requests go to the server. The API key never appears in output, messages or files.
- Prose (messages, page text, README) is plain and direct, in the voice of the existing README and CLI.

## Review Focus

1. A sheet with a blank or repeated record id: the run does not crash; the first row with an id is paired, the others are listed as rows without a record. (Task 7)
2. A server record with parts missing or unexpected (no title, no files table, hidden file entries, a custom field nobody has seen): it is described without error and nothing present is dropped. (Task 3)
3. Regenerating into a folder made earlier that now holds `.git` and `.env`: both survive, the data is replaced; a non-empty folder without the marker is refused untouched. (Tasks 6, 8)
4. Two testers signing the same record, a tester changing their mind, and sign-offs whose record is no longer in the data file: statuses and counts stay right. (Task 9)
5. Long cells, cells holding URLs, and cells holding HTML or JSON: readable, links clickable, markup shown as text. (Tasks 3, 10)
6. No `TESTING_PASSWORD`, or the wrong one: 503 with the reason, or 401; `/healthz` answers either way. (Task 10)
7. The server refuses the key for reading: the collection is read again without it and the run says what that leaves out. (Tasks 5, 8)

---

## Track A: rows, explanation, description, sampling (pure functions)

### Task 1: rows and row numbers

**Files:** Modify `src/bepress_importer/readers.py`; fill `src/bepress_importer/testing/rows.py`; Test `tests/test_readers.py` (add), `tests/test_testing_rows.py`.

**Interfaces — produces:** `readers.Table.row_numbers: tuple[int, ...] = ()` (one per row, header is row 1, blank rows skipped but still counted in the numbering; filled by all three readers). `rows.column_letter`, `rows.kept_rows`, `KeptRow`, `WorkbookRows` as stubbed.

- [ ] Tests first: a workbook (xlsx built with openpyxl in `tmp_path`, plus csv and xls via the existing fixtures) with a blank row in the middle gives `row_numbers` that skip it (`(2, 3, 5)`); `column_letter(0) == "A"`, `(25) == "Z"`, `(26) == "AA"`, `(584) == "VM"`; `kept_rows` on a two-block profile with `select` and a `state` filter returns only the rows `convert_workbook` makes records of (assert the ids equal those of `convert_workbook`'s output for the same input), each with its true row number, sheet, block and `series` (from `select.column`, else `collection_column`, else `collection`: test all three); `rows_read` counts the dropped ones too; a sheet no block matches (a legend sheet lacking `require_columns`) contributes nothing; `sheets=("X",)` limits to that sheet.
- [ ] See them fail on `NotImplementedError` / the missing attribute, implement, see them pass, commit (`feat(readers): keep each row's spreadsheet row number`, `feat(testing): find the rows a profile imports`).

Note: `convert._route_rows` and `_apply_row_filter` build new `Table`s but pass the same row dicts on; either carry `row_numbers` through them or track rows by identity. Do not duplicate their routing rules.

### Task 2: which columns feed which field

**Files:** fill `testing/explain.py`; Test `tests/test_testing_explain.py`.

**Interfaces — consumes:** `KeptRow`. **Produces:** `explain_row(profile, row) -> Explanation` and the pointer constants as stubbed.

- [ ] Tests first, each against a small profile written inline as TOML and loaded with `load_profile`:
  - a plain field: `feeds["title"] == ("/metadata/title",)`;
  - one column feeding two targets (`pub_statement` → description and copyright) keeps both, in profile order, once each;
  - argument columns feed the mapping's target: `season_column`, `unless_columns`, `statement_columns`, `doi_columns`, `link_columns`;
  - a mapping whose `when` does not hold for the row feeds nothing;
  - resource type column → `RESOURCE_TYPE`; `author1_fname`, `author2_institution`, and the authors JSON column → `CREATORS`; `advisor1` → `CONTRIBUTORS`; journal columns → `JOURNAL`; imprint columns → `IMPRINT`;
  - the record id column → `IDENTIFIERS`; `defaults.url_column` → `IDENTIFIERS`;
  - with `[defaults.doi_pid]`, every column feeding `IDENTIFIERS` through a mapping also feeds `DOI`;
  - with `[files]`, its five columns → `FILES`; with `[media]`, its column → `FILES` and `IDENTIFIERS`;
  - `select.column` and `filter.column` are in `roles` (with text saying what they do) and not in `feeds` unless a mapping also reads them;
  - any other transform argument named `*_column` or `*_columns` (`fallback_columns`, `also_columns`, `last_column`, `volume_column`, `series_column`) counts as an argument column;
  - a column the sheet does not have is in neither; a filled column nothing reads is in neither.
- [ ] Red, implement, green, commit (`feat(testing): say which columns feed which field`).

### Task 3: describing a server record

**Files:** fill `testing/describe.py`; Test `tests/test_testing_describe.py`.

**Produces:** `label_for`, `resource_type_label`, `describe_record` as stubbed. File `url` is `<links.self_html>/files/<name, percent-encoded>`; `kind` comes from the mimetype (`image/*`, `audio/*`, `video/*`; pdf, text and office types are `document`; the rest `other`).

- [ ] Tests first, on invented records shaped like the API's (use the shape in the spec's sample: `metadata.creators[].person_or_org`, `affiliations[].name/id`, `role.title.en`, `resource_type.title.en`, `rights[].title.en`, `identifiers[].scheme`, `pids.doi.identifier`, `custom_fields["journal:journal"]`, `access`, `files.entries`):
  - fields come in a fixed reading order starting Title, Record type, Creators, Contributors, Publication date, Publisher, Description;
  - a creator reads `"Wang, Hongyi — Author — Bucknell University"`, one value per creator, and an ORCID or ROR identifier gives the value a `url`;
  - identifiers read `"url: https://…"` with `url` set for links and DOIs (`https://doi.org/<doi>`); the `import-recid` is a field of its own ("Import id");
  - rights use the English title; journal and imprint give one value per part (`"Volume: 12"`);
  - access says record/files visibility and an active embargo's date;
  - an unknown custom field and an unknown metadata key each appear, labelled from the key, with their value flattened to text;
  - HTML in a description is passed through as text unchanged (the app escapes);
  - files: name, size, mimetype, url, kind; a record whose files are restricted and whose entries are absent gives `files == []` and a `files_note` saying the files are restricted and need a login on the server; `files.enabled` false gives a note that the record has no files;
  - a record with no title, no creators, no files table at all: no error.
- [ ] Red, implement, green, commit (`feat(testing): describe an imported record in readable fields`).

### Task 4: sampling

**Files:** fill `testing/sampling.py`; Test `tests/test_testing_sampling.py`.

- [ ] Tests first: with `percent=0` every stratum gives `min(per_kind, size)` items; with `per_kind=3, percent=10` a stratum of 1,030 gives 103, one of 136 gives 14, one of 20 gives 3, one of 2 gives 2; the draw at `percent=20` contains every item of the draw at `percent=10`, and `per_kind=5` contains `per_kind=3`; the same input shuffled gives the same result; a different seed gives a different draw from a large stratum; adding items to stratum X leaves the draw from stratum Y unchanged; the result is sorted by stratum then order; `per_kind=0` gives nothing.
- [ ] Red, implement, green, commit (`feat(testing): draw a repeatable sample of every kind`).

## Track B: server, folder, data file, command

### Task 5: reading a collection from the server

**Files:** fill `testing/server.py`; Modify `tests/fake_kcworks.py`; Test `tests/test_testing_server.py`.

**Produces:** `collection_records(api_url, slug, api_key=None, session=None) -> CollectionRecords`, `ServerReadFailed`.

- [ ] Teach `FakeKCWorks._search` that a request without `q` lists every record of the collection, `page`/`size` at a time, newest first, with `hits.total` and a `links.next` while more remain; add knobs for "restricted records only show with the key" if none fits. Existing tests must still pass.
- [ ] Tests first: 250 records come back once each across pages; with a key the `Authorization` header is sent and `with_key` is true; `search_refuses_key` → read again without, `with_key` false; no key → `with_key` false; HTTP 500, a connection error, and pages that never reach the reported total each raise `ServerReadFailed` whose message does not contain the key; an unknown slug raises it too; no request is anything but GET (`fake.writes == []`).
- [ ] Red, implement, green, commit (`feat(testing): read every record of a collection from the server`).

### Task 6: the folder

**Files:** fill `testing/scaffold.py`; Test `tests/test_testing_scaffold.py`.

**Consumes:** the template directory (Track C fills it; tests here use a small template of their own by pointing `template_dir` at a `tmp_path` directory through a parameter or monkeypatch). **Produces:** `check_target`, `write_app`, `MARKER`, `DATA_FILE`, `ScaffoldError`.

- [ ] Tests first: a missing or empty target passes `check_target`; a non-empty one without the marker raises `ScaffoldError` and is unchanged; one with the marker passes. `write_app` copies every template file including dotfiles and sub-directories, skips `__pycache__`, replaces `__NAME__` in text files, writes the marker as JSON holding `details`, creates `data/`, and returns `<dir>/data/testing.sqlite3`. Run a second time over a folder that has gained `.git/config`, `.env` and a stale file from the first copy (listed in the marker's file list): `.git/config` and `.env` survive, the stale file is gone, changed template files are replaced.
- [ ] Red, implement, green, commit (`feat(testing): copy the base app into a folder of its own`).

### Task 7: the data file

**Files:** fill `testing/snapshot.py`; Test `tests/test_testing_snapshot.py`.

**Consumes:** `KeptRow`, `WorkbookRows`, `explain_row`, `describe_record`, `label_for`, `resource_type_label`, `column_letter` (Track A; if any still raises `NotImplementedError`, do Tasks 5, 6 and the CLI shell of Task 8 first, then wait for Track A's tests to pass). `recordcheck/schema.sql`.

- [ ] Tests first for `match`: rows pair with the record carrying their id under scheme `import-recid` (a record carrying the same value under another scheme is not a match); of two records with one id the later `updated` wins; a row with no record and a record with no row become `Unmatched` of the right kind with row number / server id and title; a blank id and a repeated id do not crash (Review Focus 1).
- [ ] Tests first for `write_snapshot`: the file has the schema's tables; `meta` rows equal the dict; `collections` rows carry the counts (`rows_read`, `rows_kept`, `server_records`, `matched`, `sampled`) and the parent has zeros and its `parent_slug` relations are right; each sampled pair gives a `records` row with `key == "<slug>:<source_id>"`, series, resource type and label, title, workbook file name, sheet, row number, server id and url, and ascending `position` in (series, resource type, source id) order; `source_json` lists only filled cells, in column order, with letters, `targets` as `{pointer, label}` and `role`; `imported_json` fields each carry `columns` (the columns whose feeds include that field's pointer); `fingerprint` is the first 16 hex digits of the SHA-256 of `source_json + imported_json`, equal for two writes of the same input and different when a cell or a field changes; with `withhold=("author*_email",)` a filled `author1_email` cell is listed with `"withheld": true` and `"value": ""` and its text is nowhere in the file; writing over an existing file replaces it.
- [ ] Red, implement, green, commit (`feat(testing): write the data file of sampled records`).

### Task 8: the run and the command

**Files:** fill `testing/create.py`; Modify `src/bepress_importer/cli.py`, `.gitignore` (add `test-framework*/`), `README.md` (a "Checking an import" section after the manifest section); Test `tests/test_testing_create.py`, `tests/test_cli_create_testing.py`; `tests/test_cli_help.py` if it lists commands.

**Produces:** `create_testing(...) -> CreateReport`; command `create-testing MANIFEST_FILE --app-directory DIR [--per-kind N] [--percent P] [--seed TEXT] [--only SLUG]... [--withhold PATTERN]... [--api-url] [--api-key-env] [--api-key-file]`. `--withhold` is passed through to `write_snapshot`.

- [ ] Tests first, end to end with `FakeKCWorks` on a session (as `tests/test_cli_import.py` mounts it), the csv fixtures and a manifest in `tmp_path`: after `import` has put records on the fake server (or records placed there directly), `create-testing` writes a folder whose data file has one `collections` row per manifest collection, the expected number of records per (collection, series, type) for the `--per-kind` and `--percent` given (defaults 3 and 10), row numbers that match the csv, and the title `"<Name> import check"`; running it twice gives the same record keys; `--per-kind 1` and `--seed other` change the sample; `--only` limits the collections read (others have zero counts); a non-empty target without the marker exits non-zero, names the reason, writes nothing and sends no request; a manifest problem or missing workbook is reported with "Nothing was contacted or written."; a server failure for one collection exits non-zero and leaves no folder; with a key the server refuses for search, the run succeeds and the output says restricted records and files may be missing; the key never appears in the output; the closing summary names rows, records, matched, sampled and unmatched counts and the next steps.
- [ ] The command resolves the server and the key exactly as `import --dry-run` does (factor the shared part of `import_command` out rather than copying it), then calls `create_testing`.
- [ ] Red, implement, green, commit (`feat(cli): add create-testing`, `docs(readme): describe checking an import`).

## Track C: the app

### Task 9: reading the data and keeping sign-offs

**Files:** Create `testing_template/recordcheck/{__init__.py,data.py,signoffs.py}`; Test `tests/test_testing_app_store.py`; a helper in `tests/` that builds a data file from `schema.sql` with invented records.

**Produces (internal to the app, names are this track's to choose):** reading meta, collections, records (with parsed JSON), neighbours (previous, next, next unchecked) and unmatched from the data file opened read-only; appending a sign-off (`checked`, `problem` with a note, `withdrawn`), the current sign-offs of a record (latest row per initials, withdrawn ones gone), a record's status (`problem` > `checked` > `todo`), progress counts overall, per collection and per tester, the problem list, and all rows for CSV. The sign-offs file and its directory are created on first use; WAL mode; safe from several threads.

- [ ] Stubs, failing tests (a sign-off stores the record's fingerprint; one whose fingerprint is not the record's current one is returned as out of date and counts for nothing in status, progress or the problem list; including Review Focus 4: two testers on one record, a change of mind, a withdrawal, sign-offs for a key not in the data file are ignored in every count; initials are normalised to upper case and anything not 1–6 letters or digits is rejected; a problem without a note is rejected), implement, pass, commit (`feat(testing-app): read the data file and keep sign-offs`).

### Task 10: pages, password, sign-off

**Files:** Create `recordcheck/{app.py,auth.py}`, `recordcheck/templates/*.html`, `recordcheck/static/*`; Test `tests/test_testing_app_pages.py`.

**Produces:** `create_app(data_path=None, signoffs_path=None, password=None, username=None) -> Flask`, each argument falling back to `TESTING_DATA` (default `data/testing.sqlite3`), `TESTING_SIGNOFFS` (default `/data/signoffs.sqlite3`), `TESTING_PASSWORD`, `TESTING_USERNAME`. Routes: `/`, `/c/<slug>`, `/r/<id>`, `/problems`, `/export.csv`, `/coverage`, `/healthz`, `POST /initials`, `POST /r/<id>/signoff`.

- [ ] Stubs, failing tests with Flask's test client: no password configured → 503 naming `TESTING_PASSWORD` on every page but `/healthz` (200); wrong or missing credentials → 401 with a `WWW-Authenticate: Basic` header; right password with any user name → 200; with `TESTING_USERNAME` set the user name must match. The overview shows the title from `meta` and each collection with its counts; the collection page lists its records and the status filter narrows them; the record page shows workbook, sheet and row number, every source cell's letter, column and value, where each went or "not imported" (a withheld cell says "withheld" in place of a value), out-of-date sign-offs marked as made on an earlier version, every imported field's label, values and source columns, files with links, the files note, and a link to `server_url`; a cell value `<b>x</b>` arrives escaped; URLs in cell values are links; posting initials sets the cookie and later pages greet them; posting `checked` records it and the page then shows the initials and a tick; `problem` without a note is refused with a message; `problem` with a note shows on `/problems`; withdrawing removes it; signing without initials asks for them; `/export.csv` has a header row and one line per sign-off action; `/coverage` lists unmatched rows and records; an unknown record id is 404.
- [ ] Implement, pass, commit (`feat(testing-app): pages, password and sign-off`).

### Task 11: how it looks

**Files:** `recordcheck/templates/*`, `recordcheck/static/*`.

- [ ] Use the frontend-design skill. Readable by someone who has never seen the tool; side by side on a desktop, stacked on a phone; no horizontal page scroll at 375 px; long values wrap; pointing at or focusing a source column highlights the fields it fed and the reverse (progressive enhancement: the page is complete without JavaScript); images inline, audio/video players with `preload="none"`; a visible, unmistakable status on every record; print-friendly is not needed. No external assets (fonts, CDNs): everything is served from `static/`.
- [ ] Look at it: run the app on a data file made by the test helper, take screenshots with headless Chromium (`chromium --headless --screenshot=… --window-size=1440,1000` and `390,844`) of the overview, a collection and a record, read them, and fix what is wrong until they are right. Tests stay green. Commit (`feat(testing-app): design the pages`).

### Task 12: container and folder files

**Files:** Create `testing_template/{Dockerfile,docker-compose.yml,pyproject.toml,uv.lock,.env.example,.dockerignore,.gitignore,README.md}`.

- [ ] `pyproject.toml`: project `recordcheck`, `requires-python >=3.12`, dependencies `flask>=3.0`, `gunicorn>=22`; no `[tool.ruff]` table. `uv.lock` made with `uv lock` in that directory. `__NAME__` appears only in `README.md`, `docker-compose.yml` and `.env.example`, never in `pyproject.toml`, `uv.lock` or Python.
- [ ] `Dockerfile`: slim Python base, uv from its official image, `uv sync --frozen --no-dev`, app and `data/` copied, non-root user owning `/data`, `EXPOSE 8000`, gunicorn `recordcheck.app:create_app()` with 1 worker and 8 threads bound to `0.0.0.0:8000`.
- [ ] `docker-compose.yml`: one service built from `.`, `TESTING_PASSWORD: ${TESTING_PASSWORD:?…}`, optional `TESTING_USERNAME`, named volume on `/data`, health check on `/healthz`, restart policy. Confirm from Coolify's documentation how a compose deployment should expose its port and write the file to suit; local running goes in the README.
- [ ] `README.md` (of the generated folder): what this is, that it holds client data and belongs only in a private repository, running locally, deploying on Coolify (repository, compose build pack, `TESTING_PASSWORD`, domain and port, the volume), regenerating, where sign-offs live and how to export them.
- [ ] Verify: copy the template to a scratch directory, put a data file made by the test helper at `data/testing.sqlite3`, `docker compose build` and `up`, `curl` `/healthz` (200), `/` without a password (401) and with it (200), sign a record off, restart the container and see the sign-off still there. Commit (`feat(testing-app): Dockerfile, compose file and README for the generated folder`).

## After the tracks

- [ ] Fresh reviewers read the generator and the app against the spec; findings are fixed.
- [ ] Run for real: `uv run --env-file=.env bepress-importer create-testing --app-directory=test-framework-bucknell manifests/bucknell.toml`; check the counts against the import report (4,388 records; 3,055 / 136 / 167 / 1,030), open several records of each sub-collection and compare by hand with the workbook rows; build and run the container; screenshots at desktop and phone width.
