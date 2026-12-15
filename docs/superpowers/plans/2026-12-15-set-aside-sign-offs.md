# Setting aside another tester's sign-off Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Any tester can mark another tester's problem as resolved, or remove another tester's check, and a sign-off set aside that way decides nothing.

**Architecture:** The sign-offs file gains a second append-only table, `set_aside`, whose rows name a sign-off by id. `SignoffView` reads both and leaves a sign-off that has such a row out of everything that decides a status. The record page sends the action from its sign-off form to a route of its own.

**Tech Stack:** Python 3.12, Flask, SQLite, pytest, ruff, uv.

**Spec:** `docs/superpowers/specs/2026-12-15-set-aside-sign-offs-design.md`

## Global Constraints

- All of the app is under `src/bepress_importer/testing_template/recordcheck/`. No file is added to it: the folder marker lists its files.
- `signoffs` is not altered. Nothing in either table is updated or deleted.
- Table: `set_aside (id INTEGER PRIMARY KEY AUTOINCREMENT, signoff_id INTEGER NOT NULL, initials TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)`, made with `CREATE TABLE IF NOT EXISTS`.
- A sign-off that has been set aside stays so when the record changes.
- Export columns added at the end, in this order: `set_aside_by`, `set_aside_at`, `set_aside_note`.
- Pages are tested by their markup's attributes, not their wording: `data-set-aside="<signoff id>"` on a button, `data-aside="<initials>"` on a sign-off that has been set aside.
- Red/green: every test is run and seen to fail for the right reason before the code is written. New functions start as stubs raising `NotImplementedError`.
- Tests assert on returned values and written data, never on calls or log text.
- `uv run ruff check` and `uv run pytest -q` before each commit. Conventional commits, no attribution lines.

## Review Focus

- A sign-offs file made by the app as it was (no `set_aside` table): opened by the new app, its sign-offs read as before and one of them can be set aside. (Task 1)
- The same sign-off set aside twice (two testers, or a double press): the second is refused and one row is kept. (Task 1)
- A sign-off that is not standing on the record named: another record's, one its tester has replaced or withdrawn, an id that does not exist. Refused, nothing recorded. (Task 1; Task 2 for an id that is not a number)
- The page was made from an earlier data file: the answer a sign-off gets (409, the "changed" page), nothing recorded. (Task 2)
- No initials yet on this device: the action asks for them and records nothing; initials typed with it are used and remembered. (Task 2)
- A note that a spreadsheet would run as a formula: written inert in `set_aside_note`. (Task 2)

---

### Task 1: The sign-offs file and what it decides

**Files:**
- Modify: `src/bepress_importer/testing_template/recordcheck/signoffs.sql`
- Modify: `src/bepress_importer/testing_template/recordcheck/signoffs.py`
- Test: `tests/test_testing_app_store.py`

**Interfaces:**
- Produces:
  - `Aside(initials: str, note: str, created_at: str)`, frozen dataclass.
  - `Signoff.aside: Aside | None = None` (last field, after `in_date`).
  - `Signoffs.set_aside(record, signoff_id: int, initials: str, note: str = "") -> Aside`. Raises `SignoffError` when the sign-off is not standing on `record` (not that record's, replaced, withdrawn, unknown), when it is already set aside, and when it is the tester's own; `SignoffsUnavailable` as `add` does.
  - `SignoffView.__init__(records, rows, asides=())`, `asides` being rows `(signoff_id, initials, note, created_at)` oldest first; the first for a sign-off is the one that holds.
  - `SignoffView.current` still returns a sign-off that has been set aside. `status`, `statuses`, `progress`, `changed`, `problems`, `testers` and `counts` leave it out.

- [ ] **Step 1: Stub.** Add the table to `signoffs.sql`, `Aside`, `Signoff.aside`, the `asides` parameter (unused) and `Signoffs.set_aside` raising `NotImplementedError`.

- [ ] **Step 2: Write the failing tests** in a new section "setting aside another tester's sign-off", with `record = by_key(data)[fixtures.RICH_KEY]` and `problem = store.add(record, "IS", "problem", "wrong date")`:

  - `test_a_resolved_problem_no_longer_outweighs_a_check`: MPE checks, `store.set_aside(record, problem.id, "MPE", "date corrected")` → `status == "checked"`, `problems() == []`, `progress() == Progress(total=7, checked=1, problem=0, todo=6)`, testers `[("MPE", 1, 0)]`.
  - `test_a_sign_off_set_aside_is_still_shown_with_who_did_it`: `current(record.key)` has IS's problem with `aside.initials == "MPE"`, `aside.note == "date corrected"`, `aside.created_at` a UTC ISO time.
  - `test_a_record_whose_only_sign_off_is_set_aside_is_to_do`: no check → `"todo"`.
  - `test_anothers_check_can_be_removed`: IS checked, MPE sets aside → `"todo"`, IS not in `testers()`.
  - `test_it_stays_set_aside_when_the_record_changes`: record `f"{FACULTY}:7002"`, IS problem, MPE checked, set aside; view of `changed_data(tmp_path, "7002")` → `"recheck"`, `problems() == []`.
  - `test_a_record_whose_only_out_of_date_sign_off_is_set_aside_is_not_marked_changed`: `changed(key) is False`.
  - `test_the_tester_can_sign_again_and_that_counts`: after set aside, `store.add(record, "IS", "problem", "still wrong")` → `"problem"`, the new sign-off's `aside is None`.
  - `test_a_sign_off_is_set_aside_once`: second call raises `SignoffError`; `set_aside` has one row.
  - `test_only_a_standing_sign_off_of_that_record_can_be_set_aside` (parametrized: another record's id, one replaced, one withdrawn, `9999`): `SignoffError`, no row.
  - `test_a_testers_own_sign_off_is_not_set_aside`: `set_aside(record, problem.id, "is")` raises `SignoffError`.
  - `test_bad_initials_are_refused_when_setting_aside`.
  - `test_a_sign_offs_file_from_before_gains_the_table`: make the file with the old `signoffs` table and one problem row by `sqlite3` directly; `Signoffs(path).view(...)` reads it, `set_aside` works.
  - `test_nothing_is_changed_by_setting_aside`: the `signoffs` rows are byte-for-byte what they were.
  - `test_the_export_rows_carry_who_set_them_aside`: `rows()` gives the problem with its `aside`, the other actions with None.

- [ ] **Step 3: Run** `uv run pytest tests/test_testing_app_store.py -q`. Expected: the new tests fail (`NotImplementedError`, or a status of `"problem"`), the rest pass.

- [ ] **Step 4: Implement.** `set_aside` reads the standing sign-offs through `view([record])` and inserts inside one `BEGIN IMMEDIATE` transaction that first looks for an existing row for the sign-off, so two testers pressing at once leave one row. `view` reads both tables.

- [ ] **Step 5: Run** `uv run pytest tests/test_testing_app_store.py -q` and `uv run ruff check`. Expected: all pass.

- [ ] **Step 6: Commit** `feat(testing-app): a sign-off can be set aside by another tester`.

### Task 2: The record page, the route and the export

**Files:**
- Modify: `src/bepress_importer/testing_template/recordcheck/app.py`
- Modify: `src/bepress_importer/testing_template/recordcheck/templates/record.html`
- Modify: `src/bepress_importer/testing_template/recordcheck/static/app.css`
- Modify: `src/bepress_importer/testing_template/README.md`, `README.md` ("What a tester sees", "Regenerating")
- Test: `tests/test_testing_app_pages.py`

**Interfaces:**
- Consumes: `Signoffs.set_aside`, `Signoff.aside` (Task 1).
- Produces:
  - `POST /r/<int:record_id>/set-aside` with form fields `key`, `fingerprint`, `signoff` (the id), `note`, and `initials` when the device has none. Answers as `/signoff` does: 303 to the record's `#signoffs`; 409 and the "changed" page when `key` or `fingerprint` is not the record's; 400 and the record's page with the reason when refused; 404 for no record and no key.
  - The sign-off form has `id="signoff-form"`. Each standing sign-off of another tester that is not set aside has a `<button form="signoff-form" formaction="/r/<id>/set-aside" name="signoff" value="<signoff id>" data-set-aside="<signoff id>">`. A sign-off that has been set aside has `data-aside="<initials>"` on its `<li>` and no button.
  - `EXPORT_COLUMNS` ends with `set_aside_by`, `set_aside_at`, `set_aside_note`; `counts` is "no" for a sign-off that has been set aside.
  - `here()` gives the record's page for the new endpoint as for `signoff`.

- [ ] **Step 1: Stub** the route (raising `NotImplementedError`) and add the three export columns as empty cells.

- [ ] **Step 2: Write the failing tests**, signing through the client as the existing tests do:

  - `test_another_testers_problem_can_be_marked_resolved`: IS reports, MPE checks and posts the button's form → record page `data-status="checked"`, `/problems` lists nothing, IS's `<li>` has `data-aside="MPE"`.
  - `test_another_testers_check_can_be_removed` → `data-status="todo"`.
  - `test_the_button_is_on_other_testers_standing_sign_offs_only`: as MPE, a button for IS's, none for MPE's own, none once set aside.
  - `test_the_note_typed_goes_with_the_resolution`: shown on the page and in `set_aside_note`.
  - `test_setting_aside_without_initials_asks_for_them_and_records_nothing` (400) and `test_initials_typed_with_it_are_used_and_remembered` (cookie set).
  - `test_setting_aside_from_a_page_of_an_earlier_data_file_records_nothing` (409).
  - `test_a_sign_off_that_cannot_be_set_aside_is_refused_and_says_so` (parametrized: own, already set aside, `signoff=abc`, `signoff=9999`): 400, an element with `role="alert"`, nothing recorded.
  - `test_the_export_says_who_set_a_sign_off_aside_and_that_it_does_not_count`.
  - `test_a_resolution_note_is_never_read_as_a_formula` (`=1+1` → `'=1+1`).
  - `test_a_record_that_changes_after_a_problem_was_resolved_is_to_be_checked_again`: `data-status="recheck"`.

- [ ] **Step 3: Run** `uv run pytest tests/test_testing_app_pages.py -q`. Expected: the new tests fail, the rest pass.

- [ ] **Step 4: Implement** the route, the buttons and the shown state; style the set-aside entry as the cancelled check is styled (muted, its status mark struck through) and the button as `.button-quiet`, small. Check the page at desktop and phone widths.

- [ ] **Step 5: Document** in both READMEs: what the buttons do, that the action is kept in the file and the export, and that it holds through a change of the record.

- [ ] **Step 6: Run** `uv run pytest -q` and `uv run ruff check`. Expected: all pass.

- [ ] **Step 7: Commit** `feat(testing-app): mark another tester's problem as resolved, or remove their check`.
