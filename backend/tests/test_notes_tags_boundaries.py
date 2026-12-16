"""Boundary tests for notes, tags and collections: blank / huge / special-character values, tag name
normalisation and dedupe, collection hierarchy and cycles, cross-workspace links, viewer rights and papers in
the trash."""
import uuid

from tests.helpers import join_workspace

API = "/api/v1"
NUL = "\x00"
MAX_NOTES = 500_000


async def personal_ws(c) -> str:
    return next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


async def add(c, title, **kw) -> str:
    r = await c.post(f"{API}/papers/metadata-only", json={"title": title, **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def shared_ws(owner, **members) -> str:
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    for email, (client, role) in members.items():
        await join_workspace(owner, client, ws, email, role)
    return ws


async def detail(c, pid) -> dict:
    r = await c.get(f"{API}/papers/{pid}")
    assert r.status_code == 200, r.text
    return r.json()


async def light_ids(c, **params) -> list[str]:
    r = await c.get(f"{API}/papers/light", params=params)
    assert r.status_code == 200, r.text
    return sorted(p["id"] for p in r.json())


async def tag_counts(c, ws) -> dict[str, int]:
    r = await c.get(f"{API}/tags", params={"workspace_id": ws})
    assert r.status_code == 200, r.text
    return {t["name"]: t["paper_count"] for t in r.json()}


async def new_collection(c, ws, name, parent=None) -> str:
    r = await c.post(f"{API}/collections", json={"workspace_id": ws, "name": name, "parent_id": parent})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def collections(c, ws) -> dict[str, dict]:
    r = await c.get(f"{API}/collections", params={"workspace_id": ws})
    assert r.status_code == 200, r.text
    return {x["id"]: x for x in r.json()}


# ---------------------------------------------------------------- tags
async def test_tag_names_collapse_whitespace_and_reuse_existing_case(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    p1 = await add(c, "First", tags=["Machine Learning"])
    p2 = await add(c, "Second")

    r = await c.patch(
        f"{API}/papers/{p2}",
        json={"tags": ["machine   learning", "MACHINE LEARNING", "\t日本語 ", "", "   ", "a/b", "../x", "<b>x</b>"]},
    )
    assert r.status_code == 200, r.text
    # blank names are dropped; the case-insensitive duplicate reuses the tag that already exists in the workspace
    assert sorted(r.json()["tags"]) == sorted(["Machine Learning", "日本語", "a/b", "../x", "<b>x</b>"])
    counts = await tag_counts(c, ws)
    assert counts == {"Machine Learning": 2, "日本語": 1, "a/b": 1, "../x": 1, "<b>x</b>": 1}

    # the list filter matches the stored (collapsed, case-folded) name
    assert await light_ids(c, tag="machine   LEARNING") == sorted([p1, p2])
    assert await light_ids(c, tag=" 日本語\t") == [p2]
    assert await light_ids(c, tag="../x") == [p2]
    assert await light_ids(c, tag="   ") == []  # a blank tag filter matches nothing (it is not dropped)
    assert await light_ids(c, tag="Machine") == []  # exact name, not a prefix


async def test_tag_count_and_length_limits(login, resolver):
    _, c = await login("a@example.com")
    pid = await add(c, "P")
    thirty = [f"t{i:02d}" for i in range(30)]
    r = await c.patch(f"{API}/papers/{pid}", json={"tags": thirty})
    assert r.status_code == 200 and sorted(r.json()["tags"]) == thirty
    longest = "x" * 100
    r = await c.patch(f"{API}/papers/{pid}", json={"tags": [longest]})
    assert r.status_code == 200 and r.json()["tags"] == [longest]

    # the raw list is checked before dedupe: 31 entries are rejected even if they collapse to fewer
    assert (await c.patch(f"{API}/papers/{pid}", json={"tags": ["same"] * 31})).status_code == 422
    assert (await c.patch(f"{API}/papers/{pid}", json={"tags": ["y" * 101]})).status_code == 422
    assert (await c.post(f"{API}/papers/metadata-only", json={"title": "Q", "tags": ["z" * 101]})).status_code == 422
    assert (await detail(c, pid))["tags"] == [longest]


async def test_nul_in_tags_is_rejected_not_a_server_error(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    pid = await add(c, "P", tags=["keep"])
    bad = f"a{NUL}b"
    assert (await c.patch(f"{API}/papers/{pid}", json={"tags": [bad]})).status_code == 422
    assert (await c.post(f"{API}/papers/metadata-only", json={"title": "Q", "tags": [bad]})).status_code == 422
    assert (await detail(c, pid))["tags"] == ["keep"]
    assert await tag_counts(c, ws) == {"keep": 1}
    # filters: NUL can never be part of a stored name, so it simply finds nothing
    assert await light_ids(c, tag=bad) == []
    r = await c.get(f"{API}/export", params={"format": "bibtex", "tag": bad})
    assert r.status_code == 200


async def test_tags_are_per_workspace_and_need_editor(login, make_client, pat_client, resolver):
    _, a = await login("a@example.com")
    _, v = await login("v@example.com")
    _, e = await login("e@example.com")
    _, o = await login("o@example.com")
    own = await personal_ws(a)
    lab = await shared_ws(a, **{"v@example.com": (v, "viewer"), "e@example.com": (e, "editor")})
    mine = await add(a, "Mine", tags=["shared-name"])
    theirs = await add(a, "Lab paper", workspace_id=lab, tags=["Shared-Name"])

    # the same name in two workspaces is two tags; each list counts only its own papers
    assert await tag_counts(a, own) == {"shared-name": 1}
    assert await tag_counts(a, lab) == {"Shared-Name": 1}
    assert await tag_counts(v, lab) == {"Shared-Name": 1}
    assert (await o.get(f"{API}/tags", params={"workspace_id": lab})).status_code == 404
    assert (await v.get(f"{API}/tags", params={"workspace_id": own})).status_code == 404

    # viewer and outsider cannot change tags (404, the paper is not revealed); editor can
    assert (await v.patch(f"{API}/papers/{theirs}", json={"tags": ["x"]})).status_code == 404
    assert (await o.patch(f"{API}/papers/{theirs}", json={"tags": ["x"]})).status_code == 404
    assert (await e.patch(f"{API}/papers/{mine}", json={"tags": ["x"]})).status_code == 404
    ro = await pat_client(a, scopes=("read:papers",))
    assert (await ro.patch(f"{API}/papers/{theirs}", json={"tags": ["x"]})).status_code == 403
    r = await e.patch(f"{API}/papers/{theirs}", json={"tags": ["SHARED-NAME", "by editor"]})
    assert r.status_code == 200 and sorted(r.json()["tags"]) == ["Shared-Name", "by editor"]
    assert await tag_counts(a, own) == {"shared-name": 1}  # untouched
    assert await tag_counts(a, lab) == {"Shared-Name": 1, "by editor": 1}

    # the tag filter never leaks another workspace's papers
    assert await light_ids(o, tag="shared-name") == []
    assert await light_ids(v, tag="shared-name") == [theirs]


async def test_trashed_paper_tags_cannot_change(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    pid = await add(c, "P", tags=["before"])
    assert (await c.delete(f"{API}/papers/{pid}")).status_code == 204
    assert (await c.patch(f"{API}/papers/{pid}", json={"tags": ["after"]})).status_code == 404
    assert await tag_counts(c, ws) == {"before": 0}
    assert (await c.post(f"{API}/papers/{pid}/restore")).status_code == 200
    assert (await detail(c, pid))["tags"] == ["before"]
    assert await tag_counts(c, ws) == {"before": 1}


# ---------------------------------------------------------------- collection names
async def test_collection_names_are_stripped_and_checked(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)

    r = await c.post(f"{API}/collections", json={"workspace_id": ws, "name": "  Spaced   name  "})
    assert r.status_code == 201 and r.json()["name"] == "Spaced   name"  # ends stripped, inside kept
    cid = r.json()["id"]
    for name in ("", "   ", "\t\n", f"a{NUL}b", "n" * 201):
        r = await c.post(f"{API}/collections", json={"workspace_id": ws, "name": name})
        assert r.status_code == 422, (name, r.text)
        r = await c.patch(f"{API}/collections/{cid}", json={"name": name})
        assert r.status_code == 422, (name, r.text)
    assert [x["name"] for x in (await collections(c, ws)).values()] == ["Spaced   name"]

    # stored literally, never used as a path
    for name in ("n" * 200, "../../etc/passwd", "a/b\\c", "<script>x</script>", "日本語 🚀", "  " + "m" * 200 + "  "):
        r = await c.post(f"{API}/collections", json={"workspace_id": ws, "name": name, "parent_id": cid})
        assert r.status_code == 201, (name, r.text)
        assert r.json()["name"] == name.strip()

    # PATCH with an explicit null name or an empty body changes nothing
    for body in ({}, {"name": None}):
        r = await c.patch(f"{API}/collections/{cid}", json=body)
        assert r.status_code == 200 and r.json()["name"] == "Spaced   name" and r.json()["parent_id"] is None


async def test_sibling_collection_names_are_unique(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    p1 = await new_collection(c, ws, "P1")
    p2 = await new_collection(c, ws, "P2")
    a = await new_collection(c, ws, "Same", p1)
    await new_collection(c, ws, "Same", p2)  # the same name under another parent is fine
    other = await new_collection(c, ws, "Other", p1)

    r = await c.post(f"{API}/collections", json={"workspace_id": ws, "name": " Same ", "parent_id": p1})
    assert r.status_code == 409
    assert (await c.patch(f"{API}/collections/{other}", json={"name": "Same"})).status_code == 409
    assert (await c.patch(f"{API}/collections/{a}", json={"parent_id": p2})).status_code == 409  # P2 has a "Same"
    cols = await collections(c, ws)
    assert cols[other]["name"] == "Other" and cols[a]["parent_id"] == p1


# ---------------------------------------------------------------- collection hierarchy
async def test_collection_hierarchy_moves_cycles_and_cascade(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    chain = [await new_collection(c, ws, "L0")]
    for i in range(1, 5):
        chain.append(await new_collection(c, ws, f"L{i}", chain[-1]))
    side = await new_collection(c, ws, "Side")

    # moving any node under itself or any descendant is refused
    for i, node in enumerate(chain):
        for below in chain[i:]:
            r = await c.patch(f"{API}/collections/{node}", json={"parent_id": below})
            assert r.status_code == 422, (i, r.text)
    cols = await collections(c, ws)
    assert [cols[n]["parent_id"] for n in chain] == [None, *chain[:-1]]

    # unknown parent / parent from another workspace -> 404
    _, o = await login("o@example.com")
    foreign = await new_collection(o, await personal_ws(o), "Foreign")
    for parent in (str(uuid.uuid4()), foreign):
        assert (await c.patch(f"{API}/collections/{side}", json={"parent_id": parent})).status_code == 404
        r = await c.post(f"{API}/collections", json={"workspace_id": ws, "name": "x", "parent_id": parent})
        assert r.status_code == 404

    # a legal move (subtree under a sibling), then back to the root
    r = await c.patch(f"{API}/collections/{chain[2]}", json={"parent_id": side})
    assert r.status_code == 200 and r.json()["parent_id"] == side
    r = await c.patch(f"{API}/collections/{chain[2]}", json={"parent_id": None})
    assert r.status_code == 200 and r.json()["parent_id"] is None

    # deleting a node removes its subtree and the links to it; the papers stay
    pid = await add(c, "Linked")
    r = await c.patch(f"{API}/papers/{pid}", json={"collection_ids": [chain[3], chain[4], chain[0]]})
    assert r.status_code == 200
    assert (await c.delete(f"{API}/collections/{chain[2]}")).status_code == 204
    left = await collections(c, ws)
    assert set(left) == {chain[0], chain[1], side}
    assert (await detail(c, pid))["collection_ids"] == [chain[0]]
    assert await light_ids(c, collection_id=chain[3]) == []


async def test_paper_collection_links_dedupe_and_limits(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    col = await new_collection(c, ws, "C")
    pid = await add(c, "P")

    r = await c.patch(f"{API}/papers/{pid}", json={"collection_ids": [col, col, col]})
    assert r.status_code == 200 and r.json()["collection_ids"] == [col]
    assert (await collections(c, ws))[col]["paper_count"] == 1

    too_many = [col] + [str(uuid.uuid4()) for _ in range(200)]
    assert (await c.patch(f"{API}/papers/{pid}", json={"collection_ids": too_many})).status_code == 422
    # one unknown id in the list rejects the whole change
    assert (await c.patch(f"{API}/papers/{pid}", json={"collection_ids": [col, str(uuid.uuid4())]})).status_code == 422
    assert (await c.patch(f"{API}/papers/{pid}", json={"collection_ids": ["not-a-uuid"]})).status_code == 422
    assert (await detail(c, pid))["collection_ids"] == [col]

    r = await c.patch(f"{API}/papers/{pid}", json={"collection_ids": []})
    assert r.status_code == 200 and r.json()["collection_ids"] == []
    assert (await collections(c, ws))[col]["paper_count"] == 0


async def test_collections_need_editor_and_stay_in_their_workspace(login, pat_client, resolver):
    _, a = await login("a@example.com")
    _, v = await login("v@example.com")
    _, e = await login("e@example.com")
    _, o = await login("o@example.com")
    lab = await shared_ws(a, **{"v@example.com": (v, "viewer"), "e@example.com": (e, "editor")})
    col = await new_collection(a, lab, "Lab col")
    pid = await add(a, "Lab paper", workspace_id=lab)
    assert (await a.patch(f"{API}/papers/{pid}", json={"collection_ids": [col]})).status_code == 200

    # viewer: can list and filter, cannot change anything
    assert set(await collections(v, lab)) == {col}
    assert await light_ids(v, collection_id=col) == [pid]
    assert (await v.post(f"{API}/collections", json={"workspace_id": lab, "name": "v"})).status_code == 404
    assert (await v.patch(f"{API}/collections/{col}", json={"name": "v"})).status_code == 404
    assert (await v.delete(f"{API}/collections/{col}")).status_code == 404
    assert (await v.patch(f"{API}/papers/{pid}", json={"collection_ids": []})).status_code == 404

    # outsider: nothing is visible
    assert (await o.get(f"{API}/collections", params={"workspace_id": lab})).status_code == 404
    assert (await o.delete(f"{API}/collections/{col}")).status_code == 404
    assert await light_ids(o, collection_id=col) == []

    # read-only token: 403 before any lookup
    ro = await pat_client(a, scopes=("read:papers",))
    assert (await ro.post(f"{API}/collections", json={"workspace_id": lab, "name": "t"})).status_code == 403
    assert (await ro.delete(f"{API}/collections/{col}")).status_code == 403

    # editor: may manage collections, but cannot link a collection from another workspace
    e_own = await new_collection(e, await personal_ws(e), "Editor own")
    assert (await e.patch(f"{API}/papers/{pid}", json={"collection_ids": [e_own]})).status_code == 422
    sub = await new_collection(e, lab, "Sub", col)
    assert (await e.patch(f"{API}/collections/{sub}", json={"name": "Sub 2"})).status_code == 200
    assert (await e.delete(f"{API}/collections/{sub}")).status_code == 204
    assert (await detail(a, pid))["collection_ids"] == [col]


async def test_trashed_paper_collection_links(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    keep = await new_collection(c, ws, "Keep")
    gone = await new_collection(c, ws, "Gone")
    pid = await add(c, "P")
    assert (await c.patch(f"{API}/papers/{pid}", json={"collection_ids": [keep, gone]})).status_code == 200
    assert (await c.delete(f"{API}/papers/{pid}")).status_code == 204

    assert (await c.patch(f"{API}/papers/{pid}", json={"collection_ids": [keep]})).status_code == 404
    cols = await collections(c, ws)
    assert cols[keep]["paper_count"] == 0 and cols[gone]["paper_count"] == 0
    # deleting a collection while the paper is in the trash drops only that link
    assert (await c.delete(f"{API}/collections/{gone}")).status_code == 204
    r = await c.post(f"{API}/papers/{pid}/restore")
    assert r.status_code == 200 and r.json()["collection_ids"] == [keep]
    assert (await collections(c, ws))[keep]["paper_count"] == 1


# ---------------------------------------------------------------- notes
async def test_notes_keep_special_text_verbatim(login, resolver):
    _, c = await login("a@example.com")
    pid = await add(c, "P")
    text = "# 見出し\n\n<script>alert(1)</script>\n$$\\frac{a}{b}$$\r\n\t- 🚀 [link](javascript:x) ​"
    r = await c.patch(f"{API}/papers/{pid}", json={"notes_md": text})
    assert r.status_code == 200 and r.json()["notes_md"] == text
    r = await c.patch(f"{API}/papers/{pid}", json={"notes_md": ""})
    assert r.status_code == 200 and r.json()["notes_md"] == ""

    # appending to empty notes adds no separator; the length is in characters, not bytes
    r = await c.post(f"{API}/papers/{pid}/notes/append", json={"text": "日本語"})
    assert r.status_code == 200 and r.json()["notes_length"] == 3
    r = await c.post(f"{API}/papers/{pid}/notes/append", json={"text": "🚀"})
    assert r.status_code == 200 and r.json()["notes_length"] == 3 + 2 + 1
    assert (await detail(c, pid))["notes_md"] == "日本語\n\n🚀"


async def test_notes_size_limits_are_exact(login, resolver):
    _, c = await login("a@example.com")
    pid = await add(c, "P")
    assert (await c.patch(f"{API}/papers/{pid}", json={"notes_md": "n" * (MAX_NOTES + 1)})).status_code == 422
    assert (await c.patch(f"{API}/papers/{pid}", json={"notes_md": "n" * MAX_NOTES})).status_code == 200
    assert (await c.post(f"{API}/papers/{pid}/notes/append", json={"text": "x"})).status_code == 422

    # append: the separator counts, so the result may reach the cap exactly and no further
    base = MAX_NOTES - 2 - 20_000
    assert (await c.patch(f"{API}/papers/{pid}", json={"notes_md": "n" * base})).status_code == 200
    r = await c.post(f"{API}/papers/{pid}/notes/append", json={"text": "y" * 20_000})
    assert r.status_code == 200 and r.json()["notes_length"] == MAX_NOTES
    assert (await c.post(f"{API}/papers/{pid}/notes/append", json={"text": "z"})).status_code == 422
    assert len((await detail(c, pid))["notes_md"]) == MAX_NOTES


async def test_nul_in_notes_and_titles_is_rejected_not_a_server_error(login, resolver):
    _, c = await login("a@example.com")
    pid = await add(c, "Title", venue="V")
    assert (await c.patch(f"{API}/papers/{pid}", json={"notes_md": "keep"})).status_code == 200
    for field in ("notes_md", "title", "venue", "publisher", "abstract"):
        r = await c.patch(f"{API}/papers/{pid}", json={field: f"a{NUL}b"})
        assert r.status_code == 422, (field, r.text)
    assert (await c.post(f"{API}/papers/{pid}/notes/append", json={"text": f"a{NUL}b"})).status_code == 422
    d = await detail(c, pid)
    assert (d["notes_md"], d["title"], d["venue"]) == ("keep", "Title", "V")


async def test_notes_need_editor_on_the_papers_workspace(login, pat_client, resolver):
    _, a = await login("a@example.com")
    _, v = await login("v@example.com")
    _, e = await login("e@example.com")
    _, o = await login("o@example.com")
    lab = await shared_ws(a, **{"v@example.com": (v, "viewer"), "e@example.com": (e, "editor")})
    pid = await add(a, "Lab paper", workspace_id=lab)

    assert (await v.get(f"{API}/papers/{pid}")).status_code == 200
    for client in (v, o):
        assert (await client.patch(f"{API}/papers/{pid}", json={"notes_md": "no"})).status_code == 404
        assert (await client.post(f"{API}/papers/{pid}/notes/append", json={"text": "no"})).status_code == 404
    ro = await pat_client(a, scopes=("read:papers",))
    assert (await ro.patch(f"{API}/papers/{pid}", json={"notes_md": "no"})).status_code == 403

    assert (await e.patch(f"{API}/papers/{pid}", json={"notes_md": "by editor"})).status_code == 200
    assert (await e.post(f"{API}/papers/{pid}/notes/append", json={"text": "more"})).status_code == 200
    assert (await detail(v, pid))["notes_md"] == "by editor\n\nmore"

    # in the trash: neither edit nor append, and the notes survive the round trip
    assert (await a.delete(f"{API}/papers/{pid}")).status_code == 204
    assert (await e.patch(f"{API}/papers/{pid}", json={"notes_md": "gone"})).status_code == 404
    assert (await a.post(f"{API}/papers/{pid}/restore")).status_code == 200
    assert (await detail(a, pid))["notes_md"] == "by editor\n\nmore"
