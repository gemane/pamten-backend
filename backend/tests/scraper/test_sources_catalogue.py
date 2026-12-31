"""The public source catalogue: what the platform draws on, and how far to trust it.

`GET /scraper/sources` is unauthenticated — where the data comes from is the case
for the whole platform, not something to keep behind a login. These pin the
catalogue's contract with the UI, and that the metadata has exactly one home.
"""
from unittest.mock import patch

import pytest

from app.scraper.sources import KNOWN_SOURCES

EXPECTED = {"wikidata", "sec_edgar", "open_corporates", "bods_gleif", "bods_uk_psc", "ch_officers"}


class TestCatalogueMetadata:
    def test_every_source_is_fully_described(self):
        for name, meta in KNOWN_SOURCES.items():
            for field in ("kind", "label", "url", "credibility", "quality",
                          "description", "region", "coverage"):
                assert meta.get(field) not in (None, ""), f"{name} is missing {field}"

    def test_every_source_states_its_region_from_the_known_set(self):
        # The coverage page renders these as tags; free-form drift would
        # produce a tag zoo. "200+ jurisdictions" is OpenCorporates' honest
        # special case.
        allowed = {"Global", "US", "GB", "200+ jurisdictions"}
        for name, meta in KNOWN_SOURCES.items():
            assert meta["region"] in allowed, name

    def test_urls_are_absolute_links_to_the_source(self):
        for name, meta in KNOWN_SOURCES.items():
            assert meta["url"].startswith("https://"), name

    def test_credibility_is_a_usable_ranking_score(self):
        # These are the tie-breakers app/claims.py ranks conflicting claims by.
        for name, meta in KNOWN_SOURCES.items():
            assert 0 < meta["credibility"] <= 100, name

    def test_statutory_sources_outrank_community_ones(self):
        """The ordering is the point — a legally mandated filing must beat a
        community-edited knowledge base when the two disagree."""
        assert KNOWN_SOURCES["sec_edgar"]["credibility"] > KNOWN_SOURCES["wikidata"]["credibility"]
        assert KNOWN_SOURCES["bods_uk_psc"]["credibility"] > KNOWN_SOURCES["wikidata"]["credibility"]

    def test_quality_bands_are_from_a_known_set(self):
        assert {m["quality"] for m in KNOWN_SOURCES.values()} <= {
            "statutory", "official", "aggregated", "community"}

    def test_kinds_are_known(self):
        assert {m["kind"] for m in KNOWN_SOURCES.values()} <= {"instant", "bulk"}

    def test_the_sec_sentence_names_every_form_its_readers_read(self):
        """The sentence of September 2026 still named no acquisition, no proxy statement
        and no Form 5 in December, when all three were read (findings item 439). So the
        forms come from the readers' own lists: one more there needs its words here."""
        from app.scraper.proxy_statement import TABLE_FORMS
        from app.scraper.sec_acquisitions import FILING_TYPE
        from app.scraper.sec_insiders import INSIDER_FORMS
        from app.scraper.sec_writer import _SUBSIDIARY_STATEMENTS

        table = ("13D/G and proxy statements", "directors and executives (proxy statements")   # it names both
        words = {"DEF 14A": table, "DEFC14A": table, "10-K/A": table,   # the Part III of a 10-K/A stands in for a proxy
                 **dict.fromkeys(("3", "4", "5"), ("Forms 3, 4 and 5",)),
                 "EX-21": ("Exhibits 21",), "EX-8.1": ("and 8.1)",),
                 **dict.fromkeys(("10-K XBRL", "10-Q XBRL"), ("acquisitions",))}
        read = {*TABLE_FORMS, *FILING_TYPE.values(), *(f.removesuffix("/A") for f in INSIDER_FORMS),
                *(f for f in _SUBSIDIARY_STATEMENTS if f != "RR")}   # RR is GLEIF's record
        assert read == set(words), "a form without its words in the sentence, or words without a reader"
        sentence = KNOWN_SOURCES["sec_edgar"]["coverage"]
        for form, said in {**words, "13D/G": ("13D/G",), "13F": ("13F",), "Form D": ("Form D",)}.items():
            assert all(phrase in sentence for phrase in said), form


class TestRunnerReadsTheCatalogue:
    """The provenance stamped onto scraped data and the public catalogue must be
    the same values — they used to be separate constants that could drift."""

    def test_runner_constants_come_from_the_catalogue(self):
        from app.scraper import sources

        assert sources.WIKIDATA_CREDIBILITY == KNOWN_SOURCES["wikidata"]["credibility"]
        assert sources.SEC_EDGAR_SOURCE_URL == KNOWN_SOURCES["sec_edgar"]["url"]
        assert sources.GLEIF_SOURCE_NAME == KNOWN_SOURCES["bods_gleif"]["label"]
        assert sources.BODS_UK_PSC_CREDIBILITY == KNOWN_SOURCES["bods_uk_psc"]["credibility"]


class TestListSources:
    def _rows(self):
        from app.scraper import sources, sources_router

        records = [{"name": n, "enabled": True, "description": m["description"],
                    "kind": m["kind"], "data_mode": None}   # pre-field rows read as full
                   for n, m in KNOWN_SOURCES.items()]
        session = type("S", (), {"run": lambda self, *a, **k: records})()
        ctx = type("C", (), {"__enter__": lambda s: session, "__exit__": lambda *a: False})()
        with patch.object(sources, "_ensure_sources"), \
             patch.object(sources.db, "get_session", return_value=ctx):
            return sources_router.list_sources()

    def test_serves_the_catalogue_fields(self):
        row = next(r for r in self._rows() if r["name"] == "sec_edgar")
        assert row["label"] == "SEC EDGAR"
        assert row["url"] == "https://www.sec.gov/edgar"
        assert row["credibility"] == 98
        assert row["quality"] == "statutory"
        assert row["region"] == "US"
        assert row["data_mode"] == "full", "a null mode reads as full — opt-in restriction"
        assert "13F" in row["coverage"]

    def test_lists_every_source_including_the_bulk_ones(self):
        # Both bulk sources are toggled off, yet their data is loaded and in use —
        # the catalogue describes what the platform draws on, not what is running.
        assert {r["name"] for r in self._rows()} == EXPECTED

    @pytest.mark.parametrize("field", ["name", "enabled", "kind", "label", "url",
                                       "credibility", "quality", "description",
                                       "region", "coverage", "data_mode"])
    def test_every_row_carries_every_field_the_ui_reads(self, field):
        for row in self._rows():
            assert field in row
