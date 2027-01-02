"""The co-filers of a joint 13G, kept on the one holding (findings item 241).

A third of dev's open 13Gs name several reporting persons — a fund family, a
parent with its subsidiaries, the person controlling them. They are no group,
the graph draws one holding from the filer of record, and the other names stood
nowhere. The fixtures are real filings: Berkshire Hathaway's 13G/A on Sirius XM
(eleven persons, structured) and Altaba's on Alibaba (two cover pages, 2019).
"""
import json
import pathlib
from unittest.mock import patch

import pytest

from app import co_filers
from app.scraper import sec_13dg, sec_13dg_text, sec_13dg_xml, sec_client, sec_filer
from app.scraper.sec_holdings import _parse_holding_filing
from tests.scraper.test_sec_holdings import OLD_OUT, _old_holdings, _xml_for

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
SIRIUS = (FIXTURES / "13ga_berkshire_siriusxm_2025.xml").read_text()
ALTABA = (FIXTURES / "13ga_old_altaba_alibaba.txt").read_text()


def _schedule(xml: str, cik: str, name: str) -> list[dict]:
    parsed = sec_13dg_xml._parse_13dg_xml(xml)
    return sec_13dg.co_filers_of_schedule(parsed, sec_13dg_xml._select_person(parsed, cik, lambda c, day: [name]))


class TestTheRowAnEdgeKeeps:
    def test_a_co_filer_stating_the_filers_count_says_it_once(self):
        # First Trust on Dolby: three persons, one 3,023,033
        assert co_filers.row("First Trust Advisors L.P.", "IA", 3023033, 5.09, 3023033) == {
            "name": "First Trust Advisors L.P.", "type": "IA"}

    def test_a_co_filer_with_its_own_count_keeps_it(self):
        assert co_filers.row("National Indemnity Company", "IC", 107497736, 31.9, 124807117) == {
            "name": "National Indemnity Company", "type": "IC", "shares": 107497736, "percent": 31.9}

    def test_a_count_of_nothing_is_a_count(self):
        assert co_filers.row("Citadel GP LLC", "HC", 0, 0.0, 697427) == {
            "name": "Citadel GP LLC", "type": "HC", "shares": 0, "percent": 0.0}

    def test_what_the_cover_does_not_state_is_left_out(self):
        assert co_filers.row("Somebody", None, None, 4.2, 100) == {"name": "Somebody"}
        assert co_filers.row("Somebody", None, 50, None, 100) == {"name": "Somebody", "shares": 50}

    @pytest.mark.parametrize("typed, want", [("IN, HC", "IN, HC"), ("PN; HC", "PN, HC"), ("IN/HC", "IN, HC"),
                                             ("IA BK", "IA, BK"), ("HC , CO", "HC, CO"), ("IA; OO; HC", "IA, OO, HC"),
                                             ("CO", "CO"), ("", None), (None, None), ("--", None)])
    def test_the_type_codes_in_one_spelling(self, typed, want):
        assert co_filers.row("A", typed, None, None, None).get("type") == want

    def test_the_text_on_the_edge_and_back(self):
        rows = [{"name": "Société Générale S.A.", "type": "HC"}, {"name": "B", "shares": 5, "percent": 0.1}]
        text = co_filers.encode(rows)
        assert isinstance(text, str) and "Société Générale" in text
        assert co_filers.decode(text) == rows

    @pytest.mark.parametrize("rows", [None, []])
    def test_a_statement_filed_alone_keeps_nothing(self, rows):
        assert co_filers.encode(rows) is None

    @pytest.mark.parametrize("value", [None, "", "not json", "{}", '"a name"', 7, ["x"], '[{"type":"HC"}]',
                                       '[{"name":""}]', "[1, null]"])
    def test_a_value_nobody_wrote_reads_as_none(self, value):
        assert co_filers.decode(value) == []

    def test_the_client_gets_a_list_or_no_key(self):
        rel = co_filers.attach({"stake_percent": 5.09, "co_filers": '[{"name":"The Charger Corporation","type":"HC"}]'})
        assert rel["co_filers"] == [{"name": "The Charger Corporation", "type": "HC"}]
        assert "co_filers" not in co_filers.attach({"stake_percent": 7.0})
        assert "co_filers" not in co_filers.attach({"co_filers": None})
        assert "co_filers" not in co_filers.attach({"co_filers": "broken"})


class TestAStructuredSchedule:
    def test_every_other_block_in_the_filings_order(self):
        rows = _schedule(SIRIUS, "0001067983", "BERKSHIRE HATHAWAY INC")
        assert [r["name"] for r in rows] == [
            "Warren E. Buffett", "National Indemnity Company", "National Fire & Marine Insurance Company",
            "GEICO Corporation", "Government Employees Insurance Company",
            "Berkshire Hathaway Consolidated Pension Plan Master Trust", "BNSF Master Retirement Trust",
            "Scott Fetzer Collective Investment Trust", "Precision Castparts Corp. Master Fund", "R. Ted Weschler"]

    def test_the_same_count_is_not_repeated_and_another_is_kept(self):
        rows = {r["name"]: r for r in _schedule(SIRIUS, "0001067983", "BERKSHIRE HATHAWAY INC")}
        assert rows["Warren E. Buffett"] == {"name": "Warren E. Buffett", "type": "IN"}        # the same 124,807,117
        assert rows["National Indemnity Company"] == {"name": "National Indemnity Company", "type": "IC",
                                                      "shares": 107497736, "percent": 31.9}
        assert rows["R. Ted Weschler"] == {"name": "R. Ted Weschler", "type": "IN", "shares": 811369, "percent": 0.24}

    def test_the_figures_are_compared_with_what_the_holding_states(self):
        # the same statement read for National Indemnity: its holding is the report's
        # 124,807,117 shares, and its own line stands apart (findings item 385)
        own, *others = _schedule(SIRIUS, "0000070866", "NATIONAL INDEMNITY CO")
        assert own == {"own": True, "shares": 107497736, "percent": 31.9}
        rows = {r["name"]: r for r in others}
        assert "National Indemnity Company" not in rows and len(rows) == 10
        assert rows["Berkshire Hathaway Inc."] == {"name": "Berkshire Hathaway Inc.", "type": "HC"}
        assert rows["R. Ted Weschler"] == {"name": "R. Ted Weschler", "type": "IN", "shares": 811369, "percent": 0.24}

    def test_a_statement_filed_alone_has_none(self):
        assert _schedule((FIXTURES / "13g_vanguard.xml").read_text(), "0000102909", "VANGUARD GROUP INC") == []

    def test_the_co_filers_of_a_13d_are_a_group_not_a_family(self):
        # BRC's 13D/A on AB InBev: the group node names them
        xml = (FIXTURES / "13da_brc_abinbev_2026.xml").read_text()
        assert len(sec_13dg_xml._parse_13dg_xml(xml)["persons"]) > 1
        assert _schedule(xml, "0001301486", "BRC S.a.r.l.") == []

    def test_a_block_named_twice_is_listed_once(self):
        twice = SIRIUS.replace("<reportingPersonName>GEICO Corporation</reportingPersonName>",
                               "<reportingPersonName>NATIONAL INDEMNITY COMPANY</reportingPersonName>")
        assert twice != SIRIUS
        names = [r["name"] for r in _schedule(twice, "0001067983", "BERKSHIRE HATHAWAY INC")]
        assert len(names) == 9 and [n for n in names if "indemnity" in n.lower()] == ["National Indemnity Company"]

    def test_without_the_filers_block_nobody_is_another(self):
        assert sec_13dg.co_filers_of_schedule(sec_13dg_xml._parse_13dg_xml(SIRIUS), None) == []


class TestAnOlderCoverPage:
    def test_the_other_page_with_its_type_and_its_own_figures(self):
        assert sec_13dg_text._co_filers_from_covers(ALTABA, "ALTABA INC.", "SC 13G/A") == [
            {"name": "Altaba Holdings Hong Kong Limited", "type": "CO", "shares": 250938700, "percent": 9.7}]

    def test_read_for_the_other_filer_it_names_the_first(self):
        assert sec_13dg_text._co_filers_from_covers(ALTABA, "Altaba Holdings Hong Kong Ltd", "SC 13G/A") == [
            {"name": "Altaba Inc.", "type": "CO", "shares": 283315416, "percent": 11.0}]

    def test_the_same_count_is_not_repeated(self):
        same = ALTABA.replace("250,938,700 10 CHECK", "283,315,416 10 CHECK")
        assert same != ALTABA
        assert sec_13dg_text._co_filers_from_covers(same, "ALTABA INC.", "SC 13G/A") == [
            {"name": "Altaba Holdings Hong Kong Limited", "type": "CO"}]

    def test_a_filer_no_page_names_has_no_others(self):
        # nobody can say which page is its own: the first page's name is not listed beside itself
        assert sec_13dg_text._co_filers_from_covers(ALTABA, "Farallon Capital Partners", "SC 13G/A") == []
        assert sec_13dg_text._co_filers_from_covers(ALTABA, None, "SC 13G/A") == []

    def test_a_single_cover_has_none(self):
        one = ALTABA.split("CUSIP No. 01609W102 Schedule 13G Page 3 of 6 Pages")[0]
        assert sec_13dg_text._cover_page_count(one) == 1
        assert sec_13dg_text._co_filers_from_covers(one, "ALTABA INC.", "SC 13G/A") == []

    def test_the_co_filers_of_a_13d_are_a_group(self):
        assert sec_13dg_text._co_filers_from_covers(ALTABA, "ALTABA INC.", "SC 13D/A") == []

    def test_a_page_repeated_is_listed_once(self):
        page = ALTABA[ALTABA.index("CUSIP No. 01609W102 Schedule 13G Page 3 of 6 Pages"):
                      ALTABA.index("CUSIP No. 01609W102 Schedule 13G Page 4 of 6 Pages")]
        doubled = ALTABA.replace(page, page + page.replace("250,938,700", "100,000,000"))
        assert sec_13dg_text._cover_page_count(doubled) == 3
        assert [r["shares"] for r in sec_13dg_text._co_filers_from_covers(doubled, "ALTABA INC.", "SC 13G/A")] == [250938700]

    def test_a_person_in_capitals_is_written_as_a_name(self):
        named = ALTABA.replace("Altaba Holdings Hong Kong Limited 2 CHECK", "ABIGAIL P. JOHNSON 2 CHECK") \
                      .replace("9.7% (2) 12 TYPE OF REPORTING PERSON CO", "9.7% (2) 12 TYPE OF REPORTING PERSON IN")
        [row] = sec_13dg_text._co_filers_from_covers(named, "ALTABA INC.", "SC 13G/A")
        assert (row["name"], row["type"]) == ("Abigail P. Johnson", "IN")

    @pytest.mark.parametrize("name, code, shown", [
        ("Abdul Example (3)", "IN", "Abdul Example"), ("Jane Example*", "IN", "Jane Example"),        # Nexus Capital's 13G on Barclays, "(3)"
        # a company's behind its legal form, WL Ross's covers on Assured Guaranty; without one the number is its own
        ("WLR Recovery Fund IV, L.P. (1)", "PN", "WLR Recovery Fund IV, L.P."), ("El Vedado, LLC (1) ( 2 )", "OO", "El Vedado, LLC"),
        ("M&G Investment Funds (1)", "IV", "M&G Investment Funds (1)"), ("Accel Example (2019) L.L.C.", "OO", "Accel Example (2019) L.L.C."),
        ("Example Investors (2019)", "PN", "Example Investors (2019)"),
    ])
    def test_a_footnotes_mark_is_no_part_of_a_name(self, name, code, shown):
        # findings item 382
        named = ALTABA.replace("Altaba Holdings Hong Kong Limited 2 CHECK", f"{name} 2 CHECK") \
                      .replace("9.7% (2) 12 TYPE OF REPORTING PERSON CO", f"9.7% (2) 12 TYPE OF REPORTING PERSON {code}")
        [row] = sec_13dg_text._co_filers_from_covers(named, "ALTABA INC.", "SC 13G/A")
        assert (row["name"], row["type"]) == (shown, code)


class TestEveryReaderOfAStatement:
    """Four readers read a 13G — the issuer's scrape and the filer's, each from
    a structured schedule or an old cover — and each hands the holding its
    co-filers (the sibling path: a field added to one reader and not the others)."""

    def test_the_issuer_side_reads_a_structured_schedule(self):
        from tests.scraper.test_sec_ownership_one_statement import _both
        [filing] = _both()
        assert [r["name"] for r in filing["co_filers"]][:2] == ["Warren E. Buffett", "National Indemnity Company"]
        assert len(filing["co_filers"]) == 10

    def test_the_issuer_side_reads_an_old_cover(self):
        inv = {"primary_url": "https://x.test/d657317dsc13ga.htm", "investor_name": "ALTABA INC.",
               "form_type": "SC 13G/A", "accession": OLD_OUT}
        with patch.object(sec_client, "_get_text", return_value=ALTABA):
            st = sec_13dg._read_cover(inv, "Alibaba Group Holding Limited", "0001577552",
                                      ["Alibaba Group Holding Limited"])
        assert st.co_filers == [{"name": "Altaba Holdings Hong Kong Limited", "type": "CO",
                                 "shares": 250938700, "percent": 9.7}]

    def test_the_filer_side_reads_a_structured_schedule(self):
        with patch.object(sec_client, "_get_text", side_effect=_xml_for("13ga_berkshire_siriusxm_2025.xml")), \
             patch.object(sec_filer, "names_since", return_value=["BERKSHIRE HATHAWAY INC"]):
            row = _parse_holding_filing("0001067983", "a-1")
        assert len(row["co_filers"]) == 10 and row["co_filers"][0] == {"name": "Warren E. Buffett", "type": "IN"}

    def test_the_filer_side_reads_an_old_cover_and_the_scan_passes_it_on(self):
        [holding] = _old_holdings([("SC 13G/A", OLD_OUT, "2019-02-14")])
        assert holding["co_filers"] == [{"name": "Altaba Holdings Hong Kong Limited", "type": "CO",
                                         "shares": 250938700, "percent": 9.7}]

    def test_both_sides_write_the_same_words_about_one_statement(self):
        from tests.scraper.test_sec_ownership_one_statement import _both
        [filing] = _both()
        with patch.object(sec_client, "_get_text", side_effect=_xml_for("13ga_berkshire_siriusxm_2025.xml")), \
             patch.object(sec_filer, "names_since", return_value=["BERKSHIRE HATHAWAY INC"]):
            row = _parse_holding_filing("0001067983", "a-1")
        assert json.dumps(filing["co_filers"]) == json.dumps(row["co_filers"])


@pytest.mark.parametrize("after, want", [
    (" Altaba Inc. 2 CHECK THE APPROPRIATE BOX", "Altaba Inc."),
    (" First Trust Portfolios L.P. 2 Check the appropriate box", "First Trust Portfolios L.P."),
    (" Altaba Holdings Hong Kong Limited 2 CHECK THE APPROPRIATE BOX", "Altaba Holdings Hong Kong Limited"),
    (" John Smith. 2 CHECK THE APPROPRIATE BOX", "John Smith"),            # the row's period, not the name's
    (" The Charger\n  Corporation 2 Check", "The Charger Corporation"),
    (" BlackRock, Inc. (see instructions)", "BlackRock, Inc."),
    # Morgan Stanley's covers: the tax number's label follows the name
    (" Morgan Stanley Investment Management Inc. I.R.S. # 13-3040307 2 Check", "Morgan Stanley Investment Management Inc."),
    # the name it had before is none of it (findings item 382)
    (" AT&T International, Inc. (formerly known as SBC International, Inc.) I.R.S. IDENTIFICATION NO. OF ABOVE PERSON 43-1380735",
     "AT&T International, Inc."),
    (" Inversora Carso, S.A. de C.V., formerly known as Inmobiliaria Carso, S.A. de C.V. 2 CHECK", "Inversora Carso, S.A. de C.V."),
    (" INVESTOR GROWTH CAPITAL LIMITED (f/k/a Investor (Guernsey) Limited) 2 Check", "INVESTOR GROWTH CAPITAL LIMITED"),
    # a bracket of its own is closed again: the cut at the end took "(L.P" for the end
    (" SHANGHAI ZHEYUAN INVESTMENT CENTRE (L.P.) 2 Check", "SHANGHAI ZHEYUAN INVESTMENT CENTRE (L.P.)"),
    (" Baillie Gifford & Co (Scottish partnership) 2 Check", "Baillie Gifford & Co (Scottish partnership)"),
    (" M&G Investment Funds (1 ) No I.R.S Identification Number", "M&G Investment Funds (1)"),
    (" TCV III (GP) See Item 2 for identification of General Partner 2 Check", "TCV III (GP)"),
    # … only one that the page closes, and none more than it opened
    (" Yucca (Jersey SLP 2 Check", "Yucca (Jersey SLP"), (" Yucca (Jersey) SLP) 2 Check", "Yucca (Jersey) SLP"),
    (" Yucca (Jersey) L.P.) 2 Check", "Yucca (Jersey) L.P."),
    ("", ""),
])
def test_a_cover_name_is_written_with_its_closing_abbreviation(after, want):
    assert sec_13dg_text._page_name_as_written(after)[0] == want
