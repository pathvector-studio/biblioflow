from typing import Any

from arq import cron, func
from arq.connections import RedisSettings
from sqlalchemy import text

from app.core import log_redaction
from app.core.config import get_settings
from app.core.logging_filters import install_quiet_cron_filter
from app.db.session import dispose_engine, get_engine
from app.services import webhooks
from app.services.metadata_plugins.enrich import ENRICH_MAX_TRIES, ENRICH_TIMEOUT
from app.workers.tasks import (
    EMBED_MAX_TRIES,
    EMBED_TIMEOUT,
    IMPORT_JOB_TIMEOUT,
    WEBHOOK_DELIVERY_TIMEOUT,
    auto_export_sync,
    backfill_embeddings,
    check_for_update,
    deliver_webhook,
    dispatch_webhook_events,
    embed_paper,
    enrich_paper,
    process_paper,
    purge_old_conversations,
    run_import_job,
    scan_watch_folder,
)


async def ping(ctx: dict[str, Any]) -> str:
    """Health task: verifies the worker can reach the database."""
    async with get_engine().connect() as conn:
        await conn.execute(text("SELECT 1"))
    return "pong"


async def on_startup(ctx: dict[str, Any]) -> None:
    install_quiet_cron_filter()
    async with get_engine().connect() as conn:  # fail fast if DB is unreachable
        await conn.execute(text("SELECT 1"))


async def on_shutdown(ctx: dict[str, Any]) -> None:
    await dispose_engine()


def watch_cron_schedule(poll_seconds: int) -> dict[str, Any]:
    """Map ``WATCH_POLL_SECONDS`` to an Arq cron schedule (cron has 1-second resolution).

    < 60s: every ``poll`` seconds within each minute (a non-divisor of 60 gives one shorter gap per minute);
    < 3600s: every ``poll // 60`` minutes at second 0; otherwise hourly.
    """
    if poll_seconds < 60:
        return {"second": set(range(0, 60, poll_seconds))}
    if poll_seconds < 3600:
        return {"minute": set(range(0, 60, poll_seconds // 60)), "second": {0}}
    return {"minute": {0}, "second": {0}}


log_redaction.install()  # database errors in job logs carry no stored values


class WorkerSettings:
    functions = [
        ping,
        process_paper,
        func(embed_paper, timeout=EMBED_TIMEOUT, max_tries=EMBED_MAX_TRIES, keep_result=0),
        # One try: a half-done import is re-run by the user (it is idempotent), never silently by the queue.
        func(run_import_job, timeout=IMPORT_JOB_TIMEOUT, max_tries=1, keep_result=0),
        # Outgoing webhooks: the fan-out runs once; each delivery retries itself (Retry) up to MAX_ATTEMPTS times.
        func(dispatch_webhook_events, timeout=120, max_tries=1, keep_result=0),
        func(deliver_webhook, timeout=WEBHOOK_DELIVERY_TIMEOUT, max_tries=webhooks.MAX_ATTEMPTS, keep_result=0),
        # Metadata plugins: queued as enrich:<paper_id>; a transient failure retries the whole try (Retry).
        func(enrich_paper, timeout=ENRICH_TIMEOUT, max_tries=ENRICH_MAX_TRIES, keep_result=0),
    ]
    cron_jobs = [
        cron(scan_watch_folder, run_at_startup=True, unique=True, timeout=300, **watch_cron_schedule(get_settings().watch_poll_seconds)),
        # Every 10 minutes: embed what is missing once the embedder has its model (see backfill_embeddings_core).
        cron(backfill_embeddings, minute=set(range(0, 60, 10)), second={0}, run_at_startup=True, unique=True, timeout=120),
        # Every minute: rewrite auto-export files (data/exports) when the matching papers changed.
        cron(auto_export_sync, second={0}, run_at_startup=True, unique=True, timeout=110),
        # Daily at 03:17 UTC: drop chat conversations past CHAT_RETENTION_DAYS (0 = keep forever).
        cron(purge_old_conversations, hour={3}, minute={17}, second={0}, unique=True, timeout=300),
        # Daily at 04:23 UTC and at startup: only with UPDATE_CHECK=true does this contact anyone (GitHub, via safe_client).
        cron(check_for_update, hour={4}, minute={23}, second={0}, run_at_startup=True, unique=True, timeout=60),
    ]
    on_startup = on_startup
    on_shutdown = on_shutdown
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url.get_secret_value())
    max_jobs = 4
    job_timeout = 600
