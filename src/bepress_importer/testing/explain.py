"""Which spreadsheet columns feed which field of the imported record.

This reads the profile, not the conversion: it says what the profile does
with a column, not whether a row's value survived its transform.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from bepress_importer.profiles import Profile
from bepress_importer.testing.rows import KeptRow

# Pointers used for the parts of a record that no [[sheet.field]] names.
RESOURCE_TYPE = "/metadata/resource_type"
CREATORS = "/metadata/creators"
CONTRIBUTORS = "/metadata/contributors"
IDENTIFIERS = "/metadata/identifiers"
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


def explain_row(profile: Profile, row: KeptRow) -> Explanation:
    """What `profile` does with each column of `row`, for the block it is routed to.

    Only columns the sheet has are named. See the design ("Which columns
    feed which field") for the rules.
    """
    raise NotImplementedError
