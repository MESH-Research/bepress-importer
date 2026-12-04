"""A sample with several of every kind."""

from __future__ import annotations

from collections.abc import Callable, Hashable, Sequence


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
    raise NotImplementedError
