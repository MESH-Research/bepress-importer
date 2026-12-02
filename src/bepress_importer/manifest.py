"""An institution's import manifest: the server, the collection tree, and the
settings of every conversion and upload.

A manifest is TOML. Reading one checks everything that can be checked
without touching the disk or the network, and reports every problem at
once. The API key is never in a manifest: only where to read it from.
"""

from __future__ import annotations

import datetime
import re
import tomllib
from dataclasses import dataclass, fields, replace
from pathlib import Path

from bepress_importer.record_files import parse_size

SCHEMA_VERSION = 1
SLUG_MAX = 100
_SLUG = re.compile(r"[a-z0-9_-]+")


class ManifestError(Exception):
    """The manifest cannot be used; `problems` says why, one line each."""

    def __init__(self, problems: list[str], partial: Manifest | None = None) -> None:
        self.problems = list(problems)
        # As much of the manifest as could be read, for checks that can still
        # be made (the files it names); never to be run.
        self.partial = partial
        super().__init__("\n".join(self.problems))


@dataclass(frozen=True)
class ConvertSettings:
    """The options of `convert`."""

    profile: str | None = None
    as_of: str | None = None
    files_listing: str | None = None
    no_files: bool = False
    cover_page_pdfs: bool = False
    size_limit: str | None = None
    sheets: tuple[str, ...] = ()
    ror_cache: str = "ror-cache.sqlite3"
    ror_lookup: bool = True
    # Media behind the profile's media column: where it is downloaded to,
    # whether anything is fetched, whether links without a file are asked
    # about again, and where yt-dlp is kept.
    media_cache: str = "media-cache"
    media_fetch: bool = True
    media_recheck: bool = False
    tools: str = "tools"


@dataclass(frozen=True)
class UploadSettings:
    """The options of `upload-client`."""

    all_or_none: bool = True
    notify_record_owners: bool = False
    # The server takes at most 10 MiB of metadata in one request, so a
    # manifest run always sends a collection in batches.
    batch: int | None = 100
    batch_bytes: str = "1GB"
    file_cache: str = "file-cache"
    held_back: str = "held-back-files"
    debug: bool = False


@dataclass(frozen=True)
class CollectionAccess:
    """A collection's access settings, and what its records are given."""

    visibility: str = "public"
    member_policy: str = "closed"
    record_submission_policy: str = "closed"
    review_policy: str = "closed"
    members_visibility: str | None = None
    # "restricted": every record converted for the collection has its files restricted.
    files: str | None = None

    def for_server(self) -> dict[str, str]:
        """The `access` object sent when the collection is created."""
        access = {
            "visibility": self.visibility,
            "member_policy": self.member_policy,
            "record_submission_policy": self.record_submission_policy,
            "review_policy": self.review_policy,
        }
        if self.members_visibility is not None:
            access["members_visibility"] = self.members_visibility
        return access


@dataclass(frozen=True)
class CollectionSpec:
    """One collection of the manifest. `slug` and `parent` carry the prefix."""

    name: str
    slug: str
    parent: str | None = None
    file: str | None = None
    access: CollectionAccess = CollectionAccess()
    convert: ConvertSettings = ConvertSettings()
    upload: UploadSettings = UploadSettings()


@dataclass(frozen=True)
class Manifest:
    name: str
    output: str
    api_url: str | None = None
    api_key_file: str | None = None
    api_key_env: str | None = None
    # Flattened: every collection after its parent, otherwise in manifest order.
    collections: tuple[CollectionSpec, ...] = ()


def full_slug(slug: str, prefix: str | None) -> str:
    """The slug as it is on the server: with the institution's prefix in front,
    unless it is the prefix or already starts with it."""
    if not prefix or slug == prefix or slug.startswith(f"{prefix}-"):
        return slug
    return f"{prefix}-{slug}"


_ACCESS_VALUES = {
    "visibility": ("public", "restricted"),
    "members_visibility": ("public", "restricted"),
    "member_policy": ("open", "closed"),
    "record_submission_policy": ("open", "closed"),
    "review_policy": ("open", "closed", "members"),
    "files": ("restricted",),
}
_MANIFEST_KEYS = ("name", "schema_version", "slug_prefix", "output")
_SERVER_KEYS = ("url", "api_key_file", "api_key_env")
_COLLECTION_KEYS = ("name", "slug", "file", "access", "convert", "upload", "subcollection")
_TOP_KEYS = ("manifest", "server", "convert", "upload", "collection")
_SIZES = ("size_limit", "batch_bytes")
# What _setting returns for a value it refused (None is a real value for some).
_WRONG = object()


def _table(value: object, where: str, problems: list[str]) -> dict:
    """A table of the manifest, or an empty one (with a problem) if it is not a table."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        problems.append(f"{where} must be a table")
        return {}
    return value


def _unknown(table: dict, known: tuple[str, ...], where: str, problems: list[str]) -> None:
    for key in table:
        if key not in known:
            problems.append(
                f"{where}: unknown key {key!r} (known keys: {', '.join(known)})"
            )


def _text(table: dict, key: str, where: str, problems: list[str],
          required: bool = False) -> str | None:
    value = table.get(key)
    if value is None:
        if required:
            problems.append(f"{where}: {key} is required")
        return None
    if not isinstance(value, str) or not value.strip():
        problems.append(f"{where}: {key} must be a non-empty string")
        return None
    return value


def _setting(key: str, value: object, default: object, where: str,
             problems: list[str]) -> object:
    """One convert or upload setting, checked against the kind its default has."""
    wrong = _WRONG
    if key in _SIZES:
        if isinstance(value, int) and not isinstance(value, bool):
            value = str(value)
        if not isinstance(value, str):
            problems.append(f"{where}: {key}: {value!r} is not a size")
            return wrong
        try:
            parse_size(value)
        except ValueError as exc:
            problems.append(f"{where}: {key}: {exc}")
            return wrong
        return value
    if key == "as_of":
        if isinstance(value, datetime.date) and not isinstance(value, datetime.datetime):
            return value.isoformat()
        try:
            datetime.date.fromisoformat(value if isinstance(value, str) else "")
        except ValueError:
            problems.append(f"{where}: as_of must be a date such as 2026-11-26")
            return wrong
        return value
    if key == "batch":
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            problems.append(f"{where}: batch must be a whole number of records, 1 or more")
            return wrong
        return value
    if key == "sheets":
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            problems.append(f"{where}: sheets must be a list of sheet names")
            return wrong
        return tuple(value)
    if isinstance(default, bool):
        if not isinstance(value, bool):
            problems.append(f"{where}: {key} must be true or false")
            return wrong
        return value
    if not isinstance(value, str) or not value.strip():
        problems.append(f"{where}: {key} must be a non-empty string")
        return wrong
    return value


def _settings(base, table: dict, where: str, problems: list[str]):
    """`base` with the table's settings laid over it, key by key."""
    known = tuple(field.name for field in fields(base))
    _unknown(table, known, where, problems)
    changes = {}
    for key in known:
        if key in table:
            value = _setting(key, table[key], getattr(base, key), where, problems)
            if value is not _WRONG:
                changes[key] = value
    return replace(base, **changes)


def _access(table: dict, where: str, problems: list[str]) -> CollectionAccess:
    _unknown(table, tuple(_ACCESS_VALUES), where, problems)
    chosen = {}
    for key, allowed in _ACCESS_VALUES.items():
        if key not in table:
            continue
        if table[key] in allowed and isinstance(table[key], str):
            chosen[key] = table[key]
        else:
            problems.append(
                f"{where}: {key} must be {' or '.join(repr(a) for a in allowed)}"
            )
    return CollectionAccess(**chosen)


def _collections(entries: object, where: str, parent: str | None, prefix: str | None,
                 convert: ConvertSettings, upload: UploadSettings,
                 problems: list[str]) -> list[CollectionSpec]:
    """The collections of one level and everything below them, parents first."""
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        problems.append(f"{where} must be written as [[{where}]] tables")
        return []
    found: list[CollectionSpec] = []
    for number, entry in enumerate(entries, start=1):
        name = entry.get("name") if isinstance(entry.get("name"), str) else None
        label = f"collection {name!r}" if name else f"{where} number {number}"
        _unknown(entry, _COLLECTION_KEYS, label, problems)
        name = _text(entry, "name", label, problems, required=True)
        slug = entry.get("slug")
        if slug is None:
            problems.append(f"{label}: slug is required")
        elif not isinstance(slug, str) or not _SLUG.fullmatch(slug):
            problems.append(
                f"{label}: slug {slug!r} is not a slug (lower-case letters, digits, "
                "hyphens and underscores only)"
            )
            slug = None
        else:
            slug = full_slug(slug, prefix)
            if len(slug) > SLUG_MAX:
                problems.append(
                    f"{label}: slug {slug!r} is longer than {SLUG_MAX} characters"
                )
        own_convert = _settings(
            convert, _table(entry.get("convert"), f"{label} convert", problems),
            f"{label} convert", problems,
        )
        own_upload = _settings(
            upload, _table(entry.get("upload"), f"{label} upload", problems),
            f"{label} upload", problems,
        )
        access = _access(
            _table(entry.get("access"), f"{label} access", problems), f"{label} access",
            problems,
        )
        file = _text(entry, "file", label, problems)
        if file and own_convert.profile is None:
            problems.append(
                f"{label}: it has a file to convert but no profile; give one in "
                "[convert] or in the collection's own convert table"
            )
        spec = CollectionSpec(
            name=name or "", slug=slug or "", parent=parent, file=file, access=access,
            convert=own_convert, upload=own_upload,
        )
        found.append(spec)
        if "subcollection" in entry:
            found += _collections(
                entry["subcollection"], "subcollection", spec.slug or None, prefix,
                convert, upload, problems,
            )
    return found


def load_manifest(path: str | Path) -> Manifest:
    """Read and check a manifest; raises ManifestError naming every problem."""
    path = Path(path)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ManifestError([f"{path}: cannot be read ({exc.strerror or exc})"]) from exc
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ManifestError([f"{path}: not valid TOML ({exc})"]) from exc

    problems: list[str] = []
    _unknown(data, _TOP_KEYS, "the manifest", problems)
    about = _table(data.get("manifest"), "[manifest]", problems)
    _unknown(about, _MANIFEST_KEYS, "[manifest]", problems)
    name = _text(about, "name", "[manifest]", problems, required=True)
    output = _text(about, "output", "[manifest]", problems, required=True)
    prefix = _text(about, "slug_prefix", "[manifest]", problems)
    if prefix is not None and not _SLUG.fullmatch(prefix):
        problems.append(
            f"[manifest]: slug_prefix {prefix!r} is not a slug (lower-case letters, "
            "digits, hyphens and underscores only)"
        )
    if about.get("schema_version") != SCHEMA_VERSION:
        problems.append(
            f"[manifest]: schema_version must be {SCHEMA_VERSION} "
            f"(found {about.get('schema_version')!r})"
        )

    server = _table(data.get("server"), "[server]", problems)
    _unknown(server, _SERVER_KEYS, "[server]", problems)
    api_url = _text(server, "url", "[server]", problems)
    api_key_file = _text(server, "api_key_file", "[server]", problems)
    api_key_env = _text(server, "api_key_env", "[server]", problems)

    convert = _settings(
        ConvertSettings(), _table(data.get("convert"), "[convert]", problems),
        "[convert]", problems,
    )
    upload = _settings(
        UploadSettings(), _table(data.get("upload"), "[upload]", problems),
        "[upload]", problems,
    )
    if "collection" not in data:
        problems.append("the manifest names no collection: add a [[collection]] table")
        collections: list[CollectionSpec] = []
    else:
        collections = _collections(
            data["collection"], "collection", None, prefix, convert, upload, problems
        )
    seen: set[str] = set()
    for spec in collections:
        if spec.slug and spec.slug in seen:
            problems.append(f"the slug {spec.slug!r} is used by more than one collection")
        seen.add(spec.slug)

    manifest = Manifest(
        name=name or "", output=output or "", api_url=api_url,
        api_key_file=api_key_file, api_key_env=api_key_env,
        collections=tuple(collections),
    )
    if problems:
        raise ManifestError(problems, partial=manifest)
    return manifest


def expand(path: str) -> Path:
    """A path of the manifest as a place on disk (`~` is the home directory)."""
    return Path(path).expanduser()


def missing_paths(manifest: Manifest) -> list[str]:
    """One line for each file the manifest names that is not there."""
    wanted: dict[str, str] = {}
    if manifest.api_key_file:
        wanted[manifest.api_key_file] = "the API key file"
    for spec in manifest.collections:
        if not spec.file:
            continue
        wanted.setdefault(spec.file, f"the workbook of collection {spec.name!r}")
        if spec.convert.profile:
            wanted.setdefault(spec.convert.profile, f"the profile of collection {spec.name!r}")
        if spec.convert.files_listing:
            wanted.setdefault(
                spec.convert.files_listing, f"the files listing of collection {spec.name!r}"
            )
    return [
        f"{what} is not a file: {path}"
        for path, what in wanted.items()
        if not expand(path).is_file()
    ]
