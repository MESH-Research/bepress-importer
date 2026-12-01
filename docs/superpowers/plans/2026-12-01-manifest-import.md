# Manifest-driven Import Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `bepress-importer import MANIFEST` makes the missing collections on the server the manifest names, converts every workbook, uploads every converted file into its collection, and reports every record that did not get in.

**Architecture:** The bodies of the `convert` and `upload-client` commands move into stage functions (`conversion.run_conversion`, `upload_run.upload_file`) that the commands and the manifest run both call. `manifest.py` reads the TOML, `kc_collections.py` talks to the communities REST API, `pipeline.py` runs the three stages with one failure never stopping the rest, and writes the run log, `failures.csv` and `summary.json`. `layout.py` is the one place that says where logs, payloads and receipts live.

**Tech Stack:** Python 3.12 (`tomllib`), click, requests, kcworks-import-client, pytest, ruff, uv. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-01-manifest-import-design.md`

## Global Constraints

- Strict red/green TDD: stub the function (`raise NotImplementedError`), write the test, see it fail on behaviour, then implement. Tests assert return values, files written and what is left on the fake server; never call counts or log wording.
- No test touches the network or S3: a fake KC Works is mounted on the session as a transport adapter (as in `tests/test_hard_delete.py`), S3 is `monkeypatch`ed (`tests/test_cli_upload_files.py`).
- A dry run sends no request other than `GET`.
- The API key is never written to a log, a report or the manifest.
- The root of a conversion directory holds record JSON files only: `logs/`, `payloads/`, `receipts/` hold the rest.
- Manifest defaults equal the commands' defaults, except `upload.batch = 100`.
- `uv run` for everything; `uv run ruff check` clean before each commit; conventional commit messages with no attribution lines.
- Never commit client data (`Data/`, `converted/`).

## Review Focus

1. A sub-collection that exists on the server under a *different* parent: nothing is changed, it is reported failed, and nothing is uploaded into it. → Task 3.
2. A parent that cannot be created: every collection below it is reported failed and none is uploaded to, while sibling trees carry on. → Tasks 3 and 6.
3. A batch rejected under `all_or_none` because of one bad record: every record of the batch is listed as not imported, the bad one with its own errors, the others with the batch's answer. → Task 5.
4. A stale JSON file in the output directory from an earlier run: not uploaded. → Task 6.
5. A manifest with a mistyped key, a duplicate slug or a missing workbook: refused with every problem named, before the server is contacted or a file written. → Tasks 2 and 7.

---

### Task 1: One layout for logs, payloads and receipts

**Files:**
- Create: `src/bepress_importer/layout.py`
- Modify: `src/bepress_importer/cli.py` (`convert`, `_finish_upload`), `src/bepress_importer/debug.py` (`show_replay`), `src/bepress_importer/upload_client.py` (batch payload path)
- Test: `tests/test_layout.py`, and the existing tests that name the old paths

**Interfaces:**
- Produces: `logs_dir(output_dir) -> Path` (`<output_dir>/logs`); `payload_path(metadata_file, batch: int | None = None, width: int = 2) -> Path` (`<dir>/payloads/<stem>.payload.json`, or `<stem>.batch-07.payload.json`); `receipts_path(metadata_file) -> Path` (`<dir>/receipts/<stem>.receipts.json`). None creates a directory; the writer does.

- [ ] **Step 1:** Tests in `tests/test_layout.py` for the three functions, and one CLI test each: after `convert`, `sorted(p.name for p in out.iterdir())` is the record files plus `logs`, and `logs/` holds `conversion-log.json`, `conversion-log.txt`, `report.json`; after `upload-client --debug --batch 1` the payloads are in `payloads/` and the root has no `*.payload.json`; after `upload-client` without `--receipts` the receipts are at `receipts/<stem>.receipts.json`, and a second run keeps the first there, time-stamped.
- [ ] **Step 2:** Run; expect failures on behaviour.
- [ ] **Step 3:** Implement, then move the paths in the existing tests (`report.json`, `conversion-log.*`, `*.payload.json`, default receipts) to the new places.
- [ ] **Step 4:** Full suite passes; ruff clean.
- [ ] **Step 5:** Commit `feat(layout): keep logs, payloads and receipts out of the conversion directory's root`.

### Task 2: The manifest

**Files:**
- Create: `src/bepress_importer/manifest.py`
- Test: `tests/test_manifest.py`

**Interfaces:**
- Produces (all frozen dataclasses):
  - `ConvertSettings(profile: str | None = None, as_of: str | None = None, files_listing: str | None = None, no_files: bool = False, cover_page_pdfs: bool = False, size_limit: str | None = None, sheets: tuple[str, ...] = (), ror_cache: str = "ror-cache.sqlite3", ror_lookup: bool = True)`
  - `UploadSettings(all_or_none: bool = True, notify_record_owners: bool = False, batch: int | None = 100, batch_bytes: str = "1GB", file_cache: str = "file-cache", held_back: str = "held-back-files", debug: bool = False)`
  - `CollectionAccess(visibility: str = "public", member_policy: str = "closed", record_submission_policy: str = "closed", review_policy: str = "closed", members_visibility: str | None = None, files: str | None = None)` with `for_server() -> dict` (the `access` object sent on creation: no `files`, no `members_visibility` when None)
  - `CollectionSpec(name: str, slug: str, parent: str | None, file: str | None, access: CollectionAccess, convert: ConvertSettings, upload: UploadSettings)`; `slug` and `parent` are full slugs
  - `Manifest(name: str, output: str, api_url: str | None, api_key_file: str | None, api_key_env: str | None, collections: tuple[CollectionSpec, ...])`; collections flattened, each parent before its children, in manifest order
  - `ManifestError(Exception)` with `problems: list[str]`; `str()` lists them all
  - `full_slug(slug: str, prefix: str | None) -> str`
  - `load_manifest(path) -> Manifest`
  - `missing_paths(manifest: Manifest) -> list[str]`: one line per workbook, profile, files listing or key file that does not exist (`~` expanded)

- [ ] **Step 1:** Failing tests:
  - the spec's example loads: 2 collections, `bucknell-bisonworks` (parent None) then `bucknell-bu-press` (parent `bucknell-bisonworks`), access `restricted`, `files == "restricted"`, upload `batch == 20` and `all_or_none is False` (own table over top-level over default), convert `as_of == "2026-11-26"`;
  - `full_slug`: `("bu-press", "bucknell")` → `bucknell-bu-press`; `("bucknell", "bucknell")` and `("bucknell-x", "bucknell")` unchanged; `("bucknella", "bucknell")` → `bucknell-bucknella`; prefix None → unchanged;
  - three levels of `subcollection` flatten parents-first;
  - defaults: no `[upload]` gives `batch == 100`, `batch_bytes == "1GB"`; no `size_limit` gives None;
  - each of these raises `ManifestError` whose `problems` name it: unknown key (top level, `[convert]`, a collection, its `access`); missing `name` or `slug`; slug with a space, an upper-case letter, or longer than 100 with the prefix; duplicate full slug; `visibility = "secret"`; `files = "public"`; a collection with `file` and no profile anywhere; `batch = 0`; `batch_bytes = "lots"`; `size_limit = "big"`; a non-boolean `no_files`; no `[[collection]]`; `schema_version` other than 1; a file that is not TOML;
  - two problems in one manifest are both in `problems`;
  - `missing_paths` names an absent workbook and an absent profile and is empty when all exist.
- [ ] **Step 2:** Run; expect failures on behaviour.
- [ ] **Step 3:** Implement with `tomllib`; sizes checked with `record_files.parse_size`.
- [ ] **Step 4:** Suite passes; ruff clean.
- [ ] **Step 5:** Commit `feat(manifest): read an institution's import manifest`.

### Task 3: Collections on the server

**Files:**
- Create: `src/bepress_importer/kc_collections.py`
- Create: `tests/fake_kcworks.py` (the fake server, shared with Tasks 6 and 7)
- Test: `tests/test_kc_collections.py`

**Interfaces:**
- Consumes: `CollectionSpec`, `CollectionAccess.for_server()`.
- Produces:
  - `CollectionOutcome(slug: str, name: str, state: str, id: str | None = None, link: str = "", message: str = "", notes: list[str] = [])`; `state` ∈ `existing`, `created`, `would-create`, `failed`; `link` ∈ `""` (top level), `already-linked`, `linked`, `requested`, `would-link`, `failed`; property `ok` (neither is `failed`)
  - `make_session() -> requests.Session`
  - `ensure_collections(specs, api_url: str, api_key: str | None, dry_run: bool = False, session=None, log=None) -> list[CollectionOutcome]`, one per spec, in order
- `tests/fake_kcworks.py`: `FakeKCWorks(BaseAdapter)` holding `collections: dict[slug, dict]` (id, slug, title, access, children_allow, parent slug, owner), `imported: dict[slug, list[record]]`, `files: dict[slug, dict[name, bytes]]`, `writes: list[(method, path)]`; knobs `auto_accept = True`, `fail_create: set[slug]`, `hidden: set[slug]` (403 on GET), `reject: dict[recid, errors]`, `no_response_for: set[recid]`, `import_status: int | None`. Routes: `GET/PUT /api/communities/<slug|id>`, `POST /api/communities`, `POST /api/communities/<id>/actions/join-request` (404 for a slug, 400 when the parent does not allow children), `POST /api/import/<slug>` (404 for an unknown collection; honours `all_or_none`: 201 all in, 207 some in, 400 none in).

- [ ] **Step 1:** Failing tests (each asserts outcomes and the fake's state):
  - nothing exists: parent and two children are created with their titles and access; parent ends with `children_allow`; children's parent is the parent; states `created`, links `""`, `linked`, `linked`;
  - everything exists and is linked: no write reaches the server; `existing` / `already-linked`;
  - an existing collection's title and access are not changed when the manifest differs, and the outcome has a note;
  - an existing child with no parent is linked;
  - Review Focus 1: an existing child under another parent → `link == "failed"`, server unchanged;
  - `auto_accept = False` → `link == "requested"`, `ok` is True;
  - Review Focus 2: `fail_create` on the parent → parent and both children `failed`; a second top-level tree in the same call is still created;
  - a hidden (403) collection → `failed`, not created;
  - `dry_run=True`: `fake.writes == []`; states `would-create`, links `would-link`; an existing one reads `existing`;
  - `api_key=None` with `dry_run`: requests carry no `Authorization` header and the outcomes are the same;
  - the key is in no `message` or `notes`.
- [ ] **Step 2:** Run; expect failures on behaviour.
- [ ] **Step 3:** Implement. Create: `POST /api/communities` `{"slug", "metadata": {"title"}, "access": access.for_server()}`. Allow children: `PUT /api/communities/<id>` with the fresh `slug`, `metadata`, `access`, `custom_fields` (when present), `"children": {"allow": true}`, header `If-Match: <revision_id>`. Link: `POST /api/communities/<parent id>/actions/join-request` `{"community_id": <child id>}`; `status == "accepted"` → `linked`, else `requested`. 401/403 messages name the scopes `communities:read` and `communities:write`. Timeout 60 s.
- [ ] **Step 4:** Suite passes; ruff clean.
- [ ] **Step 5:** Commit `feat(collections): find, create and link collections on the server`.

### Task 4: Conversion as a stage

**Files:**
- Create: `src/bepress_importer/conversion.py` (the body of `cli.convert` and its helpers `_load_profile_or_fail`, `_ror_resolver`, `_file_options`, `_echo_files` move here)
- Modify: `src/bepress_importer/cli.py` (`convert` calls `run_conversion`; other commands import the helpers they use)
- Test: `tests/test_conversion.py`

**Interfaces:**
- Produces:
  - `ConversionRun(output_dir: Path, written: list[Path], counts: dict[str, int], issues: int, skipped_files: int, held_back: int, attached: int, restricted: int, unmatched_sheets: list[str], log_path: Path, report_path: Path)`; `written` are the record files in the order written; `counts` maps file name → records
  - `run_conversion(input_file, profile_path, output_dir, *, sheets=(), as_of=None, ror_cache="ror-cache.sqlite3", ror_lookup=True, files_listing=None, no_files=False, cover_page_pdfs=False, size_limit=None, restrict_files=False, echo=click.echo) -> ConversionRun`; raises `click.ClickException` for the problems `convert` reports today
- With `restrict_files`, every record gets `access.files = "restricted"` (`access.record` kept, default `public`; other access keys kept) and a `ValueChange` (target `/access/files`, result `restricted`, action `transformed`) unless it already was.

- [ ] **Step 1:** Failing tests: `run_conversion` on `tests/fixtures/journal.csv` with `golden_profile.toml` writes the golden records, returns `written == [out / "fac_journ.json"]`, `counts == {"fac_journ.json": 2}`, and `log_path`/`report_path` under `logs/`; with `restrict_files=True` every record in the file has `access == {"record": "public", "files": "restricted"}`, `restricted == 2`, and `logs/conversion-log.json` has a value change per record with target `/access/files`; without it no record has `access.files == "restricted"`; a profile that matches no sheet raises `click.ClickException`.
- [ ] **Step 2:** Run; expect failures on behaviour.
- [ ] **Step 3:** Implement by moving the code; `convert`'s output and exit codes are unchanged.
- [ ] **Step 4:** Suite passes; ruff clean.
- [ ] **Step 5:** Commit `refactor(convert): make conversion a stage the manifest run can call`.

### Task 5: Upload as a stage, with an outcome for every record

**Files:**
- Create: `src/bepress_importer/upload_run.py`
- Modify: `src/bepress_importer/cli.py` (`upload-client` calls `upload_file`)
- Test: `tests/test_upload_run.py`

**Interfaces:**
- Consumes: `upload_client.upload_batches_via_client`, `upload_collection_via_client`, `split_batches`, `BatchReport`; `layout.receipts_path`.
- Produces:
  - `RecordOutcome(import_recid: str, title: str, state: str, reason: str = "", record_url: str = "")`; `state` ∈ `imported`, `failed`, `not-sent`
  - `record_outcomes(records: list[dict], reports: list[BatchReport], receipts: dict[str, dict]) -> list[RecordOutcome]`, one per record in file order
  - `FileUpload(metadata_file: Path, collection_id: str, records: int, outcomes: list[RecordOutcome], success: bool, message: str, receipts_path: Path | None = None, receipts_backup: Path | None = None, dry_run: bool = False, batches: int = 0, files: int = 0, file_bytes: int = 0, held_back: int = 0, no_response: bool = False, batched: bool = False)`; properties `imported`, `failed`, `not_sent` (counts)
  - `upload_file(metadata_file, collection_id, *, api_url: str, api_key: str | None, all_or_none=True, notify_record_owners=False, batch_size=None, batch_bytes="1GB", file_cache="file-cache", held_back_dir="held-back-files", receipts=None, dry_run=False, reporter=None, echo=click.echo) -> FileUpload`
- Rules for `record_outcomes` (spec, "Stage 3"): batch 201 → `imported`; batch 207 → `imported` when the receipt has a `record_id` and no errors, else `failed`; any other status → `failed`, reason the record's own errors if it has any, else the batch's `outcome`; batch with no response or not sent → `not-sent`, reason the batch's `outcome`.

- [ ] **Step 1:** Failing tests: `record_outcomes` for each rule above, including Review Focus 3 (a 400 batch of three with one receipt carrying errors: three `failed`, the bad one's reason holds its error, the others' the batch's answer) and a record with no `import-recid` (reported by position, `import_recid == ""`); `upload_file` against the fake server: all imported → `success`, receipts written under `receipts/`; one rejected record with `all_or_none=False` → `imported == n-1`, `failed == 1`; a batch with no response → those records `not-sent`; `dry_run=True` → nothing reaches the server, `batches`, `files`, `file_bytes`, `held_back` are filled and no receipts file is written.
- [ ] **Step 2:** Run; expect failures on behaviour.
- [ ] **Step 3:** Implement; the `upload-client` command prints what it prints today and keeps its exit codes.
- [ ] **Step 4:** Suite passes; ruff clean.
- [ ] **Step 5:** Commit `refactor(upload-client): make the upload a stage that reports every record`.

### Task 6: The manifest run

**Files:**
- Create: `src/bepress_importer/pipeline.py`
- Test: `tests/test_pipeline.py`

**Interfaces:**
- Consumes: `Manifest`, `ensure_collections`, `run_conversion`, `upload_file`, `layout.logs_dir`.
- Produces:
  - `StepFailure(collection: str, file: str, state: str, reason: str)`; `state` ∈ `collection-failed`, `conversion-failed`, `upload-failed`
  - `CollectionReport(spec, outcome: CollectionOutcome | None, conversion: ConversionRun | None = None, uploads: list[FileUpload] = [], stale: list[str] = [])`
  - `RunReport(collections: list[CollectionReport], failures: list[StepFailure], dry_run: bool, log_path: Path, failures_path: Path, summary_path: Path)`; property `success`
  - `run_manifest(manifest: Manifest, *, api_url: str, api_key: str | None, dry_run: bool = False, only: tuple[str, ...] = (), echo=click.echo, stamp: str | None = None) -> RunReport`
- Files: `<output>/logs/import-<stamp>[-dry-run].log`, `.failures.csv` (columns `collection`, `file`, `import_recid`, `title`, `state`, `reason`; always written, header only when nothing failed), `.summary.json` (`dry_run`, `success`, and per collection: `slug`, `name`, `state`, `link`, `converted`, `imported`, `failed`, `not_sent`, `issues`, `files`: per file the same counts).

- [ ] **Step 1:** Failing tests, each over a manifest of a parent and two children built on `tests/fixtures/journal.csv` and `mini.xlsx`:
  - a full run: the three collections exist on the fake and are linked; each child's records are in `fake.imported[child slug]` and nowhere else; each child directory's root holds only its record files and the `logs`, `payloads`/`receipts` directories; `report.success`; `failures.csv` has only its header; `summary.json` counts match;
  - `dry_run=True`: `fake.writes == []`, converted files exist, `summary.json` says `dry_run`, each upload has `dry_run` and no receipts;
  - a rejected record: its row is in `failures.csv` with state `failed` and its recid; `success` is False; the other records are imported;
  - a conversion that raises (profile matching no sheet): a `conversion-failed` row, nothing uploaded for it, the sibling collection still imported, and the log file contains a traceback or the error's message;
  - Review Focus 2: the parent cannot be created → nothing in `fake.imported`, a `collection-failed` row for each;
  - Review Focus 4: a `stale.json` array in a child's output root is not in `fake.imported` and is in `CollectionReport.stale`;
  - `only=("<child slug>",)`: only that child is converted and uploaded, all three collections are still ensured;
  - `files = "restricted"` on a child: every record the fake received for it has `access.files == "restricted"`;
  - the API key is in no file under `<output>`.
- [ ] **Step 2:** Run; expect failures on behaviour.
- [ ] **Step 3:** Implement. Order: collections, then every conversion, then every upload. Every stage call is wrapped: `Exception` → logged with traceback, a `StepFailure`, and on to the next. A collection whose outcome is not `ok` is neither converted nor uploaded. In a dry run a `would-create` collection is converted and its upload described.
- [ ] **Step 4:** Suite passes; ruff clean.
- [ ] **Step 5:** Commit `feat(import): run a whole import from a manifest`.

### Task 7: The `import` command, an example manifest and the README

**Files:**
- Modify: `src/bepress_importer/cli.py`
- Create: `manifests/bucknell.toml`
- Modify: `README.md`
- Test: `tests/test_cli_import.py`

**Interfaces:**
- `bepress-importer import MANIFEST [--dry-run] [--api-url URL] [--api-key-file FILE] [--api-key-env NAME] [--only SLUG]...`

- [ ] **Step 1:** Failing tests: a run exits 0 and leaves the collections and records on the fake; `--dry-run` exits 0 with no key and no write; a rejected record exits 1; Review Focus 5: a manifest with an unknown key and a missing workbook exits non-zero, names both, and the fake saw no request and no output directory was made; no server URL anywhere exits non-zero naming `[server] url`; `--api-url` overrides the manifest's; the key is read from `api_key_file` in the manifest, from `--api-key-file` over it, and from the env var named by `api_key_env`; no key on a real run exits non-zero before any request; `--only` with a slug not in the manifest exits non-zero.
- [ ] **Step 2:** Run; expect failures on behaviour.
- [ ] **Step 3:** Implement the command; write `manifests/bucknell.toml` for the four Bucknell workbooks (staging URL, BU Press restricted); add a README section "Importing from a manifest" and update the paths of logs, payloads and receipts elsewhere in the README.
- [ ] **Step 4:** Suite passes; ruff clean; `uv run bepress-importer import manifests/bucknell.toml --dry-run` runs against the real workbooks.
- [ ] **Step 5:** Commit `feat(import): add the import command and a Bucknell manifest`, then `docs(import): describe manifest imports`.
