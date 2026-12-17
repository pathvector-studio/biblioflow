"""Related papers: manual, undirected links between papers of the same workspace (specs/related-papers.md)."""
import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.api.v1 import related as related_api
from app.db.session import get_sessionmaker
from app.models import PaperRelation
from app.models.paper import IdentifierType, ItemType, Paper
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


# ---------------------------------------------------------------- boundaries
async def _bulk_link(ws_id: uuid.UUID, hub: uuid.UUID, n: int) -> None:
    """Insert ``n`` papers straight into the database and link each one to ``hub`` (the API path is too slow for
    hundreds of rows)."""
    ids = [uuid.uuid4() for _ in range(n)]
    async with get_sessionmaker()() as db:
        db.add_all(
            Paper(
                id=pid, workspace_id=ws_id, identifier=f"BF-BULK{k:04d}", identifier_type=IdentifierType.internal,
                title=f"Bulk neighbour {k:04d}",
            )
            for k, pid in enumerate(ids)
        )
        await db.flush()
        db.add_all(PaperRelation(paper_a_id=a, paper_b_id=b) for a, b in (related_api._pair(hub, pid) for pid in ids))
        await db.commit()


async def _paper_ws(c, pid) -> uuid.UUID:
    r = await c.get(f"{API}/papers/{pid}")
    assert r.status_code == 200, r.text
    return uuid.UUID(r.json()["workspace_id"])


async def test_real_limit_of_200_on_both_ends(login, resolver):
    # The documented limit, not a monkeypatched one: 199 existing + 1 is allowed, the 201st is 409 from either side.
    assert related_api.MAX_PER_PAPER == 200
    _, c = await login("a@example.com")
    hub = await add(c, "Hub paper")
    await _bulk_link(await _paper_ws(c, hub), uuid.UUID(hub), 199)
    x, y = await add(c, "X two-hundredth"), await add(c, "Y two-hundred-first")

    assert (await c.put(url(hub, x))).status_code == 200
    assert len(await related_ids(c, hub)) == 200
    assert (await c.put(url(hub, y))).status_code == 409
    assert (await c.put(url(y, hub))).status_code == 409  # the full end is the other one
    assert (await c.put(url(hub, x))).status_code == 200  # idempotent at the limit
    assert await n_links() == 200
    assert await related_ids(c, y) == []

    # freeing one slot makes room again
    assert (await c.delete(url(x, hub))).status_code == 204
    assert (await c.put(url(y, hub))).status_code == 200
    assert await n_links() == 200


async def test_path_forms_of_self_and_bad_ids(login, resolver):
    _, c = await login("a@example.com")
    p = await add(c, "Main paper")
    # the same id written in upper case is still the paper itself
    assert (await c.put(url(p, p.upper()))).status_code == 422
    for bad in ("not-a-uuid", "..%2Fx"):
        assert (await c.put(url(p, bad))).status_code in (404, 422)
        assert (await c.delete(url(p, bad))).status_code in (404, 422)
    assert (await c.get(url("not-a-uuid"))).status_code == 422
    assert await n_links() == 0


async def test_roles_across_two_workspaces_and_after_membership_changes(login, resolver):
    _, owner = await login("o@example.com")
    member_user, member = await login("m@example.com")
    ws_edit = (await owner.post(f"{API}/workspaces", json={"name": "Edit Lab"})).json()["id"]
    ws_view = (await owner.post(f"{API}/workspaces", json={"name": "View Lab"})).json()["id"]
    await join_workspace(owner, member, ws_edit, "m@example.com", "editor")
    await join_workspace(owner, member, ws_view, "m@example.com", "viewer")
    e1 = await add(owner, "Edit one", workspace_id=ws_edit)
    e2 = await add(owner, "Edit two", workspace_id=ws_edit)
    v1 = await add(owner, "View one", workspace_id=ws_view)

    # editor of the left side, viewer of the right: visible, so another workspace is 422 (not 404)
    assert (await member.put(url(e1, v1))).status_code == 422
    # viewer of the left side: the role is checked before the target, so 404
    assert (await member.put(url(v1, e1))).status_code == 404
    assert await n_links() == 0

    assert (await member.put(url(e1, e2))).status_code == 200
    # demoted to viewer: still lists, can no longer change, and the link stays
    r = await owner.patch(f"{API}/workspaces/{ws_edit}/members/{member_user.id}", json={"role": "viewer"})
    assert r.status_code == 200, r.text
    assert await related_ids(member, e1) == [e2]
    assert (await member.delete(url(e1, e2))).status_code == 404
    assert (await member.put(url(e2, e1))).status_code == 404
    # removed from the workspace: nothing is visible any more; links made by the member survive
    assert (await owner.delete(f"{API}/workspaces/{ws_edit}/members/{member_user.id}")).status_code == 204
    assert (await member.get(url(e1))).status_code == 404
    assert await related_ids(owner, e1) == [e2]


async def test_links_between_two_trashed_papers(login, resolver):
    _, c = await login("a@example.com")
    p, q, r = await add(c, "Paper P"), await add(c, "Paper Q"), await add(c, "Paper R")
    assert (await c.put(url(p, q))).status_code == 200
    assert (await c.put(url(p, r))).status_code == 200
    for pid in (p, q):
        assert (await c.delete(f"{API}/papers/{pid}")).status_code == 204
    assert await related_ids(c, r) == []  # p is in the trash
    assert await n_links() == 2
    # restoring only one end: the other end is still hidden from it
    assert (await c.post(f"{API}/papers/{q}/restore")).status_code == 200
    assert await related_ids(c, q) == []
    assert (await c.put(url(q, p))).status_code == 404  # and cannot be linked again through the trashed end
    assert await n_links() == 2
    assert (await c.post(f"{API}/papers/{p}/restore")).status_code == 200
    assert await related_ids(c, p) == [q, r]


async def test_item_type_of_related_papers_is_returned(login, resolver):
    # The list and the PUT response carry the neighbour's own item type, not the schema default "paper".
    _, c = await login("a@example.com")
    hub = await add(c, "Hub paper")
    chapter = await add(c, "A chapter", item_type="chapter")
    phd = await add(c, "B doctoral thesis", item_type="phdthesis")
    masters = await add(c, "C masters thesis", item_type="mastersthesis")
    article = await add(c, "D article")
    book = uuid.uuid4()  # books come from an ISBN lookup; insert one directly to stay off the network
    async with get_sessionmaker()() as db:
        db.add(
            Paper(
                id=book, workspace_id=await _paper_ws(c, hub), identifier="BF-BOOKREL1",
                identifier_type=IdentifierType.internal, title="E book", item_type=ItemType.book,
            )
        )
        await db.commit()

    expected = {
        chapter: "chapter", phd: "phdthesis", masters: "mastersthesis", article: "paper", str(book): "book",
    }
    for other, kind in expected.items():
        r = await c.put(url(hub, other))
        assert r.status_code == 200, r.text
        assert r.json()["item_type"] == kind
    r = await c.get(url(hub))
    assert r.status_code == 200, r.text
    assert {p["id"]: p["item_type"] for p in r.json()} == expected
    # from the other end, the hub is a plain paper
    r = await c.get(url(chapter))
    assert [(p["id"], p["item_type"]) for p in r.json()] == [(hub, "paper")]


async def test_list_ignores_stray_cross_workspace_row_and_hides_trash_from_viewer(login, resolver, pat_client):
    # The API never links across workspaces, but the list must not leak the other paper if such a row exists.
    _, owner = await login("o@example.com")
    _, viewer = await login("v@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await join_workspace(owner, viewer, ws, "v@example.com", "viewer")
    shared = await add(owner, "Shared paper", workspace_id=ws)
    gone = await add(owner, "Going to the trash", workspace_id=ws)
    private = await add(owner, "Private paper")
    async with get_sessionmaker()() as db:
        a, b = related_api._pair(uuid.UUID(shared), uuid.UUID(private))
        db.add(PaperRelation(paper_a_id=a, paper_b_id=b))
        await db.commit()
    assert await related_ids(owner, shared) == []
    assert await related_ids(owner, private) == []
    assert await related_ids(viewer, shared) == []

    assert (await owner.put(url(shared, gone))).status_code == 200
    assert await related_ids(viewer, shared) == [gone]
    assert (await owner.delete(f"{API}/papers/{gone}")).status_code == 204
    assert await related_ids(viewer, shared) == []
    assert (await viewer.get(url(gone))).status_code == 404
    reader = await pat_client(owner, scopes=("read:papers",))
    r = await reader.get(url(shared))
    assert r.status_code == 200 and r.json() == []
    assert await n_links() == 2


async def _set_retraction(pid, status) -> None:
    # Retraction checks call Crossref; set the stored result directly to stay off the network.
    async with get_sessionmaker()() as db:
        paper = await db.get(Paper, uuid.UUID(pid))
        paper.retraction_status = status
        await db.commit()


def _warning(p) -> tuple:
    return (p["retraction_status"], p["retraction_dismissed"])


async def test_retraction_fields_of_related_papers_are_returned(login, resolver):
    # The list and the PUT response carry the neighbour's retraction warning and whether it was dismissed,
    # like /papers/light, instead of the schema defaults (null / false).
    _, c = await login("a@example.com")
    hub = await add(c, "Hub paper")
    retracted = await add(c, "A retracted")
    concern = await add(c, "B concern, dismissed")
    corrected = await add(c, "C corrected")
    clean = await add(c, "D checked, nothing found")
    unchecked = await add(c, "E never checked")
    for pid, status in ((retracted, "retracted"), (concern, "concern"), (corrected, "corrected"), (clean, "none")):
        await _set_retraction(pid, status)
    assert (await c.post(f"{API}/papers/{concern}/retraction-dismiss")).status_code == 200

    expected = {
        retracted: ("retracted", False), concern: ("concern", True), corrected: ("corrected", False),
        clean: ("none", False), unchecked: (None, False),
    }
    for other, fields in expected.items():
        r = await c.put(url(hub, other))
        assert r.status_code == 200, r.text
        assert _warning(r.json()) == fields
    r = await c.get(url(hub))
    assert r.status_code == 200, r.text
    got = {p["id"]: _warning(p) for p in r.json()}
    assert got == expected
    # the related list agrees with the library list for the same papers
    light = (await c.get(f"{API}/papers/light", params={"limit": 100})).json()
    assert {p["id"]: _warning(p) for p in light if p["id"] in expected} == got

    # restoring a dismissed warning shows in the list; a paper's own warning does not leak onto its neighbours
    assert (await c.delete(f"{API}/papers/{concern}/retraction-dismiss")).status_code == 200
    assert {p["id"]: _warning(p) for p in (await c.get(url(hub))).json()}[concern] == ("concern", False)
    r = await c.get(url(retracted))
    assert [(p["id"], *_warning(p)) for p in r.json()] == [(hub, None, False)]


async def test_related_entry_matches_library_entry_and_keeps_its_link_time(login, resolver):
    # Every PaperLight field of a related paper is the paper's own value (the same as /papers/light), so a column
    # left out of the related query cannot fall back to a schema default unnoticed.
    _, c = await login("a@example.com")
    hub = await add(c, "Hub paper")
    other = await add(
        c, "Detailed neighbour", authors=[{"family": "Sato", "given": "Yumi"}, {"family": "Lee"}], year=2021,
        venue="Some Venue", tags=["beta", "alpha"], item_type="chapter",
    )
    assert (await c.patch(f"{API}/papers/{other}", json={"status": "reading"})).status_code == 200
    await _set_retraction(other, "corrected")

    r = await c.put(url(hub, other))
    assert r.status_code == 200, r.text
    first = r.json()
    light = {p["id"]: p for p in (await c.get(f"{API}/papers/light", params={"limit": 100})).json()}[other]
    assert set(first) == set(light) | {"related_at"}
    assert {k: v for k, v in first.items() if k != "related_at"} == light
    assert light["status"] == "reading" and light["year"] == 2021 and light["has_pdf"] is False
    assert [a["family"] for a in light["authors"]] == ["Sato", "Lee"]
    assert sorted(light["tags"]) == ["alpha", "beta"]
    assert _warning(light) == ("corrected", False) and light["item_type"] == "chapter"

    # an idempotent PUT and the list keep the original link time
    again = await c.put(url(other, hub))
    assert again.status_code == 200
    listed = (await c.get(url(other))).json()
    assert [p["id"] for p in listed] == [hub]
    assert (await c.get(url(hub))).json()[0]["related_at"] == first["related_at"]
    assert again.json()["related_at"] == listed[0]["related_at"] == first["related_at"]


async def test_titles_equal_but_for_case_are_ordered_by_id(login, resolver):
    _, c = await login("a@example.com")
    hub = await add(c, "Hub paper")
    twins = [await add(c, title) for title in ("same TITLE", "Same title", "same title")]
    first = await add(c, "Aaa first")
    for pid in [*twins, first]:
        assert (await c.put(url(hub, pid))).status_code == 200
    assert await related_ids(c, hub) == [first, *sorted(twins, key=uuid.UUID)]
