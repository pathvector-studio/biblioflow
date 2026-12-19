"""Filling empty fields of one paper from the metadata plugins (specs/plugin-stage2-metadata.md 1, 2.5, 2.6, 4; S3).

``enrich`` is the body of the worker job ``enrich_paper`` (job id ``enrich:<paper_id>``):

2. read the paper without a lock; stop when no fillable field (``FILL_FIELDS``) is empty or there is nothing to ask;
3. ask every plugin in ``METADATA_PLUGINS`` order (no database connection is held meanwhile);
4. keep the answers that passed the schema and the match (``client.call_plugin``);
5. lock the row (``SELECT ... FOR UPDATE``), give up when it is gone, in the trash, or its ``doi`` / ``arxiv_id`` /
   ``title`` changed since step 2 (``stale``), then fill the fields that are *still* empty, the earlier plugin
   winning field by field, and rebuild the BibTeX only when it was the one generated from the fields before;
6. log the plugin names, the paper id, the outcome and the names of the filled fields (never values or queries).

A transient failure of any plugin makes the whole try retried (``Retry``, ``ENRICH_MAX_TRIES`` in all) so that the
priority holds across tries; the last try applies what the plugins that answered gave. ``invalid`` /
``http_error`` / ``mismatch`` are not retried: that plugin is dropped. A plugin with ``PAUSE_AFTER`` transient
failures in a row is not called for ``PAUSE_SECONDS`` (Valkey ``bf:plugin:<name>:open``); a skipped call counts as
a transient failure of the try. Without Valkey the pause is off and every plugin is called.

The job touches the one row it was given and nothing else: no workspace permission is used (like the embedding
backfill), and ``identifier``, ``citekey``, ``title``, ``item_type``, files, status and tags are never written.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.paper import Paper
from app.schemas.metadata_plugin import MetadataPluginResult
from app.services.ingest import meta_from_paper, regenerate_bibtex
from app.services.metadata.bibtex import make_bibtex
from app.services.metadata_plugins.client import (
    ClientFactory,
    PaperFacts,
    PluginCall,
    build_query,
    call_plugin,
    configured_plugins,
    default_client_factory,
)
from app.services.metadata_plugins.config import MetadataPlugin
from app.services.metadata_plugins.trigger import enrich_job_id  # noqa: F401 - re-exported; queued by ``trigger``

logger = logging.getLogger("biblioflow.metadata_plugins")

ENRICH_MAX_TRIES = 3
ENRICH_TIMEOUT = 60  # MAX_PLUGINS x CALL_DEADLINE (8 s) + room for the database and Valkey
RETRY_DELAYS = (30, 120)  # seconds before the 2nd and the 3rd try
# Stop calling plugins well before Arq's ENRICH_TIMEOUT: what is left counts as a transient failure, and is logged.
CALLS_BUDGET = 45.0

PAUSE_AFTER = 5
PAUSE_SECONDS = 300
FAILURE_TTL = 3600  # a run of failures older than this is forgotten
VALKEY_TIMEOUT = 1.0

# Order of the fields in logs; every one is filled only while empty (2.5).
FILL_FIELDS = ("doi", "arxiv_id", "year", "venue", "publisher", "abstract", "authors")
# What the plugin was asked about. A change between the read and the lock makes the answers ``stale``.
QUERY_FIELDS = ("doi", "arxiv_id", "title")


def retry_delay(attempt: int) -> int:
    """Seconds before the next try after the failed try number ``attempt`` (1-based)."""
    return RETRY_DELAYS[min(max(attempt, 1), len(RETRY_DELAYS)) - 1]


def _empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip()) or (isinstance(value, list) and not value)


def _value(result: MetadataPluginResult, name: str) -> Any:
    """The value ``result`` offers for ``name`` as stored on ``papers``, or ``None`` when it offers nothing."""
    if name == "authors":
        return [a.model_dump() for a in result.authors] or None
    value = getattr(result, name)
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


# ------------------------------------------------------------------ pause (4: "落ち続ける")
def _open_key(name: str) -> str:
    return f"bf:plugin:{name}:open"


def _failures_key(name: str) -> str:
    return f"bf:plugin:{name}:failures"


async def _valkey(op: Any) -> Any:
    """Run one Valkey call; ``None`` when Valkey is unreachable or slow (the pause then simply does not work)."""
    try:
        async with asyncio.timeout(VALKEY_TIMEOUT):
            return await op
    except Exception:  # noqa: BLE001 - the pause is best effort; enrichment goes on without it
        logger.debug("metadata plugins: Valkey unavailable for the pause bookkeeping", exc_info=True)
        return None


async def is_paused(redis: Any, plugin: MetadataPlugin) -> bool:
    if redis is None:
        return False
    return bool(await _valkey(redis.exists(_open_key(plugin.name))))


async def record_outcome(redis: Any, plugin: MetadataPlugin, call: PluginCall) -> None:
    """A transient failure adds one to the run; the ``PAUSE_AFTER``-th opens the pause. An answer resets the run."""
    if redis is None:
        return
    if call.outcome in ("found", "not_found"):
        await _valkey(redis.delete(_failures_key(plugin.name)))
        return
    if not call.transient:
        return  # the plugin answered (invalid / http_error / mismatch): neither a success nor an outage
    failures = await _valkey(redis.incr(_failures_key(plugin.name)))
    if failures is None:
        return
    await _valkey(redis.expire(_failures_key(plugin.name), FAILURE_TTL))
    if int(failures) >= PAUSE_AFTER:
        await _valkey(redis.set(_open_key(plugin.name), "1", ex=PAUSE_SECONDS))
        await _valkey(redis.delete(_failures_key(plugin.name)))
        logger.warning(
            "metadata plugin %s: %d transient failures in a row; not called for %d s", plugin.name, PAUSE_AFTER, PAUSE_SECONDS
        )


# ------------------------------------------------------------------ the job
@dataclass
class EnrichResult:
    outcome: str  # skipped | complete | no_query | retry | no_result | stale | unchanged | filled
    retry: bool = False
    filled: list[str] = field(default_factory=list)
    calls: dict[str, str] = field(default_factory=dict)  # plugin name -> outcome (or "paused" / "deadline")


@dataclass(frozen=True)
class _Snapshot:
    facts: PaperFacts
    asked: tuple[Any, ...]  # QUERY_FIELDS as read in step 2


def _asked(paper: Paper) -> tuple[Any, ...]:
    return tuple(getattr(paper, n) for n in QUERY_FIELDS)


async def _read(sessionmaker: async_sessionmaker[AsyncSession], paper_id: uuid.UUID) -> tuple[str, _Snapshot | None]:
    async with sessionmaker() as db:
        paper = await db.get(Paper, paper_id)
        if paper is None or paper.deleted_at is not None:
            return "skipped", None
        if not any(_empty(getattr(paper, n)) for n in FILL_FIELDS):
            return "complete", None
        facts = PaperFacts(title=paper.title, doi=paper.doi, arxiv_id=paper.arxiv_id, year=paper.year)
        return "ok", _Snapshot(facts=facts, asked=_asked(paper))


async def _ask_all(
    plugins: tuple[MetadataPlugin, ...], snapshot: _Snapshot, *, redis: Any, client_factory: ClientFactory, paper_id: str
) -> tuple[list[tuple[str, MetadataPluginResult]], dict[str, str], bool]:
    """Every plugin in priority order: (found results in order, outcome per plugin, whether one failed transiently)."""
    query = build_query(snapshot.facts)
    assert query is not None  # checked by the caller
    found: list[tuple[str, MetadataPluginResult]] = []
    outcomes: dict[str, str] = {}
    transient = False
    started = time.monotonic()
    for plugin in plugins:
        if time.monotonic() - started > CALLS_BUDGET:
            outcomes[plugin.name], transient = "deadline", True
            logger.warning("metadata plugin %s: not called for paper %s (out of time for this try)", plugin.name, paper_id)
            continue
        if await is_paused(redis, plugin):
            outcomes[plugin.name], transient = "paused", True
            logger.info("metadata plugin %s: paused, not called for paper %s", plugin.name, paper_id)
            continue
        call = await call_plugin(plugin, query, snapshot.facts, client_factory=client_factory, paper_id=paper_id)
        await record_outcome(redis, plugin, call)
        outcomes[plugin.name] = call.outcome
        if call.transient:
            transient = True
        elif call.outcome == "found" and call.result is not None:
            found.append((plugin.name, call.result))
    return found, outcomes, transient


def _conflicts(paper: Paper, result: MetadataPluginResult) -> bool:
    """A later answer naming another DOI / arXiv id than the one an earlier answer just filled in."""
    return bool(
        (paper.doi and result.doi and result.doi != paper.doi.strip().lower())
        or (paper.arxiv_id and result.arxiv_id and result.arxiv_id != paper.arxiv_id.strip())
    )


def _generated_bibtex(paper: Paper) -> str | None:
    """The BibTeX ``regenerate_bibtex`` would write from the fields as they are now (``None`` if it cannot)."""
    try:
        return make_bibtex(meta_from_paper(paper), paper.citekey or "paper")
    except ValueError:  # pydantic's ValidationError: a stored field the schema no longer accepts
        return None


async def _apply(
    sessionmaker: async_sessionmaker[AsyncSession],
    paper_id: uuid.UUID,
    snapshot: _Snapshot,
    found: list[tuple[str, MetadataPluginResult]],
) -> tuple[str, list[str]]:
    async with sessionmaker() as db:
        paper = (
            await db.execute(select(Paper).where(Paper.id == paper_id).with_for_update())
        ).scalar_one_or_none()
        if paper is None or paper.deleted_at is not None:
            return "skipped", []
        if _asked(paper) != snapshot.asked:
            return "stale", []
        bibtex_was_generated = paper.bibtex is not None and paper.bibtex == _generated_bibtex(paper)
        filled: dict[str, str] = {}  # field -> plugin that filled it
        for plugin_name, result in found:
            if filled and _conflicts(paper, result):
                logger.info("metadata plugin %s: answer for paper %s names another work; ignored", plugin_name, paper_id)
                continue
            for name in FILL_FIELDS:
                value = _value(result, name)
                if value is None:
                    continue
                if name in filled:
                    if getattr(paper, name) != value:
                        logger.info(
                            "metadata plugin %s: %s of paper %s differs from %s's; kept the earlier plugin's",
                            plugin_name, name, paper_id, filled[name],
                        )
                    continue
                if _empty(getattr(paper, name)):
                    setattr(paper, name, value)
                    filled[name] = plugin_name
        if not filled:
            await db.rollback()
            return "unchanged", []
        if bibtex_was_generated:
            regenerate_bibtex(paper)
        await db.commit()
        names = [n for n in FILL_FIELDS if n in filled]
        for name in names:
            logger.info("metadata plugin %s: filled %s of paper %s", filled[name], name, paper_id)
        return "filled", names


async def enrich(
    paper_id: str,
    *,
    attempt: int,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Any,
    plugins: tuple[MetadataPlugin, ...] | None = None,
    client_factory: ClientFactory = default_client_factory,
) -> EnrichResult:
    """One try of ``enrich_paper``. ``retry`` asks the caller to raise ``Retry`` (only before the last try)."""
    plugins = configured_plugins() if plugins is None else plugins
    pid = uuid.UUID(paper_id)
    if not plugins:
        return _done(paper_id, EnrichResult("skipped"))
    state, snapshot = await _read(sessionmaker, pid)
    if snapshot is None:
        return _done(paper_id, EnrichResult(state))
    if build_query(snapshot.facts) is None:
        return _done(paper_id, EnrichResult("no_query"))

    found, outcomes, transient = await _ask_all(
        plugins, snapshot, redis=redis, client_factory=client_factory, paper_id=paper_id
    )
    if transient and attempt < ENRICH_MAX_TRIES:
        return _done(paper_id, EnrichResult("retry", retry=True, calls=outcomes), attempt)
    if not found:
        return _done(paper_id, EnrichResult("no_result", calls=outcomes), attempt)
    state, filled = await _apply(sessionmaker, pid, snapshot, found)
    return _done(paper_id, EnrichResult(state, filled=filled, calls=outcomes), attempt)


def _done(paper_id: str, result: EnrichResult, attempt: int | None = None) -> EnrichResult:
    calls = ", ".join(f"{k}={v}" for k, v in result.calls.items())
    logger.info(
        "enrich_paper %s%s: %s%s%s",
        paper_id,
        f" (try {attempt}/{ENRICH_MAX_TRIES})" if attempt is not None else "",
        result.outcome,
        f"; filled {', '.join(result.filled)}" if result.filled else "",
        f"; plugins {calls}" if calls else "",
    )
    return result
