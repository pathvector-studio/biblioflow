"""Saved searches: named library filters per workspace, re-run through GET /papers/light."""
import uuid

from sqlalchemy import delete, func, select

from app.db.session import get_sessionmaker
from app.models import SavedSearch, Workspace
from tests.helpers import join_workspace

API = "/api/v1"


async def personal_ws(c) -> dict:
    return next(w for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


async def add(c, title, collection_ids=None, **kw):
    r = await c.post(f"{API}/papers/metadata-only", json={"title": title, **kw})
    assert r.status_code == 201, r.text
    if collection_ids:
        p = await c.patch(f"{API}/papers/{r.json()['id']}", json={"collection_ids": collection_ids})
        assert p.status_code == 200, p.text
    return r.json()


def url(ws_id, sid=None) -> str:
    base = f"{API}/workspaces/{ws_id}/saved-searches"
    return f"{base}/{sid}" if sid else base


async def test_crud_and_validation(login, storage, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    r = await c.post(url(ws["id"]), json={"name": "  zeta  ", "q": "  bgp ", "tag": "   ", "year": 2024})
    assert r.status_code == 201, r.text
    zeta = r.json()
    assert zeta["name"] == "zeta" and zeta["q"] == "bgp" and zeta["tag"] is None and zeta["year"] == 2024
    assert zeta["status"] is None and zeta["collection_id"] is None and zeta["workspace_id"] == ws["id"]
    alpha = (await c.post(url(ws["id"]), json={"name": "Alpha", "status": "reading"})).json()

    assert [s["name"] for s in (await c.get(url(ws["id"]))).json()] == ["Alpha", "zeta"]  # case-insensitive order
    assert (await c.post(url(ws["id"]), json={"name": "zeta", "tag": "x"})).status_code == 409
    # no condition at all, blank name, bad status / year
    for body in (
        {"name": "empty"},
        {"name": "blank", "q": "  ", "tag": ""},
        {"name": "  ", "q": "x"},
        {"name": "s", "status": "nope"},
        {"name": "y", "year": 0},
        {"name": "n" * 101, "q": "x"},
    ):
        assert (await c.post(url(ws["id"]), json=body)).status_code == 422, body

    assert (await c.delete(url(ws["id"], alpha["id"]))).status_code == 204
    assert (await c.delete(url(ws["id"], alpha["id"]))).status_code == 404
    assert [s["id"] for s in (await c.get(url(ws["id"]))).json()] == [zeta["id"]]


async def test_rerun_matches_papers_light(login, storage, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    col = (await c.post(f"{API}/collections", json={"workspace_id": ws["id"], "name": "Reading group"})).json()
    p1 = await add(c, "Alpha BGP paper", year=2024, tags=["bgp"], collection_ids=[col["id"]])
    p2 = await add(c, "Beta BGP paper", year=2024, tags=["BGP"], collection_ids=[col["id"]])
    await add(c, "Gamma BGP paper", year=2023, tags=["bgp"], collection_ids=[col["id"]])
    await add(c, "Delta paper", year=2024, tags=["bgp"])
    gone = await add(c, "Epsilon BGP paper", year=2024, tags=["bgp"], collection_ids=[col["id"]])
    assert (await c.delete(f"{API}/papers/{gone['id']}")).status_code == 204  # in the trash

    saved = (
        await c.post(
            url(ws["id"]), json={"name": "BGP 2024", "q": "BGP", "tag": "bgp", "collection_id": col["id"], "year": 2024}
        )
    ).json()
    params = {k: saved[k] for k in ("q", "tag", "collection_id", "year", "status") if saved[k] is not None}
    r = await c.get(f"{API}/papers/light", params={**params, "workspace_id": ws["id"]})
    assert r.status_code == 200
    assert {p["id"] for p in r.json()} == {p1["id"], p2["id"]}

    # a deleted collection leaves the saved search in place and gives an empty result
    assert (await c.delete(f"{API}/collections/{col['id']}")).status_code == 204
    assert [s["id"] for s in (await c.get(url(ws["id"]))).json()] == [saved["id"]]
    assert (await c.get(f"{API}/papers/light", params={**params, "workspace_id": ws["id"]})).json() == []


async def test_permissions(login, storage, resolver):
    _, owner = await login("a@example.com")
    _, other = await login("b@example.com")
    ws = await personal_ws(owner)
    mine = (await owner.post(url(ws["id"]), json={"name": "mine", "q": "x"})).json()

    # another user: the workspace does not exist
    assert (await other.get(url(ws["id"]))).status_code == 404
    assert (await other.post(url(ws["id"]), json={"name": "x", "q": "x"})).status_code == 404
    assert (await other.delete(url(ws["id"], mine["id"]))).status_code == 404

    # a viewer lists but cannot create / delete
    shared = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()
    await join_workspace(owner, other, shared["id"], "b@example.com", role="viewer")
    lab = (await owner.post(url(shared["id"]), json={"name": "lab", "status": "reading"})).json()
    assert [s["id"] for s in (await other.get(url(shared["id"]))).json()] == [lab["id"]]
    assert (await other.post(url(shared["id"]), json={"name": "x", "q": "x"})).status_code == 404
    assert (await other.delete(url(shared["id"], lab["id"]))).status_code == 404

    # an id from another workspace is a 404 even for an editor of both
    assert (await owner.delete(url(shared["id"], mine["id"]))).status_code == 404
    # a collection of another workspace (or one that does not exist) cannot be referenced
    col = (await owner.post(f"{API}/collections", json={"workspace_id": ws["id"], "name": "Private"})).json()
    assert (await owner.post(url(shared["id"]), json={"name": "c", "collection_id": col["id"]})).status_code == 404
    assert (
        await owner.post(url(shared["id"]), json={"name": "c", "collection_id": str(uuid.uuid4())})
    ).status_code == 404
    # same name in two workspaces is fine
    assert (await owner.post(url(shared["id"]), json={"name": "mine", "q": "x"})).status_code == 201


async def test_pat_scopes(login, pat_client, storage, resolver):
    _, owner = await login("a@example.com")
    ws = await personal_ws(owner)
    reader = await pat_client(owner, scopes=("read:papers",))
    assert (await reader.get(url(ws["id"]))).status_code == 200
    assert (await reader.post(url(ws["id"]), json={"name": "x", "q": "x"})).status_code == 403
    writer = await pat_client(owner)
    created = await writer.post(url(ws["id"]), json={"name": "x", "q": "x"})
    assert created.status_code == 201
    assert (await reader.delete(url(ws["id"], created.json()["id"]))).status_code == 403


async def test_limit_and_cascade(login, storage, resolver, monkeypatch):
    from app.api.v1 import saved_searches

    monkeypatch.setattr(saved_searches, "MAX_PER_WORKSPACE", 2)
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    for i in range(2):
        assert (await c.post(url(ws["id"]), json={"name": f"s{i}", "q": "x"})).status_code == 201
    assert (await c.post(url(ws["id"]), json={"name": "s2", "q": "x"})).status_code == 409

    async with get_sessionmaker()() as db:
        await db.execute(delete(Workspace).where(Workspace.id == uuid.UUID(ws["id"])))
        await db.commit()
        left = (await db.execute(select(func.count()).select_from(SavedSearch))).scalar_one()
    assert left == 0


async def test_editor_permissions_and_writer_pat_delete(login, pat_client, storage, resolver):
    _, owner = await login("ss-owner@example.com")
    _, editor = await login("ss-editor@example.com")
    shared = (await owner.post(f"{API}/workspaces", json={"name": "Shared"})).json()
    await join_workspace(owner, editor, shared["id"], "ss-editor@example.com", role="editor")

    # Empty workspace returns empty list
    assert (await editor.get(url(shared["id"]))).json() == []

    # Editor can create and delete saved searches, including one created by owner
    by_owner = (await owner.post(url(shared["id"]), json={"name": "owner-q", "q": "a"})).json()
    by_editor = (await editor.post(url(shared["id"]), json={"name": "editor-q", "tag": "ml"})).json()
    assert len((await editor.get(url(shared["id"]))).json()) == 2
    assert (await editor.delete(url(shared["id"], by_owner["id"]))).status_code == 204

    # Writer PAT can delete
    writer = await pat_client(owner)
    assert (await writer.delete(url(shared["id"], by_editor["id"]))).status_code == 204
    assert (await owner.get(url(shared["id"]))).json() == []


async def test_field_boundaries_and_whitespace_duplicate(login, storage, resolver):
    _, c = await login("ss-bounds@example.com")
    ws = await personal_ws(c)

    # Exact max lengths and boundary years succeed
    r = await c.post(
        url(ws["id"]),
        json={"name": "n" * 100, "q": "q" * 200, "tag": "t" * 100, "year": 9999, "status": "wishlist"},
    )
    assert r.status_code == 201, r.text
    # Duplicate with surrounding whitespace is stripped and rejected with 409
    assert (await c.post(url(ws["id"]), json={"name": "  " + "n" * 100 + "  ", "year": 2024})).status_code == 409
    # Over max lengths / out-of-range year rejected with 422
    for body in (
        {"name": "ok", "q": "q" * 201},
        {"name": "ok", "tag": "t" * 101},
        {"name": "ok", "year": 10000},
        {"name": "ok", "year": -1},
    ):
        assert (await c.post(url(ws["id"]), json=body)).status_code == 422, body
