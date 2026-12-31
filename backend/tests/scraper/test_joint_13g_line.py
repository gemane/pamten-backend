"""Which line of a joint Schedule 13G its one holding states (`sec_13d_group.line_of`,
`line_on_covers`, findings item 385): the total a sentence of it states, else the largest
party's line, and beside it the filer's own. The XML fixture is Manulife's real 13G/A on
First Watch, whose filer reports nothing."""
import json
import re
from pathlib import Path
from unittest.mock import patch

import pytest

from app import co_filers
from app.scraper import sec_13d_group, sec_13dg, sec_13dg_text, sec_13dg_xml, sec_client, sec_filer, sec_holdings, statement_explanations
from tests.scraper.test_sec_13d_group import _cover

MANULIFE = (Path(__file__).parent / "fixtures" / "13ga_manulife_first_watch_2026.xml").read_text()
FILER, ISSUER, ACCESSION = "0001086888", "0001789940", "0001145443-26-000113"
FIRST_WATCH = "First Watch Restaurant Group, Inc."
OWN_LINE = {"own": True, "shares": 0, "percent": 0.0}
THE_OTHERS = [{"name": "Manulife Investment Management Limited", "type": "FI", "shares": 13639, "percent": 0.02},
              {"name": "Manulife Investment Management (US) LLC", "type": "IA"}]          # its figures are the holding's


def _parties(*lines, schedule="13G", text="") -> dict:
    return {"schedule": schedule, "raw_text": text, "comment_text": text, "persons": [
        {"name": name, "percent": percent, "aggregate": count} for name, percent, count in lines]}


def _issuers_side(xml: str) -> list[dict]:
    entries = [{"index_url": "https://x.test/a-index.htm", "form_type": "SCHEDULE 13G/A", "file_date": "2026-11-13", "accession": ACCESSION}]
    with patch.object(sec_client, "_get_text", return_value=xml), patch.object(sec_filer, "fetch_former_names", return_value=[]), \
         patch.object(sec_client, "_submissions", return_value={"name": "MANULIFE FINANCIAL CORP"}), \
         patch.object(sec_13dg, "_issuer_counts", return_value=None), patch.object(sec_13dg, "_rights_changes", return_value=None):
        return sec_13dg.fetch_ownership_filings(FIRST_WATCH, ISSUER, entries=entries)


def _filers_side(xml: str) -> dict:
    with patch.object(sec_client, "_get_text", return_value=xml), \
         patch.object(sec_filer, "names_since", return_value=["MANULIFE FINANCIAL CORP"]):
        return sec_holdings._parse_holding_filing(FILER, ACCESSION)


# ── the rule ────────────────────────────────────────────────────────────────

def test_the_largest_partys_line_is_the_reports():
    """ICONIQ Strategic Partners III files for 24 parties on Procore: 0.7 % itself, 9.4 % together."""
    xml = _parties(("Fund III", 0.7, 1_007_520), ("Fund IV GP", 3.9, 5_924_966), ("Richard Roe", 9.4, 14_209_795), ("Jane Roe", 9.4, 14_314_449))
    assert sec_13d_group.line_of(xml, xml["persons"][0]) is xml["persons"][3]              # of two at 9.4 % the larger count


def test_a_filer_with_the_largest_line_states_its_own():
    xml = _parties(("Parent", 9.4, 14_314_449), ("Fund", 0.7, 1_007_520), ("Adviser", 9.4, 14_314_449))
    assert sec_13d_group.line_of(xml, xml["persons"][0]) is xml["persons"][0]
    alone = _parties(("Fund", 0.7, 1_007_520))
    assert sec_13d_group.line_of(alone, alone["persons"][0]) is alone["persons"][0]
    assert sec_13d_group.line_of(xml, None) is None


def test_the_parties_of_a_13d_are_a_group_whose_filer_keeps_its_own_line():
    xml = _parties(("Fund", 0.7, 1_007_520), ("Parent", 9.4, 14_314_449), schedule="13D")
    assert sec_13d_group.line_of(xml, xml["persons"][0]) is xml["persons"][0]


@pytest.mark.parametrize("own, other, larger", [
    ((0.7, 1_007_520), (9.4, 14_314_449), True),
    ((0.0, 0), (6.17, 3_810_432), True),
    ((3.4, 2_080_302), (3.4, 2_192_811), True),            # the same percentage, rounded
    ((5.1, 2_258_069), (3.7, 2_258_285), False),           # Neuberger Berman on First Watch: 5.1 % is typed wrong, 216 shares more prove nothing
    ((3.7, 2_258_285), (5.1, 2_258_069), False),           # … nor the other way round
    ((5.1, 2_258_069), (3.7, 2_400_000), False),           # … nor a count that is clearly more
    ((5.0, 5_000_000), (5.0, 5_002_000), False),           # a count's rounding
    ((4.8, None), (3.2, 900_000), False), ((3.2, None), (4.8, 900_000), True),         # Wendy's: the filer's count was not read
    ((3.2, 900_000), (4.8, None), True), ((3.2, 900_000), (3.2, None), False),
    ((None, None), (4.8, 900_000), True), ((None, 900_000), (4.8, 900_000), False), ((None, None), (0.0, 0), False),
    ((3.2, 900_000), (None, 2_000_000), False),
])
def test_which_line_is_the_larger_one(own, other, larger):
    xml = _parties(("Filer", *own), ("Other", *other))
    assert (sec_13d_group.line_of(xml, xml["persons"][0]) is xml["persons"][1]) is larger


TOTAL = "The Reporting Persons collectively beneficially own 9,000,000 shares, or 9.0% of the class"


def test_a_total_the_statement_states_comes_before_a_line():
    """Via Transportation: Pitango's funds report 3.9 % and less, "an aggregate of 5,132,117 … 6.8%"."""
    lines = [("Fund II", 4.0, 4_000_000), ("Fund I", 5.0, 5_000_000)]
    xml = _parties(*lines, text=f"Item 4. {TOTAL}. Item 5.")
    line = sec_13d_group.line_of(xml, xml["persons"][0])
    assert (line["name"], line["percent"], line["aggregate"]) == ("Fund II", 9.0, 9_000_000)
    assert "sole_voting" not in line                       # nobody's power rows stand behind it


@pytest.mark.parametrize("best, said, percent, count", [
    (5.0, "5,040,000 shares, or 5.0% of the class", 5.0, 5_040_000),        # the same percentage by the rounding, more shares
    (5.2, "5,210,000 shares, or 5.1% of the class", 5.2, 5_200_000),        # a typed 5.1 % beside a party's 5.2 % is not the larger figure
])
def test_a_total_no_larger_than_a_partys_line(best, said, percent, count):
    xml = _parties(("Fund II", 4.0, 4_000_000), ("Fund I", best, int(best * 1_000_000)), text=f"The Reporting Persons collectively beneficially own {said}.")
    line = sec_13d_group.line_of(xml, xml["persons"][0])
    assert (line["percent"], line["aggregate"]) == (percent, count)


@pytest.mark.parametrize("later", [
    "Thereafter, as of the close of business on March 18, 2021: i) Fund II beneficially owned 400,000 shares",
    "However, as of the close of business on May 15, 2018: i) Fund II beneficially owned 400,000 shares",
])
def test_a_total_of_an_earlier_day_is_not_the_reports(later):
    """Millennium's 13Gs state what made them file, and then what is held by now: the covers give the second."""
    lines = [("Fund II", 0.4, 400_000), ("Manager", 5.0, 5_000_000)]
    xml = _parties(*lines, text=f"As of the close of business on March 10, 2021, the reporting persons beneficially owned "
                                f"an aggregate of 5,300,000 shares or 5.3% of the class. {later}.")
    assert sec_13d_group.line_of(xml, xml["persons"][0])["aggregate"] == 5_000_000
    xml["raw_text"] = xml["raw_text"].replace(later, "Nothing else changed")
    assert sec_13d_group.line_of(xml, xml["persons"][0])["aggregate"] == 5_300_000


@pytest.mark.parametrize("code, own, others, left", [
    ("OO", (0.0, 0), 0.5, True),                                            # Cruden Financial Services on News Corp: K. Rupert Murdoch keeps 0.5 %
    ("OO", (0.0, 0), 5.0, True), ("OO", (0.0, 0), 5.1, False),              # … over 5 % the report is one in force, whoever holds it
    ("HC", (0.0, 0), 4.21, False), ("HC, CO", (0.0, 0), 4.21, False),       # a parent reports nothing of its own (Manulife on Veeco)
    ("IA; OO; HC", (0.0, 0), 0.4, True), (None, (0.0, 0), 0.4, True),       # Citadel Advisors has shares of its own where it has any
    ("IA", (0.0, 5_000), 3.1, True),                                        # "0.0 %" has always been an exit, whatever the count
    ("OO", (None, None), 4.2, False), ("OO", (0.1, 1_000), 4.2, False),     # nothing read is not nothing held
])
def test_a_filer_that_is_out_beside_others_that_keep_a_rest(code, own, others, left):
    xml = _parties(("Filer", *own), ("Other", others, 4_000_000))
    xml["persons"][0]["type_code"] = code
    assert (sec_13d_group.line_of(xml, xml["persons"][0]) is xml["persons"][0]) is left


@pytest.mark.parametrize("fund, said, left", [(2.0, "4,000,000 shares, or 4.0%", True), (4.0, "6,000,000 shares, or 6.0%", False)])
def test_a_filer_that_is_out_beside_a_total_the_statement_states(fund, said, left):
    lines = [("Filer", 0.0, 0), ("Fund", fund, int(fund * 1_000_000)), ("Jane Roe", 2.0, 2_000_001)]
    xml = _parties(*lines, text=f"The Reporting Persons collectively beneficially own {said} of the class.")
    line = sec_13d_group.line_of(xml, xml["persons"][0])
    assert (line is xml["persons"][0]) is left and line["percent"] == (0.0 if left else 6.0)


# ── a typed statement ───────────────────────────────────────────────────────

def _on_covers(doc: str, filer: str, form="SC 13G/A") -> dict:
    return sec_13d_group.line_on_covers(doc, sec_13dg_text._cover_page_for(doc, filer), form)


TYPED = _cover("Alpha Fund, L.P.", "703,466", "2.3%") + _cover("Beta Management LLC", "5,096,414", "16.5%")


def test_a_typed_reports_line_is_a_partys_page():
    line = _on_covers(TYPED, "ALPHA FUND LP")
    assert (line["percent"], line["aggregate"]) == (16.5, 5_096_414) and "Beta Management" in line["page"]
    assert "Beta Management" in _on_covers(TYPED, "BETA MANAGEMENT LLC")["page"]
    assert "Alpha Fund" in _on_covers(TYPED, "ALPHA FUND LP", form="SC 13D/A")["page"]            # a 13D's parties are a group


def test_a_typed_total_stands_on_nobodys_page():
    line = _on_covers(TYPED + "<p>The Reporting Persons beneficially own in the aggregate 5,600,000 shares, or 18.1% of the class.</p>", "ALPHA FUND LP")
    assert (line["percent"], line["aggregate"], line["page"]) == (18.1, 5_600_000, "")


def test_where_the_filers_page_is_not_known_the_document_is_read_as_ever():
    line = _on_covers(TYPED, "SOMEBODY ELSE INC")
    assert (line["percent"], line["aggregate"]) == (2.3, 703_466) and "Beta Management" in line["page"]        # the first figures of the whole


def test_a_typed_filer_that_is_out():
    def read(code, percent):
        return _on_covers(_cover("Alpha Fund, L.P.", "-0-", "0.0%") + f"<p>14. TYPE OF REPORTING PERSON {code}</p>"
                          + _cover("Beta Management LLC", "1,096,414", percent), "ALPHA FUND LP")["percent"]
    assert (read("PN", "3.6%"), read("HC", "3.6%"), read("PN", "6.6%")) == (0.0, 3.6, 6.6)


def test_a_ceiling_is_no_figure_to_be_larger_by():
    doc = _cover("Alpha Fund, L.P.", "703,466", "2.3%") + _cover("Beta Management LLC", "5,096,414", "Less than 5%")
    assert "Alpha Fund" in _on_covers(doc, "ALPHA FUND LP")["page"]
    own = _on_covers(doc, "BETA MANAGEMENT LLC")
    assert (own["percent"], own["ceiling"]) == (5.0, True)


# ── through the readers ─────────────────────────────────────────────────────

def test_a_filer_that_reports_nothing_beside_its_adviser_has_not_left():
    """Manulife Financial 0 %, its adviser 6.17 %: read as an exit, nobody of them held First Watch."""
    [held] = _issuers_side(MANULIFE)
    assert (held["investor_name"], held["until"]) == ("Manulife Financial Corporation", None)
    assert (held["stake_percent"], held["shares"]) == (6.17, 3_810_432)
    assert held["shares_outstanding"] == pytest.approx(3_810_432 / 0.0617, rel=1e-4)
    assert held["co_filers"] == [OWN_LINE, *THE_OTHERS]


def test_the_holder_stays_who_files_also_where_a_person_has_the_largest_line():
    """ICONIQ's 9.4 % of Procore is on the block of a person: the fund that files does not become one."""
    person = MANULIFE.replace("<typeOfReportingPerson>HC<", "<typeOfReportingPerson>PN<").replace(
        "<typeOfReportingPerson>IA<", "<typeOfReportingPerson>IN<").replace("Manulife Investment Management (US) LLC", "Jane Roe")
    [held] = _issuers_side(person)
    assert (held["investor_name"], held["is_individual"], held["stake_percent"]) == ("Manulife Financial Corporation", False, 6.17)


def test_the_filers_scrape_reads_the_same_line():
    row, [held] = _filers_side(MANULIFE), _issuers_side(MANULIFE)
    assert (row["percent"], row["stake"], row["voting"], row["shares"]) == (6.17, 6.17, None, 3_810_432)
    assert row["shares_outstanding"] == held["shares_outstanding"]
    assert json.dumps(row["co_filers"]) == json.dumps(held["co_filers"])


def test_a_report_nobody_holds_anything_by_is_an_exit():
    gone = re.sub(r"<(classPercent|reportingPersonBeneficiallyOwnedAggregateNumberOfShares|(?:sole|shared)\w+Power)>[^<]*<", r"<\1>0<", MANULIFE)
    assert _issuers_side(gone) == [] and _filers_side(gone)["percent"] == 0.0


def test_the_exit_of_a_filer_ends_what_it_held_though_a_co_signer_keeps_a_rest():
    """News Corp: Cruden Financial Services' 38.6 % of 2022, and the amendment of September 2025 with 0.5 % on K. Rupert Murdoch's page."""
    held = MANULIFE.replace("<classPercent>0<", "<classPercent>38.6<").replace(
        "<reportingPersonBeneficiallyOwnedAggregateNumberOfShares>0.00<", "<reportingPersonBeneficiallyOwnedAggregateNumberOfShares>23826441<")
    gone = MANULIFE.replace("<typeOfReportingPerson>HC<", "<typeOfReportingPerson>OO<").replace("<classPercent>6.17<", "<classPercent>0.5<").replace(
        ">3810432.00<", ">308632<")
    older = "0001145443-22-000001"
    entries = [{"index_url": f"https://x.test/{a}-index.htm", "form_type": "SCHEDULE 13G/A", "file_date": day, "accession": a}
               for a, day in ((ACCESSION, "2026-11-13"), (older, "2022-02-07"))]

    def served(url, *_, **__):
        return held if older.replace("-", "") in url else gone
    with patch.object(sec_client, "_get_text", side_effect=served), patch.object(sec_filer, "fetch_former_names", return_value=[]), \
         patch.object(sec_client, "_submissions", return_value={"name": "MANULIFE FINANCIAL CORP"}), \
         patch.object(sec_13dg, "_issuer_counts", return_value=None), patch.object(sec_13dg, "_rights_changes", return_value=None):
        exits = []
        [row] = sec_13dg.fetch_ownership_filings(FIRST_WATCH, ISSUER, entries=entries, exits=exits)
    assert (row["stake_percent"], row["file_date"], row["until"]) == (38.6, "2022-02-07", "2026-09-30")
    assert exits == ["Manulife Financial Corporation"]                       # the co-signers still hold
    assert _filers_side(gone)["percent"] == 0.0


def test_a_last_report_is_judged_by_what_the_report_says():
    """One box for all who sign: ticked beside a filer at 0 %, it is no last report while the adviser holds 6.17 %."""
    ticked = MANULIFE.replace("</item4>", "</item4>\n<item5><notApplicableFlag>N</notApplicableFlag>"
                                          "<classOwnership5PercentOrLess>Y</classOwnership5PercentOrLess></item5>")
    [held] = _issuers_side(ticked)
    assert held["final_report"] is None
    [held] = _issuers_side(ticked.replace("<classPercent>6.17<", "<classPercent>4.17<"))
    assert held["final_report"] == "2026-09-30"


def _typed_both(doc: str, filer: str) -> tuple:
    head = f"<p>SCHEDULE 13G</p><p>{FIRST_WATCH}</p><p>(Name of Issuer)</p>"
    inv = {"primary_url": "https://x.test/sc13g.htm", "investor_name": filer, "form_type": "SC 13G/A", "file_date": "2024-02-14", "accession": None}
    index = (f'<span class="companyName">{FIRST_WATCH} (Subject)</span> <a href="x">CIK={ISSUER}</a><table><tr>'
             '<td><a href="/Archives/edgar/data/1/1/sc13g.htm">doc</a></td><td>SC 13G/A</td></tr></table>')
    with patch.object(sec_client, "_get_text", side_effect=lambda url, *a, **k: index if url.endswith("-index.htm") else head + doc):
        return (sec_13dg._read_cover(inv, FIRST_WATCH, ISSUER, [FIRST_WATCH]),
                sec_holdings._parse_holding_filing_text(FILER, "0000000001-24-000001", filer, "SC 13G/A", "2024-02-14"))


def test_both_sides_read_a_typed_reports_line():
    st, row = _typed_both(TYPED, "ALPHA FUND LP")
    assert (st.reported, st.pct, st.shares) == (row["percent"], row["stake"], row["shares"]) == (16.5, 16.5, 5_096_414)
    assert st.shares_total == row["shares_outstanding"] == pytest.approx(5_096_414 / 0.165, rel=1e-4)
    assert st.co_filers == row["co_filers"] == [{"own": True, "shares": 703_466, "percent": 2.3}, {"name": "Beta Management LLC"}]
    st, row = _typed_both(TYPED, "BETA MANAGEMENT LLC")
    assert st.co_filers == row["co_filers"] == [{"name": "Alpha Fund, L.P.", "shares": 703_466, "percent": 2.3}]


def test_both_sides_read_a_typed_total():
    st, row = _typed_both(TYPED + "<p>Item 4. The Reporting Persons beneficially own in the aggregate 5,600,000 shares, or 18.1% of the class.</p>",
                          "ALPHA FUND LP")
    assert (st.pct, st.shares) == (row["stake"], row["shares"]) == (18.1, 5_600_000)
    assert st.co_filers == row["co_filers"] == [{"own": True, "shares": 703_466, "percent": 2.3},
                                                {"name": "Beta Management LLC", "shares": 5_096_414, "percent": 16.5}]


def test_a_ceiling_stays_one_where_it_is_the_holdings_own():
    doc = _cover("Alpha Fund, L.P.", "0", "0%") + _cover("Beta Management LLC", "96,414", "Less than 5%")
    st, row = _typed_both(doc, "BETA MANAGEMENT LLC")
    assert (st.pct, st.upper_bound) == (row["stake"], row["upper_bound"]) == (5.0, True)
    st, row = _typed_both(doc, "ALPHA FUND LP")
    assert (st.pct, st.upper_bound) == (row["stake"], row["upper_bound"]) == (0.0, False)          # and nobody's holding is made of it
    st, row = _typed_both(_cover("Alpha Fund, L.P.", "96,414", "Less than 5%") + _cover("Beta Management LLC", "5,096,414", "16.5%"), "ALPHA FUND LP")
    assert (st.pct, st.upper_bound) == (row["stake"], row["upper_bound"]) == (16.5, False)         # the filer's ceiling is not the report's


# ── … and every figure of the holding is of that line ───────────────────────

ROWS = {"sole_voting": "SOLE VOTING", "shared_voting": "SHARED VOTING", "sole_dispositive": "SOLE DISPOSITIVE", "shared_dispositive": "SHARED DISPOSITIVE"}


def _party(name: str, percent: float, count: int, *rows: int, note="") -> dict:
    return {"name": name, "cik": "", "percent": percent, "aggregate": count, "note": note, **dict(zip(ROWS, rows or (count, 0, count, 0)))}


def _page(p: dict) -> str:
    rows = "".join(f"<p>{n}. {label} POWER {p[key]:,}</p>" for n, (key, label) in enumerate(ROWS.items(), 5))
    return (f"<p>1. NAME OF REPORTING PERSON {p['name']} I.R.S. IDENTIFICATION NO.</p>{rows}<p>9. AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH "
            f"REPORTING PERSON {p['aggregate']:,}</p><p>11. PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW (9) {p['percent']}%</p>{p['note']}")


def _typed(*parties: dict, text="") -> tuple:
    return _typed_both("".join(map(_page, parties)) + f"<p>Item 4. {text}</p>", "ALPHA FUND LP")


def _structured(*parties: dict, text="") -> tuple:
    xml = {"schedule": "13G", "persons": list(parties), "raw_text": text, "comment_text": text, "explained_text": text,
           "issuer_name": FIRST_WATCH, "issuer_cik": ISSUER, "filer_cik": FILER}
    inv = {"xml": xml, "person": parties[0], "investor_name": parties[0]["name"], "accession": ACCESSION}
    with patch.object(sec_13dg_xml, "_fetch_13dg_xml", return_value=xml), patch.object(sec_13dg_xml, "_select_person", return_value=parties[0]):
        return sec_13dg._read_structured(inv, FIRST_WATCH, ISSUER, [FIRST_WATCH]), sec_holdings._parse_holding_filing(FILER, ACCESSION)


both_kinds = pytest.mark.parametrize("read", [_structured, _typed])
ALPHA = _party("Alpha Fund, L.P.", 1.0, 1_000_000)


@both_kinds
def test_the_votes_beside_a_partys_own_shares_are_that_partys(read):
    """A party to a voting agreement that signs a 13G: what it sells is its stake, what it votes the agreement's."""
    st, row = read(ALPHA, _party("Beta Management LLC", 10.0, 10_000_000, 0, 10_000_000, 4_000_000, 0), text="based on a total of 100,000,000 shares outstanding")
    assert (st.pct, st.voting, st.shares, st.voting_shares) == (4.0, 10.0, 4_000_000, 10_000_000)
    assert (row["percent"], row["stake"], row["voting"], row["shares"]) == (10.0, 4.0, 10.0, 4_000_000)


@both_kinds
def test_a_partys_mistyped_count_is_corrected_by_its_own_rows(read):
    """Hottaire's 13G on Inter & Co: 117,037,105 in row 9 beside rows of 16,500,000 and 5.8 % of the total it states."""
    st, row = read(ALPHA, _party("Beta Management LLC", 5.8, 117_037_105, 16_500_000, 0, 16_500_000, 0), text="based on 284,765,936 shares outstanding")
    assert st.shares == row["shares"] == 16_500_000


@both_kinds
def test_a_count_is_the_partys_aggregate_and_its_total_the_stated_one(read):
    """First Trust Portfolios on Dolby: rows of 17,727 beside the family's 3,023,033 shares and 5.09 %."""
    st, row = read(ALPHA, _party("Beta Management LLC", 5.09, 3_023_033, 0, 17_727, 0, 17_727), text="based on 59,391,611 shares outstanding")
    assert st.shares == row["shares"] == 3_023_033
    assert st.total_stated and st.shares_total == row["shares_outstanding"] == 59_391_611


def test_what_a_typed_count_is_made_of_stands_on_that_partys_page():
    note = "<p>Includes 1,800,000 shares issuable upon the exercise of warrants.</p>"
    beta = _party("Beta Management LLC", 5.0, 5_000_000, note=note)
    assert _typed(ALPHA, beta)[0].unissued and not _typed({**ALPHA, "note": note}, {**beta, "note": ""})[0].unissued


def test_an_answer_about_a_count_is_taken_by_that_partys_numbers():
    """The held shares a model read out of Jane Roe's 5,000,000 are the holding's, on both sides."""
    def answer(record, aggregate, percent):
        return {"kind": statement_explanations.SPLIT, "held": 3_200_000, "unissued": 1_800_000} if (aggregate, percent) == (5_000_000, 5.0) else None
    with patch.object(statement_explanations, "keep", side_effect=lambda case: case), patch.object(statement_explanations, "verdict_for", side_effect=answer):
        st, row = _structured(ALPHA, _party("Jane Roe", 5.0, 5_000_000), text="Includes 1,800,000 shares issuable upon the exercise of warrants")
    assert (st.held_count, st.unissued_count) == (3_200_000, 1_800_000)
    assert (row["held_shares"], row["unissued_count"]) == (3_200_000, 1_800_000)


def test_the_model_is_asked_about_the_line_the_holding_states():
    """`_read_explanation` takes an answer by its numbers: Jane Roe's 5,000,000, not the filer's 2,400,000."""
    words = "Includes 1,800,000 shares issuable upon the exercise of warrants held by the Fund"
    xml = {**_parties(("Fund", 2.4, 2_400_000), ("Jane Roe", 5.0, 5_000_000), text=words), "issuer_name": FIRST_WATCH, "issuer_cik": ISSUER,
           "filer_cik": FILER, "explained_text": words}
    with patch.object(sec_13dg_xml, "_fetch_13dg_xml", return_value=xml), \
         patch.object(sec_13dg_xml, "_select_person", return_value=xml["persons"][0]):
        case = statement_explanations._case_from_edgar({"issuer_cik": ISSUER, "accession": ACCESSION})
    assert (case["holder"], case["aggregate"], case["percent"]) == ("Jane Roe", 5_000_000, 5.0)


# ── the filer's own line on the edge ────────────────────────────────────────

def test_the_own_line_is_kept_through_the_edge_and_handed_over_apart():
    text = co_filers.encode([OWN_LINE, *THE_OTHERS])
    assert co_filers.decode(text) == [OWN_LINE, *THE_OTHERS]
    rel = co_filers.attach({"stake_percent": 6.17, "co_filers": text})
    assert rel == {"stake_percent": 6.17, "co_filers": THE_OTHERS, "own_line": {"shares": 0, "percent": 0.0}}


def test_a_line_whose_figures_were_not_read_is_handed_over_all_the_same():
    # the page says "and 2 others" by it: the figure is not the filer's own, whatever that one is
    rel = co_filers.attach({"co_filers": co_filers.encode([co_filers.own(None, None), *THE_OTHERS])})
    assert rel == {"co_filers": THE_OTHERS, "own_line": {}}


def test_an_own_line_whose_others_are_all_hidden_stays():
    rel = co_filers.attach({"co_filers": co_filers.encode([OWN_LINE])})
    assert rel == {"own_line": {"shares": 0, "percent": 0.0}}


def test_a_figure_the_cover_does_not_state_is_left_out_of_the_own_line():
    assert co_filers.own(None, 2.3) == {"own": True, "percent": 2.3}
    assert co_filers.own(703_466, None) == {"own": True, "shares": 703_466} and co_filers.own(None, None) == {"own": True}
