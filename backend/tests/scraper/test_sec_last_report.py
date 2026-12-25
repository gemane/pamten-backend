"""A Schedule 13D's own words that it is its filer's last report (`app/scraper/sec_last_report.py`,
findings item 390). Every answer is quoted from a filing; the two fixtures are real amendments,
the addresses and the unused items cut."""
from pathlib import Path
from unittest.mock import patch

import pytest

from app.scraper import sec_13dg, sec_13dg_xml, sec_client, sec_filer, sec_holdings
from app.scraper.sec_last_report import of_structured_13d, of_typed

FIXTURES = Path(__file__).parent / "fixtures"
GRAHAM = (FIXTURES / "13da_graham_cable_one_last_report_2026.xml").read_text()
INCLUSIVE = (FIXTURES / "13da_old_inclusive_verra_2023.txt").read_text()


# ── the field of the structured form ────────────────────────────────────────

@pytest.mark.parametrize("answer, said", [
    # a date: with a full stop, and after the amendment's own words
    ("03/05/2026", "2026-03-05"),
    ("March 5, 2026.", "2026-03-05"),                                                                              # on Celcuity
    ("Item 5(e) is hereby amended and restated in its entirety as follows: October 28, 2026.", "2026-10-28"),       # JANA on Alkami
    # a sentence, the day before or after what it says
    ("On May 11, 2026 the Reporting Persons ceased to be the beneficial owner of more than five percent of the Issuer's Common Stock.", "2026-05-11"),
    ("The Reporting Persons ceased to be the beneficial owners of more than five percent of the common stock on September 8, 2025.", "2025-09-08"),
    ("Item 5(e) is hereby amended and restated to read as follows: As of December 1, 2026, the Reporting Persons ceased to collectively "
     "beneficially own more than 5% of the outstanding Shares.", "2026-12-01"),
    ("The Reporting Persons ceased to beneficially own at least 5% of the Issuer's Common Stock on February 24, 2026.", "2026-02-24"),
    ("On October 10, 2025, Daniel Gilbert Trust #1 u/a/d 8/23/16 ceased to be the beneficial owner of more than five percent of the "
     "outstanding shares of Class A Common Stock.", "2025-10-10"),
    ("To the extent the Reporting Persons may have been deemed to beneficially own more than five percent of the Shares by reason of any "
     "potential group described above, they ceased to do so no later than August 17, 2026.", "2026-08-17"),         # Better Home
    ("As of June 12, 2026, the Reporting persons may no longer be deemed the beneficial owners of more than five percent of the Issuer's "
     "Class A Shares.", "2026-06-12"),                                                                              # Royalty Pharma
    ("The reporting person beneficially owns less than 5% of the Issuer's outstanding shares as of March 9, 2026.", "2026-03-09"),
    # one party after the other: the last of them
    ("The Trust and Mrs. Gates ceased to be beneficial owners of more than five percent of the Class B Shares of the Issuer on November 2, "
     "2017. Mr. Gates ceased to be the beneficial owner of more than five percent of the Class B Shares of the Issuer on February 22, 2018.",
     "2018-02-22"),
    # without a day
    ("As of the date hereof, the Reporting Persons ceased to be the beneficial owners of more than five percent of the outstanding shares "
     "of Common Stock.", True),
    ("Following the transactions reported in Item 5(c), the Reporting Persons beneficially owned less than five percent of the Issuer's "
     "Class A Common Stock.", True),
    ("As of the date of the filing of this Amendment No. 7, the Reporting Persons are not the beneficial owners of more than five percent "
     "of the Common Shares of the Issuer.", True),                                                                  # Paysafe
    ("As of the date hereof, none of the Reporting Persons is deemed to beneficially own more than 5% of the aggregate 45,058,413 shares "
     "of common stock described above.", True),                                                                     # Third Harmonic
])
def test_what_says_it_is_the_last(answer, said):
    assert of_structured_13d(answer, "") == said


@pytest.mark.parametrize("answer", [
    None, "", "Not applicable.", "N/A", "None", "TO COME", "See Item 5(a).",
    "Item 5(e) of the Schedule 13D is hereby amended and restated by replacing it with the following: Not applicable.",
    "This information is not changed by this Amendment.",
    # a trust that ended, a party that left the group: nobody fell to 5 %
    "On May 12, 2025, the 2023 May DISH GRAT distributed all 7,563,458 shares of Class B Common Stock held by the 2023 May DISH GRAT to "
    "Mr. Ergen as an annuity payment, and the 2023 May DISH GRAT expired in accordance with its terms.",
    "As of the date of this Amendment 65, Mr. M. Peltz is no longer a member of the Section 13(d) group or a Filing Person with respect "
    "to the Statement.",
    # a denial (no such answer among 923 seen)
    "The Reporting Persons have not ceased to be the beneficial owners of more than five percent of the Common Stock.",
])
def test_what_does_not(answer):
    assert of_structured_13d(answer, "") is None


# ── elsewhere in the statement ──────────────────────────────────────────────

@pytest.mark.parametrize("text, said", [
    # Satellogic's holders: Item 5(e) "Not applicable.", and this above it
    ("On May 15, 2026, the Reporting Persons ceased to be the beneficial owner of more than five percent of the outstanding shares.", "2026-05-15"),
    ("The Reporting Persons no longer own more than 5% of the outstanding stock of the Issuer and therefore will no longer be reporting.", True),
    ("The Reporting Persons have sold Common Stock in the open market and the number of share beneficially owned has dropped below 5%.", True),
    ("Because this amendment reflects beneficial ownership by the reporting person of less than five percent of the class of securities, "
     "no additional filings are required with respect to the matters described herein.", True),
    ("This Amendment constitutes the final amendment to the Schedule 13D filed by the Reporting Persons, and the Reporting Persons are no "
     "longer required to file amendments to the Schedule 13D with respect to the Shares.", True),                   # Transocean
    # … whose date is the schedule's, never the day of falling to 5 %
    ("This is the final amendment to the Schedule 13D originally filed on June 4, 2019.", True),
    ("The next filing will be the final amendment to the Schedule 13D.", None),
    # a table of trades runs into it (Blackboxstocks): the nearest day is its own
    ("6/05/2025 Sell 10,000 $4.38 6/06/2025 Sell 20,000 $4.82 N/A As of May 23, 2025, as described in this Item 5 and Item 4 above, each of "
     "the Reporting Persons has ceased to be the beneficial owner of more than 5% of the Issuer's Shares.", "2025-05-23"),
    # an agreement's condition is nobody's report
    ("The Investor may designate a director until such time as it no longer beneficially owns at least 5% of the outstanding shares.", None),
    ("The Exor Designee will be required to tender his or her resignation at such time at which Exor beneficially owns less than 5% of "
     "the shares.", None),
    ("The rights end if the Holder shall have ceased to beneficially own at least five percent (5%) of the Common Stock.", None),
    # "less than 5%" alone is an answer to Item 5(e), and only there
    ("Each such director beneficially owns less than 5% of the Common Stock.", None),
])
def test_the_text_around_a_field_that_says_nothing(text, said):
    assert of_structured_13d("Not applicable.", f"<item5><comment>{text}</comment></item5>") == said


# ── a schedule typed before December 2024 ───────────────────────────────────

def test_a_typed_schedule_that_answers_with_a_date():
    """Inclusive Capital on Verra Mobility: "(e) August 10, 2023." is all it says."""
    assert of_typed("SC 13D/A", INCLUSIVE) == "2023-08-10"


@pytest.mark.parametrize("paragraph, said", [
    # the form's caption, and what it is answered with
    ("Date ceased to be a 5% owner. Not applicable.", None),
    ("Date ceased to be a 5% owner Not applicable. 5", None),
    ("Date on which Reporting Person ceased to be Beneficial Owner of more than Five Percent of the Class of Securities. Not applicable.", None),
    ("If applicable, state the date on which the reporting person ceased to be the beneficial owner of more than five percent of the class "
     "of securities. Instruction. For computations regarding securities which represent a right to acquire an underlying security", None),
    ("Date ceased to be a 5% owner. August 4, 2020. 6", "2020-08-04"),
    ("Date ceased to be a 5% owner. As of August 13, 2020, none of the Reporting Persons hold or beneficially own shares of Common Stock "
     "representing 5.0% or more of the outstanding shares of Common Stock.", "2020-08-13"),
    ("Date ceased to be a 5% owner On June 5, 2020, the Reporting Persons ceased to be the beneficial owners of more than 5% of the "
     "Issuer’s Common Stock.", "2020-06-05"),
    ("The date on which the reporting person ceased to be the beneficial owner of more than five percent of the class of securities: "
     "January 15, 2002 The reduction below five percent (5%) of the class of securities was caused by a combination of sales.", "2002-01-15"),
    ("February 28, 2006 is the date on which the Reporting Persons ceased to be the beneficial owners of more than five percent of the "
     "Shares.", "2006-02-28"),
    ("As of October 24, 2022, the Reporting Persons ceased to beneficially own more than 5% of the outstanding Shares.", "2022-10-24"),
    ("The Reporting Person is no longer the beneficial owner of more than 5% of the Class A Common Stock of the Issuer.", True),
])
def test_paragraph_e_of_a_typed_schedule(paragraph, said):
    text = ("SCHEDULE 13D/A (e) During the last five years, none of them was convicted. Item 5. Interest in Securities of the Issuer. "
            f"(a) See the cover pages. (d) Not applicable. (e) {paragraph} ")
    assert of_typed("SC 13D/A", text + "Item 6. Contracts, Arrangements. June 30, 2021") == said
    assert of_typed("SC 13D", text + "SIGNATURE After reasonable inquiry. Dated: June 30, 2021") == said


def test_a_typed_13d_that_says_it_in_its_first_lines():
    """Fritz Prinz on QuantumScape: the introduction, and an Item 5 that answers (a) to (c) only."""
    says = ("This Amendment No. 1 is being filed to disclose that the Reporting Person has ceased to be the beneficial owner of more than "
            "five percent of the outstanding shares of Class A common stock of the Issuer. ")
    assert of_typed("SC 13D/A", says + "The Schedule 13D was filed on December 7, 2020.") is True         # not that day
    assert of_typed("SC 13D/A", "This is the final amendment to the Schedule 13D and constitutes an “exit filing”.") is True   # on Altaba


def test_a_13g_still_says_it_by_its_box():
    """Its cover prints the sentence for everybody."""
    cover = ("Item 5. Ownership of Five Percent or Less of a Class. This statement is being filed to report that as of the date hereof the "
             "reporting person has ceased to be the beneficial owner of more than five percent, check the following {}. Item 6. Ownership")
    assert of_typed("SC 13G/A", cover.format("[ ]")) is None
    assert of_typed("SC 13G/A", cover.format("[X]")) is True
    assert of_typed(None, cover.format("[ ]")) is None


# ── through the readers of both sides ───────────────────────────────────────

def _issuer_side(document: str, name: str, cik: str, form: str, day: str, accession: str) -> list[dict]:
    entries = [{"index_url": "https://x.test/a.htm", "form_type": form, "file_date": day, "accession": accession}]
    with patch.object(sec_client, "_get_text", return_value=document), patch.object(sec_filer, "fetch_former_names", return_value=[]), \
         patch.object(sec_13dg, "_issuer_counts", return_value=None), patch.object(sec_13dg, "_rights_changes", return_value=None):
        return sec_13dg.fetch_ownership_filings(name, cik, entries=entries)


def test_a_structured_statement_on_the_issuers_side():
    """Donald E. Graham on Cable One, 13D/A of 2026-10-19, 4.99 %: it stood as a current holding."""
    [held] = _issuer_side(GRAHAM, "Cable One, Inc.", "0001632127", "SCHEDULE 13D/A", "2026-10-19", "0000957157-26-001110")
    assert (held["stake_percent"], held["final_report"], held["until"]) == (4.99, "2026-10-19", None)


def test_over_five_percent_no_sentence_makes_it_the_last():
    """NET Power: "SK no longer beneficially owns 5% or greater" stands in a statement of parties that hold 25.6 % (item 306's rule)."""
    [held] = _issuer_side(GRAHAM.replace("<percentOfClass>4.99<", "<percentOfClass>25.6<"), "Cable One, Inc.", "0001632127",
                          "SCHEDULE 13D/A", "2026-10-19", "0000957157-26-001110")
    assert (held["stake_percent"], held["final_report"]) == (25.6, None)


def test_a_typed_statement_on_the_issuers_side():
    inv = {"primary_url": "https://x.test/p23-2241sc13da.htm", "investor_name": "INCLUSIVE CAPITAL PARTNERS, L.P.", "form_type": "SC 13D/A",
           "file_date": "2023-08-11", "accession": "0000902664-23-004383", "investor_cik": "0001817187"}
    with patch.object(sec_client, "_get_text", return_value=INCLUSIVE), patch.object(sec_13dg_xml, "_sgml_group_members", return_value=[]):
        st = sec_13dg._read_cover(inv, "Verra Mobility Corporation", "0001682745", ["Verra Mobility Corporation"])
    assert (st.pct or st.voting, st.final) == (3.6, "2023-08-10")


def test_a_typed_statement_on_the_filers_side():
    index = ('<span class="companyName">VERRA MOBILITY Corp (Subject)</span> <a href="x">CIK=0001682745</a><table><tr><td>'
             '<a href="/Archives/edgar/data/1817187/p23-2241sc13da.htm">doc</a></td><td>SC 13D/A</td></tr></table>')
    with patch.object(sec_client, "_get_text", side_effect=lambda url, *a, **k: INCLUSIVE if url.endswith("sc13da.htm") else index):
        row = sec_holdings._parse_holding_filing_text("0001817187", "0000902664-23-004383", "INCLUSIVE CAPITAL PARTNERS, L.P.", "SC 13D/A")
    assert (row["subject_cik"], row["percent"], row["final_report"]) == ("0001682745", 3.6, "2023-08-10")
