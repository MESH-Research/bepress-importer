"""A sample with several of every kind."""

from __future__ import annotations

from collections.abc import Callable, Hashable, Sequence


def sample[T](items: Sequence[T], *, stratum: Callable[[T], tuple[str, ...]],
              order: Callable[[T], Hashable], per_kind: int, seed: str) -> list[T]:
    """Up to `per_kind` items of every stratum, drawn at random.

    The draw depends only on `seed`, the stratum's name and the stratum's
    items in `order` order: the same input gives the same sample, whatever
    order `items` arrive in, and adding items to one stratum does not change
    what is drawn from another. A stratum with `per_kind` items or fewer
    gives them all. The result is sorted by stratum, then by `order`.
    """
    raise NotImplementedError
