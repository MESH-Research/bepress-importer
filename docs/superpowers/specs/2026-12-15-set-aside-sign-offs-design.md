# Setting aside another tester's sign-off

Date: 2026-12-15

## Intent

In the checking app a tester's sign-off on a record ends only when that
tester signs again or withdraws. One standing problem outweighs every
check, so a record stays red until the person who reported the problem
comes back, even after the problem has been put right and somebody else
has checked the record.

Any tester is to be able to set aside another tester's sign-off. IS
reports a problem; MPE puts it right, marks the record as checked and
marks IS's problem as resolved; the record is green.

## Goals

- On a record's page, each standing sign-off of another tester has a
  button: "Mark as resolved" on a problem, "Remove" on a check.
- The action is recorded with the initials of whoever did it, the time
  and a note (optional).
- A sign-off that has been set aside decides nothing: it is not in the
  record's status, the progress counts, the testers' counts or the list
  of problems. It stays on the record's page, shown as resolved or
  removed, by whom and when.
- It stays set aside when the record's data changes. A check made on the
  earlier version is cancelled by the change as it is today, so the
  record is "check again" (decided 2026-12-15: yellow, not red).
- The tester whose sign-off was set aside can sign the record again; that
  is a new sign-off and counts as any other.
- The export has, for each action, who set it aside, when and with what
  note.
- A sign-offs file already in use gains what it needs the first time the
  new app opens it. Nothing in it is changed.

## Non-goals

- Undoing a setting aside. The tester concerned signs again.
- Setting aside one's own sign-off: "Withdraw my sign-off" does that.
- Accounts or permissions. Anyone let into the app can do this, as
  anyone can sign under any initials.

## Anti-goals

- Losing who reported what. The problem and its note stay in the file
  and in the export.
- A resolved problem that comes back by itself when the data changes.

## Constraints

- The sign-offs file is on the deployed container's volume and is
  append-only. Its `signoffs` table allows three statuses by a CHECK
  that SQLite cannot alter in place.
- The app is copied into a folder by `create-testing`; the list of its
  files is fixed in the folder's marker.

## Approaches

1. **A second table, `set_aside`, one row per action** (chosen). Each row
   names the sign-off it sets aside by id. `CREATE TABLE IF NOT EXISTS`
   adds it to a file already in use. Both tables stay append-only, and a
   later sign-off by the same tester is a new row with a new id, so it is
   not set aside.
2. A fourth status in `signoffs` ("resolved"). The file in use refuses it
   under its CHECK, so the table would have to be rebuilt on the volume:
   a migration of the one file that must not be lost.
3. Signing as the other tester ("withdrawn" under their initials). No
   change to the file, but the record would say IS withdrew what MPE
   resolved.

## The design

- `signoffs.sql`: `set_aside (id, signoff_id, initials, note,
  created_at)`.
- `Signoffs.set_aside(record, signoff_id, initials, note)` appends a row.
  It refuses a sign-off that is not standing on that record, one already
  set aside, and the tester's own.
- `Signoff` carries `aside` (who, note, when) or None. `SignoffView`
  leaves a sign-off with one out of `status`, `changed`, `problems`,
  `testers` and `counts`; `current` still returns it.
- `POST /r/<id>/set-aside`, sent from the record's sign-off form (so the
  initials field and the note are the form's own), with the record's key
  and fingerprint as a sign-off sends them. A page made from an earlier
  data file gets the same answer a sign-off gets.
- Export: three more columns, `set_aside_by`, `set_aside_at`,
  `set_aside_note`.

## Left to the builder

The wording on the page, the look of a sign-off that has been set aside,
and the tests' names.
