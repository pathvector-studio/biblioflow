"""Additional boundary tests for users, authentication, and administration.

Covers non-overlapping edges beyond test_auth_api.py, test_security.py, test_rbac.py,
test_nul_inputs.py, test_health_system_boundaries.py, test_update_check.py,
test_workspace_boundaries.py, and test_token_boundaries.py:
- Pure unit / schema / CLI edges: RegisterRequest / LoginRequest / PasswordChangeRequest
  exact length, Unicode, NUL, email normalization and extra-field stripping; UserOut
  secret-field exclusion; Argon2 rehash detection and NUL-byte password handling;
  Typer CLI create-user and reindex validation, exit codes, and secret non-leakage;
  and whitespace-only RegisterRequest.display_name rejection.
- Integration edges (DB + Valkey): create_user service normalization/truncation/CITEXT
  duplicates; /auth/register disabled-mode rate-limit preservation, exact limits, mass
  assignment prevention, per-IP rate limit and concurrent duplicate registration;
  /auth/login transparent password rehash, case-insensitive rate-limit bucketing,
  inactive/reactivation lifecycle and 422 non-consumption; exact sessions_valid_after
  second boundary; /auth/password edges, per-user rate limit, concurrent races, and a
  mid-request user delete answering 401; logout replay and hard-deleted
  user sessions; 405 methods across auth and system routes; /system/update-status admin
  promotion/deactivation/logout/delete/Bearer-precedence edges; and system-admin
  cross-user isolation across workspaces, papers, annotations, invitations, webhooks,
  saved searches, and auto-exports.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from argon2 import PasswordHasher
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from typer.testing import CliRunner

from app import __version__, cli
from app.api.v1 import auth as auth_api
from app.core.config import get_settings
from app.core.redis import get_redis
from app.core.security import (
    ALL_SCOPES,
    MAX_PASSWORD_LEN,
    MIN_PASSWORD_LEN,
    decode_access_token,
    hash_password,
    password_needs_rehash,
    verify_password,
)
from app.db.session import get_sessionmaker
from app.main import app
from app.models import User, Workspace, WorkspaceKind, WorkspaceMember, WorkspaceRole
from app.schemas.auth import LoginRequest, PasswordChangeRequest, RegisterRequest
from app.schemas.user import UserOut
from app.services import update_check
from app.services.users import create_user as create_user_service
from conftest import ORIGIN

API = "/api/v1"
PW = "correct-horse-battery"
NUL = "\x00"


async def _login_existing(make_client, email: str, password: str = PW) -> AsyncClient:
    c = make_client()
    r = await c.post(f"{API}/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return c


# ---------------------------------------------------------------- pure unit / schema / CLI boundaries (no DB)
def test_register_request_schema_valid_boundaries():
    default = RegisterRequest(email="u@example.com", password="a" * MIN_PASSWORD_LEN)
    assert default.display_name is None
    assert default.password == "a" * MIN_PASSWORD_LEN

    max_name = "あ" * 100
    max_pw = "b" * MAX_PASSWORD_LEN
    full = RegisterRequest(
        email="  Upper@Example.COM  ",
        password=max_pw,
        display_name=max_name,
        # Extra fields (including privilege escalation attempts) are ignored.
        is_admin=True,
        is_active=False,
        id=str(uuid.uuid4()),
        sessions_valid_after="2020-01-01T00:00:00Z",
    )
    assert full.display_name == max_name
    assert full.password == max_pw
    assert not hasattr(full, "is_admin")
    assert not hasattr(full, "is_active")
    assert not hasattr(full, "id")
    assert not hasattr(full, "sessions_valid_after")

    one_char = RegisterRequest(email="o@example.com", password="c" * MIN_PASSWORD_LEN, display_name="x")
    assert one_char.display_name == "x"


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "", "password": PW},
        {"email": "not-an-email", "password": PW},
        {"email": "a@b", "password": PW},
        {"email": f"a@b{NUL}.com", "password": PW},
        {"email": None, "password": PW},
        {"email": 123, "password": PW},
        {"email": "u@example.com", "password": ""},
        {"email": "u@example.com", "password": "a" * (MIN_PASSWORD_LEN - 1)},
        {"email": "u@example.com", "password": "a" * (MAX_PASSWORD_LEN + 1)},
        {"email": "u@example.com", "password": None},
        {"email": "u@example.com", "password": 123},
        {"email": "u@example.com", "password": PW, "display_name": ""},
        {"email": "u@example.com", "password": PW, "display_name": "x" * 101},
        {"email": "u@example.com", "password": PW, "display_name": "あ" * 101},
        {"email": "u@example.com", "password": PW, "display_name": NUL},
        {"email": "u@example.com", "password": PW, "display_name": f"{NUL}name"},
        {"email": "u@example.com", "password": PW, "display_name": f"name{NUL}"},
        {"email": "u@example.com", "password": PW, "display_name": f"a{NUL}b"},
        {"email": "u@example.com", "password": PW, "display_name": 123},
    ],
)
def test_register_request_schema_invalid_inputs(payload):
    with pytest.raises(ValidationError):
        RegisterRequest(**payload)


@pytest.mark.parametrize("blank_name", ["   ", "\t\n"])
def test_register_request_rejects_whitespace_only_display_name(blank_name):
    with pytest.raises(ValidationError):
        RegisterRequest(email="u@example.com", password=PW, display_name=blank_name)


def test_login_and_password_change_schema_boundaries():
    ok_min = LoginRequest(email="  Alice@Example.COM  ", password="x")
    assert ok_min.email == "Alice@example.com" and ok_min.password == "x"
    ok_max = LoginRequest(email="a@example.com", password="p" * 1024)
    assert len(ok_max.password) == 1024

    for bad_login in (
        {"email": "not-an-email", "password": "x"},
        {"email": f"a@b{NUL}.com", "password": "x"},
        {"email": "a@example.com", "password": ""},
        {"email": "a@example.com", "password": "p" * 1025},
        {"email": "a@example.com", "password": None},
    ):
        with pytest.raises(ValidationError):
            LoginRequest(**bad_login)

    pw_ok = PasswordChangeRequest(current_password="x", new_password="n" * MIN_PASSWORD_LEN)
    assert len(pw_ok.new_password) == MIN_PASSWORD_LEN
    pw_max = PasswordChangeRequest(current_password="c" * 1024, new_password="n" * MAX_PASSWORD_LEN)
    assert len(pw_max.current_password) == 1024 and len(pw_max.new_password) == MAX_PASSWORD_LEN

    for bad_pw in (
        {"current_password": "", "new_password": PW},
        {"current_password": "c" * 1025, "new_password": PW},
        {"current_password": PW, "new_password": "n" * (MIN_PASSWORD_LEN - 1)},
        {"current_password": PW, "new_password": "n" * (MAX_PASSWORD_LEN + 1)},
        {"current_password": None, "new_password": PW},
        {"current_password": PW, "new_password": None},
    ):
        with pytest.raises(ValidationError):
            PasswordChangeRequest(**bad_pw)


def test_user_out_schema_excludes_sensitive_fields():
    now = datetime.now(UTC)
    fake_user = SimpleNamespace(
        id=uuid.uuid4(),
        email="out@example.com",
        display_name="Out",
        is_active=True,
        is_admin=False,
        created_at=now,
        password_hash="$argon2id$dummy",
        sessions_valid_after=now,
    )
    dumped = UserOut.model_validate(fake_user).model_dump()
    assert set(dumped.keys()) == {"id", "email", "display_name", "is_active", "is_admin", "created_at"}
    assert "password_hash" not in dumped
    assert "sessions_valid_after" not in dumped


def test_password_rehash_detection_and_nul_byte_handling():
    current_hash = hash_password(PW)
    assert not password_needs_rehash(current_hash)

    weak_hasher = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1)
    weak_hash = weak_hasher.hash(PW)
    assert verify_password(PW, weak_hash) is True
    assert password_needs_rehash(weak_hash) is True

    # Argon2id hashes full UTF-8 bytes without C-string NUL truncation.
    pw_with_nul = f"prefix{NUL}suffix1234"
    nul_hash = hash_password(pw_with_nul)
    assert verify_password(pw_with_nul, nul_hash) is True
    assert verify_password("prefix", nul_hash) is False


def test_cli_create_user_validation_error_paths_and_output(monkeypatch):
    runner = CliRunner()
    calls: list[tuple] = []

    async def fake_create(email: str, password: str, display_name: str | None, admin: bool) -> None:
        calls.append((email, password, display_name, admin))
        print(f"Created user {email} (00000000-0000-0000-0000-000000000000){' [admin]' if admin else ''}")

    monkeypatch.setattr(cli, "_create", fake_create)

    # Invalid emails fail with exit code 2 before calling _create.
    for bad_email in ("not-an-email", "", f"u@exa{NUL}mple.com", "@example.com"):
        res = runner.invoke(cli.cli, ["create-user", "--email", bad_email, "--password", PW])
        assert res.exit_code == 2, (bad_email, res.output)
        assert "Invalid email:" in res.output
    assert calls == []

    # Normal user and admin user; password must never appear in CLI output.
    secret_pw = "cli-pw-" + "p" * 18
    res_user = runner.invoke(
        cli.cli,
        ["create-user", "--email", "Mixed@Example.COM", "--password", secret_pw, "--display-name", "Ada"],
    )
    assert res_user.exit_code == 0, res_user.output
    assert "[admin]" not in res_user.output
    assert secret_pw not in res_user.output
    assert calls[-1] == ("mixed@example.com", secret_pw, "Ada", False)

    # Password supplied via BF_PASSWORD envvar with --admin flag.
    env_pw = "env-pw-" + "q" * 18
    res_admin = runner.invoke(
        cli.cli,
        ["create-user", "--email", "Root@Example.COM", "--admin"],
        env={"BF_PASSWORD": env_pw},
    )
    assert res_admin.exit_code == 0, res_admin.output
    assert "[admin]" in res_admin.output
    assert env_pw not in res_admin.output
    assert calls[-1] == ("root@example.com", env_pw, None, True)

    # Interactive prompt states the length rule before the password is typed (first-run friction).
    prompt_pw = "prompt-pw-" + "r" * 12
    res_prompt = runner.invoke(
        cli.cli, ["create-user", "--email", "prompt@example.com"], input=f"{prompt_pw}\n{prompt_pw}\n"
    )
    assert res_prompt.exit_code == 0, res_prompt.output
    assert "Password (12-128 characters):" in res_prompt.output
    assert prompt_pw not in res_prompt.output
    assert calls[-1] == ("prompt@example.com", prompt_pw, None, False)

    # ValueError (e.g. policy violation) -> exit code 2.
    async def raise_val(*a):
        raise ValueError("password must be 12-128 characters")

    monkeypatch.setattr(cli, "_create", raise_val)
    res_val = runner.invoke(cli.cli, ["create-user", "--email", "short@example.com", "--password", "short"])
    assert res_val.exit_code == 2
    assert "Error: password must be 12-128 characters" in res_val.output

    # IntegrityError (duplicate email) -> exit code 1.
    async def raise_dup(*a):
        raise IntegrityError("INSERT", {}, Exception("duplicate"))

    monkeypatch.setattr(cli, "_create", raise_dup)
    res_dup = runner.invoke(cli.cli, ["create-user", "--email", "dup@example.com", "--password", PW])
    assert res_dup.exit_code == 1
    assert "Error: a user with this email already exists" in res_dup.output


def test_cli_reindex_argument_and_error_exit_codes(monkeypatch):
    runner = CliRunner()

    # Malformed UUID is rejected by Typer with exit code 2.
    assert runner.invoke(cli.cli, ["reindex", "--paper", "not-a-uuid"]).exit_code == 2

    async def zero(*a, **kw):
        return 0

    monkeypatch.setattr(cli, "_reindex", zero)
    pid = str(uuid.uuid4())
    r_one = runner.invoke(cli.cli, ["reindex", "--paper", pid])
    assert r_one.exit_code == 1 and "no such paper with a PDF" in r_one.output

    r_emb = runner.invoke(cli.cli, ["reindex", "--paper", pid, "--embeddings-only"])
    assert r_emb.exit_code == 1 and "and chunks to embed" in r_emb.output

    # --all with 0 matching papers succeeds cleanly (exit 0).
    r_all = runner.invoke(cli.cli, ["reindex", "--all"])
    assert r_all.exit_code == 0 and "Queued 0 paper(s)" in r_all.output

    async def raise_val(*a, **kw):
        raise ValueError("EMBEDDING_PROVIDER is 'none': there is nothing to embed")

    monkeypatch.setattr(cli, "_reindex", raise_val)
    r_val = runner.invoke(cli.cli, ["reindex", "--all", "--embeddings-only"])
    assert r_val.exit_code == 1 and "EMBEDDING_PROVIDER is 'none'" in r_val.output


# ---------------------------------------------------------------- integration boundaries (DB + Redis)
async def test_create_user_service_normalization_truncation_and_duplicate(clean):
    async with get_sessionmaker()() as db:
        u1 = await create_user_service(db, email="  Alice.Dev@Example.COM  ", password=PW, display_name=None)
        u2 = await create_user_service(db, email="emptyname@example.com", password=PW, display_name="")
        u3 = await create_user_service(db, email="long@example.com", password=PW, display_name="あ" * 120, is_admin=True)
        await db.commit()

    assert u1.email == "alice.dev@example.com"
    assert u1.display_name == "alice.dev"
    assert u1.is_active is True and u1.is_admin is False and u1.sessions_valid_after is None
    assert u2.display_name == "emptyname"
    assert u3.display_name == "あ" * 100 and u3.is_admin is True

    # Each user got exactly one personal workspace with owner membership.
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(Workspace, WorkspaceMember)
                .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
                .where(Workspace.owner_id == u1.id)
            )
        ).all()
        assert len(rows) == 1
        assert rows[0][0].kind == WorkspaceKind.personal and rows[0][1].role == WorkspaceRole.owner

        # Case-insensitive duplicate fails with IntegrityError; rollback preserves existing user.
        with pytest.raises(IntegrityError):
            await create_user_service(db, email="ALICE.DEV@example.com", password=PW)
        await db.rollback()
        still_there = (await db.execute(select(User).where(User.email == "alice.dev@example.com"))).scalar_one()
        assert still_there.id == u1.id


async def test_register_boundaries_rate_limit_mass_assignment_and_concurrency(client, make_client, monkeypatch):
    # Disabled registration returns 403 and does not consume register_ip rate-limit budget.
    for i in range(12):
        r = await client.post(f"{API}/auth/register", json={"email": f"dis{i}@example.com", "password": PW})
        assert r.status_code == 403

    monkeypatch.setattr(get_settings(), "allow_registration", True)

    # Invalid payloads (422) do not consume rate limit and leave no users/workspaces.
    for bad in (
        {"email": "bad-email", "password": PW},
        {"email": "short@example.com", "password": "a" * (MIN_PASSWORD_LEN - 1)},
        {"email": "long@example.com", "password": "a" * (MAX_PASSWORD_LEN + 1)},
        {"email": "empty@example.com", "password": PW, "display_name": ""},
        {"email": "over@example.com", "password": PW, "display_name": "x" * 101},
    ):
        assert (await client.post(f"{API}/auth/register", json=bad)).status_code == 422
    async with get_sessionmaker()() as db:
        assert (await db.execute(select(User))).scalars().all() == []

    # Valid boundary registrations + mass-assignment immunity (is_admin/is_active ignored).
    r_esc = await client.post(
        f"{API}/auth/register",
        json={
            "email": "esc@example.com",
            "password": "a" * MIN_PASSWORD_LEN,
            "is_admin": True,
            "is_active": False,
        },
    )
    assert r_esc.status_code == 201, r_esc.text
    body = r_esc.json()
    assert set(body.keys()) == {"id", "email", "display_name", "is_active", "is_admin", "created_at"}
    assert body["display_name"] == "esc"
    assert body["is_admin"] is False and body["is_active"] is True

    r_max = await client.post(
        f"{API}/auth/register",
        json={"email": "max@example.com", "password": "b" * MAX_PASSWORD_LEN, "display_name": "あ" * 100},
    )
    assert r_max.status_code == 201 and r_max.json()["display_name"] == "あ" * 100

    # Concurrent duplicate registrations on a distinct IP: exactly 1 succeeds (201), rest 409 (never 500).
    async def _reg_from(ip: str, email: str):
        transport = ASGITransport(app=app, client=(ip, 5000))
        async with AsyncClient(transport=transport, base_url="https://testserver", headers={"Origin": ORIGIN}) as c:
            return await c.post(f"{API}/auth/register", json={"email": email, "password": PW})

    race = await asyncio.gather(*[_reg_from("198.51.100.20", "race-reg@example.com") for _ in range(5)])
    statuses = sorted(r.status_code for r in race)
    assert statuses == [201, 409, 409, 409, 409]
    async with get_sessionmaker()() as db:
        found = (await db.execute(select(User).where(User.email == "race-reg@example.com"))).scalars().all()
        assert len(found) == 1

    # Per-IP register rate limit is 10 per window: 2 already used on default test client IP, 8 more allowed, 11th -> 429.
    for i in range(8):
        r = await client.post(f"{API}/auth/register", json={"email": f"lim{i}@example.com", "password": PW})
        assert r.status_code == 201, (i, r.status_code)
    limited = await client.post(f"{API}/auth/register", json={"email": "lim-over@example.com", "password": PW})
    assert limited.status_code == 429 and int(limited.headers["retry-after"]) >= 1

    # Different IP is unaffected.
    other_ip = await _reg_from("198.51.100.21", "other-ip@example.com")
    assert other_ip.status_code == 201


async def test_login_rehash_case_insensitive_bucket_and_reactivation(client, create_user, make_client):
    # Transparent rehash on successful login when stored hash uses older Argon2 parameters.
    user = await create_user("rehash@example.com", password=PW)
    weak_hash = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash(PW)
    async with get_sessionmaker()() as db:
        await db.execute(update(User).where(User.id == user.id).values(password_hash=weak_hash))
        await db.commit()

    # Wrong password does not rehash.
    assert (await client.post(f"{API}/auth/login", json={"email": "rehash@example.com", "password": "wrong-password-1"})).status_code == 401
    async with get_sessionmaker()() as db:
        still_weak = (await db.execute(select(User.password_hash).where(User.id == user.id))).scalar_one()
    assert still_weak == weak_hash

    # Correct password succeeds and upgrades the stored hash.
    r_ok = await client.post(f"{API}/auth/login", json={"email": "rehash@example.com", "password": PW})
    assert r_ok.status_code == 200
    assert set(r_ok.json().keys()) == {"id", "email", "display_name", "is_active", "is_admin", "created_at"}
    async with get_sessionmaker()() as db:
        upgraded = (await db.execute(select(User.password_hash).where(User.id == user.id))).scalar_one()
    assert upgraded != weak_hash and not password_needs_rehash(upgraded)

    # Inactive user login is indistinguishable from bad-password / unknown-user 401; reactivation restores login.
    async with get_sessionmaker()() as db:
        await db.execute(update(User).where(User.id == user.id).values(is_active=False))
        await db.commit()
    r_inactive = await make_client().post(f"{API}/auth/login", json={"email": "rehash@example.com", "password": PW})
    r_unknown = await make_client().post(f"{API}/auth/login", json={"email": "ghost-user@example.com", "password": PW})
    assert r_inactive.status_code == r_unknown.status_code == 401
    assert r_inactive.json() == r_unknown.json()
    assert "set-cookie" not in r_inactive.headers

    async with get_sessionmaker()() as db:
        await db.execute(update(User).where(User.id == user.id).values(is_active=True))
        await db.commit()
    r_reactivated = await make_client().post(f"{API}/auth/login", json={"email": "rehash@example.com", "password": PW})
    assert r_reactivated.status_code == 200

    # Validation errors (422) do not consume login rate-limit buckets.
    await create_user("bucket@example.com", password=PW)
    for bad in (
        {"email": "bucket@example.com", "password": ""},
        {"email": "bucket@example.com", "password": "p" * 1025},
        {"email": "not-an-email", "password": PW},
    ):
        assert (await client.post(f"{API}/auth/login", json=bad)).status_code == 422
    assert (
        await client.post(f"{API}/auth/login", content=b"{bad-json", headers={"Content-Type": "application/json"})
    ).status_code == 422

    # Mixed-case variants share the same normalized login_ip_email bucket (10 attempts, 11th -> 429).
    variants = ("Bucket@Example.com", "bucket@example.com", "BUCKET@EXAMPLE.COM")
    for i in range(10):
        r = await client.post(f"{API}/auth/login", json={"email": variants[i % len(variants)], "password": "wrong-password-1"})
        assert r.status_code == 401
    limited = await client.post(f"{API}/auth/login", json={"email": "bucket@example.com", "password": PW})
    assert limited.status_code == 429 and int(limited.headers["retry-after"]) >= 1


async def test_sessions_valid_after_exact_second_boundary_and_password_change_edges(login, make_client):
    user, c1 = await login("sva@example.com", PW)
    tok = c1.cookies.get("bf_session")
    assert tok
    iat = decode_access_token(tok).iat

    # Exact equality (iat == floor(sessions_valid_after)) stays valid (same-second cookie re-issue).
    async with get_sessionmaker()() as db:
        await db.execute(
            update(User).where(User.id == user.id).values(sessions_valid_after=datetime.fromtimestamp(iat, tz=UTC))
        )
        await db.commit()
    assert (await c1.get(f"{API}/auth/me")).status_code == 200

    # One second later (iat < floor(sessions_valid_after)) revokes the session.
    async with get_sessionmaker()() as db:
        await db.execute(
            update(User).where(User.id == user.id).values(sessions_valid_after=datetime.fromtimestamp(iat + 1, tz=UTC))
        )
        await db.commit()
    revoked = await c1.get(f"{API}/auth/me")
    assert revoked.status_code == 401 and revoked.json()["detail"] == "Session revoked"

    # Unauthenticated password change gets 401 with WWW-Authenticate.
    anon = make_client()
    r_anon = await anon.post(f"{API}/auth/password", json={"current_password": PW, "new_password": "new-password-123"})
    assert r_anon.status_code == 401 and r_anon.headers.get("www-authenticate") == "Bearer"

    # Fresh logins for password-change edge cases.
    u_a, ca1 = await login("pw-a@example.com", PW)
    ca2 = await _login_existing(make_client, "pw-a@example.com", PW)
    _, cb = await login("pw-b@example.com", PW)

    # 422 errors do not consume the per-user password_change rate limit.
    for bad in (
        {"current_password": "", "new_password": "new-password-123"},
        {"current_password": "c" * 1025, "new_password": "new-password-123"},
        {"current_password": PW, "new_password": "short"},
        {"current_password": PW, "new_password": "n" * (MAX_PASSWORD_LEN + 1)},
    ):
        assert (await ca1.post(f"{API}/auth/password", json=bad)).status_code == 422

    # Wrong current password (400) leaves hash, sessions_valid_after, and sibling session intact.
    async with get_sessionmaker()() as db:
        before_hash = (await db.execute(select(User.password_hash).where(User.id == u_a.id))).scalar_one()
    assert (await ca1.post(f"{API}/auth/password", json={"current_password": "wrong-password-1", "new_password": "new-password-123"})).status_code == 400
    async with get_sessionmaker()() as db:
        row = (await db.execute(select(User.password_hash, User.sessions_valid_after).where(User.id == u_a.id))).one()
    assert row[0] == before_hash and row[1] is None
    assert (await ca1.get(f"{API}/auth/me")).status_code == 200
    assert (await ca2.get(f"{API}/auth/me")).status_code == 200

    # Changing to the exact same password succeeds (204), revokes old cookie, and re-issues a working cookie.
    old_cookie = ca1.cookies.get("bf_session")
    assert (await ca1.post(f"{API}/auth/password", json={"current_password": PW, "new_password": PW})).status_code == 204
    assert (await ca1.get(f"{API}/auth/me")).status_code == 200
    replay = make_client()
    replay.cookies.set("bf_session", old_cookie)
    assert (await replay.get(f"{API}/auth/me")).status_code == 401

    # Exact MIN (12) and MAX (128) password lengths work and allow login.
    min_pw = "m" * MIN_PASSWORD_LEN
    max_pw = "M" * MAX_PASSWORD_LEN
    assert (await ca1.post(f"{API}/auth/password", json={"current_password": PW, "new_password": min_pw})).status_code == 204
    assert (await ca1.post(f"{API}/auth/password", json={"current_password": min_pw, "new_password": max_pw})).status_code == 204
    assert (await make_client().post(f"{API}/auth/login", json={"email": "pw-a@example.com", "password": max_pw})).status_code == 200

    # Exhaust remaining 1 attempt of user A's 5-request bucket (1 wrong + 3 changes = 4 used so far).
    assert (await ca1.post(f"{API}/auth/password", json={"current_password": "wrong-password-2", "new_password": PW})).status_code == 400
    assert (await ca1.post(f"{API}/auth/password", json={"current_password": max_pw, "new_password": PW})).status_code == 429

    # User B has an independent bucket and is unaffected.
    assert (await cb.post(f"{API}/auth/password", json={"current_password": PW, "new_password": "user-b-new-password"})).status_code == 204


async def test_logout_replay_hard_deleted_user_and_concurrent_password_change(login, make_client):
    user, c = await login("del-sess@example.com", PW)
    tok = c.cookies.get("bf_session")
    assert tok

    # Logout, then replay the revoked cookie against /auth/logout and protected routes.
    assert (await c.post(f"{API}/auth/logout")).status_code == 204
    replayed = make_client()
    replayed.cookies.set("bf_session", tok)
    assert (await replayed.post(f"{API}/auth/logout")).status_code == 401
    assert (await replayed.get(f"{API}/workspaces")).status_code == 401
    assert (await replayed.get(f"{API}/tokens")).status_code == 401
    assert (await replayed.get(f"{API}/papers/light")).status_code == 401

    # Hard-deleting a user immediately invalidates active sessions cleanly with 401 (never 500).
    fresh = await _login_existing(make_client, "del-sess@example.com", PW)
    assert (await fresh.get(f"{API}/auth/me")).status_code == 200
    async with get_sessionmaker()() as db:
        await db.execute(delete(User).where(User.id == user.id))
        await db.commit()
    r_me = await fresh.get(f"{API}/auth/me")
    assert r_me.status_code == 401 and r_me.json()["detail"] == "Invalid session"
    assert (await fresh.post(f"{API}/auth/logout")).status_code == 401
    assert (await fresh.get(f"{API}/workspaces")).status_code == 401

    # Concurrent password changes from two sessions of the same user never raise 500.
    _, c1 = await login("pw-race@example.com", PW)
    c2 = await _login_existing(make_client, "pw-race@example.com", PW)
    r1, r2 = await asyncio.gather(
        c1.post(f"{API}/auth/password", json={"current_password": PW, "new_password": "race-new-password-1"}),
        c2.post(f"{API}/auth/password", json={"current_password": PW, "new_password": "race-new-password-2"}),
    )
    assert {r1.status_code, r2.status_code} <= {204, 400, 401}
    assert 204 in (r1.status_code, r2.status_code)


async def test_password_change_while_user_deleted_concurrently_returns_401(login, monkeypatch):
    user, c = await login("pw-del-race@example.com", PW)
    session_cookie = c.cookies.get("bf_session")
    assert session_cookie

    orig_rl = auth_api.enforce_rate_limit

    async def delete_user_during_change(redis, bucket, key, limit, window=60):
        await orig_rl(redis, bucket, key, limit, window=window)
        if bucket == "password_change":
            async with get_sessionmaker()() as other_db:
                await other_db.execute(delete(User).where(User.id == user.id))
                await other_db.commit()

    monkeypatch.setattr(auth_api, "enforce_rate_limit", delete_user_during_change)
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="https://testserver",
        headers={"Origin": ORIGIN},
        cookies={"bf_session": session_cookie},
    ) as raw:
        r = await raw.post(f"{API}/auth/password", json={"current_password": PW, "new_password": "after-delete-pw"})
    assert r.status_code == 401


async def test_auth_and_system_unsupported_methods_405(login):
    _, c = await login("methods-auth@example.com", PW)
    cases = [
        (f"{API}/auth/login", ("GET", "PUT", "PATCH", "DELETE")),
        (f"{API}/auth/logout", ("GET", "PUT", "PATCH", "DELETE")),
        (f"{API}/auth/password", ("GET", "PUT", "PATCH", "DELETE")),
        (f"{API}/auth/me", ("POST", "PUT", "PATCH", "DELETE")),
        (f"{API}/auth/register", ("GET", "PUT", "PATCH", "DELETE")),
        (f"{API}/system/update-status", ("POST", "PUT", "PATCH", "DELETE")),
    ]
    for path, methods in cases:
        for method in methods:
            r = await c.request(method, path)
            assert r.status_code == 405, (method, path, r.status_code)
    # FastAPI 0.170+ answers HEAD for every GET route; it must go through the same
    # authorization as GET (a non-admin gets 403, not the admin-only body).
    get = await c.get(f"{API}/system/update-status")
    head = await c.head(f"{API}/system/update-status")
    assert get.status_code == head.status_code == 403
    assert head.content == b""


async def test_system_update_status_admin_lifecycle_and_bearer_precedence(login, make_client, pat_client, monkeypatch):
    monkeypatch.setattr(get_settings(), "update_check", True)
    await get_redis().set(
        update_check.REDIS_KEY,
        '{"version":"99.0.0","url":"https://github.com/storydrift/biblioflow/releases/tag/v99.0.0",'
        '"published_at":"2026-11-20T00:00:00Z","security":true,"checked_at":"2026-12-17T04:23:00+00:00"}',
    )

    user, c = await login("promo@example.com", PW)
    url = f"{API}/system/update-status"

    # Non-admin gets 403 without leaking version info.
    r_denied = await c.get(url)
    assert r_denied.status_code == 403 and __version__ not in r_denied.text and "99.0.0" not in r_denied.text

    # Promoting to admin takes effect immediately on the existing session.
    async with get_sessionmaker()() as db:
        await db.execute(update(User).where(User.id == user.id).values(is_admin=True))
        await db.commit()
    r_ok = await c.get(url)
    assert r_ok.status_code == 200 and r_ok.json()["latest"] == "99.0.0"

    # Valid admin session cookie + all-scope PAT header: Bearer takes precedence -> 403, no version leak.
    full_pat = await pat_client(c, ALL_SCOPES)
    r_both = await c.get(url, headers={"Authorization": full_pat.headers["Authorization"]})
    assert r_both.status_code == 403
    assert r_both.json()["detail"] == "Session authentication required"
    assert __version__ not in r_both.text and "99.0.0" not in r_both.text

    # Deactivating the admin immediately revokes access with 401 (no version leak); reactivation restores 200.
    async with get_sessionmaker()() as db:
        await db.execute(update(User).where(User.id == user.id).values(is_active=False))
        await db.commit()
    r_inactive = await c.get(url)
    assert r_inactive.status_code == 401 and __version__ not in r_inactive.text and "99.0.0" not in r_inactive.text

    async with get_sessionmaker()() as db:
        await db.execute(update(User).where(User.id == user.id).values(is_active=True))
        await db.commit()
    assert (await c.get(url)).status_code == 200

    # Logged-out admin cookie returns 401 without version leak.
    logged_out_tok = c.cookies.get("bf_session")
    assert (await c.post(f"{API}/auth/logout")).status_code == 204
    replay = make_client()
    replay.cookies.set("bf_session", logged_out_tok)
    r_out = await replay.get(url)
    assert r_out.status_code == 401 and __version__ not in r_out.text and "99.0.0" not in r_out.text

    # Hard-deleted admin returns 401 without version leak.
    c_del = await _login_existing(make_client, "promo@example.com", PW)
    assert (await c_del.get(url)).status_code == 200
    async with get_sessionmaker()() as db:
        await db.execute(delete(User).where(User.id == user.id))
        await db.commit()
    r_del = await c_del.get(url)
    assert r_del.status_code == 401 and __version__ not in r_del.text and "99.0.0" not in r_del.text


async def test_system_admin_has_no_implicit_cross_user_access(login, create_user, make_client, pat_client, resolver):
    _, alice = await login("iso-alice@example.com", PW)
    _, bob = await login("iso-bob@example.com", PW)

    alice_personal_ws = next(w["id"] for w in (await alice.get(f"{API}/workspaces")).json() if w["kind"] == "personal")
    alice_shared_ws = (await alice.post(f"{API}/workspaces", json={"name": "Alice Lab"})).json()["id"]
    paper_id = (
        await alice.post(f"{API}/papers/metadata-only", json={"title": "Alice Secret", "workspace_id": alice_shared_ws})
    ).json()["id"]
    ann_id = (
        await alice.post(
            f"{API}/papers/{paper_id}/annotations",
            json={"kind": "highlight", "page_number": 1, "position": {"p": 1}, "comment": "private"},
        )
    ).json()["id"]
    assert (
        await alice.post(f"{API}/workspaces/{alice_shared_ws}/members", json={"email": "iso-bob@example.com", "role": "viewer"})
    ).status_code == 202
    bob_inv_id = (await bob.get(f"{API}/invitations")).json()[0]["id"]

    await create_user("iso-sysadmin@example.com", password=PW, admin=True)
    admin_session = await _login_existing(make_client, "iso-sysadmin@example.com", PW)
    admin_pat = await pat_client(admin_session, ALL_SCOPES)

    me = (await admin_session.get(f"{API}/auth/me")).json()
    assert me["user"]["is_admin"] is True

    # Neither admin session nor all-scope admin PAT sees or mutates another user's resources.
    for client_ in (admin_session, admin_pat):
        my_ws = (await client_.get(f"{API}/workspaces")).json()
        assert len(my_ws) == 1 and my_ws[0]["kind"] == "personal"
        assert my_ws[0]["id"] not in (alice_personal_ws, alice_shared_ws)
        assert (await client_.get(f"{API}/papers/light")).json() == []

        for wid in (alice_personal_ws, alice_shared_ws):
            assert (await client_.get(f"{API}/workspaces/{wid}")).status_code == 404
            assert (await client_.get(f"{API}/workspaces/{wid}/saved-searches")).status_code == 404
            assert (await client_.get(f"{API}/workspaces/{wid}/auto-exports")).status_code == 404

        assert (await client_.get(f"{API}/papers/{paper_id}")).status_code == 404
        assert (await client_.patch(f"{API}/papers/{paper_id}", json={"title": "Hijacked"})).status_code == 404
        assert (await client_.delete(f"{API}/papers/{paper_id}")).status_code == 404
        assert (await client_.get(f"{API}/papers/{paper_id}/annotations")).status_code == 404
        assert (await client_.patch(f"{API}/annotations/{ann_id}", json={"comment": "Hijacked"})).status_code == 404
        assert (await client_.delete(f"{API}/annotations/{ann_id}")).status_code == 404

    # Session-only workspace admin / invitation routes also deny system-admin cross-user access with 404.
    assert (await admin_session.get(f"{API}/workspaces/{alice_shared_ws}/invitations")).status_code == 404
    assert (await admin_session.delete(f"{API}/workspaces/{alice_shared_ws}/invitations/{bob_inv_id}")).status_code == 404
    assert (
        await admin_session.post(f"{API}/workspaces/{alice_shared_ws}/members", json={"email": "iso-sysadmin@example.com", "role": "owner"})
    ).status_code == 404
    assert (await admin_session.get(f"{API}/workspaces/{alice_shared_ws}/webhooks")).status_code == 404
    assert (await admin_session.get(f"{API}/invitations")).json() == []
    assert (await admin_session.post(f"{API}/invitations/{bob_inv_id}/accept")).status_code == 404
    assert (await admin_session.post(f"{API}/invitations/{bob_inv_id}/decline")).status_code == 404
