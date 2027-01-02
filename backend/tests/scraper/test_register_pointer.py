"""A register writes the company a knowledge base points at (2026-10-29).

Wikidata's LEI / CIK are a pointer: GLEIF's API or EDGAR writes the node, and
a node whose register id the item contradicts gets nothing of it. The fixture
is GLEIF's API record for BlackRock Finance, Inc. (549300LRIF3NWCU26A80) — the
pre-2024 BlackRock, whose ids Wikidata's BlackRock item still states.
"""
import json
import pathlib
from unittest.mock import MagicMock, patch

import httpx
import pytest

from app.scraper import register_pointer as rp

FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "gleif_api_blackrock_finance.json"


def _api():
    return json.loads(FIXTURE.read_text())


class TestTheGoldenCopyShape:
    def test_the_bulk_importers_reading_writes_the_api_record(self):
        from app.scraper.gleif_lei_cdf import _entity_props
        node_id, props = _entity_props(rp.golden_copy_record(_api()["data"]["attributes"]), "gleif", 92)
        assert node_id == "lei:549300LRIF3NWCU26A80" and props["lei_id"] == "549300LRIF3NWCU26A80"
        assert props["name"] == "BlackRock Finance, Inc."
        assert props["other_names"] == []
        assert props["gleif_former_names"] == ["BLACKROCK, INC.|"]     # a previous legal name (16a)
        assert props["country"] == "US" and props["jurisdiction_code"] == "US-DE"
        assert props["registration_authority_code"] == "RA000602" and props["registration_number"] == "4109022"
        assert props["register_id"] == "RA000602:4109022"
        assert props["legal_form_code"] == "XTIQ"
        assert props["incorporated_on"] == "2006-02-13"          # 2006-02-12T23:00Z is a CET midnight
        assert props["lei_registration_date"] == "2014-02-20"
        assert props["gleif_registration_status"] == "ISSUED" and props["active"] is True
        assert props["validation_sources"] == "FULLY_CORROBORATED"
        assert props["gleif_last_update"] == "2026-10-28"
        assert props["name_credibility"] == 92
        assert props["hq_city"] == "New York" and props["hq_street"] == "50 HUDSON YARDS"
        assert props["reg_city"] == "WILMINGTON" and props["reg_postcode"] == "19808"
        assert props["address"].startswith("c/o CORPORATION SERVICE COMPANY")
        assert "dissolved_on" not in props

    def test_the_apis_address_in_latin_letters_comes_along_as_on_the_bulk_path(self):
        from app.scraper.gleif_lei_cdf import _entity_props
        attrs = _api()["data"]["attributes"]
        own = {"language": "zh", "addressLines": ["上地十街10号", "百度大厦A座"], "city": "北京", "country": "CN", "postalCode": "100085"}
        english = {"language": "en", "addressLines": ["Baidu Campus", "No. 10, Shangdi 10th Street"], "city": "Beijing",
                   "country": "CN", "postalCode": "100085"}
        stated = {**attrs["entity"], "headquartersAddress": own, "legalAddress": own, "transliteratedOtherAddresses": None,
                  "otherAddresses": [{**english, "fieldType": "OtherAddress", "type": "ALTERNATIVE_LANGUAGE_HEADQUARTERS_ADDRESS"}]}
        _, props = _entity_props(rp.golden_copy_record({**attrs, "entity": stated}), "gleif", 92)
        assert props["hq_address"] == "上地十街10号, 百度大厦A座, 北京, 100085, CN"
        assert props["hq_address_latin"] == "Baidu Campus, No. 10, Shangdi 10th Street, Beijing, 100085, CN"
        assert props["hq_city_latin"] == "Beijing" and props["address_latin"] is None
        stated = {**stated, "otherAddresses": None, "transliteratedOtherAddresses": [
            {**english, "type": "PREFERRED_ASCII_TRANSLITERATED_LEGAL_ADDRESS"}]}
        _, props = _entity_props(rp.golden_copy_record({**attrs, "entity": stated}), "gleif", 92)
        assert props["address_latin"].startswith("Baidu Campus") and props["hq_address_latin"] is None

    def test_the_apis_events_date_a_previous_name_as_the_bulk_path_does(self):
        # the API gives BlackRock's change as 2024-09-30T22:00Z; the golden copy
        # as 2024-10-01T00:00+02:00 — one day, the day before it the last of the old name
        from app.scraper.gleif_lei_cdf import _entity_props
        attrs = _api()["data"]["attributes"]
        attrs = {**attrs, "entity": {**attrs["entity"], "eventGroups": [
            {"groupType": "STANDALONE", "events": [
                {"type": "CHANGE_HQ_ADDRESS", "status": "COMPLETED", "effectiveDate": "2025-03-23T23:00:00Z"}]},
            {"groupType": "STANDALONE", "events": [
                {"type": "CHANGE_LEGAL_NAME", "status": "COMPLETED", "effectiveDate": "2024-09-30T22:00:00Z"}]}]}}
        _, props = _entity_props(rp.golden_copy_record(attrs), "gleif", 92)
        assert props["gleif_former_names"] == ["BLACKROCK, INC.|2024-09-30"]

    def test_the_apis_proceedings_carry_their_recorded_day_as_the_bulk_path_does(self):
        # item 85d: the API's `recordedDate` is the golden copy's LegalEntityEventRecordedDate —
        # what dates a proceeding whose effective day the register left empty
        from app.scraper.gleif_lei_cdf import _entity_props
        attrs = _api()["data"]["attributes"]
        attrs = {**attrs, "entity": {**attrs["entity"], "eventGroups": [
            {"groupType": "STANDALONE", "events": [
                {"type": "INSOLVENCY", "status": "IN_PROGRESS", "effectiveDate": None, "recordedDate": "2026-10-12T08:00:00Z"}]}]}}
        _, props = _entity_props(rp.golden_copy_record(attrs), "gleif", 92)
        assert props["gleif_events"] == ["INSOLVENCY|IN_PROGRESS||2026-10-12"]

    @pytest.mark.parametrize("stamp,day", [
        ("2006-02-12T23:00:00Z", "2006-02-13"),       # midnight in Vienna
        ("2014-02-20T01:35:00Z", "2014-02-20"),
        ("2024-01-07T05:00:00Z", "2024-01-07"),       # midnight in New York
        ("2024-01-07", "2024-01-07"),
        (None, None),
    ])
    def test_an_api_instant_is_the_day_the_golden_copy_states(self, stamp, day):
        assert rp._api_day(stamp) == day


def _resp(status, body=None):
    r = MagicMock(status_code=status)
    r.json.return_value = body
    if status >= 400:
        r.raise_for_status.side_effect = httpx.HTTPStatusError("x", request=MagicMock(), response=r)
    return r


class TestFetching:
    def test_an_unknown_lei_is_none_and_a_failure_raises(self):
        with patch("httpx.get", return_value=_resp(404)):
            assert rp.fetch_gleif_record("ZZZZZZZZZZZZZZZZZZZZ") is None
        with patch("httpx.get", return_value=_resp(503)), pytest.raises(httpx.HTTPStatusError):
            rp.fetch_gleif_record("549300LRIF3NWCU26A80")
        with patch("httpx.get", return_value=_resp(200, _api())) as get:
            rec = rp.fetch_gleif_record("549300LRIF3NWCU26A80")
        assert rec["LEI"] == {"$": "549300LRIF3NWCU26A80"}
        assert "User-Agent" in get.call_args.kwargs["headers"]

    def test_an_unknown_cik_writes_nothing(self):
        err = httpx.HTTPStatusError("404", request=MagicMock(), response=MagicMock(status_code=404))
        with patch("app.scraper.sec_client._submissions", side_effect=err), \
             patch("app.scraper.graph_writer._upsert_entity_by_name") as up:
            assert rp.write_from_edgar("0000000001") is None
        up.assert_not_called()

    def test_edgar_writes_the_filer_under_its_own_name(self):
        sub = {"name": "BlackRock Finance, Inc.", "stateOfIncorporation": "DE",
               "addresses": {"business": {"street1": "50 Hudson Yards", "city": "New York",
                                          "stateOrCountry": "NY", "zipCode": "10001"}}}
        with patch("app.scraper.sec_client._submissions", return_value=sub), \
             patch("app.scraper.graph_writer._ensure_source", return_value="sec-edgar"), \
             patch("app.scraper.graph_writer._upsert_entity_by_name", return_value="sec:0001364742") as up:
            assert rp.write_from_edgar("0001364742") == "sec:0001364742"
        kw = up.call_args.kwargs
        assert kw["name"] == "BlackRock Finance, Inc." and kw["cik"] == "0001364742"
        assert kw["register_name"] is True and kw["source_id"] == "sec-edgar"

    def test_edgar_writes_the_former_names_with_their_days(self):
        # what lets `stale` see that an item pointing here describes the CIK's past
        sub = {"name": "BlackRock Finance, Inc.",
               "formerNames": [{"name": "BlackRock Inc.", "from": "2006-10-05T00:00:00.000Z",
                                "to": "2024-09-26T00:00:00.000Z"}]}
        with patch("app.scraper.sec_client._submissions", return_value=sub), \
             patch("app.scraper.graph_writer._ensure_source", return_value="sec-edgar"), \
             patch("app.scraper.graph_writer._upsert_entity_by_name", return_value="sec:0001364742") as up:
            rp.write_from_edgar("0001364742")
        assert up.call_args.kwargs["former_names"] == ["BlackRock Inc.|2024-09-26"]

    @pytest.mark.parametrize("names, bears_it_now, written", [
        (["SMART Technologies"], "0001489147", False),
        (["SMART Technologies"], "0001172228", True),              # the same company, renamed
        (["Another Label"], "0001489147", True), (None, "0001489147", True)])
    def test_a_stated_number_of_another_company_writes_nothing(self, names, bears_it_now, written):
        sub = {"name": "SMART TECHNOLOGY INC",
               "formerNames": [{"name": "SMART TECHNOLOGIES INC", "from": "2002-05-03T00:00:00.000Z", "to": "2002-11-07T00:00:00.000Z"}]}
        with patch("app.scraper.sec_client._submissions", return_value=sub), \
             patch.object(rp, "_sec_enabled", return_value=True), \
             patch("app.scraper.sec_lookup.search_company", return_value={"cik": bears_it_now, "name": "SMART Technologies Inc."}), \
             patch("app.scraper.graph_writer._ensure_source", return_value="sec-edgar"), \
             patch("app.scraper.graph_writer._upsert_entity_by_name", return_value="sec:0001172228") as up:
            assert rp.write_from_edgar("0001172228", names=names) == ("sec:0001172228" if written else False)
        assert up.called is written


class TestFollowingThePointer:
    def test_gleif_writes_the_node_with_the_bulk_writer(self):
        written = []

        class Batch:
            def entity(self, node_id, props):
                written.append((node_id, props))

            def flush(self):
                written.append("flushed")
        with patch("app.merged_ids.canonical_id", side_effect=lambda i: i), \
             patch.object(rp, "fetch_gleif_record",
                          return_value=rp.golden_copy_record(_api()["data"]["attributes"])), \
             patch("app.scraper.graph_writer._ensure_source", return_value="gleif"), \
             patch("app.scraper.bulk_import._BatchWriter", Batch), \
             patch.object(rp, "_join_filer", return_value=None):
            assert rp.write_from_gleif("549300LRIF3NWCU26A80") == "lei:549300LRIF3NWCU26A80"
        assert written[0][0] == "lei:549300LRIF3NWCU26A80" and written[0][1]["source_id"] == "gleif"
        assert written[-1] == "flushed"

    def test_a_merged_away_lei_answers_with_its_survivor_and_asks_nothing(self):
        with patch("app.merged_ids.canonical_id", return_value="lei:SURVIVOR"), \
             patch.object(rp, "fetch_gleif_record") as fetch:
            assert rp.write_from_gleif("549300LRIF3NWCU26A80") == "lei:SURVIVOR"
        fetch.assert_not_called()

    def test_an_lei_before_a_cik_and_the_next_when_one_is_unknown(self):
        with patch.object(rp, "_gleif_enabled", return_value=True), \
             patch.object(rp, "_sec_enabled", return_value=True), \
             patch.object(rp, "write_from_gleif", side_effect=[None, "lei:B"]) as gl, \
             patch.object(rp, "write_from_edgar") as ed:
            assert rp.write_from_pointer(["A" * 20, "B" * 20], ["0000000001"]) == "lei:B"
        assert gl.call_count == 2 and not ed.called
        with patch.object(rp, "_gleif_enabled", return_value=True), \
             patch.object(rp, "_sec_enabled", return_value=True), \
             patch.object(rp, "write_from_gleif", return_value=None), \
             patch.object(rp, "write_from_edgar", return_value="sec:0000000001"):
            assert rp.write_from_pointer(["A" * 20], ["0000000001"]) == "sec:0000000001"

    def test_candidates_go_to_the_register_that_is_asked(self):
        # findings item 50: the node an item found by name is weighed by the
        # register, which joins it or writes its own node
        with patch.object(rp, "_gleif_enabled", return_value=True), \
             patch.object(rp, "_sec_enabled", return_value=True), \
             patch.object(rp, "write_from_gleif", return_value=None) as gl, \
             patch.object(rp, "write_from_edgar", return_value="sec:0000000001") as ed:
            assert rp.write_from_pointer(["A" * 20], ["0000000001"], candidates=["sec:X"]) == "sec:0000000001"
        gl.assert_called_once_with("A" * 20, candidates=["sec:X"])
        ed.assert_called_once_with("0000000001", candidates=["sec:X"])

    @pytest.mark.parametrize("answers, found", [
        ([False, "sec:0000000002"], "sec:0000000002"), ([False, None], False), ([None, False], False), ([None, None], None)])
    def test_a_number_that_is_another_companys_is_not_an_unknown_one(self, answers, found):
        with patch.object(rp, "_sec_enabled", return_value=True), \
             patch.object(rp, "write_from_edgar", side_effect=answers) as ed:
            assert rp.write_from_pointer([], ["0000000001", "0000000002"], names=["SMART Technologies"]) is found
        assert [c.args[0] for c in ed.call_args_list] == ["0000000001", "0000000002"]
        assert ed.call_args.kwargs == {"names": ["SMART Technologies"]}

    def test_gleif_follows_the_catalogue_switch_alone(self):
        # no environment flag besides it: the default settings must not
        # switch the lookup off (2026-10-29: no LEI ever wrote a node)
        with patch("app.scraper.sources.get_source_enabled", return_value=True) as sw:
            assert rp._gleif_enabled() is True
        sw.assert_called_once_with("bods_gleif")
        with patch("app.scraper.sources.get_source_enabled", return_value=False):
            assert rp._gleif_enabled() is False

    def test_a_register_that_is_switched_off_is_not_asked(self):
        with patch.object(rp, "_gleif_enabled", return_value=False), \
             patch.object(rp, "_sec_enabled", return_value=False), \
             patch.object(rp, "write_from_gleif") as gl, patch.object(rp, "write_from_edgar") as ed:
            assert rp.write_from_pointer(["A" * 20], ["0000000001"]) is None
        assert not gl.called and not ed.called


class TestContradiction:
    def test_another_register_id_is_a_contradiction(self):
        node = {"lei_id": "529900VBK42Y5HHRMD23", "sec_cik": "0002012383"}
        assert "LEI 529900VBK42Y5HHRMD23" in rp.contradiction(node, ["549300LRIF3NWCU26A80"], [])
        assert "CIK 0002012383" in rp.contradiction(node, [], ["0001364742"])

    def test_agreement_silence_and_a_bare_node_are_not(self):
        assert rp.contradiction({"lei_id": "B" * 20}, ["A" * 20, "B" * 20], []) is None
        assert rp.contradiction({"lei_id": "B" * 20}, [], ["0000000001"]) is None   # no CIK on the node
        assert rp.contradiction({}, ["A" * 20], ["0000000001"]) is None
        assert rp.contradiction({"lei_id": "B" * 20, "sec_cik": "0000000001"}, [], []) is None


class TestStale:
    """Q219635's CIK and LEI agree with the pre-2024 BlackRock, which EDGAR has
    called "BlackRock Finance, Inc." since 2024-09-26 (2026-10-29b rebuild)."""
    OLD_FILER = {"name": "BlackRock Finance, Inc.", "sec_cik": "0001364742",
                 "former_names": ["New BlackRock, Inc.|2006-09-29", "BlackRock, Inc.|2006-10-05",
                                  "BlackRock Inc.|2024-09-26"]}

    def test_an_item_that_names_the_node_only_by_an_ended_name_is_stale(self):
        why = rp.stale(self.OLD_FILER, ["BlackRock", "BlackRock, Inc.", "BLK"])
        assert why == "the item's name (blackrock) is a former name of BlackRock Finance, Inc."

    def test_on_a_day_before_the_rename_it_is_not(self):
        assert rp.stale(self.OLD_FILER, ["BlackRock"], on="2020-01-01") is None

    def test_a_name_the_node_still_bears_wins_over_an_ended_one(self):
        meta = {"name": "Meta Platforms, Inc.", "former_names": ["Facebook Inc|2021-10-27"]}
        assert rp.stale(meta, ["Meta Platforms", "Facebook"]) is None
        # a register's other name is a name in force too
        assert rp.stale({**self.OLD_FILER, "other_names": ["BlackRock"]}, ["BlackRock"]) is None

    def test_gleifs_previous_names_count_as_ended(self):
        # findings item 16a: the 2024 parent's previous legal name, from GLEIF
        parent = {"name": "BlackRock, Inc.", "gleif_former_names": ["BLACKROCK FUNDING, INC.|2024-09-30"]}
        assert rp.stale(parent, ["BlackRock Funding"]) == \
            "the item's name (blackrock funding) is a former name of BlackRock, Inc."
        assert rp.stale(parent, ["BlackRock Funding"], on="2024-01-01") is None

    def test_names_that_meet_nothing_and_a_node_without_former_names_say_nothing(self):
        assert rp.stale(self.OLD_FILER, ["Something Else"]) is None
        assert rp.stale({"name": "BlackRock Finance, Inc."}, ["BlackRock"]) is None
        assert rp.stale(self.OLD_FILER, [None, ""]) is None


class TestMovedOn:
    """A former name the item bears is a move only when EDGAR says another
    registrant now bears it; a rename of the same registrant keeps the item
    (findings item 66, 2026-11-06 rebuild: Franklin Resources → Franklin
    Templeton, Inc. was refused as stale once the registers ran first)."""
    FRANKLIN = {"name": "FRANKLIN TEMPLETON INC", "sec_cik": "0000038777",
                "former_names": ["FRANKLIN RESOURCES INC|2026-08-14"]}
    NAMES = ["Franklin Templeton Investments", "Franklin Resources"]

    def test_a_rename_of_the_same_registrant_is_no_move(self):
        with patch.object(rp, "_sec_enabled", return_value=True), \
             patch("app.scraper.sec_lookup.search_company",
                   return_value={"cik": "0000038777", "name": "FRANKLIN TEMPLETON INC"}) as search:
            assert rp.moved_on(self.FRANKLIN, self.NAMES) is None
        search.assert_called_once_with("Franklin Resources")        # only the ended name is asked

    def test_a_name_nobody_bears_is_no_move(self):
        # Wellington Management Company: EDGAR finds no registrant of that name
        with patch.object(rp, "_sec_enabled", return_value=True), \
             patch("app.scraper.sec_lookup.search_company", return_value=None):
            assert rp.moved_on(self.FRANKLIN, self.NAMES) is None

    def test_a_name_another_registrant_bears_is_a_move(self):
        with patch.object(rp, "_sec_enabled", return_value=True), \
             patch("app.scraper.sec_lookup.search_company",
                   return_value={"cik": "2012383", "name": "BlackRock, Inc."}):
            why = rp.moved_on(TestStale.OLD_FILER, ["BlackRock", "BLK"])
        assert why == ("the item's name (blackrock) is a former name of BlackRock Finance, Inc.; "
                       "EDGAR lists BlackRock, Inc. (CIK 0002012383) under that name")

    def test_edgar_answering_with_the_registrants_own_former_name_is_no_move(self):
        # browse-edgar indexes former names: 'Mesa Air Group' answers CIK 0000810332 as
        # 'MESA AIR GROUP INC' — the node's own CIK, the item's own ended name
        mesa = {"name": "REPUBLIC AIRWAYS HOLDINGS INC.", "sec_cik": "0000810332",
                "former_names": ["MESA AIR GROUP INC|2025-11-24", "MESA AIRLINES INC|1995-02-15"]}
        with patch.object(rp, "_sec_enabled", return_value=True), \
             patch("app.scraper.sec_lookup.search_company",
                   return_value={"cik": "0000810332", "name": "MESA AIR GROUP INC"}):
            assert rp.moved_on(mesa, ["Mesa Air Group"]) is None

    def test_a_registrant_of_a_similar_name_is_not_that_name(self):
        # EDGAR's similarity pass hands 'Franklin Resources' a Canadian subsidiary
        with patch.object(rp, "_sec_enabled", return_value=True), \
             patch("app.scraper.sec_lookup.search_company",
                   return_value={"cik": "0001132702", "name": "FRANKLIN TEMPLETON INVESTMENTS CORP"}):
            assert rp.moved_on(self.FRANKLIN, self.NAMES) is None

    def test_without_a_cik_or_edgar_the_stale_verdict_stands(self):
        lei_only = {"name": "GRUPO TELEVISA, S.A.B.", "lei_id": "549300O4AF0C816ILN62",
                    "former_names": ["GRUPO TELEVISA S A|2007-06-22"]}
        with patch("app.scraper.sec_lookup.search_company") as search:
            assert (rp.moved_on(lei_only, ["Grupo Televisa"]) or "").startswith("the item's name (grupo televisa)")
            with patch.object(rp, "_sec_enabled", return_value=False):
                assert rp.moved_on(self.FRANKLIN, self.NAMES) == rp.stale(self.FRANKLIN, self.NAMES)
        search.assert_not_called()

    def test_a_lost_request_keeps_the_refusal(self):
        with patch.object(rp, "_sec_enabled", return_value=True), \
             patch("app.scraper.sec_lookup.search_company", side_effect=RuntimeError("EFTS 500")):
            assert rp.moved_on(self.FRANKLIN, self.NAMES) == rp.stale(self.FRANKLIN, self.NAMES)

    def test_an_item_that_is_not_stale_asks_nothing(self):
        with patch.object(rp, "_sec_enabled", return_value=True), \
             patch("app.scraper.sec_lookup.search_company") as search:
            assert rp.moved_on(self.FRANKLIN, ["Franklin Templeton"]) is None
        search.assert_not_called()


class TestJoiningAFiler:
    """Before GLEIF's node is minted, an EDGAR filer node of its name may be
    the same legal entity (`legal_identity`, findings item 4): NYT's GLEIF
    node was minted beside its SEC node because the SEC node came first."""
    PROPS = {"name": "New York Times Co.", "other_names": [], "country": "US", "lei_id": "529900J1WEMMIW7BOH57",
             "hq_street": "620 Eighth Avenue", "address": None, "source_id": "gleif", "name_credibility": 92,
             "gleif_registration_status": "LAPSED", "gleif_last_update": "2021-07-16"}
    FILER = {"id": "sec:0000071691", "sec_cik": "0000071691", "lei_id": None, "country": "US",
             "name": "NEW YORK TIMES CO", "aliases": ["The Gray Lady"], "other_names": None, "description": None,
             "registration_number": None, "gleif_former_names": None, "search_text": "NEW YORK TIMES CO"}

    def _run(self, verdict, rows=None, extra=(), by_name=True):
        from app.scraper.legal_identity import Filer
        sql, writes = [], []

        def run_sql(q, params=None):
            sql.append(params)
            return [dict(r) for r in (rows if rows is not None else [self.FILER])]
        with patch("app.scraper.maintenance._sec_lei_check_enabled", return_value=True), \
             patch("app.db.arcadedb.run_sql", side_effect=run_sql), \
             patch("app.db.arcadedb.run_command", side_effect=lambda q, p=None: writes.append((q, p))), \
             patch("app.scraper.legal_identity.filer_facts", return_value=Filer("0000071691", "NEW YORK TIMES CO")), \
             patch("app.scraper.legal_identity.same_legal_entity", return_value=verdict) as rule, \
             patch("app.node_ids.rekey", side_effect=lambda label, node_id: node_id) as rekey:
            got = rp._join_filer("529900J1WEMMIW7BOH57", dict(self.PROPS), list(extra), by_name)
        self.rekeyed = [c.args for c in rekey.call_args_list]
        return got, sql, writes, rule

    def test_a_join_fills_the_filer_node_and_mints_nothing(self):
        got, sql, writes, rule = self._run(("join", "name+country+address@2021-07-16"))
        assert got == "sec:0000071691"
        assert sql[0] == {"nn": "new york times"}
        q, p = writes[0]
        assert p["lei"] == "529900J1WEMMIW7BOH57" and p["why"] == "name+country+address@2021-07-16"
        assert "e.hq_street = COALESCE(e.hq_street, $hq_street)" in q          # gaps only
        assert "e.name =" not in q and "e.source_id =" not in q                # the filer's own stay
        assert p["others"] == ["New York Times Co."] and "New York Times Co." in p["search_text"]
        assert rule.call_args.args[0]["lei_id"] == "529900J1WEMMIW7BOH57"
        assert self.rekeyed == [("Entity", "sec:0000071691")]   # `lei:` once it carries the LEI

    def test_the_joined_node_is_found_by_the_names_of_both(self):
        """GLEIF's number and former name fill the filer's blanks, and the text with them; what the node has
        already stays, in its field and in the text (findings item 411)."""
        gleif = {**self.PROPS, "registration_number": "12345", "gleif_former_names": ["Raymond Jones & Co|1857-09-14"]}
        with patch.object(TestJoiningAFiler, "PROPS", gleif):
            text = self._run(("join", "why"))[2][0][1]["search_text"]
            assert text == "NEW YORK TIMES CO The Gray Lady New York Times Co. Raymond Jones & Co 12345"
            held = [{**self.FILER, "registration_number": "777"}]
            text = self._run(("join", "why"), rows=held)[2][0][1]["search_text"]
        assert "777" in text and "12345" not in text

    def test_a_refusal_writes_nothing(self):
        got, _, writes, _ = self._run(("refuse", "registered US-MI, filer US-DE"))
        assert got is None and writes == []

    def test_a_filer_registered_in_another_country_is_not_asked(self):
        got, _, _, rule = self._run(("join", "x"), rows=[{**self.FILER, "country": "GB"}])
        assert got is None
        rule.assert_not_called()

    def test_only_the_given_node(self):
        got, sql, _, _ = self._run(("join", "name+place"), extra=["sec:0000071691"], by_name=False)
        assert got == "sec:0000071691" and sql == [{"id": "sec:0000071691"}]

    def test_sec_scraping_off_asks_nobody(self):
        with patch("app.scraper.maintenance._sec_lei_check_enabled", return_value=False), \
             patch("app.db.arcadedb.run_sql") as sql:
            assert rp._join_filer("X", dict(self.PROPS), []) is None
        sql.assert_not_called()


class TestAStatedLei:
    """A Wikidata item found by its CIK states an LEI the graph lacks: GLEIF is
    asked (findings item 3 — Baillie Gifford's 549300UYMK70HLNJU654)."""
    NODE = {"lei_id": None, "sec_cik": "0001088859", "name": "BAILLIE GIFFORD & CO"}

    def test_gleif_decides_on_the_resolved_node_only(self):
        with patch.object(rp, "_gleif_enabled", return_value=True), \
             patch("app.entity_resolution.resolve_entity_id", return_value=None), \
             patch("app.database.db.get_session"), \
             patch.object(rp, "write_from_gleif", return_value="sec:0001088859") as write:
            assert rp.attach_stated_lei(self.NODE, "sec:0001088859", ["549300UYMK70HLNJU654"]) == "sec:0001088859"
        write.assert_called_once_with("549300UYMK70HLNJU654", candidates=["sec:0001088859"], by_name=False)

    @pytest.mark.parametrize("node, held", [
        ({**NODE, "lei_id": "549300UYMK70HLNJU654"}, None),       # it has one
        ({**NODE, "sec_cik": None}, None),                        # no filer: the rule needs EDGAR
        (NODE, "lei:549300UYMK70HLNJU654"),                       # the graph holds the LEI
    ])
    def test_nothing_to_ask(self, node, held):
        with patch.object(rp, "_gleif_enabled", return_value=True), \
             patch("app.entity_resolution.resolve_entity_id", return_value=held), \
             patch("app.database.db.get_session"), \
             patch.object(rp, "write_from_gleif") as write:
            assert rp.attach_stated_lei(node, "sec:0001088859", ["549300UYMK70HLNJU654"]) is None
        write.assert_not_called()


class TestAStatedCik:
    """A Wikidata item found by its LEI states a CIK the graph lacks: EDGAR is
    asked (findings item 5 — NV Energy's 0000741508, no longer on EDGAR's
    tickers, so no name search finds it)."""
    NODE = {"lei_id": "549300WSWTEW6DURBO45", "sec_cik": None, "name": "NV ENERGY, INC."}
    RECORD = [{"name": "NV ENERGY, INC.", "lei_id": "549300WSWTEW6DURBO45", "jurisdiction_code": "US-NV"}]

    FILING = {"cik": "0000741508", "lei": "549300WSWTEW6DURBO45", "form": "N-PX", "file_date": "2024-08-30",
              "source_url": "https://www.sec.gov/Archives/edgar/data/741508/000074150824000004/primary_doc.xml"}

    def _run(self, node=NODE, held=None, verdict=("join", "name+place"), landed="lei:549300WSWTEW6DURBO45",
             filing=None):
        with patch.object(rp, "_sec_enabled", return_value=True), \
             patch("app.entity_resolution.resolve_entity_id", return_value=held), \
             patch("app.database.db.get_session"), \
             patch("app.db.arcadedb.run_sql", return_value=self.RECORD), \
             patch("app.db.arcadedb.run_command") as stamp, \
             patch("app.scraper.sec_lei.confirm_filer_lei", return_value=filing) as filed, \
             patch("app.scraper.legal_identity.filer_facts", return_value=object()), \
             patch("app.scraper.legal_identity.same_legal_entity", return_value=verdict) as rule, \
             patch.object(rp, "write_from_edgar", return_value=landed) as write:
            got = rp.attach_stated_cik(node, "lei:549300WSWTEW6DURBO45", ["0000741508"])
        rule.filed, rule.stamp = filed, stamp
        return got, rule, write

    def test_edgar_writes_onto_the_node_when_the_registers_agree(self):
        got, rule, write = self._run()
        assert got == "lei:549300WSWTEW6DURBO45"
        assert rule.call_args.args[0]["jurisdiction_code"] == "US-NV"
        write.assert_called_once_with("0000741508", candidates=["lei:549300WSWTEW6DURBO45"], lei=None)
        rule.stamp.assert_not_called()                 # no filing to keep as the source

    def test_a_refusal_writes_nothing(self):
        got, _, write = self._run(verdict=("refuse", "legal name differs"))
        assert got is None
        write.assert_not_called()

    def test_a_write_that_landed_elsewhere_is_no_attach(self):
        assert self._run(landed="sec:0000741508")[0] is None

    def test_the_filers_own_filing_settles_what_the_registers_call_weak(self):
        # findings item 63: GLEIF's record of Capital Ventures International names
        # a P.O. box EDGAR's address omits ('weak record … no address to confirm
        # it'), while the filer's N-PX states the LEI — the dedup bridge's evidence
        got, rule, write = self._run(verdict=("refuse", "weak record (place only KY) and no address to confirm it"),
                                     filing=self.FILING)
        assert got == "lei:549300WSWTEW6DURBO45"
        # the write carries the stated LEI: it lands by id, past the writer's own name-only check
        write.assert_called_once_with("0000741508", candidates=["lei:549300WSWTEW6DURBO45"],
                                      lei="549300WSWTEW6DURBO45")
        rule.assert_not_called()                      # the filing is asked first
        rule.filed.assert_called_once_with("0000741508", "549300WSWTEW6DURBO45", ["NV ENERGY, INC."])
        params = rule.stamp.call_args.args[1]
        assert params == {"id": "lei:549300WSWTEW6DURBO45", "url": self.FILING["source_url"]}
        assert "COALESCE(e.lei_source, 'filing')" in rule.stamp.call_args.args[0]

    def test_a_filing_that_states_the_lei_is_the_source_even_when_the_registers_agree(self):
        got, rule, write = self._run(filing=self.FILING)
        assert got == "lei:549300WSWTEW6DURBO45" and rule.stamp.called
        rule.assert_not_called()

    def test_a_write_that_landed_elsewhere_keeps_no_filing(self):
        got, rule, _ = self._run(landed="sec:0000741508", filing=self.FILING)
        assert got is None
        rule.stamp.assert_not_called()

    @pytest.mark.parametrize("node, held", [
        ({**NODE, "sec_cik": "0000741508"}, None),    # it has one
        ({**NODE, "lei_id": None}, None),             # no GLEIF record: nothing for the rule to weigh
        (NODE, "sec:0000741508"),                     # the graph holds the CIK
    ])
    def test_nothing_to_ask(self, node, held):
        got, rule, write = self._run(node=node, held=held)
        assert got is None
        rule.assert_not_called()
        write.assert_not_called()

    def test_sec_scraping_off_asks_nobody(self):
        with patch.object(rp, "_sec_enabled", return_value=False), \
             patch.object(rp, "write_from_edgar") as write:
            assert rp.attach_stated_cik(self.NODE, "lei:549300WSWTEW6DURBO45", ["0000741508"]) is None
        write.assert_not_called()


class TestUnconfirmed:
    """findings item 50: a node found by name that holds a register id, none
    of them the item's, is the item's legal entity only on its register's word."""
    LEI, CIK = "549300ZKUTPIBZLWLL89", "0000869614"

    def test_a_filer_met_by_an_item_stating_only_an_lei(self):
        assert rp.unconfirmed({"lei_id": None, "sec_cik": self.CIK}, [self.LEI], []) is True

    def test_a_gleif_node_met_by_an_item_stating_only_a_cik(self):
        assert rp.unconfirmed({"lei_id": self.LEI, "sec_cik": None}, [], [self.CIK]) is True

    def test_a_node_holding_one_of_the_items_ids_is_confirmed(self):
        assert rp.unconfirmed({"lei_id": self.LEI, "sec_cik": self.CIK}, [self.LEI], ["0000000001"]) is False
        assert rp.unconfirmed({"lei_id": None, "sec_cik": self.CIK}, [], [self.CIK]) is False

    def test_a_node_without_register_ids_or_an_item_without_ids_is_not_judged(self):
        assert rp.unconfirmed({"lei_id": None, "sec_cik": None}, [self.LEI], [self.CIK]) is False
        assert rp.unconfirmed({"lei_id": None, "sec_cik": self.CIK}, [], []) is False


class TestTheCompaniesOfALabel:
    """findings items 430 and 475: an item whose ids find no company goes to
    the one its label means, of all that share the key of the name."""
    MOVIL = ("Q482267", ["América Móvil", "America Movil"])

    def _of(self, *companies, names=MOVIL[1], countries=("MX",)):
        """The ids `companies_of_label` answers with, in its order."""
        blank = dict.fromkeys(("other_names", "country", "hq_country", "active", "wikidata_id",
                               "lei_id", "sec_cik", "companies_house_id", "register_id"))
        with patch.object(rp, "_companies", return_value=[{**blank, **c} for c in companies]) as self.graph, \
             patch("app.scraper.wikidata.item_evidence", return_value={"countries": set(countries)}) as self.evidence:
            self.found = rp.companies_of_label("Q482267", list(names))
        return [c["id"] for c in self.found]

    DUTCH = {"id": "lei:NL", "name": "América Móvil B.V.", "country": "NL", "hq_country": "NL", "lei_id": "NL"}

    def test_a_company_abroad_that_shares_the_stem_is_not_the_items(self):
        assert self._of(self.DUTCH) == []
        self.evidence.assert_called_once_with("Q482267")
        # asked for by the label, exactly and by its key, not by an alias
        assert self.graph.call_args.args == (("e.name = $v", "América Móvil"), ("e.name_normalized = $v", "america movil"))

    def test_the_label_alone_is_no_full_name(self):
        """VALE in France bears the Brazilian miner's label to the letter."""
        assert self._of({**self.DUTCH, "name": "América Móvil"}) == []

    def test_a_company_with_an_item_of_its_own_is_not_this_ones(self):
        at_home = {**self.DUTCH, "country": "MX"}
        assert self._of({**at_home, "wikidata_id": "Q1"}) == []
        assert self._of({**at_home, "wikidata_id": "Q482267"}) == ["lei:NL"]

    @pytest.mark.parametrize("company", [
        {"country": "MX"}, {"hq_country": "MX"},                               # one of the two is at home
        {"country": None, "hq_country": None},                                 # nobody knows where it is
        {"name": "América Móvil BV"},                                          # the item names the B.V. itself
        {"name": "AMX Holding", "other_names": ["America Movil B.V."]},
    ])
    def test_it_is_where_nothing_speaks_against_it(self, company):
        names = [*self.MOVIL[1], "América Móvil B.V.", "America Movil B.V."] if "name" in company else self.MOVIL[1]
        assert self._of({**self.DUTCH, **company}, names=names) == ["lei:NL"]

    def test_an_item_without_a_country_keeps_out_nobody(self):
        assert self._of(self.DUTCH, countries=()) == ["lei:NL"]

    def test_wikidata_is_asked_only_where_the_country_decides(self):
        self._of({**self.DUTCH, "country": None, "hq_country": None})
        self.evidence.assert_not_called()
        self._of(self.DUTCH, names=["América Móvil", "América Móvil B.V."])
        self.evidence.assert_not_called()
        self._of()
        self.evidence.assert_not_called()
        # two that bear the name in full: Bertelsmann, for EDGAR in China
        at_home = {**self.DUTCH, "id": "lei:MX", "country": "MX", "hq_country": "MX"}
        assert self._of(self.DUTCH, at_home, names=["América Móvil", "América Móvil B.V."]) == ["lei:MX", "lei:NL"]
        assert [c["near"][1] for c in self.found] == [False, True]
        self.evidence.assert_called_once()

    def test_the_order(self):
        """In full before the stem, at home before unknown, a register's
        before a mere name, then by name and id — whatever the database's order."""
        inc = {"id": "lei:INC", "name": "VIAVI SOLUTIONS INC.", "country": "US", "lei_id": "INC"}
        llc = {"id": "u-llc", "name": "Viavi Solutions LLC", "country": "US"}
        somewhere = {"id": "sec:3", "name": "Viavi Solutions Ltd", "sec_cik": "3"}
        german = {"id": "u-gmbh", "name": "Viavi Solutions GmbH", "country": "DE"}
        in_full = {"id": "u-full", "name": "Viavi Solutions", "country": "US"}
        want = ["u-full", "lei:INC", "u-llc", "sec:3"]
        for companies in ((inc, llc, somewhere, german, in_full), (in_full, german, somewhere, llc, inc)):
            assert self._of(*companies, names=["VIAVI Solutions"], countries=("US",)) == want
        for key in ("companies_house_id", "register_id", "sec_cik"):           # any register's
            assert self._of(llc, {**inc, "lei_id": None, key: "1"}, names=["VIAVI Solutions"], countries=("US",)) == ["lei:INC", "u-llc"]
        assert self._of({**llc, "name": "Viavi Solutions PLC"}, llc, names=["VIAVI Solutions"], countries=("US",)) == ["u-llc", "u-llc"]
        assert [c["name"] for c in self.found] == ["Viavi Solutions LLC", "Viavi Solutions PLC"]
        assert self._of({**llc, "id": "b"}, {**llc, "id": "a"}, names=["VIAVI Solutions"], countries=("US",)) == ["a", "b"]
        # two names in another script are not one name: neither has a key
        korean = {**llc, "id": "a", "name": "비아비솔루션스 유한회사", "other_names": ["Viavi Solutions YH"]}
        assert self._of(korean, inc, names=["VIAVI Solutions", "현대자동차"], countries=("US",)) == ["lei:INC", "a"]

    def test_the_nearest(self):
        at_home, register, stem = (False, False, False), (True, False, False), (True, True, True)
        def near(*places, anchor=None):
            return rp.nearest([{"id": str(i), "near": p} for i, p in enumerate(places)], anchor)
        assert near() is None and near(stem) == "0"
        assert near(at_home, register, stem) == "0"
        assert near(register, register, stem) is None                          # nobody can tell which
        assert near(register, register, stem, anchor="1") == "1"               # but the query named one
        assert near(register, register, stem, anchor="2") is None              # it stands further off
        assert near(at_home, register, anchor="1") == "0"


class TestSeveralStatedLeis:
    """findings item 61: an item stating several LEIs describes a group, and the
    group's node is its top legal entity. Barclays' Q245343 states the Bank's
    and the PLC's at equal rank; the Bank, listed first, took the item."""
    BANK, PLC = "G5GSEF7VJP5I7OUK5573", "213800LBQA1Y9L22JB70"

    def _ordered(self, leis, names=None, parents=None, record_names=None):
        parents = parents or {}
        record_names = record_names or {}
        with patch("app.scraper.legal_identity.gleif_parents",
                   side_effect=lambda lei: [{"lei": p} for p in parents.get(lei, [])]), \
             patch.object(rp, "_record_legal_names", side_effect=lambda lei: record_names.get(lei, [])):
            return rp.ordered_leis(leis, names)

    def test_the_parent_of_another_stated_lei_comes_first(self):
        got = self._ordered([self.BANK, self.PLC], ["Barclays"], parents={self.BANK: [self.PLC]})
        assert got == [self.PLC, self.BANK]

    def test_then_the_one_bearing_the_items_name_with_the_form_kept(self):
        names = ["Barclays", "Barclays PLC", "Barclays Bank"]       # the label and the aliases
        records = {self.BANK: ["BARCLAYS BANK PLC"], self.PLC: ["BARCLAYS PLC"]}
        assert self._ordered([self.BANK, self.PLC], names, record_names=records) == [self.PLC, self.BANK]
        # "Barclays Bank" is not BARCLAYS BANK PLC: the form is part of the name
        assert self._ordered([self.BANK, self.PLC], ["Barclays Bank"], record_names=records) == [self.BANK, self.PLC]

    def test_the_parent_rule_outranks_the_name(self):
        records = {self.BANK: ["BARCLAYS BANK PLC"], self.PLC: ["BARCLAYS PLC"]}
        got = self._ordered([self.PLC, self.BANK], ["Barclays Bank PLC"], parents={self.BANK: [self.PLC]},
                            record_names=records)
        assert got == [self.PLC, self.BANK]

    def test_without_a_parent_or_a_name_the_stated_order_stands(self):
        assert self._ordered([self.BANK, self.PLC], ["Barclays"]) == [self.BANK, self.PLC]
        assert self._ordered([self.BANK, self.PLC, self.BANK]) == [self.BANK, self.PLC]      # stated twice: once

    def test_a_single_lei_asks_gleif_nothing(self):
        with patch("app.scraper.legal_identity.gleif_parents") as parents, \
             patch.object(rp, "_record_legal_names") as rec:
            assert rp.ordered_leis([self.BANK], ["Barclays"]) == [self.BANK]
        assert not parents.called and not rec.called

    def test_gleif_unreadable_falls_back_to_the_stated_order(self):
        with patch("app.scraper.legal_identity.gleif_parents", side_effect=RuntimeError("down")), \
             patch.object(rp, "fetch_gleif_record", side_effect=RuntimeError("down")):
            assert rp.ordered_leis([self.BANK, self.PLC], ["Barclays PLC"]) == [self.BANK, self.PLC]

    def test_the_pointer_asks_gleif_in_that_order(self):
        with patch.object(rp, "_gleif_enabled", return_value=True), \
             patch.object(rp, "_sec_enabled", return_value=True), \
             patch.object(rp, "ordered_leis", return_value=[self.PLC, self.BANK]) as order, \
             patch.object(rp, "write_from_gleif", side_effect=["lei:PLC", "lei:BANK"]) as gl:
            assert rp.write_from_pointer([self.BANK, self.PLC], [], names=["Barclays"]) == "lei:PLC"
        order.assert_called_once_with([self.BANK, self.PLC], ["Barclays"])
        gl.assert_called_once_with(self.PLC)

    def test_a_stated_lei_on_a_filer_is_attached_in_that_order(self):
        node = {"lei_id": None, "sec_cik": "0000312069", "name": "BARCLAYS PLC"}
        with patch.object(rp, "_gleif_enabled", return_value=True), \
             patch("app.entity_resolution.resolve_entity_id", return_value=None), \
             patch("app.database.db.get_session"), \
             patch.object(rp, "ordered_leis", return_value=[self.PLC, self.BANK]) as order, \
             patch.object(rp, "write_from_gleif", return_value="sec:0000312069") as gl:
            assert rp.attach_stated_lei(node, "sec:0000312069", [self.BANK, self.PLC], ["Barclays"]) == "sec:0000312069"
        order.assert_called_once_with([self.BANK, self.PLC], ["Barclays"])
        gl.assert_called_once_with(self.PLC, candidates=["sec:0000312069"], by_name=False)

    def test_the_records_names_are_read_from_the_golden_copy_shape(self):
        with patch.object(rp, "fetch_gleif_record", return_value=rp.golden_copy_record(_api()["data"]["attributes"])):
            assert rp._record_legal_names("549300LRIF3NWCU26A80") == ["BlackRock Finance, Inc."]
        with patch.object(rp, "fetch_gleif_record", return_value=None):
            assert rp._record_legal_names("X" * 20) == []


def test_a_pointer_at_a_duplicate_registration_follows_it_to_the_live_record():
    # findings item 91: Wikidata may state a DUPLICATE LEI; its record names
    # the live one as SuccessorLEI — that is the company, written once
    dup = {"LEI": {"$": "549300YBCMRP1ZVOWM12"},
           "Entity": {"LegalName": {"$": "News Corporation"},
                      "SuccessorEntity": [{"SuccessorLEI": {"$": "549300ITS31QK8VRBQ14"}}]},
           "Registration": {"RegistrationStatus": {"$": "DUPLICATE"}}}
    live = {"LEI": {"$": "549300ITS31QK8VRBQ14"}, "Entity": {"LegalName": {"$": "NEWS CORP"},
                                                         "LegalJurisdiction": {"$": "US-DE"}},
            "Registration": {"RegistrationStatus": {"$": "ISSUED"}}}
    written = []

    class Batch:
        def entity(self, node_id, props):
            written.append(node_id)

        def flush(self):
            pass
    with patch("app.merged_ids.canonical_id", side_effect=lambda i: i), \
         patch.object(rp, "fetch_gleif_record", side_effect=lambda lei: {
             "549300YBCMRP1ZVOWM12": dup, "549300ITS31QK8VRBQ14": live}.get(lei)), \
         patch("app.scraper.graph_writer._ensure_source", return_value="gleif"), \
         patch("app.scraper.bulk_import._BatchWriter", Batch), \
         patch.object(rp, "_join_filer", return_value=None):
        assert rp.write_from_gleif("549300YBCMRP1ZVOWM12") == "lei:549300ITS31QK8VRBQ14"
    assert written == ["lei:549300ITS31QK8VRBQ14"]
    # a duplicate of a duplicate is not followed further
    with patch("app.merged_ids.canonical_id", side_effect=lambda i: i), \
         patch.object(rp, "fetch_gleif_record", return_value=dup):
        assert rp.write_from_gleif("549300YBCMRP1ZVOWM12") is None


class TestAnItemThatStatesAnothersLei:
    """findings item 429: Vale's Q583268 describes the Brazilian miner and
    states the LEI of VALE in Stains, France."""
    FRENCH = "969500FCQ8OA16R17V29"
    MINER = {"id": "lei:254900SMTWBX7RU2SR20", "name": "Vale S.A.", "other_names": None, "country": "BR", "hq_country": "BR",
             "active": True, "lei_id": "254900SMTWBX7RU2SR20", "sec_cik": "0000917851", "wikidata_id": None}
    ITEM = {"countries": {"BR"}, "isins": {"BRVALEACNOR0"}, "names": {"Vale", "CVRD", "Vale S.A."}}

    def _company(self, companies=({},), leis=(FRENCH,), ciks=(), names=("Vale",), item=None, at=("FR",), parents=(),
                 securities=None, gleif=True):
        """``companies``: the graph's, each as the miner with some fields changed;
        ``at``: where the stated LEIs' companies are, of all or by LEI."""
        with patch.object(rp, "_gleif_enabled", return_value=gleif), \
             patch.object(rp, "_of_item_or_name", return_value=[{**self.MINER, **c} for c in companies]) as self.graph, \
             patch.object(rp, "_where_lei", side_effect=lambda lei: set(at[lei] if isinstance(at, dict) else at)) as self.where, \
             patch("app.scraper.wikidata.item_evidence", return_value={**self.ITEM, **(item or {})}) as self.evidence, \
             patch("app.scraper.legal_identity.gleif_parents", return_value=[{"lei": p} for p in parents]) as self.parents, \
             patch.object(rp, "leis_of_isin", side_effect=lambda isin: set((securities or {}).get(isin, ()))):
            return rp.described_company("Q583268", list(leis), list(ciks), list(names))

    def test_the_item_is_about_the_company_at_home(self):
        assert self._company() == self.MINER["id"]
        self.graph.assert_called_once_with("Q583268", ["vale"])               # its label, as a relation brings it
        self.evidence.assert_called_once_with("Q583268")
        self.parents.assert_called_once_with(self.MINER["lei_id"])
        # its full name from the item when only the label is known, or from the caller
        assert self._company(names=["Vale", "Vale S.A."], item={"names": set()}) == self.MINER["id"]

    @pytest.mark.parametrize("case", [
        {"companies": [{"country": "KY"}]},                                    # its head office is at home
        {"companies": [{"hq_country": "CH"}]},
        {"companies": [{"country": None}]},
        {"companies": [{"name": "淡水河谷公司", "other_names": ["Vale S.A."]}]},
        {"companies": [{"wikidata_id": "Q583268"}]},                           # read before
        {"companies": [{}, {"id": "lei:X", "name": "Vale Ltda", "lei_id": "X"}]},    # another form
        {"companies": [{}, {"id": "lei:X", "country": "PT", "hq_country": "PT", "lei_id": "X"}]},
        {"companies": [{}, {"id": "lei:X", "active": False, "lei_id": "X"}]},
        {"ciks": ["0000917851"]},
        {"item": {"countries": {"BR", "CA"}}},
        {"leis": [FRENCH, "OTHER"], "at": {FRENCH: ["FR"], "OTHER": ["CH"]}},
        {"parents": ["SOMEBODY"]},
        {"securities": {"BRVALEACNOR0": ["254900SMTWBX7RU2SR20"]}},
    ])
    def test_it_still_is(self, case):
        assert self._company(**case) == self.MINER["id"]

    @pytest.mark.parametrize("case", [
        {"leis": []},
        {"gleif": False},
        {"companies": []},
        {"companies": [{"lei_id": FRENCH}]},                                   # the stated LEI is its own
        {"companies": [{}, {"id": f"lei:{FRENCH}", "lei_id": FRENCH, "wikidata_id": "Q583268"}]},
        {"companies": [{"active": False}]},                                    # it has ended: the group moved away
        {"ciks": ["0000000001"]},                                              # the item is another filer's
        {"companies": [{"sec_cik": None}], "ciks": ["0000917851"]},
        {"at": ["BR"]}, {"at": ["KY", "BR"]},                                  # two companies of one name at home
        {"at": []},                                                            # GLEIF does not know the LEI
        {"leis": [FRENCH, "OTHER"], "at": {FRENCH: ["FR"], "OTHER": ["BR"]}},
        {"leis": [FRENCH, "OTHER"], "at": {FRENCH: ["FR"], "OTHER": []}},
    ])
    def test_nothing_is_asked_without_a_doubt(self, case):
        assert self._company(**case) is None
        self.evidence.assert_not_called()

    @pytest.mark.parametrize("case", [
        {"item": {"countries": set()}},
        {"item": {"countries": {"AR"}}},
        {"item": {"countries": {"BR", "FR"}}},                                 # a group at home in both
        {"item": {"names": {"Vale", "CVRD"}}},                                 # a brand is nobody's full name
        {"companies": [{"name": "Vale", "other_names": ["CVRD"]}]},
        {"companies": [{}, {"id": "lei:X", "lei_id": "X"}]},                   # two like it
        {"parents": ["SOMEBODY", FRENCH]},                                     # the head of its group
        {"securities": {"BRVALEACNOR0": [FRENCH]}},                            # the shares are that company's
        {"leis": [FRENCH, "OTHER"], "securities": {"BRVALEACNOR0": ["OTHER"]}},
    ])
    def test_the_stated_lei_stands_where_the_evidence_does_not_tell(self, case):
        assert self._company(**case) is None

    def test_gleif_is_not_asked_where_no_company_bears_the_name(self):
        assert self._company(companies=[]) is None
        self.where.assert_not_called()

    def test_a_question_that_was_lost_decides_nothing(self):
        with patch.object(rp, "_gleif_enabled", return_value=True), \
             patch.object(rp, "_of_item_or_name", return_value=[self.MINER]), patch.object(rp, "_where_lei", return_value={"FR"}), \
             patch("app.scraper.wikidata.item_evidence", side_effect=httpx.ReadTimeout("slow")), pytest.raises(httpx.ReadTimeout):
            rp.described_company("Q583268", [self.FRENCH], [], ["Vale"])

    def test_whose_security_a_number_is(self):
        def answer(status=200, rows=()):
            return httpx.Response(status, json={"data": [{"id": r} for r in rows]}, request=httpx.Request("GET", "https://api.gleif.org/x"))
        with patch("httpx.get", return_value=answer(rows=["724500GJBUL3D9TW9Y18"])) as get:
            assert rp.leis_of_isin("NL0015000IY2") == {"724500GJBUL3D9TW9Y18"}
        assert get.call_args.args == ("https://api.gleif.org/api/v1/lei-records",)
        assert get.call_args.kwargs["params"] == {"filter[isin]": "NL0015000IY2"}
        with patch("httpx.get", return_value=answer()):
            assert rp.leis_of_isin("BRVALEACNOR0") == set()
        with patch("httpx.get", return_value=answer(503)), pytest.raises(httpx.HTTPStatusError):
            rp.leis_of_isin("BRVALEACNOR0")

    def test_where_an_leis_company_is(self):
        """In the graph; else as GLEIF's record would write it: the country of
        its register, and of its head office."""
        with patch("app.db.arcadedb.run_sql", return_value=[{"country": "KY", "hq_country": "HK"}]), \
             patch.object(rp, "fetch_gleif_record") as fetch:
            assert rp._where_lei("X") == {"KY", "HK"}
        fetch.assert_not_called()
        # two companies nobody knows a head office of are not in one place for that
        assert rp._where({"country": "BR", "hq_country": None}) == {"BR"} and rp._where({"country": None}) == set()
        record = _api()["data"]["attributes"]
        record["entity"]["jurisdiction"] = "KY"
        with patch("app.db.arcadedb.run_sql", return_value=[]):
            with patch.object(rp, "fetch_gleif_record", return_value=rp.golden_copy_record(record)):
                assert rp._where_lei("549300LRIF3NWCU26A80") == {"KY", "US"}
            with patch.object(rp, "fetch_gleif_record", return_value=None):
                assert rp._where_lei("X") == set()
