"""Which statements filed BEFORE an issuer's ownership table the table pass
reads and writes (findings item 296).

Dolby Laboratories filed its proxy on 2026-12-17. The Dolby family's joint
13D/A of 2026-02-13 was until then "filed since the table" and read without a
name check; older than the new table, it was read only if EDGAR's index named
its filer as a 5 % row of the table does. The index lists it under ONE party,
"Dolby Dagmar" — whose own row is 1.2 %; the block stands on the rows of her
trust (83.9 % of Class B) and "David Dolby" (97.8 %), co-filers on the cover.
Nothing matched, and the rebuild of 2026-12-17b lost the group, ten nodes and
Dolby's controlling holder. First Trust's 13G, indexed under "FIRST TRUST
PORTFOLIOS LP", met the row "First Trust Advisors" the same way.
"""
import pytest

from app.scraper.table_pass import (OLDER_13D_MAX, _as_its_holder_read_it, _names_the_holder, _older_entries,
                                    _older_statements_to_write, _pin_to_statement, _statement_names)

TABLE_DAY = "2026-12-17"
TRUST = "Dagmar Dolby Trust under the Dolby Family Trust Instrument dated May 7, 1999"


def _filer(cik, name, day, form="SCHEDULE 13G/A"):
    return {"cik": cik, "name": name, "file_date": day, "form_type": form, "accession": f"{cik}-26-000001",
            "index_url": f"https://www.sec.gov/{cik}-index.htm"}


DAGMAR = _filer("0001537372", "Dolby Dagmar", "2026-02-13", "SCHEDULE 13D/A")
RAY = _filer("0001316194", "Dolby Ray", "2013-03-05", "SC 13D/A")
FIRST_TRUST = _filer("0001184765", "FIRST TRUST PORTFOLIOS LP", "2026-10-27", "SCHEDULE 13G")
KAYNE = _filer("0001021223", "KAYNE ANDERSON RUDNICK INVESTMENT MANAGEMENT LLC", "2024-11-13", "SC 13G/A")
OPEN = [TRUST, "First Trust Advisors", "David Dolby"]


def _ciks(entries):
    return [f["cik"] for f in entries]


def test_a_statement_of_the_year_before_the_table_is_read_whatever_the_table_calls_its_holder():
    entries, by_cover = _older_entries([FIRST_TRUST, DAGMAR, KAYNE], set(), OPEN, TABLE_DAY)
    assert _ciks(entries) == [FIRST_TRUST["cik"], DAGMAR["cik"]] and by_cover == set()


def test_it_is_read_with_every_row_covered_too():
    entries, _ = _older_entries([FIRST_TRUST, DAGMAR], set(), [], TABLE_DAY)
    assert _ciks(entries) == [FIRST_TRUST["cik"], DAGMAR["cik"]]


def test_the_year_is_the_410_days_an_exit_weighs():
    edge = _filer("0000000001", "Edge Capital LLC", "2025-11-02")          # 410 days before the table
    late = _filer("0000000002", "Late Capital LLC", "2025-11-01")
    entries, _ = _older_entries([edge, late], set(), OPEN, TABLE_DAY)
    assert _ciks(entries) == [edge["cik"]]


def test_a_statement_the_graph_holds_or_filed_after_the_table_is_not_read():
    after = _filer("0000000003", "After Capital LLC", "2026-12-18")
    entries, _ = _older_entries([after, FIRST_TRUST, DAGMAR], {DAGMAR["cik"]}, OPEN, TABLE_DAY)
    assert _ciks(entries) == [FIRST_TRUST["cik"]]


def test_an_older_statement_is_read_when_the_index_names_a_row_of_the_table():
    named = _filer("0000000004", "ADVISORS FIRST TRUST", "2020-02-10")
    entries, by_cover = _older_entries([named, KAYNE], set(), OPEN, TABLE_DAY)
    assert _ciks(entries) == [named["cik"]] and by_cover == set()


def test_an_older_13d_is_read_for_its_cover_while_a_row_is_uncovered():
    entries, by_cover = _older_entries([RAY, KAYNE], set(), OPEN, TABLE_DAY)
    assert _ciks(entries) == [RAY["cik"]] and by_cover == {RAY["cik"]}       # the 13G of 2024 is not


def test_no_older_13d_is_read_when_every_row_is_covered():
    assert _older_entries([RAY], set(), [], TABLE_DAY) == ([], set())


def test_the_older_13ds_read_for_their_covers_are_capped():
    many = [_filer(f"{n:010d}", f"Holder {n} LLC", "2015-01-01", "SC 13D") for n in range(1, OLDER_13D_MAX + 4)]
    entries, by_cover = _older_entries(many, set(), OPEN, TABLE_DAY)
    assert len(entries) == len(by_cover) == OLDER_13D_MAX


def _read(filer, name, members=(), co_filers=()):
    return {"investor_name": name, "investor_cik": filer["cik"], "file_date": filer["file_date"],
            "filing_type": "13D/A", "group_members": [{"name": m} for m in members],
            "co_filers": [{"name": c} for c in co_filers]}


FAMILY = _read(DAGMAR, "Dagmar Dolby", members=[f"Dagmar Dolby, as Trustee of the {TRUST}", "David E. Dolby"])
RAYS = _read(RAY, "Ray Dolby", members=["Ray Dolby Trust"])
ROWS = [[TRUST], ["First Trust Advisors"], ["David Dolby"]]


def test_a_statements_names_are_its_filer_its_group_and_its_co_filers():
    joint = _read(FIRST_TRUST, "First Trust Portfolios L.P.", co_filers=["First Trust Advisors L.P.", "The Charger Corporation"])
    assert _statement_names(joint) == ["First Trust Portfolios L.P.", "First Trust Advisors L.P.", "The Charger Corporation"]
    assert _statement_names(FAMILY)[0] == "Dagmar Dolby" and len(_statement_names(FAMILY)) == 3


def test_a_recent_statement_is_written_without_a_row():
    stranger = _read(FIRST_TRUST, "Stranger Capital LLC")
    assert _older_statements_to_write([stranger], set(), ROWS) == [stranger]


def test_an_older_13d_is_written_when_its_cover_names_an_uncovered_rows_holder():
    assert _older_statements_to_write([RAYS], {RAY["cik"]}, ROWS) == [RAYS]


def test_an_older_13d_whose_cover_names_no_row_is_not_written():
    other = _read(RAY, "Blackstone Management Associates III LLC")
    assert _older_statements_to_write([other], {RAY["cik"]}, ROWS) == []


def test_an_older_13d_is_not_written_for_rows_a_newer_statement_speaks_for():
    # Ray Dolby's 13D/A of 2013 answers the family's rows too — Dagmar Dolby's of 2026 holds them now
    assert _older_statements_to_write([RAYS, FAMILY], {RAY["cik"]}, ROWS) == [FAMILY]


def test_two_older_13ds_of_one_row_leave_the_newer():
    older = _read(_filer("0000000009", "Dolby Ray M", "2010-01-05", "SC 13D"), "Ray M. Dolby")
    assert _older_statements_to_write([older, RAYS], {RAY["cik"], "0000000009"}, [["Ray Dolby"]]) == [RAYS]


# ── a person's row is the person's (findings item 395) ──────────────────────

GRAT = _filer("0001663362", "Kevin T. Keane 2016 GRAT", "2016-01-21", "SC 13D")


def test_a_relatives_old_13d_is_not_written_for_a_persons_row():
    """Astronics' table of 2026 names Robert S. Keane; a trust Kevin T. Keane set up in 2016 reported 16.0 % of
    the Class B stock then, and answered the row by the surname."""
    keanes = _read(GRAT, "Kevin T. Keane 2016 GRAT", co_filers=["Kevin T. Keane"])
    assert _older_statements_to_write([keanes], {GRAT["cik"]}, [["Robert S. Keane"], ["Peter J. Gundermann"]]) == []
    assert _older_statements_to_write([keanes], {GRAT["cik"]}, [["Kevin T. Keane"]]) == [keanes]


def test_a_relatives_newer_statement_leaves_the_row_to_the_persons_own():
    sons = _read(_filer("0002100028", "Stack Michael E", "2026-11-07", "SCHEDULE 13D/A"), "Michael E. Stack")
    own = _read(_filer("0001198911", "Stack Edward W", "2014-02-14", "SC 13D/A"), "Edward W. Stack")
    assert _older_statements_to_write([sons, own], {"0001198911"}, [["Edward W. Stack"]]) == [sons, own]


@pytest.mark.parametrize("cover, row, named", [
    # more than the surname, in any order, on a trust's name too
    (["Kevin T. Keane"], "Robert S. Keane", False), (["KEANE ROBERT S"], "Robert S. Keane", True),
    (["William H. Miller III Living Trust dated April 17, 2017"], "William H. Miller III", True),
    (["Philip Austin Singleton, Jr"], "P. Austin Singleton", True), (["Fritz Prinz"], "Prof. Dr. Fritz Prinz", True),
    (["THE MILLER CHARITABLE FUND, LLLP"], "Stuart Miller", False), (["Ray Dolby"], "David Dolby", False),
    (["Robert S. Miller"], "Robert S. Keane", False),
    # a nickname is the person, a shared initial is not
    (["Jeffrey T. Green"], "Jeff T. Green", True), (["Peter E. Haas, Jr."], "Patricia Haas", False),
    # one of several names on the cover is enough
    (["Virtuous Industries LLC", "Vivek Ramaswamy"], "Vivek Ramaswamy", True),
    # a company as before: its first word — also one that only looks like a person's name
    (["KKR Phoenix Aggregator L.P."], "KKR Stockholder", True), (["Vanguard Capital Management"], "The Vanguard Group", True),
    (["Ray Dolby"], "Dagmar Dolby Trust under the Dolby Family Trust Instrument dated May 7, 1999", True),
    (["Blackstone Management Associates III LLC"], "The Vanguard Group", False), ([], "Stuart Miller", False),
])
def test_who_a_cover_names(cover, row, named):
    assert _names_the_holder(cover, [row]) is named


# ── a party to a filing group is known by its own name (findings item 395) ──

def _pinned(row, names_of, people=(), parties=()):
    holders: dict[str, str] = {}
    _pin_to_statement({"name": row, "names": [row]}, names_of, holders, set(people), list(parties))
    return holders.get(row)


def test_a_partys_row_is_nobody_elses():
    """First Citizens' table: Lewis R. Holding II, 3.64 % of the votes. He is party to the family's 13D; the one
    holder of the name last filed in 2007."""
    uncle = {"sec:uncle": ["Lewis R. Holding"]}
    assert _pinned("Lewis R. Holding II", uncle, ["sec:uncle"]) == "sec:uncle"                                  # until then
    assert _pinned("Lewis R. Holding II", uncle, ["sec:uncle"], ["Lewis R. Holding II", "Olivia B. Holding"]) is None
    # a holder of exactly the row's name stays the row's holder, party or not
    assert _pinned("Lewis R. Holding", uncle, ["sec:uncle"], ["Lewis R. Holding"]) == "sec:uncle"
    # … and a person under another spelling still is, where no party bears the name
    assert _pinned("Jeff T. Green", {"g": ["Jeffrey T. Green"]}, ["g"], ["Lewis R. Holding II"]) == "g"


@pytest.mark.parametrize("more, its", [
    ({}, True),
    ({"source_url": "https://www.sec.gov/Archives/edgar/data/1637459/000095012324001981/0000950123-24-001981-index.htm"}, False),
    ({"source_url": "https://www.sec.gov/Archives/edgar/data/0001637459/000095012324001981/"}, False),     # Kraft Heinz's own folder
    ({"source_url": None}, False), ({"divided": True}, False), ({"past": True}, False), ({"olabel": "VotingGroup"}, False),
])
def test_whose_scrape_a_statement_was_read_by(more, its):
    """Berkshire's 13G/A of February 2024 on Kraft Heinz stood at 26.5 %, as filed, beside holders divided by the
    share count of today (findings item 480): Berkshire had been scraped, Kraft Heinz never."""
    held = {"olabel": "Entity", "past": False, "divided": False,
            "source_url": "https://www.sec.gov/Archives/edgar/data/1067983/000095012324001981/0000950123-24-001981-index.htm"}
    assert _as_its_holder_read_it({**held, **more}, "0001637459") is its


def test_the_statements_keep_the_order_they_were_read_in():
    stranger = _read(FIRST_TRUST, "Stranger Capital LLC")
    assert _older_statements_to_write([FAMILY, stranger], set(), ROWS) == [FAMILY, stranger]
