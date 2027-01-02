"""
Unit tests for the search router's pure helpers (no DB needed). The endpoint
itself is exercised end-to-end in tests/integration/test_person_profile_it.py.
"""
import pytest

from app.name_search import _clean
from app.ownership_summary import _ownership_summary, _class_key
from app.profile import _dedupe_positions, _dedupe_holdings


def _owner(stake, share_class=None):
    return {"owner": {"id": "x"},
            "relationship": {"stake_percent": stake, "share_class": share_class}}


class TestOwnershipSummary:
    def test_free_float_is_the_residual_when_all_known(self):
        s = _ownership_summary([_owner(7.0), _owner(5.0)])
        assert s["disclosed_pct"] == 12.0
        assert s["free_float_pct"] == 88.0
        assert s["exceeds_100"] is False

    def test_no_free_float_when_an_owner_stake_is_unknown(self):
        # can't tell what's left if one owner's % is missing
        s = _ownership_summary([_owner(30.0), _owner(None)])
        assert s["unknown_owners"] == 1
        assert s["free_float_pct"] is None

    def test_flags_over_100_and_no_free_float(self):
        s = _ownership_summary([_owner(80.0), _owner(63.0)])
        assert s["disclosed_pct"] == 143.0
        assert s["exceeds_100"] is True
        assert s["free_float_pct"] is None

    def test_no_free_float_when_fully_held(self):
        # residual below the 0.5% noise threshold → nothing to show
        assert _ownership_summary([_owner(100.0)])["free_float_pct"] is None
        assert _ownership_summary([_owner(99.8)])["free_float_pct"] is None

    def test_no_owners_or_no_known_stakes(self):
        assert _ownership_summary([])["disclosed_pct"] is None
        assert _ownership_summary([_owner(None)])["free_float_pct"] is None


def _held(stake, mode):
    return {"owner": {"id": "x"},
            "relationship": {"stake_percent": stake, "direct_or_indirect": mode}}


class TestIndirectHoldings:
    """Findings item 101: an `indirect` holding is held through somebody
    else's shares — beside a direct owner's stated stake it is not added."""

    def test_an_ultimate_parent_beside_the_direct_one_is_not_summed(self):
        # Distribuidora La Florida: 3-101-949828 S.A. direct 100 %, Heineken N.V. indirect 100 %
        s = _ownership_summary([_held(100.0, "direct"), _held(100.0, "indirect")])
        assert (s["disclosed_pct"], s["exceeds_100"]) == (100.0, False)

    def test_the_remainder_beside_a_looked_through_owner_is_no_free_float(self):
        # the group may hold the other 25 % through another company
        s = _ownership_summary([_held(75.0, "direct"), _held(100.0, "indirect")])
        assert (s["disclosed_pct"], s["free_float_pct"]) == (75.0, None)

    def test_an_owner_without_a_mode_counts_as_holding_the_shares(self):
        # a 13D/G edge carries no mode: its stake is a direct owner's for this rule
        s = _ownership_summary([_held(60.0, None), _held(100.0, "indirect")])
        assert s["disclosed_pct"] == 60.0

    @pytest.mark.parametrize("owners, disclosed", [
        ([_held(100.0, "indirect")], 100.0),                         # alone: the best figure there is
        ([_held(None, "direct"), _held(100.0, "indirect")], 100.0),  # OxyChem: the direct stake unstated
        ([_held(30.0, "indirect"), _held(40.0, "indirect")], 70.0),  # only indirect owners: summed as before
    ])
    def test_an_indirect_stake_counts_when_no_direct_one_is_stated(self, owners, disclosed):
        assert _ownership_summary(owners)["disclosed_pct"] == disclosed

    def test_a_stake_less_indirect_owner_still_counts_as_unknown(self):
        s = _ownership_summary([_held(75.0, "direct"), _held(None, "indirect")])
        assert (s["unknown_owners"], s["free_float_pct"]) == (1, None)


class TestClean:
    def test_strips_arcadedb_metadata_keys(self):
        row = {"@rid": "#1:0", "@type": "Entity", "@cat": "v",
               "id": "acme", "name": "Acme"}
        assert _clean(row) == {"id": "acme", "name": "Acme"}

    def test_keeps_all_data_keys(self):
        row = {"id": "x", "name": "X", "country": "US", "search_text": "X"}
        assert _clean(row) == row


def _row(entity, rel):
    return {"entity": entity, "rel": rel}


class TestDedupePositions:
    def test_collapses_the_same_spell_asserted_twice(self):
        # Two sources describing one appointment. Same company, same role, same
        # start — one row.
        rows = [
            _row({"id": "tesla", "name": "Tesla"}, {"role": "CEO", "since": "2008-10-01"}),
            _row({"id": "tesla", "name": "Tesla"}, {"role": "CEO", "since": "2008-10-01"}),
        ]
        assert len(_dedupe_positions(rows)) == 1

    def test_keeps_two_spells_of_the_same_job(self):
        # Steve Jobs sat on Apple's board from 1977, left in 1985 and came back
        # in 1997. Keying on (company, role) alone threw one of those away — the
        # bug that left the timeline showing a single board seat.
        rows = [
            _row({"id": "apple", "name": "Apple"},
                 {"role": "Board Member", "since": "1977-03-01", "until": "1985-09-01"}),
            _row({"id": "apple", "name": "Apple"},
                 {"role": "Board Member", "since": "1997-01-01", "until": "2011-10-05"}),
        ]
        out = _dedupe_positions(rows)
        assert [p["role"]["since"] for p in out] == ["1977-03-01", "1997-01-01"]

    def test_an_undated_spell_is_not_merged_into_a_dated_one(self):
        # They are not known to be the same appointment, and guessing costs more
        # than the extra row: it would silently date a role the source never dated.
        rows = [
            _row({"id": "tesla", "name": "Tesla"}, {"role": "CEO", "since": None}),
            _row({"id": "tesla", "name": "Tesla"}, {"role": "CEO", "since": "2008-10-01"}),
        ]
        assert len(_dedupe_positions(rows)) == 2

    def test_the_better_informed_copy_of_a_spell_wins(self):
        # Same spell from two sources, one of which knows it ended.
        rows = [
            _row({"id": "tesla", "name": "Tesla"}, {"role": "CEO", "since": "2008-10-01"}),
            _row({"id": "tesla", "name": "Tesla"},
                 {"role": "CEO", "since": "2008-10-01", "until": "2024-01-01"}),
        ]
        out = _dedupe_positions(rows)
        assert len(out) == 1 and out[0]["role"]["until"] == "2024-01-01"

    def test_keeps_distinct_roles_at_the_same_entity(self):
        rows = [
            _row({"id": "spacex", "name": "SpaceX"}, {"role": "CEO", "since": None}),
            _row({"id": "spacex", "name": "SpaceX"}, {"role": "Founder", "since": None}),
        ]
        out = _dedupe_positions(rows)
        assert {p["role"]["role"] for p in out} == {"CEO", "Founder"}

    def test_keeps_same_role_at_different_entities(self):
        rows = [
            _row({"id": "a", "name": "Alpha"}, {"role": "CEO"}),
            _row({"id": "b", "name": "Beta"},  {"role": "CEO"}),
        ]
        assert len(_dedupe_positions(rows)) == 2

    def test_skips_null_entities(self):
        assert _dedupe_positions([_row(None, None)]) == []

    def test_sorted_by_entity_then_role(self):
        rows = [
            _row({"id": "b", "name": "Beta"},  {"role": "CEO"}),
            _row({"id": "a", "name": "Alpha"}, {"role": "Founder"}),
        ]
        out = _dedupe_positions(rows)
        assert [p["entity"]["name"] for p in out] == ["Alpha", "Beta"]

    def test_spells_of_one_job_are_ordered_oldest_first(self):
        rows = [
            _row({"id": "apple", "name": "Apple"}, {"role": "Board Member", "since": "1997-01-01"}),
            _row({"id": "apple", "name": "Apple"}, {"role": "Board Member", "since": "1977-03-01"}),
        ]
        out = _dedupe_positions(rows)
        assert [p["role"]["since"] for p in out] == ["1977-03-01", "1997-01-01"]


class TestDedupeHoldings:
    def test_collapses_same_entity_keeping_largest_stake(self):
        rows = [
            _row({"id": "tesla", "name": "Tesla"}, {"stake_percent": 10}),
            _row({"id": "tesla", "name": "Tesla"}, {"stake_percent": 20.5}),
        ]
        out = _dedupe_holdings(rows)
        assert len(out) == 1
        assert out[0]["relationship"]["stake_percent"] == 20.5

    def test_keeps_distinct_entities(self):
        rows = [
            _row({"id": "a", "name": "Alpha"}, {"stake_percent": 5}),
            _row({"id": "b", "name": "Beta"},  {"stake_percent": 5}),
        ]
        assert len(_dedupe_holdings(rows)) == 2

    def test_skips_null_entities(self):
        assert _dedupe_holdings([_row(None, None)]) == []


class TestShareClassIdentity:
    """A percentage is only addable to another when both measure the same
    security. Grupo Televisa's filers report 22.3% of its Series A/B/Preferred
    shares beside 9.7% of its CPOs — different instruments, different
    denominators — and adding them gave the company 115.9% of itself."""

    def test_a_descriptive_tail_does_not_make_a_new_class(self):
        assert _class_key("Common Stock") == _class_key(
            "Common Stock, par value $0.0001 per share")
        assert _class_key("Ordinary Shares") == _class_key(
            "Ordinary Shares, without nominal value")

    def test_parenthetical_glosses_are_ignored(self):
        # Real Televisa filings differ only by the abbreviations they define.
        assert _class_key('Series A Shares ("A Shares"), Series B Shares ("B Shares")') \
            == _class_key("Series A Shares; Series B Shares")

    def test_order_and_separator_do_not_matter(self):
        assert _class_key("Series B Shares and Series A Shares") \
            == _class_key("Series A Shares; Series B Shares")

    def test_trailing_prose_is_cut(self):
        assert _class_key("Global Depositary Shares") == _class_key(
            "Global Depositary Shares, each representing five CPOs")

    def test_genuinely_different_securities_stay_apart(self):
        # The whole point: these must never merge.
        assert _class_key("Series A Shares; Series B Shares") != _class_key(
            "Certificados de Participacion Ordinarios (CPOs)")
        assert _class_key("Common Stock") != _class_key("Global Depositary Shares")

    @pytest.mark.parametrize("one, other", [
        ("Common Stock", "Common Shares"),
        ("Common Stock", "Ordinary Shares, nominal value 25p per share"),
        ("Common Stock", "Common Stocks"),
        ("Class A Common Stock", "Class A Stock"),                     # BlackRock's wording
        ("Class A Common Stock", "Class A Ordinary Shares"),
        ("Class A Common Stock", "Class A"),
        ("Class B Stock", "Common Stock, Class B"),
        ("Series A Shares; Common Shares", "Common Stock and Series A Stock"),
        # the par value in the forms this key left a word of: "no", "us", "nominal value 25p per share"
        ("Common Stock", "Common Stock, no par value"),
        ("Common Shares", "Common Shares, without par value"),
        ("Class A Ordinary Shares", "Class A Ordinary Shares, US$0.0001 par value per share"),
        ("Class A Ordinary Shares", "Class A ordinary shares, par value of US$0.00001 per share"),
        ("Ordinary Shares", "Ordinary Shares, EUR 0.05 par value per share"),
        ("Ordinary Shares", "Ordinary Shares, nominal value 0.025 euros per share"),
        ("Common Stock", "Common Stock, par value $0.001 per shares"),
        ("Class A Common Stock", "Class A common stock, $0.0001 per share"),
    ])
    def test_the_words_for_the_shares_do_not_make_a_new_class(self, one, other):
        # findings item 326: one class's holders stood in two sums at 131 companies on dev
        assert _class_key(one) == _class_key(other)

    @pytest.mark.parametrize("one, other", [
        ("Class A Common Stock", "Class B Common Stock"),
        ("Class A Common Stock", "Common Stock"),
        ("Class A Common Stock", "Class V-1 Common Stock"),
        ("Common Stock", "Preferred Stock"),
        ("Common Stock", "Series A Common Stock"),
        ("Class A Common Stock", "Class A Preferred Stock"),
        ("Ordinary Shares", "American Depositary Shares"),
        ("Common Stock", "Common Units"),
    ])
    def test_what_names_another_security_keeps_its_key(self, one, other):
        assert _class_key(one) != _class_key(other)

    def test_the_key_is_the_recalculations_for_the_same_title(self):
        # one rule (`share_class.same_security_words`), two readers: they once disagreed
        from app.share_class import _class_key as restated
        for title in ("Common Shares", "Class A Stock", "Class A Ordinary Shares", "Common Stock, Class B",
                      "Ordinary Shares", "Class V-1 Common Stock", "Series A Preferred Stock"):
            assert _class_key(title) == restated(title), title

    def test_an_unstated_class_is_none(self):
        assert _class_key(None) is None
        assert _class_key("   ") is None


class TestClassAwareSummary:
    def test_one_class_behaves_exactly_as_before(self):
        s = _ownership_summary([_owner(7.0, "Common Stock"),
                                _owner(5.0, "Common Stock, $0.01 par value")])
        assert s["disclosed_pct"] == 12.0
        assert s["free_float_pct"] == 88.0
        assert s["multi_class"] is False

    def test_one_class_in_two_wordings_has_a_total(self):
        # item 326: "Common Shares" beside "Common Stock" read as two securities — no total, no free float
        s = _ownership_summary([_owner(7.0, "Common Stock"), _owner(5.0, "Common Shares"),
                                _owner(6.0, "Ordinary Shares")])
        assert s["multi_class"] is False
        assert (s["disclosed_pct"], s["free_float_pct"]) == (18.0, 82.0)

    def test_a_lettered_class_in_two_wordings_is_one_sum(self):
        s = _ownership_summary([_owner(60.0, "Class A Common Stock"), _owner(45.0, "Class A Stock"),
                                _owner(3.0, "Class B Common Stock")])
        assert s["multi_class"] is True and s["exceeds_100"] is True and s["exceeds_pct"] == 105.0

    def test_unnamed_classes_do_not_trigger_a_split(self):
        # Every pre-2024 filing lacks a class title; those can't contradict
        # anyone, so they must not suppress the total for the whole graph.
        s = _ownership_summary([_owner(7.0), _owner(5.0)])
        assert s["disclosed_pct"] == 12.0
        assert s["multi_class"] is False

    def test_two_securities_yield_no_single_total(self):
        # Saying nothing beats saying 115.9%.
        s = _ownership_summary([_owner(22.3, "Series A Shares; Series B Shares"),
                                _owner(9.7, "Certificados de Participacion Ordinarios")])
        assert s["multi_class"] is True
        assert s["disclosed_pct"] is None
        assert s["free_float_pct"] is None
        assert s["exceeds_100"] is False

    def test_one_security_over_100_is_flagged_though_there_is_no_total(self):
        # Symbotic's Class A summed 133 % on dev and nothing was flagged (item 110)
        s = _ownership_summary([_owner(86.6, "Class A common stock, par value $0.0001 per share"),
                                _owner(39.9, "Class A Common Stock"),
                                _owner(6.5, "Class A Common Stock"),
                                _owner(0.7, "Class V-1 Common Stock")])
        assert s["multi_class"] is True and s["disclosed_pct"] is None
        assert s["exceeds_100"] is True
        assert (s["exceeds_pct"], s["exceeds_class"]) == (133.0, "Class A common stock, par value $0.0001 per share")
        assert s["free_float_pct"] is None

    def test_several_securities_each_under_100_are_not_flagged(self):
        s = _ownership_summary([_owner(60.0, "Class A"), _owner(30.0, "Class A"), _owner(70.0, "Class B")])
        assert (s["exceeds_100"], s["exceeds_pct"], s["exceeds_class"]) == (False, None, None)

    def test_a_total_over_100_carries_its_figure(self):
        s = _ownership_summary([_owner(80.0), _owner(63.0)])
        assert (s["exceeds_pct"], s["exceeds_class"]) == (143.0, None)

    def test_the_tolerance_holds_per_security(self):
        s = _ownership_summary([_owner(60.0, "Class A"), _owner(40.4, "Class A"), _owner(5.0, "Class B")])
        assert s["exceeds_100"] is False

    def test_each_security_still_gets_its_own_total(self):
        s = _ownership_summary([
            _owner(22.3, "Series A Shares"), _owner(9.0, "Series A Shares"),
            _owner(9.7, "CPOs"),
        ])
        by = {b["share_class"]: b for b in s["by_class"]}
        assert by["Series A Shares"]["disclosed_pct"] == 31.3
        assert by["Series A Shares"]["owners"] == 2
        assert by["CPOs"]["disclosed_pct"] == 9.7

    def test_the_breakdown_is_ordered_largest_first_with_unnamed_last(self):
        s = _ownership_summary([_owner(5.0, "CPOs"), _owner(40.0),
                                _owner(30.0, "Series A Shares")])
        assert [b["share_class"] for b in s["by_class"]] == [
            "Series A Shares", "CPOs", None]

    def test_a_single_named_class_beside_unnamed_ones_still_totals(self):
        # Televisa's oldest filings name no class; one that does cannot make
        # the company multi-class on its own.
        s = _ownership_summary([_owner(44.2), _owner(5.3, "Common Stock")])
        assert s["multi_class"] is False
        assert s["disclosed_pct"] == 49.5


class TestAliasAwareRank:
    """The Samsung case: the register-backed node whose LEGAL name is Korean
    must win a Latin query through its aliases and the register's other
    names — and credibility must break match-quality ties."""

    @staticmethod
    def _key(node, q):
        from app.name_search import _rank
        return _rank(node, q, q.split(), 0, __import__(
            "app.scraper.mapper", fromlist=["normalize_entity_name"]
        ).normalize_entity_name(q))

    def test_an_exact_alias_beats_a_name_that_merely_starts_with(self):
        samsung_kr = {"name": "삼성전자(주)", "name_normalized": "삼성전자(주)",
                      "aliases": ["Samsung", "Samsung Electronics Co., Ltd."],
                      "wikidata_id": "Q21121070", "name_credibility": 92}
        samsung_group = {"name": "Samsung Group", "name_normalized": "samsung group",
                         "aliases": [], "wikidata_id": "Q20716", "name_credibility": 80}
        assert self._key(samsung_kr, "samsung") < self._key(samsung_group, "samsung")

    def test_the_registers_other_names_count_like_aliases(self):
        node = {"name": "삼성전자(주)", "name_normalized": "삼성전자(주)",
                "other_names": ["SAMSUNG ELECTRONICS CO., LTD"],
                "name_credibility": 92}
        plain = {"name": "Samsung Heavy Industries", "name_normalized": "samsung heavy industries",
                 "name_credibility": 92}
        assert self._key(node, "samsung electronics") < self._key(plain, "samsung electronics")

    def test_alias_token_coverage_counts_not_just_alias_exactness(self):
        # A query that is NOT the normalized alias ("samsung ltd") must still
        # credit the alias's token coverage — this is the case that dies when
        # aliases only feed the exact-match check.
        kr = {"name": "삼성전자(주)", "name_normalized": "삼성전자(주)",
              "aliases": ["Samsung Electronics Co., Ltd"], "name_credibility": 92}
        group = {"name": "Samsung Group", "name_normalized": "samsung group",
                 "wikidata_id": "Q20716", "name_credibility": 80}
        assert self._key(kr, "samsung ltd") < self._key(group, "samsung ltd")

    def test_credibility_breaks_a_tie_after_match_quality_and_notability(self):
        register = {"name": "Acme Corp", "name_normalized": "acme corp",
                    "wikidata_id": "Q1", "name_credibility": 92}
        wiki = {"name": "Acme Corp", "name_normalized": "acme corp",
                "wikidata_id": "Q2", "name_credibility": 80}
        assert self._key(register, "acme corp") < self._key(wiki, "acme corp")

    def test_a_better_name_match_still_beats_higher_credibility(self):
        # Credibility is a TIEBREAK, not a trump: searching "Heineken Vietnam"
        # must surface the subsidiary however credible the parent is.
        subsidiary = {"name": "Heineken Vietnam Brewery", "name_normalized": "heineken vietnam brewery",
                      "name_credibility": 80}
        parent = {"name": "Heineken Holding", "name_normalized": "heineken holding",
                  "wikidata_id": "Q1", "name_credibility": 98}
        assert self._key(subsidiary, "heineken vietnam") < self._key(parent, "heineken vietnam")

    # Findings item 54 (2026-11-05): Wikidata's one item for T. Rowe Price
    # (Q3511946) carries "T. Rowe Price Associates, Inc." as an alias and
    # points at the GROUP's CIK, while the adviser of that name is a legal
    # entity of its own (CIK 80255). With both exact, the Group won on
    # `notable`, and the scrape list's "T. Rowe Price Associates, Inc." meant
    # the Group whenever Wikidata had answered and the adviser when it had not.
    GROUP = {"name": "PRICE T ROWE GROUP INC", "name_normalized": "price t rowe group",
             "aliases": ["T. Rowe Price Associates, Inc.", "T. Rowe Price Group, Inc."],
             "wikidata_id": "Q3511946", "name_credibility": 98}
    ASSOCIATES = {"name": "PRICE T ROWE ASSOCIATES INC /MD/", "name_normalized": "price t rowe associates",
                  "aliases": ["T. Rowe Price Associates, Inc."], "name_credibility": 98}
    ADVISER_BY_NAME = {"name": "T. Rowe Price Associates, Inc.", "name_normalized": "t rowe price associates",
                       "name_credibility": 98}

    def test_a_nodes_own_name_beats_another_nodes_alias(self):
        q = "t. rowe price associates, inc."
        assert self._key(self.ADVISER_BY_NAME, q) < self._key(self.GROUP, q)

    def test_the_own_name_in_another_word_order_is_the_own_name(self):
        # EDGAR files the adviser surname-first; the natural spelling is the
        # same filer, not a namesake — and so beats the Group's alias (item 59
        # is the search side of the same inversion)
        q = "t. rowe price associates, inc."
        assert self._key(self.ASSOCIATES, q)[0] == 0
        assert self._key(self.ASSOCIATES, q) < self._key(self.GROUP, q)

    def test_the_own_name_in_the_natural_order_finds_the_group(self):
        q = "t. rowe price group, inc."
        assert self._key(self.GROUP, q) < self._key(self.ADVISER_BY_NAME, q)
        assert self._key(self.GROUP, q)[0] == 0 and self._key(self.ADVISER_BY_NAME, q)[0] == 3

    def test_an_alias_in_other_words_is_an_alias(self):
        from app.name_search import _same_words
        assert _same_words("price t rowe associates", "t rowe price associates")
        assert not _same_words("price t rowe group", "t rowe price associates")
        assert not _same_words("", "") and not _same_words("acme", "")
        # the Group lists the adviser's name; its own words are others
        assert self._key(self.GROUP, "t. rowe price associates, inc.")[0] == 1
        # and the alias still finds the node no node is named by
        kr = {"name": "삼성전자(주)", "name_normalized": "삼성전자(주)", "aliases": ["Samsung"]}
        assert self._key(kr, "samsung")[0] == 1

    def test_the_registers_other_name_is_the_nodes_own(self):
        register = {"name": "삼성전자(주)", "name_normalized": "삼성전자(주)",
                    "other_names": ["SAMSUNG ELECTRONICS CO., LTD"], "name_credibility": 92}
        wiki = {"name": "Samsung Electronics America, Inc.", "name_normalized": "samsung electronics america",
                "aliases": ["Samsung Electronics"], "wikidata_id": "Q1", "name_credibility": 80}
        assert self._key(register, "samsung electronics") < self._key(wiki, "samsung electronics")
        assert self._key(register, "samsung electronics")[0] == 0

    def test_who_bears_the_name_comes_before_who_is_also_called_it(self):
        """All else tied, "The Bank of New York Mellon" is the bank, not its parent, whose Wikidata label
        it is, though the parent's register counts more (findings item 411)."""
        bank = {"name": "The Bank of New York Mellon", "name_normalized": "bank of new york mellon",
                "wikidata_id": "Q1", "name_credibility": 92}
        parent = {"name": "Bank of New York Mellon Corp", "name_normalized": "bank of new york mellon",
                  "aliases": ["The Bank of New York Mellon"], "wikidata_id": "Q2", "name_credibility": 98}
        assert self._key(bank, "the bank of new york mellon") < self._key(parent, "the bank of new york mellon")
        # the register's other name is its own, before a knowledge base's label; a name with accents is itself
        japan = {"name": "三菱商事株式会社", "name_normalized": "三菱商事株式会社", "other_names": ["MITSUBISHI CORPORATION"],
                 "name_credibility": 92}
        filer = {"name": "MITSUBISHI CORP", "name_normalized": "mitsubishi", "aliases": ["Mitsubishi Corporation"],
                 "wikidata_id": "Q3", "name_credibility": 98}
        assert self._key(japan, "mitsubishi corporation") < self._key(filer, "mitsubishi corporation")
        for q in ("döpfner", "dopfner", "doepfner"):
            assert self._key({"name": "Döpfner", "name_credibility": 60}, q) < self._key(
                {"name": "X", "name_normalized": "dopfner", "aliases": ["Döpfner"], "wikidata_id": "Q4"}, q)

    def test_an_alias_in_force_beats_a_name_that_ended(self):
        in_force = {"name": "Acme Holdings plc", "name_normalized": "acme holdings",
                    "aliases": ["Acme"], "name_credibility": 92}
        ended = {"name": "Zenith Corp", "name_normalized": "zenith",
                 "aliases": ["Acme"], "former_names": ["Acme|2020-01-01"], "name_credibility": 98,
                 "wikidata_id": "Q9"}
        assert self._key(in_force, "acme") < self._key(ended, "acme")
        assert self._key(in_force, "acme")[0] == 1 and self._key(ended, "acme")[0] == 2


class TestAPersonIsRankedByTheirName:
    """findings item 230: `_rank` read `name`, a Person carries `full_name` —
    "John Kent Walker" came 16th for his own name on dev, behind every John
    whose ALIASES held the word."""

    WALKER = {"id": "sec:0001238734", "full_name": "John Kent Walker", "aliases": []}
    DOERR = {"id": "sec:0001032455", "full_name": "John Doerr", "wikidata_id": "Q1380459",
             "aliases": ["L. John Doerr", "Louis John Doerr", "L John Doerr"]}

    @staticmethod
    def _key(node, q, idx=0):
        from app.name_search import _rank
        from app.scraper.mapper import normalize_entity_name
        q = q.lower()
        return _rank(node, q, q.split(), idx, normalize_entity_name(q))

    @pytest.mark.parametrize("query", [
        "John Kent Walker",     # the name
        "Walker John Kent",     # as a register files it
        "Kent Walker",          # as he is known
        "john walker",          # two of the words, apart
    ])
    def test_the_person_named_leads_whatever_the_index_returned_first(self, query):
        assert self._key(self.WALKER, query, idx=9) < self._key(self.DOERR, query, idx=0)

    def test_the_full_name_is_an_exact_match(self):
        assert self._key(self.WALKER, "John Kent Walker")[0] == 0
        assert self._key(self.WALKER, "walker john kent")[0] == 0      # another word order
        assert self._key(self.WALKER, "Kent Walker")[0] == 3           # a part is not the name

    def test_every_word_of_the_name_counts(self):
        assert self._key(self.WALKER, "John Kent Walker")[1] == -3
        assert self._key(self.WALKER, "john walker")[1:3] == (-2, 3)
        assert self._key(self.WALKER, "john kent")[1:3] == (-2, 1)     # the name starts with it

    def test_an_alias_still_ranks_a_person(self):
        assert self._key(self.DOERR, "Louis John Doerr")[0] == 1       # another source's spelling
        assert self._key(self.DOERR, "John Doerr")[0] == 0

    def test_an_entity_is_ranked_as_before(self):
        # its own `name` and stored normalised form, never a `full_name`
        node = {"name": "Walker Dialysis, LLC", "name_normalized": "walker dialysis",
                "full_name": "John Kent Walker"}
        assert self._key(node, "John Kent Walker")[:2] == (3, -1)
        assert self._key(node, "walker dialysis")[0] == 0

    def test_without_a_normalised_query_nothing_is_exact(self):
        from app.name_search import _rank
        assert _rank(self.WALKER, "john kent walker", ["john", "kent", "walker"], 0, None)[:3] == (3, -3, 0)

    def test_a_node_without_any_name_ranks_last(self):
        assert self._key({"id": "x"}, "john walker")[:3] == (3, 0, 3)


class TestAControllersBeneficialStake:
    """Findings item 102 (the user's choice of 2026-11-11: controlled only):
    BRC's 13D/A on AmBev, 71.9 %, counts the shares AB InBev holds, 61.73 %,
    and BRC controls AB InBev by its bloc — 133.6 % summed."""

    @staticmethod
    def _o(oid, pct, ft):
        return {"owner": {"id": oid}, "relationship": {"stake_percent": pct, "filing_type": ft}}

    BRC = ("sec:0001301486", 71.9, "13D/A")
    ABI = ("lei:5493008H3828EMEXB082", 61.73, "EX-8.1")

    def test_a_13d_of_the_controller_of_another_owner_is_not_added(self):
        s = _ownership_summary([self._o(*self.BRC), self._o(*self.ABI)],
                               {"lei:5493008H3828EMEXB082": {"sec:0001301486"}})
        assert (s["disclosed_pct"], s["exceeds_100"], s["free_float_pct"]) == (61.73, False, None)

    def test_without_control_every_stake_is_added(self):
        # Vanguard holds a few % of State Street: passive, not through it
        s = _ownership_summary([self._o("v", 7.0, "13G"), self._o("ss", 6.0, "13G")], {})
        assert s["disclosed_pct"] == 13.0

    def test_a_direct_holding_of_a_controller_is_added(self):
        # Chubb INA International 99.998 % beside its own subsidiary's 0.002 %:
        # two parts of 100 %, both stated in the subsidiary list
        s = _ownership_summary([self._o("parent", 99.998, "EX-21"), self._o("sub", 0.002, "EX-21")],
                               {"sub": {"parent"}})
        assert s["disclosed_pct"] == 100.0

    def test_two_owners_controlling_each_other_look_through_neither(self):
        s = _ownership_summary([self._o("a", 40.0, "13D"), self._o("b", 30.0, "13D")],
                               {"a": {"b"}, "b": {"a"}})
        assert s["disclosed_pct"] == 70.0

    def test_a_controlled_owner_without_a_stated_stake_leaves_the_controller_counted(self):
        s = _ownership_summary([self._o(*self.BRC), self._o("lei:5493008H3828EMEXB082", None, "EX-8.1")],
                               {"lei:5493008H3828EMEXB082": {"sec:0001301486"}})
        assert s["disclosed_pct"] == 71.9


@pytest.mark.parametrize("edge, yes", [
    ({"filing_type": "EX-21"}, True), ({"source_id": "gleif"}, True), ({"ownership_type": "majority"}, True),
    ({"stake_percent": 50.1}, True), ({"voting_power_pct": 52.3, "ownership_type": "minority"}, True),
    # a filing group's part of its class stands for its votes — until somebody states them (findings item 378)
    ({"bloc_percent": 52.3, "ownership_type": "minority"}, True), ({"bloc_percent": 36.0, "voting_power_pct": 83.4}, True),
    ({"bloc_percent": 52.6, "voting_power_pct": 3.3, "ownership_type": "minority"}, False),
    # a report of years ago, and what the holder's own quarterly list says since (app/scraper/own_lists.py)
    ({"stake_percent": 68.1, "ownership_type": "majority", "own_list_shares": 900.0, "own_list_percent": 30.0}, False),
    ({"stake_percent": 68.1, "ownership_type": "majority", "own_list_shares": 1.0}, False),
    ({"stake_percent": 49.0, "ownership_type": "controlling", "own_list_shares": 900.0, "own_list_percent": 50.1}, True),
    # … beside one in force the votes the company's table states stand (findings item 493)
    ({"stake_percent": 12.0, "voting_power_pct": 68.1, "own_list_shares": 900.0, "own_list_percent": 10.0}, True),
    ({"stake_percent": 12.0, "voting_power_pct": 68.1, "own_list_shares": 900.0, "own_list_percent": 10.0, "own_list_why": "not_restated"}, False),
    ({"stake_percent": 50.0}, False), ({"stake_percent": 7.0, "filing_type": "13G"}, False), ({}, False)])
def test_what_control_is(edge, yes):
    from app.stake_views import controls
    assert controls(edge) is yes


def test_every_field_that_says_what_control_is_is_asked_for():
    """An edge comes with the fields its query names, and a field left out there is one without a value."""
    from app.stake_views import CONTROL_FIELDS, controls
    read = set()

    class Edge(dict):
        def get(self, key, default=None):
            read.add(key)
            return super().get(key, default)
    for edge in ({}, {"own_list_shares": 900.0, "own_list_percent": 10.0}):
        controls(Edge(edge))
    assert read == set(CONTROL_FIELDS)


def _row_owner(oid, stake, cls="Class B", **mark):
    return {"owner": {"id": oid}, "relationship": {"stake_percent": stake, "share_class": cls, **mark}}


def _inside(other, extent="full"):
    return {"counted_in": other, "counted_in_extent": extent}


class TestCountedInAnotherOwnersRow:
    """The issuer's own table says a holder's shares are counted in another
    holder's row (`counted_in`, the footnote reader): the sum leaves it out."""

    def test_warner_music_class_b_is_blavatniks_row(self):
        owners = [_row_owner("blavatnik", 99.8), _row_owner("aieh", 99.3, **_inside("blavatnik")),
                  _row_owner("eh", 33.3, **_inside("aieh"))]
        s = _ownership_summary(owners)
        assert (s["disclosed_pct"], s["exceeds_100"], s["free_float_pct"]) == (99.8, False, None)

    def test_one_block_two_rows_report_is_counted_once(self):
        s = _ownership_summary([_row_owner("a", 60.0), _row_owner("b", 60.0, **_inside("a", "same_block"))])
        assert (s["disclosed_pct"], s["exceeds_100"]) == (60.0, False)

    @pytest.mark.parametrize("owners", [
        [_row_owner("a", 70.0), _row_owner("b", 60.0, **_inside("a", "partial"))],     # only part of it is in a's row
        [_row_owner("a", 70.0), _row_owner("b", 60.0, **_inside("a", "unclear"))],
        [_row_owner("a", 70.0), _row_owner("b", 60.0, **_inside("gone"))],             # the other owner is not listed
        [_row_owner("a", None), _row_owner("b", 60.0, **_inside("a")), _row_owner("c", 70.0)],   # … or states no stake
        [_row_owner("a", 70.0, "Class A"), _row_owner("b", 60.0, "Class B", **_inside("a"))],   # another security
        [_row_owner("a", 40.0), _row_owner("b", 70.0, **_inside("a"))],                # larger than what it is part of
        [_row_owner("a", 70.0), _row_owner("a", 60.0, **_inside("a"))],                # in itself
    ])
    def test_what_the_mark_does_not_prove_is_added(self, owners):
        s = _ownership_summary(owners)
        assert s["exceeds_100"] is True or s["multi_class"] is True
        assert sum(b["owners"] for b in s["by_class"]) == sum(1 for o in owners if o["relationship"]["stake_percent"])

    def test_a_row_a_day_newer_may_be_a_little_larger(self):
        s = _ownership_summary([_row_owner("a", 60.0), _row_owner("b", 60.9, **_inside("a"))])
        assert s["disclosed_pct"] == 60.0

    def test_of_a_ring_the_largest_stays(self):
        owners = [_row_owner("a", 60.0, **_inside("c", "same_block")), _row_owner("b", 60.5, **_inside("a", "same_block")),
                  _row_owner("c", 60.0, **_inside("b", "same_block"))]
        assert _ownership_summary(owners)["disclosed_pct"] == 60.5

    def test_the_owner_is_still_listed_and_the_mark_adds_nothing_else(self):
        from app.ownership_summary import _looked_through
        owners = [_row_owner("blavatnik", 99.8), _row_owner("aieh", 99.3, **_inside("blavatnik")), _row_owner("x", 0.1)]
        assert _looked_through(owners) == {1}

    def test_the_summary_names_who_is_left_out_and_in_whose_stake(self):
        # the panel says it on the row: every holder is listed with its own percent
        owners = [_row_owner("blavatnik", 99.8), _row_owner("aieh", 99.3, **_inside("blavatnik")),
                  _row_owner("eh", 33.3, **_inside("aieh")), _row_owner("x", 0.1)]
        assert _ownership_summary(owners)["counted_in"] == [
            {"owner": "eh", "in": "aieh"}, {"owner": "aieh", "in": "blavatnik"}]

    @pytest.mark.parametrize("owners", [
        [_row_owner("a", 70.0), _row_owner("b", 60.0, **_inside("a", "partial"))],     # added: not named
        [_row_owner("a", 40.0), _row_owner("b", 70.0, **_inside("a"))],
        [_row_owner("a", 70.0), _row_owner("b", 60.0, **_inside("gone"))],
        [_row_owner("a", 70.0), _row_owner("b", 20.0)],
        [],
    ])
    def test_a_holder_that_is_added_is_not_named(self, owners):
        assert _ownership_summary(owners)["counted_in"] == []

    def test_of_a_ring_the_one_that_stays_is_not_named(self):
        owners = [_row_owner("a", 60.0, **_inside("b", "same_block")), _row_owner("b", 60.5, **_inside("a", "same_block"))]
        assert _ownership_summary(owners)["counted_in"] == [{"owner": "a", "in": "b"}]

    def test_a_stale_holder_is_named_by_its_stale_mark_alone(self):
        # it is out of the sum as stale (item 171); nothing stale is what another is counted in
        owners = [_row_owner("a", 70.0), _row_owner("b", 60.0, stale=True, **_inside("a")),
                  _row_owner("c", 50.0, **_inside("d")), _row_owner("d", 55.0, stale=True)]
        s = _ownership_summary(owners)
        assert (s["counted_in"], s["disclosed_pct"], s["stale_owners"]) == ([], 120.0, 2)


class TestStaleHoldingsAreNotAdded:
    """Findings item 171: a stake no source confirms any more is listed, not summed."""

    @staticmethod
    def _o(stake, stale=False, **rel):
        return {"owner": {"id": f"o{stake}"}, "relationship": {"stake_percent": stake, "stale": stale, **rel}}

    def test_a_percentage_of_another_security_is_in_no_figure(self):
        # findings item 239: Wells Fargo holds 76.84 % of the fund's PREFERRED shares
        s = _ownership_summary([self._o(12.0), self._o(6.5), self._o(76.84, security_kind="preferred",
                                                                      share_class="MuniFund Preferred Shares")])
        assert (s["disclosed_pct"], s["free_float_pct"], s["exceeds_100"]) == (18.5, 81.5, False)
        assert (s["other_security_owners"], s["known_owners"] if "known_owners" in s else 2) == (1, 2)
        assert all(b["share_class"] != "MuniFund Preferred Shares" for b in s.get("by_class") or [])

    def test_and_a_stale_one_is_not_counted_as_a_stale_holder_either(self):
        s = _ownership_summary([self._o(60.0), self._o(47.4, True, security_kind="fund_series")])
        assert (s["disclosed_pct"], s["stale_owners"], s["stale_pct"], s["other_security_owners"]) == (60.0, 0, 0.0, 1)

    def test_a_ceiling_is_listed_and_not_added(self):
        # findings item 291: "Less than 5%" is no figure to add; the float is what is left at most
        s = _ownership_summary([self._o(60.0), self._o(5.0, stake_is_upper_bound=True)])
        assert (s["disclosed_pct"], s["upper_bound_owners"], s["stale_owners"], s["free_float_pct"]) == (60.0, 1, 0, 35.0)
        assert _ownership_summary([self._o(60.0), self._o(5.0)])["disclosed_pct"] == 65.0
        assert _ownership_summary([self._o(60.0), self._o(5.0)])["upper_bound_owners"] == 0
        # a stale one is counted as stale, once
        s = _ownership_summary([self._o(60.0), self._o(5.0, True, stake_is_upper_bound=True)])
        assert (s["disclosed_pct"], s["upper_bound_owners"], s["stale_owners"], s["stale_pct"]) == (60.0, 0, 1, 5.0)
        # … and two that would pass 100 % as figures do not
        s = _ownership_summary([self._o(97.0), self._o(5.0, stake_is_upper_bound=True)])
        assert (s["disclosed_pct"], s["exceeds_100"]) == (97.0, False)

    def test_without_such_a_holder_the_count_is_zero(self):
        assert _ownership_summary([self._o(60.0)])["other_security_owners"] == 0
        assert _ownership_summary([self._o(60.0), self._o(5.0, True)])["other_security_owners"] == 0

    def test_dicks_reads_its_current_statements(self):
        s = _ownership_summary([self._o(60.0), self._o(29.4), self._o(4.87, True), self._o(20.15, True)])
        assert (s["disclosed_pct"], s["exceeds_100"], s["stale_owners"], s["stale_pct"]) == (89.4, False, 2, 25.02)
        assert s["free_float_pct"] is None                    # with them nothing is left: no float to state

    def test_the_free_float_is_what_is_left_after_the_stale_holders_too(self):
        # the holder may still be there: its last percent comes off the float as before
        s = _ownership_summary([self._o(60.0), self._o(10.0, True)])
        assert (s["disclosed_pct"], s["free_float_pct"]) == (60.0, 30.0)
        # a lapsed LEI record's parent does not turn into 100 % free float
        assert _ownership_summary([self._o(95.68, True)])["free_float_pct"] == 4.32

    def test_a_stale_owner_without_a_stake_is_an_unknown_owner_as_before(self):
        s = _ownership_summary([self._o(60.0), self._o(None, True)])
        assert (s["unknown_owners"], s["stale_owners"]) == (1, 0)

    def test_current_statements_over_100_are_still_flagged(self):
        s = _ownership_summary([self._o(60.0), self._o(45.0), self._o(10.0, True)])
        assert (s["exceeds_100"], s["exceeds_pct"]) == (True, 105.0)

    def test_a_stale_owner_looks_nobody_through(self):
        # a stale direct owner is not what makes an indirect one somebody else's shares
        s = _ownership_summary([self._o(100.0, True, direct_or_indirect="direct"),
                                self._o(100.0, direct_or_indirect="indirect")])
        assert s["disclosed_pct"] == 100.0

    def test_a_stale_class_adds_nothing_to_its_security(self):
        s = _ownership_summary([self._o(60.0, share_class="Series B"), self._o(45.0, True, share_class="Series B")])
        assert s["exceeds_100"] is False and s["by_class"] == [{"share_class": "Series B", "disclosed_pct": 60.0, "owners": 1}]
