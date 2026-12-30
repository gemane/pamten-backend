"""What a 13D filing group is called, and who a name says files for it (`app.voting_groups`)."""
import pytest

from app import voting_groups
from app.voting_groups import JOINT_FILING, VOTING_PACT, filer_of, texts, without_filer


@pytest.mark.parametrize("size, kind, filer, name", [
    (9, VOTING_PACT, None, "Voting group · 9 parties"),
    (1, VOTING_PACT, "Example LP", "Voting group · 1 party"),
    (8, JOINT_FILING, "Example Capital LP", "Joint filing · Example Capital LP and 7 affiliates"),
    (2, JOINT_FILING, "Example Capital LP", "Joint filing · Example Capital LP and 1 affiliate"),
    (1, JOINT_FILING, "Example Capital LP", "Joint filing · Example Capital LP"),
    (8, JOINT_FILING, None, "Joint filing · 8 parties"),
])
def test_what_a_group_is_called(size, kind, filer, name):
    assert voting_groups.name_of(size, kind, filer) == texts(size, kind, filer, "Example Works Inc.")["name"] == name


@pytest.mark.parametrize("filer", ["Example Capital LP", "Jane Example", "Doe and Roe Holdings", "Example and 3 Sons",
                                   "Example Fund · Series 2", "12 parties of Example"])
@pytest.mark.parametrize("size", [1, 2, 8])
def test_the_filer_is_read_back_out_of_the_texts(filer, size):
    group = texts(size, JOINT_FILING, filer, "Example Works Inc.")
    assert filer_of(group) == filer
    parties = "1 party" if size == 1 else f"{size} parties"
    assert without_filer(group) == {
        "name": f"Joint filing · {parties}",
        "description": "A holder and its affiliates, reporting one holding of Example Works Inc. together on "
                       "Schedule 13D — no agreement over the votes is stated."}


def test_without_a_filer_the_texts_are_those_of_a_group_whose_filer_nobody_knows():
    """One wording for "nobody is named", whoever writes it."""
    named, unnamed = (texts(8, JOINT_FILING, filer, "Example Works Inc.") for filer in ("Jane Example", None))
    assert without_filer(named) == {k: unnamed[k] for k in ("name", "description")}


@pytest.mark.parametrize("group", [
    texts(8, VOTING_PACT, "Jane Example", "Example Works Inc."), texts(8, JOINT_FILING, None, "Example Works Inc."),
    texts(1, JOINT_FILING, None, "Example Works Inc."), {"name": "Example Works Inc."}, {"name": None}, {}])
def test_a_name_that_says_nobody(group):
    assert filer_of(group) is None and without_filer(group) == {}


def test_a_description_in_other_words_goes_rather_than_stays():
    """A group written before the wording was changed: nobody can say what else its description names."""
    old = {"name": "Joint filing · Jane Example and 2 affiliates", "description": "Filed by J. Example."}
    assert without_filer(old) == {"name": "Joint filing · 3 parties", "description": None}
    assert without_filer({"name": old["name"]})["description"] is None


def test_the_key_a_group_is_matched_by_carries_the_company():
    assert texts(8, VOTING_PACT, None, "Example Works Inc.")["name_normalized"] == "voting group example works"
    assert texts(8, VOTING_PACT, None, "!!")["name_normalized"] == "voting group !!"
