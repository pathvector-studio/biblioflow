import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from app.core.security import hash_token
from app.db.session import get_sessionmaker
from app.models import ApiKey

API = "/api/v1"


async def _create(c, **over):
    body = {"name": "cli", "scopes": ["read:papers"], "expires_in_days": 30, **over}
    r = await c.post(f"{API}/tokens", json=body)
    assert r.status_code == 201, r.text
    return r.json()


async def test_create_returns_plaintext_once_and_stores_hash_only(login):
    _, c = await login("a@example.com")
    t = await _create(c)
    assert t["token"].startswith("bf_pat_") and t["token_prefix"] == t["token"][:12]
    assert t["scopes"] == ["read:papers"] and t["expires_at"]
    listing = (await c.get(f"{API}/tokens")).json()
    assert len(listing) == 1
    assert "token" not in listing[0] and "token_hash" not in listing[0]
    assert t["token"] not in (await c.get(f"{API}/tokens")).text
    async with get_sessionmaker()() as db:
        key = (await db.execute(select(ApiKey))).scalar_one()
    assert key.token_hash == hash_token(t["token"])
    assert t["token"] not in (key.token_hash, key.token_prefix, key.name)


async def test_pat_authenticates_without_cookie_or_origin(login, make_client):
    _, c = await login("b@example.com")
    t = await _create(c)
    p = make_client(origin=None)
    r = await p.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {t['token']}"})
    assert r.status_code == 200 and r.json()["auth_method"] == "pat" and r.json()["scopes"] == ["read:papers"]
    async with get_sessionmaker()() as db:
        assert (await db.execute(select(ApiKey))).scalar_one().last_used_at is not None
    assert (await p.get(f"{API}/workspaces", headers={"Authorization": f"Bearer {t['token']}"})).status_code == 200


async def test_pat_invalid_variants(login, make_client):
    _, c = await login("c@example.com")
    t = await _create(c)
    p = make_client(origin=None)
    for h in (
        f"Bearer {t['token']}x",
        "Bearer bf_pat_doesnotexist",
        "Bearer notapat",
        f"Basic {t['token']}",
        "Bearer ",
    ):
        assert (await p.get(f"{API}/auth/me", headers={"Authorization": h})).status_code == 401, h


async def test_pat_revoke(login, make_client):
    _, c = await login("d@example.com")
    t = await _create(c)
    p = make_client(origin=None)
    h = {"Authorization": f"Bearer {t['token']}"}
    assert (await p.get(f"{API}/auth/me", headers=h)).status_code == 200
    assert (await c.delete(f"{API}/tokens/{t['id']}")).status_code == 204
    assert (await p.get(f"{API}/auth/me", headers=h)).status_code == 401
    assert (await c.get(f"{API}/tokens")).json()[0]["revoked_at"] is not None


async def test_pat_expired(login, make_client):
    _, c = await login("e@example.com")
    t = await _create(c)
    async with get_sessionmaker()() as db:
        await db.execute(update(ApiKey).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
        await db.commit()
    p = make_client(origin=None)
    assert (await p.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {t['token']}"})).status_code == 401


async def test_pat_never_expires_option(login):
    _, c = await login("f@example.com")
    t = await _create(c, expires_in_days=None)
    assert t["expires_at"] is None


async def test_pat_inactive_user_rejected(login, make_client):
    user, c = await login("g@example.com")
    t = await _create(c)
    async with get_sessionmaker()() as db:
        u = await db.get(type(user), user.id)
        u.is_active = False
        await db.commit()
    p = make_client(origin=None)
    assert (await p.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {t['token']}"})).status_code == 401


async def test_scope_enforcement(login, make_client):
    _, c = await login("h@example.com")
    ro = await _create(c, scopes=["read:papers"])
    rw = await _create(c, scopes=["read:papers", "write:papers"])
    p = make_client(origin=None)
    h_ro = {"Authorization": f"Bearer {ro['token']}"}
    h_rw = {"Authorization": f"Bearer {rw['token']}"}
    assert (await p.get(f"{API}/workspaces", headers=h_ro)).status_code == 200
    body = {"title": "A wished paper"}
    assert (await p.post(f"{API}/papers/metadata-only", json=body, headers=h_ro)).status_code == 403
    assert (await p.post(f"{API}/papers/metadata-only", json=body, headers=h_rw)).status_code == 201
    wo = await _create(c, scopes=["write:papers"])
    assert (await p.get(f"{API}/workspaces", headers={"Authorization": f"Bearer {wo['token']}"})).status_code == 403


async def test_pat_cannot_manage_tokens(login, make_client):
    _, c = await login("i@example.com")
    t = await _create(c, scopes=["read:papers", "write:papers"])
    p = make_client(origin=None)
    h = {"Authorization": f"Bearer {t['token']}"}
    assert (await p.post(f"{API}/tokens", json={"name": "x", "scopes": ["read:papers"]}, headers=h)).status_code == 403
    assert (await p.get(f"{API}/tokens", headers=h)).status_code == 403
    assert (await p.delete(f"{API}/tokens/{t['id']}", headers=h)).status_code == 403
    assert (await p.post(f"{API}/auth/logout", headers=h)).status_code == 403


async def test_token_validation_and_ownership(login):
    _, a = await login("j@example.com")
    _, b = await login("k@example.com")
    assert (await a.post(f"{API}/tokens", json={"name": "x", "scopes": ["admin"]})).status_code == 422
    assert (await a.post(f"{API}/tokens", json={"name": "x", "scopes": []})).status_code == 422
    t = await _create(a)
    assert (await b.delete(f"{API}/tokens/{t['id']}")).status_code == 404
    assert (await b.get(f"{API}/tokens")).json() == []
    assert (await a.get(f"{API}/tokens")).json()[0]["revoked_at"] is None


async def test_tokens_require_auth(client):
    assert (await client.get(f"{API}/tokens")).status_code == 401


async def test_pat_never_expires_authenticates(login, make_client):
    _, c = await login("neverexp@example.com")
    t = await _create(c, expires_in_days=None)
    assert t["expires_at"] is None
    p = make_client(origin=None)
    h = {"Authorization": f"Bearer {t['token']}"}
    assert (await p.get(f"{API}/auth/me", headers=h)).status_code == 200
    assert (await p.get(f"{API}/workspaces", headers=h)).status_code == 200


async def test_pat_expiry_and_revoke_boundaries(login, make_client):
    _, c = await login("bound@example.com")
    revoked = await _create(c, name="revoked", scopes=["read:papers", "write:papers"])
    expired = await _create(c, name="expired", scopes=["read:papers", "write:papers"])

    # Revoking twice is idempotent and preserves the first revoked_at timestamp.
    assert (await c.delete(f"{API}/tokens/{revoked['id']}")).status_code == 204
    first_revoked_at = next(x["revoked_at"] for x in (await c.get(f"{API}/tokens")).json() if x["id"] == revoked["id"])
    assert first_revoked_at is not None
    assert (await c.delete(f"{API}/tokens/{revoked['id']}")).status_code == 204
    second_revoked_at = next(x["revoked_at"] for x in (await c.get(f"{API}/tokens")).json() if x["id"] == revoked["id"])
    assert second_revoked_at == first_revoked_at

    # Force expiry on the second token (without ever using it).
    async with get_sessionmaker()() as db:
        await db.execute(
            update(ApiKey)
            .where(ApiKey.token_hash == hash_token(expired["token"]))
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await db.commit()

    p = make_client(origin=None)
    for tok in (revoked["token"], expired["token"]):
        digest = hash_token(tok)
        h = {"Authorization": f"Bearer {tok}"}
        for r in (
            await p.get(f"{API}/auth/me", headers=h),
            await p.get(f"{API}/workspaces", headers=h),
            await p.get(f"{API}/papers/light", headers=h),
            await p.post(f"{API}/papers/metadata-only", json={"title": "Blocked"}, headers=h),
        ):
            assert r.status_code == 401
            assert r.headers.get("www-authenticate") == "Bearer"
            assert tok not in r.text and digest not in r.text

    # Rejected tokens must never update last_used_at.
    async with get_sessionmaker()() as db:
        rows = (await db.execute(select(ApiKey))).scalars().all()
    assert all(k.last_used_at is None for k in rows)


async def test_pat_scope_boundaries_and_csrf_exemption(login, make_client):
    _, c = await login("scopes@example.com")
    ai_only = await _create(c, name="ai", scopes=["use:ai"])
    wo = await _create(c, name="wo", scopes=["write:papers"])

    p = make_client(origin=None)
    h_ai = {"Authorization": f"Bearer {ai_only['token']}"}
    me = await p.get(f"{API}/auth/me", headers=h_ai)
    assert me.status_code == 200 and me.json()["scopes"] == ["use:ai"]
    for url in (f"{API}/workspaces", f"{API}/papers/light"):
        r = await p.get(url, headers=h_ai)
        assert r.status_code == 403 and "read:papers" in r.json()["detail"]
    r = await p.post(f"{API}/papers/metadata-only", json={"title": "No write"}, headers=h_ai)
    assert r.status_code == 403 and "write:papers" in r.json()["detail"]

    # write:papers-only cannot list papers, but can write even with an evil Origin or case-varied scheme.
    h_wo = {"Authorization": f"Bearer {wo['token']}"}
    r = await p.get(f"{API}/papers/light", headers=h_wo)
    assert r.status_code == 403 and "read:papers" in r.json()["detail"]
    r = await p.post(
        f"{API}/papers/metadata-only",
        json={"title": "CSRF exempt write"},
        headers={**h_wo, "Origin": "https://evil.example"},
    )
    assert r.status_code == 201
    r = await p.post(
        f"{API}/papers/metadata-only",
        json={"title": "Lowercase scheme write"},
        headers={"Authorization": f"bearer   {wo['token']}"},
    )
    assert r.status_code == 201


async def test_pat_header_takes_precedence_over_session_cookie(login):
    _, c = await login("prec@example.com")
    ro = await _create(c, name="ro", scopes=["read:papers"])
    revoked = await _create(c, name="rev", scopes=["read:papers", "write:papers"])
    assert (await c.delete(f"{API}/tokens/{revoked['id']}")).status_code == 204

    # Invalid/revoked Bearer header must NOT fall back to the valid session cookie.
    for bad in (f"Bearer {revoked['token']}", "Bearer bf_pat_doesnotexist", "Basic invalid"):
        assert (await c.get(f"{API}/auth/me", headers={"Authorization": bad})).status_code == 401

    # Valid read-only PAT header overrides the session cookie and must NOT inherit session write scopes.
    h_ro = {"Authorization": f"Bearer {ro['token']}"}
    me = await c.get(f"{API}/auth/me", headers=h_ro)
    assert me.status_code == 200 and me.json()["auth_method"] == "pat" and me.json()["scopes"] == ["read:papers"]
    assert (await c.post(f"{API}/papers/metadata-only", json={"title": "No escalation"}, headers=h_ro)).status_code == 403
    # Session itself still works when Authorization header is absent.
    assert (await c.get(f"{API}/auth/me")).json()["auth_method"] == "session"


async def test_token_creation_input_boundaries(login):
    _, c = await login("input@example.com")
    for bad_days in (0, -1, 3651):
        r = await c.post(f"{API}/tokens", json={"name": "x", "scopes": ["read:papers"], "expires_in_days": bad_days})
        assert r.status_code == 422
    for bad_name in ("", "a" * 101):
        r = await c.post(f"{API}/tokens", json={"name": bad_name, "scopes": ["read:papers"]})
        assert r.status_code == 422

    t_min = await _create(c, name="min", expires_in_days=1)
    t_max = await _create(c, name="max", expires_in_days=3650)
    assert t_min["expires_at"] and t_max["expires_at"]

    dedup = await _create(c, name="dedup", scopes=["write:papers", "read:papers", "read:papers"])
    assert dedup["scopes"] == ["read:papers", "write:papers"]


async def test_pat_secret_not_leaked_in_responses_or_logs(login, make_client, caplog):
    caplog.set_level(logging.DEBUG)
    _, c = await login("noleak@example.com")
    t = await _create(c, name="secret-check", scopes=["read:papers"])
    plaintext = t["token"]
    digest = hash_token(plaintext)

    p = make_client(origin=None)
    h = {"Authorization": f"Bearer {plaintext}"}
    responses = [
        await p.get(f"{API}/auth/me", headers=h),
        await p.get(f"{API}/workspaces", headers=h),
        await p.post(f"{API}/papers/metadata-only", json={"title": "Forbidden"}, headers=h),
        await c.get(f"{API}/tokens"),
    ]
    assert (await c.delete(f"{API}/tokens/{t['id']}")).status_code == 204
    responses.append(await p.get(f"{API}/auth/me", headers=h))

    for r in responses:
        assert plaintext not in r.text
        assert digest not in r.text
    assert plaintext not in caplog.text
    assert digest not in caplog.text
