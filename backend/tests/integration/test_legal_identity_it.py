"""A GLEIF record and an SEC filer of one legal entity become one node in
either write order (`legal_identity`, findings item 4), against a real
ArcadeDB. The registers are mocked with the facts they gave on 2026-10-30."""
from unittest.mock import patch

import pytest

from app.config import settings
from app.scraper.legal_identity import Filer
from app.scraper.register_pointer import golden_copy_record

pytestmark = pytest.mark.integration

NYT_LEI, INC_LEI, LLC_LEI, TENCENT_LEI = ("529900J1WEMMIW7BOH57", "25490005ZWM1IF9UXU57",
                                         "254900BIRZMWFO44TO04", "254900N4SLUMW4XUYY11")
NV_LEI, NV_CIK = "549300WSWTEW6DURBO45", "0000741508"
ABI_LEI, ABI_CIK = "5493008H3828EMEXB082", "0001668717"
SB_LEI, SB_CIK = "5493003BZYYYCDIO0R13", "0001065521"
#: ONEOK's legacy LEI (retired 2026, the entity merged away) and the successor issuer's CIK (item 84)
OKE_LEI, OKE_CIK = "2T3D6M0JSY48PSZI1Q41", "0001039684"
#: Investor AB (item 267): GLEIF writes the form out, EDGAR abbreviates it
INV_LEI, INV_CIK = "549300VEBQPHRZBKUX38", "0000889232"
#: Robert Bosch (item 292): the name key drops "gmbh", so the form is read off the written name
BOSCH_LEI, BOSCH_CIK = "529900F0LT5OP4SV6122", "0001882360"
FILERS = {BOSCH_CIK: Filer(BOSCH_CIK, "Robert Bosch GmbH", home="DE"),
          INV_CIK: Filer(INV_CIK, "INVESTOR AB", home="SE", street="ARSENALSGATAN 8C SE-103 32", city="STOCKHOLM"),
          "0000071691": Filer("0000071691", "NEW YORK TIMES CO", home="US-NY",
                              street="620 EIGHTH AVENUE", city="NEW YORK"),
          "0001286681": Filer("0001286681", "DOMINOS PIZZA INC", home="US-DE"),
          "0001293451": Filer("0001293451", "Tencent Holdings Ltd", home="KY"),
          NV_CIK: Filer(NV_CIK, "NV ENERGY, INC.", home="US-NV", street="6226 WEST SAHARA AVENUE", city="LAS VEGAS"),
          "0001385849": Filer("0001385849", "ENERGY FUELS INC", home="US-DE"),
          ABI_CIK: Filer(ABI_CIK, "Anheuser-Busch InBev SA/NV", home="BE"),
          # EDGAR states no incorporation for SoftBank, and it files no annual report
          SB_CIK: Filer(SB_CIK, "SOFTBANK GROUP CORP.", home=None),
          # the successor issuer's newest filing, after GLEIF's last update of the legacy record
          OKE_CIK: Filer(OKE_CIK, "ONEOK INC /NEW/", home="US-OK", street="100 WEST FIFTH STREET", city="TULSA",
                         last_filed="2026-10-28")}
ADDRESSES = {"0000071691": ("620 EIGHTH AVENUE", "NEW YORK", None),
             NV_CIK: ("6226 WEST SAHARA AVENUE", "LAS VEGAS", "today's address: no filing within a year"),
             SB_CIK: ("1-7-1 KAIGAN MINATO-KU", "TOKYO", None),
             OKE_CIK: ("100 WEST FIFTH STREET", "TULSA", None)}


def _record(lei, name, jurisdiction, street, city, status="ISSUED", level="FULLY_CORROBORATED",
            updated="2026-04-07T00:00:00Z", other=(), form=None, hq=None, entity_status="ACTIVE", events=()):
    addr = {"addressLines": [street], "city": city, "country": jurisdiction[:2], "postalCode": "1"}
    head = {**addr, **hq} if hq else addr
    return golden_copy_record({
        "lei": lei,
        "entity": {"legalName": {"name": name}, "jurisdiction": jurisdiction, "status": entity_status,
                   "legalForm": {"id": form},
                   "legalAddress": addr, "headquartersAddress": head,
                   "otherNames": [{"name": n, "type": "TRANSLITERATED"} for n in other],
                   "eventGroups": [{"groupType": "STANDALONE", "events": [
                       {"type": kind, "status": "COMPLETED", "effectiveDate": f"{day}T05:00:00Z"}]}
                       for kind, day in events]},
        "registration": {"status": status, "corroborationLevel": level, "lastUpdateDate": updated,
                         "initialRegistrationDate": "2019-01-02T12:46:26Z"}})


RECORDS = {
    NYT_LEI: _record(NYT_LEI, "New York Times Co.", "US", "620 Eighth Avenue", "New York", status="LAPSED",
                     level="ENTITY_SUPPLIED_ONLY", updated="2021-07-16T05:04:45Z"),
    INC_LEI: _record(INC_LEI, "Domino's Pizza, Inc.", "US-DE", "30 Frank Lloyd Wright Drive", "Ann Arbor"),
    LLC_LEI: _record(LLC_LEI, "Domino's Pizza LLC", "US-MI", "30 Frank Lloyd Wright Drive", "Ann Arbor"),
    TENCENT_LEI: _record(TENCENT_LEI, "騰訊控股有限公司", "KY", "Kejizhongyi Avenue", "Shenzhen",
                         other=["Tencent Holdings Limited"]),
    NV_LEI: _record(NV_LEI, "NV ENERGY, INC.", "US-NV", "6226 West Sahara Avenue", "Las Vegas", status="LAPSED",
                    updated="2023-09-27T00:00:00Z"),
    ABI_LEI: _record(ABI_LEI, "ANHEUSER-BUSCH INBEV", "BE", "Grand-Place 1", "Brussels", form="R85P"),
    # GLEIF on 2026-11-01: the headquarters in Japanese script, the legal address in Latin
    SB_LEI: _record(SB_LEI, "Softbank Group Corp", "JP", "Tokyo Portcity Takeshiba, 1-7-1 Kaigan, Minato-Ku",
                    "Tokyo", hq={"addressLines": ["海岸一丁目７番１号"], "city": "東京都 港区",
                                 "postalCode": "105-7537"}),
}
RECORDS[INV_LEI] = _record(INV_LEI, "Investor Aktiebolag", "SE", "Arsenalsgatan 8C", "Stockholm", form="XJHM")
RECORDS[BOSCH_LEI] = _record(BOSCH_LEI, "Robert Bosch Gesellschaft mit beschränkter Haftung", "DE",
                             "Robert-Bosch-Platz 1", "Gerlingen", form="2HBR")
RECORDS[OKE_LEI] = _record(OKE_LEI, "ONEOK, INC.", "US-OK", "100 West 5th Street", "Tulsa", status="RETIRED",
                           updated="2026-09-29T11:33:22Z", entity_status="INACTIVE",
                           events=(("DISSOLUTION", "2026-08-13"),))
LLC_PARENT = [{"lei": INC_LEI, "names": ["Domino's Pizza, Inc."], "place": "US-DE", "status": "ACTIVE",
               "periods": [{"type": "RELATIONSHIP_PERIOD", "startDate": "1999-10-27T00:00:00Z"}]}]


@pytest.fixture(autouse=True)
def _registers():
    with patch.object(settings, "SCRAPER_ENABLED", True), \
         patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", True), \
         patch("app.scraper.register_pointer.fetch_gleif_record", side_effect=RECORDS.get), \
         patch("app.scraper.legal_identity.filer_facts", side_effect=FILERS.get), \
         patch("app.scraper.legal_identity.filing_address_at", side_effect=lambda cik, day: ADDRESSES.get(cik)), \
         patch("app.scraper.legal_identity.gleif_parents", side_effect=lambda lei: LLC_PARENT if lei == LLC_LEI else []), \
         patch("app.scraper.legal_identity.gleif_children", return_value=[]), \
         patch("app.scraper.legal_identity.filer_held_at", return_value=[]), \
         patch("app.scraper.sec_filer.fetch_filer_name", side_effect=lambda cik: FILERS[cik].name), \
         patch("app.scraper.sec_lei.confirm_filer_lei", return_value=None):   # no filing states an LEI here
        yield


def _gleif(lei):
    from app.scraper.register_pointer import write_from_gleif
    return write_from_gleif(lei)


def _sec(name, cik, country="US"):
    from app.scraper.graph_writer import _upsert_entity_by_name
    return _upsert_entity_by_name(name=name, entity_type="company", cik=cik, source_id="sec",
                                  register_name=True, country=country)


def _nodes(it_db, where, params):
    return [dict(r) for r in it_db.run_sql(
        f"SELECT id, name, lei_id, sec_cik, lei_source, gleif_last_update, hq_street FROM Entity WHERE {where}",
        params)]


def test_nyt_sec_first_then_gleif_is_one_node(it_db):
    sec_id = _sec("NEW YORK TIMES CO", "0000071691")
    assert sec_id == "sec:0000071691"
    # the filer takes the LEI and, with it, the LEI's id — the one the GLEIF
    # importers address it by; the CIK's id forwards (findings item 20)
    assert _gleif(NYT_LEI) == f"lei:{NYT_LEI}"
    [row] = _nodes(it_db, "lei_id = :l OR sec_cik = :c", {"l": NYT_LEI, "c": "0000071691"})
    assert row["id"] == f"lei:{NYT_LEI}"
    assert it_db.run_sql("SELECT new_id FROM MergedId WHERE old_id = :o", {"o": sec_id})[0]["new_id"] == row["id"]
    assert row["name"] == "NEW YORK TIMES CO"                       # the filer's own name stays
    assert row["lei_source"] == "name+country+address@2021-07-16"
    assert row["gleif_last_update"] == "2021-07-16" and row["hq_street"] == "620 Eighth Avenue"


def test_nyt_gleif_first_then_sec_is_one_node(it_db):
    lei_id = _gleif(NYT_LEI)
    assert lei_id == f"lei:{NYT_LEI}"
    assert _sec("NEW YORK TIMES CO", "0000071691") == lei_id
    [row] = _nodes(it_db, "lei_id = :l OR sec_cik = :c", {"l": NYT_LEI, "c": "0000071691"})
    assert row["sec_cik"] == "0000071691" and row["lei_source"] == "name+country+address@2021-07-16"


@pytest.mark.parametrize("sec_first", [True, False])
def test_dominos_cik_lands_on_the_inc_only(it_db, sec_first):
    if sec_first:
        _sec("DOMINOS PIZZA INC", "0001286681")
    _gleif(LLC_LEI)
    _gleif(INC_LEI)
    if not sec_first:
        _sec("DOMINOS PIZZA INC", "0001286681")
    rows = {r["lei_id"]: r for r in _nodes(it_db, "name_normalized = 'dominos pizza'", {})}
    assert set(rows) == {INC_LEI, LLC_LEI}
    assert rows[INC_LEI]["sec_cik"] == "0001286681" and rows[INC_LEI]["lei_source"] == "name+place"
    assert rows[LLC_LEI]["sec_cik"] is None


def test_the_dedup_bridge_joins_a_pair_written_apart(it_db):
    from app.scraper import maintenance
    with patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", False):
        _gleif(NYT_LEI)                                            # minted: SEC scraping was off
    it_db.run_command("CREATE (:Entity {id: 'sec:0000071691', name: 'NEW YORK TIMES CO', "
                      "name_normalized: 'new york times', search_text: 'NEW YORK TIMES CO', type: 'company', "
                      "sec_cik: '0000071691', country: 'US', name_credibility: 98})")
    with patch("app.scraper.sec_lei.confirm_filer_lei", return_value=None):
        out = maintenance.deduplicate_entities(limit=None)
    assert [b["evidence"] for b in out["lei_bridged"]] == ["name+country+address@2021-07-16"]
    [row] = _nodes(it_db, "lei_id = :l OR sec_cik = :c", {"l": NYT_LEI, "c": "0000071691"})
    assert row["lei_id"] == NYT_LEI and row["sec_cik"] == "0000071691"


def test_the_bridge_joins_softbank_on_its_registered_building(it_db):
    # findings item 31: the place is only JP (EDGAR states none), so the record is
    # weak; the Japanese-script headquarters cannot compare, the Latin legal address
    # with the building's name in front is EDGAR's filing address
    from app.scraper import maintenance
    with patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", False):
        _gleif(SB_LEI)
    it_db.run_command("CREATE (:Entity {id: 'sec:0001065521', name: 'SOFTBANK GROUP CORP.', "
                      "name_normalized: 'softbank group', search_text: 'SOFTBANK GROUP CORP.', type: 'company', "
                      "sec_cik: '0001065521', name_credibility: 98})")
    with patch("app.scraper.sec_lei.confirm_filer_lei", return_value=None):
        out = maintenance.deduplicate_entities(limit=None)
    [bridged] = out["lei_bridged"]
    assert bridged["evidence"].startswith("name+country+address@")
    [row] = _nodes(it_db, "lei_id = :l OR sec_cik = :c", {"l": SB_LEI, "c": SB_CIK})
    assert row["lei_id"] == SB_LEI and row["sec_cik"] == SB_CIK


def test_the_bridge_finds_tencent_by_its_transliterated_name(it_db):
    from app.scraper import maintenance
    with patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", False):
        _gleif(TENCENT_LEI)
    it_db.run_command("CREATE (:Entity {id: 'sec:0001293451', name: 'Tencent Holdings Ltd', "
                      "name_normalized: 'tencent holdings', search_text: 'Tencent Holdings Ltd', "
                      "type: 'company', sec_cik: '0001293451', country: 'KY', name_credibility: 98})")
    with patch("app.scraper.sec_lei.confirm_filer_lei", return_value=None):
        joined = maintenance.bridge_sec_lei_pairs(set())
    assert [(j["cik_id"], j["lei_id"], j["evidence"]) for j in joined] == [
        ("sec:0001293451", TENCENT_LEI, "name+place")]


def test_the_bridge_finds_investor_ab_by_the_form_gleif_writes_out(it_db):
    """Findings item 267: 'INVESTOR AB' and 'Investor Aktiebolag' key
    differently and stood as two nodes; the bridge pairs them by the form the
    abbreviation stands for, the registers confirm, the dedup folds them."""
    from app.scraper import maintenance
    with patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", False):
        _gleif(INV_LEI)
    it_db.run_command("CREATE (:Entity {id: 'sec:0000889232', name: 'INVESTOR AB', name_normalized: 'investor ab', "
                      "search_text: 'INVESTOR AB', type: 'company', sec_cik: '0000889232', country: 'SE', "
                      "wikidata_id: 'Q1671804', name_credibility: 98})")
    # a Finnish namesake of the same words is another form's: never a candidate
    it_db.run_command("CREATE (:Entity {id: 'lei:FINNISHNAMESAKE00000', name: 'Investor Osakeyhtiö', "
                      "name_normalized: 'investor aktiebolag', legal_form_code: 'DKUW', lei_id: 'FINNISHNAMESAKE00000', "
                      "type: 'company', country: 'FI'})")
    with patch("app.scraper.sec_lei.confirm_filer_lei", return_value=None):
        out = maintenance.deduplicate_entities(limit=None)
    assert [(b["cik_id"], b["lei_id"], b["evidence"]) for b in out["lei_bridged"]] == [
        ("sec:0000889232", INV_LEI, "name(form XJHM)+place")]
    rows = it_db.run_sql("SELECT id, name, lei_id, sec_cik, wikidata_id FROM Entity WHERE lei_id = :l OR sec_cik = :c",
                         {"l": INV_LEI, "c": INV_CIK})
    assert [(r["id"], r["lei_id"], r["sec_cik"], r["wikidata_id"]) for r in rows] == [
        (f"lei:{INV_LEI}", INV_LEI, INV_CIK, "Q1671804")]


def test_the_bridge_finds_bosch_though_the_name_key_drops_its_form(it_db):
    """Findings item 292: 'Robert Bosch GmbH' keys as 'robert bosch', GLEIF's
    'Robert Bosch Gesellschaft mit beschränkter Haftung' with every word —
    the form is read off the filer's name as written, by one range lookup on
    the real index."""
    from app.scraper import maintenance
    with patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", False):
        _gleif(BOSCH_LEI)
    it_db.run_command("CREATE (:Entity {id: 'sec:0001882360', name: 'Robert Bosch GmbH', "
                      "name_normalized: 'robert bosch', search_text: 'Robert Bosch GmbH', type: 'company', "
                      "sec_cik: '0001882360', country: 'DE', name_credibility: 98})")
    # a sister of a longer name begins alike and is no candidate
    it_db.run_command("CREATE (:Entity {id: 'lei:BOSCHSISTER000000000', name: 'Robert Bosch Stiftung Gesellschaft mit "
                      "beschränkter Haftung', name_normalized: 'robert bosch stiftung gesellschaft mit beschrankter "
                      "haftung', legal_form_code: '2HBR', lei_id: 'BOSCHSISTER000000000', type: 'company', "
                      "country: 'DE'})")
    with patch("app.scraper.sec_lei.confirm_filer_lei", return_value=None):
        out = maintenance.deduplicate_entities(limit=None)
    assert [(b["cik_id"], b["lei_id"], b["evidence"]) for b in out["lei_bridged"]] == [
        ("sec:0001882360", BOSCH_LEI, "name(form 2HBR)+place")]
    rows = it_db.run_sql("SELECT id, lei_id, sec_cik FROM Entity WHERE lei_id = :l OR sec_cik = :c",
                         {"l": BOSCH_LEI, "c": BOSCH_CIK})
    assert [(r["id"], r["lei_id"], r["sec_cik"]) for r in rows] == [(f"lei:{BOSCH_LEI}", BOSCH_LEI, BOSCH_CIK)]


#: EDGAR's submissions for NV Energy, as `write_from_edgar` reads them (2026-10-30)
NV_SUBMISSIONS = {"name": "NV ENERGY, INC.", "stateOfIncorporation": "NV", "formerNames": [],
                  "addresses": {"business": {"street1": "6226 WEST SAHARA AVENUE", "city": "LAS VEGAS",
                                             "stateOrCountry": "NV", "zipCode": "89146"}}}


def test_a_cik_wikidata_states_lands_on_the_gleif_node(it_db):
    """Findings item 5: NV Energy's item Q1961658 states LEI and CIK; the
    filer left EDGAR in 2014, so no name search finds the CIK — the item's
    pointer is the only way in. The GLEIF node takes it, no second node."""
    from app.scraper.runner import _upsert_entity
    assert _gleif(NV_LEI) == f"lei:{NV_LEI}"
    with patch("app.scraper.sec_client._submissions", return_value=NV_SUBMISSIONS):
        got = _upsert_entity("NV Energy", None, None, None, "Q1961658", source_id="wikidata",
                             lei=NV_LEI, sec_cik="741508")
    assert got == f"lei:{NV_LEI}"
    [row] = _nodes(it_db, "lei_id = :l OR sec_cik = :c", {"l": NV_LEI, "c": NV_CIK})
    assert row["id"] == f"lei:{NV_LEI}" and row["sec_cik"] == NV_CIK
    assert row["lei_source"].startswith("name+place+address@2023-09-27")


def test_a_stated_cik_the_registers_refuse_writes_nothing(it_db):
    from app.scraper.runner import _upsert_entity
    _gleif(LLC_LEI)                                                # Domino's Pizza LLC, US-MI
    with patch("app.scraper.sec_client._submissions") as edgar:
        _upsert_entity("Domino's Pizza LLC", None, None, None, "Q1", source_id="wikidata",
                       lei=LLC_LEI, sec_cik="1286681")             # the Inc.'s CIK: name and place differ
    edgar.assert_not_called()
    assert _nodes(it_db, "sec_cik = :c", {"c": "0001286681"}) == []
    [row] = _nodes(it_db, "lei_id = :l", {"l": LLC_LEI})
    assert row["sec_cik"] is None


def test_nv_energy_and_energy_fuels_stay_two_companies(it_db):
    # the name key dropped "NV" anywhere: "energy", whose prefix "energy fuels" is
    _gleif(NV_LEI)
    fuels = _sec("ENERGY FUELS INC", "0001385849")
    assert fuels == "sec:0001385849"
    rows = {r["id"]: r for r in _nodes(it_db, "lei_id = :l OR sec_cik IS NOT NULL", {"l": NV_LEI})}
    assert rows[f"lei:{NV_LEI}"]["sec_cik"] is None
    [key] = [r["name_normalized"] for r in it_db.run_sql("SELECT name_normalized FROM Entity WHERE id = :i",
                                                         {"i": f"lei:{NV_LEI}"})]
    assert key == "nv energy"


@pytest.mark.parametrize("sec_first", [True, False])
def test_ab_inbev_joins_on_the_form_its_gleif_code_names(it_db, sec_first):
    """Findings item 19: GLEIF's "ANHEUSER-BUSCH INBEV" (ELF R85P: NV, SA, AG)
    is EDGAR's "Anheuser-Busch InBev SA/NV"; the code is read off the stored
    node as well as off the record."""
    if sec_first:
        _sec("Anheuser-Busch InBev SA/NV", ABI_CIK, country="BE")
    _gleif(ABI_LEI)
    if not sec_first:
        _sec("Anheuser-Busch InBev SA/NV", ABI_CIK, country="BE")
    [row] = _nodes(it_db, "lei_id = :l OR sec_cik = :c", {"l": ABI_LEI, "c": ABI_CIK})
    assert row["lei_id"] == ABI_LEI and row["sec_cik"] == ABI_CIK
    assert row["lei_source"] == "name(form R85P)+place"


def test_a_successor_issuer_is_not_the_record_of_the_entity_it_replaced(it_db):
    # ONEOK (findings item 84): the filer exists; Wikidata's item still states the
    # legacy LEI, whose entity GLEIF retired before the filer's newest filing. The
    # record is written on its own, inactive; the filer keeps its id, its CIK and
    # no LEI — and so every edge the SEC scrape writes onto it stays open.
    from app.scraper.register_pointer import attach_stated_lei
    sec_id = _sec("ONEOK INC /NEW/", OKE_CIK)
    assert sec_id == f"sec:{OKE_CIK}"
    held = {"lei_id": None, "sec_cik": OKE_CIK, "name": "ONEOK INC /NEW/"}
    landed = attach_stated_lei(held, sec_id, [OKE_LEI], ["ONEOK", "ONEOK Inc."])
    assert landed == f"lei:{OKE_LEI}"
    rows = {r["id"]: r for r in _nodes(it_db, "lei_id = :l OR sec_cik = :c", {"l": OKE_LEI, "c": OKE_CIK})}
    assert set(rows) == {sec_id, f"lei:{OKE_LEI}"}
    assert rows[sec_id]["lei_id"] is None and rows[sec_id]["lei_source"] is None
    assert rows[f"lei:{OKE_LEI}"]["sec_cik"] is None
    [legacy] = it_db.run_sql("SELECT active, dissolved_on FROM Entity WHERE id = :id", {"id": f"lei:{OKE_LEI}"})
    assert legacy["active"] is False
    assert legacy["dissolved_on"] == "2026-08-13"        # the day GLEIF's event states (item 85a), on the record's own node
    assert it_db.run_sql("SELECT count(*) AS n FROM MergedId WHERE old_id = :o", {"o": sec_id})[0]["n"] == 0
    # the SEC writer meeting the retired record by name refuses it the same way
    assert _sec("ONEOK, INC.", OKE_CIK) == sec_id


def test_a_record_joined_while_alive_does_not_end_the_filer_that_files_on(it_db):
    # Items 84 → 85(a), the long-lived database: the legacy record was joined to the
    # filer before GLEIF retired it. Read again by the pointer, its end is held —
    # the successor issuer filed on 2026-10-28, after the record's last update.
    it_db.run_command("CREATE (:Entity {id:$id, name:'ONEOK, INC.', name_normalized:'oneok', lei_id:$lei, "
                      "sec_cik:$cik, active:true})", {"id": f"lei:{OKE_LEI}", "lei": OKE_LEI, "cik": OKE_CIK})
    assert _gleif(OKE_LEI) == f"lei:{OKE_LEI}"
    [row] = it_db.run_sql("SELECT active, dissolved_on, gleif_registration_status AS reg FROM Entity WHERE id = :id",
                          {"id": f"lei:{OKE_LEI}"})
    assert row["active"] is True and row["dissolved_on"] is None
    assert row["reg"] == "RETIRED"                        # what GLEIF says of its record is still recorded
