"""Logging filters to silence repetitive healthy-idle probes and no-op periodic worker ticks.

Must not import ``app.core.config`` or any heavy dependency: ``app.embedder.server`` imports this module too.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable


class HealthzAccessFilter(logging.Filter):
    """Drop successful (HTTP 200) ``GET`` access log lines for health-check paths on ``uvicorn.access``.

    Non-200 responses, non-GET methods, and other paths are always kept so failures remain visible.
    """

    def __init__(self, paths: Iterable[str]) -> None:
        super().__init__()
        self.paths = frozenset(paths)

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.WARNING:
            return True
        args = record.args
        if isinstance(args, tuple) and len(args) >= 5:
            method, path, status = args[1], args[2], args[4]
            if method == "GET" and path in self.paths and status == 200:
                return False
            return True
        return True


class QuietCronFilter(logging.Filter):
    """Drop repetitive INFO start/no-op-end lines from ``arq.worker`` for high-frequency idle cron jobs.

    Warnings, errors, and runs that actually ingested/rejected/skipped files or wrote/failed exports are kept.
    """

    _START_MARKERS = (
        "→ cron:scan_watch_folder(",
        "→ cron:auto_export_sync(",
    )
    _NOOP_END_MARKERS = (
        "← cron:scan_watch_folder ● {'ingested': 0, 'rejected': 0, 'skipped': 0}",
        "← cron:auto_export_sync ● {'written': 0, 'skipped': 0, 'failed': 0}",
    )

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.WARNING:
            return True
        msg = record.getMessage()
        if any(m in msg for m in self._START_MARKERS):
            return False
        if any(m in msg for m in self._NOOP_END_MARKERS):
            return False
        return True


def install_healthz_access_filter(paths: Iterable[str], logger: logging.Logger | None = None) -> None:
    """Attach a ``HealthzAccessFilter`` to ``uvicorn.access`` once (idempotent across repeated app creation)."""
    target = logger or logging.getLogger("uvicorn.access")
    wanted = frozenset(paths)
    for existing in target.filters:
        if isinstance(existing, HealthzAccessFilter) and existing.paths == wanted:
            return
    target.addFilter(HealthzAccessFilter(wanted))


def install_quiet_cron_filter(logger: logging.Logger | None = None) -> None:
    """Attach a ``QuietCronFilter`` to ``arq.worker`` once (idempotent)."""
    target = logger or logging.getLogger("arq.worker")
    if any(isinstance(f, QuietCronFilter) for f in target.filters):
        return
    target.addFilter(QuietCronFilter())
