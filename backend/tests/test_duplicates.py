"""Duplicate detection and merge (specs/duplicate-merge.md)."""

import hashlib
import uuid

from sqlalchemy import func, select

from app.db.session import get_sessionmaker
from app.models import IdentifierType, Paper
from app.models.annotation import Annotation, AnnotationKind
from app.models.chat import ChatConversation, ChatMessage, ChatRole
from app.models.chunk import PaperChunk
from app.models.collection import Collection, paper_collections
from app.models.paper import PaperStatus
from app.services.duplicates import _Row, group_duplicates, normalize_title
from tests.helpers import join_workspace

API = "/api/v1"
TITLE = "Scalable BGP Routing in Clos Fabrics"


async def _ws(c, kind="personal"):
    return next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == kind)


async def _paper(workspace_id, **kw) -> uuid.UUID:
    fields = {
        "identifier": f"BF-{uuid.uuid4().hex[:10]}",
        "identifier_type": IdentifierType.internal,
        "title": TITLE,
        "year": 2024,
    }
    fields.update(kw)
    async with get_sessionmaker()() as db:
        p = Paper(workspace_id=uuid.UUID(str(workspace_id)), **fields)
        db.add(p)
        await db.commit()
        return p.id


def _pdf(storage, name: str, data: bytes) -> dict:
    rel = f"2024/{name}.pdf"
    path = storage.library / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {
        "has_pdf": True, "relative_file_path": rel, "file_sha256": hashlib.sha256(data).hexdigest(),
        "file_size": len(data), "page_count": 1,
    }


async def _groups(c, ws=None):
    r = await c.get(f"{API}/papers/duplicates", params={"workspace_id": ws} if ws else None)
    assert r.status_code == 200, r.text
    return r.json()["groups"]


def _ids(group):
    return {p["id"] for p in group["papers"]}


# ------------------------------------------------------------------ detection
def test_normalize_title():
    assert normalize_title("  Scalable  BGP-Routing: in Clos Fabrics! ") == "scalable bgp routing in clos fabrics"
    assert normalize_title("Ｓｃａｌａｂｌｅ BGP") == "scalable bgp"


def test_group_duplicates_unit():
    def row(**kw):
        base = dict(
            id=uuid.uuid4(), identifier="BF-x", identifier_type=IdentifierType.internal, doi=None, arxiv_id=None,
            title="t", year=None, has_pdf=False, file_sha256=None,
        )
        base.update(kw)
        return _Row(**base)

    a = row(doi="10.1145/ABC")
    b = row(identifier="10.1145/abc", identifier_type=IdentifierType.doi)
    c = row(doi="10.48550/arXiv.2405.12345")
    d = row(arxiv_id="2405.12345v2")
    e = row(title="Introduction", year=2020)
    f = row(title="Introduction", year=2020)
    groups = group_duplicates([a, b, c, d, e, f])
    assert sorted((sorted(map(str, g)), r) for g, r in groups) == sorted(
        [(sorted(map(str, [a.id, b.id])), ["doi"]), (sorted(map(str, [c.id, d.id])), ["arxiv"])]
    )


async def test_detects_by_doi_arxiv_file_and_title(login, storage):
    _, a = await login("a@example.com")
    ws = await _ws(a)
    d1 = await _paper(ws, doi="10.1145/3651890.ABC")
    d2 = await _paper(ws, identifier="10.1145/3651890.abc", identifier_type=IdentifierType.doi, title="Other title one")
    x1 = await _paper(ws, identifier="2405.99999", identifier_type=IdentifierType.arxiv, arxiv_id="2405.99999", title="X one")
    x2 = await _paper(ws, arxiv_id="2405.99999v3", title="X two different")
    pdf = _pdf(storage, "same", b"%PDF-1.4 same")
    f1 = await _paper(ws, title="File A something", **pdf)
    f2 = await _paper(ws, title="File B else", **pdf)
    t1 = await _paper(ws, title="Deep Learning for Network Telemetry", year=2023)
    t2 = await _paper(ws, title="deep learning for network-telemetry.", year=2023)
    # not duplicates: different year, short title, missing year
    await _paper(ws, title="Deep Learning for Network Telemetry", year=2022)
    await _paper(ws, title="Intro", year=2023)
    await _paper(ws, title="Intro", year=2023)
    await _paper(ws, title="A Survey of Many Things Here", year=None)
    await _paper(ws, title="A Survey of Many Things Here", year=None)

    groups = await _groups(a)
    by_ids = {frozenset(_ids(g)): g["reasons"] for g in groups}
    assert by_ids == {
        frozenset({str(d1), str(d2)}): ["doi"],
        frozenset({str(x1), str(x2)}): ["arxiv"],
        frozenset({str(f1), str(f2)}): ["file"],
        frozenset({str(t1), str(t2)}): ["title_year"],
    }
    first = groups[0]["papers"][0]
    assert {"annotation_count", "notes_length", "tags", "file_sha256", "created_at"} <= first.keys()


async def test_detection_is_per_workspace_and_access_checked(login, storage):
    _, a = await login("a@example.com")
    _, b = await login("b@example.com")
    wa, wb = await _ws(a), await _ws(b)
    await _paper(wa, doi="10.1145/shared")
    await _paper(wb, doi="10.1145/shared")
    assert await _groups(a) == []
    assert await _groups(b) == []
    r = await b.get(f"{API}/papers/duplicates", params={"workspace_id": wa})
    assert r.status_code == 404


# ------------------------------------------------------------------ merge
async def test_merge_moves_relations_and_deletes_duplicate(login, storage):
    user, a = await login("a@example.com")
    ws = await _ws(a)
    primary = await _paper(ws, identifier="10.1145/x", identifier_type=IdentifierType.doi, doi="10.1145/x", year=None,
                           status=PaperStatus.wishlist, notes_md="primary notes")
    data = b"%PDF-1.4 dup"
    dup = await _paper(ws, doi="10.1145/X", venue="SIGCOMM", year=2024, status=PaperStatus.reading,
                       notes_md="dup notes", **_pdf(storage, "dup", data))

    r = await a.patch(f"{API}/papers/{primary}", json={"tags": ["keep", "both"]})
    assert r.status_code == 200
    r = await a.patch(f"{API}/papers/{dup}", json={"tags": ["Both", "extra"]})
    assert r.status_code == 200
    async with get_sessionmaker()() as db:
        col = Collection(workspace_id=uuid.UUID(ws), name="C")
        db.add(col)
        await db.flush()
        await db.execute(paper_collections.insert().values(paper_id=dup, collection_id=col.id))
        db.add(Annotation(paper_id=dup, user_id=user.id, kind=AnnotationKind.highlight, page_number=1,
                          position={"x": 1}, content_text="hi"))
        chunk = PaperChunk(paper_id=dup, chunk_index=0, page_number=1, text="body text")
        db.add(chunk)
        conv = ChatConversation(user_id=user.id, workspace_id=uuid.UUID(ws), paper_id=dup, title="q")
        cross = ChatConversation(user_id=user.id, workspace_id=uuid.UUID(ws), paper_id=None, title="cross")
        db.add_all([conv, cross])
        await db.flush()
        db.add(ChatMessage(conversation_id=cross.id, role=ChatRole.assistant, content="see [1]",
                           citations=[{"ref": 1, "paper_id": str(dup), "chunk_id": str(chunk.id)},
                                      {"ref": 2, "paper_id": str(primary)}]))
        await db.commit()
        chunk_id, conv_id, cross_id, col_id = chunk.id, conv.id, cross.id, col.id

    groups = await _groups(a)
    assert len(groups) == 1 and _ids(groups[0]) == {str(primary), str(dup)}

    r = await a.post(f"{API}/papers/merge", json={"primary_id": str(primary), "duplicate_id": str(dup)})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["pdf"] == "moved_from_duplicate" and body["merged_id"] == str(dup)
    assert body["annotations_moved"] == 1 and body["annotations_discarded"] == 0 and body["conversations_moved"] == 1
    p = body["paper"]
    assert p["id"] == str(primary) and p["identifier"] == "10.1145/x"
    assert p["has_pdf"] is True and p["relative_file_path"] == "2024/dup.pdf"
    assert p["file_sha256"] == hashlib.sha256(data).hexdigest()
    assert sorted(t.lower() for t in p["tags"]) == ["both", "extra", "keep"]
    assert p["collection_ids"] == [str(col_id)]
    assert p["notes_md"] == "primary notes\n\n---\n\ndup notes"
    assert p["status"] == "reading" and p["year"] == 2024 and p["venue"] == "SIGCOMM"
    assert "2024" in (p["bibtex"] or "")

    assert (await a.get(f"{API}/papers/{dup}")).status_code == 404
    assert (storage.library / "2024/dup.pdf").exists()
    async with get_sessionmaker()() as db:
        assert (await db.get(PaperChunk, chunk_id)).paper_id == primary
        assert (await db.get(ChatConversation, conv_id)).paper_id == primary
        msg = (await db.execute(select(ChatMessage).where(ChatMessage.conversation_id == cross_id))).scalar_one()
        assert [c["paper_id"] for c in msg.citations] == [str(primary), str(primary)]
        n = (await db.execute(select(func.count()).select_from(Annotation).where(Annotation.paper_id == primary))).scalar_one()
        assert n == 1
    assert await _groups(a) == []


async def test_merge_same_file_keeps_shared_pdf(login, storage):
    _, a = await login("a@example.com")
    ws = await _ws(a)
    pdf = _pdf(storage, "same", b"%PDF-1.4 same")
    primary = await _paper(ws, **pdf)
    dup = await _paper(ws, **pdf)
    async with get_sessionmaker()() as db:
        db.add(PaperChunk(paper_id=dup, chunk_index=0, page_number=1, text="dup chunk"))
        await db.commit()
    r = await a.post(f"{API}/papers/merge", json={"primary_id": str(primary), "duplicate_id": str(dup)})
    assert r.status_code == 200 and r.json()["pdf"] == "kept_primary"
    assert (storage.library / pdf["relative_file_path"]).exists()  # still used by the primary
    async with get_sessionmaker()() as db:
        n = (await db.execute(select(func.count()).select_from(PaperChunk).where(PaperChunk.paper_id == dup))).scalar_one()
        assert n == 0


async def test_merge_different_pdfs_requires_discard(login, storage):
    user, a = await login("a@example.com")
    ws = await _ws(a)
    primary = await _paper(ws, **_pdf(storage, "p", b"%PDF-1.4 primary"))
    dup = await _paper(ws, **_pdf(storage, "d", b"%PDF-1.4 duplicate"))
    other_ws_ref = await _paper(ws, title="Unrelated paper sharing nothing", year=1999)
    async with get_sessionmaker()() as db:
        db.add(Annotation(paper_id=dup, user_id=user.id, kind=AnnotationKind.area, page_number=1, position={}))
        db.add(PaperChunk(paper_id=dup, chunk_index=0, page_number=1, text="dup chunk"))
        await db.commit()

    r = await a.post(f"{API}/papers/merge", json={"primary_id": str(primary), "duplicate_id": str(dup)})
    assert r.status_code == 409 and r.json()["detail"] == "pdf_conflict"
    assert (await a.get(f"{API}/papers/{dup}")).status_code == 200  # nothing changed

    r = await a.post(
        f"{API}/papers/merge",
        json={"primary_id": str(primary), "duplicate_id": str(dup), "discard_duplicate_pdf": True},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["pdf"] == "discarded_duplicate" and body["annotations_discarded"] == 1 and body["annotations_moved"] == 0
    assert body["paper"]["relative_file_path"] == "2024/p.pdf"
    assert not (storage.library / "2024/d.pdf").exists()
    assert (storage.library / "2024/p.pdf").exists()
    async with get_sessionmaker()() as db:
        assert (await db.execute(select(func.count()).select_from(PaperChunk))).scalar_one() == 0
        assert (await db.execute(select(func.count()).select_from(Annotation))).scalar_one() == 0
        assert await db.get(Paper, other_ws_ref) is not None


async def test_merge_does_not_delete_file_used_elsewhere(login, storage):
    _, a = await login("a@example.com")
    _, b = await login("b@example.com")
    pdf = _pdf(storage, "shared", b"%PDF-1.4 shared")
    ws = await _ws(a)
    primary = await _paper(ws, **_pdf(storage, "p", b"%PDF-1.4 primary"))
    dup = await _paper(ws, **pdf)
    await _paper(await _ws(b), **pdf)  # another workspace shares the stored file
    r = await a.post(
        f"{API}/papers/merge",
        json={"primary_id": str(primary), "duplicate_id": str(dup), "discard_duplicate_pdf": True},
    )
    assert r.status_code == 200
    assert (storage.library / pdf["relative_file_path"]).exists()


async def test_merge_validation(login, storage):
    _, a = await login("a@example.com")
    ws = await _ws(a)
    p = await _paper(ws)
    r = await a.post(f"{API}/papers/merge", json={"primary_id": str(p), "duplicate_id": str(p)})
    assert r.status_code == 422
    r = await a.post(f"{API}/papers/merge", json={"primary_id": str(p)})
    assert r.status_code == 422
    r = await a.post(f"{API}/papers/merge", json={"primary_id": str(p), "duplicate_id": str(uuid.uuid4())})
    assert r.status_code == 404


async def test_merge_permissions(login, pat_client, storage):
    _, owner = await login("o@example.com")
    _, viewer = await login("v@example.com")
    _, editor = await login("e@example.com")
    _, outsider = await login("x@example.com")
    shared = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await join_workspace(owner, viewer, shared, "v@example.com", "viewer")
    await join_workspace(owner, editor, shared, "e@example.com", "editor")
    p1 = await _paper(shared, doi="10.1145/dup")
    p2 = await _paper(shared, doi="10.1145/dup")
    merge = {"primary_id": str(p1), "duplicate_id": str(p2)}

    assert len(await _groups(viewer, shared)) == 1  # viewers may list candidates
    r = await viewer.post(f"{API}/papers/merge", json=merge)
    assert r.status_code == 404
    r = await outsider.post(f"{API}/papers/merge", json=merge)
    assert r.status_code == 404
    assert (await outsider.get(f"{API}/papers/duplicates", params={"workspace_id": shared})).status_code == 404

    ro = await pat_client(editor, scopes=("read:papers",))
    assert (await ro.post(f"{API}/papers/merge", json=merge)).status_code == 403

    # cross-workspace: both visible to the editor -> 422; a paper in someone else's workspace -> 404
    own = await _paper(await _ws(editor), doi="10.1145/dup")
    r = await editor.post(f"{API}/papers/merge", json={"primary_id": str(p1), "duplicate_id": str(own)})
    assert r.status_code == 422
    foreign = await _paper(await _ws(outsider), doi="10.1145/dup")
    r = await editor.post(f"{API}/papers/merge", json={"primary_id": str(p1), "duplicate_id": str(foreign)})
    assert r.status_code == 404
    async with get_sessionmaker()() as db:
        assert await db.get(Paper, foreign) is not None and await db.get(Paper, p2) is not None

    rw = await pat_client(editor)
    r = await rw.post(f"{API}/papers/merge", json=merge)
    assert r.status_code == 200, r.text
    assert (await owner.get(f"{API}/papers/{p2}")).status_code == 404


async def test_merge_notes_limit_rolls_back(login, storage):
    _, a = await login("a@example.com")
    ws = await _ws(a)
    p1 = await _paper(ws, notes_md="a" * 300_000)
    p2 = await _paper(ws, notes_md="b" * 300_000, venue="V")
    r = await a.post(f"{API}/papers/merge", json={"primary_id": str(p1), "duplicate_id": str(p2)})
    assert r.status_code == 422
    async with get_sessionmaker()() as db:
        assert await db.get(Paper, p2) is not None
        assert (await db.get(Paper, p1)).venue is None


async def test_merge_rejects_paper_trashed_after_access_check(login, storage, monkeypatch):
    from datetime import UTC, datetime
    import pytest
    from sqlalchemy import update
    from app.services import duplicates
    from app.services.ingest import IngestError

    user, a = await login("a@example.com")
    ws = await _ws(a)
    p1 = await _paper(ws, doi="10.1145/trash-race")
    p2 = await _paper(ws, doi="10.1145/trash-race")

    # Simulate p2 moved to trash between the API's permission check and merge_papers/_lock_pair.
    real_merge = duplicates.merge_papers

    async def trash_then_merge(*args, **kwargs):
        async with get_sessionmaker()() as other_db:
            await other_db.execute(update(Paper).where(Paper.id == p2).values(deleted_at=datetime.now(UTC)))
            await other_db.commit()
        return await real_merge(*args, **kwargs)

    monkeypatch.setattr(duplicates, "merge_papers", trash_then_merge)
    r = await a.post(f"{API}/papers/merge", json={"primary_id": str(p1), "duplicate_id": str(p2)})
    assert r.status_code == 404
    async with get_sessionmaker()() as db:
        assert await db.get(Paper, p1) is not None
        assert (await db.get(Paper, p2)).deleted_at is not None

    # Direct service check when primary is trashed (and duplicate is active).
    async with get_sessionmaker()() as db:
        await db.execute(update(Paper).where(Paper.id == p2).values(deleted_at=None))
        await db.execute(update(Paper).where(Paper.id == p1).values(deleted_at=datetime.now(UTC)))
        await db.commit()
    async with get_sessionmaker()() as db:
        with pytest.raises(IngestError) as exc_info:
            await real_merge(db, primary_id=p1, duplicate_id=p2, discard_duplicate_pdf=False, user_id=user.id)
        assert exc_info.value.status_code == 404
