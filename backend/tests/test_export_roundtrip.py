"""End-to-end API round-trip tests for Zotero RDF export -> import across workspaces.

Verifies that papers, tags, nested collections, notes, annotations exported to notes, and PDF attachments
(via server-folder import jobs) survive a full export -> import cycle, and that re-importing is idempotent.
"""

from __future__ import annotations

import hashlib
import shutil
import uuid

import pytest

from app.db.session import get_sessionmaker
from app.services.import_job import run_import_job
from tests.helpers import FakePool, make_meta
from tests.pdfgen import make_pdf

API = "/api/v1"


@pytest.fixture(autouse=True)
def _relaxed_rate_limits(monkeypatch):
    from app.api.v1 import export as export_api
    from app.api.v1 import import_jobs, imports

    monkeypatch.setattr(export_api, "EXPORT_RATE_LIMIT", 1000)
    monkeypatch.setattr(imports, "COMMIT_RATE_LIMIT", 1000)
    monkeypatch.setattr(imports, "PREVIEW_RATE_LIMIT", 1000)
    monkeypatch.setattr(import_jobs, "START_RATE_LIMIT", 1000)


async def personal_ws(c) -> dict:
    return next(w for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


async def _collection_paths_by_id(c, ws_id: str) -> dict[str, list[str]]:
    cols = (await c.get(f"{API}/collections", params={"workspace_id": ws_id})).json()
    by_id = {col["id"]: col for col in cols}

    def path(cid: str) -> list[str]:
        parts: list[str] = []
        cur: str | None = cid
        while cur is not None and cur in by_id:
            parts.append(by_id[cur]["name"])
            cur = by_id[cur]["parent_id"]
        parts.reverse()
        return parts

    return {cid: path(cid) for cid in by_id}


def _annot_pos(page: int, y1: float) -> dict:
    return {
        "boundingRect": {"x1": 10.0, "y1": y1, "x2": 120.0, "y2": y1 + 20.0, "width": 600.0, "height": 800.0, "pageNumber": page},
        "rects": [],
    }


async def test_zotero_rdf_roundtrip_preserves_papers_tags_collections_notes_and_exported_annotations(
    login, resolver, storage, enqueued
):
    _, c = await login("a@example.com")
    src = (await personal_ws(c))["id"]

    # Nested collections: Thesis -> Related work -> Methods, plus top-level Reading
    c_thesis = (await c.post(f"{API}/collections", json={"workspace_id": src, "name": "Thesis"})).json()
    c_related = (
        await c.post(f"{API}/collections", json={"workspace_id": src, "name": "Related work", "parent_id": c_thesis["id"]})
    ).json()
    c_methods = (
        await c.post(f"{API}/collections", json={"workspace_id": src, "name": "Methods", "parent_id": c_related["id"]})
    ).json()
    c_reading = (await c.post(f"{API}/collections", json={"workspace_id": src, "name": "Reading"})).json()

    # Paper 1: uploaded PDF with DOI, tags, nested collections, notes, and PDF annotations exported to notes
    resolver.add(make_meta(identifier="10.4100/clos", title="Scalable BGP in Clos Fabrics", year=2024))
    pdf_bytes = make_pdf(["BGP Clos routing full text"], title="Clos Routing", nonce="clos-roundtrip")
    r = await c.post(
        f"{API}/papers/upload",
        files={"file": ("clos.pdf", pdf_bytes, "application/pdf")},
        data={"workspace_id": src, "identifier": "10.4100/clos"},
    )
    assert r.status_code == 201, r.text
    p1 = r.json()
    r = await c.patch(
        f"{API}/papers/{p1['id']}",
        json={
            "title": "Scalable BGP in Clos Fabrics",
            "authors": [{"family": "Müller", "given": "Zoë"}, {"family": "Chan"}],
            "year": 2024,
            "venue": "SIGCOMM",
            "tags": ["bgp", "networking"],
            "collection_ids": [c_related["id"], c_reading["id"]],
            "notes_md": "Initial summary: a < b < c.",
        },
    )
    assert r.status_code == 200, r.text

    # Add two PDF annotations and export them to notes_md
    for payload in (
        {"kind": "highlight", "page_number": 1, "position": _annot_pos(1, 100.0), "content_text": "BGP churn reduction", "comment": "key metric"},
        {"kind": "underline", "page_number": 1, "position": _annot_pos(1, 200.0), "content_text": "Clos topology"},
    ):
        ar = await c.post(f"{API}/papers/{p1['id']}/annotations", json=payload)
        assert ar.status_code == 201, ar.text
    ex_ann = await c.post(f"{API}/papers/{p1['id']}/annotations/export-to-notes", json={"author": "all", "lang": "en"})
    assert ex_ann.status_code == 200 and ex_ann.json()["appended"] is True, ex_ann.text
    p1_src_detail = (await c.get(f"{API}/papers/{p1['id']}")).json()
    assert "## Annotations" in p1_src_detail["notes_md"] and "BGP churn reduction" in p1_src_detail["notes_md"]

    # Paper 2: arXiv wishlist paper in a 3-level nested collection
    r = await c.post(
        f"{API}/papers/metadata-only",
        json={
            "workspace_id": src,
            "title": "Attention Is All You Need",
            "authors": [{"family": "Vaswani", "given": "Ashish"}],
            "year": 2017,
            "tags": ["nlp", "transformers"],
        },
    )
    assert r.status_code == 201, r.text
    p2 = r.json()
    r = await c.patch(
        f"{API}/papers/{p2['id']}",
        json={"collection_ids": [c_methods["id"]], "notes_md": "Reading group notes"},
    )
    assert r.status_code == 200, r.text

    # Paper 3: trashed paper must NOT appear in export
    trashed = (
        await c.post(f"{API}/papers/metadata-only", json={"workspace_id": src, "title": "Trashed Secret Paper"})
    ).json()
    assert (await c.delete(f"{API}/papers/{trashed['id']}")).status_code == 204

    # Export source workspace as Zotero RDF
    exported = await c.get(f"{API}/export", params={"format": "zotero_rdf", "workspace_id": src})
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"].startswith("application/rdf+xml")
    assert exported.headers["content-disposition"] == 'attachment; filename="biblioflow-export.rdf"'
    assert exported.headers["x-total-count"] == "2"
    assert "Trashed Secret Paper" not in exported.text

    # Import into a brand-new workspace via POST /api/v1/imports
    dst = (await c.post(f"{API}/workspaces", json={"name": "Destination"})).json()["id"]
    files = {"file": ("biblioflow-export.rdf", exported.content, "application/rdf+xml")}
    imp = await c.post(f"{API}/imports", files=files, data={"workspace_id": dst})
    assert imp.status_code == 200, imp.text
    summary = imp.json()
    assert summary["format"] == "zotero_rdf"
    assert (summary["new"], summary["matched"], summary["unreadable"]) == (2, 0, 0)
    assert summary["with_attachments"] == 1
    assert summary["collections_created"] == 4

    dst_rows = {p["title"]: p for p in (await c.get(f"{API}/papers/light", params={"workspace_id": dst})).json()}
    assert set(dst_rows) == {"Scalable BGP in Clos Fabrics", "Attention Is All You Need"}

    dst_paths = await _collection_paths_by_id(c, dst)
    d1 = (await c.get(f"{API}/papers/{dst_rows['Scalable BGP in Clos Fabrics']['id']}")).json()
    assert d1["identifier"] == "10.4100/clos" and d1["year"] == 2024 and d1["venue"] == "SIGCOMM"
    assert d1["authors"] == [{"family": "Müller", "given": "Zoë"}, {"family": "Chan", "given": None}]
    assert sorted(d1["tags"]) == ["bgp", "networking"]
    assert sorted(dst_paths[cid] for cid in d1["collection_ids"]) == [["Reading"], ["Thesis", "Related work"]]
    assert d1["notes_md"] == p1_src_detail["notes_md"]

    d2 = (await c.get(f"{API}/papers/{dst_rows['Attention Is All You Need']['id']}")).json()
    assert sorted(d2["tags"]) == ["nlp", "transformers"]
    assert [dst_paths[cid] for cid in d2["collection_ids"]] == [["Thesis", "Related work", "Methods"]]
    assert d2["notes_md"] == "Reading group notes"

    # Re-importing the exact same export into the destination workspace is idempotent
    again = await c.post(f"{API}/imports", files=files, data={"workspace_id": dst})
    assert again.status_code == 200, again.text
    assert (again.json()["new"], again.json()["matched"], again.json()["tags_added"], again.json()["notes_added"]) == (
        0, 2, 0, 0
    )


async def test_zotero_rdf_folder_import_roundtrip_preserves_pdf_attachments(login, resolver, storage, enqueued):
    """Export Zotero RDF + copy library PDFs into the target workspace's import folder -> import job attaches PDFs."""
    from app.core.config import get_settings

    _, c = await login("a@example.com")
    src = (await personal_ws(c))["id"]

    c_root = (await c.post(f"{API}/collections", json={"workspace_id": src, "name": "Systems"})).json()
    c_sub = (
        await c.post(f"{API}/collections", json={"workspace_id": src, "name": "Routing", "parent_id": c_root["id"]})
    ).json()

    resolver.add(make_meta(identifier="10.4200/pdf-rt", title="Portable PDF Paper", year=2025))
    pdf_bytes = make_pdf(["Exact PDF content for roundtrip"], title="PDF Roundtrip", nonce="pdf-roundtrip-1")
    expected_sha = hashlib.sha256(pdf_bytes).hexdigest()

    r = await c.post(
        f"{API}/papers/upload",
        files={"file": ("routing.pdf", pdf_bytes, "application/pdf")},
        data={"workspace_id": src, "identifier": "10.4200/pdf-rt"},
    )
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["has_pdf"] is True and p["relative_file_path"]
    r = await c.patch(
        f"{API}/papers/{p['id']}",
        json={
            "title": "Portable PDF Paper",
            "year": 2025,
            "tags": ["portable", "pdf"],
            "collection_ids": [c_sub["id"]],
            "notes_md": "Carry this note with the PDF.",
        },
    )
    assert r.status_code == 200, r.text

    # Export Zotero RDF from source workspace
    exported = await c.get(f"{API}/export", params={"format": "zotero_rdf", "workspace_id": src})
    assert exported.status_code == 200, exported.text

    # Stage exported RDF + library PDF in the destination workspace's server import folder
    dst_ws = (await c.post(f"{API}/workspaces", json={"name": "Migrated"})).json()
    dst_id, dst_slug = dst_ws["id"], dst_ws["slug"]
    import_root = storage.imports / dst_slug
    import_root.mkdir(parents=True)
    (import_root / "biblioflow-export.rdf").write_bytes(exported.content)

    src_pdf_path = storage.library / p["relative_file_path"]
    staged_pdf_path = import_root / p["relative_file_path"]
    staged_pdf_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_pdf_path, staged_pdf_path)

    # Start and run the server-folder import job
    started = await c.post(f"{API}/workspaces/{dst_id}/import-jobs", json={"source": "biblioflow-export.rdf"})
    assert started.status_code == 202, started.text
    job_id = started.json()["id"]

    pool = FakePool()
    status = await run_import_job(
        uuid.UUID(job_id),
        sessionmaker=get_sessionmaker(),
        import_dir=storage.imports,
        library_root=storage.library,
        max_bytes=get_settings().max_upload_bytes,
        resolver=resolver,
        enqueue_pool=pool,
    )
    assert status == "done"

    job = (await c.get(f"{API}/workspaces/{dst_id}/import-jobs/{job_id}")).json()
    assert (job["new"], job["matched"], job["unreadable"]) == (1, 0, 0)
    assert (job["with_attachments"], job["pdfs_attached"], job["pdfs_failed"], job["problems"]) == (1, 1, 0, [])

    (migrated,) = (await c.get(f"{API}/papers/light", params={"workspace_id": dst_id})).json()
    assert migrated["title"] == "Portable PDF Paper"
    assert migrated["identifier"] == "10.4200/pdf-rt"
    assert migrated["has_pdf"] is True and migrated["status"] == "unread"
    assert sorted(migrated["tags"]) == ["pdf", "portable"]

    detail = (await c.get(f"{API}/papers/{migrated['id']}")).json()
    assert detail["notes_md"] == "Carry this note with the PDF."
    dst_paths = await _collection_paths_by_id(c, dst_id)
    assert [dst_paths[cid] for cid in detail["collection_ids"]] == [["Systems", "Routing"]]

    downloaded = await c.get(f"{API}/papers/{migrated['id']}/file")
    assert downloaded.status_code == 200
    assert hashlib.sha256(downloaded.content).hexdigest() == expected_sha


async def test_zotero_rdf_export_pat_and_empty_workspace(login, pat_client, resolver):
    _, owner = await login("a@example.com")
    pat = await pat_client(owner, scopes=("read:papers",))
    r = await pat.get(f"{API}/export", params={"format": "zotero_rdf"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/rdf+xml")
    assert r.headers["x-total-count"] == "0"
    assert "<rdf:RDF" in r.text
