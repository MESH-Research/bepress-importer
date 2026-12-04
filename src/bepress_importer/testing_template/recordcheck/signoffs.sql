-- The sign-offs file: every action a tester takes, appended and never changed.
-- A tester's sign-off on a record is their latest row for it; 'withdrawn'
-- ends it. A sign-off counts only while its fingerprint is the record's
-- fingerprint in the data file: one made on an earlier version of the
-- record is still shown, as out of date, and counts for nothing.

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
