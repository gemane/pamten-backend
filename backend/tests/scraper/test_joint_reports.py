"""Which Schedule 13D/G report at a company takes another's place because one
family signs them under several names (`joint_reports`, findings item 385). The
holdings are the graph's rows of 2026-12-30, cut to what the rule reads."""
import pytest

from app import co_filers
from app.scraper.joint_reports import taken_over

COMMON = "Common Stock"


def _held(name: str, day: str, percent=5.0, others=(), *, s=None, holder="Entity", title=COMMON, own=None, url=None, **fields) -> dict:
    """A holding; ``others``: its co-filers, a name for one that states the same
    line as the holding, (name, shares, percent) for one with a line of its own."""
    rows = [co_filers.own(*own)] if own else []
    rows += [{"name": o} if isinstance(o, str) else {"name": o[0], "shares": o[1], "percent": o[2]} for o in others]
    return {"rid": f"#{name}/{day}", "s": s or name, "holder": holder, "name": name, "aliases": None, "former_names": None, "cik": None,
            "kind": None, "member_keys": None, "filing_type": "13G", "source_date": day, "since": day, "until": None, "until_reason": None,
            "share_class": title, "security_kind": None, "co_filers": co_filers.encode(rows), "stake_percent": percent,
            "filed_stake_percent": None, "source_url": url or f"https://x.test/{name}/{day}", **fields}


def _group(name: str, day: str, parties, kind="joint_filing", **fields) -> dict:
    return _held(name, day, None, holder="VotingGroup", kind=kind, member_keys=list(parties), filing_type="13D", bloc_percent=9.6, **fields)


def _pairs(*held) -> list[tuple[str, str]]:
    return [(old["name"], new["name"]) for old, new in taken_over(list(held))]


FARALLON = _held("Farallon Capital Partners, L.P.", "2026-02-09", 8.8, ["Farallon Capital Management, L.L.C."], own=(410_500, 0.7))
AGIOS = _held("Farallon Capital Management LLC", "2026-08-03", 9.9, [("Farallon Capital Partners, L.P.", 460_000, 0.8), "Farallon Partners, L.L.C."])


def test_a_later_report_that_names_the_filer_takes_the_place_of_its_own():
    assert _pairs(FARALLON, AGIOS) == [("Farallon Capital Partners, L.P.", "Farallon Capital Management LLC")]
    assert _pairs(AGIOS, FARALLON) == _pairs(FARALLON, AGIOS)


def test_also_where_it_was_filed_alone_or_by_a_person():
    """Okumus' own 13G on ZoomInfo, 7.1 %, and the later one of their fund, which names them with 2.3 %."""
    person = _held("Jane Q. Roe", "2026-02-17", 7.1, holder="Person")
    assert _pairs(person, _held("Roe Fund Management LLC", "2026-08-14", 2.3, ["Jane Q. Roe"])) == [("Jane Q. Roe", "Roe Fund Management LLC")]
    assert _pairs(_held("ROE JANE Q", "2026-02-17", holder="Person"),
                  _held("Roe Fund Management LLC", "2026-08-14", 2.3, ["Jane Q. Roe"])) == [("ROE JANE Q", "Roe Fund Management LLC")]


def test_two_filers_that_report_for_one_person():
    """Two Seven Fleet companies on CytomX: neither names the other, both the person behind them."""
    old = _held("Seven Fleet Partners LP", "2025-05-20", 0.2, ["Seven Fleet GP", "Jane Roe"])
    new = _held("Seven Fleet Capital Management LP", "2026-05-15", 0.5, ["Jane Roe"])
    assert _pairs(old, new) == [("Seven Fleet Partners LP", "Seven Fleet Capital Management LP")]


def test_the_party_whose_line_it_was_reports_alone():
    """NovaGold: Paulson & Co. filed with Paulson Advisers for 9.8 %, Paulson Advisers alone for 19.99 %."""
    old = _held("Paulson & Co. Inc.", "2025-08-14", 9.8, ["Paulson Advisers LLC"])
    assert _pairs(old, _held("Paulson Advisers LLC", "2026-12-02", 19.99, filing_type="13D")) == [("Paulson & Co. Inc.", "Paulson Advisers LLC")]


def test_a_party_with_a_line_of_its_own_may_have_left_the_family():
    old = _held("Roe Capital Management LP", "2025-08-14", 9.8, [("Roe Life Sciences Fund", 100, 1.2)])
    assert _pairs(old, _held("Roe Life Sciences Fund", "2026-12-02", 6.1)) == []
    assert _pairs(old, _held("Example Advisers LLC", "2026-12-02", 6.1, ["Roe Life Sciences Fund"])) == []


def test_a_familys_total_is_taken_over_by_the_next_of_them_that_files():
    """Align: Gordon Gund and six others, 5.7 % in all of 2023; G. Zachary Gund, one of them, and five others since."""
    old = _held("John Roe", "2024-02-09", 5.7, [("Jane Roe", 1_287_279, 1.7), ("Roe Family Trust", 187_700, 0.2)], own=(850_647, 1.1))
    new = _held("Jane Roe", "2026-11-10", 5.3, [("Roe Family Trust", 348_730, 0.5)], own=(1_783_647, 2.5))
    assert _pairs(old, new) == [("John Roe", "Jane Roe")]
    assert _pairs(old, {**new, "co_filers": None}) == []                                    # … not by one who reports alone
    assert _pairs(old, {**new, "co_filers": co_filers.encode([{"name": "Example Advisers LLC"}])}) == []       # … or with others
    assert _pairs(old, {**new, "s": "x", "name": "Example Advisers LLC"}) == []             # … nor by somebody else who names one of them
    hers = _held("John Roe", "2024-02-09", 5.7, ["Mary Roe", ("Jane Roe", 1_287_279, 1.7), ("Roe Family Trust", 187_700, 0.2)], own=(850_647, 1.1))
    assert _pairs(hers, new) == []                                                          # Mary Roe's line, and the next one does not name her
    alone = _held("John Roe", "2024-02-09", 5.7, [("Jane Roe", 1_287_279, 1.7), ("Roe Family Trust", 187_700, 0.2)])
    assert _pairs(alone, new) == []                                                         # the filer's own line, and the filer is not among them


def test_strangers_keep_what_they_hold():
    assert _pairs(_held("Alpha Fund", "2025-02-14", 6, ["Alpha Management"]), _held("Beta Fund", "2026-02-14", 7, ["Beta Management"])) == []


def test_an_older_report_takes_nobodys_place():
    assert _pairs(_held("Roe Fund", "2026-02-14", 6), _held("Roe Management", "2025-02-14", 7, [("Roe Fund", 100, 6.5)])) == []


def test_two_registrants_of_one_name_are_not_one():
    """The BlackRock of before 2024 and the one above it: neither's report names the other."""
    old = _held("BlackRock Finance, Inc.", "2024-01-31", 5.2, former_names=["BlackRock Inc.|2024-09-26"], cik="0001364742")
    assert _pairs(old, _held("BlackRock, Inc.", "2025-04-25", 5.58, cik="0002012383")) == []


def test_a_name_counts_on_the_days_it_was_borne():
    """What a later cover calls "BlackRock, Inc." is no longer the filer that gave the name up, and what an earlier
    one calls so is not the company that took it afterwards."""
    old = _held("BlackRock Finance, Inc.", "2024-01-31", 5.2, former_names=["BlackRock Inc.|2024-09-26"])
    assert _pairs(old, _held("Example Advisers LLC", "2025-04-25", 5.58, ["BlackRock, Inc."])) == []
    assert _pairs(old, _held("Example Advisers LLC", "2024-04-25", 5.58, ["BlackRock, Inc."])) != []
    renamed = {"former_names": ["Example Vehicle LLC|2025-01-31"]}
    speaker = _held("Roe Management", "2024-02-14", 9.0, ["Roe Capital LLC"])
    assert _pairs(speaker, _held("Roe Capital LLC", "2026-02-14", 9.0, **renamed)) == []
    assert _pairs(speaker, _held("Roe Capital LLC", "2026-02-14", 9.0)) != []


def test_an_alias_is_a_name_too():
    old = _held("Exor N.V.", "2024-11-13", 6.0, aliases=["Giovanni Agnelli e C."])
    assert _pairs(old, _held("Lingotto Investment Management LLP", "2026-10-30", 7.12, ["GIOVANNI AGNELLI E C"])) != []


TERRA = _held("Terra REIT Advisors, LLC", "2026-10-19", 8.0, cik="0001674356")


@pytest.mark.parametrize("party, taken", [
    ("|terra reit advisors", True), ("0001674356|terra reit advisors", True), ("0001674356|terra advisers", True),
    ("0009999999|terra reit advisors", False), ("|terra capital partners", False)])
def test_a_joint_13d_takes_the_place_of_what_its_parties_had_filed(party, taken):
    """KKR Real Estate Finance: a number tells a party before its name does."""
    group = _group("Joint filing · Terra Capital Partners, LLC and 7 affiliates", "2026-12-28", ["0001593219|terra capital partners", party])
    assert bool(_pairs(TERRA, group)) is taken


def test_the_parties_of_a_voting_pact_hold_each_their_own():
    """AB InBev's families vote together; what each of them owns stands beside it."""
    assert _pairs(TERRA, _group("Voting group · 9 parties", "2026-12-28", ["|terra reit advisors"], kind="voting_pact")) == []


def test_a_groups_own_holding_is_not_ended():
    group = _group("Joint filing · Roe Capital and 1 affiliate", "2025-12-28", ["|roe capital", "|roe fund"])
    assert _pairs(group, _held("Roe Capital", "2026-02-14", 4.0, ["Roe Fund"])) == []


def test_a_group_beside_its_filers_own_line_of_the_same_statement():
    """SoftBank's 13D/A on Symbotic writes both; an older statement of the filer's gives way."""
    url = "https://www.sec.gov/Archives/edgar/data/1/000119312526000001/0001193125-26-000001-index.htm"
    own = _held("SOFTBANK GROUP CORP.", "2026-12-11", 30.4, filing_type="13D", url=url)
    parties = ["0001065521|softbank group", "|sb global advisers"]
    assert _pairs(own, _group("Joint filing · SoftBank Group Corp.", "2026-12-11", parties, url=url.replace("/1/", "/1837240/"))) == []
    assert _pairs(own, _group("Joint filing · SoftBank Group Corp.", "2026-12-11", parties, url=url.replace("000001", "000002"))) != []


@pytest.mark.parametrize("one, other, taken", [
    (COMMON, "Class A Common Stock", True), ("Class A Common Stock", "Class B Common Stock", False),
    ("Series A Liberty Live Common Stock", "Series C Liberty Live Common Stock", False), (None, COMMON, True)])
def test_a_report_on_another_class_takes_no_place(one, other, taken):
    assert bool(_pairs(_held("Roe Fund", "2025-02-14", title=one), _held("Roe Management", "2026-02-14", 7, ["Roe Fund"], title=other))) is taken


@pytest.mark.parametrize("one, other, taken", [
    (("preferred", "Series A Preferred"), (None, COMMON), False), ((None, COMMON), ("debt", "4.5% Notes"), False),
    (("fund_series", "Alpha ETF"), ("fund_series", "Beta ETF"), False), (("fund_series", "Alpha ETF"), ("fund_series", "ALPHA ETF"), True)])
def test_nor_one_on_another_security(one, other, taken):
    old = _held("Roe Fund", "2025-02-14", security_kind=one[0], title=one[1])
    assert bool(_pairs(old, _held("Roe Management", "2026-02-14", 7, ["Roe Fund"], security_kind=other[0], title=other[1]))) is taken


def test_of_two_reports_of_one_day_the_one_that_names_the_other_stands():
    """Cable One: Burgundy's own 8.02 %, and its new parent's 8.35 %, which counts it."""
    burgundy = _held("Burgundy Asset Management Ltd.", "2026-02-12", 8.02)
    bank = _held("Bank Of Montreal", "2026-02-12", 8.35, [("Burgundy Asset Management Ltd.", 451_000, 8.02)])
    assert _pairs(burgundy, bank) == _pairs(bank, burgundy) == [("Burgundy Asset Management Ltd.", "Bank Of Montreal")]


def test_of_one_report_under_two_filers_the_one_whose_line_it_states_stands():
    """EDGAR lists a joint report for each registrant that signs it; a scrape of National Indemnity writes it beside Berkshire's."""
    one = "https://www.sec.gov/Archives/edgar/data/927066/000119312525000001/0001193125-25-000001-index.htm"
    berkshire = _held("Berkshire Hathaway Inc", "2025-08-04", 37.1, [("National Indemnity Company", 107_497_736, 31.9), "Warren E. Buffett"], url=one)
    indemnity = _held("National Indemnity Co", "2025-08-04", 37.1, ["Berkshire Hathaway Inc.", "Warren E. Buffett"], own=(107_497_736, 31.9), url=one)
    assert _pairs(berkshire, indemnity) == _pairs(indemnity, berkshire) == [("National Indemnity Co", "Berkshire Hathaway Inc")]


@pytest.mark.parametrize("more", [{"others": ["Roe Fund", "Roe Trust"]}, {"percent": 6.0}, {"filed_stake_percent": 6.0}, {"s": "z"}])
def test_then_the_one_with_more_to_say_and_in_the_end_always_the_same(more):
    """The names, the figure, the id: a later run must not turn it round."""
    one = _held("Roe Fund", "2026-02-12", 5.0, ["Roe Management"], s="b")
    other = _held("Roe Management", "2026-02-12", **{"percent": 5.0, "others": ["Roe Fund"], "s": "a", **more})
    assert _pairs(one, other) == _pairs(other, one) == [("Roe Fund", "Roe Management")]


def test_the_first_report_that_does_it_is_named_whatever_became_of_it():
    old, first = _held("Roe Fund", "2022-02-14"), _held("Roe Management", "2024-02-14", 7, ["Roe Fund"], until="2025-01-31")
    later = _held("Roe Holdings", "2026-02-14", 7, ["Roe Management", "Roe Fund"])
    assert _pairs(later, old, first) == [("Roe Fund", "Roe Management"), ("Roe Management", "Roe Holdings")]


def test_a_groups_holding_is_the_groups_own_business():
    """What a newer 13D of its parties does to it the writer of groups decides (`sec_writer._upsert_voting_group`)."""
    group = _group("Joint filing · Roe Fund and 1 affiliate", "2022-02-14", ["0000000001|roe fund", "|jane roe"])
    assert _pairs(group, _held("Roe Management", "2026-02-14", 7, ["Roe Fund", "Jane Roe"])) == []
    assert _pairs(group, _group("Joint filing · Roe Management and 2 affiliates", "2026-02-14", ["|roe management", "0000000001|roe fund", "|jane roe"])) == []


def test_two_spells_of_one_holder_are_the_writers_business():
    assert _pairs(_held("Roe Fund", "2022-02-14", others=["Roe Trust"], s="x"), _held("Roe Fund", "2026-02-14", others=["Roe Trust"], s="x")) == []
