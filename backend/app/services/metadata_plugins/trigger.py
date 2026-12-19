"""Queueing ``enrich_paper`` when papers are created (specs/plugin-stage2-metadata.md 1, 2.1, 4; slice S4).

``request_enrichment`` is called right after every ``webhooks.emit(..., "paper.created", ...)``, once the change is
committed: upload, import-url, Watch Folder and bibliography-job attachments (``ingest.ingest_pdf`` when it creates
a paper), metadata-only and books (``ingest.create_metadata_only``), bibliography file imports (``api/v1/imports``)
and server-folder imports (``services/import_job``). It does not depend on webhook subscriptions.

With ``METADATA_PLUGINS`` empty it returns at once without touching the database or Valkey. Otherwise it queues
one job per paper under the deterministic id ``enrich:<paper_id>`` (a paper already queued or running is not queued
twice). Like ``emit`` it gives up after ``REQUEST_TIMEOUT`` seconds and never raises: the paper is created anyway and
simply not enriched. The job arguments are the paper id only.

This module must not import ``ingest`` (``ingest`` imports it) nor ``client`` / ``enrich`` (they import ``ingest``).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Iterable
from typing import Any

from app.core.config import get_settings

logger = logging.getLogger("biblioflow.metadata_plugins")

REQUEST_TIMEOUT = 2.0  # seconds; the same budget as webhooks.EMIT_TIMEOUT (the caller's request must not wait longer)
ENQUEUE_CONCURRENCY = 32  # a large import queues many jobs; do them in parallel batches to fit in the budget


def enrich_job_id(paper_id: uuid.UUID | str) -> str:
    return f"enrich:{paper_id}"


def plugins_configured() -> bool:
    return bool(get_settings().metadata_plugin_list)


async def request_enrichment(paper_ids: Iterable[uuid.UUID | str], *, pool: Any | None = None) -> int:
    """Queue ``enrich_paper`` for each newly created paper when plugins are configured. Never raises; gives up
    after ``REQUEST_TIMEOUT`` seconds. Returns how many jobs were queued (an id already queued is not counted).
    Call it only after the papers are committed."""
    ids: list[str] = []
    try:
        if not plugins_configured():
            return 0
        ids = list(dict.fromkeys(str(p) for p in paper_ids))
        if not ids:
            return 0
        return await asyncio.wait_for(_enqueue(ids, pool), REQUEST_TIMEOUT)
    except Exception:  # noqa: BLE001 - enrichment must never break the creation that caused it
        logger.warning("could not queue enrich_paper for %d new paper(s)", len(ids), exc_info=True)
        return 0


async def _enqueue(ids: list[str], pool: Any | None) -> int:
    from app.core import queue

    pool = pool if pool is not None else await queue.get_arq_pool()

    async def one(pid: str) -> bool:
        return await pool.enqueue_job("enrich_paper", pid, _job_id=enrich_job_id(pid)) is not None

    queued = 0
    for start in range(0, len(ids), ENQUEUE_CONCURRENCY):
        batch = ids[start : start + ENQUEUE_CONCURRENCY]
        queued += sum(await asyncio.gather(*(one(pid) for pid in batch)))
    return queued
