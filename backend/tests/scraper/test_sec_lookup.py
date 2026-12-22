"""From a name to its filer (app/scraper/sec_lookup.py): the tickers file, EDGAR's name index,
full-text search, a person's CIKs.

Part of test_sec_edgar.py until 2026-11-25, when sec_edgar.py was split into modules."""
from unittest.mock import patch, MagicMock

import pytest

from app.scraper.sec_lookup import person_record_name, _ticker_normalize, _lookup_in_tickers, search_company


# ── Pure helpers ───────────────────────────────────────────────────────────────

class TestPersonRecordName:
    """EDGAR's record of a person → the name the graph shows: the record's own
    words, moved, never respelt (findings item 186)."""

    @pytest.mark.parametrize("record, shown", [
        ("MUSK ELON", "Elon Musk"),
        ("COOK TIMOTHY D", "Timothy D Cook"),
        ("SATYA", "Satya"),
        # the record's own casing is the person's: capitalising word by word
        # made "Mcallister", "O'toole", "Yun-lien", "Iii"
        ("McAllister Kevin Gregory", "Kevin Gregory McAllister"),
        ("O'Toole Amie Thuener", "Amie Thuener O'Toole"),
        ("Lee Irene Yun-Lien", "Irene Yun-Lien Lee"),
        ("Johnson Claire D'Oyly-Hughes", "Claire D'Oyly-Hughes Johnson"),
        ("Ferguson Roger W. Jr.", "Roger W. Ferguson Jr."),
        # a record in capitals: each run of letters, a roman numeral kept
        ("O'BRIEN DEIRDRE", "Deirdre O'Brien"),
        ("CHODAK PAUL III", "Paul Chodak III"),
        ("NOLAN JOSEPH R JR", "Joseph R Nolan Jr"),
        # the suffix goes last wherever the record set it
        ("Hunt James W III", "James W Hunt III"),
        ("Umpleby III Donald J", "Donald J Umpleby III"),
        ("Parker, Jr. Elton C.", "Elton C. Parker Jr."),
        # a double surname cannot be told from the record alone — the form's
        # signature spells her "Rachel de Oliveira Maia" (`spelled_by_document`)
        ("de Oliveira Maia Rachel", "Maia Rachel de Oliveira"),
        # EDGAR's state tag is no part of the name
        ("KEOUGH DONALD R /NY", "Donald R Keough"),
        ("KEOUGH DONALD R /NY/", "Donald R Keough"),
        # a record in capitals gets its "Mc" capital back (item 222) …
        ("MCCARTHY DANIEL J", "Daniel J McCarthy"),
        ("MCANDREWS BRIAN P", "Brian P McAndrews"),
        # … one in ordinary writing is EDGAR's spelling
        ("Mckenna Judith J", "Judith J Mckenna"),
        # a person's casing, not a company's: no numeral but a generation's,
        # no legal form's initials (findings item 223: "Jinping XI", "NA Li")
        ("XI JINPING", "Jinping Xi"),
        ("LI NA", "Na Li"),
        ("NGUYEN VI", "Vi Nguyen"),
        ("KIM SE", "Se Kim"),
        ("SMITH JOHN V", "John V Smith"),
        ("", ""),
    ])
    def test_the_records_words_in_spoken_order(self, record, shown):
        assert person_record_name(record) == shown

    @pytest.mark.parametrize("raw, shown", [
        ("O'NEILL-SMITH ANNE", "O'Neill-Smith Anne"),
        ("PAUL CHODAK III", "Paul Chodak III"),
        ("IV SMITH", "Iv Smith"),                 # a generation is never a name's first word
        ("Kevin McAllister", "Kevin McAllister"),  # written properly: kept
        ("JOHN SMITH, JR.", "John Smith, Jr."),
        ("  ELON   MUSK ", "Elon Musk"),
        ("", ""), (None, ""),
    ])
    def test_a_person_in_capitals_gets_a_names_casing(self, raw, shown):
        from app.scraper.sec_lookup import person_display_name
        assert person_display_name(raw) == shown


class TestTickerNormalize:
    def test_strips_inc(self):
        assert _ticker_normalize("Tesla, Inc.") == "tesla"

    def test_lowercases(self):
        assert _ticker_normalize("APPLE INC") == "apple"

    def test_passthrough(self):
        assert _ticker_normalize("Tesla") == "tesla"

    def test_apostrophes_meet_edgars_spelling(self):
        from app.scraper.sec_13dg_text import _significant_tokens
        from app.scraper.sec_lookup import _name_similarity
        spellings = ("Domino's Pizza, Inc.", "Domino’s Pizza, Inc.", "DOMINOS PIZZA INC")
        assert {_ticker_normalize(n) for n in spellings} == {"dominos pizza"}
        assert all("s" not in _significant_tokens(n) and "dominos" in _significant_tokens(n) for n in spellings)
        assert _name_similarity("Domino's Pizza, Inc.", "DOMINOS PIZZA INC") == 1.0


    @pytest.mark.parametrize("name,key", [
        ("NV Energy", "nv energy"),                     # findings item 5: was "energy"
        ("LENNAR CORP /NEW/", "lennar"),                # EDGAR's tag goes first
        ("Alibaba Group Holding Ltd", "alibaba"),
        ("Group 1 Automotive Inc", "group 1 automotive"),
        ("Innovex Co-Invest Fund II, L.P.", "innovex co-invest fund ii"),
    ])
    def test_a_legal_form_goes_only_at_the_end(self, name, key):
        assert _ticker_normalize(name) == key


class TestLookupInTickers:
    """_lookup_in_tickers searches a cached dict of EDGAR listed companies."""

    MOCK_TICKERS = {
        "0": {"cik_str": 1318605, "ticker": "TSLA", "title": "Tesla, Inc."},
        "1": {"cik_str": 789019,  "ticker": "MSFT", "title": "MICROSOFT CORP"},
        "2": {"cik_str": 320193,  "ticker": "AAPL", "title": "Apple Inc."},
    }

    def test_exact_match(self):
        with patch("app.scraper.sec_lookup._tickers_cache", self.MOCK_TICKERS):
            result = _lookup_in_tickers("Tesla")
        assert result is not None
        assert result["cik"] == "0001318605"
        assert result["name"] == "Tesla, Inc."

    def test_case_insensitive_match(self):
        with patch("app.scraper.sec_lookup._tickers_cache", self.MOCK_TICKERS):
            result = _lookup_in_tickers("microsoft")
        assert result is not None
        assert "MICROSOFT" in result["name"]

    def test_no_match_returns_none(self):
        with patch("app.scraper.sec_lookup._tickers_cache", self.MOCK_TICKERS):
            result = _lookup_in_tickers("Berkshire Hathaway")
        assert result is None

    def test_ambiguity_resolved_by_shortest_name(self):
        """
        Regression: searching "Apple" must NOT match "Apple Hospitality REIT".
        The tickers file always has the real Apple Inc., which normalises to
        'apple' (exact), while "Apple Hospitality REIT" normalises to something longer.
        Exact matches win; among them the shortest name is preferred.
        """
        tickers = {
            "0": {"cik_str": 320193,  "ticker": "AAPL", "title": "Apple Inc."},
            "1": {"cik_str": 1418121, "ticker": "APLE", "title": "Apple Hospitality REIT, Inc."},
        }
        with patch("app.scraper.sec_lookup._tickers_cache", tickers):
            result = _lookup_in_tickers("Apple")
        assert result["name"] == "Apple Inc."


    def test_nv_energy_is_not_energy_fuels(self):
        # findings item 5 (2026-10-30): "nv energy" keyed "energy", a prefix of
        # "energy fuels" at similarity 0.67, and Energy Fuels' filings were scraped
        tickers = {"0": {"cik_str": 1385849, "ticker": "UUUU", "title": "ENERGY FUELS INC"}}
        with patch("app.scraper.sec_lookup._tickers_cache", tickers):
            assert _lookup_in_tickers("NV Energy") is None

    def test_an_adr_programme_is_not_the_company(self):
        # the user's choice 2026-10-30: MTN Group would take the depositary's CIK
        tickers = {"0": {"cik_str": 1163420, "ticker": "MTNOY", "title": "MTN GROUP LTD/ADR"},
                   "1": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}}
        with patch("app.scraper.sec_lookup._tickers_cache", tickers):
            assert _lookup_in_tickers("MTN Group") is None
            assert _lookup_in_tickers("Apple")["cik"] == "0000320193"

    def test_a_surname_first_title_is_the_same_words_in_another_order(self):
        # findings item 59: the file's "PRICE T ROWE GROUP INC" is "T. Rowe Price Group, Inc.";
        # neither the exact nor the prefix match saw it, and the similarity (0.29) would have refused it
        tickers = {"0": {"cik_str": 1113169, "ticker": "TROW", "title": "PRICE T ROWE GROUP INC"},
                   "1": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}}
        with patch("app.scraper.sec_lookup._tickers_cache", tickers):
            assert _lookup_in_tickers("T. Rowe Price Group, Inc.") == {"cik": "0001113169", "name": "PRICE T ROWE GROUP INC"}
            assert _lookup_in_tickers("T Rowe Price Group") == {"cik": "0001113169", "name": "PRICE T ROWE GROUP INC"}

    PETROBRAS = {"0": {"cik_str": 1119639, "ticker": "PBR", "title": "PETROBRAS - PETROLEO BRASILEIRO SA"},
                 "1": {"cik_str": 1119639, "ticker": "PBR-A", "title": "PETROBRAS - PETROLEO BRASILEIRO SA"},
                 "2": {"cik_str": 1499849, "ticker": "LND", "title": "BrasilAgro - Brazilian Agricultural Real Estate Co"}}

    @pytest.mark.parametrize("query", ["Petrobras", "Petroleo Brasileiro S.A.", "PETROBRAS - PETROLEO BRASILEIRO SA"])
    def test_a_two_name_title_is_found_by_either_name(self, query):
        # findings item 136: 'Petrobras' scored 0.45 against the whole title, the
        # lookup refused the company's own entry and the name index gave
        # Petrobras Argentina S.A. — the wrong company, twice, with 48 subsidiaries
        with patch("app.scraper.sec_lookup._tickers_cache", self.PETROBRAS):
            assert _lookup_in_tickers(query) == {"cik": "0001119639", "name": "PETROBRAS - PETROLEO BRASILEIRO SA"}

    def test_a_two_name_title_by_its_trade_name(self):
        with patch("app.scraper.sec_lookup._tickers_cache", self.PETROBRAS):
            assert _lookup_in_tickers("BrasilAgro")["cik"] == "0001499849"

    def test_a_two_name_title_still_needs_one_of_its_names(self):
        # the second name's words are no key: neither a part of a name ...
        with patch("app.scraper.sec_lookup._tickers_cache", self.PETROBRAS):
            assert _lookup_in_tickers("Brasileiro") is None
            assert _lookup_in_tickers("Brazilian Agricultural") is None
        # ... nor a prefix that is far from both names
        tickers = {"0": {"cik_str": 1, "ticker": "X", "title": "Alpha Beta Gamma Delta Epsilon - Zeta Eta Theta Iota"}}
        with patch("app.scraper.sec_lookup._tickers_cache", tickers):
            assert _lookup_in_tickers("Alpha") is None

    def test_a_hyphen_inside_a_word_parts_no_names(self):
        # only a spaced dash parts two names: "Coca-Cola" is one
        tickers = {"0": {"cik_str": 21344, "ticker": "KO", "title": "COCA-COLA CONSOLIDATED BOTTLING OF THE CAROLINAS INC"}}
        with patch("app.scraper.sec_lookup._tickers_cache", tickers):
            assert _lookup_in_tickers("Cola") is None
            assert _lookup_in_tickers("Coca") is None

    def test_a_part_does_not_hide_the_fund_word(self):
        # the fund hold reads the whole title (Baillie Gifford & Co is not its funds)
        tickers = {"0": {"cik_str": 1120543, "ticker": "BGF", "title": "Baillie Gifford - Baillie Gifford Funds"}}
        with patch("app.scraper.sec_lookup._tickers_cache", tickers):
            assert _lookup_in_tickers("Baillie Gifford") is None

    def test_two_words_swapped_are_not_the_same_company(self):
        # the unordered tier needs three words or more (the writers' rule, item 58)
        tickers = {"0": {"cik_str": 1385849, "ticker": "UUUU", "title": "FUELS ENERGY INC"}}
        with patch("app.scraper.sec_lookup._tickers_cache", tickers):
            assert _lookup_in_tickers("Energy Fuels") is None

    def test_an_exact_title_wins_over_a_reordered_one(self):
        # both key to the same words ("group" is a form word at the end); the exact order comes first
        tickers = {"0": {"cik_str": 1, "ticker": "AAA", "title": "PRICE T ROWE GROUP INC"},
                   "1": {"cik_str": 1113169, "ticker": "TROW", "title": "T Rowe Price Group Inc"}}
        with patch("app.scraper.sec_lookup._tickers_cache", tickers):
            assert _lookup_in_tickers("T. Rowe Price Group, Inc.")["cik"] == "0001113169"

    @pytest.mark.parametrize("title,adr", [
        ("MTN GROUP LTD/ADR", True), ("FOO PLC /ADR/", True), ("BAR SA \\ADR", True),
        ("ADR HOLDINGS INC", False), ("TOYOTA MOTOR CORP/", False), ("LENNAR CORP /NEW/", False), (None, False),
    ])
    def test_is_adr_listing(self, title, adr):
        from app.scraper.sec_lookup import is_adr_listing
        assert is_adr_listing(title) is adr


class TestTheFormANameStates:
    """Findings item 264: the lookup compared names with their legal form, and
    "Group" and "Holdings", cut off — a subsidiary was its listed parent, a
    whole name the prefix of another, and a namesake with a shorter title took
    a listed company's own name."""

    @pytest.mark.parametrize("name, parts", [
        ("Lennar Corporation",        ("lennar", ("corp",))),
        ("LENNAR CORP /NEW/",         ("lennar", ("corp",))),
        ("UBS Group AG",              ("ubs group", ("ag",))),
        ("Graham Holdings Co",        ("graham holdings", ())),
        ("Nvidia",                    ("nvidia", ())),
        ("Honda Motor Co., Ltd.",     ("honda motor", ("ltd",))),
        ("BRC S.a.R.L.",              ("brc", ("sarl",))),
        ("JPMORGAN CHASE & CO",       ("jpmorgan chase", ())),
        ("Henkel AG & Co. KGaA",      ("henkel", ("ag", "kgaa"))),
        ("Solvay SA/NV",              ("solvay", ("sa", "nv"))),
        ("NV Energy, Inc.",           ("nv energy", ("inc",))),
        ("HEINEKEN HOLDING N V",      ("heineken holding", ("nv",))),      # EDGAR's letter-by-letter form
        ("Novo Nordisk A/S",          ("novo nordisk", ("as",))),
        ("ENEL S P A",                ("enel", ("spa",))),
        ("Plan B",                    ("plan b", ())),
        ("The Limited",               ("the limited", ())),
        ("Company",                   ("company", ())),
    ])
    def test_a_name_is_its_words_and_its_form(self, name, parts):
        from app.scraper.sec_lookup import _name_parts
        assert _name_parts(name) == parts

    NAMESAKES = {
        "0": {"cik_str": 716314,  "title": "GRAHAM CORP"},
        "1": {"cik_str": 104889,  "title": "Graham Holdings Co"},
        "2": {"cik_str": 1114446, "title": "UBS AG"},
        "3": {"cik_str": 1610520, "title": "UBS Group AG"},
        "4": {"cik_str": 737758,  "title": "TORO CO"},
        "5": {"cik_str": 1941131, "title": "TORO CORP."},
        "6": {"cik_str": 1057706, "title": "FIRST BANCORP /PR/"},
        "7": {"cik_str": 811589,  "title": "FIRST BANCORP /NC/"},
        "8": {"cik_str": 1891101, "title": "BRC Inc."},
        "9": {"cik_str": 1464790, "title": "BRC Group Holdings, Inc."},
    }

    @staticmethod
    def lookup(query, tickers, former=None):
        """``former``: CIK → the former names its filer record lists."""
        from app.scraper import sec_client
        asked = []

        def record(cik):
            asked.append(cik)
            return {"formerNames": [{"name": n} for n in (former or {}).get(cik, [])]}
        with patch("app.scraper.sec_lookup._tickers_cache", tickers), \
             patch.object(sec_client, "_submissions", side_effect=record):
            return _lookup_in_tickers(query), asked

    @pytest.mark.parametrize("title, cik", [(e["title"], str(e["cik_str"]).zfill(10)) for e in NAMESAKES.values()])
    def test_a_listed_company_is_found_by_its_own_title(self, title, cik):
        # 20 of the tickers file's registrants found a namesake with a shorter title
        assert self.lookup(title, self.NAMESAKES)[0]["cik"] == cik

    @pytest.mark.parametrize("query, cik", [
        ("UBS", "0001114446"), ("UBS Group", "0001610520"), ("Graham Holdings Company", "0000104889"),
        ("Toro Company", "0000737758"), ("Toro Corporation", "0001941131"), ("BRC", "0001891101"),
    ])
    def test_group_and_holdings_are_part_of_the_name_and_company_is_no_form(self, query, cik):
        assert self.lookup(query, self.NAMESAKES)[0]["cik"] == cik

    def test_every_form_states_a_kind_of_company(self):
        from app.scraper import sec_lookup
        assert set(sec_lookup._FORM_KINDS) == {sec_lookup._FORM_SPELLINGS.get(f, f) for f in sec_lookup._FORMS}

    @pytest.mark.parametrize("query, title", [
        # one company in another language: the target 'Roche Holding AG' found
        # nothing under the strict rule (live guard, 2026-12-15)
        ("Roche Holding AG", "ROCHE HOLDING LTD"), ("Roche Holding SA", "ROCHE HOLDING LTD"),
        ("Alcon AG", "ALCON INC"), ("Walmart Corporation", "Walmart Inc."),
        ("Solvay SA/NV", "SOLVAY SA"), ("Henkel AG", "Henkel AG & Co. KGaA"),
    ])
    def test_a_form_of_the_same_kind_in_another_language_is_the_company(self, query, title):
        found, asked = self.lookup(query, {"0": {"cik_str": 1, "title": title}})
        assert found["name"] == title and not asked

    @pytest.mark.parametrize("query", ["BRC S.a.R.L.", "BRC GmbH", "Graham LLC", "UBS Group GmbH", "BRC L.P."])
    def test_a_name_of_another_kind_is_another_company(self, query):
        # found 2026-12-15: 'BRC S.a.R.L.' was BRC Inc. at similarity 1.00
        found, asked = self.lookup(query, self.NAMESAKES)
        assert found is None and asked          # … after the filer record was asked for its former names

    def test_a_former_name_of_another_form_is_the_company(self):
        tickers = {"0": {"cik_str": 1324424, "title": "Expedia Group, Inc."},
                   "1": {"cik_str": 1393818, "title": "Blackstone Inc."}}
        former = {"0001324424": ["Expedia, Inc."], "0001393818": ["Blackstone Group L.P.", "Blackstone Group Inc"]}
        assert self.lookup("Expedia, Inc.", tickers, former)[0] == {"cik": "0001324424", "name": "Expedia Group, Inc."}
        assert self.lookup("Blackstone Group L.P.", tickers, former)[0]["cik"] == "0001393818"
        assert self.lookup("Blackstone Group L.P.", tickers)[0] is None
        assert self.lookup("Blackstone L.P.", tickers, former)[0] is None

    def test_a_filer_record_that_cannot_be_read_bears_no_name_out(self):
        import httpx
        from app.scraper import sec_client
        tickers = {"0": {"cik_str": 1324424, "title": "Expedia Group, Inc."}}
        with patch("app.scraper.sec_lookup._tickers_cache", tickers), \
             patch.object(sec_client, "_submissions", side_effect=httpx.ConnectError("down")):
            assert _lookup_in_tickers("Expedia, Inc.") is None

    def test_a_name_without_a_form_asks_no_filer_record(self):
        tickers = {"0": {"cik_str": 1324424, "title": "Expedia Group, Inc."}}
        found, asked = self.lookup("Expedia", tickers)
        assert found["cik"] == "0001324424" and not asked

    @pytest.mark.parametrize("query, title", [
        # the rebuild targets that scraped another company until 2026-12-14
        ("Investor AB", "INVESTORS TITLE CO"),
        ("Mitsubishi Corporation", "MITSUBISHI UFJ FINANCIAL GROUP INC"),
        ("Investor", "INVESTORS TITLE CO"),                  # the first WORDS, not the first letters
    ])
    def test_a_whole_name_is_nobodys_prefix(self, query, title):
        found, asked = self.lookup(query, {"0": {"cik_str": 1, "title": title}})
        assert found is None and not asked

    @pytest.mark.parametrize("query, title", [
        ("Alibaba Group", "Alibaba Group Holding Ltd"),
        ("Mitsubishi UFJ", "MITSUBISHI UFJ FINANCIAL GROUP INC"),
        ("SoftBank", "SOFTBANK GROUP CORP."),
    ])
    def test_a_name_without_a_form_may_be_the_first_words(self, query, title):
        assert self.lookup(query, {"0": {"cik_str": 1, "title": title}})[0]["name"] == title

    @pytest.mark.parametrize("query, title", [
        ("Lennar Corporation", "LENNAR CORP /NEW/"),
        ("Honda Motor Co., Ltd.", "HONDA MOTOR CO LTD"),
        ("Macquarie Group Limited", "MACQUARIE GROUP LTD"),
        ("Bertelsmann SE", "Bertelsmann SE & Co. KGaA"),     # a compound form by its first word
        ("Petrobras SA", "PETROBRAS - PETROLEO BRASILEIRO SA"),
        ("T. Rowe Price Group, Inc.", "PRICE T ROWE GROUP INC"),
    ])
    def test_one_form_in_another_spelling_is_the_same_form(self, query, title):
        found, asked = self.lookup(query, {"0": {"cik_str": 1, "title": title}})
        assert found["name"] == title and not asked

    def test_the_same_words_in_another_order_need_the_form_too(self):
        tickers = {"0": {"cik_str": 1113169, "title": "PRICE T ROWE GROUP INC"}}
        assert self.lookup("T. Rowe Price Group LLC", tickers)[0] is None


class TestSearchCompany:
    """search_company prefers tickers lookup and falls back to full-text search."""

    MOCK_TICKERS = {
        "0": {"cik_str": 1318605, "ticker": "TSLA", "title": "Tesla, Inc."},
    }

    def test_returns_from_tickers(self):
        with patch("app.scraper.sec_lookup._tickers_cache", self.MOCK_TICKERS):
            result = search_company("Tesla")
        assert result is not None
        assert result["cik"] == "0001318605"

    def test_full_text_fallback(self):
        """When tickers miss, falls back to EDGAR full-text search."""
        empty_tickers = {}
        mock_response = MagicMock(status_code=200)
        mock_response.json.return_value = {
            "hits": {"hits": [{
                "_source": {
                    "display_names": ["PrivateCo  (CIK 0009999999)"],
                    "ciks":          ["9999999"],
                    "adsh":          "0009999999-22-000001",
                }
            }]}
        }
        mock_response.raise_for_status = MagicMock()

        with patch("app.scraper.sec_lookup._tickers_cache", empty_tickers), \
             patch("app.scraper.sec_client._get_client",
                   return_value=MagicMock(get=MagicMock(return_value=mock_response))):
            result = search_company("PrivateCo")

        assert result is not None
        assert result["cik"] == "0009999999"

    def test_returns_none_when_not_found(self):
        empty_tickers = {}
        mock_response = MagicMock(status_code=200)
        mock_response.json.return_value = {"hits": {"hits": []}}
        mock_response.raise_for_status = MagicMock()

        with patch("app.scraper.sec_lookup._tickers_cache", empty_tickers), \
             patch("app.scraper.sec_client._get_client",
                   return_value=MagicMock(get=MagicMock(return_value=mock_response))):
            result = search_company("NonExistentXYZ123")

        assert result is None


    def test_a_fund_vehicle_is_not_its_sponsor(self):
        """2026-10-29: the full-text hit for "Baillie Gifford & Co" (the 13F
        manager, CIK 0001088875) was the proxy of BAILLIE GIFFORD FUNDS, and the
        manager's node took the funds' CIK. Not found beats a wrong CIK."""
        mock_response = MagicMock(status_code=200)
        mock_response.json.return_value = {"hits": {"hits": [{"_source": {
            "display_names": ["BAILLIE GIFFORD FUNDS  (CIK 0001120543)"],
            "ciks": ["1120543"], "adsh": "0001120543-25-000001"}}]}}
        mock_response.raise_for_status = MagicMock()
        mock_response.content = b'<feed xmlns="http://www.w3.org/2005/Atom"/>'
        with patch("app.scraper.sec_lookup._tickers_cache", {}), \
             patch("app.scraper.sec_client.time.sleep"), \
             patch("app.scraper.sec_client._get_client",
                   return_value=MagicMock(get=MagicMock(return_value=mock_response))):
            assert search_company("Baillie Gifford & Co") is None


    def test_the_full_text_hit_must_bear_the_form_the_name_states(self):
        # findings item 264: the similarity leaves the form aside on every vector
        from app.scraper import sec_client
        mock_response = MagicMock(status_code=200)
        mock_response.json.return_value = {"hits": {"hits": [{"_source": {
            "display_names": ["PrivateCo Inc  (CIK 0009999999)"], "ciks": ["9999999"], "adsh": "0009999999-22-000001"}}]}}
        mock_response.raise_for_status = MagicMock()
        mock_response.content = b'<feed xmlns="http://www.w3.org/2005/Atom"/>'
        with patch("app.scraper.sec_lookup._tickers_cache", {}), patch("app.scraper.sec_client.time.sleep"), \
             patch("app.scraper.sec_client._get_client", return_value=MagicMock(get=MagicMock(return_value=mock_response))), \
             patch.object(sec_client, "_submissions", return_value={"formerNames": []}):
            assert search_company("PrivateCo GmbH") is None
            assert search_company("PrivateCo Inc.")["cik"] == "0009999999"
            assert search_company("PrivateCo")["cik"] == "0009999999"


class TestBrowseEdgarByName:
    """`_lookup_edgar_by_name` (findings item 63): EDGAR's two answer shapes, and
    the type-free pass that finds a registrant whatever it files — by the exact
    name only, never an ADR programme, EDGAR's duplicates by what they file."""

    ATOM = "http://www.w3.org/2005/Atom"
    EMPTY = f'<feed xmlns="{ATOM}"><author><name>Webmaster</name></author></feed>'

    @classmethod
    def many(cls, *ciks):
        """The list shape: one entry per registrant, the CIK in the id, the name
        lost to EDGAR's server-side bug (name="ARRAY(0x1)")."""
        entries = "".join(
            f'<entry><title></title><id>urn:tag:www.sec.gov:cik={c}</id>'
            f'<content type="text/xml"><company-info name="ARRAY(0x1)"><cik>{c}</cik></company-info></content>'
            f'</entry>' for c in ciks)
        return f'<feed xmlns="{cls.ATOM}"><title>Companies</title>{entries}</feed>'

    @classmethod
    def lone(cls, cik, name):
        """The lone shape: the registrant's own filing feed, <company-info> at
        the root, entries that are filings."""
        return (f'<feed xmlns="{cls.ATOM}"><title>{name}</title>'
                f'<company-info><cik>{cik}</cik><conformed-name>{name}</conformed-name></company-info>'
                f'<entry><title>10-K</title><id>urn:tag:sec.gov,2008:accession-number={cik}-18-000006</id></entry>'
                f'</feed>')

    @staticmethod
    def sub(name, forms=("10-K",), dates=("2025-03-01",)):
        return {"name": name, "filings": {"recent": {"form": list(forms), "filingDate": list(dates)}}}

    def _lookup(self, name, browse, submissions=None, fn=None):
        """browse: form type ("10-K", "20-F", "") → feed body; submissions: CIK →
        document. Returns (result, the browse types asked, the CIKs read)."""
        import re
        import httpx
        from app.scraper import sec_client, sec_lookup
        submissions = submissions or {}
        asked, read = [], []

        def get(url, params=None):
            req = httpx.Request("GET", url)
            if "browse-edgar" in url:
                asked.append(params["type"])
                return httpx.Response(200, text=browse.get(params["type"], self.EMPTY), request=req)
            m = re.search(r"CIK(\d{10})\.json", url)
            if m and m.group(1) in submissions:
                read.append(m.group(1))
                return httpx.Response(200, json=submissions[m.group(1)], request=req)
            if "efts" in url:
                return httpx.Response(200, json={"hits": {"hits": []}}, request=req)
            return httpx.Response(404, request=req)
        client = MagicMock()
        client.get.side_effect = get
        with patch.object(sec_client, "_get_client", return_value=client), patch("time.sleep"), \
             patch.object(sec_lookup, "_tickers_cache", {}):
            return (fn or sec_lookup._lookup_edgar_by_name)(name), asked, read

    def test_a_lone_registrant_is_found_on_the_filtered_pass(self):
        # one 10-K filer of the name: EDGAR answers with its filing feed, which
        # the lookup never read — Sears Holdings Corp was "not found" (2026-11-06)
        result, asked, read = self._lookup("Sears Holdings Corp",
                                           {"10-K": self.lone("0001310067", "SEARS HOLDINGS CORP")})
        assert result == {"cik": "0001310067", "name": "SEARS HOLDINGS CORP"}
        assert asked == ["10-K"] and read == []        # the feed named it: no submissions request

    def test_a_filer_with_no_annual_report_is_found_on_the_type_free_pass(self):
        # Capital Ventures International files SC 13D/G only: the 10-K and 20-F
        # passes list nothing, the type-free pass answers with its feed
        result, asked, _ = self._lookup("Capital Ventures International",
                                        {"": self.lone("0001011712", "CAPITAL VENTURES INTERNATIONAL")})
        assert result == {"cik": "0001011712", "name": "CAPITAL VENTURES INTERNATIONAL"}
        assert asked == ["10-K", "20-F", ""]

    def _lookup_by_query(self, name, feeds, submissions=None):
        """Like `_lookup`, keyed by (form type, company query): the base-name
        retry asks the index with other words than the name (findings item 69).
        Returns (result, the (type, company) pairs asked)."""
        import re
        import httpx
        from app.scraper import sec_client, sec_lookup
        submissions = submissions or {}
        asked = []

        def get(url, params=None):
            req = httpx.Request("GET", url)
            if "browse-edgar" in url:
                asked.append((params["type"], params["company"]))
                return httpx.Response(200, text=feeds.get((params["type"], params["company"]), self.EMPTY), request=req)
            m = re.search(r"CIK(\d{10})\.json", url)
            if m and m.group(1) in submissions:
                return httpx.Response(200, json=submissions[m.group(1)], request=req)
            return httpx.Response(404, request=req)
        client = MagicMock()
        client.get.side_effect = get
        with patch.object(sec_client, "_get_client", return_value=client), patch("time.sleep"), \
             patch.object(sec_lookup, "_tickers_cache", {}):
            return sec_lookup._lookup_edgar_by_name(name), asked

    def test_a_registrant_under_another_form_word_is_found_by_the_base_name(self):
        # Independent Franchise Partners, Llp (a 13F filer, 2026-11-06 guard): the index
        # lists it for "independent franchise partners", never for the name as given
        # (a prefix search); the exact key folds the form
        ifp = "0001483866"
        result, asked = self._lookup_by_query(
            "Independent Franchise Partners, Llp",
            {("", "independent franchise partners"): self.lone(ifp, "Independent Franchise Partners LLP")},
            submissions={ifp: self.sub("Independent Franchise Partners LLP", forms=("13F-HR", "SC 13G"))})
        assert result == {"cik": ifp, "name": "Independent Franchise Partners LLP"}
        assert asked == [("10-K", "Independent Franchise Partners, Llp"), ("20-F", "Independent Franchise Partners, Llp"),
                         ("", "Independent Franchise Partners, Llp"), ("", "independent franchise partners")]

    def test_a_dormant_registrant_the_base_name_lists_alone_is_not_taken(self):
        # "t rowe price group" lists T ROWE PRICE GROUP INC (no-action letters, 2015) and
        # never the filer PRICE T ROWE GROUP INC, conformed surname first (item 59): a lone
        # registrant that files nothing the scraper reads is no answer. YouTube Inc (two
        # REGDEX of 2006) likewise.
        result, asked = self._lookup_by_query(
            "T. Rowe Price Group, Inc.", {("", "t rowe price group"): self.lone("0001214556", "T ROWE PRICE GROUP INC")},
            submissions={"0001214556": self.sub("T ROWE PRICE GROUP INC", forms=("NO ACT", "NO ACT"))})
        assert result is None and asked[-1] == ("", "t rowe price group")
        result, _ = self._lookup_by_query(
            "YouTube LLC", {("", "youtube"): self.lone("0001343726", "YouTube Inc")},
            submissions={"0001343726": self.sub("YouTube Inc", forms=("REGDEX",))})
        assert result is None

    def test_the_base_name_pass_still_holds_the_exact_key(self):
        # "Nestlé Holdings" is not Nestlé: the base words list the parent too,
        # and the hold refuses what is not the query's name
        result, asked = self._lookup_by_query(
            "Nestlé Holdings", {("", "nestle holdings"): self.lone("0000792990", "NESTLE SA")},
            submissions={"0000792990": self.sub("NESTLE SA", forms=("SC 13G", "4"))})     # a filer we read, wrong name
        assert result is None and asked[-1] == ("", "nestle holdings")

    def test_a_name_that_is_its_own_base_asks_once(self):
        # no form word to strip: the type-free pass is not asked twice
        result, asked = self._lookup_by_query("Carlsberg", {})
        assert result is None and asked == [("10-K", "Carlsberg"), ("20-F", "Carlsberg"), ("", "Carlsberg")]

    def test_a_registrant_the_full_name_lists_needs_no_second_ask(self):
        result, asked = self._lookup_by_query("YouTube Inc", {("", "YouTube Inc"): self.lone("0001343726", "YouTube Inc")})
        assert result == {"cik": "0001343726", "name": "YouTube Inc"}
        assert asked[-1] == ("", "YouTube Inc")

    def test_the_type_free_pass_takes_the_exact_name_only(self):
        # "Nestlé" lists the US holding and the Swiss parent at the same similarity
        # (0.83); only the parent's name IS the query's
        subs = {"0000923122": self.sub("NESTLE HOLDINGS INC"), "0000792990": self.sub("NESTLE SA", forms=("4",))}
        result, _, _ = self._lookup("Nestlé", {"": self.many("0000923122", "0000792990")}, subs)
        assert result == {"cik": "0000792990", "name": "NESTLE SA"}

    def test_a_subsidiary_of_the_name_is_not_the_company(self):
        # the adviser is MASSACHUSETTS FINANCIAL SERVICES CO; its Japanese and
        # Canadian subsidiaries score 1.00 and 0.88 by similarity
        subs = {"0001442857": self.sub("MFS Investment Management K.K."),
                "0001140601": self.sub("MFS INVESTMENT MANAGEMENT CANADA LTD")}
        result, _, _ = self._lookup("MFS Investment Management", {"": self.many("0001442857", "0001140601")}, subs)
        assert result is None

    def test_a_form_or_tag_apart_is_still_the_name(self):
        subs = {"0000879316": self.sub("SAMSUNG ELECTRONICS CO LTD /FI", forms=("SC 13G",)),
                "0001087051": self.sub("Bertelsmann SE & Co. KGaA")}
        assert self._lookup("Samsung Electronics", {"": self.many("0000879316")}, subs)[0]["cik"] == "0000879316"
        assert self._lookup("Bertelsmann SE", {"": self.many("0001087051")}, subs)[0]["cik"] == "0001087051"

    def test_a_registrant_of_another_form_is_not_the_name(self):
        # findings item 264: 'eBay GmbH', asked by its base word, listed EBAY INC
        # (the key folds the form), and the filtered passes took it by similarity
        subs = {"0001065088": self.sub("EBAY INC")}
        for browse in ({"": self.many("0001065088")}, {"10-K": self.many("0001065088")}):
            assert self._lookup("eBay GmbH", browse, subs)[0] is None
            assert self._lookup("eBay Inc.", browse, subs)[0]["cik"] == "0001065088"
            assert self._lookup("eBay", browse, subs)[0]["cik"] == "0001065088"

    def test_a_registrant_that_bore_the_name_is_the_name(self):
        was = {**self.sub("KKR & Co. Inc."), "formerNames": [{"name": "KKR & Co. L.P."}]}
        for browse in ({"": self.many("0001404912")}, {"10-K": self.many("0001404912")}):
            assert self._lookup("KKR & Co. L.P.", browse, {"0001404912": was})[0]["cik"] == "0001404912"
            assert self._lookup("KKR & Co. L.P.", browse, {"0001404912": self.sub("KKR & Co. Inc.")})[0] is None

    def test_the_filtered_passes_keep_the_closest_name(self):
        # the 10-K/20-F passes' rule stays similarity: "Tesla Motors" is TESLA INC
        # at 0.73 though the keys differ — a filtered list has no namesakes to fear
        subs = {"0001318605": self.sub("TESLA INC")}
        result, asked, _ = self._lookup("Tesla Motors", {"10-K": self.many("0001318605")}, subs)
        assert result == {"cik": "0001318605", "name": "TESLA INC"} and asked == ["10-K"]

    def test_an_adr_programme_is_not_the_company(self):
        # the user's rule of 2026-10-30, applied where the type-free pass meets it
        subs = {"0001668748": self.sub("Naspers Ltd/ADR", forms=("F-6",)), "0001106051": self.sub("NASPERS LTD"),
                "0001163420": self.sub("MTN GROUP LTD/ADR", forms=("F-6",))}
        assert self._lookup("Naspers", {"": self.many("0001668748", "0001106051")}, subs)[0]["cik"] == "0001106051"
        assert self._lookup("MTN Group", {"": self.many("0001163420")}, subs)[0] is None

    def test_edgar_duplicates_go_to_the_one_that_files_what_we_read(self):
        # CITADEL SECURITIES LLC twice: the broker-dealer's FOCUS reports (listed
        # first, filed last) and the SC 13D/G + Form 4 filer
        subs = {"0001146184": self.sub("CITADEL SECURITIES LLC", forms=("X-17A-5", "FOCUSN"), dates=("2026-02-27",)),
                "0001307720": self.sub("CITADEL SECURITIES LLC", forms=("SC 13G", "4"), dates=("2022-09-13",))}
        result, _, _ = self._lookup("Citadel Securities Llc", {"": self.many("0001146184", "0001307720")}, subs)
        assert result["cik"] == "0001307720"

    def test_edgar_duplicates_then_to_the_one_that_filed_last(self):
        # NESTLE SA twice, neither with a form we read: the live registrant wins
        subs = {"0000800921": self.sub("NESTLE SA /FI", forms=("ARS",), dates=("2009-07-07",)),
                "0000792990": self.sub("NESTLE SA", forms=("F-6",), dates=("2026-02-20",))}
        result, _, _ = self._lookup("Nestle", {"": self.many("0000800921", "0000792990")}, subs)
        assert result["cik"] == "0000792990"

    def test_search_company_asks_the_index_before_the_full_text_search(self):
        from app.scraper import sec_lookup
        result, asked, _ = self._lookup("Valor Management Corp.",
                                        {"": self.lone("0001512888", "Valor Management Corp.")},
                                        fn=sec_lookup.search_company)
        assert result == {"cik": "0001512888", "name": "Valor Management Corp."}
        assert asked == ["10-K", "20-F", ""]

    def test_the_list_shape_reads_the_cik_from_the_entry_when_the_id_lacks_it(self):
        import xml.etree.ElementTree as ET
        from app.scraper import sec_lookup
        feed = (f'<feed xmlns="{self.ATOM}"><entry><id>urn:tag:www.sec.gov:x</id><content>'
                f'<company-info><cik>51734</cik></company-info></content></entry></feed>')
        assert sec_lookup._browse_registrants(ET.fromstring(feed)) == [("0000051734", None)]


class TestFundVehicles:
    def test_a_fund_word_the_query_lacks_scores_zero(self):
        from app.scraper.sec_lookup import _name_similarity
        assert _name_similarity("Baillie Gifford & Co", "BAILLIE GIFFORD FUNDS") == 0.0
        assert _name_similarity("Blackstone", "Blackstone Private Credit Fund") == 0.0
        assert _name_similarity("iShares", "iShares Trust") == 0.0

    def test_a_fund_word_the_query_has_is_kept(self):
        from app.scraper.sec_lookup import _name_similarity
        assert _name_similarity("Northern Trust", "NORTHERN TRUST CORP") == 1.0
        assert _name_similarity("Vanguard Funds", "VANGUARD FUNDS") == 1.0
        assert _name_similarity("Trustmark", "TRUSTMARK CORP") == 1.0     # a word, not a prefix

    def test_and_co_is_a_legal_form(self):
        from app.scraper.sec_lookup import _ticker_normalize
        assert _ticker_normalize("BAILLIE GIFFORD & CO") == _ticker_normalize("Baillie Gifford") == "baillie gifford"
        assert _ticker_normalize("Procter & Gamble Co") == "procter & gamble"


class TestPersonCikLookup:
    """EDGAR names a person surname first and its name search matches from the
    start: "Robyn Denholm" found nobody, "Denholm Robyn" finds her (findings
    item 29). The two answer shapes are EDGAR's real ones: one match names the
    filer (company-info + conformed-name), several give CIKs alone."""

    ONE = ("<feed><company-info><cik>0001242782</cik>"
           "<conformed-name>DENHOLM ROBYN M</conformed-name></company-info></feed>")
    MANY = ("<feed><entry><content><company-info name=\"ARRAY(0x1)\"><cik>0001145065</cik>"
            "</company-info></content></entry><entry><content><company-info name=\"ARRAY(0x2)\">"
            "<cik>0001235136</cik></company-info></content></entry></feed>")
    NONE = "<feed><author><name>Webmaster</name></author></feed>"

    def _lookup(self, name, answers):
        from app.scraper import sec_client, sec_lookup
        asked = []

        def get(url, params):
            asked.append(params["company"])
            resp = MagicMock()
            resp.text = answers.get(params["company"], self.NONE)
            return resp
        client = MagicMock()
        client.get.side_effect = get
        with patch.object(sec_client, "_get_client", return_value=client), patch("time.sleep"):
            return sec_lookup._lookup_person_ciks(name), asked

    def test_surname_first_is_asked_first(self):
        found, asked = self._lookup("Robyn Denholm", {"Denholm Robyn": self.ONE})
        assert found == ["0001242782"] and asked == ["Denholm Robyn"]

    def test_a_middle_initial_and_a_suffix_are_left_out(self):
        _, asked = self._lookup("Thomas S. Murphy, Jr.", {})
        assert asked == ["Murphy Thomas", "Thomas S. Murphy"]

    def test_an_sec_styled_name_is_found_as_given(self):
        found, asked = self._lookup("DENHOLM ROBYN M", {"DENHOLM ROBYN M": self.ONE})
        assert found == ["0001242782"] and asked == ["M DENHOLM", "DENHOLM ROBYN M"]

    def test_one_match_with_another_name_is_refused(self):
        found, _ = self._lookup("Robyn Smith", {"Smith Robyn": self.ONE, "Robyn Smith": self.ONE})
        assert found == []

    def test_several_matches_are_all_candidates(self):
        found, _ = self._lookup("Thomas Murphy", {"Murphy Thomas": self.MANY})
        assert found == ["0001145065", "0001235136"]

    def test_a_failed_search_tries_the_name_as_given(self):
        from app.scraper import sec_client, sec_lookup
        import httpx
        client = MagicMock()
        ok = MagicMock(text=self.ONE)
        client.get.side_effect = [httpx.ConnectError("down"), ok]
        with patch.object(sec_client, "_get_client", return_value=client), patch("time.sleep"):
            assert sec_lookup._lookup_person_ciks("Robyn M. Denholm") == ["0001242782"]


class TestHolderDisplayName:
    """findings item 182: `.title()` on every 13D/G filer's name gave "Llc" and
    "Nea 18 …", and one filer two spellings."""

    @pytest.mark.parametrize("raw", [
        "Sr One Capital Management, LLC", "NEA 18 Venture Growth Equity, L.P.", "BlackRock, Inc.",
        "McDonald's Corp", "de Shaw & Co., L.P.", "FMR LLC a", "OrbiMed Capital GP IX LLC"])
    def test_a_name_in_ordinary_casing_is_kept_as_written(self, raw):
        from app.scraper.sec_lookup import holder_display_name
        assert holder_display_name(raw) == raw

    @pytest.mark.parametrize("raw, shown", [
        ("VANGUARD GROUP INC", "Vanguard Group Inc"),
        ("BIGLARI, SARDAR", "Biglari, Sardar"),
        ("T. ROWE PRICE ASSOCIATES INC /MD/", "T. Rowe Price Associates Inc /Md/"),
        ("3M CO", "3M Co"),
        # the initials of a legal form stay
        ("FMR LLC", "Fmr LLC"), ("PEI INR HOLDINGS, L.P.", "Pei Inr Holdings, L.P."),
        ("BAILLIE GIFFORD OVERSEAS LLP", "Baillie Gifford Overseas LLP"), ("BARCLAYS PLC", "Barclays PLC"),
        ("NGP XI US HOLDINGS, L.P.", "Ngp XI US Holdings, L.P."), ("WELLS FARGO BANK, N.A.", "Wells Fargo Bank, N.A."),
        # those that are also a word: only as the last word
        ("UBS AG", "Ubs AG"), ("BANK OF AMERICA NA", "Bank Of America NA"), ("SA CAPITAL LLC", "Sa Capital LLC"),
        ("AG", "Ag"), ("AS GOOD AS GOLD AS", "As Good As Gold AS"),
        ("FMR LLC, TRUSTEE", "Fmr LLC, Trustee"), ("ABC (USA) INC", "Abc (USA) Inc"),
        # roman numerals, not single letters or words spelt in their letters
        ("KING LOUIS XIV FUND III", "King Louis XIV Fund III"), ("FUND I", "Fund I"), ("MIX VI", "Mix VI"),
        ("VIVID XL", "Vivid Xl"),
        # apostrophes
        ("MCDONALD'S CORP", "Mcdonald's Corp"), ("O'NEIL JOHN", "O'Neil John"),
        # spacing
        ("  PEI  INR HOLDINGS ", "Pei Inr Holdings"), ("", ""), (None, "")])
    def test_a_name_wholly_in_capitals_is_brought_to_ordinary_casing(self, raw, shown):
        from app.scraper.sec_lookup import holder_display_name
        assert holder_display_name(raw) == shown


class TestSurnameFirstToNatural:
    """findings item 184: EDGAR's record names a person surname first."""

    @pytest.mark.parametrize("record, spoken", [
        ("Icahn Carl C", "Carl C Icahn"),
        ("Diller Barry", "Barry Diller"),
        ("Gates Melinda French", "Melinda French Gates"),
        ("Zyuzin Kirill I.", "Kirill I. Zyuzin"),
        # what follows the name stays behind it
        ("Timken Ward J Jr", "Ward J Timken Jr"),
        ("Stafford John S III", "John S Stafford III"),
        ("Bos Peter H. Jr.", "Peter H. Bos Jr."),
        # a surname keeps the particles it begins with
        ("von Ahn Luis", "Luis von Ahn"),
        ("Van Der Merwe John", "John Van Der Merwe"),
        ("  Fine   W  Morris ", "W Morris Fine"),
        # the comma some records set after the surname goes with the turn
        ("BIGLARI, SARDAR", "SARDAR BIGLARI"),
        ("WESCHLER, R. TED", "R. TED WESCHLER"),
        ("de la Cruz, Ana Maria", "Ana Maria de la Cruz"),
        # a suffix set right after the surname goes to the end with it (item 186)
        ("Umpleby III Donald J", "Donald J Umpleby III"),
        ("Parker, Jr. Elton C.", "Elton C. Parker Jr."),
    ])
    def test_the_surname_goes_last(self, record, spoken):
        from app.scraper.sec_lookup import surname_first_to_natural
        assert surname_first_to_natural(record) == spoken

    @pytest.mark.parametrize("name, kept", [
        ("Cher", "Cher"), ("", ""),
        # a lone surname with what follows it
        ("Smith Jr", "Smith Jr"),
        # a particle that IS the surname, with one given name
        ("Le Minh", "Minh Le"),
    ])
    def test_a_name_with_nothing_to_move_stays(self, name, kept):
        from app.scraper.sec_lookup import surname_first_to_natural
        assert surname_first_to_natural(name) == kept


class TestARecordThatMarksItsSurnameInCapitals:
    """findings item 232: "FERGUSON Lewis H" read "Lewis H FERGUSON", "MEJIA
    BARBERENA Sebastian" read "BARBERENA Sebastian MEJIA"."""

    @pytest.mark.parametrize("record, shown", [
        ("FERGUSON Lewis H", "Lewis H Ferguson"),
        ("MEJIA BARBERENA Sebastian", "Sebastian Mejia Barberena"),          # every capital word is surname
        ("GARCIA NARANJO ALVAREZ Guillermo", "Guillermo Garcia Naranjo Alvarez"),
        ("MCCARTHY Kevin", "Kevin McCarthy"),                                # the casing is the person rule's
        ("O'BRIEN Conan", "Conan O'Brien"),
        ("FOLCH VIADERO Salvi Rafael Jr.", "Salvi Rafael Folch Viadero Jr."),  # a suffix goes last
        ("SMITH JR John A", "John A Smith JR"),
        ("KEOUGH Donald R /NY", "Donald R Keough"),
    ])
    def test_the_capital_words_are_the_surname(self, record, shown):
        assert person_record_name(record) == shown

    @pytest.mark.parametrize("record, shown", [
        ("COOK TIMOTHY D", "Timothy D Cook"),            # wholly in capitals marks nothing
        ("Cook Timothy D", "Timothy D Cook"),
        ("Hunt James W III", "James W Hunt III"),        # capitals that do not lead
        ("FERGUSON L H", "L H Ferguson"),                # initials after it: still wholly capitals
        ("O Connor Thomas L", "Connor Thomas L O"),
    ])
    def test_a_record_that_marks_none_is_turned_as_before(self, record, shown):
        assert person_record_name(record) == shown

    def test_a_13dg_filer_is_named_by_the_same_rule(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from app.scraper import sec_13dg
        st = SimpleNamespace(is_individual=True, signatures=[], names=[])
        inv = {"investor_name": "MEJIA BARBERENA Sebastian", "investor_cik": "0002123769"}
        with patch.object(sec_13dg.sec_filer, "fetch_filer_name", return_value=None):
            assert sec_13dg._shown_name(inv, st) == "Sebastian Mejia Barberena"
