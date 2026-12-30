"""
Real-ArcadeDB end-to-end for email verification + password reset: register a
viewer, confirm login is blocked until verified, verify via the emailed token,
then log in; then reset the password and confirm the old one stops working.

The email transport is patched to capture the token the app would have sent
(console/SMTP never actually fires). Skipped unless ARCADEDB_IT_URL is set.
"""
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


@pytest.fixture
def client(it_db, monkeypatch):
    # ADMIN_EMAIL set (no password) => registrants are unverified viewers, and
    # startup bootstrap is a no-op. Verification is required.
    from app.config import settings
    monkeypatch.setattr(settings, "ADMIN_EMAIL", "admin@owlgraph.local")
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", None)
    monkeypatch.setattr(settings, "REQUIRE_EMAIL_VERIFICATION", True)
    from app.main import app
    with TestClient(app) as c:
        yield c


def test_register_verify_login_then_reset(client):
    captured: dict[str, str] = {}
    with patch("app.auth.router.send_verification_email",
               side_effect=lambda to, token, language=None: captured.update(verify=token)):
        r = client.post("/v1/auth/register", json={"email": "jane@example.com", "password": "Zt9mQ2vLp4rK"})
    assert r.status_code == 200 and r.json()["verification_required"] is True

    # login blocked until verified
    r = client.post("/v1/auth/login", json={"email": "jane@example.com", "password": "Zt9mQ2vLp4rK"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "email_not_verified"

    # verify via the emailed token and the password, then login works
    r = client.post("/v1/auth/verify-email", json={"token": captured["verify"], "password": "not-the-password"})
    assert r.status_code == 401
    r = client.post("/v1/auth/login", json={"email": "jane@example.com", "password": "Zt9mQ2vLp4rK"})
    assert r.status_code == 403
    r = client.post("/v1/auth/verify-email", json={"token": captured["verify"], "password": "Zt9mQ2vLp4rK"})
    assert r.status_code == 200
    r = client.post("/v1/auth/login", json={"email": "jane@example.com", "password": "Zt9mQ2vLp4rK"})
    assert r.status_code == 200 and r.json()["access_token"]

    # forgot -> reset with the emailed token
    with patch("app.auth.router.send_password_reset_email",
               side_effect=lambda to, token, language=None: captured.update(reset=token)):
        r = client.post("/v1/auth/forgot-password", json={"email": "jane@example.com"})
    assert r.status_code == 200
    r = client.post("/v1/auth/reset-password",
                    json={"token": captured["reset"], "new_password": "brandnewpass"})
    assert r.status_code == 200

    # old password no longer works, new one does
    assert client.post("/v1/auth/login",
                       json={"email": "jane@example.com", "password": "Zt9mQ2vLp4rK"}).status_code == 401
    assert client.post("/v1/auth/login",
                       json={"email": "jane@example.com", "password": "brandnewpass"}).status_code == 200

    # the reset link is single-use: replaying it now fails
    r = client.post("/v1/auth/reset-password",
                    json={"token": captured["reset"], "new_password": "yetanother1"})
    assert r.status_code == 400


def test_who_reads_the_mailbox_sets_the_password(client):
    """An address that somebody else has registered: its owner takes the account over."""
    captured: dict[str, str] = {}
    with patch("app.auth.router.send_verification_email",
               side_effect=lambda to, token, language=None: captured.update(verify=token)):
        client.post("/v1/auth/register", json={"email": "jane@example.com", "password": "Zt9mQ2vLp4rK"})
    with patch("app.auth.router.send_password_reset_email",
               side_effect=lambda to, token, language=None: captured.update(reset=token)):
        client.post("/v1/auth/forgot-password", json={"email": "jane@example.com"})
    r = client.post("/v1/auth/reset-password", json={"token": captured["reset"], "new_password": "brandnewpass"})
    assert r.status_code == 200

    def sign_in(password):
        return client.post("/v1/auth/login", json={"email": "jane@example.com", "password": password}).status_code

    assert (sign_in("brandnewpass"), sign_in("Zt9mQ2vLp4rK")) == (200, 401)
    r = client.post("/v1/auth/verify-email", json={"token": captured["verify"], "password": "Zt9mQ2vLp4rK"})
    assert r.status_code == 401


@pytest.mark.parametrize("by_an_admin", [False, True])
def test_a_deleted_account_leaves_no_link_to_the_person(client, make_token, by_an_admin):
    """The admin's route took the account alone: the reports kept the reporter's id, and the
    sessions stayed (2026-12-29)."""
    from app.auth import rate_limit
    from app.auth.security import hash_password
    from app.db.arcadedb import run_sql
    for user, email in (("u-jane", "jane@example.com"), ("u-kim", "kim@example.com")):
        run_sql("INSERT INTO User SET id = :i, email = :e, password_hash = :h, role = 'viewer', email_verified = true",
                {"i": user, "e": email, "h": hash_password("Zt9mQ2vLp4rK")})
        assert client.post("/v1/auth/login", json={"email": email, "password": "Zt9mQ2vLp4rK"}).status_code == 200
        assert client.post("/v1/flags", json={"target_kind": "entity", "node_id": f"e-{user}", "category": "outdated"},
                           headers={"Authorization": f"Bearer {make_token(sub=user)}"}).status_code == 200
    for email in ("jane@example.com", "kim@example.com"):        # leaves two counters for each
        assert client.post("/v1/auth/login", json={"email": email, "password": "not theirs"}).status_code == 401
    assert len(run_sql("SELECT key FROM RateLimit")) == 4

    if by_an_admin:
        r = client.delete("/v1/auth/users/u-jane",
                          headers={"Authorization": f"Bearer {make_token(role='admin', sub='boss')}"})
    else:
        r = client.request("DELETE", "/v1/auth/me", json={"password": "Zt9mQ2vLp4rK"},
                           headers={"Authorization": f"Bearer {make_token(sub='u-jane')}"})
    assert r.status_code == 200

    assert [u["id"] for u in run_sql("SELECT id FROM User")] == ["u-kim"]
    reports = {f["node_id"]: (f["reporter_kind"], f["reporter_id"], bool(f["reporter_fp"]))
               for f in run_sql("SELECT node_id, reporter_kind, reporter_id, reporter_fp FROM Flag")}
    assert reports == {"e-u-jane": ("deleted", "", False), "e-u-kim": ("user", "u-kim", True)}
    assert {s["user_id"] for s in run_sql("SELECT user_id FROM RefreshToken")} == {"u-kim"}
    kim = rate_limit.key("login", "kim@example.com")
    counters = [c["key"] for c in run_sql("SELECT key FROM RateLimit")]
    assert len(counters) == 2 and all(c.startswith(kim) for c in counters)
