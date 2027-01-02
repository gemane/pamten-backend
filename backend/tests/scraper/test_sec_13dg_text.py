"""Reading a 13D/G cover page and text (app/scraper/sec_13dg_text.py): the issuer check, the
stake arithmetic, joint filings, type codes, the date of event, the final report.

Part of test_sec_edgar.py until 2026-11-25, when sec_edgar.py was split into modules."""

import pytest

from app.scraper import sec_13dg_text
from app.scraper.sec_lookup import _ticker_normalize
from tests.scraper.sec_statement_fakes import _fixture, _serve
# the module, not the classes: a test class imported by name would be collected here a second time
from tests.scraper import test_sec_13dg


class TestIssuerVerification:
    """The wrong-subject bug: EDGAR's index metadata can name the wrong company.

    Embraer's agent filed the Eve Holding 13D/A with EMBRAER S.A. as SUBJECT
    COMPANY, so the index page, the SGML header and the accession prefix all
    agreed on the wrong company — and the graph gained "Embraer Aircraft
    Holding owns 83% of Embraer" (the real statement: 83% of Eve Holding).
    The cover page of the document is the only field that told the truth, so
    that is what gets verified now, for every filing an edge would come from.

    Cover snippets below are from the real filings.
    """

    EVE_COVER = ("SCHEDULE 13D Under the Securities Exchange Act of 1934 "
                 "(Amendment No. 2)* Eve Holding, Inc. (Name of Issuer) "
                 "Common Stock (Title of Class of Securities)")
    ABI_COVER = ("SCHEDULE 13D/A Anheuser-Busch InBev SA/NV (Name of Issuer) "
                 "Ordinary Shares (Title of Class of Securities)")
    TXT_COVER = ("SCHEDULE 13G EMBRAER S.A. ------------------------------ "
                 "(Name of Issuer)")

    def test_extracts_the_issuer_from_the_cover(self):
        from app.scraper.sec_13dg_text import _parse_issuer_from_text
        assert _parse_issuer_from_text(self.EVE_COVER) == "Eve Holding, Inc"

    def test_boilerplate_before_the_name_is_trimmed(self):
        # The capture reaches back into "…Act of 1934 (Amendment No. 2)*"; only
        # the company name may survive.
        from app.scraper.sec_13dg_text import _parse_issuer_from_text
        got = _parse_issuer_from_text(self.EVE_COVER)
        assert "1934" not in got and "Amendment" not in got

    def test_text_format_underline_rules_are_trimmed(self):
        from app.scraper.sec_13dg_text import _parse_issuer_from_text
        assert _parse_issuer_from_text(self.TXT_COVER) == "EMBRAER S.A"

    def test_a_coverless_document_yields_none(self):
        from app.scraper.sec_13dg_text import _parse_issuer_from_text
        assert _parse_issuer_from_text("no cover page here at all") is None

    def test_the_wrong_issuer_is_a_mismatch(self):
        # The bug, distilled: a filing about Eve Holding must not survive a
        # scrape of Embraer.
        from app.scraper.sec_13dg_text import _issuer_matches, _parse_issuer_from_text
        issuer = _parse_issuer_from_text(self.EVE_COVER)
        assert _issuer_matches("Embraer", issuer) is False

    def test_legal_form_variants_agree(self):
        from app.scraper.sec_13dg_text import _issuer_matches
        assert _issuer_matches("Embraer", "EMBRAER S.A")
        assert _issuer_matches("Anheuser-Busch InBev", "Anheuser-Busch InBev SA/NV")
        assert _issuer_matches("Alphabet", "Alphabet Inc.")

    def test_diacritics_do_not_reject_a_real_owner(self):
        # "Nestlé" must tokenize to "nestle", not split on the é into a stump —
        # otherwise every legitimate filing about an accented-name company is
        # silently thrown away. This is a loss-of-owners bug, the exact harm
        # the verification must never cause.
        from app.scraper.sec_13dg_text import _issuer_matches
        assert _issuer_matches("Nestlé", "Nestle S.A.") is True
        assert _issuer_matches("Nestle", "Nestlé S.A.") is True

    def test_a_renamed_company_keeps_its_old_filings(self):
        # EDGAR keeps the CIK through a rename; covers from before it carry the
        # old name. The caller passes current + former names, and agreement with
        # ANY of them keeps the filing.
        from app.scraper.sec_13dg_text import _issuer_matches
        assert _issuer_matches(["Meta Platforms", "Facebook Inc"],
                               "Facebook, Inc.") is True
        assert _issuer_matches(["Meta Platforms", "Facebook Inc"],
                               "Eve Holding, Inc") is False

    def test_former_names_are_consulted_in_the_scan(self):
        # End to end: a filing whose cover names the OLD name survives a scrape
        # under the new one, because fetch_former_names is folded in.
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer

        atom = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry><category term="SC 13G"/><content type="text/xml">
            <filing-href>https://x.test/old-index.htm</filing-href>
            <filing-date>2021-02-01</filing-date>
            <accession-number>0001104659-21-000001</accession-number>
            <file-number>005-00001</file-number>
          </content></entry>
        </feed>"""
        old_index = ('<span class="companyName">Vanguard Group Inc (Filed by)'
                     '</span> <a href="x">CIK=0000102909</a>'
                     '<table><tr><td><a href="/Archives/edgar/data/1/old.htm">doc</a>'
                     '</td><td>SC 13G</td></tr></table>')
        old_doc = ("SCHEDULE 13G Facebook, Inc. (Name of Issuer) "
                   "PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW 11: 7.0% ")
        pages = {
            None: atom,
            "https://x.test/old-index.htm": old_index,
            "https://www.sec.gov/Archives/edgar/data/1/old.htm": old_doc,
        }
        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, pages)), \
             patch.object(sec_filer, "fetch_former_names",
                          return_value=["Facebook Inc"]) as former:
            results = sec_13dg.fetch_ownership_filings("Meta Platforms", "1326801")

        former.assert_called_once_with("1326801")
        assert [r["investor_name"] for r in results] == ["Vanguard Group Inc"]
        assert results[0]["stake_percent"] == 7.0
        # a legacy cover page: the numbers came out of the form's numbered
        # rows in its text — the SEC's labels, the filer's figure
        assert results[0]["read_from"] == "form"

    @pytest.mark.parametrize("cover, kept", [
        # FPR Partners' way, and the fund Segall Bryant & Hamill filed under BlackRock's number (findings item 488)
        (f"BlackRock, Inc. {'-' * 80} (Name of Issuer) Common Stock {'-' * 80} (Title of Class of Securities)", ["Common Stock"]),
        ("Name of Issuer: IShares Core Dividend ETF Title of Class of Securities: Common Stock", []),
        ("BlackRock High Yield ETF (Name of Issuer) Common Stock (Title of Class of Securities)", ["BlackRock High Yield ETF"]),
    ])
    def test_the_scan_goes_by_the_whole_name(self, cover, kept):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        atom = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry><category term="SC 13G"/><content type="text/xml">
            <filing-href>https://x.test/a-index.htm</filing-href>
            <filing-date>2024-02-01</filing-date>
            <accession-number>0001104659-24-000001</accession-number>
            <file-number>005-00001</file-number>
          </content></entry>
        </feed>"""
        index = ('<span class="companyName">Doe Capital LP (Filed by)</span> <a href="x">CIK=0000102909</a>'
                 '<table><tr><td><a href="/Archives/edgar/data/1/a.htm">doc</a></td><td>SC 13G</td></tr></table>')
        pages = {"https://x.test/a-index.htm": index, "https://www.sec.gov/Archives/edgar/data/1/a.htm":
                 f"SCHEDULE 13G {cover} PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW 11: 7.8% "}
        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            got = sec_13dg.fetch_ownership_filings("BlackRock, Inc.", "2012383")
        assert [r["share_class"] for r in got] == kept

    def test_no_issuer_is_not_a_mismatch(self):
        # Old text filings may not parse. A positive mismatch is the only safe
        # ground to throw a filing away.
        from app.scraper.sec_13dg_text import _issuer_matches
        assert _issuer_matches("Embraer", None) is True

    def test_pure_legal_noise_never_decides(self):
        # A name that normalizes to nothing ("The Company Inc") must not veto —
        # there is no identity in it to disagree with. Both directions: as the
        # filing's issuer, and as the scraped company's own name.
        from app.scraper.sec_13dg_text import _issuer_matches
        assert _issuer_matches("Embraer", "The Company Inc.") is True
        assert _issuer_matches("The Group Inc", "Eve Holding, Inc") is True
        assert _issuer_matches(["The Group Inc", "Holdings Co"], "Eve Holding, Inc") is True

    #: Findings item 488: pieces of real covers. The hundred characters before the label held the line drawn
    #: between the two as well, and what was left of the name was another company's.
    @pytest.mark.parametrize("cover, name", [
        # FPR Partners on CommScope, eighty dashes; Citadel's "_ ) *"
        (f"SCHEDULE 13G Under the Securities Exchange Act of 1934 (Amendment No. 3)* CommScope Holding Company, Inc. "
         f"{'-' * 80} (Name of Issuer) Common Stock {'-' * 80} (Title of Class of Securities)", "CommScope Holding Company, Inc"),
        ("SCHEDULE 13G Under the Securities Exchange Act of 1934 (Amendment No. _ ) * Hertz Global Holdings, Inc. (Name of Issuer) "
         "Common Stock (Title of Class of Securities)", "Hertz Global Holdings, Inc"),
        # with what the form prints above it: the rules, the box of the OMB, the mark of a footnote
        ("INFORMATION TO BE INCLUDED IN STATEMENTS FILED PURSUANT TO 13d-1(a) AND AMENDMENTS THERETO FILED PURSUANT TO 13d-2(a) "
         "Compass Minerals International, Inc. (Name of Issuer) Common Stock (Title of Class of Securities)",
         "Compass Minerals International, Inc"),
        ("AMENDMENTS THERETO FILED PURSUANT TO RULE 13d-2(b) (Amendment No. )1 Becton, Dickinson and Company (Name of Issuer)",
         "Becton, Dickinson and Company"),
        ("(Amendment No. 4) INFORMATION TO BE INCLUDED IN STATEMENTS FILED PURSUANT TO RULES 13d-1(b), (c) AND (d) AND AMENDMENTS "
         "THERETO FILED PURSUANT TO RULE 13d-2(b) General Communication, Inc. (Name of Issuer)", "General Communication, Inc"),
        ("(Amendment No. 5 )(1) Hotjobs.com, Ltd. ------------- (Name of Issuer)", "Hotjobs.com, Ltd"),
        ("(Amendment No. 1 )/1/ DAVITA INC. (Name of Issuer)", "DAVITA INC"),
        ("Under the Securities Exchange Act of l934 (Amendment No. 1 - Exit Filing)* OVERSTOCK.COM, INC. (Name of Issuer)",
         "OVERSTOCK.COM, INC"),
        ("(Amendment No. 1)* 3D Systems Corp (Name of Issuer)", "3D Systems Corp"),        # a digit of its own
        # with brackets of its own
        ("(Amendment No. 2)* Gores Metropoulos Inc. (GMHI) (Name of Issuer) Class A (Title of Class of Securities)",
         "Gores Metropoulos Inc. (GMHI)"),
        # behind its label
        ("Under the Securities Exchange Act of 1934 (Name of Issuer): Yelp Inc. (Title of Class of Securities): Common Stock "
         "(CUSIP Number): 985817105", "Yelp Inc"),
        ("SCHEDULE 13G Amendment No. 10 (Name of Issuer) BIO-RAD LABORATORIES INC CL A (Title of Class of Securities) "
         "Common Stock (CUSIP Number) 090572207", "BIO-RAD LABORATORIES INC CL A"),
        ("Name of issuer: Bluebird Bio Inc Title of Class of Securities: Common Stock CUSIP Number: 09609G100", "Bluebird Bio Inc"),
        # nothing but the form's words, or nothing: no name
        ("SCHEDULE 13G Amendment No. 7 (Name of Issuer) (Title of Class of Securities)", None),
        ("(Amendment No. 1)* 10 (Name of Issuer)", None),
    ])
    def test_the_name_is_read_whole(self, cover, name):
        assert sec_13dg_text._parse_issuer_from_text(cover) == name

    @pytest.mark.parametrize("text, name", [
        ("Item 1(a) - Name of Issuer: Samsara Inc. Item 1(b) - Address of Issuer's Principal Executive Offices: 1 De Haro Street", "Samsara Inc"),
        ("Item 1. (a) Name of Issuer: Hertz Global Holdings, Inc. (b) Address of Issuer's Principal Executive Offices:", "Hertz Global Holdings, Inc"),
        ("ITEM 1 (A). NAME OF ISSUER ------------ OMNICOM GROUP, INC. ITEM 1 (B). ADDRESS OF ISSUER'S PRINCIPAL", "OMNICOM GROUP, INC"),
        (f"Item 1(a) Name of Issuer: {'-' * 71} BLUEBIRD BIO INC {'-' * 71} Item 1(b) Address of Issuer's Principal", "BLUEBIRD BIO INC"),
        ("Item 1(a) Name of Issuer: Item 1(b) Address of Issuer's Principal Executive Offices:", None),
        ("Item 1(a) Name of Issuer: Reference is made to page 1 of this Schedule 13G Item 1(b) Address of Issuer's", None),
        ("Item 2(a) Name of Person Filing: Doe Capital LP Item 2(b) Address of Principal Business Office", None),
    ])
    def test_item_1_states_it_again(self, text, name):
        assert sec_13dg_text._issuer_in_item_1(text) == name

    def test_it_takes_both_to_say_another(self):
        cover, item = "{} (Name of Issuer) Common Stock (Title of Class of Securities) ", "Item 1(a) Name of Issuer: {} Item 1(b) Address of Issuer's"
        other = sec_13dg_text.another_issuer
        assert other(cover.format("Samasara Inc.") + item.format("Samsara Inc."), ["Samsara Inc."]) is None       # one slip
        assert other(cover.format("Samsara Inc.") + item.format("Doe Example Inc."), ["Samsara Inc."]) is None    # a copied item
        assert other(cover.format("IShares Core Dividend ETF") + item.format("IShares Core Dividend ETF"), ["BlackRock, Inc."]) == \
            "IShares Core Dividend ETF"                                                                            # 0001006378-24-000016
        assert other(self.EVE_COVER, ["Embraer"]) == "Eve Holding, Inc"                                             # a 13D has no Item 1(a)
        assert other(item.format("Meredith Corp."), ["MTS SYSTEMS CORP"]) == "Meredith Corp"
        assert other("no cover page here at all", ["Embraer"]) is None

    def test_the_name_of_its_notes_is_no_other_company(self):
        text = ("iPath S&P 500 Dynamic VIX ETN (Name of Issuer) Exchange Traded Notes (Title of Class of Securities) "
                "Item 1(a) Name of Issuer: Doe Partners LP Item 1(b) Address of Issuer's")
        assert sec_13dg_text.another_issuer(text, ["BARCLAYS PLC"]) is None

    @pytest.mark.parametrize("ours, theirs, same", [
        ("SouthState Corp", "SOUTH STATE CORPORATION", True), ("TripAdvisor, Inc.", "Trip Advisor, Inc", True),
        ("RENAISSANCERE HOLDINGS LTD", "RENAISSANCE RE HLDGS LTD", True), ("IAC/INTERACTIVECORP", "IACINTERACTIVECORP", True),
        ("FIRST CITIZENS BANCSHARES INC /DE/", "F IRST C ITIZENS B ANC S HARES , I NC .", True),        # small capitals
        ("SouthState Corp", "South States Corp", False), ("Embraer", "Eve Holding, Inc", False),
        ("The Group Inc", "Eve Holding, Inc", True),                                                    # no name to compare
    ])
    def test_a_name_spaced_otherwise_is_the_same(self, ours, theirs, same):
        assert sec_13dg_text._issuer_matches(ours, theirs) is same

    def test_a_mismatched_filing_produces_no_investor(self):
        # End to end through fetch_ownership_filings: the Eve filing arrives via
        # the Atom feed exactly as the real one did (agent accession prefix, so
        # the outbound pre-filter does not catch it) and must be dropped at the
        # document stage; the BlackRock filing survives with its stake parsed.
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client

        atom = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry><category term="SC 13D/A"/><content type="text/xml">
            <filing-href>https://x.test/eve-index.htm</filing-href>
            <filing-date>2024-09-05</filing-date>
            <accession-number>0001292814-24-003347</accession-number>
            <file-number>005-00001</file-number>
          </content></entry>
          <entry><category term="SC 13G"/><content type="text/xml">
            <filing-href>https://x.test/blk-index.htm</filing-href>
            <filing-date>2023-02-01</filing-date>
            <accession-number>0001306550-23-008505</accession-number>
            <file-number>005-00001</file-number>
          </content></entry>
          <entry><category term="SC 13D"/><content type="text/xml">
            <filing-href>https://x.test/self-index.htm</filing-href>
            <filing-date>2025-01-01</filing-date>
            <accession-number>0001292814-25-000001</accession-number>
            <file-number>005-00001</file-number>
          </content></entry>
        </feed>"""
        eve_index = ('<span class="companyName">Embraer Aircraft Holding, Inc. (Filed by)'
                     '</span> <a href="x">CIK=0001926968</a>'
                     '<table><tr><td><a href="/Archives/edgar/data/1/eve.htm">doc</a>'
                     '</td><td>SC 13D/A</td></tr></table>')
        blk_index = ('<span class="companyName">BlackRock Inc. (Filed by)'
                     '</span> <a href="x">CIK=0001364742</a>'
                     '<table><tr><td><a href="/Archives/edgar/data/1/blk.htm">doc</a>'
                     '</td><td>SC 13G</td></tr></table>')
        # The company filing about itself, through an agent: the accession
        # prefix is the agent's CIK so the pre-filter misses it, and its cover
        # names the company itself so the issuer check passes it. Only the
        # investor-CIK guard stands between this and "Embraer owns Embraer" —
        # and that guard compares zero-padded CIKs against an UNPADDED
        # company_cik, which never matched until it was normalised.
        self_index = ('<span class="companyName">EMBRAER S.A. (Filed by)'
                      '</span> <a href="x">CIK=0001355444</a>'
                      '<table><tr><td><a href="/Archives/edgar/data/1/self.htm">doc</a>'
                      '</td><td>SC 13D</td></tr></table>')
        blk_doc = (self.TXT_COVER +
                   " PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW 11: 5.7% "
                   " TYPE OF REPORTING PERSON  CO ")

        pages = {
            "https://x.test/eve-index.htm": eve_index,
            "https://x.test/blk-index.htm": blk_index,
            "https://x.test/self-index.htm": self_index,
            "https://www.sec.gov/Archives/edgar/data/1/self.htm":
                self.TXT_COVER + " PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW 11: 34.6% ",
            "https://www.sec.gov/Archives/edgar/data/1/eve.htm":
                self.EVE_COVER + " PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW 11: 83.0% ",
            "https://www.sec.gov/Archives/edgar/data/1/blk.htm": blk_doc,
        }


        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, pages)):
            results = sec_13dg.fetch_ownership_filings("Embraer", "1355444")

        names = [r["investor_name"] for r in results]
        assert "Embraer Aircraft Holding, Inc." not in str(names), \
            "the Eve Holding filing leaked through as an owner of Embraer"
        assert names == ["BlackRock Inc."], \
            "the company's own agent-filed 13D leaked through as an owner of itself"
        assert results[0]["stake_percent"] == 5.7
        assert results[0]["is_individual"] is False


class TestBeneficialOwnershipVsRealStake:
    """AB InBev summed to 109.9% because "beneficial ownership" is about power,
    not property: every member of a voting group reports the WHOLE group's
    shares in row 11, so summing row-13 percentages counts the same shares once
    per member. Altria and the Stichting each reported the same billion shares.

    The cover page's power rows tell the truth. Numbers below are the real ones
    from Altria's SC 13D/A (Amendment No. 6, September 2024).
    """

    ALTRIA = ("Sole Voting Power 0 Shared Voting Power 1,020,598,157 "
              "Sole Dispositive Power 159,121,937 Shared Dispositive Power 0 "
              "Percent of Class Represented by Amount in Row 11 51.7% "
              "based on a total of 1,975,913,221 Voting Shares issued and outstanding.")
    LONE = ("Sole Voting Power 31,554,913 Shared Voting Power 0 "
            "Sole Dispositive Power 32,416,315 Shared Dispositive Power 0 "
            "Percent of Class Represented by Amount in Row 11 5.7%")
    JOINT_ONLY = ("Sole Voting Power 0 Shared Voting Power 1,033,081,237 "
                  "Sole Dispositive Power 0 Shared Dispositive Power 771,096,582 "
                  "Percent of Class Represented by Amount in Row 11 52.3% "
                  "based on a total of 1,975,913,221 shares issued and outstanding.")

    def test_the_power_rows_are_read(self):
        from app.scraper.sec_13dg_text import _parse_power_rows
        rows = _parse_power_rows(self.ALTRIA)
        assert rows == {"sole_voting": 0, "shared_voting": 1020598157,
                        "sole_dispositive": 159121937, "shared_dispositive": 0}

    def test_a_missing_row_is_absent_not_zero(self):
        # "the filing did not say" must not become a genuine 0% stake.
        from app.scraper.sec_13dg_text import _parse_power_rows
        assert "sole_dispositive" not in _parse_power_rows("Sole Voting Power 5,000")

    def test_the_denominator_comes_from_the_filing(self):
        from app.scraper.sec_13dg_text import _shares_outstanding
        assert _shares_outstanding(self.ALTRIA) == 1975913221
        assert _shares_outstanding("no denominator here") is None

    def test_a_group_member_gets_its_own_stake_and_the_bloc_as_voting(self):
        # The heart of it: Altria's real holding is 159.1M/1.976B = 8.05%, and
        # the 51.7% is the Voting Agreement bloc, not Altria's shares.
        from app.scraper.sec_13dg_text import _own_stake_and_voting
        stake, voting = _own_stake_and_voting(self.ALTRIA, 51.7)
        assert stake == pytest.approx(8.05, abs=0.01)
        assert voting == 51.7

    def test_a_lone_filer_is_untouched(self):
        # No group, no bloc: the common case must not change at all.
        from app.scraper.sec_13dg_text import _own_stake_and_voting
        assert _own_stake_and_voting(self.LONE, 5.7) == (5.7, None)

    def test_a_purely_joint_holder_gets_no_invented_stake(self):
        # BRC can dispose of nothing alone — its shares sit in the Stichting it
        # co-owns with EPS. 0.0 would read as "owns nothing", the opposite of
        # the truth, so the stake is unknown and only the bloc is stated.
        from app.scraper.sec_13dg_text import _own_stake_and_voting
        stake, voting = _own_stake_and_voting(self.JOINT_ONLY, 52.3)
        assert stake is None
        assert voting == 52.3

    def test_a_lone_custodian_with_all_shared_power_keeps_its_stake(self):
        # State Street over News Corporation: sole 0, everything shared (held
        # for client accounts), aggregate 8.6M = 4.7% of class. A lone filer,
        # so 4.7% is its real stake, not a phantom bloc. This is the bug the
        # in_group flag fixes — before it, the stake was nulled.
        from app.scraper.sec_13dg_text import _split_stake
        rows = {"sole_voting": 0, "shared_voting": 6878465,
                "sole_dispositive": 0, "shared_dispositive": 8593355}
        assert _split_stake(rows, 182981979, 4.7, in_group=False) == (4.7, None)

    def test_the_same_rows_in_a_group_still_lose_the_stake(self):
        # Identical row shape, but with co-filers → a genuine bloc member whose
        # reported shares are the whole group's. Must stay null + bloc.
        from app.scraper.sec_13dg_text import _split_stake
        rows = {"sole_voting": 0, "shared_voting": 6878465,
                "sole_dispositive": 0, "shared_dispositive": 8593355}
        assert _split_stake(rows, 182981979, 4.7, in_group=True) == (None, 4.7)

    def test_stake_from_person_reads_the_co_filer_count(self):
        # One reporting person → lone custodian → real stake; two → group.
        from app.scraper.sec_13dg_xml import _stake_from_person
        person = {"name": "State Street Corp", "sole_voting": 0,
                  "shared_voting": 6878465, "sole_dispositive": 0,
                  "shared_dispositive": 8593355, "aggregate": 8600153,
                  "percent": 4.7}
        lone = {"comment_text": "based on a total of 182,981,979 shares "
                "issued and outstanding", "persons": [person]}
        assert _stake_from_person(lone, person) == (4.7, None)
        grouped = {**lone, "persons": [person, {"name": "Co-Filer LLC"}]}
        assert _stake_from_person(grouped, person) == (None, 4.7)

    def test_no_denominator_means_no_invented_stake(self):
        # The bloc is real but unquantifiable per member; keeping the bloc
        # figure as the stake is exactly what produced 109.9%.
        from app.scraper.sec_13dg_text import _own_stake_and_voting
        text = self.ALTRIA.split("based on")[0]
        assert _own_stake_and_voting(text, 51.7) == (None, 51.7)

    def test_the_sums_stop_exceeding_the_company(self):
        # The regression this exists to prevent, in one assertion: the three
        # real AB InBev filings can no longer add up to more than 100%.
        from app.scraper.sec_13dg_text import _own_stake_and_voting
        bevco = ("Sole Voting Power 0 Shared Voting Power 102,862,718 "
                 "Sole Dispositive Power 102,862,718 Shared Dispositive Power 0 "
                 "Percent of Class Represented by Amount in Row 11 5.9%")
        stakes = [_own_stake_and_voting(t, p)[0] for t, p in
                  ((self.ALTRIA, 51.7), (self.JOINT_ONLY, 52.3), (bevco, 5.9))]
        assert sum(s for s in stakes if s is not None) < 100

    def test_the_bloc_reaches_the_scrape_result(self):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer

        atom = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry><category term="SC 13D/A"/><content type="text/xml">
            <filing-href>https://x.test/i.htm</filing-href>
            <filing-date>2024-09-27</filing-date>
            <accession-number>0001193125-24-230346</accession-number>
            <file-number>005-00001</file-number>
          </content></entry>
        </feed>"""
        index = ('<span class="companyName">Altria Group, Inc. (Filed by)'
                 '</span> <a href="x">CIK=0000764180</a>'
                 '<table><tr><td><a href="/Archives/edgar/data/1/d.htm">doc</a>'
                 '</td><td>SC 13D/A</td></tr></table>')
        doc = "Anheuser-Busch InBev SA/NV (Name of Issuer) " + self.ALTRIA
        pages = {None: atom, "https://x.test/i.htm": index,
                 "https://www.sec.gov/Archives/edgar/data/1/d.htm": doc}

        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("Anheuser-Busch InBev", "1668717")

        assert len(res) == 1
        assert res[0]["stake_percent"] == pytest.approx(8.05, abs=0.01)
        assert res[0]["bloc_percent"] == 51.7

    def test_the_date_of_event_reaches_the_scrape_result(self):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        atom = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry><category term="SC 13D/A"/><content type="text/xml">
            <filing-href>https://x.test/i.htm</filing-href>
            <filing-date>2024-09-27</filing-date>
            <accession-number>0001193125-24-230346</accession-number>
            <file-number>005-00001</file-number>
          </content></entry>
        </feed>"""
        index = ('<span class="companyName">Altria Group, Inc. (Filed by)'
                 '</span> <a href="x">CIK=0000764180</a>'
                 '<table><tr><td><a href="/Archives/edgar/data/1/d.htm">doc</a>'
                 '</td><td>SC 13D/A</td></tr></table>')
        doc = ("Anheuser-Busch InBev SA/NV (Name of Issuer) September 25, 2024 "
               "(Date of Event Which Requires Filing of this Statement) " + self.ALTRIA)
        pages = {None: atom, "https://x.test/i.htm": index,
                 "https://www.sec.gov/Archives/edgar/data/1/d.htm": doc}
        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("Anheuser-Busch InBev", "1668717")
        assert res[0]["event_date"] == "2024-09-25"
        assert res[0]["file_date"] == "2024-09-27"          # said two days later


class TestClassTitleFromCoverPages:
    def test_the_title_is_read_off_a_cover(self):
        from app.scraper.sec_13dg_text import _parse_class_title_from_text
        assert _parse_class_title_from_text(
            "Anheuser-Busch InBev SA/NV (Name of Issuer) "
            "Ordinary Shares, without nominal value (Title of Class of Securities)"
        ) == "Ordinary Shares, without nominal value"

    def test_the_issuer_line_is_not_swallowed_into_it(self):
        from app.scraper.sec_13dg_text import _parse_class_title_from_text
        got = _parse_class_title_from_text(
            "SCHEDULE 13D Grupo Televisa (Name of Issuer) "
            "Series A Shares (Title of Class of Securities)")
        assert got == "Series A Shares"

    def test_a_cover_without_the_label_yields_nothing(self):
        from app.scraper.sec_13dg_text import _parse_class_title_from_text
        assert _parse_class_title_from_text("no class label anywhere here") is None

    @pytest.mark.parametrize("cover, issuer, security", [
        # one fund of a trust, named where the issuer stands: "Common Stock" is no answer (findings item 488)
        ("ISHARES IBONDS DEC 2034 TERM CORPORATE ETF (Name of Issuer) Common Stock (Title of Class of Securities)", "iSHARES TRUST",
         "ISHARES IBONDS DEC 2034 TERM CORPORATE ETF"),
        ("SPDR S&P 400 MID CAP VALUE ETF (Name of Issuer) COM NEW (Title of Class of Securities)", "SPDR SERIES TRUST",
         "SPDR S&P 400 MID CAP VALUE ETF"),
        ("ETRACS Alerian MLP Infrastructure ETN Series B (Name of Issuer) Shares of Beneficial Interest (Title of Class of Securities)",
         "UBS AG", "ETRACS Alerian MLP Infrastructure ETN Series B"),
        # a title that tells it, and the shares of the company or of the fund that is the issuer
        ("iPath S&P 500 Dynamic VIX ETN (Name of Issuer) Exchange Traded Notes (Title of Class of Securities)", "BARCLAYS PLC", "Exchange Traded Notes"),
        ("The New America High Income Fund, Inc. (HYB) (Name of Issuer) Common Stock (Title of Class of Securities)",
         "NEW AMERICA HIGH INCOME FUND INC", "Common Stock"),
        ("Eve Holding, Inc. (Name of Issuer) Common Stock (Title of Class of Securities)", "Eve Holding, Inc.", "Common Stock"),
        ("Eve Holding, Inc. (Name of Issuer)", "Eve Holding, Inc.", None),
    ])
    def test_what_the_percentages_are_of(self, cover, issuer, security):
        assert sec_13dg_text.security_reported_on(cover, [issuer]) == security

    #: Findings item 364: pieces of real covers. One in six gave no title, others a cut one or the issuer's name.
    @pytest.mark.parametrize("cover, title", [
        # brackets of the title's own
        ("(Amendment No. )* Sibanye Stillwater Limited (Name of Issuer) Ordinary shares of no par value each (including ordinary shares "
         "underlying American Depositary Shares) (Title of Class of Securities) 82575P107** (CUSIP Number)",
         "Ordinary shares of no par value each (including ordinary shares underlying American Depositary Shares)"),
        # longer than the 120 characters read before, and the label in another spelling
        ("Anheuser-Busch InBev SA/NV (Name of Issuer) Ordinary Shares, without par value American Depositary Shares, each of which represents "
         "1 (one) Ordinary Share, without par value, evidenced by American Depositary Receipts (Title of Class or Securities) 03524A108 "
         "(CUSIP Number for American Depositary Shares)",
         "Ordinary Shares, without par value American Depositary Shares, each of which represents 1 (one) Ordinary Share, without par "
         "value, evidenced by American Depositary Receipts"),
        ("Arm Holdings plc (Name of Issuer) Ordinary shares, par value £0.001 per share (Titles of Class of Securities) 042068 205** (CUSIP Number)",
         "Ordinary shares, par value £0.001 per share"),
        ("Doma Holdings, Inc. (Name of Issuer) Common Stock, $0.0001 par value (Class of Securities) 14064F100 (CUSIP Number)",
         "Common Stock, $0.0001 par value"),
        ("Oaktree Acquisition Corp. (Name of Issuer) Class A Ordinary Shares, par value $0.0001 per share (Title of Class Securities) G67145105",
         "Class A Ordinary Shares, par value $0.0001 per share"),
        ("RIGEL PHARMACEUTICALS, INC. ----- (Name of Issuer) Common Stock, $0.001 par value per share ------ (Title of Class of Securities "
         "766559 10 8 ------ (CUSIP Number)", "Common Stock, $0.001 par value per share"),
        # another line above it
        ("QUILMES INDUSTRIAL (QUINSA), SOCIETE ANONYME (Name of Issuer) QUILMES INDUSTRIAL S.A. (Translation of Issuer's Name into English) "
         "------------ CLASS B SHARES, WITHOUT PAR VALUE (Title of Class of Securities) 74838Y207", "CLASS B SHARES, WITHOUT PAR VALUE"),
        ("HLTH Corporation (Name of Issuer) HLTH Corporation WebMD Health Corp. (Names of Person(s) Filing Statement) Common Stock, par value "
         "$0.0001 per share (Title of Class of Securities) 40422Y101 (CUSIP Number of Class of Securities)",
         "Common Stock, par value $0.0001 per share"),
        ("WEBMD CORPORATION ------ (Name of Issuer) (f/k/a Healtheon/WebMD Corporation) COMMON STOCK, $.0001 PAR VALUE ------ "
         "(Title of Class of Securities) 422209106", "COMMON STOCK, $.0001 PAR VALUE"),
        ("SCHEDULE 13D/A (Amendment No. 9) CENTURY ALUMINUM COMPANY Name of Issuer COMMON STOCK, $0.01 Par Value (Title of Class of Securities) "
         "156431 10 8 (CUSIP Number)", "COMMON STOCK, $0.01 Par Value"),
        ("TIVO INC. Common Stock, $.001 par value per share ------ (Title and Class of Securities) 888706 10 8 (CUSIP Number)",
         "TIVO INC. Common Stock, $.001 par value per share"),
        # rules drawn around it, a footnote's mark
        ("Alcon, Inc. (Name of Issuer) ------------ Common stock, par value 0.04 per share CHF (Title of Class of Securities) -------- 0001167379",
         "Common stock, par value 0.04 per share CHF"),
        ("Kayne Anderson Energy Infrastructure Fund (Name of Issuer) Series R - Mandatory Redeemable Preferred -- (Title of Class of Securities) "
         "486606 8*0 (Series R)", "Series R - Mandatory Redeemable Preferred"),
        ("COMPASS DIVERSIFIED HOLDINGS (Name of Issuer) Shares (1) (Title of Class of Securities) 20451Q104 (CUSIP Number)", "Shares"),
        ("Nortel Inversora S.A. ------ (Name of Issuer) American Depositary Shares ------ each representing 0.05 Class B Preferred Shares "
         "------ (Title of Class of Securities) 656567401 ------ (CUSIP Number)", "American Depositary Shares each representing 0.05 Class B Preferred Shares"),
        ("Pactera Technology International Ltd. (Name of Issuer) Common Shares** (Title of Class of Securities) 695255109", "Common Shares"),
        ("John C. Malone (Name of Persons Filing Statement) \u200b Series A Common Stock, par value $0.01 per share (Title of Class of Securities)",
         "Series A Common Stock, par value $0.01 per share"),
        # each label above what it asks for: the issuer's name was the title
        ("(Amendment No._1)* (Name of Issuer) V2X, INC. (FORMERLY VECTRUS INC.) (Title of Class of Securities) Common stock, par value $0.01 "
         "per share (CUSIP Number) 92242T101", "Common stock, par value $0.01 per share"),
        ("(Name of Issuer) Mesa Royalty Trust (Title of Class of Securities) ......Trust Units ........... (CUSIP Number) ....590660106",
         "Trust Units"),
        ("(Name of Issuer) Eventbrite, Inc. (Title of Class of Securities) Class A Common Stock, Par Value $0.00001 Per Share (CUSIP Number) "
         "29975E109", "Class A Common Stock, Par Value $0.00001 Per Share"),
        ("(Name of Issuer) Mereo BioPharma Group plc (Title of Class of Securities) Ordinary shares, nominal value £0.003 per share¹ (CUSIP Number) "
         "589492107", "Ordinary shares, nominal value £0.003 per share"),
        ("(Name of Issuer): Veeco Instruments Inc. (Title of Class of Securities): Common Stock (CUSIP Number): 922417100", "Common Stock"),
        ("(Name of Issuer) Workiva Inc. (Title of Class of Securities) COMMON (CUSIP Number) 98139A105", "COMMON"),
        # ... where the number has words beside it, the title stands before its label as always
        ("Fortress Investment Group LLC (Name of Issuer) Class A Shares Class B Shares (Title of Class of Securities) Class A Shares: 34958B106 "
         "(CUSIP Number)", "Class A Shares Class B Shares"),
        ("LIBERTY GLOBAL PLC (Name of Issuer) Liberty Global Class A Ordinary Shares, nominal value $0.01 per share (Title of Class of Securities) "
         "Liberty Global Class A Ordinary Shares: G5480U 104 (CUSIP Number)", "Liberty Global Class A Ordinary Shares, nominal value $0.01 per share"),
        ("SCANIA AB (Name of Issuer) CLASS A SHARES CLASS B SHARES (Title of Class of Securities) CLASS A SHARES - XL 74244 CLASS B SHARES - "
         "XL 74245 (CUSIP Number)", "CLASS A SHARES CLASS B SHARES"),
        ("Gmarket Inc. (Name of Issuer) Common Shares, par value KRW 100 per share (Title of Class of Securities) The Common Shares, which are not "
         "traded on U.S. markets, have not been assigned a CUSIP number. (CUSIP Number)", "Common Shares, par value KRW 100 per share"),
        ("America Movil, S.A.B. de C.V. (Name of Issuer) Series L Shares, without par value (Title of Class of Securities) None (CUSIP Number)",
         "Series L Shares, without par value"),
        # no title there: Item 2(d) says it again
        ("Item 2(c). Citizenship: Not applicable Item 2(d). Title of Class of Securities: COMMON STOCK Item 2(e). CUSIP Number: 880779103 Item 3.",
         "COMMON STOCK"),
        ("YUM BRANDS INC (Name of Issuer) (Title of Class of Securities) 988498101 (CUSIP Number) 2(d) Title of Class of Securities: COM "
         "2(e) CUSIP Number: 988498101", "COM"),
        ("CBRE HOLDING, INC. (Name of Issuer) (Title of Class of Securities) None (CUSIP Number) (d) Title of Class of Securities: Class A Common Stock "
         "(e) CUSIP Number: None", "Class A Common Stock"),
        ("(d) Title of Class of Securities: American Depository Receipts(See Note 1) (e) CUSIP Number: 656567401 Item 3. The persons filing",
         "American Depository Receipts"),
        ("Item 2 (d) Title of Class of Securities Class A Common Stock CUSIP Number 1234", "Class A Common Stock"),
        ("(d) Title of Class of Securities: ------- Common Stock, par value $0.01 per share Page 7 of 11 Item 2(e) CUSIP Number:",
         "Common Stock, par value $0.01 per share"),
        ("Title of Class of Securities Common Stock, par value $.0001 per share (the “Common Stock”) Item 2 (e). CUSIP Number",
         "Common Stock, par value $.0001 per share (the “Common Stock”)"),
        ("(d) Title of Class of Securities: Ordinary Shares Item 3. If this statement is filed pursuant to", "Ordinary Shares"),
        # nor there, or a number in its place
        ("News Corporation (Name of Issuer) (Title of Class of Securities) 65248E104 (CUSIP Number) Item 2(d) Title of Class of Securities: "
         "Item 2(e) CUSIP Number: 65248E104", None),
        ("(d) Title of Class of Securities: 118167105 (e) CUSIP Number: 118167105", None),
    ])
    def test_the_title_wherever_a_cover_prints_it(self, cover, title):
        from app.scraper.sec_13dg_text import _parse_class_title_from_text
        assert _parse_class_title_from_text(cover) == title


class TestTheFinalReport:
    """Findings item 35: a 13D/G below 5 % is the filer's last report — Item 5,
    "Ownership of 5 Percent or Less of a Class" — not a sale. It was written as
    a current holding (BlackRock, Inc. → Tesla 4.96 %, 13G/A 2026-10-27)."""

    TESLA_XML = ("https://www.sec.gov/Archives/edgar/data/1318605/"
                 "000201238326003852/primary_doc.xml")

    def test_a_13g_that_ticks_item_5(self):
        from app.scraper.sec_13dg_xml import _parse_13dg_xml
        d = _parse_13dg_xml(_fixture("13ga_blackrock_tesla_final.xml"))
        assert d["final_report"] is True and d["event_date"] == "2026-09-30"
        assert d["persons"][0]["percent"] == 4.96

    def test_an_empty_item_5_is_no_final_report(self):
        from app.scraper.sec_13dg_xml import _parse_13dg_xml
        assert _parse_13dg_xml(_fixture("13g_vanguard.xml"))["final_report"] is None

    def test_a_13d_states_the_day_it_ceased_in_item_5e(self):
        from app.scraper.sec_13dg_xml import _parse_13dg_xml
        ceased = _fixture("13d_tactical.xml").replace(
            "<item5/>", "<item5><date5PercentOwnership>03/15/2026</date5PercentOwnership></item5>")
        assert _parse_13dg_xml(ceased)["final_report"] == "2026-03-15"
        # Bevco on Life Time, 4.4 %: "Not applicable." — no day, not final
        open_ = _fixture("13d_tactical.xml").replace(
            "<item5/>", "<item5><date5PercentOwnership>Not applicable.</date5PercentOwnership></item5>")
        assert _parse_13dg_xml(open_)["final_report"] is None

    @pytest.mark.parametrize("item5, final", [
        # the five spellings of the real text covers (2009–2020)
        ("check the following [X].", True),
        ("check the following: ý", True),                                     # Fir Tree, Wingdings
        ("check the following x .", True),                                     # Columbia Wanger
        ("check the following [_].", None),                                    # Citadel, 4.2 % unticked
        ("check the following [ ].", None),
        ("check the following.", None),                                        # Barclays 2009: no mark
    ])
    def test_the_box_of_a_text_cover(self, item5, final):
        from app.scraper.sec_13dg_text import _parse_final_report_from_text
        text = ("<p>Item 5. Ownership of Five Percent or Less of a Class</p><p>If this statement is "
                "being filed to report the fact that as of the date hereof the reporting person has "
                f"ceased to be the beneficial owner of more than five percent of the class of securities, "
                f"{item5}</p><p>Item 6. Ownership of More than Five Percent on Behalf of Another Person</p>")
        assert _parse_final_report_from_text(text) is final

    def test_a_text_cover_that_says_it_outright(self):
        # T. Rowe Price's covers: no box, the fact stated
        from app.scraper.sec_13dg_text import _parse_final_report_from_text
        assert _parse_final_report_from_text(
            "Item 5: Ownership of Five Percent or Less of a Class This statement is being filed to report "
            "the fact that, as of the date of this report, the reporting person(s) has (have) ceased to be "
            "the beneficial owner of more than five percent of the class of securities. Item 6: …") is True

    @pytest.mark.parametrize("item5, final", [
        # findings item 308: T. Rowe's template prints both lines, the X says which
        ("X Not Applicable. This statement is being filed to report the fact that, as of the date of this "
         "report, the reporting person(s) has (have) ceased to be the beneficial owner", None),      # Barclays 2011, 6.0 %
        ("[X] Not Applicable. This statement is being filed to report the fact that the reporting person has ceased", None),
        ("__X__ Not Applicable. This statement is being filed to report the fact that the reporting person has ceased", None),
        ("Not Applicable. X This statement is being filed to report the fact that, as of the date of this "
         "report, the reporting person(s) has (have) ceased to be the beneficial owner", True),      # DaVita 2008
        ("Not Applicable. __X __ This statement is being filed to report the fact that the reporting "
         "person(s) has (have) ceased", True),                                                       # Cogent 2011
        ("This statement is being filed to report the fact that the reporting person has ceased", True),
        # only a mark on the line right before the sentence takes it back: one elsewhere …
        ("This statement is being filed to report the fact that the reporting person has ceased. "
         "Dissolution of group: X Not Applicable", True),
        # … and both lines printed with no mark at all read as before (no such cover seen)
        ("Not Applicable. This statement is being filed to report the fact that the reporting person has ceased", True),
        # a ticked box stands whatever is not applicable beside it
        ("check the following [X]. Not Applicable. This statement is being filed to report the fact that it has ceased", True),
    ])
    def test_the_mark_says_which_of_two_printed_lines_is_meant(self, item5, final):
        from app.scraper.sec_13dg_text import _parse_final_report_from_text
        text = f"Item 5 Ownership of Five Percent or Less of a Class. {item5} to be more than five percent. Item 6 Ownership"
        assert _parse_final_report_from_text(text) is final

    def test_the_day_a_final_report_speaks_for(self):
        from app.scraper.sec_13dg_text import _final_since
        assert _final_since(True, "2026-09-30", "2026-10-27") == "2026-09-30"
        assert _final_since(True, None, "2026-10-27") == "2026-10-27"
        assert _final_since("2026-03-15", "2026-03-20", "2026-03-25") == "2026-03-15"
        assert _final_since(None, "2026-09-30", "2026-10-27") is None

    @pytest.mark.parametrize("final, percent, since", [
        # findings item 306: the box is one for all holders of a joint statement,
        # and filers tick it by mistake — over 5 % the holder's own percent wins
        (True, 72.0, None),                    # Access Industries on Warner Music, the box is its co-filers'
        (True, 8.02, None),                    # Burgundy on Cable One, alone
        (True, 5.01, None),
        ("2026-11-17", 5.01, None),            # Polymeropoulos: the day he CROSSED 5 % as the day of ceasing
        (True, 5.0, "2026-09-30"),             # Columbia Wanger ticks it at 5.0 %: the box decides
        (True, 4.96, "2026-09-30"),
        (True, 0.0, "2026-09-30"),
        (True, None, "2026-09-30"),            # no percent read: the box is all there is
        ("2026-03-15", 4.4, "2026-03-15"),
        (None, 72.0, None),
    ])
    def test_over_five_percent_is_no_last_report(self, final, percent, since):
        from app.scraper.sec_13dg_text import _final_since
        assert _final_since(final, "2026-09-30", "2026-10-27", percent) == since

    def test_a_ticked_box_over_five_percent_is_a_live_holding_of_the_issuer(self):
        """Through the whole issuer-side read: the same statement with the
        holder's cover at 72 % is no last report."""
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        xml = _fixture("13ga_blackrock_tesla_final.xml")
        big = xml.replace("<classPercent>4.96</classPercent>", "<classPercent>72.0</classPercent>")
        atom = test_sec_13dg.TestAnExitIsNotAZeroPercentHolding._atom(None, ("0002012383-26-003852", "2026-10-27"))
        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, {self.TESLA_XML: big})), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]), \
             patch.object(sec_filer, "fetch_filer_name", return_value="BlackRock, Inc."):
            res = sec_13dg.fetch_ownership_filings("Tesla, Inc.", "0001318605")
        assert [(r["stake_percent"], r["until"], r["final_report"]) for r in res] == [(72.0, None, None)]

    def test_the_owners_reader_carries_it(self):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        atom = test_sec_13dg.TestAnExitIsNotAZeroPercentHolding._atom(None, ("0002012383-26-003852", "2026-10-27"))
        with patch.object(sec_client, "_get_text",
                          side_effect=_serve(atom, {self.TESLA_XML: _fixture("13ga_blackrock_tesla_final.xml")})), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]), \
             patch.object(sec_filer, "fetch_filer_name", return_value="BlackRock, Inc."):
            res = sec_13dg.fetch_ownership_filings("Tesla, Inc.", "0001318605")
        assert [(r["stake_percent"], r["until"], r["final_report"]) for r in res] == [(4.96, None, "2026-09-30")]


class TestANegligibleHoldingIsNotZero:
    """Six Apple directors hold 1,139 shares each — 0.0000076% of ~15bn. Stored
    as 0.0 that reads as "owns nothing", which is both false and
    indistinguishable from a filer who has actually exited."""

    def test_a_real_but_tiny_holding_has_no_percentage(self):
        from app.stake_figures import pct_of
        assert pct_of(1139, 14_935_826_000) is None
        assert pct_of(250, 734_000_000) is None

    def test_a_holding_above_the_floor_keeps_its_number(self):
        from app.stake_figures import pct_of
        assert pct_of(159121937, 1965328900) == 8.0965
        assert pct_of(1, 1_000_000) == 0.0001      # exactly at four decimals

    def test_holding_nothing_really_is_zero(self):
        """The exit rule reads a zero as "has left"; a genuine zero must stay 0.0
        or `not pct and not voting` stops firing and exits go unrecorded."""
        from app.stake_figures import pct_of
        assert pct_of(0, 1_000_000) == 0.0

    def test_no_denominator_no_percentage(self):
        from app.stake_figures import pct_of
        assert pct_of(1139, None) is None
        assert pct_of(None, 1_000_000) is None

    def test_every_stake_computation_goes_through_it(self):
        """Three sites divided shares by shares-outstanding, each rounding to 4
        decimals on its own — the sibling-path shape this codebase keeps paying
        for. They share the helper now, so the floor rule cannot drift apart."""
        import inspect
        import re
        from app import stake_figures
        from app.scraper import (sec_13dg, sec_13dg_text, sec_13dg_xml, sec_13f, sec_edgar, sec_holdings,
                                 sec_insiders, sec_shares)
        # every module that reads a stake (sec_edgar.py was one file until 2026-11-25)
        src = "".join(inspect.getsource(m) for m in (sec_13dg, sec_13dg_text, sec_13dg_xml, sec_13f, sec_edgar,
                                                      sec_holdings, sec_insiders, sec_shares, stake_figures))
        helper = inspect.getsource(stake_figures.pct_of)
        elsewhere = src.replace(helper, "")
        assert not re.search(r"round\([^)]*/[^)]*\*\s*100,\s*4\)", elsewhere), \
            "a stake is rounded outside pct_of — the floor rule will drift"
        # the call sites: the two 13D/G cover rules, the newest-denominator
        # restatement, the same on a statement's own basis (`_on_own_basis`,
        # findings item 253), the held shares among a count (`held_percent`, the
        # same item's option B), and `stake_for`, which every Form 4 holding goes through
        assert elsewhere.count("pct_of(") == 6


class TestJointFilingCoverPages:
    """A joint 13D/G carries one cover page per reporting person, and the field
    parsers take the first match in the document. Embraer's 2009 13G put Júlio
    Bozano (IN, 10.4%) on page one and his holding company Cia. Bozano (CO,
    9.2%) on page two; the filer of record is Cia. Bozano, which was therefore
    minted as a Person owning 10.4%. Text below is the real filing, condensed.
    """

    BOZANO = (
        "EMBRAER — EMPRESA BRASILEIRA DE AERONÁUTICA S.A. (Name of Issuer) "
        "Common Shares (Title of Class of Securities) 29081M102 (CUSIP Number) "
        "CUSIP No. 29081M102 1 NAME OF REPORTING PERSON Júlio Rafael de Aragão Bozano "
        "S.S. or I.R.S. Identification No. of Above Person Not Applicable "
        "2 CHECK THE APPROPRIATE BOX IF A MEMBER OF A GROUP (a) o (b) þ 3 SEC USE ONLY "
        "4 CITIZENSHIP OR PLACE OF ORGANIZATION Brazil 5 SOLE VOTING POWER -0- "
        "6 SHARED VOTING POWER 75,133,609 7 SOLE DISPOSITIVE POWER -0- "
        "8 SHARED DISPOSITIVE POWER 75,133,609 "
        "9 AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH REPORTING PERSON 75,133,609 "
        "11 PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW 9 10.4% 12 TYPE OF REPORTING PERSON IN "
        "2 CUSIP No. 29081M102 1 NAME OF REPORTING PERSON Cia. Bozano "
        "S.S. or I.R.S. Identification No. of Above Person Not Applicable "
        "2 CHECK THE APPROPRIATE BOX IF A MEMBER OF A GROUP (a) o (b) þ 3 SEC USE ONLY "
        "4 CITIZENSHIP OR PLACE OF ORGANIZATION Brazil 5 SOLE VOTING POWER -0- "
        "6 SHARED VOTING POWER 66,236,689 7 SOLE DISPOSITIVE POWER -0- "
        "8 SHARED DISPOSITIVE POWER 66,236,689 "
        "9 AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH REPORTING PERSON 66,236,689 "
        "11 PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW 9 9.2% 12 TYPE OF REPORTING PERSON CO "
        "3 Item 1. Item 1(a). Name of Issuer: Embraer — Empresa Brasileira de Aeronáutica S.A. "
        "Item 2(a). Name of Person(s) Filing: Júlio Rafael de Aragão Bozano Cia. Bozano "
        "Júlio Rafael de Aragão Bozano owns 99.66% of Cia. Bozano. "
        "Cia. Bozano is a corporation (sociedade anônima) organized under the laws of Brazil. "
        "based on a total of 722,766,139 shares issued and outstanding."
    )

    def test_the_filer_of_record_gets_its_own_page(self):
        from app.scraper import sec_13dg_text
        page = sec_13dg_text._cover_page_for(self.BOZANO, "Cia. Bozano")
        assert sec_13dg_text._parse_reporter_type_from_text(page) is False
        assert sec_13dg_text._parse_percent_from_text(page) == 9.2
        assert sec_13dg_text._parse_aggregate_from_text(page) == 66_236_689
        assert sec_13dg_text._parse_power_rows(page)["shared_dispositive"] == 66_236_689

    def test_the_individual_on_page_one_is_still_read_as_one(self):
        from app.scraper import sec_13dg_text
        page = sec_13dg_text._cover_page_for(self.BOZANO, "Júlio Rafael de Aragão Bozano")
        assert sec_13dg_text._parse_reporter_type_from_text(page) is True
        assert sec_13dg_text._parse_percent_from_text(page) == 10.4

    def test_the_shared_header_and_footnote_are_read_from_the_whole_filing(self):
        # The class title precedes page one and the outstanding-shares footnote
        # follows the last page; neither belongs to a page, so a filer on an
        # earlier page would lose the denominator if only its page were read.
        from app.scraper import sec_13dg_text
        page = sec_13dg_text._cover_page_for(self.BOZANO, "Júlio Rafael de Aragão Bozano")
        assert sec_13dg_text._shares_outstanding(page) is None
        assert sec_13dg_text._shares_outstanding(self.BOZANO) == 722_766_139
        assert sec_13dg_text._parse_class_title_from_text(self.BOZANO) == "Common Shares"
        # A 13G, so the two Bozano pages are a family, not a bloc.
        assert sec_13dg_text._own_stake_and_voting(page, 10.4, document=self.BOZANO,
                                               in_group=False) == (10.4, None)

    def test_a_lone_filer_document_is_returned_whole(self):
        from app.scraper import sec_13dg_text
        lone = ("Apple Inc (Name of Issuer) NAME OF REPORTING PERSON The Vanguard Group "
                "PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW 11 8.1% TYPE OF REPORTING PERSON IA")
        assert sec_13dg_text._cover_page_for(lone, "Vanguard Group") == sec_13dg_text._plain_text(lone)
        assert sec_13dg_text._cover_page_for(self.BOZANO, None) == sec_13dg_text._plain_text(self.BOZANO)

    def test_a_filer_matching_no_page_keeps_the_old_first_page_reading(self):
        from app.scraper import sec_13dg_text
        page = sec_13dg_text._cover_page_for(self.BOZANO, "Someone Else Entirely")
        assert page == sec_13dg_text._plain_text(self.BOZANO)
        assert sec_13dg_text._parse_percent_from_text(page) == 10.4

    #: Putnam's joint 13G/A on Sierra Pacific Resources, 0000766524-05-000143, condensed
    PUTNAM = ("1. NAME OF REPORTING PERSON Marsh & McLennan Companies, Inc. S.S. OR I.R.S. IDENTIFICATION NO. 36-2668272 "
              "9. AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH REPORTING PERSON NONE 11. PERCENT OF CLASS REPRESENTED BY "
              "AMOUNT IN ROW 9 NONE 12. TYPE OF REPORTING PERSON HC "
              "1. NAME OF REPORTING PERSON Putnam, LLC. d/b/a/ Putnam Investments S.S. OR I.R.S. IDENTIFICATION NO. 04-3542621 "
              "9. AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH REPORTING PERSON 7,922,599 11. PERCENT OF CLASS REPRESENTED BY "
              "AMOUNT IN ROW 9 4.3% 12. TYPE OF REPORTING PERSON HC "
              "1. NAME OF REPORTING PERSON Putnam Investment Management, LLC. S.S. OR I.R.S. IDENTIFICATION NO. 04-2471937 "
              "9. AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH REPORTING PERSON 6,762,050 11. PERCENT OF CLASS REPRESENTED BY "
              "AMOUNT IN ROW 9 3.7% 12. TYPE OF REPORTING PERSON IA "
              "1. NAME OF REPORTING PERSON The Putnam Advisory Company, LLC. S.S. OR I.R.S. IDENTIFICATION NO. 04-6187127 "
              "9. AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH REPORTING PERSON 1,160,549 11. PERCENT OF CLASS REPRESENTED BY "
              "AMOUNT IN ROW 9 0.6% 12. TYPE OF REPORTING PERSON IA")

    def test_the_page_headed_with_the_filers_very_name_is_the_filers(self):
        """Findings item 281: 'Putnam LLC' shares its one word with three pages,
        and its own, "Putnam, LLC. d/b/a/ Putnam Investments", lost to the
        shortest other name — The Putnam Advisory Company — by the share of its
        words: 0.6 % was stored for the filer's own 4.3 %."""
        page = sec_13dg_text._cover_page_for(self.PUTNAM, "Putnam LLC")
        assert sec_13dg_text._parse_percent_from_text(page) == 4.3
        assert sec_13dg_text._parse_aggregate_from_text(page) == 7_922_599
        # the trade name behind "d/b/a" is not part of the name, for a co-filer's page either
        assert "4.3%" in sec_13dg_text._own_cover_page(self.PUTNAM, "PUTNAM LLC")
        # … and each other page is still its own
        advisory = sec_13dg_text._cover_page_for(self.PUTNAM, "PUTNAM ADVISORY CO LLC")
        assert sec_13dg_text._parse_percent_from_text(advisory) == 0.6
        management = sec_13dg_text._cover_page_for(self.PUTNAM, "Putnam Investment Management LLC")
        assert sec_13dg_text._parse_percent_from_text(management) == 3.7

    def test_the_very_name_wins_wherever_its_page_stands(self):
        swapped = self.PUTNAM.replace("Putnam, LLC. d/b/a/ Putnam Investments", "X1").replace(
            "The Putnam Advisory Company, LLC.", "Putnam, LLC. d/b/a/ Putnam Investments").replace(
            "X1", "The Putnam Advisory Company, LLC.")
        assert sec_13dg_text._parse_percent_from_text(sec_13dg_text._cover_page_for(swapped, "Putnam LLC")) == 0.6

    #: Real joint statements, condensed to the rows a page is chosen and read by.
    #: (name as the page writes it, row 9, row 11, row 12)
    RIDGEMONT = (("Ridgemont Equity Management III, L.P.", "703,466", 2.3, "PN"),           # Forward Air, 0001193125-24-199160
                 ("Ridgemont Equity Management III, LLC", "5,096,414", 16.5, "OO"))
    BAIDU = (("Baidu Holdings Limited", "56,479,220", 8.74, "CO"),                          # Trip.com, 0001193125-23-234909
             ("Baidu, Inc.", "60,782,439", 9.41, "CO"))
    DEER = (("Deer X & Co. L.P.", "2,860,427", 0.7, "PN"),                                  # Toast, 0001193125-24-036478
            ("Deer X & Co. Ltd.", "2,860,427", 0.7, "CO"))
    JURVETSON = (("Draper Fisher Jurvetson Fund VIII, L.P.", "1,000", 1.1, "PN"),
                 ("Draper Fisher Jurvetson Fund VIII Partners, L.P.", "2,000", 2.2, "PN"))
    BERTELSMANN = (("Bertelsmann SE & Co. KGaA 1", "2,484,345", 5.97, "CO"),                # Bitauto, 0001062993-13-000520; a footnote's 1
                   ("Bertelsmann Asia Investments AG", "2,484,344", 5.96, "CO"))

    @staticmethod
    def _joint(pages):
        return "".join(
            f"1. NAME OF REPORTING PERSON {name} 2. CHECK THE APPROPRIATE BOX IF A MEMBER OF A GROUP (a) (b) 3. SEC USE ONLY "
            f"9. AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH REPORTING PERSON {shares} 11. PERCENT OF CLASS REPRESENTED BY "
            f"AMOUNT IN ROW 9 {pct}% 12. TYPE OF REPORTING PERSON {code} " for name, shares, pct, code in pages)

    @pytest.mark.parametrize("pages, filer, percent", [
        (RIDGEMONT, "Ridgemont Equity Management III, LLC", 16.5), (RIDGEMONT, "Ridgemont Equity Management III, L.P.", 2.3),
        (BAIDU, "Baidu, Inc.", 9.41), (BAIDU, "Baidu Holdings Ltd", 8.74),
        # the words come first, and how much of the page's name they are: by the whole
        # name alone the partners' page is nearer to EDGAR's spelling with "L P"
        (JURVETSON, "Draper Fisher Jurvetson Fund VIII L P", 1.1),
        (BERTELSMANN, "BERTELSMANN AG", 5.97),
    ])
    def test_sister_companies_are_told_apart_by_the_whole_name(self, pages, filer, percent):
        """Findings item 379: without the legal form and "Holdings" two sisters
        are level, and the page listed first was taken for the filer's: 2.3 %
        of Forward Air for a filer with 16.5 %."""
        for order in (pages, pages[::-1]):
            page = sec_13dg_text._cover_page_for(self._joint(order), filer)
            assert sec_13dg_text._parse_percent_from_text(page) == percent

    def test_a_page_without_a_word_of_the_filers_name_is_not_the_filers(self):
        # only the legal form in common (0000921895-21-000977): the document is read as a whole, as before
        text = self._joint((("CUSTODIAN VENTURES LLC", "162,770", 8.2, "OO"), ("DAVID LAZAR", "162,770", 8.2, "IN")))
        assert sec_13dg_text._cover_page_for(text, "Activist Investing LLC") == sec_13dg_text._plain_text(text)

    def test_of_two_pages_of_one_name_the_first_is_taken(self):
        text = self._joint((("Jane Doe", "10", 1.5, "IN"), ("Jane Doe", "20", 2.5, "IN")))
        for page in (sec_13dg_text._cover_page_for(text, "DOE JANE"), sec_13dg_text._own_cover_page(text, "JANE DOE")):
            assert sec_13dg_text._parse_percent_from_text(page) == 1.5

    def test_a_co_filers_page_is_told_from_its_sisters_too(self):
        members = [{"name": "DEER X & CO. LTD."}, {"name": "DEER X & CO. L.P."}]
        for order in (self.DEER, self.DEER[::-1]):
            got = sec_13dg_text._type_members_from_covers([dict(m) for m in members], self._joint(order))
            assert [m["type_code"] for m in got] == ["CO", "PN"]

    def test_the_filer_is_not_its_own_co_filer(self):
        rows = sec_13dg_text._co_filers_from_covers(self._joint(self.BAIDU), "Baidu, Inc.", "SC 13G/A")
        assert [(r["name"], r["percent"]) for r in rows] == [("Baidu Holdings Limited", 8.74)]

    def test_end_to_end_the_holding_company_is_a_company_with_the_reports_stake(self):
        """Its own 9.2 % stand beside it, the 10.4 % of whoever controls it are the holding (findings item 385)."""
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        atom = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry><category term="SC 13G"/><content type="text/xml">
            <filing-href>https://x.test/i.htm</filing-href>
            <filing-date>2009-04-07</filing-date>
            <accession-number>0000950123-09-006192</accession-number>
            <file-number>005-00001</file-number>
          </content></entry>
        </feed>"""
        index = ('<span class="companyName">Cia. Bozano (Filed by)</span>'
                 '<a href="x">CIK=0001461009</a>'
                 '<table><tr><td><a href="/Archives/edgar/data/1355444/y01449sc13g.htm">d</a></td>'
                 '<td>SC 13G</td></tr></table>')
        pages = {"https://x.test/i.htm": index,
                 "https://www.sec.gov/Archives/edgar/data/1355444/y01449sc13g.htm": self.BOZANO}
        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("EMBRAER S.A.", "1355444")
        assert len(res) == 1
        row = res[0]
        assert row["investor_name"] == "Cia. Bozano"
        assert row["is_individual"] is False
        assert row["stake_percent"] == 10.4
        assert row["shares"] == 75_133_609
        assert row["co_filers"][0] == {"own": True, "shares": 66_236_689, "percent": 9.2}
        assert row["shares_outstanding"] == 722_766_139
        assert row["share_class"] == "Common Shares"


class TestTheNameAfterTheIRSLine:
    """Most cover pages before about 2015 put the I.R.S. line between the row
    label and the name: "NAME OF REPORTING PERSON S.S. OR I.R.S.
    IDENTIFICATION NO. OF ABOVE PERSON Donald A. Yacktman". Cut at the I.R.S.
    line, every name read empty, no page was recognised, and the filer of
    record — Yacktman Asset Management Co., on page three — was read with page
    one's numbers and type: Donald Yacktman's 8.3 %, IN (findings item 190).
    Text below is the real filing (0000897069-02-000068), condensed."""

    YACKTMAN = (
        "DEPARTMENT 56, INC. (Name of Issuer) Common Stock (Title of Class of Securities) 249509100 (CUSIP Number) "
        "1 NAME OF REPORTING PERSON S.S. OR I.R.S. IDENTIFICATION NO. OF ABOVE PERSON Donald A. Yacktman "
        "-------------------------------------------------------------------------------- "
        "2 CHECK THE APPROPRIATE BOX IF A MEMBER OF A GROUP (SEE INSTRUCTIONS) (a)[ ] (b)[X] 3 SEC USE ONLY "
        "4 CITIZENSHIP OR PLACE OF ORGANIZATION United States 5 SOLE VOTING POWER 130,000 "
        "6 SHARED VOTING POWER 56,400(1) 7 SOLE DISPOSITIVE POWER 130,000 8 SHARED DISPOSITIVE POWER 936,850(1) "
        "9 AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH REPORTING PERSON 1,066,850 "
        "11 PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW (9) 8.3%(2) "
        "12 TYPE OF REPORTING PERSON (SEE INSTRUCTIONS) IN "
        "1 NAME OF REPORTING PERSON S.S. OR I.R.S. IDENTIFICATION NO. OF ABOVE PERSON The Yacktman Funds, Inc.-36-3831621 "
        "-------------------------------------------------------------------------------- "
        "2 CHECK THE APPROPRIATE BOX IF A MEMBER OF A GROUP (SEE INSTRUCTIONS) (a)[ ] (b)[X] 3 SEC USE ONLY "
        "4 CITIZENSHIP OR PLACE OF ORGANIZATION Maryland 5 SOLE VOTING POWER 700,000 "
        "6 SHARED VOTING POWER -0- 7 SOLE DISPOSITIVE POWER -0- 8 SHARED DISPOSITIVE POWER -0- "
        "9 AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH REPORTING PERSON 700,000 "
        "11 PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW (9) 5.4% "
        "12 TYPE OF REPORTING PERSON (SEE INSTRUCTIONS) IV "
        "1 NAME OF REPORTING PERSON S.S. OR I.R.S. IDENTIFICATION NO. OF ABOVE PERSON Yacktman Asset Management Co. "
        "-------------------------------------------------------------------------------- "
        "2 CHECK THE APPROPRIATE BOX IF A MEMBER OF A GROUP (SEE INSTRUCTIONS) (a)[ ] (b)[X] 3 SEC USE ONLY "
        "4 CITIZENSHIP OR PLACE OF ORGANIZATION Illinois 5 SOLE VOTING POWER 56,400 "
        "6 SHARED VOTING POWER -0- 7 SOLE DISPOSITIVE POWER 936,850 8 SHARED DISPOSITIVE POWER -0- "
        "9 AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH REPORTING PERSON 936,850 "
        "11 PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW (9) 7.3% "
        "12 TYPE OF REPORTING PERSON (SEE INSTRUCTIONS) IA "
        "Item 1(a). Name of Issuer: Department 56, Inc."
    )

    def test_every_page_names_its_person(self):
        assert sec_13dg_text._cover_page_names(self.YACKTMAN) == [
            "Donald A. Yacktman", "The Yacktman Funds, Inc", "Yacktman Asset Management Co"]

    def test_the_filer_of_record_is_read_from_its_own_page(self):
        page = sec_13dg_text._cover_page_for(self.YACKTMAN, "YACKTMAN ASSET MANAGEMENT CO/IL")
        assert sec_13dg_text._parse_percent_from_text(page) == 7.3
        assert sec_13dg_text._parse_aggregate_from_text(page) == 936850
        assert sec_13dg_text._parse_reporter_type_from_text(page) is False

    def test_a_long_name_after_the_irs_line_is_read_whole(self):
        name = ("MARITAL TRUST I CREATED UNDER LEONARD MILLER AMENDED AND RESTATED REVOCABLE TRUST AGREEMENT "
                "DATED JUNE 8, 2001")
        text = ("1 NAMES OF REPORTING PERSONS I.R.S. IDENTIFICATION NOS. OF ABOVE PERSONS (ENTITIES ONLY) "
                + name + " 2 CHECK THE APPROPRIATE BOX 12 TYPE OF REPORTING PERSON OO "
                "1 NAMES OF REPORTING PERSONS I.R.S. IDENTIFICATION NOS. OF ABOVE PERSONS (ENTITIES ONLY) "
                "Stuart A. Miller 2 CHECK THE APPROPRIATE BOX 12 TYPE OF REPORTING PERSON IN")
        assert sec_13dg_text._cover_page_names(text) == [name, "Stuart A. Miller"]

    def test_a_header_member_finds_its_page(self):
        assert "IV" in sec_13dg_text._own_cover_page(self.YACKTMAN, "The Yacktman Funds, Inc.")
        assert sec_13dg_text._own_cover_page(self.YACKTMAN, "Yacktman Funds Trust") is None

    @pytest.mark.parametrize("shown, name", [
        # the I.R.S. line first, in the spellings EDGAR's filers used
        ("I.R.S. IDENTIFICATION NOS. OF ABOVE PERSONS (ENTITIES ONLY) MetHol OOO 2 CHECK THE", "MetHol OOO"),
        (". I.R.S. Identification Nos. of above persons (entities only). International Value Advisers, LLC 2. Check",
         "International Value Advisers, LLC"),
        ("I.R.S. Identification No(s). of above person(s) (entities only) Scale Venture Partners III, LP 26-3770726 2.",
         "Scale Venture Partners III, LP"),
        ("S.S. OR IRS IDENTIFICATION NO. OF ABOVE PERSON Jeffrey S. Lorberbaum 2. CHECK", "Jeffrey S. Lorberbaum"),
        ("OR I.R.S. IDENTIFICATION NO. OF ABOVE PERSON PointState Capital LP 2 CHECK", "PointState Capital LP"),
        ("S.S. OR I.R.S. IDENTIFICATION OF ABOVE PERSON Cruden Financial Services LLC 2 CHECK",
         "Cruden Financial Services LLC"),
        # what the filer writes behind the name
        ("S.S. OR I.R.S. IDENTIFICATION NO. OF ABOVE PERSON Janus Capital Corporation EIN #84-0765359 2. CHECK",
         "Janus Capital Corporation"),
        ("I.R.S. identification nos. of above persons (entities only) Gabelli Funds, LLC I.D. No . 13-4044523 2 Check",
         "Gabelli Funds, LLC"),
        ("I.R.S. Identification Nos. of Above Persons (Entities Only) Select Equity Group, Inc. (13-3669571) ----",
         "Select Equity Group, Inc"),
        ("I.R.S. IDENTIFICATION NOS. OF ABOVE PERSONS (ENTITIES ONLY) BAMCO INC /NY/ 161241537 2 CHECK", "BAMCO INC /NY/"),
        ('I.R.S. IDENTIFICATION NO. OF ABOVE PERSON (Entities Only). Tiger Global Private Investment Partners V, L.P. '
         '(" PIP V ") 2 CHECK', "Tiger Global Private Investment Partners V, L.P"),
        ("S.S. or I.R.S. IDENTIFICATION NO. OF ABOVE PERSON ------------- SAMUEL R. SHAPIRO -- 2. CHECK",
         "SAMUEL R. SHAPIRO"),
        ("I.R.S. IDENTIFICATION NOS. OF ABOVE PERSONS (ENTITIES ONLY) BERTELSMANN ASIA INVESTMENTS AG 16 CHECK THE",
         "BERTELSMANN ASIA INVESTMENTS AG"),
        ("I.R.S. Identification Nos. of above persons (entities only) Zto Hxl Holding Limited 2 the Appropriate Box if a Member",
         "Zto Hxl Holding Limited"),
        ("Texaco Inc. I.R.S. Employer Identification No. 74-1383447 2 CHECK", "Texaco Inc"),
        ("Sony Electronics Inc. IRS No. 94-1234567 2 CHECK", "Sony Electronics Inc"),
        # a rule of dashes or underscores, then row 2 without its number
        ("S.S. OR I.R.S. IDENTIFICATION NO. OF ABOVE PERSON Blackstone CCC Capital Partners L.P. --------- "
         "CHECK THE APPROPRIATE BOX", "Blackstone CCC Capital Partners L.P"),
        ("S.S. OR I.R.S. IDENTIFICATION NO. OF ABOVE PERSON Viking Global Performance LLC ________ CHECK THE APPROPRIATE BOX",
         "Viking Global Performance LLC"),
        # the label's other spellings, and what stands where there is no number (findings item 382)
        ("Allspring Global Investments, LLC (b) Tax ID 36-4863445 2. Check", "Allspring Global Investments, LLC"),
        ("Ivy Investment Management Company Tax ID No. 03-0481447 2. CHECK", "Ivy Investment Management Company"),
        ("Dimensional Fund Advisors LP (Tax ID: 30-0447847) 2 CHECK", "Dimensional Fund Advisors LP"),
        ("Van Den Berg Management TAX # 953017097 2 CHECK", "Van Den Berg Management"),
        ("Smith Barney Fund Management LLC Tax Identification No.: 13-2616913 2) Check", "Smith Barney Fund Management LLC"),
        ("Meramec Enterprise Holdings, LLC Fed.Tax ID # 43-1889021 2 Check", "Meramec Enterprise Holdings, LLC"),
        ("VEPF III FAF, L.P. (Federal Identification Number 26-1111111) 2 Check", "VEPF III FAF, L.P"),
        ("Atlantic Employers Insurance Company (I.R.S. ID #23-2173820) 2 CHECK", "Atlantic Employers Insurance Company"),
        ("Catalyst Fund, L.P. IRS ID No. 35-2240946 -----", "Catalyst Fund, L.P"),
        ("INVESCO Funds Group, Inc. IRS Number 84-0235630 2 Check", "INVESCO Funds Group, Inc"),
        ("Jane Roe I.R.S. I.D. No. 2 Check the Appropriate Box", "Jane Roe"),
        ("M&G Investment Funds (1) No I.R.S Identification Number ------", "M&G Investment Funds (1"),
        ("Caledonia (Private) Investments Pty Limited (no I.R.S. Identification Number) 2 CHECK", "Caledonia (Private) Investments Pty Limited"),
        ("I.R.S.Identification Nos. of above persons (entities only). FRAZIER HEALTHCARE II, L.P. 2 CHECK", "FRAZIER HEALTHCARE II, L.P"),
        ("I.R.S. INDENTIFICATION NOS. OF ABOVE PERSONS (ENTITIES ONLY) Huber Capital Management, LLC 2 CHECK", "Huber Capital Management, LLC"),
        ("Identification Nos. of above persons (entities only). Buckeye GP LLC 2 Check", "Buckeye GP LLC"),
        ("ALPHA CAPITAL LIMITED - Not Applicable 2 CHECK", "ALPHA CAPITAL LIMITED"), ("Jane Doe N/A 2. Check", "Jane Doe"),
        ("Madison West Associates Corp. I.R.S.Identification No.of Above Person 2 Check", "Madison West Associates Corp"),
        ("Example Capital LLC IRS Employer Identification No. 2 Check", "Example Capital LLC"), ("Example Capital LLC IRS # 13-3040307", "Example Capital LLC"),
        ("GIC Private Limited (None) 2 Check", "GIC Private Limited"), ("John Roe [See Item 2] 2 Check", "John Roe"),
        ("TCV III (GP) See Item 2 for identification of General Partner 2 Check", "TCV III (GP"),
        ("Microsoft Corporation (See Item 2) 2 Check", "Microsoft Corporation"),
        ("UBS Group AG (for the benefit and on behalf of the UBS Asset Management division of UBS Group AG (see Item 7)) 2 Check", "UBS Group AG"),
        ("BlackRock, Inc. (on behalf of its investment advisory subsidiaries - See Item 7) 2 Check", "BlackRock, Inc"),
        ("Allard Partners Management Limited This entity does not have a tax identification number 2 Check", "Allard Partners Management Limited"),
        # … none of which is a name's own word
        ("Vanguard Tax-Managed Fund (B), L.P. 2 Check", "Vanguard Tax-Managed Fund (B), L.P"), ("Jane Taxin 2 Check", "Jane Taxin"),
        ("Jane Tin Example 2 Check", "Jane Tin Example"), ("JANE TIN EXAMPLE 2 CHECK", "JANE TIN EXAMPLE"),
        ("IRSA Inversiones y Representaciones S.A. 2 Check", "IRSA Inversiones y Representaciones S.A"),
        ("Federal Insurance Company 2 Check", "Federal Insurance Company"), ("Telmex Trust No. F/0008 2 Check", "Telmex Trust No. F/0008"),
        # a tax number with a slip in it: a digit too many, the dash in the wrong place
        ("Allard Partners Limited 20/19383152 2. Check", "Allard Partners Limited"), ("Mangrove Capital 98-06252571 2 Check", "Mangrove Capital"),
        ("J.P. Morgan Partners (SBIC), LLC 13-337-6808 2 Check", "J.P. Morgan Partners (SBIC), LLC"),
        ("Midstream Fuel Service LLC 63 - 0695291 2 Check", "Midstream Fuel Service LLC"), ("Martin Resource LLC 76 - 0712096 2", "Martin Resource LLC"),
        ("ARIEL INVESTMENTS, LLC # 02-07124182 2 Check", "ARIEL INVESTMENTS, LLC"), ("Example Family Trust – 77--6200629 2 Check", "Example Family Trust"),
        ("CAUSEWAY CAPITAL MANAGEMENT LLC, TIN # 95-486180 2 Check", "CAUSEWAY CAPITAL MANAGEMENT LLC,"),
        ("State Street Research & Management Company #13-31424135 2 Check", "State Street Research & Management Company"),
        ("Neuberger Berman Group LLC 61-1591182Â 2 Check", "Neuberger Berman Group LLC"),
        # … and a date or a number that is the name's own
        ("The Example Living Trust, dated 10/1/03 2 Check", "The Example Living Trust, dated 10/1/03"),
        ("Example 2012 Irrevocable Trust U/T/A DTD 12/21/2012 2 Check", "Example 2012 Irrevocable Trust U/T/A DTD 12/21/2012"),
        ("Texas 8-26-22 H Company LP 2 Check", "Texas 8-26-22 H Company LP"), ("4280661 Canada Inc. 2 Check", "4280661 Canada Inc"),
        # the name first, as before
        (": Berkshire Hathaway Inc. S.S. or I.R.S. Identification No. 2 Check", "Berkshire Hathaway Inc"),
        ("Warren E. Buffett 2 Check the appropriate box", "Warren E. Buffett"),
        # a table in the body that heads a column with the label is no page
        ("Date of Transaction Amount of Securities Price Per Share ($) Icahn Partners LP 02/28/2022", ""),
        ("Sole Voting Power Shared Voting Power Highland Capital Management, L.P. (1) 841,762.93", ""),
    ])
    def test_the_name_on_a_page(self, shown, name):
        assert sec_13dg_text._page_name(shown) == name


class TestOldCoverPagesWriteZeroInWords:
    """Pre-2024 covers write zero as "NONE", "-0-" or "—0—", and a filer with
    nothing in a row sometimes leaves the cell empty. The row parser skipped
    those and took the next digits it saw — the NEXT ROW'S NUMBER. Berkshire
    Hathaway's Activision 13G stored 8 shares, Citadel's Tesla 13G 6 shares.
    Texts are the real covers, condensed.
    """

    BERKSHIRE = ("5 SOLE VOTING POWER NONE 6 SHARED VOTING POWER 52,717,075 shares of Common Stock "
                 "7 SOLE DISPOSITIVE POWER NONE 8 SHARED DISPOSITIVE POWER 52,717,075 shares of Common Stock "
                 "9 AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH REPORTING PERSON 52,717,075 shares of Common Stock "
                 "11 PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW 9 6.7%")
    DEER = ("5. SOLE VOTING POWER 3,328,253* 6. SHARED VOTING POWER —0— "
            "7. SOLE DISPOSITIVE POWER 3,328,253* 8. SHARED DISPOSITIVE POWER —0— "
            "9. AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH REPORTING PERSON 3,328,253*")
    CITADEL = ("5. SOLE VOTING POWER 0 6. SHARED VOTING POWER 7,675,822 shares "
               "7. SOLE DISPOSITIVE POWER 0 8. SHARED DISPOSITIVE POWER See Row 6 above. "
               "9. AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH REPORTING PERSON See Row 6 above.")
    EMPTY = ("5 SOLE VOTING POWER 6 SHARED VOTING POWER 1,234,567 "
             "7 SOLE DISPOSITIVE POWER 8 SHARED DISPOSITIVE POWER 1,234,567")

    def test_none_is_zero_not_the_next_rows_number(self):
        from app.scraper.sec_13dg_text import _parse_power_rows
        from app.scraper.sec_13dg_xml import _shares_held
        rows = _parse_power_rows(self.BERKSHIRE)
        assert rows == {"sole_voting": 0, "shared_voting": 52_717_075,
                        "sole_dispositive": 0, "shared_dispositive": 52_717_075}
        assert _shares_held(rows, 52_717_075) == 52_717_075

    def test_dashed_zero_and_the_bozano_number_of_minus_zero_minus(self):
        from app.scraper.sec_13dg_text import _parse_power_rows
        assert _parse_power_rows(self.DEER) == {"sole_voting": 3_328_253, "shared_voting": 0,
                                                "sole_dispositive": 3_328_253, "shared_dispositive": 0}
        bozano = "5 SOLE VOTING POWER NUMBER OF -0- SHARES 6 SHARED VOTING POWER BENEFICIALLY OWNED BY 75,133,609"
        assert _parse_power_rows(bozano) == {"sole_voting": 0, "shared_voting": 75_133_609}

    def test_a_reference_to_another_row_copies_that_row(self):
        from app.scraper.sec_13dg_text import _parse_power_rows
        from app.scraper.sec_13dg_xml import _shares_held
        rows = _parse_power_rows(self.CITADEL)
        assert rows["shared_dispositive"] == 7_675_822
        assert _shares_held(rows, None) == 7_675_822

    def test_an_empty_cell_is_absent_not_a_count(self):
        from app.scraper.sec_13dg_text import _parse_power_rows
        assert _parse_power_rows(self.EMPTY) == {"shared_voting": 1_234_567,
                                                 "shared_dispositive": 1_234_567}


class TestACoverCellHoldsItsCountOrNone:
    """Findings item 288: 13 holdings stored a row number, an item number or a
    percentage as their share count. Texts are the real covers, condensed."""

    #: Microsoft on FairMarket, 0001032210-02-000214: a table in plain text sets each
    #: row's NUMBER under its label, behind a word of the side caption — 15 shares
    #: were stored, rows 7 + 8, and no aggregate
    MICROSOFT = ("SOLE VOTING POWER 5 NUMBER OF 1,010,800 SHARES ----------- SHARED VOTING POWER BENEFICIALLY 6 "
                 "OWNED BY -0- ----------- EACH SOLE DISPOSITIVE POWER 7 REPORTING 1,010,800 PERSON ----------- "
                 "SHARED DISPOSITIVE POWER WITH: 8 -0- ----------- AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH "
                 "REPORTING PERSON 9 1,010,800 ----------- CHECK IF THE AGGREGATE AMOUNT IN ROW (9) EXCLUDES "
                 "CERTAIN SHARES 10 [_] ----------- PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW (9) 11 3.48%")
    #: … and on Thomson Multimedia, 0001032210-02-000209: the last cell empty, a rule under it
    THOMSON = ("Sole Voting Power 5 Number of 11,935,330 Shares ----------- Shared Voting Power Beneficially 6 "
               "Owned by -0- ----------- Each Sole Dispositive Power 7 Reporting 11,935,330 Person ----------- "
               "Shared Dispositive Power With 8 ------------------------ Aggregate Amount Beneficially Owned by "
               "Each Reporting Person 9 11,935,330 -----------")
    #: … and on Korea Thrunet, 0001032210-01-500077: the numbers with a dot
    THRUNET = ("Sole Dispositive Power 7. Reporting 7,542,858 Person ----------- Shared Dispositive Power With: 8. -0- "
               "----------- Aggregate Amount Beneficially Owned by Each Reporting Person 9. 7,542,858 -----------")
    #: Chevron on ARKHAN Corp, 0000950123-11-019806: 4 shares were stored
    CHEVRON = ("7 SOLE VOTING POWER NUMBER OF See Item 4 SHARES 8 SHARED VOTING POWER BENEFICIALLY OWNED BY 0 EACH "
               "9 SOLE DISPOSITIVE POWER REPORTING PERSON See Item 4 WITH 10 SHARED DISPOSITIVE POWER 0 "
               "11 AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH REPORTING PERSON See Item 4 "
               "12 CHECK IF THE AGGREGATE AMOUNT IN ROW (11) EXCLUDES CERTAIN SHARES o")
    #: AXA Financial on AllianceBernstein Holding, 0001193125-18-129393: 5 shares beside an aggregate
    AXA = ("7 SOLE VOTING POWER See Item 5 8 SHARED VOTING POWER 9 SOLE DISPOSITIVE POWER See Item 5 "
           "10 SHARED DISPOSITIVE POWER 11 AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH REPORTING PERSON "
           "1,444,356 - See Item 5 12 CHECK IF THE AGGREGATE AMOUNT IN ROW (11) EXCLUDES CERTAIN SHARES")
    #: UBS on Baidu, 0001362310-09-001998: 5 shares
    UBS = ("5 SOLE VOTING POWER Less than 5% 6 SHARED VOTING POWER 0 7 SOLE DISPOSITIVE POWER REPORTING PERSON "
           "Less than 5% WITH: 8 SHARED DISPOSITIVE POWER 0 9 AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH "
           "REPORTING PERSON Less than 5% 10 CHECK IF THE AGGREGATE AMOUNT IN ROW (9) EXCLUDES CERTAIN SHARES")
    #: CNH Partners on Sierra Pacific Resources, 0001085146-06-000047: 7 shares
    CNH = ("6. Shared Voting Power 7.25% Convertible Notes which are convertible into 1,376,847 shares of Common "
           "Stock 7. Sole Dispositive Power 8. Shared Dispositive Power 7.25% Convertible Notes which are "
           "convertible into 1,376,847 shares 9. Aggregate Amount Beneficially Owned by Each Reporting Person "
           "7.25% Convertible Notes which are convertible into 1,376,847 shares of Common Stock")
    #: Mirae on Baidu, 0001171520-09-000115: the digits typed apart — 1 share
    MIRAE = ("7 SOLE DISPOSITIVE POWER REPORTING PERSON WITH ----------- 8 SHARED DISPOSITIVE POWER 1, 258 , 920 "
             "----------- 9 AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH REPORTING PERSON 1, 258 , 920 -----------")

    @pytest.mark.parametrize("cover, rows, aggregate", [
        (MICROSOFT, {"sole_voting": 1_010_800, "shared_voting": 0, "sole_dispositive": 1_010_800,
                     "shared_dispositive": 0}, 1_010_800),
        (THOMSON, {"sole_voting": 11_935_330, "shared_voting": 0, "sole_dispositive": 11_935_330}, 11_935_330),
        (THRUNET, {"sole_dispositive": 7_542_858, "shared_dispositive": 0}, 7_542_858),
        (CHEVRON, {"shared_voting": 0, "shared_dispositive": 0}, None),
        (AXA, {}, 1_444_356),
        (UBS, {"shared_voting": 0, "shared_dispositive": 0}, None),
        (CNH, {}, None),
        (MIRAE, {"shared_dispositive": 1_258_920}, 1_258_920),
    ])
    def test_the_cell_is_read_not_what_stands_before_it(self, cover, rows, aggregate):
        from app.scraper.sec_13dg_text import _parse_aggregate_from_text, _parse_power_rows
        assert _parse_power_rows(cover) == rows
        assert _parse_aggregate_from_text(cover) == aggregate

    def test_the_count_that_is_stored(self):
        from app.scraper.sec_13dg_text import _parse_aggregate_from_text, _parse_power_rows
        from app.scraper.sec_13dg_xml import _shares_held
        for cover, shares in ((self.MICROSOFT, 1_010_800), (self.AXA, 1_444_356), (self.CHEVRON, None), (self.CNH, None)):
            assert _shares_held(_parse_power_rows(cover), _parse_aggregate_from_text(cover), in_group=False) == shares

    def test_a_small_count_in_its_cell_stays_a_count(self):
        # three auction-rate preferred shares are three shares; a number below the
        # rows' own (5–14) is never a row number
        from app.scraper.sec_13dg_text import _parse_power_rows
        assert _parse_power_rows("6 SHARED VOTING POWER 3 7 SOLE DISPOSITIVE POWER 0 8 SHARED DISPOSITIVE POWER 3 "
                                 "9 AGGREGATE AMOUNT") == {"shared_voting": 3, "sole_dispositive": 0, "shared_dispositive": 3}
        # … and a count of 25 shares behind its row number is 25
        assert _parse_power_rows("SOLE VOTING POWER 5 NUMBER OF 25 SHARES --- SHARED VOTING POWER") == {"sole_voting": 25}


class TestTypeCodes:
    """Findings item 21 (c): HC is a holding company or a control person."""

    def test_the_codes(self):
        from app.scraper.sec_13dg_text import _individual_by_code
        assert _individual_by_code("IN") is True
        assert _individual_by_code("IA") is False
        assert _individual_by_code("HC") is None             # the name decides
        assert _individual_by_code("HC, CO") is False        # a definite code beside it decides
        assert _individual_by_code("hc") is None
        assert _individual_by_code(None) is None and _individual_by_code("") is None

    @pytest.mark.parametrize("box, individual", [
        # findings item 177: Creative Planning's 13G of 2020-01-30 writes the type out
        ("12 Type of Reporting Person (See Instructions) Investment Adviser Page 2 of 5", False),
        ("12 TYPE OF REPORTING PERSON: Investment Advisor", False),
        ("14 TYPE OF REPORTING PERSON (SEE INSTRUCTIONS) Individual", True),
        ("12 TYPE OF REPORTING PERSON* Corporation", False),
        ("12 Type of Reporting Person Limited Partnership", False),
        ("12 Type of Reporting Person Broker-Dealer", False),
        ("12 Type of Reporting Person Limited Liability Company", False),
        # a holding company or control person says nothing, as the code HC does not
        ("12 Type of Reporting Person Parent Holding Company", None),
        # only the words that open the box: prose further on is not the type
        ("12 Type of Reporting Person (See Instructions) Item 1. Name of the corporation", None),
        ("the type of reporting person is stated by each individual below", None),
        # a code wins over words that follow it
        ("12 TYPE OF REPORTING PERSON IA Individual accounts", False),
    ])
    def test_the_type_written_out_is_read(self, box, individual):
        from app.scraper import sec_13dg_text
        assert sec_13dg_text._parse_reporter_type_from_text(box) is individual

    def test_a_cover_page_hc_says_nothing_either_way(self):
        from app.scraper import sec_13dg_text
        assert sec_13dg_text._parse_reporter_type_from_text("12 TYPE OF REPORTING PERSON HC ") is None
        assert sec_13dg_text._parse_reporter_type_from_text("12 TYPE OF REPORTING PERSON HC, CO ") is False
        # the prose after the box is not a second code
        assert sec_13dg_text._parse_reporter_type_from_text(
            "12 TYPE OF REPORTING PERSON CO in the aggregate") is False

    @pytest.mark.parametrize("box, individual", [
        # findings item 185: five companies read with no type and stored as
        # people by the shape of their names. The boxes are the filings' own.
        # American Express Co, 13G 0000004962-23-000032; Harris Foundation
        ("12 TYPE OF REPORTING PERSON (SEE INSTRUCTIONS) CO (1) Based on 343,874,888 shares of the Issuer", False),
        # ETF Series Solutions, 13G 0001185185-20-000599
        ("12 TYPE OF REPORTING PERSON (see instructions) IV CUSIP No. 590479135 13G Page 3 of 6", False),
        # Vanguard Specialized Funds, 13G/A 0000932471-19-002211: an investment company
        ("12 TYPE OF REPORTING PERSON IV SECURITIES AND EXCHANGE COMMISSION Washington, D.C. 20549", False),
        # Carmignac Gestion, 13G 0000945621-19-000059: a non-U.S. institution
        ("12 Type of Reporting Person FI CUSIP No. 587733R102 Page 3 of 5 Pages Item 1.", False),
        ("12 TYPE OF REPORTING PERSON CP ", False),                      # a church plan
        ("14 Type of Reporting Persons (See Instructions) PN ", False),  # the 13D's plural
        ("14 Type of Reporting Person (See Instructions) HC, CO (1) Holders of Class A", False),
        ("14 TYPE OF REPORTING PERSON (SEE INSTRUCTIONS) IN (1) Includes", True),
        # Marxe and Greenhouse share one cover page (0001044321-12-000130):
        # the box speaks of both, the filer record is both names
        ("12 Type of Reporting Person (See Instructions): IA, IN * This is a joint filing by Austin W. Marxe", None),
    ])
    def test_the_code_after_see_instructions_and_the_missing_codes(self, box, individual):
        from app.scraper import sec_13dg_text
        assert sec_13dg_text._parse_reporter_type_from_text(box) is individual

    def test_in_beside_an_entity_code_decides_nothing(self):
        from app.scraper.sec_13dg_text import _individual_by_code
        assert _individual_by_code("IA, IN") is None
        assert _individual_by_code("IN/CO") is None
        assert _individual_by_code("IN, HC") is True     # HC says nothing, IN stands alone
        assert _individual_by_code("IN, IN") is True
        assert _individual_by_code("IA, CO") is False

    def test_the_code_itself_is_handed_on(self):
        from app.scraper.sec_13dg_text import _reporter_type_code
        assert _reporter_type_code("14 Type of Reporting Person (See Instructions) HC, CO (1)") == "HC, CO"
        assert _reporter_type_code("12 TYPE OF REPORTING PERSON: Investment Advisor") == "IA"
        assert _reporter_type_code("12 Type of Reporting Persons Limited Partnership") == "PN"
        assert _reporter_type_code("no box at all") is None

    def test_dondero_on_nexpoints_13d_is_left_to_the_name(self):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_13dg_xml, sec_client, sec_filer
        xml = {"filer_cik": "0001228922", "issuer_cik": "0001620393", "issuer_name": "NexPoint",
               "schedule": "13D", "persons": [
                   {"name": "DONDERO JAMES D", "cik": "0001228922", "type_code": "HC", "percent": 20.0},
                   {"name": "DONDERO NANCY MARIE", "cik": None, "type_code": "IN", "percent": 1.0}]}
        atom = test_sec_13dg.TestStructuredScrapeEndToEnd.ATOM.replace("SCHEDULE 13G", "SCHEDULE 13D/A")
        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, {})), \
             patch.object(sec_13dg_xml, "_fetch_13dg_xml", return_value=xml), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("NexPoint", "1620393")
        assert res[0]["investor_name"].lower() == "dondero james d"
        assert res[0]["is_individual"] is None
        assert [g["type_code"] for g in res[0]["group_members"]] == ["IN"]


class TestThirteenGCoFilersAreAFamilyNotABloc:
    """Seven of the eleven pre-2024 13G rows on dev read "stake unknown, bloc
    X%": the text path assumed every filer might be in a group, and a 13G
    family (Berkshire + Buffett + subsidiaries; Sequoia's four funds) reports
    sole dispositive 0 exactly like a 13D bloc member. A 13G is passive by
    definition, so its co-filers never make a bloc; a 13D's still do.
    """

    def test_the_rule(self):
        from app.scraper.sec_13dg_text import _co_filers_form_a_bloc
        assert _co_filers_form_a_bloc("SC 13D", 3) is True
        assert _co_filers_form_a_bloc("SCHEDULE 13D/A", 2) is True
        assert _co_filers_form_a_bloc("SC 13G", 10) is False
        assert _co_filers_form_a_bloc("SCHEDULE 13G/A", 4) is False
        assert _co_filers_form_a_bloc("SC 13D", 1) is False
        assert _co_filers_form_a_bloc("SC 13D", 0) is True, "unknown count stays conservative"

    def test_a_13g_family_member_keeps_its_reported_stake(self):
        from app.scraper.sec_13dg_xml import _stake_from_person
        person = {"name": "Berkshire Hathaway Inc", "sole_voting": 0,
                  "shared_voting": 52_717_075, "sole_dispositive": 0,
                  "shared_dispositive": 52_717_075, "aggregate": 52_717_075, "percent": 6.7}
        family = {"comment_text": "", "schedule": "13G",
                  "persons": [person, {"name": "Warren E. Buffett"}, {"name": "National Indemnity Co"}]}
        assert _stake_from_person(family, person) == (6.7, None)
        group = {**family, "schedule": "13D"}
        assert _stake_from_person(group, person) == (None, 6.7)

    def test_the_parsed_xml_says_which_schedule_it_is(self):
        from app.scraper.sec_13dg_xml import _parse_13dg_xml
        assert _parse_13dg_xml(_fixture("13g_vanguard.xml"))["schedule"] == "13G"
        assert _parse_13dg_xml(_fixture("13ga_wellington.xml"))["schedule"] == "13G"

    def test_end_to_end_berkshire_over_activision(self):
        # Ten cover pages, zero written as NONE. Stored before: stake None,
        # "bloc" 6.7%, 8 shares.
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        atom = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry><category term="SC 13G"/><content type="text/xml">
            <filing-href>https://x.test/i.htm</filing-href>
            <filing-date>2023-02-14</filing-date>
            <accession-number>0001193125-23-038333</accession-number>
            <file-number>005-00001</file-number>
          </content></entry>
        </feed>"""
        index = ('<span class="companyName">BERKSHIRE HATHAWAY INC (Filed by)</span>'
                 '<a href="x">CIK=0001067983</a>'
                 '<table><tr><td><a href="/Archives/edgar/data/718877/d415358dsc13g.htm">d</a></td>'
                 '<td>SC 13G</td></tr></table>')
        page = ("CUSIP No. 00507V109 1 NAMES OF REPORTING PERSONS {name} 2 CHECK THE APPROPRIATE BOX "
                "IF A MEMBER OF A GROUP 4 CITIZENSHIP OR PLACE OF ORGANIZATION Delaware "
                + TestOldCoverPagesWriteZeroInWords.BERKSHIRE.replace("52,717,075", "{n}").replace("6.7%", "{pct}")
                + " 12 TYPE OF REPORTING PERSON {code} ")
        # The subsidiary "Berkshire Hathaway International Insurance Ltd." shares
        # both significant tokens with the filer and once outscored the parent.
        doc = ("Activision Blizzard, Inc. (Name of Issuer) Common Stock, par value $0.000001 "
               "(Title of Class of Securities) "
               + page.format(name="Warren E. Buffett", n="52,717,075", pct="6.7%", code="IN")
               + page.format(name="Berkshire Hathaway Inc.", n="52,717,075", pct="6.7%", code="HC, CO")
               + page.format(name="National Indemnity Company", n="42,000,000", pct="5.3%", code="IC, CO")
               + page.format(name="Berkshire Hathaway International Insurance Ltd.", n="368,000", pct="0.1%", code="IC, CO")
               + "based on a total of 782,626,000 shares issued and outstanding.")
        pages = {"https://x.test/i.htm": index,
                 "https://www.sec.gov/Archives/edgar/data/718877/d415358dsc13g.htm": doc}
        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("Activision Blizzard, Inc.", "718877")
        assert len(res) == 1
        row = res[0]
        assert row["is_individual"] is False
        assert row["stake_percent"] == 6.7 and row["bloc_percent"] is None
        assert row["shares"] == 52_717_075
        assert row["shares_outstanding"] == 782_626_000


class TestDateOfEvent:
    """The day a cover states the position as of. The count and the
    percentage are true on that day; the filing date is when it was said."""

    def test_both_written_forms(self):
        from app.scraper.sec_13dg_text import _event_date
        assert _event_date("02/07/2025") == "2025-02-07"
        assert _event_date("3/1/2020") == "2020-03-01"
        assert _event_date("March 10, 2020") == "2020-03-10"
        assert _event_date("Sept. 3 2019") == "2019-09-03"
        assert _event_date("Se. 3, 2019") is None                  # not a month we read: no guess
        assert _event_date("Decmeber 31, 2017") is None
        assert _event_date("September 3 2019") == "2019-09-03"

    def test_nothing_is_guessed(self):
        from app.scraper.sec_13dg_text import _event_date
        for bad in (None, "", "02/30/2025", "2025-02-07", "13/01/2025", "Q1 2025"):
            assert _event_date(bad) is None

    def test_the_structured_schedules_carry_it(self):
        from app.scraper.sec_13dg_xml import _parse_13dg_xml
        assert _parse_13dg_xml(_fixture("13d_altria_abinbev.xml"))["event_date"] == "2025-02-07"
        # a 13G names it differently, and for a passive filer it is a quarter-end
        assert _parse_13dg_xml(_fixture("13g_vanguard.xml"))["event_date"] == "2026-03-31"

    def test_an_html_cover_carries_it(self):
        from app.scraper.sec_13dg_text import _parse_event_date_from_text
        cover = ("<p>Ordinary Shares, without nominal value</p><p>(Title of Class of Securities)</p>"
                 "<p>March&nbsp;10, 2020</p><p>(Date of Event Which Requires Filing of this Statement)</p>")
        assert _parse_event_date_from_text(cover) == "2020-03-10"
        assert _parse_event_date_from_text("12/31/2019 (Date of Event which Requires Filing "
                                           "of this Statement)") == "2019-12-31"
        assert _parse_event_date_from_text("no cover here") is None

    @pytest.mark.parametrize("cover, day", [
        # a typed cover rules off each answer: Water Island on Anaren (0001135428-15-000061)
        ("032744104 - ------------------------------------------- (CUSIP Number) 12/31/2014 - "
         "------------------------------------------- (Date of Event Which Requires Filing of this Statement)",
         "2014-12-31"),
        # BlackRock on Apollo Global Management (0000834237-22-007118)
        ("(CUSIP Number) December 31, 2021 -------------------------------------------------------- "
         "(Date of Event Which Requires Filing of this Statement)", "2021-12-31"),
        # Sony on TiVo: underscores and equal signs rule as well
        ("June 9, 2000 ____________ (Date of Event Which Requires Filing of this Statement)", "2000-06-09"),
        ("July 2, 2001 ============ (Date of Event which Requires Filing of this Statement)", "2001-07-02"),
        # a cover of "label: value" lines: Janus Henderson on Access National (0001274173-19-000084)
        ("CUSIP Number: 004337101 Date of Event Which Requires Filing of this Statement: 12/31/2018 "
         "Check the appropriate box", "2018-12-31"),
        ("(Date of Event Which Requires Filing of this Statement): March 3, 2015", "2015-03-03"),
        # … or the caption first and the date under it: Vanguard on Sirius XM (0000932471-24-001217)
        ("Common Stock (CUSIP Number) 829933100 (Date of Event Which Requires Filing of this Statement) "
         "September 30, 2024 Check the appropriate box", "2024-09-30"),
        ("(CUSIP Number) (Date of Event which Requires Filing of this Statement December 31, 2016 --- Check", "2016-12-31"),
        # with a date on either side the one above is the answer
        ("December 31, 2019 (Date of Event which Requires Filing of this Statement) February 14, 2020 Check", "2019-12-31"),
        # a law firm's covers name the day of the filing, and in brackets the day of the event
        ("Notices and Communications) May 7, 2024 (May 6, 2024) (Date of Event which Requires Filing of this Statement)",
         "2024-05-06"),
    ])
    def test_a_typed_cover_carries_it(self, cover, day):
        """Findings item 271: the rule under an answer and the caption used as a label."""
        from app.scraper.sec_13dg_text import _parse_event_date_from_text
        assert _parse_event_date_from_text(cover) == day

    @pytest.mark.parametrize("cover", [
        # words between the date and its caption: the date belongs to something else
        "filed on March 3, 2015 by the persons named in the (Date of Event Which Requires Filing of this Statement)",
        # the caption is followed by the next row's text, not by the date
        "(Date of Event Which Requires Filing of this Statement) Check the box 12/31/2018",
        # a date that is none
        "02/30/2018 ---------- (Date of Event Which Requires Filing of this Statement)",
        "December 31, 20220 (Date of Event Which Requires Filing of this Statement)",
        "(Date of Event Which Requires Filing of this Statement): December 31, 20220",
        "13/31/15 (Date of Event Which Requires Filing of this Statement)",
        # the bracket is that of a note on the shares
        "the supplement dated as of February 8, 2018) (Date of Event which Requires Filing of this Statement)",
        "Calendar Year 2016 (Date of Event Which Requires Filing of this Statement) Check",
        "February 2023 (Date of Event Which Requires Filing of This Statement) If",
        "N/A (Date of Event Which Requires Filing of this Statement) Check",
        "December 31, 20 (Date of Event Which Requires Filing of this Statement) Check",
        # the end of a number is no date
        "(CUSIP Number) 874039-10-0 (Date of Event Which Requires Filing of this Statement) Check",
        "Contract No. 8809-10-21 (Date of Event Which Requires Filing of this Statement) Check",
        # … and what stands far behind the caption is not its answer
        "(Date of Event Which Requires Filing of this Statement Check the appropriate box to designate the rule 12/31/2018",
    ])
    def test_a_date_that_is_not_the_caption_s_is_not_read(self, cover):
        from app.scraper.sec_13dg_text import _parse_event_date_from_text
        assert _parse_event_date_from_text(cover) is None

    @pytest.mark.parametrize("written, day", [
        ("DECEMBER 31,2012", "2012-12-31"), ("November 30 , 2022", "2022-11-30"), ("December 31, 200 6", "2006-12-31"),
        ("December 31 st , 2019", "2019-12-31"), ("Apr 17th,2024", "2024-04-17"), ("August5, 2024", "2024-08-05"),
        ("Jan 31, 2024", "2024-01-31"), ("Sept. 5, 2008", "2008-09-05"),
        ("30th April 2016", "2016-04-30"), ("14 December 2018", "2018-12-14"), ("31-Dec-20", "2020-12-31"),
        ("12/31/15", "2015-12-31"), ("3/7/03", "2003-03-07"), ("12/31/97", "1997-12-31"), ("12-31-2019", "2019-12-31"),
        ("December 31, 2023**", "2023-12-31"), ("April 21, 2023†", "2023-04-21"), ("September 30, 2020 (1)", "2020-09-30"),
        ("December 20, 2022 1", "2022-12-20"),
    ])
    def test_the_spellings_of_a_date_above_its_caption(self, written, day):
        from app.scraper.sec_13dg_text import _parse_event_date_from_text
        for cover in (f"(CUSIP Number) {written} (Date of Event Which Requires Filing of this Statement) Check",
                      f"(CUSIP Number) ___{written}___ (Date of Event Which Requires Filing of this Statement) Check",
                      f"(CUSIP Number) {written} - ------------ (Date of Event Which Requires Filing of this Statement) Check"):
            assert _parse_event_date_from_text(cover) == day

    @pytest.mark.parametrize("caption", [
        "(Date of Event to Which This Filing Relates)", "(Date of Event That Requires Filing of this Statement)",
        "(Date of Event, which Requires Filing of this Statement)", "(Date of Events Which Require Filing of this Statement)",
        "(Date of Event(s) Which Require(s) Filing of this Statement)", "(Date of Event)",
    ])
    def test_the_wordings_of_the_caption(self, caption):
        from app.scraper.sec_13dg_text import _parse_event_date_from_text
        assert _parse_event_date_from_text(f"(CUSIP Number) April 11, 2016 {caption} Check the box") == "2016-04-11"

    def test_the_filer_side_holding_carries_it(self):
        from unittest.mock import patch
        from app.scraper import sec_13dg_xml, sec_holdings
        xml = sec_13dg_xml._parse_13dg_xml(_fixture("13g_vanguard.xml"))
        with patch.object(sec_13dg_xml, "_fetch_13dg_xml", return_value=xml):
            parsed = sec_holdings._parse_holding_filing("0000102909", "0000000000-26-000001")
        assert parsed["event_date"] == "2026-03-31"


class TestWhenAHoldingBegan:
    """The scrape reads each holder's NEWEST filing; its date written as a
    stated start made a holder since 2005, first scraped in 2026, "since
    2026". An original schedule states the start; an amendment bounds it."""

    def test_the_rule(self):
        from app.scraper.sec_13dg_text import _stake_start
        assert _stake_start("SCHEDULE 13G", "2026-03-31", "2026-04-20") == ("2026-03-31", None)
        assert _stake_start("SC 13D", None, "2019-05-02") == ("2019-05-02", None)
        assert _stake_start("SCHEDULE 13G/A", "2025-12-31", "2026-02-10") == ("2025-12-31", "amendment")
        assert _stake_start("SC 13D/A", None, "2020-03-10") == ("2020-03-10", "amendment")
        assert _stake_start("SC 13D/A", None, None) == (None, None)

    def test_the_scrape_result_carries_it(self):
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
        assert (res[0]["since"], res[0]["since_basis"]) == ("2026-03-31", None)


class TestDottedAndGermanFormsInTheIssuerCheck:
    """Findings items 12 and 13: the issuer check's tokens and the ticker key."""

    def test_tokens(self):
        from app.scraper.sec_13dg_text import _significant_tokens
        assert _significant_tokens("Blackstone L.P.") == {"blackstone"}
        assert _significant_tokens("Henkel AG & Co. KGaA") == {"henkel"}
        assert _significant_tokens("KG Mobility Corp") == {"kg", "mobility"}

    def test_ticker_key(self):
        assert _ticker_normalize("Siemens Beteiligungen GmbH & Co. KG") == "siemens beteiligungen"
        assert _ticker_normalize("Merck KGaA") == "merck"


class TestAVotingPactOrAJointFiling:
    """Findings item 103 (the user's rule of 2026-11-11): a joint 13D is a
    voting group only when it names an agreement over the votes; the rest —
    a parent with its subsidiaries, a family with its trusts — file together
    as Rule 13d-1(k) allows and are one holding. Of the 44 joint 13Ds behind
    dev's 27 groups, two name one: AB InBev's and the New York Times'."""

    def test_an_agreement_named_makes_the_co_filers_a_pact(self):
        from app.scraper.sec_13dg_text import _is_voting_pact
        brc = "<item6>The Reporting Persons are parties to the Voting Agreement</item6><memberOfGroup>a</memberOfGroup>"
        nyt = "the 1997 Trust … a Stockholders' Agreement … group within the meaning of Rule 13d-5"
        trust = "the shares are held in a voting trust"
        for text in (brc, nyt, trust):
            assert _is_voting_pact("SCHEDULE 13D/A", 8, text) is True, text

    def test_a_family_without_an_agreement_is_a_joint_filing(self):
        from app.scraper.sec_13dg_text import _is_voting_pact
        # Berkshire on DaVita: (a) ticked, but no agreement over the votes
        berkshire = "<memberOfGroup>a</memberOfGroup> National Indemnity Company is a wholly-owned subsidiary"
        assert _is_voting_pact("SCHEDULE 13D/A", 8, berkshire) is False

    def test_only_a_13d_with_co_filers_can_be_a_pact(self):
        from app.scraper.sec_13dg_text import _is_voting_pact
        assert _is_voting_pact("SCHEDULE 13G/A", 4, "a Voting Agreement") is False
        assert _is_voting_pact("SCHEDULE 13D", 1, "a Voting Agreement") is False

    def test_everyone_disclaiming_a_group_is_no_pact(self):
        # News Corp's Murdoch family trust names a stockholders agreement and
        # ticks (b) for every reporting person
        from app.scraper.sec_13dg_text import _group_boxes, _is_voting_pact
        xml = "a Stockholders Agreement" + "<memberOfGroup>b</memberOfGroup>" * 4
        assert _group_boxes(xml) == ["b"] * 4 and _is_voting_pact("SCHEDULE 13D", 4, xml) is False
        text = ("2. CHECK THE APPROPRIATE BOX IF A MEMBER OF A GROUP (a) ☐ (b) ☒ ... "
                "2. Check the Appropriate Box if a Member of a Group (a) [X] (b) [ ] a Voting Agreement")
        assert _group_boxes(text) == ["b", "a"] and _is_voting_pact("SC 13D", 2, text) is True

    def test_the_statement_says_which_one_it_is(self):
        # the record carries the flag the writer draws by; the stake split stays
        from app.scraper import sec_13dg_xml
        raw = _fixture("13da_brc_abinbev_2026.xml")
        assert sec_13dg_xml._parse_13dg_xml(raw)["raw_text"] == raw


class TestThePersonAsTheDocumentWritesThem:
    """findings item 184: the cover page of an older 13D/G, the signature of a
    structured one, spell the filer as the name is spoken."""

    @pytest.mark.parametrize("filer, written, own", [
        ("ICAHN CARL C", ["Carl C. Icahn", "Icahn Capital LP"], "Carl C. Icahn"),
        ("GATES MELINDA FRENCH", ["Melinda French Gates"], "Melinda French Gates"),
        ("Baudis Pavel", ["Pavel Baudiš"], "Pavel Baudiš"),
        # an initial more or less is still the same person
        ("ROBOTTI ROBERT", ["Robert E. Robotti", "Robotti & Company, LLC"], "Robert E. Robotti"),
        ("Evans Craig E", ["Craig Evans", "Julia Song"], "Craig Evans"),
        # the exact words win over a looser match
        ("SMITH JOHN A", ["John Smith", "John A. Smith"], "John A. Smith"),
        # a footnote's mark is no part of a name, and two marks are no two spellings; a cover's
        # names come without the bracket at their end (`_page_name`)
        ("EXAMPLE RICHARD", ["Jane A. Example (1", "Richard J. Example (1"], "Richard J. Example"),
        ("Example Daniel", ["Daniel Example*", "Daniel Example (2)"], "Daniel Example"),
        ("EXAMPLE ROBERT I", ["Robert I. Example (i"], "Robert I. Example"),
        # a second first name in brackets belongs to it, and gets its bracket back
        ("EXAMPLE JON JONATHAN", ["Jonathan Example (Jon"], "Jonathan Example (Jon)"),
    ])
    def test_the_same_words_in_another_order(self, filer, written, own):
        from app.scraper.sec_13dg_text import _own_spelling
        assert _own_spelling(filer, written) == own

    @pytest.mark.parametrize("filer, written", [
        # a trust carrying his name is not him
        ("AFFUSO ANTHONY", ["THE ANTHONY AFFUSO & LORRAINE PERKINS AFFUSO REVOCABLE TRUST"]),
        # another full word: somebody else, or a name nobody can match
        ("Bradley Thomas Alcott", ["Thomas Bradley"]),
        # father and son file together — the initials contradict
        ("SMITH JOHN A", ["John B. Smith"]),
        # two different spellings fit: which is the filer cannot be told
        ("SMITH JOHN", ["John A. Smith", "John B. Smith"]),
        ("VANGUARD GROUP INC", ["The Vanguard Group"]),
        # a surname and an initial are too little to know a person by
        ("SMITH J", ["J. Smith"]),
        ("ICAHN CARL C", []),
    ])
    def test_nobody_else_is_taken_for_the_filer(self, filer, written):
        from app.scraper.sec_13dg_text import _own_spelling
        assert _own_spelling(filer, written) is None


class TestANameAsItsDocumentSpellsIt:
    """The record of a filer beside the names a document of theirs holds —
    shared by the 13D/G and the Form 3/4 reader (findings items 184, 186, 195)."""

    @pytest.mark.parametrize("signature, names", [
        ("/s/ Rose Z. Pierson, Attorney-in-Fact for Donald J. Umpleby III",
         ["Rose Z. Pierson", "Donald J. Umpleby III"]),
        ("Timothy Rodgers by POA from Elton C. Parker, Jr.",
         ["Timothy Rodgers", "Elton C. Parker, Jr.", "Elton C. Parker"]),
        ("/s/ By: Jennifer Neil For: Kenneth G St Romain", ["Jennifer Neil", "Kenneth G St Romain"]),
        ("Maria T. Zuber / Michael P. Lapp POA", ["Maria T. Zuber", "Michael P. Lapp"]),
        ("Wayne M. Hewett, by Meghan Daly, as Attorney-in-Fact", ["Wayne M. Hewett", "Meghan Daly"]),
        ("/s/ Florence J. Iacono, attorney-in-fact for Mr. Hunt", ["Florence J. Iacono"]),
        ("/s/ Joseph W. Clementz, as attorney in fact for Sandeep Reddy.", ["Joseph W. Clementz", "Sandeep Reddy"]),
        # a comma after the first word: the surname comes first
        ("Cheryl L. Emory, Assistant Corporate Secretary, POA for Sharps, Robert W.",
         ["Cheryl L. Emory, Assistant Corporate Secretary", "Cheryl L. Emory", "Robert W. Sharps"]),
        ("/S/ ERNESTO CARLOS LEYVA PEDROSA, ATTORNEY-IN-FACT", ["ERNESTO CARLOS LEYVA PEDROSA"]),
        # the mark mistyped (findings item 348)
        ("s/ Rose Z. Pierson for Donald J. Umpleby III", ["Rose Z. Pierson", "Donald J. Umpleby III"]),
        ("/s Rose Z. Pierson", ["Rose Z. Pierson"]), ("\\s\\ Rose Z. Pierson", ["Rose Z. Pierson"]),
        ("By: /s/Rose Z. Pierson", ["Rose Z. Pierson"]), ("(s) Rose Z. Pierson", ["Rose Z. Pierson"]),
        ("S. Rose Pierson", ["S. Rose Pierson"]), ("Rose S Pierson", ["Rose S Pierson"]),
        ("Rose Harris/ Pierson LLC", ["Rose Harris", "Pierson LLC"]),
        # a footnote's mark, behind the owner or the attorney, touching the name or not (findings item 416)
        ("/s/ Rose Z. Pierson (1), as attorney-in-fact for Donald J. Umpleby III(2)", ["Rose Z. Pierson", "Donald J. Umpleby III"]),
        ("* /s/ Rose Z. Pierson\u2020, Attorney-in-Fact", ["Rose Z. Pierson"]),
        ("/s/ Fan (FJ) Jiang", ["Fan (FJ) Jiang"]),             # a name in brackets is one
        ("", []), (None, []),
    ])
    def test_the_names_of_a_signature_line(self, signature, names):
        from app.scraper.sec_13dg_text import signed_names
        assert signed_names(signature) == names

    @pytest.mark.parametrize("signature, name", [
        ("/s/ Samuel H. Altman", "Samuel H. Altman"), ("s/ Samuel H. Altman", "Samuel H. Altman"),     # Oklo, both on one page
        ("/s/Samuel H. Altman", "Samuel H. Altman"), (" / S / Samuel H. Altman", "Samuel H. Altman"),
        ("/s Samuel H. Altman", "Samuel H. Altman"), ("\\s\\ Samuel H. Altman", "Samuel H. Altman"),
        ("//s// Samuel H. Altman", "Samuel H. Altman"), ("(s) Samuel H. Altman", "Samuel H. Altman"),
        ("[s] Samuel H. Altman", "Samuel H. Altman"), ("s/Samuel H. Altman", "Samuel H. Altman"),
        ("Samuel H. Altman /s/", "Samuel H. Altman"), ("By: /s/ Samuel H.  Altman", "By: Samuel H. Altman"),
        # an initial, or a name that begins with the letter, is no mark
        ("S. H. Altman", "S. H. Altman"), ("S H Altman", "S H Altman"), ("Samuel H. Altman", "Samuel H. Altman"),
        ("/Samuel H. Altman/", "/Samuel H. Altman/"), ("(Samuel) Altman", "(Samuel) Altman"),
        # nor is a footnote's mark part of the name (findings item 416)
        ("/s/ Samuel H. Altman (1)", "Samuel H. Altman"), ("*/s/ Samuel H. Altman", "Samuel H. Altman"),
        ("/s/", ""), (" /S/ ", ""), ("", ""), (None, ""),
    ])
    def test_the_mark_before_a_signature(self, signature, name):
        from app.scraper.sec_13dg_text import without_signature_mark
        assert without_signature_mark(signature) == name

    @pytest.mark.parametrize("record, written, shown", [
        ("MCANDREWS BRIAN P", ["Amanda Schwarzenbart", "Brian P. McAndrews"], "Brian P. McAndrews"),
        ("Umpleby III Donald J", ["Rose Z. Pierson", "Donald J. Umpleby III"], "Donald J. Umpleby III"),
        ("Parker, Jr. Elton C.", ["Timothy Rodgers", "Elton C. Parker, Jr.", "Elton C. Parker"], "Elton C. Parker, Jr."),
        ("de Oliveira Maia Rachel", ["Rachel de Oliveira Maia"], "Rachel de Oliveira Maia"),
        # the record repeated word for word: it is in spoken order already
        ("Sandeep Reddy", ["Joseph W. Clementz", "Sandeep Reddy"], "Sandeep Reddy"),
        # … in capitals too, when the words are in ANOTHER order than the record's
        ("HUANG CHARLES", ["CHARLES HUANG"], "Charles Huang"),
        # the document drops the record's initial: the record's words, turned
        ("Evans Craig E", ["Craig Evans"], "Craig E Evans"),
    ])
    def test_the_document_spells_the_person(self, record, written, shown):
        from app.scraper.sec_13dg_text import spelled_by_document
        assert spelled_by_document(record, written) == shown

    @pytest.mark.parametrize("record, written", [
        ("Daniel K Weiss", ["Jeffrey H. Jackson"]),            # the attorney's name is nobody's spelling but his
        ("McGraner Matt", ["Paul Richards", "Matthew R. McGraner"]),
        ("SMITH JOHN A", ["John B. Smith"]),
        ("COOK TIMOTHY D", []),
        # findings item 233: the record copied in capitals is nobody's own order
        ("HUANG CHARLES", ["HUANG CHARLES"]),
        ("Foo Jixun", ["FOO JIXUN"]),
    ])
    def test_no_spelling_where_the_document_names_somebody_else(self, record, written):
        from app.scraper.sec_13dg_text import spelled_by_document
        assert spelled_by_document(record, written) is None


@pytest.mark.parametrize("one, other, near", [
    ("Eric Paul Lefkofsky", "LEFKOFSKY ERIC P", 0.83), ("Lefkofsky Family 2025 GRAT", "LEFKOFSKY ERIC P", 0.29), ("Blue Media, LLC", "LEFKOFSKY ERIC P", 0.0),
    # another word order, legal form, accent, apostrophe, small words: no difference
    ("The Toronto-Dominion Bank", "TORONTO DOMINION BANK", 1.0), ("Domino's Pizza, Incorporated", "DOMINOS PIZZA INC", 1.0),
    ("Télé Foo S.A.", "TELE FOO SA", 1.0), ("Power Corporation of Canada", "Power Corp of Canada", 1.0),
    ("Schroders Foo", "Schroder Foo", 0.95),                       # one letter
    ("Foo Capital Fund LP", "Foo Capital LP", 0.86),               # a sister's further word counts against it
    ("Foo LLC", "Foo LP", 0.5),                                    # the legal form is a word
    ("Foo Foo", "Foo Bar", 0.5),                                   # each word is used once
    ("A B Smith", "Smith Arthur B", 0.8),                          # an "A" alone is one of the small words
    ("", "Foo", 0.0), ("Foo", "", 0.0), ("The", "Of", 0.0),
])
def test_how_near_two_spellings_of_a_name_are(one, other, near):
    from app.scraper.sec_13dg_text import name_likeness
    assert round(name_likeness(one, other), 2) == near == round(name_likeness(other, one), 2)


class TestAHeaderMembersOwnCoverPage:
    """Findings item 185. The submission header names a group's co-filers and
    nothing else, so the shape of the name decided who is a human being:
    'SANDS FAMILY FOUNDATION' (Constellation Brands, 13D/A 0001193125-23-143646)
    and 'VOLKSWAGEN AKTIENGESELLSCHAFT' (QuantumScape, 13D 0001104659-21-045192)
    were stored as people. The same document has a cover page for each of
    them, with the type in its last row. Text below is the real filings,
    condensed to four and three of their pages."""

    SANDS = (
        "CONSTELLATION BRANDS, INC. (Name of Issuer) Class A Common Stock (Title of Class of Securities) "
        "1 NAME OF REPORTING PERSONS Richard Sands 2 CHECK THE APPROPRIATE BOX IF A MEMBER OF A GROUP (a) ☒ (b) ☐ "
        "3 SEC USE ONLY 4 SOURCE OF FUNDS OO 14 TYPE OF REPORTING PERSON IN "
        "1 NAME OF REPORTING PERSONS Abigail Bennett 2 CHECK THE APPROPRIATE BOX IF A MEMBER OF A GROUP (a) ☒ (b) ☐ "
        "3 SEC USE ONLY 4 SOURCE OF FUNDS OO 14 TYPE OF REPORTING PERSON IN "
        "1 NAME OF REPORTING PERSONS RSS Business Holdings LP 2 CHECK THE APPROPRIATE BOX IF A MEMBER OF A GROUP "
        "(a) ☒ (b) ☐ 3 SEC USE ONLY 4 SOURCE OF FUNDS OO 14 TYPE OF REPORTING PERSON PN "
        "1 NAME OF REPORTING PERSONS Sands Family Foundation 2 CHECK THE APPROPRIATE BOX IF A MEMBER OF A GROUP "
        "(a) ☒ (b) ☐ 3 SEC USE ONLY 4 SOURCE OF FUNDS OO 14 TYPE OF REPORTING PERSON CO "
        "Amendment No. 13 to Schedule 13D This Amendment No. 13 is filed by Richard Sands and Robert Sands."
    )
    VOLKSWAGEN = (
        "1 Name of Reporting Person Volkswagen Group of America Investments, LLC 2 Check the Appropriate Box if a "
        "Member of a Group (a) x (b) ¨ 3 SEC Use Only 14 Type of Reporting Person (See Instructions) OO (1) Holders "
        "1 Name of Reporting Person Volkswagen Group of America, Inc. 2 Check the Appropriate Box if a Member of a "
        "Group (a) x (b) ¨ 3 SEC Use Only 14 Type of Reporting Person (See Instructions) HC, CO (1) Holders "
        "1 Name of Reporting Person Volkswagen Aktiengesellschaft 2 Check the Appropriate Box if a Member of a "
        "Group (a) x (b) ¨ 3 SEC Use Only 14 Type of Reporting Person (See Instructions) HC, CO (1) Holders of Class"
    )

    @staticmethod
    def _members(*names):
        return [{"name": n, "cik": None, "source": "sgml", "type_code": None} for n in names]

    def test_each_member_takes_the_type_of_its_own_page(self):
        from app.scraper.sec_13dg_text import _individual_by_code, _type_members_from_covers
        got = _type_members_from_covers(self._members(
            "ABIGAIL BENNETT", "RSS BUSINESS HOLDINGS LP", "SANDS FAMILY FOUNDATION"), self.SANDS)
        assert [m["type_code"] for m in got] == ["IN", "PN", "CO"]
        assert _individual_by_code(got[2]["type_code"]) is False

    def test_volkswagen_ag_is_a_company(self):
        from app.scraper.sec_13dg_text import _individual_by_code, _type_members_from_covers
        got = _type_members_from_covers(self._members(
            "VOLKSWAGEN AKTIENGESELLSCHAFT", "VOLKSWAGEN GROUP OF AMERICA, INC."), self.VOLKSWAGEN)
        assert [m["type_code"] for m in got] == ["HC, CO", "HC, CO"]
        assert _individual_by_code(got[0]["type_code"]) is False

    def test_the_page_must_name_the_same_words(self):
        from app.scraper.sec_13dg_text import _own_cover_page
        # part of another's name is not that page: "Sands" alone is on two of them
        assert _own_cover_page(self.SANDS, "SANDS") is None
        assert _own_cover_page(self.SANDS, "RICHARD SANDS FAMILY TRUST") is None
        assert _own_cover_page(self.SANDS, "ROBERT SANDS") is None      # signs, but has no page here
        assert _own_cover_page(self.SANDS, None) is None and _own_cover_page(self.SANDS, "LLC") is None
        page = _own_cover_page(self.SANDS, "RICHARD SANDS")
        assert "TYPE OF REPORTING PERSON IN" in page and "Abigail" not in page
        # capitals, punctuation and the legal form aside
        assert "TYPE OF REPORTING PERSON PN" in _own_cover_page(self.SANDS, "RSS BUSINESS HOLDINGS, L.P.")

    def test_a_member_without_a_page_keeps_no_code(self):
        # Mechel's 'METHOL OOO' (13D/A 0001193125-22-122684): its page is not
        # one the reader can tell apart, so the name decides as before
        from app.scraper.sec_13dg_text import _type_members_from_covers
        got = _type_members_from_covers(self._members("METHOL OOO", "ROBERT SANDS"), self.SANDS)
        assert [m["type_code"] for m in got] == [None, None]
        assert [m["name_basis"] for m in got] == ["typed", "typed"]      # whichever the writer takes for a person

    def test_a_code_the_member_already_has_stays(self):
        from app.scraper.sec_13dg_text import _type_members_from_covers
        got = _type_members_from_covers([{"name": "Sands Family Foundation", "cik": "1", "type_code": "OO"}],
                                        self.SANDS)
        assert got[0]["type_code"] == "OO"

    def test_each_member_takes_the_spelling_of_its_own_page(self):
        # findings item 188: the header writes capitals, the page as the filer does
        from app.scraper.sec_13dg_text import _type_members_from_covers
        got = _type_members_from_covers(self._members(
            "ABIGAIL BENNETT", "RSS BUSINESS HOLDINGS LP", "SANDS FAMILY FOUNDATION"), self.SANDS)
        assert [m["name"] for m in got] == ["Abigail Bennett", "RSS Business Holdings LP", "Sands Family Foundation"]
        # typed by who files, never EDGAR's record (findings item 399); a company's name is not graded
        assert [m["name_basis"] for m in got] == ["typed", None, None]
        got = _type_members_from_covers(self._members(
            "VOLKSWAGEN AKTIENGESELLSCHAFT", "VOLKSWAGEN GROUP OF AMERICA, INC."), self.VOLKSWAGEN)
        # the page's name is cut at its last period; the header's is kept
        assert [m["name"] for m in got] == ["Volkswagen Aktiengesellschaft", "Volkswagen Group of America, Inc."]

    #: AllianceBernstein Holding's (0001193125-17-150227), Victory Capital's (0001104659-24-079039) and
    #: Flagship's (0001193125-22-189531) pages, and Ridgegate's (0001193125-17-209480), a company
    CAPACITIES = "".join(
        f"1 Name of Reporting Person {name} 2 Check the Appropriate Box if a Member of a Group (a) x (b) ¨ "
        f"3 SEC Use Only 14 Type of Reporting Person (See Instructions) {code} "
        for name, code in (("Henri de Castries, as AXA Voting Trustee", "IN"), ("Noubar B. Afeyan, Ph.D", "IN"),
                           ("Mannik S. Dhillon (In his capacity as a member of the Employee Shareholders Committee)", "IN"),
                           ("Ridgegate Proprietary Limited, as Trustee", "OO")))

    def test_a_page_that_says_the_former_name_is_still_the_members(self):
        # findings item 382: the header's line has lost "(FORMERLY KNOWN AS …)" where it is read, the page says it
        from app.scraper.sec_13dg_text import _co_filers_from_covers, _type_members_from_covers
        page = ("Name of Reporting Person {} 2 Check the Appropriate Box if a Member of a Group (a) o (b) o "
                "11 Aggregate Amount Beneficially Owned by Each Reporting Person 1,000 14 Type of Reporting Person {} ")
        text = page.format("Anholt Investments Ltd. (formerly known as Compass Group Investments, Ltd.)", "CO") \
            + page.format("Path Spirit Ltd", "OO")
        [anholt, path] = _type_members_from_covers(self._members("ANHOLT INVESTMENTS LTD.", "PATH SPIRIT LTD"), text)
        assert (anholt["name"], anholt["type_code"]) == ("Anholt Investments Ltd.", "CO")
        assert (path["name"], path["type_code"]) == ("Path Spirit Ltd", "OO")
        assert [c["name"] for c in _co_filers_from_covers(text, "Path Spirit Ltd", "SC 13G")] == ["Anholt Investments Ltd."]

    @pytest.mark.parametrize("filer, names, own", [
        # Barclays' 13G of 2010-02-12: EDGAR's index still has the filer's former name
        ("KAQ Holdings Ltd", ["PCP Gulf Invest 3 Limited", "Future Capital Management Ltd (formerly KAQ Holdings Limited)", "Jane Example"], 1),
        # it bears the name now: not the page of who bore it before, wherever that stands
        ("Example Capital plc", ["Example Ireland Limited (formerly known as Example Capital plc)", "Example Capital plc"], 1),
        ("Example Capital plc", ["Example Capital plc", "Example Ireland Limited (formerly known as Example Capital plc)"], 0),
        # Zhaopin's 13G of 2017: a number with a slip is no word of the name, nor is the sentence of the sister that has none
        ("Allard Partners Ltd", ["Allard Partners Limited 20/19383152",
                                 "Allard Partners Management Limited This entity does not have a tax identification number", "Jane Example"], 0),
    ])
    def test_the_filers_page_is_found_whatever_else_stands_at_the_name(self, filer, names, own):
        # findings item 382
        from app.scraper.sec_13dg_text import _cover_page_for
        page = "Name of Reporting Person {} 2 Check the Appropriate Box if a Member of a Group (a) o (b) o 14 Type of Reporting Person CO "
        assert names[own] in _cover_page_for("".join(map(page.format, names)), filer)
        assert not any(n in _cover_page_for("".join(map(page.format, names)), filer) for n in names[:own] + names[own + 1:])

    def test_the_filers_page_is_found_behind_a_misspelt_tax_line(self):
        # ValueAct's covers write "INDENTIFICATION": every name read as "/", and VA Partners I took the fund's page
        from app.scraper.sec_13dg_text import _cover_page_for, _page_heading
        page = ("NAME OF REPORTING PERSON/S.S. OR I.R.S. INDENTIFICATION NO. OF ABOVE PERSON (entities only) {} ------------- "
                "2. CHECK THE APPROPRIATE BOX IF A MEMBER OF A GROUP* (a)[X] (b)[ ] ")
        text = page.format("ValueAct Capital Master Fund, L.P.") + page.format("VA Partners I, LLC") + page.format("ValueAct Holdings GP, LLC")
        assert _page_heading(_cover_page_for(text, "VA Partners I, LLC")) == "VA Partners I, LLC"

    def test_a_page_is_found_by_the_name_without_a_footnotes_mark(self):
        # findings item 382: the "1" of "Jane Example (1)" counted as a word of the name; and a name ends as in the header
        from app.scraper.sec_13dg_text import _own_cover_page, _type_members_from_covers
        page = "Name of Reporting Person {} 2 Check the Appropriate Box if a Member of a Group (a) o (b) o 14 Type of Reporting Person {} "
        text = page.format("Jane Example (1)", "IN") + page.format("Example Investment Centre (L.P.)", "PN") + page.format("Example Funds (1)", "CO")
        assert _own_cover_page(text.replace("Example Funds (1)", "Example Funds, L.P. (1)"), "EXAMPLE FUNDS, L.P.") is not None
        assert "Jane Example" in _own_cover_page(text, "JANE EXAMPLE") and _own_cover_page(text, "EXAMPLE FUNDS") is None
        got = _type_members_from_covers(self._members("JANE EXAMPLE", "EXAMPLE INVESTMENT CENTRE (L.P.)", "EXAMPLE FUNDS (1)"), text)
        assert [(m["name"], m["type_code"]) for m in got] == [
            ("Jane Example", "IN"), ("Example Investment Centre (L.P.)", "PN"), ("Example Funds (1)", "CO")]

    def test_a_person_is_found_by_the_name_without_what_they_sign_as(self):
        # findings item 380: on either side, the header has it on one name and not on the next
        from app.scraper.sec_13dg_text import _own_cover_page, _type_members_from_covers
        got = _type_members_from_covers(self._members(
            "HENRI DE CASTRIES", "NOUBAR B. AFEYAN, PH.D", "MANNIK S. DHILLON", "RIDGEGATE PROPRIETARY LIMITED, AS TRUSTEE"),
            self.CAPACITIES)
        assert [(m["name"], m["type_code"]) for m in got] == [
            ("Henri de Castries", "IN"),                              # as the page spells it, not "Henri De Castries"
            ("Noubar B. Afeyan", "IN"), ("Mannik S. Dhillon", "IN"),
            ("Ridgegate Proprietary Limited, as Trustee", "OO")]      # a company as a trustee is a party of its own
        assert _own_cover_page(self.CAPACITIES, "RIDGEGATE PROPRIETARY LIMITED") is None

    def test_the_filers_page_is_found_by_the_name_without_what_they_sign_as(self):
        # the Gunds' 13G/A on Align Technology (0001193125-24-030121): both names hold "Gordon" and "Gund",
        # and the foundation's has fewer words beside them
        from app.scraper.sec_13dg_text import _cover_page_for, _parse_percent_from_text
        gunds = "".join(
            f"1. Names of Reporting Persons {name} 2. Check the Appropriate Box if a Member of a Group (a) ☐ (b) ☐ 3. SEC Use Only "
            f"11. Percent of Class Represented by Amount in Row (9) {pct}% 12. Type of Reporting Person (See Instructions) IN "
            for name, pct in (("G. Zachary Gund, as trustee for the Z Coppermine Trust", 1.7),
                              ("Gordon Gund, as the sole manager of Gund CLAT Investments, LLC", 1.1),
                              ("Gordon & Llura Gund Foundation", 0.6)))
        assert _parse_percent_from_text(_cover_page_for(gunds, "GUND GORDON")) == 1.1

    def test_a_page_of_other_words_spells_nobody(self):
        from app.scraper.sec_13dg_text import _type_members_from_covers
        # the page is found with the legal form aside — but its words are not the member's
        got = _type_members_from_covers(self._members("RSS BUSINESS HOLDINGS, L.P."), self.SANDS)
        assert got[0]["name"] == "RSS BUSINESS HOLDINGS, L.P." and got[0]["type_code"] == "PN"
        # a company without a page keeps its capitals: no casing rule ("Methol Ooo")
        got = _type_members_from_covers(self._members("METHOL OOO", "ROBERT SANDS"), self.SANDS)
        assert [m["name"] for m in got] == ["METHOL OOO", "ROBERT SANDS"]
        # a name already in ordinary writing is nobody's to respell
        got = _type_members_from_covers(self._members("Rss Business Holdings LP"), self.SANDS)
        assert got[0]["name"] == "Rss Business Holdings LP"

    def test_a_page_in_capitals_leaves_a_person_a_names_casing(self):
        from app.scraper.sec_13dg_text import _type_members_from_covers
        page = self.SANDS.replace("Abigail Bennett", "ABIGAIL BENNETT").replace("RSS Business Holdings LP",
                                                                                "RSS BUSINESS HOLDINGS LP")
        got = _type_members_from_covers(self._members("ABIGAIL BENNETT", "RSS BUSINESS HOLDINGS LP"), page)
        assert [m["name"] for m in got] == ["Abigail Bennett", "RSS BUSINESS HOLDINGS LP"]

    @pytest.mark.parametrize("name, code, shown", [
        ("ARTHUR G. SULZBERGER", "IN", "Arthur G. Sulzberger"),
        ("O'BRIEN DEIRDRE", "IN", "O'Brien Deirdre"),              # the casing only: the order is `_member_name`'s
        ("Jean-Marc Germain", "IN", "Jean-Marc Germain"),
        # a person's casing, not a company's (findings item 225): no numeral but a
        # generation's, no legal form's initials, and the "Mc" capital
        ("XI JINPING", "IN", "Xi Jinping"),
        ("MARY SA", "IN", "Mary Sa"),
        ("KEVIN MCKENNA", "IN", "Kevin McKenna"),
        ("JOHN SMITH III", "IN", "John Smith III"),
        ("GGCP, INC.", "CO", "GGCP, INC."),                        # a company's capitals are not ours to read
        ("NEA 18 VGE GP, LLC", "OO", "NEA 18 VGE GP, LLC"),
        ("JOHN FICHTHORN", "EP", "JOHN FICHTHORN"),                # not stated to be a human being
        ("ROBERT SANDS", None, "ROBERT SANDS"),
        ("AUSTIN W. MARXE", "IA, IN", "AUSTIN W. MARXE"),          # a box for two reporting persons
    ])
    def test_a_person_in_capitals_gets_a_names_casing(self, name, code, shown):
        from app.scraper.sec_13dg_text import shown_member_name
        assert shown_member_name(name, code) == shown

    def test_the_cover_read_statement_types_its_header_members(self):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_13dg_text, sec_client
        header = ("GROUP MEMBERS:\t\tABIGAIL BENNETT\nGROUP MEMBERS:\t\tSANDS FAMILY FOUNDATION\n"
                  "GROUP MEMBERS:\t\tROBERT SANDS\n")
        doc = self.SANDS.replace("TYPE OF REPORTING PERSON IN ",
                                 "13 PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW (11) 16.2% "
                                 "14 TYPE OF REPORTING PERSON IN ", 1)
        inv = {"primary_url": "https://www.sec.gov/doc.htm", "investor_name": "SANDS RICHARD ET AL",
               "form_type": "SC 13D/A", "accession": "0001193125-23-143646"}
        pages = {inv["primary_url"]: doc}
        with patch.object(sec_client, "_get_text",
                          side_effect=lambda url, params=None: pages.get(url, header)), \
             patch.object(sec_13dg_text, "_issuer_matches", return_value=True), \
             patch.object(sec_13dg_text, "_own_stake_and_voting", return_value=(None, 16.2)):
            st = sec_13dg._read_cover(inv, "Constellation Brands", "16918", ["Constellation Brands"])
        assert {m["name"]: m["type_code"] for m in st.group_members} == {
            "Abigail Bennett": "IN", "Sands Family Foundation": "CO", "ROBERT SANDS": None}


def test_a_cover_with_the_percent_in_its_power_rows_counts_the_aggregate():
    """MUFG's figures on an old-style cover (findings item 192): the percent in
    the sole rows, the count in row 11 — `_read_cover` keeps the count."""
    from unittest.mock import patch
    from app.scraper import sec_13dg, sec_13dg_text, sec_client
    doc = ("MORGAN STANLEY (Name of Issuer) Common Stock (Title of Class of Securities) 617446448 (CUSIP Number) "
           "1 NAME OF REPORTING PERSON Mitsubishi UFJ Financial Group, Inc. 2 CHECK THE APPROPRIATE BOX "
           "7 SOLE VOTING POWER 24.12 8 SHARED VOTING POWER 0 9 SOLE DISPOSITIVE POWER 24.12 "
           "10 SHARED DISPOSITIVE POWER 0 11 AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH REPORTING PERSON 380,511,118 "
           "13 PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW (11) 24.12% 14 TYPE OF REPORTING PERSON CO")
    inv = {"primary_url": "https://www.sec.gov/doc.htm", "investor_name": "MITSUBISHI UFJ FINANCIAL GROUP INC",
           "form_type": "SC 13D/A", "accession": None}
    with patch.object(sec_client, "_get_text", return_value=doc), \
         patch.object(sec_13dg_text, "_issuer_matches", return_value=True):
        st = sec_13dg._read_cover(inv, "Morgan Stanley", "895421", ["Morgan Stanley"])
    assert (st.reported, st.shares) == (24.12, 380511118)


class TestTheSignatureGivesTheOrderOfTheRecordsWords:
    """findings item 234: a surname of several words, and a signature that
    shortens or misspells a word of the record."""

    @pytest.mark.parametrize("record, written, shown", [
        ("de Souza Maia Maria Fernanda Nazareth Teixeira", ["Maria Fernanda Nazareth T. de Souza Maia"],
         "Maria Fernanda Nazareth Teixeira de Souza Maia"),
        ("Nazareth Menin Teixeira de Souza Joao Vitor", ["Joao Vitor N. Menin T. de Souza"],
         "Joao Vitor Nazareth Menin Teixeira de Souza"),
        # one word misspelt: the record's spelling stays
        ("Galvao de Oliviera Simone", ["Simone Galvao De Oliveira"], "Simone Galvao de Oliviera"),
        ("MEJIA BARBERENA Sebastian", ["Sebastian Mejia Barbarena"], "Sebastian Mejia Barberena"),
        ("ROSE CLAYTON STUART JR", ["Paul Attorney", "Clayton S. Rose, Jr."], "Clayton Stuart Rose JR"),
        ("PEREZ GOMEZ JUAN /NY", ["Juan Perez Gomes"], "Juan Perez Gomez"),
    ])
    def test_the_records_words_in_the_signatures_order(self, record, written, shown):
        from app.scraper.sec_13dg_text import ordered_by_document
        assert ordered_by_document(record, written) == shown

    @pytest.mark.parametrize("record, written", [
        ("Von Hauske Solis Oscar", ["ERNESTO CARLOS LEYVA PEDROSA"]),       # the attorney alone
        ("Silva de Sousa Oliveira Manuel Lino", []),
        ("SMITH JOHN A", ["John B. Smith"]),                                 # another initial: another person
        ("McGraner Matt", ["Matthew R. McGraner"]),                          # a word more
        ("Ehrenpreis Ira Matthew", ["Ira Ehrenpreis"]),                      # a word fewer
        ("Souza Maria Marta", ["M. M. Souza"]),                              # one word the same is too little
        ("Costa Maria Marta", ["M. Marta Costa", "Marta M. Costa"]),         # two orders
        ("Souza Maria Marta Lima", ["M. Lima Souza M."]),                    # an initial for either of two words
        ("Souza Ana Beatriz", ["A. B. Souza"]),                              # … also when the initials are clear
        ("Perez Gomez Juan Carlos", ["Juan Carlos Peres Gomes"]),            # two slips
        ("Lima Rosa Ana", ["Ana Rose Lima"]),                                # a slip in a short word
        ("Cher", ["Cher"]),
        # word for word the record's: the exact test has judged it (item 233)
        ("HUANG CHARLES", ["HUANG CHARLES"]),
        ("Reddy Sandeep", ["Sandeep Reddy"]),
    ])
    def test_no_order_where_the_signature_does_not_name_the_person(self, record, written):
        from app.scraper.sec_13dg_text import ordered_by_document
        assert ordered_by_document(record, written) is None

    @pytest.mark.parametrize("a, b, slip", [
        ("oliveira", "oliviera", True), ("barberena", "barbarena", True), ("gomez", "gomes", True),
        ("petersen", "peterson", True), ("hansen", "hanssen", True),
        ("oliveira", "oliveira", False), ("rosa", "rose", False), ("garcia", "gracias", False),
        ("martin", "marten", True), ("martins", "marten", False),
    ])
    def test_one_typing_slip(self, a, b, slip):
        from app.scraper.sec_13dg_text import _one_slip
        assert _one_slip(a, b) is slip and _one_slip(b, a) is slip


class TestAPercentageNeverBeginsInsideANumber:
    """Findings item 266: Investor AB's 13G/A on Edison Schools
    (0000921530-02-000025) writes ".0076%"; the pattern took one or two digits
    wherever it found them and read the figure from its third digit, as 76 %."""

    ROW = "PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW (9) "

    @pytest.mark.parametrize("written, read", [
        (".0076%", 0.0076),          # the Edison Schools cover, as filed
        (".76%", 0.76),
        ("0.76%", 0.76),
        ("7.46%", 7.46),
        ("5%", 5.0),
        ("0%", 0.0),
        ("100%", 100.0),
        ("100.0 %", 100.0),
        ("......5.8%", 5.8),         # a row of dots leading to the figure
        ("...... .76%", 0.76),
        ("5.8% (2)", 5.8),
    ])
    def test_the_figure_is_read_whole(self, written, read):
        assert sec_13dg_text._parse_percent_from_text(self.ROW + written) == read

    def test_the_standard_row_reads_a_figure_under_one(self):
        text = "PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW 11 .0076% TYPE OF REPORTING PERSON OO"
        assert sec_13dg_text._parse_percent_from_text(text) == 0.0076

    def test_digits_that_are_no_percentage_are_not_one(self):
        # four digits and more are a count, and over 100 is no percent of a class
        assert sec_13dg_text._parse_percent_from_text(self.ROW + "0076%") is None
        assert sec_13dg_text._parse_percent_from_text(self.ROW + "176%") is None
        # nor is the tail of one: ".5" of "1234.5" is not half a percent
        assert sec_13dg_text._parse_percent_from_text(self.ROW + "1234.5%") is None


class TestTheRowsOwnValue:
    """Findings item 272: the percentage is read where the row states it — the
    cell between the row's caption and the next row's — with or without a "%"."""

    ROW = "PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW (9) "
    NEXT = " 12 TYPE OF REPORTING PERSON IA "

    @pytest.mark.parametrize("written, read", [
        ("0", 0.0),                       # Zhaopin 0001352924-18-000008, Golf Galaxy 0001169232-08-000914: an exit
        ("0.00 - ---------------", 0.0),  # Anaren 0001135428-15-000061
        ("-0- -----------------", 0.0),   # Merix 0001037792-11-000016
        ("None ----------------", 0.0),   # Special Situations on Ravenswood 0000914248-01-500016
        ("NONE - --------------", 0.0),
        (": 0 Not applicable", 0.0),      # Prudential 0001137774-21-000043
        ("0.8", 0.8),                     # Apollo Education 0001377581-17-000004
        ("9.99", 9.99),                   # Sabby on IsoRay 0001535610-14-000036
        (": 7.9 See Exhibit A", 7.9),     # Prudential 0001137774-19-000033
        ("5.9 ------------------", 5.9),
        ("(See Instructions) 6.1%", 6.1),
        ("4.9 3 %", 4.9),                 # Marsico on Youku Tudou 0001398344-12-000078: "3" is a footnote mark
        ("37.6 3 %", 37.6),               # eBay on FairMarket 0000891618-03-003346
        ("12.3 (1) %", 12.3),
        ("7.5*%", 7.5),
        ("48.72 of A Shares, 4.15% of B Shares", 48.72),   # Slim on Televisa 0000903423-07-000989: the row's first
        ("less than 5%", 5.0),            # no value opens the cell: the first percentage inside it
        ("Approximately 6.1%", 6.1),
        ("6.1 percent", 6.1),
        ("4. 95 % ---------------", 4.95),   # Mirae on Baidu 0001171520-09-000115: typed apart — stored as 95 %
        ("0. 5%", 0.5),
        ("11. 5 %", 5.0),                 # … never behind the row's own number: row 11 states 5 %
        ("13. 5 %", 5.0),
        ("11. 5.2%", 5.2),
    ])
    def test_the_value_that_opens_the_cell_is_the_rows(self, written, read):
        assert sec_13dg_text._parse_percent_from_text(self.ROW + written + self.NEXT) == read

    @pytest.mark.parametrize("written", [
        "",                               # an empty cell: "12" is the next row's number
        "%",                              # Barrow Hanley's blank form 0000313028-24-000026
        "See Item 5",
        "Not Applicable",
        "Disclaimed",
        "N/A",
    ])
    def test_a_cell_that_states_no_figure_is_none(self, written):
        assert sec_13dg_text._parse_percent_from_text(self.ROW + written + self.NEXT) is None

    @pytest.mark.parametrize("written", ["12", "11", "5", "100"])
    def test_a_whole_number_with_no_sign_is_not_read(self, written):
        """An empty cell is followed by the next row's number — "ROW (9) 12 TYPE
        OF …" — so a whole number alone is never a percentage; with its sign it is."""
        assert sec_13dg_text._parse_percent_from_text(self.ROW + written + " TYPE OF REPORTING PERSON IA") is None
        assert sec_13dg_text._parse_percent_from_text(self.ROW + written + "%" + self.NEXT) == float(written)

    def test_a_percentage_after_the_next_row_is_not_this_rows(self):
        """Vale on CSN (0000950103-02-000141): the row says 0, and the footnote
        after the cover's last row "transferred its 10.3% interest" — stored as
        an open holding of 10.3 %."""
        text = (self.ROW + "0 - --------------------- 12 TYPE OF REPORTING PERSON CO - ------- "
                "(1) On December 31, 2001 the reporting person transferred its 10.3% interest")
        assert sec_13dg_text._parse_percent_from_text(text) == 0.0
        blank = self.ROW + "12 TYPE OF REPORTING PERSON CO (1) transferred its 10.3% interest"
        assert sec_13dg_text._parse_percent_from_text(blank) is None

    def test_a_whole_number_before_a_percentage_is_the_rows_number(self):
        # "… IN ROW (9) 11 5 %": the row's own number repeated, not 11 % with a footnote mark
        assert sec_13dg_text._parse_percent_from_text(self.ROW + "11 5 %" + self.NEXT) == 5.0

    def test_a_cover_cut_short_is_read_as_far_as_the_cell_reaches(self):
        assert sec_13dg_text._parse_percent_from_text(self.ROW + "see footnote 2: 6.4%") == 6.4
        assert sec_13dg_text._parse_percent_from_text(self.ROW + "x" * 400 + " 6.4%") is None

    @pytest.mark.parametrize("caption", [
        "Percent of Class Represented by Amount in Row 9 ",
        "PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW (11): ",
        "Percent of class represented by the amount in Row 11 ",
        "PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW 9 : ",
    ])
    def test_the_caption_names_its_row_in_several_ways(self, caption):
        assert sec_13dg_text._parse_percent_from_text(caption + "7.6" + self.NEXT) == 7.6

    def test_the_second_page_answers_where_the_first_is_blank(self):
        text = self.ROW + self.NEXT + "NAME OF REPORTING PERSON B " + self.ROW + "5.2%" + self.NEXT
        assert sec_13dg_text._parse_percent_from_text(text) == 5.2

    def test_the_last_dot_of_a_row_of_dots_is_the_figures(self):
        # UBS 0000861177-21-000009 (findings item 266): .15 %, not 15 %
        assert sec_13dg_text._parse_percent_from_text(self.ROW.strip() + " ..15% ---------" + self.NEXT) == 0.15


class TestFidelitysShorthandCover:
    """Findings item 272: FMR's 13Gs before the structured schedules bear no
    captions, the rows by their numbers alone — every reader of a cover found
    nothing on them, and dev held no FMR holding read from a form."""

    # Toll Brothers, SC 13G/A filed 2022-02-09 (0000315066-22-000757)
    TOLL = ("SCHEDULE 13G Amendment No. 1 TOLL BROS INC COMMON STOCK Cusip #889478103 Check the appropriate box to "
            "designate the rule pursuant to which this Schedule is filed: [x] Rule 13d-1(b) [ ] Rule 13d-1(c) "
            "[ ] Rule 13d-1(d) Cusip #889478103 Item 1: Reporting Person - FMR LLC Item 2: (a) [ ] (b) [ ] "
            "Item 4: Delaware Item 5: 757,112 Item 6: 0 Item 7: 4,748,968 Item 8: 0 Item 9: 4,748,968 "
            "Item 11: 3.945% Item 12: HC Cusip #889478103 Item 1: Reporting Person - Abigail P. Johnson "
            "Item 2: (a) [ ] (b) [ ] Item 4: United States of America Item 5: 0 Item 6: 0 Item 7: 4,748,968 "
            "Item 8: 0 Item 9: 4,748,968 Item 11: 3.945% Item 12: IN Item 1(a). Name of Issuer: TOLL BROS INC "
            "Item 1(b). Address of Issuer's Principal Executive Offices: 1140 VIRGINIA DRIVE Item 2(a). Name of "
            "Person Filing: FMR LLC Item 3. This statement is filed pursuant to Rule 13d-1(b) Item 4. Ownership "
            "(a) Amount Beneficially Owned: 4,748,968 (b) Percent of Class: 3.945%")
    # WebMD, SC 13G/A filed 2005-02-14 (0000315066-05-000767): no Item 2, three persons
    WEBMD = ("SCHEDULE 13G Amendment No. 2 WEBMD Corporation Common Stock Cusip #94769M105 Cusip #94769M105 "
             "Item 1: Reporting Person - FMR Corp. Item 4: Delaware Item 5: 656,129 Item 6: 0 Item 7: 33,955,709 "
             "Item 8: 0 Item 9: 33,955,709 Item 11: 10.861% Item 12: HC Cusip #94769M105 Item 1: Reporting Person - "
             "Edward C. Johnson 3d Item 4: United States of America Item 5: 0 Item 6: 0 Item 7: 33,955,709 Item 8: 0 "
             "Item 9: 33,955,709 Item 11: 10.861% Item 12: IN Cusip #94769M105 Item 1: Reporting Person - Abigail P. "
             "Johnson Item 4: United States of America Item 5: 0 Item 6: 0 Item 7: 33,955,709 Item 8: 0 "
             "Item 9: 33,955,709 Item 11: 10.861% Item 12: IN SCHEDULE 13G - TO BE INCLUDED IN STATEMENTS FILED "
             "PURSUANT TO RULE 13d-1(b) or 13d-2(b) Item 1(a). Name of Issuer: WEBMD Corporation")
    # Canada Goose, SC 13G/A filed 2020-02-10 (0000318989-20-000059): FIL's cover is Fidelity's too
    GOOSE = ("Cusip #135086106 Item 1: Reporting Person - FIL Limited Item 2: (a) [ ] (b) [ ] Item 4: Bermuda "
             "Item 5: 1,352,958 Item 6: 0 Item 7: 1,352,958 Item 8: 0 Item 9: 1,352,958 Item 11: 2.274% Item 12: FI "
             "Cusip #135086106 Item 1: Reporting Person - Pandanus Partners, L.P. Item 2: (a) [ ] (b) [ ] "
             "Item 4: Delaware Item 5: 0 Item 6: 0 Item 7: 1,352,958 Item 8: 0 Item 9: 1,352,958 Item 11: 2.274% "
             "Item 12: PN Item 1(a). Name of Issuer: CANADA GOOSE HOLDINGS INC")

    def test_every_reader_of_a_cover_reads_it(self):
        cover = sec_13dg_text._cover_page_for(self.TOLL, "FMR LLC")
        assert sec_13dg_text._parse_percent_from_text(cover) == 3.945
        assert sec_13dg_text._parse_aggregate_from_text(cover) == 4748968
        assert sec_13dg_text._parse_power_rows(cover) == {
            "sole_voting": 757112, "shared_voting": 0, "sole_dispositive": 4748968, "shared_dispositive": 0}
        assert sec_13dg_text._cover_page_count(self.TOLL) == 2
        assert sec_13dg_text._cover_page_names(self.TOLL) == ["FMR LLC", "Abigail P. Johnson"]
        assert sec_13dg_text._co_filers_from_covers(self.TOLL, "FMR LLC", "SC 13G/A") == [
            {"name": "Abigail P. Johnson", "type": "IN"}]

    def test_each_person_has_a_page_of_its_own(self):
        page = sec_13dg_text._cover_page_for(self.TOLL, "Abigail P. Johnson")
        assert sec_13dg_text._parse_reporter_type_from_text(page) is True
        assert sec_13dg_text._parse_power_rows(page)["sole_voting"] == 0

    def test_a_cover_without_the_group_boxes_and_with_three_persons(self):
        assert sec_13dg_text._cover_page_names(self.WEBMD) == ["FMR Corp", "Edward C. Johnson 3d", "Abigail P. Johnson"]
        assert sec_13dg_text._parse_percent_from_text(sec_13dg_text._cover_page_for(self.WEBMD, "FMR CORP")) == 10.861

    def test_another_filer_of_the_family_uses_it(self):
        cover = sec_13dg_text._cover_page_for(self.GOOSE, "FIL Ltd")
        assert sec_13dg_text._parse_percent_from_text(cover) == 2.274
        assert sec_13dg_text._parse_reporter_type_from_text(cover) is False

    def test_the_long_form_below_the_cover_is_left_as_it_is(self):
        plain = sec_13dg_text._plain_text(self.TOLL)
        assert "Item 1(a). Name of Issuer: TOLL BROS INC" in plain and "Item 4. Ownership" in plain
        assert plain.count("NAMES OF REPORTING PERSONS") == 2

    @pytest.mark.parametrize("text", [
        "NAME OF REPORTING PERSON Acme Capital LLC 9 AGGREGATE AMOUNT 100 11 PERCENT OF CLASS REPRESENTED BY AMOUNT "
        "IN ROW (9) 5.2% 12 TYPE OF REPORTING PERSON IA",
        "Item 1: Reporting Person - Acme Capital LLC Item 4: Delaware Item 5: 10",        # a block cut short
        "The Reporting Person - as defined in Item 2 - holds no shares. Item 4: Ownership Item 5: Not applicable",
    ])
    def test_any_other_text_comes_back_as_it_is(self, text):
        assert sec_13dg_text._plain_text(text) == text


class TestTheFilerOfAnIndexPage:
    """Findings item 273: the pattern for the filer's name stopped at the
    first bracket, so a filer whose NAME holds one read as nobody and its
    statement was dropped without a line in the log."""

    # Zhaopin, SC 13G filed 2018 (0001352924-18-000008) — the blocks as EDGAR serves them
    CALEDONIA = ('<div class="filerDiv"><div class="companyInfo"> <span class="companyName">Caledonia (Private) '
                 'Investments Pty Ltd (Filed by) <acronym title="Central Index Key">CIK</acronym>: '
                 '<a href="/cgi-bin/browse-edgar?CIK=0001352924&amp;action=getcompany">0001352924 (see all company '
                 'filings)</a></span></div></div>')
    SUBJECT = ('<div class="filerDiv"><div class="companyInfo"> <span class="companyName">Zhaopin Ltd (Subject) '
               '<acronym title="Central Index Key">CIK</acronym>: <a href="/cgi-bin/browse-edgar?CIK=0001378564&amp;'
               'action=getcompany">0001378564 (see all company filings)</a></span></div></div>')

    @staticmethod
    def _block(name, cik):
        return (f'<div class="filerDiv"><span class="companyName">{name} (Filed by) <acronym>CIK</acronym>: '
                f'<a href="/cgi-bin/browse-edgar?CIK={cik}&amp;action=getcompany">{cik}</a></span></div>')

    def test_a_name_with_a_bracket_is_read_whole(self):
        assert sec_13dg_text._index_filer(self.CALEDONIA + self.SUBJECT) == (
            "Caledonia (Private) Investments Pty Ltd", "0001352924")

    def test_whichever_block_comes_first(self):
        assert sec_13dg_text._index_filer(self.SUBJECT + self.CALEDONIA) == (
            "Caledonia (Private) Investments Pty Ltd", "0001352924")

    @pytest.mark.parametrize("name", ["Abrdn (UK) Ltd", "Hillhouse (Cayman) L.P.", "Acme Holdings (No. 2) (Jersey) Ltd",
                                      "Vanguard Group Inc", "AT&amp;T Inc."])
    def test_names_as_filers_write_them(self, name):
        import html
        assert sec_13dg_text._index_filer(self._block(name, "0000001234")) == (html.unescape(name), "0000001234")

    def test_the_first_filer_stays_the_filer_of_record_on_a_joint_filing(self):
        # until the fix the bracketed first filer was passed over and its co-filer taken
        page = self._block("Caledonia (Private) Investments Pty Ltd", "0001352924") + self._block("Will Vicars", "1700000")
        assert sec_13dg_text._index_filer(page) == ("Caledonia (Private) Investments Pty Ltd", "0001352924")

    def test_the_cik_is_the_blocks_own(self):
        # a block without a CIK link does not borrow the next block's
        page = ('<span class="companyName">Nobody (Filed by)</span>'
                + self._block("Somebody (Holdings) Ltd", "0000005555"))
        assert sec_13dg_text._index_filer(page) == ("Somebody (Holdings) Ltd", "0000005555")

    def test_a_page_without_a_filer(self):
        assert sec_13dg_text._index_filer(self.SUBJECT) == (None, None)

    def test_the_cik_comes_back_in_ten_digits(self):
        assert sec_13dg_text._index_filer(self._block("Acme (UK) Ltd", "1352924")) == ("Acme (UK) Ltd", "0001352924")

    def test_the_index_fetch_hands_it_on(self):
        from unittest.mock import patch
        with patch("app.scraper.sec_client._get_text", return_value=self.CALEDONIA + self.SUBJECT):
            name, cik, _doc = sec_13dg_text._fetch_filing_index("https://www.sec.gov/x-index.htm")
        assert (name, cik) == ("Caledonia (Private) Investments Pty Ltd", "0001352924")


class TestTheStatementsAnAmendmentContinues:
    """Findings item 335: a group is one Schedule 13D and its amendments,
    whoever files them. The amendment names the statements it continues by
    their filing days; the writer finds the group by them
    (`sec_writer._group_of_roster`)."""

    #: Bio-Rad, Norman D. Schwartz's Amendment No. 9 (0000012208-26-000073)
    BIO_RAD = ('EXPLANATORY NOTE: This Amendment No. 9 to Schedule 13D (this "Amendment No. 9") amends and supplements '
               'the Schedule 13D filed with the Securities and Exchange Commission (the "Commission") on February 16, '
               '1982 by David Schwartz, as last amended by Amendment No. 3 to the statement on Schedule 13D filed with '
               'the Commission on January 7, 1994 and revised on January 19, 1995 by David Schwartz, Amendment No. 4 to '
               'the statement on Schedule 13D filed with the Commission on December 14, 2011, Amendment No. 5 to the '
               'statement on Schedule 13D filed with the Commission on June 29, 2017, Amendment No. 6 to the statement '
               'on Schedule 13D filed with the Commission on July 18, 2025')
    #: Symbotic, David A. Ladensohn's Amendment No. 4 (0001193125-26-231421)
    SYMBOTIC = ('This Amendment No. 4 (this "Schedule 13D Amendment") to the Schedule 13D originally filed with the U.S. '
                'Securities and Exchange Commission (the "SEC") on June 17, 2022, as amended by Amendment No. 1 to the '
                'Schedule 13D filed on July 21, 2022, Amendment No. 2 to the Schedule 13D filed on July 26, 2023, and '
                'Amendment No. 3 to the Schedule 13D filed on February 23, 2024 (as amended by this Schedule 13D '
                'Amendment, the "Schedule 13D"), is being filed on behalf (i) David A. Ladensohn')
    #: Mechel, Ksenia I. Zyuzina's Amendment No. 26 (0001193125-22-122684)
    MECHEL = ('Item 1. Security and Issuer This Amendment to Schedule 13D (the &#8220; Schedule 13D &#8221;) further '
              'amends the Schedule 13D originally filed by the Reporting Persons on December 11, 2014 (the &#8220; '
              'Original Schedule 13D &#8221;), as amended and restated on May 12, 2016, October 19, 2017, November 1, 2018')

    def test_bio_rad_names_alices_amendment(self):
        days = sec_13dg_text.continued_days("SCHEDULE 13D/A", self.BIO_RAD)
        assert days == ["1982-02-16", "1994-01-07", "1995-01-19", "2011-12-14", "2017-06-29", "2025-07-18"]

    def test_symbotic_names_janet_cohens(self):
        assert sec_13dg_text.continued_days("SCHEDULE 13D/A", self.SYMBOTIC) == [
            "2022-06-17", "2022-07-21", "2023-07-26", "2024-02-23"]

    def test_days_listed_without_the_word_amendment(self):
        assert sec_13dg_text.continued_days("SC 13D/A", self.MECHEL) == [
            "2014-12-11", "2016-05-12", "2017-10-19", "2018-11-01"]

    def test_the_text_of_a_structured_schedule_reads_the_same(self):
        xml = f"<comments>{self.SYMBOTIC}</comments><dateOfEvent>05/15/2026</dateOfEvent>"
        assert sec_13dg_text.continued_days("SCHEDULE 13D/A", xml)[-1] == "2024-02-23"

    @pytest.mark.parametrize("form", ["SCHEDULE 13D", "SC 13D", "SCHEDULE 13G/A", "SC 13G", None, ""])
    def test_only_a_13d_amendment_continues_anything(self, form):
        # an original 13D that tells its history ("the Schedule 13D filed on … by the seller") starts a schedule
        assert sec_13dg_text.continued_days(form, self.SYMBOTIC) == []

    def test_a_day_before_the_sentence_is_not_taken(self):
        text = "The merger closed on March 3, 2020. " + self.SYMBOTIC
        assert "2020-03-03" not in sec_13dg_text.continued_days("SCHEDULE 13D/A", text)

    def test_a_statement_without_such_a_sentence(self):
        text = "The Reporting Persons acquired the shares on March 3, 2020 in a private placement."
        assert sec_13dg_text.continued_days("SCHEDULE 13D/A", text) == []

    def test_a_day_far_behind_the_sentence_is_not_taken(self):
        text = self.SYMBOTIC + " x" * 2500 + " The shares were pledged on March 3, 2020."
        assert "2020-03-03" not in sec_13dg_text.continued_days("SCHEDULE 13D/A", text)

    def test_what_is_no_day_is_left_out(self):
        text = "This Amendment No. 2 amends the Schedule 13D filed on Febtober 30, 2024 and on February 30, 2024."
        assert sec_13dg_text.continued_days("SCHEDULE 13D/A", text) == []

    def test_nothing_read(self):
        assert sec_13dg_text.continued_days("SCHEDULE 13D/A", None) == []

    #: the ways a cover gives an amendment's number (findings item 383): Vale's Litel, Mechel's Ksenia I. Zyuzina,
    #: Liberty Media, Sealy's KKR, a footnote mark behind it, and letters between tags
    @pytest.mark.parametrize("cover, number", [
        ("SCHEDULE 13D Under the Securities Exchange Act of 1934 (Amendment No. 4)* VALE S.A. (Name of Issuer)", 4),
        ("SCHEDULE 13D/A (Amendment No.26)* MECHEL PAO (Name of Issuer)", 26),
        ("(however, see the Notes). * Note: This statement constitutes Amendment No. 18 of a Report on Schedule 13D", 18),
        ("SCHEDULE 13D/A* (AMENDMENT NO. 4) Under the Securities Exchange Act of 1934", 4),
        ("SCHEDULE 13D/A AMENDMENT NUMBER 7", 7), ("SCHEDULE 13D/A AMENDMENT # 23", 23), ("SCHEDULE 13D/A (AMENDMENT NO 4)", 4),
        ("SCHEDULE 13D (Amendment No. 2)1 (Name of Issuer)", 2),
        ("<p>(Amendment&nbsp;No.</p> <p>12)*</p>", 12),
        ("SCHEDULE 13D/A (Amendment No. )* EXAMPLE CORP (Name of Issuer)", None), ("SCHEDULE 13D/A EXAMPLE CORP", None),
        ("Amendment No. 20245 of a rule", None), ("", None), (None, None)])
    def test_the_number_on_the_cover(self, cover, number):
        assert sec_13dg_text.amendment_number("SC 13D/A", cover) == number

    def test_the_number_is_the_covers_not_one_cited_behind_it(self):
        assert sec_13dg_text.amendment_number("SC 13D/A", "(Amendment No. 5)* " + self.BIO_RAD) == 5
        assert sec_13dg_text.amendment_number("SC 13D/A", "x" * 6001 + self.BIO_RAD) is None

    @pytest.mark.parametrize("form", ["SC 13D", "SC 13G/A", None])
    def test_only_a_13d_amendment_has_a_number(self, form):
        assert sec_13dg_text.amendment_number(form, "(Amendment No. 4)*") is None

    def test_the_markup_of_an_old_cover_does_not_hide_a_day(self):
        text = ("<p>This Amendment No.&#160;2 amends the Schedule&nbsp;13D filed on <font>February&#160;23,</font>\n"
                "2024.</p>")
        assert sec_13dg_text.continued_days("SC 13D/A", text) == ["2024-02-23"]


@pytest.mark.parametrize("a, b, one", [
    ("FREDERICK W. MOHN", "Frederik W. Mohn", True),           # Transocean's cover of 2022 (findings item 366)
    ("Vavilovs Valerjis", "Valerijs Vavilovs", True),          # Cipher Digital: two letters swapped
    ("Jonathon Lee", "Jonathan Lee", True), ("Robert Perlmuter", "Robert Perlmutter", True),
    ("Frederick Mohn", "Frederik W. Mohn", True),              # an initial more contradicts nothing
    ("Frederick A. Mohn", "Frederik W. Mohn", False),
    ("Daniel Smith", "Daniela Smith", False), ("Christine Bauer", "Christina Bauer", False),
    ("Marie Smith", "Maria Smith", False), ("Frederic Mohn", "Frederick Mohn", False),
    ("Erik Voss", "Eryk Voss", False),                         # four letters: a name of its own as often as a slip
    ("Fredrick Mohn", "Frederik Mohn", False),                 # two slips
    ("Frederick Mohn", "Frederik Mahn", False),                # one in each word
    ("Stefan Mohn", "Stevin Mohn", False),                     # two letters side by side, and not swapped
    ("Frederik W. Mohn", "Frederik W. Mohn", False),           # no slip at all: `_same_person`'s to say
    ("Frederick", "Frederik", False),                          # nothing else agrees
    ("Frederick Mohn", "Frederik Mohn Larsen", False),
])
def test_a_person_with_a_letter_mistyped(a, b, one):
    words = sec_13dg_text._person_words
    assert sec_13dg_text._mistyped_person(words(a), words(b)) is one
    assert sec_13dg_text._mistyped_person(words(b), words(a)) is one
