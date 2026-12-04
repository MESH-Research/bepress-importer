-- The sign-offs file: every action a tester takes, appended and never changed.
-- A tester's sign-off on a record is their latest row for it; 'withdrawn'
-- ends it. A sign-off stands for as long as its record is in the data file.
-- When its fingerprint is no longer the record's fingerprint there, it was
-- made on an earlier version of the record: it still counts, and the record
-- is shown as changed since it was signed.

CREATE TABLE IF NOT EXISTS signoffs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    record_key TEXT NOT NULL,                  -- records.key in the data file
    initials   TEXT NOT NULL,                  -- upper case, 1 to 6 letters or digits
    status     TEXT NOT NULL CHECK (status IN ('checked', 'problem', 'withdrawn')),
    note       TEXT NOT NULL DEFAULT '',
    fingerprint TEXT NOT NULL,                 -- records.fingerprint when it was made
    created_at TEXT NOT NULL                   -- ISO 8601, UTC
);
CREATE INDEX IF NOT EXISTS signoffs_record ON signoffs (record_key, initials, id);
