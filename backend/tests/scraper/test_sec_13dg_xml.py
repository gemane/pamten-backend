"""Reading a structured 13D/G statement (app/scraper/sec_13dg_xml.py): the era, the reporting
persons, the shares held and voted, group members.

Part of test_sec_edgar.py until 2026-11-25, when sec_edgar.py was split into modules."""

import httpx
import pytest

from tests.scraper.sec_statement_fakes import _fixture, _serve


class TestStructuredFilings:
    """The SEC's Dec-2024 modernization made 13D/G machine-readable, which is
    where the group membership behind AB InBev's voting bloc comes from — no
    Item 6 prose. Two schedules, two sets of tag names for the same facts."""

    def test_reads_the_13g_spelling(self):
        from app.scraper.sec_13dg_xml import _parse_13dg_xml
        d = _parse_13dg_xml(_fixture("13g_vanguard.xml"))
        assert d["issuer_cik"] == "0000320193"
        assert d["issuer_name"] == "Apple Inc"
        assert len(d["persons"]) == 1
        assert d["persons"][0]["percent"] == 7.48
        assert d["persons"][0]["type_code"] == "IA"

    def test_reads_the_13d_spelling(self):
        # issuerCIK / percentOfClass / reportingPersonInfo — a 13G-only reader
        # returns nothing at all here, which is what used to happen.
        from app.scraper.sec_13dg_xml import _parse_13dg_xml
        d = _parse_13dg_xml(_fixture("13d_tactical.xml"))
        assert d["issuer_cik"] == "0002041208"
        assert d["persons"][0]["percent"] == 11.7
        assert [p["name"] for p in d["persons"]] == [
            "Blue Bird Capital Enterprises LLC", "Justus Parmar"]

    @pytest.mark.parametrize("name, number", [("13da_brc_abinbev_2026.xml", 8), ("13da_buffett_estate_berkshire_2026.xml", 83),
                                              ("13d_tactical.xml", None)])
    def test_which_amendment_of_its_schedule_it_is(self, name, number):
        from app.scraper.sec_13dg_xml import _parse_13dg_xml
        assert _parse_13dg_xml(_fixture(name))["amendment_no"] == number        # an original has none (findings item 383)

    def test_every_group_member_gets_its_own_numbers(self):
        # Wellington's four blocks are NOT identical: the fourth reports 5.1 and
        # 28,489,718 where the others report 5.4 and 28,990,296. A lookup that
        # searches the whole document instead of the person's own subtree hands
        # every member the first block's figures.
        from app.scraper.sec_13dg_xml import _parse_13dg_xml
        d = _parse_13dg_xml(_fixture("13ga_wellington.xml"))
        assert [p["percent"] for p in d["persons"]] == [5.4, 5.4, 5.4, 5.1]
        assert d["persons"][3]["shared_voting"] == 28489718
        assert d["persons"][0]["shared_voting"] == 28990296
        # `percent` and `shared_voting` are what pin the scoping here — they are
        # the two fields these four real blocks disagree on. All four report
        # sole voting and sole dispositive of 0, so those columns would look
        # identical however they were read; the mechanism is shared, so proving
        # it on these two proves it for the row.

    def test_the_items_percentage_does_not_leak_in(self):
        # The same tag reappears further down the document with a different
        # value (5.36). No person may be given it.
        from app.scraper.sec_13dg_xml import _parse_13dg_xml
        d = _parse_13dg_xml(_fixture("13ga_wellington.xml"))
        assert 5.36 not in [p["percent"] for p in d["persons"]]

    def test_the_security_the_percentages_measure_is_captured(self):
        # Without this, 22.3% of one share class and 9.7% of another look
        # addable — which is how Grupo Televisa reached 115.9% of itself.
        from app.scraper.sec_13dg_xml import _parse_13dg_xml
        assert _parse_13dg_xml(_fixture("13g_vanguard.xml"))["class_title"] == "Common Stock"
        assert _parse_13dg_xml(_fixture("13d_tactical.xml"))["class_title"] == \
            "Common Shares, par value $0.0001 per share"

    def test_decimal_and_integer_share_counts_both_parse(self):
        from app.scraper.sec_13dg_xml import _parse_13dg_xml
        d13d = _parse_13dg_xml(_fixture("13d_tactical.xml"))   # "1598232.00"
        d13g = _parse_13dg_xml(_fixture("13g_vanguard.xml"))   # "145321305"
        assert d13d["persons"][0]["sole_dispositive"] == 1598232
        assert d13g["persons"][0]["sole_voting"] == 145321305

    def test_an_absent_row_stays_absent(self):
        # None and 0 mean different things to _split_stake; conflating them
        # invents a 0% stake.
        from app.scraper.sec_13dg_xml import _xml_num
        import xml.etree.ElementTree as ET
        el = ET.fromstring("<a><soleVotingPower>0</soleVotingPower></a>")
        assert _xml_num(el, "soleVotingPower") == 0
        assert _xml_num(el, "soleDispositivePower") is None

    def test_junk_is_not_a_filing(self):
        from app.scraper.sec_13dg_xml import _parse_13dg_xml
        assert _parse_13dg_xml("<html>404</html>") is None
        assert _parse_13dg_xml("not xml at all <<<") is None


class TestAnEmptyCoverIsReadFromItem4:
    """CIBC's 13G/A on Infinity Natural Resources names the holder on its cover
    and nothing else; the figures stand in Item 4 (findings item 465)."""

    COVER = "<reportingPersonName>CIBC Private Wealth Group LLC</reportingPersonName>"
    ROWS = ("percent", "aggregate", "sole_voting", "shared_voting", "sole_dispositive", "shared_dispositive")

    def test_the_only_persons_figures(self):
        from app.scraper.sec_13dg_xml import _parse_13dg_xml, _shares_held, _stake_from_person
        d = _parse_13dg_xml(_fixture("13ga_cibc_infinity_2026.xml"))
        [p] = d["persons"]
        assert (p["percent"], p["aggregate"], p["sole_dispositive"], p["shared_dispositive"]) == (4.58, 715562, 715562, 0)
        assert (p["sole_voting"], p["shared_voting"]) == (715, 0)       # the filer typed "715.562"; the stake does not hang on it
        assert _stake_from_person(d, p) == (4.58, None)
        assert _shares_held({"sole_dispositive": 715562, "shared_dispositive": 0}, p["aggregate"], in_group=False) == 715562

    @pytest.mark.parametrize("old, new, percent, aggregate, disposes", [
        # what the cover states is the statement's, a zero too …
        (COVER, COVER + "<classPercent>0.0</classPercent>", 0.0, None, None),
        # … and Item 4 fills the rest: Wasatch on Valvoline gave its power rows there
        (COVER, COVER + "<soleDispositivePower>9.00</soleDispositivePower>", 4.58, 715562, 9),
        # words are no figure: "1,0505,123. This includes (a) …", Akin on U.S. Gold
        ("715,562</amount", "715,562. This includes (a) 910,123 shares</amount", 4.58, None, 715562),
        ("4.58%", "See Item 11 of the cover page", None, 715562, 715562),
        ("715,562</amount", "-38716</amount", 4.58, None, 715562),
    ])
    def test_what_is_taken_and_what_is_not(self, old, new, percent, aggregate, disposes):
        from app.scraper.sec_13dg_xml import _parse_13dg_xml
        raw = _fixture("13ga_cibc_infinity_2026.xml")
        assert raw.count(old) == 1
        [p] = _parse_13dg_xml(raw.replace(old, new))["persons"]
        assert (p["percent"], p["aggregate"], p["sole_dispositive"]) == (percent, aggregate, disposes)

    def test_the_figures_of_several_are_nobodys_own(self):
        from app.scraper.sec_13dg_xml import _parse_13dg_xml
        block = f"<coverPageHeaderReportingPersonDetails>{self.COVER}</coverPageHeaderReportingPersonDetails>"
        raw = _fixture("13ga_cibc_infinity_2026.xml")
        for second in (block, block.replace(self.COVER, "")):           # … also where the second has no name
            persons = _parse_13dg_xml(raw.replace(block, block + second))["persons"]
            assert [p[k] for p in persons for k in self.ROWS] == [None] * 6 * len(persons)

    def test_a_zero_in_item_4_is_an_exit(self):
        """Reinhart Partners' last report on Marcus & Millichap: an empty cover, 0 shares and 0 % below. Read as
        "nothing read", the older statement stayed the holder's newest and the holding open."""
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        entry = """<entry><category term="{form}"/><content type="text/xml"><filing-href>https://x.test/i.htm</filing-href>
            <filing-date>{day}</filing-date><accession-number>{acc}</accession-number><file-number>005-00001</file-number></content></entry>"""
        feed = ('<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">'
                + entry.format(form="SCHEDULE 13G/A", day="2026-02-02", acc="0001298088-26-000001")
                + entry.format(form="SCHEDULE 13G", day="2025-12-01", acc="0001298088-25-000023") + "</feed>")
        raw = _fixture("13ga_cibc_infinity_2026.xml")
        left = raw.replace("715,562<", "0<").replace("715.562<", "0<").replace("4.58%", "0").replace("11/05/2025", "12/31/2025")
        first = raw.replace(self.COVER, self.COVER + "<reportingPersonBeneficiallyOwnedAggregateNumberOfShares>965562.00"
                                        "</reportingPersonBeneficiallyOwnedAggregateNumberOfShares><classPercent>6.3</classPercent>")
        url = "https://www.sec.gov/Archives/edgar/data/2029118/{}/primary_doc.xml"
        with patch.object(sec_client, "_get_text", side_effect=_serve(feed, {
                url.format("000129808826000001"): left, url.format("000129808825000023"): first})), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("INFINITY NATURAL RESOURCES, INC.", "0002029118")
        assert [(r["stake_percent"], r["shares"], r["until"]) for r in res] == [(6.3, 965562, "2025-12-31")]


class TestEraDetection:
    def test_modern_form_names_have_xml(self):
        from app.scraper.sec_13dg_xml import _is_structured
        assert _is_structured("SCHEDULE 13D") is True
        assert _is_structured("SCHEDULE 13G/A") is True

    def test_legacy_form_names_do_not(self):
        from app.scraper.sec_13dg_xml import _is_structured
        assert _is_structured("SC 13D") is False
        assert _is_structured("SC 13G/A") is False

    def test_other_schedules_are_not_mistaken_for_13s(self):
        # "SCHEDULE" alone would catch SCHEDULE TO-I and friends.
        from app.scraper.sec_13dg_xml import _is_structured
        assert _is_structured("SCHEDULE TO-I") is False
        assert _is_structured("SCHEDULE 14A") is False


class TestXmlIssuerVerification:
    """Two tiers. The CIK is strong but agent-typed — the Embraer mis-file came
    from that same keyboard — while the name can be years out of date."""

    def test_the_matching_cik_is_enough(self):
        from app.scraper.sec_13dg_xml import _xml_issuer_matches
        xml = {"issuer_cik": "0000320193", "issuer_name": "Apple Inc"}
        assert _xml_issuer_matches(xml, "320193", ["Apple Inc"]) is True

    def test_a_stale_name_with_the_right_cik_survives(self):
        # Wellington's real filing: correct CIK, "The NASDAQ OMX Group, Inc."
        from app.scraper.sec_13dg_xml import _xml_issuer_matches
        xml = {"issuer_cik": "0001120193", "issuer_name": "The NASDAQ OMX Group, Inc."}
        assert _xml_issuer_matches(xml, "1120193", ["Nasdaq, Inc."]) is True

    def test_the_matching_cik_carries_a_name_that_shares_nothing(self):
        # The case the CIK tier exists for: a rename with no word in common.
        # Alphabet's CIK still carries filings that say "Google Inc." — token
        # overlap is zero, so only the CIK keeps this real owner.
        from app.scraper.sec_13dg_xml import _xml_issuer_matches
        xml = {"issuer_cik": "0001652044", "issuer_name": "Google Inc."}
        assert _xml_issuer_matches(xml, "1652044", ["Alphabet Inc."]) is True

    def test_a_wrong_cik_with_a_matching_name_survives(self):
        # The mirror case: the agent typed the wrong CIK but the name is ours.
        from app.scraper.sec_13dg_xml import _xml_issuer_matches
        xml = {"issuer_cik": "0009999999", "issuer_name": "Embraer S.A."}
        assert _xml_issuer_matches(xml, "1355444", ["Embraer"]) is True

    def test_a_filing_about_another_company_is_dropped(self):
        # Eve Holding, in structured form: both tiers disagree.
        from app.scraper.sec_13dg_xml import _xml_issuer_matches
        xml = {"issuer_cik": "0001823652", "issuer_name": "Eve Holding, Inc."}
        assert _xml_issuer_matches(xml, "1355444", ["Embraer"]) is False

    def test_no_stated_issuer_is_not_a_mismatch(self):
        from app.scraper.sec_13dg_xml import _xml_issuer_matches
        assert _xml_issuer_matches({"issuer_cik": None}, "1355444", ["Embraer"]) is True


class TestStakeFromStructuredFilings:
    def test_a_stated_denominator_is_preferred_over_a_derived_one(self):
        # The two must disagree or the test proves nothing. Stated 1,250,000
        # gives 8.0%; deriving from 500,000 at 50% would give 1,000,000 and
        # therefore 10.0%. `percentOfClass` is often two significant figures,
        # so the stated figure is the better one whenever the filer gives it.
        from app.scraper.sec_13dg_xml import _stake_from_person
        person = {"name": "X", "sole_voting": 0, "shared_voting": 500000,
                  "sole_dispositive": 100000, "shared_dispositive": 0,
                  "aggregate": 500000, "percent": 50.0}
        # A group member (co-filer present): its individual 100,000 of a stated
        # 1,250,000 is 8.0%, and the 50% is the bloc.
        xml = {"comment_text": "based on a total of 1,250,000 shares issued and outstanding",
               "persons": [person, {"name": "Co-Filer LLC"}]}
        stake, voting = _stake_from_person(xml, person)
        assert stake == 8.0, "the derived denominator was used despite a stated one"
        assert voting == 50.0

    def test_derivation_is_the_fallback_when_nothing_is_stated(self):
        from app.scraper.sec_13dg_xml import _stake_from_person
        person = {"name": "X", "sole_voting": 0, "shared_voting": 1020598157,
                  "sole_dispositive": 159121937, "shared_dispositive": 0,
                  "aggregate": 1020598157, "percent": 51.7}
        # Altria in the AB InBev Voting Agreement — a group member, so its own
        # 159M is derived against the bloc's total.
        xml = {"comment_text": "", "persons": [person, {"name": "Co-Filer LLC"}]}
        stake, voting = _stake_from_person(xml, person)
        assert stake == pytest.approx(8.06, abs=0.01)   # Altria's real holding
        assert voting == 51.7

    def test_a_zero_percent_amendment_does_not_divide_by_zero(self):
        # A 13G/A reporting 0% is a filer announcing it has exited; common.
        from app.stake_figures import class_total
        assert class_total(0, 0.0) is None
        assert class_total(1000, 0.0) is None
        assert class_total(None, 5.0) is None

    def test_a_lone_filer_keeps_its_reported_percentage(self):
        from app.scraper.sec_13dg_xml import _parse_13dg_xml, _stake_from_person
        d = _parse_13dg_xml(_fixture("13g_vanguard.xml"))
        stake, voting = _stake_from_person(d, d["persons"][0])
        assert stake == 7.48 and voting is None

    def test_a_lone_party_to_a_voting_agreement_gets_its_own_stake(self):
        # Altria's 2025 13D/A, the structured kind, names ONE reporting person
        # — so it read as a lone custodian and row 13's 51.9% (the Voting
        # Agreement bloc) became Altria's stake: AB InBev's "majority owner".
        # Altria disposes of 159,121,937 shares of its own — 8.1% — and shares
        # the vote over 1,020,598,157.
        from app.scraper.sec_13dg_xml import _parse_13dg_xml, _stake_from_person
        d = _parse_13dg_xml(_fixture("13d_altria_abinbev.xml"))
        assert len(d["persons"]) == 1 and d["schedule"] == "13D"
        stake, voting = _stake_from_person(d, d["persons"][0])
        assert stake == pytest.approx(8.1, abs=0.02)
        assert voting == 51.9

    def test_a_lone_custodian_and_a_lone_owner_stay_as_they_were(self):
        from app.scraper.sec_13dg_text import _split_stake
        total = 1_000_000
        # custodian: nothing it can sell alone, everything shared → its percent
        assert _split_stake({"sole_voting": 0, "shared_voting": 50_000, "sole_dispositive": 0,
                             "shared_dispositive": 60_000}, total, 6.0) == (6.0, None)
        # some sole, the rest disposed of jointly, votes no more than it disposes of → its percent
        assert _split_stake({"sole_voting": 0, "shared_voting": 60_000, "sole_dispositive": 10_000,
                             "shared_dispositive": 50_000}, total, 6.0) == (6.0, None)
        # can sell nothing alone, votes a little more than it disposes of
        # jointly: still a custodian's shape, not an owner in an agreement
        assert _split_stake({"sole_voting": 0, "shared_voting": 70_000, "sole_dispositive": 0,
                             "shared_dispositive": 60_000}, total, 7.0) == (7.0, None)
        # the boundary: votes exactly what it disposes of is no agreement
        assert _split_stake({"shared_voting": 60_000, "sole_dispositive": 60_000,
                             "shared_dispositive": 0}, total, 6.0) == (6.0, None)

    def test_a_lone_agreement_party_counts_what_it_disposes_of_jointly_too(self):
        # votes 500k, can sell 100k alone and 50k jointly → owns 150k = 15%; 50% is the bloc
        from app.scraper.sec_13dg_text import _split_stake
        rows = {"sole_voting": 0, "shared_voting": 500_000, "sole_dispositive": 100_000,
                "shared_dispositive": 50_000}
        assert _split_stake(rows, 1_000_000, 50.0) == (15.0, 50.0)
        # no denominator: the bloc is certain, the stake is not invented
        assert _split_stake(rows, None, 50.0) == (None, 50.0)


class TestPersonSelection:
    def test_the_filer_is_picked_out_of_the_group(self):
        from app.scraper.sec_13dg_xml import _select_person
        xml = {"persons": [{"name": "A", "cik": "0000000111"},
                           {"name": "B", "cik": "0000000222"}]}
        assert _select_person(xml, "222")["name"] == "B"

    def test_a_block_of_its_own_cik_is_used_when_none_is_the_filer(self):
        from app.scraper.sec_13dg_xml import _select_person
        xml = {"persons": [{"name": "A", "cik": "0000000111"}, {"name": "B", "cik": None}]}
        assert _select_person(xml, "999") == {"name": "A", "cik": "0000000111"}

    def test_cik_less_blocks_pick_the_one_edgar_names_the_filer(self):
        # Berkshire's 13Gs: no block carries a CIK and Warren E. Buffett comes
        # first. The first block on Berkshire's CIK made a Person "Warren E.
        # Buffett" sec:0001067983 with twelve of Berkshire's stakes (item 21).
        from app.scraper.sec_13dg_xml import _select_person
        xml = {"persons": [{"name": "Warren E. Buffett", "cik": None},
                           {"name": "Berkshire Hathaway Inc.", "cik": None}]}
        picked = _select_person(xml, "0001067983", lambda cik, day: ["BERKSHIRE HATHAWAY INC"])
        assert picked == {"name": "Berkshire Hathaway Inc.", "cik": "0001067983"}
        assert xml["persons"][0]["cik"] is None            # never the filer's CIK on another name

    def test_a_person_filer_is_matched_in_edgar_word_order(self):
        from app.scraper.sec_13dg_xml import _select_person
        xml = {"persons": [{"name": "Berkshire Hathaway Inc.", "cik": None},
                           {"name": "Warren E. Buffett", "cik": None}]}
        picked = _select_person(xml, "0000315090", lambda cik, day: ["BUFFETT WARREN E"])
        assert picked["name"] == "Warren E. Buffett" and picked["cik"] == "0000315090"

    def test_no_block_named_as_the_filer_skips_the_filing(self, caplog):
        from app.scraper.sec_13dg_xml import _select_person
        xml = {"persons": [{"name": "A Fund", "cik": None}, {"name": "B Fund", "cik": None}], "schedule": "13G", "issuer_name": "APPLE INC"}
        assert _select_person(xml, "999", lambda cik, day: ["SOMEONE ELSE LLC"]) is None
        # … and says so where a rebuild's log shows it (findings item 377)
        assert [(r.levelname, r.message) for r in caplog.records] == [
            ("WARNING", "SEC EDGAR: no reporting person of the 13G on 'APPLE INC' is the filer (CIK 999, SOMEONE ELSE LLC); skipping the filing")]
        assert _select_person(xml, "999") is None          # no name to match by
        assert _select_person(xml, "999", lambda cik, day: []) is None and "CIK 999, no name known" in caplog.text
        assert all(p["cik"] is None for p in xml["persons"])

    #: covers of 13Gs as filed: (the names EDGAR has for the filer since the statement's day, the rows, which is the filer's)
    COVERS = [
        # renamed since: the name of the statement's day comes first (findings item 377)
        (["FRANKLIN RESOURCES INC", "FRANKLIN TEMPLETON INC"], ["Charles B. Johnson", "Rupert H. Johnson, Jr.", "Franklin Resources, Inc."], 2),
        (["Sands Capital Ventures, LLC", "Sands Capital Alternatives, LLC"], [
            "Sands Capital Global Innovation Fund II, L.P.", "SANDS CAPITAL MANAGEMENT, LLC", "Sands Capital Ventures, LLC"], 2),
        (["BUFFETT WARREN E", "Estate of Warren E. Buffett, Deceased, Personal Corepresentatives"], ["Berkshire Hathaway Inc.", "Warren E. Buffett"], 1),
        # spelled another way than EDGAR
        (["LEFKOFSKY ERIC P"], ["Blue Media, LLC", "Gray Media, LLC", "Lefkofsky Family 2025 GRAT", "Eric Paul Lefkofsky"], 3),
        (["Novogratz Michael"], ["Galaxy Group Investments LLC", "Michael E. Novogratz", "Novofam Macro LLC"], 1),
        (["Wynn Kevyn Q."], ["Gillian Wynn", "Elaine P. Wynn Family Trust - 2016 dtd 5/24/2016", "Kevyn Wynn"], 2),
        (["Liang Jianzhang"], ["Chung Lau", "Smart Charm Limited", "James Jianzhang Liang"], 2),
        (["Finn Christopher Connor"], ["Eadwacer Holdings, LLC", "Christopher Finn"], 1),
        (["HOTCHKIS & WILEY CAPITAL MANAGEMENT LLC"], ["Vanguard Windsor II Fund", "Hotchkis and Wiley Capital Management, LLC"], 1),
        (["Oppenheimer & Close, LLC"], ["P. Oppenheimer Investment Parternship, LP", "Oppvest, LLC", "Carl K. Oppenheimer", "Oppenheimer + Close, LLC"], 3),
        (["TORONTO DOMINION BANK"], ["TD Securities Inc.", "The Toronto-Dominion Bank"], 1),
        (["Power Corp of Canada"], ["Great-West Lifeco Inc.", "PAFI, LLC", "Power Corporation of Canada"], 2),
        (["SCHRODER INVESTMENT MANAGEMENT GROUP"], ["Schroder Investment Management Limited", "Schroder Investment Management North America Limited",
                                                   "Schroders Investment Management Group"], 2),
        # the same words are enough, however far the legal form puts the two apart
        (["SUMMIT PARTNERS L P"], ["Summit Partners Growth Equity Fund IX-A, L.P.", "Summit Investors GE IX/VC IV, LLC", "Summit Partners, L.P."], 2),
        (["Amundi"], ["Amundi Asset Management S.A.S", "Amundi S.A."], 1),
        # both at once: the old name is the one it comes near
        (["HOTCHKIS & WILEY CAPITAL MANAGEMENT LLC", "NEW HORIZON LLC"], ["Vanguard Windsor II Fund", "Hotchkis and Wiley Capital Management, LLC"], 1),
        # two of one name: the legal form tells them apart; where it does not, the first
        (["ABRAMS CAPITAL MANAGEMENT, L.P."], ["Abrams Capital Management, LLC", "Abrams Capital Management, L.P."], 1),
        (["DEER IX & CO LTD"], ["Deer IX & Co. L.P.", "Deer IX & Co. Ltd."], 1),
        (["ABRAMS CAPITAL MANAGEMENT"], ["Abrams Capital Management, LLC", "Abrams Capital Management, L.P."], 0),
        # the same words come before the nearest row of an older name
        (["Foo Alpha Beta Gamma LLC", "Foo Delta LLC"], ["Foo Alpha Beta Gama LLC", "Foo Delta LLC"], 1),
        (["Foo Gamma Delta LLC"], ["Foo Gamma LLC", "Foo Delta LLC"], 0),                       # equally near: the first
        # near enough, and not: four words of five, four of six
        (["Foo Capital LP"], ["Bar Capital LP", "Foo LP"], 1), (["Foo Capital LP"], ["Bar Capital LP", "Foo Partners LP"], None),
    ]

    @pytest.mark.parametrize("names, rows, own", COVERS)
    def test_the_filers_row_among_several(self, names, rows, own):
        from app.scraper.sec_13dg_xml import _select_person
        asked = []
        xml = {"persons": [{"name": n, "cik": None} for n in rows], "event_date": "2026-06-30"}
        picked = _select_person(xml, "0000000777", lambda cik, day: asked.append((cik, day)) or names)
        assert (picked and picked["name"]) == (None if own is None else rows[own])
        assert [p["cik"] for p in xml["persons"]] == ["0000000777" if i == own else None for i in range(len(rows))]
        assert asked == [("0000000777", "2026-06-30")]

    def test_no_name_is_asked_for_where_every_row_has_a_cik(self):
        from app.scraper.sec_13dg_xml import _select_person
        asked = []
        xml = {"persons": [{"name": "Foo LLC", "cik": "0000000111"}, {"name": "Bar LLC", "cik": "0000000222"}]}
        assert _select_person(xml, "999", lambda cik, day: asked.append(cik) or ["BAR LLC"])["name"] == "Foo LLC" and asked == []

    def test_a_row_of_its_own_cik_is_never_the_filers_by_name(self):
        # a 13D: the namesake's number is another party's
        from app.scraper.sec_13dg_xml import _select_person
        xml = {"persons": [{"name": "Bar LLC", "cik": "0000000111"}, {"name": "Foo LLC", "cik": "0000000222"}, {"name": "Foo, L.L.C.", "cik": None}]}
        assert _select_person(xml, "999", lambda cik, day: ["FOO LLC"]) == {"name": "Foo, L.L.C.", "cik": "999"}
        assert xml["persons"][1]["cik"] == "0000000222"

    def test_a_lone_cik_less_block_is_the_filer(self):
        from app.scraper.sec_13dg_xml import _select_person
        asked = []
        xml = {"persons": [{"name": "Vanguard Capital Management", "cik": None}]}
        picked = _select_person(xml, "0000102909", asked.append)
        assert picked["cik"] == "0000102909" and asked == []

    def test_the_name_is_not_fetched_when_a_cik_matches(self):
        from app.scraper.sec_13dg_xml import _select_person
        asked = []
        xml = {"persons": [{"name": "A", "cik": None}, {"name": "B", "cik": "0000000222"}]}
        assert _select_person(xml, "222", asked.append)["name"] == "B" and asked == []

    def test_the_filer_name_ignores_legal_form_and_word_order(self):
        from app.scraper.sec_13dg_text import _same_filer_name
        assert _same_filer_name("Berkshire Hathaway Inc.", "BERKSHIRE HATHAWAY INC")
        assert _same_filer_name("Warren E. Buffett", "BUFFETT WARREN E")
        assert not _same_filer_name("National Indemnity Company", "BERKSHIRE HATHAWAY INC")
        assert not _same_filer_name("Berkshire Hathaway International Insurance Ltd.",
                                    "BERKSHIRE HATHAWAY INC")

    def test_no_persons_means_no_selection(self):
        from app.scraper.sec_13dg_xml import _select_person
        assert _select_person({"persons": []}, "1") is None


class TestGroupMembersFromSgml:
    def test_the_header_lines_are_read_one_per_member(self):
        from unittest.mock import patch
        from app.scraper import sec_13dg_xml, sec_client
        header = ("<pre>GROUP MEMBERS:\t\tJORGE PAULO LEMANN\n"
                  "GROUP MEMBERS:\t\tSTICHTING ANHEUSER-BUSCH INBEV\n"
                  "GROUP MEMBERS:\t\tRAYVAX SOCIETE D INVESTISSEMENTS S.A.\n"
                  "SUBJECT COMPANY:\nCOMPANY CONFORMED NAME: Anheuser-Busch InBev SA/NV\n</pre>")
        with patch.object(sec_client, "_get_text", return_value=header):
            got = sec_13dg_xml._sgml_group_members("1668717", "0001193125-24-230284")
        assert [g["name"] for g in got] == [
            "JORGE PAULO LEMANN", "STICHTING ANHEUSER-BUSCH INBEV",
            "RAYVAX SOCIETE D INVESTISSEMENTS S.A."]
        assert all(g["source"] == "sgml" and g["cik"] is None for g in got)

    def test_the_rest_of_the_header_is_not_swallowed(self):
        # The header is line-oriented. Flattening whitespace first makes a
        # single match run to the end of the document and return the whole
        # header as one enormous "name" — which is what happened.
        from unittest.mock import patch
        from app.scraper import sec_13dg_xml, sec_client
        header = "GROUP MEMBERS:\tA CORP\nSUBJECT COMPANY:\tSOMETHING ELSE\n"
        with patch.object(sec_client, "_get_text", return_value=header):
            got = sec_13dg_xml._sgml_group_members("1", "0000000000-00-000000")
        assert [g["name"] for g in got] == ["A CORP"]

    def test_what_a_party_was_called_before_is_no_part_of_its_name(self):
        # Compass Diversified's schedule of 2022-05-20 (findings item 382), as a structured block's
        from unittest.mock import patch
        from app.scraper import sec_13dg_xml, sec_client
        header = ("GROUP MEMBERS:\tANHOLT INVESTMENTS LTD. (FORMERLY KNOWN AS COMPASS GROUP INVESTMENTS, LTD.)\n"
                  "GROUP MEMBERS:\t\nGROUP MEMBERS:\tPATH SPIRIT LTD\n")
        with patch.object(sec_client, "_get_text", return_value=header):
            got = sec_13dg_xml._sgml_group_members("1", "0000000000-00-000000")
        assert [(g["name"], g.get("former_names")) for g in got] == [
            ("ANHOLT INVESTMENTS LTD.", ["COMPASS GROUP INVESTMENTS, LTD."]), ("PATH SPIRIT LTD", None)]
        assert "former_names" not in got[1]

    @pytest.mark.parametrize("answer, members", [(404, []), (503, None), (None, None)])
    def test_a_missing_header_lists_nobody_and_a_lost_one_says_nothing(self, answer, members):
        # findings item 401: taken for a header without members, a lost request ended the holding of a group
        from unittest.mock import patch
        from app.scraper import sec_13dg_xml, sec_client
        url = httpx.Request("GET", "https://www.sec.gov/x")
        error = (httpx.HTTPStatusError("no", request=url, response=httpx.Response(answer, request=url)) if answer
                 else httpx.ReadTimeout("slow"))
        with patch.object(sec_client, "_get_text", side_effect=error):
            assert sec_13dg_xml._sgml_group_members("1", "0000000000-00-000000") == members


class TestShareCountsAreKept:
    """A count is what the filing states; a percentage is a division we perform
    against a denominator that moves. Bevco's 5.9% went stale purely because AB
    InBev issued more shares — its holding never changed."""

    def test_a_lone_filer_keeps_its_holding(self):
        from app.scraper.sec_13dg_xml import _shares_held
        assert _shares_held({"sole_dispositive": 1099168953}, None) == 1099168953

    def test_dispositive_power_is_what_counts_not_voting(self):
        # What the filer can sell is what it owns. Altria votes a billion shares
        # and can dispose of 159 million.
        from app.scraper.sec_13dg_xml import _shares_held
        rows = {"sole_voting": 0, "shared_voting": 1020598157,
                "sole_dispositive": 159121937, "shared_dispositive": 0}
        assert _shares_held(rows, 1020598157) == 159121937

    def test_a_purely_joint_holder_reports_what_it_disposes_of_jointly(self):
        # BRC can sell nothing alone, but the Stichting it co-owns holds
        # 771,096,582 — a real number, where stake_percent has to say None.
        from app.scraper.sec_13dg_xml import _shares_held
        rows = {"sole_dispositive": 0, "shared_dispositive": 771096582}
        assert _shares_held(rows, 1033081237) == 771096582

    def test_the_aggregate_is_the_last_resort(self):
        from app.scraper.sec_13dg_xml import _shares_held
        assert _shares_held({}, 5000) == 5000
        assert _shares_held({}, None) is None

    def test_the_counts_reach_the_scrape_result(self):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        atom = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry><category term="SCHEDULE 13G"/><content type="text/xml">
            <filing-href>https://x.test/i.htm</filing-href>
            <filing-date>2026-04-29</filing-date>
            <accession-number>0002100119-26-000139</accession-number>
            <file-number>005-33632</file-number>
          </content></entry>
        </feed>"""
        url = ("https://www.sec.gov/Archives/edgar/data/320193/"
               "000210011926000139/primary_doc.xml")
        with patch.object(sec_client, "_get_text",
                          side_effect=_serve(atom, {url: _fixture("13g_vanguard.xml")})), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("Apple Inc", "0000320193")
        assert res[0]["shares"] == 1099168953
        # 7.48% of what? The stake is checkable only if both numbers survive.
        assert res[0]["stake_percent"] == 7.48

    def test_a_filing_without_counts_stores_none_rather_than_zero(self):
        # Absent is not zero: a nil holding and an unstated one are different
        # facts, and a 0 here would read as "sold out".
        from app.scraper.sec_13dg_xml import _shares_held
        assert _shares_held({"sole_dispositive": 0, "shared_dispositive": 0}, None) is None


class TestAPercentTypedIntoThePowerRows:
    """MUFG's 13D/A on Morgan Stanley (0001193125-26-304251) has "24.12" in its
    sole voting and dispositive rows — the percentage, typed where the count
    belongs — beside an aggregate of 380,511,118. The row parser read 24, and
    24 shares were stored (findings item 192). A power row that is the
    statement's own percentage, far below its aggregate, is not given."""

    def test_the_aggregate_stands_in_for_the_percent_in_the_rows(self):
        from app.scraper.sec_13dg_xml import _shares_held
        rows = {"sole_voting": 24, "shared_voting": 0, "sole_dispositive": 24, "shared_dispositive": 0}
        assert _shares_held(rows, 380511118, in_group=False, percent=24.12) == 380511118
        assert _shares_held(rows, 380511118, percent=24.12) == 380511118
        assert _shares_held(rows, 380511118) == 24             # a bloc member, and nobody said the percent

    @pytest.mark.parametrize("value, percent, aggregate, typed", [
        (24, 24.12, 380511118, True),
        (25, 24.6, 380511118, True),            # rounded rather than cut
        (100, 100.0, 100, False),               # Microsoft's 100 shares of Greenfield: all there are
        (5, 5.0, None, False),                  # no aggregate to tell (UBS on Baidu, 2009)
        (2400, 24.12, 380511118, False),        # another number
        (0, 0.4, 380511118, False),             # a nil row is a nil row
        (24, None, 380511118, False),
        (24, 24.12, 2400, False),               # not a hundred times the row
        (24, 24.12, 2401, True),
    ])
    def test_what_counts_as_the_percent(self, value, percent, aggregate, typed):
        from app.scraper.sec_13dg_xml import _is_the_percent
        assert _is_the_percent(value, percent, aggregate) is typed

    def test_the_issuer_side_reads_the_aggregate(self):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        atom = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry><category term="SCHEDULE 13G"/><content type="text/xml">
            <filing-href>https://x.test/i.htm</filing-href>
            <filing-date>2026-04-29</filing-date>
            <accession-number>0002100119-26-000139</accession-number>
            <file-number>005-33632</file-number>
          </content></entry>
        </feed>"""
        url = "https://www.sec.gov/Archives/edgar/data/320193/000210011926000139/primary_doc.xml"
        doc = _fixture("13g_vanguard.xml").replace(
            "<soleDispositivePower>1099168953</soleDispositivePower>", "<soleDispositivePower>7.48</soleDispositivePower>")
        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, {url: doc})), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("Apple Inc", "0000320193")
        assert (res[0]["shares"], res[0]["stake_percent"]) == (1099168953, 7.48)


class TestTheBlocsOwnCount:
    """`bloc_percent` has a numerator too — row 11. Like the percentage it
    belongs to the GROUP and is repeated verbatim by every member, so it may
    never be summed across owners."""

    def test_a_bloc_reports_its_count(self):
        from app.scraper.sec_13dg_xml import _shares_voted
        assert _shares_voted(1020598157, 51.7) == 1020598157

    def test_a_lone_filer_has_no_bloc_count(self):
        # No bloc, no number — not zero, and not its own holding restated.
        from app.scraper.sec_13dg_xml import _shares_voted
        assert _shares_voted(32416315, None) is None

    def test_row_eleven_is_read_off_a_cover(self):
        from app.scraper.sec_13dg_text import _parse_aggregate_from_text
        assert _parse_aggregate_from_text(
            "11. Aggregate Amount Beneficially Owned by Each Reporting Person "
            "1,020,598,157 12. Check if") == 1020598157

    def test_a_cover_without_row_eleven_yields_nothing(self):
        from app.scraper.sec_13dg_text import _parse_aggregate_from_text
        assert _parse_aggregate_from_text("no such row here") is None

    def test_every_member_reports_the_same_number(self):
        # The property that makes summing wrong. Wellington's four blocks each
        # carry the same aggregate; adding them would quadruple the bloc.
        from app.scraper.sec_13dg_xml import _parse_13dg_xml
        d = _parse_13dg_xml(_fixture("13ga_wellington.xml"))
        aggregates = [p["aggregate"] for p in d["persons"][:3]]
        assert len(set(aggregates)) == 1


class TestALoneFilersHoldingIsBothRows:
    """SoftBank's 13G/A on Alibaba: 3,788,048 shares it can sell alone and
    627,002,296 it sells through its subsidiaries — 630,790,344, 3.3 %. The
    count kept only the sole row, which made SoftBank a 0.02 % holder as soon
    as the count was divided again (the newest-denominator restatement)."""

    def test_the_real_filing(self):
        from app.scraper.sec_13dg_xml import _parse_13dg_xml, _shares_held, _stake_from_person
        d = _parse_13dg_xml(_fixture("13ga_softbank_alibaba.xml"))
        assert len(d["persons"]) == 1 and d["schedule"] == "13G"
        p = d["persons"][0]
        rows = {k: p[k] for k in ("sole_voting", "shared_voting", "sole_dispositive",
                                  "shared_dispositive") if p.get(k) is not None}
        assert _shares_held(rows, p["aggregate"], in_group=False) == 630_790_344
        stake, voting = _stake_from_person(d, p)
        assert stake == 3.3 and voting is None

    def test_alone_both_rows_in_a_bloc_the_old_rule(self):
        from app.scraper.sec_13dg_xml import _shares_held
        rows = {"sole_dispositive": 100, "shared_dispositive": 900, "shared_voting": 900}
        assert _shares_held(rows, 1000, in_group=False) == 1000
        assert _shares_held(rows, 1000, in_group=True) == 100        # a member's shared rows are the group's
        # Altria alone, a party to AB InBev's voting agreement: the aggregate is the pact's
        assert _shares_held({"sole_dispositive": 159121937, "shared_dispositive": 0, "sole_voting": 0,
                             "shared_voting": 1020598157}, 1020598157, in_group=False) == 159121937
        # nothing stated: still the aggregate, still not zero
        assert _shares_held({}, 5000, in_group=False) == 5000
        assert _shares_held({"sole_dispositive": 0, "shared_dispositive": 0}, None, in_group=False) is None


class TestTheAggregateIsTheCountOfAFilerAlone:
    """First Trust's joint 13G on Dolby (0001445546-26-008019): three blocks —
    First Trust Portfolios, Advisors, The Charger Corporation — each stating
    the family's 3,023,033 shares and 5.09 %; Portfolios' own rows 17,727 (its
    unit trusts). A 13G's co-filers are a family, so the filer reads as alone,
    and its two rows were its count: a 5.09 % holder of 0.03 % of the shares
    (findings item 205; 21 such edges on dev). The count is the aggregate the
    percentage stands for — unless the aggregate is a voting agreement's."""

    DOLBY = {"sole_voting": 0, "shared_voting": 0, "sole_dispositive": 0, "shared_dispositive": 17727}

    def test_the_count_is_what_the_percentage_stands_for(self):
        from app.scraper.sec_13dg_xml import _shares_held
        assert _shares_held(self.DOLBY, 3023033, in_group=False, percent=5.09) == 3023033

    @pytest.mark.parametrize("rows, aggregate, count", [
        # State Street on Otter Tail: shared dispositive below the aggregate
        ({"sole_voting": 0, "shared_voting": 1400000, "sole_dispositive": 0, "shared_dispositive": 1645782}, 2148193, 2148193),
        # a founder whose aggregate counts options he can exercise: nothing shared to vote
        ({"sole_voting": 56592893, "shared_voting": 0, "sole_dispositive": 56592893, "shared_dispositive": 0}, 78923217, 78923217),
        # rows that overlap (Musk on Tesla)
        ({"sole_dispositive": 699580882, "shared_dispositive": 699580882}, 699580882, 699580882),
        # no aggregate: the rows, both
        ({"sole_dispositive": 100, "shared_dispositive": 900}, None, 1000),
        ({}, None, None),
    ])
    def test_alone(self, rows, aggregate, count):
        from app.scraper.sec_13dg_xml import _shares_held
        assert _shares_held(rows, aggregate, in_group=False) == count

    # Hottaire's 13G on Inter & Co (0001387131-23-001892): row 9 says 117,037,105, the rows
    # 16,500,000, the percentage 5.8 % "of 284,765,936 Class A common shares outstanding"
    HOTTAIRE = {"sole_voting": 16500000, "sole_dispositive": 16500000}

    def test_an_aggregate_the_statements_own_total_contradicts_is_not_the_count(self):
        from app.scraper.sec_13dg_xml import _shares_held
        assert _shares_held(self.HOTTAIRE, 117037105, in_group=False, percent=5.8, stated_totals=(284765936,)) == 16500000

    def test_only_a_total_the_filer_states_can_contradict(self):
        from app.scraper.sec_13dg_xml import _shares_held
        assert _shares_held(self.HOTTAIRE, 117037105, in_group=False, percent=5.8) == 117037105
        assert _shares_held(self.HOTTAIRE, 117037105, in_group=False, stated_totals=(284765936,)) == 117037105
        # First Trust on Dolby with its total stated: the rows are not the 5.09 %, the aggregate is
        assert _shares_held(self.DOLBY, 3023033, in_group=False, percent=5.09, stated_totals=(59391611,)) == 3023033
        # both agree with the percentage (rounding): the aggregate
        assert _shares_held({"sole_dispositive": 16400000}, 16500000, in_group=False, percent=5.8,
                            stated_totals=(284765936,)) == 16500000
        # neither does: the aggregate
        assert _shares_held({"sole_dispositive": 100}, 117037105, in_group=False, percent=5.8,
                            stated_totals=(284765936,)) == 117037105

    @pytest.mark.parametrize("count, total, percent, yes", [
        (16500000, 284765936, 5.8, True),          # 5.794
        (17073000, 284765936, 5.9, True),          # 5.9955: within the tenth a cover rounds to
        (17400000, 284765936, 5.8, False),         # 6.11
        (16500000, None, 5.8, False),
        (16500000, 284765936, None, False),
    ])
    def test_is_the_percent_of_the_total(self, count, total, percent, yes):
        from app.scraper.sec_13dg_xml import _is_percent_of
        assert _is_percent_of(count, total, percent) is yes

    COVER = (
        "SCHEDULE 13G Under the Securities Exchange Act of 1934 Inter & Co, Inc. (Name of Issuer) "
        "Class A Common Shares (Title of Class of Securities) G4R20B107 (CUSIP Number) December 31, 2022 "
        "(Date of Event Which Requires Filing of this Statement) "
        "CUSIP No. G4R20B107 Page 2 of 8 Pages 1 NAMES OF REPORTING PERSONS I.R.S. IDENTIFICATION NO. OF ABOVE PERSON "
        "(ENTITIES ONLY) Hottaire International Limited 2 CHECK THE APPROPRIATE BOX IF A MEMBER OF A GROUP (a) (b) "
        "3 SEC USE ONLY 4 CITIZENSHIP OR PLACE OF ORGANIZATION British Virgin Islands NUMBER OF 5 SOLE VOTING POWER "
        "16,500,000 (1) SHARES BENEFICIALLY OWNED BY 6 SHARED VOTING POWER - EACH REPORTING 7 SOLE DISPOSITIVE POWER "
        "16,500,000 (1) PERSON WITH 8 SHARED DISPOSITIVE POWER - 9 AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH "
        "REPORTING PERSON 117,037,105 (1) 10 CHECK BOX IF THE AGGREGATE AMOUNT IN ROW (9) EXCLUDES CERTAIN SHARES "
        "11 PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW 9 5.8% (2) 12 TYPE OF REPORTING PERSON CO "
        "(1) Consists of 16,500,000 Class A Common Shares held of record by Hottaire International Limited. "
        "(2) Represents the quotient obtained by dividing (a) the number of Class A common shares beneficially owned "
        "by the Reporting Person as set forth in Row 9 by (b) 284,765,936 Class A common shares outstanding as of "
        "December 31, 2022, as reported by the Issuer to the Reporting Person.")

    def test_every_total_a_statement_writes_is_found(self):
        from app.scraper.sec_13dg_text import _shares_outstanding, _stated_totals
        assert _shares_outstanding(self.COVER) is None           # not THE denominator's wording
        assert _stated_totals(self.COVER) == (284765936,)
        assert _stated_totals("based on a total of 59,391,611 shares; 1,234,567 shares issued and outstanding "
                              "and 1,234,567 ordinary shares outstanding") == (1234567, 59391611)
        assert _stated_totals("5,000 shares outstanding") == () and _stated_totals(None) == ()

    def test_the_issuer_side_reads_an_old_cover_against_its_stated_total(self):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client
        inv = {"primary_url": "https://www.sec.gov/x.htm", "investor_name": "Hottaire International Limited",
               "form_type": "SC 13G", "accession": "0001387131-23-001892"}
        with patch.object(sec_client, "_get_text", return_value=self.COVER):
            st = sec_13dg._read_cover(inv, "Inter & Co, Inc.", "0001864163", ["Inter & Co, Inc."])
        assert (st.reported, st.shares) == (5.8, 16500000)

    @staticmethod
    def _handed_over(read):
        """The `stated_totals` each `_shares_held` call of `read()` was given, with the finder marked."""
        from unittest.mock import patch
        from app.scraper import sec_13dg_text, sec_13dg_xml
        seen = []
        real = sec_13dg_xml._shares_held

        def spy(*a, **kw):
            seen.append(kw.get("stated_totals"))
            return real(*a, **kw)
        with patch.object(sec_13dg_text, "_stated_totals", return_value=(424242,)), \
             patch.object(sec_13dg_xml, "_shares_held", side_effect=spy):
            read()
        return seen

    def test_the_filer_side_hands_over_the_totals_of_a_structured_statement(self):
        from unittest.mock import patch
        from app.scraper import sec_client
        from app.scraper.sec_holdings import _parse_holding_filing

        def read():
            with patch.object(sec_client, "_get_text", return_value=_fixture("13d_altria_abinbev.xml")):
                _parse_holding_filing("0000764180", "0000950170-25-016305")
        assert self._handed_over(read) == [(424242,)]

    def test_the_filer_side_hands_over_the_totals_of_an_old_cover(self):
        from tests.scraper.test_sec_holdings import OLD_OUT, _old_holdings
        assert self._handed_over(lambda: _old_holdings([("SC 13G/A", OLD_OUT, "2019-02-14")])) == [(424242,)]

    def test_the_issuer_side_hands_over_the_totals_of_a_structured_statement(self):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        atom = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry><category term="SCHEDULE 13G"/><content type="text/xml">
            <filing-href>https://x.test/i.htm</filing-href>
            <filing-date>2026-04-29</filing-date>
            <accession-number>0002100119-26-000139</accession-number>
            <file-number>005-33632</file-number>
          </content></entry>
        </feed>"""
        url = "https://www.sec.gov/Archives/edgar/data/320193/000210011926000139/primary_doc.xml"

        def read():
            with patch.object(sec_client, "_get_text", side_effect=_serve(atom, {url: _fixture("13g_vanguard.xml")})), \
                 patch.object(sec_filer, "fetch_former_names", return_value=[]):
                sec_13dg.fetch_ownership_filings("Apple Inc", "0000320193")
        assert self._handed_over(read) == [(424242,)]

    def test_a_bloc_member_keeps_its_rows(self):
        from app.scraper.sec_13dg_xml import _shares_held
        assert _shares_held(self.DOLBY, 3023033, in_group=True) == 17727

    @pytest.mark.parametrize("rows, pact", [
        # Altria: its own 159 M, the vote shared over the pact's 1,020 M
        ({"sole_dispositive": 159121937, "shared_dispositive": 0, "shared_voting": 1020598157}, True),
        # a custodian: nothing of its own
        ({"sole_dispositive": 0, "shared_dispositive": 1645782, "shared_voting": 1400000}, False),
        # votes no more than it disposes of
        ({"sole_dispositive": 100, "shared_dispositive": 900, "shared_voting": 1000}, False),
        ({"sole_dispositive": 100, "shared_dispositive": 900, "shared_voting": 1001}, True),
        # holds it all alone
        ({"sole_dispositive": 1000, "shared_voting": 1000}, False),
        ({"sole_dispositive": 1000}, False),
        ({}, False),
    ])
    def test_a_party_to_a_pact_filing_alone(self, rows, pact):
        from app.scraper.sec_13dg_text import _lone_party_to_a_pact
        assert _lone_party_to_a_pact(rows) is pact

    def test_the_count_and_the_percentage_are_read_by_one_test(self):
        # Altria: 8.1 % and 159 M, never 8.1 % beside the pact's 1,020 M
        from app.scraper.sec_13dg_text import _split_stake
        from app.scraper.sec_13dg_xml import _shares_held
        rows = {"sole_voting": 0, "shared_voting": 1020598157, "sole_dispositive": 159121937, "shared_dispositive": 0}
        assert _split_stake(rows, 1965328900, 51.9, in_group=False) == (8.0965, 51.9)
        assert _shares_held(rows, 1020598157, in_group=False, percent=51.9) == 159121937
        # …and a pact member's overlapping rows are still capped
        both = {"shared_voting": 900, "sole_dispositive": 300, "shared_dispositive": 300}
        assert _shares_held(both, 500, in_group=False) == 500


class TestThePartyOfAJointStatementWhosePercentageIsItsOwn:
    """Igor Zyuzin's joint 13D/A on Mechel (0001193125-22-122677) states 49.33 %
    of 416,249,357 shares: 110,238,398 in the sole rows and those voted together
    with the companies. The percentage was read as Zyuzin's own and the count from
    the sole row alone, so the page showed 49.33 % beside 26 % of the shares,
    and the next share total would have divided the smaller count."""

    ZYUZIN = {"sole_voting": 110238398, "shared_voting": 95097410, "sole_dispositive": 110238398, "shared_dispositive": 84293352}

    @pytest.mark.parametrize("rows, aggregate, percent, total, count", [
        (ZYUZIN, 205335808, 49.33, 416249357, 205335808),
        # TeraWulf's Nazar M. Khan: the dispositive rows make it as well
        ({"sole_voting": 23938364, "shared_voting": 4019787, "sole_dispositive": 23938364, "shared_dispositive": 4019787},
         27958151, 7.27, 384568790, 27958151),
        # R. Ted Weschler on DaVita: the dispositive rows make it, the voting rows are 143,374 short
        ({"sole_voting": 2039806, "shared_voting": 0, "sole_dispositive": 2039806, "shared_dispositive": 143374},
         2183180, 2.6, None, 2183180),
        # Jorge Paulo Lemann on Ambev: no sole rows at all, and twelve shares short
        ({"shared_voting": 30500239706, "shared_dispositive": 30500239706}, 30500239718, 88.4, None, 30500239718),
        # half alone, half with others: no more of others than of one's own
        ({"sole_voting": 500, "shared_voting": 500, "sole_dispositive": 500, "shared_dispositive": 500}, 1000, 10.0, None, 1000),
        # a slip of the pen: Barclay Simpson's rows are 1,195 shares short
        ({"sole_voting": 5008269, "shared_voting": 10002, "sole_dispositive": 5008269, "shared_dispositive": 10002},
         5019466, 20.3, None, 5019466),
        # the vote over all of it alone, the sale of a third: the voting rows make it
        ({"sole_voting": 4639765, "shared_voting": 0, "sole_dispositive": 1522318, "shared_dispositive": 0}, 4639765, 5.2, None, 4639765),
    ])
    def test_the_count_is_what_the_percentage_is_of(self, rows, aggregate, percent, total, count):
        from app.scraper.sec_13dg_text import _split_stake
        from app.scraper.sec_13dg_xml import _shares_held
        assert _split_stake(rows, total, percent, in_group=True) == (percent, None)
        assert _shares_held(rows, aggregate, in_group=True, percent=percent) == count

    def test_an_aggregate_of_the_whole_group_is_nobodys_count(self):
        # Exor on Ferrari (0001193125-22-308353): 34.79 % counts Piero Ferrari's trust too
        from app.scraper.sec_13dg_xml import _shares_held
        exor = {"sole_voting": 44435280, "shared_voting": 0, "sole_dispositive": 44435280, "shared_dispositive": 0}
        assert _shares_held(exor, 63329575, in_group=True, percent=34.79) == 44435280

    def test_who_votes_shares_of_others_keeps_the_sole_row(self):
        # the percentage is split by the same test, so the two stay together
        from app.scraper.sec_13dg_text import _split_stake
        from app.scraper.sec_13dg_xml import _shares_held
        rows = {**self.ZYUZIN, "shared_voting": 110238399}
        assert _split_stake(rows, 416249357, 49.33, in_group=True) == (26.4837, 49.33)
        assert _shares_held(rows, 194531750, in_group=True, percent=49.33) == 110238398


class TestTheSameSharesInBothRows:
    """Musk's Tesla 13G/A (amendment 17, June 2026) lists its 699,580,882
    shares as sole AND shared power, voting and dispositive alike, with the
    aggregate at the same 699,580,882. The lone-filer rule added the two rows
    and stored 1,399,161,764 — twice the holding, 35 % of Tesla by count
    beside the filed 19.9 %. The aggregate is the union of the power rows and
    caps the sum."""

    def test_the_real_filing(self):
        from app.scraper.sec_13dg_xml import _parse_13dg_xml, _shares_held, _stake_from_person
        d = _parse_13dg_xml(_fixture("13ga_musk_tesla.xml"))
        assert len(d["persons"]) == 1 and d["schedule"] == "13G"
        p = d["persons"][0]
        assert p["aggregate"] == 699_580_882
        assert p["sole_dispositive"] == p["shared_dispositive"] == 699_580_882
        rows = {k: p[k] for k in ("sole_voting", "shared_voting", "sole_dispositive",
                                  "shared_dispositive") if p.get(k) is not None}
        assert _shares_held(rows, p["aggregate"], in_group=False) == 699_580_882
        stake, voting = _stake_from_person(d, p)
        assert stake == 19.9 and voting is None

    def test_the_aggregate_caps_the_sum_only_when_the_rows_overlap(self):
        from app.scraper.sec_13dg_xml import _shares_held
        # overlapping rows: a sum above the aggregate is the aggregate
        assert _shares_held({"sole_dispositive": 100, "shared_dispositive": 60}, 120, in_group=False) == 120
        # disjoint rows (SoftBank's shape): the sum IS the aggregate
        assert _shares_held({"sole_dispositive": 100, "shared_dispositive": 900}, 1000, in_group=False) == 1000
        # an aggregate above the sum is the holding: it is what the percentage stands for (item 205)
        assert _shares_held({"sole_dispositive": 100, "shared_dispositive": 100}, 500, in_group=False) == 500
        # nothing to cap against
        assert _shares_held({"sole_dispositive": 100, "shared_dispositive": 100}, None, in_group=False) == 200
        # a bloc member is untouched: sole where it has any
        assert _shares_held({"sole_dispositive": 100, "shared_dispositive": 100}, 100, in_group=True) == 100

    def test_the_scrape_result_carries_the_whole_holding(self):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        atom = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry><category term="SCHEDULE 13G/A"/><content type="text/xml">
            <filing-href>https://x.test/i.htm</filing-href>
            <filing-date>2025-05-15</filing-date>
            <accession-number>0000950170-25-071825</accession-number>
            <file-number>005-00001</file-number>
          </content></entry>
        </feed>"""
        url = ("https://www.sec.gov/Archives/edgar/data/1577552/"
               "000095017025071825/primary_doc.xml")
        with patch.object(sec_client, "_get_text",
                          side_effect=_serve(atom, {url: _fixture("13ga_softbank_alibaba.xml")})), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("Alibaba Group Holding Ltd", "0001577552")
        assert res and res[0]["shares"] == 630_790_344
        assert res[0]["stake_percent"] == 3.3


class TestTheNamesOfACover:
    """findings item 354: a cover names a party and defines the word the rest of the schedule uses for it."""

    CARSO = ('Control Empresarial de Capitales S.A. de C.V, formerly known as Inversora Carso, S.A. de C.V. '
             '("Control Empresarial")')

    def _read(self, *parties):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        from tests.scraper.group_history_docs import ISSUER, ISSUER_NAME, schedule
        entry = {"form_type": "SCHEDULE 13D/A", "file_date": "2026-12-22", "accession": "0001104659-26-000012",
                 "index_url": "https://x.test/0001104659-26-000012-index.htm"}
        with patch.object(sec_client, "_get_text", return_value=schedule("0001582090", *parties)), \
             patch.object(sec_filer, "fetch_filer_name", return_value=None), \
             patch.object(sec_13dg, "_issuer_counts", return_value=None):
            [found] = sec_13dg.read_group_statements(ISSUER_NAME, ISSUER, [entry])
        return found

    def test_neither_the_filers_nor_a_partys_carries_it(self):
        from tests.scraper.group_history_docs import party
        found = self._read(party('Sofinnova Venture Partners X, L.P. ("SVP X")', "0001582090", "PN"),
                           party('Dr. James I. Healy ("Healy")'), party(self.CARSO, None, "CO"),
                           party('Trust No. F/0008 (the "Telmex Trust")', None, "OO"), party("Dr. Reddy's Family Trust", None, "OO"))
        assert found["investor_name"] == "Sofinnova Venture Partners X, L.P."
        assert [(m["name"], m.get("former_names")) for m in found["group_members"]] == [
            ("James I. Healy", None),
            ("Control Empresarial de Capitales S.A. de C.V", ["Inversora Carso, S.A. de C.V."]),
            ('Trust No. F/0008 (the "Telmex Trust")', None),
            ("Dr. Reddy's Family Trust", None)]                                  # a title is a person's

    def test_a_person_is_no_company_for_what_they_sign_as(self):
        """findings item 380, Mid Penn Bancorp's 13D/As: the "as" is no legal form (A/S), and no part of the name."""
        from unittest.mock import patch
        from app.scraper import ownership_filings
        from tests.scraper.group_history_docs import party
        dolby = "Dagmar Dolby, as Trustee of the Ray Dolby 2002 Trust A dated April 19, 2002"
        found = self._read(party("Philip A. Norcross, individually and in his capacity as Manager and Trustee", "0001582090"),
                           party("Susan D. Hudson, in her capacity as Manager and a Trustee"),
                           party(dolby, "0001316241", "OO"), party("Dr. Ana Bauer, as trustee", None, "OO"),
                           party("Pfizer Ventures (US) LLC (IRS Indentification No. 82-5524518 )", None, "OO"))
        assert found["investor_name"] == "Philip A. Norcross" and found["is_individual"] is True
        assert [m["name"] for m in found["group_members"]] == [
            "Susan D. Hudson", dolby, "Dr. Ana Bauer, as trustee",                # the filer calls these two no person
            "Pfizer Ventures (US) LLC"]
        with patch.object(ownership_filings, "_vertex_holding_cik", return_value=None):
            assert [ownership_filings._is_individual(n, True, None) for n in (found["investor_name"], "Susan D. Hudson")] == [True, True]
            assert ownership_filings._is_individual(dolby, False, None) is False

    def test_the_filers_row_is_found_by_the_name_alone(self):
        """findings item 380: a 13G's rows carry no CIK, and EDGAR calls Ralph Lauren "LAUREN RALPH". The issuer's
        scrape and the filer's own look for his row alike."""
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client
        from app.scraper.sec_holdings import _parse_holding_filing
        family = [("Ricky Lauren", 9.6), ("Lauren Family, L.L.C.", 6.6)]
        with patch.object(sec_client, "_get_text", return_value=_fixture("13ga_ralph_lauren_2025.xml")), \
             patch.object(sec_client, "_submissions", return_value={"name": "LAUREN RALPH", "formerNames": []}):
            found = sec_13dg._filer_of({"form_type": "SCHEDULE 13G/A", "accession": "0000950170-25-020065"}, "0001037038")
            own = _parse_holding_filing("0001040545", "0000950170-25-020065")
        assert (found["investor_name"], found["investor_cik"], found["person"]["percent"]) == ("Ralph Lauren", "0001040545", 36.0)
        assert [(c["name"], c["percent"]) for c in sec_13dg.co_filers_of_schedule(found["xml"], found["person"])] == family
        assert own["percent"] == 36.0 and [(c["name"], c["percent"]) for c in own["co_filers"]] == family


class TestWhoSigned:
    """findings item 184: the signature is where a structured schedule may
    write a person as the name is spoken."""

    def test_the_signature_is_read_without_its_mark(self):
        from app.scraper.sec_13dg_xml import _parse_13dg_xml
        d = _parse_13dg_xml(_fixture("13ga_vonahn_duolingo_2026.xml"))
        assert d["persons"][0]["name"] == "Von Ahn Luis"
        assert d["signatures"] == ["Luis von Ahn"]

    def test_and_without_a_mistyped_one(self):
        """Oklo's 13D of 2024-12-23 is signed "/s/ Samuel H. Altman" four times and "s/ Samuel H. Altman"
        once, and the last one was taken for the best spelling of his name (findings item 348)."""
        from app.scraper.sec_13dg_xml import _parse_13dg_xml
        raw = _fixture("13ga_vonahn_duolingo_2026.xml").replace("/s/ Luis von Ahn", "s/ Luis von Ahn")
        assert _parse_13dg_xml(raw)["signatures"] == ["Luis von Ahn"]

    def test_a_schedule_nobody_signed_by_name_has_none(self):
        from app.scraper.sec_13dg_xml import _parse_13dg_xml
        raw = _fixture("13ga_vonahn_duolingo_2026.xml").replace("/s/ Luis von Ahn", " /S/ ")
        assert _parse_13dg_xml(raw)["signatures"] == []


def _g(item4: str = "", exhibit: str = "", comment: str = "", other: str = "") -> str:
    """A 13G as EDGAR files it, with free text where a filer may write it."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<edgarSubmission xmlns="http://www.sec.gov/edgar/schedule13g">
<formData><coverPageHeader><issuerInfo><issuerCik>0001920406</issuerCik><issuerName>Strive, Inc.</issuerName>
</issuerInfo></coverPageHeader>
<coverPageHeaderReportingPersonDetails><reportingPersonName>Alyeska Investment Group, L.P.</reportingPersonName>
<reportingPersonBeneficiallyOwnedAggregateNumberOfShares>6460099</reportingPersonBeneficiallyOwnedAggregateNumberOfShares>
<classPercent>8.54</classPercent><typeOfReportingPerson>IA</typeOfReportingPerson>{comment}
</coverPageHeaderReportingPersonDetails>
<items><item2><citizenship>{other}</citizenship></item2>
<item4><amountBeneficiallyOwned>6460099</amountBeneficiallyOwned>{item4}
<numberOfSharesPersonHas><solePowerOrDirectToVote>0</solePowerOrDirectToVote></numberOfSharesPersonHas></item4>
<item10><certifications>{other}</certifications></item10></items>
<exhibitInfo>{exhibit}</exhibitInfo>
</formData></edgarSubmission>"""


def _d(a: str = "", b: str = "", c: str = "", elsewhere: str = "", comment: str = "") -> str:
    """A 13D: Item 5(a), 5(b), 5(c), and the items that are about something else."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<edgarSubmission xmlns="http://www.sec.gov/edgar/schedule13D">
<formData><coverPageHeader><issuerInfo><issuerCIK>0001920406</issuerCIK><issuerName>Strive, Inc.</issuerName>
</issuerInfo></coverPageHeader>
<reportingPersons><reportingPersonInfo><reportingPersonName>Vivek Ramaswamy</reportingPersonName>
<aggregateAmountOwned>5693897</aggregateAmountOwned><percentOfClass>4.6</percentOfClass>
<typeOfReportingPerson>IN</typeOfReportingPerson>{comment}</reportingPersonInfo></reportingPersons>
<items1To7><item4><transactionPurpose>{elsewhere}</transactionPurpose></item4>
<item5><percentageOfClassSecurities>{a}</percentageOfClassSecurities><numberOfShares>{b}</numberOfShares>
<transactionDesc>{c}</transactionDesc></item5>
<item6><contractDescription>{elsewhere}</contractDescription><numberOfShares>{elsewhere}</numberOfShares></item6></items1To7>
</formData></edgarSubmission>"""


class TestWhereAScheduleExplainsItsCount:
    """Findings item 256: the cover comment is one place of three. Three 13Gs
    on Strive wrote their warrants and options into Item 4 and the exhibit
    note, left the comment empty, and were divided as plain share counts."""

    ALYESKA = ("As of September 30, 2026, the Reporting Persons beneficially own 6,460,099 shares of Class A "
               "Common Stock, consisting of (i) 6,417,592 shares issuable upon exercise of warrants and (ii) "
               "42,507 shares acquired in a private placement.")
    ANSON = ("are the beneficial owners of 4.7% of the outstanding shares of Common Stock, which includes shares "
             "of Common Stock underlying outstanding warrants")
    PLAIN = "Rows 5 through 9 of the cover page are incorporated by reference."

    def _explained(self, raw):
        from app.scraper.sec_13dg_xml import _parse_13dg_xml
        return _parse_13dg_xml(raw)["explained_text"]

    def test_a_13gs_exhibit_note_is_read(self):
        assert "issuable upon exercise of warrants" in self._explained(_g(exhibit=self.ALYESKA))

    def test_a_13gs_item_4_is_read_whichever_field_holds_the_words(self):
        said = self._explained(_g(item4=f"<classPercent>{self.ANSON}</classPercent>"))
        assert "underlying outstanding warrants" in said
        said = self._explained(_g(item4="<numberOfSharesPersonHas><sharedPowerOrDirectToVote>includes options "
                                        "to buy 5,001,631 Shares</sharedPowerOrDirectToVote></numberOfSharesPersonHas>"))
        assert "options to buy 5,001,631 Shares" in said

    def test_the_cover_comment_is_still_part_of_it(self):
        raw = _g(comment="<comments>Includes 2,000,000 shares issuable upon exercise of warrants.</comments>",
                 exhibit=self.PLAIN)
        assert "2,000,000 shares issuable" in self._explained(raw)
        assert self.PLAIN in self._explained(raw)

    def test_a_13gs_other_items_are_not(self):
        # the certification and the citizenship are about something else
        assert "warrants" not in self._explained(_g(other="No warrants were acquired to change control."))

    def test_a_13ds_item_5_a_and_b_are_read(self):
        assert "issuable upon exercise of options" in self._explained(
            _d(a="4.6 %, including 110,000 shares issuable upon exercise of options"))
        assert "upon conversion of Class B" in self._explained(_d(b="5,693,897 shares upon conversion of Class B"))

    def test_a_13ds_trades_plans_and_contracts_are_not(self):
        # Item 5(c): shares bought by exercising an option exist by now; Items
        # 4 and 6: what the filer may do and has agreed, not what it counts —
        # under whatever tag name
        said = self._explained(_d(c="Acquired 50,000 shares upon exercise of options on October 1.",
                                  elsewhere="The warrants may be exercised from 2028."))
        assert "options" not in said and "warrants" not in said

    def test_nothing_written_is_an_empty_explanation(self):
        assert self._explained(_g()) == "6460099 0"      # Item 4's own numbers, no words
        assert self._explained(_d()) == ""

