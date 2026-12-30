"""A name has a time span, against a real ArcadeDB (2026-10-30).

After the 2026-10-29b rebuild "BlackRock" resolved to the pre-2024 filer, CIK
0001364742, which EDGAR has named "BlackRock Finance, Inc." since 2024-09-26:
its pre-2024 13G filings said "BlackRock Inc.", it kept that and "BlackRock,
Inc." as names, and Wikidata's Q219635 — which still states its CIK and LEI —
landed on it and broke the tie. The Exhibit 21 run read the old filer's 2024
list and never the new parent's. Here the chain runs through the writers:
the filer is written under EDGAR's name with the dated former names, the item
is refused as stale, and the lookup answers with the company that bears the
name now. Only EDGAR is mocked."""
from unittest.mock import patch

import pytest

from app.db.arcadedb import run_sql

pytestmark = pytest.mark.integration

NEW_LEI, OLD_LEI = "529900VBK42Y5HHRMD23", "549300LRIF3NWCU26A80"
OLD_CIK, NEW_CIK = "0001364742", "0002012383"
SUBMISSIONS = {
    OLD_CIK: {"name": "BlackRock Finance, Inc.", "stateOfIncorporation": "DE", "formerNames": [
        {"name": "New BlackRock, Inc.", "to": "2006-09-29T00:00:00.000Z"},
        {"name": "BlackRock, Inc.", "to": "2006-10-05T00:00:00.000Z"},
        {"name": "BlackRock Inc.", "to": "2024-09-26T00:00:00.000Z"}]},
    NEW_CIK: {"name": "BlackRock, Inc.", "stateOfIncorporation": "DE", "formerNames": [
        {"name": "BlackRock Funding, Inc. /DE", "to": "2024-10-01T00:00:00.000Z"}]},
}


def _edgar():
    return (patch("app.scraper.sec_client._submissions", side_effect=lambda cik: SUBMISSIONS[cik]),
            patch("app.scraper.sec_filer.fetch_filer_name", side_effect=lambda cik: SUBMISSIONS[cik]["name"]),
            # no filing states the LEI: the registers decide, as the case is about (item 64)
            patch("app.scraper.sec_lei.confirm_filer_lei", return_value=None))


def _seed_new_parent(it_db):
    it_db.run_command("CREATE (:Entity {id: $id, name: 'BlackRock, Inc.', name_normalized: 'blackrock', "
                      "type: 'company', search_text: 'BlackRock, Inc.', name_credibility: 92, "
                      "lei_id: $lei, country: 'US', jurisdiction_code: 'US-DE'})",
                      {"id": f"lei:{NEW_LEI}", "lei": NEW_LEI})


def _old_filer_from_an_old_13g():
    from app.scraper.graph_writer import _upsert_entity_by_name
    a, b, c = _edgar()
    with a, b, c:
        return _upsert_entity_by_name(name="BlackRock Inc.", cik=OLD_CIK, source_id="sec-edgar")


def _node(nid):
    rows = run_sql("SELECT name, name_normalized, sec_cik, wikidata_id, aliases, former_names FROM Entity "
                   "WHERE id = :id", {"id": nid})
    return dict(rows[0]) if rows else None


def test_an_old_filings_spelling_writes_the_filer_under_the_name_in_force(it_db):
    _seed_new_parent(it_db)
    nid = _old_filer_from_an_old_13g()
    assert nid == f"sec:{OLD_CIK}"
    old = _node(nid)
    assert old["name"] == "BlackRock Finance, Inc." and old["name_normalized"] == "blackrock finance"
    assert "BlackRock Inc.|2024-09-26" in old["former_names"]
    assert _node(f"lei:{NEW_LEI}")["sec_cik"] is None


def test_the_item_naming_the_old_filer_by_an_ended_name_is_refused(it_db):
    from app.scraper.runner import _upsert_entity
    _seed_new_parent(it_db)
    _old_filer_from_an_old_13g()
    eid = _upsert_entity("BlackRock", None, None, None, "Q219635", aliases=["BlackRock, Inc.", "BLK"],
                         lei=[OLD_LEI], sec_cik=[OLD_CIK])
    assert eid is None
    assert run_sql("SELECT count(*) AS n FROM Entity WHERE wikidata_id IS NOT NULL")[0]["n"] == 0
    assert "BLK" not in (_node(f"sec:{OLD_CIK}")["aliases"] or [])


def test_the_lookup_answers_with_the_company_that_bears_the_name_now(it_db):
    from app.name_search import resolve_best_entity
    from app.scraper.graph_writer import _upsert_entity_by_name
    _seed_new_parent(it_db)
    _old_filer_from_an_old_13g()
    a, b, c = _edgar()
    with a, b, c:   # the new parent's own filings: EDGAR's name, on GLEIF's node
        assert _upsert_entity_by_name(name="BlackRock, Inc.", cik=NEW_CIK, source_id="sec-edgar",
                                      register_name=True) == f"lei:{NEW_LEI}"
    for q in ("BlackRock", "BlackRock, Inc.", "BlackRock Inc."):
        assert resolve_best_entity(q)["id"] == f"lei:{NEW_LEI}", q
    assert resolve_best_entity("BlackRock Finance")["id"] == f"sec:{OLD_CIK}"


#: EDGAR's records of companies nobody scrapes: other companies' statements name them (findings item 371)
IAC, MATCH, BIGLARI, TRUSTEE = "0000891103", "0001575189", "0001726173", "0009990001"
NAMED_BY_OTHERS = {
    IAC: {"name": "Match Group, Inc.", "formerNames": [{"name": "IAC/INTERACTIVECORP", "to": "2020-07-01T00:00:00.000Z"},
                                                       {"name": "USA INTERACTIVE", "to": "2003-06-20T00:00:00.000Z"}]},
    MATCH: {"name": "Match Group Holdings II, LLC", "formerNames": [{"name": "Match Group, Inc.", "to": "2020-07-01T00:00:00.000Z"}]},
    BIGLARI: {"name": "Biglari Holdings Inc.", "formerNames": [{"name": "NBHSA Inc.", "to": "2018-04-02T00:00:00.000Z"}]},
    TRUSTEE: {"name": "ROE JANE", "formerNames": [{"name": "POE JANE", "to": "2011-01-01T00:00:00.000Z"}]},
}


def _named(name, cik, records=NAMED_BY_OTHERS):
    """A statement of another company names it: (its node's id, the records asked for)."""
    from app.scraper.graph_writer import _upsert_entity_by_name
    asked = []
    def record(c):
        asked.append(c)
        return records[c]
    with patch("app.scraper.sec_client._submissions", side_effect=record), \
         patch("app.scraper.sec_lei.confirm_filer_lei", return_value=None):
        return _upsert_entity_by_name(name=name, cik=cik, source_id="sec-edgar"), asked


@pytest.mark.parametrize("statements", [
    [("IAC/InterActiveCorp", IAC), ("Match Group, Inc.", MATCH)], [("Match Group, Inc.", MATCH), ("IAC/InterActiveCorp", IAC)]])
def test_a_company_nobody_scraped_bears_the_name_in_force(it_db, statements):
    """The subsidiary of 2015 gave its name up on the day its parent took it: dev showed the parent as
    "IAC/INTERACTIVECORP" and the former subsidiary as "Match Group, Inc."."""
    for name, cik in statements:
        assert _named(name, cik)[0] == f"sec:{cik}"
    iac, match = _node(f"sec:{IAC}"), _node(f"sec:{MATCH}")
    assert (iac["name"], match["name"]) == ("Match Group, Inc.", "Match Group Holdings II, LLC")
    assert iac["former_names"] == ["IAC/INTERACTIVECORP|2020-07-01", "USA INTERACTIVE|2003-06-20"]
    assert match["former_names"] == ["Match Group, Inc.|2020-07-01"]
    from app.name_search import resolve_best_entity
    assert resolve_best_entity("Match Group")["id"] == f"sec:{IAC}"
    assert resolve_best_entity("InterActiveCorp IAC")["id"] == f"sec:{IAC}"           # still found by the old one


def test_a_securitys_title_is_not_the_companys_name(it_db):
    nid, _ = _named("BIGLARI HOLDINGS INC-B", BIGLARI)
    assert (nid, _node(nid)["name"]) == (f"sec:{BIGLARI}", "Biglari Holdings Inc.")


def test_a_party_under_anothers_number_keeps_the_name_it_was_filed_with(it_db):
    nid, asked = _named("The Jane Roe Living Trust", TRUSTEE)
    trust = _node(nid)
    assert (trust["name"], trust["former_names"] or [], asked) == ("The Jane Roe Living Trust", [], [TRUSTEE])


def test_two_filers_one_statement_calls_alike_are_told_apart_by_edgars_name(it_db):
    first, second = "0009990011", "0009990012"
    records = {first: {"name": "Example Growth Fund", "formerNames": []},
               second: {"name": "Growth Fund of Sample Partners, L.P.", "formerNames": []}}
    a, _ = _named("Example Growth Fund", first, records)
    b, _ = _named("Example Growth Fund", second, records)
    assert (_node(a)["name"], _node(b)["name"]) == ("Example Growth Fund", "Growth Fund of Sample Partners, L.P.")


def test_the_name_in_force_finds_the_company_the_register_has(it_db):
    """BlackRock's parent filed as "BlackRock Funding, Inc." until 2024-10-01: one company with GLEIF's record."""
    _seed_new_parent(it_db)
    nid, _ = _named("BlackRock Funding, Inc.", NEW_CIK, SUBMISSIONS)
    assert (nid, _node(nid)["sec_cik"]) == (f"lei:{NEW_LEI}", NEW_CIK)
    assert _node(nid)["former_names"] == ["BlackRock Funding, Inc. /DE|2024-10-01"]
    assert run_sql("SELECT count(*) AS n FROM Entity")[0]["n"] == 1


def test_a_company_written_under_its_present_name_has_its_former_ones(it_db):
    # EDGAR's record is read for its name anyway: 714 companies on dev could not be found by the one they had before
    nid, _ = _named("Match Group, Inc.", IAC)
    assert _node(nid)["former_names"] == ["IAC/INTERACTIVECORP|2020-07-01", "USA INTERACTIVE|2003-06-20"]
    from app.name_search import resolve_best_entity
    assert resolve_best_entity("USA Interactive")["id"] == nid


def test_a_company_renamed_since_takes_the_new_name_from_the_next_statement(it_db):
    cik = "0000730464"
    then = {cik: {"name": "Adtalem Global Education Inc.", "formerNames": [{"name": "DEVRY EDUCATION GROUP INC.", "to": "2017-05-23T00:00:00.000Z"}]}}
    now = {cik: {"name": "Covista Inc.", "formerNames": [{"name": "Adtalem Global Education Inc.", "to": "2026-01-28T00:00:00.000Z"},
                                                         *then[cik]["formerNames"]]}}
    nid, _ = _named("Adtalem Global Education Inc.", cik, then)
    # the names it has ask EDGAR nothing …
    for known in ("ADTALEM GLOBAL EDUCATION INC", "DeVry Education Group Inc."):
        assert _named(known, cik, now) == (nid, [])
    assert _node(nid)["name"] == "Adtalem Global Education Inc."
    # … one it does not know does, once
    assert _named("Covista Inc.", cik, now) == (nid, [cik])
    assert _node(nid)["name"] == "Covista Inc." and _node(nid)["name_normalized"] == "covista"
    assert sorted(_node(nid)["former_names"]) == ["Adtalem Global Education Inc.|2026-01-28", "DEVRY EDUCATION GROUP INC.|2017-05-23"]
    assert "Adtalem Global Education Inc." in _node(nid)["aliases"]
    assert _named("Covista Inc.", cik, now) == (nid, [])


def test_another_spelling_or_a_better_sources_name_changes_nothing(it_db):
    nid, _ = _named("BIGLARI HOLDINGS INC", BIGLARI)
    assert _named("Biglari Holdings Incorporated of Indiana", BIGLARI) == (nid, [BIGLARI])
    assert _node(nid)["name"] == "BIGLARI HOLDINGS INC"
    # nor is a name the register gives the company beside its own
    run_sql("UPDATE Entity SET name = 'NBHSA Inc.', other_names = ['Biglari Holdings Incorporated of Indiana'] WHERE id = :id", {"id": nid})
    assert _named("Biglari Holdings Incorporated of Indiana", BIGLARI) == (nid, [])
    # a register's name of a higher credibility is not asked about
    run_sql("UPDATE Entity SET name = 'IAC/InterActiveCorp', other_names = null, name_credibility = 99 WHERE id = :id", {"id": nid})
    assert _named("Biglari Holdings Incorporated of Indiana", BIGLARI) == (nid, [])
    assert _node(nid)["name"] == "IAC/InterActiveCorp"
