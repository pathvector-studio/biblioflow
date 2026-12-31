"""Tests for idle resource tuning: healthz/cron log filters and lazy httpx import in model-init."""

from __future__ import annotations

import logging
import subprocess
import sys

from app.core.logging_filters import (
    HealthzAccessFilter,
    QuietCronFilter,
    install_healthz_access_filter,
    install_quiet_cron_filter,
)


def _uvicorn_access_record(
    method: str,
    path: str,
    status: int,
    *,
    level: int = logging.INFO,
) -> logging.LogRecord:
    return logging.LogRecord(
        name="uvicorn.access",
        level=level,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s HTTP/%s" %d',
        args=("127.0.0.1:12345", method, path, "1.1", status),
        exc_info=None,
    )


def _arq_record(msg: str, *, level: int = logging.INFO) -> logging.LogRecord:
    return logging.LogRecord(
        name="arq.worker",
        level=level,
        pathname=__file__,
        lineno=1,
        msg=msg,
        args=(),
        exc_info=None,
    )


def test_healthz_access_filter_drops_only_healthy_get_probes():
    flt = HealthzAccessFilter(("/api/v1/healthz", "/healthz"))

    assert flt.filter(_uvicorn_access_record("GET", "/api/v1/healthz", 200)) is False
    assert flt.filter(_uvicorn_access_record("GET", "/healthz", 200)) is False

    # Non-200 status codes must still be logged so failures are visible.
    assert flt.filter(_uvicorn_access_record("GET", "/api/v1/healthz", 503)) is True
    assert flt.filter(_uvicorn_access_record("GET", "/healthz", 500)) is True

    # Non-GET methods and other endpoints are always kept.
    assert flt.filter(_uvicorn_access_record("POST", "/api/v1/healthz", 200)) is True
    assert flt.filter(_uvicorn_access_record("GET", "/api/v1/readyz", 200)) is True
    assert flt.filter(_uvicorn_access_record("GET", "/api/v1/papers/light", 200)) is True

    # Warnings/errors are never suppressed even for matching paths.
    assert flt.filter(_uvicorn_access_record("GET", "/api/v1/healthz", 200, level=logging.WARNING)) is True


def test_install_healthz_access_filter_is_idempotent():
    logger = logging.getLogger("test.uvicorn.access.idempotent")
    logger.filters.clear()
    try:
        install_healthz_access_filter(("/api/v1/healthz",), logger=logger)
        install_healthz_access_filter(("/api/v1/healthz",), logger=logger)
        assert len([f for f in logger.filters if isinstance(f, HealthzAccessFilter)]) == 1
    finally:
        logger.filters.clear()


def test_quiet_cron_filter_drops_idle_watch_and_auto_export_ticks_only():
    flt = QuietCronFilter()

    # No-op start and all-zero end lines are suppressed.
    assert flt.filter(_arq_record("  1.00s → cron:scan_watch_folder()")) is False
    assert flt.filter(_arq_record("  0.00s ← cron:scan_watch_folder ● {'ingested': 0, 'rejected': 0, 'skipped': 0}")) is False
    assert flt.filter(_arq_record("  1.00s → cron:auto_export_sync()")) is False
    assert flt.filter(_arq_record("  0.00s ← cron:auto_export_sync ● {'written': 0, 'skipped': 0, 'failed': 0}")) is False

    # Runs that actually did work must still be logged.
    assert flt.filter(_arq_record("  0.12s ← cron:scan_watch_folder ● {'ingested': 1, 'rejected': 0, 'skipped': 0}")) is True
    assert flt.filter(_arq_record("  0.05s ← cron:scan_watch_folder ● {'ingested': 0, 'rejected': 1, 'skipped': 0}")) is True
    assert flt.filter(_arq_record("  0.04s ← cron:auto_export_sync ● {'written': 1, 'skipped': 0, 'failed': 0}")) is True
    assert flt.filter(_arq_record("  0.04s ← cron:auto_export_sync ● {'written': 0, 'skipped': 0, 'failed': 1}")) is True

    # Other jobs and all warnings/errors are always kept.
    assert flt.filter(_arq_record("  0.60s ← abc123:process_paper ● 'ok'")) is True
    assert flt.filter(_arq_record("  0.00s → cron:backfill_embeddings()")) is True
    assert flt.filter(_arq_record("  1.00s → cron:scan_watch_folder()", level=logging.ERROR)) is True


def test_install_quiet_cron_filter_is_idempotent():
    logger = logging.getLogger("test.arq.worker.idempotent")
    logger.filters.clear()
    try:
        install_quiet_cron_filter(logger=logger)
        install_quiet_cron_filter(logger=logger)
        assert len([f for f in logger.filters if isinstance(f, QuietCronFilter)]) == 1
    finally:
        logger.filters.clear()


def test_model_init_idle_does_not_import_httpx():
    """With EMBEDDING_PROVIDER=none, model-init stays idle without pulling httpx into memory."""
    code = (
        "import os, sys; "
        "os.environ['EMBEDDING_PROVIDER'] = 'none'; "
        "from app.embedder import fetch; "
        "rc = fetch.main(); "
        "assert rc == 0, rc; "
        "assert 'httpx' not in sys.modules, 'httpx should not be imported when provider is none'; "
        "assert 'app.core.config' not in sys.modules"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
