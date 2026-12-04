"""A sample with several of every kind."""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable, Hashable, Sequence
from fractions import Fraction


def sample[T](items: Sequence[T], *, stratum: Callable[[T], tuple[str, ...]],
              order: Callable[[T], Hashable], per_kind: int, seed: str,
              percent: float = 0.0) -> list[T]:
    """Several items of every stratum, drawn as if at random: from a stratum
    of n items, `per_kind` or `percent` per cent of n (rounded up), whichever
    is more, and never more than n.

    Every item is ranked by a SHA-256 hash of `seed`, its stratum's name and
    its `order` value (as text), and the lowest ranked of each stratum are
    taken. An item's rank depends on nothing else, so the same input gives
    the same sample in any process, whatever order `items` arrive in; a
    larger `per_kind` or `percent` only adds to what a smaller one draws; and
    an item added or removed anywhere changes the sample by at most its own
    place in it, leaving the rest of what was drawn as it was. The result is
    sorted by stratum, then by `order`.
    """
    # the share as an exact fraction: a tenth of 3,000 is 300, not a hair over
    share = Fraction(str(percent)) / 100
    strata: dict[tuple[str, ...], list[T]] = {}
    for item in items:
        strata.setdefault(stratum(item), []).append(item)
    drawn: list[T] = []
    for name in sorted(strata):
        members = sorted(strata[name], key=order)
        wanted = min(len(members), max(per_kind, math.ceil(share * len(members))))
        ranked = sorted(members, key=lambda item: _rank(seed, name, order(item)))
        drawn += sorted(ranked[:max(wanted, 0)], key=order)
    return drawn


def _rank(seed: str, stratum: tuple[str, ...], order: Hashable) -> bytes:
    """An item's place in the draw. Not Python's own `hash`, which gives a
    different answer in every process."""
    # joined with a separator no seed, name or id holds
    return hashlib.sha256("\x1f".join((seed, *stratum, str(order))).encode()).digest()
