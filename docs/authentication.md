# Authentication

How accounts, tokens and roles work. The endpoints are listed in [`api-reference.md`](api-reference.md); every setting in [`configuration.md`](configuration.md).

Access tokens are JWTs signed with `SECRET_KEY` (HS256, **15-minute** expiry — `ACCESS_TOKEN_EXPIRE_MINUTES`). Nothing is consulted when one is presented, so the TTL *is* the blast radius of a stolen token — hence a short one. `SECRET_KEY` must be **at least 32 characters**; the app refuses to start with a shorter one, in any mode, since short HS256 keys are brute-forceable. Set a strong random key in production:

```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
```

**What a token is for.** The links in our emails and the pending token between the password and the second factor are JWTs signed with the same key, so a good signature says only that a token is one of ours. Its `purpose` claim says which one: `access`, `verify_email`, `pwd_reset` or `mfa_pending`. Whoever reads a token takes one purpose and answers `401` or `400` to any other (`decode_token` and `verify_purpose_token` in `app/auth/security.py`).

**Sessions (refresh tokens).** A 15-minute access token would mean logging in four times an hour, so sessions are carried by a separate refresh token — the opposite shape to a JWT: opaque, stored server-side (hashed, in `RefreshToken`), and therefore **revocable**. It is delivered as an `httpOnly` cookie, so JavaScript cannot read it and an XSS bug cannot steal the long-lived credential.

`POST /auth/refresh` trades the cookie for a new access token and **rotates** the cookie; `POST /auth/logout` revokes it. Both are unauthenticated by design — they are called exactly when the access token has expired. Refreshing re-reads the account, so a role change or a deletion takes effect within one access-token lifetime rather than lingering for the life of the session.

Rotation makes theft detectable. A stolen token works only until the real client refreshes; whoever refreshes second presents an already-consumed token, which cannot happen normally. That burns the whole **family** (the chain of successors from one login), logging out thief and victim alike — other sessions, being separate families, are untouched. Session lifetime is **absolute** (`REFRESH_TOKEN_EXPIRE_DAYS`, default 30): rotation renews the secret, not the clock.

Sessions end on password change (other sessions only — the caller stays signed in), password reset (all), the operator's `set-password` (all), and account deletion (rows erased, not just revoked). Already-issued access tokens are the exception in every case: they are checked against nothing, so another session stays usable until its token expires. Bounding that window is what the short TTL is for.

> **Same-site requirement.** The cookie is `SameSite=Lax`, so the frontend and API must share one registrable domain — `dev.owlgraph.org` + `api-dev.owlgraph.org`. It is *not* sent from a differently-registered origin, so a frontend dev server on `localhost` talking to a deployed API gets no session refresh and falls back to re-login every 15 minutes; run the backend locally (with `REFRESH_COOKIE_SECURE=false` for plain http) to avoid that. The old `*.onrender.com` pair could never have worked: `onrender.com` is on the Public Suffix List, making those two hosts separate sites.

**The admin account.** Set `ADMIN_EMAIL` + `ADMIN_PASSWORD` and that account is provisioned as admin on every startup (created if it doesn't exist, from the hashed `ADMIN_PASSWORD`; never overwritten if it already exists). With `ADMIN_EMAIL` set, self-registration only ever creates `viewer`s. This is the recommended way to get an admin on a fresh database — it avoids the race where, on an empty DB, whoever hits the public `/auth/register` first would become admin. If `ADMIN_EMAIL` is **not** set, the legacy fallback applies: the first account to register becomes admin.

**Email verification & password reset.** Registration creates the account with `email_verified=false`, emails a verification link, and — with `REQUIRE_EMAIL_VERIFICATION=true` (default) — **blocks login until the email is verified** (`403 email_not_verified`, which the UI turns into a *resend* prompt). `POST /auth/verify-email` takes the link's token **and the password**: the link shows who reads the mailbox, the password who registered. `POST /auth/forgot-password` emails a reset link and returns `200` whether or not the address has an account; `POST /auth/reset-password` sets the new password and confirms the address as well, so it is also the way for whoever does not know the password of an account with their address. The verify/reset links are **self-contained signed JWTs** (purpose-scoped, TTL-bounded) — no server-side token table; a reset link embeds a fingerprint of the current password hash so it **self-invalidates** once used. The env/bootstrap admin and the legacy first-user admin are stamped verified so they're never locked out.

**The `email_verified` claim.** The access token carries it from the moment it is issued, and `GET /auth/me` reports the claim as it stands. A user who verifies while signed in gets the new value with the next token (the refresh, at most `ACCESS_TOKEN_EXPIRE_MINUTES` later); `require_verified` — the gate for on-demand scraping — asks the database when the claim says no, so nobody is refused in between.

**Changing a password.** A signed-in user rotates their own with `POST /auth/change-password` (`{current_password, new_password}`) — proving ownership with the current password rather than an email round-trip, so it works even where outbound SMTP is blocked. Reusing the current password is rejected. Other sessions are revoked and the caller's is re-issued, so a change evicts anyone else holding the old password without logging you out of the browser you are using.

For the operator case — a password that must be rotated but nobody knows it, or an inbox that can't receive the reset mail — use the CLI:

```bash
python manage.py set-password someone@example.com   # prompts twice, hidden input
```

It ends every open session of the account and says how many, so whoever was signed in with the old password is out within an access token's 15 minutes.

Note that `ADMIN_PASSWORD` is **not** a way to change a password: `bootstrap_admin()` only creates a *missing* account and never overwrites an existing one, so editing that env var on an account that already exists has no effect at all.

**An open session is not enough** for what decides who gets into an account: a new password, a second factor and the deletion each ask for the password once more (`_require_password` in `app/auth/router.py`). A new route of that kind does the same.

**Deleting an account.** `DELETE /auth/me` with `{password}` permanently deletes the caller's own account — required by both app stores for any app that allows account creation, and the mechanism behind a GDPR erasure request. It re-authenticates with the password, so a stolen access token alone isn't enough.

It removes the `User` node (and with it the password hash, TOTP secret and recovery codes) plus the account's sessions and rate-limit counters. Flags the user filed are **anonymised, not deleted** (`reporter_kind='deleted'`, reporter id and fingerprint cleared): the reports are about companies rather than about the reporter, so deleting them would silently rewrite moderation history — only the link back to the person is severed.

Two cases are refused rather than half-honoured:

- the **`ADMIN_EMAIL` bootstrap account**, because `bootstrap_admin()` recreates it on the next startup — the deletion would quietly undo itself. Unset `ADMIN_EMAIL` first.
- the **last remaining admin**, which would leave the instance with nobody able to administer it. Promote someone else first.

Admins delete *other* users with `DELETE /auth/users/{id}`. The same goes and the same stays (`_erase_account`), and the bootstrap account is refused there too.

**Password policy.** The rules live in one place, `app/auth/password_policy.py` (`password_policy_error`), shared by register, reset, change, and `manage.py set-password`, so the API and CLI can't drift apart. User-chosen passwords must be **at least 8 characters** and are checked against a **common-password blocklist** — the top ~10k most common passwords (`app/auth/common_passwords.txt`, from [SecLists](https://github.com/danielmiessler/SecLists), MIT licence), so weak-but-long-enough choices like `password123` are rejected. There are deliberately **no character-composition rules** (per NIST SP 800-63B). Online guessing is further limited by [the number of tries](#how-often-one-may-try) and optional TOTP MFA. The env `ADMIN_PASSWORD` bootstrap is exempt (operator-set, not user input).

**Email transport** is provider-agnostic (`app/notifications/email.py`) — `EMAIL_BACKEND` picks the backend: `scaleway` (Scaleway Transactional Email HTTPS API via `SCALEWAY_SECRET_KEY` + `SCALEWAY_PROJECT_ID`, region `SCALEWAY_TEM_REGION` default `fr-par`), `resend` (Resend HTTPS API via `RESEND_API_KEY`), `smtp` (stdlib `smtplib`; works with Gmail locally), or the default `console` (logs the message + link, so local dev and tests need no credentials). The two HTTPS backends both work from **Render, which blocks outbound SMTP**. Adding another provider is a ~15-line `EmailSender` subclass. `EMAIL_FROM` must be a sender the backend accepts — for Scaleway/Resend an address on a domain verified with the provider (SPF/DKIM/DMARC), e.g. `noreply@owlgraph.org`; `APP_BASE_URL` sets the origin used in the emailed links.

**Two-factor auth (TOTP).** Users can enable an authenticator-app second factor (`POST /auth/mfa/setup` with the password → scan the returned `otpauth://` QR → `POST /auth/mfa/enable` with a code, which returns 10 one-time **recovery codes**). Once enabled, `login` returns `{mfa_required, mfa_token}` instead of an access token; the client exchanges that pending token + a 6-digit code (or a recovery code) at `POST /auth/mfa/verify` for the real token. TOTP uses `cryptography` (RFC 6238, ±1 step for clock drift); the secret + hashed recovery codes live as schemaless `User` props. Disabling requires a current code, and codes are [counted](#how-often-one-may-try) wherever one is asked for.

Protected routes use FastAPI `Depends`:

| Dependency | Requirement |
|---|---|
| `get_current_user` | A valid access token |
| `require_admin` | Role must be `admin` |
| `require_moderator` | Role must be `admin` or `moderator` (data-moderation / verification queue) |
| `require_contributor` | Role must be `admin` or `contributor` |

## How often one may try

A try is counted before it is answered; over the limit the answer is `429`. "Locked" means refused for 15 minutes, the next time for an hour, then for four hours, then for a day. The numbers stand at the top of `app/auth/router.py`, `app/routers/flags.py` and `app/routers/analytics.py`.

| What | Counted for | Limit | Kept in |
|---|---|---|---|
| Wrong passwords at the sign-in and at `/verify-email` | one email from one address | 5 in 15 minutes, then locked | database |
| | one email from all addresses | 100 in an hour | database |
| Sign-ins, right or wrong | one address | 60 in 15 minutes | memory |
| Wrong codes (`/mfa/verify`, `/mfa/enable`, `/mfa/disable`) | one account | 5 in 15 minutes, then locked | database |
| Wrong current passwords (`/change-password`, `/mfa/setup`, `DELETE /auth/me`) | one account | 5 in 15 minutes, then locked | database |
| Mails asked for (`/register`, `/resend-verification`, `/forgot-password`) | one inbox, from one address | 3 in 15 minutes, then locked | database |
| | one inbox, from all addresses | 10 in a day | database |
| | one address | 30 in an hour | memory |
| Reports (`POST /flags`) | one address; one account when signed in | 2 in an hour; 20 | memory |
| Usage events (`POST /analytics/event`) | one address | 240 in an hour | memory |

- **What a stranger can use up for somebody else does not lock.** The two limits over all addresses open again as soon as their window has room. A code or a current password is asked only of whoever has the password or an open session.
- **Getting it right forgets the wrong ones.** So does a password reset, for the sign-in.
- **No answer tells whether an email has an account**, nor does the time it takes: a sign-in compares a password for an unknown email too, and a registration hashes the new password before it looks the address up.

**Whose address.** `client_address` (`app/callers.py`) decides it for all of them. A visitor can send any header, and the first entry of `X-Forwarded-For` is the visitor's own, so only what the proxy in front writes itself counts: `CF-Connecting-IP` on Render, in our own setup what Caddy passes on ([`CLIENT_IP_HEADER`](configuration.md)). An IPv6 address counts as its /64 network, all of which belongs to one connection.

**What is kept.** The database (type `RateLimit`) counts what a restart must not start afresh. A row holds the times of the attempts and, in place of the email, the address and the account's id, a keyed hash of each. It is deleted a day after its last attempt or the end of its lock; the app looks every hour. A report keeps the hash of its sender's address until it is closed ([corrections](verification.md)).
