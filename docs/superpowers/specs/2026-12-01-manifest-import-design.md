# Manifest-driven import: collections, conversion and upload in one run

Date: 2026-12-01

## Intent

An institution's import is several workbooks, one per KC Works
(sub-)collection. Today each is converted by hand, the collections are made
by hand on the server, and each converted JSON file is uploaded with its own
`upload-client` command. A manifest file per institution should describe the
whole import, and one command should carry it out: make the collections that
are missing, convert every workbook, and upload every converted file into
its collection, on the server the manifest names. A dry run must show what
would happen without changing the server, and the run must leave a log that
says exactly which records did not make it and why.

Bucknell is the first case:

```
BisonWorks
├── Faculty and Staff Scholarship
├── BU Press            (restricted)
├── Student Scholarship
└── Thesis Collection
```

## Goals

- One TOML manifest per institution: the server, the collection tree (name,
  slug, access, workbook), and every setting `convert` and `upload-client`
  take.
- A collection that already exists on the server is used as it is. One that
  does not is created, and sub-collections are linked under their parent.
- Slugs carry an institution prefix (`bucknell-thesis-collection`) so they
  cannot collide with another institution's.
- `--dry-run` creates, links and uploads nothing.
- The API key can be read from a file.
- A run log, a list of every record that did not get in, and a non-zero
  exit status whenever anything failed. One failure never stops the rest of
  the run.
- A conversion directory whose root holds only record files; logs, replay
  payloads and receipts live in sub-directories.

## Non-goals

- The wrangling steps (`check`, `fix`, `edit`, `apply`). The manifest run
  uploads what conversion wrote.
- Changing a collection that already exists (its title, its access).
- Deleting anything on the server. `hard-delete` stays a separate command.
- The direct `upload` command as an upload route. The manifest run uses the
  `upload-client` route, the only one that sends files.

## What the server offers

Read from KC Works' source (v1.8.1) and MESH's `kcworks-import-client`
(`multi_client.py`), and from unauthenticated requests to production. The
write routes were read, not exercised.

- `GET /api/communities/<slug>`: 200 with the collection, 404 when there is
  none. A restricted collection is readable only by its members.
- `POST /api/communities` with `{"slug", "metadata": {"title"}, "access":
  {"visibility", "members_visibility", "member_policy",
  "record_submission_policy", "review_policy"}}` creates one, owned by the
  key's user. A slug is at most 100 characters of letters, digits, hyphens
  and underscores.
- A parent must have `children.allow` true: `PUT /api/communities/<id>`
  with its slug, metadata, access and `"children": {"allow": true}`, and
  `If-Match: <revision_id>`. Its owner may do this.
- `POST /api/communities/<parent id>/actions/join-request` with
  `{"community_id": "<child id>"}` links the child; the path takes the id,
  not the slug, and the caller must own the child. The reply's `status` is
  `accepted` when the caller owns both; otherwise the request waits in the
  parent's inbox. Sub-collections may be nested to any depth.
- A collection's parent is in its `parent` field. A record in a
  sub-collection is also in every collection above it.
- `POST /api/import/<slug>` takes the slug. The key's user must own the
  collection when its review policy is `closed`.
- The key needs the scopes `communities:read`, `communities:write` and
  `records:import`.
- KC Works lets a restricted collection hold public records (upstream
  InvenioRDM does not).
- The import refuses a record whose `access.record` is `restricted`,
  because no DOI can be registered for it. `access.files: "restricted"` on
  a public record is not refused.
- The `metadata` part of an import request may be at most 10 MiB; the
  request as a whole 500 GiB, and one file 500 GB.

## Approaches

1. **A new `import` command over shared stage functions (chosen).** The
   bodies of the `convert` and `upload-client` commands move into functions
   that both the commands and the manifest run call. The manifest run adds
   the collection stage and the reporting. One code path per stage, so a
   manifest run does exactly what the single commands do.
2. **Drive the existing commands as subprocesses.** Nothing to refactor,
   but the run would learn what happened only from exit codes and printed
   text: it could not say which records failed.
3. **Use the client library's own `run_manifest`.** It creates collections
   and imports, but it cannot convert, takes files as paths (ours are
   fetched from S3 through a cache, batched by size, with hidden files held
   back), creates every collection public, and reports per collection, not
   per record.

## Decided by the user

- A manifest lists the workbooks, the collections and sub-collections with
  name and slug, the access of each, and the server.
- Existing collections are used, never re-created.
- Slugs have a prefix.
- Conversion runs for each workbook, then every JSON file in the root of
  its output directory is uploaded into that collection.
- `--dry-run`.
- API key in a file, as with `hard-delete`.
- Thorough logging of anything that did not get in or fell over.
- Only record JSON files in the conversion directory; conversion logs and
  batch payloads in sub-directories.
- All `convert` and `upload-client` settings can be given, including the
  profile, the files listing, `as-of`, held-back handling and a maximum
  file size; no size limit by default.

## Design

### The command

```sh
uv run bepress-importer import manifests/bucknell.toml --dry-run
uv run bepress-importer import manifests/bucknell.toml --api-key-file ~/staging.key
uv run bepress-importer import manifests/bucknell.toml --only bucknell-bu-press
```

- `--dry-run`: see "Dry run".
- `--api-url`, `--api-key-file`, `--api-key-env`: override the manifest's
  `[server]`.
- `--only SLUG` (repeatable): convert and upload only these collections.
  The whole tree is still checked on the server, since a collection's
  parent must exist. Slugs are given as they are on the server (with the
  prefix).

Exit status is 0 only when every collection exists, every conversion ran
and every record was imported.

### The manifest

```toml
[manifest]
name = "bucknell"
schema_version = 1
slug_prefix = "bucknell"
output = "converted/bucknell"

[server]
url = "https://works.hcommons-staging.org"
api_key_file = "~/kcworks-staging.key"      # or api_key_env = "NAME"

[convert]                                    # for every collection
profile = "profiles/inventory-bucknell.toml"
files_listing = "Data/recursive.txt"
as_of = "2026-11-26"

[upload]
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

    [collection.subcollection.upload]        # overrides [upload] for this one
    batch = 20
```

- **Paths** are relative to the directory the command is run from, like
  every other path this tool takes; `~` is expanded. (Builder's call.)
- **Server.** `url` is required, here or as `--api-url`: a manifest run
  never falls back to production by default. The key is never in the
  manifest: it is read from `api_key_file`, or from the environment
  variable `api_key_env` (default `KCWORKS_IMPORT_API_KEY`).
- **Slugs.** `slug_prefix` is put in front of every slug with a hyphen:
  `bu-press` → `bucknell-bu-press`. A slug that is the prefix itself or
  already starts with `<prefix>-` is left alone, so an existing top-level
  collection called `bucknell` can be named as it is. A slug is lower-case
  letters, digits, hyphens and underscores, at most 100 characters; two
  collections may not share one. (Builder's call on the "left alone" rule.)
- **Collections.** `[[collection]]` is a top-level collection;
  `[[collection.subcollection]]` one below it, and so on down. `name` and
  `slug` are required. `file` is the workbook to convert and upload into
  it; a collection without one is only created.
- **`[convert]`** takes `profile` (required for a collection with a
  `file`), `as_of`, `files_listing`, `no_files`, `cover_page_pdfs`,
  `size_limit`, `sheets`, `ror_cache`, `ror_lookup`. These are the options
  of `convert`, with the same defaults: no `size_limit` means no limit.
- **`[upload]`** takes `all_or_none`, `notify_record_owners`, `batch`,
  `batch_bytes`, `file_cache`, `held_back`, `debug`. These are the options
  of `upload-client`, with the same defaults but one: `batch` is 100 unless
  the manifest says otherwise, because the server takes at most 10 MiB of
  metadata in a request and a whole collection in one request can exceed
  it. (Builder's call.)
- A collection's own `convert` and `upload` tables override the top-level
  ones key by key.
- **`access`** of a collection: `visibility`, `members_visibility`
  (`public` or `restricted`), `member_policy`, `record_submission_policy`
  (`open` or `closed`), `review_policy` (`open`, `closed` or `members`).
  Used only when the collection is created; the defaults are the client
  library's (public, closed, closed, closed), and `members_visibility` is
  left to the server unless given. One more key says what its records are
  given: `files = "restricted"`.
- An unknown key anywhere is an error, so a mistyped setting is never
  silently ignored. All problems are reported together, before anything is
  contacted or written.

### Access of the records

A restricted collection is hidden, but KC Works does not make the records
in it restricted, and they can still be found by search. So the manifest
can also say `files = "restricted"`, which sets `access.files` to
`restricted` on every record converted for that collection: the metadata
stays public and the files cannot be downloaded. Without it a record's
access is whatever conversion gave it. The change is made when the JSON
file is written, so the file says what will be sent, and each one is a line
in the conversion log.

There is no setting that restricts the records themselves, since the import
refuses such a record. (Builder's call, from reading the server's code.)

### Stage 1: collections

In manifest order, parents before children:

1. `GET` the collection. Found: used as it is. If the manifest's access
   differs from what the server has, that is logged and nothing is changed.
   Any answer other than 200 or 404 (a restricted collection the key may
   not see, a refused key) is an error for that collection.
2. Not found: created with the manifest's name and access.
3. A sub-collection whose `parent` on the server is already the manifest's
   parent is left alone. With no parent, `children.allow` is switched on
   for the parent if it is off, and a join request is sent. With a
   different parent, nothing is done and it is an error.
4. A join request that the server does not accept at once is logged as
   needing acceptance in the parent's inbox. The import goes ahead: the
   records go into the sub-collection either way.

A collection that cannot be checked or created is an error for it and for
everything below it: none of them is uploaded to. The others carry on.

### Stage 2: conversion

Each collection with a `file` is converted into `<output>/<slug>/` exactly
as `convert` would. All conversions run before any upload. A conversion
that fails is logged with its traceback, and that collection is not
uploaded.

### Stage 3: upload

For each converted collection, each record file its conversion wrote is
uploaded into the collection through the `upload-client` route. Any other
JSON file in the root of the directory, left by an earlier run, is logged
and not uploaded. (Builder's call: `convert` does not clear its output
directory, and a stale file must not be imported by accident.)

Every record sent ends in one of three states, worked out from the batch it
travelled in and its receipt:

- **imported**: the batch was accepted (201), or partly accepted (207) and
  the record has an id and no errors;
- **failed**: the server answered and the record was not imported. The
  reason is the record's own errors, or the batch's answer when another
  record brought the batch down;
- **not sent**: the batch got no response, or its files could not be made
  ready.

### Directory layout

```
converted/bucknell/
├── logs/
│   ├── import-20261201-101500.log        the run log
│   ├── import-20261201-101500.failures.csv
│   └── import-20261201-101500.summary.json
└── bucknell-bu-press/
    ├── bucknell-press.json               record files, and nothing else
    ├── logs/        conversion-log.json, conversion-log.txt, report.json,
    │                <file>.debug.log
    ├── payloads/    <file>.batch-01.payload.json, …
    └── receipts/    <file>.receipts.json (earlier ones kept, time-stamped)
```

The single commands move with it: `convert` writes its log and report into
`logs/`, and `upload` and `upload-client` write payloads into `payloads/`
and receipts into `receipts/`, beside the metadata file. `--receipts` still
names another place.

### Logging

- The run log has a time-stamped line for every step and is also printed.
  It ends with a table: per collection, whether it existed or was created,
  and how many records were converted, imported, failed and not sent.
- `failures.csv` has a row for every record that did not get in
  (`collection`, `file`, `import_recid`, `title`, `state`, `reason`) and
  for every step that failed as a whole (a collection that could not be
  made, a conversion or upload that raised).
- `summary.json` is the same information for programs.
- Conversion issues, files skipped for size and files held back are counted
  per collection, with the path of the log that lists them.
- An exception in one collection or file is caught, logged with its
  traceback, and counted; the run moves on.
- With `debug = true` the full request and response transcript of each file
  goes to `logs/<file>.debug.log`.

### Dry run

- The manifest is checked and every path it names must exist.
- Collections are looked up, with the key if one is available and without
  it otherwise, and the log says which exist, which would be created and
  which would be linked. Nothing is created or changed.
- Conversion runs in full and writes its output: it is local, and it is the
  only way to see what would be sent.
- For each file, the log says how many records, batches and files would be
  sent and how many held back. Nothing is downloaded or sent.

No key is needed for a dry run. Without one, a restricted collection that
exists looks missing, and the log says the lookup was made without a key.

## Left to the builder

- Module boundaries, names and the shape of the internal results.
- The wording of log lines.
