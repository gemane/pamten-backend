"""Real-ArcadeDB tests for section counts and the redundant shortcuts left out of them.

They are aggregations, which is the class of thing a mocked session cheerfully
accepts and a real database rejects. The counts also have to be *right*, not merely present: a number that disagrees with the list it
labels is worse than no number.
"""
import pytest

from app.routers.search import get_full_profile

pytestmark = pytest.mark.integration


def _company(it_db, eid: str, name: str) -> None:
    it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company'}})")


def _owns(it_db, parent: str, child: str, doi: str | None = None) -> None:
    marker = f", direct_or_indirect: '{doi}'" if doi else ""
    it_db.run_command(
        f"MATCH (a:Entity {{id: '{parent}'}}), (b:Entity {{id: '{child}'}}) "
        f"CREATE (a)-[:OWNS {{until: null, source_id: 's'{marker}}}]->(b)")


# ── Counts ────────────────────────────────────────────────────────────────────

def test_counts_report_the_true_total(it_db):
    _company(it_db, "p", "Parent")
    for i in range(7):
        _company(it_db, f"s{i}", f"Sub {i}")
        _owns(it_db, "p", f"s{i}")

    assert get_full_profile("p")["counts"]["subsidiaries"] == 7


def test_counts_are_independent_of_the_row_limit(it_db):
    """The whole reason they come from the server: an array length is a lower
    bound once the section is capped."""
    _company(it_db, "p", "Parent")
    for i in range(7):
        _company(it_db, f"s{i}", f"Sub {i}")
        _owns(it_db, "p", f"s{i}")

    profile = get_full_profile("p", limit=3)
    assert len(profile["subsidiaries"]) == 3      # the list is capped
    assert profile["counts"]["subsidiaries"] == 7  # the count is not


def test_duplicate_edges_count_once(it_db):
    """Re-imports leave duplicate OWNS edges — Johnson & Johnson had 236 edges to
    160 subsidiaries — so counting edges would print a number the list disagrees
    with."""
    _company(it_db, "p", "Parent")
    _company(it_db, "s", "Sub")
    _owns(it_db, "p", "s")
    _owns(it_db, "p", "s")

    profile = get_full_profile("p")
    assert profile["counts"]["subsidiaries"] == 1
    assert len(profile["subsidiaries"]) == 1


def test_counts_cover_every_section(it_db):
    _company(it_db, "p", "Parent")
    profile = get_full_profile("p")
    for section in ("owners", "subsidiaries", "executives",
                    "dual_listed", "succeeded_by", "replaces"):
        assert profile["counts"][section] == 0, section


def test_closed_relationships_are_not_counted(it_db):
    """`until` set means the holding ended; the list excludes it, so must the count."""
    _company(it_db, "p", "Parent")
    _company(it_db, "s", "Sub")
    it_db.run_command(
        "MATCH (a:Entity {id:'p'}), (b:Entity {id:'s'}) "
        "CREATE (a)-[:OWNS {until: '2020-01-01', source_id: 's'}]->(b)")

    profile = get_full_profile("p")
    assert profile["counts"]["subsidiaries"] == 0
    assert profile["subsidiaries"] == []


# ── Redundant shortcuts are excluded from the profile ─────────────────────────
#
# The panel and the graph must describe the same company the same way; two views
# disagreeing about who owns what is worse than either answer alone. Both read
# this payload, so the exclusion happens once, here.

def _dup_pair(it_db):
    """GLEIF often states a pair twice: X is the DIRECT parent of Y, and X is its
    ULTIMATE parent. The second is marked redundant by the shortcut pass."""
    _company(it_db, "p", "Parent")
    _company(it_db, "s", "Sub")
    it_db.run_command(
        "MATCH (a:Entity {id:'p'}), (b:Entity {id:'s'}) "
        "CREATE (a)-[:OWNS {until: null, source_id: 'g', direct_or_indirect: 'direct'}]->(b)")
    it_db.run_command(
        "MATCH (a:Entity {id:'p'}), (b:Entity {id:'s'}) "
        "CREATE (a)-[:OWNS {until: null, source_id: 'g', "
        "direct_or_indirect: 'indirect', shortcut: true}]->(b)")


def test_a_redundant_shortcut_is_left_out_of_subsidiaries(it_db):
    _dup_pair(it_db)
    profile = get_full_profile("p")
    assert profile["counts"]["subsidiaries"] == 1
    rels = [s["relationship"] for s in profile["subsidiaries"]]
    assert all(r.get("shortcut") is not True for r in rels)


def test_the_surviving_row_is_the_direct_one(it_db):
    """Downstream post-processing collapses duplicate edges to one row per
    subsidiary, and it was keeping the indirect one — so a company with both edges
    was labelled 'held indirectly' and then hidden by the graph's filter."""
    _dup_pair(it_db)
    rels = [s["relationship"] for s in get_full_profile("p")["subsidiaries"]]
    assert [r.get("direct_or_indirect") for r in rels] == ["direct"]


def test_an_owner_is_not_listed_twice(it_db):
    _dup_pair(it_db)
    profile = get_full_profile("s")
    assert profile["counts"]["owners"] == 1
    assert len(profile["owners"]) == 1


def test_a_load_bearing_shortcut_is_kept(it_db):
    """shortcut = false means the pass checked and found nothing else reaches it."""
    _company(it_db, "p", "Parent")
    _company(it_db, "only", "Only Link Co")
    it_db.run_command(
        "MATCH (a:Entity {id:'p'}), (b:Entity {id:'only'}) "
        "CREATE (a)-[:OWNS {until: null, source_id: 'g', "
        "direct_or_indirect: 'indirect', shortcut: false}]->(b)")

    profile = get_full_profile("p")
    assert profile["counts"]["subsidiaries"] == 1
    assert profile["subsidiaries"][0]["entity"]["id"] == "only"


def test_an_unchecked_edge_is_kept(it_db):
    """No flag means the pass has not reached it — never hide what was not checked."""
    _company(it_db, "p", "Parent")
    _company(it_db, "u", "Unchecked Co")
    _owns(it_db, "p", "u", "indirect")      # no shortcut property at all

    assert get_full_profile("p")["counts"]["subsidiaries"] == 1


# ── The same rule reaches the owners list ─────────────────────────────────────
# search.py's node sections and the profile already excluded stamped shortcuts;
# /relationships/owners did not, so the panel and the graph could disagree about
# who owns the company. One rule everywhere now.

def test_a_stamped_shortcut_leaves_the_owners_list(it_db):
    from app.routers.relationships import owners_of
    _dup_pair(it_db)
    owners, _ = owners_of("s")
    assert len(owners) == 1, "GLEIF's duplicate ultimate-parent statement is folded"
    assert owners[0]["relationship"].get("direct_or_indirect") == "direct"


# ── Companies below each subsidiary ──────────────────────────────────────────

def test_each_subsidiary_row_says_how_many_companies_sit_below_it(it_db):
    """The walk behind the tree view, so the flat list and the tree agree:
    ended holdings are out, a company reached twice is one, the root never."""
    for eid in ("p", "s0", "s1", "g0", "g1", "gg", "old"):
        _company(it_db, eid, eid.upper())
    _owns(it_db, "p", "s0")
    _owns(it_db, "p", "s1")
    _owns(it_db, "s0", "g0")
    _owns(it_db, "s0", "g1")
    _owns(it_db, "g0", "gg")
    _owns(it_db, "g1", "gg")                                        # co-held: one company
    _owns(it_db, "gg", "p")                                         # a cross-holding back to the root
    it_db.run_command("MATCH (a:Entity {id: 's1'}), (b:Entity {id: 'old'}) "
                      "CREATE (a)-[:OWNS {until: '2020-01-01', source_id: 's'}]->(b)")   # ended

    profile = get_full_profile("p")
    by = {s["entity"]["id"]: s["relationship"]["descendants"] for s in profile["subsidiaries"]}
    assert by == {"s0": 3, "s1": 0}
    assert profile["descendants_truncated"] is False
    # as of 2019 the ended holding was in force
    as_of = get_full_profile("p", as_of="2019-12-31")
    assert {s["entity"]["id"]: s["relationship"]["descendants"] for s in as_of["subsidiaries"]} == {"s0": 3, "s1": 1}
