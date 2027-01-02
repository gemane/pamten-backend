"""
Tests for mapper.py — pure functions, no mocks needed.
"""
import time

import pytest

from app.scraper.mapper import (
    legal_name_key, normalize_entity_name, is_person_name, is_nominee_name, has_entity_suffix, derive_ownership_type,
    form_is_a_surname, strip_dangling_conjunction, strip_edgar_tag, strip_partnership_form, strip_trailing_forms,
)


class TestDeriveOwnershipType:
    """Ownership type is classified from the stake %; with no % it's 'unknown'
    (neither minority nor majority) — except a genuine SEC 13D/13G form signal."""

    def test_classifies_by_stake_percent(self):
        assert derive_ownership_type(99) == "full"
        assert derive_ownership_type(60) == "majority"
        assert derive_ownership_type(25) == "controlling"
        assert derive_ownership_type(6.2) == "minority"    # BlackRock in Alphabet
        assert derive_ownership_type(1.03) == "minority"   # a ~1% founder holding

    def test_no_stake_no_signal_is_unknown_not_majority(self):
        # The Alphabet bug: a Wikidata "owner"/founder edge with no % used to default
        # to 'majority'. With no disclosed stake and no form, it's 'unknown'.
        assert derive_ownership_type(None) == "unknown"
        assert derive_ownership_type(None, form_type=None) == "unknown"

    def test_sec_form_type_still_signals_when_no_stake(self):
        assert derive_ownership_type(None, "SC 13D") == "controlling"
        assert derive_ownership_type(None, "SC 13G") == "minority"

    def test_every_derived_value_is_in_the_stored_vocabulary(self):
        """The derivation and the enum used to disagree: `unknown` — the most
        common value the importers write — was missing from OwnershipType, so
        the manual create endpoint rejected what the scrapers produce. This
        pins them together."""
        from app.models.relationship import OwnershipType

        allowed = {t.value for t in OwnershipType}
        derived = {
            derive_ownership_type(pct) for pct in (100, 99, 60, 50, 25, 20, 1, 0, None)
        } | {derive_ownership_type(None, f) for f in ("SC 13D", "SC 13G", "10-K", None)}
        assert derived <= allowed, f"derived values outside the vocabulary: {derived - allowed}"


class TestNormalizeEntityName:
    """normalize_entity_name strips legal suffixes and lowercases for deduplication."""

    def test_strips_inc(self):
        assert normalize_entity_name("BlackRock, Inc.") == "blackrock"

    def test_strips_corp(self):
        assert normalize_entity_name("MICROSOFT CORP") == "microsoft"

    def test_strips_corporation(self):
        assert normalize_entity_name("Tesla Corporation") == "tesla"

    def test_strips_llc(self):
        assert normalize_entity_name("FMR LLC") == "fmr"

    def test_strips_ltd(self):
        assert normalize_entity_name("Baillie Gifford & Co Ltd") == "baillie gifford"

    # "& Co" is one legal form: stripping "co" alone left "jpmorgan chase &",
    # which "JPMorgan Chase" never matched (23 dev nodes, 2026-10-29)
    def test_and_co_goes_as_a_whole(self):
        for name in ("JPMorgan Chase & Co.", "JPMORGAN CHASE & CO", "JPMorgan Chase and Company",
                     "JPMorgan Chase"):
            assert normalize_entity_name(name) == "jpmorgan chase"

    def test_an_ampersand_inside_a_name_stays(self):
        assert normalize_entity_name("Procter & Gamble Co") == "procter & gamble"
        assert normalize_entity_name("Johnson & Johnson") == "johnson & johnson"
        assert normalize_entity_name("Marks and Spencer Group plc") == "marks and spencer group"
        assert normalize_entity_name("AT&T Inc.") == "at&t"

    def test_already_normalized(self):
        assert normalize_entity_name("blackrock") == "blackrock"

    def test_collapses_whitespace(self):
        assert normalize_entity_name("Vanguard  Group  Inc") == "vanguard group"

    def test_removes_commas_and_periods(self):
        assert normalize_entity_name("Apple, Inc.") == "apple"

    # GLEIF writes "S A B", EDGAR "S.A.B.": dev held Grupo Televisa twice (2026-10-25)
    def test_spaced_abbreviations_key_like_dotted_ones(self):
        assert normalize_entity_name("GRUPO TELEVISA S A B") == normalize_entity_name("Grupo Televisa, S.A.B.") == "grupo televisa sab"
        assert normalize_entity_name("J P Morgan") == normalize_entity_name("J.P. Morgan") == "jp morgan"
        assert normalize_entity_name("GRUPO BIMBO S A B DE C V") == "grupo bimbo sab de cv"
        # the joined letters then meet the suffix strip like their dotted twin
        assert normalize_entity_name("CERVECERIA CHILE S A") == normalize_entity_name("Cerveceria Chile S.A.") == "cerveceria chile"

    def test_a_comma_parts_a_name_from_its_legal_form(self):
        # the roman numeral is the name's, the S. the legal form's — found on dev
        assert normalize_entity_name("BlackRock Mexico Infraestructura I, S. de R.L. de C.V.") == \
            "blackrock mexico infraestructura i s de rl de cv"
        assert normalize_entity_name("Fondo II, S.A.") == "fondo ii"

    def test_a_lone_letter_is_not_an_abbreviation(self):
        assert normalize_entity_name("Toys R Us") == "toys r us"
        assert normalize_entity_name("H & M Hennes") == "h & m hennes"
        assert normalize_entity_name("A Company") == "a"             # the suffix strip, as before

    def test_same_company_different_legal_forms(self):
        # The cross-source deduplication promise: all three normalize to the same string
        assert normalize_entity_name("BlackRock, Inc.") \
            == normalize_entity_name("BLACKROCK INC") \
            == normalize_entity_name("BlackRock")

    def test_empty_string(self):
        assert normalize_entity_name("") == ""


    @pytest.mark.parametrize("name,key", [
        # findings item 5 (2026-10-30): a form word only goes at the END
        ("NV ENERGY, INC.", "nv energy"),               # Nevada, keyed "energy" and matched Energy Fuels
        ("SA Recycling LLC", "sa recycling"),
        ("AG Mortgage Investment Trust", "ag mortgage investment trust"),
        ("Innovex Co-Invest Fund II, L.P.", "innovex co-invest fund ii"),
        ("Bimbo SA de CV", "bimbo sa de cv"),
        ("News Corp UK & Ireland Limited", "news corp uk & ireland"),
        ("AB Volvo", "ab volvo"),                       # a leading form stays, by decision
        ("PT Unilever Indonesia Tbk", "pt unilever indonesia tbk"),
        # every form at the end goes, however many
        ("Toyota Motor Co., Ltd.", "toyota motor"),
        ("Anheuser-Busch InBev SA/NV", "anheuser-busch inbev"),
        ("Siemens Beteiligungen GmbH & Co. KG", "siemens beteiligungen"),
        ("Frontier Capital Management Co.,Llc", "frontier capital management"),
        ("Frontier Capital Management Co Llc", "frontier capital management"),
        # never down to nothing
        ("Company", "company"),
    ])
    def test_a_legal_form_goes_only_at_the_end(self, name, key):
        assert normalize_entity_name(name) == key

    def test_namesakes_with_a_form_inside_stay_apart(self):
        # dev 2026-10-30: one key until the form inside the name stopped going
        assert normalize_entity_name("Chubb Company Services Limited") != normalize_entity_name("Chubb Services Limited")
        assert normalize_entity_name("LLC Chubb Insurance Company") != normalize_entity_name("Chubb Insurance Company Limited")


class TestHasEntitySuffix:
    """A definite company signal, used to veto a wrong person classification."""

    def test_corporate_suffixes(self):
        assert has_entity_suffix("Berkshire Hathaway Inc") is True
        assert has_entity_suffix("State Street Corp") is True
        assert has_entity_suffix("Bridgewater Associates LP") is True
        assert has_entity_suffix("Bevco Lux S.A.R.L.") is True

    def test_portuguese_spanish_and_french_company_forms(self):
        # Cia. Bozano — Embraer's holding-company shareholder — was minted as a
        # Person because none of these markers were known.
        assert has_entity_suffix("Cia. Bozano") is True
        assert has_entity_suffix("Companhia Siderúrgica Nacional") is True
        assert has_entity_suffix("Compañía de Minas Buenaventura") is True
        assert has_entity_suffix("Compagnie de Saint-Gobain") is True
        assert has_entity_suffix("Bozano Participações Ltda") is True
        assert has_entity_suffix("Petróleo Brasileiro S/A") is True
        assert has_entity_suffix("Société Générale") is True
        assert is_person_name("Cia. Bozano") is False

    def test_a_name_merely_containing_the_letters_is_untouched(self):
        assert has_entity_suffix("Lucia Garcia") is False
        assert is_person_name("Lucia Garcia") is True

    def test_de_sa_is_a_surname(self):
        # findings item 381: a director of Cogent stood there as a company, "Sa" being Société Anonyme
        for name in ("de Sa Paul", "Paul de Sa", "PAUL DE SA", "DE SA PAUL"):
            assert has_entity_suffix(name) is False
        for name in ("Nestle SA", "Banco de Chile SA", "Grande SA", "SA JOHN A"):
            assert has_entity_suffix(name) is True

    @pytest.mark.parametrize("record, surname", [
        ("BANK JANE M", True), ("Trust John Jr", True), ("SA JOHN A", True), ("SE JANE", True), ("CORP JOHN G", True),
        ("SAS JANE M", True), ("BANK OF ALMA", True),                      # the shape alone does not tell the last
        ("BANK OF AMERICA CORP /DE/", False), ("SOFTBANK AMERICA INC", False), ("BANK", False), ("Bank ", False),
        ("AB VOLVO", False), ("SOCIETE GENERALE", False), ("Jane M Bank", False), ("DOE JANE M", False), (None, False)])
    def test_a_legal_form_in_a_surnames_place(self, record, surname):
        assert form_is_a_surname(record) is surname

    def test_a_natural_person_has_none(self):
        assert has_entity_suffix("Warren Buffett") is False
        assert has_entity_suffix("Timothy D Cook") is False
        assert has_entity_suffix(None) is False


class TestIsPersonName:
    """is_person_name heuristic: 2–4 capitalised words, no digits, no legal suffixes."""

    def test_person_two_words(self):
        assert is_person_name("Elon Musk") is True

    def test_person_three_words(self):
        assert is_person_name("Timothy D Cook") is True

    def test_entity_has_suffix(self):
        assert is_person_name("BlackRock Inc") is False

    def test_entity_has_fund_suffix(self):
        assert is_person_name("Vanguard Fund") is False

    def test_entity_all_caps(self):
        # VANGUARD GROUP INC — has suffix, so False
        assert is_person_name("VANGUARD GROUP INC") is False

    def test_single_word(self):
        assert is_person_name("Tesla") is False

    def test_five_words(self):
        assert is_person_name("Jean Claude Van Damme Actor") is False

    def test_name_with_digit(self):
        assert is_person_name("John Smith 2nd") is False

    def test_empty(self):
        assert is_person_name("") is False


class TestIsNomineeName:
    def test_nominee_vehicles(self):
        assert is_nominee_name("TALBOT NOMINEES LIMITED") is True
        assert is_nominee_name("UBS Nominees Pty Ltd") is True
        assert is_nominee_name("Coach Nominee Inc.") is True

    def test_custodian_and_cede(self):
        assert is_nominee_name("Stichting SF0 Custodian") is True
        assert is_nominee_name("Global Custody Services Ltd") is True
        assert is_nominee_name("Cede & Co") is True
        assert is_nominee_name("Cede and Co.") is True

    def test_ordinary_companies_are_not_nominees(self):
        assert is_nominee_name("BlackRock, Inc.") is False
        assert is_nominee_name("Apple Inc") is False
        assert is_nominee_name("State Street Corporation") is False   # the bank itself, not its nominee
        assert is_nominee_name("") is False
        assert is_nominee_name(None) is False
    def test_new_categories(self):
        from app.scraper.mapper import infer_entity_type
        assert infer_entity_type(["Q1802419"]) == "government"   # state government
        assert infer_entity_type(["Q327333"]) == "government"    # government agency
        assert infer_entity_type(["Q157031"]) == "foundation"
        assert infer_entity_type(["Q845477"]) == "fund"          # ETF
        assert infer_entity_type(["Q791974"]) == "fund"          # mutual fund
        assert infer_entity_type(["Q79913"]) == "nonprofit"      # NGO
        assert infer_entity_type(["Q48204"]) == "nonprofit"      # voluntary association

    def test_the_organs_of_a_state_are_government(self):
        """The State Council of the PRC — which holds CITIC Group — was typed
        `company`: Wikidata files it under cabinet / executive branch / state
        institution / legislature, and none of those were in the table, so it
        fell through to the default. The default is right for an unknown
        organisation, which is why a gap here reads as a plausible wrong answer
        rather than an obvious one."""
        from app.scraper.mapper import infer_entity_type
        assert infer_entity_type(["Q640506"]) == "government"     # cabinet
        assert infer_entity_type(["Q35798"]) == "government"      # executive branch
        assert infer_entity_type(["Q98676607"]) == "government"   # state level institution
        assert infer_entity_type(["Q11204"]) == "government"      # legislature
        assert infer_entity_type(["Q3624078"]) == "government"    # sovereign state
        # the real Q59261 claim list, in the order Wikidata returns it
        assert infer_entity_type(
            ["Q640506", "Q35798", "Q98676607", "Q11204"]) == "government"

    def test_a_state_investment_vehicle_is_still_a_fund(self):
        """Widening `government` must not swallow the funds: a sovereign wealth
        fund carries government P31s too, and `fund` is the more useful type in
        an ownership graph. The priority order is what protects this."""
        from app.scraper.mapper import infer_entity_type
        assert infer_entity_type(["Q1061648", "Q3624078"]) == "fund"
        assert infer_entity_type(["Q4201895", "Q35798"]) == "fund"

    def test_sovereign_wealth_fund_is_fund_not_government(self):
        # Regression: Q1061648 (sovereign wealth fund, e.g. Mubadala Investment
        # Company) was mis-mapped to government despite being an investment vehicle.
        from app.scraper.mapper import infer_entity_type
        assert infer_entity_type(["Q1061648"]) == "fund"

    def test_fund_wins_over_government_when_both_present(self):
        # Kuwait Investment Authority is P31 both government agency (Q327333) and
        # sovereign wealth fund (Q1061648) — the fund role should win.
        from app.scraper.mapper import infer_entity_type
        assert infer_entity_type(["Q327333", "Q1061648"]) == "fund"
        # a pure government body (no fund P31) stays government
        assert infer_entity_type(["Q327333"]) == "government"

    def test_existing_categories_unchanged(self):
        from app.scraper.mapper import infer_entity_type
        assert infer_entity_type(["Q4830453"]) == "company"
        assert infer_entity_type(["Q219577"]) == "holding"
        assert infer_entity_type(["Q431289"]) == "brand"
        assert infer_entity_type([]) == "company"
        assert infer_entity_type(["Q999999999"]) == "company"    # unknown → default

    def test_priority_specific_over_company(self):
        from app.scraper.mapper import infer_entity_type
        # an entity that is both a foundation and a generic company → foundation
        assert infer_entity_type(["Q783794", "Q157031"]) == "foundation"
        assert infer_entity_type(["Q4830453", "Q845477"]) == "fund"
        assert infer_entity_type(["Q783794", "Q1802419"]) == "government"


class TestNormalizeAddress:
    """`address_normalized`: the matching key every importer derives from the
    readable address, as GLEIF's `registered_address` was built since the start."""
    def test_lowercases_strips_punctuation_and_collapses_spaces(self):
        from app.scraper.mapper import normalize_address
        assert normalize_address("1 Example Street, London, EC1A 1BB, GB") == "1 example street london ec1a 1bb gb"
        assert normalize_address("C/O  Maples,  George Town") == "c o maples george town"

    def test_blank_is_none(self):
        from app.scraper.mapper import normalize_address
        assert normalize_address(None) is None and normalize_address("") is None
        assert normalize_address(" , ") is None


class TestLeadingThe:
    """The stored key drops a leading "The" (findings item 18): "the new york
    times" missed EDGAR's "NEW YORK TIMES CO". EDGAR's tag: `TestEdgarTag`."""

    @pytest.mark.parametrize("a, b, key", [
        ("The New York Times Company", "NEW YORK TIMES CO", "new york times"),
        ("The Coca-Cola Company", "Coca-Cola Co", "coca-cola"),
        ("The Trade Desk, Inc.", "Trade Desk Inc", "trade desk"),
    ])
    def test_one_key(self, a, b, key):
        assert normalize_entity_name(a) == normalize_entity_name(b) == key

    def test_a_name_that_is_only_the_keeps_it(self):
        assert normalize_entity_name("The Limited") == "the"

    def test_only_the_word_the(self):
        assert normalize_entity_name("Theravance Inc") == "theravance"


class TestApostrophes:
    """One rule for apostrophes in every company-name key (2026-10-30): EDGAR's
    "DOMINOS PIZZA INC" did not meet GLEIF's "Domino's Pizza, Inc.", and the
    Exhibit 21 run for Domino's lost its 19 subsidiaries."""

    def test_straight_curly_and_edgar_spellings_share_one_key(self):
        for group, key in ((["Domino's Pizza, Inc.", "Domino’s Pizza, Inc.", "DOMINOS PIZZA INC",
                             "Dominoʼs Pizza Inc", "Domino‘s Pizza Inc"], "dominos pizza"),
                           (["McDonald's Corporation", "McDonald’s Corp", "MCDONALDS CORP"], "mcdonalds")):
            assert {normalize_entity_name(n) for n in group} == {key}

    def test_no_key_keeps_an_apostrophe(self):
        for n in ("Moody's Corp", "Macy’s, Inc.", "Kohl's Corporation", "O'Reilly Automotive, Inc."):
            assert not set("'‘’ʼ") & set(normalize_entity_name(n))

    def test_names_without_one_are_unchanged(self):
        assert normalize_entity_name("Toys R Us, Inc.") == "toys r us"
        # known gap: EDGAR's "O REILLY AUTOMOTIVE INC" keeps a space where the apostrophe was
        assert normalize_entity_name("O'Reilly Automotive, Inc.") == "oreilly automotive"
        assert normalize_entity_name("O REILLY AUTOMOTIVE INC") == "o reilly automotive"


class TestEdgarTag:
    """EDGAR's tag after a conformed name, in every shape it takes — the
    filer names on dev, 2026-10-30. One rule for every company-name key."""

    @pytest.mark.parametrize("raw, name", [
        ("OCCIDENTAL PETROLEUM CORP /DE/", "OCCIDENTAL PETROLEUM CORP"),
        ("LENNAR CORP /NEW/", "LENNAR CORP"),
        ("Bamco Inc /Ny/", "Bamco Inc"),
        ("WELLS FARGO & CO/MN", "WELLS FARGO & CO"),                 # glued
        ("IDS FINANCIAL CORP/MN/", "IDS FINANCIAL CORP"),
        ("Southeastern Asset Management Inc/Tn/", "Southeastern Asset Management Inc"),
        ("ALLEN HOLDING INC /NY", "ALLEN HOLDING INC"),                # no closing slash
        ("Baupost Group Llc/Ma", "Baupost Group Llc"),
        ("Westar Energy Inc /Ks", "Westar Energy Inc"),
        ("CAPITAL VENTURES INTERNATIONAL /E9/", "CAPITAL VENTURES INTERNATIONAL"),   # a country code
        ("Amvescap Plc/London/", "Amvescap Plc"),                       # a city
        ("CHURCHILL CAPITAL CORP X/CAYMAN", "CHURCHILL CAPITAL CORP X"),  # a place without the closing slash
        ("Alight, Inc. / Delaware", "Alight, Inc."),
        ("CANADIAN PACIFIC RAILWAY LTD/CN", "CANADIAN PACIFIC RAILWAY LTD"),
        ("FAIRFAX FINANCIAL HOLDINGS LTD/ CAN", "FAIRFAX FINANCIAL HOLDINGS LTD"),
        ("APPLE COMPUTER INC/ FA", "APPLE COMPUTER INC"),
        ("Pension Benefit Guaranty Corp/132-129/", "Pension Benefit Guaranty Corp"),
        ("Macerich Co/The", "Macerich Co"),                             # the article moved
        ("Deutsche Bank Ag\\", "Deutsche Bank Ag"),                    # a backslash
        ("TOYOTA MOTOR CORP/", "TOYOTA MOTOR CORP"),
        ("ZIONS BANCORPORATION, NATIONAL ASSOCIATION /UT/", "ZIONS BANCORPORATION, NATIONAL ASSOCIATION"),
        ("SAMSUNG ELECTRONICS CO LTD /FI", "SAMSUNG ELECTRONICS CO LTD"),  # a foreign issuer (item 63)
        ("BAE SYSTEMS PLC /FI/", "BAE SYSTEMS PLC"),
        # part of the name: a legal form, a slash inside it, or no tag at all
        ("Anheuser-Busch InBev SA/NV", "Anheuser-Busch InBev SA/NV"),
        ("Newbelco SA/NV", "Newbelco SA/NV"),
        ("Novo Nordisk A/S", "Novo Nordisk A/S"),
        ("Itau Unibanco Holding S/A", "Itau Unibanco Holding S/A"),
        ("RiverNorth/DoubleLine Strategic Opp Fund", "RiverNorth/DoubleLine Strategic Opp Fund"),
        ("1/0 Mortgage Investment, Llc", "1/0 Mortgage Investment, Llc"),
        ("United American Securities Inc. (d/b/a UAS Asset Management)",
         "United American Securities Inc. (d/b/a UAS Asset Management)"),
        ("Partners Fund I/II", "Partners Fund I/II"),                  # not a tag word
        ("IAC/INTERACTIVECORP", "IAC/INTERACTIVECORP"),
        ("Apple Inc.", "Apple Inc."),
        ("", ""),
    ])
    def test_strip(self, raw, name):
        assert strip_edgar_tag(raw) == name

    @pytest.mark.parametrize("edgar, other", [
        ("WELLS FARGO & CO/MN", "Wells Fargo & Company"),
        ("ALLEN HOLDING INC /NY", "Allen Holding Inc."),
        ("Amvescap Plc/London/", "AMVESCAP PLC"),
        ("OCCIDENTAL PETROLEUM CORP /DE/", "Occidental Petroleum Corporation"),
        ("Anheuser-Busch InBev SA/NV", "Anheuser-Busch InBev"),
    ])
    def test_every_key_agrees(self, edgar, other):
        from app.scraper.graph_writer import _name_key
        from app.scraper.mapper import _form_key
        from app.scraper.sec_ex21 import _same_company
        assert normalize_entity_name(edgar) == normalize_entity_name(other)
        assert _name_key(edgar) == _name_key(other)
        assert _same_company(edgar, other)
        if "SA/NV" not in edgar:                    # _form_key keeps the legal form
            assert _form_key(edgar) == _form_key(other.replace("Company", "Co").replace("Corporation", "Corp"))

    def test_a_slashed_legal_form_leaves_no_slash_in_the_key(self):
        assert normalize_entity_name("Newbelco SA/NV") == "newbelco"
        assert normalize_entity_name("Novo Nordisk A/S") == "novo nordisk a/s"     # as before

    def test_the_exhibit_21_keys_drop_it_too(self):
        from app.scraper.sec_ex21 import _compact, _is_filer
        assert _compact("PURECYCLE TECHNOLOGIES LLC/DE") == _compact("PureCycle Technologies LLC")
        # a tagged row with another legal form is a subsidiary, not the filer
        assert not _is_filer("Foo Technologies LLC /DE/", "Foo Technologies, Inc.")
        assert _is_filer("FOO TECHNOLOGIES INC/DE", "Foo Technologies, Inc.")


class TestRowsOfSpaces:
    """The patterns for the end of a name take a row of spaces at once. Begun anew at each
    space, 50,000 of them took ten to twenty seconds; now it is a few milliseconds."""

    @pytest.mark.parametrize("end", ["!", "/ !", "(dba x", "& !", "kg !", "/de !"])
    @pytest.mark.parametrize("function", [
        strip_edgar_tag, strip_partnership_form, strip_dangling_conjunction, strip_trailing_forms,
        normalize_entity_name, legal_name_key])
    def test_a_long_one_takes_no_time(self, function, end):
        started = time.perf_counter()
        function("acme" + " " * 50_000 + end)
        assert time.perf_counter() - started < 1

    @pytest.mark.parametrize("function, name, left", [
        (strip_edgar_tag, "Acme Corp   /DE/  ", "Acme Corp"),
        (strip_edgar_tag, "Acme Corp  /  DE  /", "Acme Corp"),
        (strip_edgar_tag, "Acme Corp /DE/   /NEW/", "Acme Corp"),
        (strip_edgar_tag, "Acme / Corp", "Acme / Corp"),
        (strip_partnership_form, "Acme GmbH & Co.   KG  ", "Acme GmbH & Co."),
        (strip_dangling_conjunction, "acme  &   and  ", "acme"),
        (strip_dangling_conjunction, "acme  &  sons", "acme  &  sons"),
        (strip_trailing_forms, "acme sa  /  nv", "acme"),
        (legal_name_key, "Acme Company   (dba  Example)", "acmeco"),
    ])
    def test_a_short_one_is_dropped_as_before(self, function, name, left):
        assert function(name) == left


class TestDottedLettersAndGermanForms:
    """Findings items 12 and 13 (2026-10-30)."""

    @pytest.mark.parametrize("a, b, key", [
        ("Blackstone L.P.", "BLACKSTONE LP", "blackstone"),
        ("Siemens Beteiligungen GmbH & Co. KG", "SIEMENS BETEILIGUNGEN GMBH & CO KG", "siemens beteiligungen"),
        ("Henkel AG & Co. KGaA", "HENKEL AG & CO KGAA", "henkel"),
        ("Robert Bosch GmbH", "ROBERT BOSCH GMBH", "robert bosch"),
        ("Merck KGaA", "MERCK KGAA", "merck"),
    ])
    def test_one_key(self, a, b, key):
        assert normalize_entity_name(a) == normalize_entity_name(b) == key

    def test_no_key_ends_on_an_ampersand(self):
        for n in ("Siemens Beteiligungen GmbH & Co. KG", "Henkel AG & Co. KGaA", "Foo GmbH & Co. KG"):
            assert not normalize_entity_name(n).endswith("&")

    def test_kg_leading_a_name_is_a_word(self):
        assert normalize_entity_name("KG Mobility Corp") == "kg mobility"

    def test_join_dotted_letters(self):
        from app.scraper.mapper import join_dotted_letters
        assert join_dotted_letters("blackstone l.p.") == "blackstone lp"
        assert join_dotted_letters("blackstone l.p") == "blackstone lp"
        assert join_dotted_letters("toys r us") == "toys r us"
        assert join_dotted_letters("amazon.com inc") == "amazon.com inc"     # a word, not letters


# Findings item 104: a name written with its legal form is a whole legal name.
@pytest.mark.parametrize("name, form", [
    ("Citadel Securities Llc", "llc"),
    ("Citadel Securities GP LLC", "llc"),
    ("Tesla, Inc.", "inc"),
    ("Microsoft Corp", "corp"),
    ("Microsoft Corporation", "corp"),            # one spelling of a form
    ("NEW YORK TIMES CO", "co"),
    ("The New York Times Company", "co"),
    ("SAMSUNG ELECTRONICS CO., LTD", "coltd"),
    ("Bertelsmann SE & Co. KGaA", "cokgaa"),       # a partnership's form too
    ("Citadel Securities", ""),
    ("Investor AB", ""),                           # an abbreviation the key keeps
    ("Apple", ""),
    ("", ""),
])
def test_legal_form_of(name, form):
    from app.scraper.mapper import legal_form_of, states_legal_form
    assert legal_form_of(name) == form
    assert states_legal_form(name) is bool(form)
