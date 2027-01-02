"""A joint Schedule 13D that says more than its filer's line (findings item 394): of another person who
holds shares, of a party with the larger line, or of a larger total. Then it is written with all its
parties, whoever's scrape reads it. The 13D/A on Deere is a real one: the cover pages of Cascade
Investment, which files it, of a trust and of William H. Gates III."""
import re
from datetime import date
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from app.scraper import sec_13dg, sec_13dg_text, sec_client, sec_filer, sec_holdings
from app.scraper.sec_13d_group import says_more, says_more_on_covers

FIXTURES = Path(__file__).parent / "fixtures"
DEERE = " ".join((FIXTURES / "13da_old_cascade_deere_2022.txt").read_text().split())
INDEX = (FIXTURES / "13da_old_cascade_deere_index.htm").read_text()
ACCESSION, NEWER, CASCADE = "0001104659-22-082021", "0001104659-26-000001", "0001052192"
NOBODY = "<pre>\nSUBJECT COMPANY:\n\tCOMPANY CONFORMED NAME:\tDEERE &amp; CO\n</pre>"
HEADER = NOBODY.replace("SUBJECT", "GROUP MEMBERS:\t\tBILL &amp; MELINDA GATES FOUNDATION TRUST\nGROUP MEMBERS:\t\tWILLIAM H. GATES III\n\nSUBJECT")


class _Day(date):
    """The day these tests are read on: a 13D stands for five years."""
    at = (2026, 12, 30)

    @classmethod
    def today(cls):
        return cls(*cls.at)


@pytest.fixture(autouse=True)
def the_day(monkeypatch):
    monkeypatch.setattr(sec_13dg, "date", _Day)
    monkeypatch.setattr(_Day, "at", _Day.at)


# ── the rule ────────────────────────────────────────────────────────────────

def _party(name, percent, count, code="OO") -> dict:
    return {"name": name, "percent": percent, "aggregate": count, "type_code": code}


FILER = _party("Cascade Investment, L.L.C.", 1.4, 9_534_142)                  # on Canadian National Railway


@pytest.mark.parametrize("other, more", [
    (_party("William H. Gates III", 9.3, 64_360_928, "IN"), True),
    (_party("William H. Gates III", 1.4, 9_534_142, "IN"), True),              # no more than the filer's: who is behind it
    (_party("William H. Gates III", 9.3, None, "IN"), True),
    (_party("William H. Gates III", None, 64_360_928, "IN"), True),
    (_party("William H. Gates III", 0.0, 0, "IN"), False),                     # signs, and holds nothing
    (_party("William H. Gates III", None, None, "IN"), False),
    (_party("Example Management LLC", 1.4, 9_534_142), False),                 # a company for the same shares
    (_party("Example Trust", 7.9, 54_826_786), True),
    (_party("Example Trust", 1.6, 9_534_142), False),                          # larger by one figure: a slip
])
def test_a_person_or_a_larger_line_says_more(other, more):
    assert says_more({"persons": [FILER, other], "raw_text": ""}, FILER) is more
    assert says_more({"persons": [other, FILER], "raw_text": None}, FILER) is more


def test_so_does_a_larger_total():
    persons = [FILER, _party("Example Trust", 1.2, 8_172_121)]
    words = "The Reporting Persons, in the aggregate, beneficially own {} shares, or {}% of the class."
    assert says_more({"persons": persons, "raw_text": words.format("17,706,263", "2.6")}, FILER) is True
    assert says_more({"persons": persons, "raw_text": "Each of them holds what its cover says."}, FILER) is False


def test_without_a_filer_nothing_is_more_than_its_line():
    assert says_more({"persons": [FILER, _party("William H. Gates III", 9.3, 64_360_928, "IN")]}, None) is False


def test_an_older_statement_is_judged_by_its_pages():
    own = sec_13dg_text._cover_page_for(DEERE, "CASCADE INVESTMENT, L.L.C.")
    person = sec_13dg_text._cover_page_for(DEERE, "William H. Gates III")
    assert says_more_on_covers(DEERE, own) is True
    alone = DEERE.replace("IN (1) All shares", "OO (1) All shares").replace("23,689,657", "19,771,964").replace("7.8%", "6.5%")
    assert says_more_on_covers(alone, sec_13dg_text._cover_page_for(alone, "CASCADE INVESTMENT, L.L.C.")) is False
    assert says_more_on_covers(DEERE, person) is False                          # the other two are in that figure
    assert says_more_on_covers(DEERE, DEERE) is None                            # no page is known to be the filer's


# ── read on the company's side ──────────────────────────────────────────────

def _sources(doc=DEERE, header=HEADER, asked=None, form="SC 13D/A", newer=None):
    """EDGAR's answers about the statement; ``newer``: the document of `NEWER`, a later one about Deere."""
    def text(url, *a, **k):
        if asked is not None:
            asked.append(url)
        if url.endswith("-index-headers.htm"):
            if isinstance(header, Exception):
                raise header
            return header
        later = NEWER.replace("-", "") in url
        if url.endswith("-index.htm"):
            return INDEX.replace("SC 13D/A", form).replace(ACCESSION.replace("-", ""), (NEWER if later else ACCESSION).replace("-", ""))
        return newer if later else doc
    return text


def _deere(form="SC 13D/A", filed="2022-07-22", own_line=False, **sources) -> list[dict]:
    entry = {"index_url": sec_client._filing_index_url("0000315189", ACCESSION), "form_type": form,
             "file_date": filed, "accession": ACCESSION, "own_line": own_line}
    with patch.object(sec_client, "_get_text", side_effect=_sources(form=form, **sources)), \
         patch.object(sec_filer, "fetch_former_names", return_value=[]), \
         patch.object(sec_13dg, "_issuer_counts", return_value=None), patch.object(sec_13dg, "_rights_changes", return_value=None):
        return sec_13dg.fetch_ownership_filings("DEERE & CO", "0000315189", entries=[entry])


PARTIES = [("Bill & Melinda Gates Foundation Trust", "OO"), ("William H. Gates III", "IN")]


@pytest.mark.parametrize("header", [HEADER, NOBODY, httpx.ReadTimeout("slow")], ids=["listed", "nobody listed", "lost"])
def test_its_parties_are_read_from_the_header_or_from_their_pages(header):
    [held] = _deere(header=header)
    assert (held["investor_name"], held["stake_percent"], held["shares"]) == ("Cascade Investment, L.L.C.", 6.5, 19_771_964)
    assert (held["group_percent"], held["group_shares"], held["group_owned"]) == (7.8, 23_689_657, 23_689_657)
    assert [(m["name"], m["type_code"]) for m in held["group_members"]] == PARTIES


def test_a_page_that_names_nobody_is_no_party():
    [held] = _deere(doc=DEERE.replace("Persons Bill & Melinda Gates Foundation Trust 2.", "Persons 2."), header=NOBODY)
    assert [(m["name"], m["type_code"]) for m in held["group_members"]] == PARTIES[1:]


def test_a_page_gives_the_name_its_party_had_before():
    doc = DEERE.replace("Persons William H. Gates III 2.", "Persons Example Holdings LLC (formerly known as Example Partners LLC) 2.")
    [held] = _deere(doc=doc, header=NOBODY)
    assert held["group_members"][1]["name"] == "Example Holdings LLC"
    assert held["group_members"][1]["former_names"] == ["Example Partners LLC"]


LAST = " Item 5. (e) On July 21, 2022, {} ceased to be the beneficial owners of more than five percent of the class."
LESS = DEERE.replace("6.5%", "4.1%")                                            # Cascade's line alone under 5 %


@pytest.mark.parametrize("day, doc", [
    ((2027, 7, 23), DEERE),                                                     # five years and a day after it
    ((2026, 12, 30), LESS.replace("7.8%", "4.8%") + LAST.format("the Reporting Persons")),
], ids=["too old", "a last report"])
def test_one_that_stands_no_longer_stays_its_filers(monkeypatch, day, doc):
    monkeypatch.setattr(_Day, "at", day)
    asked: list = []
    [held] = _deere(doc=doc, asked=asked)
    assert held["group_members"] == [] and held["stake_percent"] in (6.5, 4.1)
    assert not [u for u in asked if "index-headers" in u]                       # and nobody is asked who signed


def test_it_is_a_last_report_by_what_all_of_them_hold():
    """StepStone's six said that they no longer are a group, and two of them hold 6.0 and 5.2 %."""
    [held] = _deere(doc=LESS + LAST.format("certain of the Reporting Persons"))
    assert (held["group_percent"], held["final_report"], len(held["group_members"])) == (7.8, None, 2)


def test_a_joint_13g_has_no_members():
    """Its others are co-filers of one holding, and no header is asked for."""
    asked: list = []
    [held] = _deere(form="SC 13G/A", filed="2026-02-10", asked=asked)
    assert (held["stake_percent"], held["group_members"], len(held["co_filers"])) == (7.8, [], 3)
    assert not [u for u in asked if "index-headers" in u]


# Cannae Holdings' 13D/A on Alight of December 2024: it and a company of its own, each with the shared power over all
OWN = re.sub(r"Sole (\w+) Power 19,771,964 \(1\) (\d+)\. Shared (\w+) Power -0-", r"Sole \1 Power -0- \2. Shared \3 Power 19,771,964 (1)",
             DEERE[:DEERE.index("CUSIP No. 244199105 1. Names of Reporting Persons Bill")])
FAMILY = OWN + OWN[OWN.index("CUSIP No. 244199105 1."):].replace("Cascade Investment, L.L.C. 2.", "Example Investments, LLC 2.")


@pytest.mark.parametrize("doc", [FAMILY, FAMILY.replace("Sole Dispositive Power -0-", "Sole Dispositive Power 1,000,000")],
                         ids=["its rows add up", "they do not"])
def test_a_filer_nobody_is_named_beside_holds_what_it_reports(doc):
    [held] = _deere(doc=doc, header=NOBODY)
    assert (held["stake_percent"], held["bloc_percent"], held["shares"]) == (6.5, None, 19_771_964)
    assert held["voting_shares"] is None and held["group_members"] == []


@pytest.mark.parametrize("doc, header", [
    (FAMILY, HEADER),                                                           # somebody is named, and is written
    (FAMILY.replace("Shared Dispositive Power 19,771,964 (1)", "Shared Dispositive Power 9,000,000"), NOBODY),     # it votes shares of others
    (FAMILY, httpx.ReadTimeout("slow")),                                        # nobody knows who is named
], ids=["named", "others' votes", "lost"])
def test_else_its_figure_is_the_votes_of_all(doc, header):
    [held] = _deere(doc=doc, header=header)
    assert (held["stake_percent"], held["bloc_percent"]) == (None, 6.5)


PERSON = OWN + FAMILY[len(OWN):].replace("Example Investments, LLC 2.", "Jane Example 2.").replace("See Instructions) OO", "See Instructions) IN")


def test_nor_is_it_the_filers_own_where_it_says_more_and_stands_no_longer(monkeypatch):
    monkeypatch.setattr(_Day, "at", (2027, 7, 23))
    [held] = _deere(doc=PERSON, header=NOBODY)
    assert (held["stake_percent"], held["bloc_percent"], held["group_members"]) == (None, 6.5, [])


# ── met by the filer's own scrape ───────────────────────────────────────────

def _filers(filings: list[tuple], text, names=("CASCADE INVESTMENT, L.L.C.",), cik=CASCADE) -> tuple[list[dict], list[dict]]:
    """(the filer's holdings, the joint statements). ``filings``: (form, accession, day), newest first."""
    recent = {"form": [f for f, _, _ in filings], "accessionNumber": [a for _, a, _ in filings], "filingDate": [d for _, _, d in filings]}
    joint: list = []
    with patch.object(sec_client, "_get", return_value={"filings": {"recent": recent}}), \
         patch.object(sec_client, "_get_text", side_effect=text), \
         patch.object(sec_filer, "names_since", return_value=list(names)), patch.object(sec_filer, "fetch_former_names", return_value=[]):
        return sec_holdings.fetch_filer_holdings(cik, joint=joint), joint


STATEMENT = ("SC 13D/A", ACCESSION, "2022-07-22")
ENTRY = {"subject_cik": "0000315189", "subject_name": "DEERE & CO", "entry": {
    "index_url": f"https://www.sec.gov/Archives/edgar/data/315189/000110465922082021/{ACCESSION}-index.htm",
    "form_type": "SC 13D/A", "file_date": "2022-07-22", "accession": ACCESSION}}


def test_the_filers_scrape_hands_such_a_statement_on():
    """As the company's own feed would list it, beside the holding of its own."""
    rows, joint = _filers([STATEMENT], _sources())
    assert [(r["stake_percent"], r["shares"]) for r in rows] == [(6.5, 19_771_964)]
    assert joint == [ENTRY]


def _structured(name: str, *filing, filer: str, cik: str, instead=()) -> tuple[list[dict], list[dict]]:
    raw = (FIXTURES / name).read_text()
    for old, new in instead:
        assert old in raw
        raw = raw.replace(old, new)
    return _filers([filing], lambda url: raw, names=(filer,), cik=cik)


def test_not_one_that_says_no_more():
    rows, joint = _filers([STATEMENT], _sources(doc=FAMILY))
    assert [r["stake_percent"] for r in rows] == [6.5] and joint == []
    # … nor a structured one: AB InBev's nine report the whole bloc each, and say more by the three people among them
    brc = ("13da_brc_abinbev_2026.xml", "SCHEDULE 13D/A", "0001193125-26-226626", "2026-05-15")
    for instead, handed_on in (((), 1), (((">IN<", ">CO<"), ("1031561286", "1031302286")), 0)):
        rows, joint = _structured(*brc, filer="BRC S.a.R.L.", cik="0001301486", instead=instead)
        assert [(r["stake_percent"], r["bloc_percent"]) for r in rows] == [(None, 52.3)] and len(joint) == handed_on


def test_nor_a_joint_13g():
    """Its holding names the others itself, and states the report's figure (findings item 385)."""
    rows, joint = _filers([("SC 13G/A", ACCESSION, "2026-02-10")], _sources(form="SC 13G/A"))
    assert [(r["stake_percent"], len(r["co_filers"])) for r in rows] == [(7.8, 3)] and joint == []
    rows, joint = _structured("13ga_manulife_first_watch_2026.xml", "SCHEDULE 13G/A", "0000000000-26-000002", "2026-11-13",
                              filer="MANULIFE FINANCIAL CORP", cik="0001086888")
    assert [r["stake_percent"] for r in rows] == [6.17] and joint == []


@pytest.mark.parametrize("all_of_them, handed_on", [("4.8%", False), ("7.8%", True)])
def test_a_last_report_is_one_of_all_of_them(all_of_them, handed_on):
    """Cascade's own line is under 5 % in both."""
    doc = LESS.replace("7.8%", all_of_them) + LAST.format("the Reporting Persons")
    rows, joint = _filers([STATEMENT], _sources(doc=doc))
    assert [r["stake_percent"] for r in rows] == [4.1] and bool(joint) is handed_on


def test_nor_one_that_stands_no_longer(monkeypatch):
    monkeypatch.setattr(_Day, "at", (2027, 7, 23))
    rows, joint = _filers([STATEMENT], _sources())
    assert len(rows) == 1 and joint == []


def test_only_the_newest_statement_about_a_company_counts():
    """A newer one that reports nothing any more, or whose filer signs alone by then."""
    gone = re.sub(r"(19,771,964|3,917,693|23,689,657) (?=\()|[671]\.[583](?=%)", lambda m: "-0- " if m[1] else "0.0", DEERE)
    for newer, stakes in ((gone, [(6.5, "2026-03-02")]), (OWN, [(6.5, None)])):
        rows, joint = _filers([("SC 13D/A", NEWER, "2026-03-04"), STATEMENT], _sources(newer=newer.replace("July 21, 2022", "March 2, 2026")))
        assert [(r["stake_percent"], r["until"]) for r in rows] == stakes
        assert joint == []


def test_a_filer_that_holds_nothing_itself_hands_it_on_too():
    """GAMCO Investors files with none for GAMCO Asset Management's 16.6 % of Tredegar (a structured schedule)."""
    rows, joint = _structured("13da_gabelli_tredegar_2026.xml", "SCHEDULE 13D/A", "0000807249-26-000074", "2026-08-24",
                              filer="GAMCO INVESTORS, INC. ET AL", cik="0000807249")
    assert rows == []
    assert [(j["subject_name"], j["entry"]["accession"], j["entry"]["form_type"]) for j in joint] == [
        ("TREDEGAR CORP", "0000807249-26-000074", "SCHEDULE 13D/A")]


# ── … and read on the company's side where the graph has it from there (findings item 480) ──

OTHERS_VOTES = FAMILY.replace("Shared Dispositive Power 19,771,964 (1)", "Shared Dispositive Power 9,000,000")


@pytest.mark.parametrize("doc, line", [
    (DEERE, (6.5, None, 19_771_964)),                     # the sole power over what it holds
    (FAMILY, (6.5, None, 19_771_964)),                    # shared with a company of its own, as Naspers' over Skillsoft's shares
    (PERSON, (6.5, None, 19_771_964)),
    (OTHERS_VOTES, (None, 6.5, 9_000_000)),
], ids=["alone", "a family", "a person behind it", "others' votes"])
def test_its_filers_line_is_one_on_both_sides(doc, line):
    """The filer's scrape has written the line, and the group where that says more: nobody is looked for."""
    [theirs], _ = _filers([STATEMENT], _sources(doc=doc))
    asked: list = []
    [ours] = _deere(doc=doc, asked=asked, own_line=True)
    for held in (theirs, ours):
        assert (held["stake_percent"], held["bloc_percent"], held["shares"]) == line
    assert (ours["group_members"], ours["group_percent"], ours["voting_shares"]) == ([], None, 19_771_964 if line[1] else None)
    assert not [u for u in asked if "index-headers" in u]


@pytest.mark.parametrize("name, accession, filer, cik, issuer, issuer_cik, line", [
    ("13da_satellogic_last_report_2026.xml", "0001213900-26-058986", "CFAC Holdings V, LLC", "0001828762", "Satellogic Inc.", "0001874315",
     (4.7, None, 6_443_736)),
    ("13da_brc_abinbev_2026.xml", "0001193125-26-226626", "BRC S.a.R.L.", "0001301486", "Anheuser-Busch InBev SA/NV", "0001668717",
     (None, 52.3, 769_317_631)),
])
def test_so_is_that_of_a_structured_one(name, accession, filer, cik, issuer, issuer_cik, line):
    [theirs], _ = _structured(name, "SCHEDULE 13D/A", accession, "2026-05-19", filer=filer, cik=cik)
    entry = {"index_url": None, "form_type": "SCHEDULE 13D/A", "file_date": "2026-05-19", "accession": accession, "own_line": True}
    with patch.object(sec_client, "_get_text", return_value=(FIXTURES / name).read_text()), \
         patch.object(sec_filer, "names_since", return_value=[filer]), patch.object(sec_filer, "fetch_former_names", return_value=[]), \
         patch.object(sec_13dg, "_issuer_counts", return_value=None), patch.object(sec_13dg, "_rights_changes", return_value=None):
        [ours] = sec_13dg.fetch_ownership_filings(issuer, issuer_cik, entries=[entry])
    for held in (theirs, ours):
        assert (held["stake_percent"], held["bloc_percent"], held["shares"]) == line
    assert ours["group_members"] == [] and ours["group_percent"] is None and bool(ours["voting_shares"]) == bool(line[1])


def test_a_companys_scrape_hands_them_on():
    from app.scraper import sec_edgar, sec_insiders, sec_lookup, sec_shares
    with patch.object(sec_lookup, "search_company", return_value={"cik": CASCADE, "name": "CASCADE INVESTMENT, L.L.C."}), \
         patch.object(sec_filer, "fetch_former_names", return_value=[]), patch.object(sec_filer, "fetch_company_lei", return_value=None), \
         patch.object(sec_13dg, "fetch_ownership_filings", return_value=[]), patch.object(sec_insiders, "fetch_executives", return_value=[]), \
         patch("app.scraper.sec_roster.roster_insiders", return_value=[]), patch("app.scraper.sec_f6.fetch_ads_cusips", return_value={}), \
         patch.object(sec_shares, "fetch_shares_outstanding_detail", return_value=None), \
         patch.object(sec_holdings, "fetch_filer_holdings", side_effect=lambda cik, limit, joint: joint.append(ENTRY) or []):
        assert sec_edgar.scrape_company("Cascade")["joint_statements"] == [ENTRY]


def test_nobody_has_to_take_them():
    with patch.object(sec_client, "_get", return_value={"filings": {"recent": {
            "form": ["SC 13D/A"], "accessionNumber": [ACCESSION], "filingDate": ["2022-07-22"]}}}), \
         patch.object(sec_client, "_get_text", side_effect=_sources()), \
         patch.object(sec_filer, "names_since", return_value=["CASCADE INVESTMENT, L.L.C."]), \
         patch.object(sec_filer, "fetch_former_names", return_value=[]):
        assert len(sec_holdings.fetch_filer_holdings(CASCADE)) == 1
