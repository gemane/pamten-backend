"""The two readings of a holding — ownership and voting power — and their
sums (`app/stake_views.py`, findings item 176). Smith Douglas Homes: the two
founders' 13Gs say 81.2 % and 32.4 % of the Class A stock, each assuming his
own conversion; they own 75.17 % and 8.35 % of the company and control 88 %
and 10 % of the vote. Conifer: 15.0 % of Class A, 2.66 % of the company."""
import pytest

from app import other_classes, stake_views as sv
from app.ownership_summary import _ownership_summary, _summary_with_views, one_line_per_report
from app.scraper.group_members import _member_key
from app.stake_figures import owned_together


def _rel(filed=None, company=None, votes=None, cls="Class A Common Stock", otype="minority", bloc=None, **kw):
    return {"stake_percent": filed, "company_percent": company, "voting_power_pct": votes, "share_class": cls,
            "bloc_percent": bloc, "ownership_type": otype, "filing_type": "13G", **kw}


def _owner(oid, rel, kind="company", **node):
    return {"owner": {"id": oid, "type": kind, **node}, "relationship": rel}


def _group(oid, rel, *parties):
    """A 13D filing group's node with its parties — (name, CIK) or a name — keyed as the writer keys them."""
    keys = [_member_key(*(p if isinstance(p, tuple) else (p, None))) for p in parties]
    return _owner(oid, rel, "voting_group", member_keys=keys)


BRADBURY = _rel(81.2, 75.17, 88.0, otype="majority")
BENNETT = _rel(32.4, 8.35, 10.0, otype="controlling")
CONIFER = _rel(15.0, 2.66)


class TestOneHolding:
    def test_ownership_is_the_share_of_the_whole_company_where_there_is_one(self):
        v = sv.views(BENNETT, True)[sv.OWNERSHIP]
        assert v == {"pct": 8.35, "basis": "company", "type": "minority"}       # "controlling" on the filed 32.4

    def test_ownership_is_the_filed_percentage_where_there_is_none(self):
        assert sv.views(_rel(7.3), False)[sv.OWNERSHIP] == {"pct": 7.3, "basis": "filed", "type": "minority"}

    def test_the_type_stays_the_sources_where_the_number_is_the_filed_one(self):
        # a 13D holder at 4 % is "controlling" by its form, not by a threshold
        assert sv.views(_rel(4.0, otype="controlling"), False)[sv.OWNERSHIP]["type"] == "controlling"

    def test_voting_is_the_stated_voting_power(self):
        assert sv.views(BRADBURY, True)[sv.VOTING] == {"pct": 88.0, "basis": "stated", "type": "majority"}
        assert sv.views(BENNETT, True)[sv.VOTING] == {"pct": 10.0, "basis": "stated", "type": "minority"}

    def test_with_one_class_a_share_of_the_company_is_a_share_of_the_vote(self):
        assert sv.views(_rel(7.3), False)[sv.VOTING] == {"pct": 7.3, "basis": "ownership", "type": "minority"}

    def test_with_several_classes_and_nothing_stated_there_is_no_voting_number(self):
        # the votes per share of each class are not read: nothing is estimated
        assert sv.views(CONIFER, True)[sv.VOTING] == {"pct": None, "basis": None, "type": "minority"}
        assert sv.views(_rel(15.0), True)[sv.VOTING]["pct"] is None

    def test_a_stated_voting_power_beats_the_one_class_rule(self):
        assert sv.views(_rel(8.1, votes=51.9), False)[sv.VOTING] == {"pct": 51.9, "basis": "stated", "type": "majority"}

    def test_a_bloc_members_holding_has_no_ownership_number_and_the_blocs_vote(self):
        v = sv.views(_rel(None, bloc=52.3, otype="controlling"), False)
        assert v[sv.OWNERSHIP] == {"pct": None, "basis": None, "type": "controlling"}
        assert v[sv.VOTING] == {"pct": 52.3, "basis": "bloc", "type": "majority"}

    def test_a_blocs_part_of_one_of_several_classes_is_no_vote(self):
        """Findings item 378: TPG's founders report 54 % of the Class A stock."""
        assert sv.views(_rel(None, bloc=54.0), True)[sv.VOTING]["pct"] is None
        # … the company's own table states what they vote, and stands before the class whatever the company has
        for multi in (True, False):
            assert sv.views(_rel(None, bloc=54.0, votes=93.7), multi)[sv.VOTING] == {"pct": 93.7, "basis": "stated", "type": "majority"}

    def test_a_partys_own_stake_does_not_stand_for_the_blocs_vote(self):
        assert sv.views(_rel(8.1, bloc=51.9), False)[sv.VOTING] == {"pct": 51.9, "basis": "bloc", "type": "majority"}
        assert sv.views(_rel(8.1, bloc=51.9), False)[sv.OWNERSHIP]["pct"] == 8.1

    def test_a_percentage_of_another_security_is_no_vote(self):
        # Security Benefit Life: every share of Franklin BSP Realty's Series H preferred, none of its common
        series_h = _rel(100.0, cls="Series H Preferred Stock", otype="full", security_kind="preferred")
        v = sv.views(series_h, False)
        assert v[sv.OWNERSHIP]["pct"] == 100.0 and v[sv.VOTING] == {"pct": None, "basis": None, "type": "full"}
        assert sv.views(_rel(None, bloc=30.0, security_kind="debt"), False)[sv.VOTING]["pct"] is None
        # … the votes the company states for it are votes
        assert sv.views({**series_h, "voting_power_pct": 18.3}, False)[sv.VOTING] == \
            {"pct": 18.3, "basis": "stated", "type": "minority"}

    def test_nothing_stated_at_all(self):
        v = sv.views(_rel(None, otype="unknown"), False)
        assert v[sv.OWNERSHIP]["pct"] is None and v[sv.VOTING]["pct"] is None
        assert v[sv.VOTING]["type"] == "unknown"

    def test_on_a_past_date_the_filed_number_is_that_days_and_todays_count_says_nothing(self):
        v = sv.views(_rel(79.0, 75.17, stake_as_of="2025-01-31"), True)
        assert v[sv.OWNERSHIP] == {"pct": 79.0, "basis": "filed", "type": "minority", "of_class": {"name": "Class A"}}

    @pytest.mark.parametrize("pct, kind", [(99.0, "full"), (50.01, "majority"), (20.0, "controlling"), (19.99, "minority")])
    def test_the_thresholds_of_a_reading_that_is_not_the_filed_number(self, pct, kind):
        assert sv.views(_rel(60.0, pct, otype="majority"), True)[sv.OWNERSHIP]["type"] == kind

    def test_true_is_no_percentage(self):
        assert sv.views(_rel(True), False)[sv.OWNERSHIP]["pct"] is None

    def test_attach_puts_both_on_the_relationship(self):
        rel = dict(BRADBURY)
        assert sv.attach(rel, True) is rel and set(rel["views"]) == {"ownership", "voting"}


class TestTheClassAPercentageIsOf:
    """Findings item 330: where a holder's share of the whole company cannot
    be said, the page says which class the filed percentage is of."""

    def _of(self, title="Class B shares", form="13G/A", multi=True, counted=True, **rel):
        read = sv.views(_rel(24.3, cls=title, **rel) | {"filing_type": form}, multi, counted)
        assert read[sv.OWNERSHIP]["pct"] == 24.3 and read[sv.OWNERSHIP]["basis"] == "filed"
        assert "of_class" not in read[sv.VOTING]
        return read[sv.OWNERSHIP].get("of_class")

    @pytest.mark.parametrize("title, name", [
        ("Class B shares", "Class B"),                             # Brandes on Grifols
        ("Series A Liberty Formula One Common Stock", "Series A"),
        ("Common Stock", None),                                    # UBS on Sunrise, whose cover counts two classes
        ("American Depositary Shares, each representing 10 BD Units, without par value", None),     # Cascade on FEMSA
    ])
    def test_the_class_as_the_statement_names_it(self, title, name):
        assert self._of(title) == {"name": name}

    @pytest.mark.parametrize("title", [
        "Class A ordinary shares, Class B ordinary shares",        # Robin Li on Baidu
        "Certificados de Participacion Ordinarios (CPOs) and Global Depositary Shares (GDSs), each representing five CPOs",
        "American Depositary Shares, which convert into CPOs",
        None, "",                                                  # Crown Reserve's table: "% Total"
    ])
    def test_shares_of_several_classes_are_of_none(self, title):
        assert self._of(title) is None

    def test_a_class_nobody_counted_is_said_only_by_its_name(self):
        # Mobileye's cover counts its Class A alone; Restaurant Brands' second class is one share with votes
        assert self._of("Class A common stock", counted=False) == {"name": "Class A"}
        assert self._of("Common Shares", counted=False) is None

    @pytest.mark.parametrize("rel", [{"stale": True}, {"until": "2024-02-13"}, {"stake_as_of": "2025-01-31"}])
    def test_todays_cover_says_nothing_of_an_old_statement(self, rel):
        assert self._of("Common Stock", **rel) is None
        assert self._of("Class A Common Stock", **rel) == {"name": "Class A"}

    @pytest.mark.parametrize("form, says", [
        ("13G", True), ("13D/A", True), ("SC 13G/A", True), ("DEF 14A", True), ("10-K/A", True),
        # a 13F's percentage is of all classes together, a Form 4's may be, a register's always is
        ("13F", False), ("Form 4", False), ("EX-21", False), (None, False),
    ])
    def test_the_statements_that_are_about_one_class(self, form, says):
        assert (self._of(form=form) is not None) is says

    def test_another_security_and_a_company_of_one_class_say_nothing(self):
        assert self._of(security_kind="preferred") is None
        assert self._of(multi=False, counted=False) is None

    def test_a_share_of_the_whole_company_is_of_no_class(self):
        for rel in (CONIFER, _rel(None), _rel(9.5, merger_percent=15.1)):
            assert "of_class" not in sv.views(rel, True, True)[sv.OWNERSHIP]

    def test_the_readings_on_a_relationship_carry_it(self):
        rel = _rel(24.3, cls="Common Stock")
        assert sv.attach(rel, *sv.classes_of({"share_classes": 2}))["views"][sv.OWNERSHIP]["of_class"] == {"name": None}
        assert "of_class" not in sv.attach(rel, True)["views"][sv.OWNERSHIP]


def _listed(pct=4.9729, count=33_000_000, day="2026-09-30", filed=5.0, **kw):
    """A last report with what its holder's own quarterly list says since: State Street on Kroger."""
    return _rel(filed, cls="Common Stock", own_list_shares=count, own_list_percent=pct, own_list_day=day,
                own_list_why="final_report", **kw)


class TestTheHoldersOwnList:
    """`app/scraper/own_lists.py`: the last thing a holder said, where its statement speaks for today no more."""

    def test_it_is_the_figure_of_both_readings_at_a_company_with_one_class(self):
        assert sv.views(_listed(), False) == {"ownership": {"pct": 4.9729, "basis": "listed", "type": "minority"},
                                              "voting": {"pct": 4.9729, "basis": "ownership", "type": "minority"}}

    def test_it_is_of_the_whole_company_and_says_nothing_of_the_votes_where_there_are_several(self):
        v = sv.views(_listed(21.0, company_percent=3.0), True, counted=True)
        assert v == {"ownership": {"pct": 21.0, "basis": "listed", "type": "controlling"}, "voting": {"pct": None, "basis": None, "type": "minority"}}

    def test_what_was_said_beside_the_old_statement_is_older(self):
        """Votes the company's table of then states, the shares held among that count, an estimate, a pact's percentage,
        what it had of another class."""
        old = dict(votes=12.0, bloc=9.0, held_shares=10, held_percent=1.0, merger_percent=6.0, company_percent=3.0,
                   other_classes=other_classes.encode([{"class": "Class C", "shares": 5, "percent": 1.0, "day": "2026-06-30", "url": None}]))
        assert sv.views(_listed(**old), False) == sv.views(_listed(), False)
        assert sv.views(_listed(**old), True)[sv.VOTING]["pct"] is None

    def test_beside_a_statement_in_force_the_votes_its_companys_table_states_stand(self):
        """Findings item 493: where each share has a vote the list is the later word on these as well; with several
        classes it says nothing of them, and the statement does."""
        newer = {**_listed(4.0, votes=12.0, bloc=9.0), "own_list_why": None}
        assert sv.views(newer, False) == {"ownership": {"pct": 4.0, "basis": "listed", "type": "minority"},
                                          "voting": {"pct": 4.0, "basis": "ownership", "type": "minority"}}
        assert sv.views(newer, True)[sv.VOTING] == {"pct": 12.0, "basis": "stated", "type": "minority"}
        assert sv.views({**newer, "voting_power_pct": None}, True)[sv.VOTING]["pct"] is None
        # … nor of the votes of preferred shares, whatever its figure is of
        assert sv.views({**newer, "security_kind": "preferred"}, False)[sv.VOTING]["pct"] == 12.0

    def test_a_statement_as_new_as_the_list_stands_with_its_own_figure(self):
        rel = _listed(None, None, filed=1.4, votes=2.0)
        assert sv.views(rel, False) == {"ownership": {"pct": 1.4, "basis": "filed", "type": "minority"},
                                        "voting": {"pct": 2.0, "basis": "stated", "type": "minority"}}

    def test_a_part_too_small_for_a_percentage_is_known_and_no_old_figure(self):
        v = sv.views(_listed(None, 12), False)
        assert [(v[k]["pct"], v[k]["basis"]) for k in sv.VIEWS] == [(None, "listed"), (None, "ownership")]

    @pytest.mark.parametrize("day, there", [(None, True), ("2026-09-30", True), ("2026-09-29", False)])
    def test_it_counts_from_its_day_on(self, day, there):
        rel = _listed()
        assert sv.on_day(rel, day) is rel and (rel["own_list_shares"] is not None) is there
        assert sv.views(rel, False)[sv.OWNERSHIP]["pct"] == (4.9729 if there else 5.0)
        assert rel["stake_percent"] == 5.0

    def test_the_sums_add_the_lists_figure(self):
        owners = [_owner("s", _listed()), _owner("b", _rel(7.0, cls="Common Stock"))]
        s = _summary_with_views(owners, None, False)
        assert [s["disclosed_pct"]] + [s["views"][v]["disclosed_pct"] for v in sv.VIEWS] == [pytest.approx(11.9729)] * 3
        assert s["views"][sv.OWNERSHIP]["free_float_pct"] == pytest.approx(88.0271) and owners[0]["relationship"]["stake_percent"] == 5.0

    def test_beside_a_percentage_of_one_class_there_is_no_total(self):
        owners = [_owner("s", _listed()), _owner("t", _rel(33.3, cls="Class B"))]
        v = _summary_with_views(owners, None, True)["views"]
        assert (v[sv.OWNERSHIP]["disclosed_pct"], v[sv.OWNERSHIP]["multi_class"]) == (None, True)
        both = _summary_with_views([_owner("s", _listed()), _owner("g", dict(BENNETT))], None, True)["views"]
        assert (both[sv.OWNERSHIP]["disclosed_pct"], both[sv.VOTING]["unknown_owners"]) == (pytest.approx(13.3229), 1)

    def test_the_one_class_the_company_counts_is_the_company(self):
        """Restaurant Brands: its table knows one share with votes beside the "Common Shares", its cover counts these
        alone. A list's figure there and a filed one are of the same shares, where a letter names a part of them."""
        def total(cls, counted):
            owners = [_owner("s", _listed()), _owner("t", _rel(21.3, cls=cls)), _owner("old", {**_rel(4.0, cls=cls), "stale": True})]
            v = _summary_with_views(owners, None, True, counted=counted)["views"][sv.OWNERSHIP]
            return v["disclosed_pct"], v["free_float_pct"], v["multi_class"]
        for cls in ("Common Shares, without par value", "COMMON-STOCK", None):
            assert total(cls, False) == (pytest.approx(26.2729), pytest.approx(69.7271), False)
            assert total(cls, True) == (None, None, True)
        assert total("Class A Common Stock", False) == (None, None, True)

    def test_what_the_old_report_said_of_its_own_figure_is_not_said_of_the_lists(self):
        """"Less than 5 %" is no number, and a count against its own percent is in no sum; the list's count is one."""
        for mark in ("stake_is_upper_bound", "count_contradicts_percent"):
            s = _summary_with_views([_owner("s", _listed(**{mark: True}))], None, False)
            assert (s["disclosed_pct"], s["views"][sv.OWNERSHIP]["disclosed_pct"]) == (4.9729, 4.9729)
            assert _summary_with_views([_owner("s", _rel(5.0, **{mark: True}))], None, False)["disclosed_pct"] != 5.0

    def test_a_part_too_small_for_a_percentage_hides_nothing(self):
        s = _summary_with_views([_owner("s", _listed(None, 12)), _owner("b", _rel(7.0, cls="Common Stock"))], None, False)
        for reading in (s, *s["views"].values()):
            assert (reading["disclosed_pct"], reading["unknown_owners"], reading["free_float_pct"]) == (7.0, 0, 93.0)


CLASS_C = {"class": "Class C Capital Stock, par value $0.0001 per share", "shares": 12853905, "percent": 7.2252,
           "day": "2026-09-30", "url": "https://www.sec.gov/list"}


def _beside(*rows, filed=13.0, company=8.0851, shares=5379613, cls="Class A Common Stock", **kw):
    """Capital World on Zillow: 5,379,613 Class A by its statement, and by its list 12,853,905 Class C."""
    return _rel(filed, company, cls=cls, shares=shares, other_classes=other_classes.encode([*(rows or [CLASS_C])]), **kw)


class TestTheOtherClassesOfShares:
    """Findings item 474: a statement is about one class, and the holder's own list names what it has of another."""
    BOTH = [{"name": "Class A", "pct": 13.0, "shares": 5379613},
            {"name": "Class C", "pct": 7.2252, "shares": 12853905, "day": "2026-09-30", "url": "https://www.sec.gov/list"}]

    def test_the_share_of_the_company_says_what_it_is_made_of(self):
        v = sv.views(_beside(), True, True)
        assert v[sv.OWNERSHIP] == {"pct": 8.0851, "basis": "company", "type": "minority", "classes": self.BOTH}
        assert v[sv.VOTING] == {"pct": None, "basis": None, "type": "minority"}

    def test_both_are_named_where_they_make_no_share_of_the_company(self):
        """Biglari's two are not worth the same a share."""
        v = sv.views(_beside(company=None), True, True)[sv.OWNERSHIP]
        assert (v["pct"], v["basis"], v["of_class"], v["classes"]) == (13.0, "filed", {"name": "Class A"}, self.BOTH)

    def test_the_list_tells_which_class_the_statement_is_about(self):
        """Vanguard writes "Common Stock" of Alphabet's Class A."""
        own = {"class": "Class A Common Stock, $0.001 par value", "own": True}
        v = sv.views(_beside(own, CLASS_C, cls="Common Stock", company=None), True, True)[sv.OWNERSHIP]
        assert v["of_class"] == {"name": "Class A"} and [c["name"] for c in v["classes"]] == ["Class A", "Class C"]
        assert sv.views(_beside(own, cls=None, company=None), True, True)[sv.OWNERSHIP]["of_class"] == {"name": "Class A"}

    def test_a_list_that_names_none_of_another_class_adds_no_line(self):
        v = sv.views(_beside({**CLASS_C, "shares": 0, "percent": None}, company=2.3854), True, True)[sv.OWNERSHIP]
        assert v == {"pct": 2.3854, "basis": "company", "type": "minority"}

    @pytest.mark.parametrize("rel, at_least", [
        (_rel(13.0, 2.3854, company_partial=True), True), (_rel(13.0, 2.3854), False),
        (_rel(13.0, None, company_partial=True), False),                                     # of one class it is what was filed
        (_listed(own_list_partial=True), True), (_listed(company_partial=True), False),
        (_rel(13.0, 2.3854, own_list_partial=True), False)])
    def test_at_least(self, rel, at_least):
        v = sv.views(rel, True, True)
        assert v[sv.OWNERSHIP].get("partial", False) is at_least and "partial" not in v[sv.VOTING]
        total = _summary_with_views([_owner("a", rel), _owner("b", dict(CONIFER))], None, True)["views"]
        assert (total[sv.OWNERSHIP]["partial_owners"], total[sv.VOTING]["partial_owners"]) == (int(at_least), 0)

    def test_so_are_the_votes_where_they_are_the_same_figure(self):
        assert sv.views(_listed(own_list_partial=True), False)[sv.VOTING]["partial"] is True

    def test_on_a_past_date_nothing_is_known_of_them(self):
        v = sv.views(_beside({"class": "Class A Common Stock", "own": True}, CLASS_C, cls="Common Stock", stake_as_of="2026-06-30",
                             company_partial=True), True, True)[sv.OWNERSHIP]
        assert v == {"pct": 13.0, "basis": "filed", "type": "minority"}

    def test_the_sum_takes_the_held_shares_of_all_of_them(self):
        """4,000,000 of its 5,379,613 Class A are issued: with its Class C 16,853,905 of the 225,520,654 there are, less the
        1,379,613 that are to come."""
        rel = _beside(held_shares=4_000_000, held_percent=9.6622)
        [o] = sv.as_read([_owner("a", rel)], sv.OWNERSHIP, True)
        assert o["relationship"]["stake_percent"] == pytest.approx(100 * 16_853_905 / (225_520_654 - 1_379_613), abs=0.001)

    def test_one_by_another_statement_of_the_holder(self):
        """Findings item 375: John C. Malone has a Schedule 13D on each of two classes of Liberty Live."""
        series_b = {"class": "Series B Liberty Live Group Common Stock", "shares": 2_465_003, "percent": 97.4, "day": "2025-12-15",
                    "url": "https://www.sec.gov/b0", "form": "13D"}
        live = {"cls": "Series A Liberty Live Group Common Stock", "company": 3.54}
        said = {"name": "Series B", "pct": 97.4, "shares": 2_465_003, "day": "2025-12-15", "url": "https://www.sec.gov/b0", "form": "13D"}
        assert sv.views(_beside(series_b, **live), True, True)[sv.OWNERSHIP]["classes"][1:] == [said]
        # shares the first count has too are named, and not added again
        twice = _beside({**series_b, "counted": True}, held_shares=4_000_000, held_percent=9.6622, **live)
        assert sv.views(twice, True, True)[sv.OWNERSHIP]["classes"][1:] == [{**said, "counted": True}]
        assert sv._held_for_sum(twice, sv.views(twice, True, True)[sv.OWNERSHIP]) == pytest.approx(3.54 * 4_000_000 / 5_379_613, abs=0.05)

    def test_the_text_of_the_edge_does_not_reach_the_reader(self):
        rel = sv.attach(_beside(), True, True)
        assert other_classes.PROP not in rel and rel["views"][sv.OWNERSHIP]["classes"] == self.BOTH
        s = _summary_with_views([_owner("a", rel), _owner("b", dict(CONIFER))], None, True)["views"][sv.OWNERSHIP]
        assert s["disclosed_pct"] == pytest.approx(8.0851 + 2.66)


class TestSeveralClasses:
    def test_the_node_says_so(self):
        assert sv.is_multi_class({"share_classes": 2}) is True
        assert sv.is_multi_class({"share_classes": 1}) is False
        assert sv.is_multi_class({}) is False and sv.is_multi_class(None) is False

    def test_the_companys_own_table_says_so(self):
        # Expedia: one count on its cover for its holders' common stock, and BlackRock's 8.7 % are 5.9 % of the votes
        assert sv.is_multi_class({"votes_by_class": True}) is True
        assert sv.is_multi_class({"votes_by_class": None, "share_classes": None}) is False

    def test_a_holding_with_a_company_wide_share_says_so_for_an_unmarked_node(self):
        assert sv.is_multi_class({}, [_rel(7.3), CONIFER]) is True
        assert sv.is_multi_class({}, [_rel(7.3)]) is False

    def test_several_votes_are_not_yet_several_counted_classes(self):
        assert sv.classes_of({"share_classes": 3}) == (True, True) == sv.classes_of({}, [_rel(7.3), CONIFER])
        assert sv.classes_of({"votes_by_class": True, "share_classes": 1}) == (True, False)
        assert sv.classes_of(None) == (False, False)


class TestTheSums:
    def _views(self, owners, multi=True):
        return _summary_with_views(owners, None, multi)

    def test_the_filed_sum_stays_what_the_filings_add_up_to(self):
        s = self._views([_owner("b", dict(BRADBURY)), _owner("g", dict(BENNETT)), _owner("c", dict(CONIFER))])
        assert (s["disclosed_pct"], s["exceeds_100"]) == (128.6, True)
        assert s == {**_ownership_summary([_owner("b", dict(BRADBURY)), _owner("g", dict(BENNETT)),
                                           _owner("c", dict(CONIFER))], None), "views": s["views"]}

    def test_the_ownership_reading_adds_the_shares_of_the_whole_company(self):
        v = self._views([_owner("b", dict(BRADBURY)), _owner("g", dict(BENNETT)), _owner("c", dict(CONIFER))])["views"]
        o = v[sv.OWNERSHIP]
        assert (o["disclosed_pct"], o["exceeds_100"], o["multi_class"], o["unknown_owners"]) == (86.18, False, False, 0)
        assert o["free_float_pct"] == pytest.approx(13.82)
        assert "by_class" not in o

    def test_a_holder_with_only_a_filed_class_percentage_leaves_no_ownership_total(self):
        # Warner Music's table rows: a percentage of Class B and no count
        owners = [_owner("b", dict(BRADBURY)), _owner("t", _rel(33.3, cls="Class B"))]
        o = self._views(owners)["views"][sv.OWNERSHIP]
        assert (o["disclosed_pct"], o["multi_class"], o["free_float_pct"], o["exceeds_100"]) == (None, True, None, False)
        assert o["one_class"] is False

    @pytest.mark.parametrize("percents, over", [((24.3,), None), ((79.0, 8.1), None), ((79.0, 30.0), 109.0)])
    def test_what_is_left_of_one_class_is_not_what_is_left_of_the_company(self, percents, over):
        # Brandes' 24.3 % of Grifols' Class B read "free float 75.7 %"
        owners = [_owner(str(p), _rel(p, cls="Class B shares")) for p in percents]
        s = self._views(owners)
        o = s["views"][sv.OWNERSHIP]
        assert (o["disclosed_pct"], o["free_float_pct"], o["one_class"], o["multi_class"]) == (None, None, True, False)
        assert (o["exceeds_100"], o["exceeds_pct"], o["exceeds_class"]) == (over is not None, over, over and "Class B shares")
        # what the filings add up to stays, and so do the votes, which nobody states here
        assert (s["disclosed_pct"], s["one_class"]) == (sum(percents), False)
        assert s["views"][sv.VOTING]["one_class"] is False

    def test_a_dimmed_holders_class_leaves_no_free_float_and_changes_no_total(self):
        old = _owner("f", {**_rel(9.8, cls="Class A Ordinary Shares"), "stale": True})
        alone = self._views([old])["views"][sv.OWNERSHIP]
        assert (alone["free_float_pct"], alone["one_class"], alone["stale_owners"]) == (None, False, 1)
        beside = self._views([old, _owner("g", dict(BENNETT))])["views"][sv.OWNERSHIP]
        assert (beside["disclosed_pct"], beside["free_float_pct"], beside["one_class"]) == (8.35, None, False)

    def test_a_percentage_that_is_of_every_share_leaves_a_free_float(self):
        # certificates on shares of both classes, and a table row that names none: nobody says "of one class"
        for title in ("Ordinary Participation Certificates", None):
            o = self._views([_owner("x", _rel(9.7, cls=title))])["views"][sv.OWNERSHIP]
            assert (o["disclosed_pct"], o["free_float_pct"], o["one_class"]) == (9.7, 90.3, False)

    def test_an_unnamed_filed_percentage_beside_company_wide_shares_is_another_denominator_too(self):
        owners = [_owner("b", dict(BRADBURY)), _owner("t", _rel(33.3, cls=None))]
        assert self._views(owners)["views"][sv.OWNERSHIP]["disclosed_pct"] is None

    def test_filed_percentages_alone_add_up_as_they_always_did(self):
        owners = [_owner("x", _rel(40.0, cls="Common Stock")), _owner("y", _rel(30.0, cls="Common Stock"))]
        v = self._views(owners, multi=False)["views"]
        assert v[sv.OWNERSHIP]["disclosed_pct"] == 70.0 and v[sv.OWNERSHIP]["free_float_pct"] == 30.0
        # one class: the vote is the same reading
        assert v[sv.VOTING]["disclosed_pct"] == 70.0 and v[sv.VOTING]["unknown_owners"] == 0

    def test_with_one_class_of_shares_every_percentage_is_of_it(self):
        """Findings item 489 — Weyerhaeuser's holders call its one class "Common Stock" and "REIT"."""
        owners = [_owner("a", _rel(12.0, cls="Common Stock")), _owner("b", _rel(9.0, cls="COM")),
                  _owner("c", _rel(4.0, cls="REIT")), _owner("d", _rel(2.5, cls=None))]
        s = self._views(owners, multi=False)
        o = s["views"][sv.OWNERSHIP]
        assert (o["disclosed_pct"], o["free_float_pct"], o["multi_class"]) == (27.5, 72.5, False)
        # the sum of the filings goes by their titles, and so does a company that counts several classes
        assert (s["disclosed_pct"], s["multi_class"]) == (None, True)
        assert self._views(owners)["views"][sv.OWNERSHIP]["multi_class"] is True

    def test_two_letters_are_two_classes_though_nobody_has_counted_them(self):
        owners = [_owner("a", _rel(60.0, cls="Class A Common Stock")), _owner("c", _rel(5.0, cls="Common Stock"))]
        o = self._views(owners, multi=False)["views"][sv.OWNERSHIP]
        assert (o["disclosed_pct"], o["multi_class"]) == (65.0, False)           # Pitney Bowes: one of them says "Class A"
        o = self._views([*owners, _owner("b", _rel(60.0, cls="Class B"))], multi=False)["views"][sv.OWNERSHIP]
        assert (o["disclosed_pct"], o["multi_class"], o["exceeds_100"]) == (None, True, False)
        # what names no letter is over 100 % of the company, not of a security called so
        over = [_owner("x", _rel(70.0, cls="Common Stock")), _owner("y", _rel(45.0, cls="COM"))]
        o = self._views([*over, _owner("a", _rel(5.0, cls="Class A")), _owner("b", _rel(5.0, cls="Class B"))], multi=False)["views"][sv.OWNERSHIP]
        assert (o["multi_class"], o["exceeds_100"], o["exceeds_pct"], o["exceeds_class"]) == (True, True, 115.0, None)

    def test_an_old_statement_about_another_class_leaves_no_free_float(self):
        """América Móvil has had one class since 2023; Brandes' last report is about its L shares."""
        old = _owner("brandes", {**_rel(8.3, cls="Class L Shares"), "stale": True})
        today = [_owner("a", _rel(30.0, cls="Series B Shares")), _owner("b", _rel(10.0, cls="Common Stock"))]
        o = self._views([*today, old], multi=False)["views"][sv.OWNERSHIP]
        assert (o["disclosed_pct"], o["multi_class"], o["free_float_pct"], o["stale_owners"]) == (40.0, False, None, 1)
        # where no statement that stands names a letter, the old one is of the class there is
        o = self._views([today[1], old], multi=False)["views"][sv.OWNERSHIP]
        assert (o["disclosed_pct"], o["free_float_pct"]) == (10.0, 81.7)

    def test_a_preferred_issues_letter_is_no_class_of_the_shares(self):
        owners = [_owner("a", _rel(40.0, cls="Class A Common Stock")), _owner("b", _rel(9.0, cls="COM")),
                  _owner("p", _rel(76.0, cls="Series B Preferred Stock", security_kind="preferred"))]
        o = self._views(owners, multi=False)["views"][sv.OWNERSHIP]
        assert (o["disclosed_pct"], o["multi_class"], o["other_security_owners"]) == (49.0, False, 1)

    def test_over_100_of_the_one_class_is_the_companys_total(self):
        owners = [_owner("a", _rel(70.0, cls="Common Stock")), _owner("b", _rel(45.0, cls="COM"))]
        o = self._views(owners, multi=False)["views"][sv.OWNERSHIP]
        assert (o["disclosed_pct"], o["exceeds_100"], o["exceeds_pct"], o["exceeds_class"]) == (115.0, True, 115.0, None)

    def test_shares_counted_in_a_row_that_names_the_class_otherwise(self):
        owners = [_owner("outer", _rel(20.0, cls="Common Stock")),
                  _owner("inner", {**_rel(5.0, cls="COM"), "counted_in": "outer", "counted_in_extent": "full"})]
        o = self._views(owners, multi=False)["views"][sv.OWNERSHIP]
        assert (o["disclosed_pct"], o["counted_in"]) == (20.0, [{"owner": "inner", "in": "outer"}])

    def test_company_wide_shares_over_100_are_still_a_conflict_and_are_the_companys_total(self):
        owners = [_owner("x", _rel(90.0, 70.0)), _owner("y", _rel(80.0, 45.0))]
        o = self._views(owners)["views"][sv.OWNERSHIP]
        assert (o["exceeds_100"], o["exceeds_pct"], o["exceeds_class"]) == (True, 115.0, None)

    def test_company_wide_shares_of_different_classes_are_one_denominator(self):
        # a Class A holder and a Class B holder, each over every share of the company
        owners = [_owner("a", _rel(15.0, 2.66, cls="Class A Common Stock")), _owner("b", _rel(90.0, 75.17, cls="Class B"))]
        o = self._views(owners)["views"][sv.OWNERSHIP]
        assert (o["disclosed_pct"], o["multi_class"]) == (77.83, False)

    def test_stated_votes_of_holders_of_different_classes_are_one_denominator(self):
        owners = [_owner("a", _rel(15.0, 2.66, 3.0, cls="Class A Common Stock")), _owner("b", _rel(90.0, 75.17, 88.0, cls="Class B"))]
        v = self._views(owners)["views"][sv.VOTING]
        assert (v["disclosed_pct"], v["multi_class"], v["free_float_pct"]) == (91.0, False, 9.0)

    def test_company_wide_shares_over_100_beside_a_filed_class_percentage_name_no_security(self):
        # no total (two denominators) — and the conflict is the company-wide shares', not "a class's"
        owners = [_owner("x", _rel(90.0, 70.0)), _owner("y", _rel(80.0, 45.0)), _owner("t", _rel(33.3, cls="Class B"))]
        o = self._views(owners)["views"][sv.OWNERSHIP]
        assert (o["disclosed_pct"], o["exceeds_100"], o["exceeds_pct"], o["exceeds_class"]) == (None, True, 115.0, None)

    def test_the_voting_reading_adds_the_stated_voting_power(self):
        v = self._views([_owner("b", dict(BRADBURY)), _owner("g", dict(BENNETT))])["views"][sv.VOTING]
        assert (v["disclosed_pct"], v["unknown_owners"], v["free_float_pct"], v["exceeds_100"]) == (98.0, 0, 2.0, False)

    def test_a_holder_without_a_voting_number_makes_the_voting_reading_partial(self):
        v = self._views([_owner("b", dict(BRADBURY)), _owner("g", dict(BENNETT)),
                         _owner("c", dict(CONIFER))])["views"][sv.VOTING]
        assert (v["disclosed_pct"], v["unknown_owners"], v["free_float_pct"]) == (98.0, 1, None)

    def test_a_blocs_figure_is_added_once_on_the_group_not_on_its_members(self):
        bloc = _rel(None, bloc=52.3, otype="controlling")
        owners = [_group("grp", dict(bloc)), _owner("m1", dict(bloc)), _owner("m2", dict(bloc)), _owner("f", _rel(6.0))]
        v = self._views(owners, multi=False)["views"][sv.VOTING]
        # parties the group does not name: what they vote on their own nobody says
        assert (v["disclosed_pct"], v["exceeds_100"], v["unknown_owners"]) == (58.3, False, 2)

    def test_a_party_of_a_listed_group_is_counted_in_it(self):
        """Altria holds 8.1 % of AB InBev and votes 51.9 % in the bloc: beside the bloc's own 52.3 % that is
        nothing more, and nothing unknown either."""
        owners = [_group("grp", _rel(None, bloc=52.3), "BRC S.a.R.L.", ("ALTRIA GROUP, INC.", "764180")),
                  _owner("altria", _rel(8.1, bloc=51.9), name="ALTRIA GROUP, INC.", sec_cik="0000764180"),
                  _owner("brc", _rel(None, bloc=52.3), name="BRC S.a.R.L."), _owner("f", _rel(6.0), name="Fidelity")]
        v = self._views(owners, multi=False)["views"][sv.VOTING]
        assert (v["disclosed_pct"], v["unknown_owners"]) == (58.3, 0)
        assert v["counted_in"] == [{"owner": "altria", "in": "grp"}, {"owner": "brc", "in": "grp"}]
        # … and so it is where the shares are added: what the group reports is its parties' together
        o = self._views(owners, multi=False)["views"][sv.OWNERSHIP]
        assert (o["disclosed_pct"], o["unknown_owners"], o["free_float_pct"]) == (58.3, 0, 41.7)
        assert o["counted_in"] == v["counted_in"]

    #: América Móvil: the family's group, whose cover has "Patrick Slim Domit", and a holding of
    #: the same person's own under the name EDGAR's record made, with the family's 51 % on it
    SLIM = [_group("grp", _rel(None, bloc=51.0), "Carlos Slim Helu", "Patrick Slim Domit"),
            _owner("patrick", _rel(None, bloc=51.0), "person", full_name="Domit Patrick Slim"),
            _owner("hajj", _rel(49.49), "person", full_name="Daniel Hajj")]

    def test_a_party_is_known_by_its_node_whatever_name_it_stands_under(self):
        """Findings item 399: 102.56 % of América Móvil's votes, with the family's block added twice."""
        v = _summary_with_views(self.SLIM, None, False, {"grp": {"carlos", "patrick"}})["views"][sv.VOTING]
        assert (v["disclosed_pct"], v["unknown_owners"]) == (100.49, 0)
        assert v["counted_in"] == [{"owner": "patrick", "in": "grp"}]

    @pytest.mark.parametrize("parties", [None, {}, {"grp": set()}, {"another group": {"patrick"}}, {"grp": {"carlos"}}])
    def test_who_is_no_party_of_the_group_is_not_counted_in_it(self, parties):
        v = _summary_with_views(self.SLIM, None, False, parties)["views"][sv.VOTING]
        assert v["counted_in"] == [] and v["unknown_owners"] == 1       # a bloc's figure, and nobody says whose

    def test_two_groups_with_one_party_among_them_are_one_familys(self):
        owners = [_group("b", _rel(None, votes=30.0), "Norman D. Schwartz"), _group("a", _rel(None, votes=30.0), "Schwartz Norman")]
        shared = {"b": {"norman", "raven"}, "a": {"norman"}}
        assert _summary_with_views(owners, None, True, shared)["views"][sv.VOTING]["disclosed_pct"] == 30.0
        apart = {"b": {"norman", "raven"}, "a": {"somebody"}}
        assert _summary_with_views(owners, None, True, apart)["views"][sv.VOTING]["disclosed_pct"] == 60.0

    def test_the_parties_change_the_readings_alone_and_are_not_in_the_answer(self):
        with_them = _summary_with_views(self.SLIM, None, False, {"grp": {"carlos", "patrick"}})
        without = _summary_with_views(self.SLIM, None, False)
        assert {**with_them, "views": None} == {**without, "views": None}
        # a party nobody states a figure for is in its group's, and else an owner of an unknown part
        assert [s["views"][sv.OWNERSHIP]["unknown_owners"] for s in (with_them, without)] == [0, 1]
        assert "carlos" not in str(with_them)

    def test_the_groups_whose_parties_are_asked_for(self):
        assert sv.filing_groups(self.SLIM) == ["grp"] and sv.filing_groups([]) == []

    def test_a_party_that_votes_more_than_its_group_is_added(self):
        owners = [_group("grp", _rel(None, votes=3.8), "Scott Hart"), _owner("hart", _rel(9.0, votes=9.0), full_name="Scott Hart")]
        assert self._views(owners)["views"][sv.VOTING]["disclosed_pct"] == 12.8

    def test_a_familys_two_statements_state_its_votes_once(self):
        """Bio-Rad: one statement for 97.2 % of Class B, one for 10.5 % of Class A; the table: 72.3 % of the votes."""
        owners = [_group("b", _rel(None, bloc=97.2, votes=72.3, cls="Class B Common Stock"), "Norman D. Schwartz", "Blue Raven Partners, L.P."),
                  _group("a", _rel(None, bloc=10.5, votes=72.3), "Norman D. Schwartz"), _owner("f", _rel(3.5, votes=1.1))]
        v = self._views(owners)["views"][sv.VOTING]
        assert (v["disclosed_pct"], v["exceeds_100"], v["unknown_owners"]) == (73.4, False, 0)
        assert v["counted_in"] == [{"owner": "a", "in": "b"}]

    def test_a_family_below_half_of_the_votes_is_known_by_its_parties(self):
        owners = [_group("b", _rel(None, votes=30.0), "Norman D. Schwartz", "Alice N. Schwartz"), _group("a", _rel(None, votes=30.0), "Alice N. Schwartz")]
        assert self._views(owners)["views"][sv.VOTING]["disclosed_pct"] == 30.0

    def test_a_partys_own_stated_votes_are_added_though_its_statement_gives_the_blocs(self):
        """Its group is not listed: the bloc's 52.3 % is in no sum, the 12 % the company's table states of it are."""
        v = self._views([_owner("x", _rel(None, bloc=52.3, votes=12.0)), _owner("f", _rel(6.0, votes=2.0))])["views"][sv.VOTING]
        assert (v["disclosed_pct"], v["unknown_owners"]) == (14.0, 0)

    def test_one_block_stated_for_two_groups_is_added_once(self):
        """TKO: Endeavor's group and Silver Lake's, 63.9 % each — more than there is."""
        owners = [_group("edr", _rel(None, bloc=62.6, votes=63.9), "Endeavor Group Holdings, Inc."), _group("sl", _rel(None, bloc=61.7, votes=63.9), "Silver Lake West VoteCo, L.L.C.")]
        assert self._views(owners)["views"][sv.VOTING]["disclosed_pct"] == 63.9

    def test_two_groups_of_strangers_with_one_small_figure_are_both_added(self):
        owners = [_group("x", _rel(None, votes=3.0), "Alpha Partners LP"), _group("y", _rel(None, votes=3.0), "Beta Capital LLC")]
        assert self._views(owners)["views"][sv.VOTING]["disclosed_pct"] == 6.0

    def test_groups_whose_votes_nobody_states_leave_no_votes_total(self):
        """Symbotic: four groups' percentages of the Class A stock made 125.5 % of the votes."""
        owners = [_group(str(i), _rel(None, bloc=b)) for i, b in enumerate((58.2, 30.4, 29.0, 7.9))]
        v = self._views(owners)["views"][sv.VOTING]
        assert (v["disclosed_pct"], v["exceeds_100"], v["unknown_owners"]) == (None, False, 4)

    def test_votes_a_register_states_without_a_stake_are_votes(self):
        """A UK PSC with voting rights and no shares: the figure is its own, no bloc's."""
        owners = [_owner("p", _rel(None, votes=25.0)), _owner("q", _rel(50.0, votes=50.0))]
        assert self._views(owners, multi=False)["views"][sv.VOTING]["disclosed_pct"] == 75.0

    def test_a_stale_holding_is_left_out_of_a_reading_as_of_the_filed_sum(self):
        owners = [_owner("b", dict(BRADBURY)), _owner("old", {**_rel(9.0, 4.0), "stale": True})]
        o = self._views(owners)["views"][sv.OWNERSHIP]
        assert (o["disclosed_pct"], o["stale_owners"], o["stale_pct"]) == (75.17, 1, 4.0)

    def test_shares_counted_in_anothers_row_are_left_out_by_their_company_wide_share(self):
        inner = {**_rel(33.3, 20.0, cls="Class B"), "counted_in": "outer", "counted_in_extent": "full"}
        owners = [_owner("outer", _rel(99.3, 60.0, cls="Class B")), _owner("inner", inner)]
        o = self._views(owners)["views"][sv.OWNERSHIP]
        assert o["disclosed_pct"] == 60.0 and o["counted_in"] == [{"owner": "inner", "in": "outer"}]

    def test_the_readings_carry_no_class_buckets(self):
        v = self._views([_owner("b", dict(BRADBURY))])["views"]
        assert all("by_class" not in v[k] for k in sv.VIEWS)


class TestAFilingGroupsHolding:
    """Findings item 394: what the parties of a joint 13D report together is a holding like another."""

    def test_it_is_what_the_parties_hold_together(self):
        """Eve Holding: Embraer's 71.9 %, which stood in the reading of the votes alone."""
        rel = _rel(None, bloc=71.9, otype="majority")
        assert sv.views(rel, False, group=True) == {
            sv.OWNERSHIP: {"pct": 71.9, "basis": "filed", "type": "majority"}, sv.VOTING: {"pct": 71.9, "basis": "bloc", "type": "majority"}}
        # on the holding of a party it says nothing of what the party owns
        assert sv.views(rel, False)[sv.OWNERSHIP] == {"pct": None, "basis": None, "type": "majority"}

    def test_shares_of_others_it_votes_are_not_its_own(self):
        """AB InBev's nine vote 1,031,561,286 shares and can sell 769,576,631: the rest is Altria's and Bevco's."""
        v = sv.views(_rel(None, bloc=52.3, otype="majority", voting_shares=1_031_561_286.0, shares=769_576_631.0), False, group=True)
        assert (v[sv.OWNERSHIP]["pct"], v[sv.OWNERSHIP]["type"]) == (39.0174, "controlling")
        assert (v[sv.VOTING]["pct"], v[sv.VOTING]["type"]) == (52.3, "majority")
        # what its parties can sell beyond the bloc is in nobody's percentage
        assert owned_together({"bloc_percent": 10.0, "voting_shares": 100.0, "shares": 120.0}) == (100.0, 10.0)

    def test_who_is_no_party_has_its_own_stake_beside_it(self):
        """Altria signs no statement with AB InBev's nine: its 8.1 % are its own, and the bloc it votes with is theirs."""
        owners = [_group("grp", _rel(None, bloc=52.3, voting_shares=1000.0, shares=750.0), "Alpha LP"), _owner("altria", _rel(8.1, bloc=51.9))]
        v = self._read(owners)
        assert [v[view]["disclosed_pct"] for view in (sv.OWNERSHIP, sv.VOTING)] == [47.325, 52.3]

    def test_its_share_of_the_whole_company_stands_before_its_part_of_one_class(self):
        rel = _rel(None, 17.6, bloc=97.2, votes=72.3, cls="Class B Common Stock")
        v = sv.views(rel, True, True, group=True)
        assert (v[sv.OWNERSHIP]["pct"], v[sv.OWNERSHIP]["basis"], v[sv.VOTING]["pct"]) == (17.6, "company", 72.3)
        # … and where nobody could divide its count, the class is named
        v = sv.views({**rel, "company_percent": None, "filing_type": "13D/A"}, True, True, group=True)[sv.OWNERSHIP]
        assert (v["pct"], v["basis"], v["of_class"]) == (97.2, "filed", {"name": "Class B"})

    def test_on_a_past_date_it_is_what_the_statement_said(self):
        v = sv.views({**_rel(None, 17.6, bloc=97.2), "stake_as_of": "2026-05-01"}, True, group=True)[sv.OWNERSHIP]
        assert (v["pct"], v["basis"]) == (97.2, "filed")

    def test_the_readings_on_its_relationship_are_the_same(self):
        rel = _rel(None, bloc=30.0)
        assert sv.attach(rel, False, group=True)["views"] == sv.views(_rel(None, bloc=30.0), False, group=True)

    # ── its parties beside it ───────────────────────────────────────────────

    def _read(self, owners, controlled=None, multi=False, parties=None):
        return _summary_with_views(owners, controlled, multi, parties)["views"]

    def test_a_company_one_of_its_parties_controls_is_counted_in_it(self):
        """Innovex: Amberjack's group reports what its companies hold, each with a line of its own."""
        owners = [_group("grp", _rel(None, bloc=44.3, cls=None)), _owner("vehicle", _rel(12.0, cls=None)), _owner("f", _rel(6.0, cls=None))]
        parties = {"grp": {"parent"}}
        for view in sv.VIEWS:
            assert self._read(owners, {"vehicle": {"parent"}}, parties=parties)[view]["disclosed_pct"] == 50.3
            for stranger in ({"vehicle": {"somebody"}}, {"f2": {"parent"}}, {}):
                assert self._read(owners, stranger, parties=parties)[view]["disclosed_pct"] == 62.3

    def test_a_party_without_a_figure_hides_no_part_of_the_company(self):
        """Lachlan Murdoch beside Cruden's group at News Corp: nothing is unknown, the group's line says it."""
        owners = [_group("grp", _rel(None, bloc=34.0), "Lachlan K. Murdoch"), _owner("lachlan", _rel(None, cls=None), full_name="Lachlan K. Murdoch")]
        v = self._read(owners)[sv.OWNERSHIP]
        assert (v["unknown_owners"], v["free_float_pct"]) == (0, 66.0) and v["counted_in"] == [{"owner": "lachlan", "in": "grp"}]

    def test_a_party_whose_list_calls_the_shares_by_another_name_is_in_it(self):
        """"COM" in a manager's 13F, "Common Stock" on the group's cover — and another letter's shares are others."""
        def read(title, cover):
            return self._read([_group("grp", _rel(None, bloc=20.0, cls=cover), "Alpha LP"),
                               _owner("alpha", _rel(19.0, cls=title), name="Alpha LP")], multi=True)[sv.OWNERSHIP]
        v = read("COM", "Common Stock")
        assert (v["disclosed_pct"], v["counted_in"]) == (20.0, [{"owner": "alpha", "in": "grp"}])
        v = read("Class B Common Stock", "Class A Common Stock")
        assert (v["disclosed_pct"], v["counted_in"]) == (None, [])

    def test_a_dimmed_groups_class_leaves_the_total_as_it_is(self):
        """The New York Times: a family agreement of 2018 is in no sum any more, and a party's share of the whole
        company took the class on its cover. Two securities then, and the company had no total."""
        owners = [_group("grp", {**_rel(None, bloc=4.9), "stale": True}, "Alex Example"),
                  _owner("alex", _rel(0.99, 0.98), full_name="Alex Example"), _owner("f", _rel(9.5, 9.4))]
        v = self._read(owners, multi=True)[sv.OWNERSHIP]
        assert (v["disclosed_pct"], v["multi_class"], v["stale_owners"]) == (10.38, False, 1)

    def test_what_a_party_holds_beyond_the_group_is_added(self):
        owners = [_group("grp", _rel(None, bloc=8.0), "Alpha LP"), _owner("alpha", _rel(11.0), name="Alpha LP")]
        v = self._read(owners)[sv.OWNERSHIP]
        assert (v["disclosed_pct"], v["counted_in"]) == (19.0, [])

    def test_a_partys_line_leaves_the_rest_of_the_company_known(self):
        """A holder seen through another owner hides what it has of its own, so the rest is unknown. A group's
        line speaks for all its parties, and nothing is hidden."""
        through = [_owner("parent", {**_rel(30.0), "filing_type": "13D"}), _owner("vehicle", _rel(10.0))]
        assert self._read(through, {"vehicle": {"parent"}})[sv.OWNERSHIP]["free_float_pct"] is None
        owners = [_group("grp", _rel(None, bloc=30.0), "Parent LLC"), _owner("parent", {**_rel(30.0), "filing_type": "13D"}, name="Parent LLC"),
                  _owner("vehicle", _rel(10.0))]
        v = self._read(owners, {"vehicle": {"parent"}}, parties={"grp": {"parent"}})[sv.OWNERSHIP]
        assert (v["disclosed_pct"], v["free_float_pct"]) == (30.0, 70.0)

    def test_two_statements_of_one_count_are_one_block(self):
        """TKO: 122,142,162 shares in Endeavor's statement and in Silver Lake's, 62.6 and 61.7 % of the class
        as each was filed."""
        def groups(second, **kw):
            return [_group("edr", _rel(None, bloc=62.6, voting_shares=122_142_162.0), "Endeavor Group Holdings, Inc."),
                    _group("sl", _rel(None, bloc=61.7, voting_shares=second), "Silver Lake West VoteCo, L.L.C.", **kw)]
        v = self._read(groups(122_142_162.0))[sv.OWNERSHIP]
        assert (v["disclosed_pct"], v["counted_in"]) == (62.6, [{"owner": "sl", "in": "edr"}])
        assert self._read(groups(120_000_000.0))[sv.OWNERSHIP]["exceeds_100"] is True

    def test_two_groups_whose_counts_nobody_read_are_two(self):
        owners = [_group(g, _rel(None, bloc=pct), "Alpha LP") for g, pct in (("a", 10.0), ("b", 20.0))]
        assert self._read(owners)[sv.OWNERSHIP]["disclosed_pct"] == 30.0

    def test_the_block_stands_on_the_statement_of_today(self):
        """Of two groups with one block the dimmed one is counted in the other, whichever reports the more."""
        old = _group("old", {**_rel(None, bloc=60.0, voting_shares=6_000.0), "stale": True}, "Alpha LP")
        now = _group("now", _rel(None, bloc=55.0, voting_shares=6_000.0), "Alpha LP")
        for owners in ([old, now], [now, old]):
            v = self._read(owners)[sv.OWNERSHIP]
            assert (v["disclosed_pct"], v["free_float_pct"]) == (55.0, 45.0)

    # ── one line per report ─────────────────────────────────────────────────

    URL = "https://www.sec.gov/Archives/edgar/data/%s/000119312526100001/0001193125-26-100001-index.htm"

    def _joint(self, kind, bloc, url):
        return {"owner": {"id": "grp", "type": "voting_group", "kind": kind}, "relationship": _rel(None, bloc=bloc, source_url=url)}

    def _filed(self, kind="joint_filing", bloc=45.0, url=URL % "927066", own=45.0):
        owners = [self._joint(kind, bloc, url), _owner("brk", _rel(own, source_url=self.URL % "1067983")), _owner("f", _rel(6.0, source_url=None)), _owner("g", _rel(5.0))]
        for o in owners:
            sv.attach(o["relationship"], False, group=sv.is_group(o))
        return [o["owner"]["id"] for o in one_line_per_report(owners)]

    def test_a_joint_filing_is_one_line(self):
        """DaVita: Berkshire's own line and its group's are the same statement, read on either side."""
        assert self._filed() == ["grp", "f", "g"]

    def test_who_agreed_on_their_votes_keeps_a_line_of_its_own(self):
        assert self._filed(kind="voting_pact") == ["grp", "brk", "f", "g"]

    def test_another_statement_of_the_same_holder_is_a_line(self):
        assert self._filed(url=(self.URL % "927066").replace("100001", "100002")) == ["grp", "brk", "f", "g"]
        assert self._filed(url=None) == ["grp", "brk", "f", "g"]

    def test_a_group_without_a_figure_takes_nobodys_line(self):
        assert self._filed(bloc=None) == ["grp", "brk", "f", "g"]

    def test_the_readings_add_up_the_lines_of_the_page(self):
        """A filer no group names as its party — its roster is another statement's — would be added beside it."""
        owners = [self._joint("joint_filing", 45.0, self.URL % "1"), _owner("brk", _rel(45.0, source_url=self.URL % "2"))]
        for o in owners:
            sv.attach(o["relationship"], False, group=sv.is_group(o))
        s = _summary_with_views(owners, None, False)
        assert [s["views"][v]["disclosed_pct"] for v in sv.VIEWS] == [45.0, 45.0]


class TestTheHeldSharesOfABeneficialCount:
    """Findings item 253, option B — Wolfspeed: Renesas files 39.9 %, of which
    16,852,372 shares (31.45 % of the class) are held and the rest come from
    its notes; CSS files 5.91 %, of which 50 shares are held. Each is shown as
    filed; the company's holders are added up with what they hold."""
    RENESAS = _rel(39.9, cls="Common Stock", shares=18_745_855, held_shares=16_852_372, held_percent=31.4516)
    CSS = _rel(5.91, cls="Common Stock", shares=3_036_553, held_shares=50, held_percent=None)
    T_ROWE = _rel(11.38, cls="Common Stock", shares=6_097_000)

    def _owners(self):
        return [_owner("renesas", dict(self.RENESAS)), _owner("css", dict(self.CSS)), _owner("trowe", dict(self.T_ROWE))]

    def test_the_holding_is_shown_as_filed_with_what_is_held_beside_it(self):
        v = sv.views(self.RENESAS, False)[sv.OWNERSHIP]
        assert (v["pct"], v["basis"], v["held"]) == (39.9, "filed", {"pct": 31.4516, "shares": 16_852_372})
        assert sv.views(self.CSS, False)[sv.OWNERSHIP]["held"] == {"pct": None, "shares": 50}
        assert "held" not in sv.views(self.T_ROWE, False)[sv.OWNERSHIP]

    def test_so_it_is_where_the_percentage_stands_for_the_votes(self):
        # one class, nothing stated: 39.9 % of the votes as filed, and what is not issued casts none
        v = sv.views(self.RENESAS, False)[sv.VOTING]
        assert (v["pct"], v["basis"], v["held"]) == (39.9, "ownership", {"pct": 31.4516, "shares": 16_852_372})
        assert "held" not in sv.views(self.T_ROWE, False)[sv.VOTING]

    @pytest.mark.parametrize("rel, multi_class, pct", [
        ({"voting_power_pct": 33.0}, False, 33.0),       # the votes the company states are the votes
        ({"voting_power_pct": 33.0}, True, 33.0),
        ({}, True, None),                                # … and with several classes there are none to say it of
    ])
    def test_beside_other_votes_they_say_nothing(self, rel, multi_class, pct):
        v = sv.views({**self.RENESAS, **rel}, multi_class)[sv.VOTING]
        assert v["pct"] == pct and "held" not in v

    def test_the_sum_takes_the_held_shares(self):
        s = _summary_with_views(self._owners(), None, False)
        assert s["disclosed_pct"] == pytest.approx(39.9 + 5.91 + 11.38)                 # what the filings add up to
        for view in sv.VIEWS:
            read = s["views"][view]
            assert read["disclosed_pct"] == pytest.approx(31.4516 + 0 + 11.38) and read["held_owners"] == 2, view

    def test_what_the_holders_own_list_says_is_counted_alike(self):
        """Slate Path files 9.99 % of Wolfspeed and lists 5,245,956 shares a month later (findings item 252)."""
        listed = dict(held_shares=5_245_956, held_percent=9.79, held_day="2026-09-30", held_url="https://www.sec.gov/list")
        rel = _rel(9.99, cls="Common Stock", shares=6_438_156, counts_unissued=True, **listed)
        said = {"pct": 9.79, "shares": 5_245_956, "day": "2026-09-30", "url": "https://www.sec.gov/list"}
        assert all(sv.views(rel, False)[view]["held"] == said for view in sv.VIEWS)
        s = _summary_with_views([_owner("slate", rel)], None, False)["views"][sv.OWNERSHIP]
        assert (s["disclosed_pct"], s["held_owners"], s["unissued_owners"]) == (9.79, 1, 0)
        gone = {**rel, "held_shares": 0, "held_percent": 0.0}
        assert _summary_with_views([_owner("janus", gone)], None, False)["views"][sv.OWNERSHIP]["disclosed_pct"] == 0

    @pytest.mark.parametrize("more, counted", [
        ({}, {sv.OWNERSHIP: 1, sv.VOTING: 1}),
        ({"voting_power_pct": 9.0}, {sv.OWNERSHIP: 1, sv.VOTING: 0}),                                # the company states the votes
        ({"stale": True}, {sv.OWNERSHIP: 0, sv.VOTING: 0}),                                          # in nobody's sum
        ({"own_list_day": "2026-09-30", "own_list_shares": 50, "own_list_percent": 0.1}, {sv.OWNERSHIP: 0, sv.VOTING: 0}),
        ({"counts_unissued": None}, {sv.OWNERSHIP: 0, sv.VOTING: 0}), ({"held_shares": 50}, {sv.OWNERSHIP: 0, sv.VOTING: 0})])
    def test_how_many_more_figures_may_count_shares_still_to_be_issued(self, more, counted):
        """What can lift a sum over 100 % is said where it is there (findings item 252)."""
        rel = _rel(9.99, cls="Common Stock", shares=6_438_156, **{"counts_unissued": True, **more})
        views = _summary_with_views([_owner("a", rel), *self._owners()], None, False)["views"]
        assert {view: s["unissued_owners"] for view, s in views.items()} == counted

    def test_a_filing_groups_figure_may_too(self):
        group = _group("g", _rel(None, cls="Common Stock", bloc=12.0, counts_unissued=True), ("Example One", "0000000001"))
        views = _summary_with_views([group], None, False)["views"]
        assert {view: (s["disclosed_pct"], s["unissued_owners"]) for view, s in views.items()} == {view: (12.0, 1) for view in sv.VIEWS}

    def test_and_is_added_with_what_its_parties_hold(self):
        """Findings item 491. Columbus McKinnon: CD&R's 42.5 % are preferred stock nobody has converted, and made a total of
        62.7 % with the other holders' 20.2. Such a share casts no vote either, in the group's figure as in a holder's."""
        nothing = _rel(None, cls="Common Stock", bloc=42.5, shares=21_231_422, held_shares=0, held_percent=None, counts_unissued=True)
        group, other = _group("g", nothing, ("Example One", "0000000001")), _owner("trowe", dict(self.T_ROWE))
        read = sv.views(nothing, False, group=True)
        assert [(read[v]["pct"], read[v]["basis"], read[v]["held"]) for v in sv.VIEWS] \
            == [(42.5, basis, {"pct": None, "shares": 0}) for basis in ("filed", "bloc")]
        views = _summary_with_views([group, other], None, False)["views"]
        assert {v: (s["disclosed_pct"], s["held_owners"], s["unissued_owners"]) for v, s in views.items()} == {v: (11.38, 1, 0) for v in sv.VIEWS}
        # … and nothing else that stands beside the ownership figure
        merged = sv.views({**nothing, "merger_percent": 44.0}, False, group=True)
        assert "merger" in merged[sv.OWNERSHIP] and merged[sv.VOTING]["held"] and "merger" not in merged[sv.VOTING]
        # the votes the company's table states are as it states them; a party's own share says nothing of its bloc's votes
        assert "held" not in sv.views({**nothing, "voting_power_pct": 40.0}, False, group=True)[sv.VOTING]
        assert "held" not in sv.views({**self.RENESAS, "bloc_percent": 50.0}, False)[sv.VOTING]

    def test_a_dimmed_holding_is_none_of_those_added_as_held(self):
        s = _summary_with_views([_owner("renesas", {**self.RENESAS, "stale": True}), _owner("css", dict(self.CSS))], None, False)
        assert [s["views"][view]["held_owners"] for view in sv.VIEWS] == [1, 1]

    def test_over_100_as_filed_and_under_it_as_held(self):
        owners = self._owners() + [_owner("x", _rel(45.0, cls="Common Stock"))]
        s = _summary_with_views(owners, None, False)
        assert s["exceeds_100"] and not any(s["views"][view]["exceeds_100"] for view in sv.VIEWS)

    def test_a_stated_vote_is_added_as_it_is_stated(self):
        [renesas, *_] = sv.as_read([_owner("renesas", {**self.RENESAS, "voting_power_pct": 33.0})], sv.VOTING, False)
        assert renesas["relationship"]["stake_percent"] == 33.0
        s = _summary_with_views([_owner("renesas", {**self.RENESAS, "voting_power_pct": 33.0})], None, False)
        assert s["views"][sv.VOTING]["held_owners"] == 0 and s["views"][sv.OWNERSHIP]["held_owners"] == 1

    def test_a_share_of_the_whole_company_counts_for_its_held_part(self):
        # a million of 4,750,000 issued shares and 250,000 still to come; 750,000 of those issued
        rel = _rel(40.0, company=20.0, shares=1_000_000, held_shares=750_000, held_percent=31.0)
        [o] = sv.as_read([_owner("a", rel)], sv.OWNERSHIP, True)
        assert o["relationship"]["stake_percent"] == 15.7895 and o["relationship"]["share_class"] == sv.WHOLE_COMPANY
        none = dict(rel, held_shares=0, held_percent=None)
        assert sv.as_read([_owner("a", none)], sv.OWNERSHIP, True)[0]["relationship"]["stake_percent"] == 0.0
        assert sv.as_read([_owner("a", dict(rel, held_shares=1_000_000))], sv.OWNERSHIP, True)[0]["relationship"]["stake_percent"] == 20.0

    def test_on_a_past_date_nothing_is_known_of_them(self):
        rel = dict(self.RENESAS, stake_as_of="2026-06-30")
        assert "held" not in sv.views(rel, False)[sv.OWNERSHIP]
        [o] = sv.as_read([_owner("renesas", rel)], sv.OWNERSHIP, False)
        assert o["relationship"]["stake_percent"] == 39.9

    def test_a_holding_without_a_percentage_gets_none_from_its_held_shares(self):
        rel = _rel(None, cls="Common Stock", held_shares=50, held_percent=None)
        assert "held" not in sv.views(rel, False)[sv.OWNERSHIP]
        [o] = sv.as_read([_owner("a", rel)], sv.OWNERSHIP, False)
        assert o["relationship"]["stake_percent"] is None


class TestTheEstimateAcrossAShareMerger:
    """Findings item 309 — MasterBrand after American Woodmark: BlackRock's statement from before the merger reads
    9.51 % of the merged company; with its 15.0 % of the target it holds about 15.08 %. Coliseum held the acquirer
    alone and filed after the merger."""
    BLACKROCK = _rel(9.5105, cls="Common Stock", merger_percent=15.08, merger_target_percent=15.0,
                     merger_target_name="AMERICAN WOODMARK CORP", merger_day="2026-05-28",
                     merger_source_url="https://www.sec.gov/amwd-index.htm")
    COLISEUM = _rel(6.485, cls="Common Stock")

    def _owners(self):
        return [_owner("blackrock", dict(self.BLACKROCK)), _owner("coliseum", dict(self.COLISEUM)),
                _owner("gates", _rel(8.4986, cls="Common Stock"))]

    def test_the_ownership_reading_is_the_estimate_with_what_it_stands_on(self):
        v = sv.views(self.BLACKROCK, False)[sv.OWNERSHIP]
        assert (v["pct"], v["basis"], v["type"]) == (15.08, "merger", "minority")
        assert v["merger"] == {"recalculated": 9.5105, "target_pct": 15.0, "target_name": "AMERICAN WOODMARK CORP",
                               "day": "2026-05-28", "source_url": "https://www.sec.gov/amwd-index.htm"}
        assert "merger" not in sv.views(self.COLISEUM, False)[sv.OWNERSHIP]

    def test_with_one_class_the_vote_follows_the_estimate_and_says_it_is_one(self):
        v = sv.views(self.BLACKROCK, False)[sv.VOTING]
        assert (v["pct"], v["basis"]) == (15.08, "ownership")
        assert v["merger"] == sv.views(self.BLACKROCK, False)[sv.OWNERSHIP]["merger"]
        assert "merger" not in sv.views(dict(self.BLACKROCK, voting_power_pct=15.0), False)[sv.VOTING]

    def test_the_sum_takes_the_estimate_and_says_how_many(self):
        s = _summary_with_views(self._owners(), None, False)
        assert s["disclosed_pct"] == pytest.approx(9.5105 + 6.485 + 8.4986, abs=0.01)   # the stored numbers
        for view in sv.VIEWS:
            read = s["views"][view]
            assert read["disclosed_pct"] == pytest.approx(15.08 + 6.485 + 8.4986, abs=0.01) and read["merger_owners"] == 1

    def test_a_share_of_the_whole_company_stands_before_it(self):
        v = sv.views(dict(self.BLACKROCK, company_percent=4.2), True)[sv.OWNERSHIP]
        assert (v["pct"], v["basis"]) == (4.2, "company") and "merger" not in v

    def test_on_a_past_date_nothing_is_estimated(self):
        v = sv.views(dict(self.BLACKROCK, stake_as_of="2026-03-31"), False)[sv.OWNERSHIP]
        assert (v["pct"], v["basis"]) == (9.5105, "filed") and "merger" not in v

    def test_an_estimate_without_a_stored_percentage_is_not_shown(self):
        v = sv.views(dict(self.BLACKROCK, stake_percent=None), False)[sv.OWNERSHIP]
        assert (v["pct"], v["basis"]) == (None, None) and "merger" not in v
