"""A sample with several of every kind."""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Hashable, Sequence
from fractions import Fraction


def sample[T](items: Sequence[T], *, stratum: Callable[[T], tuple[str, ...]],
              order: Callable[[T], Hashable], per_kind: int, seed: str,
              percent: float = 0.0) -> list[T]:
    """Several items of every stratum, drawn at random: from a stratum of n
    items, `per_kind` or `percent` per cent of n (rounded up), whichever is
    more, and never more than n.

    The draw depends only on `seed`, the stratum's name and the stratum's
    items in `order` order: the same input gives the same sample, whatever
    order `items` arrive in, and adding items to one stratum does not change
    what is drawn from another. A larger `per_kind` or `percent` only adds to
    what a smaller one draws from the same items. The result is sorted by
    stratum, then by `order`.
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
        # Shuffled the same way each time, and the first so many taken: a
        # larger draw starts with the smaller one.
        shuffled = list(members)
        random.Random("\x1f".join((seed, *name))).shuffle(shuffled)
        drawn += sorted(shuffled[:max(wanted, 0)], key=order)
    return drawn
