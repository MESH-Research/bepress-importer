# Record id prefix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A profile names a prefix and every record it converts carries `<prefix>:<id>` as its `import-recid`, without the spot-checking app losing a sign-off.

**Architecture:** `Defaults` owns the prefix and the two conversions between a row's id and a record's import id. The converter writes the import id; the spot-checking builder uses it only to pair rows with records and keeps everything it stores on the row's bare id.

**Tech Stack:** Python 3.12, pytest, ruff, uv.

**Spec:** `docs/superpowers/specs/2026-12-11-record-id-prefix-design.md`

## Global Constraints

- The separator is `:`. `11658341` with prefix `bisonworks` is `bisonworks:11658341`.
- A profile with no `record_id.prefix` behaves exactly as before.
- The data file's `records.key` stays `<collection slug>:<row's bare id>`.
- Red/green: every test is run and seen to fail for the right reason before the code is written. New functions start as stubs raising `NotImplementedError`.
- Tests assert on returned values and written data, never on calls or log text.
- `uv run ruff check` and `uv run pytest -q` before each commit. Conventional commits, no attribution lines.

## Review Focus

- A row with a blank id under a prefixed profile: no identifier `bisonworks:`, and the "missing record id" issue as before. (Task 2)
- A prefix written as `bisonworks:` or with a space in it: a profile error naming the setting, not ids with two colons. (Task 1)
- A server record still carrying the bare id when the app is built with a prefixed profile: not paired with the row; listed as a record with no row. (Task 4)
- Ids that are not numbers (`abc-7`) under a prefix: converted and ordered without error, after the numbered ones. (Task 2)
- `show --record bisonworks:1234` and `show --record 1234`: the same row. (Task 3)

---

### Task 1: The profile names a prefix

**Files:**
- Modify: `src/bepress_importer/profiles/__init__.py` (`Defaults`, `_parse_defaults`)
- Test: `tests/test_profiles.py`

**Interfaces:**
- Produces: `Defaults.record_id_prefix: str = ""`; `Defaults.import_id(source_id: str) -> str`; `Defaults.source_id(import_id: str) -> str`.

- [ ] Stub both methods (`raise NotImplementedError`) and the field.
- [ ] Tests, in a `TestRecordIdPrefix` class: a profile with `record_id.prefix = "bisonworks"` gives `import_id("1234") == "bisonworks:1234"` and `source_id("bisonworks:1234") == "1234"`; `import_id("") == ""`; `source_id("1234") == "1234"` (no prefix on it: unchanged); `source_id("other:1234") == "other:1234"`; a profile with no prefix returns both unchanged; `record_id.prefix` of `"bisonworks:"`, `"bison works"`, `""` given explicitly, and `7` each raise `ProfileError` whose text holds `record_id.prefix`.
- [ ] Run: fail on `NotImplementedError` / no error raised.
- [ ] Implement. Run: pass. Lint. Commit `feat(profiles): a profile names the prefix of its records' import ids`.

### Task 2: The converter writes the import id

**Files:**
- Modify: `src/bepress_importer/convert.py` (`_convert_table` id at ~843, `_route_rows` ~575, `_apply_row_filter` ~606, `_sort_key` ~165), `src/bepress_importer/conversion_log.py` (~138)
- Test: `tests/test_convert.py`, `tests/test_conversion_log.py`

**Interfaces:**
- Consumes: `Defaults.import_id`.

- [ ] Tests with a prefixed profile: a converted record's `import-recid` identifier is `bisonworks:<id>`; a row with a blank id has no `import-recid` identifier and one issue holding `missing record id`; an issue raised on a row names `bisonworks:<id>`; a row no block selects is reported under `bisonworks:<id>`; a filter's `excluded_ids` are prefixed; records with ids 10, 9, `abc-7`, 2 are written in the order 2, 9, 10, `abc-7`; the conversion log's `record_id` entry says `"prefix": "bisonworks"` (and has no `prefix` key for a profile without one). Same profile without the prefix: bare ids (already covered; leave).
- [ ] Run: fail because ids are bare / order is by text.
- [ ] Implement: the id used throughout `_convert_table` is `defaults.import_id(cell)`; `_sort_key` orders by the number after the last `:`.
- [ ] Run: pass. Full suite. Lint. Commit `feat(convert): records carry their profile's prefix in the import id`.

### Task 3: `show --record` takes either form

**Files:**
- Modify: `src/bepress_importer/show.py` (`explain_record`)
- Test: `tests/test_show.py`

- [ ] Tests: with a prefixed profile, `explain_record(..., "bisonworks:1", ...)` and `explain_record(..., "1", ...)` return the same record, whose `import-recid` is `bisonworks:1`.
- [ ] Run: the prefixed form fails (None).
- [ ] Implement with `defaults.source_id`. Run: pass. Lint. Commit `feat(show): find a row by its import id, with or without the prefix`.

### Task 4: The spot-checking builder pairs by import id and keeps the bare key

**Files:**
- Modify: `src/bepress_importer/testing/snapshot.py` (`match`, `_fill`)
- Test: `tests/test_testing_snapshot.py`, `tests/test_testing_create.py`

**Interfaces:**
- Consumes: `Defaults.import_id`, `Defaults.source_id`.

- [ ] Tests in `test_testing_snapshot.py`, with `PROFILE` plus `record_id.prefix = "bisonworks"`: a row with id `7` pairs with the record carrying `bisonworks:7`; a record carrying bare `7` is not paired and is listed as a record without a row, the row as a row without a record; the written record's `key` is `inst-works:7` and `source_id` is `7`; its "Import id" field reads `bisonworks:7`; its `fingerprint` equals the fingerprint of the same row and record written with the unprefixed profile and bare id; a record that differs in title as well has a different fingerprint.
- [ ] Test in `test_testing_create.py`: the same workbook built twice, once unprefixed against bare-id records and once prefixed against prefixed records, gives the same set of `records.key`.
- [ ] Run: fail because nothing pairs.
- [ ] Implement: `match` looks up `data.profile.defaults.import_id(row.source_id)`; `_fill` makes the fingerprint from the imported form with the Import id field's text passed through `defaults.source_id`.
- [ ] Run: pass. Full suite. Lint. Commit `feat(create-testing): pair rows with prefixed records and keep sign-offs' keys`.

### Task 5: Bucknell says `bisonworks`; the documents say how

**Files:**
- Modify: `profiles/bucknell.toml`, `profiles/inventory-bucknell.toml`, `src/bepress_importer/cli.py` (`_scaffold_profile`), `README.md`
- Test: `tests/test_bucknell_profile.py`, `tests/test_inventory_profile.py`

- [ ] Tests: each profile's `defaults.record_id_prefix == "bisonworks"`; a row converted with each carries `bisonworks:<id>`.
- [ ] Run: fail (prefix is "").
- [ ] Add `record_id.prefix = "bisonworks"` to both profiles. Run the two files: the new tests pass; existing tests that look records up by bare id now fail. Update those tests' expected ids (the requirement changed), nothing else.
- [ ] README: the profile reference (`record_id.prefix`), the `import-recid` mentions, the held-back folder name, and the spot-checking section (pairing, key stays bare, prefix alone is not a change). Scaffolded profiles get a commented `# record_id.prefix = "CHANGEME"` line.
- [ ] Full suite. Lint. Commit `feat(bucknell): Bucknell's records carry the bisonworks prefix` and `docs: record the import id prefix`.
