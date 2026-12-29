"""
Unit tests for the verification flags API. ArcadeDB is faked at the
db.get_session() seam; auth, validation and rate-limiting run for real.
"""
import pytest


def _auth(tok):
    return {"Authorization": f"Bearer {tok}"}


ENTITY_FLAG = {"target_kind": "entity", "node_id": "e1", "category": "not-real"}
OWNS_FLAG = {"target_kind": "owns", "from_id": "a", "to_id": "b", "category": "wrong-percent"}


# ── POST /flags — anyone can report ──────────────────────────────────────────

def test_anonymous_can_create_a_flag(client, fake_db):
    r = client.post("/v1/flags", json=ENTITY_FLAG)
    assert r.status_code == 200
    assert r.json()["status"] == "open"


def test_logged_in_user_can_create_a_flag(client, fake_db, make_token):
    r = client.post("/v1/flags", json=ENTITY_FLAG, headers=_auth(make_token(role="viewer")))
    assert r.status_code == 200
    assert r.json()["status"] == "open"


def test_anonymous_is_rate_limited_at_two_per_window(client, fake_db):
    assert client.post("/v1/flags", json=ENTITY_FLAG).status_code == 200
    assert client.post("/v1/flags", json=ENTITY_FLAG).status_code == 200
    assert client.post("/v1/flags", json=ENTITY_FLAG).status_code == 429   # 3rd blocked


def test_a_made_up_address_is_no_new_reporter(client, fake_db):
    asked = [client.post("/v1/flags", json=ENTITY_FLAG, headers={"X-Forwarded-For": f"203.0.113.{i}"})
             for i in range(3)]
    assert [r.status_code for r in asked] == [200, 200, 429]
    assert len({p["fp"] for _, p in fake_db.calls}) == 1


def test_logged_in_user_has_a_higher_ceiling(client, fake_db, make_token):
    h = _auth(make_token(role="viewer", sub="u-hi"))
    for _ in range(3):
        assert client.post("/v1/flags", json=ENTITY_FLAG, headers=h).status_code == 200


def test_duplicate_report_is_collapsed(client, fake_db):
    # Existence check returns a row → treated as a repeat, no new flag.
    fake_db.queue([{"id": "existing-flag"}])
    r = client.post("/v1/flags", json=ENTITY_FLAG)
    assert r.json()["status"] == "duplicate"
    assert r.json()["id"] == "existing-flag"


# ── validation ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("flag, field", [
    (ENTITY_FLAG, "node_id"), (OWNS_FLAG, "from_id"), (OWNS_FLAG, "to_id"),
    ({**OWNS_FLAG, "target_kind": "role", "role": "ceo"}, "role"),
])
def test_an_id_no_record_could_have_is_refused(client, fake_db, flag, field):
    assert client.post("/v1/flags", json={**flag, field: "x" * 200}).status_code == 200
    assert client.post("/v1/flags", json={**flag, field: "x" * 201}).status_code == 422


def test_edge_flag_requires_endpoints(client, fake_db):
    r = client.post("/v1/flags", json={"target_kind": "owns", "category": "wrong-percent"})
    assert r.status_code == 422


def test_role_flag_requires_role(client, fake_db):
    r = client.post("/v1/flags", json={"target_kind": "role", "from_id": "p", "to_id": "e",
                                    "category": "wrong-role"})
    assert r.status_code == 422


def test_node_flag_requires_node_id(client, fake_db):
    r = client.post("/v1/flags", json={"target_kind": "entity", "category": "not-real"})
    assert r.status_code == 422


def test_cannot_resolve_via_patch_in_phase_a(client, fake_db, make_token):
    r = client.patch("/v1/flags/f1", json={"status": "resolved"},
                     headers=_auth(make_token(role="moderator")))
    assert r.status_code == 422


# ── GET /flags — moderator queue ─────────────────────────────────────────────

def test_queue_requires_moderator(client, fake_db, make_token):
    assert client.get("/v1/flags").status_code == 401                       # anonymous
    assert client.get("/v1/flags", headers=_auth(make_token(role="viewer"))).status_code == 403
    assert client.get("/v1/flags", headers=_auth(make_token(role="contributor"))).status_code == 403


def test_moderator_sees_the_queue(client, fake_db, make_token):
    fake_db.queue([{"id": "f1", "target_kind": "entity", "category": "not-real",
                    "note": "", "status": "open", "reporter_kind": "anon",
                    "from_id": "", "to_id": "", "role": "", "node_id": "e1",
                    "created_at": "2026", "updated_at": "2026"}])
    r = client.get("/v1/flags?status=open", headers=_auth(make_token(role="moderator")))
    assert r.status_code == 200
    assert r.json()[0]["id"] == "f1"


def test_admin_can_also_moderate(client, fake_db, make_token):
    fake_db.queue([])
    assert client.get("/v1/flags", headers=_auth(make_token(role="admin"))).status_code == 200


def test_queue_group_collapses_by_target_and_category(client, fake_db, make_token):
    fake_db.queue([
        {"id": "a", "target_kind": "owns", "category": "wrong-percent", "note": "",
         "status": "open", "reporter_kind": "anon", "from_id": "x", "to_id": "y",
         "role": "", "node_id": "", "created_at": "2026-01", "updated_at": "2026-01"},
        {"id": "b", "target_kind": "owns", "category": "wrong-percent", "note": "look",
         "status": "open", "reporter_kind": "user", "from_id": "x", "to_id": "y",
         "role": "", "node_id": "", "created_at": "2026-02", "updated_at": "2026-02"},
        {"id": "c", "target_kind": "entity", "category": "not-real", "note": "",
         "status": "open", "reporter_kind": "anon", "from_id": "", "to_id": "",
         "role": "", "node_id": "e1", "created_at": "2026-03", "updated_at": "2026-03"},
    ])
    r = client.get("/v1/flags?group=true", headers=_auth(make_token(role="moderator")))
    assert r.status_code == 200
    groups = r.json()
    assert len(groups) == 2                       # two distinct target+category groups
    owns = next(g for g in groups if g["target_kind"] == "owns")
    assert owns["count"] == 2
    assert set(owns["flag_ids"]) == {"a", "b"}
    assert owns["note"] == "look"                 # representative non-empty note
    assert groups[0]["count"] >= groups[1]["count"]   # sorted by count desc


# ── GET /flags/summary — disputed badge (public) ─────────────────────────────

def test_summary_returns_open_count(client, fake_db):
    fake_db.queue([{"n": 3}])
    r = client.get("/v1/flags/summary?node_id=e1")
    assert r.status_code == 200
    assert r.json()["open"] == 3


def test_summary_needs_a_target(client, fake_db):
    assert client.get("/v1/flags/summary").status_code == 400


# ── PATCH /flags/{id} — moderator triage ─────────────────────────────────────

def test_patch_requires_moderator(client, fake_db, make_token):
    r = client.patch("/v1/flags/f1", json={"status": "reviewing"},
                     headers=_auth(make_token(role="viewer")))
    assert r.status_code == 403


def test_moderator_can_set_reviewing(client, fake_db, make_token):
    fake_db.queue([{"id": "f1"}])
    r = client.patch("/v1/flags/f1", json={"status": "reviewing"},
                     headers=_auth(make_token(role="moderator")))
    assert r.status_code == 200
    assert r.json()["status"] == "reviewing"


def test_patch_unknown_flag_404(client, fake_db, make_token):
    fake_db.queue([])
    r = client.patch("/v1/flags/nope", json={"status": "rejected"},
                     headers=_auth(make_token(role="moderator")))
    assert r.status_code == 404


@pytest.mark.parametrize("found, method, path, body", [
    ({"id": "f1"}, "PATCH", "/v1/flags/f1", {"status": "rejected"}),
    ({"tk": "owns", "from_id": "a", "to_id": "b", "role": ""}, "POST", "/v1/flags/f1/suppress", None),
    ({"tk": "entity", "from_id": "", "to_id": "", "role": "", "node_id": "e1"}, "POST", "/v1/flags/f1/suppress", None),
    ({"tk": "owns", "from_id": "a", "to_id": "b"}, "POST", "/v1/flags/f1/pin", {"stake_percent": 51}),
])
def test_closing_a_report_deletes_the_hash_of_its_senders_address(client, fake_db, fake_arcadedb, make_token,
                                                                  found, method, path, body):
    fake_db.queue([found])
    r = client.request(method, path, json=body, headers=_auth(make_token(role="moderator")))
    assert r.status_code == 200
    [closing] = [cypher for cypher, _ in fake_db.calls if "SET f.status" in cypher]
    assert "f.reporter_fp = ''" in closing


@pytest.mark.parametrize("status", ["open", "reviewing"])
def test_a_report_still_to_be_dealt_with_keeps_the_hash(client, fake_db, make_token, status):
    fake_db.queue([{"id": "f1"}])
    r = client.patch("/v1/flags/f1", json={"status": status}, headers=_auth(make_token(role="moderator")))
    assert r.status_code == 200
    assert not any("reporter_fp" in cypher for cypher, _ in fake_db.calls)


def test_delete_flag_requires_moderator(client, fake_db, make_token):
    assert client.delete("/v1/flags/f1").status_code == 401
    assert client.delete("/v1/flags/f1", headers=_auth(make_token(role="contributor"))).status_code == 403


def test_delete_flag_success(client, fake_db, make_token):
    fake_db.queue([{"id": "f1"}])   # existence check finds it
    r = client.delete("/v1/flags/f1", headers=_auth(make_token(role="moderator")))
    assert r.status_code == 200
    assert r.json()["status"] == "deleted"


def test_delete_flag_404(client, fake_db, make_token):
    fake_db.queue([])
    r = client.delete("/v1/flags/nope", headers=_auth(make_token(role="moderator")))
    assert r.status_code == 404


# ── Suppression (Phase B) ────────────────────────────────────────────────────

def test_suppress_requires_moderator(client, fake_db, make_token):
    r = client.post("/v1/flags/f1/suppress", headers=_auth(make_token(role="contributor")))
    assert r.status_code == 403


def test_suppress_edge_flag_creates_suppression_and_resolves(client, fake_db, fake_arcadedb, make_token):
    # (fake_arcadedb: the suppress asks whether the owner is a merged person — findings item 126)
    # 1st query returns the flag (an owns edge); the existence check then finds none.
    fake_db.queue([{"tk": "owns", "from_id": "a", "to_id": "b", "role": ""}])
    r = client.post("/v1/flags/f1/suppress", headers=_auth(make_token(role="moderator")))
    assert r.status_code == 200
    assert r.json()["status"] == "suppressed"


def test_suppress_node_flag_creates_node_suppression(client, fake_db, make_token):
    # Node (entity/person) flags are now suppressible — a pure read-time hide.
    fake_db.queue([{"tk": "entity", "from_id": "", "to_id": "", "role": "", "node_id": "e1"}])
    r = client.post("/v1/flags/f1/suppress", headers=_auth(make_token(role="moderator")))
    assert r.status_code == 200
    assert r.json()["status"] == "suppressed"


def test_suppress_unknown_flag_404(client, fake_db, make_token):
    fake_db.queue([])
    r = client.post("/v1/flags/nope/suppress", headers=_auth(make_token(role="moderator")))
    assert r.status_code == 404


def test_list_suppressions_requires_moderator(client, fake_db, make_token):
    assert client.get("/v1/flags/suppressions").status_code == 401
    assert client.get("/v1/flags/suppressions", headers=_auth(make_token(role="viewer"))).status_code == 403


def test_remove_suppression_404(client, fake_db, make_token):
    fake_db.queue([])
    r = client.delete("/v1/flags/suppressions/nope", headers=_auth(make_token(role="moderator")))
    assert r.status_code == 404


def test_is_suppressed_matches_natural_key():
    from app.suppressions import is_suppressed
    keys = {("owns", "a", "b", ""), ("role", "p", "e", "CEO")}
    assert is_suppressed(keys, "owns", "a", "b")
    assert is_suppressed(keys, "role", "p", "e", "CEO")
    assert not is_suppressed(keys, "owns", "a", "c")
    assert not is_suppressed(keys, "role", "p", "e", "CFO")


def test_the_guard_hides_a_suppressed_node_and_every_edge_that_touches_it():
    """Findings item 130: one object, two questions — a route cannot apply
    half of the filter. An edge is hidden when it is suppressed itself or
    when either of its ends is."""
    from app.suppressions import Guard
    shown = Guard({"p-hidden"}, {("owns", "a", "b", ""), ("role", "p", "e", "CEO")})
    assert shown.node("p-hidden") and not shown.node("p") and not shown.node(None)
    assert shown.edge("owns", "a", "b") and not shown.edge("owns", "b", "a")
    assert shown.edge("role", "p", "e", "CEO") and not shown.edge("role", "p", "e", "CFO")
    assert shown.edge("owns", "p-hidden", "x") and shown.edge("role", "x", "p-hidden", "CEO")
    assert shown.visible([{"id": "p"}, {"id": "p-hidden"}, {"id": None}]) == [{"id": "p"}, {"id": None}]


def test_a_timeline_event_is_hidden_by_the_holding_or_seat_it_states():
    from app.timeline import _event_hidden
    from app.suppressions import Guard
    shown = Guard({"gone"}, {("owns", "holder", "co", ""), ("owns", "co", "sub", ""), ("role", "p", "co", "CEO")})
    ev = lambda kind, party, **more: {"kind": kind, "party": {"id": party}, **more}     # noqa: E731
    assert _event_hidden(shown, "co", ev("ownership_in", "holder"))
    assert not _event_hidden(shown, "co", ev("ownership_out", "holder"))       # the other direction is another holding
    assert _event_hidden(shown, "co", ev("ownership_out", "sub"))
    assert _event_hidden(shown, "co", ev("role", "p", role="CEO")) and not _event_hidden(shown, "co", ev("role", "p", role="CFO"))
    assert _event_hidden(shown, "co", ev("stake_reached", "holder", direction="in"))
    assert _event_hidden(shown, "co", ev("stake_dropped", "sub", direction="out"))
    assert _event_hidden(shown, "co", ev("role", "gone", role="Director"))
    assert not _event_hidden(shown, "co", {"kind": "renamed"})                 # the company's own events stay


# ── Pin (Phase B) ────────────────────────────────────────────────────────────

def test_pin_requires_moderator(client, fake_db, make_token):
    r = client.post("/v1/flags/f1/pin", json={"stake_percent": 51},
                    headers=_auth(make_token(role="contributor")))
    assert r.status_code == 403


def test_pin_owns_flag_records_correction(client, fake_db, make_token):
    fake_db.queue([{"tk": "owns", "from_id": "a", "to_id": "b"}])  # flag lookup; pin lookup → none
    r = client.post("/v1/flags/f1/pin", json={"stake_percent": 51, "ownership_type": "majority"},
                    headers=_auth(make_token(role="moderator")))
    assert r.status_code == 200
    assert r.json()["status"] == "pinned"
    assert r.json()["stake_percent"] == 51


def test_pin_rejects_non_owns_flag(client, fake_db, make_token):
    fake_db.queue([{"tk": "role", "from_id": "p", "to_id": "e"}])
    r = client.post("/v1/flags/f1/pin", json={"stake_percent": 51},
                    headers=_auth(make_token(role="moderator")))
    assert r.status_code == 400


def test_pin_requires_a_value(client, fake_db, make_token):
    r = client.post("/v1/flags/f1/pin", json={}, headers=_auth(make_token(role="moderator")))
    assert r.status_code == 422


def test_pin_unknown_flag_404(client, fake_db, make_token):
    fake_db.queue([])
    r = client.post("/v1/flags/nope/pin", json={"stake_percent": 10},
                    headers=_auth(make_token(role="moderator")))
    assert r.status_code == 404


def test_list_pins_requires_moderator(client, fake_db, make_token):
    assert client.get("/v1/flags/pins").status_code == 401
    assert client.get("/v1/flags/pins", headers=_auth(make_token(role="viewer"))).status_code == 403


def test_remove_pin_404(client, fake_db, make_token):
    fake_db.queue([])
    r = client.delete("/v1/flags/pins/nope", headers=_auth(make_token(role="moderator")))
    assert r.status_code == 404


def test_apply_pin_overrides_only_pinned_fields():
    from app.pins import apply_pin
    pins = {("a", "b"): {"stake_percent": 51.0, "ownership_type": None}}
    rel = {"stake_percent": 10.0, "ownership_type": "minority"}
    out = apply_pin(pins, "a", "b", rel)
    assert out["stake_percent"] == 51.0
    assert out["ownership_type"] == "minority"     # not pinned → left as-is
    assert apply_pin(pins, "a", "c", rel) == rel   # no pin for this edge
