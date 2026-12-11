"""Behavioural tests for the bundled lists of names."""

import pytest

from bepress_importer.vocab import load_names


class TestTheDigitalCommonsDisciplines:
    def test_a_discipline_is_on_the_list(self):
        assert "History" in load_names("dc-disciplines")

    def test_a_name_with_commas_of_its_own_is_one_name(self):
        names = load_names("dc-disciplines")
        assert "Race, Ethnicity and Post-Colonial Studies" in names
        assert "Lesbian, Gay, Bisexual, and Transgender Studies" in names
        assert "Race" not in names

    def test_a_name_is_given_without_the_tiers_above_it(self):
        names = load_names("dc-disciplines")
        assert "Military History" in names
        assert not [name for name in names if ": " in name]

    def test_nothing_but_names_is_on_the_list(self):
        names = load_names("dc-disciplines")
        assert names
        assert not [name for name in names if name.startswith("#")]
        assert not [name for name in names if name != " ".join(name.split())]

    def test_no_name_is_listed_twice(self):
        names = load_names("dc-disciplines")
        assert len(set(names)) == len(names)


class TestAnUnknownList:
    def test_it_is_refused_by_name(self):
        with pytest.raises(ValueError, match="no-such-list"):
            load_names("no-such-list")
