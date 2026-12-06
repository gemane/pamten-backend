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
