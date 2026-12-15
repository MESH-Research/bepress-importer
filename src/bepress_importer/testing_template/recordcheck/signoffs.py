"""Keeping sign-offs: every action appended, none changed.

`signoffs.sql` describes the file. A tester's sign-off on a record is their
latest row for it; `withdrawn` ends it. When the record's fingerprint is no
longer the one a sign-off was made on, the record has changed since:

- a reported problem still stands, until its tester signs again;
- a check is cancelled: it is still shown, and counts for nothing, and the
  record is to be checked again (`recheck`) unless someone has checked it
  as it now is.

Another tester can set a standing sign-off aside: mark a problem as
resolved, or remove a check. That is appended too, in a table of its own.
The sign-off is still shown, with who set it aside, and decides nothing
from then on, whatever becomes of the record.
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
# checked before it changed, and by nobody since: to be checked again
RECHECK = "recheck"

_SCHEMA = Path(__file__).with_name("signoffs.sql")
_COLUMNS = "id, record_key, initials, status, note, fingerprint, created_at"
_ASIDE_COLUMNS = "signoff_id, initials, note, created_at"


class SignoffError(ValueError):
    """A sign-off that cannot be recorded; the message says why."""


class SignoffsUnavailable(Exception):
    """The sign-offs file cannot be made, read or written."""


@dataclass(frozen=True)
class Aside:
    """That another tester set a sign-off aside: who, with what note, when."""

    initials: str
    note: str
    created_at: str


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
    # set when another tester has marked it as resolved, or removed it
    aside: Aside | None = None


@dataclass(frozen=True)
class Progress:
    total: int
    checked: int
    problem: int
    todo: int
    # checked before the record changed, and so to be checked again
    recheck: int = 0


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

    def __init__(self, records, rows, asides=()):
        self._records = list(records)
        self._by_key = {record.key: record for record in self._records}
        # The first time a sign-off was set aside is the one that holds.
        set_aside: dict[int, Aside] = {}
        for signoff_id, *who in asides:
            set_aside.setdefault(signoff_id, Aside(*who))
        self._rows = [
            Signoff(
                *row,
                in_date=self._is_current_version(row[1], row[5]),
                aside=set_aside.get(row[0]),
            )
            for row in rows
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
        `in_date` false, and so are those another tester has set aside,
        with `aside` saying who.
        """
        return list(self._standing.get(record_key, []))

    def _open(self, record_key: str) -> list[Signoff]:
        """The standing sign-offs that nobody has set aside."""
        return [s for s in self._standing.get(record_key, ()) if s.aside is None]

    def changed(self, record_key: str) -> bool:
        """Whether the record has a standing sign-off, not set aside, made on
        an earlier version of it: it has changed since it was signed."""
        return any(not signoff.in_date for signoff in self._open(record_key))

    def _counting(self, record_key: str) -> list[Signoff]:
        """The standing sign-offs that decide the record's status: every
        problem, and the checks made on the record as it now is. One that
        has been set aside decides nothing."""
        return [
            signoff
            for signoff in self._open(record_key)
            if signoff.in_date or signoff.status == PROBLEM
        ]

    def status(self, record_key: str) -> str:
        """`problem`, `checked`, `recheck` or `todo`."""
        found = {signoff.status for signoff in self._counting(record_key)}
        if PROBLEM in found:
            return PROBLEM
        if CHECKED in found:
            return CHECKED
        if self._open(record_key):
            return RECHECK  # all that is left is a check the change cancelled
        return TODO

    def statuses(self) -> dict[str, str]:
        """The status of every record, by key."""
        return {key: self.status(key) for key in self._by_key}

    def progress(self, collection_slug: str | None = None) -> Progress:
        """How many records are checked, have a problem, are to be checked
        again, or are still to do."""
        counts = {CHECKED: 0, PROBLEM: 0, TODO: 0, RECHECK: 0}
        for record in self._records:
            if collection_slug is None or record.collection_slug == collection_slug:
                counts[self.status(record.key)] += 1
        return Progress(
            total=sum(counts.values()),
            checked=counts[CHECKED],
            problem=counts[PROBLEM],
            todo=counts[TODO],
            recheck=counts[RECHECK],
        )

    def testers(self) -> list[TesterCount]:
        """What each tester's sign-offs that count come to, by initials."""
        counts: dict[str, dict[str, int]] = {}
        for record in self._records:
            for signoff in self._counting(record.key):
                mine = counts.setdefault(signoff.initials, {CHECKED: 0, PROBLEM: 0})
                mine[signoff.status] += 1
        return [
            TesterCount(initials, mine[CHECKED], mine[PROBLEM])
            for initials, mine in sorted(counts.items())
        ]

    def problems(self) -> list[tuple[object, Signoff]]:
        """Every standing problem that nobody has marked as resolved, with
        its record, in reading order."""
        return [
            (record, signoff)
            for record in self._records
            for signoff in self._open(record.key)
            if signoff.status == PROBLEM
        ]

    def counts(self, signoff: Signoff) -> bool:
        """Whether an action is one that decides a status: a tester's standing
        sign-off on a record in the data file that nobody has set aside, and,
        if it is a check, one made on the record as it now is."""
        return any(signoff.id == counting.id for counting in self._counting(signoff.record_key))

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

    def set_aside(self, record, signoff_id: int, initials: str, note: str = "") -> Aside:
        """Record that a tester set another tester's sign-off on `record`
        aside: marked a problem as resolved, or removed a check.

        Only a sign-off that stands on the record can be set aside, once,
        and not by the tester who made it (who withdraws it instead).
        """
        initials = clean_initials(initials)
        note = (note or "").strip()
        made = Aside(initials, note, datetime.now(UTC).isoformat(timespec="seconds"))
        try:
            with closing(self._connect()) as conn:
                # One writer at a time from here to the end: two testers who
                # press at once are answered one after the other, and the
                # second finds the sign-off already set aside.
                conn.isolation_level = None
                conn.execute("BEGIN IMMEDIATE")
                try:
                    standing = SignoffView([record], *self._read(conn)).current(record.key)
                    found = next((s for s in standing if s.id == signoff_id), None)
                    if found is None:
                        raise SignoffError(
                            "That sign-off no longer stands on this record: its tester "
                            "has signed again or withdrawn it."
                        )
                    if found.aside is not None:
                        raise SignoffError(
                            f"{found.aside.initials} has already set that sign-off aside."
                        )
                    if found.initials == initials:
                        raise SignoffError(
                            "That sign-off is your own: withdraw it, or sign the record again."
                        )
                    conn.execute(
                        "INSERT INTO set_aside (signoff_id, initials, note, created_at)"
                        " VALUES (?, ?, ?, ?)",
                        (signoff_id, made.initials, made.note, made.created_at),
                    )
                    conn.execute("COMMIT")
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
        except (OSError, sqlite3.Error) as error:
            raise self._unavailable(error) from error
        return made

    @staticmethod
    def _read(conn: sqlite3.Connection) -> tuple[list, list]:
        """Every sign-off, and every time one was set aside, oldest first."""
        return (
            conn.execute(f"SELECT {_COLUMNS} FROM signoffs ORDER BY id").fetchall(),
            conn.execute(f"SELECT {_ASIDE_COLUMNS} FROM set_aside ORDER BY id").fetchall(),
        )

    def view(self, records) -> SignoffView:
        """The sign-offs as they stand now, read against `records`."""
        try:
            with closing(self._connect()) as conn:
                rows, asides = self._read(conn)
        except (OSError, sqlite3.Error) as error:
            raise self._unavailable(error) from error
        return SignoffView(records, rows, asides)
