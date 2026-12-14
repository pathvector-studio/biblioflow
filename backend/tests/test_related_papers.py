"""Related papers: manual, undirected links between papers of the same workspace (specs/related-papers.md)."""
import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.api.v1 import related as related_api
from app.db.session import get_sessionmaker
from app.models import PaperRelation
from tests.helpers import join_workspace

API = "/api/v1"


async def add(c, title, **kw):
    r = await c.post(f"{API}/papers/metadata-only", json={"title": title, **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def url(pid, other=None) -> str:
    base = f"{API}/papers/{pid}/related"
    return f"{base}/{other}" if other else base


async def related_ids(c, pid):
    r = await c.get(url(pid))
    assert r.status_code == 200, r.text
    return [p["id"] for p in r.json()]


async def n_links() -> int:
    async with get_sessionmaker()() as db:
        return (await db.execute(select(func.count()).select_from(PaperRelation))).scalar_one()


async def test_link_list_unlink_both_ways(login, resolver):
    _, c = await login("a@example.com")
    p = await add(c, "Main paper")
    b = await add(c, "beta follow-up")
    a = await add(c, "Alpha baseline", tags=["base"])

    r = await c.put(url(p, b))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == b and body["title"] == "beta follow-up" and body["related_at"]
    assert (await c.put(url(p, b))).status_code == 200  # idempotent
    # made from the other side: still one row per pair
    r = await c.put(url(a, p))
    assert r.status_code == 200 and r.json()["id"] == p
    assert await n_links() == 2

    assert await related_ids(c, p) == [a, b]  # by title, case-insensitive
    assert await related_ids(c, b) == [p]  # visible from the other end
    assert await related_ids(c, a) == [p]

    # unlink from the side that did not create it
    assert (await c.delete(url(b, p))).status_code == 204
    assert (await c.delete(url(b, p))).status_code == 404
    assert await related_ids(c, p) == [a]
    assert await related_ids(c, b) == []


async def test_invalid_targets(login, resolver, monkeypatch):
    _, c = await login("a@example.com")
    p = await add(c, "Main paper")
    assert (await c.put(url(p, p))).status_code == 422
    assert (await c.put(url(p, uuid.uuid4()))).status_code == 404
    assert (await c.put(url(uuid.uuid4(), p))).status_code == 404
    assert (await c.get(url(uuid.uuid4()))).status_code == 404
    assert (await c.delete(url(p, uuid.uuid4()))).status_code == 404

    # a paper the user can see, but in another workspace
    lab = (await c.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    other_ws = await add(c, "Lab paper", workspace_id=lab)
    assert (await c.put(url(p, other_ws))).status_code == 422
    assert (await c.put(url(other_ws, p))).status_code == 422

    # at most MAX_PER_PAPER links, counted on both ends
    monkeypatch.setattr(related_api, "MAX_PER_PAPER", 2)
    x, y, z = await add(c, "X paper"), await add(c, "Y paper"), await add(c, "Z paper")
    assert (await c.put(url(p, x))).status_code == 200
    assert (await c.put(url(p, y))).status_code == 200
    assert (await c.put(url(p, z))).status_code == 409
    assert (await c.put(url(z, p))).status_code == 409
    assert (await c.put(url(p, x))).status_code == 200  # an existing link is not a new one


async def test_other_users_and_roles(login, resolver, pat_client):
    _, owner = await login("o@example.com")
    _, viewer = await login("v@example.com")
    _, stranger = await login("s@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await join_workspace(owner, viewer, ws, "v@example.com", "viewer")
    p = await add(owner, "Shared one", workspace_id=ws)
    q = await add(owner, "Shared two", workspace_id=ws)
    mine = await add(stranger, "Stranger paper")

    assert (await owner.put(url(p, q))).status_code == 200
    # viewer: read only
    assert await related_ids(viewer, q) == [p]
    assert (await viewer.put(url(p, q))).status_code == 404
    assert (await viewer.delete(url(p, q))).status_code == 404
    # someone outside the workspace sees nothing, and cannot link to it from their own paper
    assert (await stranger.get(url(p))).status_code == 404
    assert (await stranger.put(url(mine, p))).status_code == 404
    assert (await stranger.delete(url(mine, p))).status_code == 404
    assert (await owner.put(url(p, mine))).status_code == 404

    reader = await pat_client(owner, scopes=("read:papers",))
    assert (await reader.get(url(p))).status_code == 200
    assert (await reader.put(url(p, q))).status_code == 403
    assert (await reader.delete(url(p, q))).status_code == 403
    writer = await pat_client(owner)
    assert (await writer.delete(url(p, q))).status_code == 204


async def test_trash_hides_links_and_restore_brings_them_back(login, resolver):
    _, c = await login("a@example.com")
    p, t = await add(c, "Main paper"), await add(c, "Trashed paper")
    assert (await c.put(url(p, t))).status_code == 200

    assert (await c.delete(f"{API}/papers/{t}")).status_code == 204
    assert await related_ids(c, p) == []  # hidden, but the row stays
    assert await n_links() == 1
    assert (await c.get(url(t))).status_code == 404
    assert (await c.put(url(p, t))).status_code == 404
    assert (await c.put(url(t, p))).status_code == 404
    assert (await c.delete(url(p, t))).status_code == 404

    assert (await c.post(f"{API}/papers/{t}/restore")).status_code == 200
    assert await related_ids(c, p) == [t]
    assert await related_ids(c, t) == [p]

    assert (await c.delete(f"{API}/papers/{t}")).status_code == 204
    assert (await c.delete(f"{API}/papers/{t}/permanent")).status_code == 204
    assert await n_links() == 0
    assert await related_ids(c, p) == []


async def test_merge_moves_links_to_primary(login, resolver):
    _, c = await login("a@example.com")
    primary, dup = await add(c, "Primary paper"), await add(c, "Duplicate paper")
    shared, only_dup = await add(c, "Shared neighbour"), await add(c, "Only the duplicate")
    for a, b in ((primary, dup), (primary, shared), (dup, shared), (dup, only_dup)):
        assert (await c.put(url(a, b))).status_code == 200

    r = await c.post(f"{API}/papers/merge", json={"primary_id": primary, "duplicate_id": dup})
    assert r.status_code == 200, r.text
    assert set(await related_ids(c, primary)) == {shared, only_dup}
    assert await related_ids(c, only_dup) == [primary]
    assert await related_ids(c, shared) == [primary]
    assert await n_links() == 2


async def test_link_concurrent_delete_or_unlink_returns_404(login, resolver, monkeypatch):
    _, c = await login("a@example.com")
    p, q = await add(c, "Paper P"), await add(c, "Paper Q")

    # Concurrent unlink or trash between insert/exists-check and readback must return 404, not 500 (IndexError).
    async def empty_related(*_args, **_kwargs):
        return []

    monkeypatch.setattr(related_api, "_related", empty_related)
    r = await c.put(url(p, q))
    assert r.status_code == 404, r.text
    # Same when the link row already exists and disappears before readback.
    r = await c.put(url(p, q))
    assert r.status_code == 404, r.text


async def test_link_concurrent_integrity_error_returns_404(login, resolver, monkeypatch):
    _, c = await login("a@example.com")
    p, q = await add(c, "Paper P"), await add(c, "Paper Q")

    # Concurrent permanent delete causing an IntegrityError on insert/commit must return 404, not 500.
    def failing_insert(*_args, **_kwargs):
        raise IntegrityError("INSERT", {}, Exception("fk violation"))

    monkeypatch.setattr(related_api, "pg_insert", failing_insert)
    r = await c.put(url(p, q))
    assert r.status_code == 404, r.text


async def test_editor_role_empty_list_cross_workspace_unlink_and_trash_limit(login, resolver, monkeypatch):
    _, owner = await login("rel-owner@example.com")
    _, editor = await login("rel-editor@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Rel Lab"})).json()["id"]
    await join_workspace(owner, editor, ws, "rel-editor@example.com", "editor")

    p1 = await add(owner, "Shared P1", workspace_id=ws)
    p2 = await add(owner, "Shared P2", workspace_id=ws)
    p3 = await add(owner, "Shared P3", workspace_id=ws)
    personal_p = await add(owner, "Personal P")

    # Empty list on unlinked paper
    assert await related_ids(editor, p1) == []

    # Editor can link and unlink in shared workspace
    assert (await editor.put(url(p1, p2))).status_code == 200
    assert await related_ids(editor, p1) == [p2]
    assert (await editor.delete(url(p1, p2))).status_code == 204
    assert await related_ids(editor, p1) == []

    # Self-unlink and cross-workspace unlink both return 404
    assert (await owner.delete(url(p1, p1))).status_code == 404
    assert (await owner.delete(url(p1, personal_p))).status_code == 404

    # Trashed left-hand paper returns 404 on unlink, and trashed neighbor still counts toward MAX_PER_PAPER
    monkeypatch.setattr(related_api, "MAX_PER_PAPER", 1)
    assert (await editor.put(url(p1, p2))).status_code == 200
    assert (await owner.delete(f"{API}/papers/{p2}")).status_code == 204
    assert (await editor.delete(url(p2, p1))).status_code == 404
    assert (await editor.put(url(p1, p3))).status_code == 409
