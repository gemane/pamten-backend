"""
Tests for wikidata.py — SPARQL aggregation and HTTP helpers.

Strategy: test the pure aggregation functions directly (no mocking needed),
and mock httpx for the HTTP-calling functions.
"""

import pytest
from unittest.mock import patch, MagicMock

from app.scraper.wikidata import (
    _v, _qid, _aggregate, _fetch_person_details, _sparql,
    search_entity, fetch_company_data, commons_thumb_url,
)


# ── Fixtures ──────────────────────────────────────────────────────────────────

def _row(**kwargs) -> dict:
    """Build a minimal SPARQL result row with typed literals/URIs."""
    return {k: {"value": v} for k, v in kwargs.items() if v is not None}


APPLE_ROW = _row(
    itemLabel="Apple Inc.",
    itemDescription="American technology company",
    altLabel="Apple",
    instance="http://www.wikidata.org/entity/Q4830453",
    founded="1976-04-01T00:00:00Z",
    subsidiary="http://www.wikidata.org/entity/Q312",
    subsidiaryLabel="Apple Records",
    subsidiaryInstance="http://www.wikidata.org/entity/Q4830453",
    ceo="http://www.wikidata.org/entity/Q88",
    ceoLabel="Tim Cook",
    ceoDescription="American business executive",
    ceoNationalityCode="US",
    ceoStart="2011-08-24",
)


# ── _v ────────────────────────────────────────────────────────────────────────

class TestV:
    def test_returns_value_when_key_present(self):
        row = {"name": {"value": "Apple"}}
        assert _v(row, "name") == "Apple"

    def test_returns_none_when_key_missing(self):
        assert _v({}, "missing") is None

    def test_returns_none_when_value_key_absent(self):
        assert _v({"name": {}}, "name") is None


# ── _qid ─────────────────────────────────────────────────────────────────────

class TestQid:
    def test_extracts_qid_from_full_uri(self):
        assert _qid("http://www.wikidata.org/entity/Q312") == "Q312"

    def test_returns_none_for_none_input(self):
        assert _qid(None) is None

    def test_handles_trailing_slash(self):
        assert _qid("http://www.wikidata.org/entity/Q312/") == "Q312"

    def test_returns_bare_qid_unchanged(self):
        assert _qid("Q999") == "Q999"


# ── _aggregate ────────────────────────────────────────────────────────────────

class TestAggregate:
    def test_returns_none_for_empty_rows(self):
        assert _aggregate("Q1", []) is None

    def test_extracts_basic_fields(self):
        result = _aggregate("Q1", [APPLE_ROW])
        assert result["name"] == "Apple Inc."
        assert result["description"] == "American technology company"
        assert result["qid"] == "Q1"

    def test_parses_founded_year(self):
        result = _aggregate("Q1", [APPLE_ROW])
        assert result["founded"] == 1976

    def test_parses_the_dissolution_date_at_its_precision(self):
        """P576 as `dissolved_on` (app.dissolution): a year stays a year."""
        year = _row(itemLabel="Compaq", dissolved="2002-01-01T00:00:00Z", dissolvedP="9")
        assert _aggregate("Q1", [year])["dissolved_on"] == "2002-00-00"
        day = _row(itemLabel="Twitter, Inc.", dissolved="2023-03-15T00:00:00Z", dissolvedP="11")
        assert _aggregate("Q1", [day])["dissolved_on"] == "2023-03-15"
        assert _aggregate("Q1", [APPLE_ROW])["dissolved_on"] is None          # a living company: absent
        assert _aggregate("Q1", [_row(itemLabel="X", dissolved="http://www.wikidata.org/.well-known/genid/1")])["dissolved_on"] is None

    def test_a_revenue_comes_with_its_currency_and_its_year(self):
        """Samsung's: won, and shown as dollars until findings item 477."""
        row = _row(revenue="333605900000000", revenueCurrency="KRW", revenueAsOf="2025-01-01T00:00:00Z")
        result = _aggregate("Q1", [APPLE_ROW, row])
        assert (result["revenue"], result["revenue_currency"], result["revenue_as_of"]) == (333605900000000.0, "KRW", 2025)
        nothing = _aggregate("Q1", [APPLE_ROW])
        assert (nothing["revenue"], nothing["revenue_currency"], nothing["revenue_as_of"]) == (None, None, None)

    def test_what_a_revenues_own_row_does_not_state_is_not_taken_from_another(self):
        result = _aggregate("Q1", [APPLE_ROW, _row(revenue="5"), _row(revenue="7", revenueCurrency="USD", revenueAsOf="2024")])
        assert (result["revenue"], result["revenue_currency"], result["revenue_as_of"]) == (5.0, None, None)

    def test_parses_employees_and_as_of_year(self):
        # employees come from a separate query row (no itemLabel)
        emp_row = _row(employees="164000", employeesAsOf="2022-01-01T00:00:00Z")
        result = _aggregate("Q1", [APPLE_ROW, emp_row])
        assert result["employees"] == 164000
        assert result["employees_as_of"] == 2022

    def test_employees_none_when_absent(self):
        result = _aggregate("Q1", [APPLE_ROW])
        assert result["employees"] is None
        assert result["employees_as_of"] is None

    def test_employees_without_as_of_qualifier(self):
        result = _aggregate("Q1", [APPLE_ROW, _row(employees="5000")])
        assert result["employees"] == 5000
        assert result["employees_as_of"] is None

    def test_extracts_instance_qids(self):
        result = _aggregate("Q1", [APPLE_ROW])
        assert "Q4830453" in result["instances"]

    def test_extracts_subsidiary(self):
        result = _aggregate("Q1", [APPLE_ROW])
        assert len(result["subsidiaries"]) == 1
        sub = result["subsidiaries"][0]
        assert sub["qid"] == "Q312"
        assert sub["name"] == "Apple Records"

    def test_extracts_ceo(self):
        result = _aggregate("Q1", [APPLE_ROW])
        assert len(result["ceos"]) == 1
        ceo = result["ceos"][0]
        assert ceo["qid"] == "Q88"
        assert ceo["label"] == "Tim Cook"
        assert ceo["nationality"] == "US"
        assert ceo["since"] == "2011-08-24"
        assert ceo["until"] is None

    def test_extracts_founder_chair_board_as_officers(self):
        rows = [
            _row(itemLabel="SpaceX",
                 founder="http://www.wikidata.org/entity/Q317521", founderLabel="Elon Musk",
                 founderStart="2002-03-14"),
            _row(itemLabel="SpaceX",
                 chair="http://www.wikidata.org/entity/Q317521", chairLabel="Elon Musk"),
            _row(itemLabel="SpaceX",
                 board="http://www.wikidata.org/entity/Q123", boardLabel="Some Director",
                 boardStart="2015-01-01", boardEnd="2020-06-30"),
        ]
        result = _aggregate("Q1", rows)
        officers = {(o["label"], o["role"]): o for o in result["officers"]}
        assert ("Elon Musk", "Founder") in officers
        assert ("Elon Musk", "Chairman") in officers
        assert ("Some Director", "Board Member") in officers
        # Position start/end dates (P580/P582) are captured — they feed the timeline.
        assert officers[("Elon Musk", "Founder")]["since"] == "2002-03-14"
        assert officers[("Elon Musk", "Chairman")]["since"] is None
        board = officers[("Some Director", "Board Member")]
        assert board["since"] == "2015-01-01" and board["until"] == "2020-06-30"

    def test_extracts_owned_by_with_instances(self):
        rows = [_row(
            itemLabel="SpaceX",
            owner="http://www.wikidata.org/entity/Q317521", ownerLabel="Elon Musk",
            ownerInstance="http://www.wikidata.org/entity/Q5",  # human
        )]
        result = _aggregate("Q1", rows)
        assert len(result["owners"]) == 1
        owner = result["owners"][0]
        assert owner["qid"] == "Q317521"
        assert owner["label"] == "Elon Musk"
        assert "Q5" in owner["instances"]

    def test_officers_and_owners_empty_when_absent(self):
        result = _aggregate("Q1", [APPLE_ROW])  # APPLE_ROW has no founder/owner
        assert result["officers"] == []
        assert result["owners"] == []

    def test_deduplicates_subsidiaries_across_rows(self):
        rows = [APPLE_ROW, APPLE_ROW]  # same subsidiary in two rows
        result = _aggregate("Q1", rows)
        assert len(result["subsidiaries"]) == 1

    def test_deduplicates_ceos_by_qid_and_since(self):
        rows = [APPLE_ROW, APPLE_ROW]
        result = _aggregate("Q1", rows)
        assert len(result["ceos"]) == 1

    def test_multiple_ceo_tenures_are_kept_separately(self):
        cook = _row(
            itemLabel="Apple Inc.", ceo="http://www.wikidata.org/entity/Q88",
            ceoLabel="Tim Cook", ceoStart="2011-08-24",
        )
        jobs = _row(
            itemLabel="Apple Inc.", ceo="http://www.wikidata.org/entity/Q19837",
            ceoLabel="Steve Jobs", ceoStart="1997-09-16", ceoEnd="2011-08-24",
        )
        result = _aggregate("Q1", [cook, jobs])
        assert len(result["ceos"]) == 2

    def test_multiple_parents_collected(self):
        row1 = _row(itemLabel="Sub", parent="http://www.wikidata.org/entity/Q1")
        row2 = _row(itemLabel="Sub", parent="http://www.wikidata.org/entity/Q2")
        result = _aggregate("Q99", [row1, row2])
        assert set(result["parents"]) == {"Q1", "Q2"}

    def test_returns_lists_not_sets(self):
        result = _aggregate("Q1", [APPLE_ROW])
        assert isinstance(result["aliases"], list)
        assert isinstance(result["instances"], list)
        assert isinstance(result["subsidiaries"], list)
        assert isinstance(result["parents"], list)
        assert isinstance(result["ceos"], list)

    def test_collects_aliases(self):
        row1 = _row(itemLabel="Apple Inc.", altLabel="Apple")
        row2 = _row(itemLabel="Apple Inc.", altLabel="AAPL")
        result = _aggregate("Q1", [row1, row2])
        assert set(result["aliases"]) == {"Apple", "AAPL"}

    def test_deduplicates_aliases(self):
        rows = [_row(itemLabel="X", altLabel="Foo"), _row(itemLabel="X", altLabel="Foo")]
        result = _aggregate("Q1", rows)
        assert result["aliases"].count("Foo") == 1

    def test_no_aliases_returns_empty_list(self):
        result = _aggregate("Q1", [_row(itemLabel="X")])
        assert result["aliases"] == []

    def test_malformed_founded_date_leaves_founded_none(self):
        row = _row(itemLabel="X", founded="not-a-date")
        result = _aggregate("Q1", [row])
        assert result["founded"] is None

    def test_of_several_founding_years_the_earliest(self):
        years = [_row(itemLabel="Morgan Stanley", founded=f"{y}-01-01T00:00:00Z") for y in (1935, 1924, 2008)]
        unknown = _row(founded="http://www.wikidata.org/.well-known/genid/1")
        assert _aggregate("Q1", [unknown, *years])["founded"] == _aggregate("Q1", [*years[::-1], unknown])["founded"] == 1924

    def test_malformed_revenue_leaves_revenue_none(self):
        row = _row(itemLabel="X", revenue="N/A", revenueCurrency="USD", revenueAsOf="2024-01-01T00:00:00Z")
        result = _aggregate("Q1", [row])
        assert (result["revenue"], result["revenue_currency"], result["revenue_as_of"]) == (None, None, None)

    def test_a_year_wikidata_does_not_know_is_none(self):
        unknown = "http://www.wikidata.org/.well-known/genid/1"
        result = _aggregate("Q1", [_row(itemLabel="X"), _row(employees="12", employeesAsOf=unknown)])
        assert (result["employees"], result["employees_as_of"]) == (12, None)

    def test_basic_fields_set_only_on_first_row(self):
        row1 = _row(itemLabel="First Name", itemDescription="first")
        row2 = _row(itemLabel="Second Name", itemDescription="second")
        result = _aggregate("Q1", [row1, row2])
        assert result["name"] == "First Name"
        assert result["description"] == "first"

    def test_no_address_is_read(self):
        """Wikidata writes no address (2026-10-27): the queries ask for no
        country, headquarters or coordinate, and the result carries none."""
        asked = []
        def fake_get(url, params, timeout):
            asked.append(params["query"])
            r = MagicMock()
            r.json.return_value = {"results": {"bindings": []}}
            return r
        with patch("app.scraper.wikidata._wd_get", side_effect=fake_get):
            _sparql("Q157062")
        assert asked
        for q in asked:
            for prop in ("wdt:P17 ", "wdt:P159 ", "wdt:P625 "):
                assert prop not in q, prop
        result = _aggregate("Q1", [APPLE_ROW])
        assert not {k for k in result if "countr" in k or k.startswith("hq") or k == "headquarters"}

    def test_subsidiary_instances_accumulated_across_rows(self):
        row1 = _row(
            itemLabel="Parent",
            subsidiary="http://www.wikidata.org/entity/Q312",
            subsidiaryLabel="Sub",
            subsidiaryInstance="http://www.wikidata.org/entity/Q4830453",
        )
        row2 = _row(
            itemLabel="Parent",
            subsidiary="http://www.wikidata.org/entity/Q312",
            subsidiaryLabel="Sub",
            subsidiaryInstance="http://www.wikidata.org/entity/Q783794",
        )
        result = _aggregate("Q1", [row1, row2])
        assert len(result["subsidiaries"]) == 1
        assert len(result["subsidiaries"][0]["instances"]) == 2


# ── search_entity ─────────────────────────────────────────────────────────────

class TestSearchByStatement:
    def test_items_stating_the_id(self):
        from app.scraper.wikidata import search_by_statement
        resp = MagicMock(status_code=200)
        resp.json.return_value = {"query": {"search": [{"title": "Q744149"}, {"title": "Property:P5531"}]}}
        with patch("httpx.get", return_value=resp) as get, patch("time.sleep"):
            assert search_by_statement("P5531", "0000072971") == [{"id": "Q744149"}]
        assert get.call_args.kwargs["params"]["srsearch"] == "haswbstatement:P5531=0000072971"

    def test_an_api_error_is_raised_not_read_as_no_item(self):
        from app.scraper.wikidata import WikidataApiError, search_by_statement
        resp = MagicMock(status_code=200)
        resp.json.return_value = {"error": {"code": "cirrussearch-too-busy-error", "info": "busy"}}
        with patch("httpx.get", return_value=resp), patch("time.sleep"):
            with pytest.raises(WikidataApiError):
                search_by_statement("P5531", "1")


class TestTheActionApiSaysNotNow:
    """Findings item 342: "Search is currently too busy" is HTTP 200 with an
    error in the body, so no status check sees it — 32 of them in the rebuild
    of 2026-12-22b, and four companies ended it without their Wikidata part."""

    def _answer(self, body, headers=None):
        resp = MagicMock(status_code=200, headers=headers or {})
        resp.json.return_value = body
        return resp

    def _busy(self, code="cirrussearch-too-busy-error", **kw):
        return self._answer({"error": {"code": code, "info": "Search is currently too busy."}}, **kw)

    OK = {"search": [{"id": "Q95413215"}]}

    def _ask(self, *answers):
        with patch("httpx.get", side_effect=answers) as get, patch("time.sleep") as sleep, \
             patch("random.uniform", return_value=0):
            try:
                out = search_entity("Tiger Global Management LLC")
            finally:
                self.asked, self.waits = get.call_count, [c.args[0] for c in sleep.call_args_list]
        return out

    @pytest.mark.parametrize("code", ["cirrussearch-too-busy-error", "ratelimited", "maxlag", "readonly"])
    def test_it_is_asked_again_after_a_pause(self, code):
        assert self._ask(self._busy(code), self._answer(self.OK)) == [{"id": "Q95413215"}]
        assert (self.asked, self.waits) == (2, [0.4, 5.0])

    def test_the_header_and_the_backoff_can_only_lengthen_the_pause(self):
        self._ask(self._busy(headers={"Retry-After": "12"}), self._busy(headers={"Retry-After": "1"}), self._answer(self.OK))
        assert self.waits == [0.4, 12.0, 5.0]
        self._ask(*[self._busy()] * 4, self._answer(self.OK))
        assert self.waits == [0.4, 5.0, 5.0, 5.0, 8.0]

    def test_busy_to_the_end_is_an_error_not_an_empty_answer(self):
        from app.scraper.wikidata import WikidataApiError
        with pytest.raises(WikidataApiError, match="too-busy"):
            self._ask(*[self._busy()] * 9)
        assert self.asked == 5

    @pytest.mark.parametrize("body", [{"error": {"code": "badvalue", "info": "x"}}, {"error": "boom"}])
    def test_another_error_is_an_answer(self, body):
        from app.scraper.wikidata import WikidataApiError
        with pytest.raises(WikidataApiError):
            self._ask(self._answer(body))
        assert self.asked == 1

    def test_only_the_action_api_is_read_so(self):
        # a SPARQL answer is not opened here: it may be large, and has no such codes
        from app.scraper.wikidata import SPARQL_URL, _busy_code
        assert _busy_code(SPARQL_URL, self._busy()) is None

    def test_a_body_that_is_no_json_is_handed_on(self):
        from app.scraper.wikidata import WIKIDATA_API, _wd_get
        resp = MagicMock(status_code=200, headers={})
        resp.json.side_effect = ValueError("no JSON")
        with patch("httpx.get", return_value=resp), patch("time.sleep"):
            assert _wd_get(WIKIDATA_API, {}, 10) is resp


class TestSearchEntity:
    def _mock_response(self, results: list) -> MagicMock:
        resp = MagicMock()
        resp.json.return_value = {"search": results}
        return resp

    def test_returns_search_results(self):
        results = [{"id": "Q1", "label": "Apple Inc.", "description": "tech co"}]
        with patch("httpx.get", return_value=self._mock_response(results)), \
             patch("time.sleep"):
            out = search_entity("Apple")
        assert out == results

    def test_returns_empty_list_when_no_results(self):
        with patch("httpx.get", return_value=self._mock_response([])), \
             patch("time.sleep"):
            out = search_entity("zzznomatch")
        assert out == []

    def test_retries_on_429_then_succeeds(self):
        # A rate-limit (429) must back off + retry, not fail the scrape.
        throttled = MagicMock(status_code=429, headers={})
        ok = self._mock_response([{"id": "Q1", "label": "Apple Inc."}])
        ok.status_code = 200
        with patch("httpx.get", side_effect=[throttled, ok]) as get, \
             patch("time.sleep"):
            out = search_entity("Apple")
        assert out == [{"id": "Q1", "label": "Apple Inc."}]
        assert get.call_count == 2                       # retried once after the 429

    def test_retries_on_502_gateway_then_succeeds(self):
        # A transient Bad Gateway (502) from Wikidata's proxy must back off + retry too.
        gateway = MagicMock(status_code=502, headers={})
        ok = self._mock_response([{"id": "Q1", "label": "Apple Inc."}])
        ok.status_code = 200
        with patch("httpx.get", side_effect=[gateway, ok]) as get, \
             patch("time.sleep"):
            out = search_entity("Apple")
        assert out == [{"id": "Q1", "label": "Apple Inc."}]
        assert get.call_count == 2                        # retried once after the 502

    def test_retries_a_read_timeout_then_succeeds(self):
        # A request lost to the network is as transient as a 503 (findings item 54):
        # the 2026-11-04 rebuild lost four label searches to one 10 s read timeout
        # each, and the SEC part behind each ran without the item.
        import httpx
        ok = self._mock_response([{"id": "Q3511946", "label": "T. Rowe Price"}])
        ok.status_code = 200
        with patch("httpx.get", side_effect=[httpx.ReadTimeout("The read operation timed out"), ok]) as get, \
             patch("time.sleep"):
            out = search_entity("T. Rowe Price Associates, Inc.")
        assert out == [{"id": "Q3511946", "label": "T. Rowe Price"}]
        assert get.call_count == 2                        # retried once after the timeout

    def test_retries_a_dropped_connection_then_succeeds(self):
        import httpx
        ok = self._mock_response([{"id": "Q1", "label": "Apple Inc."}])
        ok.status_code = 200
        lost = [httpx.ConnectError("connection reset"), httpx.RemoteProtocolError("closed mid-body"), ok]
        with patch("httpx.get", side_effect=lost) as get, patch("time.sleep"):
            out = search_entity("Apple")
        assert out == [{"id": "Q1", "label": "Apple Inc."}]
        assert get.call_count == 3

    def test_gives_up_after_max_retries_on_lost_requests(self):
        import httpx
        with patch("httpx.get", side_effect=httpx.ReadTimeout("stalled")) as get, patch("time.sleep"):
            with pytest.raises(httpx.ReadTimeout):
                search_entity("Apple")
        assert get.call_count == 5                        # initial + _MAX_RETRIES

    def test_an_error_that_is_not_the_network_is_not_retried(self):
        with patch("httpx.get", side_effect=ValueError("bad url")) as get, patch("time.sleep"):
            with pytest.raises(ValueError):
                search_entity("Apple")
        assert get.call_count == 1

    def test_gives_up_after_max_retries(self):
        import httpx
        throttled = MagicMock(status_code=429, headers={})
        throttled.raise_for_status.side_effect = httpx.HTTPStatusError(
            "429", request=MagicMock(), response=throttled)
        with patch("httpx.get", return_value=throttled) as get, patch("time.sleep"):
            with __import__("pytest").raises(httpx.HTTPStatusError):
                search_entity("Apple")
        assert get.call_count == 5                        # initial + _MAX_RETRIES

    def test_passes_query_and_language_params(self):
        with patch("httpx.get", return_value=self._mock_response([])) as mock_get, \
             patch("time.sleep"):
            search_entity("Tesla", limit=3)
        params = mock_get.call_args.kwargs["params"]
        assert params["search"] == "Tesla"
        assert params["language"] == "en"
        assert params["limit"] == 3

    def test_sends_user_agent_header(self):
        with patch("httpx.get", return_value=self._mock_response([])) as mock_get, \
             patch("time.sleep"):
            search_entity("x")
        headers = mock_get.call_args.kwargs["headers"]
        assert "User-Agent" in headers
        assert "Owlgraph" in headers["User-Agent"]

    def test_sleeps_after_request(self):
        with patch("httpx.get", return_value=self._mock_response([])), \
             patch("time.sleep") as mock_sleep:
            search_entity("x")
        mock_sleep.assert_called_once()


# ── fetch_company_data ────────────────────────────────────────────────────────

class TestFetchCompanyData:
    def _sparql_response(self, bindings: list) -> MagicMock:
        resp = MagicMock()
        resp.json.return_value = {"results": {"bindings": bindings}}
        return resp

    def test_returns_none_when_no_bindings(self):
        with patch("httpx.get", return_value=self._sparql_response([])), \
             patch("time.sleep"):
            result = fetch_company_data("Q9999")
        assert result is None

    def test_returns_aggregated_dict_on_match(self):
        row = {"itemLabel": {"value": "Apple Inc."}}
        with patch("httpx.get", return_value=self._sparql_response([row])), \
             patch("time.sleep"):
            result = fetch_company_data("Q1")
        assert result is not None
        assert result["name"] == "Apple Inc."
        assert result["qid"] == "Q1"

    def test_sends_format_json_param(self):
        with patch("httpx.get", return_value=self._sparql_response([])) as mock_get, \
             patch("time.sleep"):
            fetch_company_data("Q1")
        params = mock_get.call_args.kwargs["params"]
        assert params["format"] == "json"
        assert "query" in params

    def test_qid_is_embedded_in_sparql_query(self):
        with patch("httpx.get", return_value=self._sparql_response([])) as mock_get, \
             patch("time.sleep"):
            fetch_company_data("Q380")
        query = mock_get.call_args.kwargs["params"]["query"]
        assert "Q380" in query

    def test_a_flaky_figures_query_does_not_abort_the_scrape(self):
        import httpx
        # core/people/relations succeed; the 4th (figures) request 502s. The
        # company data must still come back — just without employees and revenue.
        good = self._sparql_response([{"itemLabel": {"value": "Apple Inc."}}])
        boom = httpx.HTTPError("502 Bad Gateway")
        with patch("httpx.get", side_effect=[good, good, good, boom]), \
             patch("time.sleep"):
            result = fetch_company_data("Q1")
        assert result is not None
        assert result["name"] == "Apple Inc."
        assert result["employees"] is None and result["revenue"] is None

    def test_the_newest_figure_in_force_is_asked_for_with_its_unit(self):
        """Findings item 477. Google's 187,000 employees are struck out on Wikidata: they are Alphabet's."""
        with patch("httpx.get", return_value=self._sparql_response([])) as get, patch("time.sleep"):
            fetch_company_data("Q95")
        *others, figures = [" ".join(c.kwargs["params"]["query"].split()) for c in get.call_args_list]
        assert not any("P2139" in q or ":P1128" in q for q in others)
        for prop, name in (("P1128", "employees"), ("P2139", "revenue")):
            assert (f"wd:Q95 p:{prop} ?stated . ?stated wikibase:rank ?rank ; psv:{prop} ?value . "
                    f"?value wikibase:quantityAmount ?{name} ; wikibase:quantityUnit ?unit .") in figures
            assert f"FILTER(?rank != wikibase:DeprecatedRank && ?{name} > 0)" in figures
            assert f'OPTIONAL {{ ?unit wdt:P498 ?{name}Currency . FILTER(REGEX(?{name}Currency, "^[A-Z]{{3}}$")) }}' in figures
            assert f"OPTIONAL {{ ?stated pq:P585 ?{name}AsOf }} BIND(IF(?rank = wikibase:PreferredRank, 0, 1) AS ?order)" in figures
            assert f"ORDER BY DESC(?{name}AsOf) ASC(?order) DESC(?{name}) ASC(?{name}Currency) LIMIT 1" in figures
        assert figures.count("FILTER NOT EXISTS { ?stated pq:P518 ?part }") == 2, "of a part of the company"
        assert figures.count(" UNION ") == 1

    def test_the_figures_reach_the_company(self):
        rows = [_row(employees="53600", employeesAsOf="2014-01-01T00:00:00Z"),
                _row(revenue="89.09", revenueCurrency="DKK", revenueAsOf="2025-01-01T00:00:00Z")]
        core = self._sparql_response([{"itemLabel": {"value": "X"}}])
        with patch("httpx.get", side_effect=[core, core, core, self._sparql_response(rows)]), patch("time.sleep"):
            r = fetch_company_data("Q1")
        assert (r["employees"], r["employees_as_of"], r["revenue"], r["revenue_currency"], r["revenue_as_of"]) == (
            53600, 2014, 89.09, "DKK", 2025)

    def test_sleeps_before_request(self):
        # One polite sleep before each targeted query (core, people, relations,
        # figures).
        with patch("httpx.get", return_value=self._sparql_response([])), \
             patch("time.sleep") as mock_sleep:
            fetch_company_data("Q1")
        assert mock_sleep.call_count == 4
        mock_sleep.assert_called_with(0.4)


class TestItemEvidence:
    def _answer(self, *rows):
        answer = MagicMock(status_code=200)
        answer.json.return_value = {"results": {"bindings": [{k: {"value": v}} for k, v in rows]}}
        return answer

    def test_what_tells_whose_an_item_is(self):
        """Alibaba's Q1359568 (findings item 429). A statement Wikidata itself
        calls wrong is left out by the query."""
        from app.scraper import wikidata
        answer = self._answer(("country", "CN"), ("country", "SG"), ("isin", "US01609W1027"), ("isin", "KYG017191142"),
                              ("name", "Alibaba Group"), ("name", "Alibaba"), ("country", "SG"))
        with patch("httpx.get", return_value=answer) as get, patch("time.sleep"):
            assert wikidata.item_evidence("Q1359568") == {
                "countries": {"CN", "SG"}, "isins": {"US01609W1027", "KYG017191142"}, "names": {"Alibaba Group", "Alibaba"}}
        assert get.call_args.args[0] == wikidata.SPARQL_URL
        query = get.call_args.kwargs["params"]["query"]
        assert query.count("wd:Q1359568") == 4 and query.count("FILTER(?rank != wikibase:DeprecatedRank)") == 2
        assert f"ps:P17 ?place ; wikibase:rank ?rank . FILTER(?rank != wikibase:DeprecatedRank) {wikidata.country_code('?place', '?country')} }}" in query
        # the query service takes no branch that is nothing but such a pair (HTTP 500)
        assert "rdfs:label|skos:altLabel" not in query

    def test_an_item_that_states_nothing(self):
        from app.scraper import wikidata
        with patch("httpx.get", return_value=self._answer()), patch("time.sleep"):
            assert wikidata.item_evidence("Q1") == {"countries": set(), "isins": set(), "names": set()}


class TestCountryCode:
    """The code of a country's item, whatever the rank of its statement: "NL" is struck out on the
    Netherlands and "DK" on the Kingdom of Denmark (findings item 476)."""

    def test_a_code_that_is_struck_out_is_read(self):
        from app.scraper import wikidata
        # "CS" stood for Czechoslovakia and for Serbia and Montenegro
        assert wikidata.country_code("?nat", "?natCode") == '?nat p:P297/ps:P297 ?natCode . FILTER(?natCode != "CS")'

    def test_a_chief_executives_nationality(self):
        from app.scraper import wikidata
        answer = MagicMock(status_code=200)
        answer.json.return_value = {"results": {"bindings": []}}
        with patch("httpx.get", return_value=answer) as get, patch("time.sleep"):
            fetch_company_data("Q1")
        asks = f"?ceo wdt:P27 ?ceoNationality . {wikidata.country_code('?ceoNationality', '?ceoNationalityCode')} }}"
        assert sum(asks in c.kwargs["params"]["query"] for c in get.call_args_list) == 1

    def test_every_question_reads_it_so(self):
        import re
        from pathlib import Path

        import app
        asked = {}
        for path in sorted(Path(app.__file__).parent.rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            assert "wdt:P297" not in source, f"{path.name}: a code that is struck out is not found this way"
            if n := len(re.findall(r"\{country_code\(", source)):
                asked[path.name] = n
        assert asked == {"wikidata.py": 4, "wikidata_suggestions.py": 1}


# ── _fetch_person_details ─────────────────────────────────────────────────────

class TestFetchPersonDetails:
    def _resp(self, bindings: list) -> MagicMock:
        resp = MagicMock()
        resp.json.return_value = {"results": {"bindings": bindings}}
        return resp

    def test_empty_qids_makes_no_request(self):
        with patch("httpx.get") as mock_get:
            out = _fetch_person_details(set())
        assert out == {}
        mock_get.assert_not_called()

    def test_parses_birth_death_nationalities_and_aliases(self):
        rows = [{
            "person":     {"value": "http://www.wikidata.org/entity/Q317521"},
            "birth":      {"value": "1971-06-28T00:00:00Z"},
            "death":      {"value": ""},
            "birthPlaces": {"value": "Pretoria"},
            "birthCountries": {"value": "ZA"},
            "images":     {"value": "http://commons.wikimedia.org/wiki/Special:FilePath/Elon%20Musk%202015.jpg"},
            "wikipedia":  {"value": "https://en.wikipedia.org/wiki/Elon_Musk"},
            "nats":       {"value": "US|CA|ZA"},
            "aliases":    {"value": "Elon|Technoking"},
            "instances":  {"value": "http://www.wikidata.org/entity/Q5"},  # human
        }]
        with patch("httpx.get", return_value=self._resp(rows)), patch("time.sleep"):
            out = _fetch_person_details({"Q317521"})
        d = out["Q317521"]
        assert d["birth_date"] == "1971-06-28"       # timestamp truncated to date
        assert d["death_date"] is None                # empty string → None
        assert d["birth_place"] == "Pretoria"
        assert d["birth_country"] == "ZA"             # the place's country, P19 → P17 → P297
        # the portrait as the direct Commons thumbnail the logo uses, so the
        # media endpoint resolves both the same way
        assert d["image_url"] == commons_thumb_url("Elon Musk 2015.jpg")
        assert d["image_url"].startswith("https://upload.wikimedia.org/wikipedia/commons/thumb/")
        assert d["wikipedia_url"] == "https://en.wikipedia.org/wiki/Elon_Musk"   # the sitelink
        assert d["nationalities"] == ["US", "CA", "ZA"]
        assert d["aliases"] == ["Elon", "Technoking"]
        assert d["is_human"] is True                  # instance-of Q5

    def _one(self, **values) -> dict:
        row = {"person": {"value": "http://www.wikidata.org/entity/Q1"}, **{k: {"value": v} for k, v in values.items()}}
        with patch("httpx.get", return_value=self._resp([row])), patch("time.sleep"):
            return _fetch_person_details({"Q1"})["Q1"]

    @pytest.mark.parametrize("places, countries, shown", [
        ("Lucknow|Lafayette", "IN|US", ("Lafayette / Lucknow", None)),        # Neal Mohan: two countries, so none
        ("London|Hendon", "GB", ("Hendon / London", "GB")),
        ("", "", (None, None)),
    ])
    def test_every_birthplace_an_item_states_is_named(self, places, countries, shown):
        """One of them, picked at random, was another one after each rebuild."""
        found = self._one(birthPlaces=places, birthCountries=countries)
        assert (found["birth_place"], found["birth_country"]) == shown

    @pytest.mark.parametrize("name, aliases, files, chosen", [
        ("William Lever, 1st Viscount Leverhulme", "",
         ["The%20mirrors%20of%20Downing%20street%3B%20some%20political%20reflections%20%281921%29.jpg",
          "William%20Hesketh%20Lever%2C%201st%20Viscount%20Leverhulme.jpg"], "William Hesketh Lever, 1st Viscount Leverhulme.jpg"),
        ("Henri Nestlé", "", ["A%20factory.jpg", "Henry%20Nestle.jpg"], "Henry Nestle.jpg"),     # with or without the accent
        ("J. Roe", "Jane Example Roe", ["At%20a%20fair.jpg", "Jane%20Example.jpg"], "Jane Example.jpg"),
        ("Steve Ballmer", "", ["Steve%20ballmer%202007%20outdoors2.jpg", "Steve%20Ballmer%202014.jpg"], "Steve Ballmer 2014.jpg"),
        (None, "", ["B.jpg", "A.jpg"], "A.jpg"),
    ])
    def test_the_portrait_is_the_picture_named_after_the_person(self, name, aliases, files, chosen):
        at = "http://commons.wikimedia.org/wiki/Special:FilePath/"
        for some in (files, files[::-1]):
            found = self._one(images="|".join(at + f for f in some), aliases=aliases, **({"name": name} if name else {}))
            assert found["image_url"] == commons_thumb_url(chosen)

    @staticmethod
    def _dated(birth=None, birth_p=None, death=None, death_p=None):
        row = {"person": {"value": "http://www.wikidata.org/entity/Q1"}}
        for key, value in (("birth", birth), ("birthP", birth_p), ("death", death), ("deathP", death_p)):
            if value:
                row[key] = {"value": value if key.endswith("P") else f"{value}T00:00:00Z"}
        return row

    @pytest.mark.parametrize("stated, precision, date", [
        ("1959-01-01", "9", "1959-00-00"),        # a year alone, which Wikidata writes as its 1 January
        ("1957-08-01", "10", "1957-08-00"),       # a month
        ("1952-01-01", "11", "1952-01-01"),       # somebody is born on 1 January
        ("2000-01-01", "7", None),                # "20th century": Lynn Elsenhans, born in 2000
        ("1955-01-01", "8", None),                # "1950s"
    ])
    def test_a_birth_and_a_death_date_keep_their_precision(self, stated, precision, date):
        # findings item 372
        rows = [self._dated(birth=stated, birth_p=precision), self._dated(death=stated, death_p=precision)]
        with patch("httpx.get", return_value=self._resp(rows[:1])), patch("time.sleep"):
            assert _fetch_person_details({"Q1"})["Q1"]["birth_date"] == date
        with patch("httpx.get", return_value=self._resp(rows[1:])), patch("time.sleep"):
            assert _fetch_person_details({"Q1"})["Q1"]["death_date"] == date

    @pytest.mark.parametrize("stated, date", [
        ([("1973-01-01", "9"), ("1972-07-14", "11")], "1972-07-14"),       # Neal Mohan: the day says more than a year
        ([("1950-01-01", "7"), ("1950-01-01", "9")], "1950-00-00"),        # Peter Reinhart: a century and a year
        ([("1959-01-01", "9"), ("1960-01-01", "9")], "1960-00-00"),        # Amin Nasser: two years, always the later
        ([("1980-03-01", "10"), ("1980-01-01", "9")], "1980-03-00"),
    ])
    def test_of_several_dates_the_fullest_whatever_the_order(self, stated, date):
        for rows in (stated, stated[::-1]):
            births = [self._dated(birth=d, birth_p=p) for d, p in rows]
            deaths = [self._dated(death=d, death_p=p) for d, p in rows]
            with patch("httpx.get", return_value=self._resp(births)), patch("time.sleep"):
                assert _fetch_person_details({"Q1"})["Q1"]["birth_date"] == date
            with patch("httpx.get", return_value=self._resp(deaths)), patch("time.sleep"):
                assert _fetch_person_details({"Q1"})["Q1"]["death_date"] == date

    def test_non_human_flagged(self):
        # a company (P31 present, no Q5) wrongly appearing in a person slot
        rows = [{"person":    {"value": "http://www.wikidata.org/entity/Q312"},
                 "instances": {"value": "http://www.wikidata.org/entity/Q4830453"}}]
        with patch("httpx.get", return_value=self._resp(rows)), patch("time.sleep"):
            out = _fetch_person_details({"Q312"})
        assert out["Q312"]["is_human"] is False

    def test_person_with_no_detail_yields_unknown_human(self):
        rows = [{"person": {"value": "http://www.wikidata.org/entity/Q1"}}]
        with patch("httpx.get", return_value=self._resp(rows)), patch("time.sleep"):
            out = _fetch_person_details({"Q1"})
        assert out["Q1"] == {
            "birth_date": None, "death_date": None, "birth_place": None, "birth_country": None,
            "image_url": None,
            "wikipedia_url": None,
            "nationalities": [], "aliases": [], "is_human": None,   # no P31 → unknown
        }

    def test_query_includes_place_of_birth_and_instance(self):
        with patch("httpx.get", return_value=self._resp([])) as mock_get, \
             patch("time.sleep"):
            _fetch_person_details({"Q42"})
        query = mock_get.call_args.kwargs["params"]["query"]
        assert "wdt:P19" in query and '(GROUP_CONCAT(DISTINCT ?bpLabel; separator="|") AS ?birthPlaces)' in query
        assert "wdt:P17" in query and "birthCountries" in query     # the place's country
        from app.scraper.wikidata import country_code
        assert f"?bpc wdt:P17 ?bpcc . {country_code('?bpcc', '?bpCountry')}" in query
        assert f"?person wdt:P27 ?nat . {country_code('?nat', '?natCode')}" in query
        assert "FILTER NOT EXISTS { ?bpc p:P297 ?own }" in query   # …not for a place that is one, the Netherlands too
        assert "wdt:P31" in query and "instances" in query
        # the portraits, and the name to know the right one by
        assert "wdt:P18" in query and '(GROUP_CONCAT(DISTINCT STR(?img); separator="|") AS ?images)' in query
        assert '?person rdfs:label ?label . FILTER(LANG(?label) = "en")' in query and "(SAMPLE(?label) AS ?name)" in query
        assert "schema:about" in query and "https://en.wikipedia.org/" in query   # the article
        # the dates with their precision, of the best rank as wdt: has it — a deprecated date is none
        for prop, date in (("P569", "?birth"), ("P570", "?death")):
            assert f"?person p:{prop} {date}S . {date}S a wikibase:BestRank ; psv:{prop} {date}V" in query
            assert f"{date}V wikibase:timeValue {date} ; wikibase:timePrecision {date}P" in query
        assert "GROUP BY ?person ?birth ?birthP ?death ?deathP" in query

    @pytest.mark.parametrize("codes, place, expected", [
        ("US", "East Lansing", "US"),
        ("us", "East Lansing", "US"),                 # case-folded
        ("IL|PS", "Jerusalem", None),                 # disputed: two countries, none said
        ("IL|IL", "Jerusalem", "IL"),                 # the same code twice is one
        ("US", None, None),                           # nothing to qualify
        (None, "Pretoria", None),
        ("", "Pretoria", None),
    ])
    def test_one_birth_country(self, codes, place, expected):
        from app.scraper.wikidata import _one_birth_country
        assert _one_birth_country(codes, place) == expected

    def test_embeds_all_qids_as_values(self):
        with patch("httpx.get", return_value=self._resp([])) as mock_get, \
             patch("time.sleep"):
            _fetch_person_details({"Q42", "Q88"})
        query = mock_get.call_args.kwargs["params"]["query"]
        assert "wd:Q42" in query and "wd:Q88" in query


# ── fetch_company_data person enrichment ──────────────────────────────────────

class TestFetchCompanyDataEnrichesPeople:
    def test_ceo_founder_owner_get_person_detail_merged(self):
        rows = [_row(
            itemLabel="Tesla, Inc.",
            ceo="http://www.wikidata.org/entity/Q317521",
            ceoLabel="Elon Musk",
            founder="http://www.wikidata.org/entity/Q317521",
            founderLabel="Elon Musk",
        )]
        detail = {"Q317521": {
            "birth_date": "1971-06-28", "death_date": None,
            "nationalities": ["US", "CA"], "aliases": ["Elon"],
        }}
        with patch("app.scraper.wikidata._sparql", return_value=rows), \
             patch("app.scraper.wikidata._fetch_person_details", return_value=detail) as fp:
            result = fetch_company_data("Q478214")

        # the person qid was passed to the detail fetch
        assert "Q317521" in fp.call_args.args[0]
        ceo = result["ceos"][0]
        assert ceo["birth_date"] == "1971-06-28"
        assert ceo["nationalities"] == ["US", "CA"]
        assert ceo["aliases"] == ["Elon"]
        founder = result["officers"][0]
        assert founder["birth_date"] == "1971-06-28"

    def test_no_people_skips_detail_fetch(self):
        rows = [_row(itemLabel="Widget Co")]
        with patch("app.scraper.wikidata._sparql", return_value=rows), \
             patch("app.scraper.wikidata._fetch_person_details") as fp:
            result = fetch_company_data("Q1")
        # empty person set → helper returns {} without an HTTP call; still called
        # with an empty set, or skipped — either way no enrichment error.
        assert result["ceos"] == []
        if fp.called:
            assert fp.call_args.args[0] == set()


# ── External-identifier bridge (P1278 LEI / P5531 CIK) ────────────────────────
#
# A GLEIF entity and its Wikidata counterpart share nothing a merge can key on:
# GLEIF supplies lei_id, Wikidata supplies wikidata_id, and the dedup only calls a
# group "definitive" when two members carry the SAME identifier. That is why
# Microsoft existed twice — one node with the ownership graph, one with the
# executives. SEC's own LEI field is null for most operating companies, so
# Wikidata's P1278 is the bridge that actually exists.
#
# SPARQL can't run in CI, so the mapping and the normalisation are what get
# covered here; the query itself is verified by a live re-scrape.

from app.scraper.wikidata import normalize_lei, normalize_cik  # noqa: E402


class TestNormalizeLei:
    def test_accepts_a_valid_lei(self):
        assert normalize_lei("INR2EJN1ERAN0W5ZP974") == "INR2EJN1ERAN0W5ZP974"

    def test_upper_cases_and_strips(self):
        assert normalize_lei("  inr2ejn1eran0w5zp974 ") == "INR2EJN1ERAN0W5ZP974"

    def test_rejects_wrong_length(self):
        # Wikidata is crowd-edited; a truncated code must not become a merge key.
        assert normalize_lei("INR2EJN1ERAN0W5ZP97") is None      # 19
        assert normalize_lei("INR2EJN1ERAN0W5ZP9744") is None    # 21

    def test_rejects_non_alphanumeric(self):
        assert normalize_lei("INR2EJN1ERAN-W5ZP974") is None
        assert normalize_lei("see LEI register") is None

    def test_rejects_empty(self):
        assert normalize_lei(None) is None
        assert normalize_lei("") is None
        assert normalize_lei("   ") is None


class TestNormalizeCik:
    def test_pads_to_ten_digits(self):
        # EDGAR always stores the padded form; an unpadded value would silently
        # fail to match a SEC-sourced node.
        assert normalize_cik("789019") == "0000789019"

    def test_leaves_an_already_padded_value_alone(self):
        assert normalize_cik("0000789019") == "0000789019"

    def test_rejects_non_numeric(self):
        assert normalize_cik("CIK789019") is None
        assert normalize_cik("n/a") is None

    def test_rejects_overlong(self):
        assert normalize_cik("12345678901") is None

    def test_rejects_empty(self):
        assert normalize_cik(None) is None
        assert normalize_cik("") is None


class TestIdentifierAggregation:
    def test_extracts_lei_and_cik(self):
        row = _row(itemLabel="Microsoft", lei="INR2EJN1ERAN0W5ZP974", cik="0000789019")
        result = _aggregate("Q2283", [row])
        assert result["lei"] == "INR2EJN1ERAN0W5ZP974"
        assert result["sec_cik"] == "0000789019"

    def test_identifiers_default_to_none(self):
        result = _aggregate("Q1", [APPLE_ROW])
        assert result["lei"] is None
        assert result["sec_cik"] is None

    def test_reads_identifiers_from_a_later_row(self):
        # They are OPTIONAL joins, so the first row can carry the label while a
        # later one carries the identifier. Reading them only in the set-once
        # name block would drop them.
        rows = [_row(itemLabel="Microsoft"),
                _row(lei="INR2EJN1ERAN0W5ZP974", cik="789019")]
        result = _aggregate("Q2283", rows)
        assert result["lei"] == "INR2EJN1ERAN0W5ZP974"
        assert result["sec_cik"] == "0000789019"

    def test_a_malformed_identifier_is_dropped_not_stored(self):
        rows = [_row(itemLabel="Dodgy Co", lei="NOT-A-LEI", cik="abc")]
        result = _aggregate("Q9", rows)
        assert result["lei"] is None
        assert result["sec_cik"] is None

    def test_the_core_query_requests_both_properties(self):
        # Guards the SPARQL itself, which no test can execute.
        from app.scraper.wikidata import _sparql
        import inspect
        src = inspect.getsource(_sparql)
        assert "wdt:P1278" in src, "LEI property missing from the core query"
        assert "wdt:P5531" in src, "CIK property missing from the core query"


class TestCommonsThumbUrl:
    """Direct upload.wikimedia.org thumbs — no Special:FilePath redirect, whose
    new thumb.wikimedia.org hop broke every company logo on mobile."""

    def test_the_md5_shard_and_svg_png_suffix(self):
        assert commons_thumb_url("Tesla Motors.svg") == (
            "https://upload.wikimedia.org/wikipedia/commons/thumb/"
            "b/bd/Tesla_Motors.svg/250px-Tesla_Motors.svg.png")

    def test_the_filepath_iri_sparql_returns_is_accepted(self):
        assert commons_thumb_url(
            "http://commons.wikimedia.org/wiki/Special:FilePath/Tesla%20Motors.svg"
        ) == ("https://upload.wikimedia.org/wikipedia/commons/thumb/"
              "b/bd/Tesla_Motors.svg/250px-Tesla_Motors.svg.png")

    def test_non_ascii_filenames_shard_on_utf8_bytes(self):
        # Nestlé: the é must be decoded BEFORE hashing — verified against the
        # live path b/bf on upload.wikimedia.org.
        u = commons_thumb_url(
            "http://commons.wikimedia.org/wiki/Special:FilePath/Nestl%C3%A9%20textlogo.svg")
        assert "/b/bf/Nestl%C3%A9_textlogo.svg/" in u

    def test_a_photo_keeps_its_own_extension(self):
        u = commons_thumb_url("Some Building.jpg")
        assert u.endswith("/250px-Some_Building.jpg") and ".png" not in u

    def test_empty_yields_none(self):
        assert commons_thumb_url(None) is None
        assert commons_thumb_url("") is None


class TestLogoAggregation:
    def test_p154_becomes_a_direct_thumb_url(self):
        row = {**APPLE_ROW, "logo": {"value":
            "http://commons.wikimedia.org/wiki/Special:FilePath/Apple%20logo%20black.svg"}}
        out = _aggregate("Q1", [row])
        assert out["logo_url"] == (
            "https://upload.wikimedia.org/wikipedia/commons/thumb/"
            "f/fa/Apple_logo_black.svg/250px-Apple_logo_black.svg.png")
        assert "_depiction" not in out

    def test_a_depiction_fills_in_only_without_a_logo(self):
        dep = {"value": "http://commons.wikimedia.org/wiki/Special:FilePath/HQ.jpg"}
        out = _aggregate("Q1", [{**APPLE_ROW, "depiction": dep}])
        assert out["logo_url"].endswith("/250px-HQ.jpg")

    def test_a_logo_beats_a_depiction_whatever_the_row_order(self):
        dep_row = {**APPLE_ROW, "depiction": {"value":
            "http://commons.wikimedia.org/wiki/Special:FilePath/HQ.jpg"}}
        logo_row = {**APPLE_ROW, "logo": {"value":
            "http://commons.wikimedia.org/wiki/Special:FilePath/Logo.svg"}}
        for rows in ([dep_row, logo_row], [logo_row, dep_row]):
            assert "Logo.svg" in _aggregate("Q1", rows)["logo_url"]

    def test_absent_media_is_none(self):
        assert _aggregate("Q1", [APPLE_ROW])["logo_url"] is None


class TestRelatedItemIds:
    """Related companies now carry their own P1278/P5531 — the node-hygiene
    rule needs them, and before this only the top item had ids."""

    def test_subsidiary_carries_lei_and_cik(self):
        row = {**APPLE_ROW,
               "subsidiary": {"value": "http://www.wikidata.org/entity/Q312"},
               "subsidiaryLabel": {"value": "Apple Records"},
               "subsidiaryLei": {"value": "SUB0000000000000APPL"},
               "subsidiaryCik": {"value": "0000320193"}}
        sub = _aggregate("Q1", [row])["subsidiaries"][0]
        assert sub["lei"] == "SUB0000000000000APPL"
        assert sub["sec_cik"] == "0000320193"

    def test_a_subsidiary_without_ids_carries_none(self):
        row = {**APPLE_ROW,
               "subsidiary": {"value": "http://www.wikidata.org/entity/Q999"},
               "subsidiaryLabel": {"value": "Nameless Sub"}}
        sub = _aggregate("Q1", [row])["subsidiaries"][0]
        assert sub["lei"] is None and sub["sec_cik"] is None

    def test_owner_and_successor_carry_ids_too(self):
        row = {**APPLE_ROW,
               "owner": {"value": "http://www.wikidata.org/entity/Q95"},
               "ownerLabel": {"value": "Alphabet"},
               "ownerLei": {"value": "OWN0000000000000ALPH"},
               "successor": {"value": "http://www.wikidata.org/entity/Q96"},
               "successorLabel": {"value": "NewCo"},
               "successorCik": {"value": "0000000096"}}
        out = _aggregate("Q1", [row])
        assert out["owners"][0]["lei"] == "OWN0000000000000ALPH"
        assert out["successors"][0]["sec_cik"] == "0000000096"


class TestNormalizeUrl:
    """This string becomes an <a href> in the panel — crowd-edited values get
    no trust, and rejection beats repair (a guessed scheme asserts something
    the source did not say)."""

    def test_plain_http_and_https_pass(self):
        from app.scraper.wikidata import normalize_url
        assert normalize_url("https://www.apple.com/") == "https://www.apple.com/"
        assert normalize_url("http://example.test") == "http://example.test"

    def test_whitespace_is_stripped_but_inner_spaces_reject(self):
        from app.scraper.wikidata import normalize_url
        assert normalize_url("  https://a.test  ") == "https://a.test"
        assert normalize_url("https://a b.test") is None

    def test_everything_else_is_rejected_not_repaired(self):
        from app.scraper.wikidata import normalize_url
        assert normalize_url("javascript:alert(1)") is None
        assert normalize_url("apple.com") is None            # no scheme guessing
        assert normalize_url("ftp://files.test") is None
        assert normalize_url("") is None
        assert normalize_url(None) is None


class TestWebsiteAggregation:
    def test_p856_flows_through_normalised(self):
        row = {**APPLE_ROW, "website": {"value": "https://www.apple.com/"}}
        assert _aggregate("Q1", [row])["website"] == "https://www.apple.com/"

    def test_a_junk_p856_yields_none_not_a_link(self):
        row = {**APPLE_ROW, "website": {"value": "javascript:alert(1)"}}
        assert _aggregate("Q1", [row])["website"] is None

    def test_absent_p856_is_none(self):
        assert _aggregate("Q1", [APPLE_ROW])["website"] is None

    def test_among_many_storefronts_the_root_domain_wins(self):
        # Apple carries 100+ regional P856 values at equal rank; the root
        # domain is always the shortest. First-seen order must not matter.
        rows = [{**APPLE_ROW, "website": {"value": u}} for u in (
            "https://apple.com/za/",
            "https://apple.com/",
            "https://apple.com/bh-ar/",
        )]
        assert _aggregate("Q1", rows)["website"] == "https://apple.com/"

    def test_a_shorter_but_invalid_url_never_wins(self):
        rows = [{**APPLE_ROW, "website": {"value": u}} for u in (
            "https://www.apple.com/",
            "ftp://a.io/",
        )]
        assert _aggregate("Q1", rows)["website"] == "https://www.apple.com/"


class TestUnknownValueIsNotADate:
    def test_a_blank_node_start_time_is_dropped_not_truncated(self):
        # Wikidata's "unknown value" comes back as a genid URI; cut to ten
        # characters it was stored as the start date "http://www".
        row = {**APPLE_ROW,
               "ceoStart": {"value": "http://www.wikidata.org/.well-known/genid/0f3a"},
               "ceoEnd":   {"value": "2020-06-01T00:00:00Z"}}
        ceo = _aggregate("Q1", [row])["ceos"][0]
        assert ceo["since"] is None and ceo["until"] == "2020-06-01"


class TestStatementPeriods:
    """Owners and subsidiaries carry their statements' periods (P580/P582) for
    time travel; an ended former owner is history, a current one is open."""

    @staticmethod
    def _owner(qid, start=None, end=None, start_p=None, end_p=None):
        row = {**APPLE_ROW, "owner": {"value": f"http://www.wikidata.org/entity/{qid}"},
               "ownerLabel": {"value": qid}}
        for key, val in (("ownerStart", start), ("ownerEnd", end),
                         ("ownerStartP", start_p), ("ownerEndP", end_p)):
            if val is not None:
                row[key] = {"value": val}
        return row

    def test_an_ended_owner_and_a_current_one(self):
        out = _aggregate("Q1", [self._owner("Q10", "2001-03-05T00:00:00Z", "2015-06-30T00:00:00Z"),
                                self._owner("Q11", "2015-07-01T00:00:00Z")])
        owners = {o["qid"]: (o["since"], o["until"]) for o in out["owners"]}
        assert owners == {"Q10": ("2001-03-05", "2015-06-30"), "Q11": ("2015-07-01", None)}

    def test_several_statements_earliest_start_open_if_any_is(self):
        out = _aggregate("Q1", [self._owner("Q10", "2005-01-01T00:00:00Z", "2009-01-01T00:00:00Z"),
                                self._owner("Q10", "2012-01-01T00:00:00Z"),
                                self._owner("Q10", "2005-01-01T00:00:00Z", "2009-01-01T00:00:00Z")])
        assert (out["owners"][0]["since"], out["owners"][0]["until"]) == ("2005-01-01", None)
        out = _aggregate("Q1", [self._owner("Q10", "2005-01-01T00:00:00Z", "2009-01-01T00:00:00Z"),
                                self._owner("Q10", "2012-01-01T00:00:00Z", "2014-01-01T00:00:00Z")])
        assert out["owners"][0]["until"] == "2014-01-01"          # every period ended: the last end

    def test_the_earliest_start_whatever_the_row_order(self):
        out = _aggregate("Q1", [self._owner("Q10", "2012-01-01T00:00:00Z"),
                                self._owner("Q10", "2005-01-01T00:00:00Z", "2009-01-01T00:00:00Z")])
        assert out["owners"][0]["since"] == "2005-01-01"

    def test_precision_is_kept(self):
        out = _aggregate("Q1", [self._owner("Q10", "2001-01-01T00:00:00Z", "2015-06-01T00:00:00Z",
                                            start_p="9", end_p="10")])
        assert (out["owners"][0]["since"], out["owners"][0]["until"]) == ("2001-00-00", "2015-06-00")

    def test_undated_owner_has_no_period(self):
        out = _aggregate("Q1", [self._owner("Q10")])
        assert (out["owners"][0]["since"], out["owners"][0]["until"]) == (None, None)

    def test_subsidiaries_too(self):
        row = {**APPLE_ROW, "subsidiary": {"value": "http://www.wikidata.org/entity/Q20"},
               "subsidiaryLabel": {"value": "Sub"},
               "subsidiaryStart": {"value": "1999-01-01T00:00:00Z"}, "subsidiaryStartP": {"value": "9"},
               "subsidiaryEnd": {"value": "2010-04-30T00:00:00Z"}}
        sub = _aggregate("Q1", [row])["subsidiaries"][0]
        assert (sub["since"], sub["until"]) == ("1999-00-00", "2010-04-30")

    def test_a_successor_date_is_validated(self):
        row = {**APPLE_ROW, "successor": {"value": "http://www.wikidata.org/entity/Q96"},
               "successorLabel": {"value": "NewCo"},
               "successorDate": {"value": "http://www.wikidata.org/.well-known/genid/abc"}}
        assert _aggregate("Q1", [row])["successors"][0]["date"] is None

    def test_the_queries_read_statements_with_their_periods(self):
        import inspect
        from app.scraper import wikidata
        src = inspect.getsource(wikidata)
        for prop in ("P127", "P355"):
            assert f"p:{prop} " in src and f"wdt:{prop} ?" not in src
        assert "wikibase:BestRank" in src and "DeprecatedRank" in src
        assert "pqv:P580/wikibase:timePrecision" in src


# ── an error answer is an error, not "no hits" ───────────────────────────────

class TestActionApiErrorBody:
    """The action API answers a failure with HTTP 200 and an `error` body. Read
    as an empty result, the 2026-10-28 rebuild's searches for Alibaba Group,
    Naspers and VeriSign wrote nothing and the run log said ok."""

    # a code that is not asked again; the "not now" ones: TestTheActionApiSaysNotNow
    ERROR = {"error": {"code": "internal_api_error_DBQueryError", "info": "Caught exception of type DBQueryError."},
             "servedby": "mw-api-ext.eqiad.main"}

    def _answer(self, *bodies):
        out = []
        for body in bodies:
            r = MagicMock(status_code=200)
            r.json.return_value = body
            out.append(r)
        return out

    def test_the_search_raises_with_the_code_and_the_reason(self):
        from app.scraper.wikidata import WikidataApiError
        with patch("httpx.get", side_effect=self._answer(self.ERROR)), patch("time.sleep"):
            with pytest.raises(WikidataApiError, match=r"\(internal_api_error_DBQueryError\): Caught exception"):
                search_entity("Alibaba Group")

    def test_a_bare_error_string_still_raises(self):
        from app.scraper.wikidata import WikidataApiError
        with patch("httpx.get", side_effect=self._answer({"error": "boom"})), patch("time.sleep"):
            with pytest.raises(WikidataApiError, match=r"\(unknown\): boom"):
                search_entity("x")

    def test_every_action_api_read_raises(self):
        from app.scraper import wikidata
        wikidata.country_item.cache_clear()
        reads = [lambda: wikidata.country_item("DE"),
                 lambda: wikidata._names_for(["Q1"]),
                 lambda: wikidata.fetch_person_details_for("Q1")]
        try:
            with patch("time.sleep"), \
                 patch.object(wikidata, "_fetch_person_details", return_value={"Q1": {"is_human": True}}):
                for read in reads:
                    with patch("httpx.get", side_effect=self._answer(self.ERROR)):
                        with pytest.raises(wikidata.WikidataApiError):
                            read()
                with patch("httpx.get", side_effect=self._answer({"query": {"search": [{"title": "Q183"}]}},
                                                                 self.ERROR)):
                    with pytest.raises(wikidata.WikidataApiError):
                        wikidata.search_entity_in_country("Alphabet", "DE")
        finally:
            wikidata.country_item.cache_clear()

    def test_a_failed_country_lookup_is_not_cached_as_no_country(self):
        from app.scraper import wikidata
        wikidata.country_item.cache_clear()
        try:
            with patch("time.sleep"), patch("httpx.get", side_effect=self._answer(
                    self.ERROR, {"query": {"search": [{"title": "Q183"}]}})):
                with pytest.raises(wikidata.WikidataApiError):
                    wikidata.country_item("DE")
                assert wikidata.country_item("DE") == "Q183"
        finally:
            wikidata.country_item.cache_clear()

    @pytest.mark.usefixtures("fake_arcadedb")   # its helpers query past the mock (item 52)
    def test_a_scrape_fails_instead_of_reporting_no_results(self):
        from app.scraper import runner, sources
        from app.scraper.wikidata import WikidataApiError
        with patch.object(runner.settings, "SCRAPER_ENABLED", True), \
             patch.object(runner.settings, "SCRAPER_WIKIDATA_ENABLED", True), \
             patch.object(sources, "get_source_enabled", return_value=True), \
             patch("httpx.get", side_effect=self._answer(self.ERROR)), patch("time.sleep"):
            with pytest.raises(WikidataApiError):
                runner.run_scrape("Naspers")

    def test_warnings_are_not_errors(self):
        body = {"search": [{"id": "Q1"}], "warnings": {"main": {"*": "Unrecognized parameter"}}}
        with patch("httpx.get", side_effect=self._answer(body)), patch("time.sleep"):
            assert search_entity("x") == [{"id": "Q1"}]


class TestEveryStatedId:
    """An item states several legal entities' ids — Google two CIKs, Barclays
    and Unilever two LEIs — and the writer tests a node against all of them."""

    def test_the_item_and_its_related_companies_keep_every_id(self):
        from app.scraper.wikidata import _aggregate

        def uri(q):
            return {"type": "uri", "value": f"http://www.wikidata.org/entity/{q}"}

        def lit(v):
            return {"type": "literal", "value": v}
        rows = [
            {"itemLabel": lit("Barclays"), "lei": lit("G5GSEF7VJP5I7OUK5573"), "cik": lit("312069"),
             "subsidiary": uri("Q1"), "subsidiaryLabel": lit("Sub"), "subsidiaryLei": lit("AAAAAAAAAAAAAAAAAAAA")},
            {"itemLabel": lit("Barclays"), "lei": lit("213800LBQA1Y9L22JB70"),
             "subsidiary": uri("Q1"), "subsidiaryLabel": lit("Sub"), "subsidiaryLei": lit("BBBBBBBBBBBBBBBBBBBB")},
            {"itemLabel": lit("Barclays"), "lei": lit("G5GSEF7VJP5I7OUK5573"), "lei_bad": lit("x")},
        ]
        out = _aggregate("Q245343", rows)
        assert out["leis"] == ["G5GSEF7VJP5I7OUK5573", "213800LBQA1Y9L22JB70"]
        assert out["lei"] == "G5GSEF7VJP5I7OUK5573"
        assert out["sec_ciks"] == ["0000312069"] and out["sec_cik"] == "0000312069"
        sub = out["subsidiaries"][0]
        assert sub["leis"] == ["AAAAAAAAAAAAAAAAAAAA", "BBBBBBBBBBBBBBBBBBBB"] and sub["lei"] == "AAAAAAAAAAAAAAAAAAAA"
