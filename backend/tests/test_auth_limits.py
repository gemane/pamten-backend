"""How often one may try: wrong passwords, wrong codes and mails, over HTTP.

The counter itself is tested in ``test_rate_limit.py``, whose address counts in
``test_callers.py``; here it is which call counts what, for whom, and that no answer tells
whether an email has an account.
"""
from datetime import timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.auth import rate_limit, router as auth_router, security
from app.config import settings
from tests.conftest import _FakeResult

OWNER = "owner@example.com"
RIGHT, WRONG, NEW = "Zt9mQ2vLp4rK", "not-the-password", "another-Zt9mQ2v"


@pytest.fixture
def owner(fake_db, monkeypatch):
    """The one account there is, found by its email or its id. Passwords compare quickly here."""
    monkeypatch.setattr(security, "_BCRYPT_ROUNDS", 4)
    monkeypatch.setattr(security, "_NO_PASSWORD", f"$2b$04${'.' * 53}")
    monkeypatch.setattr(settings, "ADMIN_EMAIL", "admin@example.com")
    user = {"id": "u1", "email": OWNER, "role": "viewer", "email_verified": True, "language": "en",
            "password_hash": security.hash_password(RIGHT), "mfa_enabled": False,
            "totp_secret": "JBSWY3DPEHPK3PXP", "recovery_code_hashes": []}

    def run(cypher, **params):
        fake_db.calls.append((cypher, params))
        found = user["email"] == params.get("e") or user["id"] == params.get("id")
        if found and "u.password_hash = $hash" in cypher:
            user["password_hash"] = params["hash"]
        return _FakeResult([{"u": user, "id": user["id"], "email": user["email"], "role": user["role"],
                             "hash": user["password_hash"], "verified": True, "lang": "en"}] if found else [])

    monkeypatch.setattr(fake_db, "run", run)
    return user


@pytest.fixture
def visitor(monkeypatch):
    """The app as Render runs it. uvicorn believes X-Forwarded-For, whose first entry is what
    the caller wrote; the network in front writes CF-Connecting-IP. ``visitor(address)`` is a
    client at that address."""
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    from app.main import app
    monkeypatch.setattr(settings, "RENDER", True)
    monkeypatch.setattr(settings, "REFRESH_COOKIE_SECURE", False)
    behind_the_proxy = ProxyHeadersMiddleware(app, trusted_hosts="*")

    def at(address, pretends=None):
        return TestClient(behind_the_proxy, headers={
            "CF-Connecting-IP": address,
            "X-Forwarded-For": f"{pretends}, {address}" if pretends else address})
    return at


def _login(client, password=RIGHT, email=OWNER) -> int:
    return client.post("/v1/auth/login", json={"email": email, "password": password}).status_code


def _confirm(client, password=RIGHT) -> int:
    link = security.create_purpose_token("u1", auth_router.VERIFY_EMAIL_PURPOSE, timedelta(hours=1))
    return client.post("/v1/auth/verify-email", json={"token": link, "password": password}).status_code


# ── Passwords ─────────────────────────────────────────────────────────────────

def test_strangers_who_mistype_lock_nobody_else_out(visitor, owner):
    """Five people mistyped once each, and the next one was refused with the right password."""
    for i in range(6):
        assert _login(visitor(f"203.0.113.{i}"), WRONG, f"stranger{i}@example.com") == 401
    assert _login(visitor("192.0.2.7")) == 200


def test_whoever_guesses_is_refused_and_the_owner_is_not(visitor, owner):
    stranger = visitor("203.0.113.1")
    assert [_login(stranger, WRONG) for _ in range(6)] == [401] * 5 + [429]
    assert _login(stranger, RIGHT) == 429
    assert _login(visitor("192.0.2.7")) == 200


def test_a_made_up_address_is_no_new_caller(visitor, owner):
    guesses = [_login(visitor("203.0.113.1", pretends=f"198.51.100.{i}"), WRONG) for i in range(6)]
    assert guesses == [401] * 5 + [429]


def test_guesses_from_many_addresses_have_an_end_too(visitor, owner, monkeypatch, rate_limit_rows):
    monkeypatch.setattr(auth_router, "TRIES_ANYWHERE", (8, 3600))
    assert [_login(visitor(f"203.0.113.{i}"), WRONG) for i in range(9)] == [401] * 8 + [429]
    # nobody is locked by it: it opens again as soon as an hour has room
    assert all(row["lockout_until"] == 0 for row in rate_limit_rows.values())
    assert _login(visitor("203.0.113.99"), WRONG, "somebody.else@example.com") == 401


def test_the_right_password_forgets_the_wrong_ones(visitor, owner, rate_limit_rows):
    home = visitor("192.0.2.7")
    assert [_login(home, WRONG) for _ in range(4)] == [401] * 4
    assert _login(home) == 200 and not rate_limit_rows
    assert [_login(home, WRONG) for _ in range(4)] == [401] * 4


def test_a_new_password_opens_the_sign_in_again(visitor, owner):
    home = visitor("192.0.2.7")
    assert [_login(home, "forgotten") for _ in range(6)][-1] == 429
    link = security.create_purpose_token("u1", auth_router.RESET_PASSWORD_PURPOSE, timedelta(minutes=5),
                                         extra={"ph": security.password_hash_fingerprint(owner["password_hash"])})
    assert home.post("/v1/auth/reset-password", json={"token": link, "new_password": NEW}).status_code == 200
    assert _login(home, NEW) == 200


def test_one_address_has_so_many_sign_ins_whoever_it_tries(visitor, owner, monkeypatch):
    """Each one costs the server a third of a second, for an email without an account too."""
    monkeypatch.setattr(auth_router, "SIGN_INS_PER_ADDRESS", 3)
    stranger = visitor("203.0.113.1")
    assert [_login(stranger, WRONG, f"a{i}@example.com") for i in range(3)] == [401] * 3
    with patch.object(security.bcrypt, "checkpw") as compared:
        assert _login(stranger, WRONG, "a4@example.com") == 429
    assert not compared.called
    assert _login(visitor("192.0.2.7")) == 200


def test_the_link_of_a_mail_counts_with_the_sign_in(visitor, owner, rate_limit_rows):
    stranger = visitor("203.0.113.1")
    tries = [_confirm(stranger, WRONG), _login(stranger, WRONG), _confirm(stranger, WRONG),
             _login(stranger, WRONG), _confirm(stranger, WRONG)]
    assert tries == [401] * 5
    assert _confirm(stranger) == _login(stranger) == 429
    home = visitor("192.0.2.7")
    assert [_confirm(home, WRONG), _confirm(home)] == [401, 200]
    assert [k for k in rate_limit_rows if k.startswith(rate_limit.key("login", OWNER))] == [
        rate_limit.key("login", OWNER, "203.0.113.1")]              # home's own are forgotten


def test_a_session_left_open_is_no_place_to_guess_the_password(visitor, owner, make_token):
    session = visitor("192.0.2.7")
    session.headers["Authorization"] = f"Bearer {make_token(sub='u1')}"

    def change(current):
        return session.post("/v1/auth/change-password",
                            json={"current_password": current, "new_password": NEW}).status_code

    def delete(password):
        return session.request("DELETE", "/v1/auth/me", json={"password": password}).status_code

    def second_factor(password):
        return session.post("/v1/auth/mfa/setup", json={"password": password}).status_code

    assert [change(WRONG), delete(WRONG), second_factor(WRONG), change(WRONG), second_factor(WRONG)] == [400] * 5
    assert change(RIGHT) == delete(RIGHT) == second_factor(RIGHT) == 429
    assert security.verify_password(RIGHT, owner["password_hash"])


# ── Codes ─────────────────────────────────────────────────────────────────────

def test_codes_are_counted_wherever_one_is_asked_for(visitor, owner, make_token):
    """/mfa/disable took as many as one liked, and a right one switches the second factor off."""
    owner["mfa_enabled"] = True
    session = visitor("192.0.2.7")
    session.headers["Authorization"] = f"Bearer {make_token(sub='u1')}"
    pending = security.create_purpose_token("u1", auth_router.MFA_PENDING_PURPOSE, timedelta(minutes=5))

    def disable():
        return session.post("/v1/auth/mfa/disable", json={"code": "000000"}).status_code

    def verify():
        return session.post("/v1/auth/mfa/verify", json={"mfa_token": pending, "code": "000000"}).status_code

    with patch.object(auth_router, "verify_totp", return_value=False):
        assert [disable(), verify(), disable(), verify(), disable()] == [400, 401, 400, 401, 400]
        assert disable() == verify() == 429
    with patch.object(auth_router, "verify_totp", return_value=True):
        assert disable() == 429 and owner["mfa_enabled"]


def test_codes_are_counted_when_the_second_factor_is_set_up_too(visitor, owner, make_token, rate_limit_rows):
    owner["mfa_pending_secret"] = "JBSWY3DPEHPK3PXP"
    session = visitor("192.0.2.7")
    session.headers["Authorization"] = f"Bearer {make_token(sub='u1')}"

    def enable(right):
        with patch.object(auth_router, "verify_totp", return_value=right):
            return session.post("/v1/auth/mfa/enable", json={"code": "000000"}).status_code

    assert [enable(False) for _ in range(4)] + [enable(True)] == [400] * 4 + [200] and not rate_limit_rows
    assert [enable(False) for _ in range(5)] + [enable(True)] == [400] * 5 + [429]


def test_getting_it_right_forgets_the_wrong_ones(visitor, owner, make_token, rate_limit_rows):
    owner["mfa_enabled"] = True
    session = visitor("192.0.2.7")
    session.headers["Authorization"] = f"Bearer {make_token(sub='u1')}"
    pending = security.create_purpose_token("u1", auth_router.MFA_PENDING_PURPOSE, timedelta(minutes=5))

    def codes(path, **body):
        for right in (False, False, False, False, True):
            with patch.object(auth_router, "verify_totp", return_value=right):
                yield session.post(f"/v1/auth/mfa/{path}", json={"code": "000000", **body}).status_code

    assert list(codes("verify", mfa_token=pending)) == [401] * 4 + [200] and not rate_limit_rows
    assert list(codes("disable")) == [400] * 4 + [200] and not rate_limit_rows
    changed = [session.post("/v1/auth/change-password", json={"current_password": p, "new_password": NEW}).status_code
               for p in (WRONG, WRONG, WRONG, WRONG, RIGHT)]
    assert changed == [400] * 4 + [200] and not rate_limit_rows


# ── Mails ─────────────────────────────────────────────────────────────────────

@pytest.fixture
def mails(monkeypatch):
    sent: list[str] = []
    for send in ("send_verification_email", "send_password_reset_email", "send_account_exists_email"):
        monkeypatch.setattr(auth_router, send, lambda to, *_a: sent.append(to))
    return sent


def _ask_for_mail(client, path, email=OWNER) -> int:
    body = {"email": email} | ({"password": NEW} if path == "register" else {})
    return client.post(f"/v1/auth/{path}", json=body).status_code


def test_every_call_that_sends_a_mail_counts(visitor, owner, mails):
    """/register sent as many as one asked for, to whatever address."""
    stranger = visitor("203.0.113.1")
    assert [_ask_for_mail(stranger, p) for p in ("register", "forgot-password", "register")] == [200] * 3
    assert mails == [OWNER] * 3
    assert {_ask_for_mail(stranger, p) for p in ("register", "forgot-password", "resend-verification")} == {429}
    assert mails == [OWNER] * 3
    assert _ask_for_mail(visitor("192.0.2.7"), "forgot-password") == 200       # the owner's own


def test_an_inbox_gets_so_many_from_wherever_they_are_asked_for(visitor, owner, mails, monkeypatch):
    monkeypatch.setattr(auth_router, "MAILS_ANYWHERE", (4, 86400))
    asked = [_ask_for_mail(visitor(f"203.0.113.{i}"), "register") for i in range(6)]
    assert asked == [200] * 4 + [429] * 2 and mails == [OWNER] * 4


def test_one_address_writes_to_so_many_strangers(visitor, owner, mails, fake_db, monkeypatch):
    monkeypatch.setattr(auth_router, "MAILS_PER_ADDRESS", 3)
    stranger = visitor("203.0.113.1")
    asked = [_ask_for_mail(stranger, "register", f"stranger{i}@example.com") for i in range(5)]
    assert asked == [200] * 3 + [429] * 2 and len(mails) == 3
    assert len([c for c, _ in fake_db.calls if "CREATE (u:User" in c]) == 3
    assert _ask_for_mail(visitor("192.0.2.7"), "register", "somebody.else@example.com") == 200


# ── What an answer tells ──────────────────────────────────────────────────────

def test_a_sign_in_takes_the_same_work_with_and_without_an_account(visitor, owner):
    """An email nobody has was answered at once, one with an account a third of a second later."""
    compared = []
    real = security.bcrypt.checkpw
    with patch.object(security.bcrypt, "checkpw", lambda pw, h: compared.append(h[:7]) or real(pw, h)):
        for email in (OWNER, "nobody@example.com"):
            r = visitor("203.0.113.1").post("/v1/auth/login", json={"email": email, "password": WRONG})
            assert (r.status_code, r.json()) == (401, {"detail": "Invalid email or password"})
    assert compared == [b"$2b$04$"] * 2


def test_the_hash_of_no_password_costs_what_a_real_one_does():
    assert security._NO_PASSWORD[:7] == security.hash_password("x")[:7] == "$2b$12$"
    assert len(security._NO_PASSWORD) == len(security.hash_password("x"))
    with patch.object(security.bcrypt, "checkpw", side_effect=security.bcrypt.checkpw) as compared:
        assert security.verify_password("x", None) is False
    assert compared.call_count == 1


@pytest.mark.parametrize("path", ["register", "forgot-password", "resend-verification"])
def test_a_mail_takes_the_same_work_with_and_without_an_account(visitor, owner, mails, fake_db, path):
    work = {}
    for email in (OWNER, "nobody@example.com"):
        fake_db.calls.clear()
        with patch.object(security.bcrypt, "hashpw", side_effect=security.bcrypt.hashpw) as hashed:
            assert _ask_for_mail(visitor("203.0.113.1"), path, email) == 200
        work[email] = (len(fake_db.calls), hashed.call_count)
    assert work[OWNER] == work["nobody@example.com"]


def test_what_is_kept_of_an_attempt_names_nobody(visitor, owner, mails, rate_limit_rows):
    home = visitor("192.0.2.7")
    _login(home, WRONG)
    _ask_for_mail(home, "forgot-password")
    assert len(rate_limit_rows) == 4
    assert not [k for k in rate_limit_rows if "owner" in k or "example" in k or "192.0" in k]
