"""Registry of pure transform functions applied by the converter.

A transform receives the raw cell value, the whole row (for sibling-column
lookups) and the profile-supplied args. It returns the normalized value to
place at the field's JSON-pointer target, or None to omit the field.
"""

from __future__ import annotations

import copy
import html
import re
import urllib.parse
from collections.abc import Callable
from datetime import UTC, datetime
from functools import cache

from bepress_importer import edtf as edtf_module
from bepress_importer import vocab
from bepress_importer.doi import doi_reference, extract_doi, is_resolver_address
from bepress_importer.names import parse_name_list
from bepress_importer.publishers import PublisherMatch, find_publisher

Transform = Callable[[str, dict[str, str], dict], object | None]

TRANSFORMS: dict[str, Transform] = {}
_ACCEPTS_EMPTY: set[str] = set()
_DERIVES: set[str] = set()
_OPPORTUNISTIC: set[str] = set()


def transform(
    name: str, accepts_empty: bool = False, derives: bool = False, opportunistic: bool = False
) -> Callable[[Transform], Transform]:
    """Register a transform.

    accepts_empty: it runs even when its source cell is empty (it scans the row).
    derives: a value it produces from an empty cell was worked out from other
    columns, which is worth recording in the conversion log.
    opportunistic: it only picks up the occasional value another mapping of
    the same column passes over, so yielding nothing is not an omission.
    """

    def register(fn: Transform) -> Transform:
        TRANSFORMS[name] = fn
        if accepts_empty:
            _ACCEPTS_EMPTY.add(name)
        if derives:
            _DERIVES.add(name)
        if opportunistic:
            _OPPORTUNISTIC.add(name)
        return fn

    return register


def derives_value(name: str) -> bool:
    """True for transforms whose result from an empty cell should be logged."""
    return name in _DERIVES


def is_opportunistic(name: str) -> bool:
    """True for transforms whose empty result is not worth logging as dropped."""
    return name in _OPPORTUNISTIC


def known_transforms() -> set[str]:
    return set(TRANSFORMS)


def apply_transform(name: str, value: str, row: dict[str, str], args: dict) -> object | None:
    """Apply a registered transform. Empty input values are omitted (None),
    except for transforms that scan the whole row rather than one cell."""
    value = value.strip()
    if not value and name not in _ACCEPTS_EMPTY:
        return None
    return TRANSFORMS[name](value, row, args)


@transform("edtf_date", accepts_empty=True, derives=True)
def edtf_date(value: str, row: dict[str, str], args: dict) -> object | None:
    """ISO-ish date (+ optional season column) → EDTF; unparseable input passes through.

    args.fallback_columns names sibling columns tried in order when the source
    cell is empty (e.g. an event's start_date standing in for publication_date).
    """
    if not value:
        value = next(
            (v for col in args.get("fallback_columns", []) if (v := row.get(col, "").strip())),
            "",
        )
        if not value:
            return None
    season_column = args.get("season_column")
    season = row.get(season_column, "") if season_column else None
    style = args.get("style", "edtf-season")
    try:
        return edtf_module.to_edtf(value, season=season, style=style)
    except ValueError:
        return value  # left as-is for the wrangler's edtf-date rule to flag


_URL_RE = re.compile(r"^https?://\S+$")
_PMID_RE = re.compile(r"^pmid:?\s*(\d+)$", re.IGNORECASE)
_FIRST_URL_RE = re.compile(r'https?://[^\s"<>]+', re.IGNORECASE)
_BARE_WWW_RE = re.compile(r"^www\.[\w.-]+\.[a-z]{2,}(?:/\S*)?$", re.IGNORECASE)
_INVISIBLE = dict.fromkeys(map(ord, "\ufeff\u200b\u200c\u200d\u2060"))


def _find_url(value: str) -> str | None:
    """The first web link in a messy cell, repairing the common typing slips."""
    text = value.translate(_INVISIBLE).strip()
    if text.lower().startswith("ttps://"):
        text = "h" + text
    if _BARE_WWW_RE.match(text):
        return "http://" + text
    match = _FIRST_URL_RE.search(text)
    return match.group().rstrip(".,;") if match else None


def _unproxy(link: str, proxies: list[str]) -> str:
    """The link with a library proxy removed from its host, so that it works
    for readers outside the institution.

    "www.jstor.org.ezproxy.example.edu" and the hyphenated form
    "www-jstor-org.ezproxy.example.edu" both become "www.jstor.org".
    """
    match = re.match(r"^(https?://)([^/?#]+)(.*)$", link, re.IGNORECASE)
    if not match:
        return link
    scheme, host, rest = match.groups()
    for proxy in proxies:
        suffix = "." + proxy.lower()
        if host.lower().endswith(suffix):
            host = host[: -len(suffix)]
            if "." not in host:
                host = host.replace("-", ".")
            return scheme + host + rest
    return link


@transform("identifier")
def identifier(value: str, row: dict[str, str], args: dict) -> object | None:
    """Value → {"identifier": ..., "scheme": args["scheme"]}.

    args.scheme = "isbn": the ISBNs written in the cell are read out of it,
    each its own identifier (a list when there are several). KC Works refuses
    a record whose isbn identifier is anything but a valid ISBN, so a cell
    without one is omitted.
    args.normalize = "doi": the cell is meant to hold a DOI, which is reduced
    to its bare form. A cell with no readable DOI is not passed off as one: a
    PubMed id or a plain link is kept as a url identifier, anything else is
    omitted.
    args.scheme = "url": only real http(s) links are kept. With
    args.doi_references a link to a DOI resolver (or a "doi:" label) yields a
    doi identifier instead; with args.find_url the first link in a messy cell
    is recovered; args.unproxy lists library-proxy domains to strip from the
    link's host; args.unescape reads a link exported with HTML entities in it
    ("&amp;" for "&") as it was written.
    """
    if "split" in args:
        value = value.split(args["split"])[0].strip()
        if not value:
            return None
    if args.get("scheme") == "isbn":
        found = [{"identifier": number, "scheme": "isbn"} for number in _isbns(value)]
        return (found[0] if len(found) == 1 else found) or None
    if args.get("normalize") == "doi":
        doi = extract_doi(value)
        if doi:
            return {"identifier": doi, "scheme": args["scheme"]}
        pmid = _PMID_RE.match(value)
        if pmid:
            return {
                "identifier": f"https://pubmed.ncbi.nlm.nih.gov/{pmid.group(1)}/",
                "scheme": "url",
            }
        if _URL_RE.match(value) and not is_resolver_address(value):
            return {"identifier": value, "scheme": "url"}
        return None
    if args.get("scheme") == "url":
        if args.get("unescape"):
            value = html.unescape(value)
        if args.get("doi_references"):
            doi = doi_reference(value)
            if doi:
                return {"identifier": doi, "scheme": "doi"}
            if is_resolver_address(value):
                return None  # a DOI link whose DOI cannot be read leads nowhere
        if args.get("find_url"):
            value = _find_url(value) or ""
        if not _URL_RE.match(value):
            return None
        value = _unproxy(value, args.get("unproxy", []))
    return {"identifier": value, "scheme": args["scheme"]}


@transform("split")
def split(value: str, row: dict[str, str], args: dict) -> object | None:
    """Delimited string → list of stripped non-empty items (or re-joined string).

    args.sep is one separator or a list of them (split on any).
    args.also_columns merges values from sibling columns into the list.
    args.keep names a vocabulary list ("dc-disciplines"): a name on it that
    holds a separator is one item, and is not broken at its own separators
    ("Race, Ethnicity and Post-Colonial Studies" where the separator is a
    comma). Such a name counts only where it is an item from end to end, never
    as a part of a longer one, and of two names that fit the longer is taken.
    args.drop lists items to leave out, whatever their case: one that is the
    whole of a listed value, not one that only holds its words.
    """
    sep = args.get("sep", ",")
    separators = sep if isinstance(sep, list) else [sep]
    splitter = re.compile("|".join(re.escape(separator) for separator in separators))
    kept = _kept_names(args["keep"], tuple(separators)) if "keep" in args else None
    raw_parts = [value] + [row.get(col, "") for col in args.get("also_columns", [])]
    items = [item.strip() for part in raw_parts for item in _items(part, splitter, kept)]
    dropped = {item.casefold() for item in args.get("drop", [])}
    items = [item for item in items if item and item.casefold() not in dropped]
    if not items:
        return None
    if "join" in args:
        return args["join"].join(items)
    return items


def _items(text: str, splitter: re.Pattern, kept: re.Pattern | None) -> list[str]:
    """The text broken at its separators, but for the names that are kept whole."""
    if kept is None:
        return splitter.split(text)
    items: list[str] = []
    start = 0
    for whole in kept.finditer(text):
        items += [*splitter.split(text[start : whole.start()]), whole.group()]
        start = whole.end()
    return items + splitter.split(text[start:])


@cache
def _kept_names(list_name: str, separators: tuple[str, ...]) -> re.Pattern | None:
    """A pattern for the names of a vocabulary list that hold one of the separators.

    It finds a name only between two item boundaries: after the start of the
    text or a separator, and before a separator or the end of the text. A name
    is known whatever its case and however much space is between its words or
    around it, so the item is the name as the cell spells it. The longest name
    is tried first. None when no name of the list holds a separator.
    """
    names = [
        name
        for name in vocab.load_names(list_name)
        if any(separator in name for separator in separators)
    ]
    if not names:
        return None
    names.sort(key=len, reverse=True)
    any_name = "|".join(r"\s+".join(re.escape(word) for word in name.split()) for name in names)
    after = "|".join(f"(?<={re.escape(separator)})" for separator in separators)
    before = "|".join(re.escape(separator) for separator in separators)
    return re.compile(rf"(?:\A|{after})\s*(?i:{any_name})\s*(?={before}|\Z)")


_TAG_RE = re.compile(r"<[^>]+>")


@transform("strip_html")
def strip_html(value: str, row: dict[str, str], args: dict) -> object | None:
    """Remove HTML tags, unescape entities, collapse whitespace."""
    text = html.unescape(_TAG_RE.sub(" ", value))
    return " ".join(text.split()) or None


@transform("url")
def url(value: str, row: dict[str, str], args: dict) -> object | None:
    """Pass through http(s) URLs; anything else is omitted."""
    if re.match(r"^https?://\S+$", value):
        return value
    return None


def _day(cell: str) -> str:
    """The date of a cell that may also give a time of day."""
    return cell.strip().replace("T", " ").split(" ")[0]


def embargo_outcome(value: str, row: dict[str, str], args: dict) -> str:
    """What an embargo date amounts to on the day of conversion (args["as_of"]):

    - "never": on or before the day the work was deposited (args.deposit_column),
      which is how Digital Commons fills the date in on a work never embargoed;
    - "ended": an embargo that has run out;
    - "nothing-to-hold": still running, on a record with no full text
      (args.fulltext_column) for it to hold back;
    - "running": still running.
    """
    until = _day(value)
    deposited = _day(row.get(args.get("deposit_column", ""), ""))
    if deposited and until <= deposited:  # ISO date strings compare chronologically
        return "never"
    if until <= args["as_of"]:
        return "ended"
    fulltext_column = args.get("fulltext_column")
    if fulltext_column and row.get(fulltext_column, "").strip().upper() != "TRUE":
        return "nothing-to-hold"
    return "running"


@transform("embargo")
def embargo(value: str, row: dict[str, str], args: dict) -> object | None:
    """Embargo date → the record's access, as it stands at args["as_of"].

    An embargo still running is {"embargo": {"active": true, "until": …}}.
    Naming args.fulltext_column puts `record` and `files` beside it — the
    record open, its files restricted — and leaves the embargo out of a
    record with no full text, where there is nothing for it to hold back.

    An embargo that has run out is omitted, unless args.expired is
    "inactive": it is then carried as lifted, with the record and its files
    open. A date on or before the day of deposit (args.deposit_column) was
    never an embargo and is always omitted.
    """
    until = _day(value)
    outcome = embargo_outcome(value, row, args)
    if outcome == "ended" and args.get("expired") == "inactive":
        return {
            "record": "public", "files": "public",
            "embargo": {"active": False, "until": until},
        }
    if outcome != "running":
        return None
    if args.get("fulltext_column"):
        return held_back(value)
    return {"embargo": {"active": True, "until": until}}


def held_back(value: str) -> dict:
    """The access of a record whose files a running embargo holds back."""
    return {
        "record": "public", "files": "restricted",
        "embargo": {"active": True, "until": _day(value)},
    }


@transform("language_list")
def language_list(value: str, row: dict[str, str], args: dict) -> object | None:
    """Comma-separated language codes → [{"id": code}, ...]."""
    codes = [code.strip().lower() for code in value.split(",")]
    return [{"id": code} for code in codes if code] or None


def is_ignored(text: str, args: dict) -> bool:
    """True when the text is, whole, one of the values args.ignore lists."""
    return text.strip().casefold() in {flag.casefold() for flag in args.get("ignore", [])}


@transform("additional_description")
def additional_description(value: str, row: dict[str, str], args: dict) -> object | None:
    """HTML-ish note → InvenioRDM additional_descriptions entry list.
    args.label, when given, is written before the note ("Source: ...").
    A cell that holds nothing but one of args.ignore, whatever its case, is a
    housekeeping flag and not a note: it is left out."""
    text = strip_html(value, row, {})
    if not text or is_ignored(text, args):
        return None
    if args.get("label"):
        text = f"{args['label']}: {text}"
    return [{"description": text, "type": {"id": args.get("type", "other")}}]


@transform("constant_if_present")
def constant_if_present(value: str, row: dict[str, str], args: dict) -> object | None:
    """Non-empty source → a fixed value from the profile (e.g. rights id 'arr')."""
    return copy.deepcopy(args["value"])


@transform("related_identifier")
def related_identifier(value: str, row: dict[str, str], args: dict) -> object | None:
    """Value → related_identifiers entry; url-scheme values must be real URLs.

    args.drop_spaced_parts repairs a link that has a title typed into it
    where the site wants a slug ("…/imprint/A Title : and More/9781…"): a
    part of the address that holds a space is left out, when a later part
    still says which work is meant. Such a link opens nothing as written.
    """
    if args.get("drop_spaced_parts"):
        value = _without_spaced_parts(value)
    if args.get("scheme") == "url" and not re.match(r"^https?://\S+$", value):
        return None
    return [
        {
            "identifier": value,
            "scheme": args["scheme"],
            "relation_type": {"id": args["relation"]},
        }
    ]


def _without_spaced_parts(link: str) -> str:
    """The link without the parts of its path that hold a space, but for the last."""
    address = urllib.parse.urlsplit(link)
    *parts, last = address.path.split("/")
    path = "/".join([part for part in parts if " " not in part] + [last])
    return urllib.parse.urlunsplit(address._replace(path=path))


@transform("prefixed_tag")
def prefixed_tag(value: str, row: dict[str, str], args: dict) -> object | None:
    """Value → a single namespaced user-defined tag like 'bu_type: ...'."""
    return [f"{args['prefix']}: {value}"]


@transform("author_institution", accepts_empty=True)
def author_institution(value: str, row: dict[str, str], args: dict) -> object | None:
    """First non-empty {prefix}N_institution column in the row (thesis university)."""
    prefix = args.get("prefix", "author")
    for n in range(1, args.get("max", 32) + 1):
        institution = row.get(f"{prefix}{n}_institution", "").strip()
        if institution:
            return institution
    return args.get("default")


_CC_LICENSE_RE = re.compile(
    r"https?://creativecommons\.org/licenses/(?P<code>[a-z-]+)/(?P<version>\d+\.\d+)"
)
_CC_ZERO_RE = re.compile(r"https?://creativecommons\.org/publicdomain/zero/(?P<version>\d+\.\d+)")


@transform("license_url")
def license_url(value: str, row: dict[str, str], args: dict) -> object | None:
    """Creative Commons license URL → [{"id": "cc-..."}]; unknown URLs omitted."""
    match = _CC_LICENSE_RE.match(value)
    if match:
        return [{"id": f"cc-{match.group('code')}-{match.group('version')}"}]
    match = _CC_ZERO_RE.match(value)
    if match:
        return [{"id": f"cc0-{match.group('version')}"}]
    return None


def publisher_evidence(row: dict[str, str], args: dict) -> PublisherMatch | None:
    """What the row's own columns say about who published it."""
    statements = [
        strip_html(row.get(column, ""), row, {}) or ""
        for column in args.get("statement_columns", [])
    ]
    links = [row.get(column, "") for column in args.get("link_columns", [])]
    doi_cells = [row.get(column, "") for column in args.get("doi_columns", [])] + links
    dois = [doi for cell in doi_cells if (doi := extract_doi(cell))]
    return find_publisher(statements, dois, links)


@transform("publisher", accepts_empty=True, derives=True)
def publisher(value: str, row: dict[str, str], args: dict) -> object | None:
    """The row's publisher: as given, or else inferred from the row's traces.

    args.statement_columns / doi_columns / link_columns name the columns to
    search for a copyright statement naming the publisher, a DOI carrying its
    prefix and a link to its platform (in that order of trust).
    args.fallback, when given, is used for rows that none of these identify.
    """
    if value:
        return value
    match = publisher_evidence(row, args)
    return match.name if match else args.get("fallback")


# words that only a rights statement uses, and words it shares with ordinary
# prose (which therefore only count in a short text)
_RIGHTS_WORDS = re.compile(
    r"copyright|©|ⓒ|\(c\)\s*(?:19|20)\d\d|licen[cs]e|permission|all rights reserved|"
    r"creative commons|\bcc[ -]by\b|\bcc0\b|public domain|open access|fair use|personal use",
    re.IGNORECASE,
)
_PUBLISHING_WORDS = re.compile(
    r"\bpublished\b|\bpublication\b|\bpublisher|\bversion\b|\bmanuscript\b|"
    r"\bpre-?print\b|\bpost-?print\b|\baccepted\b|\bembargo|\breprint|\bdeposit|"
    r"available (?:online )?at\b|first appeared|\bpeer[- ]review|\brights\b",
    re.IGNORECASE,
)
_STATEMENT_LENGTH = 400


def reads_as_rights_statement(text: str) -> bool:
    """True when `text` is the kind of thing a copyright field should hold:
    a copyright line, a licence, a permission or version note — as opposed to
    an abstract, a journal title or a stray remark."""
    if _RIGHTS_WORDS.search(text):
        return True
    return len(text) <= _STATEMENT_LENGTH and bool(_PUBLISHING_WORDS.search(text))


@transform("rights_statement")
def rights_statement(value: str, row: dict[str, str], args: dict) -> object | None:
    """Copyright/rights text with HTML removed — kept only if it reads as one."""
    text = strip_html(value, row, {})
    return text if text and reads_as_rights_statement(text) else None


@transform("misplaced_description", opportunistic=True)
def misplaced_description(value: str, row: dict[str, str], args: dict) -> object | None:
    """Descriptive prose typed into a rights column, rescued as a description.

    Yields the text only when it does not read as a rights statement, is
    long enough to be prose (args.min_length, default 80 characters) and none
    of args.unless_columns (the row's real abstract) has content.
    """
    text = strip_html(value, row, {})
    if not text or reads_as_rights_statement(text):
        return None
    if len(text) < args.get("min_length", 80):
        return None
    if any(row.get(column, "").strip() for column in args.get("unless_columns", [])):
        return None
    return text


_LABELLED_RE = re.compile(r"[A-Z][A-Za-z' -]{0,30}:\s")


@transform("fallback_description", opportunistic=True)
def fallback_description(value: str, row: dict[str, str], args: dict) -> object | None:
    """A note that describes the work, used as the record's description when
    the row gives it no other.

    Yields the text, markup removed, only when none of args.unless_columns
    (the row's abstract) has content and the text reads as a description:
    it is long enough to be prose and not a remark (args.min_length, default
    200 characters), it does not open with a label ("Editors: …",
    "Alternate title: …"), and it is not a short note on rights.
    """
    if any(row.get(column, "").strip() for column in args.get("unless_columns", [])):
        return None
    text = strip_html(value, row, {})
    if not text or len(text) < args.get("min_length", 200):
        return None
    if _LABELLED_RE.match(text):
        return None
    if len(text) <= _STATEMENT_LENGTH and _RIGHTS_WORDS.search(text):
        return None
    return text


_ANY_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")
_INLINE_TAG_RE = re.compile(
    r"</?(?:em|i|b|u|strong|sub|sup|span|small|font|a|cite|code)\b[^>]*>", re.IGNORECASE
)


@transform("plain_text")
def plain_text(value: str, row: dict[str, str], args: dict) -> object | None:
    """A one-line plain-text value (a title): markup removed without breaking
    words apart ("H<sub>2</sub>O" → "H2O"), entities unescaped, runs of
    whitespace collapsed. With args.unless_link, a cell that holds a web link
    and nothing else is not a title and is omitted."""
    if args.get("unless_link") and _URL_RE.match(value.strip()):
        return None
    text = _INLINE_TAG_RE.sub("", value)
    text = html.unescape(_ANY_TAG_RE.sub(" ", text))
    return " ".join(text.split()) or None


@transform("doi_mention", opportunistic=True)
def doi_mention(value: str, row: dict[str, str], args: dict) -> object | None:
    """A DOI written into a cell meant for something else (a volume number
    replaced by "Online First: doi:10…") → doi identifier; any other cell is
    passed over in silence."""
    doi = extract_doi(value)
    return {"identifier": doi, "scheme": "doi"} if doi else None


@transform("name_list")
def name_list(value: str, row: dict[str, str], args: dict) -> object | None:
    """A free-text list of names → contributors with the role args.role.

    With args.affiliations, an institution written straight after a person
    ("Adam Goodman, University of Illinois") is that person's affiliation
    and not a contributor of its own."""
    found: list[dict] = []
    for name in parse_name_list(value):
        last = found[-1] if found else None
        if (
            args.get("affiliations")
            and name["type"] == "organizational"
            and last is not None
            and last["person_or_org"]["type"] == "personal"
            and "affiliations" not in last
        ):
            last["affiliations"] = [{"name": name["name"]}]
            continue
        found.append({"person_or_org": name, "role": {"id": args["role"]}})
    return found or None


_ISBN_FORMS = (
    re.compile(r"97[89](?:[- ]?\d){10}"),
    re.compile(r"\d(?:[- ]?\d){8}[- ]?[\dXx]"),
)
# the hyphens, dashes and spaces a cell may hold in place of "-" and " "
_ISBN_PUNCTUATION = {
    **dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2212"), "-"),
    **dict.fromkeys(map(ord, "\u00a0\u2007\u2009\u202f"), " "),
}
_ASIN_RE = re.compile(r"\bASIN\b\W*[A-Z0-9]{10}\b", re.IGNORECASE)


def _valid_isbn(candidate: str) -> bool:
    digits = re.sub(r"[- ]", "", candidate).upper()
    if len(digits) == 13 and digits.isdigit():
        return sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(digits)) % 10 == 0
    if len(digits) == 10 and digits[:9].isdigit():
        values = [int(d) for d in digits[:9]] + [10 if digits[9] == "X" else int(digits[9])]
        return sum(v * (10 - i) for i, v in enumerate(values)) % 11 == 0
    return False


def _isbns(value: str) -> list[str]:
    """Every valid ISBN written in the cell, in the order written and each
    once, whatever stands around it: a label ("ISBN-13:", "13:"), a note
    ("(print)"), other ISBNs. A number that fails its check digit is not one,
    and neither is a stretch of a longer number."""
    text = value.translate(_ISBN_PUNCTUATION)
    found: dict[str, str] = {}
    position = 0
    while position < len(text):
        for form in _ISBN_FORMS:
            match = form.match(text, position)
            if (
                match
                and not re.search(r"\d-?$", text[:position])
                and not re.match(r"-?\d", text[match.end():])
                and _valid_isbn(match.group())
            ):
                written = match.group().upper()
                found.setdefault(re.sub(r"[- ]", "", written), written)
                position = match.end()
                break
        else:
            position += 1
    return list(found.values())


def names_an_asin(value: str) -> bool:
    """True for a cell that gives an Amazon ASIN ("ASIN: B07YX45DT9")."""
    return bool(_ASIN_RE.search(value))


@transform("isbn")
def isbn(value: str, row: dict[str, str], args: dict) -> object | None:
    """The first valid ISBN written in the cell (a 13-digit one in preference
    to a 10-digit one), or None when the cell holds none. KC Works refuses a
    record whose ISBN fails its check digit."""
    found = _isbns(value)
    found.sort(key=lambda candidate: len(re.sub(r"[- ]", "", candidate)) != 13)
    return found[0] if found else None


_ROMAN_PAGE_RE = re.compile(r"^[ivxlcdm]+$", re.IGNORECASE)


def _page(cell: str) -> str:
    """The cell if it reads as a page reference, else nothing."""
    cell = cell.strip()
    if len(cell) > 30 or "://" in cell:
        return ""
    return cell if any(ch.isdigit() for ch in cell) or _ROMAN_PAGE_RE.match(cell) else ""


@transform("page_range", accepts_empty=True, derives=True)
def page_range(value: str, row: dict[str, str], args: dict) -> object | None:
    """First page, with the last page from args.last_column → "first-last".

    One page alone is given as it is; "251, 346" to "265, 347" is read as
    two ranges. A cell that is not a page reference is left out.
    """
    first, last = _page(value), _page(row.get(args.get("last_column", ""), ""))
    if not (first and last) or first == last:
        return first or last or None
    firsts, lasts = ([part.strip() for part in cell.split(",")] for cell in (first, last))
    if len(firsts) == len(lasts) > 1:
        return ", ".join(f"{a}-{b}" for a, b in zip(firsts, lasts, strict=True))
    return f"{first}-{last}"


@transform("path_number", opportunistic=True)
def path_number(value: str, row: dict[str, str], args: dict) -> object | None:
    """The number that follows args.after in a part of a link's path
    (".../vol2/iss1/4" with after = "vol" → "2").

    Only a part that is args.after and a number, and nothing else, counts;
    the host and the query are not the path. An address with no such part
    gives nothing, which is the usual case and not a loss.
    """
    wanted = re.compile(rf"{re.escape(args['after'])}(\d+)", re.IGNORECASE)
    for part in urllib.parse.urlsplit(value).path.split("/"):
        found = wanted.fullmatch(part)
        if found:
            return found.group(1)
    return None


_PAGES_RE = re.compile(r"(\d+)\s*(?:pages?|pp?)\b", re.IGNORECASE)
_LAST_NUMBER_RE = re.compile(r"(\d+)\s*$")


@transform("page_count")
def page_count(value: str, row: dict[str, str], args: dict) -> object | None:
    """A book's extent ("text; 184 pages") → how many pages it has ("184").

    The count is the number written before "pages", "p" or "pp" (the last
    such, so that preliminary pages are passed over), or else the number
    that ends the cell. A number that only starts the cell counts something
    else (illustrations, volumes), and a cell with no count is left out.
    """
    counts = _PAGES_RE.findall(value)
    if counts:
        return counts[-1]
    ending = _LAST_NUMBER_RE.search(value)
    return ending.group(1) if ending else None


_NUMBER_AFTER_TITLE_RE = re.compile(
    r"^(?P<title>.*?\D)\s*(?:[;,]\s*v(?:ol(?:ume)?)?[.:]?\s*|:\s*)(?P<number>\d{1,3})$",
    re.IGNORECASE,
)


def _volume(cell: str) -> str:
    """The cell if it reads as a volume designation, else nothing."""
    cell = cell.strip()
    return cell if len(cell) <= 25 and "://" not in cell and "doi" not in cell.lower() else ""


def names_a_series(cell: str) -> bool:
    """True when a series cell holds a title rather than a bare number."""
    return bool(cell.strip()) and not cell.strip().isdigit()


@transform("book_series")
def book_series(value: str, row: dict[str, str], args: dict) -> object | None:
    """A series title → [{"series_title": ..., "series_volume": ...}].

    The number in the series comes from args.volume_column, or else from a
    number written after the title ("Serie ACP ; v.10"). A cell holding only
    a number is not a series title and is omitted.
    """
    if not names_a_series(value):
        return None
    title, number = value.strip(), _volume(row.get(args.get("volume_column", ""), ""))
    match = _NUMBER_AFTER_TITLE_RE.match(title)
    if match:
        title, number = match.group("title"), number or match.group("number")
    series = {"series_title": title.strip().rstrip(",;:").strip()}
    if number:
        series["series_volume"] = number
    return [series]


@transform("work_volume", opportunistic=True)
def work_volume(value: str, row: dict[str, str], args: dict) -> object | None:
    """The volume of a multi-volume work, unless the row names a series in
    args.series_column (the number then belongs to the series)."""
    if names_a_series(row.get(args.get("series_column", ""), "")):
        return None
    return _volume(value) or None


@transform("bare_link", opportunistic=True)
def bare_link(value: str, row: dict[str, str], args: dict) -> object | None:
    """A cell that holds a web link and nothing else → the link (wrapped as an
    identifier when args.scheme is given); any other cell is passed over."""
    link = value.strip()
    if not _URL_RE.match(link):
        return None
    return {"identifier": link, "scheme": args["scheme"]} if "scheme" in args else link


_TIMESTAMP_FORMS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d")


@transform("timestamp")
def timestamp(value: str, row: dict[str, str], args: dict) -> object | None:
    """A date and time ("2018-02-27 08:26:11"), or a date alone, → the UTC
    timestamp KC Works takes for a record's `created` ("2018-02-27T08:26:11Z").
    The export does not say which time zone its times are in: they are sent
    as written. Anything that is not a date and time is omitted."""
    for form in _TIMESTAMP_FORMS:
        try:
            moment = datetime.strptime(value, form).replace(tzinfo=UTC)
        except ValueError:
            continue
        return moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    return None


@transform("joined", accepts_empty=True)
def joined(value: str, row: dict[str, str], args: dict) -> object | None:
    """The cell and the cells of args.also_columns, in that order, as one
    string joined by args.sep ("; " unless given). Empty cells and a value
    already written are left out."""
    cells = [value, *(row.get(column, "") for column in args.get("also_columns", []))]
    parts = list(dict.fromkeys(" ".join(cell.split()) for cell in cells if cell.strip()))
    return args.get("sep", "; ").join(parts) or None


@transform("places")
def places(value: str, row: dict[str, str], args: dict) -> object | None:
    """A list of places → metadata.locations features, one {"place": ...}
    for each. args.sep separates them (";" unless given, since a place is
    often written "town, state")."""
    names = [" ".join(part.split()) for part in value.split(args.get("sep", ";"))]
    return [{"place": name} for name in dict.fromkeys(names) if name] or None


_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
)
_DAY = r"\d{1,2}(?!\w)"
_YEAR = r"(?:1[89]|20)\d\d(?!\w)"
# "April 3, 2015", "April 3 - 19, 2015", "April 3-May 2, 2015", "April 3 - 19", "2015"
_EVENT_DATES_RE = re.compile(
    rf"(?P<month>{_MONTH})\s+(?P<day>{_DAY})(?:,?\s*(?P<year>{_YEAR}))?"
    rf"(?:\s*(?:[-\u2013\u2014]|to\b)\s*(?:(?P<last_month>{_MONTH})\s+)?(?P<last_day>{_DAY})"
    rf"(?:,?\s*(?P<last_year>{_YEAR}))?)?"
    rf"|(?P<only_year>{_YEAR})",
    re.IGNORECASE,
)
_SHOW = r"(?:(?:group|solo|art)\s+)?(?:exhibition|exhibit|show|event)"
# words between the dates and the name that say what was held, or who curated it
_VENUE_LEAD_RE = re.compile(
    rf"(?i:{_SHOW}\s+at\s+)|{_SHOW}\s*,\s*|(?i:(?:{_SHOW}\s+)?(?P<curated>curated\s+by\s+))"
)
_CURATED_BY_RE = re.compile(r"\bcurated\s+by\s+", re.IGNORECASE)
_NAMES_END_RE = re.compile(r"[,;()]")
_FULL_STOP_RE = re.compile(r"\.(?=\s|$)")
_ABBREVIATED_RE = re.compile(r"\b(?:[a-z]|dr|mr|mrs|ms|prof|rev|st|jr|sr)$", re.IGNORECASE)
# a second date, a second curator clause, a bracket or a semicolon: more than one venue
_NOT_ONE_VENUE_RE = re.compile(
    rf"[;()\[\]]|\bcurated\s+by\b|\b{_MONTH}\s+\d|\b{_YEAR}", re.IGNORECASE
)
_JOINING_WORDS = frozenset({
    "and", "at", "de", "del", "der", "des", "di", "du", "for", "in", "la", "le", "of", "on",
    "the", "und", "upon", "y",
})


def _sentence_end(text: str) -> int:
    """Where the first sentence of `text` stops, or its length if it never
    does. The full stop of an initial or a title ("R.", "Dr.", "St.") ends
    nothing."""
    for stop in _FULL_STOP_RE.finditer(text):
        if not _ABBREVIATED_RE.search(text[: stop.start()]):
            return stop.start()
    return len(text)


def _whole_date(year: str | None, month: str, day: str) -> str:
    """The day as an EDTF date, or nothing if it has no year or cannot be."""
    if not year:
        return ""
    date = f"{year}-{_MONTHS.index(month[:3].lower()) + 1:02d}-{int(day):02d}"
    return date if edtf_module.is_valid(date) else ""


def _event_dates(found: re.Match) -> str:
    """The dates a venue cell opens with: an EDTF date or interval where
    they are whole dates in order, a year where that is all there is, and
    otherwise the words as written."""
    if found["only_year"]:
        return found["only_year"]
    last_year = found["last_year"] or found["year"]
    first = _whole_date(found["year"] or last_year, found["month"], found["day"])
    if not found["last_day"]:
        return first or found[0]
    last = _whole_date(last_year, found["last_month"] or found["month"], found["last_day"])
    return f"{first}/{last}" if first and last and first < last else found[0]


def _curator_names(text: str) -> tuple[str, str]:
    """The names `text` opens with (it follows "curated by") and what comes
    after them. The names run to the first comma, bracket, semicolon or end
    of a sentence; words that do not open with a capital letter name nobody."""
    mark = _NAMES_END_RE.search(text)
    end = min(_sentence_end(text), mark.start() if mark else len(text))
    names = text[:end].strip()
    return (names, text[end + 1 :]) if names[:1].isupper() else ("", text)


def _curators(text: str) -> list[dict]:
    """Everyone the cell says curated something, each named once."""
    found: list[dict] = []
    for clause in _CURATED_BY_RE.finditer(text):
        names, _ = _curator_names(text[clause.end() :])
        found.extend(name for name in parse_name_list(names) if name not in found)
    return found


def _names_one_venue(text: str, parts: list[str]) -> bool:
    """True when `text` is a name, or a name and its place, and nothing more.

    Every comma part opens with a capital letter or a number and every word
    in it is capitalized, apart from the small words that join names ("of",
    "at"); there is no second sentence, date or curator, and no bracket.
    Captions run on after the place, and prose, fail this.
    """
    if _NOT_ONE_VENUE_RE.search(text) or _sentence_end(text) < len(text):
        return False
    return all(
        (part[:1].isupper() or part[:1].isdigit())
        and all(not word[0].islower() or word in _JOINING_WORDS for word in part.split())
        for part in parts
    )


def _venue(text: str) -> tuple[str | None, str, str | None] | None:
    """The dates, name and place a venue cell gives, or None unless the
    whole cell reads as *[dates][,] [exhibition at | curated by NAMES] Name[, place]*."""
    dates, rest = None, text
    opening = _EVENT_DATES_RE.match(text)
    if opening:
        dates, rest = _event_dates(opening), text[opening.end() :].lstrip(", ")
    lead = _VENUE_LEAD_RE.match(rest)
    if lead:
        rest = rest[lead.end() :]
        if lead["curated"]:
            names, rest = _curator_names(rest)
            if not names:
                return None
    rest = rest.strip()
    if _sentence_end(rest) == len(rest) - 1:
        rest = rest[:-1]  # the full stop that closes the cell
    parts = [part.strip() for part in rest.split(",")]
    if not _names_one_venue(rest, parts):
        return None
    return dates, parts[0], ", ".join(parts[1:]) or None


def reads_as_venue(cell: str) -> bool:
    """True when a venue cell can be told apart into dates, a name and a place."""
    return _venue(strip_html(cell, {}, {}) or "") is not None


@transform("event_venue", opportunistic=True)
def event_venue(value: str, row: dict[str, str], args: dict) -> object | None:
    """One part (args.part) of a cell that says when and where a work was
    shown: "April 3 - 19, 2015, exhibition curated by Ann Lee. Tin Shed,
    Leeds, England."

    dates: the date or range the cell opens with, as an EDTF date or
    interval ("2015-04-03/2015-04-19"); a year alone stays a year, and
    dates with no year, or that cannot be, are kept as written.
    title: the name that follows the dates and any words on what was held
    or who curated it ("exhibition at", "group show curated by …").
    place: what follows the name's comma.
    curators: the people named after "curated by", as contributors with
    the role args.role.

    Dates, title and place are given only when the whole cell reads that
    way. Any other cell (two events, captions run on after the place, a
    name glossed in brackets) has no dates and no title, and its place is
    the cell whole, markup removed. Its curators are still read.
    """
    text = strip_html(value, row, {})
    if not text:
        return None
    if args["part"] == "curators":
        return [
            {"person_or_org": name, "role": {"id": args["role"]}} for name in _curators(text)
        ] or None
    dates, title, place = _venue(text) or (None, None, text)
    return {"dates": dates, "title": title, "place": place}[args["part"]]
