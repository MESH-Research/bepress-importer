# Keeping the link to a work whose file cannot be brought in Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A record keeps, as a `url` identifier, the download or media link whose file could not be brought in.

**Architecture:** The Bucknell profile gives every group the `download_url` field two groups already have. The conversion keeps a dead media link as it keeps one that could not be reached.

**Tech Stack:** Python 3.12, pytest, ruff, uv.

**Spec:** `docs/superpowers/specs/2026-12-15-keep-links-to-works-without-files-design.md`

## Global Constraints

- Identifier shape: `{"identifier": <link>, "scheme": "url"}` in `metadata.identifiers`, never twice on one record.
- `download_url` is kept only `when = { column = "has_fulltext", values = ["FALSE"] }`, with `args = { scheme = "url", doi_references = true, find_url = true, unescape = true, unproxy = ["ezproxy.bucknell.edu"] }`.
- A media cell that holds no link is still left out.
- Red/green; tests assert on converted records, value changes and issues, not on calls.
- `uv run ruff check` and `uv run pytest -q` before each commit. Conventional commits, no attribution lines.

## Review Focus

- A group whose rows carry both `pub_link` and `download_url` with the same address: one identifier. (Task 1)
- A row with a file in Digital Commons: its own download address is not kept, in any group. (Task 1)
- A dead media link the record already has from another column: not repeated. (Task 2)
- A media cache written before this change holds `gone` answers: they are read as before and now kept. (Task 2)

---

### Task 1: Every group keeps the link to a work with no file

**Files:**
- Modify: `profiles/inventory-bucknell.toml`
- Test: `tests/test_inventory_profile.py` (`TestTheLinkToAWorkKeptElsewhere`)

- [ ] **Step 1:** Widen `GROUPS_THAT_KEEP_THE_OUTSIDE_LINK` to one series of every group: `fac_journ`, `masters_theses`, `honors_theses`, `books`, `bucknell-press`, `bucknell_digital_scholarship`, `dssrf`, `bucknell-occupied`, `fac_books`, `fac_conf`, `fac_coll`, `fac_pubs`, `bipp-faculty-scholarship`.
- [ ] **Step 2:** Run `uv run pytest tests/test_inventory_profile.py -q -k TestTheLinkToAWorkKeptElsewhere`. Expected: the eleven new groups fail on the link not being kept.
- [ ] **Step 3:** Give each of the eleven groups the `download_url` field; correct the profile's comments that say two groups keep it.
- [ ] **Step 4:** Run the file's tests and `uv run ruff check`. Expected: pass.
- [ ] **Step 5:** Commit `fix(bucknell): every group keeps the link to a work with no file`.

### Task 2: A dead media link is kept

**Files:**
- Modify: `src/bepress_importer/convert.py` (`_apply_media`, `_MEDIA_REASONS`), `src/bepress_importer/conversion.py`, `src/bepress_importer/conversion_log.py`, `src/bepress_importer/media.py` (comment), `src/bepress_importer/cli.py` (help text), `README.md`, `profiles/inventory-bucknell.toml` (the `[media]` comment)
- Test: `tests/test_convert_media.py`

- [ ] **Step 1:** Tests: a `GONE` link is in the record's links; its value change is `transformed` with the identifier as result and the answer (404) in the reason; one issue names the link and the answer; a link the record already has is not repeated; a cell that is no link is still dropped.
- [ ] **Step 2:** Run `uv run pytest tests/test_convert_media.py -q`. Expected: the new tests fail (no link kept).
- [ ] **Step 3:** Implement; update the wording wherever a dead link is said to be left out.
- [ ] **Step 4:** `uv run pytest -q` and `uv run ruff check`. Expected: pass.
- [ ] **Step 5:** Commit `fix(media): a dead media link is kept as a link to the work`.
