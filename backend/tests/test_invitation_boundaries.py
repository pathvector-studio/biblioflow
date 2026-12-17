"""Boundary tests for workspace invitations:
TTL / mixed expiry / list ordering, resend & revoke lifecycles, concurrent
accept/decline idempotency, different-email & case-insensitivity isolation,
cross-workspace isolation, viewer/editor/CSRF/inactive-user gates, invalid/NUL
inputs, per-inviter rate limits across workspaces, and anti-enumeration
response consistency."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import update

from app.api.v1.workspaces import INVITATION_TTL, INVITATIONS_PER_HOUR
from app.db.session import get_sessionmaker
from app.models import User, WorkspaceInvitation, WorkspaceRole
from app.schemas.workspace import MemberAdd
from tests.helpers import join_workspace

API = "/api/v1"
NUL = "\x00"


async def _personal_ws(c) -> str:
    return next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


async def _shared(owner, name: str = "Lab") -> dict:
    r = await owner.post(f"{API}/workspaces", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()


async def _invite(owner, ws_id: str, email: str, role: str = "viewer"):
    return await owner.post(f"{API}/workspaces/{ws_id}/members", json={"email": email, "role": role})


async def _my_invites(c) -> list[dict]:
    r = await c.get(f"{API}/invitations")
    assert r.status_code == 200, r.text
    return r.json()


async def _ws_invites(owner, ws_id: str) -> list[dict]:
    r = await owner.get(f"{API}/workspaces/{ws_id}/invitations")
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- pure schema unit boundaries (no DB)
@pytest.mark.parametrize(
    "bad_email",
    [
        "",
        "   ",
        "a b@example.com",
        "not-an-email",
        "@example.com",
        "user@",
        f"a{NUL}@example.com",
        f"a@ex{NUL}ample.com",
        "a\nb@example.com",
        "a\tb@example.com",
        "a" * 300 + "@example.com",
    ],
)
def test_member_add_rejects_control_long_and_nul_emails(bad_email: str):
    with pytest.raises(ValidationError):
        MemberAdd(email=bad_email)


def test_member_add_trims_surrounding_whitespace():
    assert MemberAdd(email="  user@example.com  ").email == "user@example.com"


@pytest.mark.parametrize("bad_role", [f"viewer{NUL}", f"{NUL}editor", 123, None, ["viewer"]])
def test_member_add_rejects_nul_and_non_string_roles(bad_role: object):
    with pytest.raises(ValidationError):
        MemberAdd(email="user@example.com", role=bad_role)  # type: ignore[arg-type]


# ---------------------------------------------------------------- expiration, TTL & ordering boundaries
async def test_invitation_ttl_mixed_expiry_filtering_and_listing_order(login):
    _, owner_a = await login("ttl-a@example.com")
    _, owner_b = await login("ttl-b@example.com")
    _, invitee = await login("ttl-i@example.com")

    ws1 = (await _shared(owner_a, "Lab Alpha"))["id"]
    ws2 = (await _shared(owner_a, "Lab Beta"))["id"]
    ws3 = (await _shared(owner_a, "Lab Gamma"))["id"]
    await join_workspace(owner_a, owner_b, ws1, "ttl-b@example.com", "owner")

    # Newly created invitation expires ~INVITATION_TTL (14 days) after created_at
    assert (await _invite(owner_a, ws1, "ttl-i@example.com", "viewer")).status_code == 202
    [created] = await _ws_invites(owner_a, ws1)
    created_at = datetime.fromisoformat(created["created_at"])
    expires_at = datetime.fromisoformat(created["expires_at"])
    assert abs((expires_at - created_at) - INVITATION_TTL) < timedelta(seconds=5)

    # Mix expired + older valid + newer valid invitations in ws1 -> owner sees only valid, created_at ASC
    assert (await _invite(owner_a, ws1, "expired@example.com", "viewer")).status_code == 202
    assert (await _invite(owner_a, ws1, "newer@example.com", "editor")).status_code == 202
    by_email = {i["email"]: uuid.UUID(i["id"]) for i in await _ws_invites(owner_a, ws1)}
    now = datetime.now(UTC)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(WorkspaceInvitation)
            .where(WorkspaceInvitation.id == by_email["expired@example.com"])
            .values(created_at=now - timedelta(hours=3), expires_at=now - timedelta(seconds=1))
        )
        await db.execute(
            update(WorkspaceInvitation)
            .where(WorkspaceInvitation.id == by_email["ttl-i@example.com"])
            .values(created_at=now - timedelta(hours=2), expires_at=now + timedelta(days=10))
        )
        await db.execute(
            update(WorkspaceInvitation)
            .where(WorkspaceInvitation.id == by_email["newer@example.com"])
            .values(created_at=now - timedelta(hours=1), expires_at=now + timedelta(days=10))
        )
        await db.commit()

    ws1_pending = await _ws_invites(owner_a, ws1)
    assert [i["email"] for i in ws1_pending] == ["ttl-i@example.com", "newer@example.com"]

    # Invitee across 3 workspaces (1 expired, 2 valid) -> GET /invitations hides expired, ordered created_at DESC
    assert (await _invite(owner_a, ws2, "ttl-i@example.com", "editor")).status_code == 202
    assert (await _invite(owner_a, ws3, "ttl-i@example.com", "viewer")).status_code == 202
    [inv2] = await _ws_invites(owner_a, ws2)
    [inv3] = await _ws_invites(owner_a, ws3)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(WorkspaceInvitation)
            .where(WorkspaceInvitation.id == uuid.UUID(inv2["id"]))
            .values(created_at=now - timedelta(minutes=30), expires_at=now + timedelta(days=10))
        )
        await db.execute(
            update(WorkspaceInvitation)
            .where(WorkspaceInvitation.id == uuid.UUID(inv3["id"]))
            .values(created_at=now - timedelta(minutes=10), expires_at=now - timedelta(seconds=1))
        )
        await db.commit()

    my_pending = await _my_invites(invitee)
    assert [i["workspace_name"] for i in my_pending] == ["Lab Beta", "Lab Alpha"]

    # Re-inviting an un-deleted expired row by a second owner refreshes expires_at, role, and invited_by in place
    assert (await _invite(owner_b, ws1, "expired@example.com", "editor")).status_code == 202
    refreshed = next(i for i in await _ws_invites(owner_a, ws1) if i["email"] == "expired@example.com")
    assert uuid.UUID(refreshed["id"]) == by_email["expired@example.com"]
    assert refreshed["role"] == "editor"
    assert datetime.fromisoformat(refreshed["expires_at"]) > now + INVITATION_TTL - timedelta(minutes=1)


# ---------------------------------------------------------------- resend & revoke lifecycle boundaries
async def test_reinvite_downgrades_role_updates_inviter_and_preserves_single_row(login):
    _, owner_a = await login("res-a@example.com")
    u_b, owner_b = await login("res-b@example.com")
    _, invitee = await login("res-i@example.com")
    ws = (await _shared(owner_a, "Resend Lab"))["id"]
    await join_workspace(owner_a, owner_b, ws, "res-b@example.com", "owner")

    assert (await _invite(owner_a, ws, "res-i@example.com", "owner")).status_code == 202
    [first] = await _ws_invites(owner_a, ws)
    old_expiry = datetime.fromisoformat(first["expires_at"])

    # Push old expiry slightly back so refresh is strictly observable
    async with get_sessionmaker()() as db:
        await db.execute(
            update(WorkspaceInvitation)
            .where(WorkspaceInvitation.id == uuid.UUID(first["id"]))
            .values(expires_at=old_expiry - timedelta(days=2))
        )
        await db.commit()

    # Co-owner re-invites with downgraded role -> same row ID, updated role, updated inviter, refreshed expiry
    assert (await _invite(owner_b, ws, "res-i@example.com", "viewer")).status_code == 202
    [updated] = await _ws_invites(owner_a, ws)
    assert updated["id"] == first["id"]
    assert updated["role"] == "viewer"
    assert datetime.fromisoformat(updated["expires_at"]) > old_expiry - timedelta(days=1)

    [mine] = await _my_invites(invitee)
    assert mine["id"] == first["id"]
    assert mine["role"] == "viewer"
    assert mine["invited_by_name"] == u_b.display_name

    r = await invitee.post(f"{API}/invitations/{mine['id']}/accept")
    assert r.status_code == 200 and r.json()["role"] == "viewer"


async def test_reinvite_after_decline_and_after_revoke_issues_fresh_id(login):
    _, owner = await login("rr-o@example.com")
    _, u1 = await login("rr-1@example.com")
    _, u2 = await login("rr-2@example.com")
    ws = (await _shared(owner, "Fresh ID Lab"))["id"]

    # After decline: re-invite issues a new ID; old ID stays 404
    assert (await _invite(owner, ws, "rr-1@example.com", "viewer")).status_code == 202
    inv1 = (await _my_invites(u1))[0]["id"]
    assert (await u1.post(f"{API}/invitations/{inv1}/decline")).status_code == 204
    assert (await _invite(owner, ws, "rr-1@example.com", "editor")).status_code == 202
    inv1_new = (await _my_invites(u1))[0]["id"]
    assert inv1_new != inv1
    assert (await u1.post(f"{API}/invitations/{inv1}/accept")).status_code == 404
    r1 = await u1.post(f"{API}/invitations/{inv1_new}/accept")
    assert r1.status_code == 200 and r1.json()["role"] == "editor"

    # After revoke: re-invite issues a new ID; old ID stays 404
    assert (await _invite(owner, ws, "rr-2@example.com", "viewer")).status_code == 202
    inv2 = (await _ws_invites(owner, ws))[0]["id"]
    assert (await owner.delete(f"{API}/workspaces/{ws}/invitations/{inv2}")).status_code == 204
    assert (await _invite(owner, ws, "rr-2@example.com", "editor")).status_code == 202
    inv2_new = (await _ws_invites(owner, ws))[0]["id"]
    assert inv2_new != inv2
    assert (await owner.delete(f"{API}/workspaces/{ws}/invitations/{inv2}")).status_code == 404
    assert (await u2.post(f"{API}/invitations/{inv2}/accept")).status_code == 404
    r2 = await u2.post(f"{API}/invitations/{inv2_new}/accept")
    assert r2.status_code == 200 and r2.json()["role"] == "editor"


async def test_revoke_only_removes_target_invitation(login):
    _, owner = await login("iso-o@example.com")
    _, u1 = await login("iso-1@example.com")
    _, u2 = await login("iso-2@example.com")
    ws1 = (await _shared(owner, "Iso One"))["id"]
    ws2 = (await _shared(owner, "Iso Two"))["id"]

    assert (await _invite(owner, ws1, "iso-1@example.com", "viewer")).status_code == 202
    assert (await _invite(owner, ws1, "iso-2@example.com", "editor")).status_code == 202
    assert (await _invite(owner, ws2, "iso-1@example.com", "editor")).status_code == 202

    ws1_by_email = {i["email"]: i["id"] for i in await _ws_invites(owner, ws1)}
    assert (await owner.delete(f"{API}/workspaces/{ws1}/invitations/{ws1_by_email['iso-1@example.com']}")).status_code == 204

    assert [i["email"] for i in await _ws_invites(owner, ws1)] == ["iso-2@example.com"]
    assert [i["email"] for i in await _ws_invites(owner, ws2)] == ["iso-1@example.com"]
    assert [i["workspace_name"] for i in await _my_invites(u1)] == ["Iso Two"]
    assert [i["workspace_name"] for i in await _my_invites(u2)] == ["Iso One"]


# ---------------------------------------------------------------- acceptance idempotency & concurrency
async def test_concurrent_accept_is_idempotent_without_server_error(login):
    _, owner = await login("ca-o@example.com")
    _, invitee = await login("ca-i@example.com")
    ws = (await _shared(owner, "Concurrent Accept Lab"))["id"]

    assert (await _invite(owner, ws, "ca-i@example.com", "editor")).status_code == 202
    inv_id = (await _my_invites(invitee))[0]["id"]

    r1, r2 = await asyncio.gather(
        invitee.post(f"{API}/invitations/{inv_id}/accept"),
        invitee.post(f"{API}/invitations/{inv_id}/accept"),
    )
    statuses = {r1.status_code, r2.status_code}
    assert statuses <= {200, 404}
    assert 200 in statuses
    for r in (r1, r2):
        if r.status_code == 200:
            assert r.json()["id"] == ws and r.json()["role"] == "editor"

    assert await _my_invites(invitee) == []
    assert (await invitee.get(f"{API}/workspaces/{ws}")).json()["role"] == "editor"
    assert (await invitee.post(f"{API}/invitations/{inv_id}/accept")).status_code == 404


async def test_concurrent_decline_does_not_error_and_leaves_non_member(login):
    _, owner = await login("cd-o@example.com")
    _, invitee = await login("cd-i@example.com")
    ws = (await _shared(owner, "Concurrent Decline Lab"))["id"]

    assert (await _invite(owner, ws, "cd-i@example.com", "viewer")).status_code == 202
    inv_id = (await _my_invites(invitee))[0]["id"]

    r1, r2 = await asyncio.gather(
        invitee.post(f"{API}/invitations/{inv_id}/decline"),
        invitee.post(f"{API}/invitations/{inv_id}/decline"),
    )
    statuses = {r1.status_code, r2.status_code}
    assert statuses <= {204, 404}
    assert 204 in statuses
    assert await _my_invites(invitee) == []
    assert (await invitee.get(f"{API}/workspaces/{ws}")).status_code == 404


async def test_stale_lower_role_invitation_does_not_downgrade_existing_owner(login):
    u_owner, owner = await login("stale-o@example.com")
    u_co, co_owner = await login("stale-co@example.com")
    ws = (await _shared(owner, "No Downgrade Lab"))["id"]
    await join_workspace(owner, co_owner, ws, "stale-co@example.com", "owner")

    stale_id = uuid.uuid4()
    async with get_sessionmaker()() as db:
        db.add(
            WorkspaceInvitation(
                id=stale_id,
                workspace_id=uuid.UUID(ws),
                email=u_co.email,
                role=WorkspaceRole.viewer,
                invited_by=u_owner.id,
                expires_at=datetime.now(UTC) + timedelta(days=1),
            )
        )
        await db.commit()

    r = await co_owner.post(f"{API}/invitations/{stale_id}/accept")
    assert r.status_code == 200
    assert r.json()["role"] == "owner"
    assert (await co_owner.get(f"{API}/workspaces/{ws}")).json()["role"] == "owner"
    assert await _my_invites(co_owner) == []


# ---------------------------------------------------------------- different email & case-insensitivity
async def test_different_email_plus_alias_and_inviter_cannot_accept_or_consume(login):
    _, owner = await login("em-o@example.com")
    _, alice = await login("alice@example.com")
    _, plus_alice = await login("alice+tag@example.com")
    _, bob = await login("bob@example.com")
    ws = (await _shared(owner, "Email Guard Lab"))["id"]

    assert (await _invite(owner, ws, "alice@example.com", "editor")).status_code == 202
    inv_id = (await _my_invites(alice))[0]["id"]
    missing = uuid.uuid4()

    for wrong_user in (plus_alice, bob, owner):
        assert await _my_invites(wrong_user) == []
        r_acc = await wrong_user.post(f"{API}/invitations/{inv_id}/accept")
        r_dec = await wrong_user.post(f"{API}/invitations/{inv_id}/decline")
        r_miss = await wrong_user.post(f"{API}/invitations/{missing}/accept")
        assert r_acc.status_code == 404 and r_acc.json() == r_miss.json()
        assert r_dec.status_code == 404 and r_dec.json() == r_miss.json()

    # Original invitee's invitation was not consumed and still succeeds
    assert len(await _my_invites(alice)) == 1
    r_ok = await alice.post(f"{API}/invitations/{inv_id}/accept")
    assert r_ok.status_code == 200 and r_ok.json()["role"] == "editor"
    assert (await plus_alice.get(f"{API}/workspaces/{ws}")).status_code == 404


async def test_mixed_case_email_user_sees_and_accepts_invitation(login):
    _, owner = await login("mc-o@example.com")
    ws = (await _shared(owner, "Mixed Case Lab"))["id"]

    r_inv = await _invite(owner, ws, "  MixedCase@Example.COM  ", "editor")
    assert r_inv.status_code == 202
    assert r_inv.json() == {"email": "mixedcase@example.com", "role": "editor", "status": "pending"}

    _, invitee = await login("MIXEDCASE@example.com")
    invs = await _my_invites(invitee)
    assert len(invs) == 1 and invs[0]["role"] == "editor"
    r_acc = await invitee.post(f"{API}/invitations/{invs[0]['id']}/accept")
    assert r_acc.status_code == 200 and r_acc.json()["role"] == "editor"


# ---------------------------------------------------------------- cross-workspace isolation
async def test_same_owner_of_two_workspaces_cannot_cross_revoke_invitation(login):
    _, owner = await login("xws-o@example.com")
    _, invitee_1 = await login("xws-1@example.com")
    _, invitee_2 = await login("xws-2@example.com")
    ws_personal = await _personal_ws(owner)
    ws1 = (await _shared(owner, "Cross One"))["id"]
    ws2 = (await _shared(owner, "Cross Two"))["id"]

    assert (await _invite(owner, ws1, "xws-1@example.com", "viewer")).status_code == 202
    assert (await _invite(owner, ws2, "xws-2@example.com", "editor")).status_code == 202
    inv1 = (await _ws_invites(owner, ws1))[0]["id"]
    inv2 = (await _ws_invites(owner, ws2))[0]["id"]

    # Even the owner of both workspaces cannot revoke ws1's invitation via ws2 or personal workspace
    assert (await owner.delete(f"{API}/workspaces/{ws2}/invitations/{inv1}")).status_code == 404
    assert (await owner.delete(f"{API}/workspaces/{ws_personal}/invitations/{inv1}")).status_code == 404
    assert (await owner.delete(f"{API}/workspaces/{ws1}/invitations/{inv2}")).status_code == 404

    assert [i["id"] for i in await _ws_invites(owner, ws1)] == [inv1]
    assert [i["id"] for i in await _ws_invites(owner, ws2)] == [inv2]
    assert (await invitee_1.post(f"{API}/invitations/{inv1}/accept")).status_code == 200
    assert (await invitee_2.post(f"{API}/invitations/{inv2}/accept")).status_code == 200


async def test_owner_of_ws1_who_is_viewer_in_ws2_cannot_manage_ws2_invitations(login):
    _, owner_2 = await login("role-o2@example.com")
    _, dual = await login("role-dual@example.com")
    _, target = await login("role-target@example.com")

    ws1 = (await _shared(dual, "Dual Owned"))["id"]
    ws2 = (await _shared(owner_2, "Other Owned"))["id"]
    await join_workspace(owner_2, dual, ws2, "role-dual@example.com", "viewer")

    assert (await _invite(owner_2, ws2, "role-target@example.com", "editor")).status_code == 202
    inv2 = (await _ws_invites(owner_2, ws2))[0]["id"]

    assert (await _invite(dual, ws2, "someone@example.com", "viewer")).status_code == 404
    assert (await dual.get(f"{API}/workspaces/{ws2}/invitations")).status_code == 404
    assert (await dual.delete(f"{API}/workspaces/{ws2}/invitations/{inv2}")).status_code == 404
    assert (await dual.delete(f"{API}/workspaces/{ws1}/invitations/{inv2}")).status_code == 404
    assert len(await _my_invites(target)) == 1


# ---------------------------------------------------------------- viewer / editor / CSRF / inactive user
async def test_viewer_and_editor_cannot_invite_or_probe_members_and_do_not_burn_rate_limit(login):
    _, owner = await login("vp-o@example.com")
    _, editor = await login("vp-e@example.com")
    _, viewer = await login("vp-v@example.com")
    ws = (await _shared(owner, "Viewer Guard Lab"))["id"]
    await join_workspace(owner, editor, ws, "vp-e@example.com", "editor")
    await join_workspace(owner, viewer, ws, "vp-v@example.com", "viewer")

    # Viewer and editor get 404 for both new emails AND already-member emails (never 409)
    for non_owner in (viewer, editor):
        r_new = await _invite(non_owner, ws, "stranger@example.com", "viewer")
        r_existing = await _invite(non_owner, ws, "vp-o@example.com", "viewer")
        assert r_new.status_code == 404 and r_new.json() == {"detail": "Not found"}
        assert r_existing.status_code == 404 and r_existing.json() == {"detail": "Not found"}

    # Authz runs before rate limit: >INVITATIONS_PER_HOUR rejected attempts by viewer stay 404 (not 429)
    for i in range(INVITATIONS_PER_HOUR + 2):
        r = await _invite(viewer, ws, f"probe-{i}@example.com", "viewer")
        assert r.status_code == 404
    assert await _ws_invites(owner, ws) == []


async def test_csrf_blocks_missing_and_cross_origin_on_invitation_mutations(login, make_client):
    _, owner = await login("csrf-o@example.com")
    _, invitee = await login("csrf-i@example.com")
    ws = (await _shared(owner, "CSRF Lab"))["id"]

    assert (await _invite(owner, ws, "csrf-i@example.com", "viewer")).status_code == 202
    inv_id = (await _my_invites(invitee))[0]["id"]

    for bad_origin in (None, "https://evil.example"):
        bad_owner = make_client(origin=bad_origin)
        bad_owner.cookies.update(owner.cookies)
        bad_invitee = make_client(origin=bad_origin)
        bad_invitee.cookies.update(invitee.cookies)

        assert (await _invite(bad_owner, ws, "other@example.com", "viewer")).status_code == 403
        assert (await bad_owner.delete(f"{API}/workspaces/{ws}/invitations/{inv_id}")).status_code == 403
        assert (await bad_invitee.post(f"{API}/invitations/{inv_id}/accept")).status_code == 403
        assert (await bad_invitee.post(f"{API}/invitations/{inv_id}/decline")).status_code == 403

    # Original invitation is still pending
    assert len(await _ws_invites(owner, ws)) == 1
    assert len(await _my_invites(invitee)) == 1


async def test_deactivated_invitee_cannot_list_accept_or_decline_invitation(login):
    _, owner = await login("deact-o@example.com")
    u_inv, invitee = await login("deact-i@example.com")
    ws = (await _shared(owner, "Deactivated Lab"))["id"]

    assert (await _invite(owner, ws, "deact-i@example.com", "viewer")).status_code == 202
    inv_id = (await _my_invites(invitee))[0]["id"]

    async with get_sessionmaker()() as db:
        await db.execute(update(User).where(User.id == u_inv.id).values(is_active=False))
        await db.commit()

    assert (await invitee.get(f"{API}/invitations")).status_code == 401
    assert (await invitee.post(f"{API}/invitations/{inv_id}/accept")).status_code == 401
    assert (await invitee.post(f"{API}/invitations/{inv_id}/decline")).status_code == 401
    assert len(await _ws_invites(owner, ws)) == 1


# ---------------------------------------------------------------- invalid HTTP inputs, NUL & auth
async def test_invite_http_rejects_invalid_nul_malformed_paths_and_unauthenticated(login, make_client):
    _, owner = await login("inv-http@example.com")
    ws = (await _shared(owner, "Validation Lab"))["id"]

    bad_payloads = [
        {},
        {"email": ""},
        {"email": "   "},
        {"email": "not-an-email"},
        {"email": "a b@example.com"},
        {"email": f"a{NUL}@example.com"},
        {"email": f"a@ex{NUL}ample.com"},
        {"email": "a" * 300 + "@example.com"},
        {"email": "ok@example.com", "role": "admin"},
        {"email": "ok@example.com", "role": f"viewer{NUL}"},
    ]
    for payload in bad_payloads:
        r = await owner.post(f"{API}/workspaces/{ws}/members", json=payload)
        assert r.status_code == 422, (payload, r.status_code, r.text)
    assert await _ws_invites(owner, ws) == []

    # Malformed / NUL path segments return 422 (never 500)
    for bad_id in ("not-a-uuid", f"{uuid.uuid4()}%00"):
        assert (await owner.post(f"{API}/workspaces/{bad_id}/members", json={"email": "ok@example.com"})).status_code == 422
        assert (await owner.get(f"{API}/workspaces/{bad_id}/invitations")).status_code == 422
        assert (await owner.delete(f"{API}/workspaces/{bad_id}/invitations/{uuid.uuid4()}")).status_code == 422
        assert (await owner.delete(f"{API}/workspaces/{ws}/invitations/{bad_id}")).status_code == 422
        assert (await owner.post(f"{API}/invitations/{bad_id}/accept")).status_code == 422
        assert (await owner.post(f"{API}/invitations/{bad_id}/decline")).status_code == 422

    # Unauthenticated callers get 401 on every invitation endpoint
    anon = make_client()
    assert (await _invite(anon, ws, "ok@example.com")).status_code == 401
    assert (await anon.get(f"{API}/workspaces/{ws}/invitations")).status_code == 401
    assert (await anon.delete(f"{API}/workspaces/{ws}/invitations/{uuid.uuid4()}")).status_code == 401
    assert (await anon.post(f"{API}/invitations/{uuid.uuid4()}/decline")).status_code == 401


# ---------------------------------------------------------------- rate-limit scope & anti-enumeration
async def test_invite_rate_limit_spans_workspaces_and_is_isolated_per_owner(login):
    _, owner_a = await login("rl-a@example.com")
    _, owner_b = await login("rl-b@example.com")
    ws_personal = await _personal_ws(owner_a)
    ws1 = (await _shared(owner_a, "RL One"))["id"]
    ws2 = (await _shared(owner_a, "RL Two"))["id"]

    # Join owner_b as co-owner of ws1 before counting owner_a's budget (uses 1 of owner_a's 30)
    await join_workspace(owner_a, owner_b, ws1, "rl-b@example.com", "owner")

    # Exhaust owner_a's remaining budget across two workspaces
    remaining = INVITATIONS_PER_HOUR - 1
    half = remaining // 2
    for i in range(half):
        assert (await _invite(owner_a, ws1, f"a1-{i}@example.com")).status_code == 202
    for i in range(remaining - half):
        assert (await _invite(owner_a, ws2, f"a2-{i}@example.com")).status_code == 202

    # Owner A is now rate-limited in BOTH ws1 and ws2
    for target_ws in (ws1, ws2):
        r_429 = await _invite(owner_a, target_ws, "over-limit@example.com")
        assert r_429.status_code == 429
        retry_after = int(r_429.headers["retry-after"])
        assert 1 <= retry_after <= 3600

    # Personal workspace check runs before rate limit (400, not 429)
    assert (await _invite(owner_a, ws_personal, "over-limit@example.com")).status_code == 400

    # Co-owner B has an independent rate-limit bucket and can still invite in ws1
    assert (await _invite(owner_b, ws1, "by-owner-b@example.com")).status_code == 202
    ws1_emails = {i["email"] for i in await _ws_invites(owner_b, ws1)}
    assert "by-owner-b@example.com" in ws1_emails
    assert "over-limit@example.com" not in ws1_emails


async def test_invitation_responses_do_not_leak_existence(login):
    _, owner = await login("enum-o@example.com")
    _, invitee = await login("enum-i@example.com")
    _, other = await login("enum-x@example.com")
    ws_shared = (await _shared(owner, "Enum Lab"))["id"]
    ws_personal = await _personal_ws(owner)

    # First invite and re-invite produce identical 202 status and body
    r_first = await _invite(owner, ws_shared, "enum-i@example.com", "viewer")
    r_resend = await _invite(owner, ws_shared, "enum-i@example.com", "viewer")
    assert r_first.status_code == r_resend.status_code == 202
    assert r_first.json() == r_resend.json() == {"email": "enum-i@example.com", "role": "viewer", "status": "pending"}

    # Outsider gets identical 404 across nonexistent workspace, shared workspace, and personal workspace
    missing_ws = str(uuid.uuid4())
    missing_inv = str(uuid.uuid4())
    real_inv = (await _ws_invites(owner, ws_shared))[0]["id"]
    outsider_responses = []
    for target_ws in (missing_ws, ws_shared, ws_personal):
        outsider_responses.append(await _invite(other, target_ws, "enum-o@example.com"))
        outsider_responses.append(await other.get(f"{API}/workspaces/{target_ws}/invitations"))
        outsider_responses.append(await other.delete(f"{API}/workspaces/{target_ws}/invitations/{real_inv}"))
        outsider_responses.append(await other.delete(f"{API}/workspaces/{target_ws}/invitations/{missing_inv}"))
    assert {r.status_code for r in outsider_responses} == {404}
    assert {r.text for r in outsider_responses} == {'{"detail":"Not found"}'}

    # Invitee gets identical 404 across nonexistent, other-user, expired, declined, accepted, and revoked IDs
    assert (await _invite(owner, ws_shared, "enum-x@example.com", "viewer")).status_code == 202
    other_inv = (await _my_invites(other))[0]["id"]

    # Expired
    ws_exp = (await _shared(owner, "Enum Exp"))["id"]
    assert (await _invite(owner, ws_exp, "enum-i@example.com", "viewer")).status_code == 202
    exp_inv = (await _ws_invites(owner, ws_exp))[0]["id"]
    async with get_sessionmaker()() as db:
        await db.execute(
            update(WorkspaceInvitation)
            .where(WorkspaceInvitation.id == uuid.UUID(exp_inv))
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await db.commit()

    # Declined
    ws_dec = (await _shared(owner, "Enum Dec"))["id"]
    assert (await _invite(owner, ws_dec, "enum-i@example.com", "viewer")).status_code == 202
    dec_inv = (await _ws_invites(owner, ws_dec))[0]["id"]
    assert (await invitee.post(f"{API}/invitations/{dec_inv}/decline")).status_code == 204

    # Revoked
    ws_rev = (await _shared(owner, "Enum Rev"))["id"]
    assert (await _invite(owner, ws_rev, "enum-i@example.com", "viewer")).status_code == 202
    rev_inv = (await _ws_invites(owner, ws_rev))[0]["id"]
    assert (await owner.delete(f"{API}/workspaces/{ws_rev}/invitations/{rev_inv}")).status_code == 204

    # Accepted
    assert (await invitee.post(f"{API}/invitations/{real_inv}/accept")).status_code == 200

    invitee_404s = []
    for inv_id in (missing_inv, other_inv, exp_inv, dec_inv, rev_inv, real_inv):
        invitee_404s.append(await invitee.post(f"{API}/invitations/{inv_id}/accept"))
        invitee_404s.append(await invitee.post(f"{API}/invitations/{inv_id}/decline"))
    assert {r.status_code for r in invitee_404s} == {404}
    assert {r.text for r in invitee_404s} == {'{"detail":"Not found"}'}
