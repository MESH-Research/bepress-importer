"""Keeping sign-offs: every action appended, none changed.

`signoffs.sql` describes the file. A tester's sign-off on a record is their
latest row for it; `withdrawn` ends it. It stands for as long as the record
is in the data file, whatever is done to the record: when the record's
fingerprint is no longer the one the sign-off was made on, the sign-off is
out of date and the record is marked as changed since it was signed, but
nothing a tester wrote stops counting until that tester signs again.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

CHECKED = "checked"
PROBLEM = "problem"
WITHDRAWN = "withdrawn"
TODO = "todo"

_SCHEMA = Path(__file__).with_name("signoffs.sql")
_COLUMNS = "id, record_key, initials, status, note, fingerprint, created_at"


class SignoffError(ValueError):
    """A sign-off that cannot be recorded; the message says why."""


class SignoffsUnavailable(Exception):
    """The sign-offs file cannot be made, read or written."""


@dataclass(frozen=True)
class Signoff:
    id: int
    record_key: str
    initials: str
    status: str
    note: str
    fingerprint: str
    created_at: str
    in_date: bool  # made on the record as the data file now holds it


@dataclass(frozen=True)
class Progress:
    total: int
    checked: int
    problem: int
    todo: int
    # of those checked or with a problem, how many have changed since
    changed: int = 0


@dataclass(frozen=True)
class TesterCount:
    initials: str
    checked: int
    problem: int


def clean_initials(text: str) -> str:
    """Initials as they are stored: upper case, 1 to 6 letters or digits."""
    initials = (text or "").strip().upper()
    if not 1 <= len(initials) <= 6 or not initials.isalnum():
        raise SignoffError("Initials are 1 to 6 letters or digits, with nothing else.")
    return initials


class SignoffView:
    """The sign-offs as they stand, read against a set of records."""

    def __init__(self, records, rows):
        self._records = list(records)
        self._by_key = {record.key: record for record in self._records}
        self._rows = [
            Signoff(*row, in_date=self._is_current_version(row[1], row[5])) for row in rows
        ]
        # Each tester's latest action on each record; a later one takes the
        # place of an earlier one, and its place in the order too.
        latest: dict[tuple[str, str], Signoff] = {}
        for signoff in self._rows:
            latest.pop((signoff.record_key, signoff.initials), None)
            latest[(signoff.record_key, signoff.initials)] = signoff
        self._standing: dict[str, list[Signoff]] = {}
        for signoff in latest.values():
            if signoff.status != WITHDRAWN and signoff.record_key in self._by_key:
                self._standing.setdefault(signoff.record_key, []).append(signoff)

    def _is_current_version(self, record_key: str, fingerprint: str) -> bool:
        record = self._by_key.get(record_key)
        return record is not None and record.fingerprint == fingerprint

    def current(self, record_key: str) -> list[Signoff]:
        """Each tester's standing sign-off on a record, oldest first.

        Those made on an earlier version of the record are included, with
        `in_date` false.
        """
        return list(self._standing.get(record_key, []))

    def changed(self, record_key: str) -> bool:
        """Whether the record has a standing sign-off made on an earlier
        version of it: it has changed since it was signed."""
        return any(not signoff.in_date for signoff in self._standing.get(record_key, ()))

    def status(self, record_key: str) -> str:
        """`problem`, `checked` or `todo`."""
        found = {signoff.status for signoff in self.current(record_key)}
        if PROBLEM in found:
            return PROBLEM
        if CHECKED in found:
            return CHECKED
        return TODO

    def statuses(self) -> dict[str, str]:
        """The status of every record, by key."""
        return {key: self.status(key) for key in self._by_key}

    def progress(self, collection_slug: str | None = None) -> Progress:
        """How many records are checked, have a problem, or are still to do."""
        counts = {CHECKED: 0, PROBLEM: 0, TODO: 0}
        changed = 0
        for record in self._records:
            if collection_slug is None or record.collection_slug == collection_slug:
                counts[self.status(record.key)] += 1
                changed += self.changed(record.key)
        return Progress(
            total=sum(counts.values()),
            checked=counts[CHECKED],
            problem=counts[PROBLEM],
            todo=counts[TODO],
            changed=changed,
        )

    def testers(self) -> list[TesterCount]:
        """What each tester's standing sign-offs come to, by initials."""
        counts: dict[str, dict[str, int]] = {}
        for record in self._records:
            for signoff in self.current(record.key):
                mine = counts.setdefault(signoff.initials, {CHECKED: 0, PROBLEM: 0})
                mine[signoff.status] += 1
        return [
            TesterCount(initials, mine[CHECKED], mine[PROBLEM])
            for initials, mine in sorted(counts.items())
        ]

    def problems(self) -> list[tuple[object, Signoff]]:
        """Every standing problem with its record, in reading order."""
        return [
            (record, signoff)
            for record in self._records
            for signoff in self.current(record.key)
            if signoff.status == PROBLEM
        ]

    def counts(self, signoff: Signoff) -> bool:
        """Whether an action is one that decides a status: a tester's standing
        sign-off on a record in the data file, on whichever version of it."""
        return any(
            signoff.id == standing.id for standing in self._standing.get(signoff.record_key, ())
        )

    def rows(self) -> list[tuple[Signoff, object | None]]:
        """Every action ever recorded, oldest first, each with its record.

        The record is None when its key is not in the data file.
        """
        return [(signoff, self._by_key.get(signoff.record_key)) for signoff in self._rows]


class Signoffs:
    """The sign-offs file. Made, with its directory, when first used."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._made = False
        self._making = threading.Lock()

    def _connect(self) -> sqlite3.Connection:
        with self._making:
            if not self._made:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with closing(sqlite3.connect(self.path, timeout=30)) as conn:
                    conn.execute("PRAGMA journal_mode = WAL")
                    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
                self._made = True
        return sqlite3.connect(self.path, timeout=30)

    def _unavailable(self, error: Exception) -> SignoffsUnavailable:
        return SignoffsUnavailable(f"The sign-offs file at {self.path} cannot be used: {error}.")

    def add(self, record, initials: str, status: str, note: str = "") -> Signoff:
        """Record that a tester checked a record, found a problem, or withdrew.

        `record` is the record as the data file holds it: its key and its
        fingerprint are stored.
        """
        initials = clean_initials(initials)
        note = (note or "").strip()
        if status not in (CHECKED, PROBLEM, WITHDRAWN):
            raise SignoffError("A record is signed as checked or as having a problem.")
        if status == PROBLEM and not note:
            raise SignoffError("Say what the problem is, so that it can be put right.")
        created_at = datetime.now(UTC).isoformat(timespec="seconds")
        try:
            with closing(self._connect()) as conn, conn:
                made = conn.execute(
                    "INSERT INTO signoffs (record_key, initials, status, note, fingerprint,"
                    " created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (record.key, initials, status, note, record.fingerprint, created_at),
                )
                signoff_id = made.lastrowid
        except (OSError, sqlite3.Error) as error:
            raise self._unavailable(error) from error
        return Signoff(
            signoff_id, record.key, initials, status, note, record.fingerprint, created_at, True
        )

    def view(self, records) -> SignoffView:
        """The sign-offs as they stand now, read against `records`."""
        try:
            with closing(self._connect()) as conn:
                rows = conn.execute(f"SELECT {_COLUMNS} FROM signoffs ORDER BY id").fetchall()
        except (OSError, sqlite3.Error) as error:
            raise self._unavailable(error) from error
        return SignoffView(records, rows)
