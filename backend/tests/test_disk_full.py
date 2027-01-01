"""Out of disk space (ENOSPC / EDQUOT) while storing a PDF: a 507 the user can recognise, nothing left behind.

The failure is simulated by swapping the ``os`` module seen by ``app.services.storage.files`` for a proxy; no
real disk is filled.
"""

from __future__ import annotations

import errno
import os

import httpx
import pytest

from app.api.v1 import papers as papers_api
from app.services.storage import files as files_mod
from app.services.storage.files import DISK_FULL_DETAIL, is_disk_full, receive_stream
from tests.helpers import pdf_files
from tests.pdfgen import make_pdf
from tests.test_import_url import mock_factory

API = "/api/v1"
ARXIV_LINES = ["Scalable BGP Routing in Clos Fabrics", "arXiv:2405.12345v1 [cs.NI] 20 May 2024"]


def _full(code: int = errno.ENOSPC) -> OSError:
    return OSError(code, os.strerror(code))


class _FullFile:
    """Wraps the real staging file; writes fail (or, with ``on_close``, the final flush does) with ENOSPC."""

    def __init__(self, fh, *, on_close: bool, code: int) -> None:
        self._fh, self._on_close, self._code = fh, on_close, code

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self._fh.close()
        if self._on_close and exc[0] is None:
            raise _full(self._code)

    def write(self, data: bytes) -> int:
        if not self._on_close:
            raise _full(self._code)
        return len(data)


class _OsProxy:
    def __init__(self, **overrides) -> None:
        self._overrides = overrides

    def __getattr__(self, name):
        return self._overrides.get(name) or getattr(os, name)


def _fail_staging(monkeypatch, *, on_close: bool = False, code: int = errno.ENOSPC) -> None:
    proxy = _OsProxy(fdopen=lambda fd, mode: _FullFile(os.fdopen(fd, mode), on_close=on_close, code=code))
    monkeypatch.setattr(files_mod, "os", proxy)


def _fail_placement(monkeypatch) -> None:
    def link(*args, **kwargs):
        raise _full()

    monkeypatch.setattr(files_mod, "os", _OsProxy(link=link))


def incoming_empty(root) -> bool:
    d = root / ".incoming"
    return not d.exists() or not list(d.iterdir())


async def upload(c, data: bytes):
    return await c.post(f"{API}/papers/upload", files={"file": ("paper.pdf", data, "application/pdf")})


def test_is_disk_full_only_for_space_errors():
    assert is_disk_full(_full(errno.ENOSPC)) and is_disk_full(_full(errno.EDQUOT))
    assert not is_disk_full(_full(errno.EACCES)) and not is_disk_full(OSError("no errno"))
    assert not is_disk_full(ValueError("x"))


@pytest.mark.parametrize("on_close", [False, True], ids=["write", "flush-on-close"])
async def test_receive_stream_disk_full_removes_partial_file(storage, monkeypatch, on_close):
    async def chunks():
        yield b"%PDF-1.7 partial"

    _fail_staging(monkeypatch, on_close=on_close)
    with pytest.raises(OSError) as info:
        await receive_stream(chunks(), storage.library, 1000)
    assert is_disk_full(info.value)
    assert incoming_empty(storage.library)


@pytest.mark.parametrize("code", [errno.ENOSPC, errno.EDQUOT])
async def test_upload_disk_full_while_staging_is_507_without_leftovers(login, resolver, storage, enqueued, monkeypatch, code):
    _, c = await login("a@example.com")
    _fail_staging(monkeypatch, code=code)
    r = await upload(c, make_pdf(ARXIV_LINES))
    assert r.status_code == 507 and r.json() == {"detail": DISK_FULL_DETAIL}, r.text
    assert pdf_files(storage.library) == [] and incoming_empty(storage.library) and enqueued.jobs == []
    assert (await c.get(f"{API}/papers/light")).headers["X-Total-Count"] == "0"


async def test_upload_disk_full_while_placing_is_507_without_db_row(login, resolver, storage, enqueued, monkeypatch):
    _, c = await login("a@example.com")
    _fail_placement(monkeypatch)
    r = await upload(c, make_pdf(ARXIV_LINES))
    assert r.status_code == 507 and r.json() == {"detail": DISK_FULL_DETAIL}, r.text
    assert pdf_files(storage.library) == [] and incoming_empty(storage.library) and enqueued.jobs == []
    assert (await c.get(f"{API}/papers/light")).headers["X-Total-Count"] == "0"

    # Once space is back the same file goes in normally (nothing half-registered blocks it).
    monkeypatch.setattr(files_mod, "os", os)
    r = await upload(c, make_pdf(ARXIV_LINES))
    assert r.status_code == 201, r.text


async def test_upload_disk_full_keeps_wishlist_entry_without_pdf(login, resolver, storage, enqueued, monkeypatch):
    _, c = await login("a@example.com")
    r = await c.post(f"{API}/papers/metadata-only", json={"identifier": "2405.12345"})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    _fail_placement(monkeypatch)
    r = await c.post(
        f"{API}/papers/upload",
        files={"file": ("paper.pdf", make_pdf(ARXIV_LINES), "application/pdf")},
        data={"paper_id": pid},
    )
    assert r.status_code == 507, r.text
    p = (await c.get(f"{API}/papers/{pid}")).json()
    assert p["has_pdf"] is False and p["relative_file_path"] is None and p["status"] == "wishlist"
    assert pdf_files(storage.library) == [] and incoming_empty(storage.library)


async def test_import_url_disk_full_is_507(login, resolver, storage, enqueued, monkeypatch):
    data = make_pdf(ARXIV_LINES)

    def handler(request):
        return httpx.Response(200, content=data, headers={"content-type": "application/pdf"})

    monkeypatch.setattr(papers_api, "_http_client_factory", mock_factory(handler))
    _, c = await login("a@example.com")
    _fail_staging(monkeypatch)
    r = await c.post(f"{API}/papers/import-url", json={"url": "https://example.org/paper.pdf"})
    assert r.status_code == 507 and r.json() == {"detail": DISK_FULL_DETAIL}, r.text
    assert pdf_files(storage.library) == [] and incoming_empty(storage.library) and enqueued.jobs == []


def test_watch_folder_retries_disk_full_instead_of_rejecting():
    """A full disk is transient for the watcher: the file stays in place and is retried (up to MAX_ATTEMPTS)
    instead of being moved to _rejected/ on the first try."""
    from app.services.ingest import IngestError
    from app.workers.tasks import _is_permanent

    assert _is_permanent(IngestError(507, DISK_FULL_DETAIL)) is False
    assert _is_permanent(_full()) is False
