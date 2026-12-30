"""Whose name a mention is, when a person is deleted (`app.node_forget._means`). What the delete then
does to the rows is `tests/integration/test_node_forget_it.py`'s business, against a real database."""
import pytest

from app import node_forget
from app.mentions import Names, of_rows

JANE = Names([{"full_name": "Jane Quincy Example", "aliases": ["Jane Example"], "sec_cik": "1234567"}])
#: others tied to the same company or group: a namesake, a son and a trust
OTHERS = of_rows([{"full_name": "Jane Example", "sec_cik": None}, {"full_name": "Jane Example Jr.", "sec_cik": "7777777"},
                  {"name": "The Jane Example Family Trust"}])


@pytest.mark.parametrize("name, cik, tied, hers", [
    ("Somebody Else", "0001234567", False, True),                    # a number says whose it is …
    ("Jane Quincy Example", "0007777777", True, False),              # … against the name as well
    ("EXAMPLE JANE Q", None, False, True), ("Jane Q. Example", None, True, True),
    ("Jane Example", None, False, False),                            # the namesake's: she has nothing to do with the place
    ("Jane Example", None, True, True),                              # hers or the namesake's, nobody can tell: it goes
    ("Jane Example Jr.", None, True, False), ("THE JANE EXAMPLE FAMILY TRUST", None, True, False),
    ("The Jane Example 2012 Trust", None, False, True),              # called after her, and no record of its own
    ("Richard Roe", None, True, False), (None, None, True, False),
])
def test_whose_a_mention_is(name, cik, tied, hers):
    assert bool(node_forget._means(JANE, OTHERS, name, cik, tied)) is hers


def test_beside_nobody_every_mention_is_theirs():
    assert node_forget._means(JANE, Names(), "Jane Example") and not node_forget._means(JANE, Names(), "John Example")
