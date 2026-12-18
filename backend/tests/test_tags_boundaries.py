"""More boundary tests for tags (test_notes_tags_boundaries.py covers name normalisation, the count / length limits,
NUL, per-workspace tags, viewer / outsider / read-only PAT edits and papers in the trash).

Here: who may list tags and with which input, null / wrongly typed tag lists, clearing tags, where the length limit
is measured, multi-byte names, the tag filter's own limit, permanent delete, Unicode case folding and concurrent
tag edits."""
import asyncio
import uuid

from tests.helpers import join_workspace

API = "/api/v1"


async def personal_ws(c) -> str:
    return next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


async def add(c, title, **kw) -> str:
    r = await c.post(f"{API}/papers/metadata-only", json={"title": title, **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def tag_list(c, ws) -> list[dict]:
    r = await c.get(f"{API}/tags", params={"workspace_id": ws})
    assert r.status_code == 200, r.text
    return r.json()


async def tag_counts(c, ws) -> dict[str, int]:
    return {t["name"]: t["paper_count"] for t in await tag_list(c, ws)}


async def tags_of(c, pid) -> list[str]:
    r = await c.get(f"{API}/papers/{pid}")
    assert r.status_code == 200, r.text
    return sorted(r.json()["tags"])


async def light_ids(c, **params) -> list[str]:
    r = await c.get(f"{API}/papers/light", params=params)
    assert r.status_code == 200, r.text
    return sorted(p["id"] for p in r.json())


# ---------------------------------------------------------------- GET /tags: auth, scopes, input
async def test_tag_list_needs_auth_read_scope_and_a_visible_workspace(login, make_client, pat_client, resolver):
    _, a = await login("a@example.com")
    _, v = await login("v@example.com")
    ws = await personal_ws(a)
    lab = (await a.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await join_workspace(a, v, lab, "v@example.com", "viewer")
    await add(a, "P", workspace_id=lab, tags=["lab-tag"])

    anon = make_client()
    assert (await anon.get(f"{API}/tags", params={"workspace_id": ws})).status_code == 401
    assert (await a.get(f"{API}/tags")).status_code == 422  # workspace_id is required
    assert (await a.get(f"{API}/tags", params={"workspace_id": "not-a-uuid"})).status_code == 422
    assert (await a.get(f"{API}/tags", params={"workspace_id": str(uuid.uuid4())})).status_code == 404

    # viewer may list; a PAT needs read:papers (write:papers or use:ai alone are not enough)
    assert await tag_counts(v, lab) == {"lab-tag": 1}
    ro = await pat_client(a, scopes=("read:papers",))
    assert await tag_counts(ro, lab) == {"lab-tag": 1}
    for scopes in (("write:papers",), ("use:ai",)):
        pat = await pat_client(a, scopes=scopes)
        assert (await pat.get(f"{API}/tags", params={"workspace_id": lab})).status_code == 403

    # a PAT is still bound to its user's memberships: the viewer's token sees the lab, not the owner's personal space
    vpat = await pat_client(v, scopes=("read:papers",))
    assert (await vpat.get(f"{API}/tags", params={"workspace_id": lab})).status_code == 200
    assert (await vpat.get(f"{API}/tags", params={"workspace_id": ws})).status_code == 404


async def test_tag_list_is_sorted_case_insensitively_with_stable_ids(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    await add(c, "P", tags=["beta", "Alpha", "gamma", "Beta2", "alpha2"])
    first = await tag_list(c, ws)
    assert [t["name"] for t in first] == ["Alpha", "alpha2", "beta", "Beta2", "gamma"]
    assert all(t["color"] is None for t in first)
    assert await tag_list(c, ws) == first  # same ids and order on every call


# ---------------------------------------------------------------- PATCH / metadata-only: shape of the tag list
async def test_null_or_wrongly_typed_tags_are_rejected_and_omitting_keeps_them(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    pid = await add(c, "P", tags=["keep"])

    for bad in (None, "keep", {"a": 1}, [1], [None], [["nested"]], [True]):
        r = await c.patch(f"{API}/papers/{pid}", json={"tags": bad})
        assert r.status_code == 422, (bad, r.text)
        r = await c.post(f"{API}/papers/metadata-only", json={"title": "Q", "tags": bad})
        assert r.status_code == 422, (bad, r.text)
    assert await tags_of(c, pid) == ["keep"]

    # a PATCH that does not mention tags leaves them as they are
    r = await c.patch(f"{API}/papers/{pid}", json={"title": "Renamed"})
    assert r.status_code == 200 and r.json()["tags"] == ["keep"]
    assert await tag_counts(c, ws) == {"keep": 1}


async def test_clearing_tags_keeps_the_tag_row_and_reuses_it(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    pid = await add(c, "P", tags=["keep", "drop"])
    before = {t["name"]: t["id"] for t in await tag_list(c, ws)}

    r = await c.patch(f"{API}/papers/{pid}", json={"tags": []})
    assert r.status_code == 200 and r.json()["tags"] == []
    assert await tag_counts(c, ws) == {"drop": 0, "keep": 0}  # tags are not garbage-collected
    assert await light_ids(c, tag="keep") == []

    # only blank names behave like an empty list
    r = await c.patch(f"{API}/papers/{pid}", json={"tags": ["", " ", "\t\n"]})
    assert r.status_code == 200 and r.json()["tags"] == []

    r = await c.patch(f"{API}/papers/{pid}", json={"tags": ["KEEP"]})
    assert r.status_code == 200 and r.json()["tags"] == ["keep"]
    assert {t["name"]: t["id"] for t in await tag_list(c, ws)} == before  # the same row, no twin


# ---------------------------------------------------------------- length limits
async def test_tag_length_is_checked_on_the_raw_value_and_counts_characters(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    pid = await add(c, "P")

    # the 100-character limit applies before whitespace is collapsed
    assert (await c.patch(f"{API}/papers/{pid}", json={"tags": [" " + "x" * 100]})).status_code == 422
    assert (await c.patch(f"{API}/papers/{pid}", json={"tags": ["x" * 50 + "  " + "y" * 49]})).status_code == 422
    r = await c.patch(f"{API}/papers/{pid}", json={"tags": ["x" * 49 + "  " + "y" * 49]})  # 100 raw, 99 stored
    assert r.status_code == 200 and r.json()["tags"] == ["x" * 49 + " " + "y" * 49]

    # characters, not bytes: 100 CJK characters or 100 emoji (4 bytes each in UTF-8) fit
    cjk, emoji = "論" * 100, "\U0001f4da" * 100
    r = await c.patch(f"{API}/papers/{pid}", json={"tags": [cjk, emoji]})
    assert r.status_code == 200, r.text
    assert sorted(r.json()["tags"]) == sorted([cjk, emoji])
    assert (await c.patch(f"{API}/papers/{pid}", json={"tags": ["論" * 101]})).status_code == 422
    assert await tag_counts(c, ws) == {"x" * 49 + " " + "y" * 49: 0, cjk: 1, emoji: 1}
    assert await light_ids(c, tag=emoji) == [pid]


async def test_tag_filter_has_the_same_length_limit(login, resolver):
    _, c = await login("a@example.com")
    pid = await add(c, "P", tags=["x" * 100])
    assert await light_ids(c, tag="x" * 100) == [pid]
    assert (await c.get(f"{API}/papers/light", params={"tag": "x" * 101})).status_code == 422
    # surrounding whitespace counts toward the query limit too (it is checked before collapsing)
    assert (await c.get(f"{API}/papers/light", params={"tag": " " + "x" * 100})).status_code == 422


# ---------------------------------------------------------------- permanent delete
async def test_permanent_delete_unlinks_but_keeps_the_tag(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    gone = await add(c, "Gone", tags=["shared", "only-gone"])
    stays = await add(c, "Stays", tags=["shared"])
    assert (await c.delete(f"{API}/papers/{gone}")).status_code == 204
    assert (await c.delete(f"{API}/papers/{gone}/permanent")).status_code == 204
    assert await tag_counts(c, ws) == {"only-gone": 0, "shared": 1}
    assert await light_ids(c, tag="shared") == [stays]
    assert await light_ids(c, tag="only-gone") == []


# ---------------------------------------------------------------- Unicode case folding
async def test_unicode_case_variants_reuse_one_tag(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    p1 = await add(c, "First", tags=["Ωmega", "Éclair"])
    p2 = await add(c, "Second")
    r = await c.patch(f"{API}/papers/{p2}", json={"tags": ["ωMEGA", "éCLAIR"]})
    assert r.status_code == 200, r.text
    assert sorted(r.json()["tags"]) == sorted(["Ωmega", "Éclair"])
    assert await tag_counts(c, ws) == {"Éclair": 2, "Ωmega": 2}
    assert await light_ids(c, tag="ÉCLAIR") == sorted([p1, p2])


async def test_every_requested_tag_is_attached_even_when_case_folding_differs(login, resolver):
    """Python and PostgreSQL fold some letters differently (dotted capital I: Python lowercases it to two code
    points). A requested name must never be silently dropped from the paper."""
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    pid = await add(c, "P", tags=["İstanbul", "plain"])
    assert await tags_of(c, pid) == sorted(["İstanbul", "plain"])
    other = await add(c, "Q")
    r = await c.patch(f"{API}/papers/{other}", json={"tags": ["İstanbul"]})
    assert r.status_code == 200 and r.json()["tags"] == ["İstanbul"]
    assert await tag_counts(c, ws) == {"İstanbul": 2, "plain": 1}
    # the list filter folds the same way, so the exact stored name finds the papers
    assert await light_ids(c, tag="İstanbul") == sorted([pid, other])
    r = await c.get(f"{API}/export", params={"format": "csljson", "tag": "İstanbul"})
    assert r.status_code == 200 and len(r.json()) == 2


# ---------------------------------------------------------------- concurrent edits
async def test_concurrent_new_tag_on_two_papers_creates_one_tag(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    for i in range(5):
        p1, p2 = await add(c, f"A{i}"), await add(c, f"B{i}")
        name = f"fresh-{i}"
        r1, r2 = await asyncio.gather(
            c.patch(f"{API}/papers/{p1}", json={"tags": [name]}), c.patch(f"{API}/papers/{p2}", json={"tags": [name]})
        )
        assert (r1.status_code, r2.status_code) == (200, 200), (r1.text, r2.text)
        assert r1.json()["tags"] == r2.json()["tags"] == [name]
        assert (await tag_counts(c, ws))[name] == 2


async def test_concurrent_tag_edits_on_one_paper_never_mix_or_fail(login, resolver):
    """Two PATCHes replacing the same paper's tags run one after the other: the result is one of the two lists
    (never their union), and neither fails with a conflict or a server error."""
    _, c = await login("a@example.com")
    for i in range(5):
        pid = await add(c, f"P{i}", tags=["old"] if i % 2 else [])
        url = f"{API}/papers/{pid}"
        r1, r2 = await asyncio.gather(c.patch(url, json={"tags": ["a", "same"]}), c.patch(url, json={"tags": ["b", "same"]}))
        assert (r1.status_code, r2.status_code) == (200, 200), (r1.text, r2.text)
        assert await tags_of(c, pid) in (["a", "same"], ["b", "same"])


async def test_concurrent_tag_edit_and_trash(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    for i in range(4):
        pid = await add(c, f"P{i}", tags=["before"])
        url = f"{API}/papers/{pid}"
        p, d = await asyncio.gather(c.patch(url, json={"tags": [f"after-{i}"]}), c.delete(url))
        assert d.status_code == 204
        assert p.status_code in (200, 404), p.text
        assert (await c.post(f"{url}/restore")).status_code == 200
        assert await tags_of(c, pid) == (["before"] if p.status_code == 404 else [f"after-{i}"])
    assert set(await tag_counts(c, ws)) <= {"before"} | {f"after-{i}" for i in range(4)}
