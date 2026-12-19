"""``enrich_paper`` across a worker restart (specs/plugin-stage2-metadata.md 4, "worker の再起動"; 12 had covered it
only through idempotency).

The job is queued for real (``trigger.request_enrichment`` on an Arq pool over the test Valkey, in a queue of this
test's own) and the pool is closed, so only Valkey holds it. A first ``arq.Worker`` built from
``WorkerSettings.functions`` starts it and is stopped while the plugin is answering; a second worker, built afresh,
picks up the job left in Valkey and finishes it. Two ways to stop:

- graceful (``docker compose stop`` / ``restart`` send SIGTERM): Arq cancels the job, releases it, keeps it queued;
- hard (SIGKILL, a crash): nothing is cleaned up and the job's in-progress lease stays until it expires.

No step waits on a guess: the plugin signals when it is called and only then is the first worker stopped, and the
second worker runs in burst mode (it returns once the queue is empty). In the hard case the lease is made to run
out at once instead of after ``in_progress_timeout_s`` (``test_lease_left_by_a_killed_worker`` pins that value).
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from arq import create_pool
from arq.connections import ArqRedis, RedisSettings
from arq.constants import in_progress_key_prefix, job_key_prefix, result_key_prefix, retry_key_prefix
from arq.worker import Worker
from pydantic import SecretStr

from app.core.config import get_settings
from app.services.metadata_plugins import enrich as svc
from app.services.metadata_plugins import trigger
from tests.test_metadata_plugin_enrich import DOI, FULL, Plugins, add_paper, found, personal_ws, row

# Arq's own Worker.close() calls the redis client's deprecated close(); not this code's concern.
pytestmark = pytest.mark.filterwarnings("ignore:Call to deprecated close:DeprecationWarning")

WAIT = 30  # seconds; an upper bound only (every wait below ends on an event or an empty queue)
DONE = {"queued": False, "stored": False, "in_progress": False, "tries": 0}


def redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(get_settings().redis_url.get_secret_value())


@contextlib.asynccontextmanager
async def arq_pool(queue: str) -> AsyncIterator[ArqRedis]:
    pool = await create_pool(redis_settings(), default_queue_name=queue)
    try:
        yield pool
    finally:
        await pool.aclose()


@pytest.fixture
async def queue_name(clean) -> AsyncIterator[str]:
    """A queue of this test's own: no running worker and no other test sees its jobs. Removed afterwards."""
    name = f"bf:test:enrich-restart:{uuid.uuid4().hex[:8]}"
    yield name
    async with arq_pool(name) as pool:
        await pool.delete(name, name + ":health-check")


class Alpha:
    """The plugin ``alpha``: the first call hangs until the worker running it is stopped; later calls answer."""

    def __init__(self) -> None:
        self.called = asyncio.Event()
        self.plugins = Plugins(alpha=self.respond)
        self.attempts: list[int] = []  # ``attempt`` (Arq's job_try) of every enrich_paper run

    async def respond(self, request: httpx.Request) -> httpx.Response:
        if self.plugins.calls["alpha"] == 1:
            self.called.set()
            await asyncio.Event().wait()  # never set: cancelled when the first worker stops
        return found(**FULL)(request)


@pytest.fixture
def alpha(monkeypatch) -> Alpha:
    """``METADATA_PLUGINS`` names ``alpha``; the job's plugin calls go to ``Alpha`` (the job code is unchanged)."""
    monkeypatch.setattr(get_settings(), "metadata_plugins", SecretStr("alpha=http://alpha.example:8080"))
    fake = Alpha()
    original = svc.enrich

    async def enrich(paper_id, *, attempt, **kw):
        fake.attempts.append(attempt)
        return await original(paper_id, attempt=attempt, client_factory=fake.plugins.factory, **kw)

    monkeypatch.setattr(svc, "enrich", enrich)
    return fake


def new_worker(queue: str, *, burst: bool = False) -> Worker:
    """A worker as ``arq app.workers.settings.WorkerSettings`` builds it, on ``queue`` (no cron, no signal handlers)."""
    from app.workers.settings import WorkerSettings

    return Worker(
        functions=WorkerSettings.functions,
        queue_name=queue,
        redis_settings=redis_settings(),
        max_jobs=WorkerSettings.max_jobs,
        job_timeout=WorkerSettings.job_timeout,
        handle_signals=False,
        poll_delay=0.05,
        burst=burst,
    )


async def queued_paper(user, queue: str) -> tuple[uuid.UUID, str]:
    """A paper with only its title and DOI, queued as on creation."""
    pid = await add_paper(await personal_ws(user), doi=DOI)
    async with arq_pool(queue) as pool:
        assert await trigger.request_enrichment([pid], pool=pool) == 1
    return pid, trigger.enrich_job_id(pid)


async def job_state(queue: str, job_id: str) -> dict[str, Any]:
    async with arq_pool(queue) as pool:
        tries = await pool.get(retry_key_prefix + job_id)
        return {
            "queued": await pool.zscore(queue, job_id) is not None,
            "stored": bool(await pool.exists(job_key_prefix + job_id)),
            "in_progress": bool(await pool.exists(in_progress_key_prefix + job_id)),
            "tries": int(tries) if tries is not None else 0,
        }


async def stop_while_plugin_answers(worker: Worker, alpha: Alpha) -> None:
    """Run ``worker`` until the plugin is called, then stop it as SIGTERM does (``close`` calls ``handle_sig``)."""
    run = asyncio.create_task(worker.async_run())
    try:
        await asyncio.wait_for(alpha.called.wait(), WAIT)
    finally:
        await worker.close()
        with contextlib.suppress(asyncio.CancelledError):
            await run


async def run_until_queue_empty(queue: str) -> Worker:
    worker = new_worker(queue, burst=True)
    try:
        await asyncio.wait_for(worker.async_run(), WAIT)
    finally:
        await worker.close()
    return worker


async def assert_finished_and_idempotent(pid: uuid.UUID, queue: str, job_id: str) -> None:
    after = await row(pid)
    expected = {k: v for k, v in FULL.items() if k != "authors"}
    assert {k: after[k] for k in expected} == expected
    assert [a["family"] for a in after["authors"]] == ["Example", "Sample"]
    # Nothing left in Valkey (keep_result=0) ...
    assert await job_state(queue, job_id) == DONE
    async with arq_pool(queue) as pool:
        assert not await pool.exists(result_key_prefix + job_id)
        # ... so the paper can be queued again, and running it again changes nothing (updated_at included).
        assert await trigger.request_enrichment([pid], pool=pool) == 1
    again = await run_until_queue_empty(queue)
    assert (again.jobs_complete, again.jobs_failed) == (1, 0)
    assert await row(pid) == after
    assert await job_state(queue, job_id) == DONE


# ------------------------------------------------------------------ graceful stop (SIGTERM)
async def test_job_cancelled_by_a_restart_is_finished_by_the_next_worker(login, alpha, queue_name):
    user, _ = await login("restart-owner@example.com")
    pid, job_id = await queued_paper(user, queue_name)
    before = await row(pid)

    first = new_worker(queue_name)
    await stop_while_plugin_answers(first, alpha)

    # Stopped mid-call: nothing written; the job released, still queued, one try spent.
    assert await row(pid) == before
    assert (first.jobs_complete, first.jobs_failed, first.jobs_retried) == (0, 0, 1)
    assert await job_state(queue_name, job_id) == {"queued": True, "stored": True, "in_progress": False, "tries": 1}
    async with arq_pool(queue_name) as pool:  # the deterministic id still holds back a second job
        assert await trigger.request_enrichment([pid], pool=pool) == 0

    second = await run_until_queue_empty(queue_name)

    assert (second.jobs_complete, second.jobs_failed) == (1, 0)
    assert alpha.attempts == [1, 2]  # the restarted run is the next try of the same job
    await assert_finished_and_idempotent(pid, queue_name, job_id)
    # Stopped and restarted; the re-run finds every field filled and asks no plugin.
    assert alpha.plugins.calls["alpha"] == 2


# ------------------------------------------------------------------ hard stop (SIGKILL, crash)
async def test_job_left_by_a_killed_worker_runs_once_its_lease_expires(login, alpha, queue_name):
    user, _ = await login("killed-owner@example.com")
    pid, job_id = await queued_paper(user, queue_name)
    before = await row(pid)

    first = new_worker(queue_name)

    async def killed(*args: Any, **kwargs: Any) -> None:  # a killed process never releases its job
        return None

    first.finish_job = killed  # type: ignore[method-assign]
    await stop_while_plugin_answers(first, alpha)

    assert await row(pid) == before
    assert await job_state(queue_name, job_id) == {"queued": True, "stored": True, "in_progress": True, "tries": 1}
    # The lease would run out after in_progress_timeout_s (test_lease_left_by_a_killed_worker); let it run out now.
    async with arq_pool(queue_name) as pool:
        assert await pool.pexpire(in_progress_key_prefix + job_id, 200)

    second = await run_until_queue_empty(queue_name)

    assert (second.jobs_complete, second.jobs_failed) == (1, 0)
    assert alpha.attempts == [1, 2]
    await assert_finished_and_idempotent(pid, queue_name, job_id)


async def test_lease_left_by_a_killed_worker(queue_name):
    """How long a killed worker's job waits before another worker takes it: Arq's in-progress lease, which is the
    longest timeout among *all* the worker's functions + 10 s (not ``enrich_paper``'s own 60 s)."""
    from app.workers.settings import WorkerSettings

    worker = new_worker(queue_name)
    longest = max(f.timeout_s or WorkerSettings.job_timeout for f in worker.functions.values())
    assert longest >= svc.ENRICH_TIMEOUT
    assert worker.in_progress_timeout_s == longest + 10
