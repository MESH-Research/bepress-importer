"""Behavioural tests for testing.sampling: items in → a repeatable sample with
several of every kind out."""

import random
from collections import Counter

import pytest

from bepress_importer.testing.sampling import sample

A = ("works", "fac_journ", "article")
B = ("works", "fac_journ", "review")
C = ("theses", "masters_theses", "thesis")


def items_of(sizes):
    """Items (stratum, number) for {stratum: how many}."""
    return [(stratum, n) for stratum, size in sizes.items() for n in range(1, size + 1)]


def draw(items, **settings):
    settings.setdefault("per_kind", 3)
    settings.setdefault("seed", "a-manifest")
    return sample(items, stratum=lambda item: item[0], order=lambda item: item[1], **settings)


def per_stratum(found):
    return Counter(item[0] for item in found)


def test_with_no_percentage_every_stratum_gives_per_kind_or_all_it_has():
    found = draw(items_of({A: 40, B: 3, C: 2}), per_kind=3)
    assert per_stratum(found) == {A: 3, B: 3, C: 2}


@pytest.mark.parametrize("size, expected", [(1030, 103), (136, 14), (20, 3), (2, 2), (1, 1)])
def test_a_stratum_gives_per_kind_or_the_percentage_whichever_is_more(size, expected):
    found = draw(items_of({A: size}), per_kind=3, percent=10)
    assert len(found) == expected


def test_the_percentage_is_taken_of_each_stratum_on_its_own():
    found = draw(items_of({A: 1030, B: 136, C: 20}), per_kind=3, percent=10)
    assert per_stratum(found) == {A: 103, B: 14, C: 3}


@pytest.mark.parametrize(
    "size, percent, expected",
    [
        (100, 2.5, 3),  # two and a half is rounded up
        (30, 10, 3),  # exactly three, not rounded up to four
        (3000, 0.1, 3),  # exactly three, however the fraction is held
        (70, 30, 21),
        (40, 100, 40),
        (40, 250, 40),  # never more than there are
    ],
)
def test_the_percentage_is_rounded_up_and_never_more_than_there_are(size, percent, expected):
    found = draw(items_of({A: size}), per_kind=1, percent=percent)
    assert len(found) == expected


def test_per_kind_of_nothing_gives_nothing():
    assert draw(items_of({A: 40, B: 3}), per_kind=0) == []


def test_per_kind_of_nothing_still_gives_the_percentage():
    assert len(draw(items_of({A: 40}), per_kind=0, percent=10)) == 4


def test_no_items_give_no_sample():
    assert draw([]) == []


def test_the_sample_is_made_of_the_items_given_each_at_most_once():
    items = items_of({A: 50, B: 50})
    found = draw(items, per_kind=10)
    assert len(found) == 20
    assert len(set(found)) == 20
    assert set(found) <= set(items)


def test_the_same_input_gives_the_same_sample():
    items = items_of({A: 200, B: 80, C: 9})
    assert draw(items, percent=10) == draw(list(items), percent=10)


def test_the_order_the_items_arrive_in_does_not_matter():
    items = items_of({A: 200, B: 80, C: 9})
    shuffled = list(items)
    random.Random(7).shuffle(shuffled)
    assert shuffled != items
    assert draw(shuffled, percent=10) == draw(items, percent=10)
    assert draw(list(reversed(items)), percent=10) == draw(items, percent=10)


def test_a_different_seed_gives_a_different_draw_from_a_large_stratum():
    items = items_of({A: 500})
    assert draw(items, per_kind=10, seed="one") != draw(items, per_kind=10, seed="two")


def test_the_draw_is_spread_over_the_stratum_not_its_first_items():
    found = draw(items_of({A: 1000}), per_kind=20)
    numbers = [item[1] for item in found]
    assert numbers != list(range(1, 21))
    assert max(numbers) > 500
    assert min(numbers) < 500


def test_strata_alike_in_everything_but_name_are_drawn_from_differently():
    found = draw(items_of({A: 300, B: 300}), per_kind=10)
    first = [item[1] for item in found if item[0] == A]
    second = [item[1] for item in found if item[0] == B]
    assert first != second


def test_a_larger_percentage_only_adds_to_what_a_smaller_one_draws():
    items = items_of({A: 400, B: 55, C: 4})
    smaller = draw(items, per_kind=3, percent=10)
    larger = draw(items, per_kind=3, percent=20)
    assert set(smaller) < set(larger)


def test_a_larger_per_kind_only_adds_to_what_a_smaller_one_draws():
    items = items_of({A: 400, B: 55, C: 4})
    smaller = draw(items, per_kind=3)
    larger = draw(items, per_kind=5)
    assert set(smaller) < set(larger)
    assert per_stratum(larger) == {A: 5, B: 5, C: 4}


def test_adding_items_to_one_stratum_leaves_the_draw_from_another_unchanged():
    before = draw(items_of({A: 120, B: 60}), percent=10)
    after = draw(items_of({A: 500, B: 60, C: 30}), percent=10)
    assert [item for item in after if item[0] == B] == [
        item for item in before if item[0] == B
    ]


def test_the_result_is_sorted_by_stratum_then_order():
    items = items_of({C: 30, A: 30, B: 30})
    random.Random(3).shuffle(items)
    found = draw(items, per_kind=6)
    assert found == sorted(found)
    # "theses" comes before "works"
    assert [stratum for stratum, _ in found] == [C] * 6 + [A] * 6 + [B] * 6


def test_order_is_the_caller_s_not_the_items_own():
    # ids that sort differently as text and as numbers
    items = [(A, text) for text in ("9", "10", "100", "11", "2", "1")]
    found = sample(items, stratum=lambda item: item[0], order=lambda item: int(item[1]),
                   per_kind=6, seed="s")
    assert [text for _, text in found] == ["1", "2", "9", "10", "11", "100"]


def test_the_draw_follows_the_caller_s_order_not_how_the_items_compare():
    # the same items under two names for the same order key draw alike
    numbers = sample(list(range(1, 201)), stratum=lambda n: A, order=lambda n: n,
                     per_kind=8, seed="s")
    words = sample([f"item-{n}" for n in range(200, 0, -1)], stratum=lambda text: A,
                   order=lambda text: int(text.split("-")[1]), per_kind=8, seed="s")
    assert [f"item-{n}" for n in numbers] == words


# --- the sample when the records change ---------------------------------------
#
# Sign-offs are tied to sampled records and the data is regenerated after
# fixes and re-imports, so a record coming or going must not redraw the rest.


def test_adding_a_record_to_a_large_stratum_keeps_what_was_drawn():
    before = draw(items_of({A: 1030}), per_kind=3, percent=10)
    after = draw(items_of({A: 1031}), per_kind=3, percent=10)
    assert len(before) == 103
    assert len(set(before) & set(after)) >= 100


def test_adding_a_record_anywhere_in_the_order_keeps_what_was_drawn():
    items = [(A, n) for n in range(2, 2062, 2)]
    before = draw(items, per_kind=3, percent=10)
    after = draw([*items, (A, 1)], per_kind=3, percent=10)
    assert len(before) == 103
    assert len(set(before) & set(after)) >= 100


def test_removing_a_record_that_was_not_drawn_changes_nothing():
    items = items_of({A: 200, B: 40})
    before = draw(items, per_kind=10)
    for gone in [item for item in items if item not in before][:25]:
        assert draw([item for item in items if item != gone], per_kind=10) == before


def test_removing_a_record_that_was_drawn_keeps_all_the_others():
    items = items_of({A: 200, B: 40})
    before = draw(items, per_kind=10)
    for gone in before:
        after = draw([item for item in items if item != gone], per_kind=10)
        assert set(before) - {gone} <= set(after)
        assert per_stratum(after) == {A: 10, B: 10}


def test_the_draw_is_the_same_in_every_process():
    # Exact values on purpose: being the same from one run to the next is the
    # behaviour. These were worked out once, by hand, from the rule in the
    # design (rank by SHA-256 of seed, stratum name and order value; take the
    # lowest), and would differ under anything that varies between processes.
    found = draw(items_of({A: 40, C: 12}), per_kind=4)
    assert found == [(C, 5), (C, 9), (C, 10), (C, 12), (A, 6), (A, 26), (A, 30), (A, 36)]


def test_the_draw_from_text_ids_is_the_same_in_every_process():
    items = [(("s",), f"rec-{n}") for n in range(1, 31)]
    found = sample(items, stratum=lambda item: item[0], order=lambda item: item[1],
                   per_kind=5, seed="pinned")
    assert [text for _, text in found] == ["rec-10", "rec-21", "rec-4", "rec-5", "rec-6"]
