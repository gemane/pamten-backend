"""Whether a text that holds no id names a certain person or company (`app.mentions`).

A wrong no shows the name of somebody who asked not to be shown, a wrong yes
leaves one entry out of a list. So the cases that must be found come first."""
import pytest

from app.mentions import Names, of_rows


def person(full_name, *aliases, **more):
    return Names([{"full_name": full_name, "aliases": list(aliases), **more}])


@pytest.mark.parametrize("record, said", [
    ("Jane Example", "Jane Example"),
    ("Jane Example", "EXAMPLE JANE"),                                 # EDGAR's order and case
    ("Jane Quincy Example", "EXAMPLE JANE Q"),
    ("Jane Quincy Example", "Jane Q. Example"),
    ("Jane Quincy Example", "Jane Example"),                          # a filing leaves the middle name out …
    ("Jane Example", "Jane Q. Example"),                              # … or knows one the record lacks
    ("Jane Q. Example", "Dr. Jane Example Jr."),
    ("Jane Example", "The Jane Example 2012 Revocable Trust"),        # something called after the person
    ("Jane Example", "Estate of Jane Example"),
    ("José Muñoz Example", "Jose Munoz Example"),
    ("Jörg Example", "Joerg Example"), ("Jörg Example", "Jorg Example"), ("Joerg Example", "Jörg Example"),
    ("Juan Doe Example", "Juan Doe"),                                 # two surnames, of which one is said
    ("馬化騰", "馬化騰"), ("Prince", "PRINCE"),                         # a name of one word is all there is
    ("John Example, III", "EXAMPLE JOHN Q III"), ("John Example, III", "John Example"),
    ("John Example, III", "John Example II and John Example III"),    # father and son
    ("John Example, III", "John Example Trust II"),                   # the second trust, not the second John
    ("John Example", "John Example Jr."),                             # the record does not say which one it is
])
def test_a_person_in_another_spelling(record, said):
    assert person(record).party(said) and person(record).text(said)


@pytest.mark.parametrize("record, said", [
    ("Jane Quincy Example", "Jane R. Example"),                       # another middle name
    ("Thomas Edward Doe", "Thomas W. Doe"),
    ("Jane Example", "John Example"), ("Jane Example", "Example Capital LLC"),
    ("Ann Johnson", "JOHNSON & JOHNSON"),
    ("Juan Doe Example", "Pedro Doe Example"),                        # a brother
    ("John Example, III", "John Q. Example II"), ("John Example, III", "EXAMPLE JOHN Q JR"),    # the father
    ("John Example Jr.", "The John Example Sr. Trust"),
    ("Prince", "Prince Holdings"),                                    # one word says too little inside a longer name
    ("Jane Example", ""), ("Jane Example", None),
])
def test_somebody_else(record, said):
    assert not person(record).party(said) and not person(record).text(said)


def test_the_brother_of_a_person_with_an_alias_in_edgars_order():
    """An alias may be written surname first, so its first and last word are no given name and surname."""
    juan = person("Juan Doe Example", "DOE EXAMPLE JUAN", "Example Juan Doe")
    assert not juan.party("Pedro Doe Example")
    assert juan.party("Doe Example Juan") and juan.party("Juan Doe")


def test_a_number_says_who_it_is_whatever_the_name():
    jane = person("Jane Example", sec_cik="1234567")
    assert jane.party("Somebody Else", "0001234567") and jane.number(1234567)
    assert not jane.number("7654321") and not jane.number(None) and not jane.party(None)


def test_a_company_by_its_whole_name():
    """"Example Trading" is not in "Example Trading Partners": the second is a company of its own."""
    one = Names([], [{"name": "Example Trading Ltd.", "aliases": ["XT Holdings"], "former_names": ["Sample Works plc|2020-01-01"]}])
    assert one.party("EXAMPLE TRADING LIMITED") and one.party("xt holdings") and one.party("Sample Works")
    assert not one.party("Example Trading Partners") and not one.party("Trading Example")


def test_a_company_in_a_sentence():
    one = Names([], [{"name": "Example Trading Ltd."}, {"name": "Energy Inc."}])
    assert one.text("one holding of Example Trading Ltd. together on Schedule 13D")
    assert one.text("the shares of example trading, as filed")
    assert not one.text("a company in the energy sector")             # one word is no name in a sentence
    assert not one.text("Example Tradings and others") and not one.text(None)


def test_word_for_word():
    jane = person("Jane Example Jr.", "EXAMPLE JANE")
    assert jane.called("example, jane") and jane.called("Jane Example Jr")
    assert not jane.called("Jane Q. Example") and not jane.called("Jane Example Sr.") and not jane.called(None)
    assert Names([], [{"name": "Example Trading Ltd."}]).called("EXAMPLE TRADING LIMITED")


def test_nobody_is_named_by_nothing():
    assert not Names().party("Jane Example") and not Names().text("Jane Example") and not Names().called("Jane Example")
    assert not person(None).party("Jane Example") and not person("Mr.").party("Mr. Example")


def test_rows_of_both_kinds():
    both = of_rows([{"full_name": "Jane Example", "name": None}, {"name": "Example Trading Ltd.", "full_name": None}])
    assert both.party("Example Jane") and both.party("Example Trading")
