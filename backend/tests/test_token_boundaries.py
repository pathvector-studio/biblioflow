"""Additional boundary tests for Personal Access Tokens (PATs) and /api/v1/tokens.

Covers non-overlapping edges beyond test_tokens_api.py, test_auth_api.py, test_rbac.py,
test_nul_inputs.py, and test_security.py:
- Schema & crypto unit edges: default 90-day expiry, exact 1/100-char & Unicode names,
  NUL positions, scope deduplication/sorting and invalid variants, extra field stripping,
  PAT uniqueness and hash determinism, multi-scope require_scopes error formatting, and
  rejection of whitespace-only token names.
- API & lifecycle edges: unauthenticated POST/DELETE 401s, unsupported HTTP methods 405,
  CSRF on session mutations, PAT+session precedence on /tokens, all-3-scope PAT denial on
  session-only routes, system-admin cross-user isolation, malformed/uppercase/hard-deleted
  UUIDs, list ordering (newest-first) and visibility of expired/revoked tokens, bulk token
  creation, last_used_at 60s throttling (including 403 vs 401), exact expiry boundary,
  sibling-token isolation, independence from logout/password change, user reactivation and
  delete cascade, Authorization header parsing and uniform 401s, use:ai scope gate, and
  concurrent create/revoke/auth races.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import delete, select, update

from app.api.deps import LAST_USED_INTERVAL, Principal, require_scopes
from app.core.security import ALL_SCOPES, PAT_DISPLAY_PREFIX_LEN, PAT_PREFIX, generate_pat, hash_token
from app.db.session import get_sessionmaker
from app.models import ApiKey, User
from app.schemas.token import TokenCreate
from conftest import ORIGIN

API = "/api/v1"
NUL = "\x00"


async def _create_token(c, **over) -> dict:
    body = {"name": "tok", "scopes": ["read:papers"], **over}
    r = await c.post(f"{API}/tokens", json=body)
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------- pure unit / schema boundaries (no DB)
def test_token_create_schema_valid_boundaries():
    default = TokenCreate(name="a", scopes=["read:papers"])
    assert default.name == "a"
    assert default.scopes == ["read:papers"]
    assert default.expires_in_days == 90

    max_unicode = "あ" * 100
    t_max = TokenCreate(
        name=max_unicode,
        scopes=["use:ai", "write:papers", "read:papers", "use:ai"],
        expires_in_days=3650,
        # Extra fields are ignored by default in Pydantic v2.
        user_id=str(uuid.uuid4()),
        revoked_at="2020-01-01T00:00:00Z",
    )
    assert t_max.name == max_unicode
    assert t_max.scopes == ["read:papers", "use:ai", "write:papers"]
    assert t_max.expires_in_days == 3650
    assert not hasattr(t_max, "user_id")
    assert not hasattr(t_max, "revoked_at")

    t_min = TokenCreate(name="x", scopes=["use:ai"], expires_in_days=1)
    assert t_min.expires_in_days == 1

    t_never = TokenCreate(name="x", scopes=["write:papers"], expires_in_days=None)
    assert t_never.expires_in_days is None


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "", "scopes": ["read:papers"]},
        {"name": "x" * 101, "scopes": ["read:papers"]},
        {"name": "あ" * 101, "scopes": ["read:papers"]},
        {"name": None, "scopes": ["read:papers"]},
        {"name": 123, "scopes": ["read:papers"]},
        {"name": NUL, "scopes": ["read:papers"]},
        {"name": f"{NUL}cli", "scopes": ["read:papers"]},
        {"name": f"cli{NUL}", "scopes": ["read:papers"]},
        {"name": f"a{NUL}b", "scopes": ["read:papers"]},
        {"name": "ok", "scopes": []},
        {"name": "ok", "scopes": None},
        {"name": "ok", "scopes": "read:papers"},
        {"name": "ok", "scopes": ["READ:PAPERS"]},
        {"name": "ok", "scopes": [" read:papers "]},
        {"name": "ok", "scopes": [f"read:papers{NUL}"]},
        {"name": "ok", "scopes": ["read:papers", "admin"]},
        {"name": "ok", "scopes": ["read:papers"], "expires_in_days": 0},
        {"name": "ok", "scopes": ["read:papers"], "expires_in_days": -1},
        {"name": "ok", "scopes": ["read:papers"], "expires_in_days": -999},
        {"name": "ok", "scopes": ["read:papers"], "expires_in_days": 3651},
        {"name": "ok", "scopes": ["read:papers"], "expires_in_days": 1.5},
        {"name": "ok", "scopes": ["read:papers"], "expires_in_days": "abc"},
        {"name": "ok", "scopes": ["read:papers"], "expires_in_days": {}},
    ],
)
def test_token_create_schema_invalid_inputs(payload):
    with pytest.raises(ValidationError):
        TokenCreate(**payload)


@pytest.mark.parametrize("blank_name", ["   ", "\t\n"])
def test_token_create_rejects_whitespace_only_name(blank_name):
    with pytest.raises(ValidationError):
        TokenCreate(name=blank_name, scopes=["read:papers"])


def test_generate_pat_uniqueness_and_hash_boundaries():
    generated = [generate_pat() for _ in range(50)]
    plaintexts = [t for t, _, _ in generated]
    digests = [d for _, _, d in generated]
    assert len(set(plaintexts)) == 50
    assert len(set(digests)) == 50
    for plaintext, prefix, digest in generated:
        assert plaintext.startswith(PAT_PREFIX)
        assert prefix == plaintext[:PAT_DISPLAY_PREFIX_LEN]
        assert len(digest) == 64 and digest == digest.lower()
        assert hash_token(plaintext) == digest

    for sample in ("", NUL, "日本語トークン", PAT_PREFIX + "a" * 4096):
        h = hash_token(sample)
        assert len(h) == 64 and all(ch in "0123456789abcdef" for ch in h)
        assert hash_token(sample) == h


async def test_require_scopes_multiple_missing_scopes_error_detail():
    dep = require_scopes("read:papers", "write:papers", "use:ai")
    dummy_user = SimpleNamespace(id=uuid.uuid4())

    p_partial = Principal(user=dummy_user, auth_method="pat", scopes=frozenset({"read:papers"}))
    with pytest.raises(HTTPException) as exc:
        await dep(principal=p_partial)
    assert exc.value.status_code == 403
    assert exc.value.detail == "Missing scope: write:papers, use:ai"

    p_empty = Principal(user=dummy_user, auth_method="pat", scopes=frozenset())
    with pytest.raises(HTTPException) as exc:
        await dep(principal=p_empty)
    assert exc.value.status_code == 403
    assert exc.value.detail == "Missing scope: read:papers, write:papers, use:ai"

    p_full = Principal(user=dummy_user, auth_method="pat", scopes=frozenset(ALL_SCOPES))
    assert await dep(principal=p_full) is p_full


# ---------------------------------------------------------------- integration boundaries (DB + Redis)
async def test_token_creation_default_expiry_exact_windows_and_schema_shape(login):
    _, c = await login("shape@example.com")

    before = datetime.now(UTC)
    t_default = await _create_token(c, name="default-90")
    after = datetime.now(UTC)

    expected_out_keys = {
        "id",
        "name",
        "token_prefix",
        "scopes",
        "expires_at",
        "last_used_at",
        "revoked_at",
        "created_at",
    }
    assert set(t_default.keys()) == expected_out_keys | {"token"}
    assert t_default["last_used_at"] is None
    assert t_default["revoked_at"] is None

    exp_default = datetime.fromisoformat(t_default["expires_at"])
    assert before + timedelta(days=90) - timedelta(seconds=5) <= exp_default <= after + timedelta(days=90) + timedelta(seconds=5)

    t_min = await _create_token(c, name="a", expires_in_days=1)
    t_max = await _create_token(c, name="あ" * 100, expires_in_days=3650)
    exp_min = datetime.fromisoformat(t_min["expires_at"])
    exp_max = datetime.fromisoformat(t_max["expires_at"])
    assert before + timedelta(days=1) - timedelta(seconds=5) <= exp_min <= datetime.now(UTC) + timedelta(days=1) + timedelta(seconds=5)
    assert before + timedelta(days=3650) - timedelta(seconds=5) <= exp_max <= datetime.now(UTC) + timedelta(days=3650) + timedelta(seconds=5)

    # Special characters, non-NUL control characters, duplicate names, and ignored extra fields.
    special_name = """<script>"'--;\tcli"""
    t_spec1 = await _create_token(
        c,
        name=special_name,
        scopes=["use:ai", "write:papers", "read:papers"],
        id=str(uuid.uuid4()),
        user_id=str(uuid.uuid4()),
        revoked_at="2020-01-01T00:00:00Z",
        token_hash="0" * 64,
    )
    t_spec2 = await _create_token(c, name=special_name, scopes=["read:papers"])
    assert t_spec1["name"] == special_name
    assert t_spec1["scopes"] == ["read:papers", "use:ai", "write:papers"]
    assert t_spec1["revoked_at"] is None
    assert t_spec1["id"] != t_spec2["id"]
    assert t_spec1["token"] != t_spec2["token"]

    listing = (await c.get(f"{API}/tokens")).json()
    assert len(listing) == 5
    for item in listing:
        assert set(item.keys()) == expected_out_keys


async def test_token_invalid_payloads_and_missing_fields_leave_no_rows(login):
    _, c = await login("invalid@example.com")
    bad_bodies = [
        {},
        {"name": "only-name"},
        {"scopes": ["read:papers"]},
        {"name": None, "scopes": ["read:papers"]},
        {"name": "x", "scopes": None},
        {"name": "x", "scopes": "read:papers"},
        {"name": "x", "scopes": ["READ:PAPERS"]},
        {"name": "x", "scopes": [" read:papers "]},
        {"name": "x", "scopes": ["read:papers", "admin"]},
        {"name": NUL, "scopes": ["read:papers"]},
        {"name": f"{NUL}lead", "scopes": ["read:papers"]},
        {"name": f"trail{NUL}", "scopes": ["read:papers"]},
        {"name": "x", "scopes": ["read:papers"], "expires_in_days": 1.5},
        {"name": "x", "scopes": ["read:papers"], "expires_in_days": "ninety"},
    ]
    for body in bad_bodies:
        r = await c.post(f"{API}/tokens", json=body)
        assert r.status_code == 422, (body, r.status_code, r.text)

    r_bad_json = await c.post(f"{API}/tokens", content=b"{not-json", headers={"Content-Type": "application/json"})
    assert r_bad_json.status_code == 422

    assert (await c.get(f"{API}/tokens")).json() == []


async def test_tokens_unauthenticated_and_unsupported_methods(login, make_client):
    anon = make_client(origin=ORIGIN)
    random_id = uuid.uuid4()
    for r in (
        await anon.get(f"{API}/tokens"),
        await anon.post(f"{API}/tokens", json={"name": "anon", "scopes": ["read:papers"]}),
        await anon.delete(f"{API}/tokens/{random_id}"),
    ):
        assert r.status_code == 401
        assert r.headers.get("www-authenticate") == "Bearer"

    _, c = await login("methods@example.com")
    t = await _create_token(c)
    for r in (
        await c.put(f"{API}/tokens", json={"name": "x", "scopes": ["read:papers"]}),
        await c.patch(f"{API}/tokens", json={"name": "x"}),
        await c.delete(f"{API}/tokens"),
        await c.get(f"{API}/tokens/{t['id']}"),
        await c.post(f"{API}/tokens/{t['id']}"),
        await c.put(f"{API}/tokens/{t['id']}"),
        await c.patch(f"{API}/tokens/{t['id']}", json={"name": "renamed"}),
    ):
        assert r.status_code == 405


async def test_tokens_csrf_protection_on_session_mutations(login, make_client):
    _, c = await login("csrf-tok@example.com")
    t = await _create_token(c, name="keep-alive")
    session_cookie = c.cookies.get("bf_session")
    assert session_cookie

    bare = make_client(origin=None)
    bare.cookies.set("bf_session", session_cookie)

    # Safe GET is CSRF-exempt even without Origin or with a foreign Origin.
    assert (await bare.get(f"{API}/tokens")).status_code == 200
    assert (await bare.get(f"{API}/tokens", headers={"Origin": "https://evil.example"})).status_code == 200

    # Unsafe POST/DELETE require an allowed Origin or Referer.
    for bad_headers in (
        {},
        {"Origin": "null"},
        {"Origin": "https://evil.example"},
        {"Origin": "https://evil.example", "Referer": f"{ORIGIN}/settings"},
        {"Referer": f"{ORIGIN}.evil.io/settings"},
    ):
        assert (
            await bare.post(f"{API}/tokens", json={"name": "csrf", "scopes": ["read:papers"]}, headers=bad_headers)
        ).status_code == 403
        assert (await bare.delete(f"{API}/tokens/{t['id']}", headers=bad_headers)).status_code == 403

    # Neither created nor revoked.
    listing = (await c.get(f"{API}/tokens")).json()
    assert len(listing) == 1 and listing[0]["revoked_at"] is None

    # Allowed Referer without Origin succeeds for both POST and DELETE.
    ref_ok = {"Referer": f"{ORIGIN}/settings/tokens"}
    created = await bare.post(f"{API}/tokens", json={"name": "via-referer", "scopes": ["read:papers"]}, headers=ref_ok)
    assert created.status_code == 201
    assert (await bare.delete(f"{API}/tokens/{created.json()['id']}", headers=ref_ok)).status_code == 204


async def test_pat_denied_on_token_and_session_routes_even_with_all_scopes_or_cookie(login, make_client):
    _, c = await login("allscopes@example.com")
    full = await _create_token(c, name="full", scopes=list(ALL_SCOPES))
    revoked = await _create_token(c, name="rev", scopes=["read:papers"])
    assert (await c.delete(f"{API}/tokens/{revoked['id']}")).status_code == 204

    p = make_client(origin=None)
    h_full = {"Authorization": f"Bearer {full['token']}"}
    for r in (
        await p.get(f"{API}/tokens", headers=h_full),
        await p.post(f"{API}/tokens", json={"name": "nested", "scopes": ["read:papers"]}, headers=h_full),
        await p.delete(f"{API}/tokens/{full['id']}", headers=h_full),
        await p.post(f"{API}/auth/logout", headers=h_full),
        await p.post(
            f"{API}/auth/password",
            json={"current_password": "correct-horse-battery", "new_password": "another-strong-password"},
            headers=h_full,
        ),
    ):
        assert r.status_code == 403
        assert r.json()["detail"] == "Session authentication required"

    # Bearer header overrides valid session cookie on /tokens too (403, not 200/201/204).
    assert (await c.get(f"{API}/tokens", headers=h_full)).status_code == 403
    assert (await c.post(f"{API}/tokens", json={"name": "blocked", "scopes": ["read:papers"]}, headers=h_full)).status_code == 403
    assert (await c.delete(f"{API}/tokens/{full['id']}", headers=h_full)).status_code == 403

    # Revoked or unknown Bearer header with valid session cookie gets 401 (no fallback to session).
    unknown_pat = PAT_PREFIX + "0" * 40
    for h_bad in ({"Authorization": f"Bearer {revoked['token']}"}, {"Authorization": f"Bearer {unknown_pat}"}):
        assert (await c.get(f"{API}/tokens", headers=h_bad)).status_code == 401
        assert (await c.post(f"{API}/tokens", json={"name": "blocked", "scopes": ["read:papers"]}, headers=h_bad)).status_code == 401


async def test_token_delete_path_boundaries_and_cross_user_including_admin(login, create_user, make_client):
    _, alice = await login("alice-tok@example.com")
    _, bob = await login("bob-tok@example.com")
    await create_user("sysadmin-tok@example.com", admin=True)
    admin = make_client()
    assert (
        await admin.post(f"{API}/auth/login", json={"email": "sysadmin-tok@example.com", "password": "correct-horse-battery"})
    ).status_code == 200

    t_alice = await _create_token(alice, name="alice-key")

    # Malformed UUID path parameters -> 422.
    for bad_id in ("not-a-uuid", "12345", "zzzzzzzz-zzzz-zzzz-zzzz-zzzzzzzzzzzz"):
        assert (await alice.delete(f"{API}/tokens/{bad_id}")).status_code == 422

    # Non-existent UUID and another user's token ID produce identical 404 bodies.
    missing = await bob.delete(f"{API}/tokens/{uuid.uuid4()}")
    other = await bob.delete(f"{API}/tokens/{t_alice['id']}")
    assert missing.status_code == other.status_code == 404
    assert missing.json() == other.json()

    # System admin also cannot list or revoke another user's tokens.
    assert (await admin.get(f"{API}/tokens")).json() == []
    admin_del = await admin.delete(f"{API}/tokens/{t_alice['id']}")
    assert admin_del.status_code == 404 and admin_del.json() == missing.json()

    # Alice's token is still active.
    p = make_client(origin=None)
    assert (await p.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {t_alice['token']}"})).status_code == 200

    # Uppercase UUID revokes own token cleanly.
    assert (await alice.delete(f"{API}/tokens/{t_alice['id'].upper()}")).status_code == 204
    assert (await p.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {t_alice['token']}"})).status_code == 401

    # Revoking an already-expired token returns 204 and sets revoked_at (idempotent).
    t_exp = await _create_token(alice, name="expired-to-revoke")
    async with get_sessionmaker()() as db:
        await db.execute(
            update(ApiKey)
            .where(ApiKey.id == uuid.UUID(t_exp["id"]))
            .values(expires_at=datetime.now(UTC) - timedelta(minutes=5))
        )
        await db.commit()
    assert (await alice.delete(f"{API}/tokens/{t_exp['id']}")).status_code == 204
    first_rev = next(x["revoked_at"] for x in (await alice.get(f"{API}/tokens")).json() if x["id"] == t_exp["id"])
    assert first_rev is not None
    assert (await alice.delete(f"{API}/tokens/{t_exp['id']}")).status_code == 204
    second_rev = next(x["revoked_at"] for x in (await alice.get(f"{API}/tokens")).json() if x["id"] == t_exp["id"])
    assert second_rev == first_rev

    # Hard-deleted row returns 404 cleanly.
    async with get_sessionmaker()() as db:
        await db.execute(delete(ApiKey).where(ApiKey.id == uuid.UUID(t_exp["id"])))
        await db.commit()
    assert (await alice.delete(f"{API}/tokens/{t_exp['id']}")).status_code == 404


async def test_token_list_ordering_visibility_and_many_tokens(login):
    _, c = await login("order@example.com")
    t1 = await _create_token(c, name="oldest")
    t2 = await _create_token(c, name="middle-revoked")
    t3 = await _create_token(c, name="newest-expired")

    base = datetime.now(UTC) - timedelta(hours=3)
    async with get_sessionmaker()() as db:
        await db.execute(update(ApiKey).where(ApiKey.id == uuid.UUID(t1["id"])).values(created_at=base))
        await db.execute(
            update(ApiKey).where(ApiKey.id == uuid.UUID(t2["id"])).values(created_at=base + timedelta(hours=1))
        )
        await db.execute(
            update(ApiKey)
            .where(ApiKey.id == uuid.UUID(t3["id"]))
            .values(created_at=base + timedelta(hours=2), expires_at=base + timedelta(hours=2, minutes=1))
        )
        await db.commit()

    assert (await c.delete(f"{API}/tokens/{t2['id']}")).status_code == 204

    listing = (await c.get(f"{API}/tokens")).json()
    assert [x["id"] for x in listing] == [t3["id"], t2["id"], t1["id"]]
    assert listing[0]["revoked_at"] is None  # expired but not revoked
    assert listing[1]["revoked_at"] is not None  # revoked remains visible
    assert listing[2]["revoked_at"] is None

    # Creating 25 additional tokens succeeds with no artificial cap; all appear in listing.
    extra_ids = set()
    for i in range(25):
        tok = await _create_token(c, name=f"bulk-{i}")
        extra_ids.add(tok["id"])
    assert len(extra_ids) == 25
    full_listing = (await c.get(f"{API}/tokens")).json()
    assert len(full_listing) == 28


async def test_pat_last_used_at_throttling_and_403_updates_last_used(login, make_client):
    _, c = await login("lastused@example.com")
    t = await _create_token(c, name="throttle", scopes=["read:papers"])
    p = make_client(origin=None)
    h = {"Authorization": f"Bearer {t['token']}"}

    # First auth via a 403 scope-denied route still records last_used_at (PAT authenticated before scope check).
    assert (await p.post(f"{API}/papers/metadata-only", json={"title": "No write"}, headers=h)).status_code == 403
    async with get_sessionmaker()() as db:
        first_used = (await db.execute(select(ApiKey.last_used_at).where(ApiKey.id == uuid.UUID(t["id"])))).scalar_one()
    assert first_used is not None

    # Immediate reuse within LAST_USED_INTERVAL (< 60s) must NOT overwrite last_used_at.
    assert (await p.get(f"{API}/auth/me", headers=h)).status_code == 200
    async with get_sessionmaker()() as db:
        second_used = (await db.execute(select(ApiKey.last_used_at).where(ApiKey.id == uuid.UUID(t["id"])))).scalar_one()
    assert second_used == first_used

    # Backdate last_used_at to 30s ago (< 60s): still throttled.
    half_window = datetime.now(UTC) - (LAST_USED_INTERVAL / 2)
    async with get_sessionmaker()() as db:
        await db.execute(update(ApiKey).where(ApiKey.id == uuid.UUID(t["id"])).values(last_used_at=half_window))
        await db.commit()
    assert (await p.get(f"{API}/auth/me", headers=h)).status_code == 200
    async with get_sessionmaker()() as db:
        still_half = (await db.execute(select(ApiKey.last_used_at).where(ApiKey.id == uuid.UUID(t["id"])))).scalar_one()
    assert still_half == half_window

    # Backdate last_used_at past LAST_USED_INTERVAL (>= 60s): next use refreshes last_used_at.
    past_window = datetime.now(UTC) - LAST_USED_INTERVAL - timedelta(seconds=1)
    async with get_sessionmaker()() as db:
        await db.execute(update(ApiKey).where(ApiKey.id == uuid.UUID(t["id"])).values(last_used_at=past_window))
        await db.commit()
    assert (await p.get(f"{API}/auth/me", headers=h)).status_code == 200
    async with get_sessionmaker()() as db:
        refreshed = (await db.execute(select(ApiKey.last_used_at).where(ApiKey.id == uuid.UUID(t["id"])))).scalar_one()
    assert refreshed > past_window


async def test_pat_expiry_boundary_sibling_isolation_and_user_lifecycle(login, make_client):
    user, c = await login("life@example.com")
    tok_a = await _create_token(c, name="a", scopes=["read:papers"])
    tok_b = await _create_token(c, name="b", scopes=["read:papers"])
    p = make_client(origin=None)
    ha = {"Authorization": f"Bearer {tok_a['token']}"}
    hb = {"Authorization": f"Bearer {tok_b['token']}"}

    # Exact near-future expiry (+30s) succeeds; exact past-or-now expiry fails.
    async with get_sessionmaker()() as db:
        await db.execute(
            update(ApiKey)
            .where(ApiKey.id == uuid.UUID(tok_a["id"]))
            .values(expires_at=datetime.now(UTC) + timedelta(seconds=30))
        )
        await db.commit()
    assert (await p.get(f"{API}/auth/me", headers=ha)).status_code == 200

    async with get_sessionmaker()() as db:
        await db.execute(
            update(ApiKey)
            .where(ApiKey.id == uuid.UUID(tok_a["id"]))
            .values(expires_at=datetime.now(UTC))
        )
        await db.commit()
    assert (await p.get(f"{API}/auth/me", headers=ha)).status_code == 401
    # Sibling token B is unaffected.
    assert (await p.get(f"{API}/auth/me", headers=hb)).status_code == 200

    # Revoking token A does not affect sibling token B.
    assert (await c.delete(f"{API}/tokens/{tok_a['id']}")).status_code == 204
    assert (await p.get(f"{API}/auth/me", headers=hb)).status_code == 200

    # Password change and session logout do NOT revoke active PATs.
    r_pw = await c.post(
        f"{API}/auth/password",
        json={"current_password": "correct-horse-battery", "new_password": "brand-new-strong-password"},
    )
    assert r_pw.status_code == 204
    assert (await p.get(f"{API}/auth/me", headers=hb)).status_code == 200
    assert (await c.post(f"{API}/auth/logout")).status_code == 204
    assert (await p.get(f"{API}/auth/me", headers=hb)).status_code == 200

    # Deactivating user rejects PAT; reactivating user restores it.
    async with get_sessionmaker()() as db:
        u = await db.get(User, user.id)
        u.is_active = False
        await db.commit()
    assert (await p.get(f"{API}/auth/me", headers=hb)).status_code == 401

    async with get_sessionmaker()() as db:
        u = await db.get(User, user.id)
        u.is_active = True
        await db.commit()
    assert (await p.get(f"{API}/auth/me", headers=hb)).status_code == 200

    # Deleting user cascades to api_keys and invalidates the PAT.
    async with get_sessionmaker()() as db:
        await db.execute(delete(User).where(User.id == user.id))
        await db.commit()
        remaining = (await db.execute(select(ApiKey).where(ApiKey.user_id == user.id))).scalars().all()
    assert remaining == []
    assert (await p.get(f"{API}/auth/me", headers=hb)).status_code == 401


async def test_pat_authorization_header_parsing_and_uniform_401(login, make_client):
    user, c = await login("hdr@example.com")
    active = await _create_token(c, name="active", scopes=["read:papers"])
    revoked = await _create_token(c, name="revoked", scopes=["read:papers"])
    expired = await _create_token(c, name="expired", scopes=["read:papers"])
    assert (await c.delete(f"{API}/tokens/{revoked['id']}")).status_code == 204
    async with get_sessionmaker()() as db:
        await db.execute(
            update(ApiKey)
            .where(ApiKey.id == uuid.UUID(expired["id"]))
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=5))
        )
        await db.commit()

    p = make_client(origin=None)
    # Case-varied scheme and trailing whitespace around token are accepted.
    for hdr in (
        f"BEARER {active['token']}",
        f"BeArEr {active['token']}",
        f"Bearer {active['token']}   ",
    ):
        assert (await p.get(f"{API}/auth/me", headers={"Authorization": hdr})).status_code == 200, hdr

    # Malformed Authorization headers and query-parameter tokens are rejected.
    long_pat = PAT_PREFIX + "a" * 4096
    unknown_pat = PAT_PREFIX + "z" * 40
    for bad_hdr in (
        f"Bearer\t{active['token']}",
        f"Bearer {active['token']} extra",
        f"Bearer {PAT_PREFIX}",
        "   ",
        f"Bearer {long_pat}",
    ):
        r = await p.get(f"{API}/auth/me", headers={"Authorization": bad_hdr})
        assert r.status_code == 401 and r.json() == {"detail": "Invalid token"}, bad_hdr
        assert r.headers.get("www-authenticate") == "Bearer"

    for qs in ({"token": active["token"]}, {"access_token": active["token"]}):
        assert (await p.get(f"{API}/auth/me", params=qs)).status_code == 401
        assert (await p.get(f"{API}/workspaces", params=qs)).status_code == 401

    # Whitespace-only Authorization header does NOT fall back to session cookie; empty string does.
    assert (await c.get(f"{API}/auth/me", headers={"Authorization": "   "})).status_code == 401
    empty_hdr = await c.get(f"{API}/auth/me", headers={"Authorization": ""})
    assert empty_hdr.status_code == 200 and empty_hdr.json()["auth_method"] == "session"

    # 401 across unknown, revoked, expired, and inactive-user PATs; revoked/expired say why (the caller holds
    # the token), unknown and inactive-user stay the generic "Invalid token".
    r_unknown = await p.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {unknown_pat}"})
    r_revoked = await p.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {revoked['token']}"})
    r_expired = await p.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {expired['token']}"})

    async with get_sessionmaker()() as db:
        u = await db.get(User, user.id)
        u.is_active = False
        await db.commit()
    r_inactive = await p.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {active['token']}"})

    expected = (
        (r_unknown, "Invalid token"),
        (r_revoked, "Token revoked"),
        (r_expired, "Token expired"),
        (r_inactive, "Invalid token"),
    )
    for r, detail in expected:
        assert r.status_code == 401
        assert r.json() == {"detail": detail}
        assert r.headers.get("www-authenticate") == "Bearer"
        # The body never echoes the token or its prefix back.
        for tok in (active["token"], revoked["token"], expired["token"], unknown_pat):
            assert tok not in r.text

    # A token that is both revoked and expired reports "revoked" (the explicit action wins).
    async with get_sessionmaker()() as db:
        u = await db.get(User, user.id)
        u.is_active = True
        await db.execute(
            update(ApiKey)
            .where(ApiKey.id == uuid.UUID(revoked["id"]))
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=5))
        )
        await db.commit()
    r_both = await p.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {revoked['token']}"})
    assert r_both.status_code == 401 and r_both.json() == {"detail": "Token revoked"}


async def test_pat_use_ai_scope_gate(login, make_client):
    _, c = await login("aiscope@example.com")
    paper_id = (await c.post(f"{API}/papers/metadata-only", json={"title": "AI Scope Paper"})).json()["id"]
    rw = await _create_token(c, name="rw", scopes=["read:papers", "write:papers"])
    ai = await _create_token(c, name="ai", scopes=["use:ai"])

    p = make_client(origin=None)
    body = {"text": "Hello world", "target_lang": "ja"}

    r_denied = await p.post(
        f"{API}/papers/{paper_id}/translate",
        json=body,
        headers={"Authorization": f"Bearer {rw['token']}"},
    )
    assert r_denied.status_code == 403
    assert "use:ai" in r_denied.json()["detail"]

    # With use:ai scope, the scope gate passes and reaches the endpoint (503 llm_disabled in test config).
    r_allowed = await p.post(
        f"{API}/papers/{paper_id}/translate",
        json=body,
        headers={"Authorization": f"Bearer {ai['token']}"},
    )
    assert r_allowed.status_code == 503
    assert r_allowed.json()["detail"] == "llm_disabled"


async def test_pat_concurrent_creation_revocation_and_usage(login, make_client):
    _, c = await login("race@example.com")

    # 5 concurrent creates all succeed with distinct IDs and tokens.
    created = await asyncio.gather(
        *[c.post(f"{API}/tokens", json={"name": f"par-{i}", "scopes": ["read:papers"]}) for i in range(5)]
    )
    assert all(r.status_code == 201 for r in created)
    ids = [r.json()["id"] for r in created]
    tokens = [r.json()["token"] for r in created]
    assert len(set(ids)) == 5 and len(set(tokens)) == 5

    # 5 concurrent revocations of the same token all return 204 cleanly.
    target_id = ids[0]
    revokes = await asyncio.gather(*[c.delete(f"{API}/tokens/{target_id}") for _ in range(5)])
    assert all(r.status_code == 204 for r in revokes)

    # Concurrent revocation racing with active PAT requests never produces 500.
    race_id, race_tok = ids[1], tokens[1]
    p = make_client(origin=None)
    h = {"Authorization": f"Bearer {race_tok}"}
    results = await asyncio.gather(
        p.get(f"{API}/auth/me", headers=h),
        c.delete(f"{API}/tokens/{race_id}"),
        p.get(f"{API}/auth/me", headers=h),
        c.delete(f"{API}/tokens/{race_id}"),
        p.get(f"{API}/auth/me", headers=h),
    )
    assert results[1].status_code == 204
    assert results[3].status_code == 204
    for auth_res in (results[0], results[2], results[4]):
        assert auth_res.status_code in (200, 401)
    # After the race settles, the token is permanently rejected.
    assert (await p.get(f"{API}/auth/me", headers=h)).status_code == 401
