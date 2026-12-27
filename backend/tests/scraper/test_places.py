"""The country of a place, however a filing spells it (findings item 410).

A subsidiary whose place the reader does not know is looked up by its name
alone: Infosys' "Infy Consulting Company Ltd", "U.K.", met a Dutch company of
the same name key. Of 7,044 rows in 78 lists 40 named a place the reader did
not know, 29 of them in an ordinary spelling."""
from pathlib import Path

import pytest

from app.scraper.countries import _ISO2_COUNTRY, nationality_to_iso2, place_key
from app.scraper.gleif_reference import _US_STATE_NAMES
from app.scraper.sec_ex21 import jurisdiction_country, jurisdiction_subdivision
from app.scraper import countries, sec_ex21

FX = Path(__file__).parent / "fixtures"


class TestSpellings:
    @pytest.mark.parametrize("place,code", [
        # the 29 rows, as filed
        ("U.K.", "GB"),                          # Infosys, Dick's (Foot Locker U.K. Limited)
        ("U.A.E", "AE"), ("U.A.E.", "AE"),       # Infosys, Franklin Templeton
        ("Victoria", "AU"),                      # Verra Mobility: Redflex Holdings Pty Ltd
        ("Saipan, NMI", "MP"), ("Saipan NMI", "MP"), ("Garapan, Saipan MP", "MP"),     # LVMH
        ("Hamilton, Bermuda,", "BM"),            # LVMH: DFS Group Limited
        ("Cayman Islands, BWI", "KY"),           # Embraer
        ("St. Lucia", "LC"), ("U.S. Virgin Islands", "VI"), ("Macedonia", "MK"),       # Century, DaVita, Cogent
        # the same spellings of other places
        ("P.R.C.", "CN"), ("P. R. China", "CN"), ("Shanghai, P.R. China", "CN"), ("B.V.I.", "VG"),
        ("Tortola, British Virgin Islands", "VG"), ("St. Kitts & Nevis", "KN"), ("St. Maarten", "SX"),
        ("St. Vincent and the Grenadines", "VC"), ("Trinidad & Tobago", "TT"), ("Turks & Caicos Islands", "TC"),
        ("Slovak Republic", "SK"), ("Czech Rep.", "CZ"), ("Côte d’Ivoire", "CI"), ("Cote d'Ivoire", "CI"),
        ("México", "MX"), ("Bermuda;", "BM"), ("Queensland", "AU"), ("Yukon Territory", "CA"),
        ("Newfoundland", "CA"),
    ])
    def test_the_country_of_a_place_as_filers_write_it(self, place, code):
        assert jurisdiction_country(place) == code

    def test_every_place_on_edgars_own_list(self):
        """The names EDGAR gives a filer's state or country (its page "State and
        Country Codes", 2026-12-27)."""
        named_otherwise = {
            "BRUNEI DARUSSALAM": "BN", "CANADA (Federal Level)": "CA", "CAPE VERDE": "CV",
            "CONGO, THE DEMOCRATIC REPUBLIC OF THE": "CD", "FALKLAND ISLANDS (MALVINAS)": "FK",
            "HOLY SEE (VATICAN CITY STATE)": "VA", "IRAN, ISLAMIC REPUBLIC OF": "IR", "KAZAKSTAN": "KZ",
            "KOREA, DEMOCRATIC PEOPLE'S REPUBLIC OF": "KP", "KOREA, REPUBLIC OF": "KR",
            "LAO PEOPLE'S DEMOCRATIC REPUBLIC": "LA", "LIBYAN ARAB JAMAHIRIYA": "LY", "MACAU": "MO",
            "MACEDONIA, THE FORMER YUGOSLAV REPUBLIC OF": "MK", "MICRONESIA, FEDERATED STATES OF": "FM",
            "MOLDOVA, REPUBLIC OF": "MD", "PALESTINIAN TERRITORY, OCCUPIED": "PS", "RUSSIAN FEDERATION": "RU",
            "SWAZILAND": "SZ", "SYRIAN ARAB REPUBLIC": "SY", "TANZANIA, UNITED REPUBLIC OF": "TZ", "VIET NAM": "VN",
            "NETHERLANDS ANTILLES": None,        # three countries since 2010: the text stays, no code is guessed
            "UNKNOWN": None}
        code_of = {place_key(name): code for code, name in _ISO2_COUNTRY.items()}
        names = (FX / "edgar_places.txt").read_text().splitlines()
        assert len(names) > 300
        wrong = {}
        for name in names:
            want = (named_otherwise[name] if name in named_otherwise else "CA" if name.endswith(", CANADA")
                    else "US" if place_key(name) in _US_STATE_NAMES else code_of[place_key(name)])
            if jurisdiction_country(name) != want:
                wrong[name] = (jurisdiction_country(name), want)
        assert wrong == {}

    def test_a_legal_form_is_no_abbreviated_place(self):
        # without its dots "N.V." is Nevada's code, "S.A." Saudi Arabia's
        for form in ("N.V.", "B.V.", "S.A.", "A.G.", "P.A.", "S.C.", "C.A.", "L.P.", "S.E.", "N.A.", "Ltd.", "Inc."):
            assert jurisdiction_country(form) is None, form

    def test_a_city_a_region_and_a_misspelling_are_not_guessed(self):
        for text in ("Indianapolis", "West Indies", "Channel Islands", "Isreal", "Federal", "Unincorporated Association"):
            assert jurisdiction_country(text) is None, text

    def test_a_country_s_name_in_its_own_language_is_no_place(self):
        # "Acme Italia" would be read as a company "Acme" in Italy
        for name in ("Italia", "Deutschland", "España", "Brasil", "Nederland"):
            assert jurisdiction_country(name) is None, name


class TestAPlaceNamedWithAState:
    """Hong Kong and Jersey have a country code of their own; "Hong Kong, China"
    must not make the company a mainland one, nor "Jersey, U.K." a British one."""

    @pytest.mark.parametrize("place,code", [
        ("Hong Kong, China", "HK"), ("Kowloon, Hong Kong, China", "HK"), ("China (Hong Kong)", "HK"),
        ("Hong Kong - China", "HK"), ("Hong Kong, S.A.R.", "HK"), ("Macau, China", "MO"),
        ("Taiwan, Republic of China", "TW"), ("Taipei, Taiwan, R.O.C.", "TW"), ("Republic of China (Taiwan)", "TW"),
        ("Jersey, U.K.", "JE"), ("St. Helier, Jersey, United Kingdom", "JE"), ("Jersey, C.I.", "JE"),
        ("Guernsey, Channel Islands", "GG"), ("Isle of Man, UK", "IM"), ("United Kingdom (Gibraltar)", "GI"),
        ("Puerto Rico, U.S.A.", "PR"), ("San Juan, Puerto Rico, USA", "PR"), ("USA (Puerto Rico)", "PR"),
        ("Virgin Islands, U.S.", "VI"), ("Virgin Islands (U.S.)", "VI"), ("Tumon, Guam, U.S.A.", "GU"),
        ("Curaçao, Netherlands Antilles", "CW"), ("Willemstad, Curaçao, Netherlands", "CW"),
        ("Fort-de-France, Martinique, France", "MQ"),
        ("Tórshavn, Faroe Islands, Denmark", "FO"), ("Nevis, West Indies", "KN"),
    ])
    def test_the_place_wins(self, place, code):
        assert jurisdiction_country(place) == code

    @pytest.mark.parametrize("place,code", [
        ("Shanghai, China", "CN"), ("London, U.K.", "GB"), ("England and Wales, U.K.", "GB"), ("Georgia, U.S.A.", "US"),
        ("USA (Georgia)", "US"), ("Hawaii U.S.A.", "US"), ("Paris, France", "FR"), ("Canada (Ontario)", "CA"),
        ("Amsterdam, Netherlands", "NL"), ("São Paulo – Brazil", "BR"), ("Luxembourg – G. Ducado", "LU"),
        # a country beside a state it is no part of: the last word stands
        ("Ireland, U.K.", "GB"),
    ])
    def test_else_the_state(self, place, code):
        assert jurisdiction_country(place) == code


def test_what_the_reader_of_states_knows_has_a_country():
    """"Abu Dhabi" was AE-AZ without the country AE."""
    known = [*_US_STATE_NAMES, *sec_ex21._CA_PROVINCE_CODES, *sec_ex21._GB_NATION_CODES, *sec_ex21._OTHER_SUBDIVISION_CODES]
    assert len(known) > 70
    for name in known:
        assert jurisdiction_country(name) == jurisdiction_subdivision(name).split("-")[0], name


def test_every_entry_of_the_tables_can_be_found():
    """"u.k." stood in the table for nothing: a place is looked up by its key."""
    asked_by_key = [countries._DEMONYM_ISO2, _US_STATE_NAMES, sec_ex21._CA_PROVINCE_CODES, sec_ex21._GB_NATION_CODES,
                    sec_ex21._AU_STATES, sec_ex21._OTHER_SUBDIVISION_CODES, sec_ex21._EXTRA_PLACES, sec_ex21._REGIONS]
    for table in asked_by_key:
        assert [e for e in table if place_key(e) not in table] == []


def test_georgia_is_the_state_in_a_list_and_the_country_elsewhere():
    assert (jurisdiction_country("Georgia"), nationality_to_iso2("Georgia")) == ("US", "GE")


@pytest.mark.parametrize("raw,key", [
    ("U.K.", "uk"), ("U.K", "uk"), ("u. k.", "uk"), ("U.A.E", "uae"), ("P.R. China", "pr china"), ("S. Korea", "s korea"),
    ("St. Lucia", "saint lucia"), ("St Lucia", "saint lucia"), ("Trinidad  & Tobago", "trinidad and tobago"),
    ("Côte d’Ivoire", "cote d'ivoire"), ("Czech Rep.", "czech rep"), ("Virgin Islands (U.S.)", "virgin islands (us)"),
    ("Hamilton, Bermuda,", "hamilton, bermuda"), ("Stuttgart", "stuttgart"), ("", ""), (None, ""),
])
def test_one_key_for_the_spellings_of_a_place(raw, key):
    assert place_key(raw) == key
