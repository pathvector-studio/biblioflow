import uuid

import pytest
from fastapi import HTTPException

from app.api.deps import Principal, get_paper_for_user, get_workspace_for_user
from app.core.security import ALL_SCOPES
from app.db.session import get_sessionmaker
from app.models import IdentifierType, Paper, User, WorkspaceRole
from tests.helpers import join_workspace

API = "/api/v1"


async def _personal_ws_id(c):
    return next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


async def test_list_shows_only_own_workspaces(login):
    _, a = await login("a@example.com")
    _, b = await login("b@example.com")
    la, lb = (await a.get(f"{API}/workspaces")).json(), (await b.get(f"{API}/workspaces")).json()
    assert len(la) == len(lb) == 1
    assert la[0]["id"] != lb[0]["id"]
    assert la[0]["role"] == "owner" and la[0]["kind"] == "personal"


async def test_idor_personal_workspace_404(login):
    _, a = await login("a@example.com")
    _, b = await login("b@example.com")
    ws = await _personal_ws_id(a)
    assert (await a.get(f"{API}/workspaces/{ws}")).status_code == 200
    r = await b.get(f"{API}/workspaces/{ws}")
    missing = await b.get(f"{API}/workspaces/{uuid.uuid4()}")
    assert r.status_code == missing.status_code == 404
    assert r.json() == missing.json()
    r = await b.post(f"{API}/workspaces/{ws}/members", json={"email": "b@example.com", "role": "owner"})
    assert r.status_code == 404


async def test_shared_workspace_roles(login):
    owner, a = await login("a@example.com")
    editor, e = await login("e@example.com")
    viewer, v = await login("v@example.com")
    outsider, o = await login("o@example.com")

    ws = (await a.post(f"{API}/workspaces", json={"name": "Lab Network"})).json()
    assert ws["kind"] == "shared" and ws["role"] == "owner" and ws["slug"].startswith("lab-network-")
    wid = ws["id"]

    await join_workspace(a, e, wid, "e@example.com", "editor")
    await join_workspace(a, v, wid, "v@example.com", "viewer")
    dup = await a.post(f"{API}/workspaces/{wid}/members", json={"email": "v@example.com", "role": "viewer"})
    assert dup.status_code == 409
    # unknown e-mail is indistinguishable from a known one
    assert (await a.post(f"{API}/workspaces/{wid}/members", json={"email": "nobody@example.com", "role": "viewer"})).status_code == 202

    # members can read; roles are reported correctly
    d = (await v.get(f"{API}/workspaces/{wid}")).json()
    assert d["role"] == "viewer" and {m["email"]: m["role"] for m in d["members"]} == {
        "a@example.com": "owner", "e@example.com": "editor", "v@example.com": "viewer"}
    assert (await e.get(f"{API}/workspaces/{wid}")).json()["role"] == "editor"
    assert len((await v.get(f"{API}/workspaces")).json()) == 2

    # only owner may add members (others get 404, not 403)
    for c in (e, v, o):
        r = await c.post(f"{API}/workspaces/{wid}/members", json={"email": "o@example.com", "role": "viewer"})
        assert r.status_code == 404
    # outsider sees nothing
    assert (await o.get(f"{API}/workspaces/{wid}")).status_code == 404
    assert len((await o.get(f"{API}/workspaces")).json()) == 1


async def test_cannot_add_members_to_personal_workspace(login):
    _, a = await login("a@example.com")
    await login("b@example.com")
    ws = await _personal_ws_id(a)
    r = await a.post(f"{API}/workspaces/{ws}/members", json={"email": "b@example.com", "role": "viewer"})
    assert r.status_code == 400


async def test_get_workspace_and_paper_helpers(login):
    owner, a = await login("a@example.com")
    viewer, v = await login("v@example.com")
    outsider, _ = await login("o@example.com")
    ws = (await a.post(f"{API}/workspaces", json={"name": "Lab"})).json()
    await join_workspace(a, v, ws["id"], "v@example.com", "viewer")
    wid = uuid.UUID(ws["id"])

    async with get_sessionmaker()() as db:
        paper = Paper(workspace_id=wid, created_by=owner.id, identifier="2405.12345",
                      identifier_type=IdentifierType.arxiv, title="Scalable BGP")
        db.add(paper)
        await db.commit()
        pid = paper.id

        async def principal(u):
            return Principal(user=await db.get(User, u.id), auth_method="session", scopes=frozenset(ALL_SCOPES))

        po, pv, px = await principal(owner), await principal(viewer), await principal(outsider)
        assert (await get_paper_for_user(db, pid, po, WorkspaceRole.owner)).id == pid
        assert (await get_paper_for_user(db, pid, pv)).id == pid
        for p, role in ((pv, WorkspaceRole.editor), (pv, WorkspaceRole.owner), (px, WorkspaceRole.viewer)):
            with pytest.raises(HTTPException) as ei:
                await get_paper_for_user(db, pid, p, role)
            assert ei.value.status_code == 404
        with pytest.raises(HTTPException) as ei:
            await get_paper_for_user(db, uuid.uuid4(), po)
        assert ei.value.status_code == 404

        ws_obj, role = await get_workspace_for_user(db, wid, pv)
        assert role == WorkspaceRole.viewer
        with pytest.raises(HTTPException) as ei:
            await get_workspace_for_user(db, wid, px)
        assert ei.value.status_code == 404


async def test_generated_columns_and_unique_identifier(login):
    owner, a = await login("a@example.com")
    ws = uuid.UUID(await _personal_ws_id(a))
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    async with get_sessionmaker()() as db:
        db.add(Paper(workspace_id=ws, identifier="BF-ABC", identifier_type=IdentifierType.internal,
                     title="Clos Fabrics", abstract="routing", venue="SIGCOMM"))
        await db.commit()
        hit = (await db.execute(text("SELECT count(*) FROM papers WHERE search_tsv @@ plainto_tsquery('simple','routing')"))).scalar()
        assert hit == 1
        db.add(Paper(workspace_id=ws, identifier="BF-ABC", identifier_type=IdentifierType.internal, title="dup"))
        with pytest.raises(IntegrityError):
            await db.commit()


async def test_cross_workspace_paper_isolation_idor_404(login):
    _, a = await login("iso-a@example.com")
    _, b = await login("iso-b@example.com")
    ws_shared = (await a.post(f"{API}/workspaces", json={"name": "A Lab"})).json()["id"]
    p_personal = (await a.post(f"{API}/papers/metadata-only", json={"title": "A personal"})).json()["id"]
    p_shared = (
        await a.post(f"{API}/papers/metadata-only", json={"title": "A shared", "workspace_id": ws_shared})
    ).json()["id"]
    p_b = (await b.post(f"{API}/papers/metadata-only", json={"title": "B personal"})).json()["id"]

    missing = await b.get(f"{API}/papers/{uuid.uuid4()}")
    assert missing.status_code == 404
    for pid in (p_personal, p_shared):
        r_get = await b.get(f"{API}/papers/{pid}")
        assert r_get.status_code == 404 and r_get.json() == missing.json()
        assert (await b.patch(f"{API}/papers/{pid}", json={"title": "Hijacked"})).status_code == 404
        assert (await b.delete(f"{API}/papers/{pid}")).status_code == 404

    assert (await b.get(f"{API}/papers/light", params={"workspace_id": ws_shared})).status_code == 404
    assert (await b.post(f"{API}/papers/metadata-only", json={"title": "Inject", "workspace_id": ws_shared})).status_code == 404
    visible_ids = [p["id"] for p in (await b.get(f"{API}/papers/light")).json()]
    assert visible_ids == [p_b]


async def test_shared_workspace_paper_role_boundaries(login):
    _, owner = await login("role-o@example.com")
    _, editor = await login("role-e@example.com")
    _, viewer = await login("role-v@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Shared"})).json()["id"]
    await join_workspace(owner, editor, ws, "role-e@example.com", "editor")
    await join_workspace(owner, viewer, ws, "role-v@example.com", "viewer")

    p1 = (await owner.post(f"{API}/papers/metadata-only", json={"title": "Owner paper", "workspace_id": ws})).json()["id"]

    # Viewer can read, but cannot create, update or delete (IDOR-safe 404).
    assert (await viewer.get(f"{API}/papers/{p1}")).status_code == 200
    assert [p["id"] for p in (await viewer.get(f"{API}/papers/light", params={"workspace_id": ws})).json()] == [p1]
    assert (await viewer.post(f"{API}/papers/metadata-only", json={"title": "No", "workspace_id": ws})).status_code == 404
    assert (await viewer.patch(f"{API}/papers/{p1}", json={"title": "No"})).status_code == 404
    assert (await viewer.delete(f"{API}/papers/{p1}")).status_code == 404

    # Editor can create, update and delete papers in the shared workspace.
    created = await editor.post(f"{API}/papers/metadata-only", json={"title": "Editor paper", "workspace_id": ws})
    assert created.status_code == 201
    p2 = created.json()["id"]
    assert (await editor.patch(f"{API}/papers/{p1}", json={"title": "Updated by editor"})).status_code == 200
    assert (await editor.delete(f"{API}/papers/{p2}")).status_code == 204


async def test_pat_scope_and_workspace_role_intersection(login, pat_client):
    _, owner = await login("inter-o@example.com")
    _, viewer = await login("inter-v@example.com")
    _, outsider = await login("inter-x@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Inter Lab"})).json()["id"]
    await join_workspace(owner, viewer, ws, "inter-v@example.com", "viewer")
    p1 = (await owner.post(f"{API}/papers/metadata-only", json={"title": "Lab paper", "workspace_id": ws})).json()["id"]

    # Viewer with write:papers PAT still gets 404 on writes (PAT scope cannot elevate workspace role).
    viewer_rw = await pat_client(viewer, ("read:papers", "write:papers"))
    assert (await viewer_rw.get(f"{API}/papers/{p1}")).status_code == 200
    assert (await viewer_rw.post(f"{API}/papers/metadata-only", json={"title": "No", "workspace_id": ws})).status_code == 404
    assert (await viewer_rw.patch(f"{API}/papers/{p1}", json={"title": "No"})).status_code == 404
    assert (await viewer_rw.delete(f"{API}/papers/{p1}")).status_code == 404

    # Owner with read:papers-only PAT gets 403 on writes (workspace role cannot bypass PAT scope).
    owner_ro = await pat_client(owner, ("read:papers",))
    assert (await owner_ro.get(f"{API}/papers/{p1}")).status_code == 200
    assert (await owner_ro.post(f"{API}/papers/metadata-only", json={"title": "No", "workspace_id": ws})).status_code == 403
    assert (await owner_ro.patch(f"{API}/papers/{p1}", json={"title": "No"})).status_code == 403
    assert (await owner_ro.delete(f"{API}/papers/{p1}")).status_code == 403

    # Outsider with full-scope PAT gets 404 on workspace and papers.
    outsider_rw = await pat_client(outsider, ("read:papers", "write:papers"))
    assert (await outsider_rw.get(f"{API}/workspaces/{ws}")).status_code == 404
    assert (await outsider_rw.get(f"{API}/papers/{p1}")).status_code == 404
    assert (await outsider_rw.patch(f"{API}/papers/{p1}", json={"title": "No"})).status_code == 404
    assert (await outsider_rw.post(f"{API}/papers/metadata-only", json={"title": "No", "workspace_id": ws})).status_code == 404


async def test_role_demotion_immediately_restricts_session_and_pat(login, pat_client):
    _, owner = await login("dem-o@example.com")
    member_user, member = await login("dem-m@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Demote Lab"})).json()["id"]
    await join_workspace(owner, member, ws, "dem-m@example.com", "editor")
    p1 = (await owner.post(f"{API}/papers/metadata-only", json={"title": "Editable", "workspace_id": ws})).json()["id"]
    member_pat = await pat_client(member, ("read:papers", "write:papers"))

    assert (await member.patch(f"{API}/papers/{p1}", json={"title": "Edit 1"})).status_code == 200
    assert (await member_pat.patch(f"{API}/papers/{p1}", json={"title": "Edit 2"})).status_code == 200

    # Demote editor -> viewer: both existing session and PAT lose write access immediately.
    assert (await owner.patch(f"{API}/workspaces/{ws}/members/{member_user.id}", json={"role": "viewer"})).status_code == 200
    for client_ in (member, member_pat):
        assert (await client_.get(f"{API}/papers/{p1}")).status_code == 200
        assert (await client_.patch(f"{API}/papers/{p1}", json={"title": "Blocked"})).status_code == 404
        assert (await client_.delete(f"{API}/papers/{p1}")).status_code == 404
        assert (await client_.post(f"{API}/papers/metadata-only", json={"title": "Blocked", "workspace_id": ws})).status_code == 404
