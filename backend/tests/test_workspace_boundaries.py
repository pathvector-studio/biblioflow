"""Boundary tests for workspaces, members, roles, and invitations:
empty / huge / special-character workspace names, role changes and last-owner
protection, invitation expiry / reuse / cross-workspace isolation / race
handling, viewer / editor / owner / admin permission differences, personal
workspace and PAT limits, and workspace / inviter deletion cascades."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import delete, func, select, update

from app.db.session import get_sessionmaker
from app.models import (
    AutoExport,
    Collection,
    Paper,
    SavedSearch,
    Tag,
    User,
    Webhook,
    Workspace,
    WorkspaceInvitation,
    WorkspaceMember,
    WorkspaceRole,
)
from app.schemas.workspace import MemberAdd, MemberRolePatch, WorkspaceCreate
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


# ---------------------------------------------------------------- pure schema & role unit boundaries (no DB)
def test_workspace_role_rank_and_at_least_matrix():
    roles = [WorkspaceRole.viewer, WorkspaceRole.editor, WorkspaceRole.owner]
    assert [r.rank for r in roles] == [0, 1, 2]
    for i, actual in enumerate(roles):
        for j, minimum in enumerate(roles):
            assert actual.at_least(minimum) is (i >= j)


@pytest.mark.parametrize("bad_name", ["", " ", "   \t\n  ", f"Lab{NUL}Name", NUL, "x" * 201])
def test_workspace_create_schema_rejects_blank_nul_and_oversize(bad_name: str):
    with pytest.raises(ValidationError):
        WorkspaceCreate(name=bad_name)


def test_workspace_create_schema_trims_and_accepts_max_and_special_chars():
    assert WorkspaceCreate(name="  My Lab  ").name == "My Lab"
    assert WorkspaceCreate(name="x" * 200).name == "x" * 200
    assert WorkspaceCreate(name="  " + "y" * 200 + "  ").name == "y" * 200
    assert WorkspaceCreate(name="日本語ラボ 🔬").name == "日本語ラボ 🔬"


@pytest.mark.parametrize("bad_role", ["admin", "superadmin", "OWNER", "Viewer", "", "member"])
def test_member_schemas_reject_unknown_roles(bad_role: str):
    with pytest.raises(ValidationError):
        MemberAdd(email="user@example.com", role=bad_role)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        MemberRolePatch(role=bad_role)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad_email", ["", "   ", "not-an-email", "a@b", f"a{NUL}@example.com", "@example.com"])
def test_member_add_schema_rejects_invalid_emails(bad_email: str):
    with pytest.raises(ValidationError):
        MemberAdd(email=bad_email)


def test_member_add_default_role_is_viewer():
    assert MemberAdd(email="user@example.com").role == WorkspaceRole.viewer


# ---------------------------------------------------------------- workspace creation name & slug boundaries
async def test_workspace_name_validation_empty_blank_nul_and_oversize(login):
    _, owner = await login("ws-val@example.com")
    before = (await owner.get(f"{API}/workspaces")).json()

    for bad in ("", "   ", "\t\n ", f"Lab{NUL}One", "a" * 201):
        r = await owner.post(f"{API}/workspaces", json={"name": bad})
        assert r.status_code == 422, (bad, r.status_code, r.text)

    assert (await owner.post(f"{API}/workspaces", json={})).status_code == 422
    assert (await owner.get(f"{API}/workspaces")).json() == before


async def test_workspace_name_max_special_unicode_and_duplicate_names(login):
    _, owner = await login("ws-edge@example.com")

    # Exact 200-char boundary (including surrounded by whitespace)
    max_name = "W" * 200
    ws_max = await _shared(owner, f"  {max_name}  ")
    assert ws_max["name"] == max_name
    assert len(ws_max["slug"]) <= 49  # 40-char slug + '-' + 8-char hex

    # Non-ASCII / emoji / punctuation-only names fall back to untitled-<hex>
    for special in ("日本語ラボ", "🔬📚", "---!!!"):
        ws = await _shared(owner, special)
        assert ws["name"] == special
        assert ws["slug"].startswith("untitled-")

    # Path traversal / HTML / SQL-like characters are stored verbatim in name, sanitized in slug
    tricky = "<b>Lab</b> ../etc/passwd ' OR 1=1--"
    ws_tricky = await _shared(owner, tricky)
    assert ws_tricky["name"] == tricky
    assert ".." not in ws_tricky["slug"]
    assert "/" not in ws_tricky["slug"]
    assert "<" not in ws_tricky["slug"]

    # Duplicate names by the same owner produce distinct workspaces with unique slugs
    dup1 = await _shared(owner, "Same Name")
    dup2 = await _shared(owner, "Same Name")
    assert dup1["id"] != dup2["id"]
    assert dup1["slug"] != dup2["slug"]

    # Member list in workspace detail is ordered by email
    _, z = await login("z-order@example.com")
    _, a = await login("a-order@example.com")
    await join_workspace(owner, z, dup1["id"], "z-order@example.com", "viewer")
    await join_workspace(owner, a, dup1["id"], "a-order@example.com", "editor")
    detail = (await owner.get(f"{API}/workspaces/{dup1['id']}")).json()
    assert [m["email"] for m in detail["members"]] == [
        "a-order@example.com",
        "ws-edge@example.com",
        "z-order@example.com",
    ]


# ---------------------------------------------------------------- role changes & last-owner edge cases
async def test_sole_owner_noop_patch_and_transfer_to_promoted_owner(login):
    u_orig, orig = await login("orig@example.com")
    u_next, next_owner = await login("next@example.com")
    u_other, other = await login("other@example.com")
    ws = (await _shared(orig, "Handover Lab"))["id"]

    # Sole owner setting own role to owner is a no-op 200; demoting to editor or viewer is 409
    r = await orig.patch(f"{API}/workspaces/{ws}/members/{u_orig.id}", json={"role": "owner"})
    assert r.status_code == 200 and r.json()["role"] == "owner"
    assert (await orig.patch(f"{API}/workspaces/{ws}/members/{u_orig.id}", json={"role": "editor"})).status_code == 409
    assert (await orig.patch(f"{API}/workspaces/{ws}/members/{u_orig.id}", json={"role": "viewer"})).status_code == 409
    assert (await orig.delete(f"{API}/workspaces/{ws}/members/{u_orig.id}")).status_code == 409

    # Invalid role payload rejected with 422
    assert (await orig.patch(f"{API}/workspaces/{ws}/members/{u_orig.id}", json={"role": "admin"})).status_code == 422
    assert (await orig.patch(f"{API}/workspaces/{ws}/members/{u_orig.id}", json={})).status_code == 422

    # Non-member (real user from outside this workspace) gets 404 on PATCH and DELETE
    assert (await orig.patch(f"{API}/workspaces/{ws}/members/{u_other.id}", json={"role": "editor"})).status_code == 404
    assert (await orig.delete(f"{API}/workspaces/{ws}/members/{u_other.id}")).status_code == 404

    # Promote next_owner to owner, then original owner (still Workspace.owner_id) leaves
    await join_workspace(orig, next_owner, ws, "next@example.com", "viewer")
    assert (await orig.patch(f"{API}/workspaces/{ws}/members/{u_next.id}", json={"role": "owner"})).status_code == 200
    assert (await orig.delete(f"{API}/workspaces/{ws}/members/{u_orig.id}")).status_code == 204
    assert (await orig.get(f"{API}/workspaces/{ws}")).status_code == 404

    # New owner has full owner powers and is now protected as sole remaining owner
    assert (await _invite(next_owner, ws, "other@example.com", "editor")).status_code == 202
    inv_id = (await next_owner.get(f"{API}/workspaces/{ws}/invitations")).json()[0]["id"]
    assert (await next_owner.delete(f"{API}/workspaces/{ws}/invitations/{inv_id}")).status_code == 204
    assert (await next_owner.patch(f"{API}/workspaces/{ws}/members/{u_next.id}", json={"role": "editor"})).status_code == 409
    assert (await next_owner.delete(f"{API}/workspaces/{ws}/members/{u_next.id}")).status_code == 409

    # Former owner can be re-invited by the new owner
    await join_workspace(next_owner, other, ws, "other@example.com", "viewer")
    assert (await next_owner.delete(f"{API}/workspaces/{ws}/members/{u_other.id}")).status_code == 204


async def test_two_owners_demotion_revokes_owner_powers_and_removal_protects_survivor(login):
    u_a, a = await login("o1@example.com")
    u_b, b = await login("o2@example.com")
    _, c = await login("c2@example.com")
    ws = (await _shared(a, "Dual Owner"))["id"]
    await join_workspace(a, b, ws, "o2@example.com", "owner")

    # Owner A creates an invitation; Owner B can see, re-invite (updating role), and revoke it
    assert (await _invite(a, ws, "c2@example.com", "viewer")).status_code == 202
    assert len((await b.get(f"{API}/workspaces/{ws}/invitations")).json()) == 1
    assert (await _invite(b, ws, "c2@example.com", "editor")).status_code == 202
    pending = (await b.get(f"{API}/workspaces/{ws}/invitations")).json()
    assert len(pending) == 1 and pending[0]["role"] == "editor"
    inv_id = pending[0]["id"]

    # Owner B demotes Owner A to editor -> A immediately loses owner endpoints
    assert (await b.patch(f"{API}/workspaces/{ws}/members/{u_a.id}", json={"role": "editor"})).status_code == 200
    assert (await a.get(f"{API}/workspaces/{ws}/invitations")).status_code == 404
    assert (await a.delete(f"{API}/workspaces/{ws}/invitations/{inv_id}")).status_code == 404
    assert (await _invite(a, ws, "someone@example.com", "viewer")).status_code == 404
    assert (await a.patch(f"{API}/workspaces/{ws}/members/{u_b.id}", json={"role": "viewer"})).status_code == 404

    # Owner B is now the sole owner and cannot be demoted or leave; B can still revoke the invite
    assert (await b.delete(f"{API}/workspaces/{ws}/invitations/{inv_id}")).status_code == 204
    assert (await b.patch(f"{API}/workspaces/{ws}/members/{u_b.id}", json={"role": "editor"})).status_code == 409
    assert (await b.delete(f"{API}/workspaces/{ws}/members/{u_b.id}")).status_code == 409
    assert await _my_invites(c) == []

    # Promote A back, then B removes A -> B is sole owner again
    assert (await b.patch(f"{API}/workspaces/{ws}/members/{u_a.id}", json={"role": "owner"})).status_code == 200
    assert (await b.delete(f"{API}/workspaces/{ws}/members/{u_a.id}")).status_code == 204
    assert (await b.delete(f"{API}/workspaces/{ws}/members/{u_b.id}")).status_code == 409


# ---------------------------------------------------------------- invitation expiry, reuse & cross-workspace
async def test_invitation_reuse_after_accept_decline_and_revoke(login):
    _, owner = await login("inv-o@example.com")
    _, u1 = await login("inv-1@example.com")
    _, u2 = await login("inv-2@example.com")
    _, u3 = await login("inv-3@example.com")
    ws = (await _shared(owner, "Reuse Lab"))["id"]

    # Accept once -> second accept and subsequent decline are 404
    assert (await _invite(owner, ws, "inv-1@example.com", "editor")).status_code == 202
    inv1 = (await _my_invites(u1))[0]["id"]
    assert (await u1.post(f"{API}/invitations/{inv1}/accept")).status_code == 200
    assert (await u1.post(f"{API}/invitations/{inv1}/accept")).status_code == 404
    assert (await u1.post(f"{API}/invitations/{inv1}/decline")).status_code == 404

    # Decline once -> second decline and subsequent accept are 404
    assert (await _invite(owner, ws, "inv-2@example.com", "viewer")).status_code == 202
    inv2 = (await _my_invites(u2))[0]["id"]
    assert (await u2.post(f"{API}/invitations/{inv2}/decline")).status_code == 204
    assert (await u2.post(f"{API}/invitations/{inv2}/decline")).status_code == 404
    assert (await u2.post(f"{API}/invitations/{inv2}/accept")).status_code == 404

    # Owner revokes -> invitee cannot accept or decline
    assert (await _invite(owner, ws, "inv-3@example.com", "viewer")).status_code == 202
    inv3 = (await _my_invites(u3))[0]["id"]
    assert (await owner.delete(f"{API}/workspaces/{ws}/invitations/{inv3}")).status_code == 204
    assert (await u3.post(f"{API}/invitations/{inv3}/accept")).status_code == 404
    assert (await u3.post(f"{API}/invitations/{inv3}/decline")).status_code == 404


async def test_expired_invitation_decline_and_owner_revoke_and_role_refresh(login):
    _, owner = await login("exp-o@example.com")
    _, invitee = await login("exp-i@example.com")
    ws = (await _shared(owner, "Expiry Lab"))["id"]

    assert (await _invite(owner, ws, "exp-i@example.com", "viewer")).status_code == 202
    inv_id = (await _my_invites(invitee))[0]["id"]

    async with get_sessionmaker()() as db:
        await db.execute(
            update(WorkspaceInvitation)
            .where(WorkspaceInvitation.id == uuid.UUID(inv_id))
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await db.commit()

    # Invitee cannot see, accept, or decline an expired invitation
    assert await _my_invites(invitee) == []
    assert (await invitee.post(f"{API}/invitations/{inv_id}/accept")).status_code == 404
    assert (await invitee.post(f"{API}/invitations/{inv_id}/decline")).status_code == 404

    # Owner list hides expired row, but owner can still delete it directly (204), then 404
    assert (await owner.get(f"{API}/workspaces/{ws}/invitations")).json() == []
    assert (await owner.delete(f"{API}/workspaces/{ws}/invitations/{inv_id}")).status_code == 204
    assert (await owner.delete(f"{API}/workspaces/{ws}/invitations/{inv_id}")).status_code == 404

    # Re-inviting after expiry with a new role creates a fresh invitation with the new role
    assert (await _invite(owner, ws, "exp-i@example.com", "editor")).status_code == 202
    fresh = await _my_invites(invitee)
    assert len(fresh) == 1 and fresh[0]["role"] == "editor"
    res = await invitee.post(f"{API}/invitations/{fresh[0]['id']}/accept")
    assert res.status_code == 200 and res.json()["role"] == "editor"


async def test_same_email_invited_to_multiple_workspaces_independently(login):
    _, o1 = await login("m-o1@example.com")
    _, o2 = await login("m-o2@example.com")
    _, invitee = await login("m-u@example.com")
    ws1 = (await _shared(o1, "Lab One"))["id"]
    ws2 = (await _shared(o2, "Lab Two"))["id"]

    assert (await _invite(o1, ws1, "m-u@example.com", "viewer")).status_code == 202
    assert (await _invite(o2, ws2, "m-u@example.com", "editor")).status_code == 202

    invs = await _my_invites(invitee)
    by_name = {i["workspace_name"]: i for i in invs}
    assert set(by_name) == {"Lab One", "Lab Two"}

    # Accepting ws1 leaves ws2 pending
    r1 = await invitee.post(f"{API}/invitations/{by_name['Lab One']['id']}/accept")
    assert r1.status_code == 200 and r1.json()["id"] == ws1 and r1.json()["role"] == "viewer"
    remaining = await _my_invites(invitee)
    assert [i["workspace_name"] for i in remaining] == ["Lab Two"]

    # Declining ws2 leaves ws1 membership intact
    assert (await invitee.post(f"{API}/invitations/{by_name['Lab Two']['id']}/decline")).status_code == 204
    assert await _my_invites(invitee) == []
    assert (await invitee.get(f"{API}/workspaces/{ws1}")).status_code == 200
    assert (await invitee.get(f"{API}/workspaces/{ws2}")).status_code == 404


async def test_invitation_case_insensitivity_self_invite_and_stale_member_conflict(login):
    u_owner, owner = await login("case-o@example.com")
    u_member, member = await login("case-m@example.com")
    ws = (await _shared(owner, "Case Lab"))["id"]

    # Owner cannot invite themselves (409)
    assert (await _invite(owner, ws, "CASE-O@EXAMPLE.COM", "owner")).status_code == 409

    # Default role when omitted is viewer
    r_default = await owner.post(f"{API}/workspaces/{ws}/members", json={"email": "Case-M@Example.COM"})
    assert r_default.status_code == 202
    assert r_default.json() == {"email": "case-m@example.com", "role": "viewer", "status": "pending"}

    # Re-inviting with different case updates the single row (no duplicate)
    assert (await _invite(owner, ws, "case-m@EXAMPLE.com", "editor")).status_code == 202
    pending = (await owner.get(f"{API}/workspaces/{ws}/invitations")).json()
    assert len(pending) == 1 and pending[0]["role"] == "editor"

    # Accept and then re-invite with uppercase -> 409
    assert (await member.post(f"{API}/invitations/{pending[0]['id']}/accept")).status_code == 200
    assert (await _invite(owner, ws, "CASE-M@EXAMPLE.COM", "viewer")).status_code == 409

    # Stale invitation row while already a member: ON CONFLICT DO NOTHING keeps existing role
    stale_id = uuid.uuid4()
    async with get_sessionmaker()() as db:
        db.add(
            WorkspaceInvitation(
                id=stale_id,
                workspace_id=uuid.UUID(ws),
                email=u_member.email,
                role=WorkspaceRole.owner,
                invited_by=u_owner.id,
                expires_at=datetime.now(UTC) + timedelta(days=1),
            )
        )
        await db.commit()

    r_stale = await member.post(f"{API}/invitations/{stale_id}/accept")
    assert r_stale.status_code == 200
    assert r_stale.json()["role"] == "editor"  # existing role preserved, not escalated to owner
    assert await _my_invites(member) == []


# ---------------------------------------------------------------- viewer / editor / owner / admin / PAT / personal
async def test_role_permission_matrix_including_system_admin(login, create_user, make_client):
    _, owner = await login("mat-o@example.com")
    _, editor = await login("mat-e@example.com")
    u_viewer, viewer = await login("mat-v@example.com")
    u_extra, extra = await login("mat-x@example.com")

    # System admin (User.is_admin=True) gets no automatic workspace privileges
    admin_user = await create_user("mat-admin@example.com", admin=True)
    admin = make_client()
    assert (
        await admin.post("/api/v1/auth/login", json={"email": "mat-admin@example.com", "password": "correct-horse-battery"})
    ).status_code == 200

    ws = (await _shared(owner, "Matrix Lab"))["id"]
    await join_workspace(owner, editor, ws, "mat-e@example.com", "editor")
    await join_workspace(owner, viewer, ws, "mat-v@example.com", "viewer")
    await join_workspace(owner, extra, ws, "mat-x@example.com", "viewer")

    # Outsider system admin sees 404 everywhere in this workspace
    assert (await admin.get(f"{API}/workspaces/{ws}")).status_code == 404
    assert (await _invite(admin, ws, "new@example.com")).status_code == 404
    assert (await admin.get(f"{API}/workspaces/{ws}/invitations")).status_code == 404
    assert (await admin.patch(f"{API}/workspaces/{ws}/members/{u_viewer.id}", json={"role": "editor"})).status_code == 404
    assert (await admin.delete(f"{API}/workspaces/{ws}/members/{u_viewer.id}")).status_code == 404
    assert (await admin.get(f"{API}/workspaces/{ws}/webhooks")).status_code == 404

    # Even when system admin joins as viewer, they remain bounded by viewer role
    await join_workspace(owner, admin, ws, admin_user.email, "viewer")
    assert (await admin.get(f"{API}/workspaces/{ws}")).status_code == 200
    assert (await admin.post(f"{API}/workspaces/{ws}/saved-searches", json={"name": "S", "q": "a"})).status_code == 404
    assert (await admin.get(f"{API}/workspaces/{ws}/webhooks")).status_code == 404
    assert (await _invite(admin, ws, "new2@example.com")).status_code == 404

    # Saved searches: viewer 404, editor 201, owner 201
    assert (await viewer.post(f"{API}/workspaces/{ws}/saved-searches", json={"name": "V", "q": "a"})).status_code == 404
    assert (await editor.post(f"{API}/workspaces/{ws}/saved-searches", json={"name": "E", "q": "a"})).status_code == 201
    assert (await owner.post(f"{API}/workspaces/{ws}/saved-searches", json={"name": "O", "q": "a"})).status_code == 201

    # Webhooks (owner-only): viewer 404, editor 404, owner 200
    assert (await viewer.get(f"{API}/workspaces/{ws}/webhooks")).status_code == 404
    assert (await editor.get(f"{API}/workspaces/{ws}/webhooks")).status_code == 404
    assert (await owner.get(f"{API}/workspaces/{ws}/webhooks")).status_code == 200

    # Removing another member: viewer 404, editor 404, owner 204; viewer can remove self (204)
    assert (await viewer.delete(f"{API}/workspaces/{ws}/members/{u_extra.id}")).status_code == 404
    assert (await editor.delete(f"{API}/workspaces/{ws}/members/{u_extra.id}")).status_code == 404
    assert (await viewer.delete(f"{API}/workspaces/{ws}/members/{u_viewer.id}")).status_code == 204
    assert (await owner.delete(f"{API}/workspaces/{ws}/members/{u_extra.id}")).status_code == 204


async def test_personal_workspace_pat_scopes_unauthenticated_and_malformed_uuids(login, pat_client, make_client):
    u_a, a = await login("p-a@example.com")
    _, b = await login("p-b@example.com")
    ws_personal = await _personal_ws(a)
    ws_shared = (await _shared(a, "Shared"))["id"]
    assert (await _invite(a, ws_shared, "p-b@example.com")).status_code == 202
    inv_id = (await a.get(f"{API}/workspaces/{ws_shared}/invitations")).json()[0]["id"]

    # Personal workspace: owner sees empty invitation list (200) and 404 on revoke;
    # outsider gets 404 (never 400) so personal workspace IDs are indistinguishable from missing IDs.
    assert (await a.get(f"{API}/workspaces/{ws_personal}/invitations")).json() == []
    assert (await a.delete(f"{API}/workspaces/{ws_personal}/invitations/{uuid.uuid4()}")).status_code == 404
    assert (await b.get(f"{API}/workspaces/{ws_personal}/invitations")).status_code == 404
    assert (await b.post(f"{API}/workspaces/{ws_personal}/members", json={"email": "x@example.com"})).status_code == 404
    assert (await b.patch(f"{API}/workspaces/{ws_personal}/members/{u_a.id}", json={"role": "viewer"})).status_code == 404
    assert (await b.delete(f"{API}/workspaces/{ws_personal}/members/{u_a.id}")).status_code == 404

    # PAT cannot revoke invitations (session only) and write-only PAT cannot read workspaces
    pat_rw = await pat_client(a, ("read:papers", "write:papers"))
    assert (await pat_rw.delete(f"{API}/workspaces/{ws_shared}/invitations/{inv_id}")).status_code == 403
    assert (await pat_rw.get(f"{API}/workspaces/{ws_shared}")).status_code == 200

    pat_write_only = await pat_client(a, ("write:papers",))
    assert (await pat_write_only.get(f"{API}/workspaces")).status_code == 403
    assert (await pat_write_only.get(f"{API}/workspaces/{ws_shared}")).status_code == 403

    # Unauthenticated requests get 401
    anon = make_client()
    assert (await anon.get(f"{API}/workspaces")).status_code == 401
    assert (await anon.post(f"{API}/workspaces", json={"name": "No"})).status_code == 401
    assert (await anon.get(f"{API}/invitations")).status_code == 401
    assert (await anon.post(f"{API}/invitations/{inv_id}/accept")).status_code == 401

    # Malformed UUIDs get 422
    assert (await a.get(f"{API}/workspaces/not-a-uuid")).status_code == 422
    assert (await a.patch(f"{API}/workspaces/{ws_shared}/members/not-a-uuid", json={"role": "viewer"})).status_code == 422
    assert (await a.delete(f"{API}/workspaces/{ws_shared}/invitations/not-a-uuid")).status_code == 422
    assert (await b.post(f"{API}/invitations/not-a-uuid/accept")).status_code == 422
    assert (await b.post(f"{API}/invitations/not-a-uuid/decline")).status_code == 422


# ---------------------------------------------------------------- workspace & user deletion cascades
async def test_workspace_http_delete_not_allowed_and_db_delete_cascades_cleanly(login):
    u_owner, owner = await login("del-o@example.com")
    _, member = await login("del-m@example.com")
    ws_del = (await _shared(owner, "Doomed Lab"))["id"]
    ws_keep = (await _shared(owner, "Kept Lab"))["id"]
    await join_workspace(owner, member, ws_del, "del-m@example.com", "editor")
    await join_workspace(owner, member, ws_keep, "del-m@example.com", "viewer")

    # No HTTP DELETE endpoint exists for workspaces
    assert (await owner.delete(f"{API}/workspaces/{ws_del}")).status_code == 405

    # Populate dependent rows in both workspaces
    for ws in (ws_del, ws_keep):
        assert (await _invite(owner, ws, "pending@example.com", "viewer")).status_code == 202
        p = await owner.post(f"{API}/papers/metadata-only", json={"title": "P", "workspace_id": ws, "tags": ["t1"]})
        assert p.status_code == 201, p.text
        col = await owner.post(f"{API}/collections", json={"workspace_id": ws, "name": "C1"})
        assert col.status_code == 201, col.text
        ss = await owner.post(f"{API}/workspaces/{ws}/saved-searches", json={"name": "S1", "q": "P"})
        assert ss.status_code == 201, ss.text

    del_uuid = uuid.UUID(ws_del)
    keep_uuid = uuid.UUID(ws_keep)
    async with get_sessionmaker()() as db:
        for wid in (del_uuid, keep_uuid):
            db.add(
                Webhook(
                    workspace_id=wid,
                    url="https://hooks.example.test/receive",
                    events=["paper.created"],
                    secret="placeholder-value",
                    created_by=u_owner.id,
                )
            )
            db.add(
                AutoExport(
                    workspace_id=wid,
                    filename="refs.bib",
                    format="bibtex",
                    created_by=u_owner.id,
                )
            )
        await db.commit()

        # Delete ws_del at the DB level and verify every child table cascades cleanly
        await db.execute(delete(Workspace).where(Workspace.id == del_uuid))
        await db.commit()

        for model in (WorkspaceMember, WorkspaceInvitation, Paper, Collection, Tag, SavedSearch, Webhook, AutoExport):
            del_count = (await db.execute(select(func.count()).where(model.workspace_id == del_uuid))).scalar_one()
            keep_count = (await db.execute(select(func.count()).where(model.workspace_id == keep_uuid))).scalar_one()
            assert del_count == 0, model.__name__
            assert keep_count >= 1, model.__name__

    # Former members no longer see the deleted workspace; kept workspace and personal workspace remain
    for c in (owner, member):
        ws_ids = [w["id"] for w in (await c.get(f"{API}/workspaces")).json()]
        assert ws_del not in ws_ids
        assert ws_keep in ws_ids
        assert (await c.get(f"{API}/workspaces/{ws_del}")).status_code == 404


async def test_deleting_inviter_cascades_only_their_invitations(login):
    u_a, a = await login("invdel-a@example.com")
    _, b = await login("invdel-b@example.com")
    _, invitee1 = await login("invdel-1@example.com")
    _, invitee2 = await login("invdel-2@example.com")
    ws = (await _shared(b, "Surviving Lab"))["id"]
    await join_workspace(b, a, ws, "invdel-a@example.com", "owner")

    assert (await _invite(a, ws, "invdel-1@example.com", "viewer")).status_code == 202
    assert (await _invite(b, ws, "invdel-2@example.com", "viewer")).status_code == 202

    async with get_sessionmaker()() as db:
        await db.execute(delete(User).where(User.id == u_a.id))
        await db.commit()

    # Inviter A's invitation cascaded; Inviter B's invitation and workspace survived
    assert await _my_invites(invitee1) == []
    assert len(await _my_invites(invitee2)) == 1
    assert [i["email"] for i in (await b.get(f"{API}/workspaces/{ws}/invitations")).json()] == ["invdel-2@example.com"]
