-- The data file of a testing framework: the sampled records of one import.
-- Written once by `bepress-importer create-testing`; the app only reads it.

CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
-- keys: title, manifest, server_url, generated_at (ISO 8601, UTC), per_kind,
-- percent, seed, importer_version

CREATE TABLE collections (
    slug           TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    parent_slug    TEXT,                       -- NULL for a top-level collection
    position       INTEGER NOT NULL,           -- manifest order, parents first
    workbook       TEXT,                       -- file name; NULL when it has none
    server_url     TEXT,                       -- the collection's page on the server
    rows_read      INTEGER NOT NULL DEFAULT 0, -- data rows in the workbook
    rows_kept      INTEGER NOT NULL DEFAULT 0, -- rows the profile imports
    server_records INTEGER NOT NULL DEFAULT 0, -- records the server lists for it
    matched        INTEGER NOT NULL DEFAULT 0, -- kept rows that have a record
    sampled        INTEGER NOT NULL DEFAULT 0  -- records in this file
);

CREATE TABLE records (
    id                  INTEGER PRIMARY KEY,
    key                 TEXT NOT NULL UNIQUE,  -- "<collection_slug>:<source_id>"
    collection_slug     TEXT NOT NULL REFERENCES collections (slug),
    series              TEXT NOT NULL,         -- the Bepress series (fac_journ)
    resource_type       TEXT NOT NULL,         -- textDocument-journalArticle
    resource_type_label TEXT NOT NULL,         -- Journal article
    title               TEXT NOT NULL,
    source_id           TEXT NOT NULL,         -- the row's id (context_key)
    workbook            TEXT NOT NULL,         -- file name
    sheet               TEXT NOT NULL,
    row_number          INTEGER NOT NULL,      -- as a spreadsheet shows it; the header is row 1
    server_id           TEXT NOT NULL,
    server_url          TEXT NOT NULL,         -- the record's page on the server
    position            INTEGER NOT NULL,      -- reading order within the file
    source_json         TEXT NOT NULL,         -- see below
    imported_json       TEXT NOT NULL,         -- see below
    -- Changes whenever what a tester is shown changes: the first 16 hex
    -- digits of the SHA-256 of source_json followed by imported_json. A
    -- sign-off remembers the fingerprint it was made on.
    fingerprint         TEXT NOT NULL
);
CREATE INDEX records_collection ON records (collection_slug, position);

-- source_json: the row's filled cells, in spreadsheet order:
--   [{"column": "title", "letter": "A", "value": "…",
--     "targets": [{"pointer": "/metadata/title", "label": "Title"}],
--     "role": null, "withheld": false}]
-- "targets" are the imported fields the column feeds (empty: not imported).
-- "role" is text for a column that steers the import rather than being
-- imported ("decides which mapping rules apply"), otherwise null.
-- "withheld" is true for a filled cell whose value was held back when the
-- file was made (`create-testing --withhold`); its "value" is then "".
--
-- imported_json: the record as the server holds it:
--   {"fields": [{"pointer": "/metadata/title", "label": "Title",
--                "values": [{"text": "…", "url": null}],
--                "columns": ["title"]}],
--    "files": [{"name": "a.pdf", "size": 12345, "mimetype": "application/pdf",
--               "url": "https://…/records/<id>/files/a.pdf",
--               "kind": "document"}],
--    "files_columns": ["front_end_url", "native_filename"],
--    "files_note": ""}
-- "fields" are in reading order. "columns" are the spreadsheet columns that
-- feed the field (they may be blank in this row); "files_columns" are those
-- the files come from. File "kind" is one of
-- image, audio, video, document, other. "files_note" is text to show above
-- the files ("The files of this record are restricted…"), or "".

CREATE TABLE unmatched (
    id              INTEGER PRIMARY KEY,
    collection_slug TEXT NOT NULL REFERENCES collections (slug),
    kind            TEXT NOT NULL CHECK (kind IN ('row-without-record', 'record-without-row')),
    source_id       TEXT,
    sheet           TEXT,
    row_number      INTEGER,
    server_id       TEXT,
    server_url      TEXT,
    title           TEXT
);
