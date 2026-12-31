"""Trash and restore: soft delete, the trash list, restore, permanent delete and emptying the trash."""
import uuid

from sqlalchemy import delete, func, select

from app.db.session import get_sessionmaker
from app.models import Annotation, ChatConversation, ChatMessage, Paper, User
from app.models.chunk import PaperChunk
from app.services.embedding import FakeEmbedder
from app.services.llm import FakeLLM
from app.workers.tasks import backfill_embeddings_core
from tests.helpers import FakePool, join_workspace, make_meta, pdf_files
from tests.pdfgen import make_pdf
from tests.test_chat_api import REPLY, ask, ask_all, parse_sse, use
from tests.test_watch import LINES as WATCH_LINES, put as put_watch, scan as scan_watch, slug_of

API = "/api/v1"
BBOX = [{"x1": 50, "y1": 738, "x2": 200, "y2": 758, "width": 612, "height": 792}]


async def personal_ws(c) -> str:
    return next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


async def add(c, title, **kw):
    r = await c.post(f"{API}/papers/metadata-only", json={"title": title, **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def upload(c, text="hello", **data):
    r = await c.post(
        f"{API}/papers/upload", files={"file": ("p.pdf", make_pdf([text]), "application/pdf")}, data=data
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def add_chunk(pid, body_text):
    async with get_sessionmaker()() as db:
        db.add(PaperChunk(paper_id=uuid.UUID(pid), chunk_index=0, page_number=1, text=body_text, bboxes=BBOX))
        await db.commit()


async def light_ids(c, **params):
    r = await c.get(f"{API}/papers/light", params={"limit": 200, **params})
    assert r.status_code == 200, r.text
    return [p["id"] for p in r.json()]


async def trash(c, **params):
    r = await c.get(f"{API}/papers/trash", params=params)
    assert r.status_code == 200, r.text
    return r


async def test_trash_hides_everywhere_and_keeps_data(login, resolver, storage, enqueued):
    me, c = await login("a@example.com")
    pid = await upload(c)
    other = await add(c, "Kept paper about routing")
    col = (await c.post(f"{API}/collections", json={"workspace_id": await personal_ws(c), "name": "C"})).json()
    assert (await c.patch(f"{API}/papers/{pid}", json={"tags": ["x"], "collection_ids": [col["id"]]})).status_code == 200
    ann = await c.post(
        f"{API}/papers/{pid}/annotations", json={"kind": "highlight", "page_number": 1, "position": {"a": 1}}
    )
    assert ann.status_code == 201
    await add_chunk(pid, "Zebra crossings considered harmful")
    assert (await c.get(f"{API}/search", params={"q": "Zebra"})).json()

    assert (await c.delete(f"{API}/papers/{pid}")).status_code == 204
    assert (await c.delete(f"{API}/papers/{pid}")).status_code == 404  # already in the trash

    # gone from every normal path
    assert await light_ids(c) == [other]
    for path in ("", "/file", "/chunks", "/annotations"):
        assert (await c.get(f"{API}/papers/{pid}{path}")).status_code == 404, path
    assert (await c.patch(f"{API}/papers/{pid}", json={"title": "x"})).status_code == 404
    assert (await c.patch(f"{API}/annotations/{ann.json()['id']}", json={"comment": "x"})).status_code == 404
    assert (await c.get(f"{API}/search", params={"q": "Zebra"})).json() == []
    assert (await c.get(f"{API}/search", params={"q": "Zebra", "paper_id": pid})).status_code == 404
    export = await c.get(f"{API}/export", params={"format": "csljson"})
    assert export.status_code == 200 and len(export.json()) == 1
    ws = await personal_ws(c)
    tags = (await c.get(f"{API}/tags", params={"workspace_id": ws})).json()
    assert [(t["name"], t["paper_count"]) for t in tags] == [("x", 0)]
    cols = (await c.get(f"{API}/collections", params={"workspace_id": ws})).json()
    assert cols[0]["paper_count"] == 0

    # ...but nothing was removed
    assert len(pdf_files(storage.library)) == 1
    async with get_sessionmaker()() as db:
        assert (await db.execute(select(func.count()).select_from(Annotation))).scalar_one() == 1
        assert (await db.execute(select(func.count()).select_from(PaperChunk))).scalar_one() == 1

    r = await trash(c)
    assert r.headers["X-Total-Count"] == "1"
    item = r.json()[0]
    assert item["id"] == pid and item["tags"] == ["x"] and item["has_pdf"] is True
    assert item["deleted_by_name"] == me.display_name and item["deleted_at"]

    # restore: everything comes back
    r = await c.post(f"{API}/papers/{pid}/restore")
    assert r.status_code == 200, r.text
    assert r.json()["tags"] == ["x"] and r.json()["collection_ids"] == [col["id"]] and r.json()["has_pdf"]
    assert (await c.post(f"{API}/papers/{pid}/restore")).status_code == 404  # not in the trash any more
    assert set(await light_ids(c)) == {pid, other}
    assert (await c.get(f"{API}/papers/{pid}/annotations")).json()[0]["id"] == ann.json()["id"]
    assert (await c.get(f"{API}/search", params={"q": "Zebra"})).json()[0]["paper_id"] == pid
    assert (await trash(c)).json() == []


async def test_permanent_delete_only_from_trash(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    pid = await upload(c)
    assert (await c.delete(f"{API}/papers/{pid}/permanent")).status_code == 404  # trash it first
    assert (await c.delete(f"{API}/papers/{pid}")).status_code == 204
    assert (await c.delete(f"{API}/papers/{pid}/permanent")).status_code == 204
    assert pdf_files(storage.library) == []
    async with get_sessionmaker()() as db:
        assert await db.get(Paper, uuid.UUID(pid)) is None
    assert (await c.post(f"{API}/papers/{pid}/restore")).status_code == 404


async def test_purge_keeps_a_file_another_trashed_paper_uses(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    pid = await upload(c)
    async with get_sessionmaker()() as db:
        src = await db.get(Paper, uuid.UUID(pid))
        twin = Paper(
            workspace_id=src.workspace_id, identifier="twin", identifier_type=src.identifier_type, title="twin",
            has_pdf=True, relative_file_path=src.relative_file_path,
        )
        db.add(twin)
        await db.commit()
        twin_id = str(twin.id)
    assert (await c.delete(f"{API}/papers/{pid}")).status_code == 204
    assert (await c.delete(f"{API}/papers/{twin_id}")).status_code == 204
    assert (await c.delete(f"{API}/papers/{pid}/permanent")).status_code == 204
    assert len(pdf_files(storage.library)) == 1  # the trashed twin still refers to it
    r = await c.delete(f"{API}/papers/trash")
    assert r.status_code == 200 and r.json() == {"deleted": 1}
    assert pdf_files(storage.library) == []


async def test_empty_trash_is_per_workspace(login, resolver):
    _, a = await login("a@example.com")
    _, b = await login("b@example.com")
    a1, a2 = await add(a, "A one"), await add(a, "A two")
    b1 = await add(b, "B one")
    for c, pid in ((a, a1), (a, a2), (b, b1)):
        assert (await c.delete(f"{API}/papers/{pid}")).status_code == 204
    assert [p["id"] for p in (await trash(b)).json()] == [b1]
    assert {p["id"] for p in (await trash(a)).json()} == {a1, a2}
    assert (await trash(a, limit=1)).headers["X-Total-Count"] == "2"

    r = await a.delete(f"{API}/papers/trash")
    assert r.status_code == 200 and r.json() == {"deleted": 2}
    assert (await trash(a)).json() == []
    assert [p["id"] for p in (await trash(b)).json()] == [b1]
    # someone else's paper is never reachable
    assert (await a.post(f"{API}/papers/{b1}/restore")).status_code == 404
    assert (await a.delete(f"{API}/papers/{b1}/permanent")).status_code == 404
    assert (await a.get(f"{API}/papers/trash", params={"workspace_id": await personal_ws(b)})).status_code == 404


async def test_viewer_sees_but_cannot_act_and_pat_scopes(login, resolver, pat_client):
    _, owner = await login("o@example.com")
    _, viewer = await login("v@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await join_workspace(owner, viewer, ws, "v@example.com", "viewer")
    pid = await add(owner, "Shared paper", workspace_id=ws)
    assert (await viewer.delete(f"{API}/papers/{pid}")).status_code == 404
    assert (await owner.delete(f"{API}/papers/{pid}")).status_code == 204

    assert [p["id"] for p in (await trash(viewer, workspace_id=ws)).json()] == [pid]
    assert (await viewer.post(f"{API}/papers/{pid}/restore")).status_code == 404
    assert (await viewer.delete(f"{API}/papers/{pid}/permanent")).status_code == 404
    assert (await viewer.delete(f"{API}/papers/trash", params={"workspace_id": ws})).status_code == 404

    reader = await pat_client(owner, scopes=("read:papers",))
    assert (await reader.get(f"{API}/papers/trash", params={"workspace_id": ws})).status_code == 200
    assert (await reader.post(f"{API}/papers/{pid}/restore")).status_code == 403
    assert (await reader.delete(f"{API}/papers/{pid}/permanent")).status_code == 403
    assert (await reader.delete(f"{API}/papers/trash", params={"workspace_id": ws})).status_code == 403
    writer = await pat_client(owner)
    assert (await writer.post(f"{API}/papers/{pid}/restore")).status_code == 200


async def test_identifier_in_trash_is_409(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    resolver.add(make_meta())
    r = await c.post(f"{API}/papers/metadata-only", json={"identifier": "2405.12345"})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    assert (await c.delete(f"{API}/papers/{pid}")).status_code == 204

    r = await c.post(f"{API}/papers/metadata-only", json={"identifier": "2405.12345"})
    assert r.status_code == 409 and r.json() == {"detail": "paper_in_trash", "paper_id": pid}
    r = await c.post(
        f"{API}/papers/upload",
        files={"file": ("p.pdf", make_pdf(["hello"]), "application/pdf")},
        data={"identifier": "2405.12345"},
    )
    assert r.status_code == 409 and r.json()["detail"] == "paper_in_trash"
    r = await c.post(
        f"{API}/papers/upload",
        files={"file": ("p.pdf", make_pdf(["hello"]), "application/pdf")},
        data={"paper_id": pid},
    )
    assert r.status_code == 404
    assert pdf_files(storage.library) == []  # rejected uploads leave nothing behind

    assert (await c.post(f"{API}/papers/{pid}/restore")).status_code == 200
    r = await c.post(
        f"{API}/papers/upload",
        files={"file": ("p.pdf", make_pdf(["hello"]), "application/pdf")},
        data={"identifier": "2405.12345"},
    )
    assert r.status_code == 201 and r.json()["id"] == pid


async def test_import_leaves_trashed_matches_alone(login, resolver, monkeypatch):
    from app.api.v1 import imports

    monkeypatch.setattr(imports, "PREVIEW_RATE_LIMIT", 1000)
    monkeypatch.setattr(imports, "COMMIT_RATE_LIMIT", 1000)
    _, c = await login("a@example.com")
    resolver.add(make_meta("10.1234/trashed", title="Trashed paper on routing"))
    r = await c.post(f"{API}/papers/metadata-only", json={"identifier": "10.1234/trashed"})
    pid = r.json()["id"]
    assert (await c.delete(f"{API}/papers/{pid}")).status_code == 204
    bib = b"@article{k1, title={Trashed paper on routing}, doi={10.1234/trashed}, year={2024}, keywords={new}}\n"
    r = await c.post(f"{API}/imports", files={"file": ("x.bib", bib, "application/octet-stream")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["unreadable"] == 1 and body["matched"] == 0 and body["tags_added"] == 0
    assert body["problems"][0]["reason"] == "in trash"
    assert await light_ids(c) == []
    item = (await trash(c)).json()[0]
    assert item["id"] == pid and item["tags"] == []


async def test_duplicates_ignore_the_trash(login, resolver):
    _, c = await login("a@example.com")
    title = "A rather long title about Clos fabrics"
    p1 = await add(c, title, year=2024)
    await add(c, title, year=2024)
    ws = await personal_ws(c)
    groups = (await c.get(f"{API}/papers/duplicates", params={"workspace_id": ws})).json()["groups"]
    assert len(groups) == 1
    assert (await c.delete(f"{API}/papers/{p1}")).status_code == 204
    groups = (await c.get(f"{API}/papers/duplicates", params={"workspace_id": ws})).json()["groups"]
    assert groups == []


async def test_editor_can_manage_trash_in_shared_workspace(login, resolver):
    _, owner = await login("o@example.com")
    _, editor = await login("e@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await join_workspace(owner, editor, ws, "e@example.com", "editor")

    p1 = await add(owner, "Editor trashed paper", workspace_id=ws)
    p2 = await add(owner, "Editor emptied paper", workspace_id=ws)

    # Editor can soft-delete, restore, re-trash, permanently delete, and empty trash
    assert (await editor.delete(f"{API}/papers/{p1}")).status_code == 204
    assert (await editor.post(f"{API}/papers/{p1}/restore")).status_code == 200
    assert (await editor.delete(f"{API}/papers/{p1}")).status_code == 204
    assert (await editor.delete(f"{API}/papers/{p1}/permanent")).status_code == 204

    assert (await editor.delete(f"{API}/papers/{p2}")).status_code == 204
    r = await editor.delete(f"{API}/papers/trash", params={"workspace_id": ws})
    assert r.status_code == 200 and r.json() == {"deleted": 1}
    # Emptying an already-empty trash returns deleted: 0
    r2 = await editor.delete(f"{API}/papers/trash", params={"workspace_id": ws})
    assert r2.status_code == 200 and r2.json() == {"deleted": 0}


async def test_trash_pagination_validation_and_cross_workspace_isolation(login, resolver):
    _, a = await login("a@example.com")
    _, b = await login("b@example.com")
    ws_personal = await personal_ws(a)
    ws_shared = (await a.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]

    p1 = await add(a, "P1", workspace_id=ws_personal)
    p2 = await add(a, "P2", workspace_id=ws_personal)
    s1 = await add(a, "S1", workspace_id=ws_shared)
    for pid in (p1, p2, s1):
        assert (await a.delete(f"{API}/papers/{pid}")).status_code == 204

    # Pagination
    r = await trash(a, workspace_id=ws_personal, limit=1, offset=1)
    assert r.headers["X-Total-Count"] == "2"
    assert len(r.json()) == 1
    assert (await a.get(f"{API}/papers/trash", params={"limit": 0})).status_code == 422
    assert (await a.get(f"{API}/papers/trash", params={"limit": 201})).status_code == 422
    assert (await a.get(f"{API}/papers/trash", params={"offset": -1})).status_code == 422

    # Emptying shared workspace trash leaves personal trash intact
    r = await a.delete(f"{API}/papers/trash", params={"workspace_id": ws_shared})
    assert r.status_code == 200 and r.json() == {"deleted": 1}
    assert len((await trash(a, workspace_id=ws_personal)).json()) == 2

    # Outsider cannot empty another user's workspace trash
    assert (await b.delete(f"{API}/papers/trash", params={"workspace_id": ws_personal})).status_code == 404


async def test_trashed_paper_excluded_from_bibliography_notes_and_reserves_citekey(login, resolver):
    _, c = await login("a@example.com")
    p1 = (await c.post(f"{API}/papers/metadata-only", json={"title": "Trashed citekey paper", "year": 2024})).json()
    p2 = (await c.post(f"{API}/papers/metadata-only", json={"title": "Active paper", "year": 2024})).json()
    assert (await c.delete(f"{API}/papers/{p1['id']}")).status_code == 204

    # Trashed paper is excluded from formatted bibliography even when explicitly requested by id
    bib = await c.get(f"{API}/bibliography", params={"ids": f"{p1['id']},{p2['id']}"})
    assert bib.status_code == 200, bib.text
    assert "Trashed citekey paper" not in bib.text
    assert "Active paper" in bib.text

    # Appending notes to a trashed paper is 404
    assert (await c.post(f"{API}/papers/{p1['id']}/notes/append", json={"text": "nope"})).status_code == 404

    # Citekey remains reserved while in trash
    r = await c.patch(f"{API}/papers/{p2['id']}", json={"citekey": p1["citekey"]})
    assert r.status_code == 409


async def test_empty_trash_purges_snapshots_and_epubs(login, resolver, storage):
    _, c = await login("a@example.com")
    pid = await add(c, "Paper with attachments")
    # Simulate stored snapshot and epub files under the paper's directories
    for folder in ("snapshots", "epubs"):
        d = storage.library / folder / pid
        d.mkdir(parents=True, exist_ok=True)
        (d / "dummy.dat").write_bytes(b"data")

    assert (await c.delete(f"{API}/papers/{pid}")).status_code == 204
    # Soft delete keeps attachment directories
    assert (storage.library / "snapshots" / pid).exists()
    assert (storage.library / "epubs" / pid).exists()

    r = await c.delete(f"{API}/papers/trash")
    assert r.status_code == 200 and r.json() == {"deleted": 1}
    assert not (storage.library / "snapshots" / pid).exists()
    assert not (storage.library / "epubs" / pid).exists()


# ------------------------------------------------------------------ boundary reinforcement


def _attach_dummy(library, pid: str) -> None:
    for folder in ("snapshots", "epubs"):
        d = library / folder / pid
        d.mkdir(parents=True, exist_ok=True)
        (d / "dummy.dat").write_bytes(b"data")


def _has_attachments(library, pid: str) -> bool:
    return all((library / folder / pid).exists() for folder in ("snapshots", "epubs"))


async def test_permanent_delete_purges_only_that_papers_attachments(login, resolver, storage):
    _, c = await login("a@example.com")
    gone, trashed_kept, active = await add(c, "Purged"), await add(c, "Still trashed"), await add(c, "Active")
    for pid in (gone, trashed_kept, active):
        _attach_dummy(storage.library, pid)
    for pid in (gone, trashed_kept):
        assert (await c.delete(f"{API}/papers/{pid}")).status_code == 204

    # a single permanent delete removes the attachments of that paper only
    assert (await c.delete(f"{API}/papers/{gone}/permanent")).status_code == 204
    assert not (storage.library / "snapshots" / gone).exists()
    assert not (storage.library / "epubs" / gone).exists()
    assert _has_attachments(storage.library, trashed_kept)
    assert _has_attachments(storage.library, active)

    # a rejected permanent delete (paper not in the trash, or someone else's) leaves the files alone
    assert (await c.delete(f"{API}/papers/{active}/permanent")).status_code == 404
    _, other = await login("b@example.com")
    assert (await other.delete(f"{API}/papers/{trashed_kept}/permanent")).status_code == 404
    assert (await other.delete(f"{API}/papers/trash")).json() == {"deleted": 0}
    assert _has_attachments(storage.library, trashed_kept) and _has_attachments(storage.library, active)

    # restoring keeps the attachments; emptying the trash afterwards has nothing to purge
    assert (await c.post(f"{API}/papers/{trashed_kept}/restore")).status_code == 200
    assert (await c.delete(f"{API}/papers/trash")).json() == {"deleted": 0}
    assert _has_attachments(storage.library, trashed_kept) and _has_attachments(storage.library, active)


async def test_restore_keeps_tags_collections_and_links_changed_while_in_trash(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    col = (await c.post(f"{API}/collections", json={"workspace_id": ws, "name": "C"})).json()["id"]
    t = await add(c, "Trashed one", tags=["keep"])
    partner, purged = await add(c, "Partner"), await add(c, "Purged partner")
    assert (await c.patch(f"{API}/papers/{t}", json={"collection_ids": [col]})).status_code == 200
    for other in (partner, purged):
        assert (await c.put(f"{API}/papers/{t}/related/{other}")).status_code == 200

    assert (await c.delete(f"{API}/papers/{t}")).status_code == 204
    # while t is in the trash: the same tag is used elsewhere, and one linked partner is deleted for good
    assert (await c.patch(f"{API}/papers/{partner}", json={"tags": ["keep"]})).status_code == 200
    assert (await c.delete(f"{API}/papers/{purged}")).status_code == 204
    assert (await c.delete(f"{API}/papers/{purged}/permanent")).status_code == 204
    tags = (await c.get(f"{API}/tags", params={"workspace_id": ws})).json()
    assert [(x["name"], x["paper_count"]) for x in tags] == [("keep", 1)]  # the trashed paper is not counted

    r = await c.post(f"{API}/papers/{t}/restore")
    assert r.status_code == 200, r.text
    assert r.json()["tags"] == ["keep"] and r.json()["collection_ids"] == [col]
    assert [p["id"] for p in (await c.get(f"{API}/papers/{t}/related")).json()] == [partner]
    tags = (await c.get(f"{API}/tags", params={"workspace_id": ws})).json()
    assert [(x["name"], x["paper_count"]) for x in tags] == [("keep", 2)]
    assert set(await light_ids(c, tag="keep")) == {t, partner}


async def test_merge_with_a_paper_already_in_the_trash_is_404_and_changes_nothing(login, resolver):
    _, c = await login("a@example.com")
    title = "A rather long title about Clos fabrics"
    primary = await add(c, title, year=2024, tags=["p"])
    dup = await add(c, title, year=2024, tags=["d"], venue="NSDI")
    assert (await c.delete(f"{API}/papers/{dup}")).status_code == 204

    for body in ({"primary_id": primary, "duplicate_id": dup}, {"primary_id": dup, "duplicate_id": primary}):
        r = await c.post(f"{API}/papers/merge", json=body)
        assert r.status_code == 404, r.text
        r = await c.post(f"{API}/papers/merge", json={**body, "discard_duplicate_pdf": True})
        assert r.status_code == 404, r.text
    # nothing moved: the primary is untouched and the duplicate is still in the trash with its own data
    p = (await c.get(f"{API}/papers/{primary}")).json()
    assert p["tags"] == ["p"] and p["venue"] is None
    item = (await trash(c)).json()[0]
    assert item["id"] == dup and item["tags"] == ["d"]

    # restoring makes the pair mergeable again; the merged duplicate is gone for good, not in the trash
    assert (await c.post(f"{API}/papers/{dup}/restore")).status_code == 200
    r = await c.post(f"{API}/papers/merge", json={"primary_id": primary, "duplicate_id": dup})
    assert r.status_code == 200, r.text
    assert sorted(r.json()["paper"]["tags"]) == ["d", "p"] and r.json()["paper"]["venue"] == "NSDI"
    assert (await trash(c)).json() == []
    assert (await c.post(f"{API}/papers/{dup}/restore")).status_code == 404
    async with get_sessionmaker()() as db:
        assert await db.get(Paper, uuid.UUID(dup)) is None


async def test_merge_moves_links_to_trashed_papers_which_reappear_on_restore(login, resolver):
    _, c = await login("a@example.com")
    primary, dup, trashed = await add(c, "Primary"), await add(c, "Duplicate"), await add(c, "Trashed neighbour")
    assert (await c.put(f"{API}/papers/{dup}/related/{trashed}")).status_code == 200
    assert (await c.delete(f"{API}/papers/{trashed}")).status_code == 204

    r = await c.post(f"{API}/papers/merge", json={"primary_id": primary, "duplicate_id": dup})
    assert r.status_code == 200, r.text
    assert (await c.get(f"{API}/papers/{primary}/related")).json() == []  # the neighbour is still in the trash

    assert (await c.post(f"{API}/papers/{trashed}/restore")).status_code == 200
    assert [p["id"] for p in (await c.get(f"{API}/papers/{primary}/related")).json()] == [trashed]
    assert [p["id"] for p in (await c.get(f"{API}/papers/{trashed}/related")).json()] == [primary]


async def test_viewer_cannot_act_on_trash_even_with_a_write_pat(login, resolver, pat_client, storage):
    _, owner = await login("o@example.com")
    viewer_user, viewer = await login("v@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await join_workspace(owner, viewer, ws, "v@example.com", "viewer")
    title = "A rather long title about Clos fabrics"
    pid = await add(owner, title, workspace_id=ws, year=2024)
    twin = await add(owner, title, workspace_id=ws, year=2024)
    _attach_dummy(storage.library, pid)
    assert (await owner.delete(f"{API}/papers/{pid}")).status_code == 204

    # write scopes on the viewer's own PAT do not lift the role: every trash action is 404 and nothing changes
    rw = await pat_client(viewer)
    assert (await rw.get(f"{API}/papers/trash", params={"workspace_id": ws})).status_code == 200
    assert (await rw.delete(f"{API}/papers/{twin}")).status_code == 404
    assert (await rw.post(f"{API}/papers/{pid}/restore")).status_code == 404
    assert (await rw.delete(f"{API}/papers/{pid}/permanent")).status_code == 404
    assert (await rw.delete(f"{API}/papers/trash", params={"workspace_id": ws})).status_code == 404
    merge = {"primary_id": twin, "duplicate_id": pid}
    assert (await rw.post(f"{API}/papers/merge", json=merge)).status_code == 404
    # the trashed paper itself is invisible to the viewer outside the trash list
    assert (await viewer.get(f"{API}/papers/{pid}")).status_code == 404
    assert pid not in await light_ids(viewer, workspace_id=ws)
    assert [p["id"] for p in (await trash(owner, workspace_id=ws)).json()] == [pid]
    assert _has_attachments(storage.library, pid)

    # promoted to editor, the same PAT can restore
    r = await owner.patch(f"{API}/workspaces/{ws}/members/{viewer_user.id}", json={"role": "editor"})
    assert r.status_code == 200, r.text
    assert (await rw.post(f"{API}/papers/{pid}/restore")).status_code == 200
    # removed from the workspace, the trash list is 404 as well
    assert (await rw.delete(f"{API}/papers/{twin}")).status_code == 204
    assert (await owner.delete(f"{API}/workspaces/{ws}/members/{viewer_user.id}")).status_code == 204
    assert (await rw.get(f"{API}/papers/trash", params={"workspace_id": ws})).status_code == 404
    assert (await rw.post(f"{API}/papers/{twin}/restore")).status_code == 404


async def test_watch_folder_rejects_trashed_identifier_then_ingests_after_restore(login, resolver, storage):
    _, c = await login("a@example.com")
    slug, _ = await slug_of(c)
    resolver.add(make_meta())
    r = await c.post(f"{API}/papers/metadata-only", json={"identifier": "2405.12345"})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    assert (await c.delete(f"{API}/papers/{pid}")).status_code == 204

    pool = FakePool()
    await put_watch(storage, slug, "trashed.pdf", make_pdf(WATCH_LINES))
    first = await scan_watch(storage, resolver, pool)
    assert first.ingested == [] and first.rejected == []
    second = await scan_watch(storage, resolver, pool)
    assert len(second.rejected) == 1 and second.ingested == []
    rejected_files = list((storage.watch / "_rejected" / slug).glob("*.error.txt"))
    assert len(rejected_files) == 1 and "paper_in_trash" in rejected_files[0].read_text(encoding="utf-8")
    assert pdf_files(storage.library) == [] and pool.jobs == []

    # After restoring the paper, dropping the same PDF into the watch folder attaches it.
    assert (await c.post(f"{API}/papers/{pid}/restore")).status_code == 200
    await put_watch(storage, slug, "restored.pdf", make_pdf(WATCH_LINES))
    await scan_watch(storage, resolver, pool)
    third = await scan_watch(storage, resolver, pool)
    assert len(third.ingested) == 1 and third.rejected == []
    detail = (await c.get(f"{API}/papers/{pid}")).json()
    assert detail["has_pdf"] is True and detail["status"] == "unread"
    assert pool.jobs == [("process_paper", pid)]


async def test_trash_excludes_from_search_status_and_backfill_until_restored(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    pid = await upload(c)
    await add_chunk(pid, "BGP routing in Clos fabrics scales to thousands of switches.")

    assert (await c.get(f"{API}/search/status")).json()["chunks_total"] == 1
    assert (await c.delete(f"{API}/papers/{pid}")).status_code == 204
    assert (await c.get(f"{API}/search/status")).json()["chunks_total"] == 0

    pool = FakePool()
    embedder = FakeEmbedder("fake/v1")
    queued = await backfill_embeddings_core(
        sessionmaker=get_sessionmaker(), pool=pool, embedder=embedder, state="ready"
    )
    assert queued == 0 and pool.jobs == []

    assert (await c.post(f"{API}/papers/{pid}/restore")).status_code == 200
    assert (await c.get(f"{API}/search/status")).json()["chunks_total"] == 1
    queued = await backfill_embeddings_core(
        sessionmaker=get_sessionmaker(), pool=pool, embedder=embedder, state="ready"
    )
    assert queued == 1 and pool.jobs == [("embed_paper", pid)]


async def test_deleted_by_name_becomes_null_when_deleter_is_removed(login, resolver):
    _, owner = await login("o@example.com")
    editor_user, editor = await login("e@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await join_workspace(owner, editor, ws, "e@example.com", "editor")
    pid = await add(owner, "Shared paper", workspace_id=ws)

    assert (await editor.delete(f"{API}/papers/{pid}")).status_code == 204
    item = (await trash(owner, workspace_id=ws)).json()[0]
    assert item["id"] == pid and item["deleted_by_name"] == editor_user.display_name

    # Deleting the user sets papers.deleted_by to NULL; the trashed paper remains restorable.
    async with get_sessionmaker()() as db:
        await db.execute(delete(User).where(User.id == editor_user.id))
        await db.commit()
    item = (await trash(owner, workspace_id=ws)).json()[0]
    assert item["id"] == pid and item["deleted_by_name"] is None
    assert (await owner.post(f"{API}/papers/{pid}/restore")).status_code == 200


async def test_paper_conversation_survives_trash_and_restore_then_cascades_on_purge(login, resolver, monkeypatch):
    use(monkeypatch, FakeLLM(REPLY))
    _, c = await login("a@example.com")
    pid = await add(c, "Clos fabrics")
    await add_chunk(pid, "BGP routing in Clos fabrics scales to thousands of switches.")

    r_paper = await ask(c, pid, "BGP routing")
    assert r_paper.status_code == 200, r_paper.text
    paper_cid = parse_sse(r_paper.text)[0][1]["conversation_id"]
    r_lib = await ask_all(c, "BGP routing")
    assert r_lib.status_code == 200, r_lib.text
    lib_cid = parse_sse(r_lib.text)[0][1]["conversation_id"]

    # Soft delete blocks paper-scoped chat and filter without dropping the conversation rows.
    assert (await c.delete(f"{API}/papers/{pid}")).status_code == 204
    assert (await c.get(f"{API}/chat/conversations", params={"paper_id": pid})).status_code == 404
    assert (await ask(c, pid, "BGP routing")).status_code == 404
    assert (await ask(c, pid, "BGP routing", conversation_id=paper_cid)).status_code == 404

    # Restore brings the paper's conversation back intact and continuable.
    assert (await c.post(f"{API}/papers/{pid}/restore")).status_code == 200
    assert [row["id"] for row in (await c.get(f"{API}/chat/conversations", params={"paper_id": pid})).json()] == [
        paper_cid
    ]
    follow_up = await ask(c, pid, "BGP routing", conversation_id=paper_cid)
    assert follow_up.status_code == 200, follow_up.text
    assert parse_sse(follow_up.text)[0][1]["conversation_id"] == paper_cid
    assert len((await c.get(f"{API}/chat/conversations/{paper_cid}")).json()["messages"]) == 4

    # Permanent delete cascades the paper's conversation while sparing library-wide conversations.
    assert (await c.delete(f"{API}/papers/{pid}")).status_code == 204
    assert (await c.delete(f"{API}/papers/{pid}/permanent")).status_code == 204
    assert [row["id"] for row in (await c.get(f"{API}/chat/conversations")).json()] == [lib_cid]
    async with get_sessionmaker()() as db:
        assert await db.get(ChatConversation, uuid.UUID(paper_cid)) is None
        n_msgs = (
            await db.execute(
                select(func.count()).select_from(ChatMessage).where(ChatMessage.conversation_id == uuid.UUID(paper_cid))
            )
        ).scalar_one()
        assert n_msgs == 0
