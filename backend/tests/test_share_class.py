"""Whether two covers are about different share classes (findings item 357).
The titles are those of Schedule 13Ds on dev, 2026-12-24."""
import pytest

from app.share_class import class_name, classes_by_number, classes_meant, in_short, of_another_class, series_letter


@pytest.mark.parametrize("one, other", [
    ("Class B Common Stock", "Class A Common Stock"),                                              # Bio-Rad
    ("Class B Common Stock, $1.00 Par Value", "Class A Common Stock, $1.00 Par Value"),            # First Citizens
    ("CLASS B COMMON STOCK", "Class  A Ordinary Shares"),
    ("Series B Common Stock", "Series A Liberty Live Common Stock"),
    ("Class 2 Common Stock", "Class 1 Common Stock"),
])
def test_two_lettered_classes_with_none_in_common(one, other):
    assert of_another_class(one, other) is True
    assert of_another_class(other, one) is True


@pytest.mark.parametrize("one, other", [
    ("Class A Common Stock", "Class A Ordinary Shares, par value $0.01 per share"),
    ("Common Shares", "Voting Common Stock"),                                                      # NovaGold
    ("Class A Common Stock and Class V Common Stock", "Class A Common Stock"),                     # Rush Street
    ("Class A Common Stock Class B Common Stock", "Class B Common Stock"),
    ("Class A Common Stock, par value $0.01 per share", "Class A Common Stock, par value $0.01 per share, "
     "Series A Mandatorily Convertible Preferred Stock, par value $0.01 per share"),               # New Fortress Energy
    ("Common Stock", "Class B Common Stock"),                                                      # no letter contradicts none
    (None, "Class B Common Stock"), ("", ""), (None, None),
])
def test_the_same_class_or_nothing_that_says_otherwise(one, other):
    assert of_another_class(one, other) is False
    assert of_another_class(other, one) is False


@pytest.mark.parametrize("title, letter", [
    ("Series C Liberty Live Group common stock, par value $0.01 per share", "C"), ("series a ordinary shares", "A"),
    ("Series L Shares, without par value", "L"),
    ("COM SER C", "C"), ("COM SHS SER A", "A"), ("Common Stock, Series B", "B"),                    # a manager's list, and the other order
    ("COM SERVICES", None), ("SER A PFD SHS", None),
    ("Class A Common Stock", None), ("Common Stock", None), ("Series A", None), (None, None),
    ("Common Stock, Series of Shares", None), ("Series A Preferred Stock", None), ("Series 2026-A Notes", None),
    ("Series A Convertible Notes due 2030, exchangeable for common stock", None), ("Series B Trust Units and Shares", None)])
def test_a_series_of_ordinary_shares_is_a_class(title, letter):
    """Findings item 350."""
    assert series_letter(title) == letter


@pytest.mark.parametrize("title, company, letters, name", [
    ("Series C Liberty Live Common Stock, par value $0.01", "Liberty Media Corp", "c", "live"),
    ("Liberty Media Corporation Series C Liberty Live Common Stock", "Liberty Media Corp", "c", "live"),
    ("Series C Liberty Live Group common stock, par value $0.01 per share", "Liberty Media Corp", "c", "live"),
    ("Series C Liberty SiriusXM Common Stock (LSXMK)", "Liberty Media Corp", "c", "siriusxm"),
    ("SERIES C SIRIUS XM COMMON STOCK", "Liberty Media Corp", "c", "siriusxm"),
    ("Series A Liberty Formula One Common Stock", "Liberty Media Corp", "a", "formulaone"),
    ("Series A common stock, par value $0.01 per share", "Liberty Media Corp", "a", ""),
    ("Liberty Live Common Stock, par value $0.01 per share; and Series B Liberty Live Common Stock", "Liberty Media Corp", "b", "livelive"),
    ("Class B Common Stock", "CONSTELLATION BRANDS, INC.", "b", ""), ("Class B", "Box", "b", ""), ("Class 1 Shares", "X", "1", ""),
    ("Class A Shares Representing Limited Liability Company Interests.", "New Fortress Energy LLC", "a", ""),
    ("Class A Common Stock and Class B Common Stock", "X", "ab", ""),
    ("Class A Common Stock (Non-Voting)", "X", "a", "nonvoting"),                                   # no ticker: it says which
    ("Common Stock", "Liberty Media Corp", "", ""), ("", "X", "", ""), (None, "X", "", "")])
def test_the_class_a_title_names(title, company, letters, name):
    """Findings item 351: the titles of Liberty Media's notices and of the statements on it."""
    assert class_name(title, company) == (frozenset(letters), name)


class TestWhichClassAStatementIsAbout:
    """Findings item 474. Alphabet's numbers, as the statements about it have them."""
    A, C = "02079K305", "02079K107"

    def test_a_number_is_of_the_class_most_statements_give_it_to(self):
        """Bio-Rad's founders report Class B under the number of Class A."""
        said = [(self.A, "Class A Common Stock"), (self.A.lower(), "CL A"), (self.A, "Class B Common Stock"),
                (self.C, "Class C Capital Stock"), (None, "Class B Common Stock"), ("X", "Common Stock"),
                *[(self.C, "Class A Common Stock and Class C Capital Stock")] * 2, (self.C, "Class A Preferred Stock")]
        assert classes_by_number(said) == {self.A: "A", self.C: "C"}
        assert classes_by_number([]) == {}

    @pytest.mark.parametrize("title, number, meant", [
        ("Class C Capital Stock", A, {"C"}),                                     # the title comes first
        ("Class A Common Stock, Class B Common Stock", None, {"A", "B"}),        # a founder's
        ("Series A Common Stock", None, {"A"}),
        ("Common Stock", A, {"A"}), ("Common Stock", A.lower(), {"A"}),          # Vanguard's
        ("Common Stock", "000000000", set()), ("Common Stock", None, set()), (None, None, set())])
    def test_by_its_title_else_by_its_number(self, title, number, meant):
        assert classes_meant(title, number, {self.A: "A", self.C: "C"}, {"A": 5.8e9, "B": 8e8, "C": 5.5e9}) == meant

    def test_the_common_shares_without_a_letter_are_a_class_where_the_cover_counts_them(self):
        assert classes_meant("Common Stock", None, {}, {"": 9e7, "B": 5e6}) == {""}
        assert classes_meant("Common Stock", "1", {"1": "B"}, {"": 9e7, "B": 5e6}) == {"B"}
        assert classes_meant("Warrants", None, {}, {"": 9e7, "B": 5e6}) == set()


@pytest.mark.parametrize("title, said", [
    ("Class C Capital Stock, par value $0.0001 per share", "Class C"), ("CL B NEW", "Class B"), ("COM SER C", "Series C"),
    ("Class A and Class B Common Stock", "Class A, Class B"), ("Common Stock, $0.01 par value", "Common Stock"), ("Common Stock", "Common Stock"),
    ("Class R6 Shares", "Class R6"), ("Class V-1 Common Stock", "Class V-1"), ("Series 2026 Notes", "Series 2026"),      # a fund's, with a number
    ("", None), (None, None)])
def test_a_title_as_a_page_says_it(title, said):
    assert in_short(title) == said
