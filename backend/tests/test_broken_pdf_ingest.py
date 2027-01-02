"""Broken, password-protected and non-PDF files through every ingest path (v1.0 stabilisation).

Each failure must be a 4xx (never 500), leave no paper row, no file in the library and no queued job, and must
not touch a wishlist paper it was meant to attach to — so that the same request with a good PDF succeeds
afterwards (the retry path). test_upload.py / test_upload_storage_boundaries.py / test_watch.py cover the
plain "garbage after %PDF-" and "not a PDF" cases; this file adds encryption and the retry / wishlist state.
"""

import io

from pypdf import PdfReader, PdfWriter
from sqlalchemy import func, select

from app.db.session import get_sessionmaker
from app.models import Paper
from tests.helpers import FakePool, pdf_files
from tests.pdfgen import make_pdf
from tests.test_watch import put, scan, slug_of

API = "/api/v1"
ARXIV_LINES = ["Scalable BGP Routing in Clos Fabrics", "arXiv:2405.12345v1 [cs.NI] 20 May 2024"]


def encrypted(data: bytes, user_password: str) -> bytes:
    writer = PdfWriter()
    writer.append(PdfReader(io.BytesIO(data)))
    writer.encrypt(user_password=user_password, owner_password="owner")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


async def upload(c, data, name="paper.pdf", **form):
    return await c.post(f"{API}/papers/upload", files={"file": (name, data, "application/pdf")}, data=form)


async def paper_count() -> int:
    async with get_sessionmaker()() as db:
        return (await db.execute(select(func.count()).select_from(Paper))).scalar_one()


def incoming_empty(root):
    d = root / ".incoming"
    return not d.exists() or not list(d.iterdir())


async def test_password_protected_upload_is_422_and_leaves_nothing(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    r = await upload(c, encrypted(make_pdf(ARXIV_LINES), "secret"))
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "Invalid PDF: password-protected PDF"
    assert await paper_count() == 0
    assert pdf_files(storage.library) == [] and incoming_empty(storage.library) and enqueued.jobs == []

    # The same paper without the password goes through (nothing was reserved by the failed attempt)
    r = await upload(c, make_pdf(ARXIV_LINES))
    assert r.status_code == 201, r.text
    assert r.json()["identifier"] == "2405.12345"


async def test_empty_user_password_pdf_is_accepted(login, resolver, storage, enqueued):
    """Owner-password-only PDFs (printing / copying restrictions) open without a password and are normal papers."""
    _, c = await login("a@example.com")
    r = await upload(c, encrypted(make_pdf(ARXIV_LINES), ""))
    assert r.status_code == 201, r.text
    assert r.json()["has_pdf"] is True and r.json()["page_count"] == 1
    assert enqueued.jobs == [("process_paper", r.json()["id"])]


async def test_bad_pdf_for_a_wishlist_paper_keeps_it_and_retry_attaches(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    w = (await c.post(f"{API}/papers/metadata-only", json={"identifier": "2405.12345"})).json()
    good = make_pdf(ARXIV_LINES)
    bad = [
        (b"<html>login required</html>", 415),
        (good[: len(good) // 2], 422),
        (encrypted(good, "secret"), 422),
    ]
    for data, status in bad:
        for form in ({}, {"paper_id": w["id"]}):  # matched by identifier, and attached explicitly
            r = await upload(c, data, **form)
            assert r.status_code == status, (form, r.text)
    p = (await c.get(f"{API}/papers/{w['id']}")).json()
    assert p["has_pdf"] is False and p["status"] == "wishlist" and p["relative_file_path"] is None
    assert await paper_count() == 1
    assert pdf_files(storage.library) == [] and incoming_empty(storage.library) and enqueued.jobs == []

    r = await upload(c, good, paper_id=w["id"])
    assert r.status_code == 201, r.text
    assert r.json()["id"] == w["id"] and r.json()["has_pdf"] is True


async def test_watch_folder_rejects_password_protected_pdf_with_reason(login, resolver, storage):
    _, c = await login("a@example.com")
    slug, _ = await slug_of(c)
    pool = FakePool()
    await put(storage, slug, "locked.pdf", encrypted(make_pdf(ARXIV_LINES), "secret"))
    await scan(storage, resolver, pool)
    res = await scan(storage, resolver, pool)
    assert res.ingested == [] and len(res.rejected) == 1
    rej = storage.watch / "_rejected" / slug
    assert (rej / "locked.pdf").is_file()
    assert "password-protected" in (rej / "locked.pdf.error.txt").read_text()
    assert await paper_count() == 0 and pdf_files(storage.library) == [] and pool.jobs == []
