"""Queueing ``enrich_paper`` where papers are created (specs/plugin-stage2-metadata.md 1, 2.1, 4; slice S4).

Like the order check in ``test_webhooks.py``, every creation path is driven for real and the papers it announced
as ``paper.created`` (recorded from ``webhooks.emit``, with or without a webhook) must be exactly the papers that
got one ``enrich_paper`` job. The API never calls a plugin: only the worker does (S3).
"""

from __future__ import annotations

import asyncio
import time
import uuid

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select

from app.core.config import get_settings
from app.db.session import get_sessionmaker
from app.models import Paper
from app.services import webhooks
from app.services.metadata_plugins import client as plugin_client
from app.services.metadata_plugins import enrich as plugin_enrich
from app.services.metadata_plugins import trigger as svc
from tests.helpers import FakePool
from tests.pdfgen import make_pdf
from tests.test_import_folder import run_job, start, zotero_export
from tests.test_watch import put, scan, slug_of

API = "/api/v1"
PLUGINS = "alpha=http://alpha.example:8080,beta=http://beta.example:8080"


@pytest.fixture
def plugins_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "metadata_plugins", SecretStr(PLUGINS))
    assert len(get_settings().metadata_plugin_list) == 2


@pytest.fixture
def plugins_off(monkeypatch):
    monkeypatch.setattr(get_settings(), "metadata_plugins", SecretStr(""))


@pytest.fixture
def created(monkeypatch):
    """Paper ids announced as ``paper.created`` through ``webhooks.emit``, in order (webhook or not)."""
    seen: list[str] = []
    original = webhooks.emit

    async def recording(workspace_id, event_type, subject_ids, **kw):
        ids = list(subject_ids)
        if event_type == "paper.created":
            seen.extend(str(i) for i in ids)
        return await original(workspace_id, event_type, ids, **kw)

    monkeypatch.setattr(webhooks, "emit", recording)
    return seen


@pytest.fixture
def no_plugin_calls(monkeypatch):
    """The API (and the creation paths) must never reach a plugin."""

    def refuse(*a, **kw):
        pytest.fail("a plugin was called outside the enrich_paper job")

    monkeypatch.setattr(plugin_client, "call_plugin", refuse)
    monkeypatch.setattr(plugin_enrich, "call_plugin", refuse)
    monkeypatch.setattr(plugin_client, "default_client_factory", refuse)


def enrich_jobs(*pools: FakePool) -> list[str]:
    return [job[1] for pool in pools for job in pool.jobs if job[0] == "enrich_paper"]


async def personal_ws(c) -> str:
    return next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


# ------------------------------------------------------------------ every creation path
async def test_every_creation_path_queues_one_enrichment(
    login, resolver, storage, enqueued, created, plugins_on, no_plugin_calls
):
    _, c = await login("owner@example.com")
    wid = await personal_ws(c)

    # metadata-only (also what the browser extension uses when it cannot fetch the PDF)
    wish = (await c.post(f"{API}/papers/metadata-only", json={"title": "A wishlist entry"})).json()["id"]
    # book
    r = await c.post(f"{API}/books", json={"isbn": "9780262033848", "title": "Introduction to Algorithms"})
    assert r.status_code == 201, r.text
    book = r.json()["id"]
    # upload of a new paper (and of a PDF for the wishlist entry: paper.pdf_attached, not queued)
    r = await c.post(f"{API}/papers/upload", files={"file": ("q.pdf", make_pdf(["other"]), "application/pdf")})
    assert r.status_code == 201, r.text
    up = r.json()["id"]
    r = await c.post(
        f"{API}/papers/upload", files={"file": ("p.pdf", make_pdf(["hello"]), "application/pdf")}, data={"paper_id": wish}
    )
    assert r.status_code == 201, r.text
    # bibliography file import: two new papers; importing it again matches them and creates nothing
    bib = b"@article{k1, title={First}, year={2020}}\n@article{k2, title={Second}, year={2021}}\n"
    for _ in range(2):
        r = await c.post(f"{API}/imports", files={"file": ("refs.bib", bib, "application/octet-stream")}, data={"workspace_id": wid})
        assert r.status_code == 200, r.text
    api_ids = list(created)
    assert len(api_ids) == 5 and {wish, book, up} <= set(api_ids)
    assert enrich_jobs(enqueued) == api_ids

    # Watch Folder (worker)
    watch_pool = FakePool()
    slug, _ = await slug_of(c)
    await put(storage, slug, "watched.pdf", make_pdf(["Watched file"], nonce="watched"))
    await scan(storage, resolver, watch_pool)
    assert (await scan(storage, resolver, watch_pool)).ingested
    # server-folder import job (worker): the records and their PDFs
    job_pool = FakePool()
    zotero_export(storage, slug)
    r = await start(c, wid)
    assert r.status_code == 202, r.text
    status, _ = await run_job(r.json()["id"], resolver, storage, job_pool)
    assert status == "done"

    worker_ids = created[len(api_ids):]
    assert len(worker_ids) >= 2
    assert enrich_jobs(watch_pool, job_pool) == worker_ids
    # one job per created paper, keyed enrich:<paper_id>, carrying the paper id only
    for pool in (enqueued, watch_pool, job_pool):
        for job in pool.jobs:
            if job[0] == "enrich_paper":
                assert len(job) == 2 and svc.enrich_job_id(job[1]) in pool.job_ids
    async with get_sessionmaker()() as db:
        total = (await db.execute(select(func.count()).select_from(Paper))).scalar_one()
    assert total == len(created) == len(set(created))


async def test_attach_trash_and_restore_do_not_queue(login, resolver, storage, enqueued, plugins_on):
    """Only ``paper.created`` starts an enrichment: not ``paper.pdf_attached`` nor a restore (2.1, 4)."""
    _, c = await login("owner@example.com")
    wish = (await c.post(f"{API}/papers/metadata-only", json={"title": "Attach later"})).json()["id"]
    assert enrich_jobs(enqueued) == [wish]
    r = await c.post(
        f"{API}/papers/upload", files={"file": ("p.pdf", make_pdf(["attach"]), "application/pdf")}, data={"paper_id": wish}
    )
    assert r.status_code == 201, r.text
    assert (await c.delete(f"{API}/papers/{wish}")).status_code == 204
    assert (await c.post(f"{API}/papers/{wish}/restore")).status_code == 200
    assert enrich_jobs(enqueued) == [wish]


# ------------------------------------------------------------------ plugins not configured
async def test_without_plugins_nothing_is_queued(login, resolver, storage, enqueued, created, plugins_off):
    _, c = await login("owner@example.com")
    wid = await personal_ws(c)
    assert (await c.post(f"{API}/papers/metadata-only", json={"title": "No plugins"})).status_code == 201
    r = await c.post(f"{API}/papers/upload", files={"file": ("q.pdf", make_pdf(["plain"]), "application/pdf")})
    assert r.status_code == 201, r.text
    bib = b"@article{k1, title={First}, year={2020}}\n"
    r = await c.post(f"{API}/imports", files={"file": ("refs.bib", bib, "application/octet-stream")}, data={"workspace_id": wid})
    assert r.status_code == 200, r.text
    assert len(created) == 3 and enrich_jobs(enqueued) == []


class Untouchable:
    def __getattr__(self, name):
        pytest.fail(f"the queue was used ({name}) although no plugin is configured")


async def test_without_plugins_neither_valkey_nor_the_database_is_touched(monkeypatch, plugins_off):
    from app.core import queue
    from app.db import session

    async def no_pool():
        pytest.fail("the Arq pool was opened although no plugin is configured")

    monkeypatch.setattr(queue, "get_arq_pool", no_pool)
    monkeypatch.setattr(session, "get_sessionmaker", lambda: pytest.fail("the database was opened"))
    assert await svc.request_enrichment([uuid.uuid4()], pool=Untouchable()) == 0
    assert await svc.request_enrichment([uuid.uuid4()]) == 0


# ------------------------------------------------------------------ duplicates are held back by the job id
async def test_duplicate_requests_are_suppressed_by_the_job_id(plugins_on):
    pool = FakePool()
    a, b = uuid.uuid4(), uuid.uuid4()
    assert await svc.request_enrichment([a, b, a], pool=pool) == 2
    assert await svc.request_enrichment([str(a)], pool=pool) == 0  # still queued: Arq refuses the same id
    assert pool.jobs == [("enrich_paper", str(a)), ("enrich_paper", str(b))]
    assert pool.job_ids == {f"enrich:{a}", f"enrich:{b}"}
    assert await svc.request_enrichment([], pool=pool) == 0


async def test_many_papers_are_queued_within_the_budget(plugins_on):
    class SlowishPool(FakePool):
        async def enqueue_job(self, name, *args, **kw):
            await asyncio.sleep(0.01)
            return await super().enqueue_job(name, *args, **kw)

    pool = SlowishPool()
    ids = [uuid.uuid4() for _ in range(500)]  # 5 s one by one; batches of ENQUEUE_CONCURRENCY fit in 2 s
    started = time.monotonic()
    assert await svc.request_enrichment(ids, pool=pool) == 500
    assert time.monotonic() - started < svc.REQUEST_TIMEOUT
    assert {job[1] for job in pool.jobs} == {str(i) for i in ids}


# ------------------------------------------------------------------ the queue cannot break the creation
class SlowPool:
    async def enqueue_job(self, *a, **kw):
        await asyncio.sleep(30)


async def test_slow_queue_gives_up_after_two_seconds(plugins_on, caplog):
    started = time.monotonic()
    assert await svc.request_enrichment([uuid.uuid4()], pool=SlowPool()) == 0
    assert time.monotonic() - started < svc.REQUEST_TIMEOUT + 1.0
    assert "could not queue enrich_paper for 1 new paper(s)" in caplog.text


async def test_slow_queue_does_not_delay_or_fail_metadata_only(login, resolver, monkeypatch, plugins_on, no_plugin_calls):
    from app.core import queue

    _, c = await login("owner@example.com")

    async def slow_pool():
        return SlowPool()

    monkeypatch.setattr(queue, "get_arq_pool", slow_pool)
    started = time.monotonic()
    r = await c.post(f"{API}/papers/metadata-only", json={"title": "Quick even with a slow queue"})
    assert r.status_code == 201, r.text
    assert time.monotonic() - started < svc.REQUEST_TIMEOUT + 1.5


async def test_broken_queue_does_not_fail_the_creation(login, resolver, storage, monkeypatch, plugins_on):
    from app.core import queue

    _, c = await login("owner@example.com")
    wid = await personal_ws(c)

    async def broken():
        raise ConnectionError("valkey is down")

    monkeypatch.setattr(queue, "get_arq_pool", broken)
    assert (await c.post(f"{API}/papers/metadata-only", json={"title": "Still saved"})).status_code == 201
    r = await c.post(f"{API}/papers/upload", files={"file": ("q.pdf", make_pdf(["kept"]), "application/pdf")})
    assert r.status_code == 201, r.text
    bib = b"@article{k1, title={First}, year={2020}}\n"
    r = await c.post(f"{API}/imports", files={"file": ("refs.bib", bib, "application/octet-stream")}, data={"workspace_id": wid})
    assert r.status_code == 200 and r.json()["new"] == 1
    assert len((await c.get(f"{API}/papers/light")).json()) == 3


async def test_broken_pool_in_the_worker_does_not_fail_the_watch_folder(login, resolver, storage, plugins_on):
    class BrokenEnrichPool(FakePool):
        async def enqueue_job(self, name, *args, **kw):
            if name == "enrich_paper":
                raise ConnectionError("valkey is down")
            return await super().enqueue_job(name, *args, **kw)

    _, c = await login("owner@example.com")
    slug, _ = await slug_of(c)
    pool = BrokenEnrichPool()
    await put(storage, slug, "watched.pdf", make_pdf(["Watched anyway"], nonce="anyway"))
    await scan(storage, resolver, pool)
    assert len((await scan(storage, resolver, pool)).ingested) == 1
    rows = (await c.get(f"{API}/papers/light")).json()
    assert len(rows) == 1 and pool.jobs == [("process_paper", rows[0]["id"])]


# ------------------------------------------------------------------ slow or broken plugins change nothing in the API
LIGHT_FIELDS = ("identifier", "title", "authors", "year", "venue", "status", "has_pdf", "relative_file_path")


async def _create_all(c) -> dict:
    out = {}
    r = await c.get(f"{API}/papers/lookup", params={"query": "arXiv:2405.12345"})
    assert r.status_code == 200, r.text
    out["lookup"] = r.json()
    r = await c.post(f"{API}/papers/metadata-only", json={"identifier": "2405.12345"})
    assert r.status_code == 201, r.text
    out["metadata_only"] = {k: r.json().get(k) for k in LIGHT_FIELDS + ("doi", "arxiv_id", "abstract", "bibtex")}
    r = await c.post(f"{API}/papers/upload", files={"file": ("q.pdf", make_pdf(["same either way"]), "application/pdf")})
    assert r.status_code == 201, r.text
    # identifier and path carry a random BF- id when nothing resolves; compare the rest
    out["upload"] = {k: r.json().get(k) for k in LIGHT_FIELDS if k not in ("identifier", "relative_file_path")}
    return out


async def test_api_answers_are_the_same_with_plugins(login, resolver, storage, enqueued, monkeypatch, no_plugin_calls):
    """The default resolver's results stand; the plugins (configured, here unreachable) only come later."""
    _, before = await login("before@example.com")
    monkeypatch.setattr(get_settings(), "metadata_plugins", SecretStr(""))
    without = await _create_all(before)
    monkeypatch.setattr(get_settings(), "metadata_plugins", SecretStr(PLUGINS))
    _, after = await login("after@example.com")
    with_plugins = await _create_all(after)
    assert with_plugins == without
    assert len(enrich_jobs(enqueued)) == 2
