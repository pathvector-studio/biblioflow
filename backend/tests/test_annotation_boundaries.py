"""Annotation API boundaries not covered by test_annotation_export / test_handwriting_annotation / test_phase4_api.

Covers: nesting depth of ``position`` (a deep one used to be stored and then break every listing with a 500),
PATCH racing DELETE (used to be a 500), client-supplied ids and immutable fields, text/color/shape limits through
the API, PAT scope combinations, and role changes between owner and editor.
"""

import asyncio

import pytest
from pydantic import ValidationError

from app.schemas.annotation import MAX_POSITION_DEPTH, AnnotationCreate, AnnotationPatch
from tests.helpers import join_workspace

API = "/api/v1"
RECT = {"x1": 1, "y1": 1, "x2": 10, "y2": 10, "width": 100, "height": 100, "pageNumber": 1}
BASE = {"kind": "highlight", "page_number": 1, "position": {"boundingRect": RECT, "rects": []}}


def nested_position(depth: int) -> dict:
    """A position whose nesting depth (counting the position object itself as 1) is ``depth``."""
    inner: object = 1
    for _ in range(depth - 1):
        inner = [inner]
    return {"boundingRect": RECT, "deep": inner}


async def add_paper(c, workspace_id=None, title="Boundary paper"):
    body = {"title": title}
    if workspace_id:
        body["workspace_id"] = workspace_id
    r = await c.post(f"{API}/papers/metadata-only", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def create(c, pid, **kw):
    r = await c.post(f"{API}/papers/{pid}/annotations", json={**BASE, **kw})
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------- nesting depth of position
def test_position_depth_limit_in_schema():
    assert nested_position(2)["deep"] == [1]  # the helper counts levels as documented
    AnnotationCreate(**{**BASE, "position": nested_position(MAX_POSITION_DEPTH)})
    AnnotationPatch(position=nested_position(MAX_POSITION_DEPTH))
    for depth in (MAX_POSITION_DEPTH + 1, 255, 10_000):
        # 10 000 levels used to raise RecursionError from json.dumps inside the validator (a 500)
        with pytest.raises(ValidationError):
            AnnotationCreate(**{**BASE, "position": nested_position(depth)})
        with pytest.raises(ValidationError):
            AnnotationPatch(position=nested_position(depth))
    # depth counts objects as well as arrays
    deep_obj: dict = {"leaf": 1}
    for _ in range(MAX_POSITION_DEPTH):
        deep_obj = {"k": deep_obj}
    with pytest.raises(ValidationError):
        AnnotationPatch(position=deep_obj)


async def test_deeply_nested_position_is_not_stored_and_listing_keeps_working(login, resolver):
    _, owner = await login("depth-owner@example.com")
    vu, viewer = await login("depth-viewer@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Depth Lab"})).json()["id"]
    await join_workspace(owner, viewer, ws, vu.email, "viewer")
    pid = await add_paper(owner, ws)
    url = f"{API}/papers/{pid}/annotations"

    ok = await create(owner, pid, position=nested_position(MAX_POSITION_DEPTH))
    # 255 levels used to be committed, after which every GET of this list failed with a 500 for every member
    for depth in (MAX_POSITION_DEPTH + 1, 255):
        r = await owner.post(url, json={**BASE, "position": nested_position(depth)})
        assert r.status_code == 422, (depth, r.status_code)
        r = await owner.patch(f"{API}/annotations/{ok['id']}", json={"position": nested_position(depth)})
        assert r.status_code == 422, (depth, r.status_code)

    for c in (owner, viewer):
        r = await c.get(url)
        assert r.status_code == 200
        assert [a["id"] for a in r.json()] == [ok["id"]]
        assert r.json()[0]["position"] == nested_position(MAX_POSITION_DEPTH)
        assert (await c.get(f"{url}/export")).status_code == 200


# ---------------------------------------------------------------- races
async def test_patch_and_delete_racing_never_500(login, resolver):
    _, c = await login("race@example.com")
    pid = await add_paper(c)
    url = f"{API}/papers/{pid}/annotations"
    for _ in range(5):
        aid = (await create(c, pid))["id"]
        aurl = f"{API}/annotations/{aid}"
        # DELETE first, PATCH right behind it: used to update a deleted row (StaleDataError, 500)
        d, p = await asyncio.gather(c.delete(aurl), c.patch(aurl, json={"comment": "late"}))
        assert d.status_code == 204 and p.status_code in (200, 404), (d.status_code, p.status_code)

        aid = (await create(c, pid))["id"]
        aurl = f"{API}/annotations/{aid}"
        p, d = await asyncio.gather(c.patch(aurl, json={"comment": "early"}), c.delete(aurl))
        assert d.status_code == 204 and p.status_code in (200, 404), (p.status_code, d.status_code)

        aid = (await create(c, pid))["id"]
        aurl = f"{API}/annotations/{aid}"
        # two DELETEs: exactly one wins, the other sees 404
        codes = sorted(r.status_code for r in await asyncio.gather(c.delete(aurl), c.delete(aurl)))
        assert codes == [204, 404]
    assert (await c.get(url)).json() == []


async def test_patch_answers_even_if_the_row_is_deleted_right_after_its_commit(login, resolver, monkeypatch):
    """Deterministic version of the window CI hit: a DELETE waiting on the row lock lands between the PATCH's
    commit and its response. PATCH used to refresh after commit and fail with 500."""
    from sqlalchemy import delete
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.db.session import get_sessionmaker
    from app.models.annotation import Annotation

    _, c = await login("race-window@example.com")
    pid = await add_paper(c)
    ann = await create(c, pid, comment="before")
    armed = {"on": False}
    original_commit = AsyncSession.commit

    async def commit_then_delete(self):
        await original_commit(self)
        if armed["on"]:
            armed["on"] = False
            async with get_sessionmaker()() as other:
                await other.execute(delete(Annotation).where(Annotation.id == ann["id"]))
                await other.commit()

    monkeypatch.setattr(AsyncSession, "commit", commit_then_delete)
    armed["on"] = True
    r = await c.patch(f"{API}/annotations/{ann['id']}", json={"comment": "after"})
    assert r.status_code == 200, r.text
    assert r.json()["comment"] == "after" and r.json()["updated_at"] >= ann["updated_at"]
    assert armed["on"] is False  # the delete did run
    assert (await c.get(f"{API}/papers/{pid}/annotations")).json() == []


# ---------------------------------------------------------------- mass assignment
async def test_client_supplied_ids_and_immutable_fields_are_ignored(login, resolver):
    ua, a = await login("mass-a@example.com")
    ub, b = await login("mass-b@example.com")
    pa = await add_paper(a, title="A's paper")
    pb = await add_paper(b, title="B's paper")
    b_ann = await create(b, pb, content_text="b's")
    other_pa = await add_paper(a, title="A's other paper")

    # create: id / user_id / paper_id in the body do not pick the row, the author, or the paper
    r = await a.post(
        f"{API}/papers/{pa}/annotations",
        json={**BASE, "content_text": "mine", "id": b_ann["id"], "user_id": str(ub.id), "paper_id": pb},
    )
    assert r.status_code == 201, r.text
    mine = r.json()
    assert mine["id"] != b_ann["id"] and mine["user_id"] == str(ua.id) and mine["paper_id"] == pa
    assert [x["content_text"] for x in (await b.get(f"{API}/papers/{pb}/annotations")).json()] == ["b's"]

    # PATCH only changes comment / color / position; the rest is ignored, including a move to another paper
    aurl = f"{API}/annotations/{mine['id']}"
    for target in (pb, other_pa):
        r = await a.patch(
            aurl,
            json={
                "kind": "area", "page_number": 9, "content_text": "rewritten", "paper_id": target,
                "user_id": str(ub.id), "id": b_ann["id"], "created_at": "2000-01-01T00:00:00Z",
            },
        )
        assert r.status_code == 200, r.text
        assert r.json() == mine
    assert (await a.get(f"{API}/papers/{other_pa}/annotations")).json() == []
    assert (await b.get(f"{API}/papers/{pb}/annotations")).json() == [b_ann]
    # an empty PATCH changes nothing, not even updated_at
    r = await a.patch(aurl, json={})
    assert r.status_code == 200 and r.json() == mine


# ---------------------------------------------------------------- input limits through the API
async def test_text_color_and_shape_limits(login, resolver):
    _, c = await login("limits@example.com")
    pid = await add_paper(c)
    url = f"{API}/papers/{pid}/annotations"

    full = await create(c, pid, content_text="t" * 20_000, comment="c" * 20_000)
    assert len(full["content_text"]) == 20_000 and len(full["comment"]) == 20_000
    for field in ("content_text", "comment"):
        assert (await c.post(url, json={**BASE, field: "x" * 20_001})).status_code == 422
    # multi-byte characters count as characters
    assert (await c.post(url, json={**BASE, "comment": "あ" * 20_000})).status_code == 201

    ann = await create(c, pid, comment="keep", color="#AABBCC")
    assert ann["color"] == "#AABBCC"  # stored as given
    assert (await create(c, pid, color=None))["color"] == "#ffe066"  # null on create falls back to the default
    aurl = f"{API}/annotations/{ann['id']}"
    assert (await c.patch(aurl, json={"comment": "y" * 20_000})).status_code == 200
    assert (await c.patch(aurl, json={"comment": "z" * 20_001})).status_code == 422
    for color in ("#aabbcc\n", "#abc", "#aabbccdd", "aabbcc", "#gggggg", " #aabbcc"):
        assert (await c.post(url, json={**BASE, "color": color})).status_code == 422, color
        assert (await c.patch(aurl, json={"color": color})).status_code == 422, color
    for body in (
        {**BASE, "kind": "ink"},
        {**BASE, "kind": None},
        {**BASE, "position": []},
        {**BASE, "position": None},
        {**BASE, "position": "boundingRect"},
        {k: v for k, v in BASE.items() if k != "position"},
        {k: v for k, v in BASE.items() if k != "kind"},
        {**BASE, "page_number": 1.5},
        {**BASE, "page_number": None},
    ):
        assert (await c.post(url, json=body)).status_code == 422, body
    for body in ({"position": []}, {"position": "x"}, {"comment": 5}):
        assert (await c.patch(aurl, json=body)).status_code == 422, body
    assert (await c.patch(aurl, content=b"not json", headers={"Content-Type": "application/json"})).status_code == 422

    after = {x["id"]: x for x in (await c.get(url)).json()}[ann["id"]]
    assert after["comment"] == "y" * 20_000 and after["color"] == "#AABBCC" and after["position"] == BASE["position"]


# ---------------------------------------------------------------- PAT scopes and roles
async def test_pat_scope_combinations(login, pat_client, resolver):
    _, owner = await login("pat-owner@example.com")
    eu, editor = await login("pat-editor@example.com")
    vu, viewer = await login("pat-viewer@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "PAT Lab"})).json()["id"]
    await join_workspace(owner, editor, ws, eu.email, "editor")
    await join_workspace(owner, viewer, ws, vu.email, "viewer")
    pid = await add_paper(owner, ws)
    url = f"{API}/papers/{pid}/annotations"
    by_editor = await create(editor, pid, content_text="by editor")

    # write without read: may write, may not read the list or the preview
    wo = await pat_client(editor, scopes=("write:papers",))
    assert (await wo.get(url)).status_code == 403
    assert (await wo.get(f"{url}/export")).status_code == 403
    own = (await wo.post(url, json=BASE)).json()
    assert (await wo.patch(f"{API}/annotations/{own['id']}", json={"comment": "via pat"})).status_code == 200
    r = await wo.post(f"{url}/export-to-notes", json={"author": "me"})
    assert r.status_code == 200 and r.json()["appended"] is True and r.json()["count"] == 2  # by_editor + own

    # use:ai alone grants nothing here
    ai = await pat_client(editor, scopes=("use:ai",))
    assert (await ai.get(url)).status_code == 403
    assert (await ai.post(url, json=BASE)).status_code == 403
    assert (await ai.patch(f"{API}/annotations/{own['id']}", json={"comment": "x"})).status_code == 403
    assert (await ai.delete(f"{API}/annotations/{own['id']}")).status_code == 403

    # a viewer's token with every scope is still a viewer
    vp = await pat_client(viewer, scopes=("read:papers", "write:papers", "use:ai"))
    assert (await vp.get(url)).status_code == 200
    assert (await vp.post(url, json=BASE)).status_code == 404
    assert (await vp.patch(f"{API}/annotations/{by_editor['id']}", json={"comment": "x"})).status_code == 403
    assert (await vp.delete(f"{API}/annotations/{by_editor['id']}")).status_code == 403
    assert (await vp.post(f"{url}/export-to-notes", json={})).status_code == 404

    # the owner's token may moderate another member's annotation, as the session can
    op = await pat_client(owner, scopes=("write:papers",))
    r = await op.patch(f"{API}/annotations/{by_editor['id']}", json={"comment": "moderated"})
    assert r.status_code == 200 and r.json()["user_id"] == str(eu.id)  # the author does not change
    assert (await op.delete(f"{API}/annotations/{by_editor['id']}")).status_code == 204
    assert [x["id"] for x in (await owner.get(url)).json()] == [own["id"]]


async def test_owner_rights_follow_role_changes(login, resolver):
    ua, a = await login("role-a@example.com")
    ub, b = await login("role-b@example.com")
    ws = (await a.post(f"{API}/workspaces", json={"name": "Role Lab"})).json()["id"]
    await join_workspace(a, b, ws, ub.email, "editor")
    pid = await add_paper(a, ws)
    by_a = await create(a, pid, content_text="by a")
    by_b = await create(b, pid, content_text="by b")

    # an editor cannot touch the owner's annotation until promoted
    assert (await b.patch(f"{API}/annotations/{by_a['id']}", json={"comment": "x"})).status_code == 403
    r = await a.patch(f"{API}/workspaces/{ws}/members/{ub.id}", json={"role": "owner"})
    assert r.status_code == 200, r.text
    assert (await b.patch(f"{API}/annotations/{by_a['id']}", json={"comment": "by new owner"})).status_code == 200

    # the original owner, demoted to editor, keeps their own annotations but loses moderation
    r = await b.patch(f"{API}/workspaces/{ws}/members/{ua.id}", json={"role": "editor"})
    assert r.status_code == 200, r.text
    assert (await a.patch(f"{API}/annotations/{by_b['id']}", json={"comment": "x"})).status_code == 403
    assert (await a.delete(f"{API}/annotations/{by_b['id']}")).status_code == 403
    assert (await a.patch(f"{API}/annotations/{by_a['id']}", json={"comment": "still mine"})).status_code == 200
    assert (await a.delete(f"{API}/annotations/{by_a['id']}")).status_code == 204
    assert [x["comment"] for x in (await b.get(f"{API}/papers/{pid}/annotations")).json()] == [None]
