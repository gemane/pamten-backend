"""The entity dedup's LEI bridge (`maintenance._bridge_sec_lei`): a same-name
group with an LEI-only node and a CIK-only EDGAR filer shares no hard id, so
the merge left it for review — Unilever's Companies House node and EDGAR's
UNILEVER PLC after the 2026-10-26 rebuild. Where the filer's own filings
state the LEI, the CIK node takes it and the ordinary merge folds the pair."""
from unittest.mock import patch

import pytest

from app.config import settings
from app.scraper import maintenance

LEI = "549300MKFYEKVRWML317"
URL = "https://www.sec.gov/Archives/edgar/data/217410/000021741023000039/a991-directorpdmrshareho.htm"


def members():
    return [{"id": "gb-coh:00041424", "name": "Unilever Plc", "lei_id": LEI, "sec_cik": None, "cred": 90},
            {"id": "sec:0000217410", "name": "UNILEVER PLC", "lei_id": None, "sec_cik": "0000217410", "cred": 98}]


@pytest.fixture(autouse=True)
def _no_edgar():
    # the registers' own word (legal_identity) asks EDGAR: never from a unit test
    with patch("app.scraper.legal_identity.filer_facts", return_value=None), \
         patch("app.scraper.maintenance.one_owns_the_other", return_value=False):
        yield


@pytest.fixture
def flags_on():
    with patch.object(settings, "SCRAPER_ENABLED", True), \
         patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
        yield


class TestTheBridge:
    def test_a_confirmed_lei_goes_onto_the_filer_node(self):
        writes = []
        group = members()
        with patch("app.scraper.sec_lei.confirm_filer_lei", return_value={"source_url": URL}) as confirm, \
             patch.object(maintenance, "run_command", side_effect=lambda q, p=None: writes.append(p)):
            joined = maintenance._bridge_sec_lei(group, set())
        confirm.assert_called_once_with("0000217410", LEI, ["UNILEVER PLC", "Unilever Plc"])
        assert writes == [{"id": "sec:0000217410", "lei": LEI, "url": URL, "why": "filing"}]
        assert joined == [{"cik_id": "sec:0000217410", "lei_id": LEI, "lei_node_id": "gb-coh:00041424",
                           "name": "UNILEVER PLC", "source_url": URL}]
        assert maintenance._group_confidence(group) == "definitive"

    def test_unstated_the_registers_decide(self):
        # NYT states its LEI in no filing: name, place and the 2021 address agree
        from app.scraper.legal_identity import Filer
        writes = []
        nyt = [{"id": "lei:529900J1WEMMIW7BOH57", "name": "New York Times Co.", "lei_id": "529900J1WEMMIW7BOH57",
                "sec_cik": None, "cred": 92},
               {"id": "sec:0000071691", "name": "NEW YORK TIMES CO", "lei_id": None, "sec_cik": "0000071691",
                "cred": 98}]
        gleif = {"name": "New York Times Co.", "lei_id": "529900J1WEMMIW7BOH57", "country": "US"}
        with patch("app.scraper.sec_lei.confirm_filer_lei", return_value=None), \
             patch("app.scraper.legal_identity.filer_facts",
                   return_value=Filer("0000071691", "NEW YORK TIMES CO", home="US-NY")), \
             patch("app.scraper.legal_identity.same_legal_entity", return_value=("join", "name+country+address@2021-07-16")) as rule, \
             patch.object(maintenance, "run_sql", return_value=[gleif]), \
             patch.object(maintenance, "run_command", side_effect=lambda q, p=None: writes.append(p)):
            joined = maintenance._bridge_sec_lei(nyt, set())
        assert rule.call_args.args[0] == gleif
        assert writes == [{"id": "sec:0000071691", "lei": "529900J1WEMMIW7BOH57", "url": None,
                           "why": "name+country+address@2021-07-16"}]
        assert joined[0]["evidence"] == "name+country+address@2021-07-16"

    def test_unstated_and_refused_writes_nothing(self):
        from app.scraper.legal_identity import Filer
        with patch("app.scraper.sec_lei.confirm_filer_lei", return_value=None), \
             patch("app.scraper.legal_identity.filer_facts", return_value=Filer("0000217410", "UNILEVER PLC")), \
             patch("app.scraper.legal_identity.same_legal_entity", return_value=("refuse", "registered NL, filer GB")), \
             patch.object(maintenance, "run_sql", return_value=[{"name": "Unilever Plc"}]), \
             patch.object(maintenance, "run_command") as write:
            assert maintenance._bridge_sec_lei(members(), set()) == []
        write.assert_not_called()

    def test_not_confirmed_writes_nothing(self):
        group = members()
        with patch("app.scraper.sec_lei.confirm_filer_lei", return_value=None), \
             patch.object(maintenance, "run_command") as write:
            assert maintenance._bridge_sec_lei(group, set()) == []
        write.assert_not_called()
        assert maintenance._group_confidence(group) == "low"

    def test_a_pair_kept_apart_is_never_asked(self):
        with patch("app.scraper.sec_lei.confirm_filer_lei") as confirm:
            kept = {frozenset(("gb-coh:00041424", "sec:0000217410"))}
            assert maintenance._bridge_sec_lei(members(), kept) == []
        confirm.assert_not_called()

    def test_a_dry_run_writes_nothing_but_reports(self):
        with patch("app.scraper.sec_lei.confirm_filer_lei", return_value={"source_url": URL}), \
             patch.object(maintenance, "run_command") as write:
            assert len(maintenance._bridge_sec_lei(members(), set(), apply=False)) == 1
        write.assert_not_called()

    def test_nodes_holding_both_or_neither_id_are_no_candidates(self):
        group = [{"id": "a", "lei_id": LEI, "sec_cik": "0000217410"}, {"id": "b"}]
        with patch("app.scraper.sec_lei.confirm_filer_lei") as confirm:
            assert maintenance._bridge_sec_lei(group, set()) == []
        confirm.assert_not_called()

    def test_the_checks_per_group_are_capped(self):
        group = [{"id": f"l{i}", "lei_id": f"L{i}", "name": "x"} for i in range(4)] + \
                [{"id": f"c{i}", "sec_cik": f"{i}", "name": "x"} for i in range(4)]
        with patch("app.scraper.sec_lei.confirm_filer_lei", return_value=None) as confirm:
            maintenance._bridge_sec_lei(group, set())
        assert confirm.call_count == maintenance._SEC_LEI_PAIRS_PER_GROUP


class TestScopedDedup:
    def _run(self, confirmed):
        merges = []
        rows = {"SELECT name_normalized": [{"n": "unilever"}]}

        def sql(q, params=None):
            for k, v in rows.items():
                if q.startswith(k):
                    return v
            return members()
        with patch.object(maintenance, "run_sql", side_effect=sql), \
             patch.object(maintenance, "_not_duplicate_pairs", return_value=set()), \
             patch.object(maintenance, "run_command"), \
             patch("app.scraper.sec_lei.confirm_filer_lei", return_value=confirmed) as confirm, \
             patch.object(maintenance, "_apply_entity_merge", side_effect=lambda d, k: merges.append((d["id"], k["id"]))):
            out = maintenance.deduplicate_entities_for(["sec:0000217410"])
        return out, merges, confirm

    def test_a_confirmed_pair_merges(self, flags_on):
        out, merges, _ = self._run({"source_url": URL})
        assert merges == [("gb-coh:00041424", "sec:0000217410")]     # higher credibility survives
        assert out["entities_merged"] == 1 and len(out["lei_bridged"]) == 1

    def test_an_unconfirmed_pair_stays_for_review(self, flags_on):
        out, merges, _ = self._run(None)
        assert merges == [] and out["needs_review"] == 1

    def test_scraping_off_asks_nobody(self):
        with patch.object(settings, "SCRAPER_ENABLED", False):
            out, merges, confirm = self._run({"source_url": URL})
        confirm.assert_not_called()
        assert merges == [] and out["needs_review"] == 1


class TestTheWholeDatabase:
    def test_each_filer_is_tried_against_its_name(self, flags_on):
        def sql(q, params=None):
            if "sec_cik IS NOT NULL AND lei_id IS NULL" in q:
                return [{"id": "sec:0000217410", "name": "UNILEVER PLC", "name_normalized": "unilever",
                         "sec_cik": "0000217410"},
                        {"id": "sec:0000320193", "name": "Apple Inc.", "name_normalized": "apple",
                         "sec_cik": "0000320193"}]
            if "CONTAINSTEXT" in q or "name_normalized >= :a" in q:
                return []                               # no partner by another name or a form written out
            assert params == {"nn": "unilever"} or params == {"nn": "apple"}
            return [members()[0]] if params["nn"] == "unilever" else []
        with patch.object(maintenance, "run_sql", side_effect=sql), \
             patch.object(maintenance, "run_command"), \
             patch("app.scraper.sec_lei.confirm_filer_lei", return_value={"source_url": URL}) as confirm:
            joined = maintenance.bridge_sec_lei_pairs(set())
        confirm.assert_called_once()                   # Apple has no LEI-only namesake
        assert [j["cik_id"] for j in joined] == ["sec:0000217410"]

    def test_a_partner_by_its_other_name(self, flags_on):
        # Tencent's GLEIF legal name is Chinese; "Tencent Holdings Limited" is an other name
        def sql(q, params=None):
            if "sec_cik IS NOT NULL AND lei_id IS NULL" in q:
                return [{"id": "sec:0001293451", "name": "Tencent Holdings Ltd",
                         "name_normalized": "tencent holdings", "sec_cik": "0001293451"}]
            if "CONTAINSTEXT" in q:
                assert params == {"q": "tencent holdings"}
                return [{"id": "lei:254900N4SLUMW4XUYY11", "name": "騰訊控股有限公司", "lei_id": "254900N4SLUMW4XUYY11",
                         "sec_cik": None, "other_names": ["Tencent Holdings Limited"]},
                        {"id": "lei:OTHER", "name": "Tencent Music", "lei_id": "OTHER", "sec_cik": None,
                         "other_names": ["Tencent Music Entertainment Group"]}]
            return []
        seen = []
        with patch.object(maintenance, "run_sql", side_effect=sql), \
             patch.object(maintenance, "_bridge_sec_lei", side_effect=lambda m, k: seen.append(m) or []):
            maintenance.bridge_sec_lei_pairs(set())
        assert [m["id"] for m in seen[0]] == ["sec:0001293451", "lei:254900N4SLUMW4XUYY11"]

    @staticmethod
    def _form_sql(filers, nodes, ranges):
        def sql(q, params=None):
            if "sec_cik IS NOT NULL AND lei_id IS NULL" in q:
                return filers
            if "name_normalized >= :a" in q:
                ranges.append((params["a"], params["b"]))
                return [dict(n) for n in nodes if params["a"] <= n["name_normalized"] < params["b"]]
            return []
        return sql

    @pytest.mark.parametrize("edgar, key, gleif, gleif_key, code", [
        # findings item 267: the key keeps a Swedish "ab"
        ("INVESTOR AB", "investor ab", "Investor Aktiebolag", "investor aktiebolag", "XJHM"),
        # findings item 292: the key drops "gmbh", "ag" — the form is read off the name as written
        ("Robert Bosch GmbH", "robert bosch", "Robert Bosch Gesellschaft mit beschränkter Haftung",
         "robert bosch gesellschaft mit beschrankter haftung", "2HBR"),
        ("MUSTER AG", "muster", "Muster Aktiengesellschaft", "muster aktiengesellschaft", "6QQB"),
        ("Muster, A.G.", "muster", "Muster Aktiengesellschaft", "muster aktiengesellschaft", "6QQB"),
    ])
    def test_a_partner_whose_name_writes_the_form_out(self, flags_on, edgar, key, gleif, gleif_key, code):
        filers = [{"id": "sec:1", "name": edgar, "name_normalized": key, "sec_cik": "1"}]
        nodes = [{"id": "lei:A", "name": gleif, "lei_id": "A", "sec_cik": None, "name_normalized": gleif_key,
                  "legal_form_code": code},
                 # the same words under a code the abbreviation does not stand for
                 {"id": "lei:B", "name": gleif, "lei_id": "B", "sec_cik": None, "name_normalized": gleif_key,
                  "legal_form_code": "XTIQ"},
                 # a longer name that only begins alike
                 {"id": "lei:C", "name": gleif.replace(" ", " Holding ", 1), "lei_id": "C", "sec_cik": None,
                  "name_normalized": gleif_key.replace(" ", " holding ", 1), "legal_form_code": code}]
        seen, ranges = [], []
        with patch.object(maintenance, "run_sql", side_effect=self._form_sql(filers, nodes, ranges)), \
             patch.object(maintenance, "_bridge_sec_lei", side_effect=lambda m, k: seen.append(m) or []):
            maintenance.bridge_sec_lei_pairs(set())
        [(low, high)] = ranges                                     # one lookup, whatever the forms
        assert low.endswith(" ") and high == low[:-1] + "!"        # the keys that begin with the name, no others
        assert [m["id"] for m in seen[0]] == ["sec:1", "lei:A"]
        assert set(seen[0][1]) == {"id", "name", "lei_id", "sec_cik"}

    @pytest.mark.parametrize("edgar, key", [("AB", "ab"), ("Investor Holdings", "investor holdings"),
                                            ("Investor", "investor")])
    def test_a_name_that_ends_in_no_form_asks_for_none(self, flags_on, edgar, key):
        filers = [{"id": "sec:1", "name": edgar, "name_normalized": key, "sec_cik": "1"}]
        ranges = []
        with patch.object(maintenance, "run_sql", side_effect=self._form_sql(filers, [], ranges)):
            assert maintenance.bridge_sec_lei_pairs(set()) == []
        assert ranges == []

    def test_a_node_already_paired_by_its_name_is_not_paired_twice(self, flags_on):
        filer = {"id": "sec:1", "name": "INVESTOR AB", "name_normalized": "investor ab", "sec_cik": "1"}
        node = {"id": "lei:A", "name": "Investor Aktiebolag", "lei_id": "A", "sec_cik": None,
                "name_normalized": "investor aktiebolag", "legal_form_code": "XJHM"}
        with patch.object(maintenance, "run_sql", side_effect=self._form_sql([filer], [node], [])):
            assert maintenance._partners_by_form_name(filer, {"lei:A"}) == []
            assert [p["id"] for p in maintenance._partners_by_form_name(filer, set())] == ["lei:A"]

    def test_scraping_off_reads_nothing(self):
        with patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", False), \
             patch.object(maintenance, "run_sql") as sql:
            assert maintenance.bridge_sec_lei_pairs() == []
        sql.assert_not_called()

    def test_the_full_dedup_bridges_before_it_groups(self, flags_on):
        order = []
        with patch.object(maintenance, "_not_duplicate_pairs", return_value=set()), \
             patch.object(maintenance, "bridge_sec_lei_pairs", side_effect=lambda k: order.append("bridge") or []), \
             patch.object(maintenance, "bridge_psc_gleif_pairs", side_effect=lambda k: order.append("psc") or []), \
             patch.object(maintenance, "_duplicate_keys", side_effect=lambda p: order.append(p) or []), \
             patch.object(maintenance, "_former_register_groups", return_value=[]):
            out = maintenance.deduplicate_entities(limit=None)
        assert order[:2] == ["bridge", "psc"] and "lei_id" in order     # both bridges before the grouping
        assert out["lei_bridged"] == []


class TestTheCorporatePscBridge:
    """`_bridge_psc_gleif` asks the rule of every same-name GLEIF record and
    joins only when exactly one entity agrees (findings item 25)."""

    PSC = {"id": "chpsc:03230337:x", "name": "Berkshire Hathaway Inc.", "country": "US", "jurisdiction_code": "US-DE",
           "reg_street": "3555 Farnam Street", "reg_city": "Omaha", "reg_postcode": "68131"}

    @staticmethod
    def gleif(lei, status="ISSUED", **kw):
        return {"id": f"lei:{lei}", "name": "BERKSHIRE HATHAWAY INC", "lei_id": lei, "jurisdiction_code": "US-DE",
                "country": "US", "gleif_registration_status": status,
                "hq_street": "3555 Farnam Street, Suite 1440", "hq_city": "Omaha", "hq_postcode": "68131", **kw}

    def _run(self, gleifs, since=("2016-04-06",), parents=()):
        rows = {self.PSC["id"]: self.PSC, **{g["id"]: g for g in gleifs}}
        writes = []
        with patch.object(maintenance, "run_sql", side_effect=lambda q, p=None: [rows[p["id"]]]), \
             patch.object(maintenance, "run_query", side_effect=lambda q, p=None: [{"since": d} for d in since]
                          if "r.since" in q else [{"id": f"lei:{x}"} for x in parents]), \
             patch.object(maintenance, "run_command", side_effect=lambda q, p=None: writes.append(p)):
            members = [{"id": self.PSC["id"], "name": self.PSC["name"], "lei_id": None},
                       *({"id": g["id"], "name": g["name"], "lei_id": g["lei_id"]} for g in gleifs)]
            joined = maintenance._bridge_psc_gleif(members, set())
        return [j["lei_id"] for j in joined], writes

    def test_one_record_agrees(self):
        joined, writes = self._run([self.gleif("A")])
        assert joined == ["A"] and writes[0]["lei"] == "A"

    def test_a_duplicate_registration_gives_way(self):
        assert self._run([self.gleif("A", "DUPLICATE"), self.gleif("B")])[0] == ["B"]
        assert self._run([self.gleif("A", "RETIRED"), self.gleif("B", "LAPSED")])[0] == ["B"]

    def test_a_lone_retired_record_still_joins(self):
        assert self._run([self.gleif("A", "RETIRED")])[0] == ["A"]

    def test_two_entities_agree_no_join(self):
        # a bank and its branch, one name and one building
        joined, writes = self._run([self.gleif("A"), self.gleif("B")])
        assert joined == [] and writes == []

    def test_the_notice_date_is_the_earliest_holding(self):
        # the KKR trap: the GLEIF entity was born after the PSC was notified
        assert self._run([self.gleif("A", incorporated_on="2021-07-01")], since=("2022-01-01", "2019-03-04"))[0] == []
        assert self._run([self.gleif("A", incorporated_on="2021-07-01")], since=("2022-01-01",))[0] == ["A"]
        assert self._run([self.gleif("A", incorporated_on="2021-07-01")], since=())[0] == ["A"]

    def test_gleifs_parent_link_stands_in_for_the_building(self):
        # the filer wrote the Tokyo address in English, GLEIF in Japanese
        far = self.gleif("A", hq_street="1-1 Marunouchi", hq_city="Tokyo", hq_postcode="100")
        assert self._run([far])[0] == []
        joined, writes = self._run([far], parents=("A",))
        assert joined == ["A"] and writes[0]["why"] == "name+place+subsidiary"

    def test_the_parent_gleif_names_beats_a_same_name_branch(self):
        # BNP Paribas: the head office and its branch, one name, one building
        assert self._run([self.gleif("A"), self.gleif("B")], parents=("B",))[0] == ["B"]

    def test_gleif_naming_another_record_vetoes_the_join(self):
        # the record that agreed is not the one GLEIF names as the owner
        other = self.gleif("B", jurisdiction_code="US-NV")      # GLEIF's parent, but another place
        joined, writes = self._run([self.gleif("A"), other], parents=("B",))
        assert joined == [] and writes == []

    def test_a_parent_of_another_name_vetoes_nothing(self):
        # an intermediate holding is GLEIF's parent: it is no member of this name
        assert self._run([self.gleif("A")], parents=("ZZZ",))[0] == ["A"]


class TestOwnersAreTwoEntities:
    """Findings item 94: a pair one of which owns the other is never joined."""

    def test_a_filer_owning_the_lei_node_is_never_asked(self):
        from app.scraper.maintenance import _bridge_sec_lei
        with patch("app.scraper.maintenance.one_owns_the_other", return_value=True), \
             patch("app.scraper.sec_lei.confirm_filer_lei") as confirm:
            assert _bridge_sec_lei(members(), set()) == []
        confirm.assert_not_called()

    def test_a_psc_owning_the_gleif_node_is_never_compared(self):
        from app.scraper.maintenance import _bridge_psc_gleif
        pair = [{"id": "chpsc:abc", "name": "SIRIUS XM HOLDINGS INC.", "lei_id": None},
                {"id": "lei:54930055RWDMVXAGZK98", "name": "SIRIUS XM INC.", "lei_id": "54930055RWDMVXAGZK98"}]
        with patch("app.scraper.maintenance.one_owns_the_other", return_value=True), \
             patch("app.scraper.maintenance.run_sql", return_value=[{"name": "SIRIUS XM HOLDINGS INC."}]), \
             patch("app.scraper.maintenance.run_query", return_value=[]), \
             patch("app.scraper.legal_identity.psc_same_legal_entity") as rule:
            assert _bridge_psc_gleif(pair, set()) == []
        rule.assert_not_called()
