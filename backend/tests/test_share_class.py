"""Whether two covers are about different share classes (findings item 357).
The titles are those of Schedule 13Ds on dev, 2026-12-24."""
import pytest

from app.share_class import of_another_class, series_letter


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
    ("Class A Common Stock", None), ("Common Stock", None), ("Series A", None), (None, None),
    ("Common Stock, Series of Shares", None), ("Series A Preferred Stock", None), ("Series 2026-A Notes", None),
    ("Series A Convertible Notes due 2030, exchangeable for common stock", None), ("Series B Trust Units and Shares", None)])
def test_a_series_of_ordinary_shares_is_a_class(title, letter):
    """Findings item 350."""
    assert series_letter(title) == letter
