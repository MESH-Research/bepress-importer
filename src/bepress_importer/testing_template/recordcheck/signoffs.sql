-- The sign-offs file: every action a tester takes, appended and never changed.
-- A tester's sign-off on a record is their latest row for it; 'withdrawn'
-- ends it. When a sign-off's fingerprint is no longer the record's
-- fingerprint in the data file, it was made on an earlier version of the
-- record. A problem reported then still stands. A check made then is
-- cancelled: it is still shown, and the record is to be checked again.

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

-- A sign-off that another tester has set aside: a problem marked as
-- resolved, a check removed. One row for each time it is done, appended and
-- never changed; the sign-off it names is left as it was, and decides
-- nothing from then on, whatever becomes of the record. Its tester's next
-- sign-off is a new row of `signoffs`, and is not set aside.
CREATE TABLE IF NOT EXISTS set_aside (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    signoff_id INTEGER NOT NULL,               -- signoffs.id
    initials   TEXT NOT NULL,                  -- who set it aside
    note       TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL                   -- ISO 8601, UTC
);
CREATE INDEX IF NOT EXISTS set_aside_signoff ON set_aside (signoff_id, id);
