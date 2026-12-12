"""TOML sheet-mapping profiles: which columns map to which KC Works fields.

Profiles are pure data — column names, JSON-pointer targets, transform names
and value maps. All conversion logic lives in the transform registry; a new
client export means a new profile file, not new code.
"""

from __future__ import annotations

import fnmatch
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


class ProfileError(ValueError):
    """Raised when a profile file is structurally invalid."""


# The field that holds notes on a record. It is text, and what is kept in it
# is a JSON object: each column mapped to it is one key of that object, so
# any number of columns can be mapped to it.
NOTES = "/custom_fields/kcr:notes"


@dataclass(frozen=True)
class FieldMapping:
    source: str
    target: str
    transform: str | None = None
    args: dict = field(default_factory=dict)
    required: bool = False
    append: bool = False  # allows several sources to accumulate into one list target
    # the mapping applies only to rows whose column holds one of these values
    when: RowSelect | None = None
    # the mapping applies only when no mapping of the same source above it
    # took the row's value
    otherwise: bool = False


@dataclass(frozen=True)
class ResourceTypeMapping:
    """document_type column → resource_type id, or a constant id for the sheet."""

    column: str | None = None
    map: dict[str, str] = field(default_factory=dict)
    default: str | None = None
    constant: str | None = None


@dataclass(frozen=True)
class AuthorColumns:
    prefix: str = "author"
    max: int = 32
    # a column holding the author list as JSON; corporate authors appear only
    # there in some exports (their numbered columns are left blank)
    json_column: str | None = None
    # whether {prefix}N_email is imported, as an identifier (scheme "email")
    # of that author
    emails: bool = False
    # names typed into the given- and family-name columns that are a body,
    # not a person ("Editorial" "Staff"): such an author is an organization
    organizations: tuple[str, ...] = ()


@dataclass(frozen=True)
class ContributorColumns:
    prefix: str
    max: int
    role: str


@dataclass(frozen=True)
class JournalMapping:
    title: str | None = None
    volume: str | None = None
    issue: str | None = None
    issn: str | None = None
    pages_first: str | None = None
    pages_last: str | None = None
    # rows the builder leaves alone: those whose column holds one of the
    # values (a contribution to a book filed among the journal articles)
    unless: RowSelect | None = None


@dataclass(frozen=True)
class ImprintMapping:
    title: str | None = None
    isbn: str | None = None
    place: str | None = None
    pages: str | None = None


@dataclass(frozen=True)
class RowFilter:
    """Keep only rows whose column value is in `keep` (e.g. state = published)."""

    column: str
    keep: tuple[str, ...]


@dataclass(frozen=True)
class RowSelect:
    """Route rows to this sheet block when `column`'s value is in `values`.

    Lets one flat table (e.g. a site-wide Content Inventory) carry several
    mapping groups: rows go to the first block whose select matches; a block
    without a select is the catch-all.
    """

    column: str
    values: tuple[str, ...]


@dataclass(frozen=True)
class DoiPid:
    """Register each record's existing DOI in its `pids` block.

    provider: who registered the DOI ("external" for DOIs minted elsewhere,
    e.g. by a journal's publisher). keep_identifiers leaves the DOI entries in
    metadata.identifiers as well.
    """

    provider: str = "external"
    keep_identifiers: bool = False


@dataclass(frozen=True)
class Defaults:
    record_id_column: str = "context_key"
    # Put before every row's id, with a colon, to make the id its record
    # carries on the server ("bisonworks" → "bisonworks:1234"); "" for none.
    record_id_prefix: str = ""
    url_column: str | None = None
    files_enabled: bool = False
    season_style: str = "edtf-season"
    authors: AuthorColumns = field(default_factory=AuthorColumns)
    doi_pid: DoiPid | None = None
    affiliations: Affiliations | None = None

    def import_id(self, source_id: str) -> str:
        """The id a record carries on the server (its `import-recid`) for the
        id its row has in the spreadsheet; "" for a row with no id."""
        if not self.record_id_prefix or not source_id:
            return source_id
        return f"{self.record_id_prefix}:{source_id}"

    def source_id(self, import_id: str) -> str:
        """The id a row has in the spreadsheet, from the id its record
        carries. An id that does not have the profile's prefix is returned
        as it is."""
        start = f"{self.record_id_prefix}:"
        if self.record_id_prefix and import_id.startswith(start):
            return import_id[len(start):]
        return import_id


@dataclass(frozen=True)
class Affiliations:
    """How creators' affiliations get ROR ids.

    ror_ids: {ror_id: names} — institutions whose id is fixed here, so no
    lookup is ever made for them. ror_lookup: look every other affiliation up
    in the ROR API (cached).
    """

    ror_ids: dict[str, tuple[str, ...]] = field(default_factory=dict)
    ror_lookup: bool = False


@dataclass(frozen=True)
class FileSettings:
    """Where the records' files are, and the columns that tell them apart.

    s3: the archive's location, "s3://bucket/prefix/" (Bepress Archive
    layout: one folder per record, at the path of the record's URL).
    """

    s3: str
    url_column: str = "front_end_url"
    fulltext_column: str = "has_fulltext"
    original_column: str = "native_filename"
    supplemental_column: str = "supplemental_filenames"
    # The column holding the record's public download link. A record with a
    # file but no such link is not downloadable on the source site.
    download_column: str = "download_url"
    # The column that says a record shows a cover image, if the export has
    # one. A record it marks whose own files are all images has its cover as
    # its file: with no download link there was nothing to download, not
    # something withheld, so its files are not restricted.
    cover_column: str | None = None


@dataclass(frozen=True)
class KalturaSettings:
    """Hosts whose recordings are asked of Kaltura itself, by the partner id
    and the entry id in the link."""

    partner_id: str
    hosts: tuple[str, ...]


@dataclass(frozen=True)
class MediaSettings:
    """The column holding the link a record's media was played from."""

    column: str
    kaltura: KalturaSettings | None = None


@dataclass(frozen=True)
class SheetProfile:
    match: str
    resource_type: ResourceTypeMapping | None = None
    fields: tuple[FieldMapping, ...] = ()
    journal: JournalMapping | None = None
    imprint: ImprintMapping | None = None
    contributors: ContributorColumns | None = None
    constants: dict[str, str] = field(default_factory=dict)
    collection: str | None = None
    # A column whose value names each row's collection, so one block writes
    # a file per value; `collection` is then the name for rows with none.
    collection_column: str | None = None
    filter: RowFilter | None = None
    require_columns: tuple[str, ...] = ()
    select: RowSelect | None = None


@dataclass(frozen=True)
class Profile:
    name: str
    defaults: Defaults
    sheets: tuple[SheetProfile, ...]
    signature_columns: tuple[str, ...] = ()
    files: FileSettings | None = None
    media: MediaSettings | None = None

    def match_sheet(
        self, sheet_name: str, columns: tuple[str, ...] | None = None
    ) -> SheetProfile | None:
        """Return the first sheet profile whose match pattern fits, else None.

        When `columns` is given, a sheet profile with `require_columns` only
        matches if every required column is present — this keeps legend sheets
        (e.g. an inventory export's "Field Names" list) out of the conversion.
        """
        matches = self.match_sheets(sheet_name, columns)
        return matches[0] if matches else None

    def match_sheets(
        self, sheet_name: str, columns: tuple[str, ...] | None = None
    ) -> tuple[SheetProfile, ...]:
        """Every sheet block that fits this sheet, in profile order.

        A table may be routed across several blocks: each row goes to the
        first block whose `select` matches it; a block without a select is
        the catch-all.
        """
        return tuple(
            sheet
            for sheet in self.sheets
            if fnmatch.fnmatchcase(sheet_name, sheet.match)
            and (columns is None or set(sheet.require_columns) <= set(columns))
        )


def detect_profile(
    workbook, profile_dir: str | Path, known_transforms: set[str] | None = None
) -> Path | None:
    """Return the path of the profile in `profile_dir` whose format signature
    matches the workbook, else None.

    A profile declares its signature as `signature_columns` in its [profile]
    head; the format is recognized when any sheet carries all of them.
    """
    for path in sorted(Path(profile_dir).glob("*.toml")):
        try:
            profile = load_profile(path, known_transforms=known_transforms)
        except ProfileError:
            continue
        if not profile.signature_columns:
            continue
        signature = set(profile.signature_columns)
        if any(signature <= set(table.columns) for table in workbook.tables):
            return path
    return None


def load_profile(path: str | Path, known_transforms: set[str] | None = None) -> Profile:
    """Load and validate a TOML profile. Raises ProfileError with context."""
    path = Path(path)
    try:
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ProfileError(f"{path}: invalid TOML: {exc}") from exc

    head = data.get("profile", {})
    name = head.get("name")
    if not name:
        raise ProfileError(f"{path}: [profile] section with a 'name' key is required")

    defaults = _parse_defaults(data.get("defaults", {}), path)
    sheets = tuple(
        _parse_sheet(path, i, raw, known_transforms)
        for i, raw in enumerate(data.get("sheet", []))
    )
    return Profile(
        name=name,
        defaults=defaults,
        sheets=sheets,
        signature_columns=tuple(head.get("signature_columns", [])),
        files=_parse_files(data.get("files"), path),
        media=_parse_media(data.get("media"), path),
    )


def _parse_media(raw: dict | None, path: Path) -> MediaSettings | None:
    if raw is None:
        return None
    column = raw.get("column")
    if not isinstance(column, str) or not column.strip():
        raise ProfileError(
            f"{path}: [media] needs column = \"…\", the column holding the link each "
            f"record's media was played from (got {column!r})"
        )
    kaltura = raw.get("kaltura")
    if kaltura is None:
        return MediaSettings(column=column)
    partner = kaltura.get("partner_id")
    if isinstance(partner, bool) or not isinstance(partner, (str, int)) or not str(partner):
        raise ProfileError(
            f"{path}: [media.kaltura] needs partner_id, the institution's Kaltura "
            f"partner number (got {partner!r})"
        )
    hosts = kaltura.get("hosts")
    if (
        not isinstance(hosts, list) or not hosts
        or not all(isinstance(host, str) and host.strip() for host in hosts)
    ):
        raise ProfileError(
            f"{path}: [media.kaltura] needs hosts, the list of sites whose recordings "
            f"are asked of Kaltura (got {hosts!r})"
        )
    return MediaSettings(
        column=column,
        kaltura=KalturaSettings(
            partner_id=str(partner), hosts=tuple(host.strip().lower() for host in hosts)
        ),
    )


def _parse_files(raw: dict | None, path: Path) -> FileSettings | None:
    if raw is None:
        return None
    location = raw.get("s3")
    if not isinstance(location, str) or not re.fullmatch(r"s3://[^/\s]+(/.*)?", location):
        raise ProfileError(
            f"{path}: [files] needs s3 = \"s3://bucket/prefix/\", the location of "
            f"the archive holding the records' files (got {location!r})"
        )
    columns = {
        name: raw[name]
        for name in (
            "url_column", "fulltext_column", "original_column", "supplemental_column",
            "download_column", "cover_column",
        )
        if name in raw
    }
    return FileSettings(s3=location.rstrip("/") + "/", **columns)


def _parse_affiliations(raw: dict | None, path: Path) -> Affiliations | None:
    if raw is None:
        return None
    ror_ids = {}
    for ror_id, names in raw.get("ror_ids", {}).items():
        if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
            raise ProfileError(
                f"{path}: [defaults.affiliations.ror_ids] {ror_id!r} must list the "
                "names the institution goes by"
            )
        ror_ids[ror_id] = tuple(names)
    return Affiliations(
        ror_ids=ror_ids,
        ror_lookup=bool(raw.get("ror_lookup", False)),
    )


def _parse_defaults(raw: dict, path: Path) -> Defaults:
    authors_raw = raw.get("author_columns", {})
    doi_pid_raw = raw.get("doi_pid")
    doi_pid = None
    if doi_pid_raw is not None:
        doi_pid = DoiPid(
            provider=doi_pid_raw.get("provider", "external"),
            keep_identifiers=doi_pid_raw.get("keep_identifiers", False),
        )
    record_id = raw.get("record_id", {})
    prefix = record_id.get("prefix")
    if prefix is not None and not (
        isinstance(prefix, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", prefix)
    ):
        raise ProfileError(
            f"{path}: [defaults] record_id.prefix must be one word of letters, digits, "
            f"dots, dashes and underscores, beginning with a letter or a digit (it is "
            f"joined to each row's id with a colon), not {prefix!r}"
        )
    return Defaults(
        record_id_column=record_id.get("column", "context_key"),
        record_id_prefix=prefix or "",
        url_column=raw.get("url_identifier", {}).get("column"),
        files_enabled=raw.get("files_enabled", False),
        season_style=raw.get("season_style", "edtf-season"),
        authors=AuthorColumns(
            prefix=authors_raw.get("prefix", "author"),
            max=authors_raw.get("max", 32),
            json_column=authors_raw.get("json_column"),
            emails=bool(authors_raw.get("emails", False)),
            organizations=tuple(authors_raw.get("organizations", ())),
        ),
        doi_pid=doi_pid,
        affiliations=_parse_affiliations(raw.get("affiliations"), path),
    )


def _parse_when(where: str, source: str, f_raw: dict) -> RowSelect | None:
    if "when" not in f_raw:
        return None
    w_raw = f_raw["when"]
    values = w_raw.get("values") if isinstance(w_raw, dict) else None
    if (
        not isinstance(w_raw, dict)
        or not isinstance(w_raw.get("column"), str)
        or not w_raw["column"]
        or not isinstance(values, list)
        or not values
    ):
        raise ProfileError(
            f"{where}: 'when' on the field for {source!r} needs a 'column' and a "
            "non-empty 'values' list"
        )
    return RowSelect(column=w_raw["column"], values=tuple(str(v) for v in values))


def _parse_unless(where: str, j_raw: dict) -> RowSelect | None:
    if "unless" not in j_raw:
        return None
    u_raw = j_raw["unless"]
    values = u_raw.get("values") if isinstance(u_raw, dict) else None
    if (
        not isinstance(u_raw, dict)
        or not isinstance(u_raw.get("column"), str)
        or not u_raw["column"]
        or not isinstance(values, list)
        or not values
    ):
        raise ProfileError(
            f"{where}: 'unless' on the journal needs a 'column' and a non-empty 'values' list"
        )
    return RowSelect(column=u_raw["column"], values=tuple(str(v) for v in values))


def _parse_otherwise(where: str, source: str, f_raw: dict) -> bool:
    otherwise = f_raw.get("otherwise", False)
    if not isinstance(otherwise, bool):
        raise ProfileError(
            f"{where}: 'otherwise' on the field for {source!r} must be true or false"
        )
    return otherwise


def _parse_sheet(
    path: Path, index: int, raw: dict, known_transforms: set[str] | None
) -> SheetProfile:
    where = f"{path}: [[sheet]] #{index + 1}"
    match = raw.get("match")
    if not match:
        raise ProfileError(f"{where}: 'match' is required")
    named_by = raw.get("collection_column")
    if named_by is not None and (not isinstance(named_by, str) or not named_by.strip()):
        raise ProfileError(
            f"{where}: collection_column must be the name of the column whose value "
            f"names each row's collection (got {named_by!r})"
        )

    fields = []
    target_appends: dict[str, bool] = {}
    for f_raw in raw.get("field", []):
        source, target = f_raw.get("source"), f_raw.get("target")
        if not source or not target:
            raise ProfileError(f"{where}: every field needs 'source' and 'target'")
        if not target.startswith("/"):
            raise ProfileError(f"{where}: target {target!r} must be a JSON pointer starting with '/'")
        append = f_raw.get("append", False) or target == NOTES
        if target in target_appends and not (append and target_appends[target]):
            raise ProfileError(
                f"{where}: duplicate target {target!r} — every field sharing a target "
                "must declare append = true"
            )
        target_appends[target] = append
        transform = f_raw.get("transform")
        if transform and known_transforms is not None and transform not in known_transforms:
            raise ProfileError(f"{where}: unknown transform {transform!r} for source {source!r}")
        fields.append(
            FieldMapping(
                source=source,
                target=target,
                transform=transform,
                args=dict(f_raw.get("args", {})),
                required=f_raw.get("required", False),
                append=append,
                when=_parse_when(where, source, f_raw),
                otherwise=_parse_otherwise(where, source, f_raw),
            )
        )

    resource_type = None
    if "resource_type" in raw:
        rt_raw = raw["resource_type"]
        resource_type = ResourceTypeMapping(
            column=rt_raw.get("column"),
            map=dict(rt_raw.get("map", {})),
            default=rt_raw.get("default"),
            constant=rt_raw.get("constant"),
        )
        if not resource_type.column and not resource_type.constant:
            raise ProfileError(f"{where}: resource_type needs a 'column' or a 'constant'")

    journal = None
    if "journal" in raw:
        j_raw = raw["journal"]
        pages = j_raw.get("pages", {})
        journal = JournalMapping(
            title=j_raw.get("title"),
            volume=j_raw.get("volume"),
            issue=j_raw.get("issue"),
            issn=j_raw.get("issn"),
            pages_first=pages.get("first"),
            pages_last=pages.get("last"),
            unless=_parse_unless(where, j_raw),
        )

    imprint = None
    if "imprint" in raw:
        i_raw = raw["imprint"]
        imprint = ImprintMapping(
            title=i_raw.get("title"),
            isbn=i_raw.get("isbn"),
            place=i_raw.get("place"),
            pages=i_raw.get("pages"),
        )

    contributors = None
    if "contributors" in raw:
        c_raw = raw["contributors"]
        if not c_raw.get("prefix") or not c_raw.get("role"):
            raise ProfileError(f"{where}: contributors needs 'prefix' and 'role'")
        contributors = ContributorColumns(
            prefix=c_raw["prefix"],
            max=c_raw.get("max", 5),
            role=c_raw["role"],
        )

    row_filter = None
    if "filter" in raw:
        f_raw = raw["filter"]
        if not f_raw.get("column") or not f_raw.get("keep"):
            raise ProfileError(f"{where}: filter needs 'column' and a 'keep' list")
        row_filter = RowFilter(column=f_raw["column"], keep=tuple(f_raw["keep"]))

    select = None
    if "select" in raw:
        s_raw = raw["select"]
        if not s_raw.get("column") or not s_raw.get("values"):
            raise ProfileError(f"{where}: select needs 'column' and a 'values' list")
        select = RowSelect(column=s_raw["column"], values=tuple(s_raw["values"]))

    constants = dict(raw.get("constants", {}))
    for pointer in constants:
        if not pointer.startswith("/"):
            raise ProfileError(
                f"{where}: constant key {pointer!r} must be a JSON pointer starting with '/'"
            )

    return SheetProfile(
        match=match,
        resource_type=resource_type,
        fields=tuple(fields),
        journal=journal,
        imprint=imprint,
        contributors=contributors,
        constants=constants,
        collection=raw.get("collection"),
        collection_column=raw.get("collection_column"),
        filter=row_filter,
        require_columns=tuple(raw.get("require_columns", [])),
        select=select,
    )
