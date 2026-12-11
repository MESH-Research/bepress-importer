"""Reading a free-text list of people ("A. Smith, B. Jones and C. Lee, editors")."""

from __future__ import annotations

import re

# words written beside a name that say what the person did, not who they are
_ROLE = r"(?:editors?|eds?\.?|coordinador(?:a|es|as)?|compilers?|comps?\.?)"
_ROLE_IN_BRACKETS = re.compile(rf"\(\s*{_ROLE}\s*\)", re.IGNORECASE)
_ROLE_AFTER_NAME = re.compile(rf"[.,]\s*{_ROLE}(?=\s*(?:[;,]|$))", re.IGNORECASE)
_ROLE_ALONE = re.compile(rf"^{_ROLE}$", re.IGNORECASE)
_ET_AL = re.compile(r",?\s*\bet\.? al\b\.?", re.IGNORECASE)
_INVISIBLE = re.compile("[\u200b-\u200d\u2060\ufeff]")
_BETWEEN_NAMES = re.compile(r"\s*;\s*|\s*&\s*|\s+and\s+|\s+with\s+", re.IGNORECASE)
_INITIALS = re.compile(r"^(?:[A-Z]\.?[\s-]*){1,4}$")
_TITLE = re.compile(r"^(?:dr|prof|professor|mr|mrs|ms|rev|sir)\.?$", re.IGNORECASE)
_SUFFIX = re.compile(r"^(?:jr|sr|ii|iii|iv)\.?$", re.IGNORECASE)
_PARTICLES = frozenset({
    "von", "van", "de", "der", "den", "del", "della", "di", "da", "dos", "das", "du",
    "la", "le", "ten", "ter", "zu", "al", "bin", "ibn",
})
_BODY = re.compile(
    r"\b(?:institut[eo]?|universit\w+|universidad|society|association|press|"
    r"cent(?:er|re)|committee|council|museum|library|foundation|college|"
    r"department|academy|group|gesellschaft)\b",
    re.IGNORECASE,
)


_UNNAMED = re.compile(r"\banonymous\b", re.IGNORECASE)


def parse_name_list(text: str) -> list[dict]:
    """The people (or bodies) named in `text`, each as a KC Works
    `person_or_org`, in the order given.

    Names may be separated by commas, semicolons, "and", "&" or "with", and
    written given name first or family name first. Role words ("editor",
    "eds."), "et al." and academic titles are not part of anyone's name.
    """
    text = _INVISIBLE.sub("", text)
    text = _ROLE_IN_BRACKETS.sub(" ", text)
    text = _ET_AL.sub(" ", text)
    text = _ROLE_AFTER_NAME.sub(" ", text)
    chunks = [
        [part for raw in chunk.split(",") if (part := _tidy(raw))]
        for chunk in _BETWEEN_NAMES.split(text)
    ]
    chunks = [parts for parts in chunks if parts]
    # "Altenbach, Holm and Öchsner, Andreas": every stretch between the
    # joining words is one family name and one given name
    if chunks and all(_is_family_then_given(parts) for parts in chunks):
        return [_person(family, given) for family, given in chunks]
    names: list[dict] = []
    for parts in chunks:
        for part in parts:
            if _INITIALS.match(part) and names and _awaits_initials(names[-1]):
                names[-1] = _person(names[-1]["family_name"], part)  # "Jones, M.R."
            else:
                names.append(_from_natural_order(part))
    return names


def _tidy(raw: str) -> str:
    part = re.sub(r"^(?:and|with)\b\s*", "", " ".join(raw.split()), flags=re.IGNORECASE)
    return "" if _ROLE_ALONE.match(part) else part


def _is_family_then_given(parts: list[str]) -> bool:
    return len(parts) == 2 and all(" " not in part for part in parts)


def _awaits_initials(name: dict) -> bool:
    return name["type"] == "personal" and "given_name" not in name


def _person(family: str, given: str = "", suffix: str = "") -> dict:
    person = {
        "type": "personal",
        "name": ", ".join(part for part in (family, given, suffix) if part),
        "family_name": family,
    }
    if given:
        person["given_name"] = given
    return person


def _from_natural_order(text: str) -> dict:
    if _UNNAMED.search(text):
        # "Anonymous interviewee 1": a description, with no family name in it
        return {"type": "personal", "name": text, "family_name": text}
    if _BODY.search(text):
        return {"type": "organizational", "name": text}
    tokens = text.split()
    while len(tokens) > 1 and _TITLE.match(tokens[0]):
        tokens = tokens[1:]
    suffix = ""
    if len(tokens) > 2 and _SUFFIX.match(tokens[-1]):
        suffix = tokens.pop()
    if len(tokens[-1]) > 3:
        tokens[-1] = tokens[-1].rstrip(".")  # a sentence's full stop, not an initial's
    if len(tokens) > 1 and re.fullmatch(r"[A-Z]\.?", tokens[-1]):
        return _person(" ".join(tokens[:-1]), tokens[-1], suffix)  # "Suurtamm C"
    start = len(tokens) - 1
    while start > 1 and tokens[start - 1].lower() in _PARTICLES:  # "Del" as much as "del"
        start -= 1
    return _person(" ".join(tokens[start:]), " ".join(tokens[:start]), suffix)
