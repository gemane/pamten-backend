"""Unit tests for Companies House BasicCompanyData parsing (DB not involved).
End-to-end enrichment is covered against a real ArcadeDB in
tests/integration/test_basic_company_data_it.py."""
import csv
import io
import zipfile
from unittest.mock import patch

import pytest

from app.scraper.basic_company_data import (
    _company_type, _prev_names, _reg_address, _uk_date, import_basic_company_data,
)


@pytest.fixture(autouse=True)
def _no_first_year_pass():
    """The import ends with the PSC first-year lower-bound pass, which reads the
    graph; these tests have no graph (the one that pins the call patches it
    again with a recorder)."""
    with patch("app.scraper.basic_company_data.mark_first_year_lower_bounds",
               lambda company_ids=None, **k: {"edges": 0}), \
         patch("app.scraper.basic_company_data.sync_uk_sic", lambda **k: 0), \
         patch("app.scraper.basic_company_data._survivors_by_number", lambda: {}):
        yield


def _one_row_zip(tmp_path):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["CompanyName", "CompanyNumber", "CompanyCategory", "IncorporationDate"])
    w.writerow(["ACME LTD", "00000001", "Private Limited Company", "01/01/2000"])
    zpath = tmp_path / "basic.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("BasicCompanyData.csv", buf.getvalue())
    return str(zpath)


class TestBulkLoad:
    """The importer owns the bulk-load index toggling (drop before, rebuild after)."""

    def test_bulk_load_drops_then_rebuilds_around_the_load(self, tmp_path):
        order = []
        with patch("app.scraper.basic_company_data._drop_secondary_indexes",
                   side_effect=lambda: order.append("drop")), \
             patch("app.scraper.basic_company_data._rebuild_indexes",
                   side_effect=lambda: order.append("rebuild")), \
             patch("app.scraper.basic_company_data._survivors_by_number",
                   side_effect=lambda: order.append("survivors") or {}), \
             patch("app.scraper.basic_company_data._flush_script",
                   side_effect=lambda *a, **k: order.append("load")):
            import_basic_company_data(_one_row_zip(tmp_path), 97, bulk_load=True)
        # the survivor lookup reads the companies_house_id index, so before the
        # drop; drop before load, rebuild after
        assert order == ["survivors", "drop", "load", "rebuild"]

    def test_no_index_changes_without_bulk_load(self, tmp_path):
        with patch("app.scraper.basic_company_data._drop_secondary_indexes") as drop, \
             patch("app.scraper.basic_company_data._rebuild_indexes") as rebuild, \
             patch("app.scraper.basic_company_data._flush_script"):
            import_basic_company_data(_one_row_zip(tmp_path), 97)
        drop.assert_not_called()
        rebuild.assert_not_called()

    def test_batch_size_is_threaded_to_the_writer(self, tmp_path):
        from app.scraper import basic_company_data as m
        captured = {}
        orig = m._UpdateBatch.__init__

        def spy(self, batch_size=400):
            captured["bs"] = batch_size
            orig(self, batch_size)

        with patch.object(m._UpdateBatch, "__init__", spy), \
             patch("app.scraper.basic_company_data._flush_script"):
            import_basic_company_data(_one_row_zip(tmp_path), 97, batch_size=50)
        assert captured["bs"] == 50


def _multi_row_zip(tmp_path, numbers):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["CompanyName", "CompanyNumber", "CompanyCategory", "IncorporationDate"])
    for n in numbers:
        w.writerow([f"CO {n} LTD", n, "Private Limited Company", "01/01/2000"])
    zpath = tmp_path / "basic.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("BasicCompanyData.csv", buf.getvalue())
    return str(zpath)


class TestOnlyCompanies:
    """--only / --only-file curated subset: enrich just the listed company numbers."""

    def test_enriches_only_listed_and_stops_early(self, tmp_path):
        from app.scraper import basic_company_data as m
        written = []
        with patch.object(m._UpdateBatch, "update",
                          lambda self, nid, props: written.append(nid)), \
             patch("app.scraper.basic_company_data._flush_script"):
            counts = import_basic_company_data(
                _multi_row_zip(tmp_path, ["00000001", "00000002", "00000003"]),
                97, only_companies={"00000002"})
        assert written == ["gb-coh:00000002"]
        assert counts["companies"] == 1

    def test_the_registered_office_is_written_in_parts_and_never_as_headquarters(self, tmp_path):
        from app.scraper import basic_company_data as m
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["CompanyName", "CompanyNumber", "RegAddress.CareOf", "RegAddress.AddressLine1",
                    "RegAddress.AddressLine2", "RegAddress.PostTown", "RegAddress.PostCode",
                    "RegAddress.Country", "IncorporationDate"])
        w.writerow(["ACME LTD", "00000001", "", "1 HIGH STREET", "SUITE 2", "HARROGATE", "HG1 1AA",
                    "ENGLAND", "11/09/2012"])
        zpath = tmp_path / "b.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("BasicCompanyData.csv", buf.getvalue())

        captured = {}
        with patch.object(m._UpdateBatch, "update",
                          lambda self, nid, props: captured.update(props)), \
             patch("app.scraper.basic_company_data._flush_script"):
            import_basic_company_data(str(zpath), 97)
        assert captured["incorporated_on"] == "2012-09-11"   # the legal entity's start, as stated
        assert "founded" not in captured                      # the business's origin is Wikidata's to say
        # the registered office in parts, under the registered pin only
        assert (captured["reg_street"], captured["reg_city"], captured["reg_postcode"]) == (
            "1 HIGH STREET, SUITE 2", "HARROGATE", "HG1 1AA")
        # the panel's display address, and its matching key for the same-name dedup
        assert captured["address"] == "1 HIGH STREET, SUITE 2, HARROGATE, ENGLAND, HG1 1AA"
        assert captured["address_normalized"] == "1 high street suite 2 harrogate england hg1 1aa"
        # and NOTHING under hq_*: the register says where a company is registered,
        # not where it is run (copied there until 2026-10-18 — finding #7)
        assert not any(k.startswith("hq_") for k in captured)

    def test_the_registers_status_is_kept_as_worded_and_says_the_company_lives(self, tmp_path):
        """`company_status` / `active` / `dissolved_on` (app.dissolution). The
        snapshot lists live companies only, so "Dissolved" never comes; the
        columns are read all the same."""
        from app.scraper import basic_company_data as m
        rows = [["ACME LTD", "00000001", "Liquidation", "", "11/09/2012"],
                ["OLD LTD", "00000002", "Dissolved", "03/04/2020", "11/09/2012"],
                ["BARE LTD", "00000003", "", "", "11/09/2012"]]
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["CompanyName", "CompanyNumber", "CompanyStatus", "DissolutionDate", "IncorporationDate"])
        w.writerows(rows)
        zpath = tmp_path / "s.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("BasicCompanyData.csv", buf.getvalue())
        seen = {}
        with patch.object(m._UpdateBatch, "update",
                          lambda self, nid, props: seen.__setitem__(nid, props)), \
             patch("app.scraper.basic_company_data._flush_script"):
            import_basic_company_data(str(zpath), 97)
        acme, old, bare = seen["gb-coh:00000001"], seen["gb-coh:00000002"], seen["gb-coh:00000003"]
        assert acme["company_status"] == "Liquidation" and acme["active"] is True
        assert "dissolved_on" not in acme                            # absent, never '' or null
        assert old["company_status"] == "Dissolved" and old["active"] is False
        assert old["dissolved_on"] == "2020-04-03"
        assert bare["active"] is True and "company_status" not in bare and "dissolved_on" not in bare

    def test_a_row_without_address_columns_writes_no_parts(self):
        """Only the parts the row has: a SET of null would blank GLEIF's. The
        matching key always comes along (None without an address) — the
        importer wrote it beside these parts before they moved into one
        helper (app.addresses, 2026-10-26)."""
        from app.scraper.basic_company_data import _reg_address_parts
        assert _reg_address_parts({"RegAddress.PostTown": "", "RegAddress.PostCode": " "}) == {"address_normalized": None}
        assert _reg_address_parts({"RegAddress.CareOf": "C/O AGENTS LTD", "RegAddress.POBox": "PO BOX 1",
                                   "RegAddress.PostCode": "N1 1AA"}) == {
            "address": "C/O AGENTS LTD, PO BOX 1, N1 1AA", "address_normalized": "c o agents ltd po box 1 n1 1aa",
            "reg_street": "C/O AGENTS LTD, PO BOX 1", "reg_postcode": "N1 1AA"}

    def test_the_import_then_marks_first_year_lower_bounds_for_the_companies_it_touched(self, tmp_path):
        """The incorporation dates arrive with this import, so the PSC lower-bound
        rule (companies_house_psc.mark_first_year_lower_bounds) runs at its end —
        scoped to the subset on an --only run, over every UK company otherwise."""
        from app.scraper import basic_company_data as m
        calls = []
        with patch.object(m._UpdateBatch, "update", lambda self, nid, props: None), \
             patch("app.scraper.basic_company_data._flush_script"), \
             patch("app.scraper.basic_company_data.mark_first_year_lower_bounds",
                   lambda company_ids=None, **k: calls.append(company_ids) or {"edges": 0}):
            zpath = _multi_row_zip(tmp_path, ["00000001", "00000002", "00000003"])
            counts = import_basic_company_data(zpath, 97, only_companies={"00000002", "00000003"})
            import_basic_company_data(zpath, 97)
        assert calls == [["gb-coh:00000002", "gb-coh:00000003"], None]
        assert counts["first_year_bounds"] == {"edges": 0}

    def test_prefilter_keeps_header_and_matching_lines_only(self):
        from app.scraper.basic_company_data import _prefiltered_lines
        lines = ['"CompanyName","CompanyNumber"\n', '"A LTD","00000001"\n',
                 '"B LTD","00000002"\n', '"C LTD","00000003"\n']
        out = list(_prefiltered_lines(iter(lines), {"00000002"}))
        assert out == [lines[0], lines[2]]           # header + only the matching row


class TestFieldParsing:
    def test_company_type_default_and_nonprofit(self):
        assert _company_type("Private Limited Company") == "company"
        assert _company_type("Public Limited Company") == "company"
        assert _company_type("Charitable Incorporated Organisation") == "nonprofit"
        assert _company_type("Community Interest Company") == "nonprofit"
        assert _company_type(None) == "company"

    def test_uk_date_parses_the_registers_format(self):
        assert _uk_date("11/09/2012") == "2012-09-11"
        assert _uk_date("1/2/2020") == "2020-02-01"
        assert _uk_date("") is None
        assert _uk_date(None) is None
        assert _uk_date("2012") is None

    def test_reg_address_joins_present_parts(self):
        row = {
            "RegAddress.AddressLine1": "9 PRINCES SQUARE",
            "RegAddress.AddressLine2": "",
            "RegAddress.PostTown": "HARROGATE",
            "RegAddress.Country": "ENGLAND",
            "RegAddress.PostCode": "HG1 1ND",
        }
        assert _reg_address(row) == "9 PRINCES SQUARE, HARROGATE, ENGLAND, HG1 1ND"
        assert _reg_address({}) is None

    def test_former_names_carry_the_change_of_name_date(self):
        from app.scraper.basic_company_data import _former_names
        # Companies House 08401611 as the register lists it (newest first)
        row = {"PreviousName_1.CONDATE": "20/08/2021", "PreviousName_1.CompanyName": "BRIGHTSTAR 20:20 UK LIMITED",
               "PreviousName_2.CONDATE": "27/11/2013", "PreviousName_2.CompanyName": "20:20 MOBILE 1 LIMITED",
               "PreviousName_3.CONDATE": "", "PreviousName_3.CompanyName": "UNDATED LTD",
               "PreviousName_4.CONDATE": "01/01/2000", "PreviousName_4.CompanyName": "likewize services uk limited",
               "PreviousName_5.CONDATE": "20/08/2021", "PreviousName_5.CompanyName": "BRIGHTSTAR 20:20 UK LIMITED"}
        assert _former_names(row, "LIKEWIZE SERVICES UK LIMITED") == [
            "BRIGHTSTAR 20:20 UK LIMITED|2021-08-20", "20:20 MOBILE 1 LIMITED|2013-11-27", "UNDATED LTD|"]
        assert _former_names({}, "X") == []

    def test_import_writes_the_dated_former_names_beside_the_aliases(self, tmp_path):
        from app.scraper import basic_company_data as m
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["CompanyName", "CompanyNumber", "IncorporationDate",
                    "PreviousName_1.CONDATE", "PreviousName_1.CompanyName"])
        w.writerow(["LIKEWIZE SERVICES UK LIMITED", "08401611", "14/02/2013",
                    "20/08/2021", "BRIGHTSTAR 20:20 UK LIMITED"])
        zpath = tmp_path / "b.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("BasicCompanyData.csv", buf.getvalue())
        captured = {}
        with patch.object(m._UpdateBatch, "update",
                          lambda self, nid, props: captured.update(props)), \
             patch("app.scraper.basic_company_data._flush_script"):
            import_basic_company_data(str(zpath), 97)
        assert captured["aliases"] == ["BRIGHTSTAR 20:20 UK LIMITED"]
        assert captured["former_names"] == ["BRIGHTSTAR 20:20 UK LIMITED|2021-08-20"]
        assert "BRIGHTSTAR 20:20 UK LIMITED" in captured["search_text"]

    def test_prev_names_dedupes_and_drops_current(self):
        row = {
            "PreviousName_1.CompanyName": "OLD NAME LTD",
            "PreviousName_2.CompanyName": "old name ltd",   # case dupe
            "PreviousName_3.CompanyName": "CURRENT LTD",     # == current, dropped
            "PreviousName_4.CompanyName": "OLDER NAME LTD",
        }
        assert _prev_names(row, "Current Ltd") == ["OLD NAME LTD", "OLDER NAME LTD"]
        assert _prev_names({}, "X") == []


class TestSicCodes:
    """The register's SIC codes ride on the row into `uk_sic_codes`, as
    written, and the import ends by turning them into industry statements
    dated by the snapshot (app.industry)."""

    def _zip(self, tmp_path, *sic):
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["CompanyName", "CompanyNumber", "CompanyCategory", "IncorporationDate",
                    "SICCode.SicText_1", "SICCode.SicText_2", "SICCode.SicText_3", "SICCode.SicText_4"])
        w.writerow(["WIENERBERGER LTD", "00000002", "Private Limited Company", "01/01/2000", *sic])
        zpath = tmp_path / "basic.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("BasicCompanyDataAsOneFile-2026-07-01.csv", buf.getvalue())
        return str(zpath)

    def test_the_codes_are_kept_as_written_and_in_order(self, tmp_path):
        from app.scraper.basic_company_data import _sic_codes
        assert _sic_codes({"SICCode.SicText_1": "23320 - Manufacture of bricks, tiles and construction products, in baked clay",
                           "SICCode.SicText_2": "46730 - Wholesale of wood, construction materials and sanitary equipment",
                           "SICCode.SicText_3": "", "SICCode.SicText_4": "None Supplied"}) == [
            "23320 - Manufacture of bricks, tiles and construction products, in baked clay",
            "46730 - Wholesale of wood, construction materials and sanitary equipment"]
        assert _sic_codes({}) == []

    def test_the_update_carries_them(self, tmp_path):
        captured = {}
        with patch("app.scraper.basic_company_data._flush_script",
                   side_effect=lambda script, params: captured.update(params) or []):
            import_basic_company_data(self._zip(tmp_path, "23320 - Manufacture of bricks", "", "", ""), 97)
        assert captured["uk_sic_codes__0"] == ["23320 - Manufacture of bricks"]

    def test_the_statements_follow_the_flush_scoped_and_dated(self, tmp_path):
        calls = []
        with patch("app.scraper.basic_company_data._flush_script", lambda *a, **k: []), \
             patch("app.scraper.basic_company_data.sync_uk_sic",
                   side_effect=lambda **k: calls.append(k) or 1):
            counts = import_basic_company_data(self._zip(tmp_path, "23320 - Manufacture of bricks", "", "", ""), 97,
                                               only_companies={"00000002"})
        assert calls == [{"entity_ids": ["gb-coh:00000002"], "snapshot_date": "2026-07-01"}]
        assert counts["industry"] == 1

    def test_a_full_run_syncs_every_uk_company(self, tmp_path):
        calls = []
        with patch("app.scraper.basic_company_data._flush_script", lambda *a, **k: []), \
             patch("app.scraper.basic_company_data.sync_uk_sic",
                   side_effect=lambda **k: calls.append(k) or 0):
            import_basic_company_data(self._zip(tmp_path, "23320 - Manufacture of bricks", "", "", ""), 97)
        assert calls[0]["entity_ids"] is None and calls[0]["snapshot_date"] == "2026-07-01"


class TestSurvivors:
    """A UK company held under another id (GLEIF's `lei:` node, which a `gb-coh:` twin
    was merged into or that never had one) carries its number in companies_house_id.
    Addressed by `gb-coh:` alone, its register row was a silent no-op — 207 of 238 UK
    companies on dev never got their name, address or codes (2026-10-24)."""

    _SURVIVORS = {"00000002": ["lei:2138007AJRLHRVQZLD07"]}

    def test_the_row_is_written_to_the_number_id_and_to_every_survivor(self, tmp_path):
        from app.scraper import basic_company_data as m
        written = []
        with patch.object(m._UpdateBatch, "update",
                          lambda self, nid, props: written.append((nid, props["name"]))), \
             patch("app.scraper.basic_company_data._flush_script"), \
             patch("app.scraper.basic_company_data._survivors_by_number", lambda: self._SURVIVORS):
            counts = import_basic_company_data(
                _multi_row_zip(tmp_path, ["00000001", "00000002", "00000003"]), 97)
        assert written == [("gb-coh:00000001", "CO 00000001 LTD"),
                           ("gb-coh:00000002", "CO 00000002 LTD"),
                           ("lei:2138007AJRLHRVQZLD07", "CO 00000002 LTD"),
                           ("gb-coh:00000003", "CO 00000003 LTD")]
        assert counts["companies"] == 3 and counts["survivors"] == 1

    def test_the_scoped_passes_follow_the_survivor(self, tmp_path):
        from app.scraper import basic_company_data as m
        bounds, industry = [], []
        with patch.object(m._UpdateBatch, "update", lambda self, nid, props: None), \
             patch("app.scraper.basic_company_data._flush_script"), \
             patch("app.scraper.basic_company_data._survivors_by_number", lambda: self._SURVIVORS), \
             patch("app.scraper.basic_company_data.mark_first_year_lower_bounds",
                   lambda company_ids=None, **k: bounds.append(company_ids) or {"edges": 0}), \
             patch("app.scraper.basic_company_data.sync_uk_sic",
                   side_effect=lambda **k: industry.append(k["entity_ids"]) or 0):
            import_basic_company_data(_multi_row_zip(tmp_path, ["00000001", "00000002"]), 97,
                                      only_companies={"00000002"})
        assert bounds == [["gb-coh:00000002", "lei:2138007AJRLHRVQZLD07"]]
        assert industry == [["gb-coh:00000002", "lei:2138007AJRLHRVQZLD07"]]

    def test_a_full_run_walks_the_survivors_after_the_number_keyed_companies(self, tmp_path):
        """mark_first_year_lower_bounds' full walk is by the gb-coh: prefix, so the
        survivors need a pass of their own; the counts add up. sync_uk_sic's full
        run reads every entity carrying codes, so one call."""
        from app.scraper import basic_company_data as m
        bounds, industry = [], []
        with patch.object(m._UpdateBatch, "update", lambda self, nid, props: None), \
             patch("app.scraper.basic_company_data._flush_script"), \
             patch("app.scraper.basic_company_data._survivors_by_number",
                   lambda: {"00000002": ["lei:B", "lei:A"], "00000009": ["lei:A"]}), \
             patch("app.scraper.basic_company_data.mark_first_year_lower_bounds",
                   lambda company_ids=None, **k: bounds.append(company_ids) or {"edges": 2, "claims": 1}), \
             patch("app.scraper.basic_company_data.sync_uk_sic",
                   side_effect=lambda **k: industry.append(k["entity_ids"]) or 0):
            counts = import_basic_company_data(_multi_row_zip(tmp_path, ["00000002"]), 97)
        assert bounds == [None, ["lei:A", "lei:B"]]
        assert counts["first_year_bounds"]["edges"] == 4 and counts["first_year_bounds"]["claims"] == 2
        assert industry == [None]



class TestSurvivorLookup:
    """The index walk itself, against a fake run_sql (the module-level fixture
    patches the lookup away for the import tests; this class wants the real one)."""

    @pytest.fixture(autouse=True)
    def _no_first_year_pass(self):
        yield

    def test_the_lookup_pages_the_index_and_keeps_a_shared_boundary(self):
        """Keyset pages over the NOTUNIQUE companies_house_id index; the page's last
        value is re-read in full so a number held by two nodes at the boundary loses
        neither; the node keyed gb-coh:{number} itself is not a survivor."""
        from app.scraper.basic_company_data import _survivors_by_number
        pages = {
            "": [{"id": "gb-coh:00000001", "n": "00000001"},
                 {"id": "lei:X", "n": "00000002"}],
            "00000002": [{"id": "lei:Z", "n": "00000003"}],
            "00000003": [],
        }
        boundary = {
            "00000002": [{"id": "lei:X", "n": "00000002"}, {"id": "lei:Y", "n": "00000002"}],
            "00000003": [{"id": "lei:Z", "n": "00000003"}, {"id": "gb-coh:00000003", "n": "00000003"}],
        }
        queries = []

        def fake_run_sql(sql, params=None):
            queries.append(sql)
            if "ORDER BY" in sql:
                assert "companies_house_id > :lo AND companies_house_id < :hi" in sql
                return pages[params["lo"]]
            return boundary[params["n"]]

        with patch("app.db.arcadedb.run_sql", fake_run_sql):
            assert _survivors_by_number(page=2) == {"00000002": ["lei:X", "lei:Y"],
                                                     "00000003": ["lei:Z"]}
        assert sum("ORDER BY" in q for q in queries) == 3


def test_the_company_data_keeps_a_name_a_more_credible_source_gave(monkeypatch):
    # findings item 165, the sibling writer: EDGAR (98) named Unilever PLC; the
    # register's company data (97) wrote its own spelling back on every import
    from unittest.mock import patch
    from app.scraper import basic_company_data, bulk_import
    held = {"gb-coh:00041424": {"name": "UNILEVER PLC", "cred": 98, "aliases": []}}
    monkeypatch.setattr(bulk_import, "_held_names", lambda ids, above: held)
    flushed = []
    with patch.object(basic_company_data, "_flush_script", side_effect=lambda script, params: flushed.append(params)):
        batch = basic_company_data._UpdateBatch()
        batch.update("gb-coh:00041424", {"name": "UNILEVER PUBLIC LIMITED COMPANY", "name_credibility": 97,
                                         "search_text": "UNILEVER PUBLIC LIMITED COMPANY LEVER BROTHERS",
                                         "aliases": ["LEVER BROTHERS"]})
        batch.update("gb-coh:00000002", {"name": "WIENERBERGER LTD", "name_credibility": 97})
        batch.flush()
    params = flushed[0]
    assert params["name__0"] == "UNILEVER PLC" and params["name_credibility__0"] == 98
    assert params["aliases__0"] == ["UNILEVER PUBLIC LIMITED COMPANY", "LEVER BROTHERS"]
    assert params["name__1"] == "WIENERBERGER LTD"
    assert batch.names_kept == 1
