"""Bundled KC Works vocabulary snapshots (refresh with `bepress-importer vocab sync`)."""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path

VOCAB_DIR = Path(__file__).parent


@cache
def load(name: str) -> dict:
    """Load a vocabulary snapshot by name (e.g. "resource_types")."""
    return json.loads((VOCAB_DIR / f"{name}.json").read_text(encoding="utf-8"))


@cache
def load_names(name: str) -> tuple[str, ...]:
    """The names of a bundled list (e.g. "dc-disciplines"), in the list's order.

    A list is a text file with one name to a line ("dc-disciplines" is
    `dc_disciplines.txt`); a line beginning with "#" is a comment.
    """
    path = VOCAB_DIR / f"{name.replace('-', '_')}.txt"
    if not path.is_file():
        raise ValueError(f"there is no vocabulary list named {name!r}")
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    return tuple(line for line in lines if line and not line.startswith("#"))
