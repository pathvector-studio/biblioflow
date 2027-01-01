"""Retrying or double-submitting the same PDF never adds a second paper or file (v1.0 stabilization).

PDFs with a DOI / arXiv id already land on the existing paper through the identifier (test_upload.py). A PDF
without one gets a fresh ``BF-`` id on every ingest, so the same bytes are matched by their sha256 instead.
"""

import asyncio

from tests.helpers import pdf_files
from tests.pdfgen import make_pdf
from tests.test_watch import put, scan, slug_of

API = "/api/v1"
NO_ID = ["no identifiers in this one"]


async def upload(c, data, name="paper.pdf"):
    return await c.post(f"{API}/papers/upload", files={"file": (name, data, "application/pdf")})


async def total(c) -> int:
    return int((await c.get(f"{API}/papers/light")).headers["X-Total-Count"])


async def test_retried_upload_without_identifier_lands_on_existing(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    data = make_pdf(NO_ID, title="A Study of Things")
    first = await upload(c, data)
    assert first.status_code == 201 and first.json()["identifier_type"] == "internal"
    again = await upload(c, data, name="renamed copy.pdf")  # a retry, even under another file name
    assert again.status_code == 409
    assert again.json() == {"detail": "Paper already has a PDF", "paper_id": first.json()["id"]}
    assert await total(c) == 1 and len(pdf_files(storage.library)) == 1
    assert len(enqueued.jobs) == 1

    # Different bytes are a different paper; the same bytes in another workspace are that workspace's own paper.
    assert (await upload(c, make_pdf(NO_ID, title="A Study of Things", nonce="other"))).status_code == 201
    _, b = await login("b@example.com")
    assert (await upload(b, data)).status_code == 201
    assert await total(c) == 2 and await total(b) == 1


async def test_concurrent_double_submit_creates_one_paper(login, make_client, resolver, storage, enqueued):
    _, c1 = await login("a@example.com")
    c2 = make_client()
    c2.cookies.update(c1.cookies)
    data = make_pdf(NO_ID, title="Double Click")
    r1, r2 = await asyncio.gather(upload(c1, data), upload(c2, data))
    assert sorted([r1.status_code, r2.status_code]) == [201, 409]
    created = r1 if r1.status_code == 201 else r2
    dup = r2 if created is r1 else r1
    assert dup.json()["paper_id"] == created.json()["id"]
    assert await total(c1) == 1


async def test_same_bytes_in_trash_is_not_revived_silently(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    data = make_pdf(NO_ID, title="Trashed Thing")
    p = (await upload(c, data)).json()
    assert (await c.delete(f"{API}/papers/{p['id']}")).status_code == 204
    r = await upload(c, data)
    assert r.status_code == 409 and r.json() == {"detail": "paper_in_trash", "paper_id": p["id"]}
    assert await total(c) == 0 and len((await c.get(f"{API}/papers/trash")).json()) == 1


async def test_watch_folder_redrop_is_rejected_not_duplicated(login, resolver, storage):
    from tests.helpers import FakePool

    _, c = await login("a@example.com")
    slug, _ = await slug_of(c)
    pool = FakePool()
    data = make_pdf(NO_ID, title="Dropped Twice")
    await put(storage, slug, "one.pdf", data)
    await scan(storage, resolver, pool)
    assert len((await scan(storage, resolver, pool)).ingested) == 1
    again = await put(storage, slug, "two.pdf", data)
    await scan(storage, resolver, pool)
    res = await scan(storage, resolver, pool)
    assert res.ingested == [] and res.rejected == [str(again)]
    assert await total(c) == 1 and len(pdf_files(storage.library)) == 1
