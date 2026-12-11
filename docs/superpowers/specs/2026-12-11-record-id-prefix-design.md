# A prefix on every record's import id

Date: 2026-12-11

## Intent

A record's `import-recid` is the bare value of the row's id column
(`11658341`). On a server that holds imports from more than one source, a
bare number says nothing about where it came from and can collide with
another source's numbers. Each profile is to name a prefix, and the id a
record carries becomes `<prefix>:<id>`: `bisonworks:11658341` for Bucknell.

The Bucknell records on staging are to be hard-deleted and imported again
with the new ids. The spot-checking app has sign-offs and comments on the
sampled records, kept on its volume, and they must still belong to their
records afterwards.

## Goals

- A profile states its prefix once: `record_id.prefix = "bisonworks"` under
  `[defaults]`, beside `record_id.column`.
- Every record converted with that profile carries `bisonworks:<id>` as its
  `import-recid`. Everything that reads the id off the record (the upload's
  receipts, the search of the server, the run report, the held-back files'
  folders and index) follows without being told.
- Both Bucknell profiles (`bucknell.toml`, `inventory-bucknell.toml`) say
  `bisonworks`.
- The spot-checking app built after the re-import samples the same rows,
  under the same keys, so every sign-off on the volume attaches to its
  record as before.
- The prefix does not by itself make a record a changed one. A check on a
  record that has changed is "check again", as it already is. (A record
  deleted and imported again has a new id on the server, and that id is in
  its minted DOI and its files' addresses, both of which a tester is shown:
  of the 561 records sampled on 2026-12-07, 466 count as changed for that
  reason alone. That was so before this change and is left as it is.)

## Non-goals

- Migrating records already on a server. They are deleted and imported
  again.
- Changing the sign-offs file, or the app that reads it.
- A prefix per collection or per sheet. One profile, one prefix.

## Anti-goals

- A key in the app's data file that takes the prefix. Sign-offs are stored
  against `<collection slug>:<row's id>`; a key of another shape orphans
  every one of them.
- A rebuilt app with nothing in it because rows no longer find their
  records.

## Approaches

1. **Prefix in the converter only.** The profile gains the prefix and
   `convert` writes it. The app's builder pairs a row with a record by
   comparing the row's bare id with the record's `import-recid`, so nothing
   would pair and the app would be empty. Rejected.
2. **Prefix everywhere, the app's key included.** The builder treats the
   prefixed id as the row's id. Rows pair, but keys become
   `<slug>:bisonworks:<id>` and the sample is drawn on a different text, so
   existing sign-offs are orphaned and other records are sampled. Rejected.
3. **Prefix on the record, bare id on the row (chosen).** The prefix is part
   of what the record carries on the server. The row's id stays what the
   spreadsheet says. The builder adds the prefix only to find a row's
   record; the key, the sample draw and the row's id in the data file stay
   bare.

## Design

**Profile.** `Defaults` gains `record_id_prefix` (default: none). It gives
the two conversions the rest of the code needs: the import id of a row's id
(`11658341` → `bisonworks:11658341`) and back. With no prefix both return
what they were given, so every other profile behaves as today. A prefix is
one word of letters, digits, dots, dashes and underscores; anything else is
a profile error.

**Converter.** The `import-recid` identifier is the import id. A row with no
id still gets no identifier and the "missing record id" issue. The id named
in issues, in the list of rows not converted and in a filter's excluded ids
is the import id too, so one record is called one thing in every report.
Records in a file stay in the order of their numbers (9 before 10).

**`show --record`.** Takes the id either way, bare or prefixed.

**Spot-checking app builder.** A row is paired with the record carrying the
import id of the row's id; a record still carrying the bare id is not that
row's record. The data file's `key` and `source_id`, and the sample draw,
use the row's bare id as before. The "Import id" field shows what the server
holds, prefix included. A record's fingerprint is made with the bare id in
that field, so the prefix alone does not make a record "changed".

**Held-back files.** Their folders are named by the record's id and so take
the new name (`<dir>/<collection>/bisonworks:6523974/`). Folders and index
rows left from earlier runs under the bare id are not used again; the
directory is to be moved aside before the new import.

**Names of files.** Where a record's id is put in front of a file's name to
tell it from another record's, it is the row's id, without the prefix.

**Change logs.** `check`, `fix`, `edit`, `history` and `undo` name a record
by the id it carries. A log made before the prefix does not apply to files
converted with it.

## Decided by the builder

- The fingerprint is made on the bare id, so a check on an otherwise
  unchanged record stands. Taken from "all checks on changed records … to
  'check again'"; to have every check reset instead, make the fingerprint
  from the field as shown.
- `show --record` accepting both forms.
- Reports naming the import id rather than the bare one.
