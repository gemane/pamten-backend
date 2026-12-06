"""Tests for the pure name-matching helpers extracted from the scraper router."""

from app.scraper.names import (
    _name_words,
    _person_name_variants,
    _entity_name_variants,
)


def test_name_words_strips_punctuation():
    assert _name_words("Warren E. Buffett") == ["Warren", "E", "Buffett"]
    assert _name_words("Page, Larry") == ["Page", "Larry"]


def test_person_variants_reverses_two_word_names():
    assert "Brin Sergey" in _person_name_variants("Sergey Brin")


def test_person_variants_expands_nicknames():
    variants = _person_name_variants("Larry Page")
    assert "Page Larry" in variants          # reversal
    assert "Lawrence Page" in variants        # nickname -> formal
    assert "Page Lawrence" in variants        # formal, reversed


def test_person_variants_handle_three_word_names():
    variants = _person_name_variants("Warren E. Buffett")
    assert "Buffett Warren E" in variants
    assert "Warren Buffett" in variants


def test_person_variants_are_deduped_and_include_original():
    variants = _person_name_variants("Sergey Brin")
    assert variants[0] == "Sergey Brin"
    assert len(variants) == len(set(variants))


def test_entity_variants_strip_leading_the_and_punctuation():
    variants = _entity_name_variants("The Vanguard Group, Inc.")
    assert "Vanguard Group, Inc." in variants   # no "The"
    assert "Vanguard Group Inc" in variants      # no "The", no punctuation
    assert "The Vanguard Group Inc" in variants  # punctuation only




# ── A "Mc" surname brought back from capitals (findings item 222) ─────────────

import pytest  # noqa: E402


@pytest.mark.parametrize("cased, shown", [
    ("Mckenna", "McKenna"), ("Judith J Mckenna", "Judith J McKenna"),
    ("Daniel J Mccarthy", "Daniel J McCarthy"), ("Mckay", "McKay"),
    ("Anne Mcneil-Mcgee", "Anne McNeil-McGee"),
    # too short to be the prefix of a surname; not at a word's start; "Mac" undecided
    ("Mcc", "Mcc"), ("Mc Hammer", "Mc Hammer"), ("FitzMcneil", "FitzMcneil"), ("Mackenzie", "Mackenzie"),
    ("McKenna", "McKenna"), ("", ""),
])
def test_a_mc_surname_gets_its_capital_back(cased, shown):
    from app.scraper.names import restore_mc
    assert restore_mc(cased) == shown


# ── the one nickname table (findings item 224) ───────────────────────────────

from app.scraper.names import NICKNAMES, formal_names, same_given_name  # noqa: E402
import pytest  # noqa: E402


@pytest.mark.parametrize("a, b", [
    ("Greg", "Gregory"),        # the scan knew it, the scrapers did not
    ("gregory", "GREG"),        # either way round, any casing
    ("Ken", "Kenneth"),         # the scrapers knew it, the scan did not
    ("Steve", "Stephen"),       # the two tables disagreed: it is either
    ("Steve", "Steven"),
    ("Ted", "Theodore"),
    ("Ted", "Edward"),
    ("Pat", "Patricia"),
    ("Pat", "Patrick"),
    ("Bob", "Rob"),             # two short names of one formal name
    ("Susan", "Susan"),
])
def test_a_short_name_is_its_formal_name(a, b):
    assert same_given_name(a, b) and same_given_name(b, a)


@pytest.mark.parametrize("a, b", [
    ("Stephen", "Steven"),      # two formal names sharing a short one are two names
    ("Theodore", "Edward"),
    ("Patricia", "Patrick"),
    ("John", "James"),          # a shared first letter is nothing
    ("Greg", "George"),
    ("Bob", "William"),
    ("", "Greg"),
    ("Greg", None),
    ("", ""),                   # no name is not the same name
])
def test_two_names_stay_two(a, b):
    assert not same_given_name(a, b)


def test_formal_names_lists_each_one():
    assert formal_names("Steve") == ("stephen", "steven")
    assert formal_names("Stephen") == ()
    assert formal_names("") == () and formal_names(None) == ()


def test_the_table_is_lower_case_and_points_at_no_short_name():
    for short, formal in NICKNAMES.items():
        assert short == short.lower() and formal and all(f == f.lower() for f in formal)
        assert not set(formal) & set(NICKNAMES), short      # a chain would make "a ~ c" depend on the order asked


def test_person_variants_take_every_formal_name():
    variants = _person_name_variants("Steve Jurvetson")
    assert {"Stephen Jurvetson", "Jurvetson Stephen", "Steven Jurvetson", "Jurvetson Steven"} <= set(variants)


def test_there_is_one_table_only():
    # a second table drifts: 51 names in the duplicate scan beside the scrapers' 30
    from app.routers import persons
    from app.scraper import sec_roster
    assert not hasattr(persons, "_NICKNAMES") and not hasattr(sec_roster, "_NICKNAMES")
    assert persons.same_given_name is same_given_name and sec_roster.same_given_name is same_given_name
