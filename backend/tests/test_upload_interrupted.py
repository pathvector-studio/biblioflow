"""Interrupted uploads (client disconnects mid-body, truncated body, failure or cancellation during ingest)
leave no paper row, no staged ``.part`` file and no unreferenced PDF in the library."""

import asyncio

import pytest
from sqlalchemy import func, select

from app.db.session import get_sessionmaker
from app.models import Paper
from tests.conftest import ORIGIN
from tests.helpers import pdf_files
from tests.pdfgen import make_pdf

API = "/api/v1"
ARXIV_LINES = ["Scalable BGP Routing in Clos Fabrics", "arXiv:2405.12345v1 [cs.NI] 20 May 2024"]
BOUNDARY = "bf-test-boundary"


def incoming_empty(root):
    d = root / ".incoming"
    return not d.exists() or not list(d.iterdir())


async def paper_count() -> int:
    async with get_sessionmaker()() as db:
        return (await db.execute(select(func.count()).select_from(Paper))).scalar_one()


def multipart(data: bytes) -> bytes:
    return (
        f"--{BOUNDARY}\r\n"
        'Content-Disposition: form-data; name="file"; filename="paper.pdf"\r\n'
        "Content-Type: application/pdf\r\n\r\n"
    ).encode() + data + f"\r\n--{BOUNDARY}--\r\n".encode()


async def raw_upload(client, parts: list[bytes], *, disconnect: bool, declared_length: int):
    """Drive the ASGI app directly: send ``parts`` as body chunks, then either ``http.disconnect`` or end."""
    from app.main import app

    cookie = "; ".join(f"{k}={v}" for k, v in client.cookies.items())
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": f"{API}/papers/upload",
        "raw_path": f"{API}/papers/upload".encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"testserver"),
            (b"origin", ORIGIN.encode()),
            (b"cookie", cookie.encode()),
            (b"content-type", f"multipart/form-data; boundary={BOUNDARY}".encode()),
            (b"content-length", str(declared_length).encode()),
        ],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 443),
    }
    queue = [{"type": "http.request", "body": p, "more_body": True} for p in parts]
    if disconnect:
        queue.append({"type": "http.disconnect"})
    else:
        queue[-1]["more_body"] = False
    sent: list[dict] = []

    async def receive():
        if queue:
            return queue.pop(0)
        await asyncio.sleep(3600)  # pragma: no cover - the app must not wait for more

    async def send(message):
        sent.append(message)

    try:
        await asyncio.wait_for(app(scope, receive, send), 10)
    except Exception as exc:  # noqa: BLE001 - a disconnect may surface as an exception; the state check matters
        return sent, exc
    return sent, None


async def test_disconnect_mid_body_leaves_nothing(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    body = multipart(make_pdf(ARXIV_LINES, pages=3))
    half = len(body) // 2
    await raw_upload(c, [body[:half]], disconnect=True, declared_length=len(body))
    assert await paper_count() == 0
    assert pdf_files(storage.library) == [] and incoming_empty(storage.library)
    assert enqueued.jobs == []


async def test_truncated_body_is_rejected_and_leaves_nothing(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    body = multipart(make_pdf(ARXIV_LINES, pages=3))
    sent, _ = await raw_upload(c, [body[: len(body) // 2]], disconnect=False, declared_length=len(body))
    start = next((m for m in sent if m["type"] == "http.response.start"), None)
    assert start is None or start["status"] >= 400
    assert await paper_count() == 0
    assert pdf_files(storage.library) == [] and incoming_empty(storage.library)
    assert enqueued.jobs == []


async def upload(c, data, **form):
    return await c.post(f"{API}/papers/upload", files={"file": ("paper.pdf", data, "application/pdf")}, data=form)


@pytest.mark.parametrize("exc", [asyncio.CancelledError, RuntimeError])
async def test_failure_after_placement_removes_new_file(login, resolver, storage, enqueued, monkeypatch, exc):
    from app.services import ingest

    _, c = await login("a@example.com")
    orig = ingest._flush_retrying_citekey

    async def interrupted(db, attempt):
        raise exc("interrupted")

    monkeypatch.setattr(ingest, "_flush_retrying_citekey", interrupted)
    with pytest.raises(BaseException):
        await upload(c, make_pdf(ARXIV_LINES))
    monkeypatch.setattr(ingest, "_flush_retrying_citekey", orig)
    assert await paper_count() == 0
    assert pdf_files(storage.library) == [] and incoming_empty(storage.library)
    assert enqueued.jobs == []
    # a retry goes through and lands on the normal path (no ``_2`` left behind by the failed attempt)
    r = await upload(c, make_pdf(ARXIV_LINES))
    assert r.status_code == 201 and r.json()["relative_file_path"].endswith("clos-fabrics.pdf")


async def test_conflict_after_placement_leaves_no_file(login, resolver, storage, enqueued, monkeypatch):
    """A concurrent insert of the same identifier surfaces as a 409 at flush; the file placed for it is removed."""
    from app.services import ingest

    _, c = await login("a@example.com")
    first = await upload(c, make_pdf(ARXIV_LINES))
    assert first.status_code == 201

    async def not_found(db, workspace_id, identifier):  # simulate the other request committing after our lookup
        return None

    monkeypatch.setattr(ingest, "_find_by_identifier", not_found)
    r = await upload(c, make_pdf(ARXIV_LINES, nonce="other bytes"))  # different bytes -> placed as ``_2``
    assert r.status_code == 409
    assert await paper_count() == 1
    assert pdf_files(storage.library) == [storage.library / first.json()["relative_file_path"]]
    assert incoming_empty(storage.library)


async def test_failure_keeps_a_reused_shared_file(login, resolver, storage, enqueued, monkeypatch):
    """Identical bytes in another workspace share one file; a failed second ingest must not remove it."""
    from app.services import ingest

    _, a = await login("a@example.com")
    _, b = await login("b@example.com")
    data = make_pdf(ARXIV_LINES)
    ra = await upload(a, data)
    assert ra.status_code == 201

    async def interrupted(db, attempt):
        raise asyncio.CancelledError("interrupted")

    monkeypatch.setattr(ingest, "_flush_retrying_citekey", interrupted)
    with pytest.raises(BaseException):
        await upload(b, data)
    assert await paper_count() == 1
    assert (storage.library / ra.json()["relative_file_path"]).read_bytes() == data
    assert incoming_empty(storage.library)
