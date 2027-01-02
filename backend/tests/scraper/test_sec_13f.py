"""Form 13F: institutional holders of one issuer (network mocked).

Fixtures are trimmed from real filings, never invented — Gigafund's Q2-2026
info table (plain XML) and BNP Paribas's (ns1-prefixed, 20 of its 21 SpaceX
rows are options). The 13D/G schema split stayed invisible exactly as long as
fixtures were imagined; these carry the two shapes EDGAR actually serves.
"""
import pathlib
from unittest.mock import patch

import pytest

from app.scraper import sec_13dg_xml, sec_13f, sec_client, sec_shares
from app.scraper.sec_13f import fetch_13f_holders
from tests.scraper.edgar_13f import A, B, BRK, CLASS_A, CLASS_B, DAY, ODD_B, QUARTER, SOLAR, Edgar13F, berkshire

FIX = pathlib.Path(__file__).parent / "fixtures"


def _fts_hit(accession: str, cik: str, name: str, date: str) -> dict:
    return {"_id": f"{accession}:infotable.xml",
            "_source": {"ciks": [cik.zfill(10)], "file_date": date,
                        "display_names": [f"{name}  (CIK {cik.zfill(10)})"]}}


def _serve_13f(fts_hits, docs: dict, total=None):
    """Mock _get (JSON: FTS + index.json) and _get_text (XML docs) together.

    Unknown URLs raise, the way EDGAR does — a fallback that silently serves
    the wrong document makes tests pass for the wrong reason.
    """
    import httpx

    def _get(url, params=None):
        if url == sec_client.SEARCH_URL:
            frm = int((params or {}).get("from", 0))
            return {"hits": {"total": {"value": total if total is not None else len(fts_hits)},
                             "hits": fts_hits[frm:frm + 10]}}
        if url.endswith("/index.json"):
            key = url.split("/data/")[1].rsplit("/", 1)[0]
            names = docs.get(f"{key}/index", [])
            return {"directory": {"item": [{"name": n} for n in names]}}
        raise httpx.ConnectError(f"unexpected JSON fetch: {url}")

    def _get_text(url, params=None):
        key = url.split("/data/")[1]
        if key in docs:
            return docs[key]
        raise httpx.ConnectError(f"unexpected text fetch: {url}")

    return patch.object(sec_client, "_get", side_effect=_get), \
           patch.object(sec_client, "_get_text", side_effect=_get_text)


GIGA_ACC = "0001140361-26-032507"
GIGA_DIR = f"1713833/{GIGA_ACC.replace('-', '')}"
BNP_ACC = "0001166588-26-000008"
BNP_DIR = f"1166588/{BNP_ACC.replace('-', '')}"


def _giga_docs():
    return {f"{GIGA_DIR}/index": ["informationtable.xml", "primary_doc.xml"],
            f"{GIGA_DIR}/informationtable.xml": (FIX / "13f_gigafund_infotable.xml").read_text(),
            f"{GIGA_DIR}/primary_doc.xml": (FIX / "13f_gigafund_primary.xml").read_text()}


class TestCusipValidation:
    def test_nine_alphanumerics_or_nothing(self):
        from app.scraper.sec_13f import _valid_cusip
        assert _valid_cusip("58733R102") == "58733R102"
        assert _valid_cusip(" g92087165 ") == "G92087165"
        assert _valid_cusip("587733R102") is None    # ten chars — MELI's phantom
        assert _valid_cusip("58733R10") is None      # eight
        assert _valid_cusip("58733R1-2") is None     # punctuation
        assert _valid_cusip(None) is None
        assert _valid_cusip("000000000") is None     # "no CUSIP" (findings item 227)
        assert _valid_cusip("000360206") == "000360206"


class TestPriorityFilers:
    def test_a_known_filer_jumps_the_fetch_queue(self):
        # 30 discovered filings, fetch budget 2, the graph-known filer ranked
        # LAST by relevance — it must still be fetched (NVIDIA's single SpaceX
        # row among a thousand positions ranks near the bottom of 5,000 hits).
        hits = [_fts_hit(f"000114036{i:d}-26-{i:06d}", str(9000 + i), f"Fund {i}", "2026-08-01")
                for i in range(29)]
        hits.append(_fts_hit(GIGA_ACC, "1713833", "Gigafund", "2026-08-12"))
        g, t = _serve_13f(hits, _giga_docs(), total=30)
        with g, t:
            out = fetch_13f_holders("SpaceX", limit=2,
                                    known_names=["Space Exploration Technologies Corp."],
                                    priority_ciks={"0001713833"})
        assert any(h["filer_cik"] == "1713833" for h in out["holders"]), \
            "the graph-known filer was fetched despite ranking last"


def _serve_by_cik(relevance_hits, by_cik_hits, docs, fail_cik_search=False):
    """Like `_serve_13f`, but EFTS answers a `ciks=` request from `by_cik_hits`
    (filtered to the CIKs asked for, as EDGAR does) and every other search from
    `relevance_hits`. Records each search's params."""
    import httpx
    searches = []

    def _get(url, params=None):
        params = params or {}
        if url == sec_client.SEARCH_URL:
            searches.append(dict(params))
            frm = int(params.get("from", 0))
            if "ciks" in params:
                if fail_cik_search:
                    req = httpx.Request("GET", url)
                    raise httpx.HTTPStatusError("500", request=req,
                                                response=httpx.Response(500, request=req))
                asked = set(params["ciks"].split(","))
                pool = [h for h in by_cik_hits if h["_source"]["ciks"][0] in asked]
            else:
                pool = relevance_hits
            return {"hits": {"total": {"value": len(pool)}, "hits": pool[frm:frm + 10]}}
        if url.endswith("/index.json"):
            key = url.split("/data/")[1].rsplit("/", 1)[0]
            return {"directory": {"item": [{"name": n} for n in docs.get(f"{key}/index", [])]}}
        raise httpx.ConnectError(f"unexpected JSON fetch: {url}")

    def _get_text(url, params=None):
        key = url.split("/data/")[1]
        if key in docs:
            return docs[key]
        raise httpx.ConnectError(f"unexpected text fetch: {url}")

    return (patch.object(sec_client, "_get", side_effect=_get),
            patch.object(sec_client, "_get_text", side_effect=_get_text), searches)


def _small_filers(n, start=9000):
    hits = [_fts_hit(f"0001140361-26-9{i:05d}", str(start + i), f"Fund {i}", "2026-08-01")
            for i in range(n)]
    docs = {f"{start + i}/00011403612 69{i:05d}".replace(" ", "") + "/index": [] for i in range(n)}
    return hits, docs


class TestKnownFilersByCik:
    """Findings item 40: Berkshire's 46 biggest 13F holders (BlackRock, Vanguard,
    JPMorgan …) ranked past the relevance sweep on two of its three search
    terms, and priority could only reorder what the sweep found. Known filers
    are now asked for by CIK, and every one found is fetched."""

    NAMES = ["Space Exploration Technologies Corp."]

    def test_a_known_filer_the_relevance_sweep_never_reaches_is_found_by_cik(self):
        small, docs = _small_filers(30)
        giga = _fts_hit(GIGA_ACC, "1713833", "Gigafund", "2026-08-12")
        g, t, searches = _serve_by_cik(small, [giga], {**docs, **_giga_docs()})
        with g, t:
            out = fetch_13f_holders("SpaceX", limit=2, known_names=self.NAMES,
                                    priority_ciks={"0001713833", "0000000042"})
        assert any(h["filer_cik"] == "1713833" for h in out["holders"])
        assert (out["priority_known"], out["priority_found"], out["priority_failed"]) == (2, 1, 0)
        assert any(s.get("ciks") == "0000000042,0001713833" for s in searches)

    def test_every_known_filer_found_is_fetched_beyond_the_limit(self):
        small, docs = _small_filers(30)
        known, kdocs = _small_filers(5, start=7000)
        g, t, _ = _serve_by_cik(small, known, {**docs, **kdocs})
        with g, t:
            out = fetch_13f_holders("X", known_names=["X"], limit=2,
                                    priority_ciks={str(7000 + i) for i in range(5)})
        assert out["priority_found"] == 5 and out["filings_fetched"] == 5 + 2

    def test_the_ciks_go_in_batches(self):
        g, t, searches = _serve_by_cik([], [], {})
        prio = {str(100000 + i) for i in range(600)}
        with g, t:
            fetch_13f_holders("X", known_names=["X"], priority_ciks=prio)
        lists = [s["ciks"].split(",") for s in searches if "ciks" in s]
        assert [len(c) for c in lists] == [250, 250, 100]
        assert len({c for lst in lists for c in lst}) == 600

    def test_each_query_term_is_asked_by_cik(self):
        g, t, searches = _serve_by_cik([], [], {})
        with g, t:
            fetch_13f_holders("X", known_names=["X"], cusips=["084670108"],
                              priority_ciks={"0000000042"})
        assert sorted(s["q"] for s in searches if "ciks" in s) == ['"084670108"', '"X"']

    def test_a_hit_for_a_filer_not_asked_for_is_ignored(self):
        # a co-filer on a filing is not a graph-known holder
        # `_serve_13f` ignores `ciks=` and answers with the stranger anyway
        stranger = _fts_hit(GIGA_ACC, "1713833", "Gigafund", "2026-08-12")
        g, t = _serve_13f([stranger], _giga_docs())
        with g, t:
            out = sec_13f._13f_priority_filings("X", 135, ["0000000042"])
        assert out == ({}, 0)

    def test_the_newest_filing_per_filer_wins_across_both_searches(self):
        old = _fts_hit("0001140361-26-000001", "1713833", "Gigafund", "2026-05-01")
        new = _fts_hit(GIGA_ACC, "1713833", "Gigafund", "2026-08-12")
        g, t, _ = _serve_by_cik([old], [new], _giga_docs())
        with g, t:
            out = fetch_13f_holders("SpaceX", known_names=self.NAMES,
                                    priority_ciks={"1713833"})
        assert out["filings_fetched"] == 1 and out["holders"][0]["filer_cik"] == "1713833"

    def test_a_failed_cik_search_is_counted_not_fatal(self):
        small, docs = _small_filers(3)
        g, t, _ = _serve_by_cik(small, [], docs, fail_cik_search=True)
        with g, t:
            out = fetch_13f_holders("X", known_names=["X"], limit=5,
                                    priority_ciks={"0000000042"})
        assert out["priority_failed"] == 1 and out["filings_fetched"] == 3

    def test_a_long_cik_answer_is_paged(self):
        known, kdocs = _small_filers(25, start=7000)
        g, t, searches = _serve_by_cik([], known, kdocs)
        with g, t:
            out = fetch_13f_holders("X", known_names=["X"],
                                    priority_ciks={str(7000 + i) for i in range(25)})
        assert out["priority_found"] == 25
        assert sorted(int(s["from"]) for s in searches if "ciks" in s) == [0, 10, 20]

    def test_without_known_filers_no_cik_search(self):
        g, t, searches = _serve_by_cik([], [], {})
        with g, t:
            out = fetch_13f_holders("X", known_names=["X"])
        assert not any("ciks" in s for s in searches) and out["priority_known"] == 0


class TestSelectionNote:
    def test_the_run_log_note_names_the_selection(self):
        from app.scraper.runner_sec_filings import _13f_selection_note
        data = {"filings_fetched": 146, "filings_total": 8127, "priority_found": 46,
                "priority_known": 1196, "priority_failed": 0}
        assert _13f_selection_note(data) == "146/8127 filings read; known filers: 46 of 1196 found by CIK"
        assert _13f_selection_note({**data, "priority_failed": 2, "passes": 2, "extra_filers": 12}) == (
            "146/8127 filings read in 2 passes; known filers: 46 of 1196 found by CIK, 2 CIK searches failed; "
            "a learned CUSIP brought 12 filers")

    def test_a_partial_run_s_note_opens_with_what_it_lost(self):
        # findings item 331: the row is `partial`, and its note says why first
        from app.scraper.runner_sec_filings import _13f_selection_note
        data = {"filings_fetched": 352, "filings_total": 7196, "priority_found": 64,
                "priority_known": 1745, "priority_failed": 9, "searches_failed": 15}
        assert _13f_selection_note(data) == (
            "lost to the network: 15 search(es) of the full-text index; 352/7196 filings read; "
            "known filers: 64 of 1745 found by CIK, 9 CIK searches failed")


class Test13FIssuerMatching:
    """A row names the company, or it is somebody else's (findings item 360).
    The rows of a 13F table are every company there is: a lookalike's shares are
    added to the holding, and a CUSIP three filers give is learned. Half the
    words were enough until 2026-12-24 — the names below are what filers wrote
    in the third quarter of 2026."""

    @pytest.mark.parametrize("own, row", [
        ("BERKSHIRE HATHAWAY INC", "BERKSHIRE HATHAWAY INC DEL"),                # the list's mark for the state
        ("BERKSHIRE HATHAWAY INC", "BERKSHIRE HATHAWAY INC-CL A"),               # the security behind the name
        ("BERKSHIRE HATHAWAY INC", "Berkshire Hathaway Inc. Cl B"),
        ("BERKSHIRE HATHAWAY INC", "BERKSHIRE HATHAWAY CL B"),                   # … without a legal form
        ("Alphabet Inc.", "ALPHABET INC CAP STK CL C"),
        ("WELLS FARGO & COMPANY/MN", "WELLS FARGO CO NEW"),
        ("First Citizens BancShares, Inc.", "First Citizens BancShares Inc/NC"),
        ("Community Bancorp /VT", "COMMUNITY BANCORP INC VT"),
        ("The Coca-Cola Company", "COCA COLA CO"),
        ("Domino\u2019s Pizza, Inc.", "DOMINOS PIZZA INC"),
        ("NESTLÉ S.A.", "NESTLE SA-SPONS ADR"),
        ("KKR & Co. Inc.", "KKR & CO INC"),
        ("NEW FORTRESS ENERGY INC", "NEW FORTRESS ENERGY INC"),                  # a mark is no mark in front
        ("OIL-DRI CORP OF AMERICA", "OIL-DRI CORP OF AMERICA"),
        ("SPACE EXPLORATION TECHNOLOGIES CORP", "SPACE EXPLORATION TECHN CORP"),  # cut to the list's 28 characters
        ("TAIWAN SEMICONDUCTOR MANUFACTURING CO LTD", "TAIWAN SEMICONDUCTOR MANUFAC"),
        ("TAIWAN SEMICONDUCTOR MANUFACTURING CO LTD", "Taiwan Semiconductor Manufactur-SP ADR"),
        ("BANK OF AMERICA CORP /DE/", "BANK OF AMER CORP"),
        ("Alphabet Inc.", "ALPHABET"),                                           # no form stated is no other one
    ])
    def test_the_companys_own_name(self, own, row):
        assert sec_13f._13f_issuer_matches([own], row) is True

    @pytest.mark.parametrize("own, row", [
        ("First Citizens BancShares, Inc.", "CITIZENS FINANCIAL GROUP INC"),
        ("First Citizens BancShares, Inc.", "FIRST SOLAR INC"),
        ("First Citizens BancShares, Inc.", "INTERNATIONAL BANCSHARES CORP"),
        ("First Citizens BancShares, Inc.", "FIRST MID BANCSHARES INC"),
        ("Bank of New York Mellon Corp", "BANK OF AMER CORP"),
        ("BANK OF AMERICA CORP /DE/", "BANK OF NEW YORK MELLON CORP"),
        ("TAIWAN SEMICONDUCTOR MANUFACTURING CO LTD", "TAIWAN FD INC"),
        ("Smith Douglas Homes Corp", "DOUGLAS DYNAMICS INC"),
        ("SPACE EXPLORATION TECHNOLOGIES CORP", "PALANTIR TECHNOLOGIES INC"),    # its CUSIP was stamped onto SpaceX once
        ("SPACE EXPLORATION TECHNOLOGIES CORP", "AGILENT TECHNOLOGIES INC"),
        ("SPACE EXPLORATION TECHNOLOGIES CORP", "SIDUS SPACE INC"),
        ("SPACE EXPLORATION TECHNOLOGIES CORP", "SPACE CAMP HOLIDAYS LLC"),
        ("Blue Owl Capital Inc.", "BLUE OWL CAPITAL CORPORATION"),               # two listed companies
        ("CARNIVAL PLC", "CARNIVAL CORP LTD"),
        ("Churchill Capital Corp X", "CHURCHILL CAPITAL CORP XIII"),             # a number is part of the name
        ("Bluerock Acquisition Corp", "BLUEROCK ACQUISITION CORP II"),
        ("Live Oak Acquisition Corp", "LIVE OAK ACQUISITION CORP VI"),           # six, not the Virgin Islands
        ("Liberty Media Corp", "LIBERTY M CORP"),                                # one letter is no word cut short
        ("OIL-DRI CORP", "OIL-DRI CORP OF AMERICA"),
        ("QUANTUM CORP", "QUANTUMSCAPE CORP"),                                   # ours is no cut of theirs …
        ("QuantumScape Corp", "QUANTUM CORP"),                                   # … and one word is not cut at all
        ("U.S. GOLD CORP.", "US GOLDMINING INC"),
        ("Edge Therapeutics, Inc.", "EDGEWISE THERAPEUTICS INC"),
        ("STATE STREET CORP", "STATE STREET SP PTF EM ETF"),
        ("Block, Inc.", "BLOCK H & R INC"),
        ("Berkshire Hathaway Inc.", None), ("Berkshire Hathaway Inc.", ""), ("", "BERKSHIRE HATHAWAY INC"),
    ])
    def test_somebody_else(self, own, row):
        assert sec_13f._13f_issuer_matches([own], row) is False

    def test_any_of_the_names_it_goes_by_itself(self):
        names = ["騰訊控股有限公司", "Tencent Holdings Limited"]
        assert sec_13f._13f_issuer_matches(names, "TENCENT HOLDINGS LTD") is True
        assert sec_13f._13f_issuer_matches(names, "TENCENT MUSIC ENTERTAINMENT GROUP") is False

    def test_a_legal_form_in_front_is_a_word_of_the_name(self):
        assert sec_13f._13f_name("SE US Holdings Inc") == (("se", "us", "holdings"), {"inc"})
        assert sec_13f._13f_name("The Limited") == (("limited",), frozenset())

    @pytest.mark.parametrize("cusip, code", [("084670702", "084670"), ("g06242104", "G06242"), ("0846707020", None),
                                             ("000000000", None), (None, None)])
    def test_the_issuers_code(self, cusip, code):
        assert sec_13f._issuer_code(cusip) == code


class TestFetch13FHolders:
    def test_holders_come_back_with_counts_and_dollars_never_percent(self):
        g, t = _serve_13f([_fts_hit(GIGA_ACC, "1713833", "Gigafund Management Company, LLC",
                                    "2026-08-12")], _giga_docs())
        with g, t:
            out = fetch_13f_holders("SpaceX",
                                    known_names=["Space Exploration Technologies Corp."])
        assert len(out["holders"]) == 1
        h = out["holders"][0]
        assert h["shares"] == 171826745
        assert h["value_usd"] == 29358317651
        assert h["share_class"] == "CLASS A COM STK"
        assert "percent" not in h and "stake_percent" not in h
        assert h["filer_name"] == "Gigafund Management Company, LLC"
        assert h["source_url"].endswith(f"{GIGA_ACC}-index.htm")

    @pytest.mark.parametrize("block, signed", [
        ("<signatureBlock><name>Jane M. Doe</name><title>Trustee</title><signature>Jane M. Doe</signature></signatureBlock>", "Jane M. Doe"),
        ("<signatureBlock><title>Trustee</title></signatureBlock>", None), ("", None)])
    def test_the_name_under_the_filing_comes_with_the_holder(self, block, signed):
        # findings item 368: how a manager who is a person writes their name
        docs = _giga_docs()
        docs[f"{GIGA_DIR}/primary_doc.xml"] = docs[f"{GIGA_DIR}/primary_doc.xml"].replace("</formData>", f"{block}</formData>")
        g, t = _serve_13f([_fts_hit(GIGA_ACC, "1713833", "Gigafund Management Company, LLC", "2026-08-12")], docs)
        with g, t:
            out = fetch_13f_holders("SpaceX", known_names=["Space Exploration Technologies Corp."])
        [holder] = out["holders"]
        assert (holder["filer_name"], holder["signed"]) == ("Gigafund Management Company, LLC", signed)

    def test_a_failed_later_page_keeps_the_holders_already_read(self):
        # EFTS 500s deterministically on deep pagination for some queries
        # (SpaceX from=30). The tail must not sink the run: page one's holders
        # survive, the failure just ends pagination.
        import httpx
        g, t = _serve_13f([_fts_hit(GIGA_ACC, "1713833", "Gigafund", "2026-08-12")],
                          _giga_docs(), total=95)
        def failing_get(url, params=None):
            if url == sec_client.SEARCH_URL and int((params or {}).get("from", 0)) > 0:
                req = httpx.Request("GET", url)
                raise httpx.HTTPStatusError("500", request=req,
                                            response=httpx.Response(500, request=req))
            return g.kwargs["side_effect"](url, params)

        with g as gm, t:
            gm.side_effect = failing_get
            out = fetch_13f_holders("SpaceX", limit=40,
                                    known_names=["Space Exploration Technologies Corp."])
        assert len(out["holders"]) == 1, "page one's holders survived the page-two 500"

    def test_a_failed_FIRST_page_still_raises(self):
        # "the search is down" is not "the tail is missing" — surface it.
        import httpx
        def dead_get(url, params=None):
            req = httpx.Request("GET", url)
            raise httpx.HTTPStatusError("500", request=req,
                                        response=httpx.Response(500, request=req))
        with patch.object(sec_client, "_get", side_effect=dead_get):
            try:
                fetch_13f_holders("SpaceX", known_names=["X"])
                assert False, "should have raised"
            except httpx.HTTPStatusError:
                pass

    def test_the_period_is_iso_not_edgars_mdy(self):
        g, t = _serve_13f([_fts_hit(GIGA_ACC, "1713833", "Gigafund", "2026-08-12")],
                          _giga_docs())
        with g, t:
            out = fetch_13f_holders("SpaceX", known_names=["Space Exploration Technologies Corp."])
        assert out["holders"][0]["period"] == "2026-06-30"   # filed as 06-30-2026
        assert out["period"] == "2026-06-30"

    def test_the_cusip_is_adopted_only_with_corroboration(self):
        # Adopt-on-first-sight is the exact vector that stamped Palantir's
        # cusip onto SpaceX: one filer's rows are not an identifier. Three
        # independent filers labelling the same security are.
        hits = [_fts_hit(GIGA_ACC, "1713833", "Gigafund", "2026-08-12")]
        docs = dict(_giga_docs())
        for i, cik in enumerate(("2000001", "2000002")):
            acc = f"0009{i}9999-26-00000{i}"
            hits.append(_fts_hit(acc, cik, f"Corroborator {i}", "2026-08-12"))
            d = f"{cik}/{acc.replace('-', '')}"
            docs[f"{d}/index"] = ["informationtable.xml", "primary_doc.xml"]
            docs[f"{d}/informationtable.xml"] = (FIX / "13f_gigafund_infotable.xml").read_text()
            docs[f"{d}/primary_doc.xml"] = (FIX / "13f_gigafund_primary.xml").read_text()
        g, t = _serve_13f(hits, docs, total=3)
        with g, t:
            out = fetch_13f_holders("SpaceX", known_names=["Space Exploration Technologies Corp."])
        assert out["cusip_seen"] == "84615Q103"
        assert out["cusips_seen"] == ["84615Q103"]

    def test_a_near_miss_issuer_name_is_rejected(self):
        # Gigafund's table also holds ANGEL STUDIOS INC; a query about it must
        # not pick up the SpaceX row, and vice versa.
        g, t = _serve_13f([_fts_hit(GIGA_ACC, "1713833", "Gigafund", "2026-08-12")],
                          _giga_docs())
        with g, t:
            out = fetch_13f_holders("Angel Studios", known_names=["Angel Studios Inc"])
        assert len(out["holders"]) == 1
        assert out["holders"][0]["shares"] == 19459882          # the Angel row
        assert out["cusip_seen"] is None, "one filer does not name an identifier"

    def test_option_rows_are_not_holdings(self):
        """20 of BNP's 21 real SpaceX rows are options — shares UNDERLYING a
        contract, owned by nobody. Counting them multiplies a position."""
        docs = {f"{BNP_DIR}/index": ["infotable.xml"],
                f"{BNP_DIR}/infotable.xml": (FIX / "13f_bnp_infotable.xml").read_text()}
        g, t = _serve_13f([_fts_hit(BNP_ACC, "1166588", "BNP PARIBAS FINANCIAL MARKETS",
                                    "2026-08-11")], docs)
        with g, t:
            out = fetch_13f_holders("SpaceX",
                                    known_names=["Space Exploration Technologies Corp"])
        assert len(out["holders"]) == 1
        assert out["holders"][0]["shares"] == 707796            # the Equity row only
        assert out["holders"][0]["share_class"] == "Equity"

    @pytest.mark.parametrize("title, cusip, counted", [
        ("PUT", "874039950", False),                 # 682,000 beside 545,524 shares of TSMC, the filer's own two rows
        ("CALL", "874039900", False), ("Puts", "874039950", False), (" call ", "874039900", False),
        ("PUT", "874039100", False),                 # under the receipts' own number, as on State Street's S&P 500 fund
        ("SPONSORED ADS", "874039100", True),
        ("KWEB COVERD CALL", "874039100", True),     # a fund that sells calls, held in shares
        ("CALL LKD 46", "874039100", True),          # a note
        ("EQUITY", "874039950", True),               # New Jersey's pension fund numbers shares so
        (None, "874039100", True)])
    def test_an_option_its_filer_did_not_mark(self, title, cusip, counted):
        """Findings item 361."""
        docs = _table(("TAIWAN SEMICONDUCTOR MFG LTD", "SPONSORED ADS", "874039100", 545524),
                      ("TAIWAN SEMICONDUCTOR MFG LTD", title, cusip, 682000))
        if title is None:
            docs = docs.replace("<titleOfClass>None</titleOfClass>", "")
        assert [r["shares"] for r in sec_13f._13f_rows(docs)] == [545524, *([682000] if counted else [])]

    @pytest.mark.parametrize("title, cusip, counted", [
        ("NOTE 3.750% 3/1", "531229AP7", False), ("OTHER", "531229AP7", False),
        ("CMN", "531229AP7", False),                 # the number tells, not the title
        ("COM", "012621E10", True),                  # CNO's 12621E103 behind a zero: the check digit does not fit
        ("COMMON STOCK - FOREIGN", "00BYYHL23", True),        # AB InBev's number in London behind two zeros
        ("COM SER A", "531229771", True), ("COM SER A", "N/A", True)])
    def test_a_bond_counted_as_shares(self, title, cusip, counted):
        """The State of Wisconsin states 4,000,000 "SH" of Liberty Media's convertible notes."""
        rows = sec_13f._13f_rows(_table(("LIBERTY MEDIA CORP DEL", title, cusip, 4_000_000)))
        assert [r["shares"] for r in rows] == ([4_000_000] if counted else [])

    def test_namespaced_tables_parse_like_plain_ones(self):
        # BNP's agent writes ns1:-prefixed XML; Gigafund's writes bare tags.
        # The {*} wildcard must serve both or half the filings silently vanish.
        docs = {f"{BNP_DIR}/index": ["infotable.xml"],
                f"{BNP_DIR}/infotable.xml": (FIX / "13f_bnp_infotable.xml").read_text()}
        g, t = _serve_13f([_fts_hit(BNP_ACC, "1166588", "BNP", "2026-08-11")], docs)
        with g, t:
            out = fetch_13f_holders("SpaceX",
                                    known_names=["Space Exploration Technologies Corp"])
        assert out["holders"], "the ns1: table parsed to nothing"

    def test_a_known_cusip_matches_rows_whatever_the_name(self):
        # CUSIP match stands alone: the row is taken even when the query name
        # matches nothing (the name path stays active BESIDE it, so a second
        # cusip can still be learned — see the multi-cusip test).
        g, t = _serve_13f([_fts_hit(GIGA_ACC, "1713833", "Gigafund", "2026-08-12")],
                          _giga_docs())
        with g, t:
            out = fetch_13f_holders("whatever name", cusips=["84615Q103"])
        assert len(out["holders"]) == 1
        assert out["holders"][0]["shares"] == 171826745

    def test_a_cusip_needs_three_independent_filers_to_join_the_union(self):
        # Unanimity of ONE is how Palantir's cusip got stamped onto SpaceX: a
        # single filer's (mis)labelled row must not name an identifier. One
        # filer → nothing believed; the already-stored cusips always stay.
        g, t = _serve_13f([_fts_hit(GIGA_ACC, "1713833", "Gigafund", "2026-08-12")],
                          _giga_docs())
        with g, t:
            out = fetch_13f_holders("SpaceX",
                                    known_names=["Space Exploration Technologies Corp."])
        assert out["cusips_seen"] == [], "one filer is not corroboration"
        assert out["cusip_seen"] is None
        with g, t:
            out = fetch_13f_holders("SpaceX", cusips=["84615Q103"],
                                    known_names=["Space Exploration Technologies Corp."])
        assert out["cusips_seen"] == ["84615Q103"], "stored cusips always stay"

    def test_amendments_newest_per_filer_wins(self):
        old_acc = "0001140361-26-000001"
        docs = _giga_docs()
        docs[f"1713833/{old_acc.replace('-', '')}/index"] = []   # would 404 anyway
        # The OLD filing first: EFTS orders by relevance, not date, so
        # "keep the first hit" and "keep the newest" are different rules and
        # only the second one is right.
        hits = [_fts_hit(old_acc, "1713833", "Gigafund", "2026-05-01"),
                _fts_hit(GIGA_ACC, "1713833", "Gigafund", "2026-08-12")]
        g, t = _serve_13f(hits, docs)
        with g, t:
            out = fetch_13f_holders("SpaceX", known_names=["Space Exploration Technologies Corp."])
        assert out["filings_fetched"] == 1                      # one per filer
        assert out["holders"][0]["source_url"].endswith(f"{GIGA_ACC}-index.htm")

    def test_limit_caps_the_fetches_while_discovery_sweeps_wider(self):
        # The OLD contract capped the paging at the limit — which is exactly
        # how NVIDIA stayed invisible: a mega-filer's row ranks near the
        # bottom of thousands of relevance-ordered hits. Discovery now sweeps
        # past the limit (so priority filers can be FOUND); the limit binds on
        # the documents actually FETCHED.
        hits = [_fts_hit(f"000114036{i}-26-03250{i % 10}", str(1000 + i), f"Filer {i}",
                         "2026-08-01") for i in range(30)]
        docs = {}
        for i in range(30):
            d = f"{1000 + i}/000114036{i}2603250{i % 10}"
            docs[f"{d}/index"] = []
        g, t = _serve_13f(hits, docs, total=3000)
        with g as get_mock, t:
            out = fetch_13f_holders("X", known_names=["X"], limit=10)
        fts_calls = [c for c in get_mock.call_args_list
                     if c.args[0] == sec_client.SEARCH_URL]
        assert len(fts_calls) >= 2, "discovery pages PAST the fetch limit"
        assert out["filings_total"] == 3000
        assert out["filings_fetched"] == 10, "the limit binds on fetches"

    def test_limit_binds_even_when_a_page_overflows(self):
        # EFTS documents 10 hits a page and has returned 91 in one response —
        # the cap must bind on filings accepted, not pages requested, or
        # --limit 100 quietly reads 187.
        hits = [_fts_hit(f"000114036{i:02d}-26-032507", str(2000 + i), f"F{i}",
                         "2026-08-01") for i in range(40)]
        docs = {}
        for i in range(40):
            docs[f"{2000 + i}/000114036{i:02d}26032507/index"] = []
        def one_big_page(url, params=None):
            if url == sec_client.SEARCH_URL:
                return {"hits": {"total": {"value": 40}, "hits": hits}}   # all at once
            key = url.split("/data/")[1].rsplit("/", 1)[0]
            return {"directory": {"item": [{"name": n} for n in docs.get(f"{key}/index", [])]}}
        with patch.object(sec_client, "_get", side_effect=one_big_page), \
             patch.object(sec_client, "_get_text", side_effect=AssertionError):
            out = fetch_13f_holders("X", known_names=["X"], limit=15)
        assert out["filings_fetched"] == 15


def _serve_sweep(totals: dict, hits_for: dict, fail: set = frozenset()):
    """Mock _get for the discovery sweep alone: `totals[q]` is a query's total,
    `hits_for[q]` its hits, served 100 a page (as EFTS does); a query in `fail`
    answers 500."""
    import httpx
    asked: dict = {}

    def _get(url, params=None):
        assert url == sec_client.SEARCH_URL
        q = (params or {}).get("q", "").strip('"')
        asked.setdefault(q, []).append(int((params or {}).get("from", 0)))
        if q in fail:
            raise httpx.HTTPStatusError("500", request=None, response=httpx.Response(500))
        frm = asked[q][-1]
        return {"hits": {"total": {"value": totals[q]}, "hits": hits_for.get(q, [])[frm:frm + 100]}}
    return patch.object(sec_client, "_get", side_effect=_get), asked


def _filers(prefix, n):
    return [_fts_hit(f"{prefix}{i:06d}-26-000001", str(int(prefix) * 10 ** 6 + i), f"F{prefix}-{i}", "2026-10-01")
            for i in range(n)]


class TestDiscoveryCap:
    """Every search has a cap of its own (findings item 356); it was one for all,
    which the first search of a widely-held issuer spent (item 53)."""

    def test_no_search_spends_anothers(self):
        g, asked = _serve_sweep({"A": 2600, "B": 9000}, {"A": _filers("1", 2600), "B": _filers("2", 2600)})
        with g:
            a, b = (sec_13f._13f_filings_for(q, 100) for q in ("A", "B"))
        assert (len(a[0]), a[1:]) == (2500, (2600, 0)) and (len(b[0]), b[1:]) == (2500, (9000, 0))
        assert asked["A"] == asked["B"] == list(range(0, 2500, 100))

    def test_the_first_page_lost_beside_other_searches_is_counted(self):
        g, asked = _serve_sweep({"B": 9000}, {}, fail={"B"})
        with g:
            assert sec_13f._13f_filings_for("B", 100) == ([], 0, 1)
        assert asked["B"] == [0]


class TestASearchNotAnsweredIsCounted:
    """Findings item 331. On 2026-12-22 EDGAR's full-text index answered 500 to
    fifteen searches for Berkshire's holders within three minutes: the sweep's
    failed pages were logged and nothing else, the by-CIK batches went into a
    note, and the run wrote 278 holders where it had written 375 and said ok."""

    @staticmethod
    def _sweep_failing_at(offset, error):
        hits = _filers("1", 400)
        asked = []

        def _get(url, params=None):
            frm = int((params or {}).get("from", 0))
            asked.append(frm)
            if frm == offset:
                raise error
            return {"hits": {"total": {"value": 400}, "hits": hits[frm:frm + 100]}}
        return patch.object(sec_client, "_get", side_effect=_get), asked

    def test_a_later_page_that_fails_keeps_what_was_read_and_is_counted(self):
        import httpx
        req = httpx.Request("GET", sec_client.SEARCH_URL)
        g, asked = self._sweep_failing_at(200, httpx.HTTPStatusError(
            "500", request=req, response=httpx.Response(500, request=req)))
        with g:
            filings, total, failed = sec_13f._13f_filings_for("A", 100)
        assert (len(filings), total, failed) == (200, 400, 1) and asked == [0, 100, 200]

    @pytest.mark.parametrize("error", ["ReadTimeout", "PartialAnswer"])
    def test_a_page_lost_any_other_way_is_counted_too(self, error):
        # a stall after the client's retry, an answer the index did not finish
        # (item 320): before, either one ended the whole run without a holder
        import httpx
        exc = sec_client.PartialAnswer("the search timed out") if error == "PartialAnswer" else httpx.ReadTimeout("stalled")
        g, _ = self._sweep_failing_at(100, exc)
        with g:
            filings, _, failed = sec_13f._13f_filings_for("A", 100)
        assert len(filings) == 100 and failed == 1

    def test_every_search_that_stays_unanswered_is_one(self):
        edgar = berkshire(fail={A: 9, BRK: 9})
        with edgar.serve():
            out = fetch_13f_holders(BRK, cusips=[A, B], limit=5)
        assert out["searches_failed"] == 2 and {h["filer_cik"] for h in out["holders"]} == {"401", "201", "202", "302", "303"}

    def test_the_only_search_s_first_page_failing_is_still_the_search_being_down(self):
        import httpx
        with berkshire(fail={BRK: 9}).serve(), pytest.raises(httpx.HTTPStatusError):
            fetch_13f_holders(BRK)

    def test_the_run_is_told_every_search_lost_sweep_and_by_cik(self):
        small, docs = _small_filers(3)
        g, t, _ = _serve_by_cik(small, [], docs, fail_cik_search=True)
        with g, t:
            out = fetch_13f_holders("X", known_names=["X"], limit=5, priority_ciks={"0000000042"})
        assert out["searches_failed"] == 1 and out["priority_failed"] == 1

    def test_the_sweep_s_lost_pages_reach_the_run(self):
        with patch.object(sec_13f, "_13f_filings_for", return_value=([], 0, 3)):
            assert fetch_13f_holders("X", known_names=["X"])["searches_failed"] == 3

    def test_a_run_that_lost_nothing_says_zero(self):
        small, docs = _small_filers(3)
        g, t, _ = _serve_by_cik(small, [], docs)
        with g, t:
            assert fetch_13f_holders("X", known_names=["X"], limit=5)["searches_failed"] == 0


class TestATableNotReadIsCounted:
    """Findings item 362. A filing the network did not bring was skipped like one
    without a table: a holder missing, and the run said ok."""

    @staticmethod
    def _read(**kw):
        edgar = berkshire(**kw)
        with edgar.serve():
            return fetch_13f_holders(BRK, cusips=[A, B], limit=5), edgar

    @pytest.mark.parametrize("document", ["index.json", "infotable.xml"])
    def test_the_holder_is_missing_and_said_to_be(self, document):
        whole, _ = self._read()
        out, _ = self._read(lost={("201", document): 9})
        assert whole["tables_failed"] == 0 and out["tables_failed"] == 1 and out["searches_failed"] == 0
        assert [h for h in whole["holders"] if h["filer_cik"] != "201"] == out["holders"], "everybody else is read"

    def test_a_table_without_its_quarter_is_not_used(self):
        """The first document says the quarter: without it the position would
        stand on the day of the filing."""
        whole, _ = self._read()
        assert {h["period"] for h in whole["holders"]} == {"2026-09-30"}
        out, _ = self._read(lost={("201", "primary_doc.xml"): 9})
        assert out["tables_failed"] == 1 and "201" not in {h["filer_cik"] for h in out["holders"]}
        assert {h["period"] for h in out["holders"]} == {"2026-09-30"}

    @pytest.mark.parametrize("document, period", [("index.json", None), ("infotable.xml", None), ("primary_doc.xml", DAY)])
    def test_a_filing_without_the_document_is_an_answer(self, document, period):
        """404: counted as a loss, the company would never be read to the end."""
        out, _ = self._read(lost={("201", document): 9}, answer=404)
        assert out["tables_failed"] == 0
        assert [h["period"] for h in out["holders"] if h["filer_cik"] == "201"] == ([period] if period else [])

    def test_the_next_reading_asks_for_it_again(self):
        """A first reading that learns an identifier reads a second time."""
        edgar = berkshire(lost={("301", "infotable.xml"): 1})
        with edgar.serve():
            out = fetch_13f_holders(BRK, cusips=[A], limit=5)
        assert out["passes"] == 2 and out["tables_failed"] == 0 and "301" in {h["filer_cik"] for h in out["holders"]}

    def test_the_note_says_both_losses(self):
        from app.scraper.runner_sec_filings import _13f_selection_note
        data = {"filings_fetched": 352, "filings_total": 7196, "priority_found": 64, "priority_known": 1745}
        read = "352/7196 filings read; known filers: 64 of 1745 found by CIK"
        assert _13f_selection_note({**data, "tables_failed": 2}) == f"lost to the network: 2 filing(s); {read}"
        assert _13f_selection_note({**data, "searches_failed": 15, "tables_failed": 2}) == (
            f"lost to the network: 15 search(es) of the full-text index and 2 filing(s); {read}")


class TestAnyStart:
    """Findings item 356. Which holders of Berkshire the graph had — 186 or 358 —
    and how many shares each hung on which CUSIP was known when the run began."""

    @staticmethod
    def _read(edgar, **kw):
        with edgar.serve():
            return fetch_13f_holders(BRK, limit=5, **kw)

    @pytest.mark.parametrize("start", [[], [A], [B], [A, B], [B, A]], ids=["the name", "A", "B", "A B", "B A"])
    def test_the_answer_is_the_same(self, start):
        out = self._read(berkshire(), cusips=start)
        got = {(h["filer_cik"], h["share_class"]): h["shares"] for h in out["holders"]}
        assert got == {
            ("301", "CL A"): 7, ("301", "Equities"): 7000, ("302", "CL A"): 8, ("302", "CL B NEW"): 8000,       # class A's sample
            ("303", "CL A"): 9, ("303", "Equities"): 9000, ("101", "CL A"): 1, ("102", "CL A"): 2,
            ("401", "Equities"): 4000, ("201", "CL B NEW"): 10, ("202", "CL B NEW"): 20,                        # class B's
            ("105", "CL A"): 5, ("205", "CL B NEW"): 50, ("104", "CL A"): 4, ("204", "CL B NEW"): 40}           # the name's
        assert out["holders"] == self._read(berkshire(), cusips=[A, B])["holders"], "in one order, too"
        assert out["cusips_seen"] == [A, B] and out["filings_fetched"] == 12

    def test_what_was_learned_is_said(self):
        assert [(o["passes"], o["extra_filers"]) for o in (self._read(berkshire(), cusips=s) for s in ([A, B], [A], []))] == [
            (1, 0), (2, 3), (2, 7)]

    def test_no_search_is_made_twice_and_no_table_fetched_twice(self):
        edgar = berkshire()
        self._read(edgar, cusips=[A], priority_ciks={"107"})
        assert sorted(edgar.searched) == sorted((q, by_cik, 0) for q in (A, B, BRK) for by_cik in (False, True))
        assert len(edgar.fetched) == len(set(edgar.fetched)) == 13

    def test_a_lost_search_is_made_again_by_the_next_reading(self):
        out = self._read(berkshire(fail={BRK: 1}), cusips=[A])
        assert out["searches_failed"] == 0 and {"105", "205"} <= {h["filer_cik"] for h in out["holders"]}

    def test_a_known_filer_is_read_beside_every_sample(self):
        out = self._read(berkshire(), cusips=[A, B], priority_ciks={"0000000107", "0000000401"})
        assert {h["filer_cik"] for h in out["holders"]} == {        # 401 is no longer of class B's five: 203 is
            "301", "302", "303", "101", "102", "107", "401", "201", "202", "203", "105", "205", "104", "204"}
        assert out["priority_found"] == 2 and out["filings_fetched"] == 14

    @pytest.mark.parametrize("filed, shares", [
        ([("2026-08-10", CLASS_A, 1), (DAY, CLASS_B, 2)], 2),         # each search finds one of the two
        ([(DAY, CLASS_B, 2), ("2026-08-10", CLASS_A, 1)], 2),
        ([(DAY, CLASS_A, 1), (DAY, CLASS_B, 2)], 2),                  # one day: the later number, an amendment
        ([(DAY, CLASS_B, 2), (DAY, CLASS_A, 1)], 1),
    ])
    def test_a_filer_in_two_samples_is_read_in_its_newest_filing(self, filed, shares):
        out = self._read(Edgar13F([("301", day, [(*row, n)]) for day, row, n in filed]), cusips=[A, B])
        assert [h["shares"] for h in out["holders"]] == [shares]

    def test_a_trust_s_funds_are_not_all_searched_for(self):
        """An identifier brings a sample of its own; iShares Trust has 59 under one code."""
        funds = [f"46428{i}{i}00" for i in range(1, 8)]
        rows = [(str(500 + n), DAY, [("ISHARES TR", f"FUND {i}", c, 1) for i, c in enumerate(funds[:7 - n % 3])]) for n in range(9)]
        edgar = Edgar13F(rows)
        with edgar.serve():
            out = fetch_13f_holders("ISHARES TR", limit=9)
        assert out["cusips_seen"] == funds[:4] and {q for q, *_ in edgar.searched} == {"ISHARES TR", *funds[:4]}
        assert len(out["holders"]) == 3 * (7 + 6 + 5), "their rows are the trust's all the same"

    def test_the_most_reported_are_searched_for_first(self):
        funds = [f"46428{i}{i}00" for i in range(1, 7)]                   # the later the code, the more hold it
        edgar = Edgar13F([(str(500 + n), DAY, [("ISHARES TR", f"FUND {i}", c, 1) for i, c in enumerate(funds) if n < 3 + i]) for n in range(8)])
        with edgar.serve():
            assert fetch_13f_holders("ISHARES TR")["cusips_seen"] == funds[2:]

    @pytest.mark.parametrize("filers, learned", [(2, []), (3, [B])])
    def test_three_filers_teach_an_identifier(self, filers, learned):
        edgar = Edgar13F([(str(200 + i), DAY, [(*CLASS_B, 1)]) for i in range(filers)])
        assert self._read(edgar)["cusips_seen"] == learned

    def test_the_total_is_the_largest_searchs(self):
        """What a run could have read (findings item 57): here the CUSIP's five, not the name's three."""
        edgar = Edgar13F([(str(200 + i), DAY, [(*(CLASS_B if i < 3 else ODD_B), 1)]) for i in range(5)])
        out = self._read(edgar)
        assert (out["filings_total"], out["filings_fetched"], out["passes"], out["extra_filers"]) == (5, 5, 2, 2)

    def test_a_preferred_issue_is_not_searched_for(self):
        wfc, pfd = ("WELLS FARGO CO NEW", "COM", "949746101", 9), ("WELLS FARGO CO NEW", "PERP PFD CNV A", "949746804", 1)
        edgar = Edgar13F([(str(600 + i), DAY, [wfc, pfd]) for i in range(4)] + [("700", DAY, [pfd])])
        with edgar.serve():
            out = fetch_13f_holders("WELLS FARGO & CO", known_names=["WELLS FARGO & CO"], cusips=["949746101"])
        assert out["cusips_seen"] == ["949746101"] and "949746804" not in {q for q, *_ in edgar.searched}

    def test_edgars_tag_is_in_no_table(self):
        edgar = Edgar13F([(str(600 + i), DAY, [("WELLS FARGO & COMPANY", "COM", "949746101", 9)]) for i in range(3)])
        with edgar.serve():
            out = fetch_13f_holders("WELLS FARGO & COMPANY/MN")
        assert len(out["holders"]) == 3 and edgar.searched[0][0] == "WELLS FARGO & COMPANY"


class TestTheListOfAQuarter:
    """A manager's holdings are read in the list of its newest quarter, as its
    amendments leave it (`sec_13f._newest`, `_13f_list`)."""

    JUNE, LIST, LATE = "2026-06-30", "2026-11-16", "2026-11-18"

    @staticmethod
    def _read(*filings):
        """({(shares, quarter, which of the filings it cites), …}, the run's answer, the EDGAR asked)"""
        edgar = Edgar13F([("301", *f) for f in filings])
        with edgar.serve():
            out = fetch_13f_holders(BRK, known_names=[BRK], cusips=[A, B])
        cited = {f[1]: i for i, f in enumerate(edgar.filings)}
        return {(h["shares"], h["period"], cited[h["source_url"].split("/")[-1][:20]]) for h in out["holders"]}, out, edgar

    @pytest.mark.parametrize("turn", [1, -1])
    def test_a_late_correction_of_june_is_not_the_newest_list(self, turn):
        """Royal Bank of Canada at Berkshire, 2026-12-30."""
        september, june = (self.LIST, [(*CLASS_A, 5)]), (self.LATE, [(*CLASS_A, 4)], self.JUNE, "RESTATEMENT")
        held, out, _ = self._read(*[september, june][::turn])
        assert held == {(5, "2026-09-30", 0 if turn == 1 else 1)} and out["filings_fetched"] == 1

    def test_the_quarter_decides_between_two_searches_too(self):
        held, _, _ = self._read((self.LATE, [(*CLASS_A, 4)], self.JUNE, "RESTATEMENT"), (self.LIST, [(*CLASS_B, 5)]))
        assert held == {(5, "2026-09-30", 1)}

    def test_an_amendment_that_restates_the_list_replaces_it(self):
        held, _, edgar = self._read((self.LIST, [(*CLASS_A, 5), (*CLASS_B, 9)]), (self.LATE, [(*CLASS_A, 6)], QUARTER, "RESTATEMENT"))
        assert held == {(6, QUARTER, 1)} and len(edgar.fetched) == 1

    def test_one_that_adds_holdings_leaves_it_standing(self):
        held, _, _ = self._read((self.LIST, [(*CLASS_A, 5), SOLAR, ("ACME", "COM", "000360206", 1)]),
                                (self.LATE, [(*CLASS_B, 9)], QUARTER, "NEW HOLDINGS"))
        assert held == {(5, QUARTER, 0), (9, QUARTER, 1)}

    def test_what_it_adds_to_a_position_is_added(self):
        """Invesco's of 31 March 2026: 101 rows, each of a security its list has."""
        held, _, _ = self._read((self.LIST, [(*CLASS_A, 5), SOLAR, ("ACME", "COM", "000360206", 1)]),
                                (self.LATE, [(*CLASS_A, 2)], QUARTER, "NEW HOLDINGS"))
        assert held == {(7, QUARTER, 1)}

    def test_one_after_the_other(self):
        """Davidson Kempner's: five amendments to one list, each naming what was confidential till then."""
        held, _, _ = self._read((self.LIST, [(*CLASS_A, 5), SOLAR, ("ACME", "COM", "000360206", 1)]),
                                ("2026-11-17", [(*CLASS_A, 2)], QUARTER, "NEW HOLDINGS"), (self.LATE, [(*CLASS_A, 1)], QUARTER, "NEW HOLDINGS"))
        assert held == {(8, QUARTER, 2)}

    @pytest.mark.parametrize("named, shares", [([(*CLASS_A, 6), SOLAR], 6),                                    # two of four: the list again
                                               ([(*CLASS_A, 6)], 11)])
    def test_one_that_names_half_of_the_list_is_the_list_again(self, named, shares):
        """T. Rowe Price Investment Management's of 31 December 2025 is marked as adding and states every position anew."""
        rest = [("ACME", "COM", "000360206", 1), ("ROE", "COM", "000361105", 1)]
        held, _, _ = self._read((self.LIST, [(*CLASS_A, 5), SOLAR, *rest]), (self.LATE, named, QUARTER, "NEW HOLDINGS"))
        assert held == {(shares, QUARTER, 1)}

    @pytest.mark.parametrize("answer, failed, shares", [(503, 1, []),         # lost: a holder is missing, and counted
                                                        (404, 0, [5])])       # an amendment without a table changes none
    def test_an_amendment_whose_table_does_not_come(self, answer, failed, shares):
        edgar = Edgar13F([("301", self.LIST, [(*CLASS_A, 5), SOLAR]), ("301", self.LATE, [(*CLASS_B, 9)], QUARTER, "RESTATEMENT")],
                         lost={("301", "infotable.xml"): 1}, answer=answer)
        with edgar.serve():
            out = fetch_13f_holders(BRK, known_names=[BRK], cusips=[A, B])
        assert (out["tables_failed"], [h["shares"] for h in out["holders"]]) == (failed, shares)


class TestQuarterlyDeadlines:
    """The gate's calendar: quarter end + 45 days, computed not hardcoded."""

    def test_mid_quarter_the_last_deadline_is_the_previous_quarters(self):
        from datetime import date
        from app.scraper.sec_13f import latest_13f_deadline, next_13f_deadline
        assert latest_13f_deadline(date(2026, 8, 20)) == date(2026, 8, 14)
        assert next_13f_deadline(date(2026, 8, 20)) == date(2026, 11, 14)

    def test_deadline_day_itself_counts_as_passed(self):
        from datetime import date
        from app.scraper.sec_13f import latest_13f_deadline, next_13f_deadline
        assert latest_13f_deadline(date(2026, 8, 14)) == date(2026, 8, 14)
        assert next_13f_deadline(date(2026, 8, 14)) == date(2026, 11, 14)

    def test_the_year_boundary_reaches_back_to_november(self):
        # Early January: Sep 30 + 45d = Nov 14 is the last one passed; the
        # December quarter is due Feb 14 (Dec 31 + 45d).
        from datetime import date
        from app.scraper.sec_13f import latest_13f_deadline, next_13f_deadline
        assert latest_13f_deadline(date(2026, 1, 5)) == date(2025, 11, 14)
        assert next_13f_deadline(date(2026, 1, 5)) == date(2026, 2, 14)

    def test_may_15_not_may_14_the_45_days_are_counted_not_assumed(self):
        from datetime import date
        from app.scraper.sec_13f import latest_13f_deadline
        assert latest_13f_deadline(date(2026, 5, 20)) == date(2026, 5, 15)


class TestBackoff:
    def test_a_429_with_retry_after_is_retried_once(self):
        import httpx
        calls = []

        def fake_get(url, params=None):
            calls.append(url)
            if len(calls) == 1:
                return httpx.Response(429, headers={"Retry-After": "0"},
                                      request=httpx.Request("GET", url))
            return httpx.Response(200, json={"ok": True},
                                  request=httpx.Request("GET", url))

        with patch.object(sec_client, "_get_client") as client:
            client.return_value.get.side_effect = fake_get
            out = sec_client._get("https://efts.sec.gov/x")
        assert out == {"ok": True} and len(calls) == 2

    def test_a_second_429_raises(self):
        import httpx

        def always_429(url, params=None):
            return httpx.Response(429, headers={"Retry-After": "0"},
                                  request=httpx.Request("GET", url))

        with patch.object(sec_client, "_get_client") as client:
            client.return_value.get.side_effect = always_429
            with pytest.raises(httpx.HTTPStatusError):
                sec_client._get("https://efts.sec.gov/x")


class TestCusipFromSchedules:
    def test_both_spellings_reach_the_parsed_filing(self):
        for fixture in ("13g_vanguard.xml", "13ga_vanguard_held.xml"):
            raw = (FIX / fixture).read_text()
            parsed = sec_13dg_xml._parse_13dg_xml(raw)
            assert parsed and parsed.get("issuer_cusip"), fixture


class TestTheDateWindow:
    """Relevance ordering serves 2022 filings for a widely-held issuer — the
    Televisa smoke run wrote "current" positions with as-of dates spanning four
    years. The window keeps the search inside the current reporting period."""

    def _fts_params(self, **kw):
        g, t = _serve_13f([_fts_hit(GIGA_ACC, "1713833", "Gigafund", "2026-08-12")],
                          _giga_docs())
        with g as get_mock, t:
            fetch_13f_holders("SpaceX", known_names=["Space Exploration Technologies Corp."],
                              **kw)
        fts = next(c for c in get_mock.call_args_list
                   if c.args[0] == sec_client.SEARCH_URL)
        return fts.args[1] if len(fts.args) > 1 else fts.kwargs.get("params", fts.args[1])

    def test_the_default_window_is_one_period_plus_the_deadline(self):
        from datetime import datetime, timedelta, timezone
        params = self._fts_params()
        assert params["dateRange"] == "custom"
        start = datetime.fromisoformat(params["startdt"])
        expect = datetime.now(timezone.utc).date() - timedelta(days=135)
        assert abs((start.date() - expect).days) <= 1
        assert params["enddt"] == datetime.now(timezone.utc).date().isoformat()

    def test_zero_disables_the_window(self):
        params = self._fts_params(window_days=0)
        assert "dateRange" not in params and "startdt" not in params


class TestSharesFromTheCoverPage:
    """A multi-class issuer's per-class share counts never reach the aggregated
    XBRL endpoints (dimensioned facts don't), so SpaceX's holders had counts
    and no percentages while every news article computed 4.2% for Alphabet —
    from the 10-Q cover, which states the classes to the share."""

    COVER = (FIX / "10q_spacex_cover.htm").read_text()

    def _serve(self, forms, cover=None, concept_404=True):
        import httpx

        def _get(url, params=None):
            if "companyconcept" in url:
                if concept_404:
                    raise httpx.HTTPStatusError("404", request=httpx.Request("GET", url),
                                                response=httpx.Response(404))
                return {"units": {"shares": [{"end": "2026-06-30", "val": 999}]}}
            if "submissions" in url:
                n = len(forms)
                return {"filings": {"recent": {
                    "form": forms,
                    "accessionNumber": [f"0001628280-26-05253{i}" for i in range(n)],
                    "primaryDocument": ["spcx-20260630.htm"] * n}}}
            raise httpx.ConnectError(f"unexpected {url}")

        def _get_text(url, params=None):
            if url.endswith(".htm"):
                return cover if cover is not None else self.COVER
            raise httpx.ConnectError(f"unexpected {url}")

        return patch.object(sec_client, "_get", side_effect=_get), \
               patch.object(sec_client, "_get_text", side_effect=_get_text)

    def test_the_classes_are_summed(self):
        g, t = self._serve(["SCHEDULE 13G", "10-Q"])
        with g, t:
            out = sec_shares.unbundled_total(sec_shares.fetch_shares_outstanding_detail("0001181412"))
        assert out == 13_181_779_945          # 7,696,293,669 A + 5,485,486,276 B

    def test_the_concept_api_still_wins_when_it_answers(self):
        g, t = self._serve(["10-Q"], concept_404=False)
        with g, t as text_mock:                # the count is of 2026-06-30, and one fifteen months old is none
            out = sec_shares.unbundled_total(sec_shares.fetch_shares_outstanding_detail("0000320193", on="2026-08-12"))
        assert out == 999
        assert not text_mock.called, "no cover fetch when the cheap endpoint answers"

    def test_a_20f_filer_gets_no_cover_fallback(self):
        """A foreign private issuer's cover counts UNDERLYING shares while 13F
        filers report GDRs — Televisa's GDR bundles 585 of them, so that
        division is wrong by 585x. No denominator beats a wrong one."""
        g, t = self._serve(["SCHEDULE 13G", "20-F", "6-K"])
        with g, t:
            assert sec_shares.unbundled_total(sec_shares.fetch_shares_outstanding_detail("0000912892")) is None

    def test_an_echoed_fact_is_not_double_counted(self):
        doubled = self.COVER + self.COVER      # same contextRefs repeated
        g, t = self._serve(["10-Q"], cover=doubled)
        with g, t:
            assert sec_shares.unbundled_total(sec_shares.fetch_shares_outstanding_detail("0001181412")) == 13_181_779_945


class TestShortForm:
    def test_both_eras_spellings_collapse_to_the_number(self):
        from app.scraper.sec_client import _short_form
        assert _short_form("SCHEDULE 13G/A") == "13G/A"
        assert _short_form("SC 13D") == "13D"
        assert _short_form("SCHEDULE 13G") == "13G"
        assert _short_form("13F-HR") == "13F"
        assert _short_form("13F-HR/A") == "13F/A"

    def test_unknown_shapes_pass_through_not_guessed(self):
        from app.scraper.sec_client import _short_form
        assert _short_form("4") == "4"
        assert _short_form(None) is None
        assert _short_form("") is None


def _table(*rows):
    body = "".join(
        f"<infoTable><nameOfIssuer>{issuer}</nameOfIssuer><titleOfClass>{title}</titleOfClass>"
        f"<cusip>{cusip}</cusip><value>1</value><shrsOrPrnAmt><sshPrnamt>{n}</sshPrnamt>"
        f"<sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt></infoTable>" for issuer, title, cusip, n in rows)
    return f'<informationTable xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable">{body}</informationTable>'


def _serve_tables(tables: dict):
    """Mocks for filers and their tables: {cik: [(issuer, title, cusip, shares), …]}."""
    hits, docs = [], {}
    for i, (cik, rows) in enumerate(tables.items()):
        acc = f"000{cik}-26-00000{i}"
        d = f"{cik}/{acc.replace('-', '')}"
        hits.append(_fts_hit(acc, cik, f"Filer {cik}", "2026-11-10"))
        docs[f"{d}/index"] = ["infotable.xml"]
        docs[f"{d}/infotable.xml"] = _table(*rows).replace("&", "&amp;")
    return _serve_13f(hits, docs)


class TestWhoseRows:
    """Findings item 360: a manager's table lists every company beside ours."""

    FC = "First Citizens BancShares, Inc."
    SOLAR = ("FIRST SOLAR INC", "COM", "336433107", 900)
    CFG = ("CITIZENS FINANCIAL GROUP INC", "COM", "174610105", 800)
    OZK = ("INTERNATIONAL BANCSHARES CORP", "COM", "459044103", 700)

    def _read(self, tables, **kw):
        g, t = _serve_tables(tables)
        with g, t:
            out = fetch_13f_holders(self.FC, known_names=[self.FC], **kw)
        return {(h["filer_cik"], h["shares"]) for h in out["holders"]}, out

    def test_the_neighbours_are_neither_counted_nor_learned(self):
        got, out = self._read({str(1111111 * i): [("FIRST CITIZENS BANCSHARES INC", "CL A", "31946M103", i), self.SOLAR,
                                                  self.CFG, self.OZK] for i in (1, 2, 3)})
        assert got == {("1111111", 1), ("2222222", 2), ("3333333", 3)}
        assert out["cusips_seen"] == ["31946M103"] and out["cusip_seen"] == "31946M103"

    def test_the_code_tells_a_name_nobody_would_recognise(self):
        """The list's own spelling, and a class whose CUSIP nobody has stored: Neuberger
        Berman's 1,999,127 Class B shares of Berkshire stood beside its 243 Class A."""
        rows = {"1111111": [("FIRST CTZNS BANCSHARES INC N C", "CL A", "31946M103", 5), self.SOLAR],
                "2222222": [("1ST CITZ B B", "CL B", "31946M202", 7), self.CFG]}
        assert self._read(rows)[0] == set(), "no name says so"
        assert self._read(rows, cusips=["31946M103"])[0] == {("1111111", 5), ("2222222", 7)}

    def test_a_stored_identifier_that_is_none_names_nobody(self):
        got, _ = self._read({"1111111": [("SOMEBODY ELSE INC", "COM", "N/A", 5), self.SOLAR]}, cusips=["N/A", "336433"])
        assert got == set()


class TestReceiptPositions:
    """findings item 179: which 13F positions are in depositary receipts. The
    rows are the ones TSMC's and Toyota's filers really write."""

    TSM = "TAIWAN SEMICONDUCTOR MANUFACTURING CO LTD"

    def _holders(self, tables: dict):
        hits, docs = [], {}
        for i, (cik, rows) in enumerate(tables.items()):
            acc = f"000{cik}-26-00000{i}"
            d = f"{cik}/{acc.replace('-', '')}"
            hits.append(_fts_hit(acc, cik, f"Filer {cik}", "2026-11-10"))
            docs[f"{d}/index"] = ["infotable.xml"]
            docs[f"{d}/infotable.xml"] = _table(*rows)
        g, t = _serve_13f(hits, docs)
        with g, t:
            out = fetch_13f_holders(self.TSM, known_names=[self.TSM], cusips=["874039100"])
        return {(h["filer_cik"], h["share_class"]): h["receipt"] for h in out["holders"]}

    def test_the_title_names_a_receipt(self):
        got = self._holders({"1111111": [(self.TSM, "SPONSORED ADS", "874039100", 10)]})
        assert got == {("1111111", "SPONSORED ADS"): True}

    def test_a_cusip_another_filer_titles_as_a_receipt_marks_a_row_titled_com(self):
        # two of ten Toyota rows: "Com" over the ADR's CUSIP
        got = self._holders({"1111111": [(self.TSM, "ADS", "874039100", 10)],
                             "2222222": [(self.TSM, "COM", "874039100", 20)]})
        assert got == {("1111111", "ADS"): True, ("2222222", "COM"): True}

    @pytest.mark.parametrize("numbers, title, itself", [
        (["Y84629107"], "COM", True),
        (["874039100"], "COM", False),             # a receipt has a number of the United States
        (["Y84629107", "874039100"], "COM", False),
        (["Y84629107"], "CPO", False),             # a bundle traded abroad has one from abroad, too: Televisa's P4987V137
        ([None], "COM", False)])
    def test_a_number_from_abroad_is_the_shares_own(self, numbers, title, itself):
        positions = [{"share_class": title, "_cusips": {n for n in numbers if n}}]
        sec_13f._tell_apart(positions, [])
        assert positions[0]["foreign_share"] is itself

    def test_the_share_itself_is_no_receipt(self):
        # one TSMC filer holds the Taiwan share: 'COM', Y84629107
        got = self._holders({"1111111": [(self.TSM, "SPONSORED ADS", "874039100", 10)],
                             "2222222": [("TAIWAN SEMICONDUCTOR MANUFACTURING CO LTD", "COM", "Y84629107", 20)]})
        assert got == {("1111111", "SPONSORED ADS"): True, ("2222222", "COM"): False}

    def test_a_row_without_a_usable_cusip_goes_by_its_own_title(self):
        got = self._holders({"1111111": [(self.TSM, "SPONSORED ADR", "N/A", 10)],
                             "2222222": [(self.TSM, "ORD", "N/A", 20)]})
        assert got == {("1111111", "SPONSORED ADR"): True, ("2222222", "ORD"): False}

    @pytest.mark.parametrize("title, receipt", [
        ("SPONSORED ADR", True), ("SPON ADR", True), ("ADR", True), ("AMERICAN DEP SHS", True),
        ("DEPOSITARY RECEIPTS", True), ("GDR", True), ("Depository Receipt", True),
        ("COM", False), ("SHS", False), ("CL A", False), ("ORD", False), ("CLASS A COM STK", False),
        ("ADSK COM", False), ("SPONS ADR", True), ("SPONSORED", True)])
    def test_titles(self, title, receipt):
        from app.scraper.sec_13f import _RECEIPT_TITLE
        assert bool(_RECEIPT_TITLE.search(title)) is receipt



class TestOtherSecurities:
    """Findings item 340: preferred stock and warrants bear the issuer's name,
    so the name match takes them for its shares. The titles are the ones 45
    large filers wrote in their tables of 2026-09-30."""

    WFC = "WELLS FARGO CO"

    @pytest.mark.parametrize("title", [
        "PERP PFD CNV A", "PREF CONV", "PRF", "Preferred", "9.250% FXD PFD I", "SERIES A PERP PF",
        "SER A MAND CNV", "6.25 CON SER D", "CONV", "*W EXP 08/03/202", "WT", "WTS", "WARR", "Warrant", "RIGHTS",
        "6.5 DEP CUM SR D", "7 DEP CM SR A WI", "7.25% DEP SHS A", "7.25 CV SR NT 24", "NT LKD 38", "MEDIUM TERM NTS", "NOTE 12/1"])
    def test_no_share(self, title):
        from app.scraper.sec_13f import names_other_security
        assert names_other_security(title) is True

    @pytest.mark.parametrize("title", [
        "COM", "CL A", "CL B NEW", "CAP STK CL C", "COM UT LTD PTN", "COM SER C", "SER A GCI GROUP", "CMN", "Equity",
        "SPONSORED ADS", "SHS", "ORD", "CL B CONV", "UNIT", "WTW COM", "", None,
        "AMERICAN DEP SHS", "FLTG RATE NT ETF", "US TREAS 5 YR NT"])
    def test_a_share_or_not_told(self, title):
        from app.scraper.sec_13f import names_other_security
        assert names_other_security(title) is False

    def _holders(self, tables: dict):
        hits, docs = [], {}
        for i, (cik, rows) in enumerate(tables.items()):
            acc = f"000{cik}-26-00000{i}"
            d = f"{cik}/{acc.replace('-', '')}"
            hits.append(_fts_hit(acc, cik, f"Filer {cik}", "2026-11-10"))
            docs[f"{d}/index"] = ["infotable.xml"]
            docs[f"{d}/infotable.xml"] = _table(*((self.WFC, *r) for r in rows))
        g, t = _serve_13f(hits, docs)
        with g, t:
            out = fetch_13f_holders(self.WFC, known_names=[self.WFC], cusips=["949746101"])
        return {(h["filer_cik"], h["shares"]): h["other_security"] for h in out["holders"]}

    def test_the_cusip_tells_a_row_titled_cmn(self):
        got = self._holders({"1111111": [("COM", "949746101", 10), ("PERP PFD CNV A", "949746804", 1)],
                             "2222222": [("PREF CONV", "949746804", 2)],
                             "3333333": [("CMN", "949746804", 3)]})
        assert got == {("1111111", 10): False, ("1111111", 1): True, ("2222222", 2): True, ("3333333", 3): True}

    def test_one_filers_slip_does_not_take_the_common_stock_away(self):
        got = self._holders({"1111111": [("PFD", "949746101", 10)], "2222222": [("COM", "949746101", 20)],
                             "3333333": [("COM", "949746101", 30)]})
        assert set(got.values()) == {False}

    def test_a_tie_stays_a_share(self):
        got = self._holders({"1111111": [("PFD", "949746101", 10)], "2222222": [("COM", "949746101", 20)]})
        assert set(got.values()) == {False}

    @pytest.mark.parametrize("unit, price, no_share", [
        ("UNIT 02/15/2029", 46.6, True), ("UNIT 02/01/2029", 9.0, True),              # PPL's at 1.3 times its share, VSE's at a quarter
        ("UNIT 01/30/2031", 36.5, False), ("UNIT 99/99/9999", 35.7, False),           # a blank-check company's, Carnival's
        ("UNIT", 46.6, False), ("COM UNIT", 46.6, False)])
    def test_a_unit_is_a_share_where_it_costs_what_one_does(self, unit, price, no_share):
        rows = [{"cusip": "69351T106", "class": "COM", "shares": 1000, "value": 35_700},
                {"cusip": "69351T866", "class": unit, "shares": 10, "value": price * 10},
                {"cusip": "69351T866", "class": unit, "shares": 20, "value": None}]
        assert sec_13f._no_shares(rows) == ({"69351T866"} if no_share else set())

    def test_a_unit_beside_no_share_or_without_a_price_is_not_told(self):
        unit = {"cusip": "69351T866", "class": "UNIT 02/15/2029", "shares": 10, "value": 466}
        pfd = {"cusip": "69351T700", "class": "PFD", "shares": 10, "value": 250}
        assert sec_13f._no_shares([unit, pfd]) == {"69351T700"}
        assert sec_13f._no_shares([{**unit, "value": None}, {"cusip": "69351T106", "class": "COM", "shares": 10, "value": 357}]) == set()

    def test_the_shares_of_each_number(self):
        """What tells the classes of a company apart (findings item 474): the title most of its shares bear, no receipt,
        no preferred stock, no row without a number or a count."""
        rows = [{"cusip": c, "class": t, "shares": n, "value": v} for c, t, n, v in (
            ("98954M101", "COM", 10, 500), ("98954M101", "CL A", 90, 4500), ("98954M200", "CL C CAP STK", 7, None),
            ("98954M309", "SPONSORED ADS", 4, 200), ("98954M408", "PFD SER A", 5, 250), (None, "CL A", 6, 300), ("98954M507", "CL D", None, 1))]
        assert sec_13f.shares_by_number(rows) == {"98954M101": {"shares": 100, "value_usd": 5000, "class": "CL A"},
                                                  "98954M200": {"shares": 7, "value_usd": 0, "class": "CL C CAP STK"}}

    def test_without_a_cusip_the_own_title_decides(self):
        got = self._holders({"1111111": [("PFD", "N/A", 10)], "2222222": [("COM", "N/A", 20)]})
        assert got == {("1111111", 10): True, ("2222222", 20): False}
