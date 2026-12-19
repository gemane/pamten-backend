"""The securities bridge writes against a real ArcadeDB (findings item 71): a
join folds the filer and the GLEIF node into one, an attach has GLEIF write its
record first and folds the same way, an umbrella and a pair kept apart are left
alone. Only GLEIF is mocked (the record API); the mapping file is a real-shaped zip."""
import zipfile
from unittest.mock import patch

import pytest

from app.db.arcadedb import run_sql
from app.scraper import gleif_isin as gi

pytestmark = pytest.mark.integration

LEI, CIK, CUSIP, ISIN = "54930055RWDMVXAGZK98", "0000908937", "829933100", "US8299331004"


@pytest.fixture
def mapping(tmp_path):
    path = tmp_path / "isin-lei-20261106T081508.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("lei-isin-20261106T081508.csv",
                   f"LEI,ISIN\n{LEI},{ISIN}\n549300X7CW3B8850WA94,US4642872000\n549300ZZZZZZZZZZZZ01,US4642874329\n")
    return gi.local_file(str(path))


def _gleif_record(lei, name, previous=(), renamed=None):
    from app.scraper.register_pointer import golden_copy_record
    return golden_copy_record({
        "lei": lei,
        "entity": {"legalName": {"name": name}, "jurisdiction": "US-DE", "status": "ACTIVE",
                   "otherNames": [{"name": n, "type": "PREVIOUS_LEGAL_NAME"} for n in previous],
                   "eventGroups": [{"groupType": "STANDALONE", "events": [
                       {"type": "CHANGE_LEGAL_NAME", "status": "COMPLETED", "effectiveDate": f"{renamed}T00:00:00Z"}]}]
                   if renamed else [],
                   "legalAddress": {"addressLines": ["1221 Avenue of the Americas"], "city": "New York",
                                    "country": "US", "postalCode": "10020", "region": "US-NY"},
                   "registeredAt": {"id": "RA000602"}, "registeredAs": "7718237",
                   "creationDate": "2024-09-09T00:00:00Z"},
        "registration": {"status": "ISSUED", "corroborationLevel": "FULLY_CORROBORATED",
                         "initialRegistrationDate": "2013-10-25T00:00:00Z"}})


@pytest.fixture(autouse=True)
def _gleif():
    with patch("app.scraper.register_pointer._gleif_enabled", return_value=True), \
         patch("app.scraper.register_pointer.fetch_gleif_record",
               side_effect=lambda lei: _gleif_record(lei, "SIRIUS XM INC.") if lei == LEI else None), \
         patch("app.scraper.maintenance._sec_lei_check_enabled", return_value=False), \
         patch("app.scraper.sec_client._submissions",        # the record is the registrant's by name (item 240)
               return_value={"name": "Sirius XM Inc", "formerNames": []}):
        yield


def _filer(it_db, cusips=f"['{CUSIP}']", cik=CIK, nid=None, name="SIRIUS XM HOLDINGS INC."):
    it_db.run_command(
        f"CREATE (:Entity {{id: '{nid or 'sec:' + cik}', name: '{name}', name_normalized: 'sirius xm holdings', "
        f"search_text: '{name}', type: 'company', sec_cik: '{cik}', cusips: {cusips}, "
        "source_id: 'sec-edgar', name_credibility: 98})")


def _gleif_node(it_db):
    it_db.run_command(
        f"CREATE (:Entity {{id: 'lei:{LEI}', name: 'SIRIUS XM INC.', name_normalized: 'sirius xm', "
        f"search_text: 'SIRIUS XM INC.', type: 'company', lei_id: '{LEI}', country: 'US', "
        "source_id: 'gleif', name_credibility: 92})")


def _nodes():
    return [dict(r) for r in run_sql(
        "SELECT id, name, sec_cik, lei_id, lei_source, lei_source_url, country FROM Entity ORDER BY id")]


def test_a_join_folds_the_filer_and_the_gleif_node(it_db, mapping):
    _filer(it_db)
    _gleif_node(it_db)
    p = gi.plan(mapping)
    assert [(j["id"], j["lei_node"]) for j in p.joins] == [(f"sec:{CIK}", f"lei:{LEI}")]
    done = gi.apply(p)
    [n] = _nodes()
    assert (n["id"], n["sec_cik"], n["lei_id"]) == (f"lei:{LEI}", CIK, LEI)
    assert n["name"] == "SIRIUS XM HOLDINGS INC."                       # EDGAR's name survives (98 > 92)
    assert n["lei_source"] == f"isin:{ISIN}@2026-11-06" and n["lei_source_url"] == gi.MAPPING_PAGE
    assert n["country"] == "US"                                           # GLEIF's facts carried over
    assert done["joined"][0]["merged"]
    forwarded = {r["old_id"]: r["new_id"] for r in run_sql("SELECT old_id, new_id FROM MergedId")}
    assert forwarded.get(f"sec:{CIK}") == f"lei:{LEI}"


def test_an_attach_has_gleif_write_its_record_then_folds(it_db, mapping):
    _filer(it_db)
    p = gi.plan(mapping)
    assert [a["lei"] for a in p.attaches] == [LEI]
    done = gi.apply(p)
    [n] = _nodes()
    assert (n["id"], n["sec_cik"], n["lei_id"]) == (f"lei:{LEI}", CIK, LEI)
    assert n["lei_source"] == f"isin:{ISIN}@2026-11-06" and n["country"] == "US"
    assert [a["id"] for a in done["attached"]] == [f"sec:{CIK}"]


def test_an_lei_gleif_does_not_know_writes_nothing(it_db, tmp_path):
    other = "549300AAAAAAAAAAAA01"
    path = tmp_path / "isin-lei-20261106T081508.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("lei-isin.csv", f"LEI,ISIN\n{other},{ISIN}\n")
    _filer(it_db)
    p = gi.plan(gi.local_file(str(path)))
    assert p.attaches == [] and [c["why"] for c in p.contradictions] == [f"GLEIF does not know the LEI {other}"]
    assert gi.apply(p) == {"joined": [], "attached": [], "skipped": []}
    [n] = _nodes()
    assert n["id"] == f"sec:{CIK}" and n.get("lei_id") is None


def test_an_umbrella_is_left_alone(it_db, mapping):
    _filer(it_db, cusips="['464287200', '464287432']", cik="0000930667", name="iShares, Inc.")
    p = gi.plan(mapping)
    assert [u["id"] for u in p.umbrellas] == ["sec:0000930667"]
    gi.apply(p)
    [n] = _nodes()
    assert n["id"] == "sec:0000930667" and n.get("lei_id") is None


def test_a_pair_kept_apart_is_left_alone(it_db, mapping):
    _filer(it_db)
    _gleif_node(it_db)
    it_db.run_command(f"MATCH (a:Entity {{id: 'sec:{CIK}'}}), (b:Entity {{id: 'lei:{LEI}'}}) "
                      "CREATE (a)-[:NOT_DUPLICATE]->(b)")
    p = gi.plan(mapping)
    assert p.joins == [] and len(p.kept_apart) == 1
    gi.apply(p)
    assert [n["id"] for n in _nodes()] == [f"lei:{LEI}", f"sec:{CIK}"]


def test_a_node_that_took_an_lei_meanwhile_is_not_overwritten(it_db, mapping):
    _filer(it_db)
    _gleif_node(it_db)
    p = gi.plan(mapping)
    it_db.run_command(f"MATCH (e:Entity {{id: 'sec:{CIK}'}}) SET e.lei_id = '549300OTHEROTHER0001'")
    done = gi.apply(p)
    assert done["skipped"][0]["why"] == "the node took an LEI meanwhile"
    assert run_sql(f"SELECT lei_id FROM Entity WHERE id = 'sec:{CIK}'")[0]["lei_id"] == "549300OTHEROTHER0001"


def test_two_filers_on_one_lei_are_never_folded(it_db, mapping):
    # findings item 175: two registrants, one security's LEI — neither takes it
    _filer(it_db)
    _filer(it_db, cik="0000000002", name="ANOTHER FILER")
    p = gi.plan(mapping)
    assert p.attaches == [] and len(p.contradictions) == 2
    done = gi.apply(p)
    assert done["attached"] == [] and done["joined"] == []
    assert [(n["id"], n["lei_id"]) for n in _nodes()] == [("sec:0000000002", None), (f"sec:{CIK}", None)]


def test_a_registrant_that_took_the_lei_after_the_plan_stops_the_write(it_db, mapping):
    _filer(it_db)
    p = gi.plan(mapping)                                    # an attach: nobody holds the LEI yet
    assert [a["id"] for a in p.attaches] == [f"sec:{CIK}"]
    it_db.run_command(f"CREATE (e:Entity {{id: 'lei:{LEI}', name: 'ANOTHER FILER', sec_cik: '0000000002', "
                      f"lei_id: '{LEI}', source_id: 'sec-edgar', name_credibility: 98}})")
    done = gi.apply(p)
    assert done["attached"] == [] and done["skipped"][0]["why"] == f"CIK 0000000002 holds LEI {LEI} now"
    assert {n["id"]: n["sec_cik"] for n in _nodes()} == {f"lei:{LEI}": "0000000002", f"sec:{CIK}": CIK}


def test_an_lei_node_that_took_another_cik_after_the_plan_stops_the_join(it_db, mapping):
    _filer(it_db)
    _gleif_node(it_db)
    p = gi.plan(mapping)
    assert len(p.joins) == 1
    it_db.run_command(f"MATCH (e:Entity {{id: 'lei:{LEI}'}}) SET e.sec_cik = '0000000002'")
    done = gi.apply(p)
    assert done["joined"] == [] and done["skipped"][0]["why"] == f"CIK 0000000002 holds LEI {LEI} now"
    assert len(_nodes()) == 2


def test_a_pair_kept_apart_after_the_plan_is_left_alone(it_db, mapping):
    _filer(it_db)
    _gleif_node(it_db)
    p = gi.plan(mapping)
    it_db.run_command(f"MATCH (a:Entity {{id: 'sec:{CIK}'}}), (b:Entity {{id: 'lei:{LEI}'}}) "
                      "CREATE (a)-[:NOT_DUPLICATE]->(b)")
    done = gi.apply(p)                     # the marks are read again, not taken from the plan
    assert done["skipped"][0]["why"] == f"kept apart from lei:{LEI}"
    assert [n["id"] for n in _nodes()] == [f"lei:{LEI}", f"sec:{CIK}"]
    assert run_sql(f"SELECT lei_id FROM Entity WHERE id = 'sec:{CIK}'")[0].get("lei_id") is None


def test_the_merge_keeps_a_marked_pair_that_shares_the_lei(it_db):
    # the last line of defence: two nodes already sharing the LEI and kept apart stay two
    _filer(it_db)
    _gleif_node(it_db)
    it_db.run_command(f"MATCH (e:Entity {{id: 'sec:{CIK}'}}) SET e.lei_id = '{LEI}'")
    assert gi._merge_lei_group(LEI, {frozenset((f"sec:{CIK}", f"lei:{LEI}"))}) == []
    assert len(_nodes()) == 2


def test_a_second_run_changes_nothing(it_db, mapping):
    _filer(it_db)
    _gleif_node(it_db)
    gi.apply(gi.plan(mapping))
    before = _nodes()
    p = gi.plan(mapping)
    assert p.joins == [] and p.attaches == [] and len(p.confirmed) == 1
    gi.apply(p)
    assert _nodes() == before


def _ex21_edge(it_db, owner, owned):
    it_db.run_command(
        f"MATCH (a:Entity {{id: '{owner}'}}), (b:Entity {{id: '{owned}'}}) "
        "CREATE (a)-[:OWNS {source_id: 'sec-edgar', filing_type: 'EX-21', until: null}]->(b)")


def test_a_filer_and_its_subsidiary_are_never_joined(it_db, mapping):
    # findings item 94: Sirius XM's 2026 Exhibit 21 lists 'Sirius XM Inc.' — the
    # GLEIF node its old CUSIP maps to — as its subsidiary. Joined, the merge
    # turned the filer's edge into a self-loop.
    _filer(it_db)
    _gleif_node(it_db)
    _ex21_edge(it_db, f"sec:{CIK}", f"lei:{LEI}")
    p = gi.plan(mapping)
    assert p.joins == [] and [c["id"] for c in p.contradictions] == [f"sec:{CIK}"]
    assert gi.apply(p) == {"joined": [], "attached": [], "skipped": []}
    assert [n["id"] for n in _nodes()] == [f"lei:{LEI}", f"sec:{CIK}"]


def test_an_edge_written_after_the_plan_stops_the_join(it_db, mapping):
    _filer(it_db)
    _gleif_node(it_db)
    p = gi.plan(mapping)
    assert len(p.joins) == 1
    _ex21_edge(it_db, f"lei:{LEI}", f"sec:{CIK}")         # either way round
    done = gi.apply(p)
    assert done["joined"] == [] and done["skipped"][0]["why"] == f"lei:{LEI} and the node own one another"
    assert {n["id"]: n["lei_id"] for n in _nodes()} == {f"lei:{LEI}": LEI, f"sec:{CIK}": None}


def test_an_ended_holding_proves_two_entities_too(it_db):
    from app.scraper.maintenance import one_owns_the_other
    _filer(it_db)
    _gleif_node(it_db)
    assert not one_owns_the_other(f"sec:{CIK}", f"lei:{LEI}")
    it_db.run_command(
        f"MATCH (a:Entity {{id: 'sec:{CIK}'}}), (b:Entity {{id: 'lei:{LEI}'}}) "
        "CREATE (a)-[:OWNS {source_id: 'sec-edgar', until: '2020-01-01'}]->(b)")
    assert one_owns_the_other(f"lei:{LEI}", f"sec:{CIK}")


# ── a security the node does not carry itself (findings item 228) ─────────────

OLD_CUSIP = "741503106"            # what the first cover read stated; the file does not map it


def _stated_by_a_holder(it_db, cusip=CUSIP, until="null", holder="sec:0000102909"):
    it_db.run_command(f"CREATE (:Entity {{id: '{holder}', name: 'A HOLDER {holder[-4:]}', type: 'company', "
                      f"sec_cik: '{holder[4:]}', source_id: 'sec-edgar'}})")
    it_db.run_command(
        f"MATCH (a:Entity {{id: '{holder}'}}), (b:Entity {{id: 'sec:{CIK}'}}) "
        f"CREATE (a)-[:OWNS {{source_id: 'sec-edgar', filing_type: '13G', cover_cusip: '{cusip}', until: {until}}}]->(b)")


def _edgar(name, former=()):
    return patch("app.scraper.sec_client._submissions",
                 return_value={"name": name, "formerNames": [{"name": f} for f in former]})


def _edgar_on():
    return patch("app.scraper.register_pointer._sec_enabled", return_value=True)


def test_a_registrant_is_linked_through_the_security_its_holders_state(it_db, mapping):
    _filer(it_db, cusips=f"['{OLD_CUSIP}']", name="SIRIUS XM RADIO INC.")
    _stated_by_a_holder(it_db)
    with _edgar_on(), _edgar("Sirius XM Inc", former=["SIRIUS XM RADIO INC."]):
        p = gi.plan(mapping)
        [a] = p.attaches
        assert (a["lei"], a["isin"], a["through"]) == (LEI, ISIN, "a holder's cover")
        done = gi.apply(p)
    assert [x["id"] for x in done["attached"]] == [f"sec:{CIK}"]
    linked = {n["id"]: n for n in _nodes()}[f"lei:{LEI}"]
    assert (linked["sec_cik"], linked["lei_source"]) == (CIK, f"isin:{ISIN}@2026-11-06")


TYPO_CUSIP, TYPO_LEI = "464287200", "549300X7CW3B8850WA94"      # another company's security, which the file maps


def test_a_holders_typo_naming_a_second_lei_does_not_cost_the_link(it_db, mapping):
    """Findings item 299: three holders state Kartoon Studios' own security, one
    typed Rekor Systems' — two LEIs. The record that bears the registrant's
    name is the registrant's; the other is the typo."""
    _filer(it_db, cusips=f"['{OLD_CUSIP}']", name="SIRIUS XM RADIO INC.")
    _stated_by_a_holder(it_db)
    _stated_by_a_holder(it_db, cusip=TYPO_CUSIP, holder="sec:0001601086")
    records = {LEI: _gleif_record(LEI, "SIRIUS XM INC."), TYPO_LEI: _gleif_record(TYPO_LEI, "REKOR SYSTEMS, INC.")}
    with _edgar_on(), _edgar("Sirius XM Inc", former=["SIRIUS XM RADIO INC."]), \
         patch("app.scraper.register_pointer.fetch_gleif_record", side_effect=records.get):
        p = gi.plan(mapping)
        assert p.umbrellas == []
        [a] = p.attaches
        assert (a["lei"], a["isin"], a["leis"], a["through"]) == (LEI, ISIN, [LEI], "a holder's cover")
        done = gi.apply(p)
    assert [x["id"] for x in done["attached"]] == [f"sec:{CIK}"]
    linked = {n["id"]: n for n in _nodes()}[f"lei:{LEI}"]
    assert (linked["sec_cik"], linked["lei_source"]) == (CIK, f"isin:{ISIN}@2026-11-06")


def test_two_records_neither_the_registrants_stay_an_umbrella(it_db, mapping):
    _filer(it_db, cusips=f"['{OLD_CUSIP}']")
    _stated_by_a_holder(it_db)
    _stated_by_a_holder(it_db, cusip=TYPO_CUSIP, holder="sec:0001601086")
    records = {LEI: _gleif_record(LEI, "SIRIUS XM INC."), TYPO_LEI: _gleif_record(TYPO_LEI, "REKOR SYSTEMS, INC.")}
    with _edgar_on(), _edgar("SIRIUS XM HOLDINGS INC."), \
         patch("app.scraper.register_pointer.fetch_gleif_record", side_effect=records.get):
        p = gi.plan(mapping)
        assert p.attaches == [] and p.contradictions == []
        assert [(u["id"], u["leis"]) for u in p.umbrellas] == [(f"sec:{CIK}", sorted([LEI, TYPO_LEI]))]
        assert gi.apply(p) == {"joined": [], "attached": [], "skipped": []}
    assert {n["id"]: n["lei_id"] for n in _nodes()}[f"sec:{CIK}"] is None


def test_a_record_renamed_to_the_subsidiary_is_not_linked(it_db, mapping):
    # GLEIF's record is "SIRIUS XM INC."; the registrant is, and was, somebody else
    _filer(it_db, cusips=f"['{OLD_CUSIP}']")
    _stated_by_a_holder(it_db)
    with _edgar_on(), _edgar("SIRIUS XM HOLDINGS INC.", former=["SIRIUS XM RADIO INC."]):
        p = gi.plan(mapping)
        assert p.attaches == [] and "is named 'SIRIUS XM INC.'" in p.contradictions[0]["why"]
        assert gi.apply(p) == {"joined": [], "attached": [], "skipped": []}
    assert {n["id"]: n["lei_id"] for n in _nodes()}[f"sec:{CIK}"] is None


def test_a_parents_own_share_mapped_to_its_subsidiary_is_not_linked(it_db, mapping):
    """Findings item 240: GLEIF's file maps the listed parent's share to its
    operating subsidiary (Wendy's Co → WENDY'S INTERNATIONAL, LLC). The node's
    own CUSIP is no proof: nothing is attached, and nothing joined when the
    subsidiary's node stands on the graph."""
    _filer(it_db, name="Wendys Co")
    with _edgar("Wendy's Co", former=["WENDY'S/ARBY'S GROUP, INC."]):
        p = gi.plan(mapping)
        assert p.attaches == [] and "is named 'SIRIUS XM INC.'" in p.contradictions[0]["why"]
        assert gi.apply(p) == {"joined": [], "attached": [], "skipped": []}
        _gleif_node(it_db)
        p = gi.plan(mapping)
        assert p.joins == [] and len(p.contradictions) == 1
    assert {n["id"]: n["lei_id"] for n in _nodes()}[f"sec:{CIK}"] is None


def test_a_company_renamed_after_it_left_edgar_is_linked(it_db, mapping):
    """The record bears the registrant's name as a PREVIOUS one and was renamed
    after the registrant's own last filing (Splunk Inc. → SPLUNK LLC): the same
    company. GLEIF is asked for the record once — the attach writes from it."""
    _filer(it_db, name="SPLUNK INC")
    edgar = {"name": "SPLUNK INC", "formerNames": [],
             "filings": {"recent": {"form": ["SC 13G/A", "15-12G"], "filingDate": ["2024-11-12", "2024-03-28"]}}}
    record = _gleif_record(LEI, "SPLUNK LLC", previous=["SPLUNK INC."], renamed="2024-09-23")
    with patch("app.scraper.sec_client._submissions", return_value=edgar), \
         patch("app.scraper.register_pointer.fetch_gleif_record", return_value=record) as fetch:
        p = gi.plan(mapping)
        assert [a["lei"] for a in p.attaches] == [LEI]
        done = gi.apply(p)
    fetch.assert_called_once_with(LEI)
    assert [x["id"] for x in done["attached"]] == [f"sec:{CIK}"]
    linked = {n["id"]: n for n in _nodes()}[f"lei:{LEI}"]
    assert (linked["sec_cik"], linked["lei_source"]) == (CIK, f"isin:{ISIN}@2026-11-06")


def test_a_registrant_filing_on_under_the_name_the_record_lost_is_not_linked(it_db, mapping):
    _filer(it_db)
    edgar = {"name": "SIRIUS XM HOLDINGS INC.", "formerNames": [],
             "filings": {"recent": {"form": ["4", "10-Q"], "filingDate": ["2026-12-09", "2026-10-30"]}}}
    record = _gleif_record(LEI, "SIRIUS XM INC.", previous=["Sirius XM Holdings Inc."], renamed="2024-09-09")
    with patch("app.scraper.sec_client._submissions", return_value=edgar), \
         patch("app.scraper.register_pointer.fetch_gleif_record", return_value=record):
        p = gi.plan(mapping)
        assert p.attaches == [] and "its own 10-Q on 2026-10-30, after it" in p.contradictions[0]["why"]
    assert {n["id"]: n["lei_id"] for n in _nodes()}[f"sec:{CIK}"] is None


def test_a_security_only_a_closed_statement_states_is_not_asked(it_db, mapping):
    _filer(it_db, cusips=f"['{OLD_CUSIP}']")
    _stated_by_a_holder(it_db, until="'2024-01-25'")
    with _edgar_on(), _edgar("Sirius XM Inc"):
        p = gi.plan(mapping)
    assert p.attaches == [] and p.contradictions == [] and p.unmapped == 1


def test_a_security_another_registrant_is_stated_for_more_often_is_not_asked(it_db, mapping):
    # the typo of item 178: one holder states it here, two for its real company
    _filer(it_db, cusips=f"['{OLD_CUSIP}']")
    _stated_by_a_holder(it_db)
    it_db.run_command("CREATE (:Entity {id: 'sec:0000000777', name: 'THE REAL ONE', type: 'company', "
                      "sec_cik: '0000000777', lei_id: 'X', source_id: 'sec-edgar'})")
    for holder in ("sec:0000000801", "sec:0000000802"):
        it_db.run_command(f"CREATE (:Entity {{id: '{holder}', name: 'H {holder[-3:]}', type: 'company', source_id: 'sec-edgar'}})")
        it_db.run_command(f"MATCH (a:Entity {{id: '{holder}'}}), (b:Entity {{id: 'sec:0000000777'}}) "
                          f"CREATE (a)-[:OWNS {{source_id: 'sec-edgar', filing_type: '13G', cover_cusip: '{CUSIP}', until: null}}]->(b)")
    with _edgar_on(), _edgar("Sirius XM Inc"):
        p = gi.plan(mapping)
    assert p.attaches == [] and p.joins == [] and p.unmapped == 1


def test_with_edgar_off_only_the_nodes_own_cusip_is_asked(it_db, mapping):
    _filer(it_db, cusips=f"['{OLD_CUSIP}']")
    _stated_by_a_holder(it_db)
    with patch("app.scraper.register_pointer._sec_enabled", return_value=False):
        p = gi.plan(mapping)
    assert p.attaches == [] and p.unmapped == 1
