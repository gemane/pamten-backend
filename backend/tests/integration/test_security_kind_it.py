"""What a holding's percentage is of (findings item 239), against a real
ArcadeDB: the SEC writer stores it with the statement's class, a later
statement on the company's shares clears it, and the company's profile lists
such a holder without adding it up."""
from unittest.mock import patch

import pytest

from app.config import settings

pytestmark = pytest.mark.integration

TRUST, FUND, BNY, WELLS, CIBC = "sec:0001484018", "sec:0001725210", "sec:0001390777", "sec:0000072971", "sec:0001006882"
SID = "sec-edgar"
URL = "https://www.sec.gov/Archives/edgar/data/1484018/000139077726000111/0001390777-26-000111-index.htm"


@pytest.fixture(autouse=True)
def _enabled():
    with patch.object(settings, "SCRAPER_ENABLED", True), \
         patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
        yield


def _seed(it_db):
    for eid, name in ((TRUST, "Spinnaker ETF Series"), (FUND, "WisdomTree Bitcoin Fund"),
                      (BNY, "Bank of New York Mellon Corp"), (WELLS, "Wells Fargo & Company"),
                      (CIBC, "CIBC Private Wealth Group, LLC")):
        it_db.run_command("CREATE (:Entity {id: $id, name: $name, type: 'company'})", {"id": eid, "name": name})
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")


def _write(owner, owned, pct, share_class, url=URL, filed="2026-02-10"):
    from app.scraper.sec_writer import _upsert_owns_sec
    _upsert_owns_sec(owner_id=owner, owned_id=owned, source_id=SID, ownership_type="minority", file_date=filed,
                     stake_percent=pct, share_class=share_class, filing_type="13G", source_url=url)


def _kind(it_db, owner, owned):
    [row] = it_db.run_command("MATCH (:Entity {id: $a})-[r:OWNS]->(:Entity {id: $b}) RETURN r.security_kind AS k",
                              {"a": owner, "b": owned})
    return row["k"]


def test_the_writer_stores_what_the_class_is(it_db):
    _seed(it_db)
    _write(BNY, TRUST, 47.4, "Genter Capital Taxable Quality Intermediate ETF")
    _write(WELLS, TRUST, 76.84, "Variable Rate Demand Preferred Shares")
    _write(CIBC, TRUST, 5.28, "Global Medium Term Notes Series A")
    _write(BNY, FUND, 16.6, "WisdomTree Bitcoin Fund")              # the issuer IS that fund: its own shares
    assert _kind(it_db, BNY, TRUST) == "fund_series"
    assert _kind(it_db, WELLS, TRUST) == "preferred"
    assert _kind(it_db, CIBC, TRUST) == "debt"
    assert _kind(it_db, BNY, FUND) is None


def test_the_next_statement_writes_its_own_class(it_db):
    _seed(it_db)
    _write(WELLS, TRUST, 76.84, "Preferred Shares")
    assert _kind(it_db, WELLS, TRUST) == "preferred"
    _write(WELLS, TRUST, 6.1, "Common Shares", url=URL.replace("000111", "000222"), filed="2026-08-10")
    assert _kind(it_db, WELLS, TRUST) is None
    _write(WELLS, TRUST, 30.0, "Preferred Shares", url=URL.replace("000111", "000333"), filed="2026-11-10")
    assert _kind(it_db, WELLS, TRUST) == "preferred"


def test_the_profile_lists_the_holder_and_adds_up_the_others(it_db):
    from app.routers.search import get_full_profile
    _seed(it_db)
    _write(BNY, TRUST, 47.4, "Genter Capital Taxable Quality Intermediate ETF")
    _write(WELLS, TRUST, 76.84, "Preferred Shares")
    _write(CIBC, TRUST, 9.0, "Shares of Beneficial Interest")
    profile = get_full_profile(TRUST)
    kinds = {o["owner"]["id"]: o["relationship"].get("security_kind") for o in profile["owners"]}
    assert kinds == {BNY: "fund_series", WELLS: "preferred", CIBC: None}
    own = profile["ownership"]
    assert (own["disclosed_pct"], own["exceeds_100"], own["other_security_owners"]) == (9.0, False, 2)
    assert own["free_float_pct"] == 91.0


def test_the_database_refuses_a_kind_outside_the_vocabulary(it_db):
    from app.db.schema import constraints
    [rule] = [c for c in constraints() if c[:3] == ("OWNS", "security_kind", "REGEXP")]
    assert rule[3] == "^(fund_series|preferred|debt)$"
    _seed(it_db)
    with pytest.raises(RuntimeError, match="does not match the regular expression"):
        it_db.run_command("MATCH (a:Entity {id: $a}), (b:Entity {id: $b}) CREATE (a)-[:OWNS {security_kind: 'warrants'}]->(b)",
                          {"a": BNY, "b": TRUST})

