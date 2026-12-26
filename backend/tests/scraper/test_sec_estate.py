"""An estate is a party of its own, not the person who died (findings item 341,
the user's choice of 2026-12-23: a company node of its own, without the
person's CIK, their own holdings ending when it takes them over).

Warren E. Buffett died on 2026-12-01. His corepresentatives file under HIS
number, 0000315090, which EDGAR renamed: their 13D/A of 2026-12-21 on Berkshire
states the shares his own of 2026-11-17 did. The fixtures are the two real
filings (the notice address taken out)."""
import re
from unittest.mock import patch

import httpx
import pytest

from app.scraper import mapper, sec_13dg, sec_client, sec_filer, sec_holdings
from tests.scraper.test_sec_ownership_feed_paging import _Feed, _entry, _fixture, _page

BERKSHIRE, NUMBER = "0001067983", "0000315090"
ESTATE_NAME = "Estate of Warren E. Buffett, Deceased, Personal Corepresentatives"
RECORD = {"name": ESTATE_NAME, "formerNames": [{"name": "BUFFETT WARREN E", "from": "1996-04-12T04:00:00.000Z",
                                                "to": "2026-11-17T05:00:00.000Z"}]}
OWN_NUMBER = {"name": ESTATE_NAME, "formerNames": []}

ESTATE = _fixture("13da_buffett_estate_berkshire_2026.xml")
PERSON = _fixture("13da_buffett_berkshire_2026.xml")
NEXT, FIRST, HIS, HIS_OLDER = ("0001193125-27-000777", "0001193125-26-505717", "0001193125-26-465884",
                               "0001193125-26-304838")


# ── what an estate is called ─────────────────────────────────────────────────

@pytest.mark.parametrize("name", [
    ESTATE_NAME, "Estate of William R. Berkley", "Estate of Lydia Dugan", "The Estate of Jane Doe", "ESTATE OF JANE DOE",
    "SLIFKA ESTATE OF ALFRED", "LEROY GREEN JR ESTATE", "SILVERMAN JEFFREY S ESTATE OF ",
    "ABRAMS NANCY C AS EXECUTOR OF ESTATE OF BRUCE C ABRAMS"])
def test_an_estate_is_no_human_being(name):
    assert mapper.is_estate_name(name)
    assert mapper.has_entity_suffix(name) and not mapper.is_person_name(name)


@pytest.mark.parametrize("name", [
    "Warren E. Buffett", "Estate Planners", "Jane Doe Real Estate", "Bureau of Real Estate of Ohio", "Real-Estate",
    "Estates Smith", "Janestate Of", "", None])
def test_other_names_are_no_estates(name):
    assert not mapper.is_estate_name(name)


def test_an_individuals_type_code_does_not_make_an_estate_a_person():
    # W. R. Berkley's 13D/A of 2026-07-21 types the father's estate IN
    from app.scraper.ownership_filings import _is_individual
    assert _is_individual("Estate of William R. Berkley", True, None) is False


# ── whose number it files under ──────────────────────────────────────────────

@pytest.mark.parametrize("now, former, person", [
    (ESTATE_NAME, "BUFFETT WARREN E", ("BUFFETT WARREN E", "2026-11-17")),
    ("ABRAMS NANCY C AS EXECUTOR OF ESTATE OF BRUCE C ABRAMS", "ABRAMS BRUCE C", ("ABRAMS BRUCE C", "2026-11-17")),
    ("LEROY GREEN JR ESTATE", "LEROY GREEN JR", ("LEROY GREEN JR", "2026-11-17")),
    # EDGAR's list, 2026-12-22: the number bore another name, but no dead person's
    ("ANGEL ESTATE", "ANGEL ESTATE DEVELOPMENT LLC", None),
    ("ESTATE OF HOENIG RONALD H ET AL", "QUALIFIED TERMINABLE INTEREST TRUST B ET AL", None),
    ("ESTATE OF JOHN DOE", "DOE ESTATE OF JOHN", None),            # the estate itself, written otherwise
    ("ESTATE OF JOHN DOE", "DOE", None),                           # one word names nobody
    ("ESTATE OF JOHN DOE", None, None),                            # its own number, as nearly all have
    ("BERKSHIRE HATHAWAY INC", "NEBRASKA ENERGY", None)])
def test_the_person_whose_number_the_estate_files_under(now, former, person):
    record = {"name": now, "formerNames": [{"name": former, "to": "2026-11-17T05:00:00.000Z"}] if former else []}
    assert sec_filer.person_in_record(record) == person


def test_a_number_edgar_has_not_renamed_yet_is_the_persons():
    assert sec_filer.person_in_record({"name": "BUFFETT WARREN E"}, ESTATE_NAME) == ("BUFFETT WARREN E", None)


def test_the_record_is_asked_for_an_estate_only_and_a_lost_request_is_no_answer():
    with patch.object(sec_client, "_submissions", return_value=RECORD) as asked:
        assert sec_filer.person_before_estate(NUMBER, "Warren E. Buffett") is None
        assert sec_filer.person_before_estate("", ESTATE_NAME) is None
        asked.assert_not_called()
        assert sec_filer.person_before_estate(NUMBER, ESTATE_NAME)[0] == "BUFFETT WARREN E"
    with patch.object(sec_client, "_submissions", side_effect=httpx.ReadTimeout("stalled")):
        with pytest.raises(httpx.ReadTimeout):
            sec_filer.person_before_estate(NUMBER, ESTATE_NAME)


# ── the issuer's statements: two parties under one number ────────────────────

def _url(acc: str) -> str:
    return f"https://www.sec.gov/Archives/edgar/data/1067983/{acc.replace('-', '')}/primary_doc.xml"


def _read(*filings, record=RECORD):
    """[(accession, day filed, xml)], newest first → the holders read."""
    feed = _Feed([_page([_entry(a, d, "SCHEDULE 13D/A") for a, d, _ in filings])], {_url(a): x for a, _, x in filings})
    answer = {"side_effect": record} if isinstance(record, Exception) else {"return_value": record}
    with patch.object(sec_client, "_get_text", side_effect=feed), \
         patch.object(sec_client, "_submissions", **answer), \
         patch.object(sec_filer, "fetch_former_names", return_value=[]), \
         patch.object(sec_13dg, "_issuer_counts", return_value=None), \
         patch.object(sec_13dg, "_rights_changes", return_value=None):
        return sec_13dg.fetch_ownership_filings("BERKSHIRE HATHAWAY INC", BERKSHIRE)


def _event(xml: str, day: str) -> str:
    return re.sub(r"<dateOfEvent>[^<]*</dateOfEvent>", f"<dateOfEvent>{day}</dateOfEvent>", xml)


def _zero(xml: str) -> str:
    for tag in ("aggregateAmountOwned", "percentOfClass", "soleVotingPower", "soleDispositivePower"):
        xml = re.sub(rf"<{tag}>[^<]*</{tag}>", f"<{tag}>0</{tag}>", xml)
    return xml


def test_the_estate_and_the_person_before_it_are_two_holders():
    estate, person = _read((FIRST, "2026-12-21", ESTATE), (HIS, "2026-11-17", PERSON))
    assert (estate["investor_name"], estate["stake_percent"], estate["is_individual"]) == (ESTATE_NAME, 38.4, False)
    assert estate["until"] is None and estate["took_over"]["from"] == "BUFFETT WARREN E"
    assert estate["took_over"]["day"] == "2026-12-14" and FIRST in estate["took_over"]["url"]
    # his statement follows it directly: the day it gives is its start, not "at
    # least since" — time travel would show it beside him in the years before
    assert (estate["since"], estate["since_basis"]) == ("2026-12-14", None)
    assert (person["investor_name"], person["is_individual"], person["took_over"]) == ("Warren E. Buffett", True, None)
    assert (person["until"], person["until_reason"]) == ("2026-12-14", "passed_to_estate")


def test_of_each_party_only_the_newest_statement_is_read():
    got = _read((NEXT, "2027-02-10", _event(ESTATE, "02/08/2027")), (FIRST, "2026-12-21", ESTATE),
                (HIS, "2026-11-17", PERSON), (HIS_OLDER, "2026-07-15", _event(PERSON, "07/14/2026")))
    assert [(g["investor_name"], g["file_date"]) for g in got] == [(ESTATE_NAME, "2027-02-10"),
                                                                  ("Warren E. Buffett", "2026-11-17")]
    # … and the estate began with its FIRST statement, which is where his ends
    estate, person = got
    assert (estate["since"], estate["since_basis"]) == ("2026-12-14", None)
    assert estate["took_over"]["day"] == person["until"] == "2026-12-14" and FIRST in estate["took_over"]["url"]


def test_with_no_statement_of_the_persons_in_reach_the_start_stays_a_bound():
    [estate] = _read((FIRST, "2026-12-21", ESTATE))
    assert (estate["since"], estate["since_basis"]) == ("2026-12-14", "amendment")
    assert estate["took_over"]["day"] == "2026-12-14"           # what he holds in the graph ends all the same


def test_the_estates_exit_ends_the_estate_and_not_the_person():
    estate, person = _read((NEXT, "2027-06-01", _zero(_event(ESTATE, "05/28/2027"))), (FIRST, "2026-12-21", ESTATE),
                           (HIS, "2026-11-17", PERSON))
    assert (estate["investor_name"], estate["until"], estate["until_reason"]) == (ESTATE_NAME, "2027-05-28", None)
    assert (person["until"], person["until_reason"]) == ("2026-12-14", "passed_to_estate")


def test_an_exit_the_person_reported_themselves_stays_their_end():
    estate, person = _read((FIRST, "2026-12-21", ESTATE), (HIS, "2026-11-17", _zero(_event(PERSON, "11/16/2026"))),
                           (HIS_OLDER, "2026-07-15", _event(PERSON, "07/14/2026")))
    assert (person["until"], person["until_reason"]) == ("2026-11-16", None)


def test_an_estate_with_a_number_of_its_own_is_one_filer_like_any_other():
    [estate] = _read((NEXT, "2027-02-10", ESTATE), (FIRST, "2026-12-21", ESTATE), record=OWN_NUMBER)
    assert (estate["file_date"], estate["took_over"], estate["since_basis"]) == ("2027-02-10", None, "amendment")


def test_a_lost_filer_record_leaves_one_statement_per_number():
    [estate] = _read((FIRST, "2026-12-21", ESTATE), (HIS, "2026-11-17", PERSON), record=httpx.ReadTimeout("stalled"))
    assert estate["investor_name"] == ESTATE_NAME and estate["took_over"] is None


# ── the filer's side: a lifetime's statements are not the estate's ───────────

def _pages(record: dict) -> list[list[str]]:
    def block(*rows):
        return {"form": [r[0] for r in rows], "accessionNumber": [r[1] for r in rows], "filingDate": [r[2] for r in rows]}
    subs = {**record, "filings": {"recent": block(("SCHEDULE 13D/A", FIRST, "2026-12-21"), ("SCHEDULE 13D/A", HIS, "2026-11-17"),
                                                  ("4", "x", "2026-12-22"), ("SCHEDULE 13G/A", "sirius", "2025-02-14")),
                                  "files": [{"name": "older.json"}]}}
    with patch.object(sec_client, "_submissions", return_value=subs), \
         patch.object(sec_client, "_get", return_value=block(("SC 13G", "phillips66", "2015-09-04"))):
        return [[r["accession"] for r in page] for page in sec_holdings._iter_filing_pages(NUMBER)]


def test_what_was_filed_before_the_number_was_renamed_is_the_persons():
    assert _pages(RECORD) == [[FIRST], []]


def test_an_ordinary_filers_pages_are_read_whole():
    whole = [[FIRST, HIS, "sirius"], ["phillips66"]]
    assert _pages(OWN_NUMBER) == whole
    assert _pages({"name": "Meta Platforms, Inc.", "formerNames": [{"name": "Facebook Inc", "to": "2026-11-17"}]}) == whole
