"""Builders assembling KC Works sub-objects from multiple Bepress columns.

These consume whole rows (authorN_*, advisorN, journal columns) rather than
single cells, so they live outside the scalar transform registry.
"""

from __future__ import annotations

import json
import re

from bepress_importer.names import parse_name
from bepress_importer.profiles import (
    AuthorColumns,
    ContributorColumns,
    ImprintMapping,
    JournalMapping,
)

_TRUTHY = {"true", "1", "yes", "y", "x"}


def _get(row: dict[str, str], column: str | None) -> str:
    return row.get(column, "").strip() if column else ""


_CLASS_YEAR_RE = re.compile(r"^['‘’`]\d{2}$")
_EMAIL_RE = re.compile(r"^\S+@\S+\.\S+$")
# What KC Works takes as an identifier of scheme "email" (its EMAIL_REGEX):
# an address it would refuse would have the whole record refused.
_KC_EMAIL_RE = re.compile(
    r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
    r"(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)*"
)
_ADDRESS_SPLIT = re.compile(r"[;,\s]+")


def _corporate_authors(row: dict[str, str], column: str | None) -> dict[int, str]:
    """{position: name} for the corporate authors in a JSON author-list cell."""
    try:
        entries = json.loads(_get(row, column)) if column else []
    except ValueError:
        return {}
    if not isinstance(entries, list):
        return {}
    return {
        position: name.strip()
        for position, entry in enumerate(entries, start=1)
        if isinstance(entry, dict)
        and isinstance(name := entry.get("CORPORATE_AUTHOR"), str)
        and name.strip()
    }


def _body_named(spoken: str, config: AuthorColumns) -> str | None:
    """The body the profile lists under this name, as the profile writes it:
    "Editorial" and "Staff", typed as a person's two names, are one body."""
    wanted = " ".join(spoken.split()).casefold()
    return next(
        (name for name in config.organizations if " ".join(name.split()).casefold() == wanted),
        None,
    )


def creator_positions(row: dict[str, str], config: AuthorColumns) -> list[int]:
    """The author number N behind each creator build_creators returns, in the
    same order (numbers with no author are skipped, so the two can differ)."""
    corporate_at = _corporate_authors(row, config.json_column)
    return [
        n
        for n in range(1, max(config.max, *corporate_at, 0) + 1)
        if n in corporate_at
        or _get(row, f"{config.prefix}{n}_fname")
        or _get(row, f"{config.prefix}{n}_lname")
    ]


def build_creators(row: dict[str, str], config: AuthorColumns) -> list[dict]:
    """authorN_{fname,mname,lname,suffix,institution,is_corporate} columns → creators list.

    An author whose names, read together, are one of config.organizations is
    a body keyed as a person, and is given as an organization.

    When config.json_column is set, corporate authors recorded only in that
    JSON author list (their numbered columns are blank) are slotted in at
    their position.
    """
    creators = []
    corporate_at = _corporate_authors(row, config.json_column)
    for n in range(1, max(config.max, *corporate_at, 0) + 1):
        prefix = f"{config.prefix}{n}_"
        fname = _get(row, prefix + "fname")
        mname = _get(row, prefix + "mname")
        lname = _get(row, prefix + "lname")
        suffix = _get(row, prefix + "suffix")
        institution = _get(row, prefix + "institution")
        corporate = _get(row, prefix + "is_corporate").lower() in _TRUTHY

        if not (fname or lname):
            if n in corporate_at:
                creators.append(
                    {
                        "person_or_org": {"type": "organizational", "name": corporate_at[n]},
                        "role": {"id": "author"},
                    }
                )
            continue
        if _EMAIL_RE.match(institution):
            institution = ""  # an address typed into the institution cell

        body = _body_named(" ".join(part for part in (fname, mname, lname) if part), config)
        if corporate:
            person_or_org: dict = {"type": "organizational", "name": lname or fname}
        elif body:
            corporate = True
            person_or_org = {"type": "organizational", "name": body}
        else:
            given = " ".join(part for part in (fname, mname) if part)
            if _CLASS_YEAR_RE.match(suffix):
                suffix = ""  # a graduation year ('20), not part of the name
            name = ", ".join(part for part in (lname, given, suffix) if part)
            person_or_org = {"type": "personal", "name": name}
            if given:
                person_or_org["given_name"] = given
            if lname:
                person_or_org["family_name"] = lname

        if config.emails:
            addresses = [
                {"scheme": "email", "identifier": address}
                for address in dict.fromkeys(_ADDRESS_SPLIT.split(_get(row, prefix + "email")))
                if _KC_EMAIL_RE.fullmatch(address)
            ]
            if addresses:
                person_or_org["identifiers"] = addresses

        creator: dict = {"person_or_org": person_or_org, "role": {"id": "author"}}
        if institution and not corporate:
            creator["affiliations"] = [{"name": institution}]
        creators.append(creator)
    return creators


def build_contributors(row: dict[str, str], config: ContributorColumns) -> list[dict]:
    """Free-text name columns (e.g. advisor1..3), one person to a cell →
    contributors with the configured role.

    A cell that names nobody ("N/A") gives no contributor, and a name that an
    earlier column of the row already gave is not given a second time.
    """
    people: dict[str, dict] = {}
    for n in range(1, config.max + 1):
        person = parse_name(_get(row, f"{config.prefix}{n}"))
        if person:
            people.setdefault(person["name"], person)
    return [
        {"person_or_org": person, "role": {"id": config.role}} for person in people.values()
    ]


def build_journal(row: dict[str, str], config: JournalMapping) -> dict | None:
    """Journal columns → the "journal:journal" custom field, or None if all empty."""
    result = {}
    for key, column in (("title", config.title), ("issn", config.issn)):
        value = _get(row, column)
        if value:
            result[key] = value
    for key, column in (("volume", config.volume), ("issue", config.issue)):
        value = _get(row, column)
        if value and _plausible_number(value):
            result[key] = value
    first, last = (
        value if _plausible_page(value) else ""
        for value in (_get(row, config.pages_first), _get(row, config.pages_last))
    )
    if first:
        result["pages"] = f"{first}-{last}" if last else first
    return result or None


_ROMAN_RE = re.compile(r"^[ivxlcdm]+$", re.IGNORECASE)


def _plausible_page(value: str) -> bool:
    """A page, a page range or an article number — not a link, a remark or a paragraph."""
    if len(value) > 30 or "://" in value:
        return False
    return any(ch.isdigit() for ch in value) or bool(_ROMAN_RE.match(value))


def _plausible_number(value: str) -> bool:
    """A volume or issue designation — not a note about online publication."""
    return len(value) <= 25 and "://" not in value and "doi" not in value.lower()


def build_imprint(row: dict[str, str], config: ImprintMapping) -> dict | None:
    """Imprint columns → the "imprint:imprint" custom field, or None if all empty."""
    result = {}
    for key, column in (
        ("title", config.title),
        ("isbn", config.isbn),
        ("place", config.place),
        ("pages", config.pages),
    ):
        value = _get(row, column)
        if value:
            result[key] = value
    return result or None


def implausible_journal_values(
    row: dict[str, str], config: JournalMapping
) -> list[tuple[str, str]]:
    """(column, value) for journal cells that cannot be what the column says:
    a paragraph or a link in a page cell, a note in place of a volume number.
    build_journal leaves these out."""
    found = []
    for column, plausible in (
        (config.volume, _plausible_number),
        (config.issue, _plausible_number),
        (config.pages_first, _plausible_page),
        (config.pages_last, _plausible_page),
    ):
        value = _get(row, column)
        if value and not plausible(value):
            found.append((column, value))
    return found
