"""The 5 % holders an issuer's own ownership table states and no Schedule
13D/G covers (findings item 86), against a real ArcadeDB. Skydance's 10-K/A of
2026-04-24 names Harbor Lights Entertainment with 100 % of the Class A stock,
and EDGAR holds no statement of it: the graph showed nobody owning Skydance.
The table rows are written where the holder is a node the graph has (or an
EDGAR registrant of exactly that name) and no 13D/G speaks for the pair."""
from datetime import date
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.integration

SID = "sec-edgar"
ISSUER = "sec:0002041610"
HARBOR, ELLISON, BLK, BRK, CARD = ("harbor", "sec:ellison", "lei:blk", "lei:brk", "sec:card")
FILING = {"form": "10-K/A", "date": "2026-04-24",
          "url": "https://www.sec.gov/Archives/edgar/data/2041610/000114036126016758/ef20071103_10ka.htm"}
LATER = {"form": "DEF 14A", "date": "2027-04-20", "url": "https://www.sec.gov/later-def14a.htm"}


class _Day(date):
    @classmethod
    def today(cls):
        return cls(2027, 1, 1)


@pytest.fixture(autouse=True)
def the_day(monkeypatch):
    """Each test on one day: which statements and tables speak for today still goes by it."""
    monkeypatch.setattr("app.scraper.sec_writer.today", lambda: _Day.today().isoformat())
    monkeypatch.setattr("app.scraper.proxy_statement.date", _Day)


@pytest.fixture(autouse=True)
def filer_index():
    """EDGAR's index of an issuer's 13D/G filers (`_statement_filers`, findings
    item 157): nobody has filed, unless a test says who."""
    with patch("app.scraper.table_pass._statement_filers", return_value=[]) as index:
        yield index


def _row(name, pct, cls=None, group=False, names=None):
    return {"name": name, "names": names or [name], "stake_pct": pct, "share_class": cls,
            "voting_power_pct": None, "group": group}


def _seed(it_db):
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    it_db.run_command(f"CREATE (:Entity {{id: '{ISSUER}', name: 'Skydance Corp', type: 'company', "
                      "name_normalized: 'skydance', sec_cik: '0002041610'})")
    for eid, name, key in ((HARBOR, "Harbor Lights Entertainment, Inc.", "harbor lights entertainment"),
                           (BLK, "BlackRock, Inc.", "blackrock"), (BRK, "BERKSHIRE HATHAWAY INC", "berkshire hathaway")):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company', name_normalized: '{key}'}})")
    it_db.run_command(f"CREATE (:Person {{id: '{ELLISON}', full_name: 'David Ellison'}})")


def _write(table, filing=FILING, registrant=None, exited=None, holders=None, cover=()):
    from app.scraper import sec_lookup
    from app.scraper.table_pass import write_table_holders
    with patch.object(sec_lookup, "_browse_index", return_value=[registrant] if registrant else []), \
         patch("app.scraper.table_pass.statement_persons", return_value=list(cover)):
        return write_table_holders(ISSUER, filing, table, SID, {"filings": {"recent": {"form": ["10-K", "10-K/A"]}}},
                                   exited=exited, holders=holders)


def _edges(it_db):
    return {r["a"]: r for r in it_db.run_command(
        f"MATCH (a)-[r:OWNS]->(b:Entity {{id: '{ISSUER}'}}) RETURN a.id AS a, r.stake_percent AS pct, "
        "r.share_class AS cls, r.filing_type AS ft, r.read_from AS rf, r.since AS since, r.since_basis AS basis, "
        "r.event_date AS ev, r.source_url AS url, r.until AS until, r.until_reason AS why")}


def test_the_controlling_holder_is_written_once_from_the_table(it_db):
    _seed(it_db)
    out = _write({"as_of": "2026-02-20", "rows": [
        _row("Harbor Lights Entertainment, Inc.", 100.0, "Class A"),
        _row("David Ellison", 100.0, "Class A"),            # deemed, as Harbor Lights' controller
        _row("Gerald Cardinale", 13.32, "Class B"),         # no node, no registrant: never minted
    ]})
    edges = _edges(it_db)
    assert set(edges) == {HARBOR}
    e = edges[HARBOR]
    assert (e["pct"], e["cls"], e["ft"], e["rf"]) == (100.0, "Class A", "10-K/A", "table")
    assert (str(e["since"])[:10], e["basis"], str(e["ev"])[:10]) == ("2026-02-20", "first_reported", "2026-02-20")
    assert e["url"] == FILING["url"]
    assert out == {"written": 1, "taken_over": 0, "overtaken": 0, "covered": 0, "unresolved": 1, "lost": 0, "shared": 1,
                   "exited": 0, "other_security": 0, "fund": False}
    assert it_db.run_command("MATCH (p:Person) RETURN count(p) AS n")[0]["n"] == 1
    claim = it_db.run_command(f"MATCH (c:Claim) WHERE c.to_id = '{ISSUER}' RETURN c.filing_type AS filing_type, "
                              "c.stake_percent AS stake_percent, c.read_from AS read_from")
    assert [(c["filing_type"], c["stake_percent"], c["read_from"]) for c in claim] == [("10-K/A", 100.0, "table")]


def test_a_footnotes_mark_behind_the_name_hides_no_holder(it_db):
    """From the page to the edge (findings items 387 and 425). The row keeps
    the name the footnote answers in the bucket call it by; the holder is
    looked up without the mark."""
    from app.scraper.proxy_statement import read_holder_table
    _seed(it_db)
    table = read_holder_table(
        "<p>Shares beneficially owned as of February 20, 2026</p><table>"
        "<tr><th>Name of Beneficial Owner</th><th>Shares Beneficially Owned</th><th>Percent of Class</th></tr>"
        "<tr><td>BlackRock, Inc. (a) 50 Hudson Yards New York, NY 10001</td><td>7,100,000</td><td>7.1%</td></tr>"
        "<tr><td>Berkshire Hathaway Inc. and affiliates\u2020</td><td>8,000,000</td><td>8.0%</td></tr></table>")
    holders: dict = {}
    out = _write(table, holders=holders)
    assert (out["written"], out["unresolved"]) == (2, 0)
    assert {k: (e["pct"], str(e["since"])[:10]) for k, e in _edges(it_db).items()} == {
        BLK: (7.1, "2026-02-20"), BRK: (8.0, "2026-02-20")}
    assert holders == {"BlackRock, Inc. (a)": BLK, "Berkshire Hathaway Inc. and affiliates\u2020": BRK}


def test_a_pair_a_statement_speaks_for_is_not_written(it_db):
    from app.scraper.sec_writer import _upsert_owns_sec
    _seed(it_db)
    # Berkshire's 13G/A ended AFTER the table's date: the table is older news
    _upsert_owns_sec(BRK, ISSUER, SID, ownership_type="minority", file_date="2026-02-17", stake_percent=8.2,
                     filing_type="13G/A", until="2026-05-31", source_url="https://www.sec.gov/brk-index.htm")
    # BlackRock's ended long before it: the table is the newer word
    _upsert_owns_sec(BLK, ISSUER, SID, ownership_type="minority", file_date="2019-02-01", stake_percent=6.0,
                     filing_type="13G/A", until="2020-02-01", source_url="https://www.sec.gov/blk-index.htm")
    holders: dict = {}
    out = _write({"as_of": "2026-02-20", "rows": [_row("Berkshire Hathaway Inc.", 8.0), _row("BlackRock, Inc.", 6.9)]},
                 holders=holders)
    # each row's owner in the graph, for what the table's footnotes say about the rows (`mark_counted_in`)
    assert holders == {"Berkshire Hathaway Inc.": BRK, "BlackRock, Inc.": BLK}
    edges = _edges(it_db)
    assert edges[BRK]["ft"] == "13G/A" and str(edges[BRK]["until"])[:10] == "2026-05-31"
    open_blk = [r for r in it_db.run_command(
        f"MATCH (a {{id: '{BLK}'}})-[r:OWNS]->(b {{id: '{ISSUER}'}}) WHERE r.until IS NULL RETURN r.filing_type AS ft, "
        "r.stake_percent AS pct")]
    assert open_blk == [{"ft": "10-K/A", "pct": 6.9}]
    assert (out["written"], out["covered"]) == (1, 1)


def test_a_holder_a_statement_names_otherwise_is_covered(it_db):
    """"Warren E. Buffett" in the table is Berkshire's 13G — its aliases share the name."""
    from app.scraper.sec_writer import _upsert_owns_sec
    _seed(it_db)
    it_db.run_command("CREATE (:Person {id: 'sec:buffett', full_name: 'Warren E. Buffett'})")
    it_db.run_command(f"MATCH (e:Entity {{id: '{BRK}'}}) SET e.aliases = $a", {"a": ["Warren E. Buffett"]})
    _upsert_owns_sec(BRK, ISSUER, SID, ownership_type="minority", file_date="2026-02-17", stake_percent=9.9,
                     filing_type="13G/A", source_url="https://www.sec.gov/brk-index.htm")
    holders: dict = {}
    out = _write({"as_of": None, "rows": [_row("Warren E. Buffett/Berkshire Hathaway Inc.", 9.96,
                                               names=["Warren E. Buffett", "Berkshire Hathaway Inc."]),
                                          # one shared word covers a row (generous: it only keeps a statement
                                          # open) — it does not say WHOSE row it is
                                          _row("Berkshire Partners LLC", 7.0)]}, holders=holders)
    assert out["covered"] == 2 and out["written"] == 0
    assert holders == {"Warren E. Buffett/Berkshire Hathaway Inc.": BRK}
    assert set(_edges(it_db)) == {BRK}


def test_a_group_row_is_written_only_as_a_company(it_db):
    _seed(it_db)
    out = _write({"as_of": None, "rows": [
        _row("Entities affiliated with David Ellison", 9.0, group=True, names=["David Ellison"]),
        _row("Entities affiliated with BlackRock, Inc.", 7.0, group=True, names=["BlackRock, Inc."])]})
    assert set(_edges(it_db)) == {BLK}
    assert out["unresolved"] == 1


def test_the_founder_who_files_beside_the_issuer_on_another_company_is_written(it_db):
    """Tempus AI's proxy gives Eric Lefkofsky 100 % of Class B and 57.9 % of the votes; no 13D/G says so.
    The graph knew him only as Tempus AI's fellow party on Personalis (findings item 367)."""
    from app.scraper.sec_writer import _upsert_group_membership
    _seed(it_db)
    it_db.run_command("CREATE (:VotingGroup {id: 'g', name: 'Joint filing · Skydance Corp and 1 affiliate'})")
    _upsert_group_membership(ISSUER, "g", "Entity", SID, "2026-07-21")
    _upsert_group_membership(ELLISON, "g", "Person", SID, "2026-07-21")
    out = _write({"as_of": "2026-03-27", "rows": [{**_row("David Ellison", 100.0, "Class B"), "voting_power_pct": 57.9}]})
    assert (out["written"], out["unresolved"]) == (1, 0)
    [(owner, e)] = _edges(it_db).items()
    assert (owner, e["pct"], e["cls"], e["ft"], e["until"]) == (ELLISON, 100.0, "Class B", "10-K/A", None)


def test_an_edgar_registrant_of_exactly_that_name_is_written_by_its_cik(it_db):
    _seed(it_db)
    out = _write({"as_of": None, "rows": [_row("4280661 Canada Inc.", 9.6, "Class A")]},
                 registrant=("0001317151", "4280661 Canada Inc."))
    node = it_db.run_command("MATCH (e:Entity {sec_cik: '0001317151'}) RETURN e.id AS id")
    assert len(node) == 1 and node[0]["id"] in _edges(it_db)
    assert out["written"] == 1


def test_with_the_bulk_name_list_a_holder_is_found_without_a_search(it_db, tmp_path):
    """Findings item 135: the live index lists nothing for "Amgen Inc." with its
    dot, so the 5 % row was dropped at every run; the list holds AMGEN INC, and
    the filer's own record confirms the name it bears today."""
    from app.scraper import sec_client, sec_lookup, sec_names
    from app.scraper.table_pass import write_table_holders
    _seed(it_db)
    raw = b"AMGEN INC:0000318154:\n" + b"".join(b"ZZ FILLER %04d INC:%010d:\n" % (i, i) for i in range(1100))
    index = sec_names.index_path(str(tmp_path), download=lambda: raw)
    record = {"name": "AMGEN INC", "filings": {"recent": {"form": ["SC 13G"], "filingDate": ["2026-02-10"]}}}
    with patch.object(sec_names, "index_path", return_value=index), \
         patch.object(sec_lookup, "_browse_index") as live, \
         patch.object(sec_client, "_submissions", return_value=record), \
         patch("app.scraper.table_pass.statement_persons", return_value=[]):
        out = write_table_holders(ISSUER, FILING, {"as_of": None, "rows": [_row("Amgen Inc.", 9.6, "Class A")]}, SID,
                                  {"filings": {"recent": {"form": ["10-K", "10-K/A"]}}})
    live.assert_not_called()
    node = it_db.run_command("MATCH (e:Entity {sec_cik: '0000318154'}) RETURN e.id AS id")
    assert len(node) == 1 and node[0]["id"] in _edges(it_db)
    assert out["written"] == 1


def test_a_holder_under_its_former_name_is_written_on_the_renamed_registrant(it_db, tmp_path):
    """Findings item 287: a table names its holder as it was called — Magellan
    Asset Management Ltd, Barrenjoey Investment Management Ltd since 2026-08-27.
    The list holds the old name, nobody carries it today, and the filer's own
    record says it bore it: the row lands on that registrant, by its CIK."""
    from app.scraper import sec_client, sec_lookup, sec_names
    from app.scraper.table_pass import write_table_holders
    _seed(it_db)
    raw = b"AMGEN INC:0000318154:\n" + b"".join(b"ZZ FILLER %04d INC:%010d:\n" % (i, i) for i in range(1100))
    index = sec_names.index_path(str(tmp_path), download=lambda: raw)
    record = {"name": "AmgenBio, Inc.", "filings": {"recent": {"form": ["SC 13G"], "filingDate": ["2026-02-10"]}},
              "formerNames": [{"name": "AMGEN INC", "from": "2002-03-13T00:00:00.000Z", "to": "2026-01-05T00:00:00.000Z"}]}
    with patch.object(sec_names, "index_path", return_value=index), \
         patch.object(sec_lookup, "_browse_index") as live, \
         patch.object(sec_client, "_submissions", return_value=record), \
         patch("app.scraper.table_pass.statement_persons", return_value=[]):
        out = write_table_holders(ISSUER, FILING, {"as_of": None, "rows": [_row("Amgen Inc.", 9.6, "Class A")]}, SID,
                                  {"filings": {"recent": {"form": ["10-K", "10-K/A"]}}})
    live.assert_not_called()
    node = it_db.run_command("MATCH (e:Entity {sec_cik: '0000318154'}) RETURN e.id AS id")
    assert len(node) == 1 and node[0]["id"] in _edges(it_db)
    assert out["written"] == 1


def test_over_a_form4_count_the_table_wins_and_the_form4_reader_yields(it_db):
    from app.scraper.sec_writer import _upsert_owns_sec, stated_by_13dg
    _seed(it_db)
    _upsert_owns_sec(ELLISON, ISSUER, SID, owner_label="Person", ownership_type="minority", file_date="2026-03-01",
                     stake_percent=0.02, filing_type="Form 4", source_url="https://www.sec.gov/f4-index.htm")
    assert not stated_by_13dg(ELLISON, ISSUER, SID)
    _write({"as_of": "2026-02-20", "rows": [_row("David Ellison", 48.63, "Class B")]})
    e = _edges(it_db)[ELLISON]
    assert (e["pct"], e["ft"], e["cls"]) == (48.63, "10-K/A", "Class B")
    assert stated_by_13dg(ELLISON, ISSUER, SID)


def test_a_newer_table_that_leaves_the_holder_out_ends_it(it_db):
    from app.scraper.table_pass import close_absent_from_table
    _seed(it_db)
    _write({"as_of": "2026-02-20", "rows": [_row("Harbor Lights Entertainment, Inc.", 100.0, "Class A")]})
    rows = [{"name": "BlackRock, Inc.", "percents": [7.0]}]
    with patch("app.scraper.table_pass.statement_persons", return_value=[]):
        assert close_absent_from_table(ISSUER, LATER, rows) == 1
    e = _edges(it_db)[HARBOR]
    assert (str(e["until"])[:10], e["why"]) == ("2027-04-20", "not_in_issuer_table")
    # the table that wrote it does not end it
    _write({"as_of": "2026-02-20", "rows": [_row("BlackRock, Inc.", 7.0)]}, filing=LATER)
    with patch("app.scraper.table_pass.statement_persons", return_value=[]):
        assert close_absent_from_table(ISSUER, LATER, rows) == 0


def test_a_contested_elections_proxy_is_a_table_like_any_other(it_db):
    """Findings item 482: its row takes the place of the last table's, with one
    claim, and the next proxy ends whom it no longer names."""
    from app.scraper.table_pass import close_absent_from_table
    contested = {"form": "DEFC14A", "date": "2026-11-18", "url": "https://www.sec.gov/defc14a.htm"}
    _seed(it_db)
    _write({"as_of": "2026-02-20", "rows": [_row("Harbor Lights Entertainment, Inc.", 100.0, "Class A")]})
    _write({"as_of": "2026-10-30", "rows": [_row("Harbor Lights Entertainment, Inc.", 91.2, "Class A")]}, filing=contested)
    e = _edges(it_db)[HARBOR]
    assert (e["pct"], e["ft"], e["url"], str(e["ev"])[:10]) == (91.2, "DEFC14A", contested["url"], "2026-10-30")
    claims = it_db.run_command(f"MATCH (c:Claim) WHERE c.to_id = '{ISSUER}' RETURN c.filing_type AS t, c.stake_percent AS p")
    assert [(c["t"], c["p"]) for c in claims] == [("DEFC14A", 91.2)]
    with patch("app.scraper.table_pass.statement_persons", return_value=[]):
        assert close_absent_from_table(ISSUER, LATER, [{"name": "BlackRock, Inc.", "percents": [7.0]}]) == 1
    assert _edges(it_db)[HARBOR]["why"] == "not_in_issuer_table"


def test_re_reading_the_same_table_keeps_one_edge(it_db):
    _seed(it_db)
    table = {"as_of": "2026-02-20", "rows": [_row("Harbor Lights Entertainment, Inc.", 100.0, "Class A")]}
    _write(table)
    _write(table)
    n = it_db.run_command(f"MATCH (a {{id: '{HARBOR}'}})-[r:OWNS]->(b {{id: '{ISSUER}'}}) RETURN count(r) AS n")
    assert n[0]["n"] == 1


def test_a_name_two_nodes_bear_is_not_guessed(it_db):
    _seed(it_db)
    it_db.run_command("CREATE (:Entity {id: 'blk2', name: 'BlackRock Inc', type: 'company', name_normalized: 'blackrock'})")
    out = _write({"as_of": None, "rows": [_row("BlackRock, Inc.", 7.0)]})
    assert out["unresolved"] == 1 and _edges(it_db) == {}


def test_a_holder_found_by_its_cik_whose_statement_names_it_otherwise_is_covered(it_db):
    """The registrant's node holds a 13G under another spelling: the pair is the statement's."""
    from app.scraper.sec_writer import _upsert_owns_sec
    _seed(it_db)
    it_db.run_command("CREATE (:Entity {id: 'sec:0001317151', name: 'NUMBERED CO', type: 'company', "
                      "name_normalized: 'numbered', sec_cik: '0001317151'})")
    _upsert_owns_sec("sec:0001317151", ISSUER, SID, ownership_type="minority", file_date="2026-02-01",
                     stake_percent=9.0, filing_type="13G", source_url="https://www.sec.gov/n-index.htm")
    holders: dict = {}
    out = _write({"as_of": None, "rows": [_row("4280661 Canada Inc.", 9.6)]}, cover=["4280661 Canada Inc."],
                 registrant=("0001317151", "4280661 Canada Inc."), holders=holders)
    assert out["covered"] == 1 and _edges(it_db)["sec:0001317151"]["ft"] == "13G"
    # the row is that node, whatever it is called: asked before the covers, which only say that somebody has it
    assert holders == {"4280661 Canada Inc.": "sec:0001317151"}


MA_1994 = ("0001251586", "MA 1994 B Shares, L.P.")


@pytest.mark.parametrize("why, count", [("a statement's cover names it", "covered"), ("it left since", "exited"),
                                        ("nobody could ask", "lost"), (None, "written")])
def test_a_registrant_is_written_with_its_holding_or_not_at_all(it_db, why, count):
    """Carnival plc's table lists MA 1994 B Shares, L.P.; a 13D of its family names it on
    the cover, so the row draws no holding. The company was written first: 21 of its kind
    stood in the search of dev, tied to nobody (findings item 369)."""
    from app.scraper import sec_lookup
    from app.scraper.sec_writer import _upsert_owns_sec
    from app.scraper.table_pass import write_table_holders
    _seed(it_db)
    _upsert_owns_sec(BLK, ISSUER, SID, owner_label="Entity", ownership_type="minority", file_date="2026-02-01",
                     stake_percent=6.0, filing_type="13G", source_url="https://www.sec.gov/blk-13g-index.htm")
    table = {"as_of": "2026-02-20", "rows": [_row(MA_1994[1], 7.0)]}
    cover = [MA_1994[1]] if count == "covered" else []
    with patch.object(sec_lookup, "_browse_index", return_value=[MA_1994]), \
         patch("app.scraper.table_pass.statement_persons", return_value=cover):
        out = write_table_holders(ISSUER, FILING, table, SID, {}, exited=[MA_1994[1]] if count == "exited" else [],
                                  unasked=count == "lost")
    assert {k: n for k, n in out.items() if n} == {count: 1}
    nodes = [r["id"] for r in it_db.run_command("MATCH (e:Entity {sec_cik: '0001251586'}) RETURN e.id AS id")]
    assert nodes == ([] if why else ["sec:0001251586"])
    assert set(_edges(it_db)) == {BLK, *nodes}


def test_a_registrant_that_is_a_holder_under_its_other_name_is_covered(it_db):
    """Only the writer knows that the registrant is that node: its register's other name says so."""
    from app.scraper.sec_writer import _upsert_owns_sec
    _seed(it_db)
    it_db.run_command("CREATE (:Entity {id: 'other', name: 'Nonesuch Beteiligungen', type: 'company', name_normalized: 'nonesuch beteiligungen', "
                      "other_names: ['Zenith Harbour Ltd'], search_text: 'Nonesuch Beteiligungen Zenith Harbour Ltd'})")
    _upsert_owns_sec("other", ISSUER, SID, ownership_type="minority", file_date="2026-02-01", stake_percent=9.0,
                     filing_type="13G", source_url="https://www.sec.gov/z-index.htm")
    holders: dict = {}
    with patch("app.scraper.sec_client._submissions", return_value={"name": "Zenith Harbour Ltd"}):
        out = _write({"as_of": None, "rows": [_row("Zenith Harbour Ltd", 9.6)]},
                     registrant=("0001317151", "Zenith Harbour Ltd"), holders=holders)
    [(owner, edge)] = _edges(it_db).items()
    assert (out["covered"], out["written"], edge["ft"], edge["pct"], holders) == (1, 0, "13G", 9.0, {"Zenith Harbour Ltd": owner})


def test_the_table_that_wrote_a_holding_never_ends_it(it_db):
    """The absence reader spells a row its own way; the same filing is no newer word."""
    from app.scraper.table_pass import close_absent_from_table
    _seed(it_db)
    _write({"as_of": None, "rows": [_row("Harbor Lights Entertainment, Inc.", 100.0)]}, filing=LATER)
    with patch("app.scraper.table_pass.statement_persons", return_value=[]):
        assert close_absent_from_table(ISSUER, LATER, [{"name": "BlackRock, Inc.", "percents": [7.0]}]) == 0
    assert _edges(it_db)[HARBOR]["until"] is None


def _reported_since(it_db):
    """Another holder's 13G, newer than the table, for which the pass looks at the company."""
    from app.scraper.sec_writer import _upsert_owns_sec
    _upsert_owns_sec(HARBOR, ISSUER, SID, ownership_type="minority", file_date="2026-06-01", stake_percent=6.0,
                     filing_type="13G", source_url="https://www.sec.gov/harbor-index.htm")


def _count_of(total, later=None):
    """The issuer's own counts of its shares (`sec_shares.SharesOverTime`): ``total`` before the table's day, ``later`` after."""
    from types import SimpleNamespace

    def one(n):
        return None if n is None else SimpleNamespace(total=n)
    return patch("app.scraper.sec_shares.SharesOverTime",
                 return_value=SimpleNamespace(at=lambda day: one(total), first_from=lambda day: one(later)))


@pytest.mark.parametrize("row, counts, written", [
    # AllianceBernstein Holding has 92 million units and prints who holds the 296 million of its operating partnership
    ({"stake_pct": 68.3, "count": 202_370_757}, (92_284_367,), 0),
    ({"stake_pct": 68.3, "count": 62_370_757}, (92_284_367,), 1),
    # … and has bought back a fifth of them since the holder's report
    ({"stake_pct": 10.0, "count": 11_000_000}, (92_284_367,), 1),
    # a split between the table's day and its print: the newer count bears it out
    ({"stake_pct": 10.0, "count": 78_000_000}, (31_000_000, 780_000_000), 1),
    # one class of several, which the row names
    ({"stake_pct": 100.0, "count": 300_000_000, "share_class": "Class B"}, (92_284_367,), 1),
    # … a count of nobody knows what, and a row without one
    ({"stake_pct": 68.3, "count": 202_370_757}, (None,), 1),
    ({"stake_pct": 68.3, "count": None}, (92_284_367,), 1),
])
def test_a_part_of_something_else_than_the_companys_shares_is_not_written(it_db, row, counts, written):
    _seed(it_db)
    _reported_since(it_db)
    with _count_of(*counts):
        res = _pass({"as_of": "2026-02-20", "rows": [{**_row("BlackRock, Inc.", 0), **row}]})
    assert (res["written"], set(_edges(it_db)) - {HARBOR}) == (written, {BLK} if written else set())
    assert [line for line in res["lines"] if "another security" in line] == ([] if written else [
        "Skydance Corp: 1 not written — its 10-K/A of 2026-04-24 gives their part of another security than its own shares"])


def test_a_lost_share_count_lets_nothing_through(it_db):
    import httpx

    from app.scraper import sec_client
    _seed(it_db)
    _reported_since(it_db)

    def stalls(cik, day):
        sec_client._request_lost("https://data.sec.gov/api", {}, httpx.ReadTimeout("stalled"), True)
        return []
    with patch("app.scraper.table_pass._shares_there_were", side_effect=stalls):
        res = _pass({"as_of": "2026-02-20", "rows": [{**_row("BlackRock, Inc.", 68.3), "count": 202_370_757}]})
    assert (res["written"], res["lost"]) == (0, 1) and set(_edges(it_db)) == {HARBOR}


def test_a_row_under_five_percent_is_not_written(it_db):
    _seed(it_db)
    out = _write({"as_of": None, "rows": [_row("BlackRock, Inc.", 4.9)]})
    assert out["written"] == 0 and _edges(it_db) == {}


def _pass(table):
    """The whole-graph pass over the seeded issuer, its table given."""
    from app.scraper.table_pass import close_absent_from_tables
    subs = {"cik": "2041610", "filings": {"recent": {"form": ["10-K", "10-K/A"]}}}
    with patch("app.scraper.sec_client._submissions", return_value=subs), \
         patch("app.scraper.proxy_statement.latest_table_filing", return_value=FILING), \
         patch("app.scraper.sec_client._get_text", return_value="<html></html>"), \
         patch("app.scraper.sec_lookup._browse_index", return_value=[]), \
         patch("app.scraper.proxy_statement.read_holder_rows",
               return_value=[{"name": r["name"], "percents": [r["stake_pct"]]} for r in table["rows"]]), \
         patch("app.scraper.proxy_statement.read_holder_table", return_value=table), \
         patch("app.scraper.table_pass.statement_persons", return_value=[]):
        return close_absent_from_tables()


def test_the_whole_graph_pass_writes_a_holder_whose_node_came_later(it_db):
    """Findings item 113: Security Benefit Life holds 100 % of Franklin BSP's
    Series H; its node was written 21 minutes after Franklin BSP's own scrape,
    which found nobody of that name. The pass over the finished graph does."""
    from app.scraper.sec_writer import _upsert_owns_sec
    _seed(it_db)
    table = {"as_of": "2026-02-20", "rows": [_row("BlackRock, Inc.", 17.0),
                                             _row("Security Benefit Life Insurance Company", 100.0, "Series H Preferred Stock")]}
    # the issuer's own scrape: BlackRock's 13G/A covers its row, the insurer has no node
    _upsert_owns_sec(BLK, ISSUER, SID, ownership_type="minority", file_date="2026-02-01", stake_percent=17.0,
                     filing_type="13G/A", source_url="https://www.sec.gov/blk-index.htm")
    assert _write(table)["unresolved"] == 1 and set(_edges(it_db)) == {BLK}
    # a later scrape writes the insurer under EDGAR's spelling of it
    it_db.run_command("CREATE (:Entity {id: 'sec:0000869772', name: 'Security Benefit Life Insurance Co /Ks/', "
                      "type: 'company', name_normalized: 'security benefit life insurance', sec_cik: '0000869772'})")
    res = _pass(table)
    edges = _edges(it_db)
    assert (edges["sec:0000869772"]["pct"], edges["sec:0000869772"]["cls"], edges["sec:0000869772"]["ft"]) == \
        (100.0, "Series H Preferred Stock", "10-K/A")
    assert edges[BLK]["ft"] == "13G/A" and edges[BLK]["until"] is None
    # … and of another security than the company's shares: in no sum, and no vote (findings item 398)
    kinds = it_db.run_command(f"MATCH (a)-[r:OWNS]->(:Entity {{id: '{ISSUER}'}}) RETURN a.id AS a, r.security_kind AS kind")
    assert {r["a"]: r["kind"] for r in kinds} == {BLK: None, "sec:0000869772": "preferred"}
    assert (res["companies"], res["written"], res["closed"]) == (1, 1, 0)
    assert res["lines"] == ["Skydance Corp: 1 written — named in its 10-K/A of 2026-04-24, in no 13D/G"]
    # a second pass writes nothing new
    again = _pass(table)
    assert (again["written"], len(_edges(it_db))) == (1, 2)


def test_a_holder_that_left_after_the_table_is_not_written(it_db):
    """Findings item 116: MiniMed's proxy of 2026-08-21 names Medtronic with
    89.86 %; Medtronic's 13G/A of 2026-10-16 states 0 % after the split-off.
    Nobody scraped MiniMed, so the graph held no statement of Medtronic's and
    the whole-graph pass wrote the table's row."""
    _seed(it_db)
    out = _write({"as_of": "2026-02-20", "rows": [_row("Harbor Lights Entertainment, Inc.", 89.86),
                                                  _row("BlackRock, Inc.", 6.9)]},
                 exited=["HARBOR LIGHTS ENTERTAINMENT, INC."])
    assert set(_edges(it_db)) == {BLK}
    assert (out["written"], out["exited"]) == (1, 1)


def test_an_exit_of_another_company_of_the_name_does_not_stop_the_row(it_db):
    _seed(it_db)
    out = _write({"as_of": "2026-02-20", "rows": [_row("BlackRock, Inc.", 6.9)]},
                 exited=["BlackRock Portfolio Management LLC"])
    assert set(_edges(it_db)) == {BLK} and out["exited"] == 0


# ── the whole-graph pass reads the statements filed since the table ─────────

VANGUARD_EXIT = "0000102909-26-000394"      # The Vanguard Group, 0 % on 2026-03-26 (the real filing, on GCI Liberty)
GCI = "0002057463"


def test_the_pass_writes_who_reported_since_the_table_and_not_who_left(it_db):
    """Findings item 116, the user's choice of 2026-11-14 — a company nobody
    scraped: its table (filed 2026-03-12) lists The Vanguard Group and
    BlackRock; since then The Vanguard Group's 13G/A states 0 % and Cox
    Enterprises filed a 13D. Vanguard is not written from the table, BlackRock
    is, and Cox's statement is written as a scrape of the issuer would."""
    from pathlib import Path
    from app.scraper import sec_13dg_xml, sec_client, sec_filer, sec_lookup
    from app.scraper.table_pass import read_table_and_close
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    it_db.run_command("CREATE (:Entity {id: 'sec:0002057463', name: 'GCI Liberty Inc', type: 'company', "
                      f"name_normalized: 'gci liberty', sec_cik: '{GCI}'}})")
    for eid, name, key in ((BLK, "BlackRock, Inc.", "blackrock"), ("lei:vg", "VANGUARD GROUP INC", "vanguard group")):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company', name_normalized: '{key}'}})")
    fixtures = Path(__file__).parent.parent / "scraper" / "fixtures"
    subs = {"cik": GCI, "filings": {"recent": {
        "form": ["SCHEDULE 13D", "SCHEDULE 13G/A", "DEF 14A", "10-K"],
        "filingDate": ["2026-08-25", "2026-03-26", "2026-03-12", "2026-02-01"],
        "accessionNumber": ["0000000042-26-000001", VANGUARD_EXIT, "0001140361-26-000001", "0002057463-26-000001"],
        "fileNumber": ["005-94001", "005-94001", "001-41999", "001-41999"],
        "primaryDocument": ["primary_doc.xml", "primary_doc.xml", "def14a.htm", "10k.htm"]}}}
    cox = {"schedule": "13D", "issuer_cik": GCI, "issuer_name": "GCI Liberty Inc", "issuer_cusip": None,
           "class_title": "Common Stock", "event_date": "2026-08-20", "final_report": None, "filer_cik": "0000000042",
           "comment_text": "", "persons": [{"name": "Cox Enterprises, Inc.", "cik": "0000000042", "percent": 28.7,
                                            "aggregate": 2870.0, "sole_voting": 2870.0, "shared_voting": 0.0,
                                            "sole_dispositive": 2870.0, "shared_dispositive": 0.0, "type_code": "CO"}]}
    exit_xml = sec_13dg_xml._parse_13dg_xml((fixtures / "13ga_vanguard_exit.xml").read_text())
    table = {"as_of": "2026-03-02", "rows": [_row("The Vanguard Group", 10.84), _row("BlackRock, Inc.", 6.9)]}
    with patch.object(sec_client, "_submissions", return_value=subs), \
         patch.object(sec_client, "_get_text", return_value="<html></html>"), \
         patch.object(sec_13dg_xml, "_fetch_13dg_xml",
                      side_effect=lambda cik, acc: exit_xml if acc == VANGUARD_EXIT else cox), \
         patch.object(sec_filer, "fetch_former_names", return_value=[]), \
         patch.object(sec_lookup, "_browse_index", return_value=[]), \
         patch("app.scraper.proxy_statement.read_holder_table", return_value=table), \
         patch("app.scraper.proxy_statement.read_holder_rows", return_value=[]), \
         patch("app.scraper.table_pass.statement_persons", return_value=[]):
        res = read_table_and_close("sec:0002057463", GCI, write=True, source_id=SID, statements_for="GCI Liberty Inc")
    edges = {r["n"]: (r["pct"], r["ft"]) for r in it_db.run_command(
        "MATCH (a)-[r:OWNS]->(b:Entity {id: 'sec:0002057463'}) WHERE r.until IS NULL "
        "RETURN a.name AS n, r.stake_percent AS pct, r.filing_type AS ft")}
    assert edges == {"Cox Enterprises, Inc.": (28.7, "13D"), "BlackRock, Inc.": (6.9, "DEF 14A")}
    assert res["statements"]["written"] == 1 and "The Vanguard Group" in res["statements"]["exited"]
    assert (res["written"]["written"], res["written"]["exited"]) == (1, 1)


def test_an_older_exit_found_through_the_index_does_not_stop_the_row(it_db, filer_index):
    from pathlib import Path
    from app.scraper import sec_13dg_xml
    table, subs = _newmark(it_db)
    table["rows"] = [_row("The Vanguard Group", 5.0)]
    it_db.run_command("CREATE (:Entity {id: 'lei:vg', name: 'VANGUARD GROUP INC', type: 'company', "
                      "name_normalized: 'vanguard group', sec_cik: '0000102909'})")
    fixtures = Path(__file__).parent.parent / "scraper" / "fixtures"
    exit_xml = {**sec_13dg_xml._parse_13dg_xml((fixtures / "13ga_vanguard_exit.xml").read_text()),
                "issuer_cik": NEWMARK, "issuer_name": "Newmark Group, Inc."}
    filer_index.return_value = [_index_entry(day="2021-02-10", name="VANGUARD GROUP INC", cik="0000102909",
                                             accession=VANGUARD_EXIT)]
    res, _ = _read_newmark(table, subs, persons=(), statement=exit_xml)
    assert res["older"]["exited"] == [] and _newmark_edges(it_db) == [("VANGUARD GROUP INC", "DEF 14A", None)]


def test_the_issuers_own_scrape_does_not_read_the_statements_again(it_db):
    from app.scraper import sec_client
    from app.scraper.table_pass import read_table_and_close
    _seed(it_db)
    subs = {"cik": "0002041610", "filings": {"recent": {"form": ["DEF 14A"], "filingDate": ["2026-03-12"],
                                   "accessionNumber": ["0001140361-26-000001"], "primaryDocument": ["def14a.htm"]}}}
    with patch.object(sec_client, "_get_text", return_value="<html></html>"), \
         patch("app.scraper.table_pass.write_statements_since") as since:
        res = read_table_and_close(ISSUER, "0002041610", subs, write=True, source_id=SID)
    since.assert_not_called()
    assert res["filing"]["date"] == "2026-03-12" and res["statements"] is None


def test_a_registered_funds_statements_are_not_read(it_db):
    """Its table is not written (it lists holders of record), so there is
    nothing the statements since could correct."""
    from app.scraper import sec_client
    from app.scraper.table_pass import read_table_and_close
    _seed(it_db)
    subs = {"cik": "0002041610", "filings": {"recent": {"form": ["DEF 14A", "N-CSR"], "filingDate": ["2026-03-12", "2026-02-01"],
                                                        "accessionNumber": ["0001140361-26-000001", "0002041610-26-000002"],
                                                        "primaryDocument": ["def14a.htm", "ncsr.htm"]}}}
    with patch.object(sec_client, "_get_text", return_value="<html></html>"), \
         patch("app.scraper.table_pass.write_statements_since") as since:
        res = read_table_and_close(ISSUER, "0002041610", subs, write=True, source_id=SID, statements_for="Skydance Corp")
    since.assert_not_called()
    assert res["written"]["fund"] is True


# ── A scrape that lost its 13D/G owners (findings item 156) ──────────────────

def _scrape(table, failed_sections, browse=None, exits=None):
    """The issuer's own SEC scrape written to the graph, its table given and
    its 13D/G owners read (`[]`: none filed) or lost to the network."""
    from app.scraper import runner_sec
    subs = {"cik": "2041610", "filings": {"recent": {"form": ["10-K", "10-K/A"]}}}
    data = {"name": "Skydance Corp", "cik": "0002041610", "ownership_filings": [], "executives": [],
            "holdings": [], "failed_sections": failed_sections, "ownership_exits": exits or []}
    with patch("app.scraper.sec_filer.fetch_filer_headquarters", return_value=None), \
         patch("app.scraper.sec_filer.fetch_filer_website", return_value=None), \
         patch("app.scraper.sec_filer.fetch_filer_sic", return_value=None), \
         patch("app.scraper.sec_insiders.fetch_departures", return_value=[]), \
         patch("app.scraper.sec_class_end.class_ends", return_value=[]), \
         patch("app.scraper.sec_client._submissions", return_value=subs), \
         patch("app.scraper.proxy_statement.latest_table_filing", return_value=FILING), \
         patch("app.scraper.sec_client._get_text", return_value="<html></html>"), \
         patch("app.scraper.sec_lookup._browse_index", side_effect=browse or (lambda query, form_type: [])), \
         patch("app.scraper.proxy_statement.read_holder_rows",
               return_value=[{"name": r["name"], "percents": [r["stake_pct"]]} for r in table["rows"]]), \
         patch("app.scraper.proxy_statement.read_holder_table", return_value=table), \
         patch("app.scraper.table_pass.statement_persons", return_value=[]):
        return runner_sec._write_sec_edgar("Skydance Corp", data, "US")


def test_a_scrape_that_lost_its_owners_writes_no_table_holder(it_db):
    # Morgan Stanley, rebuild 2026-11-24: the proxy names "BlackRock, Inc." (7 %),
    # whose 13G/A the scrape could not read — a read timeout on the owners' list.
    # Written from the table, it stood beside the 13G/A the retry read from
    # BlackRock Finance; SmartStop's three (rebuild 2026-11-25b) left their DEF 14A
    # claims behind an edge the statement had taken over.
    _seed(it_db)
    table = {"as_of": "2026-04-17", "rows": [_row("BlackRock, Inc.", 7.0, "Class B"),
                                             _row("Harbor Lights Entertainment, Inc.", 100.0, "Class A")]}
    out = _scrape(table, ["13D/G owners"])
    assert out["status"] == "partial" and out["failed_sections"] == ["13D/G owners"]
    assert _edges(it_db) == {}
    assert it_db.run_command("MATCH (c:Claim) WHERE c.kind = 'owns' RETURN count(c) AS n")[0]["n"] == 0
    # the retry reads the owners (none filed a statement here) and the table is applied
    assert _scrape(table, [])["status"] == "ok"
    edges = _edges(it_db)
    assert set(edges) == {BLK, HARBOR} and {e["ft"] for e in edges.values()} == {"10-K/A"}


def test_a_scrape_that_lost_another_section_applies_its_table(it_db):
    _seed(it_db)
    table = {"as_of": "2026-04-17", "rows": [_row("Harbor Lights Entertainment, Inc.", 100.0, "Class A")]}
    assert _scrape(table, ["insiders"])["status"] == "partial"
    assert set(_edges(it_db)) == {HARBOR}


def test_the_issuers_own_scrape_leaves_out_a_holder_whose_statement_reports_no_position(it_db):
    # Sirius XM, rebuild 2026-11-26b: the scrape read The Vanguard Group's 13G/A
    # exit of 2026-03 and closed its holding, then its DEF 14A of 2026-04-10 —
    # quoting an older 13G — wrote "VANGUARD GROUP INC 5.4 %" (findings item 159)
    _seed(it_db)
    table = {"as_of": "2026-04-02", "rows": [_row("BlackRock, Inc.", 5.4),
                                             _row("Harbor Lights Entertainment, Inc.", 100.0, "Class A")]}
    _scrape(table, [], exits=[("BLACKROCK INC", "2026-03-13")])
    assert set(_edges(it_db)) == {HARBOR}


def test_an_exit_years_before_the_table_does_not_stop_its_row(it_db):
    # Anson Funds on Genius Brands: its exit of 2021-02-10 is the newest statement
    # EDGAR's index lists, but the proxy of 2026 quotes its 13G of 2026-02-17
    _seed(it_db)
    table = {"as_of": "2026-04-02", "rows": [_row("BlackRock, Inc.", 9.9)]}
    _scrape(table, [], exits=[("BLACKROCK INC", "2021-02-10")])
    assert set(_edges(it_db)) == {BLK}


# ── A holder's name search lost to the network (findings item 155) ───────────

CANADA = ("0001317151", "4280661 Canada Inc.")


def _answers(table, lost_readings):
    """EDGAR's name index for the readings of ``table``: lost to a read
    timeout during the readings numbered in ``lost_readings``, the registrant
    otherwise. Returns (the table reader, the name index)."""
    import httpx
    from app.scraper import sec_client
    reading = {"n": 0}

    def read_table(html, filed=None):
        reading["n"] += 1
        return table

    def browse(query, form_type):
        if reading["n"] in lost_readings:
            sec_client._request_lost("https://www.sec.gov/cgi-bin/browse-edgar", {"company": query},
                                     httpx.ReadTimeout("stalled"), True)
            return None
        return [CANADA]
    return read_table, browse


def _pass_with_a_stall(table, lost_readings):
    from app.scraper.table_pass import close_absent_from_tables
    read_table, browse = _answers(table, lost_readings)
    subs = {"cik": "2041610", "filings": {"recent": {"form": ["10-K", "10-K/A"]}}}
    with patch("app.scraper.sec_client._submissions", return_value=subs), \
         patch("app.scraper.proxy_statement.latest_table_filing", return_value=FILING), \
         patch("app.scraper.sec_client._get_text", return_value="<html></html>"), \
         patch("app.scraper.sec_lookup._browse_index", side_effect=browse), \
         patch("app.scraper.proxy_statement.read_holder_rows",
               return_value=[{"name": r["name"], "percents": [r["stake_pct"]]} for r in table["rows"]]), \
         patch("app.scraper.proxy_statement.read_holder_table", side_effect=read_table), \
         patch("app.scraper.table_pass.statement_persons", return_value=[]):
        return close_absent_from_tables()


def _stalled_table(it_db):
    """Skydance with one holding the pass reads its table for (Harbor Lights,
    written from it) and a second holder EDGAR must be asked about."""
    _seed(it_db)
    table = {"as_of": "2026-02-20", "rows": [_row("Harbor Lights Entertainment, Inc.", 60.0, "Class A"),
                                             _row("4280661 Canada Inc.", 9.6, "Class A")]}
    with patch("app.scraper.sec_lookup._browse_index", return_value=[]), \
         patch("app.scraper.table_pass.statement_persons", return_value=[]):
        from app.scraper.table_pass import write_table_holders
        write_table_holders(ISSUER, FILING, {"as_of": "2026-02-20", "rows": table["rows"][:1]}, SID,
                            {"filings": {"recent": {"form": ["10-K", "10-K/A"]}}})
    assert set(_edges(it_db)) == {HARBOR}
    return table


def test_a_lost_name_search_is_not_an_unknown_name(it_db):
    # Wu-Wallace Family Trust on Figma, SailingStone on Compass Minerals (rebuild
    # 2026-11-24): the search timed out, the holder was counted with the names
    # EDGAR does not know, and nothing said a holder had not been looked up
    from app.scraper import sec_client
    from app.scraper.table_pass import write_table_holders
    _seed(it_db)
    table = {"as_of": None, "rows": [_row("4280661 Canada Inc.", 9.6, "Class A"),
                                     _row("Nobody Knows Holdings LLC", 8.0, "Class A")]}
    _, lost_once = _answers(table, {0})

    def browse(query, form_type):
        return lost_once(query, form_type) if "4280661" in query else []
    with patch("app.scraper.sec_lookup._browse_index", side_effect=browse), \
         patch("app.scraper.table_pass.statement_persons", return_value=[]), \
         sec_client.collect_lost_requests() as scrape_lost:
        out = write_table_holders(ISSUER, FILING, table, SID, {"filings": {"recent": {"form": ["10-K"]}}})
    assert (out["lost"], out["unresolved"], out["written"]) == (1, 1, 0)
    assert scrape_lost and all("browse-edgar" in url for url in scrape_lost)   # the scrape's own count keeps them


def test_the_pass_reads_a_table_again_whose_holder_was_not_looked_up(it_db):
    table = _stalled_table(it_db)
    res = _pass_with_a_stall(table, lost_readings={1})
    node = it_db.run_command("MATCH (e:Entity {sec_cik: '0001317151'}) RETURN e.id AS id")
    assert len(node) == 1 and set(_edges(it_db)) == {HARBOR, node[0]["id"]}
    assert (res["written"], res["lost"]) == (2, 0)                # Harbor Lights once, the Canadian holder once
    assert res["lines"][-1] == ("Skydance Corp: 1 holder(s) of its 10-K/A of 2026-04-24 not looked up — the name "
                                "search was lost to the network; read again: 1 written, none lost")


def test_a_holder_still_not_looked_up_is_counted_and_said(it_db):
    table = _stalled_table(it_db)
    res = _pass_with_a_stall(table, lost_readings={1, 2})
    assert set(_edges(it_db)) == {HARBOR}
    assert (res["written"], res["lost"]) == (1, 1)
    assert res["lines"][-1].endswith("read again: 0 written, 1 STILL NOT LOOKED UP")


def test_a_table_read_without_a_loss_is_read_once(it_db):
    table = _stalled_table(it_db)
    read_table, _ = _answers(table, set())
    res = _pass_with_a_stall(table, lost_readings=set())
    assert (res["written"], res["lost"]) == (2, 0) and not any("not looked up" in line for line in res["lines"])


def test_the_issuers_own_scrape_is_partial_when_its_table_lost_a_holder(it_db):
    _seed(it_db)
    table = {"as_of": "2026-04-17", "rows": [_row("4280661 Canada Inc.", 9.6, "Class A")]}
    _, browse = _answers(table, {0})
    out = _scrape(table, [], browse=browse)
    assert out["status"] == "partial" and out["failed_sections"] == ["ownership table"]
    assert _edges(it_db) == {}


# ── A table holder's older statement (findings item 157) ─────────────────────

NEWMARK = "0001690680"
CANTOR_13D = "0001024896-25-000010"


def _newmark(it_db):
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    it_db.run_command("CREATE (:Entity {id: 'sec:0001690680', name: 'Newmark Group Inc', type: 'company', "
                      f"name_normalized: 'newmark group', sec_cik: '{NEWMARK}'}})")
    # the three holders stand in the graph already (another company's scrape wrote them)
    from app.scraper.mapper import normalize_entity_name
    for eid, name, cik in ((BLK, "BlackRock, Inc.", None), ("sec:0001024896", "Cantor Fitzgerald, L.P.", "0001024896"),
                           ("sec:0001097856", "CF Group Management, Inc.", "0001097856")):
        it_db.run_command("CREATE (:Entity {id: $id, name: $n, type: 'company', name_normalized: $k, sec_cik: $c})",
                          {"id": eid, "n": name, "k": normalize_entity_name(name), "c": cik})
    table = {"as_of": "2026-03-20", "rows": [_row("Cantor Fitzgerald, L.P.", 99.1, "Class B"),
                                             _row("CF Group Management, Inc.", 100.0, "Class B"),
                                             _row("BlackRock, Inc.", 6.6, "Class A")]}
    subs = {"cik": NEWMARK, "filings": {"recent": {
        "form": ["DEF 14A", "10-K"], "filingDate": ["2026-04-10", "2026-02-20"],
        "accessionNumber": ["0001690680-26-000020", "0001690680-26-000005"], "fileNumber": ["001-38329", "001-38329"],
        "primaryDocument": ["def14a.htm", "10k.htm"]}}}
    return table, subs


def _cantor_statement():
    """Cantor's 13D/A as its XML reads: three reporting persons, the filer first."""
    def person(name, cik, code):
        return {"name": name, "cik": cik, "percent": 19.9, "aggregate": 4.0e7, "sole_voting": 0.0,
                "shared_voting": 4.0e7, "sole_dispositive": 0.0, "shared_dispositive": 4.0e7, "type_code": code}

    return {"schedule": "13D", "issuer_cik": NEWMARK, "issuer_name": "Newmark Group, Inc.", "issuer_cusip": "65158N102",
            "class_title": "Class A Common Stock, par value $0.01 per share", "event_date": "2025-10-01",
            "final_report": None, "filer_cik": "0001024896", "comment_text": "", "raw_text": "",
            "persons": [person("Cantor Fitzgerald, L.P.", "0001024896", "PN"),
                        person("CF Group Management, Inc.", "0001097856", "CO"),
                        person("Brandon G. Lutnick", None, "IN")]}


def _index_entry(day="2025-10-06", name="CANTOR FITZGERALD, L. P.", cik="0001024896", accession=CANTOR_13D,
                 form="SCHEDULE 13D/A"):
    from app.scraper import sec_client
    return {"cik": cik, "name": name, "file_date": day, "form_type": form, "accession": accession,
            "index_url": sec_client._filing_index_url(NEWMARK, accession)}


def _read_newmark(table, subs, persons=("CF Group Management, Inc.", "Brandon G. Lutnick"), statements_for="Newmark Group Inc",
                  statement=None, statements=None):
    from app.scraper import sec_13dg_xml, sec_client, sec_filer, sec_lookup
    from app.scraper.table_pass import read_table_and_close
    opened = []

    def xml(cik, accession):
        opened.append(accession)
        return (statements or {}).get(accession) or statement or _cantor_statement()
    with patch.object(sec_client, "_submissions", return_value=subs), \
         patch.object(sec_client, "_get_text", return_value="<html></html>"), \
         patch.object(sec_13dg_xml, "_fetch_13dg_xml", side_effect=xml), \
         patch.object(sec_filer, "fetch_former_names", return_value=[]), \
         patch.object(sec_filer, "fetch_filer_name", return_value="CANTOR FITZGERALD, L. P."), \
         patch.object(sec_filer, "fetch_filer_sic", return_value=None), \
         patch.object(sec_lookup, "_browse_index", return_value=[]), \
         patch("app.scraper.proxy_statement.read_holder_table", return_value=table), \
         patch("app.scraper.proxy_statement.read_holder_rows", return_value=[]), \
         patch("app.scraper.table_pass.statement_persons", return_value=list(persons)):
        res = read_table_and_close("sec:0001690680", NEWMARK, write=True, source_id=SID, statements_for=statements_for)
    return res, opened


def _newmark_edges(it_db):
    return sorted((r["n"], r["ft"], r["cls"]) for r in it_db.run_command(
        "MATCH (a)-[r:OWNS]->(b:Entity {id: 'sec:0001690680'}) WHERE r.until IS NULL "
        "RETURN coalesce(a.name, a.full_name) AS n, r.filing_type AS ft, r.share_class AS cls"))


def test_a_table_holder_is_written_from_its_own_older_statement(it_db, filer_index):
    """Newmark, never scraped itself: its proxy names Cantor Fitzgerald, L.P.
    (99.1 % of Class B) and CF Group Management (100 %). Cantor's 13D/A of
    2025-10-06 — older than the proxy, so 'the statements since the table' never
    read it — names CF Group Management as its co-filer. The two table rows were
    written side by side, 199 % of the class."""
    table, subs = _newmark(it_db)
    filer_index.return_value = [_index_entry(),
                                _index_entry(day="2024-02-13", name="VANGUARD GROUP INC", cik="0000102909",
                                             accession="0000102909-24-000077", form="SC 13G/A")]
    res, opened = _read_newmark(table, subs)
    assert opened == [CANTOR_13D]                # the holder the table names — not Vanguard's 13G/A of two years before
    assert res["older"] == {"written": 1, "asked": True, "lost": False, "exited": []}
    edges = _newmark_edges(it_db)
    assert ("BlackRock, Inc.", "DEF 14A", "Class A") in edges  # no statement of its own: from the table, as before
    assert not [e for e in edges if e[1] == "DEF 14A" and e[0] != "BlackRock, Inc."], edges
    assert [e[1] for e in edges if e[0] != "BlackRock, Inc."] == ["13D/A"]
    assert (res["written"]["written"], res["written"]["covered"]) == (1, 2)


def test_without_the_statement_the_rows_are_written_from_the_table(it_db, filer_index):
    # the index knows no statement of these holders: the table is all there is (item 86)
    table, subs = _newmark(it_db)
    res, opened = _read_newmark(table, subs, persons=())
    assert opened == [] and res["older"] == {"written": 0, "asked": True, "lost": False, "exited": []}
    assert _newmark_edges(it_db) == [("BlackRock, Inc.", "DEF 14A", "Class A"), ("CF Group Management, Inc.", "DEF 14A", "Class B"),
                                     ("Cantor Fitzgerald, L.P.", "DEF 14A", "Class B")]


def test_a_statement_filed_after_the_table_is_not_read_here(it_db, filer_index):
    # that one is `write_statements_since`'s (findings item 116)
    table, subs = _newmark(it_db)
    filer_index.return_value = [_index_entry(day="2026-06-01")]
    _, opened = _read_newmark(table, subs, persons=())
    assert opened == []


def test_an_older_13g_of_a_filer_of_another_name_is_not_read(it_db, filer_index):
    table, subs = _newmark(it_db)
    filer_index.return_value = [_index_entry(day="2024-02-13", name="CANTOR FITZGERALD SECURITIES", cik="0000017018",
                                             form="SC 13G/A")]
    _, opened = _read_newmark(table, subs, persons=())
    assert opened == []


OTHER_13D = "0000017018-26-000003"


def _joint_statement():
    """A joint 13D/A EDGAR's index lists under ONE of its reporting persons —
    the Dolby family's, under "Dolby Dagmar" (findings item 296): Cantor's
    block, filed here by its securities arm."""
    st = _cantor_statement()
    filer = {**st["persons"][0], "name": "Cantor Fitzgerald Securities", "cik": "0000017018", "type_code": "BD"}
    return {**st, "filer_cik": "0000017018", "persons": [filer, *st["persons"]]}


def test_a_statement_of_the_year_before_the_table_is_written_under_whatever_name_the_index_has(it_db, filer_index):
    """Findings item 296: the index names the filer, the table the holder — a
    co-filer on the cover. The statement was read only when filed AFTER the
    table; a new proxy then dropped the family's group from the graph."""
    table, subs = _newmark(it_db)
    filer_index.return_value = [_index_entry(name="CANTOR FITZGERALD SECURITIES", cik="0000017018", accession=OTHER_13D)]
    res, opened = _read_newmark(table, subs, statement=_joint_statement())
    assert opened == [OTHER_13D] and res["older"]["written"] == 1
    edges = _newmark_edges(it_db)
    assert [e[1] for e in edges if e[0] != "BlackRock, Inc."] == ["13D/A"], edges      # the group, no table row beside it
    assert it_db.run_command("MATCH (g:VotingGroup)-[r:OWNS]->(:Entity {id: 'sec:0001690680'}) RETURN count(r) AS c")[0]["c"] == 1


def test_an_older_13d_is_written_when_its_cover_names_a_row_no_statement_covers(it_db, filer_index):
    table, subs = _newmark(it_db)
    filer_index.return_value = [_index_entry(day="2023-05-02", name="CANTOR FITZGERALD SECURITIES", cik="0000017018",
                                             accession=OTHER_13D)]
    res, opened = _read_newmark(table, subs, statement=_joint_statement())
    assert opened == [OTHER_13D] and res["older"]["written"] == 1
    assert [e[1] for e in _newmark_edges(it_db) if e[0] != "BlackRock, Inc."] == ["13D/A"]


def test_an_older_13d_whose_cover_names_no_row_is_read_and_not_written(it_db, filer_index):
    table, subs = _newmark(it_db)
    table["rows"] = [_row("Harbor Lights Entertainment, Inc.", 82.6, "Class B")]
    filer_index.return_value = [_index_entry(day="2023-05-02", name="CANTOR FITZGERALD SECURITIES", cik="0000017018",
                                             accession=OTHER_13D)]
    res, opened = _read_newmark(table, subs, statement=_joint_statement(), persons=())
    assert opened == [OTHER_13D] and res["older"]["written"] == 0
    assert _newmark_edges(it_db) == []


def test_with_every_row_covered_the_index_is_asked_for_the_year_before_only(it_db, filer_index):
    from app.scraper.sec_writer import _upsert_owns_sec
    table, subs = _newmark(it_db)
    table["rows"] = [_row("BlackRock, Inc.", 6.6, "Class A")]
    _upsert_owns_sec(BLK, "sec:0001690680", SID, ownership_type="minority", file_date="2026-02-01", stake_percent=6.6,
                     filing_type="13G/A", source_url="https://www.sec.gov/blk-index.htm")
    filer_index.return_value = [_index_entry(day="2023-05-02", name="CANTOR FITZGERALD SECURITIES", cik="0000017018",
                                             accession=OTHER_13D)]
    res, opened = _read_newmark(table, subs, persons=())
    filer_index.assert_called_once()
    assert opened == []                                    # no row waits for a statement: the 13D of 2023 is not read
    assert res["older"] == {"written": 0, "asked": True, "lost": False, "exited": []}


def test_the_issuers_own_scrape_does_not_ask_the_index(it_db, filer_index):
    table, subs = _newmark(it_db)
    res, _ = _read_newmark(table, subs, persons=(), statements_for=None)
    filer_index.assert_not_called()
    assert res["older"] is None


def test_an_index_that_did_not_answer_holds_the_table_rows_back(it_db, filer_index):
    # "in no 13D/G" cannot be said when nobody could ask (items 155, 157): the rows
    # are counted lost, so the pass reads the table again at its end
    table, subs = _newmark(it_db)
    filer_index.return_value = None
    res, _ = _read_newmark(table, subs, persons=())
    assert res["older"] == {"written": 0, "asked": True, "lost": True, "exited": []}
    assert (res["written"]["written"], res["written"]["lost"]) == (0, 3)
    assert _newmark_edges(it_db) == []


def _newmark_pass(it_db):
    """The whole-graph pass over a graph in which somebody's open 13G brings
    Newmark in; its table names Cantor and CF Group Management."""
    from app.scraper import sec_13dg_xml, sec_client, sec_filer, sec_lookup
    from app.scraper.sec_writer import _upsert_owns_sec
    from app.scraper.table_pass import close_absent_from_tables
    table, subs = _newmark(it_db)
    table["rows"] = table["rows"][:2]
    it_db.run_command("CREATE (:Entity {id: 'lei:vg', name: 'VANGUARD GROUP INC', type: 'company', "
                      "name_normalized: 'vanguard group', sec_cik: '0000102909'})")
    _upsert_owns_sec("lei:vg", "sec:0001690680", SID, ownership_type="minority", file_date="2026-02-10",
                     stake_percent=10.0, filing_type="13G/A", source_url="https://www.sec.gov/vg-index.htm")
    with patch.object(sec_client, "_submissions", return_value=subs), \
         patch.object(sec_client, "_get_text", return_value="<html></html>"), \
         patch.object(sec_13dg_xml, "_fetch_13dg_xml", return_value=_cantor_statement()), \
         patch.object(sec_filer, "fetch_former_names", return_value=[]), \
         patch.object(sec_filer, "fetch_filer_name", return_value="CANTOR FITZGERALD, L. P."), \
         patch.object(sec_filer, "fetch_filer_sic", return_value=None), \
         patch.object(sec_lookup, "_browse_index", return_value=[]), \
         patch("app.scraper.proxy_statement.read_holder_table", return_value=table), \
         patch("app.scraper.proxy_statement.read_holder_rows",
               return_value=[{"name": r["name"], "percents": [r["stake_pct"]]} for r in table["rows"]] +
                            [{"name": "The Vanguard Group", "percents": [10.0]}]), \
         patch("app.scraper.table_pass.statement_persons", return_value=["CF Group Management, Inc."]):
        res = close_absent_from_tables()
    edges = _newmark_edges(it_db)
    assert sorted(e[1] for e in edges) == ["13D/A", "13G/A"] and not [e for e in edges if e[1] == "DEF 14A"]
    return res


def test_the_pass_counts_and_says_the_older_statements_it_wrote(it_db, filer_index):
    filer_index.return_value = [_index_entry()]
    res = _newmark_pass(it_db)
    assert (res["older"], res["lost"], res["written"], res["statements"]) == (1, 0, 0, 0)
    assert res["lines"] == ["Newmark Group Inc: 1 statement holders written — their newest 13D/G, filed before its "
                            "DEF 14A of 2026-04-10"]


def test_the_pass_reads_the_table_again_when_the_index_answers_later(it_db, filer_index):
    # the index is lost at the first reading and the rows are held back; read
    # again at the end of the pass, Cantor's statement is written
    filer_index.side_effect = [None, [_index_entry()]]
    res = _newmark_pass(it_db)
    assert filer_index.call_count == 2
    assert (res["older"], res["lost"], res["written"]) == (1, 0, 0)
    assert res["lines"][-1].endswith("read again: 0 written, none lost; 1 statement holders written")


def test_a_holder_whose_newest_statement_before_the_table_is_an_exit_is_not_written(it_db, filer_index):
    """Findings item 159: The Vanguard Group's 13G/A of 2026-03-26 reports 0 %
    (its holdings went to Vanguard Capital Management and Vanguard Portfolio
    Management); Lexeo's proxy of 2026-04-15 still lists it at 5 %, "based on …
    a Schedule 13G filed … on January 30, 2026". The exit is filed before the
    table, so 'the statements since' never read it, and the older-statements
    pass read it and dropped it: the row was written from the table — 24
    tables in the rebuild of 2026-11-26b."""
    from pathlib import Path
    from app.scraper import sec_13dg_xml
    table, subs = _newmark(it_db)
    table["as_of"] = "2026-03-31"
    table["rows"] = [_row("The Vanguard Group", 5.0), _row("BlackRock, Inc.", 6.6, "Class A")]
    it_db.run_command("CREATE (:Entity {id: 'lei:vg', name: 'VANGUARD GROUP INC', type: 'company', "
                      "name_normalized: 'vanguard group', sec_cik: '0000102909'})")
    fixtures = Path(__file__).parent.parent / "scraper" / "fixtures"
    exit_xml = {**sec_13dg_xml._parse_13dg_xml((fixtures / "13ga_vanguard_exit.xml").read_text()),
                "issuer_cik": NEWMARK, "issuer_name": "Newmark Group, Inc."}    # the real one is on GCI Liberty
    filer_index.return_value = [_index_entry(day="2026-03-26", name="VANGUARD GROUP INC", cik="0000102909",
                                             accession=VANGUARD_EXIT)]
    res, opened = _read_newmark(table, subs, persons=(), statement=exit_xml)
    assert opened == [VANGUARD_EXIT]
    assert res["older"]["written"] == 0 and "The Vanguard Group" in res["older"]["exited"]
    assert _newmark_edges(it_db) == [("BlackRock, Inc.", "DEF 14A", "Class A")]
    assert (res["written"]["written"], res["written"]["exited"]) == (1, 1)


OLD_BLK, NEW_BLK = "sec:0001364742", "sec:0002012383"


def _blackrock_statement(filer_cik, name, pct, day):
    person = {"name": name, "cik": filer_cik, "percent": pct, "aggregate": 1.0e7, "sole_voting": 1.0e7,
              "shared_voting": 0.0, "sole_dispositive": 1.0e7, "shared_dispositive": 0.0, "type_code": "HC"}
    return {"schedule": "13G", "issuer_cik": NEWMARK, "issuer_name": "Newmark Group, Inc.", "issuer_cusip": "65158N102",
            "class_title": "Class A Common Stock", "event_date": day, "final_report": None, "filer_cik": filer_cik,
            "comment_text": "", "raw_text": "", "persons": [person]}


def test_the_table_pass_ends_a_subsidiarys_statement_its_parent_replaced(it_db, filer_index):
    """The rebuild of 2026-12-04b: EDGAR's index of an issuer's 13D/G filers
    still lists the old BlackRock (CIK 1364742) under its old name "BlackRock
    Inc.", which matches the table's "BlackRock, Inc." as well as the new parent
    (CIK 2012383) does — so the pass wrote both statements, after the finishing
    step of the parent rule had run, and BlackRock counted twice at 146
    companies (findings item 211). The pass runs the parent rule itself now."""
    from app.scraper.mapper import normalize_entity_name
    from app.scraper.sec_writer import REPORTED_BY_PARENT, _upsert_owns_sec
    table, subs = _newmark(it_db)
    it_db.run_command("MATCH (e:Entity {id: $id}) DETACH DELETE e", {"id": BLK})
    for eid, name in ((NEW_BLK, "BlackRock, Inc."), (OLD_BLK, "BlackRock Finance, Inc.")):
        it_db.run_command("CREATE (:Entity {id: $id, name: $n, type: 'company', name_normalized: $k, sec_cik: $c})",
                          {"id": eid, "n": name, "k": normalize_entity_name(name), "c": eid[4:]})
    # the new parent's Exhibit 21 lists the old one
    _upsert_owns_sec(NEW_BLK, OLD_BLK, SID, ownership_type="controlling", file_date="2026-02-25",
                     stake_percent=None, filing_type="EX-21", filing_dates_the_stake=False,
                     source_url="https://www.sec.gov/blk-ex21_1.htm")
    table["rows"] = [_row("BlackRock, Inc.", 6.6, "Class A")]
    old_acc, new_acc = "0001364742-24-000101", "0002012383-26-000202"
    filer_index.return_value = [_index_entry(day="2024-02-01", name="BlackRock Inc.", cik="0001364742", accession=old_acc),
                                _index_entry(day="2026-02-01", name="BlackRock, Inc.", cik="0002012383", accession=new_acc)]
    by_accession = {old_acc: _blackrock_statement("0001364742", "BlackRock Inc.", 7.1, "2023-12-31"),
                    new_acc: _blackrock_statement("0002012383", "BlackRock, Inc.", 6.6, "2025-12-31")}
    res, opened = _read_newmark(table, subs, persons=(), statements=by_accession)
    assert sorted(opened) == [old_acc, new_acc]
    edges = {r["a"]: r for r in it_db.run_command(
        "MATCH (a:Entity)-[r:OWNS]->(b:Entity {id: 'sec:0001690680'}) "
        "RETURN a.id AS a, r.until AS until, r.until_reason AS why, r.filing_type AS ft")}
    assert res["older"]["written"] == 2, res["older"]
    assert edges[OLD_BLK]["until"] and edges[OLD_BLK]["why"] == REPORTED_BY_PARENT, edges
    assert edges[NEW_BLK]["until"] is None, edges
    assert res["by_parent"] == 1


#: what EDGAR says of the old BlackRock's names
BLACKROCKS = ["BlackRock Inc.|2024-09-26", "BlackRock, Inc.|2006-10-05", "New BlackRock, Inc.|2006-09-29"]


def _old_blackrock_stands_there(it_db, former=BLACKROCKS, link="controlling", filed="2024-01-31", ended=None):
    """Newmark with the statement the old BlackRock made in January 2024 under
    the name its parent bears today, and a proxy of 2026 that names
    "BlackRock, Inc." with 6.6 %."""
    from app.scraper.mapper import normalize_entity_name
    from app.scraper.sec_writer import _upsert_owns_sec
    table, subs = _newmark(it_db)
    it_db.run_command("MATCH (e:Entity {id: $id}) DETACH DELETE e", {"id": BLK})
    for eid, name, names in ((NEW_BLK, "BlackRock, Inc.", ["BlackRock Funding, Inc. /DE|2024-10-01"]),
                             (OLD_BLK, "BlackRock Finance, Inc.", former)):
        it_db.run_command("CREATE (:Entity {id: $id, name: $n, type: 'company', name_normalized: $k, sec_cik: $c, "
                          "former_names: $f})", {"id": eid, "n": name, "k": normalize_entity_name(name), "c": eid[4:], "f": names})
    if link:
        _upsert_owns_sec(NEW_BLK, OLD_BLK, SID, ownership_type=link, file_date="2026-02-25", stake_percent=None, until=ended,
                         filing_type="EX-21", filing_dates_the_stake=False, source_url="https://www.sec.gov/blk-ex21_1.htm")
    _upsert_owns_sec(OLD_BLK, "sec:0001690680", SID, ownership_type="minority", file_date=filed, stake_percent=7.1,
                     filing_type="13G/A", source_url="https://www.sec.gov/old-blk-index.htm")
    table["rows"] = [_row("BlackRock, Inc.", 6.6, "Class A")]
    return table, subs


def _blackrocks_on_newmark(it_db):
    return {r["a"]: (r["pct"], r["ft"], str(r["since"])[:10], str(r["until"])[:10] if r["until"] else None, r["why"])
            for r in it_db.run_command(
                "MATCH (a:Entity)-[r:OWNS]->(b:Entity {id: 'sec:0001690680'}) RETURN a.id AS a, r.stake_percent AS pct, "
                "r.filing_type AS ft, r.since AS since, r.until AS until, r.until_reason AS why")}


def test_a_row_is_the_parents_though_its_old_filer_reported_under_that_name(it_db):
    """Findings item 469: the BlackRock, Inc. of today never filed on 91 companies
    whose proxies name it, and the old BlackRock's 13G of January 2024 — "BlackRock
    Inc." on its cover then, BlackRock Finance, Inc. today, a subsidiary — covered
    the row: 14.6 % of Bancorp stood there, on the wrong company, where the
    table says 18.7. A stranger of the same name makes the row no riddle: the
    link names the parent."""
    table, subs = _old_blackrock_stands_there(it_db)
    it_db.run_command("CREATE (:Entity {id: 'lei:stranger', name: 'BLACKROCK LIMITED', type: 'company', "
                      "name_normalized: 'blackrock'})")
    for _ in range(2):                                    # the pass run again changes nothing
        res, opened = _read_newmark(table, subs, persons=("BlackRock Inc.",))
        assert opened == []
        assert (res["written"]["written"], res["written"]["taken_over"], res["written"]["covered"]) == (1, 1, 0)
        assert _blackrocks_on_newmark(it_db) == {
            NEW_BLK: (6.6, "DEF 14A", "2026-03-20", None, None),
            OLD_BLK: (7.1, "13G/A", "2024-01-31", "2026-03-20", "reported_by_parent")}
    assert it_db.run_command("MATCH (:Entity)-[r:OWNS]->(:Entity {id: 'sec:0001690680'}) RETURN count(r) AS n")[0]["n"] == 2


def _another_subsidiary(it_db):
    # BlackRock Portfolio Management LLC files for itself: the row is its group's
    from app.scraper.sec_writer import _upsert_owns_sec
    it_db.run_command("CREATE (:Entity {id: 'sec:bpm', name: 'BlackRock Portfolio Management LLC', type: 'company', "
                      "name_normalized: 'blackrock portfolio management', sec_cik: '0002022222'})")
    _upsert_owns_sec(NEW_BLK, "sec:bpm", SID, ownership_type="controlling", file_date="2026-02-25", stake_percent=None,
                     filing_type="EX-21", filing_dates_the_stake=False, source_url="https://www.sec.gov/blk-ex21_1.htm")
    _upsert_owns_sec("sec:bpm", "sec:0001690680", SID, ownership_type="minority", file_date="2026-05-06",
                     stake_percent=6.2, filing_type="13G", source_url="https://www.sec.gov/bpm-index.htm")


@pytest.mark.parametrize("case, how, also", [
    ("the name was never the holder's (T. Rowe Price Associates, of T. Rowe Price Group)", {"former": []}, None),
    ("the holder filed under its new name since", {"filed": "2025-02-05"}, None),
    ("nobody lists the holder as the parent's subsidiary", {"link": None}, None),
    ("a minority stake makes no group", {"link": "minority"}, None),
    ("the holder is the parent's no longer", {"ended": "2025-06-30"}, None),
    ("another company of the group is named, not the parent", {}, "BlackRock Fund Advisors"),
    ("another subsidiary's own statement speaks for the row", {}, _another_subsidiary)])
def test_a_statement_that_still_answers_for_the_row(it_db, case, how, also):
    table, subs = _old_blackrock_stands_there(it_db, **how)
    if callable(also):
        also(it_db)
    elif also:
        table["rows"] = [_row(also, 6.6, "Class A")]
    res, _ = _read_newmark(table, subs, persons=("BlackRock Inc.",))
    assert (res["written"]["written"], res["written"]["taken_over"], res["written"]["covered"]) == (0, 0, 1), case
    edges = _blackrocks_on_newmark(it_db)
    assert NEW_BLK not in edges and edges[OLD_BLK][3:] == (None, None), case


def _the_new_blackrock_filed(filer_index, day):
    accession = "0002012383-25-000202"
    filer_index.return_value = [_index_entry(day=day, name="BlackRock, Inc.", cik="0002012383", accession=accession,
                                             form="SCHEDULE 13G")]
    return accession, _blackrock_statement("0002012383", "BlackRock, Inc.", 6.9, "2024-12-31")


@pytest.mark.parametrize("former, asked", [(BLACKROCKS, True), ([], False)])
def test_the_parents_own_statement_is_looked_for_however_old(it_db, filer_index, former, asked):
    """The table's row does not make the new BlackRock's 13G of January 2025 —
    older than the year before the table — superfluous: it is the parent's own
    word, and the index names it. Where the held statement answers for the row,
    a statement that old is not read (findings item 296)."""
    table, subs = _old_blackrock_stands_there(it_db, former=former)
    accession, statement = _the_new_blackrock_filed(filer_index, "2025-01-15")
    res, opened = _read_newmark(table, subs, persons=("BlackRock Inc.",), statement=statement)
    edges = _blackrocks_on_newmark(it_db)
    if not asked:
        assert opened == [] and set(edges) == {OLD_BLK} and edges[OLD_BLK][3] is None
        return
    assert opened == [accession] and res["by_parent"] == 1
    assert (edges[NEW_BLK][:2], edges[NEW_BLK][3]) == ((6.9, "13G"), None)
    assert edges[OLD_BLK][3:] == ("2024-12-31", "reported_by_parent")
    assert (res["written"]["written"], res["written"]["covered"]) == (0, 1)       # the row is that statement's


@pytest.mark.parametrize("day, held, read", [
    ("2026-02-05", False, 1),       # of the year before the table: read once, not twice
    ("2026-06-01", False, 0),       # filed since the table: `write_statements_since`'s
    ("2025-01-15", True, 0)])       # the graph holds it
def test_the_parents_statement_is_read_once_at_most(it_db, filer_index, day, held, read):
    from app.scraper.sec_writer import _upsert_owns_sec
    table, subs = _old_blackrock_stands_there(it_db)
    accession, statement = _the_new_blackrock_filed(filer_index, day)
    if held:
        _upsert_owns_sec(NEW_BLK, "sec:0001690680", SID, ownership_type="minority", file_date=day, stake_percent=6.9,
                         filing_type="13G", source_url="https://www.sec.gov/new-blk-index.htm")
    _, opened = _read_newmark(table, subs, persons=("BlackRock Inc.",), statement=statement)
    assert opened == [accession] * read


TRUST = "sec:0000913414"


@pytest.fixture
def both_speak(monkeypatch):
    """A day on which a statement of January 2007 speaks for today still, as one of
    2012 does: what answers for a row here is its name, not its age (item 481)."""
    monkeypatch.setattr("app.scraper.sec_writer.today", lambda: "2008-01-01")


def _the_trust_filed(it_db, filed, group=False):
    """Newmark with a statement of BlackRock Institutional Trust Company, which
    was Barclays Global Investors until December 2009, alone or as a party of a
    13D group, and a proxy of 2026 that names "BlackRock, Inc." with 6.6 %."""
    from app.scraper.mapper import normalize_entity_name
    from app.scraper.sec_writer import _upsert_group_membership, _upsert_owns_sec
    table, subs = _newmark(it_db)
    name = "BlackRock Institutional Trust Company, N.A."
    it_db.run_command("CREATE (:Entity {id: $id, name: $n, type: 'company', name_normalized: $k, sec_cik: '0000913414', aliases: $a, "
                      "former_names: $f})", {"id": TRUST, "n": name, "k": normalize_entity_name(name),
                                             "a": ["BARCLAYS GLOBAL INVESTORS NA /CA/"],
                                             "f": ["BARCLAYS GLOBAL INVESTORS NA /CA/|2009-12-10"]})
    stake = {"stake_percent": 2.76, "filing_type": "13G/A"}
    if group:
        it_db.run_command("CREATE (:VotingGroup {id: 'g-trust', name: 'Voting group · 2 parties', type: 'voting_group'})")
        _upsert_group_membership(TRUST, "g-trust", "Entity", SID, filed)
        stake = {"stake_percent": None, "bloc_percent": 5.76, "filing_type": "13D", "owner_label": "VotingGroup"}
    _upsert_owns_sec("g-trust" if group else TRUST, "sec:0001690680", SID, ownership_type="minority", file_date=filed,
                     source_url="https://www.sec.gov/trust-index.htm", **stake)
    table["rows"] = [_row("BlackRock, Inc.", 6.6, "Class A")]
    return table, subs


@pytest.mark.parametrize("group", [False, True])
@pytest.mark.parametrize("filed, answers", [("2007-01-18", False), ("2012-02-13", True)])
def test_a_name_the_filer_took_later_answers_for_no_row(it_db, both_speak, filed, answers, group):
    """Findings item 479: Apple's proxy of 2026 names BlackRock, Inc. with 7.1 %,
    and nobody stood there: the 13G/A Barclays Global Investors filed in 2007
    answered for the row, by the name its filer has borne since BlackRock bought
    it. Filed under that name, or by a group it is a party of, it does."""
    table, subs = _the_trust_filed(it_db, filed, group)
    res, _ = _read_newmark(table, subs, persons=("BARCLAYS GLOBAL INVESTORS, NA.",))
    assert (res["written"]["written"], res["written"]["covered"]) == ((0, 1) if answers else (1, 0))
    assert (_blackrocks_on_newmark(it_db).get(BLK) or (None,))[0] == (None if answers else 6.6)


@pytest.mark.parametrize("group", [False, True])
@pytest.mark.parametrize("filed, asked", [("2007-01-18", True), ("2012-02-13", False)])
def test_a_row_it_does_not_answer_for_is_looked_up(it_db, filer_index, filed, asked, group):
    # the rule for the older statements is the writer's: BlackRock's own 13G, however old
    table, subs = _the_trust_filed(it_db, filed, group)
    accession, statement = _the_new_blackrock_filed(filer_index, "2025-01-15")
    _, opened = _read_newmark(table, subs, persons=("BARCLAYS GLOBAL INVESTORS, NA.",), statement=statement)
    assert opened == [accession] * asked


def test_a_row_of_the_whole_later_name_is_the_holders(it_db, both_speak):
    # … and the figure the table states for it reaches the holding
    table, subs = _the_trust_filed(it_db, "2007-01-18")
    from app.scraper.table_pass import write_table_holders
    table["rows"] = [_row("BlackRock Institutional Trust Company, N.A.", 6.6, "Class A")]
    holders: dict = {}
    with patch("app.scraper.table_pass.statement_persons", return_value=[]):
        out = write_table_holders("sec:0001690680", {"form": "DEF 14A", "date": "2026-04-10", "url": "https://www.sec.gov/def14a.htm"},
                                  table, SID, subs, holders=holders)
    assert (out["written"], out["covered"]) == (0, 1) and holders == {"BlackRock Institutional Trust Company, N.A.": TRUST}


def test_a_former_name_gleif_alone_knows_answers_for_no_row(it_db):
    """GLEIF says of Wells Fargo that it was the Norwest Corporation, and not
    until when. Norwest Venture Partners is a holder of its own."""
    table, subs = _the_trust_filed(it_db, "2012-02-13")
    it_db.run_command("MATCH (e:Entity {id: $id}) SET e.gleif_former_names = ['Norwest Corporation|']", {"id": TRUST})
    it_db.run_command("CREATE (:Entity {id: 'sec:norwest', name: 'Norwest Venture Partners XVII, LP', type: 'company', "
                      "name_normalized: 'norwest venture partners xvii', sec_cik: '0001952222'})")
    table["rows"] = [_row("Norwest Venture Partners XVII, LP", 6.6, "Class A")]
    res, _ = _read_newmark(table, subs, persons=("BlackRock Institutional Trust Company, N.A.",))
    assert res["written"]["written"] == 1 and _blackrocks_on_newmark(it_db)["sec:norwest"][0] == 6.6


@pytest.mark.parametrize("shared", [False, True])
def test_the_votes_of_a_row_go_to_the_parent_and_not_to_its_old_filer(it_db, shared):
    """Both statements open, as in the issuer's own scrape: two holders bear the
    row's name, and a row two holders answer to is nobody's. So too where the
    row reports a block with another one and is not written."""
    from app.scraper.sec_writer import _upsert_owns_sec
    from app.scraper.table_pass import write_table_holders
    table, subs = _old_blackrock_stands_there(it_db)
    _upsert_owns_sec(NEW_BLK, "sec:0001690680", SID, ownership_type="minority", file_date="2026-02-05", stake_percent=6.5,
                     filing_type="13G/A", source_url="https://www.sec.gov/new-blk-index.htm")
    if shared:
        table["rows"] = [_row("BlackRock, Inc.", 60.0, "Class A"), _row("Harbor Lights Entertainment, Inc.", 60.0, "Class A")]
    holders: dict = {}
    filing = {"form": "DEF 14A", "date": "2026-04-10", "url": "https://www.sec.gov/def14a.htm"}
    with patch("app.scraper.table_pass.statement_persons", return_value=[]):
        out = write_table_holders("sec:0001690680", filing, table, SID, subs, holders=holders)
    assert (out["covered"], out["shared"]) == ((0, 2) if shared else (1, 0)) and holders == {"BlackRock, Inc.": NEW_BLK}


@pytest.mark.parametrize("lost_first", [None, "the index of filers", "another holder's name"])
def test_the_pass_says_whose_row_took_over(it_db, filer_index, lost_first):
    from app.scraper import sec_client, sec_lookup
    from app.scraper.table_pass import close_absent_from_tables
    table, subs = _old_blackrock_stands_there(it_db)
    filer_index.side_effect = [None, []] if lost_first == "the index of filers" else [[], []]
    if lost_first == "another holder's name":        # both readings write BlackRock's row: one holding took over
        table["rows"].append(_row("4280661 Canada Inc.", 9.6, "Class A"))
    read_table, browse = _answers(table, {1})
    with patch.object(sec_client, "_submissions", return_value=subs), \
         patch.object(sec_client, "_get_text", return_value="<html></html>"), \
         patch.object(sec_lookup, "_browse_index", side_effect=browse if len(table["rows"]) > 1 else [[], []]), \
         patch("app.scraper.proxy_statement.read_holder_table", side_effect=read_table), \
         patch("app.scraper.proxy_statement.read_holder_rows", return_value=[{"name": "BlackRock, Inc.", "percents": [6.6]}]), \
         patch("app.scraper.table_pass.statement_persons", return_value=["BlackRock Inc."]):
        res = close_absent_from_tables()
    assert (res["written"], res["taken_over"], res["by_parent"], res["closed"], res["lost"]) == (len(table["rows"]), 1, 0, 0, 0)
    if not lost_first:
        assert res["lines"] == [
            "Newmark Group Inc: 1 written — named in its DEF 14A of 2026-04-10, in no 13D/G",
            "Newmark Group Inc: 1 of them by the name an older 13D/G was filed under — its filer is their subsidiary now, "
            "and its holding is closed"]
    assert _blackrocks_on_newmark(it_db)[OLD_BLK][3:] == ("2026-03-20", "reported_by_parent")


@pytest.mark.parametrize("named_by", ["reporting person", "holder"])
def test_a_row_is_not_covered_by_a_word_that_names_nobody(it_db, named_by):
    """Findings item 214: Camping World's row "ML Acquisition Company, LLC"
    (82.6 % of Class B) was left out because Crestview's statement names "CVRV
    Acquisition LLC" — one shared word. The leading word decides: the row is
    written, and the holder's own other name still covers its row."""
    from app.scraper import sec_lookup
    from app.scraper.sec_writer import _upsert_owns_sec
    from app.scraper.table_pass import write_table_holders
    _seed(it_db)
    _upsert_owns_sec(BLK, ISSUER, SID, owner_label="Entity", ownership_type="minority", file_date="2026-02-01",
                     stake_percent=6.0, filing_type="13G", source_url="https://www.sec.gov/blk-13g-index.htm")
    if named_by == "holder":            # the other holder's own name bears the word, not a reporting person
        it_db.run_command("CREATE (:Entity {id: 'sec:skyline', name: 'Skyline Entertainment LLC', type: 'company', "
                          "name_normalized: 'skyline entertainment'})")
        _upsert_owns_sec("sec:skyline", ISSUER, SID, owner_label="Entity", ownership_type="minority",
                         file_date="2026-02-01", stake_percent=5.5, filing_type="13G",
                         source_url="https://www.sec.gov/sky-13g-index.htm")
    table = {"as_of": "2026-02-20", "rows": [_row("Harbor Lights Entertainment, Inc.", 82.6, "Class B"),
                                             _row("BlackRock Fund Advisors", 6.0, "Class A")]}
    persons = ["Skyline Entertainment LLC"] if named_by == "reporting person" else []
    with patch.object(sec_lookup, "_browse_index", return_value=[]), \
         patch("app.scraper.table_pass.statement_persons", return_value=persons):
        out = write_table_holders(ISSUER, FILING, table, SID, {"filings": {"recent": {"form": ["10-K", "10-K/A"]}}})
    assert (out["written"], out["covered"]) == (1, 1)
    edges = _edges(it_db)
    assert (edges[HARBOR]["pct"], edges[HARBOR]["cls"], edges[HARBOR]["ft"]) == (82.6, "Class B", "10-K/A")
    assert edges[BLK]["ft"] == "13G"


def test_a_row_only_a_shared_word_covered_is_still_looked_up(it_db, filer_index):
    """The pass that looks a row's holder up in EDGAR's index of the issuer's
    13D/G filers judges "covered" as the writer does (item 214): a row the
    writer finds uncovered was looked up first — by the index's name, whatever
    the statement's age."""
    from app.scraper.sec_writer import _upsert_owns_sec
    from app.scraper.table_pass import _older_entries, write_older_statements
    _seed(it_db)
    it_db.run_command("CREATE (:Entity {id: 'sec:skyline', name: 'Skyline Entertainment LLC', type: 'company', "
                      "name_normalized: 'skyline entertainment'})")
    _upsert_owns_sec("sec:skyline", ISSUER, SID, owner_label="Entity", ownership_type="minority", file_date="2026-02-01",
                     stake_percent=6.0, filing_type="13G", source_url="https://www.sec.gov/sky-13g-index.htm")
    harbor = {"cik": "0000000077", "name": "HARBOR LIGHTS ENTERTAINMENT INC", "file_date": "2021-02-10",
              "form_type": "SC 13G", "accession": "0000000077-21-000001", "index_url": "https://www.sec.gov/h-index.htm"}
    filer_index.return_value = [harbor]
    seen = []

    def entries(filers, known, open_names, table_day):
        seen.append(list(open_names))
        return _older_entries(filers, known, open_names, table_day)
    covered = {"as_of": "2026-02-20", "rows": [_row("Skyline Entertainment", 6.0, "Class A")]}
    table = {"as_of": "2026-02-20", "rows": [*covered["rows"], _row("Harbor Lights Entertainment, Inc.", 82.6, "Class B")]}
    with patch("app.scraper.table_pass._older_entries", side_effect=entries), \
         patch("app.scraper.sec_13dg.fetch_ownership_filings", return_value=[]) as read:
        write_older_statements(ISSUER, "Skydance Corp", "0002041610", FILING, covered, SID)
        read.assert_not_called()                           # Skyline's row is covered: nothing to look up
        write_older_statements(ISSUER, "Skydance Corp", "0002041610", FILING, table, SID)
    assert seen == [[], ["Harbor Lights Entertainment, Inc."]]
    assert [f["cik"] for f in read.call_args.kwargs["entries"]] == ["0000000077"]


def test_every_statement_of_the_year_before_is_read_however_many(it_db, filer_index):
    # the reader stops at 20 holders unless told: a company with 25 filers in the year would lose five
    from app.scraper.table_pass import write_older_statements
    _seed(it_db)
    filer_index.return_value = [{"cik": f"{n:010d}", "name": f"Holder {n} LLC", "file_date": "2026-02-10",
                                 "form_type": "SCHEDULE 13G/A", "accession": f"{n:010d}-26-000001",
                                 "index_url": "https://www.sec.gov/x-index.htm"} for n in range(1, 26)]
    with patch("app.scraper.sec_13dg.fetch_ownership_filings", return_value=[]) as read:
        write_older_statements(ISSUER, "Skydance Corp", "0002041610", FILING, {"as_of": None, "rows": []}, SID)
    assert len(read.call_args.kwargs["entries"]) == 25 and read.call_args.kwargs["limit"] == 25


# ── The older statements are restated beside the newer ones (findings item 248) ──

CITADEL_13G, SCULPTOR_13G = "0001104659-26-128306", "0001193125-26-232796"


def _one_holder_13g(name, cik, shares, percent, as_of, comment=""):
    return {"schedule": "13G", "issuer_cik": NEWMARK, "issuer_name": "Newmark Group, Inc.", "issuer_cusip": "65158N102",
            "class_title": "Class A Common Stock, par value $0.01 per share", "event_date": as_of,
            "final_report": None, "filer_cik": cik, "comment_text": comment, "raw_text": "", "signatures": [],
            "persons": [{"name": name, "cik": cik, "percent": percent, "aggregate": shares, "sole_voting": shares,
                         "shared_voting": 0, "sole_dispositive": shares, "shared_dispositive": 0, "type_code": "IA"}]}


def _two_batches(it_db, filer_index):
    """A table of 2026-04-10 that names Sculptor, whose newest 13G is older than
    it; Citadel's 13G, filed since, writes the class's total."""
    table, subs = _newmark(it_db)
    table["rows"] = [_row("Sculptor Capital LP", 6.2, "Class A")]
    recent = subs["filings"]["recent"]
    for field, value in (("form", "SCHEDULE 13G"), ("filingDate", "2026-06-01"),
                         ("accessionNumber", CITADEL_13G), ("primaryDocument", "primary_doc.xml"), ("fileNumber", "005-90259")):
        recent[field].insert(0, value)
    filer_index.return_value = [_index_entry(day="2026-02-13", name="SCULPTOR CAPITAL LP", cik="0001054587",
                                             accession=SCULPTOR_13G)]
    statements = {
        CITADEL_13G: _one_holder_13g("Citadel Securities GP LLC", "0001721695", 2926707, 5.5, "2026-05-28",
                                     "Based on 53,212,855 shares outstanding as reported in the Issuer's Form 10-Q."),
        SCULPTOR_13G: _one_holder_13g("Sculptor Capital LP", "0001054587", 3172783, 6.16, "2025-12-31"),
    }
    return table, subs, statements


def _newmark_stakes(it_db):
    return {r["n"]: (r["pct"], r["total"], str(r["dd"])[:10] if r["dd"] else None) for r in it_db.run_command(
        "MATCH (a)-[r:OWNS]->(b:Entity {id: 'sec:0001690680'}) WHERE r.until IS NULL AND r.filing_type STARTS WITH '13' "
        "RETURN a.name AS n, r.stake_percent AS pct, r.shares_outstanding AS total, r.denominator_date AS dd")}


def test_an_older_statement_is_divided_by_the_total_of_one_filed_since(it_db, filer_index):
    """Wolfspeed's shape (findings item 248): the pass reads the statements filed since
    the table and the older ones of the holders it names in two calls. Apart, the
    older ones met only each other; the class's newest total is among the newer."""
    table, subs, statements = _two_batches(it_db, filer_index)
    res, opened = _read_newmark(table, subs, persons=(), statements=statements)
    assert opened == [CITADEL_13G, SCULPTOR_13G]
    assert res["statements"]["written"] == 1 and res["older"]["written"] == 1
    stakes = _newmark_stakes(it_db)
    assert stakes["Citadel Securities GP LLC"] == (5.5, 53212855, None)
    pct, total, day = stakes["Sculptor Capital LP"]
    assert pct == pytest.approx(5.9624, abs=0.001) and (total, day) == (53212855, "2026-06-01")   # not 6.16 % of 51.5 M


SCULPTOR = "sec:0001054587"


def _sculptor_was_scraped(it_db, cik="0001054587", accession=SCULPTOR_13G, **more):
    """Sculptor's own scrape has read the 13G in Sculptor's folder, and no share count of Newmark's."""
    from app.scraper.sec_writer import upsert_filer_holding
    it_db.run_command(f"CREATE (:Entity {{id: 'sec:{cik}', name: 'Sculptor Capital LP', type: 'company', "
                      f"name_normalized: 'sculptor capital', sec_cik: '{cik}'}})")
    upsert_filer_holding(f"sec:{cik}", "sec:0001690680", SID, {
        "stake_percent": 6.16, "shares": 3172783, "share_class": "Class A Common Stock, par value $0.01 per share",
        "filing_type": "13G", "file_date": "2026-02-13", "event_date": "2025-12-31", "source_url":
        f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/{accession}-index.htm", **more})


def test_so_is_one_its_holders_own_scrape_has_written(it_db, filer_index):
    """Berkshire on Kraft Heinz (findings item 480): the graph held the statement, so it was never read beside the others."""
    table, subs, statements = _two_batches(it_db, filer_index)
    _sculptor_was_scraped(it_db)
    _, opened = _read_newmark(table, subs, persons=(), statements=statements)
    assert opened == [CITADEL_13G, SCULPTOR_13G]
    [(pct, total, day)] = [v for k, v in _newmark_stakes(it_db).items() if k.startswith("Sculptor")]
    assert pct == pytest.approx(5.9624, abs=0.001) and (total, day) == (53212855, "2026-06-01")
    # … once: the next pass has nothing left to divide
    _, opened = _read_newmark(table, subs, persons=(), statements=statements)
    assert opened == [CITADEL_13G]


def test_one_report_of_two_signers_is_read_once(it_db, filer_index):
    """The index names the one, and the other's own scrape has read it."""
    table, subs, statements = _two_batches(it_db, filer_index)
    _sculptor_was_scraped(it_db, cik="0001054588")
    assert _read_newmark(table, subs, persons=(), statements=statements)[1] == [CITADEL_13G, SCULPTOR_13G]


def test_and_one_filed_since_the_table_with_those(it_db, filer_index):
    table, subs, statements = _two_batches(it_db, filer_index)
    filer_index.return_value.insert(0, _index_entry(day="2026-06-01", name="Citadel Securities GP LLC", cik="0001721695",
                                                    accession=CITADEL_13G))
    _sculptor_was_scraped(it_db, cik="0001721695", accession=CITADEL_13G, file_date="2026-06-01", event_date="2026-05-28")
    assert _read_newmark(table, subs, persons=(), statements=statements)[1] == [CITADEL_13G, SCULPTOR_13G]


def test_a_last_report_its_holder_has_written_is_not_read_again(it_db, filer_index):
    table, subs, statements = _two_batches(it_db, filer_index)
    _sculptor_was_scraped(it_db, final_report="2025-12-31")
    assert _read_newmark(table, subs, persons=(), statements=statements)[1] == [CITADEL_13G]


def _joint_13d(as_of, *persons, filer):
    one = _one_holder_13g("x", filer, 0, 0, as_of)
    return {**one, "schedule": "13D", "filer_cik": filer, "persons": [
        {"name": n, "cik": c, "percent": pct, "aggregate": shares, "sole_voting": 0, "shared_voting": shares,
         "sole_dispositive": 0, "shared_dispositive": shares, "type_code": "PN"} for n, c, shares, pct in persons]}


@pytest.mark.parametrize("sole", [3172783, 0], ids=["it alone may sell", "it shares that with the other"])
def test_a_joint_13d_its_filer_has_written_stays_the_filers_line(it_db, filer_index, sole):
    """The filer's own scrape writes the group where that says more than its line (findings item 394). Here it does
    not, and the line is the filer's stake, as Naspers' 43.2 % of Skillsoft, held through its subsidiaries."""
    table, subs, statements = _two_batches(it_db, filer_index)
    _sculptor_was_scraped(it_db, filing_type="13D")
    filer_index.return_value[0]["form_type"] = "SCHEDULE 13D"
    both = _joint_13d("2025-12-31", ("Sculptor Capital LP", "0001054587", 3172783, 6.16),
                      ("Sculptor Two LP", "0001054588", 3172783, 6.16), filer="0001054587")
    both["persons"][0].update(sole_voting=sole, shared_voting=3172783 - sole, sole_dispositive=sole, shared_dispositive=3172783 - sole)
    statements[SCULPTOR_13G] = both
    _, opened = _read_newmark(table, subs, persons=(), statements=statements)
    assert opened == [CITADEL_13G, SCULPTOR_13G]
    assert it_db.run_command("MATCH (g:VotingGroup) RETURN g.name AS n") == []
    assert _newmark_stakes(it_db)["Sculptor Capital LP"][0] == pytest.approx(5.9624, abs=0.001)


@pytest.mark.parametrize("left", [True, False])
def test_an_exit_filed_since_the_table_ends_the_older_statement_of_a_co_filer(it_db, filer_index, left):
    """Mithril on BlackSky (findings item 328): the exit of 2026-08-20 went in
    under Mithril LP's number and names Mithril II LP too; Mithril II's own
    13D/A of 2023, read by the older-statements step, stood as held today.
    Where Mithril II still holds, the statement is no exit but the group's
    newest word, though its filer reports nothing (findings item 376)."""
    table, subs, statements = _two_batches(it_db, filer_index)
    table["rows"] = [_row("Mithril II LP", 5.9, "Class A")]
    exit_, older = "0001193125-26-359281", "0001193125-26-108452"
    recent = subs["filings"]["recent"]
    recent["form"][0], recent["filingDate"][0], recent["accessionNumber"][0] = "SCHEDULE 13D/A", "2026-08-20", exit_
    filer_index.return_value = [_index_entry(day="2026-02-13", name="Mithril II LP", cik="0001669609", accession=older)]
    parties = (("Mithril LP", "0001552273"), ("Mithril II LP", "0001669609"))
    now = [(n, c, 0, 0.0) for n, c in parties] if left else [(*parties[0], 0, 0.0), (*parties[1], 900000, 1.7)]
    statements = {exit_: _joint_13d("2026-06-05", *now, filer="0001552273"),
                  older: _joint_13d("2025-12-31", *((n, c, 3100000, 5.9) for n, c in parties), filer="0001669609")}
    _read_newmark(table, subs, persons=(), statements=statements)
    [group] = it_db.run_command("MATCH (g:VotingGroup)-[r:OWNS]->(:Entity {id: 'sec:0001690680'}) "
                                "RETURN r.until AS u, r.source_date AS d, r.bloc_percent AS pct")
    assert (str(group["u"])[:10] if group["u"] else None, str(group["d"])[:10]) == \
        (("2026-06-05", "2026-02-13") if left else (None, "2026-08-20"))
    assert group["pct"] == (5.9 if left else 1.7)
    # and the row of the table that quotes it is not written as a holding of today
    held = it_db.run_command("MATCH (a:Entity {sec_cik: '0001669609'})-[r:OWNS]->(:Entity {id: 'sec:0001690680'}) "
                             "WHERE r.until IS NULL RETURN r.filing_type AS ft")
    assert held == []


def test_without_a_newer_statement_the_older_one_stays_as_filed(it_db, filer_index):
    table, subs, statements = _two_batches(it_db, filer_index)
    recent = subs["filings"]["recent"]
    for key in recent:
        recent[key].pop(0)                                  # nothing filed since the table
    res, opened = _read_newmark(table, subs, persons=(), statements=statements)
    assert opened == [SCULPTOR_13G] and res["statements"]["written"] == 0
    pct, total, day = _newmark_stakes(it_db)["Sculptor Capital LP"]
    assert (pct, day) == (6.16, None)


def test_alone_the_older_statement_is_divided_by_the_issuers_own_count(it_db, filer_index, monkeypatch):
    """Findings item 254: with no statement filed since the table, the class's total
    is the issuer's count as of the holder's statement — Newmark's cover counts its
    Class A — and the edge says which day that count is of."""
    from app.scraper import sec_13dg
    from app.scraper.sec_shares import SharesOutstanding
    asked = []
    cover = SharesOutstanding(74_285_533.0, "2026-02-01", {"A": 53_000_000.0, "B": 21_285_533.0})

    def counts(cik):
        asked.append(cik)
        return lambda day: cover if day >= "2026-02-01" else None
    monkeypatch.setattr(sec_13dg, "_issuer_counts", counts)
    table, subs, statements = _two_batches(it_db, filer_index)
    recent = subs["filings"]["recent"]
    for key in recent:
        recent[key].pop(0)                                  # nothing filed since the table
    res, opened = _read_newmark(table, subs, persons=(), statements=statements)
    assert opened == [SCULPTOR_13G] and set(asked) == {NEWMARK}
    pct, total, day = _newmark_stakes(it_db)["Sculptor Capital LP"]
    assert pct == pytest.approx(5.9864, abs=0.001) and (total, day) == (53_000_000, "2026-02-01")   # of Class A alone


# ── a holder the graph knows by its name alone (findings item 275) ──────────────────────────

GREEN = "a9736386-7624-4384-babf-aba4d11f787e"
KKR = "d568d3e3-28a7-4c48-8e71-011083e6f5f9"


def _name_only(it_db, node_id, name, key, **more):
    props = "".join(f", {k}: '{v}'" for k, v in more.items())
    it_db.run_command(f"CREATE (:Entity {{id: '{node_id}', name: '{name}', type: 'company', "
                      f"name_normalized: '{key}'{props}}})")


def _write_asking(table, listed):
    """`write_table_holders` with EDGAR's name index answering ``listed``; the
    result and the names the index was asked for."""
    from app.scraper import sec_lookup
    from app.scraper.table_pass import write_table_holders
    with patch.object(sec_lookup, "_browse_index", return_value=listed) as index, \
         patch("app.scraper.table_pass.statement_persons", return_value=[]):
        out = write_table_holders(ISSUER, FILING, table, SID, {"filings": {"recent": {"form": ["10-K", "10-K/A"]}}})
    return out, [c.args[0] for c in index.call_args_list]


def test_a_node_known_by_its_name_alone_takes_the_cik_of_the_registrant_of_that_name(it_db):
    """Leonard Green & Partners, L.P. on Clarivate (rebuild 2026-12-16b): a 13D
    group of another issuer had written it by name before the table was read."""
    _seed(it_db)
    _name_only(it_db, GREEN, "Leonard Green & Partners, L.P.", "leonard green & partners")
    out, asked = _write_asking({"as_of": None, "rows": [_row("Leonard Green & Partners, L.P.", 18.17)]},
                               [("0001175523", "Leonard Green & Partners, L.P.")])
    assert out["written"] == 1 and asked == ["Leonard Green & Partners, L.P."]
    nodes = it_db.run_command("MATCH (e:Entity) WHERE e.name STARTS WITH 'Leonard Green' "
                              "RETURN e.id AS id, e.sec_cik AS cik")
    assert [(n["id"], n["cik"]) for n in nodes] == [("sec:0001175523", "0001175523")]     # the same node, re-keyed
    assert set(_edges(it_db)) == {"sec:0001175523"}


def test_a_name_only_node_edgar_does_not_know_keeps_the_row(it_db):
    _seed(it_db)
    _name_only(it_db, GREEN, "Leonard Green & Partners, L.P.", "leonard green & partners")
    out, asked = _write_asking({"as_of": None, "rows": [_row("Leonard Green & Partners, L.P.", 18.17)]}, [])
    assert out["written"] == 1 and asked
    assert set(_edges(it_db)) == {GREEN}


def test_a_group_row_asks_by_the_nodes_own_name(it_db):
    """'Entities Affiliated with KKR' on Box finds KKR & Co. Inc. by its name
    key; EDGAR is asked for the company, not for 'KKR'."""
    _seed(it_db)
    _name_only(it_db, KKR, "KKR & Co. Inc.", "kkr")
    out, asked = _write_asking({"as_of": None, "rows": [_row("Entities Affiliated with KKR", 28.5, "Series A",
                                                             group=True, names=["KKR"])]},
                               [("0001404912", "KKR & Co. Inc.")])
    assert out["written"] == 1 and asked == ["KKR & Co. Inc."]
    assert set(_edges(it_db)) == {"sec:0001404912"}


@pytest.mark.parametrize("node_id, name, key, more", [
    ("lei:5493004B2K3B8X0E3Q11", "Leonard Green & Partners, L.P.", "leonard green & partners", {}),   # keyed already
    ("b9736386-7624-4384-babf-aba4d11f787e", "Leonard Green & Partners, L.P.", "leonard green & partners",
     {"sec_cik": "0000000042"}),                                                # a uuid twin that has its CIK
    ("c9736386-7624-4384-babf-aba4d11f787e", "Leonard Green & Partners, L.P.", "leonard green & partners",
     {"lei_id": "5493004B2K3B8X0E3Q11"}),                                       # … or its LEI
    ("d9736386-7624-4384-babf-aba4d11f787e", "Leonard Green", "leonard green", {}),   # no legal form: no registrant's name
])
def test_a_node_with_a_register_id_or_no_legal_form_is_not_asked(it_db, node_id, name, key, more):
    _seed(it_db)
    _name_only(it_db, node_id, name, key, **more)
    out, asked = _write_asking({"as_of": None, "rows": [_row(name, 18.17, group=True)]},
                               [("0001175523", "Leonard Green & Partners, L.P.")])
    assert asked == [] and out["written"] == 1
    assert set(_edges(it_db)) == {node_id}


# ── a founder who bears the company's name (findings item 384) ──────────────

RALPH = "sec:0001189817"
RL_FILING = {"form": "DEF 14A", "date": "2026-06-18", "url": "https://www.sec.gov/Archives/edgar/data/1037038/x/rl-def14a.htm"}


def _ralph_lauren(it_db, seated: bool, names: list[str] | None = None) -> dict:
    """Ralph Lauren Corporation's own table, cut from its 2026 proxy, written."""
    from pathlib import Path
    from app.scraper.proxy_statement import read_holder_table
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    it_db.run_command(f"CREATE (:Entity {{id: '{ISSUER}', name: 'RALPH LAUREN CORP', type: 'company', "
                      "name_normalized: 'ralph lauren', sec_cik: '0001037038'})")
    if seated:
        it_db.run_command(f"CREATE (:Person {{id: '{RALPH}', full_name: 'Ralph Lauren'}})")
        it_db.run_command(f"MATCH (p:Person {{id: '{RALPH}'}}), (e:Entity {{id: '{ISSUER}'}}) "
                          "CREATE (p)-[:HAS_ROLE {role: 'Director', source_id: 'sec-edgar'}]->(e)")
    html = (Path(__file__).parents[1] / "scraper" / "fixtures" / "proxy_table" / "ralph_lauren_def14a_2026.html").read_text()
    table = read_holder_table(html)
    return _write({**table, "rows": [r for r in table["rows"] if names is None or r["name"] in names]}, filing=RL_FILING)


def test_a_founder_who_bears_the_companys_name_is_not_the_company(it_db):
    """"Ralph Lauren" has the name key of RALPH LAUREN CORP: his row — 100 % of the Class B
    stock, 85.5 % of the votes — was taken for the company's own and passed over."""
    out = _ralph_lauren(it_db, seated=True)
    [(owner, e)] = _edges(it_db).items()
    assert (owner, e["pct"], e["cls"], e["ft"], e["rf"]) == (RALPH, 100.0, "Class B", "DEF 14A", "table")
    assert it_db.run_command("MATCH (:Person)-[r:OWNS]->(:Entity) RETURN r.voting_power_pct AS v") == [{"v": 85.5}]
    assert (out["written"], out["unresolved"]) == (1, 3)        # Vanguard's two and BlackRock: no node here


def test_a_founder_nobody_knows_is_unresolved_and_no_loop_is_drawn(it_db):
    out = _ralph_lauren(it_db, seated=False, names=["Ralph Lauren"])
    assert _edges(it_db) == {} and (out["written"], out["unresolved"]) == (0, 1)


def test_a_row_that_names_the_company_itself_is_still_passed_over(it_db):
    """Flex's table lists "Flex Ltd." with 10 %: its own shares, by its full name."""
    _seed(it_db)
    holders: dict = {}
    out = _write({"as_of": None, "rows": [_row("Skydance Corp", 10.0)]}, holders=holders)
    assert _edges(it_db) == {} == holders and (out["written"], out["unresolved"], out["covered"]) == (0, 0, 0)
