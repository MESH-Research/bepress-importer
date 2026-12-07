"""A KC Works record as labelled, readable fields, for a person to check."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from urllib.parse import quote

from bepress_importer.testing.explain import (
    ACCESS,
    CONTRIBUTORS,
    CREATORS,
    DOI,
    FILES,
    IDENTIFIERS,
    IMPORT_ID,
    IMPRINT,
    JOURNAL,
    RESOURCE_TYPE,
)

CREATED = "/created"
_TAGS = "/custom_fields/kcr:user_defined_tags"
_DISCIPLINE = "/custom_fields/kcr:discipline"
_DEPARTMENT = "/custom_fields/kcr:institution_department"

_LABELS = {
    "/metadata/title": "Title",
    RESOURCE_TYPE: "Record type",
    CREATORS: "Creators",
    CONTRIBUTORS: "Contributors",
    "/metadata/publication_date": "Publication date",
    "/created": "Created",
    "/metadata/publisher": "Publisher",
    "/metadata/description": "Description",
    "/metadata/additional_descriptions": "Additional descriptions",
    JOURNAL: "Journal",
    IMPRINT: "Imprint",
    IDENTIFIERS: "Identifiers",
    DOI: "DOI",
    IMPORT_ID: "Import id",
    "/metadata/rights": "Rights",
    "/metadata/copyright": "Copyright",
    "/metadata/languages": "Languages",
    "/metadata/subjects": "Subjects",
    _TAGS: "Tags",
    _DISCIPLINE: "Discipline",
    _DEPARTMENT: "Department",
    FILES: "Files",
    ACCESS: "Access",
}

# The order a record is read in. A field not named here comes after these;
# access is always last.
_ORDER = (
    "/metadata/title",
    RESOURCE_TYPE,
    CREATORS,
    CONTRIBUTORS,
    "/metadata/publication_date",
    "/created",
    "/metadata/publisher",
    "/metadata/description",
    "/metadata/additional_descriptions",
    JOURNAL,
    IMPRINT,
    "/custom_fields/thesis:thesis",
    "/custom_fields/meeting:meeting",
    IDENTIFIERS,
    DOI,
    IMPORT_ID,
    "/metadata/related_identifiers",
    "/metadata/rights",
    "/metadata/copyright",
    "/metadata/languages",
    "/metadata/subjects",
    _TAGS,
    _DISCIPLINE,
    _DEPARTMENT,
)

_ACRONYMS = {"issn": "ISSN", "isbn": "ISBN", "url": "URL", "doi": "DOI", "orcid": "ORCID",
             "ror": "ROR", "isni": "ISNI", "gnd": "GND"}
_LINK_RE = re.compile(r"https?://\S+")
_ROR_RE = re.compile(r"0[a-hj-km-np-tv-z0-9]{6}[0-9]{2}")

_RESTRICTED_UNLISTED = (
    "The files of this record are restricted, so they are not listed here. "
    "To see them you need a login on the server."
)
_RESTRICTED_LISTED = (
    "The files of this record are restricted: to open them you need a login on the "
    "server that is allowed to see them."
)
_NO_FILES = "This record has no files."
_UNLISTED = "The server does not list the files of this record."


def _words(key: str) -> str:
    """A name a person can read, from a key: "kcr:some_field" → "Some field"."""
    name = key.rsplit(":", 1)[-1]
    if name.lower() in _ACRONYMS:
        return _ACRONYMS[name.lower()]
    words = re.sub(r"[_\-]+", " ", name).strip()
    return words[:1].upper() + words[1:]


def label_for(pointer: str) -> str:
    """The name a tester sees for a field: "/metadata/title" → "Title".

    A pointer with no label of its own gets one made from its last part
    ("/custom_fields/kcr:some_field" → "Some field").
    """
    if pointer in _LABELS:
        return _LABELS[pointer]
    return _words(pointer.rstrip("/").rsplit("/", 1)[-1])


def _table(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _named(value: dict) -> str:
    """The English name of a vocabulary entry ({"id", "title": {"en"}}), its
    id when that is all it has, else ""."""
    title = value.get("title")
    if isinstance(title, dict):
        name = title.get("en") or next((v for v in title.values() if isinstance(v, str)), "")
        if isinstance(name, str) and name:
            return name
    if set(value) == {"id"}:
        return _text(value["id"])
    return ""


# What a vocabulary keeps beside an entry's name, which nobody checks.
_BOOKKEEPING = frozenset({"id", "props", "icon", "tags"})


def _is_a_name(value: dict) -> bool:
    """Whether a table is a name and nothing else a person would read: a
    vocabulary entry, whatever bookkeeping comes with it. An award's number
    or a licence's own description and link are more than a name."""
    if not _named(value):
        return False
    more = set(value) - {"title"} - _BOOKKEEPING
    if "id" in value:
        # a vocabulary's note on its own entry
        more.discard("description")
    return not more


def _text(value: object) -> str:
    """Anything the server holds, flattened to text a person can read."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return ", ".join(text for item in value if (text := _text(item)))
    if isinstance(value, dict):
        if _is_a_name(value):
            return _named(value)
        if set(value) == {"en"} and isinstance(value["en"], str):
            return value["en"]  # a text given in English only
        # a table's title first, then its other parts
        name = _named(value)
        rest = "; ".join(
            f"{_words(str(key))}: {text}"
            for key in sorted(value, key=str)
            if not (name and key == "title") and (text := _text(value[key]))
        )
        return "; ".join(part for part in (name, rest) if part)
    return str(value)


def _link(text: str) -> str | None:
    """The text itself when all of it is a web address."""
    text = text.strip()
    return text if _LINK_RE.fullmatch(text) else None


def _value(text: str, url: str | None = None) -> dict:
    return {"text": text, "url": url or _link(text)}


def _one(text: str, url: str | None = None) -> list[dict]:
    """A value, unless there is nothing to show."""
    return [_value(text, url)] if text.strip() else []


def _parts(value: dict, first: tuple[str, ...] = ()) -> list[dict]:
    """One value for each part of a table ("Volume: 12"): the parts named in
    `first` in that order, then the others in name order."""
    keys = [key for key in first if key in value]
    keys += sorted((key for key in value if key not in first), key=str)
    values = []
    for key in keys:
        text = _text(value[key])
        if text.strip():
            values.append(_value(f"{_words(str(key))}: {text}", _link(text)))
    return values


def _values(value: object) -> list[dict]:
    """Any part of a record: one value for each item of a list or each part
    of a table, one value for anything else."""
    if isinstance(value, list):
        return [found for item in value for found in _one(_text(item))]
    if isinstance(value, dict) and not _is_a_name(value) and set(value) != {"en"}:
        return _parts(value, ("title",) if _named(value) else ())
    return _one(_text(value))


def _rest(entry: dict, known: tuple[str, ...]) -> str:
    """The parts of an entry the reader of it does not know, as text."""
    return _text({key: value for key, value in entry.items() if key not in known})


def _joined(*parts: str) -> str:
    return " — ".join(part for part in parts if part.strip())


def _each(render: Callable[[dict], list[dict]]) -> Callable[[object], list[dict]]:
    """A reader of a list of tables that still shows what is not one."""

    def read(value: object) -> list[dict]:
        if not isinstance(value, list):
            return _values(value)
        return [
            found
            for item in value
            for found in (render(item) if isinstance(item, dict) else _one(_text(item)))
        ]

    return read


def _identifier_link(scheme: str, identifier: str) -> str | None:
    if link := _link(identifier):
        return link
    scheme, identifier = scheme.lower(), identifier.strip()
    if not identifier:
        return None
    if scheme == "doi":
        return f"https://doi.org/{identifier}"
    if scheme == "orcid":
        return f"https://orcid.org/{identifier}"
    if scheme == "ror":
        return f"https://ror.org/{identifier}"
    return None


def _affiliation_link(affiliation: dict) -> str | None:
    for entry in affiliation.get("identifiers") or []:
        if not isinstance(entry, dict) or _text(entry.get("scheme")).lower() != "ror":
            continue
        if link := _identifier_link("ror", _text(entry.get("identifier"))):
            return link
    own = affiliation.get("id")
    if isinstance(own, str) and _ROR_RE.fullmatch(own):
        return f"https://ror.org/{own}"
    return None


def _person(entry: dict) -> list[dict]:
    """A creator or contributor: "Name — Role — Affiliation", linked to the
    person's ORCID record or, failing that, the institution's ROR record."""
    person = entry.get("person_or_org")
    identifiers: list[str] = []
    link = None
    if isinstance(person, dict):
        name = _text(person.get("name")) or ", ".join(
            part for part in (_text(person.get("family_name")), _text(person.get("given_name")))
            if part
        )
        for identifier in person.get("identifiers") or []:
            if not isinstance(identifier, dict):
                identifiers.append(_text(identifier))
                continue
            scheme = _text(identifier.get("scheme"))
            number = _text(identifier.get("identifier"))
            identifiers.append(" ".join(part for part in (_words(scheme), number) if part))
            link = link or _identifier_link(scheme, number)
    else:
        name = _text(person)
    role = entry.get("role")
    role_name = (_named(role) or _text(role.get("id"))) if isinstance(role, dict) else _text(role)
    affiliations = entry.get("affiliations")
    places = []
    for affiliation in affiliations if isinstance(affiliations, list) else []:
        if isinstance(affiliation, dict):
            places.append(_text(affiliation.get("name")) or _text(affiliation.get("id")))
            link = link or _affiliation_link(affiliation)
        else:
            places.append(_text(affiliation))
    rest = _rest(entry, ("person_or_org", "role", "affiliations"))
    text = _joined(name, role_name, "; ".join(p for p in places if p), *identifiers, rest)
    return _one(text, link)


def _identifier(entry: dict) -> list[dict]:
    """An identifier: "scheme: value", linked when it is an address or a DOI.
    A related identifier says first how it is related."""
    scheme, identifier = _text(entry.get("scheme")), _text(entry.get("identifier"))
    named = f"{scheme}: {identifier}" if scheme and identifier else scheme or identifier
    relation = entry.get("relation_type")
    relation_name = (
        (_named(relation) or _text(relation.get("id"))) if isinstance(relation, dict)
        else _text(relation)
    )
    rest = _rest(entry, ("scheme", "identifier", "relation_type"))
    return _one(_joined(relation_name, named, rest), _identifier_link(scheme, identifier))


def _right(entry: dict) -> list[dict]:
    """A licence by its English name, linked to its text; one that is not a
    vocabulary's is shown with whatever else it says of itself."""
    props = _table(entry.get("props"))
    link = _link(_text(props.get("url"))) or _link(_text(entry.get("link")))
    if _named(entry):
        return _one(_text(entry), link)
    return _one(_text(entry.get("id")) or _text(entry), link)


def _additional_description(entry: dict) -> list[dict]:
    kind = entry.get("type")
    kind_name = (_named(kind) or _text(kind.get("id"))) if isinstance(kind, dict) else _text(kind)
    description = _text(entry.get("description"))
    text = f"{kind_name}: {description}" if kind_name and description else kind_name or description
    return _one(_joined(text, _rest(entry, ("type", "description"))))


def _subject(entry: dict) -> list[dict]:
    own = _text(entry.get("id"))
    return _one(_text(entry.get("subject")) or _named(entry) or own or _text(entry), _link(own))


def _ordered(*first: str) -> Callable[[object], list[dict]]:
    def read(value: object) -> list[dict]:
        return _parts(value, first) if isinstance(value, dict) else _values(value)

    return read


_REGISTERED_ELSEWHERE = "Registered elsewhere (not by KC Works)"


def _doi(value: object) -> list[dict]:
    """The record's DOI, linked to its resolver, and whether it was kept from
    elsewhere. Who the server registers its own DOIs with is not shown."""
    if not isinstance(value, dict):
        text = _text(value)
        return _one(text, _identifier_link("doi", text))
    identifier = _text(value.get("identifier"))
    if not identifier.strip():
        return _parts(value)  # not a shape anybody has seen: show what is there
    values = _one(identifier, _identifier_link("doi", identifier))
    if value.get("provider") == "external":
        values.append({"text": _REGISTERED_ELSEWHERE, "url": None})
    return values


def _access(value: object) -> list[dict]:
    """Who may see the record and its files, and any embargo."""
    if not isinstance(value, dict):
        return _values(value)
    values = _parts({key: value[key] for key in ("record", "files") if key in value},
                    ("record", "files"))
    embargo = value.get("embargo")
    if isinstance(embargo, dict):
        until = _text(embargo.get("until"))
        if embargo.get("active"):
            values += _one(f"Embargo: until {until}" if until else "Embargo: active")
        else:
            values += _one(f"Embargo: none (was until {until})" if until else "Embargo: none")
        if reason := _text(embargo.get("reason")):
            values += _one(f"Embargo reason: {reason}")
        if rest := _rest(embargo, ("active", "until", "reason")):
            values += _one(f"Embargo: {rest}")
    elif embargo is not None:
        values += _one(f"Embargo: {_text(embargo)}")
    return values + _parts(
        {key: part for key, part in value.items() if key not in ("record", "files", "embargo")}
    )


def _notes(value: object) -> list[dict]:
    """The record's notes. The importer keeps them as a JSON object, one key
    for each column it kept: each key is a value ("manuscript_id: 1321").
    Notes that are not such an object are shown as written."""
    try:
        held = json.loads(value) if isinstance(value, str) else None
    except ValueError:
        held = None
    if not isinstance(held, dict):
        return _values(value)
    return [
        shown for key, note in held.items()
        if (text := _text(note)) for shown in _one(f"{key}: {text}")
    ]


# How the parts that are not plain text or plain lists are read.
_READERS: dict[str, Callable[[object], list[dict]]] = {
    "/custom_fields/kcr:notes": _notes,
    CREATORS: _each(_person),
    CONTRIBUTORS: _each(_person),
    IDENTIFIERS: _each(_identifier),
    "/metadata/related_identifiers": _each(_identifier),
    "/metadata/rights": _each(_right),
    "/metadata/additional_descriptions": _each(_additional_description),
    "/metadata/subjects": _each(_subject),
    JOURNAL: _ordered("title", "volume", "issue", "pages", "issn"),
    IMPRINT: _ordered("title", "isbn", "place", "pages"),
    DOI: _doi,
}

_GROUPS = ("metadata", "custom_fields", "pids")
# Machinery nobody checks.
_LEFT_OUT = ("/pids/oai",)


def resource_type_label(record: dict) -> str:
    """The record type's name in English ("Journal article"), or its id."""
    kind = _table(_table(record).get("metadata")).get("resource_type")
    if isinstance(kind, dict):
        return _named(kind) or _text(kind.get("id"))
    return kind if isinstance(kind, str) else ""


def _is_import_id(entry: object) -> bool:
    return isinstance(entry, dict) and entry.get("scheme") == "import-recid"


def _fields(record: dict) -> list[dict]:
    found: dict[str, list[dict]] = {}
    for group in _GROUPS:
        for key, value in _table(record.get(group)).items():
            pointer = f"/{group}/{key}"
            if pointer in _LEFT_OUT:
                continue
            if pointer == IDENTIFIERS and isinstance(value, list):
                # the row's own id is a field of its own
                found[IMPORT_ID] = [
                    shown
                    for entry in value if _is_import_id(entry)
                    for shown in _one(_text(entry.get("identifier")))
                ]
                value = [entry for entry in value if not _is_import_id(entry)]
            found[pointer] = _READERS.get(pointer, _values)(value)
    others = sorted(
        (pointer for pointer in found if pointer not in _ORDER),
        key=lambda pointer: (_GROUPS.index(pointer.split("/")[1]), pointer),
    )
    found[ACCESS] = _access(record.get("access"))
    # when the record was made: the day of the import, unless the import
    # gave the day the work was first deposited
    found[CREATED] = _one(_text(record.get("created")))
    return [
        {"pointer": pointer, "label": label_for(pointer), "values": found[pointer]}
        for pointer in (*_ORDER, *others, ACCESS)
        if found.get(pointer)
    ]


_DOCUMENT_TYPES = ("application/pdf", "application/msword", "application/rtf",
                   "application/epub+zip")
_DOCUMENT_FAMILIES = (
    "text/",
    "application/vnd.openxmlformats-officedocument.",
    "application/vnd.oasis.opendocument.",
    "application/vnd.ms-excel",
    "application/vnd.ms-powerpoint",
    "application/vnd.ms-word",
)


def _kind(mimetype: str) -> str:
    """image, audio, video, document or other, from a file's type."""
    mimetype = mimetype.split(";")[0].strip().lower()
    family = mimetype.split("/")[0]
    if family in ("image", "audio", "video"):
        return family
    if mimetype in _DOCUMENT_TYPES or mimetype.startswith(_DOCUMENT_FAMILIES):
        return "document"
    return "other"


def _files(record: dict) -> tuple[list[dict], str]:
    """The record's files, in name order, and what to say above them."""
    files = record.get("files")
    if not isinstance(files, dict):
        return [], _UNLISTED
    if files.get("enabled") is False:
        return [], _NO_FILES
    entries = files.get("entries")
    if isinstance(entries, dict):
        named = [(name, _table(entry)) for name, entry in entries.items()]
    elif isinstance(entries, list):
        named = [("", entry) for entry in entries if isinstance(entry, dict)]
    else:
        named = []
    page = _text(_table(record.get("links")).get("self_html")).rstrip("/")
    listed = []
    for name, entry in named:
        name = _text(entry.get("key")) or str(name)
        if not name:
            continue
        size = entry.get("size")
        mimetype = entry.get("mimetype")
        mimetype = mimetype if isinstance(mimetype, str) else ""
        listed.append({
            "name": name,
            "size": size if isinstance(size, int) and not isinstance(size, bool) else None,
            "mimetype": mimetype,
            "url": f"{page}/files/{quote(name, safe='')}" if page else "",
            "kind": _kind(mimetype),
        })
    listed.sort(key=lambda entry: (entry["name"].lower(), entry["name"]))
    restricted = _table(record.get("access")).get("files") == "restricted"
    if restricted:
        return listed, _RESTRICTED_LISTED if listed else _RESTRICTED_UNLISTED
    if listed:
        return listed, ""
    count = files.get("count")
    if isinstance(count, int) and count > 0:
        return [], f"The server says this record has {count} files but does not list them."
    if entries is not None or count == 0:
        return [], _NO_FILES
    return [], _UNLISTED


def describe_record(record: dict) -> dict:
    """The record as the app shows it.

    `record` is one record as the server's API gives it. Returns
    {"fields": [{"pointer", "label", "values": [{"text", "url"}]}],
     "files": [{"name", "size", "mimetype", "url", "kind"}],
     "files_note": str}
    as `recordcheck/schema.sql` describes `imported_json`, without the
    "columns" of each field (the caller adds them). Every part of the record
    a tester could want to check is a field; nothing the server holds under
    metadata, custom_fields, pids or access is left out, but for a
    vocabulary's bookkeeping and who registered the DOI.
    """
    record = _table(record)
    files, note = _files(record)
    return {"fields": _fields(record), "files": files, "files_note": note}
