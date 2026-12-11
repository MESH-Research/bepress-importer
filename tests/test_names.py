"""Behavioural tests for reading a free-text list of names."""

import pytest

from bepress_importer.names import parse_name, parse_name_list


def person(family, given=None, suffix=None):
    name = ", ".join(part for part in (family, given, suffix) if part)
    result = {"type": "personal", "name": name, "family_name": family}
    if given:
        result["given_name"] = given
    return result


class TestOneName:
    def test_given_name_then_family_name(self):
        assert parse_name_list("Hugh MacDougall") == [person("MacDougall", "Hugh")]

    def test_middle_initials_stay_with_the_given_name(self):
        assert parse_name_list("Anthony W. Lee") == [person("Lee", "Anthony W.")]

    def test_family_name_first_with_a_comma(self):
        assert parse_name_list("Lovelace, Ada") == [person("Lovelace", "Ada")]

    def test_a_single_word_is_a_family_name(self):
        assert parse_name_list("Silberstang") == [person("Silberstang")]

    def test_a_lower_case_particle_belongs_to_the_family_name(self):
        assert parse_name_list("Anna von Rath") == [person("von Rath", "Anna")]

    def test_a_capitalised_particle_belongs_to_the_family_name(self):
        assert parse_name_list("Maria Elena Del Campo") == [
            person("Del Campo", "Maria Elena")
        ]

    def test_a_particle_in_capitals_belongs_to_the_family_name(self):
        assert parse_name_list("PIETER VAN DER BERG") == [person("VAN DER BERG", "PIETER")]

    def test_a_first_name_spelt_like_a_particle_is_a_given_name(self):
        assert parse_name_list("Van Hale") == [person("Hale", "Van")]

    def test_a_generational_suffix_is_kept_apart(self):
        assert parse_name_list("Robert C. Leitz III") == [
            person("Leitz", "Robert C.", "III")
        ]

    def test_an_academic_title_is_left_out(self):
        assert parse_name_list("Dr. Murat Gokcek") == [person("Gokcek", "Murat")]

    def test_a_closing_full_stop_is_not_part_of_the_name(self):
        assert parse_name_list("Herman Siemens.") == [person("Siemens", "Herman")]

    def test_a_body_is_not_split_into_given_and_family_names(self):
        assert parse_name_list("Kulturwissenschaftliches Institut Essen") == [
            {"type": "organizational", "name": "Kulturwissenschaftliches Institut Essen"}
        ]

    @pytest.mark.parametrize("text", ["", "   ", "et al.", "editor", ";", ", and"])
    def test_a_cell_naming_nobody_gives_nobody(self, text):
        assert parse_name_list(text) == []


class TestSeveralNames:
    @pytest.mark.parametrize(
        "text",
        [
            "R. Kitchen and N. Thrift",
            "R. Kitchen & N. Thrift",
            "R. Kitchen, N. Thrift",
            "R. Kitchen; N. Thrift",
            "R. Kitchen with N. Thrift",
            "R. Kitchen , N. Thrift",
            "R. Kitchen  and  N. Thrift",
        ],
    )
    def test_the_usual_separators(self, text):
        assert parse_name_list(text) == [person("Kitchen", "R."), person("Thrift", "N.")]

    def test_a_list_closed_with_a_comma_and_and(self):
        assert parse_name_list("Lee B. Brown, David Goldblatt, and Stephanie Patridge") == [
            person("Brown", "Lee B."), person("Goldblatt", "David"),
            person("Patridge", "Stephanie"),
        ]

    def test_names_are_kept_in_the_order_given(self):
        names = parse_name_list("Zed Young, Amy Adams and Mo Brown")
        assert [n["family_name"] for n in names] == ["Young", "Adams", "Brown"]

    def test_a_word_containing_and_is_not_a_separator(self):
        assert parse_name_list("Andrea Sandler and Randy Brand") == [
            person("Sandler", "Andrea"), person("Brand", "Randy")
        ]

    def test_a_list_of_family_names_alone(self):
        assert parse_name_list("Goldstein, Hazy, and Silberstang") == [
            person("Goldstein"), person("Hazy"), person("Silberstang")
        ]


class TestFamilyNameFirstLists:
    def test_pairs_joined_by_and(self):
        assert parse_name_list("Altenbach, Holm and Öchsner, Andreas") == [
            person("Altenbach", "Holm"), person("Öchsner", "Andreas")
        ]

    def test_initials_after_each_family_name(self):
        assert parse_name_list("Jones, M.R., Popper, A.N., Fay, R.R.") == [
            person("Jones", "M.R."), person("Popper", "A.N."), person("Fay", "R.R.")
        ]

    def test_initials_with_and_between_the_last_two(self):
        assert parse_name_list("Abbott, L.D. and Hancock, G.S.") == [
            person("Abbott", "L.D."), person("Hancock", "G.S.")
        ]

    def test_an_initial_trailing_the_family_name_without_a_comma(self):
        assert parse_name_list("Thompson, D. R., Huntley, M. A., & Suurtamm C") == [
            person("Thompson", "D. R."), person("Huntley", "M. A."), person("Suurtamm", "C")
        ]


class TestWordsThatAreNotNames:
    @pytest.mark.parametrize(
        "text",
        [
            "Adrian Guiu, editor",
            "Adrian Guiu, Editor",
            "Adrian Guiu (ed.)",
            "Adrian Guiu, ed.",
            "Adrian Guiu. editor",
            "Adrian Guiu, coordinadora",
            "Adrian Guiu, et al.",
            "Adrian Guiu et al",
        ],
    )
    def test_a_role_or_et_al_after_one_name(self, text):
        assert parse_name_list(text) == [person("Guiu", "Adrian")]

    def test_a_role_after_every_name(self):
        assert parse_name_list("Philip Barnard, editor ; Hilary Emmett, editor") == [
            person("Barnard", "Philip"), person("Emmett", "Hilary")
        ]

    def test_a_role_after_the_whole_list(self):
        assert parse_name_list("Mary Jo Lodge and Paul R. Laird, editors") == [
            person("Lodge", "Mary Jo"), person("Laird", "Paul R.")
        ]

    def test_a_name_that_only_begins_like_a_role_word_is_kept(self):
        assert parse_name_list("Ed Edmonds") == [person("Edmonds", "Ed")]


class TestOnePerson:
    def test_given_name_then_family_name(self):
        assert parse_name("Hugh MacDougall") == person("MacDougall", "Hugh")

    def test_a_single_word_is_a_family_name(self):
        assert parse_name("Silberstang") == person("Silberstang")

    def test_a_capitalised_particle_belongs_to_the_family_name(self):
        assert parse_name("Maria Elena Del Campo") == person("Del Campo", "Maria Elena")

    @pytest.mark.parametrize(
        "text",
        ["Dr. Ana Reyes", "Dr Ana Reyes", "Prof. Ana Reyes", "Professor Ana Reyes"],
    )
    def test_a_title_is_left_out(self, text):
        assert parse_name(text) == person("Reyes", "Ana")

    def test_family_name_first_with_a_comma(self):
        assert parse_name("Carver, Jane A.") == person("Carver", "Jane A.")

    def test_a_family_name_of_two_words_before_the_comma(self):
        assert parse_name("Del Campo, Maria") == person("Del Campo", "Maria")

    @pytest.mark.parametrize("suffix", ["Jr.", "Jr", "Sr.", "II", "III", "IV"])
    def test_a_suffix_after_a_comma_is_not_a_given_name(self, suffix):
        assert parse_name(f"Robert T. Lane, {suffix}") == person("Lane", "Robert T.", suffix)

    @pytest.mark.parametrize("suffix", ["Jr.", "III"])
    def test_a_suffix_without_a_comma_is_not_the_family_name(self, suffix):
        assert parse_name(f"John Carver {suffix}") == person("Carver", "John", suffix)

    def test_a_suffix_after_family_name_and_given_name(self):
        assert parse_name("Lane, Robert T., Jr.") == person("Lane", "Robert T.", "Jr.")

    @pytest.mark.parametrize(
        "degree",
        ["Ph.D.", "PhD", "Ph. D.", "Ph. D", "ph.d.", "D.Phil.", "Ed.D.", "M.D.", "MD", "M.F.A."],
    )
    def test_a_degree_after_a_comma_is_left_out(self, degree):
        assert parse_name(f"Jane Q. Okafor, {degree}") == person("Okafor", "Jane Q.")

    def test_a_degree_after_a_suffix_is_left_out_and_the_suffix_kept(self):
        assert parse_name("Robert T. Lane, Jr., Ph.D.") == person("Lane", "Robert T.", "Jr.")

    def test_a_degree_after_family_name_and_given_name_is_left_out(self):
        assert parse_name("Okafor, Jane Q., Ph.D.") == person("Okafor", "Jane Q.")

    def test_initials_after_a_lone_family_name_are_not_a_degree(self):
        assert parse_name("Okafor, M.D.") == person("Okafor", "M.D.")

    def test_a_cell_is_one_person_whatever_words_the_name_holds(self):
        assert parse_name("Helen Press") == person("Press", "Helen")

    @pytest.mark.parametrize(
        "text", ["", "   ", ",", "N/A", "n/a", "N / A", "NA", "N.A.", "n.a", " N/A "]
    )
    def test_a_cell_naming_nobody_gives_nobody(self, text):
        assert parse_name(text) is None

    def test_a_name_that_only_begins_like_not_applicable_is_kept(self):
        assert parse_name("Na Li") == person("Li", "Na")
