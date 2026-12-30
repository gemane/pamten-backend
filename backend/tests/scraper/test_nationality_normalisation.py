"""Nationality normalisation to ISO-2.

Two sources write Person.nationality in two shapes: Wikidata gives an ISO-2 code
(P297), Companies House PSC gives a demonym typed by the filer. The field held
`GB` and `British` side by side — the same nationality, grouping as two.

The rule that matters most here is what happens to a value we do NOT recognise.
PSC nationality is free text with a long tail, and a value we cannot map is still
what the register said. It is kept verbatim, never blanked and never guessed.
"""
import pytest

from app.scraper.companies_house_psc import psc_record
from app.scraper.countries import _ISO2_COUNTRY, _REGISTER_DEMONYMS, nationalities, nationality_to_iso2, place_key


class TestRecognisedValues:
    @pytest.mark.parametrize("raw,code", [
        ("British", "GB"), ("english", "GB"), ("Scottish", "GB"), ("Welsh", "GB"),
        ("Northern Irish", "GB"),          # UK, not Ireland
        ("Irish", "IE"),                   # the one it is easiest to get wrong
        ("German", "DE"), ("Austrian", "AT"), ("American", "US"), ("Indian", "IN"),
        ("Singaporean", "SG"), ("Turkish", "TR"), ("Cuban", "CU"), ("French", "FR"),
    ])
    def test_demonyms_map_to_codes(self, raw, code):
        assert nationality_to_iso2(raw) == code

    @pytest.mark.parametrize("raw", ["British", "BRITISH", "  british  ", "British."])
    def test_case_whitespace_and_a_trailing_dot_do_not_matter(self, raw):
        assert nationality_to_iso2(raw) == "GB"

    @pytest.mark.parametrize("raw,code", [
        ("U.K.", "GB"), ("U.K", "GB"), ("U. K.", "GB"), ("British,", "GB"), ("Saudi Arabian,", "SA"), ("U.S.A.", "US")])
    def test_the_dots_of_an_abbreviation_and_a_closing_comma_do_not_matter(self, raw, code):
        # "u.k." stood in the table and was never found: its last dot was taken
        # off first. "British," is 608 of 2.8 million UK entries (findings item 410)
        assert nationality_to_iso2(raw) == code

    def test_a_country_name_is_accepted_too(self):
        # PSC filers do type "Ireland" where the form wants "Irish".
        assert nationality_to_iso2("Ireland") == "IE"
        assert nationality_to_iso2("United States of America") == "US"

    def test_existing_codes_pass_through(self):
        """Idempotence: the Wikidata half of the data must not be disturbed."""
        assert nationality_to_iso2("DE") == "DE"
        assert nationality_to_iso2("us") == "US"      # canonicalised to upper


class TestUnrecognisedValues:
    """A gap is data we could not classify, not data to throw away."""

    @pytest.mark.parametrize("raw", ["Klingon", "Dual British/Irish", "Prefer not to say", "XX"])
    def test_unknown_values_return_none_from_the_mapper(self, raw):
        assert nationality_to_iso2(raw) is None

    @pytest.mark.parametrize("raw", ["Klingon", "Dual British/Irish", "Prefer not to say"])
    def test_and_the_importer_keeps_them_verbatim(self, raw):
        assert nationalities(raw) == [raw]

    def test_empty_stays_empty(self):
        assert nationality_to_iso2("") is None
        assert nationality_to_iso2(None) is None
        assert nationalities(None) == nationalities(" , ") == []

    def test_a_two_letter_non_country_is_not_invented_into_a_code(self):
        # "XX" is not ISO-3166; guessing would be worse than leaving it.
        assert nationalities("XX") == ["XX"]


class TestTheRegistersOwnWords:
    """Companies House offers its filers a list of nationalities, and one person
    may state several."""

    @pytest.mark.parametrize("stated, stored", [
        ("Afghan", ["AF"]), ("Hong Konger", ["HK"]), ("St Lucian", ["LC"]), ("Sierra Leonean", ["SL"]), ("Kosovan", ["XK"]),
        ("Congolese (Drc)", ["CD"]), ("Congolese (Congo)", ["CG"]), ("Dominican", ["DM"]),
        ("Citizen Of The Dominican Republic", ["DO"]), ("Citizen Of Bosnia And Herzegovina", ["BA"]), ("Citizen Of Usa", ["US"]),
        ("Liechtenstein Citizen", ["LI"]), ("Vatican Citizen", ["VA"]), ("Uk National", ["GB"]), ("Us Citizen", ["US"]),
        ("British,Irish", ["GB", "IE"]), ("English, Afghan,British", ["GB", "AF"]), ("Hong Konger,", ["HK"]),
        ("Korea, Republic Of", ["KR"]),
        ("Congolese", ["Congolese"]),                       # either of two countries: the word stays
        ("Stateless", ["Stateless"]), ("Company Director", ["Company Director"]),
    ])
    def test_each_is_stored_as_a_code(self, stated, stored):
        assert nationalities(stated) == stored

    def test_they_are_read_for_a_person_and_not_for_a_place(self):
        """An American company's list of subsidiaries is read with `nationality_to_iso2`."""
        assert nationality_to_iso2("Dominican") is None

    def test_the_table_is_reachable_and_names_countries_the_page_knows(self):
        for word, code in _REGISTER_DEMONYMS.items():
            assert place_key(word) == word and nationality_to_iso2(word) is None and (code in _ISO2_COUNTRY or code == "XK")


class TestTheImporter:
    @staticmethod
    def _person(nationality) -> dict:
        data = {"kind": "individual-person-with-significant-control", "name": "Ms Jane Example", "nationality": nationality,
                "name_elements": {"forename": "Jane", "surname": "Example"}, "notified_on": "2020-01-01",
                "links": {"self": "/company/00000001/persons-with-significant-control/individual/abc"},
                "natures_of_control": ["ownership-of-shares-75-to-100-percent"]}
        return psc_record({"company_number": "00000001", "data": data}, "ch-psc", 97).owner_props

    @pytest.mark.parametrize("stated, stored", [("British", ["GB"]), ("  Irish ", ["IE"]), ("British,American", ["GB", "US"])])
    def test_what_a_person_states_arrives_as_codes(self, stated, stored):
        """New imports should not need the maintenance pass at all."""
        assert self._person(stated)["nationalities"] == stored

    @pytest.mark.parametrize("stated", [None, "", " "])
    def test_who_states_none_has_no_such_field(self, stated):
        assert "nationalities" not in self._person(stated)
