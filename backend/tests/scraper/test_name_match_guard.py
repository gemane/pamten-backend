"""The name key the SEC name-match guard compares EDGAR's name with
(graph_writer._name_key / _not_this_filer, 2026-10-29)."""
from unittest.mock import MagicMock, patch

import pytest

from app.scraper.graph_writer import (_filer_as_registered, _form_disagrees, _has_legal_form, _name_key, _outdated,
                                      _not_this_filer)


@pytest.mark.parametrize("a,b", [
    ("The Coca-Cola Company", "COCA COLA CO"),
    ("Amazon.com, Inc.", "AMAZON COM INC"),
    ("Bank of America Corporation", "BANK OF AMERICA CORP /DE/"),
    ("Toyota Motor Corporation", "TOYOTA MOTOR CORP/"),
    ("Société Générale", "SOCIETE GENERALE"),
    ("BlackRock, Inc.", "Blackrock, Inc."),
    ("Baillie Gifford & Co", "Baillie Gifford and Company"),
    ("JPMorgan Chase & Co.", "JPMorgan Chase"),
    # findings items 12 and 13 (2026-10-30)
    ("Blackstone L.P.", "BLACKSTONE LP"),
    ("Blackstone L.P", "Blackstone"),
    ("Siemens Beteiligungen GmbH & Co. KG", "SIEMENS BETEILIGUNGEN"),
    ("Henkel AG & Co. KGaA", "Henkel"),
    ("Robert Bosch GmbH", "ROBERT BOSCH"),
    ("U.S. Bancorp", "US BANCORP"),
    ("Toyota Motor Co., Ltd.", "TOYOTA MOTOR CORP"),
    ("Anheuser-Busch InBev SA/NV", "ANHEUSER-BUSCH INBEV"),
    # the EDGAR name search's exact-name rule (findings item 63)
    ("Nestlé", "NESTLE SA"),
    ("Nestlé", "NESTLE SA /FI"),                    # EDGAR's foreign-issuer tag
    ("Samsung Electronics", "SAMSUNG ELECTRONICS CO LTD /FI"),
    ("Bertelsmann SE", "Bertelsmann SE & Co. KGaA"),
    ("Tencent Holdings Ltd", "Tencent Holdings Limited"),
])
def test_spellings_of_one_name_agree(a, b):
    assert _name_key(a) == _name_key(b)


def test_the_key_is_the_mappers():
    # one key for the writer and the EDGAR name search (findings item 63)
    from app.scraper.mapper import name_key
    assert _name_key is name_key


@pytest.mark.parametrize("name,key", [
    ("NV ENERGY, INC.", ("nv", "energy")),
    ("Innovex Co-Invest Fund, L.P.", ("innovex", "co", "invest", "fund")),
    ("The Limited", ("limited",)),
    ("AB Volvo", ("ab", "volvo")),
])
def test_a_form_or_the_inside_a_name_stays(name, key):
    assert _name_key(name) == key


@pytest.mark.parametrize("a,b", [
    ("BlackRock, Inc.", "BlackRock Finance, Inc."),
    ("Tencent", "Tencent Music Entertainment Group"),
    ("Baillie Gifford & Co", "BAILLIE GIFFORD FUNDS"),
    ("Procter & Gamble", "Procter Gamble"),
    ("KG Mobility Corp", "Mobility Corp"),          # KG is a legal form only at the end
    # so is every other form (findings item 5, 2026-10-30)
    ("NV ENERGY, INC.", "ENERGY FUELS INC"),
    ("NV Energy", "Energy"),
    # a holding, a subsidiary abroad: the type-free name search lists them
    # beside the company (findings item 63)
    ("Nestlé", "NESTLE HOLDINGS INC"),
    ("MFS Investment Management", "MFS Investment Management K.K."),
    ("MFS Investment Management", "MFS INVESTMENT MANAGEMENT CANADA LTD"),
])
def test_another_word_is_another_company(a, b):
    assert _name_key(a) != _name_key(b)


def _session(**node):
    s = MagicMock()
    s.run.return_value.single.return_value = {"name": None, "other": None, "cik": None, "lei": None, **node}
    return s


class TestNotThisFiler:
    def test_edgars_other_name(self):
        with patch("app.scraper.sec_filer.fetch_filer_name", return_value="BlackRock Finance, Inc."):
            why = _not_this_filer(_session(name="BlackRock, Inc."), "n", "0001364742", None, None)
        assert why == "EDGAR names CIK 0001364742 'BlackRock Finance, Inc.'"

    def test_a_register_other_name_agrees(self):
        s = _session(name="삼성전자(주)", other=["Samsung Electronics Co., Ltd."])
        assert _not_this_filer(s, "n", "0000000001", None, "SAMSUNG ELECTRONICS CO LTD") is None

    def test_another_id_needs_no_request(self):
        with patch("app.scraper.sec_filer.fetch_filer_name") as fetch:
            assert _not_this_filer(_session(cik="0000000002"), "n", "0000000001", None, None) \
                == "it carries CIK 0000000002"
            assert _not_this_filer(_session(lei="B" * 20), "n", None, "A" * 20, None) \
                == f"it carries LEI {'B' * 20}"
        fetch.assert_not_called()

    def test_the_same_id_in_another_spelling_is_the_same(self):
        # a bare CIK stored before 2026-10-26, a lower-case LEI
        assert _not_this_filer(_session(name="Meta Platforms, Inc.", cik="1326801"), "n",
                               "0001326801", None, "META PLATFORMS INC") is None
        assert _not_this_filer(_session(lei="a" * 20), "n", None, "A" * 20, None) is None

    def test_an_lei_alone_asks_edgar_nothing(self):
        with patch("app.scraper.sec_filer.fetch_filer_name") as fetch:
            assert _not_this_filer(_session(name="X"), "n", None, "A" * 20, None) is None
        fetch.assert_not_called()

    def test_edgar_silent_means_the_match_stands(self):
        with patch("app.scraper.sec_filer.fetch_filer_name", return_value=None):
            assert _not_this_filer(_session(name="X"), "n", "0000000001", None, None) is None


class TestFilerAsRegistered:
    """A filing spells the name its filer had then; the node takes the name in
    force and the dated former names (2026-10-30)."""
    SUB = {"name": "BlackRock Finance, Inc.",
           "formerNames": [{"name": "BlackRock Inc.", "to": "2024-09-26T00:00:00.000Z"},
                           {"name": "BlackRock, Inc.", "to": "2006-10-05T00:00:00.000Z"}]}

    def test_an_old_spelling_gives_edgars_name_and_the_former_names(self):
        with patch("app.scraper.sec_client._submissions", return_value=self.SUB):
            assert _filer_as_registered("0001364742") == (
                "BlackRock Finance, Inc.", ["BlackRock Inc.|2024-09-26", "BlackRock, Inc.|2006-10-05"])

    def test_edgar_unreachable_leaves_the_filings_name(self):
        with patch("app.scraper.sec_client._submissions", side_effect=RuntimeError("down")):
            assert _filer_as_registered("0001364742") is None

    def test_who_files_with_others_is_no_part_of_the_name(self):
        cox = {"name": "COX ENTERPRISES INC ET AL", "formerNames": [{"name": "COX ENTERPRISES INC", "to": "1994-05-02T00:00:00.000Z"}]}
        with patch("app.scraper.sec_client._submissions", return_value=cox):
            now = _filer_as_registered("0000025232")
        assert now[0] == "COX ENTERPRISES INC"
        assert not _outdated("Cox Enterprises, Inc.", now)      # the name it has, though EDGAR lists it as a former one too

    @pytest.mark.parametrize("filed, now, gave_up, outdated", [
        # dev's names of 2026-12-29 beside EDGAR's record (findings item 371)
        ("IAC/INTERACTIVECORP", "Match Group, Inc.", ["IAC/INTERACTIVECORP|2020-07-01"], True),
        ("Expedia, Inc.", "Expedia Group, Inc.", ["EXPEDIA INC|2018-03-20"], True),
        ("Churchill Capital Corp X", "Infleqtion, Inc.", ["Churchill Capital Corp X/Cayman|2026-02-18"], True),
        # a security's title on a cover page, its class behind it, cut at 28 letters
        ("BIGLARI HOLDINGS INC-B", "Biglari Holdings Inc.", ["NBHSA Inc.|2018-04-02"], True),
        ("FIGMA INC-CL A", "Figma, Inc.", [], True),
        ("BOX INC - CLASS A", "BOX INC", [], True),
        ("HMH HOLDING INC CL-A", "HMH Holding Inc", [], True),
        ("SHOALS TECHNOLOGIES GROUP -A", "Shoals Technologies Group, Inc.", [], True),
        ("CROWN RESERVE ACQUISITI-CL A", "Crown Reserve Acquisition Corp. I", [], True),
        ("OFFICE PROPERTIES INCOME TRU", "OFFICE PROPERTIES INCOME TRUST", [], True),
        ("Ellsworth Growth and Income", "ELLSWORTH GROWTH & INCOME FUND LTD", [], True),
        # another spelling, another party under the number, a name the record has not learnt
        ("BLACKROCK FINANCE INC", "BlackRock Finance, Inc.", ["BlackRock Inc.|2024-09-26"], False),
        ("WYNDHAM HOTELS AND RESORTS INC", "WYNDHAM HOTELS & RESORTS, INC.", [], False),
        ("Avantor Inc", "Avantor Performance Materials Holdings S.A.", [], False),
        ("The Jane Roe Living Trust", "ROE JANE", [], False),
        ("Peak XV Partners Investments V", "SCI Investments V", [], False),
        ("Partners Group Series Access II, LLC, Series 61", "Partners Group Series Access II, LLC", [], False),
        ("-A", "Alphabet Inc.", [], False),
    ])
    def test_a_name_given_up_or_cut_short(self, filed, now, gave_up, outdated):
        assert _outdated(filed, (now, gave_up)) is outdated


@pytest.mark.parametrize("name,key", [
    ("Domino's Pizza, Inc.", ("dominos", "pizza")),
    ("Domino’s Pizza, Inc.", ("dominos", "pizza")),
    ("DOMINOS PIZZA INC", ("dominos", "pizza")),
    ("McDonald's Corp", ("mcdonalds",)),
    ("McDonald’s Corp", ("mcdonalds",)),
])
def test_an_apostrophe_is_dropped_not_a_word_break(name, key):
    # the split turned the straight one into a stray "s" word (2026-10-30)
    assert _name_key(name) == key


class TestAGleifNodeMetByAFilersName:
    """A node that carries an LEI and no CIK, found by an EDGAR filer's name:
    the registers decide (`legal_identity`, findings item 4)."""

    def _lei_node(self, **extra):
        return _session(name="Domino's Pizza LLC", lei="254900BIRZMWFO44TO04", **extra)

    def test_the_rule_refuses_the_llc(self):
        from app.scraper import graph_writer
        from app.scraper.legal_identity import Filer
        with patch("app.scraper.sec_lei.confirm_filer_lei", return_value=None), \
             patch("app.scraper.legal_identity.filer_facts", return_value=Filer("0001286681", "DOMINOS PIZZA INC")), \
             patch("app.scraper.legal_identity.same_legal_entity",
                   return_value=("refuse", "legal name differs")) as rule:
            why = _not_this_filer(self._lei_node(), "lei:254900BIRZMWFO44TO04", "0001286681", None, None)
        assert why == "its GLEIF record is not filer 0001286681: legal name differs"
        assert rule.call_args.args[1].name == "DOMINOS PIZZA INC"
        assert ("lei:254900BIRZMWFO44TO04", "0001286681") not in graph_writer._JOINED

    def test_a_join_is_remembered_for_the_write(self):
        from app.scraper import graph_writer
        from app.scraper.legal_identity import Filer
        with patch("app.scraper.sec_lei.confirm_filer_lei", return_value=None), \
             patch("app.scraper.legal_identity.filer_facts", return_value=Filer("0001286681", "DOMINOS PIZZA INC")), \
             patch("app.scraper.legal_identity.same_legal_entity", return_value=("join", "name+place")):
            assert _not_this_filer(self._lei_node(), "lei:INC", "0001286681", None, None) is None
        assert graph_writer._JOINED.pop(("lei:INC", "0001286681")) == ("name+place", None)

    def test_the_filers_own_filing_joins_before_the_registers_are_asked(self):
        """findings item 64: Capital Ventures International's 13G write met its
        GLEIF node by name; the registers called the record weak and refused,
        while the filer's N-PX states the LEI — the bridge merged the twin
        twelve seconds later. The filing is asked first, and is the evidence."""
        from app.scraper import graph_writer
        hit = {"cik": "0001011712", "lei": "PIRK3IP22W3DKV63YG19", "form": "N-PX",
               "source_url": "https://www.sec.gov/Archives/edgar/data/1011712/000101171224000004/primary_doc.xml"}
        node = _session(name="CAPITAL VENTURES INTERNATIONAL", other=["CVI"], lei="PIRK3IP22W3DKV63YG19")
        with patch("app.scraper.sec_lei.confirm_filer_lei", return_value=hit) as filing, \
             patch("app.scraper.legal_identity.filer_facts") as facts, \
             patch("app.scraper.legal_identity.same_legal_entity") as rule:
            assert _not_this_filer(node, "lei:PIRK3IP22W3DKV63YG19", "0001011712", None, None) is None
        filing.assert_called_once_with("0001011712", "PIRK3IP22W3DKV63YG19", ["CAPITAL VENTURES INTERNATIONAL", "CVI"])
        facts.assert_not_called()
        rule.assert_not_called()
        assert graph_writer._JOINED.pop(("lei:PIRK3IP22W3DKV63YG19", "0001011712")) == ("filing", hit["source_url"])

    def test_no_filing_states_the_lei_so_the_registers_decide(self):
        from app.scraper.legal_identity import Filer
        with patch("app.scraper.sec_lei.confirm_filer_lei", return_value=None), \
             patch("app.scraper.legal_identity.filer_facts", return_value=Filer("0001286681", "DOMINOS PIZZA INC")), \
             patch("app.scraper.legal_identity.same_legal_entity",
                   return_value=("refuse", "weak record (place only KY) and no address")) as rule:
            why = _not_this_filer(self._lei_node(), "lei:254900BIRZMWFO44TO04", "0001286681", None, None)
        assert why == "its GLEIF record is not filer 0001286681: weak record (place only KY) and no address"
        rule.assert_called_once()

    def test_edgar_silent_falls_back_to_the_name(self):
        with patch("app.scraper.sec_lei.confirm_filer_lei", return_value=None), \
             patch("app.scraper.legal_identity.filer_facts", return_value=None), \
             patch("app.scraper.sec_filer.fetch_filer_name", return_value="DOMINOS PIZZA INC"):
            assert _not_this_filer(self._lei_node(), "n", "0001286681", None, None) is None

    def test_a_node_without_an_lei_keeps_the_name_test(self):
        with patch("app.scraper.legal_identity.same_legal_entity") as rule, \
             patch("app.scraper.sec_filer.fetch_filer_name", return_value="DOMINOS PIZZA INC"):
            assert _not_this_filer(_session(name="Domino's Pizza Inc"), "n", "0001286681", None, None) is None
        rule.assert_not_called()


class TestTheFirstCandidateTheRegistersAllow:
    def test_the_llc_refused_the_inc_taken(self):
        from app.scraper import graph_writer
        refusals = {"lei:LLC": "its GLEIF record is not filer 0001286681: legal name differs"}
        with patch.object(graph_writer, "_not_this_filer", side_effect=lambda s, i, *a: refusals.get(i)):
            got = graph_writer._first_filer_match(MagicMock(), ["lei:LLC", "lei:INC"], "DOMINOS PIZZA INC",
                                                  "0001286681", None, None)
        assert got == ("lei:INC", True)

    def test_every_candidate_of_the_name_is_weighed(self):
        from app.scraper import graph_writer
        s = MagicMock()
        s.run.side_effect = lambda q, **kw: [{"id": "lei:LLC"}, {"id": "lei:INC"}] if "name_normalized" in q else []
        with patch("app.db.arcadedb.run_sql", return_value=[]):
            assert graph_writer._candidates_by_name(s, "DOMINOS PIZZA INC", "dominos pizza", None) == ["lei:LLC", "lei:INC"]


class TestNamesakesByOtherName:
    """findings item 62: a name-only row meets the node that bears its name as
    a register's other name (legal form kept) or in another word order — never
    by a node's aliases. The full-text index proposes, the key decides."""

    TENCENT = {"id": "lei:254900N4SLUMW4XUYY11", "name": "騰訊控股有限公司",
               "other_names": ["Tencent Holdings Limited"], "country": "KY"}
    ARM = {"id": "lei:2138001E66EELTE7Y904", "name": "ARM HOLDINGS PLC", "other_names": [], "country": "GB"}
    PRICE = {"id": "sec:0000080255", "name": "PRICE T ROWE ASSOCIATES INC /MD/", "other_names": None, "country": "US"}
    GROUP = {"id": "sec:0001113169", "name": "PRICE T ROWE GROUP INC", "other_names": None, "country": "US"}
    NYT = {"id": "lei:529900J1WEMMIW7BOH57", "name": "NEW YORK TIMES CO", "other_names": ["New York Times Co."],
           "country": "US"}

    def _namesakes(self, name, rows, country=None):
        from app.scraper import graph_writer
        from app.scraper.mapper import normalize_entity_name
        with patch("app.db.arcadedb.run_sql", return_value=rows) as ft:
            got = graph_writer._namesakes_by_other_name(name, normalize_entity_name(name), country)
        return got, ft

    def test_a_registers_other_name_with_the_form_kept(self):
        got, ft = self._namesakes("Tencent Holdings Ltd", [self.ARM, self.TENCENT], country="KY")
        assert got == ["lei:254900N4SLUMW4XUYY11"]
        assert "CONTAINSTEXT" in ft.call_args.args[0] and ft.call_args.args[1] == {"q": "tencent holdings"}

    def test_another_legal_form_is_another_company(self):
        # "New York Times Limited" is the UK subsidiary, not NEW YORK TIMES CO —
        # even in the same country the form-stripped key would have joined them
        assert self._namesakes("New York Times Limited", [self.NYT], country="US")[0] == []

    def test_the_own_name_in_another_word_order(self):
        # EDGAR conforms a filer named after a person surname first (item 58's rule)
        got, _ = self._namesakes("T. Rowe Price Associates, Inc.", [self.PRICE, self.GROUP], country="US")
        assert got == ["sec:0000080255"]

    def test_two_words_do_not_swap(self):
        rows = [{"id": "sec:1", "name": "Research Capital Inc", "other_names": None, "country": "US"}]
        assert self._namesakes("Capital Research Inc", rows, country="US")[0] == []

    def test_aliases_are_no_door(self):
        # "MESA AIRLINES INC" sits on Republic Airways Holdings' node (dev, 2026-11-06)
        rows = [{"id": "sec:0000810332", "name": "REPUBLIC AIRWAYS HOLDINGS INC.", "other_names": None,
                 "aliases": ["MESA AIR GROUP INC", "MESA AIRLINES INC"], "country": "US"}]
        assert self._namesakes("Mesa Airlines, Inc.", rows, country="US")[0] == []

    def test_a_namesake_registered_elsewhere_is_excluded_an_unknown_country_ranked_after(self):
        kr = {"id": "lei:KR", "name": "애플코리아 유한회사", "other_names": ["APPLE KOREA LIMITED"], "country": "KR"}
        unknown = {**kr, "id": "lei:??", "country": None}
        elsewhere = {**kr, "id": "lei:US", "country": "US"}
        got, _ = self._namesakes("Apple Korea Limited", [unknown, elsewhere, kr], country="KR")
        assert got == ["lei:KR", "lei:??"]
        # without a country every bearer counts, by id: the index lists two of one
        # name in the order they were written in, which is chance (findings item 410)
        for rows in ([unknown, elsewhere, kr], [kr, elsewhere, unknown]):
            assert self._namesakes("Apple Korea Limited", rows)[0] == ["lei:??", "lei:KR", "lei:US"]

    def test_the_exact_tiers_come_first_and_nothing_twice(self):
        from app.scraper import graph_writer
        s = MagicMock()
        s.run.side_effect = lambda q, **kw: [{"id": "sec:EXACT"}, {"id": "lei:TWIN"}] if "name_normalized" in q else []
        with patch("app.db.arcadedb.run_sql", return_value=[self.TENCENT, {**self.TENCENT, "id": "lei:TWIN"}]):
            got = graph_writer._candidates_by_name(s, "Tencent Holdings Ltd", "tencent holdings", None)
        assert got == ["sec:EXACT", "lei:TWIN", "lei:254900N4SLUMW4XUYY11"]

    def test_no_name_asks_the_index_nothing(self):
        from app.scraper import graph_writer
        with patch("app.db.arcadedb.run_sql") as ft:
            assert graph_writer._namesakes_by_other_name("", "", None) == []
        ft.assert_not_called()


def test_dotted_letters_are_one_word_and_a_lone_letter_stays():
    assert _name_key("Blackstone L.P.") == ("blackstone",)
    assert _name_key("Toys R Us") == ("toys", "r", "us")
    # known gap, not widened: EDGAR writes "JPMORGAN" as one word
    assert _name_key("J.P. Morgan Chase & Co.") == ("jp", "morgan", "chase")


class TestAStatedFormOnARegisterNode:
    """Findings item 87: VIAVI's subsidiary "Flex Co., Ltd." (China) met FLEX
    LTD. — the Singapore electronics group, an EDGAR filer — on the stem
    "flex" and taught it "China". A register-identified node is not a
    name-only row that states another legal form."""
    FLEX = {"id": "sec:0000866374", "name": "FLEX LTD.", "other_names": [], "sec_cik": "0000866374"}
    APPLE_IE = {"id": "lei:549300EN330M4ZVN5681", "name": "APPLE OPERATIONS EUROPE LIMITED", "other_names": [],
                "lei_id": "549300EN330M4ZVN5681"}

    @pytest.mark.parametrize("name,has", [
        ("Flex Co., Ltd.", True), ("FLEX LTD.", True), ("Google LLC", True), ("Alphabet Inc.", True),
        ("Apple Operations Europe", False), ("Alphabet", False), ("Johnson & Johnson", False), ("", False)])
    def test_whether_a_name_states_a_legal_form(self, name, has):
        assert _has_legal_form(name) is has

    def test_flex_co_ltd_is_not_flex_ltd(self):
        assert _form_disagrees("Flex Co., Ltd.", self.FLEX) is True

    def test_the_same_form_agrees_however_spelled(self):
        assert _form_disagrees("Flex Limited", self.FLEX) is False
        assert _form_disagrees("Google LLC", {**self.APPLE_IE, "name": "Google LLC"}) is False

    def test_a_row_without_a_form_keeps_matching_a_register_node(self):
        # "Apple Operations Europe" finds "APPLE OPERATIONS EUROPE LIMITED" as before
        assert _form_disagrees("Apple Operations Europe", self.APPLE_IE) is False

    def test_a_node_whose_names_state_no_form_cannot_disagree(self):
        assert _form_disagrees("Flex Co., Ltd.", {**self.FLEX, "name": "Flex"}) is False
        # one of its other names without a form: no verdict either
        assert _form_disagrees("Flex Co., Ltd.", {**self.FLEX, "other_names": ["Flex"]}) is False

    def test_an_other_name_of_the_node_with_the_rows_form_agrees(self):
        assert _form_disagrees("Flex Co., Ltd.", {**self.FLEX, "other_names": ["Flex Co., Ltd."]}) is False

    def test_a_name_the_node_bore_agrees_too(self):
        # Berkshire's "Nederlandse Reassurantie Groep N.V." is GLEIF's "… B.V." since
        # 2025-12-29 — one entity whose legal form changed, the old name a former name
        nrg = {"id": "lei:213800YLQNPYFWEOWG50", "name": "NEDERLANDSE REASSURANTIE GROEP B.V.", "other_names": [],
               "gleif_former_names": ["NEDERLANDSE REASSURANTIE GROEP N.V.|2025-12-29"], "lei_id": "213800YLQNPYFWEOWG50"}
        assert _form_disagrees("Nederlandse Reassurantie Groep N.V.", nrg) is False
        assert _form_disagrees("Nederlandse Reassurantie Groep GmbH", nrg) is True

    def test_a_node_without_a_hard_id_is_matched_on_its_stem_as_before(self):
        # two filers' spellings of one subsidiary must still meet
        assert _form_disagrees("Flex Co., Ltd.", {"id": "u1", "name": "Flex Ltd.", "other_names": []}) is False

    def test_a_former_name_under_another_stem_says_nothing_about_the_form(self):
        # findings item 83: Symbotic Inc. was the SPAC "SVF Investment Corp. 3",
        # a name ending in no form, and that alone kept "Symbotic LLC" — a row
        # of its own list — on the filer
        symbotic = {"id": "sec:0001837240", "name": "Symbotic Inc.", "other_names": None, "sec_cik": "0001837240",
                    "former_names": ["SVF Investment Corp. 3|2022-06-03", "SVF Investment III Corp.|2020-12-21"]}
        assert _form_disagrees("Symbotic LLC", symbotic) is True
        assert _form_disagrees("Symbotic Inc", symbotic) is False
        # a name under the row's own stem without a form still keeps the match open
        assert _form_disagrees("Symbotic LLC", {**symbotic, "other_names": ["Symbotic"]}) is False
