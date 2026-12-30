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
    from app import person_names
    from app.scraper import sec_roster
    assert not hasattr(person_names, "_NICKNAMES") and not hasattr(sec_roster, "_NICKNAMES")
    assert person_names.same_given_name is same_given_name and sec_roster.same_given_name is same_given_name


# ── What a cover page writes around a name (findings item 354) ───────────────

@pytest.mark.parametrize("typed, name, former", [
    ('Roelof Botha ("RB")', "Roelof Botha", None),
    ("Argan, Inc. (“AGX”)", "Argan, Inc.", None), ("Argan, Inc. (‘AGX’)", "Argan, Inc.", None),
    ('Sofinnova Management X, L.P. ( "SM X LP" )', "Sofinnova Management X, L.P.", None),
    ('SC US (TTGP), Ltd. ("SC US (TTGP)")', "SC US (TTGP), Ltd.", None),            # brackets of the name's own stay
    ('William ("Bill") Healy', "William Healy", None),
    ('Fund X, L.P. ("Fund X"), a Delaware partnership', "Fund X, L.P., a Delaware partnership", None),
    ('Control Empresarial de Capitales S.A. de C.V, formerly known as Inversora Carso, S.A. de C.V. ("Control Empresarial")',
     "Control Empresarial de Capitales S.A. de C.V", "Inversora Carso, S.A. de C.V."),
    ("Beta Holdings LLC f/k/a Alpha Holdings LLC", "Beta Holdings LLC", "Alpha Holdings LLC"),
    ('Trust No. F/0008 (the "Telmex Trust")', 'Trust No. F/0008 (the "Telmex Trust")', None),      # what it is called at all
    ("Alibaba Information Port (Wulanchabu) Co., Ltd.", "Alibaba Information Port (Wulanchabu) Co., Ltd.", None),
    ("Formerly Known As Holdings LLC", "Formerly Known As Holdings LLC", None),                    # nothing before it
    # in brackets (findings item 382); a text cover's reader has cut the last one
    ("FIG Blue LLC (f/k/a FIG Corp.)", "FIG Blue LLC", "FIG Corp."),
    ("AT&T International, Inc. (formerly known as SBC International, Inc.", "AT&T International, Inc.", "SBC International, Inc."),
    ("INVESTOR GROWTH CAPITAL LIMITED (f/k/a Investor ( Guernsey ) Ltd.", "INVESTOR GROWTH CAPITAL LIMITED", "Investor ( Guernsey ) Ltd."),
    ("INVESTOR GROWTH CAPITAL LIMITED (f/k/a Investor (Guernsey) Limited)", "INVESTOR GROWTH CAPITAL LIMITED", "Investor (Guernsey) Limited"),
    ("Point72 Capital Advisors, Inc. (formerly S.A.C. Capital Advisors, Inc.)", "Point72 Capital Advisors, Inc.", "S.A.C. Capital Advisors, Inc."),
    ("Ault Lending, LLC (formerly, Digital Power Lending, LLC)", "Ault Lending, LLC", "Digital Power Lending, LLC"),
    ("John Hancock Life Insurance Company (formerly named John Hancock Mutual Life Insurance Company)",
     "John Hancock Life Insurance Company", "John Hancock Mutual Life Insurance Company"),
    ("Beta (fka Alpha) Holdings LLC", "Beta Holdings LLC", "Alpha"),                               # the name goes on behind it
    ('Citigroup Global Markets Holdings Inc. f/k/a "Salomon Smith Barney Holdings Inc."',
     "Citigroup Global Markets Holdings Inc.", "Salomon Smith Barney Holdings Inc."),
    ("(formerly Alpha LLC)", "(formerly Alpha LLC)", None),                                        # all there is
    ("Swank Energy Income Advisors, LP (n/k/a Cushing MLP Asset Management, LP)",                  # the later name: left as typed
     "Swank Energy Income Advisors, LP (n/k/a Cushing MLP Asset Management, LP)", None),
    ('("RB")', '("RB")', None), ("", "", None), (None, "", None),
    # a tax number (findings item 380), as two of Pfizer's 13Gs have it, and brackets that hold another number
    ("Pfizer Inc. (IRS Identification No.: 13-5315170)", "Pfizer Inc.", None),
    ("Pfizer Ventures (US) LLC (IRS Indentification No. 82-5524518 )", "Pfizer Ventures (US) LLC", None),
    ("TCV X (A), L.P. (13-3669571)", "TCV X (A), L.P.", None), ("(13-3669571)", "(13-3669571)", None),
    ("RWWM Inc. 401(k) Plan (2025-10)", "RWWM Inc. 401(k) Plan (2025-10)", None),
    ("TCV X (A) 13-3669571 LP", "TCV X (A) 13-3669571 LP", None),                                  # not in brackets: left as typed
])
def test_a_covers_shorthand_is_no_part_of_the_name(typed, name, former):
    from app.scraper.names import without_shorthand
    assert without_shorthand(typed) == (name, former)


@pytest.mark.parametrize("typed, name", [
    ("Dr. James I. Healy", "James I. Healy"), ("Mr Raymond Debbane", "Raymond Debbane"), ("Prof. Dr. Ana Bauer", "Ana Bauer"),
    ("Athena Countouriotis, M.D.", "Athena Countouriotis"), ("Noubar B. Afeyan, Ph.D", "Noubar B. Afeyan"),
    ("Ana Bauer, MD, PhD", "Ana Bauer"), ("Ana Bauer, Jr., Esq.", "Ana Bauer, Jr."),
    ("Dr. Healy", "Dr. Healy"),                               # all there is
    ("Sir Richard Branson", "Sir Richard Branson"),           # a style borne with the name
    ("Jack Ma", "Jack Ma"), ("Ana MD", "Ana MD"), ("Drew Mrs", "Drew Mrs"), ("Missy Elliott Jones", "Missy Elliott Jones"),
    ("Ana Bauer, Jr.", "Ana Bauer, Jr."), ("", ""), (None, ""),
])
def test_titles_and_degrees_are_no_part_of_a_persons_name(typed, name):
    from app.scraper.names import without_titles
    assert without_titles(typed) == name


@pytest.mark.parametrize("typed, name", [
    # every way of saying it on the schedules saved here (findings item 380)
    ("Philip A. Norcross, individually and in his capacity as Manager and Trustee", "Philip A. Norcross"),
    ("Susan D. Hudson, in her capacity as Manager and a Trustee", "Susan D. Hudson"),
    ("Ralph Lauren, individually and as trustee", "Ralph Lauren"),
    ("G. Zachary Gund, as trustee, sole manager or co-manager", "G. Zachary Gund"),
    ("Lindsey Gund, as trustee for the Zach and Lindsey Gund Foundation", "Lindsey Gund"),
    ("Mark Pearson, as AXA Voting Trustee", "Mark Pearson"),
    ("Wayne K. Goldstein (in the capacity described herein", "Wayne K. Goldstein"),     # the older reader drops the last bracket
    ("David C. Brown (In his capacity as a member of the Employee Shareholders Committee)", "David C. Brown"),
    ("BARBARA K. WHITMAN, TRUSTEE UNDER TRUST AGREEMENTS DATED DECEMBER 21, 2003", "BARBARA K. WHITMAN"),
    ("Nancie Cooper and Monica Lavin as trustees of the Cooper 2020 Family Trust", "Nancie Cooper and Monica Lavin"),
    # and the ways the phrase has besides
    ("Ana Bauer, not individually but solely as Trustee", "Ana Bauer"), ("Ana Bauer solely as co-trustee", "Ana Bauer"),
    ("Ana Bauer, acting in her individual capacity", "Ana Bauer"), ("Ana Bauer as the sole executor of an estate", "Ana Bauer"),
    ("Dr. Ana Bauer, Jr., M.D., as trustee", "Ana Bauer, Jr."),
    # EDGAR's records have no comma (findings item 368)
    ("DOE JANE M TRUSTEE", "DOE JANE M"), ("Doe Jane Co-Trustee", "Doe Jane"), ("DOE JANE TRUSTEES", "DOE JANE"),
    ("DOE JANE M AS TRUSTEE", "DOE JANE M"),
    # a name is all there is, or holds such a word itself
    ("Doe Trustee", "Doe Trustee"), ("TRUSTEE", "TRUSTEE"), ("Trustee Jane M", "Trustee Jane M"),
    ("Sole Andrew L.", "Sole Andrew L."), ("Khalid As Sudairi", "Khalid As Sudairi"), ("Manager John", "Manager John"),
    ("(as trustee)", "(as trustee)"), ("Ana Bauer, Jr.", "Ana Bauer, Jr."),
])
def test_what_somebody_signs_as_is_no_part_of_their_name(typed, name):
    from app.scraper.names import without_titles
    assert without_titles(typed) == name


# ── A footnote's mark beside a name (findings item 416) ───────────────────────

@pytest.mark.parametrize("written, name", [
    ("Gill Andrews Pratt (1)", "Gill Andrews Pratt"), ("Koji Kobayashi(2)", "Koji Kobayashi"),
    ("Akio Toyoda ( 13 ) (4)", "Akio Toyoda"), ("Jane Doe\u2020", "Jane Doe"), ("**Jane Doe", "Jane Doe"),
    ("Jane Doe\u00b9\u00b2, Director", "Jane Doe, Director"), ("Jane (1) Doe", "Jane Doe"),
    # letters in brackets and a bare number are part of a name
    ("Fan (FJ) Jiang", "Fan (FJ) Jiang"), ("683 Capital", "683 Capital"), ("Jane Doe 3rd", "Jane Doe 3rd"),
    ("", ""), (None, ""),
])
def test_a_footnote_s_mark_is_no_part_of_a_name(written, name):
    from app.scraper.names import without_footnote_marks
    assert without_footnote_marks(written) == name
