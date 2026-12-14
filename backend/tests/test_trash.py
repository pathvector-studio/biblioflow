"""Trash and restore: soft delete, the trash list, restore, permanent delete and emptying the trash."""
import uuid

from sqlalchemy import func, select

from app.db.session import get_sessionmaker
from app.models import Annotation, Paper
from app.models.chunk import PaperChunk
from tests.helpers import join_workspace, make_meta, pdf_files
from tests.pdfgen import make_pdf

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
