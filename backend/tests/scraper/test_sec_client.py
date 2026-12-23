"""The SEC client (app/scraper/sec_client.py): CIK helpers, the retry after a stall, the page sizes
browse-edgar accepts.

Part of test_sec_edgar.py until 2026-11-25, when sec_edgar.py was split into modules."""
from unittest.mock import patch, MagicMock

import pytest

from app.scraper.sec_client import _cik_int, _cik_from_accession, _filing_index_url
# the module, not the class: a test class imported by name would be collected here a second time
from tests.scraper import test_sec_lookup


class TestCikHelpers:
    def test_cik_from_accession(self):
        assert _cik_from_accession("0001318605-22-000032") == "0001318605"

    def test_cik_int_strips_zeros(self):
        assert _cik_int("0001318605") == "1318605"

    def test_filing_index_url(self):
        # Readable EDGAR filing index page: /data/{cik-int}/{acc-nodash}/{acc}-index.htm
        assert _filing_index_url("0000320193", "0001104659-24-021466") == (
            "https://www.sec.gov/Archives/edgar/data/320193/"
            "000110465924021466/0001104659-24-021466-index.htm"
        )

    def test_filing_index_url_none_when_incomplete(self):
        assert _filing_index_url("", "0001104659-24-021466") is None
        assert _filing_index_url("320193", "") is None


class TestStallRetry:
    """sec.gov leaves ~1 request in 30 hanging until the read timeout, and the
    next request, on a new connection, answers at once (findings item 38). Every
    SEC request gets one retry after a stall or a dropped connection, and the
    three calls that went around _response now go through it."""

    @staticmethod
    def _client(*answers):
        import httpx
        calls = []

        def get(url, params=None):
            calls.append((url, params))
            a = answers[len(calls) - 1]
            if isinstance(a, Exception):
                raise a
            if isinstance(a, int):
                return httpx.Response(a, headers={"Retry-After": "0"},
                                      request=httpx.Request("GET", url))
            return httpx.Response(200, text=a, request=httpx.Request("GET", url))
        client = MagicMock()
        client.get.side_effect = get
        return client, calls

    def _get_text(self, *answers):
        from app.scraper import sec_client
        client, calls = self._client(*answers)
        with patch.object(sec_client, "_get_client", return_value=client), patch("time.sleep"):
            return sec_client._get_text("https://www.sec.gov/x"), calls

    @pytest.mark.parametrize("error", ["ReadTimeout", "ReadError", "RemoteProtocolError"])
    def test_a_stall_or_a_dropped_connection_is_retried_once(self, error):
        import httpx
        text, calls = self._get_text(getattr(httpx, error)("stalled"), "ok")
        assert text == "ok" and len(calls) == 2

    def test_a_second_stall_raises(self):
        import httpx
        with pytest.raises(httpx.ReadTimeout):
            self._get_text(httpx.ReadTimeout("stalled"), httpx.ReadTimeout("again"), "never")

    def test_one_retry_in_all_a_stall_then_a_503_raises(self):
        import httpx
        with pytest.raises(httpx.HTTPStatusError):
            self._get_text(httpx.ReadTimeout("stalled"), 503, "never")

    @pytest.mark.parametrize("status", [500, 502, 504])
    def test_the_full_text_index_is_asked_again_after_its_own_error(self, status):
        # findings item 331: fifteen 13F searches for Berkshire's holders got a
        # 500 in three minutes and none was asked again
        from app.scraper import sec_client
        client, calls = self._client(status, '{"hits": {"hits": []}}')
        with patch.object(sec_client, "_get_client", return_value=client), patch("time.sleep"), \
             sec_client.collect_lost_requests() as lost:
            assert sec_client._get(sec_client.SEARCH_URL, {"q": '"084670108"'}) == {"hits": {"hits": []}}
            assert sec_client._retried.get() is True, "search() weighs an empty answer by it (item 320)"
        assert len(calls) == 2 and lost == []

    def test_the_index_is_asked_up_to_three_times_again(self):
        # findings item 344: one search in five gets a 500, whether it was
        # asked before or not; with one retry Berkshire's run was partial twice
        from app.scraper import sec_client
        client, calls = self._client(500, 502, 500, '{"hits": {"hits": [1]}}')
        with patch.object(sec_client, "_get_client", return_value=client), patch("time.sleep"), \
             sec_client.collect_lost_requests() as lost:
            assert sec_client._get(sec_client.SEARCH_URL, {"q": "x"}) == {"hits": {"hits": [1]}}
            assert sec_client._retried.get() is True
        assert len(calls) == 4 and lost == []

    def test_the_pauses_grow_unless_the_answer_names_one(self):
        import httpx
        from app.scraper import sec_client

        def waits(*headers):
            left = [*(httpx.Response(500, headers=h, request=httpx.Request("GET", "https://x.test")) for h in headers),
                    httpx.Response(200, text="{}", request=httpx.Request("GET", "https://x.test"))]
            client = MagicMock()
            client.get.side_effect = left
            with patch.object(sec_client, "_get_client", return_value=client), patch("time.sleep") as sleep:
                sec_client._get(sec_client.SEARCH_URL, {"q": "x"})
            return [c.args[0] for c in sleep.call_args_list][:-1]         # the last: the polite spacing
        assert waits({}, {}, {}) == [2.0, 5.0, 10.0]
        assert waits({"Retry-After": "7"}, {"Retry-After": "900"}, {"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}) == [7.0, 30.0, 10.0]

    def test_an_answer_that_is_no_bad_moment_ends_the_asking(self):
        import httpx
        from app.scraper import sec_client
        client, calls = self._client(500, 400, "never")
        with patch.object(sec_client, "_get_client", return_value=client), patch("time.sleep"), \
             pytest.raises(httpx.HTTPStatusError):
            sec_client._get(sec_client.SEARCH_URL, {"q": "x"})
        assert len(calls) == 2

    def test_slow_down_keeps_its_one_retry_at_the_index_too(self):
        import httpx
        from app.scraper import sec_client
        for url in (sec_client.SEARCH_URL, "https://www.sec.gov/x"):
            client, calls = self._client(429, 429, "never")
            with patch.object(sec_client, "_get_client", return_value=client), patch("time.sleep"), \
                 pytest.raises(httpx.HTTPStatusError):
                sec_client._get(url)
            assert len(calls) == 2

    def test_a_503_from_elsewhere_keeps_its_one_retry(self):
        import httpx
        with pytest.raises(httpx.HTTPStatusError):
            self._get_text(503, 503, "never")

    def test_the_index_failing_every_time_is_one_lost_request(self):
        import httpx
        from app.scraper import sec_client
        client, calls = self._client(500, 500, 500, 500, "never")
        with patch.object(sec_client, "_get_client", return_value=client), patch("time.sleep"), \
             sec_client.collect_lost_requests() as lost, pytest.raises(httpx.HTTPStatusError):
            sec_client._get(sec_client.SEARCH_URL, {"q": "x"})
        assert len(calls) == 4 and len(lost) == 1

    def test_a_500_from_anywhere_else_is_not_asked_again(self):
        import httpx
        from app.scraper import sec_client
        client, calls = self._client(500, "never")
        with patch.object(sec_client, "_get_client", return_value=client), patch("time.sleep"), \
             pytest.raises(httpx.HTTPStatusError):
            sec_client._get("https://data.sec.gov/submissions/CIK0000320193.json")
        assert len(calls) == 1

    @pytest.mark.parametrize("status", [429, 503])
    def test_slow_down_is_asked_again_everywhere(self, status):
        text, calls = self._get_text(status, "ok")
        assert text == "ok" and len(calls) == 2

    def test_a_connect_error_is_not_retried(self):
        # a refused or unroutable connection is not the stall this retry is for
        import httpx
        with pytest.raises(httpx.ConnectError):
            self._get_text(httpx.ConnectError("down"), "never")

    def test_the_read_timeout_is_ten_seconds(self):
        from app.scraper import sec_client
        with patch.object(sec_client, "_client", None):
            client = sec_client._get_client()
            try:
                assert client.timeout.read == sec_client.READ_TIMEOUT == 10.0
            finally:
                client.close()

    def test_the_tickers_file_is_retried(self):
        from app.scraper import sec_client, sec_lookup
        import httpx
        client, calls = self._client(httpx.ReadTimeout("stalled"), '{"0": {"cik_str": 1}}')
        with patch.object(sec_client, "_get_client", return_value=client), \
             patch.object(sec_lookup, "_tickers_cache", None), patch("time.sleep"):
            assert sec_lookup._get_tickers() == {"0": {"cik_str": 1}}
        assert len(calls) == 2

    def test_the_company_name_browse_is_retried(self):
        from app.scraper import sec_client, sec_lookup
        import httpx
        client, calls = self._client(httpx.ReadTimeout("stalled"), "<feed/>", "<feed/>", "<feed/>")
        with patch.object(sec_client, "_get_client", return_value=client), patch("time.sleep"):
            sec_lookup._lookup_edgar_by_name("Gitlab")
        assert [p["type"] for _, p in calls] == ["10-K", "10-K", "20-F", ""]     # "" = any form (item 63)

    def test_the_person_name_browse_is_retried(self):
        from app.scraper import sec_client, sec_lookup
        import httpx
        one = test_sec_lookup.TestPersonCikLookup.ONE
        client, calls = self._client(httpx.ReadTimeout("stalled"), one)
        with patch.object(sec_client, "_get_client", return_value=client), patch("time.sleep"):
            assert sec_lookup._lookup_person_ciks("Robyn Denholm") == ["0001242782"]
        assert [p["company"] for _, p in calls] == ["Denholm Robyn", "Denholm Robyn"]


class TestBrowsePageSize:
    """browse-edgar answers HTTP 400 to a `count` outside its own list since
    November 2026 ("Invalid count, Received: 5, Count must be one of: 10, 20,
    …"); the 5 the name searches sent lost all 540 of a rebuild's (findings
    item 132). Every request asks for a page EDGAR accepts, and the caller
    keeps as many entries as it always did."""

    ALLOWED = {"10", "20", "30", "40", "50", "60", "70", "80", "90", "100", "500"}

    @staticmethod
    def _entries(n, shape="list"):
        if shape == "person":
            return "<feed>" + "".join(
                f'<entry><content><company-info name="ARRAY(0x{i})"><cik>{1000 + i:010d}</cik>'
                "</company-info></content></entry>" for i in range(n)) + "</feed>"
        return ('<feed xmlns="http://www.w3.org/2005/Atom">' + "".join(
            f"<entry><id>urn:tag:www.sec.gov:cik={1000 + i:010d}</id></entry>"
            for i in range(n)) + "</feed>")

    def _client(self, text):
        sent = []

        def get(url, params=None):
            sent.append(dict(params or {}))
            resp = MagicMock(status_code=200, text=text, content=text.encode())
            resp.headers = {}
            return resp
        client = MagicMock()
        client.get.side_effect = get
        return client, sent

    @pytest.mark.parametrize("wanted, sent", [
        (1, "10"), (5, "10"), (10, "10"), (11, "20"), (20, "20"), (95, "100"),
        (100, "100"), (101, "500"), (500, "500"), (5000, "500"),
    ])
    def test_the_smallest_page_that_holds_what_is_wanted(self, wanted, sent):
        from app.scraper import sec_client
        assert sec_client.browse_count(wanted) == sent

    def test_the_page_sizes_are_edgars_own_list(self):
        from app.scraper import sec_client
        assert {str(n) for n in sec_client.BROWSE_PAGE_SIZES} == self.ALLOWED

    @pytest.mark.parametrize("form_type, kept", [("10-K", 5), ("20-F", 5), ("", 20)])
    def test_a_company_name_search_asks_an_allowed_page_and_keeps_its_own_number(self, form_type, kept):
        from app.scraper import sec_client, sec_lookup
        client, sent = self._client(self._entries(30))
        with patch.object(sec_client, "_get_client", return_value=client), patch("time.sleep"):
            found = sec_lookup._browse_index("Nestle", form_type)
        assert sent[0]["count"] in self.ALLOWED
        assert int(sent[0]["count"]) >= kept        # the page holds what is kept
        assert [cik for cik, _ in found] == [f"{1000 + i:010d}" for i in range(kept)]

    def test_a_person_name_search_asks_an_allowed_page_and_keeps_five(self):
        from app.scraper import sec_client, sec_lookup
        client, sent = self._client(self._entries(9, "person"))
        with patch.object(sec_client, "_get_client", return_value=client), patch("time.sleep"):
            found = sec_lookup._lookup_person_ciks("Thomas Murphy")
        assert sent[0]["count"] in self.ALLOWED
        assert found == [f"{1000 + i:010d}" for i in range(5)]

    def test_the_holder_feed_asks_an_allowed_page_and_steps_by_its_own(self):
        from app.scraper import sec_13dg, sec_client
        client, sent = self._client("<feed xmlns='http://www.w3.org/2005/Atom'/>")
        with patch.object(sec_client, "_get_client", return_value=client), patch("time.sleep"):
            list(sec_13dg._ownership_feed_entries("0000320193"))
        assert sent[0]["count"] in self.ALLOWED
        assert sent[0]["count"] == str(sec_13dg.OWNERSHIP_FEED_PAGE)   # the step and the page agree


class TestTheFullTextIndexAnswersCompletelyOrNotAtAll:
    """Findings item 320. EDGAR's full-text index answers 200 also when it did
    not search: with its own error as the body, with `timed_out`, with shards
    missing — and "no hits" read as "nothing filed" lost three issuers' older
    statements in the rebuild of 2026-12-20."""

    FULL = {"took": 21, "timed_out": False, "_shards": {"total": 50, "successful": 50, "skipped": 0, "failed": 0}}
    #: what the index sent for Freshpet's filers on 2026-12-21, as 200
    GATEWAY_ERROR = {"errorType": "ConnectionError",
                     "errorMessage": "getaddrinfo EBUSY vpc-efts-prodmod-opensearch.us-east-1.es.amazonaws.com",
                     "trace": ["ConnectionError: getaddrinfo EBUSY"]}

    @classmethod
    def _answer(cls, hits=1, **over):
        return {**cls.FULL, "hits": {"total": {"value": hits}, "hits": [{"_source": {}}] * hits}, **over}

    @staticmethod
    def _search(*answers, retried=()):
        """`search` over ``answers``; ``retried``: the (0-based) requests the
        client had to ask twice. Returns (result, requests asked, lost)."""
        from app.scraper import sec_client
        asked = []

        def get(url, params=None):
            sec_client._retried.set(len(asked) in retried)
            asked.append(dict(params or {}))
            a = answers[len(asked) - 1]
            if isinstance(a, Exception):
                raise a
            return a
        with patch.object(sec_client, "_get", side_effect=get), patch("time.sleep"), \
             sec_client.collect_lost_requests() as lost:
            try:
                return sec_client.search({"ciks": "0001611647"}), asked, lost
            except sec_client.PartialAnswer as exc:
                return exc, asked, lost

    def test_a_complete_answer_is_returned_as_it_is(self):
        full = self._answer(3)
        got, asked, lost = self._search(full)
        assert got is full and len(asked) == 1 and lost == []

    def test_nothing_filed_is_an_answer(self):
        # an empty page of a search that ran: no second request
        got, asked, lost = self._search(self._answer(0))
        assert got["hits"]["hits"] == [] and len(asked) == 1 and lost == []

    @pytest.mark.parametrize("bad", [
        GATEWAY_ERROR,
        {"message": "Internal server error"},                      # no hits object at all
        {**FULL, "timed_out": True, "hits": {"total": {"value": 0}, "hits": []}},
        {**FULL, "_shards": {"total": 50, "successful": 47, "skipped": 0, "failed": 3},
         "hits": {"total": {"value": 9}, "hits": [{"_source": {}}]}},
        {**FULL, "_shards": {"total": 50, "successful": 48, "skipped": 0, "failed": 0},
         "hits": {"total": {"value": 9}, "hits": [{"_source": {}}]}},
        {**FULL, "_shards": {"failed": 2}, "hits": {"total": {"value": 9}, "hits": [{"_source": {}}]}},
    ])
    def test_what_is_no_answer_is_asked_once_more(self, bad):
        full = self._answer(2)
        got, asked, lost = self._search(bad, full)
        assert got is full and len(asked) == 2 and lost == []

    @pytest.mark.parametrize("bad", [GATEWAY_ERROR, {**FULL, "timed_out": True, "hits": {"hits": []}}])
    def test_twice_no_answer_is_a_lost_request(self, bad, caplog):
        import httpx
        got, asked, lost = self._search(bad, bad)
        assert isinstance(got, httpx.HTTPError), "every caller's handler for a lost request must catch it"
        assert len(asked) == 2 and len(lost) == 1 and "ciks=0001611647" in lost[0]
        assert "request lost (PartialAnswer, after the retry)" in caplog.text

    def test_skipped_shards_are_not_missing_ones(self):
        ok = self._answer(1, _shards={"total": 50, "successful": 12, "skipped": 38, "failed": 0})
        got, asked, _ = self._search(ok)
        assert got is ok and len(asked) == 1

    def test_no_hits_to_a_request_that_had_to_be_retried_is_asked_again(self):
        # the index was too slow a moment ago; "nothing" right after is not believed
        full = self._answer(4)
        got, asked, lost = self._search(self._answer(0), full, retried={0})
        assert got is full and len(asked) == 2 and lost == []

    def test_no_hits_asked_again_without_a_stall_is_nothing_filed(self):
        got, asked, lost = self._search(self._answer(0), self._answer(0), retried={0})
        assert got["hits"]["hits"] == [] and len(asked) == 2 and lost == []

    def test_no_hits_to_two_retried_requests_is_a_lost_request(self):
        from app.scraper import sec_client
        got, asked, lost = self._search(self._answer(0), self._answer(0), retried={0, 1})
        assert isinstance(got, sec_client.PartialAnswer) and len(lost) == 1

    def test_hits_to_a_retried_request_are_an_answer(self):
        full = self._answer(2)
        got, asked, _ = self._search(full, retried={0})
        assert got is full and len(asked) == 1

    def test_a_request_that_fails_outright_raises_as_before(self):
        import httpx
        from app.scraper import sec_client
        with patch.object(sec_client, "_get", side_effect=httpx.ReadTimeout("stalled")), \
             pytest.raises(httpx.ReadTimeout):
            sec_client.search({"ciks": "1"})

    def test_the_client_says_whether_it_had_to_ask_twice(self):
        import httpx
        from app.scraper import sec_client
        client, _ = TestStallRetry._client(httpx.ReadTimeout("stalled"), "{}", "{}")
        with patch.object(sec_client, "_get_client", return_value=client), patch("time.sleep"):
            sec_client._get("https://efts.sec.gov/LATEST/search-index", {"q": "x"})
            assert sec_client._retried.get() is True
            sec_client._get("https://efts.sec.gov/LATEST/search-index", {"q": "x"})
            assert sec_client._retried.get() is False
