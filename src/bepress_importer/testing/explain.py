"""Which spreadsheet columns feed which field of the imported record.

This reads the profile, not the conversion: it says what the profile does
with a column, not whether a row's value survived its transform.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from bepress_importer.profiles import FieldMapping, Profile
from bepress_importer.testing.rows import KeptRow

# Pointers used for the parts of a record that no [[sheet.field]] names.
RESOURCE_TYPE = "/metadata/resource_type"
CREATORS = "/metadata/creators"
CONTRIBUTORS = "/metadata/contributors"
IDENTIFIERS = "/metadata/identifiers"
# The row's own id, which the record carries among its identifiers (scheme
# import-recid) and a tester sees as a field of its own.
IMPORT_ID = "/metadata/identifiers/import-recid"
JOURNAL = "/custom_fields/journal:journal"
IMPRINT = "/custom_fields/imprint:imprint"
DOI = "/pids/doi"
FILES = "/files"
ACCESS = "/access"


@dataclass(frozen=True)
class Explanation:
    """What the profile does with the columns of one row."""

    # column → the pointers of the fields it feeds, in profile order, no repeats.
    feeds: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # column → what it does, for a column that steers the import instead of
    # being imported (the series column, the row filter's column).
    roles: dict[str, str] = field(default_factory=dict)


# The parts of an author's name and affiliation that make a creator
# (`builders.build_creators`); the other author columns are not imported.
_AUTHOR_PARTS = ("fname", "mname", "lname", "suffix", "institution", "is_corporate")

# The parts of a record that are one field to a tester however deep a
# mapping's target goes: "/access/embargo" is part of "/access".
_WHOLE = ("access", "files")


def _field_pointer(target: str) -> str:
    """The pointer of the field a mapping's target is in or is:
    "/custom_fields/journal:journal/title" → "/custom_fields/journal:journal"."""
    parts = target.lstrip("/").split("/")
    depth = 1 if parts[0] in _WHOLE else 2
    return "/" + "/".join(parts[:depth])


def _argument_columns(mapping: FieldMapping) -> list[str]:
    """The columns a mapping's transform reads besides its source."""
    columns: list[str] = []
    for name, value in mapping.args.items():
        if not name.endswith(("_column", "_columns")):
            continue
        values = value if isinstance(value, list) else [value]
        columns += [column for column in values if isinstance(column, str)]
    if mapping.transform == "author_institution":
        # looks through {prefix}N_institution for the first that is filled
        prefix = mapping.args.get("prefix", "author")
        last = mapping.args.get("max", 32)
        if isinstance(prefix, str) and isinstance(last, int):
            columns += [f"{prefix}{n}_institution" for n in range(1, last + 1)]
    return columns


def _may_hold_a_doi(mapping: FieldMapping) -> bool:
    """Whether what a mapping puts among the identifiers can be the record's
    DOI: an identifier of another scheme (an ISBN) never is."""
    if mapping.transform != "identifier":
        return True
    return (
        mapping.args.get("scheme") in ("doi", "url") or mapping.args.get("normalize") == "doi"
    )


def _quoted(values: tuple[str, ...]) -> str:
    return " or ".join(f'"{value}"' for value in values)


def explain_row(profile: Profile, row: KeptRow) -> Explanation:
    """What `profile` does with each column of `row`, for the block it is routed to.

    Only columns the sheet has are named. See the design ("Which columns
    feed which field") for the rules.
    """
    block, defaults = row.block, profile.defaults
    present = set(row.columns)
    feeds: dict[str, list[str]] = {}
    roles: dict[str, list[str]] = {}

    def feed(column: str | None, pointer: str) -> None:
        if column in present and pointer not in feeds.setdefault(column, []):
            feeds[column].append(pointer)

    def steer(column: str | None, role: str) -> None:
        if column in present:
            roles.setdefault(column, []).append(role)

    feed(defaults.record_id_column, IDENTIFIERS)
    feed(defaults.record_id_column, IMPORT_ID)
    feed(defaults.url_column, IDENTIFIERS)
    if block.resource_type is not None and not block.resource_type.constant:
        feed(block.resource_type.column, RESOURCE_TYPE)

    for mapping in block.fields:
        if mapping.when is not None and (
            row.cells.get(mapping.when.column, "").strip() not in mapping.when.values
        ):
            continue
        pointers = [_field_pointer(mapping.target)]
        if pointers == [IDENTIFIERS] and defaults.doi_pid is not None and _may_hold_a_doi(
            mapping
        ):
            pointers.append(DOI)
        for column in [mapping.source, *_argument_columns(mapping)]:
            for pointer in pointers:
                feed(column, pointer)

    authors = defaults.authors
    for n in range(1, authors.max + 1):
        for part in _AUTHOR_PARTS:
            feed(f"{authors.prefix}{n}_{part}", CREATORS)
    feed(authors.json_column, CREATORS)
    if block.contributors is not None:
        for n in range(1, block.contributors.max + 1):
            feed(f"{block.contributors.prefix}{n}", CONTRIBUTORS)
    if block.journal is not None:
        journal = block.journal
        for column in (journal.title, journal.volume, journal.issue, journal.issn,
                       journal.pages_first, journal.pages_last):
            feed(column, JOURNAL)
    if block.imprint is not None:
        imprint = block.imprint
        for column in (imprint.title, imprint.isbn, imprint.place, imprint.pages):
            feed(column, IMPRINT)
    if profile.files is not None:
        files = profile.files
        for column in (files.url_column, files.fulltext_column, files.original_column,
                       files.supplemental_column, files.download_column):
            feed(column, FILES)
    if profile.media is not None:
        feed(profile.media.column, FILES)
        feed(profile.media.column, IDENTIFIERS)

    if block.select is not None:
        steer(block.select.column,
              "decides which mapping rules apply to the row, and names its series")
    if block.collection_column and (
        block.select is None or block.select.column != block.collection_column
    ):
        steer(block.collection_column, "names the series the row belongs to")
    if block.filter is not None:
        steer(block.filter.column,
              f"decides whether the row is imported: only {_quoted(block.filter.keep)} "
              "rows are")

    return Explanation(
        feeds={column: tuple(pointers) for column, pointers in feeds.items()},
        roles={column: "; ".join(texts) for column, texts in roles.items()},
    )
