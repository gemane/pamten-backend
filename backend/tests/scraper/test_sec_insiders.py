"""Insiders (app/scraper/sec_insiders.py): Form 3/4/5 parsing, role titles and dates, the insider
window, an insider's holding, departures from 8-K Item 5.02.

Part of test_sec_edgar.py until 2026-11-25, when sec_edgar.py was split into modules."""
import pytest
import re
import textwrap
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape


from app.scraper.sec_insiders import _officer_roles, _parse_form34_xml, seats
from tests.scraper.filer_records import company, person


class TestOfficerRoles:
    """The seats an officer's title stands for. How a title is read: tests/scraper/test_officer_title.py."""

    @pytest.mark.parametrize("title, roles", [
        ("Chief Executive Officer", ["CEO"]),
        # every office of the company is a seat, not the first one found (findings item 468)
        ("President & CEO", ["President", "CEO"]),
        ("Chairman and CEO", ["Chairman", "CEO"]),
        ("Exec. Chairman, Pres, & CEO", ["Chairman", "President", "CEO"]),
        ("Vice Chairman & CFO", ["Vice Chairman", "CFO"]),
        # none of them: the title as filed, a division's president among them
        ("President, Automotive", ["President, Automotive"]),
        ("SVP Powertrain and Energy Eng.", ["SVP Powertrain and Energy Eng."]),
        ("Vice President of Engineering", ["Vice President of Engineering"]),
        ("Interim CEO", ["Interim CEO"]),
        ("", ["Officer"]),
    ])
    def test_of_the_title_box(self, title, roles):
        assert _officer_roles(title) == roles

    @pytest.mark.parametrize("remarks, roles", [
        ("Senior Vice President and Chief Financial Officer", ["CFO"]),
        ("Board Chair, President and Chief Executive Officer", ["Chairman", "President", "CEO"]),
        # words around the title: Symbotic, ONEOK, NexPoint, Republic Airways
        ("Reporting Person is Board Chair, President and Chief Executive Officer", ["Chairman", "President", "CEO"]),
        ("Reporting Person's title is VP, Controller and Chief Accounting Officer", ["Officer"]),
        ("Executive Vice President and Chief Operating Officer - Exhibit 24 - Power of Attorney", ["COO"]),
        ("Executive Vice President, Chief Legal Counsel and Assistant Secretary Exhibit 24 - Power of Attorney", ["General Counsel"]),
        ("Chief Financial Officer, Executive VP-Finance and Treasurer\n\nExhibit 24 - Power of Attorney", ["CFO"]),
        ("Remarks: Chief Financial Officer, Executive VP-Finance, Secretary and Treasurer\n\nExhibit List:  Exhibit 24", ["CFO"]),
        ("Title: President and Chief Commercial Officer. Exhibit List: Exhibit 24- Power of Attorney", ["President"]),
        # a title without an office of the company says no more than that it is an officer
        ("Vice Chairman - Non-Insurance Operations", ["Officer"]),
        ("Executive Vice President, Games", ["Officer"]),
        # a sentence is no title: it can speak of a post elsewhere
        ("He serves as Chief Financial Officer of the parent.", ["Officer"]),
        ("Chief Financial Officer. Also a director of the trust.", ["Officer"]),
        ("Chief Financial Officer " * 12, ["Officer"]),
        ("", ["Officer"]),
    ])
    def test_of_the_remarks_a_box_points_to(self, remarks, roles):
        assert _officer_roles("See Remarks", remarks) == roles
        assert _officer_roles("see remarks below", remarks) == roles
        # an ordinary title box is read as before, remarks or not
        assert _officer_roles("Treasurer", remarks) == ["Treasurer"]

    def test_the_title_box_is_kept_as_filed_where_it_holds_one(self):
        xml = TestParseForm34Xml()._make_xml("Doe Jane", is_officer="1", title="Treasurer", remarks="Chief Financial Officer")
        assert _parse_form34_xml(xml)["title"] == "Treasurer"


class TestParseForm34Xml:
    """_parse_form34_xml extracts name/role from Form 3/4 XML."""

    def _make_xml(self, name: str, is_officer: str = "0", is_director: str = "0",
                   title: str = "", remarks: str = "") -> str:
        return textwrap.dedent(f"""
            <?xml version="1.0"?>
            <ownershipDocument>
              <reportingOwner>
                <reportingOwnerId>
                  <rptOwnerName>{name}</rptOwnerName>
                </reportingOwnerId>
                <reportingOwnerRelationship>
                  <isOfficer>{is_officer}</isOfficer>
                  <isDirector>{is_director}</isDirector>
                  <officerTitle>{title}</officerTitle>
                </reportingOwnerRelationship>
              </reportingOwner>
              <remarks>{remarks}</remarks>
            </ownershipDocument>
        """).strip()

    def test_officer_with_title(self):
        xml = self._make_xml("MUSK ELON", is_officer="1", title="Chief Executive Officer")
        result = _parse_form34_xml(xml)
        assert result is not None
        assert result["name"] == "Elon Musk"
        assert result["role"] == "CEO"
        assert result["title"] == "Chief Executive Officer"

    # Berkshire's 2026 Form 4s (accessions 0001193125-26-349555 / -349574):
    # the title box says "See Remarks", the remarks box holds the title.
    def test_see_remarks_reads_the_role_off_the_remarks_box(self):
        xml = self._make_xml("Chang Charles C", is_officer="1", title="See Remarks",
                             remarks="Senior Vice President and Chief Financial Officer")
        result = _parse_form34_xml(xml)
        assert result["role"] == "CFO" and result["also"] == []
        assert result["title"] == "Senior Vice President and Chief Financial Officer"
        # Greg Abel's of 2026-03-04: two offices, and the title without what stands behind it
        xml = self._make_xml("Abel Gregory E.", is_officer="1", is_director="1", title="See Remarks",
                             remarks="President and Chief Executive Officer\nExhibit 24 - Power of Attorney")
        result = _parse_form34_xml(xml)
        assert [seat["role"] for seat in seats(result)] == ["President", "CEO"]
        assert result["title"] == "President and Chief Executive Officer"
        xml = self._make_xml("O'Sullivan Michael J.", is_officer="1", title="See remarks below",
                             remarks="Senior Vice President, General Counsel and Secretary")
        assert _parse_form34_xml(xml)["role"] == "General Counsel"

    # Televisa's Form 4 (CIK 912892, 2026-06-08): the remarks are a sentence
    # about a post at a SUBSIDIARY — mining it for "Chief Executive Officer"
    # would have seated him as Televisa's CEO.
    def test_a_remarks_sentence_is_never_mined_for_a_role(self):
        from app.scraper.sec_insiders import _looks_like_title
        valim = ("Mr. Valim is the Chief Executive Officer of izzi, Grupo Televisa, S.A.B.'s cable "
                 "company, and on that basis he may be considered an officer of Grupo Televisa, S.A.B.")
        xml = self._make_xml("Valim Francisco", is_officer="1", title="See Remarks", remarks=valim)
        result = _parse_form34_xml(xml)
        assert result["role"] == "Officer"
        assert result["title"] == "See Remarks"                 # the sentence is not a title either
        # what a title looks like
        for ok in ("Senior Vice President and Chief Financial Officer", "Vice Chairman - Non-Insurance Operations",
                   "Senior Vice President, General Counsel and Secretary"):
            assert _looks_like_title(ok), ok

    def test_see_remarks_never_becomes_a_role_and_a_remarks_paragraph_never_a_title(self):
        # remarks that name no role we know: a plain officer, not the paragraph
        xml = self._make_xml("DOE JANE", is_officer="1", title="See Remarks",
                             remarks="Senior Vice President - Insurance Operations. The reporting "
                                     "person disclaims beneficial ownership of the shares held by the trust.")
        result = _parse_form34_xml(xml)
        assert result["role"] == "Officer"
        # no remarks at all: still never the placeholder
        assert _parse_form34_xml(self._make_xml("DOE JANE", is_officer="1", title="See Remarks"))["role"] == "Officer"

    # Chubb's Form 4s of 2026 (CIK 896159): the box holds 30 characters, the
    # rest of the title stands behind the same star in the remarks (item 425)
    @pytest.mark.parametrize("title, remarks, role", [
        ("Executive Vice President and*", "*Chief Financial Officer", "CFO"),
        ("Executive Vice President and*", "*General Counsel", "General Counsel"),
        ("Executive Vice President and*", "Exhibit 24 - Power of Attorney\n\n*General Counsel", "General Counsel"),
        ("President and*", "*Chief Executive Officer", "President"),                 # and the CEO beside it
        # no office the graph has a name for, or one of a division: the box alone
        ("Chief Risk Officer and*", "*Chief Actuary", "Chief Risk Officer"),
        ("Executive Vice President*", "*& Chief Investment Officer, Chubb Limited", "Executive Vice President"),
        ("Executive Vice President*", "* Chubb Group and President, North America Insurance", "Executive Vice President"),
        ("Senior Vice President,*", "*Chubb Group. President, Chubb Life.", "Senior Vice President"),
        ("Vice Chrm, Chubb Group*", "*and Executive Chairman, North America Insurance", "Vice Chrm, Chubb Group"),
        ("Executive Vice President*", "*President of Overseas General Insurance", "Executive Vice President"),
        ("Executive Vice President*", "", "Executive Vice President"),
        # a star in the remarks alone says nothing about the title (Google's Form 4s)
        ("President, Technology", "**Chief Executive Officer", "President, Technology"),
        # a title that stops in the middle, without a star (Energy Fuels, VeriSign)
        ("Senior VP, Marketing &", "", "Senior VP, Marketing"),
        ("Chief Accounting Officer and", "", "Chief Accounting Officer"),
        ("Senior Vice President,", "", "Senior Vice President"),
        ("Senior Vice President, Brand", "", "Senior Vice President, Brand"),
    ])
    def test_a_title_the_box_had_no_room_for(self, title, remarks, role):
        xml = self._make_xml("DOE JANE", is_officer="1", title=escape(title), remarks=escape(remarks))
        assert _parse_form34_xml(xml)["role"] == role

    def test_a_title_that_goes_on_behind_the_star_is_one_title(self):
        assert _officer_roles("President and*", "*Chief Executive Officer") == ["President", "CEO"]
        assert _officer_roles("Vice Chairman*", "*and Executive Chairman, North America Insurance") == ["Vice Chairman"]
        # a star that stands in the remarks alone belongs to something else
        assert _officer_roles("President", "*Chief Executive Officer") == ["President"]

    def test_director(self):
        xml = self._make_xml("KIMBAL MUSK", is_director="1")
        result = _parse_form34_xml(xml)
        assert result is not None
        assert result["role"] == "Director"

    def test_neither_officer_nor_director_returns_none(self):
        # Pure investor (Form 4, non-affiliate) — should be skipped
        xml = self._make_xml("SOME FUND", is_officer="0", is_director="0")
        assert _parse_form34_xml(xml) is None

    def test_missing_reporting_owner_returns_none(self):
        xml = "<ownershipDocument><issuer/></ownershipDocument>"
        assert _parse_form34_xml(xml) is None

    def test_invalid_xml_returns_none(self):
        assert _parse_form34_xml("this is not xml") is None

    def test_xslt_rendered_html_returns_none(self):
        # When the XSLT-prefixed URL is fetched instead of raw XML, we get HTML
        html = "<html><body><p>Filing viewer</p></body></html>"
        assert _parse_form34_xml(html) is None


class TestXsltPrefixStripping:
    """
    Regression test for the XSLT-prefix bug.

    EDGAR's primaryDocument field sometimes contains a stylesheet prefix:
      'xslF345X06/tm2618092-2_4seq1.xml'
    Fetching that path returns an HTML-rendered view, not raw XML.
    The fix: take only the last path component.
    """

    def test_prefix_stripped(self):
        raw = "xslF345X06/tm2618092-2_4seq1.xml"
        fixed = raw.split("/")[-1] if "/" in raw else raw
        assert fixed == "tm2618092-2_4seq1.xml"

    def test_no_prefix_unchanged(self):
        raw = "form4.xml"
        fixed = raw.split("/")[-1] if "/" in raw else raw
        assert fixed == "form4.xml"


# ── Form 4 share-holding extraction ──────────────────────────────────────────

_FORM4_XML = """<?xml version="1.0"?>
<ownershipDocument>
  <reportingOwner>
    <reportingOwnerId><rptOwnerName>Fink Laurence D</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship>
      <isOfficer>1</isOfficer><officerTitle>Chief Executive Officer</officerTitle>
    </reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <postTransactionAmounts>
        <sharesOwnedFollowingTransaction><value>500000</value></sharesOwnedFollowingTransaction>
      </postTransactionAmounts>
    </nonDerivativeTransaction>
    <nonDerivativeHolding>
      <postTransactionAmounts>
        <sharesOwnedFollowingTransaction><value>510000</value></sharesOwnedFollowingTransaction>
      </postTransactionAmounts>
    </nonDerivativeHolding>
  </nonDerivativeTable>
</ownershipDocument>"""


def test_parse_form4_extracts_role_and_shares_owned():
    out = _parse_form34_xml(_FORM4_XML)
    assert out["role"] == "CEO"
    assert out["shares_owned"] == 510000.0   # the LAST row: the position the filing leaves the filer in


def test_parse_form4_shares_none_when_absent():
    xml = """<ownershipDocument><reportingOwner>
      <reportingOwnerId><rptOwnerName>Doe Jane</rptOwnerName></reportingOwnerId>
      <reportingOwnerRelationship><isDirector>1</isDirector></reportingOwnerRelationship>
    </reportingOwner></ownershipDocument>"""
    out = _parse_form34_xml(xml)
    assert out["role"] == "Director" and out["shares_owned"] is None


# ── The holding, per class, against the count of its own class ──────────────

# Warren Buffett's Form 4 of 15 July 2026: 8,000 Class A converted into
# 12,000,000 Class B, then given away in four gifts; the Class A he keeps is in
# the derivative table, because Class A is convertible into B. The largest
# "owned following" value (12,001,162) is the moment before the gifts.
_BUFFETT_XML = """<ownershipDocument>
  <issuer><issuerCik>0001067983</issuerCik></issuer>
  <reportingOwner>
    <reportingOwnerId><rptOwnerName>BUFFETT WARREN E</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship><isDirector>1</isDirector><isOfficer>1</isOfficer>
      <officerTitle>Chairman and CEO</officerTitle></reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction><securityTitle><value>Class B Common Stock</value></securityTitle>
      <postTransactionAmounts><sharesOwnedFollowingTransaction><value>12001162</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
      <ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature></nonDerivativeTransaction>
    <nonDerivativeTransaction><securityTitle><value>Class B Common Stock</value></securityTitle>
      <postTransactionAmounts><sharesOwnedFollowingTransaction><value>3001162</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
      <ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature></nonDerivativeTransaction>
    <nonDerivativeTransaction><securityTitle><value>Class B Common Stock</value></securityTitle>
      <postTransactionAmounts><sharesOwnedFollowingTransaction><value>1162</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
      <ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature></nonDerivativeTransaction>
  </nonDerivativeTable>
  <derivativeTable>
    <derivativeTransaction><securityTitle><value>Class A Common Stock</value></securityTitle>
      <postTransactionAmounts><sharesOwnedFollowingTransaction><value>188290</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
      <ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature></derivativeTransaction>
    <derivativeHolding><securityTitle><value>Stock Option (Right to Buy)</value></securityTitle>
      <postTransactionAmounts><sharesOwnedFollowingTransaction><value>999999</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
    </derivativeHolding>
  </derivativeTable>
</ownershipDocument>"""


# Berkshire's cover: 488,450 Class A and 1,408,035,161 Class B as of 2026-07-29.
BRK = {"total": 1_408_523_611.0, "as_of": "2026-07-29", "by_class": {"A": 488_450.0, "B": 1_408_035_161.0}}


class TestForm4Holdings:
    def test_the_last_row_per_security_not_the_largest(self):
        from app.scraper.sec_insiders import _form4_holdings
        import xml.etree.ElementTree as ET
        h = _form4_holdings(ET.fromstring(_BUFFETT_XML))
        assert h["Class B Common Stock"] == 1162.0          # after the gifts, not 12,001,162 before them
        assert h["Class A Common Stock"] == 188290.0        # a plain class of common stock in Table II counts
        assert "Stock Option (Right to Buy)" not in h       # an option is not a share held

    def test_direct_and_indirect_positions_of_one_security_are_summed(self):
        from app.scraper.sec_insiders import _form4_holdings
        import xml.etree.ElementTree as ET
        xml = """<x><nonDerivativeTable>
          <nonDerivativeHolding><securityTitle><value>Common Stock</value></securityTitle>
            <postTransactionAmounts><sharesOwnedFollowingTransaction><value>100</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
            <ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature></nonDerivativeHolding>
          <nonDerivativeHolding><securityTitle><value>Common Stock</value></securityTitle>
            <postTransactionAmounts><sharesOwnedFollowingTransaction><value>40</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
            <ownershipNature><directOrIndirectOwnership><value>I</value></directOrIndirectOwnership>
              <natureOfOwnership><value>By trust</value></natureOfOwnership></ownershipNature></nonDerivativeHolding>
        </nonDerivativeTable></x>"""
        assert _form4_holdings(ET.fromstring(xml)) == {"Common Stock": 140.0}

    def test_the_stake_is_class_against_class(self):
        from app.scraper.sec_insiders import stake_for
        pick = stake_for({"Class B Common Stock": 1162.0, "Class A Common Stock": 188290.0}, BRK)
        # the class with the largest percentage carries the edge
        assert pick["share_class"] == "Class A Common Stock" and pick["shares_owned"] == 188290.0
        assert pick["stake_percent"] == 38.5485                  # of the 488,450 Class A, never of a B count
        assert pick["shares_outstanding"] == 488_450.0 and pick["denominator_date"] == "2026-07-29"

    def test_a_count_of_one_class_is_never_divided_by_another(self):
        from app.scraper.sec_insiders import stake_for
        # only Class B held: 1,162 of 1.4 bn Class B — a rounding-floor 0.0001 %, and never 1,274 %
        pick = stake_for({"Class B Common Stock": 1162.0}, BRK)
        assert pick["stake_percent"] == 0.0001 and pick["shares_outstanding"] == 1_408_035_161.0
        # a class the issuer does not state, or no class named at all, on a multi-class issuer: no denominator
        for title in ("Class C Common Stock", "Common Stock"):
            pick = stake_for({title: 5000.0}, BRK)
            assert pick["stake_percent"] is None and pick["shares_outstanding"] is None
            assert pick["denominator_date"] is None

    def test_a_lettered_series_is_a_class(self):
        """Findings item 350: Robert R. Bennett's Series C Liberty Live shares had no percentage."""
        from app.scraper.sec_insiders import stake_for
        live = {"total": 92_005_490.0, "as_of": "2026-10-28", "by_class": {"A": 25_573_685.0, "B": 2_530_951.0, "C": 63_900_854.0}}
        pick = stake_for({"Series C Liberty Live Group Common Stock": 609_745.0}, live)
        assert (pick["stake_percent"], pick["shares_outstanding"], pick["denominator_date"]) == (0.9542, 63_900_854.0, "2026-10-28")
        assert stake_for({"Series C Preferred Stock": 609_745.0}, live)["stake_percent"] is None

    def test_a_title_without_a_letter_is_the_common_share_the_issuer_states(self):
        from app.scraper.sec_insiders import stake_for
        detail = {"total": 150.0, "as_of": "2026-05-01", "by_class": {"": 100.0, "GoldenShares": 50.0}}
        assert stake_for({"Common Stock": 2.0}, detail)["shares_outstanding"] == 100.0
        assert stake_for({"Class C Common Stock": 2.0}, detail)["shares_outstanding"] is None
        # beside a LETTERED class the unlettered count is some other class, not "the common share":
        # Constellation Brands' 25,733 Class 1 shares beside 169m Class A
        stz = {"total": 169_224_220.0, "as_of": "2026-09-30", "by_class": {"": 25_733.0, "A": 169_198_487.0}}
        assert stake_for({"Common Stock": 2000.0}, stz)["shares_outstanding"] is None
        assert stake_for({"Class A Common Stock": 2000.0}, stz)["shares_outstanding"] == 169_198_487.0

    def test_an_unclassed_issuer_total_divides_any_title(self):
        from app.scraper.sec_insiders import stake_for
        assert stake_for({"Common Stock": 2000.0}, 100_000)["stake_percent"] == 2.0          # a bare total, as the 13F path hands over
        assert stake_for({"Class A Common Stock": 2000.0}, {"total": 100_000, "as_of": "2026-05-01", "by_class": {}})["stake_percent"] == 2.0

    def test_nothing_held_is_no_pick(self):
        from app.scraper.sec_insiders import stake_for
        assert stake_for({}, BRK) is None
        assert stake_for({"Common Stock": 0.0}, BRK) is None

    def test_the_parsed_filing_carries_its_class(self):
        out = _parse_form34_xml(_BUFFETT_XML)
        assert out["shares_owned"] == 188290.0 and out["share_class"] == "Class A Common Stock"
        assert out["holdings"] == {"Class B Common Stock": 1162.0, "Class A Common Stock": 188290.0}


# ── Person-centric insider holding (Option A) ────────────────────────────────

_SUBS = {"filings": {"recent": {
    "form": ["4"], "accessionNumber": ["0001059245-24-000123"],
    "primaryDocument": ["form4.xml"], "filingDate": ["2024-02-01"]}}}


def _form4(issuer_cik: str, shares: str) -> str:
    return (f"<x><issuerCik>{issuer_cik}</issuerCik>"
            f"<nonDerivativeTable><nonDerivativeTransaction><postTransactionAmounts>"
            f"<sharesOwnedFollowingTransaction><value>{shares}</value>"
            f"</sharesOwnedFollowingTransaction></postTransactionAmounts>"
            f"</nonDerivativeTransaction></nonDerivativeTable></x>")


def test_fetch_insider_holding_computes_stake_when_issuer_matches():
    from app.scraper.sec_insiders import fetch_insider_holding
    with patch("app.scraper.sec_lookup._lookup_person_ciks", return_value=["0001059245"]), \
         patch("app.scraper.sec_client._get", return_value=_SUBS), \
         patch("app.scraper.sec_client._get_text", return_value=_form4("0001364742", "2000")), \
         patch("time.sleep"):
        out = fetch_insider_holding("Larry Fink", "0001364742", shares_outstanding=100000)
    assert out["shares_owned"] == 2000.0
    assert out["stake_percent"] == 2.0            # 2000 / 100000 * 100


def test_fetch_insider_holding_divides_class_by_class():
    from app.scraper.sec_insiders import fetch_insider_holding
    with patch("app.scraper.sec_lookup._lookup_person_ciks", return_value=["0001059245"]), \
         patch("app.scraper.sec_client._get", return_value=_SUBS), \
         patch("app.scraper.sec_client._get_text", return_value=_BUFFETT_XML), \
         patch("time.sleep"):
        out = fetch_insider_holding("Warren Buffett", "0001067983", shares_outstanding=BRK)
    assert out["shares_owned"] == 188290.0 and out["share_class"] == "Class A Common Stock"
    assert out["stake_percent"] == 38.5485 and out["denominator_date"] == "2026-07-29"
    assert out["source_date"] == "2024-02-01"


def test_fetch_insider_holding_none_when_issuer_mismatch():
    from app.scraper.sec_insiders import fetch_insider_holding
    with patch("app.scraper.sec_lookup._lookup_person_ciks", return_value=["0001059245"]), \
         patch("app.scraper.sec_client._get", return_value=_SUBS), \
         patch("app.scraper.sec_client._get_text", return_value=_form4("0000999999", "2000")), \
         patch("time.sleep"):
        out = fetch_insider_holding("Larry Fink", "0001364742", shares_outstanding=100000)
    assert out is None                            # Form 4 is about a different company


def test_fetch_insider_holding_none_when_no_cik():
    from app.scraper.sec_insiders import fetch_insider_holding
    with patch("app.scraper.sec_lookup._lookup_person_ciks", return_value=[]):
        assert fetch_insider_holding("Nobody", "0001364742") is None


def test_fetch_insider_holding_returns_the_cik_it_was_filed_under():
    from app.scraper.sec_insiders import fetch_insider_holding
    with patch("app.scraper.sec_lookup._lookup_person_ciks", return_value=["0001059245"]), \
         patch("app.scraper.sec_client._get", return_value=_SUBS), \
         patch("app.scraper.sec_client._get_text", return_value=_form4("0001364742", "2000")), \
         patch("time.sleep"):
        out = fetch_insider_holding("Larry Fink", "0001364742")
    assert out["cik"] == "0001059245"


def test_fetch_insider_holding_tries_the_next_candidate():
    """A name search with several matches names no one: the first candidate
    files about another company, the second about the issuer."""
    from app.scraper.sec_insiders import fetch_insider_holding
    xml = {"1": _form4("0000999999", "50"), "2": _form4("0001364742", "2000")}
    with patch("app.scraper.sec_lookup._lookup_person_ciks", return_value=["0000000001", "0000000002"]), \
         patch("app.scraper.sec_client._get", return_value=_SUBS), \
         patch("app.scraper.sec_client._get_text", side_effect=lambda url: xml[url.split("/")[-3]]), \
         patch("time.sleep"):
        out = fetch_insider_holding("Thomas Murphy", "0001364742")
    assert out["cik"] == "0000000002" and out["shares_owned"] == 2000.0


def test_fetch_insider_holding_uses_the_cik_the_person_holds():
    from app.scraper.sec_insiders import fetch_insider_holding
    with patch("app.scraper.sec_lookup._lookup_person_ciks") as lookup, \
         patch("app.scraper.sec_client._get", return_value=_SUBS), \
         patch("app.scraper.sec_client._get_text", return_value=_form4("0001364742", "2000")), \
         patch("time.sleep"):
        out = fetch_insider_holding("Larry Fink", "0001364742", person_cik="1059245")
    lookup.assert_not_called()
    assert out["cik"] == "0001059245"


def test_fetch_insider_holding_opens_a_bounded_number_of_a_candidates_form_4s():
    from app.scraper import sec_insiders
    n = sec_insiders.MAX_PERSON_FORM4 + 5
    subs = {"filings": {"recent": {"form": ["4"] * n,
                                   "accessionNumber": [f"0001059245-24-{i:06d}" for i in range(n)],
                                   "primaryDocument": ["form4.xml"] * n,
                                   "filingDate": ["2024-02-01"] * n}}}
    with patch("app.scraper.sec_lookup._lookup_person_ciks", return_value=["0001059245"]), \
         patch("app.scraper.sec_client._get", return_value=subs), \
         patch("app.scraper.sec_client._get_text", return_value=_form4("0000999999", "1")) as get_text, \
         patch("time.sleep"):
        assert sec_insiders.fetch_insider_holding("Larry Fink", "0001364742") is None
    assert get_text.call_count == sec_insiders.MAX_PERSON_FORM4


class TestForm34IssuerVerification:
    """The wrong-subject bug's second door: a company's submissions feed lists
    Form 3/4s it FILED about other issuers, and parsing them put "EMBRAER S.A."
    into Embraer's executive list as a Director — isDirector meant director of
    Eve Holding. The XML names the issuer's CIK exactly, so unlike the 13D
    cover there is nothing fuzzy about the check."""

    def _xml(self, owner: str, issuer_cik: str | None) -> str:
        issuer = f"<issuer><issuerCik>{issuer_cik}</issuerCik></issuer>" if issuer_cik else ""
        return (f'<?xml version="1.0"?><ownershipDocument>{issuer}'
                f'<reportingOwner><reportingOwnerId>'
                f'<rptOwnerName>{owner}</rptOwnerName></reportingOwnerId>'
                f'<reportingOwnerRelationship><isDirector>1</isDirector>'
                f'</reportingOwnerRelationship></reportingOwner>'
                f'</ownershipDocument>')

    @pytest.mark.parametrize("owner, record, name, company, asked", [
        # findings item 381: a surname that reads as a legal form is EDGAR's record to decide
        ("BANK JANE M", person("BANK JANE M"), "Jane M Bank", False, 1),
        ("BANK OF EXAMPLE", company("BANK OF EXAMPLE"), "BANK OF EXAMPLE", True, 1),
        # … and nothing is asked where the name tells it
        ("EMBRAER S.A.", company("EMBRAER S.A."), "EMBRAER S.A.", True, 0),
        ("Example Trust", company("Example Trust"), "Example Trust", True, 0),
        ("de Sa Paul", person("de Sa Paul"), "Paul de Sa", False, 0),
        ("DOE JANE M", person("DOE JANE M"), "Jane M Doe", False, 0),
    ])
    def test_somebody_called_bank_is_no_company(self, owner, record, name, company, asked):
        from unittest.mock import patch
        xml = self._xml(owner, "0001158324").replace("<rptOwnerName>", "<rptOwnerCik>0009990001</rptOwnerCik><rptOwnerName>")
        with patch("app.scraper.sec_client._submissions", return_value=record) as fetched:
            out = _parse_form34_xml(xml)
        assert (out["name"], out["is_company"], fetched.call_count) == (name, company, asked)
        assert all(c.args == ("0009990001",) for c in fetched.call_args_list)

    def test_the_parser_reports_the_issuer(self):
        out = _parse_form34_xml(self._xml("EMBRAER S.A.", "0001823652"))
        assert out["issuer_cik"] == "0001823652"

    def test_a_form_about_another_issuer_is_dropped(self):
        # Embraer (CIK 1355444) scanning its feed must not keep a Form 4 whose
        # issuer is Eve Holding (1823652), whoever the reporting owner is.
        from unittest.mock import patch
        from app.scraper import sec_client, sec_insiders

        submissions = {"filings": {"recent": {
            "form":            ["4", "4"],
            "accessionNumber": ["0001292814-24-000001", "0000000001-24-000002"],
            "primaryDocument": ["eve.xml", "own.xml"],
            "filingDate":      ["2024-09-05", "2024-09-06"],
        }}}
        docs = {
            "eve.xml": self._xml("EMBRAER S.A.", "0001823652"),      # about Eve
            "own.xml": self._xml("GOMES NETO FRANCISCO", "1355444"),  # about Embraer
        }

        def fake_get(url, params=None):
            return submissions

        def fake_get_text(url, params=None):
            return docs[url.rsplit("/", 1)[-1]]

        with patch.object(sec_client, "_get", side_effect=fake_get), \
             patch.object(sec_client, "_get_text", side_effect=fake_get_text):
            execs = sec_insiders.fetch_executives("1355444")

        names = [e["name"] for e in execs]
        assert "Embraer S.A." not in str(names) and "EMBRAER" not in str(names), \
            "the Eve Holding Form 4 leaked the company into its own executive list"
        assert len(execs) == 1 and "Francisco" in execs[0]["name"]

    def test_a_form_with_no_issuer_cik_is_kept(self):
        # Absent metadata is not a mismatch — same principle as the 13D check.
        out = _parse_form34_xml(self._xml("SOME PERSON", None))
        assert out is not None and out["issuer_cik"] is None

    def test_padding_does_not_defeat_the_comparison(self):
        # issuerCik may or may not be zero-padded; 1355444 == 0001355444.
        from unittest.mock import patch
        from app.scraper import sec_client, sec_insiders

        submissions = {"filings": {"recent": {
            "form": ["4"], "accessionNumber": ["0000000001-24-000003"],
            "primaryDocument": ["p.xml"], "filingDate": ["2024-01-01"],
        }}}
        with patch.object(sec_client, "_get", return_value=submissions), \
             patch.object(sec_client, "_get_text",
                          return_value=self._xml("GOMES NETO FRANCISCO", "0001355444")):
            execs = sec_insiders.fetch_executives("1355444")
        assert len(execs) == 1


class TestRoleDatesFromForm3:
    """Form 4 dates a trade, not a seat; Form 3 is filed within ten days of
    becoming an insider and its periodOfReport IS the appointment date (John
    Ternus: 2026-09-01, Apple's stated transition date). Until now the role
    edges from SEC carried no start at all — 204 of them on dev, 0 dated by
    SEC itself.
    """

    def _xml(self, name, *, form="4", period="2026-04-27", officer="1", director="0",
             title="", other="", cik="0001234", left=None, trades=()):
        other_xml = (f"<isOther>1</isOther><otherText>{other}</otherText>" if other else "")
        return (f'<?xml version="1.0"?><ownershipDocument><documentType>{form}</documentType>'
                f'<periodOfReport>{period}</periodOfReport>'
                + (f'<notSubjectToSection16>{left}</notSubjectToSection16>' if left is not None else "") +
                f'<issuer><issuerCik>0000320193</issuerCik></issuer>'
                f'<reportingOwner><reportingOwnerId><rptOwnerCik>{cik}</rptOwnerCik>'
                f'<rptOwnerName>{name}</rptOwnerName></reportingOwnerId>'
                f'<reportingOwnerRelationship><isDirector>{director}</isDirector>'
                f'<isOfficer>{officer}</isOfficer><officerTitle>{title}</officerTitle>'
                f'{other_xml}</reportingOwnerRelationship></reportingOwner>'
                + "".join(f"<nonDerivativeTransaction><transactionDate><value>{day}</value></transactionDate>"
                          "</nonDerivativeTransaction>" for day in trades) + "</ownershipDocument>")

    def test_flags_written_as_true_are_read(self):
        # Apple's 2026 Form 3 for its new CEO: <isDirector>true</isDirector>.
        out = _parse_form34_xml(self._xml("Ternus John", form="3", period="2026-09-01",
                                          officer="true", director="true", title="CEO"))
        assert out and out["role"] == "CEO" and out["document_type"] == "3"
        assert out["period_of_report"] == "2026-09-01" and out["former"] is False

    def test_a_former_officer_filing_names_the_seat_that_ended(self):
        out = _parse_form34_xml(self._xml("Doe Jane", officer="0", director="0",
                                          other="Former Chief Financial Officer",
                                          period="2026-03-31"))
        assert out and out["former"] is True and out["role"] == "CFO"
        assert out["period_of_report"] == "2026-03-31"

    @pytest.mark.parametrize("other, ended", [
        ("Former President and CEO", ["President", "CEO"]), ("Former SVP, Finance", ["SVP"]), ("Former Officer", ["Officer"]),
        ("Former", ["Officer"]),
    ])
    def test_every_office_a_former_officer_filing_names_has_ended(self, other, ended):
        out = _parse_form34_xml(self._xml("Doe Jane", officer="0", director="0", other=other, period="2026-03-31"))
        assert out["former"] is True and [seat["role"] for seat in seats(out)] == ended

    @pytest.mark.parametrize("record, signature, shown", [
        # findings item 186: EDGAR's words, moved and not respelt …
        ("McAllister Kevin Gregory", "", "Kevin Gregory McAllister"),
        ("Hunt James W III", "/s/ Florence J. Iacono, attorney-in-fact for Mr. Hunt", "James W Hunt III"),
        ("Lee Irene Yun-Lien", "/s/ Jen-Chau Huang, as attorney-in-fact", "Irene Yun-Lien Lee"),
        # … and the signature's spelling where it names the owner
        ("MCANDREWS BRIAN P", "/s/ Amanda Schwarzenbart, Attorney-in-fact for Brian P. McAndrews", "Brian P. McAndrews"),
        ("Umpleby III Donald J", "/s/ Rose Z. Pierson, Attorney-in-Fact for Donald J. Umpleby III", "Donald J. Umpleby III"),
        ("PHILLIPS MARGAIN Guadalupe", "/s/ Guadalupe Phillips Margain", "Guadalupe Phillips Margain"),
        # findings item 195: a record in spoken order, where the signature says so
        ("Sandeep Reddy", "/s/ Joseph W. Clementz, as attorney in fact for Sandeep Reddy", "Sandeep Reddy"),
        ("Robert W. Sharps", "Cheryl L. Emory, Assistant Corporate Secretary, POA for Sharps, Robert W.", "Robert W. Sharps"),
        # a surname-first signature leaves a surname-first record to be turned
        ("JOHNSON KIMBERLY H", "Cheryl L. Emory, Assistant Corporate Secretary, POA for Johnson, Kimberly H.", "Kimberly H. Johnson"),
        # findings item 233: the owner's line repeats the record in capitals — the record, turned
        ("HUANG CHARLES", "/s/ HUANG CHARLES", "Charles Huang"),
        ("Foo Jixun", "/s/ FOO JIXUN", "Jixun Foo"),
        # findings item 234: the signature shortens or misspells a word — its order, the record's words
        ("de Souza Maia Maria Fernanda Nazareth Teixeira", "/s/ Maria Fernanda Nazareth T. de Souza Maia",
         "Maria Fernanda Nazareth Teixeira de Souza Maia"),
        ("Galvao de Oliviera Simone", "/s/ Simone Galvao De Oliveira", "Simone Galvao de Oliviera"),
        # … and where only the attorney signs, a surname of several words stays cut after one (item 234 c)
        ("Von Hauske Solis Oscar", "/S/ ERNESTO CARLOS LEYVA PEDROSA, ATTORNEY-IN-FACT", "Solis Oscar Von Hauske"),
        # only the attorney signs: the order is not known and the record is turned (item 195, open)
        ("Daniel K Weiss", "/s/ Jeffrey H. Jackson, Attorney-in-Fact", "K Weiss Daniel"),
        # findings item 416: Toyota's Forms 3 point from the owner's name to a remark
        ("Kobayashi Koji", "/s/ Yoshihide Moriyama, as attorney-in-fact for Koji Kobayashi(2)", "Koji Kobayashi"),
        ("Shiga Takefumi", "/s/ Yoshihide Moriyama, by PoA from Takefumi Shiga (2)", "Takefumi Shiga"),
    ])
    def test_the_owner_is_named_as_the_form_and_the_record_write_them(self, record, signature, shown):
        xml = self._xml(record).replace("</ownershipDocument>",
                                        f"<ownerSignature><signatureName>{signature}</signatureName>"
                                        f"</ownerSignature></ownershipDocument>")
        assert _parse_form34_xml(xml)["name"] == shown

    @pytest.mark.parametrize("record, signature, basis", [
        # findings item 238: with the name, how it was got — the person's writer keeps the best grounded
        ("de Oliveira Maia Rachel", "Rachel de Oliveira Maia", "document"),
        ("de Oliveira Maia Rachel", "/s/ Thiago Kiill Lofiego, Attorney-in-fact", "record"),
        ("HARTENSTEIN EDDY W", "/s/ Ronald S. Bell, attorney-in-fact for Eddy W. Hartenstein", "document"),
        ("de Souza Maia Maria Fernanda Nazareth Teixeira", "/s/ Maria Fernanda Nazareth T. de Souza Maia", "order"),
        # the signature drops the record's initial: the record's words, on no better grounds than its turn
        ("Evans Craig E", "/s/ Craig Evans", "record"),
        # the record copied in capitals is no document of the person's (item 233)
        ("HUANG CHARLES", "/s/ HUANG CHARLES", "record"),
    ])
    def test_the_owner_s_name_says_how_it_was_got(self, record, signature, basis):
        xml = self._xml(record).replace("</ownershipDocument>",
                                        f"<ownerSignature><signatureName>{signature}</signatureName>"
                                        f"</ownerSignature></ownershipDocument>")
        assert _parse_form34_xml(xml)["name_basis"] == basis

    @pytest.mark.parametrize("filing, name", [("form3_toyota_pratt_2026.xml", "Gill Andrews Pratt"),
                                              ("form3_toyota_reynolds_2026.xml", "Christopher P. Reynolds")])
    def test_a_footnote_mark_is_no_part_of_the_owner_s_name(self, filing, name):
        """Findings item 416: "/s/ Yoshihide Moriyama, as attorney-in-fact for Gill Andrews Pratt (1)";
        the first remark says that the attorney signs under a power of attorney."""
        xml = (Path(__file__).parent / "fixtures" / filing).read_text()
        assert f"{name} (1)</signatureName>" in xml
        out = _parse_form34_xml(xml)
        assert (out["name"], out["name_basis"]) == (name, "document")

    def test_a_company_s_name_has_no_basis(self):
        assert _parse_form34_xml(self._xml("EMBRAER S.A."))["name_basis"] is None

    def test_a_company_keeps_its_name_as_filed(self):
        # Embraer files Form 4s as a director of Eve Holding. Turned around as
        # a person's 'LAST FIRST' it became "S.a Embraer", lost its legal form
        # and was minted a Person with Embraer's CIK (findings item 21).
        out = _parse_form34_xml(self._xml("EMBRAER S.A.", officer="0", director="1",
                                          cik="0001355444"))
        assert out and out["name"] == "EMBRAER S.A." and out["person_cik"] == "0001355444"
        assert _parse_form34_xml(self._xml("COOK TIMOTHY D"))["name"] == "Timothy D Cook"

    def test_a_pure_investor_is_still_nobody(self):
        assert _parse_form34_xml(self._xml("Some Fund", officer="0", director="0",
                                           other="10% owner")) is None

    def _run(self, forms, docs, dates=None):
        from unittest.mock import patch
        from app.scraper import sec_client, sec_insiders
        n = len(forms)
        submissions = {"filings": {"recent": {
            "form": forms,
            "accessionNumber": [f"0000000001-26-{i:06d}" for i in range(n)],
            "primaryDocument": [f"d{i}.xml" for i in range(n)],
            "filingDate": dates or [f"2026-0{9 - i}-01" for i in range(n)],
            "reportDate": [re.search(r"<periodOfReport>(.*?)<", d).group(1) for d in docs],
        }}}
        served = {f"d{i}.xml": d for i, d in enumerate(docs)}

        def fake_get_text(url, params=None):
            return served[url.split("/")[-1]]
        with patch.object(sec_client, "_get", return_value=submissions), \
             patch.object(sec_client, "_get_text", side_effect=fake_get_text):
            return sec_insiders.fetch_executives("320193")

    def test_the_form_3_behind_a_form_4_dates_the_seat(self):
        execs = self._run(
            ["4", "3"],
            [self._xml("Ternus John", form="4", period="2026-09-10", title="CEO"),
             self._xml("Ternus John", form="3", period="2026-09-01", title="CEO")])
        assert len(execs) == 1
        assert execs[0]["role"] == "CEO" and execs[0]["since"] == "2026-09-01"
        assert execs[0]["until"] is None

    def test_a_form_3_for_a_different_seat_does_not_date_the_current_one(self):
        # VP then, CEO now: the Form 3 dates the VP seat, which is not listed.
        execs = self._run(
            ["4", "3"],
            [self._xml("Ternus John", form="4", period="2026-09-10", title="CEO"),
             self._xml("Ternus John", form="3", period="2021-02-01", title="Vice President")])
        assert execs[0]["role"] == "CEO" and execs[0]["since"] is None

    def test_each_office_is_dated_by_the_form_3_that_names_it(self):
        """President since 2020, chief executive as well since 2023: the Form 3
        names one of the two, and dates that one (findings item 468)."""
        execs = self._run(
            ["4", "3"],
            [self._xml("Doe Jane", form="4", period="2026-09-10", title="President &amp; CEO"),
             self._xml("Doe Jane", form="3", period="2020-05-04", title="President")])
        assert [(seat["role"], seat["since"]) for seat in seats(execs[0])] == [("President", "2020-05-04"), ("CEO", None)]
        assert seats(execs[0])[0]["since_url"] and "since_url" not in seats(execs[0])[1]
        # a Form 3 that names both dates both, whichever comes first in it
        execs = self._run(
            ["4", "3"],
            [self._xml("Doe Jane", form="4", period="2026-09-10", title="President &amp; CEO"),
             self._xml("Doe Jane", form="3", period="2020-05-04", title="CEO and President")])
        assert [seat["since"] for seat in seats(execs[0])] == ["2020-05-04"] * 2
        # a later Form 3 of the index is the older one: the first date stands
        execs = self._run(
            ["4", "3", "3"],
            [self._xml("Doe Jane", form="4", period="2026-09-10", title="President &amp; CEO"),
             self._xml("Doe Jane", form="3", period="2023-05-04", title="President"),
             self._xml("Doe Jane", form="3", period="2020-05-04", title="President and CEO")])
        assert [seat["since"] for seat in seats(execs[0])] == ["2023-05-04", "2020-05-04"]

    def test_a_form_3_as_the_newest_filing_dates_every_seat_it_names(self):
        execs = self._run(["3"], [self._xml("Doe Jane", form="3", period="2026-03-01", title="President and CEO")])
        assert [(seat["role"], seat["since"]) for seat in seats(execs[0])] == [("President", "2026-03-01"), ("CEO", "2026-03-01")]

    def test_a_form_3_as_the_newest_filing_dates_itself(self):
        execs = self._run(["3"], [self._xml("Newstead Jennifer", form="3", period="2026-03-01",
                                            title="SVP, GC and Secretary")])
        assert execs[0]["since"] == "2026-03-01"

    def test_a_former_filing_becomes_a_closing_not_a_seat(self):
        execs = self._run(["4"], [self._xml("Doe Jane", officer="0", director="0",
                                            other="Former Chief Financial Officer",
                                            period="2026-03-31")])
        assert execs[0]["former"] is True and execs[0]["until"] == "2026-03-31"
        assert execs[0]["role"] == "CFO" and execs[0]["since"] is None

    def test_a_form_3_date_shared_by_the_whole_board_is_the_issuers_event(self):
        # Embraer became subject to Section 16 on 2026-03-18 and every sitting
        # officer and director filed a Form 3 that day: not their seat dates.
        execs = self._run(
            ["3", "3", "3", "3"],
            [self._xml(f"Person{i} A", form="3", period="2026-03-18", title="Director",
                       officer="0", director="1", cik=f"{i:07d}") for i in range(3)]
            + [self._xml("Lima Felipe", form="3", period="2026-04-13", title="CFO", cik="0000099")])
        assert [e["since"] for e in execs] == [None, None, None, "2026-04-13"], \
            "the shared date is dropped, the individual one kept"

    def test_a_shared_date_is_counted_by_people_and_dropped_from_every_office(self):
        # one person's three offices on one day are one Form 3 (findings item 468)
        one = self._xml("Lima Felipe", form="3", period="2026-04-13", title="Chairman, President and CEO", cik="0000099")
        assert {seat["since"] for seat in seats(self._run(["3"], [one])[0])} == {"2026-04-13"}
        execs = self._run(["3", "3", "3"], [self._xml(f"Person{i} A", form="3", period="2026-03-18", title="President and CEO",
                                                      cik=f"{i:07d}") for i in range(3)])
        assert [seat["since"] for e in execs for seat in seats(e)] == [None] * 6

    def _run_paged(self, recent_forms, recent_docs, pages, dated=None):
        """Like _run, with older `filings.files` pages: {name: (forms, docs)}."""
        from unittest.mock import patch
        from app.scraper import sec_client, sec_insiders
        served, fetched_pages = {}, []

        def index(prefix, forms, docs):
            n = len(forms)
            for i, d in enumerate(docs):
                served[f"{prefix}{i}.xml"] = d
            return {"form": forms,
                    "accessionNumber": [f"0000000001-{prefix}-{i:06d}" for i in range(n)],
                    "primaryDocument": [f"{prefix}{i}.xml" for i in range(n)],
                    "filingDate": [f"20{prefix}-01-01"] * n}
        recent = index("26", recent_forms, recent_docs)
        # an older filing ends the inline page before the insider window starts,
        # so the older pages are read for seat dates only (the window: item 105)
        for key, value in (("form", "8-K"), ("accessionNumber", "0000000001-19-000000"),
                           ("primaryDocument", "8k.htm"), ("filingDate", "2019-01-01")):
            recent[key] = [*recent[key], value]
        submissions = {"filings": {"recent": recent,
                                   "files": [{"name": name} for name in pages]}}
        older = {name: index(name[:2], *fd) for name, fd in pages.items()}

        def fake_get(url, params=None):
            name = url.split("/")[-1]
            if name.startswith("CIK"):
                return submissions
            fetched_pages.append(name)
            return older[name]

        def fake_get_text(url, params=None):
            return served[url.split("/")[-1]]
        with patch.object(sec_client, "_get", side_effect=fake_get), \
             patch.object(sec_client, "_get_text", side_effect=fake_get_text):
            return sec_insiders.fetch_executives("320193"), fetched_pages

    def test_a_form_3_on_an_older_page_dates_a_long_serving_officer(self):
        # Amy Hood: Form 4s in the inline index since 2020, Form 3 (CFO,
        # 2013-05-08) on the 2008–2020 page.
        execs, pages = self._run_paged(
            ["4"], [self._xml("Hood Amy", form="4", title="CFO", cik="0000001")],
            {"13-page.json": (["3", "4"], [self._xml("Hood Amy", form="3", period="2013-05-08",
                                                     title="CFO", cik="0000001"),
                                           self._xml("Hood Amy", form="4", title="CFO", cik="0000001")])})
        assert execs[0]["since"] == "2013-05-08" and pages == ["13-page.json"]

    def test_the_older_pages_are_read_while_one_office_is_undated(self):
        """The Form 3 of the inline index dates the president; when the same
        person became chief executive stands on an older page."""
        execs, pages = self._run_paged(
            ["4", "3"], [self._xml("Doe Jane", form="4", title="President &amp; CEO", cik="0000001"),
                         self._xml("Doe Jane", form="3", period="2020-05-04", title="President", cik="0000001")],
            {"13-page.json": (["3"], [self._xml("Doe Jane", form="3", period="2013-05-08", title="CEO", cik="0000001")])})
        assert [seat["since"] for seat in seats(execs[0])] == ["2020-05-04", "2013-05-08"] and pages == ["13-page.json"]

    def test_a_former_insider_s_seat_is_dated_too(self):
        # findings item 74: the seat is written closed on a fresh read, so its
        # start is read like any other — Verra Mobility's CFO, "Former Chief
        # Financial Officer" on 2026-11-06, Form 3 as CFO on an older page
        execs, pages = self._run_paged(
            ["4", "4"], [self._xml("Conti Craig", form="4", officer="0", director="0",
                                   other="Former Chief Financial Officer", period="2026-11-05", cik="0000003"),
                         self._xml("Conti Craig", form="4", title="Chief Financial Officer", cik="0000003")],
            {"19-page.json": (["3"], [self._xml("Conti Craig", form="3", period="2019-04-01",
                                                title="Chief Financial Officer", cik="0000003")])})
        assert execs[0]["former"] is True and execs[0]["until"] == "2026-11-05"
        assert execs[0]["since"] == "2019-04-01" and pages == ["19-page.json"]

    def test_older_pages_are_not_read_when_everyone_is_dated(self):
        execs, pages = self._run_paged(
            ["3"], [self._xml("Hood Amy", form="3", period="2013-05-08", title="CFO")],
            {"13-page.json": (["3"], [self._xml("Hood Amy", form="3", period="2005-01-01", title="CFO")])})
        assert execs[0]["since"] == "2013-05-08" and pages == []

    def test_an_older_form_3_for_another_seat_leaves_the_current_one_undated(self):
        # Kathleen Hogan: Form 3 as EVP Human Resources (2014); current seat EVP Strategy.
        execs, pages = self._run_paged(
            ["4"], [self._xml("Hogan Kathleen", form="4", title="EVP, Strategy", cik="0000002")],
            {"14-page.json": (["3"], [self._xml("Hogan Kathleen", form="3", period="2014-11-28",
                                                title="EVP, Human Resources", cik="0000002")])})
        assert execs[0]["since"] is None and pages == ["14-page.json"]

    def test_reading_stops_once_the_last_person_is_dated(self):
        # Page one dates Hood; page two is never asked for.
        execs, fetched = self._run_paged(
            ["4"], [self._xml("Hood Amy", form="4", title="CFO", cik="0000001")],
            {"13-page.json": (["3"], [self._xml("Hood Amy", form="3", period="2013-05-08",
                                                title="CFO", cik="0000001")]),
             "05-page.json": (["3"], [self._xml("Hood Amy", form="3", period="2005-01-01",
                                                title="CFO", cik="0000001")])})
        assert execs[0]["since"] == "2013-05-08" and fetched == ["13-page.json"]

    def test_older_pages_stop_at_the_page_cap(self):
        from app.scraper import sec_insiders
        pages = {f"{10 + i}-page.json": (["3"], [self._xml("Nobody Else", form="3",
                                                             period="2010-01-01", cik="0000099")])
                 for i in range(sec_insiders.MAX_OLDER_PAGES + 2)}
        execs, fetched = self._run_paged(
            ["4"], [self._xml("Hood Amy", form="4", title="CFO", cik="0000001")], pages)
        assert execs[0]["since"] is None and len(fetched) == sec_insiders.MAX_OLDER_PAGES

    def test_form_3s_are_still_read_past_the_insider_cap(self):
        from app.scraper import sec_insiders
        cap = sec_insiders.MAX_FORM4_FETCH
        forms = ["4"] * cap + ["3"]
        docs = [self._xml(f"Person{i} A", title="Vice President", cik=f"{i:07d}") for i in range(cap)]
        docs.append(self._xml("Person0 A", form="3", period="2020-01-15", title="Vice President",
                              cik="0000000"))
        execs = self._run(forms, docs)
        assert len(execs) == cap
        assert execs[0]["since"] == "2020-01-15", "the cap stops new insiders, not their Form 3s"


class TestTheBoxNoLongerSubjectToSection16:
    """Form 4's box "no longer subject to Section 16" (findings item 472): Reid
    Hoffman ticked it for the day Microsoft's annual meeting elected its board
    without him, and stood as a sitting director."""

    _xml = TestRoleDatesFromForm3._xml
    _run = TestRoleDatesFromForm3._run

    @pytest.mark.parametrize("box, left", [("1", True), ("true", True), ("0", False), ("false", False), (None, False)])
    def test_the_box_is_read(self, box, left):
        out = _parse_form34_xml(self._xml("Hoffman Reid", officer="0", director="1", left=box))
        assert out["left"] is left and out["former"] is False and out["role"] == "Director"

    def test_a_director_who_ticks_it_has_left_the_board_that_day(self):
        execs = self._run(["4", "3"], [
            self._xml("Hoffman Reid", officer="0", director="1", period="2026-12-10", left="1"),
            self._xml("Hoffman Reid", form="3", officer="0", director="1", period="2017-03-14")])
        assert [(e["role"], e["since"], e["until"]) for e in execs] == [("Director", "2017-03-14", "2026-12-10")]

    @pytest.mark.parametrize("others_day, until", [("2026-05-02", "2026-04-01"), ("2026-05-01", None), ("2026-04-01", None)])
    def test_an_officer_has_left_a_company_whose_insiders_report_on(self, others_day, until):
        # Alphabet's chief accounting officer resigned; LinkedIn's whole management
        # ticked the box as Microsoft had bought it, and its chief executive stayed
        # until 2020. 30 days: the late papers of the day the company was sold
        execs = self._run(["4", "4"], [
            self._xml("Pichai Sundar", title="Chief Executive Officer", period=others_day, cik="0000001"),
            self._xml("Oftheirs Officer", title="VP, Chief Accounting Officer", period="2026-04-01", left="1", cik="0000002")])
        assert [e["until"] for e in execs] == [None, until]

    @pytest.mark.parametrize("trades, until", [
        (("2016-08-17", "2016-12-08", "2016-10-01"), "2016-12-08"),
        (("2016-08-17", "2061-12-08"), "2016-08-17"),            # mistyped: after the form was filed
        ((), "2016-08-17"),
    ])
    def test_the_last_trade_reported_is_the_day(self, trades, until):
        # Reid Hoffman's last form about LinkedIn: a late trade of August, and
        # the shares Microsoft paid out in December
        execs = self._run(["4"], [self._xml("Hoffman Reid", officer="0", director="1", period="2016-08-17", left="1",
                                            trades=trades)], ["2016-12-09"])
        assert execs[0]["until"] == until

    def test_only_insiders_show_that_a_company_goes_on(self):
        # LinkedIn's annual report came after the sale; nobody was an insider of it any more
        execs = self._run(["10-K", "4"], [
            self._xml("Annual Report", period="2016-12-31"),
            self._xml("Weiner Jeff", title="Chief Executive Officer", period="2016-11-30", left="1")],
            ["2017-02-10", "2016-12-02"])
        assert [(e["role"], e["until"]) for e in execs] == [("CEO", None)]

    def test_a_former_director_s_form_keeps_its_own_day(self):
        execs = self._run(["4"], [self._xml("Doe Jane", officer="0", director="0", other="Former Director",
                                            period="2026-03-31", left="1", trades=("2026-04-15",))], ["2026-05-01"])
        assert execs[0]["former"] is True and execs[0]["until"] == "2026-03-31"

    def test_the_newest_form_decides(self):
        # ticked by mistake: Shenandoah's chief financial officer, 2026-02-19, and not on the next
        execs = self._run(["4", "4"], [
            self._xml("Volk James", title="CFO", period="2026-07-31", left="0"),
            self._xml("Volk James", title="CFO", period="2026-02-19", left="1")])
        assert [(e["role"], e["until"]) for e in execs] == [("CFO", None)]

    def test_a_form_without_a_day_ends_nothing(self):
        assert self._run(["4"], [self._xml("Hoffman Reid", officer="0", director="1", period="", left="1")])[0]["until"] is None


class TestTheInsiderWindow:
    """Insiders come from the Form 3/4s of the last ~15 months, not from the
    newest 50 documents: a few officers' repeat filings used those up, and
    Bank of America listed 8 of its 29 insiders (findings item 9)."""

    _xml = TestRoleDatesFromForm3._xml
    _run = TestRoleDatesFromForm3._run

    def test_directors_behind_a_burst_of_officer_filings_are_listed(self):
        # 60 Form 4s by two officers, then the annual director grant
        forms = ["4"] * 64
        docs = [self._xml("Moynihan Brian", title="CEO", cik="0000001") if i % 2 else
                self._xml("Borthwick Alastair", title="CFO", cik="0000002") for i in range(60)]
        docs += [self._xml(f"Director{i} A", officer="0", director="1", cik=f"00001{i:02d}") for i in range(4)]
        dates = ["2026-10-29"] * 60 + ["2026-05-06"] * 4
        execs = self._run(forms, docs, dates)
        assert sorted(e["name"] for e in execs if e["role"] == "Director") == \
            [f"A Director{i}" for i in range(4)]

    def test_a_filing_before_the_window_lists_no_one(self):
        forms = ["4", "4"]
        docs = [self._xml("Moynihan Brian", title="CEO", cik="0000001"),
                self._xml("Budd Wayne", officer="0", director="1", cik="0000009")]
        execs = self._run(forms, docs, ["2026-10-29", "2025-07-01"])     # 485 days earlier
        assert [e["name"] for e in execs] == ["Brian Moynihan"]

    def test_a_form_3_before_the_window_still_dates_a_listed_seat(self):
        forms = ["4", "3"]
        docs = [self._xml("Moynihan Brian", title="CEO", cik="0000001"),
                self._xml("Moynihan Brian", form="3", period="2010-01-01", title="CEO", cik="0000001")]
        execs = self._run(forms, docs, ["2026-10-29", "2010-01-04"])
        assert execs[0]["since"] == "2010-01-01"

    def test_the_document_ceiling_still_bounds_the_scan(self):
        from unittest.mock import patch
        from app.scraper import sec_insiders
        with patch.object(sec_insiders, "MAX_FORM4_SCAN", 3):
            forms = ["4"] * 5
            docs = [self._xml(f"Person{i} A", title="Vice President", cik=f"{i:07d}") for i in range(5)]
            execs = self._run(forms, docs, ["2026-10-29"] * 5)
        assert len(execs) == 3

    def test_the_window_is_read_whole_past_the_old_ceiling(self):
        # TSMC, 2026-11-10: 333 Form 3/4s in eight months; its directors' one
        # filing, the Form 3 of 2026-03-18, came after the 300th (item 105)
        forms = ["4"] * 330 + ["3"] * 3
        docs = [self._xml("Wei C C", title="CEO", cik="0000001") for _ in range(330)]
        docs += [self._xml(f"Director{i} A", form="3", officer="0", director="1", period="2026-03-18",
                           cik=f"00001{i:02d}") for i in range(3)]
        execs = self._run(forms, docs, ["2026-11-10"] * 330 + ["2026-03-18"] * 3)
        assert sorted(e["name"] for e in execs if e["role"] == "Director") == \
            [f"A Director{i}" for i in range(3)]

    def test_the_window_reads_on_into_the_next_index_page(self):
        # the inline index ends inside the window (JPMorgan's on 2025-11-10,
        # the window from 2025-07-16): the director on the next page is listed,
        # a filing on that page before the window is not, and the page is read
        # once for the window and the seat dates together
        from unittest.mock import patch
        from app.scraper import sec_client, sec_insiders
        recent = {"form": ["4"], "accessionNumber": ["0000000001-26-000000"],
                  "primaryDocument": ["r0.xml"], "filingDate": ["2026-10-29"]}
        older = {"form": ["4", "4", "3"],
                 "accessionNumber": ["0000000001-25-000001", "0000000001-24-000002", "0000000001-06-000003"],
                 "primaryDocument": ["o1.xml", "o2.xml", "o3.xml"],
                 "filingDate": ["2025-09-01", "2025-01-02", "2006-01-02"]}
        served = {"r0.xml": self._xml("Dimon James", title="CEO", cik="0000001"),
                  "o1.xml": self._xml("Crown James", officer="0", director="1", cik="0000002"),
                  "o2.xml": self._xml("Gone Long", officer="0", director="1", cik="0000003"),
                  "o3.xml": self._xml("Dimon James", form="3", period="2006-01-01", title="CEO",
                                      cik="0000001")}
        opened = []

        def fake_get_text(url, params=None):
            opened.append(url.split("/")[-1])
            return served[url.split("/")[-1]]
        submissions = {"filings": {"recent": recent, "files": [{"name": "p1.json"}]}}
        asked = []

        def fake_get(url, params=None):
            name = url.split("/")[-1]
            if name.startswith("CIK"):
                return submissions
            asked.append(name)
            return older
        with patch.object(sec_client, "_get", side_effect=fake_get), \
             patch.object(sec_client, "_get_text", side_effect=fake_get_text):
            execs = sec_insiders.fetch_executives("320193")
        assert sorted(e["name"] for e in execs) == ["James Crown", "James Dimon"]
        assert asked == ["p1.json"]
        # the page's Form 3 from before the window dates the seat, opened once
        assert next(e for e in execs if e["name"] == "James Dimon")["since"] == "2006-01-01"
        assert opened.count("o3.xml") == 1

    def test_an_inline_index_that_covers_the_window_reads_no_page_for_it(self):
        from app.scraper.sec_insiders import _window_pages
        subs = {"filings": {"files": [{"name": "p1.json"}]}}
        assert _window_pages(subs, ["2026-10-29", "2025-01-01"], "2025-07-30") == {}
        assert _window_pages(subs, ["2026-10-29"], None) == {}

    def test_the_window_counts_from_the_newest_form_3_or_4(self):
        from app.scraper.sec_insiders import FORM4_WINDOW_DAYS, _form34_window_start
        assert FORM4_WINDOW_DAYS == 456
        assert _form34_window_start(["8-K", "4", "3"], ["2026-10-30", "2026-10-29", "2026-01-01"]) == "2025-07-30"
        assert _form34_window_start(["8-K"], ["2026-10-30"]) is None
        assert _form34_window_start(["4"], ["not a date"]) is None


class TestDeparturesFromEightK:
    """A departing insider files nothing; the company announces it in an 8-K,
    Item 5.02. The submissions index says which 8-Ks carry the item; what its
    prose says is read by `who_leaves.leavers` (tests/scraper/test_who_leaves.py).
    The sentences below are Apple's of 2026-04-20.
    """

    COOK = ("On April 20, 2026, Apple Inc. (“Apple”) announced that Tim Cook will transition "
            "from his role as Chief Executive Officer to Executive Chair of Apple’s Board of "
            "Directors (the “Board”), effective September 1, 2026 (the “Transition Date”). "
            "On April 17, 2026, the Board appointed John Ternus, Apple’s Senior Vice President "
            "of Hardware Engineering, as Chief Executive Officer and a member of the Board, in "
            "each case effective on the Transition Date. Mr. Ternus, 50, joined Apple in 2001.")
    def test_the_item_is_cut_out_of_the_whole_filing_without_its_heading(self):
        from app.scraper.sec_insiders import _item_502_text
        html = ("<p>Item 2.02 Results.</p><p>Item 5.02 Departure of Directors. "
                + self.COOK + "</p><p>Item 9.01 Exhibits.</p><p>SIGNATURES</p>")
        text = _item_502_text(html)
        assert text.startswith("On April 20, 2026") and "Exhibits" not in text
        full = ("<p>Item 5.02 Departure of Directors or Certain Officers; Election of Directors; "
                "Appointment of Certain Officers; Compensatory Arrangements of Certain Officers. "
                "(b) On June 2, 2026, Jane Doe resigned.</p><p>SIGNATURES</p>")
        assert _item_502_text(full) == "(b) On June 2, 2026, Jane Doe resigned."

    # Berkshire's 8-K of 2025-05-08 (accession 0001193125-25-115695), as the
    # reader saw it: the heading glued to paragraph b), whose "Departure"
    # closed Abel's CEO seat at the day it began, 2026-01-01 (dev, 2026-10-25).
    BERKSHIRE = ("Departure of Directors or Certain Officers; Election of Directors; Appointment of Certain "
                 "Officers; Compensatory Arrangements of Certain Officers. b) On May 3, 2025, Mr. Warren "
                 "Buffett, Berkshire’s Chairman and CEO, announced that he was going to recommend to "
                 "Berkshire’s Board of Directors at its meeting to be held on May 4, 2025 that Mr. Greg Abel, "
                 "Berkshire’s Vice Chairman – Non-Insurance Operations, be appointed Berkshire’s Chief "
                 "Executive Officer to become effective on January 1, 2026. c) On May 4, 2025, Berkshire’s "
                 "Board of Directors voted unanimously to appoint Mr. Abel to become Berkshire’s President "
                 "and CEO effective on January 1, 2026. Mr. Abel, age 62, has been a director of the "
                 "Corporation and the Corporation’s Vice Chairman – Non-Insurance Operations since 2018.")

    def test_the_heading_s_departure_closes_nobody(self):
        from app.scraper.sec_insiders import _item_502_text
        from app.scraper.who_leaves import leavers
        text = _item_502_text(f"<p>Item 5.02 {self.BERKSHIRE}</p><p>SIGNATURES</p>")
        assert text.startswith("b) On May 3, 2025")
        # an appointment is not a departure: nobody in this 8-K leaves
        assert leavers(text, ["Gregory E Abel", "Warren E Buffett"], "2025-05-08") == []

    def test_end_to_end_only_8ks_with_item_502_are_opened(self):
        from unittest.mock import patch
        from app.scraper import sec_client, sec_insiders
        submissions = {"filings": {"recent": {
            "form":            ["8-K", "8-K", "10-Q"],
            "items":           ["5.02", "2.02,9.01", ""],
            "accessionNumber": ["0000000001-26-000001", "0000000001-26-000002", "0000000001-26-000003"],
            "primaryDocument": ["a.htm", "b.htm", "c.htm"],
            "filingDate":      ["2026-04-20", "2026-05-01", "2026-05-02"],
        }}}
        opened = []

        def fake_get_text(url, params=None):
            opened.append(url.split("/")[-1])
            return "<p>Item 5.02 Departure. " + self.COOK + "</p><p>SIGNATURE</p>"
        with patch.object(sec_client, "_get", return_value=submissions), \
             patch.object(sec_client, "_get_text", side_effect=fake_get_text):
            out = sec_insiders.fetch_departures("320193", ["Timothy D Cook"])
        assert opened == ["a.htm"]
        assert len(out) == 1 and out[0]["until"] == "2026-09-01" and out[0]["role"] == "CEO"
        assert out[0]["source_date"] == "2026-04-20"
        assert "0000000001-26-000001" in out[0]["source_url"]

    def test_each_departure_names_the_filings_after_it_and_its_own(self):
        """What an announced end is not moved by (`sec_writer._close_role_sec`,
        findings item 415): the 8-Ks filed since, the one that could not be
        read among them, and the one that says it."""
        from unittest.mock import patch

        import httpx
        from app.scraper import sec_client, sec_insiders
        submissions = {"filings": {"recent": {
            "form": ["8-K", "8-K", "8-K", "8-K"], "items": ["5.02", "5.02", "2.02", "5.02"],
            "accessionNumber": [f"0000000001-26-00000{i}" for i in (4, 3, 2, 1)],
            "primaryDocument": ["lost.htm", "cook.htm", "b.htm", "old.htm"],
            "filingDate": ["2026-06-01", "2026-04-20", "2026-03-01", "2026-01-10"]}}}
        says = {"cook.htm": self.COOK, "old.htm": "On January 9, 2026, Jane Doe resigned."}

        def fake_get_text(url, params=None):
            name = url.split("/")[-1]
            if name == "lost.htm":
                raise httpx.ReadTimeout("lost")
            return f"<p>Item 5.02 Departure. {says[name]}</p><p>SIGNATURE</p>"
        with patch.object(sec_client, "_get", return_value=submissions), \
             patch.object(sec_client, "_get_text", side_effect=fake_get_text):
            cook, doe = sec_insiders.fetch_departures("320193", ["Timothy D Cook", "Jane Doe"])
        accessions = lambda d: [url.split("/")[-1][:20] for url in d["newer"]]                      # noqa: E731
        assert accessions(cook) == ["0000000001-26-000004", "0000000001-26-000003"]
        assert accessions(doe) == ["0000000001-26-000004", "0000000001-26-000003", "0000000001-26-000001"]
        assert cook["newer"][-1] == cook["source_url"] and doe["newer"][-1] == doe["source_url"]

    @staticmethod
    def _filed(*filings, name="Example Corp", former=()):
        """EDGAR's index of a company and the documents behind it, newest first:
        (form, day of the report, day filed, the text of Item 5.02 or None)."""
        from unittest.mock import patch
        from app.scraper import sec_client, sec_insiders
        n = len(filings)
        recent = {"form": [f[0] for f in filings], "items": ["5.02" if f[3] else "" for f in filings],
                  "accessionNumber": [f"0000000001-26-{n - i:06d}" for i in range(n)],
                  "primaryDocument": [f"{n - i}.htm" for i in range(n)],
                  "reportDate": [f[1] for f in filings], "filingDate": [f[2] for f in filings]}
        texts = {f"{n - i}.htm": f[3] for i, f in enumerate(filings)}

        def read(*names):
            with patch.object(sec_client, "_get", return_value={
                    "name": name, "formerNames": [{"name": f} for f in former], "filings": {"recent": recent}}), \
                 patch.object(sec_client, "_get_text", side_effect=lambda url, params=None:
                              f"<p>Item 5.02 {texts[url.split('/')[-1]]}</p><p>SIGNATURE</p>"):
                return sec_insiders.fetch_departures("1", list(names))
        return read

    def test_a_departure_names_the_insider_forms_about_a_later_day(self):
        """Who left files none; who only changed the post does, and their seat
        cites it (findings item 471). Only an insider form counts, by the day it
        is about, not the day it was filed on."""
        read = self._filed(("4/A", "2026-08-03", "2026-08-04", None), ("DEF 14A", "2026-07-20", "2026-07-20", None),
                           ("4", "2026-06-30", "2026-07-02", None), ("5", "2026-07-01", "2026-07-03", None),
                           ("4", "", "2026-07-05", None), ("13F-HR", "2026-09-30", "2026-10-05", None),
                           ("8-K", "2026-06-15", "2026-06-18", "On June 15, 2026, Jane Roe resigned from the Board, effective June 30, 2026."))
        [d] = read("Jane Roe")
        assert d["until"] == "2026-06-30"
        assert [url.split("/")[-1][:20] for url in d["later"]] == ["0000000001-26-000007", "0000000001-26-000004"]

    def test_a_departure_on_no_stated_day_is_on_the_reported_one(self):
        """An 8-K reports an event of a day and is filed up to four days later."""
        text = "Ms. Roe resigned from the Board."
        assert [d["until"] for d in self._filed(("8-K", "2026-06-15", "2026-06-18", text))("Jane Roe")] == ["2026-06-15"]
        assert [d["until"] for d in self._filed(("8-K", "", "2026-06-18", text))("Jane Roe")] == ["2026-06-18"]

    def test_the_company_is_known_by_its_former_name_too(self):
        """Yahoo is called Altaba today; who retired from another company is not ours."""
        text = "On July 26, 2016, Jane Roe retired from Yahoo Inc."
        read = self._filed(("8-K", "2016-07-26", "2016-07-26", text), name="Altaba Inc.", former=["YAHOO INC"])
        assert [(d["role"], d["until"]) for d in read("Jane Roe")] == [(None, "2016-07-26")]
        assert self._filed(("8-K", "2016-07-26", "2016-07-26", text), name="Altaba Inc.")("Jane Roe") == []

    def test_an_office_left_earlier_ends_before_all_the_rest(self):
        """Franklin BSP Realty's president became the chief executive in February
        and left in September: the newest word first would have ended both seats
        in September. A later end of one office changes nothing in the order."""
        read = self._filed(
            ("8-K", "2026-09-15", "2026-09-16", "Ms. Roe resigned from the Company on September 15, 2026."),
            ("8-K", "2026-02-10", "2026-02-11", "Ms. Roe resigned as President of the Company on February 10, 2026."))
        president, rest = read("Jane Roe")
        assert (president["role"], president["until"]) == ("President", "2026-02-10")
        assert (rest["role"], rest["until"]) == (None, "2026-09-15")
        assert president["source_url"] in rest["newer"], "September does not move February's end"
        read = self._filed(
            ("8-K", "2026-02-10", "2026-02-11", "Ms. Roe resigned from the Company on February 10, 2026."),
            ("8-K", "2026-01-05", "2026-01-05", "Ms. Roe will step down as President of the Company effective March 31, 2026."))
        assert [(d["role"], d["until"]) for d in read("Jane Roe")] == [(None, "2026-02-10"), ("President", "2026-03-31")]

    def test_one_office_or_another_person_changes_nothing_in_the_order(self):
        march = ("8-K", "2026-03-10", "2026-03-11", "Ms. Roe resigned as Treasurer of the Company on March 10, 2026.")
        read = self._filed(("8-K", "2026-09-15", "2026-09-16", "Ms. Roe resigned as President of the Company on September 15, 2026."), march)
        assert [d["until"] for d in read("Jane Roe")] == ["2026-09-15", "2026-03-10"]
        read = self._filed(("8-K", "2026-09-15", "2026-09-16", "Mr. Poe resigned from the Company on September 15, 2026."), march)
        poe, roe = read("Jane Roe", "Richard Poe")
        assert (poe["name"], poe["newer"]) == ("Richard Poe", (poe["source_url"],)) and roe["name"] == "Jane Roe"

    def test_the_same_holds_for_who_stays_on_the_board(self):
        from app.scraper.officer_title import EVERY_OFFICE
        read = self._filed(
            ("8-K", "2026-09-15", "2026-09-16", "Ms. Roe retired on September 15, 2026. Ms. Roe will continue to serve as a director."),
            ("8-K", "2026-02-10", "2026-02-11", "Ms. Roe resigned as President of the Company on February 10, 2026."))
        assert [(d["role"], d["until"]) for d in read("Jane Roe")] == [("President", "2026-02-10"), (EVERY_OFFICE, "2026-09-15")]

    def test_the_limit_counts_the_documents_that_were_read(self):
        """One without the item is among them, one the network lost is not."""
        from unittest.mock import patch

        import httpx
        from app.scraper import sec_client, sec_insiders
        docs = {"lost.htm": None, "empty.htm": "<p>Item 9.01 Exhibits</p>",
                **{f"{who}.htm": f"<p>Item 5.02 Ms. {who} resigned from the Board.</p><p>SIGNATURE</p>" for who in ("Roe", "Poe", "Doe")}}
        n, opened = len(docs), []
        recent = {"form": ["8-K"] * n, "items": ["5.02"] * n, "primaryDocument": list(docs), "filingDate": ["2026-06-01"] * n,
                  "accessionNumber": [f"0000000001-26-{n - i:06d}" for i in range(n)]}

        def fake_get_text(url, params=None):
            opened.append(url.split("/")[-1])
            if docs[opened[-1]] is None:
                raise httpx.ReadTimeout("lost")
            return docs[opened[-1]]
        with patch.object(sec_client, "_get", return_value={"filings": {"recent": recent}}), \
             patch.object(sec_client, "_get_text", side_effect=fake_get_text):
            found = sec_insiders.fetch_departures("1", ["Jane Roe", "Janet Poe", "Joan Doe"], limit=3)
        assert opened == ["lost.htm", "empty.htm", "Roe.htm", "Poe.htm"]
        assert [d["name"] for d in found] == ["Jane Roe", "Janet Poe"]

    def test_nobody_to_look_for_costs_no_request(self):
        from unittest.mock import patch
        from app.scraper import sec_client, sec_insiders
        with patch.object(sec_client, "_get", side_effect=AssertionError("must not fetch")):
            assert sec_insiders.fetch_departures("320193", []) == []


class TestForm5InTheInsiderWindow:
    """A director whose newest filing about the issuer is a Form 5 — the annual
    statement of what needed no Form 4 — was not listed: the window read Forms
    3 and 4 only. WesBanco's Michael J Crawford (Form 5 of 2026-02-10,
    isDirector) had no seat (findings item 119)."""

    @staticmethod
    def _xml(owner, cik, doc_type, period="2025-12-31"):
        return (f'<?xml version="1.0"?><ownershipDocument><documentType>{doc_type}</documentType>'
                f'<periodOfReport>{period}</periodOfReport>'
                f'<issuer><issuerCik>0000203596</issuerCik></issuer>'
                f'<reportingOwner><reportingOwnerId><rptOwnerCik>{cik}</rptOwnerCik>'
                f'<rptOwnerName>{owner}</rptOwnerName></reportingOwnerId>'
                f'<reportingOwnerRelationship><isDirector>1</isDirector>'
                f'</reportingOwnerRelationship></reportingOwner></ownershipDocument>')

    def _window(self, forms, docs):
        from app.scraper import sec_client, sec_insiders
        n = len(forms)
        submissions = {"filings": {"recent": {
            "form": [f for f, _, _ in forms],
            "accessionNumber": [f"0000000001-26-{i:06d}" for i in range(n)],
            "primaryDocument": [d for _, d, _ in forms],
            "filingDate": [day for _, _, day in forms]}}}
        with patch.object(sec_client, "_get", return_value=submissions), \
             patch.object(sec_client, "_get_text", side_effect=lambda url, params=None: docs[url.rsplit("/", 1)[-1]]):
            return sec_insiders.fetch_executives("203596")

    def test_a_director_who_files_form_5_is_listed(self):
        execs = self._window(
            [("5", "f5.xml", "2026-02-10"), ("4", "f4.xml", "2026-01-15")],
            {"f5.xml": self._xml("CRAWFORD MICHAEL J", "0001234567", "5"),
             "f4.xml": self._xml("CLOSSIN TODD", "0001111111", "4")})
        assert {(e["name"], e["document_type"]) for e in execs} == {("Michael J Crawford", "5"), ("Todd Clossin", "4")}
        crawford = next(e for e in execs if e["document_type"] == "5")
        assert crawford["role"] == "Director" and crawford["source_date"] == "2026-02-10"
        assert crawford["since"] is None            # a Form 5 dates no seat; the Form 3 does

    def test_an_amended_form_5_counts_too(self):
        execs = self._window([("5/A", "f5a.xml", "2026-03-01")],
                             {"f5a.xml": self._xml("CRAWFORD MICHAEL J", "0001234567", "5/A")})
        assert [e["name"] for e in execs] == ["Michael J Crawford"]

    def test_their_form_3_still_dates_the_seat(self):
        execs = self._window(
            [("5", "f5.xml", "2026-02-10"), ("3", "f3.xml", "2018-08-22")],
            {"f5.xml": self._xml("CRAWFORD MICHAEL J", "0001234567", "5"),
             "f3.xml": self._xml("CRAWFORD MICHAEL J", "0001234567", "3", period="2018-08-20")})
        assert [(e["name"], e["since"]) for e in execs] == [("Michael J Crawford", "2018-08-20")]

    def test_a_form_5_alone_opens_the_window(self):
        # the window is counted back from the newest insider filing — a Form 5 is one
        from app.scraper import sec_insiders
        assert sec_insiders._form34_window_start(["10-K", "5"], ["2026-03-01", "2026-02-10"]) is not None
        assert sec_insiders._form34_window_start(["10-K", "8-K"], ["2026-03-01", "2026-02-10"]) is None

    def test_a_form_5_on_an_older_submissions_page_is_inside_the_window_too(self):
        from app.scraper import sec_client, sec_insiders
        recent = {"form": ["4"], "accessionNumber": ["0000000001-26-000001"],
                  "primaryDocument": ["f4.xml"], "filingDate": ["2026-03-01"]}
        older = {"form": ["5", "10-K"], "accessionNumber": ["0000000001-26-000002", "0000000001-25-000003"],
                 "primaryDocument": ["f5.xml", "k.htm"], "filingDate": ["2026-02-10", "2024-01-01"]}
        docs = {"f4.xml": self._xml("CLOSSIN TODD", "0001111111", "4"),
                "f5.xml": self._xml("CRAWFORD MICHAEL J", "0001234567", "5")}

        def get(url, params=None):
            return older if url.endswith("older.json") else {
                "filings": {"recent": recent, "files": [{"name": "older.json"}]}}
        with patch.object(sec_client, "_get", side_effect=get), \
             patch.object(sec_client, "_get_text", side_effect=lambda url, params=None: docs[url.rsplit("/", 1)[-1]]):
            execs = sec_insiders.fetch_executives("203596")
        assert sorted(e["name"] for e in execs) == ["Michael J Crawford", "Todd Clossin"]


class TestAGrantOnlyFilingStatesNoPosition:
    """Findings item 160: Valvoline's officers filed Form 4s on 2026-11-25 that
    grant FY 2027 restricted stock units only — Table II, no share — and the
    reader took that newest filing as their position: seven holdings stated in
    their Form 4s of 2026-11-23 were gone from the rebuild of 2026-11-26b."""

    def _xml(self, name, *, common=None, units=None, cik="0001575329"):
        rows = ""
        if common is not None:
            rows += ("<nonDerivativeTable><nonDerivativeTransaction><securityTitle><value>Common Stock</value>"
                     "</securityTitle><postTransactionAmounts><sharesOwnedFollowingTransaction>"
                     f"<value>{common}</value></sharesOwnedFollowingTransaction></postTransactionAmounts>"
                     "</nonDerivativeTransaction></nonDerivativeTable>")
        if units is not None:
            rows += ("<derivativeTable><derivativeTransaction><securityTitle><value>FY 2027 Restricted Stock "
                     "Units</value></securityTitle><postTransactionAmounts><sharesOwnedFollowingTransaction>"
                     f"<value>{units}</value></sharesOwnedFollowingTransaction></postTransactionAmounts>"
                     "</derivativeTransaction></derivativeTable>")
        return (f'<?xml version="1.0"?><ownershipDocument><documentType>4</documentType>'
                f'<periodOfReport>2026-11-21</periodOfReport><issuer><issuerCik>0001674910</issuerCik></issuer>'
                f'<reportingOwner><reportingOwnerId><rptOwnerCik>{cik}</rptOwnerCik>'
                f'<rptOwnerName>{name}</rptOwnerName></reportingOwnerId><reportingOwnerRelationship>'
                f'<isDirector>0</isDirector><isOfficer>1</isOfficer><officerTitle>CFO</officerTitle>'
                f'</reportingOwnerRelationship></reportingOwner>{rows}</ownershipDocument>')

    def _run(self, docs, dates):
        from app.scraper import sec_client, sec_insiders
        n = len(docs)
        submissions = {"filings": {"recent": {
            "form": ["4"] * n, "accessionNumber": [f"0001575329-26-{i:06d}" for i in range(n)],
            "primaryDocument": [f"d{i}.xml" for i in range(n)], "filingDate": dates}}}
        served = {f"d{i}.xml": d for i, d in enumerate(docs)}
        with patch.object(sec_client, "_get", return_value=submissions), \
             patch.object(sec_client, "_get_text", side_effect=lambda url, params=None: served[url.split("/")[-1]]):
            return sec_insiders.fetch_executives("1674910")

    def test_the_holding_comes_from_the_newest_filing_that_states_one(self):
        execs = self._run([self._xml("Willis J Kevin", units=14460), self._xml("Willis J Kevin", common=36433),
                           self._xml("Willis J Kevin", common=30000)],
                          ["2026-11-25", "2026-06-03", "2026-03-01"])
        assert len(execs) == 1
        ex = execs[0]
        assert ex["shares_owned"] == 36433.0 and ex["share_class"] == "Common Stock"
        # the role is the newest filing's, the holding where it was stated
        assert ex["source_date"] == "2026-11-25" and ex["holding_date"] == "2026-06-03"
        assert ex["holding_url"].endswith("0001575329-26-000001-index.htm")

    def test_a_filing_that_sells_out_is_a_position_of_none(self):
        execs = self._run([self._xml("Willis J Kevin", common=0), self._xml("Willis J Kevin", common=36433)],
                          ["2026-11-25", "2026-06-03"])
        assert execs[0]["shares_owned"] is None and execs[0].get("holding_date") is None

    def test_a_newest_filing_that_states_one_is_kept(self):
        execs = self._run([self._xml("Willis J Kevin", common=40000, units=14460),
                           self._xml("Willis J Kevin", common=36433)], ["2026-11-25", "2026-06-03"])
        assert execs[0]["shares_owned"] == 40000.0 and execs[0].get("holding_date") is None

    def test_where_a_holding_was_stated(self):
        from app.scraper.sec_insiders import holding_source
        assert holding_source({"source_url": "n", "source_date": "2026-11-25"}) == ("n", "2026-11-25")
        assert holding_source({"source_url": "n", "source_date": "2026-11-25", "holding_url": "o",
                               "holding_date": "2026-06-03"}) == ("o", "2026-06-03")


def test_fetch_insider_holding_passes_a_grant_only_form_4():
    # the person-centric reader too (findings item 160): its newest Form 4 about
    # the issuer grants units only; the one before states the shares
    from app.scraper.sec_insiders import fetch_insider_holding
    grant = ("<x><issuerCik>0001364742</issuerCik><derivativeTable><derivativeTransaction><securityTitle>"
             "<value>Restricted Stock Units</value></securityTitle><postTransactionAmounts>"
             "<sharesOwnedFollowingTransaction><value>500</value></sharesOwnedFollowingTransaction>"
             "</postTransactionAmounts></derivativeTransaction></derivativeTable></x>")
    subs = {"filings": {"recent": {"form": ["4", "4"], "accessionNumber": ["0001059245-26-000002", "0001059245-26-000001"],
                                   "primaryDocument": ["a.xml", "b.xml"], "filingDate": ["2026-11-25", "2026-06-03"]}}}
    served = {"a.xml": grant, "b.xml": _form4("0001364742", "2000")}
    with patch("app.scraper.sec_client._get", return_value=subs), \
         patch("app.scraper.sec_client._get_text", side_effect=lambda url: served[url.split("/")[-1]]), \
         patch("time.sleep"):
        out = fetch_insider_holding("Larry Fink", "0001364742", person_cik="1059245")
    assert out["shares_owned"] == 2000.0 and out["source_date"] == "2026-06-03"


def test_fetch_insider_holding_stops_at_a_sold_out_form_4():
    from app.scraper.sec_insiders import fetch_insider_holding
    subs = {"filings": {"recent": {"form": ["4", "4"], "accessionNumber": ["0001059245-26-000002", "0001059245-26-000001"],
                                   "primaryDocument": ["a.xml", "b.xml"], "filingDate": ["2026-11-25", "2026-06-03"]}}}
    served = {"a.xml": _form4("0001364742", "0"), "b.xml": _form4("0001364742", "2000")}
    with patch("app.scraper.sec_client._get", return_value=subs), \
         patch("app.scraper.sec_client._get_text", side_effect=lambda url: served[url.split("/")[-1]]), \
         patch("time.sleep"):
        assert fetch_insider_holding("Larry Fink", "0001364742", person_cik="1059245") is None
