import asyncio
import logging
from datetime import timedelta

import jwt
import pytest
from sqlalchemy import select

from app.core.security import create_access_token, decode_access_token
from app.db.session import get_sessionmaker
from app.models import Workspace, WorkspaceMember

from conftest import ORIGIN

API = "/api/v1"
PW = "correct-horse-battery"


async def test_health(client):
    r = await client.get(f"{API}/healthz")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    r = await client.get(f"{API}/readyz")
    assert r.status_code == 200 and r.json()["checks"] == {"db": "ok", "redis": "ok"}
    assert r.headers["x-content-type-options"] == "nosniff"


async def test_setup_status_flips_after_first_user(make_client, create_user):
    # Unauthenticated: the login page asks it before anyone can sign in.
    anon = make_client(origin=None)
    r = await anon.get(f"{API}/auth/setup-status")
    assert r.status_code == 200 and r.json() == {"needs_first_user": True}
    await create_user("first@example.com")
    r = await anon.get(f"{API}/auth/setup-status")
    assert r.status_code == 200 and r.json() == {"needs_first_user": False}


async def test_login_success_and_cookie_attributes(client, create_user):
    await create_user("Alice@Example.com")
    r = await client.post(f"{API}/auth/login", json={"email": "alice@example.com", "password": PW})
    assert r.status_code == 200
    body = r.json()
    assert body["email"] == "alice@example.com" and "password_hash" not in body
    cookie = r.headers["set-cookie"].lower()
    assert cookie.startswith("bf_session=")
    for attr in ("httponly", "secure", "samesite=lax", "path=/", "max-age=43200"):
        assert attr in cookie
    assert "max-age=31536000" in r.headers["strict-transport-security"]
    me = await client.get(f"{API}/auth/me")
    assert me.status_code == 200
    assert me.json()["auth_method"] == "session"
    assert me.json()["user"]["email"] == "alice@example.com"


async def test_cookie_secure_and_hsts_follow_request_scheme(create_user, clean):
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    await create_user("scheme@example.com")
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver", headers={"Origin": ORIGIN}
    ) as c:
        r = await c.post(f"{API}/auth/login", json={"email": "scheme@example.com", "password": PW})
        assert r.status_code == 200
        cookie = r.headers["set-cookie"].lower()
        assert "httponly" in cookie and "secure" not in cookie
        assert "strict-transport-security" not in r.headers


async def test_login_failures_are_uniform(client, create_user):
    await create_user("bob@example.com")
    bad_pw = await client.post(f"{API}/auth/login", json={"email": "bob@example.com", "password": "nope-nope-nope"})
    no_user = await client.post(f"{API}/auth/login", json={"email": "ghost@example.com", "password": PW})
    assert bad_pw.status_code == no_user.status_code == 401
    assert bad_pw.json() == no_user.json()
    assert "set-cookie" not in bad_pw.headers


async def test_inactive_user_cannot_login(client, create_user):
    user = await create_user("off@example.com")
    async with get_sessionmaker()() as db:
        u = await db.get(type(user), user.id)
        u.is_active = False
        await db.commit()
    r = await client.post(f"{API}/auth/login", json={"email": "off@example.com", "password": PW})
    assert r.status_code == 401


async def test_me_requires_auth(client):
    assert (await client.get(f"{API}/auth/me")).status_code == 401
    client.cookies.set("bf_session", "garbage")
    assert (await client.get(f"{API}/auth/me")).status_code == 401


async def test_logout_revokes_session(login, make_client):
    _, c = await login("carol@example.com")
    token = c.cookies.get("bf_session")
    assert token
    assert (await c.get(f"{API}/auth/me")).status_code == 200
    r = await c.post(f"{API}/auth/logout")
    assert r.status_code == 204
    assert "bf_session" in r.headers["set-cookie"] and "max-age=0" in r.headers["set-cookie"].lower()
    # replay the old token with a fresh client
    c2 = make_client()
    c2.cookies.set("bf_session", token)
    assert (await c2.get(f"{API}/auth/me")).status_code == 401


async def test_expired_and_tampered_cookie(login, make_client):
    user, _ = await login("dave@example.com")
    expired, _, _ = create_access_token(user.id, expires_delta=timedelta(seconds=-10))
    valid, _, _ = create_access_token(user.id)
    head, payload, sig = valid.split(".")
    tampered = f"{head}.{payload}.{('A' if sig[0] != 'A' else 'B') + sig[1:]}"
    forged = jwt.encode({"sub": str(user.id), "jti": "x", "iat": 0, "exp": 9999999999, "typ": "session"}, "wrong" * 10, algorithm="HS256")
    for tok in (expired, tampered, forged):
        c = make_client()
        c.cookies.set("bf_session", tok)
        assert (await c.get(f"{API}/auth/me")).status_code == 401
    c = make_client()
    c.cookies.set("bf_session", valid)
    assert (await c.get(f"{API}/auth/me")).status_code == 200


async def test_login_rate_limit_per_ip_email(client, create_user):
    await create_user("erin@example.com")
    for _ in range(10):
        r = await client.post(f"{API}/auth/login", json={"email": "erin@example.com", "password": "bad-password-1"})
        assert r.status_code == 401
    r = await client.post(f"{API}/auth/login", json={"email": "erin@example.com", "password": PW})
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) >= 1
    # different email from the same IP is unaffected (per ip+email bucket)
    r = await client.post(f"{API}/auth/login", json={"email": "other@example.com", "password": PW})
    assert r.status_code == 401


async def test_login_rate_limit_per_ip(client):
    for i in range(30):
        r = await client.post(f"{API}/auth/login", json={"email": f"u{i}@example.com", "password": "bad-password-1"})
        assert r.status_code == 401
    r = await client.post(f"{API}/auth/login", json={"email": "u99@example.com", "password": "bad-password-1"})
    assert r.status_code == 429 and "retry-after" in r.headers


async def test_login_rate_limit_per_email_across_ips(create_user, clean):
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    await create_user("frank@example.com")
    for i in range(20):  # a fresh client IP each time: only the per-email bucket can trip
        transport = ASGITransport(app=app, client=(f"198.51.100.{i + 1}", 5000))
        async with AsyncClient(transport=transport, base_url="https://testserver", headers={"Origin": ORIGIN}) as c:
            r = await c.post(f"{API}/auth/login", json={"email": "frank@example.com", "password": "bad-password-1"})
            assert r.status_code == 401
    transport = ASGITransport(app=app, client=("198.51.100.99", 5000))
    async with AsyncClient(transport=transport, base_url="https://testserver", headers={"Origin": ORIGIN}) as c:
        r = await c.post(f"{API}/auth/login", json={"email": "frank@example.com", "password": PW})
        assert r.status_code == 429


async def test_register_disabled_by_default(client):
    r = await client.post(f"{API}/auth/register", json={"email": "x@example.com", "password": PW})
    assert r.status_code == 403


async def test_register_creates_personal_workspace(client, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "allow_registration", True)
    r = await client.post(f"{API}/auth/register", json={"email": "new@example.com", "password": PW, "display_name": "New"})
    assert r.status_code == 201 and r.json()["display_name"] == "New"
    dup = await client.post(f"{API}/auth/register", json={"email": "NEW@example.com", "password": PW})
    assert dup.status_code == 409
    weak = await client.post(f"{API}/auth/register", json={"email": "w@example.com", "password": "short"})
    assert weak.status_code == 422
    async with get_sessionmaker()() as db:
        rows = (await db.execute(select(Workspace, WorkspaceMember).join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id))).all()
    assert len(rows) == 1 and rows[0][0].kind.value == "personal" and rows[0][1].role.value == "owner"


async def test_csrf_login_not_required_but_logout_is(login, make_client):
    _, c = await login("frank@example.com")
    evil = await c.post(f"{API}/auth/logout", headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403
    # frontend/lib/api.ts (describeError) matches this exact detail to explain CORS_ALLOWED_ORIGINS.
    assert evil.json() == {"detail": "Origin not allowed"}
    assert (await c.get(f"{API}/auth/me")).status_code == 200  # session survives


async def test_security_headers_and_cors(client):
    r = await client.options(
        f"{API}/auth/login",
        headers={"Origin": ORIGIN, "Access-Control-Request-Method": "POST"},
    )
    assert r.headers["access-control-allow-origin"] == ORIGIN
    assert r.headers["access-control-allow-credentials"] == "true"
    r = await client.options(
        f"{API}/auth/login",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert "access-control-allow-origin" not in r.headers
    r = await client.get(f"{API}/healthz")
    assert r.headers["x-frame-options"] == "DENY"
    assert "strict-transport-security" in r.headers


async def test_oversized_body_rejected(client):
    r = await client.post(f"{API}/auth/login", content=b"x" * (1024 * 1024 + 1), headers={"Content-Type": "application/json"})
    assert r.status_code == 413


async def test_docs_disabled(client):
    assert (await client.get("/api/docs")).status_code == 404
    assert (await client.get("/api/openapi.json")).status_code == 404


async def test_cli_create_user_service_makes_workspace(create_user):
    user = await create_user("cli@example.com", admin=True)
    assert user.is_admin
    async with get_sessionmaker()() as db:
        ws = (await db.execute(select(Workspace).where(Workspace.owner_id == user.id))).scalars().all()
    assert len(ws) == 1 and ws[0].slug.startswith("personal-")


async def test_csrf_origin_and_referer_boundaries(login, make_client):
    _, c = await login("csrf@example.com")
    session_cookie = c.cookies.get("bf_session")
    assert session_cookie
    paper_id = (await c.post(f"{API}/papers/metadata-only", json={"title": "CSRF target"})).json()["id"]

    # Unauthenticated unsafe request with evil Origin gets 401 (auth runs before CSRF).
    anon = make_client(origin="https://evil.example")
    assert (await anon.post(f"{API}/auth/logout")).status_code == 401

    bare = make_client(origin=None)
    bare.cookies.set("bf_session", session_cookie)

    # Safe methods are exempt from Origin/Referer checks.
    assert (await bare.get(f"{API}/auth/me")).status_code == 200
    assert (await bare.get(f"{API}/workspaces", headers={"Origin": "https://evil.example"})).status_code == 200

    # Unsafe methods (POST / PATCH / DELETE) fail with 403 when Origin/Referer are missing or disallowed.
    bad_header_sets = [
        {},
        {"Origin": "null"},
        {"Origin": "https://evil.example", "Referer": f"{ORIGIN}/papers"},
        {"Referer": f"{ORIGIN}.evil.io/papers"},
    ]
    for headers in bad_header_sets:
        assert (await bare.post(f"{API}/papers/metadata-only", json={"title": "Blocked"}, headers=headers)).status_code == 403
        assert (await bare.patch(f"{API}/papers/{paper_id}", json={"title": "Blocked"}, headers=headers)).status_code == 403
        assert (await bare.delete(f"{API}/papers/{paper_id}", headers=headers)).status_code == 403
        assert (await bare.post(f"{API}/auth/logout", headers=headers)).status_code == 403

    # Allowed Referer without Origin succeeds for unsafe methods.
    ref_ok = {"Referer": f"{ORIGIN}/papers/new"}
    created = await bare.post(f"{API}/papers/metadata-only", json={"title": "Referer ok"}, headers=ref_ok)
    assert created.status_code == 201
    new_id = created.json()["id"]
    assert (await bare.patch(f"{API}/papers/{new_id}", json={"title": "Referer patched"}, headers=ref_ok)).status_code == 200
    assert (await bare.delete(f"{API}/papers/{new_id}", headers=ref_ok)).status_code == 204


async def test_existing_session_revoked_when_user_deactivated(login):
    user, c = await login("deact@example.com")
    assert (await c.get(f"{API}/auth/me")).status_code == 200
    async with get_sessionmaker()() as db:
        u = await db.get(type(user), user.id)
        u.is_active = False
        await db.commit()
    assert (await c.get(f"{API}/auth/me")).status_code == 401
    assert (await c.get(f"{API}/workspaces")).status_code == 401


async def test_logout_revokes_only_current_session(login, make_client):
    _, c1 = await login("multi@example.com")
    c2 = make_client()
    assert (await c2.post(f"{API}/auth/login", json={"email": "multi@example.com", "password": PW})).status_code == 200
    tok1 = c1.cookies.get("bf_session")
    assert (await c1.post(f"{API}/auth/logout")).status_code == 204

    replay = make_client()
    replay.cookies.set("bf_session", tok1)
    assert (await replay.get(f"{API}/auth/me")).status_code == 401
    assert (await c2.get(f"{API}/auth/me")).status_code == 200


async def test_password_change_revokes_old_cookie_enforces_csrf_and_rate_limit(login, make_client):
    _, c = await login("pwbound@example.com")
    old_cookie = c.cookies.get("bf_session")
    assert old_cookie
    new_pw = "brand-new-strong-password"

    # CSRF blocks password change without an allowed Origin/Referer.
    no_origin = make_client(origin=None)
    no_origin.cookies.set("bf_session", old_cookie)
    assert (await no_origin.post(f"{API}/auth/password", json={"current_password": PW, "new_password": new_pw})).status_code == 403

    # Valid password change revokes the old cookie immediately (jti denylist) and issues a working cookie.
    r = await c.post(f"{API}/auth/password", json={"current_password": PW, "new_password": new_pw})
    assert r.status_code == 204
    assert (await c.get(f"{API}/auth/me")).status_code == 200
    replay = make_client()
    replay.cookies.set("bf_session", old_cookie)
    assert (await replay.get(f"{API}/auth/me")).status_code == 401

    # Rate limit: 5 attempts per window (1 succeeded above + 4 wrong attempts -> 6th hits 429).
    for _ in range(4):
        assert (await c.post(f"{API}/auth/password", json={"current_password": "wrong-password-1", "new_password": new_pw})).status_code == 400
    limited = await c.post(f"{API}/auth/password", json={"current_password": new_pw, "new_password": "third-strong-password"})
    assert limited.status_code == 429 and int(limited.headers["retry-after"]) >= 1


async def test_auth_secrets_not_leaked_in_responses_or_logs(client, create_user, caplog):
    from app.core.config import get_settings

    caplog.set_level(logging.DEBUG)
    secret_pw = "p" * 20
    wrong_pw = "w" * 20
    user = await create_user("noleak-auth@example.com", password=secret_pw)
    jwt_secret = get_settings().jwt_secret.get_secret_value()

    responses = [
        await client.post(f"{API}/auth/login", json={"email": "noleak-auth@example.com", "password": wrong_pw}),
        await client.post(f"{API}/auth/login", json={"email": "noleak-auth@example.com", "password": secret_pw}),
        await client.get(f"{API}/auth/me"),
        await client.post(f"{API}/auth/password", json={"current_password": wrong_pw, "new_password": "n" * 20}),
        await client.post(f"{API}/auth/logout"),
    ]
    secrets_to_hide = (secret_pw, wrong_pw, user.password_hash, jwt_secret)
    for r in responses:
        for s in secrets_to_hide:
            assert s not in r.text
    for s in secrets_to_hide:
        assert s not in caplog.text
