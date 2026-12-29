"""One order for a person's names (`person_names.name_order`): the filings'
writer, the merge of two entries and the duplicate check compare by it."""
from itertools import permutations

import pytest

from app.person_dedup import _member, _stays_first
from app.person_names import lacks_accents, name_grounds, name_order


def test_the_grounds_from_a_guess_to_the_persons_own_document():
    assert [name_grounds(b) for b in ("record", "typed", "order", "document")] == [0, 1, 2, 3]
    assert name_grounds(None) == name_grounds("") == name_grounds("something new") == 0


@pytest.mark.parametrize("better, worse", [
    # findings item 399: a family's Schedule 13D types it, EDGAR's record is turned on a guess
    (("Patrick Slim Domit", "typed"), ("Domit Patrick Slim", "record")),
    (("Carlos Slim Domit", "typed"), ("Domit Carlos Slim Junior", None)),               # … however long the other is
    # what a schedule types is no better than what a document says, and that no better than the person's own
    (("Rachel de Oliveira Maia", "order"), ("Rachel Teixeira de Oliveira Maia", "typed")),
    (("Rachel Maia", "document"), ("Rachel de Oliveira Maia", "order")),
    # equally grounded: the longer, then the later letters
    (("Noubar B. Afeyan", "typed"), ("Noubar Afeyan", "typed")),
    (("Peter A Feld", "record"), ("Feld Peter", None)),
    (("Sylvia dos Anjos", "document"), ("Sylvia Dos Anjos", "document")),
])
def test_of_two_names_the_better_grounded_stands(better, worse):
    assert name_order(*better) > name_order(*worse)
    assert max(better, worse, key=lambda n: name_order(*n)) == max(worse, better, key=lambda n: name_order(*n)) == better


@pytest.mark.parametrize("name, others, lacks", [
    ("Soren Example", ["Søren Example"], True),
    ("Soeren Example", ["Søren Example"], True),                         # the accent written out
    ("Jurgen Mueller", ["Jürgen Müller", "Kim Example"], False),       # half of each is neither
    ("Søren Example", ["Soren Example", "Søren Example"], False),
    ("Jose Garcia Núñez", ["José García Núñez"], True),                # some of them is not all
    ("Soren Example", ["Søren Exampel", None, ""], False),               # another name
    ("Jose Example", ["Jose\u0301 Example"], True),                     # the accent as a character of its own
    ("Jean-Paul Example", ["Jean–Paul Example"], False),               # a long dash is no accent …
    ("Adam Example", ["Ａdam Example"], False),                        # … nor is a wide letter
    ("Søren Example", ["Soren Example"], False),
    (None, ["Søren Example"], False),
])
def test_a_name_that_another_spells_with_its_accents(name, others, lacks):
    assert lacks_accents(name, others) is lacks


class TestWhichEntryStays:
    """The entry a merge keeps never hangs on the order the database lists its rows in."""

    @staticmethod
    def _person(pid, name, basis=None, qid=None):
        return {"id": pid, "full_name": name, "wikidata_id": qid, "name_basis": basis, "match_keys": ["v:2026-01-01"]}

    @pytest.mark.parametrize("ranked", [
        [("w", "A Very Long Name Indeed", None, "Q1", 0), ("s", "Al Gore", "document", None, 9)],     # the Wikidata item
        [("s1", "Patrick Slim Domit", None, None, 3), ("s2", "Al Gore", "document", None, 2)],        # the most connected
        [("s1", "Rachel de Oliveira Maia", "typed", None, 2), ("s2", "Rachel Maia", "record", None, 2)],   # the better name
        [("s1", "Ann Smith", "typed", None, 2), ("s2", "Ann T Smith", "typed", None, 2)],             # the shorter one
        # the name itself: América Móvil, whose two entries' names are of one length, 18 letters each,
        # and small letters before capitals
        [("s2", "Patrick Slim Domit", None, None, 2), ("s1", "Domit Patrick Slim", None, None, 2)],
        [("s2", "Soren Example", None, None, 2), ("s1", "Soren EXAMPLE", None, None, 2)],
        # findings item 446: five officer entries of one person, one without the ø …
        [("choff:1HY", "Søren Example", None, None, 1), ("choff:qVx", "Søren Example", None, None, 1),
         ("choff:bmW", "Soren Example", None, None, 1)],
        # … which stays behind however many companies it has, but not a Wikidata item
        [("s2", "Søren Example", None, None, 1), ("s1", "Soeren Example", "typed", None, 7)],
        [("s1", "Monica C. Lozano", None, "Q1557228", 1), ("s2", "Mónica C. Lozano", None, None, 3)],
        [("s1", "Elon Musk", None, None, 2), ("s2", "Elon Musk", None, None, 2)],                     # the id …
        [("sec:0000928265", "Nelson Peltz", None, None, 2),                                          # … a random one last
         ("0f0e7c2a-1111-4222-8333-444455556666", "Nelson Peltz", None, None, 2)],
    ])
    def test_in_whichever_order_they_are_listed(self, ranked):
        rows = [(self._person(pid, name, basis, qid), connected) for pid, name, basis, qid, connected in ranked]
        for listed in permutations(rows):
            order = _stays_first([m for m, _ in listed], [n for _, n in listed])
            assert [listed[i][0]["id"] for i in order] == [r[0] for r in ranked]

    def test_what_decides_it_is_not_in_the_list_a_reader_gets(self):
        assert _member(self._person("s1", "Al Gore", "typed"), 2) == {
            "id": "s1", "full_name": "Al Gore", "wikidata_id": None, "connected": 2}
