"""Boundary tests for the collections API (``app/api/v1/collections.py``) that test_notes_tags_boundaries.py and
test_phase4_api.py do not cover: malformed ids and bodies, character-vs-byte name limits, ignored fields,
parents in another workspace the caller can also see, PAT scope combinations, role per workspace, list order,
deleted collections, and races (cross moves, delete vs. patch / create-under)."""
import asyncio
import uuid

from tests.helpers import join_workspace

API = "/api/v1"


async def personal_ws(c) -> str:
    return next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


async def new_ws(owner, name="Lab", **members) -> str:
    ws = (await owner.post(f"{API}/workspaces", json={"name": name})).json()["id"]
    for email, (client, role) in members.items():
        await join_workspace(owner, client, ws, email, role)
    return ws


async def new_collection(c, ws, name, parent=None) -> str:
    r = await c.post(f"{API}/collections", json={"workspace_id": ws, "name": name, "parent_id": parent})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def collections(c, ws) -> dict[str, dict]:
    r = await c.get(f"{API}/collections", params={"workspace_id": ws})
    assert r.status_code == 200, r.text
    return {x["id"]: x for x in r.json()}


async def add(c, title, **kw) -> str:
    r = await c.post(f"{API}/papers/metadata-only", json={"title": title, **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ---------------------------------------------------------------- malformed input
async def test_malformed_ids_and_bodies_are_422_and_unknown_ids_404(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    cid = await new_collection(c, ws, "C")

    assert (await c.get(f"{API}/collections")).status_code == 422  # workspace_id is required
    assert (await c.get(f"{API}/collections", params={"workspace_id": "not-a-uuid"})).status_code == 422
    assert (await c.get(f"{API}/collections", params={"workspace_id": str(uuid.uuid4())})).status_code == 404
    for bad in ("not-a-uuid", "1", "%00"):  # ("..": the client normalises the path)
        assert (await c.patch(f"{API}/collections/{bad}", json={"name": "x"})).status_code == 422
        assert (await c.delete(f"{API}/collections/{bad}")).status_code == 422
    unknown = str(uuid.uuid4())
    assert (await c.patch(f"{API}/collections/{unknown}", json={"name": "x"})).status_code == 404
    assert (await c.delete(f"{API}/collections/{unknown}")).status_code == 404

    bad_creates = [
        {"name": "x"},  # no workspace_id
        {"workspace_id": ws},  # no name
        {"workspace_id": "not-a-uuid", "name": "x"},
        {"workspace_id": ws, "name": 123},
        {"workspace_id": ws, "name": ["x"]},
        {"workspace_id": ws, "name": {"x": 1}},
        {"workspace_id": ws, "name": "x", "parent_id": "not-a-uuid"},
        {"workspace_id": ws, "name": "x", "parent_id": 1},
    ]
    for body in bad_creates:
        r = await c.post(f"{API}/collections", json=body)
        assert r.status_code == 422, (body, r.text)
    assert (await c.post(f"{API}/collections", json=[{"workspace_id": ws, "name": "x"}])).status_code == 422
    r = await c.post(f"{API}/collections", content=b"{not json", headers={"Content-Type": "application/json"})
    assert r.status_code == 422
    # a well-formed workspace id the caller is not a member of is a 404, not a 422
    assert (await c.post(f"{API}/collections", json={"workspace_id": str(uuid.uuid4()), "name": "x"})).status_code == 404

    for body in ({"name": 1}, {"name": ["x"]}, {"parent_id": "not-a-uuid"}, {"parent_id": 0}):
        r = await c.patch(f"{API}/collections/{cid}", json=body)
        assert r.status_code == 422, (body, r.text)
    assert (await c.patch(f"{API}/collections/{cid}", json=["x"])).status_code == 422
    assert list((await collections(c, ws)).values())[0]["name"] == "C"
    assert len(await collections(c, ws)) == 1


async def test_name_limit_counts_characters_and_unicode_whitespace(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    # 200 characters of 4 bytes each fit (the column is VARCHAR(200) in characters); 201 do not
    r = await c.post(f"{API}/collections", json={"workspace_id": ws, "name": "🚀" * 200})
    assert r.status_code == 201 and r.json()["name"] == "🚀" * 200
    assert (await c.post(f"{API}/collections", json={"workspace_id": ws, "name": "🚀" * 201})).status_code == 422
    big = "日" * 200
    cid = await new_collection(c, ws, "short")
    r = await c.patch(f"{API}/collections/{cid}", json={"name": big})
    assert r.status_code == 200 and r.json()["name"] == big

    # str.strip() also removes Unicode spaces (no-break space, ideographic space, ...)
    r = await c.post(f"{API}/collections", json={"workspace_id": ws, "name": " 　x "})
    assert r.status_code == 201 and r.json()["name"] == "x"
    for blank in (" ", "　　", " ", "  \t"):
        r = await c.post(f"{API}/collections", json={"workspace_id": ws, "name": blank})
        assert r.status_code == 422, (repr(blank), r.text)
    # zero-width characters are not whitespace: stored as given (current behaviour)
    r = await c.post(f"{API}/collections", json={"workspace_id": ws, "name": "​"})
    assert r.status_code == 201 and r.json()["name"] == "​"


# ---------------------------------------------------------------- names
async def test_top_level_and_case_variant_names_current_behaviour(login, resolver):
    """Records today's behaviour only; whether top-level names should be unique is an open decision.

    The unique constraint is (workspace_id, parent_id, name) and PostgreSQL treats NULL parents as distinct, so
    two top-level collections may share a name. Uniqueness is case-sensitive."""
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    first = await new_collection(c, ws, "Same")
    second = await new_collection(c, ws, "Same")
    other = await new_collection(c, ws, "Other")
    assert (await c.patch(f"{API}/collections/{other}", json={"name": "Same"})).status_code == 200
    parent = await new_collection(c, ws, "Parent")
    child = await new_collection(c, ws, "Same", parent)
    assert (await c.patch(f"{API}/collections/{child}", json={"parent_id": None})).status_code == 200
    names = [x["name"] for x in (await collections(c, ws)).values()]
    assert sorted(names) == ["Parent", "Same", "Same", "Same", "Same"]
    assert first != second

    # under a parent: case variants are different names, an exact repeat is 409
    under = await new_collection(c, ws, "Case", parent)
    await new_collection(c, ws, "case", parent)
    await new_collection(c, ws, "CASE", parent)
    assert (await c.post(f"{API}/collections", json={"workspace_id": ws, "name": "Case", "parent_id": parent})).status_code == 409
    assert (await c.patch(f"{API}/collections/{under}", json={"name": "case"})).status_code == 409


async def test_noop_patches_succeed_and_do_not_conflict_with_themselves(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    parent = await new_collection(c, ws, "P")
    cid = await new_collection(c, ws, "Child", parent)
    root = await new_collection(c, ws, "Root")
    for body in ({"name": "Child"}, {"name": "  Child  "}, {"parent_id": parent}, {"name": "Child", "parent_id": parent}):
        r = await c.patch(f"{API}/collections/{cid}", json=body)
        assert r.status_code == 200, (body, r.text)
        assert (r.json()["name"], r.json()["parent_id"]) == ("Child", parent)
    r = await c.patch(f"{API}/collections/{root}", json={"parent_id": None})
    assert r.status_code == 200 and r.json()["parent_id"] is None
    # rename and move in one request: both apply
    r = await c.patch(f"{API}/collections/{cid}", json={"name": "Moved", "parent_id": root})
    assert r.status_code == 200 and (r.json()["name"], r.json()["parent_id"]) == ("Moved", root)


async def test_list_is_sorted_case_insensitively_and_counts_only_live_papers(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    for name in ("beta", "Gamma", "Alpha", "delta"):
        await new_collection(c, ws, name)
    await new_collection(c, ws, "alpha", await new_collection(c, ws, "Holder"))  # nesting does not affect the order
    r = await c.get(f"{API}/collections", params={"workspace_id": ws})
    # ORDER BY lower(name), name: case does not split the list (the tie order of Alpha/alpha follows the collation)
    names = [x["name"] for x in r.json()]
    assert [n.lower() for n in names] == ["alpha", "alpha", "beta", "delta", "gamma", "holder"]
    assert set(r.json()[0]) == {"id", "workspace_id", "name", "parent_id", "paper_count", "created_at", "updated_at"}

    # the PATCH response counts like the list: papers in the trash are left out
    col = next(x["id"] for x in r.json() if x["name"] == "beta")
    p1, p2 = await add(c, "One"), await add(c, "Two")
    for pid in (p1, p2):
        assert (await c.patch(f"{API}/papers/{pid}", json={"collection_ids": [col]})).status_code == 200
    assert (await c.delete(f"{API}/papers/{p2}")).status_code == 204
    r = await c.patch(f"{API}/collections/{col}", json={"name": "beta 2"})
    assert r.status_code == 200 and r.json()["paper_count"] == 1
    assert (await collections(c, ws))[col]["paper_count"] == 1


# ---------------------------------------------------------------- ignored fields / workspace boundary
async def test_patch_ignores_workspace_id_and_read_only_fields(login, resolver):
    _, a = await login("a@example.com")
    own = await personal_ws(a)
    lab = await new_ws(a)
    cid = await new_collection(a, own, "Mine")
    other_id = str(uuid.uuid4())
    r = await a.patch(
        f"{API}/collections/{cid}",
        json={"workspace_id": lab, "id": other_id, "paper_count": 99, "created_at": "2000-01-01T00:00:00Z"},
    )
    assert r.status_code == 200, r.text
    assert (r.json()["id"], r.json()["workspace_id"], r.json()["paper_count"]) == (cid, own, 0)
    assert r.json()["created_at"] != "2000-01-01T00:00:00Z"
    assert set(await collections(a, own)) == {cid}
    assert await collections(a, lab) == {}

    # POST: an "id" in the body is not used
    r = await a.post(f"{API}/collections", json={"workspace_id": own, "name": "N", "id": other_id, "paper_count": 5})
    assert r.status_code == 201 and r.json()["id"] != other_id and r.json()["paper_count"] == 0


async def test_parent_must_be_in_the_same_workspace_even_if_the_caller_sees_both(login, resolver):
    _, a = await login("a@example.com")
    own = await personal_ws(a)
    lab = await new_ws(a)
    mine = await new_collection(a, own, "Mine")
    lab_col = await new_collection(a, lab, "Lab col")

    r = await a.post(f"{API}/collections", json={"workspace_id": own, "name": "x", "parent_id": lab_col})
    assert r.status_code == 404
    r = await a.post(f"{API}/collections", json={"workspace_id": lab, "name": "x", "parent_id": mine})
    assert r.status_code == 404
    assert (await a.patch(f"{API}/collections/{mine}", json={"parent_id": lab_col})).status_code == 404
    assert (await a.patch(f"{API}/collections/{lab_col}", json={"parent_id": mine})).status_code == 404
    # a refused move with a rename in the same body changes nothing
    assert (await a.patch(f"{API}/collections/{mine}", json={"name": "Renamed", "parent_id": lab_col})).status_code == 404
    assert [(x["name"], x["parent_id"]) for x in (await collections(a, own)).values()] == [("Mine", None)]
    assert [(x["name"], x["parent_id"]) for x in (await collections(a, lab)).values()] == [("Lab col", None)]


async def test_role_is_checked_per_workspace_of_the_collection(login, resolver):
    _, a = await login("a@example.com")
    um, m = await login("m@example.com")
    edit_ws = await new_ws(a, "Edit", **{"m@example.com": (m, "editor")})
    view_ws = await new_ws(a, "View", **{"m@example.com": (m, "viewer")})
    editable = await new_collection(a, edit_ws, "E")
    viewable = await new_collection(a, view_ws, "V")

    # m edits in one workspace; being an editor there gives nothing in the other
    assert (await m.patch(f"{API}/collections/{editable}", json={"name": "E2"})).status_code == 200
    assert (await m.patch(f"{API}/collections/{viewable}", json={"name": "V2"})).status_code == 404
    assert (await m.delete(f"{API}/collections/{viewable}")).status_code == 404
    assert (await m.post(f"{API}/collections", json={"workspace_id": view_ws, "name": "n"})).status_code == 404
    assert (await m.post(f"{API}/collections", json={"workspace_id": edit_ws, "name": "n", "parent_id": viewable})).status_code == 404
    assert set(await collections(m, view_ws)) == {viewable}
    assert (await collections(a, view_ws))[viewable]["name"] == "V"

    # demoted to viewer: the next write is refused at once
    r = await a.patch(f"{API}/workspaces/{edit_ws}/members/{um.id}", json={"role": "viewer"})
    assert r.status_code == 200, r.text
    assert (await m.patch(f"{API}/collections/{editable}", json={"name": "E3"})).status_code == 404
    assert (await collections(m, edit_ws))[editable]["name"] == "E2"


async def test_pat_scope_combinations(login, pat_client, resolver):
    _, a = await login("a@example.com")
    _, v = await login("v@example.com")
    lab = await new_ws(a, **{"v@example.com": (v, "viewer")})
    col = await new_collection(a, lab, "Lab col")

    ro = await pat_client(a, scopes=("read:papers",))
    assert (await ro.get(f"{API}/collections", params={"workspace_id": lab})).status_code == 200
    assert (await ro.patch(f"{API}/collections/{col}", json={"name": "ro"})).status_code == 403

    wo = await pat_client(a, scopes=("write:papers",))
    assert (await wo.get(f"{API}/collections", params={"workspace_id": lab})).status_code == 403
    r = await wo.post(f"{API}/collections", json={"workspace_id": lab, "name": "by token", "parent_id": col})
    assert r.status_code == 201, r.text
    sub = r.json()["id"]
    assert (await wo.patch(f"{API}/collections/{sub}", json={"name": "renamed by token"})).status_code == 200
    assert (await wo.delete(f"{API}/collections/{sub}")).status_code == 204

    # PAT writes are not subject to the cookie Origin check, but the role still applies
    v_rw = await pat_client(v)
    assert (await v_rw.get(f"{API}/collections", params={"workspace_id": lab})).status_code == 200
    assert (await v_rw.post(f"{API}/collections", json={"workspace_id": lab, "name": "v"})).status_code == 404
    assert (await v_rw.patch(f"{API}/collections/{col}", json={"name": "v"})).status_code == 404
    assert (await v_rw.delete(f"{API}/collections/{col}")).status_code == 404
    assert set(await collections(a, lab)) == {col}


# ---------------------------------------------------------------- deleted collections
async def test_a_deleted_collection_and_its_subtree_are_gone_everywhere(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    top = await new_collection(c, ws, "Top")
    mid = await new_collection(c, ws, "Mid", top)
    leaf = await new_collection(c, ws, "Leaf", mid)
    keep = await new_collection(c, ws, "Keep")
    pid = await add(c, "P")
    assert (await c.patch(f"{API}/papers/{pid}", json={"collection_ids": [leaf, keep]})).status_code == 200

    assert (await c.delete(f"{API}/collections/{top}")).status_code == 204
    for gone in (top, mid, leaf):
        assert (await c.delete(f"{API}/collections/{gone}")).status_code == 404
        assert (await c.patch(f"{API}/collections/{gone}", json={"name": "back"})).status_code == 404
        r = await c.post(f"{API}/collections", json={"workspace_id": ws, "name": "orphan", "parent_id": gone})
        assert r.status_code == 404
        assert (await c.patch(f"{API}/collections/{keep}", json={"parent_id": gone})).status_code == 404
        # linking a paper to it is refused like any unknown id
        assert (await c.patch(f"{API}/papers/{pid}", json={"collection_ids": [gone]})).status_code == 422
        r = await c.get(f"{API}/papers/light", params={"collection_id": gone})
        assert r.status_code == 200 and r.json() == []
    assert set(await collections(c, ws)) == {keep}
    assert (await c.get(f"{API}/papers/{pid}")).json()["collection_ids"] == [keep]


# ---------------------------------------------------------------- races
async def test_concurrent_cross_moves_cannot_form_a_cycle(login, resolver):
    """Moving A under B while B moves under A: each request used to check the tree before the other committed,
    so both succeeded and left a cycle (A -> B -> A) that no request could break."""
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    for i in range(5):
        a = await new_collection(c, ws, f"A{i}")
        b = await new_collection(c, ws, f"B{i}")
        ra, rb = await asyncio.gather(
            c.patch(f"{API}/collections/{a}", json={"parent_id": b}),
            c.patch(f"{API}/collections/{b}", json={"parent_id": a}),
        )
        assert sorted((ra.status_code, rb.status_code)) == [200, 422], (ra.text, rb.text)
        cols = await collections(c, ws)
        assert [cols[a]["parent_id"], cols[b]["parent_id"]].count(None) == 1


async def test_parent_check_terminates_on_a_cycle_already_in_the_table(login, resolver):
    """A cycle left by the old race (or by hand) must not make the parent check loop forever."""
    from sqlalchemy import update

    from app.db.session import get_sessionmaker
    from app.models.collection import Collection

    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    a = await new_collection(c, ws, "A")
    b = await new_collection(c, ws, "B", a)
    other = await new_collection(c, ws, "Other")
    async with get_sessionmaker()() as db:
        await db.execute(update(Collection).where(Collection.id == uuid.UUID(a)).values(parent_id=uuid.UUID(b)))
        await db.commit()

    r = await asyncio.wait_for(c.patch(f"{API}/collections/{other}", json={"parent_id": a}), timeout=15)
    assert r.status_code == 200 and r.json()["parent_id"] == a
    r = await asyncio.wait_for(
        c.post(f"{API}/collections", json={"workspace_id": ws, "name": "new", "parent_id": b}), timeout=15
    )
    assert r.status_code == 201
    # moving a cycle member under its own descendant is still refused
    r = await asyncio.wait_for(c.patch(f"{API}/collections/{a}", json={"parent_id": other}), timeout=15)
    assert r.status_code == 422
    # and the cycle can be removed by deleting one of its members
    assert (await c.delete(f"{API}/collections/{a}")).status_code == 204
    assert await collections(c, ws) == {}


async def test_patch_and_delete_racing_never_500(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    for i in range(5):
        cid = await new_collection(c, ws, f"D{i}")
        url = f"{API}/collections/{cid}"
        d, p = await asyncio.gather(c.delete(url), c.patch(url, json={"name": f"late {i}"}))
        assert d.status_code == 204 and p.status_code in (200, 404), (d.status_code, p.text)

        cid = await new_collection(c, ws, f"E{i}")
        url = f"{API}/collections/{cid}"
        p, d = await asyncio.gather(c.patch(url, json={"name": f"early {i}"}), c.delete(url))
        assert d.status_code == 204 and p.status_code in (200, 404), (p.text, d.status_code)

        cid = await new_collection(c, ws, f"F{i}")
        url = f"{API}/collections/{cid}"
        codes = sorted(r.status_code for r in await asyncio.gather(c.delete(url), c.delete(url)))
        assert codes == [204, 404], codes
    assert await collections(c, ws) == {}


async def test_patch_answers_even_if_the_row_is_deleted_right_after_its_commit(login, resolver, monkeypatch):
    """Deterministic version of a DELETE that waited on the row lock and lands between the PATCH's commit and its
    response: the PATCH used to refresh after commit and fail with 500."""
    from sqlalchemy import delete
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.db.session import get_sessionmaker
    from app.models.collection import Collection

    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    cid = await new_collection(c, ws, "Before")
    armed = {"on": False}
    original_commit = AsyncSession.commit

    async def commit_then_delete(self):
        await original_commit(self)
        if armed["on"]:
            armed["on"] = False
            async with get_sessionmaker()() as other:
                await other.execute(delete(Collection).where(Collection.id == uuid.UUID(cid)))
                await other.commit()

    monkeypatch.setattr(AsyncSession, "commit", commit_then_delete)
    armed["on"] = True
    r = await c.patch(f"{API}/collections/{cid}", json={"name": "After"})
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "After" and r.json()["paper_count"] == 0
    assert armed["on"] is False
    assert await collections(c, ws) == {}


async def test_create_under_a_parent_deleted_at_the_same_time(login, resolver):
    """Creating a child while its parent is deleted: never a 500, never the misleading 409 "name already in use"
    from the foreign key, and never a child whose parent is gone."""
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    for i in range(5):
        parent = await new_collection(c, ws, f"P{i}")
        body = {"workspace_id": ws, "name": "child", "parent_id": parent}
        d, p = await asyncio.gather(c.delete(f"{API}/collections/{parent}"), c.post(f"{API}/collections", json=body))
        assert d.status_code == 204 and p.status_code in (201, 404), (d.status_code, p.text)

        parent = await new_collection(c, ws, f"Q{i}")
        body = {"workspace_id": ws, "name": "child", "parent_id": parent}
        p, d = await asyncio.gather(c.post(f"{API}/collections", json=body), c.delete(f"{API}/collections/{parent}"))
        assert d.status_code == 204 and p.status_code in (201, 404), (p.text, d.status_code)
    assert await collections(c, ws) == {}


async def test_concurrent_sibling_creates_with_the_same_name(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    parent = await new_collection(c, ws, "P")
    body = {"workspace_id": ws, "name": "Twin", "parent_id": parent}
    rs = await asyncio.gather(*(c.post(f"{API}/collections", json=body) for _ in range(3)))
    assert sorted(r.status_code for r in rs) == [201, 409, 409]
    assert [x["name"] for x in (await collections(c, ws)).values()].count("Twin") == 1
