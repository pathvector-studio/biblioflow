#!/usr/bin/env python3
"""Minimal external metadata-enrichment plugin for BiblioFlow outgoing webhooks (stdlib only).

Runs in its own container (or process) outside BiblioFlow:
  1. Receives signed POST events from BiblioFlow (stage 1 outgoing webhooks).
  2. Verifies X-BiblioFlow-Signature (HMAC-SHA256) and X-BiblioFlow-Timestamp (+/-300 s).
  3. Deduplicates retries by event id in a local SQLite database and replies immediately (202/204).
  4. In a background worker, fetches the paper via GET /api/v1/papers/{subject_id} with a PAT,
     looks up missing bibliographic fields from a local enrichment map, and sends a minimal
     fill-missing-only PATCH /api/v1/papers/{subject_id} (skipped when nothing is missing).

Put it behind HTTPS (reverse proxy, Cloudflare Tunnel, or Tailscale Funnel): BiblioFlow only
delivers webhooks to https:// URLs. See README.md for setup and security boundaries.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import queue
import signal
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

TOLERANCE_SECONDS = 300  # refuse replays older or newer than 5 minutes
MAX_BODY = 64 * 1024
MAX_API_RESPONSE = 1024 * 1024
API_TIMEOUT_SECONDS = 10.0
SUPPORTED_EVENT_VERSION = "1"
DEFAULT_SUBSCRIBED_EVENTS = frozenset({"paper.created"})
ALLOWED_PATCH_FIELDS = frozenset({"authors", "year", "venue", "publisher", "abstract", "tags"})
MAX_TAGS = 30

logger = logging.getLogger("biblioflow.metadata_plugin")


def verify_signature(
    secret: str,
    timestamp: str,
    body: bytes,
    signature: str,
    *,
    now: float | None = None,
) -> bool:
    """Return True when X-BiblioFlow-Signature matches ``timestamp.body`` within +/-300 s."""
    if not secret or not timestamp or timestamp.strip() != timestamp:
        return False
    try:
        sent_at = int(timestamp)
    except ValueError:
        return False
    current = time.time() if now is None else now
    if abs(current - sent_at) > TOLERANCE_SECONDS:
        return False
    expected = "v1=" + hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), signature.encode())


def _is_valid_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def _has_nul(value: str) -> bool:
    return "\x00" in value


def validate_event_payload(
    raw_body: bytes,
    *,
    header_event_id: str | None = None,
    header_event_type: str | None = None,
) -> dict[str, Any]:
    """Decode and validate a thin BiblioFlow webhook event. Raises ValueError on invalid input."""
    try:
        decoded = raw_body.decode("utf-8")
        event = json.loads(decoded)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid JSON body") from exc
    if not isinstance(event, dict):
        raise ValueError("event body must be a JSON object")

    for field in ("id", "type", "version", "workspace_id", "subject_id"):
        val = event.get(field)
        if not isinstance(val, str) or not val.strip() or _has_nul(val):
            raise ValueError(f"missing or invalid field: {field}")

    if event["version"] != SUPPORTED_EVENT_VERSION:
        raise ValueError(f"unsupported event version: {event['version']}")

    if header_event_id and header_event_id != event["id"]:
        raise ValueError("X-BiblioFlow-Event-Id does not match body id")
    if header_event_type and header_event_type != event["type"]:
        raise ValueError("X-BiblioFlow-Event does not match body type")

    return event


class EventStore:
    """Thread-safe SQLite store for idempotent event processing."""

    def __init__(self, db_path: str) -> None:
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS processed_events (
                event_id TEXT PRIMARY KEY,
                paper_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                status TEXT NOT NULL,
                updated_at INTEGER NOT NULL
            )
            """
        )
        self._conn.commit()

    def claim(self, event_id: str, paper_id: str, event_type: str) -> bool:
        """Atomically claim ``event_id``. Returns False when already claimed or completed."""
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT OR IGNORE INTO processed_events (event_id, paper_id, event_type, status, updated_at)
                VALUES (?, ?, ?, 'in_progress', ?)
                """,
                (event_id, paper_id, event_type, int(time.time())),
            )
            self._conn.commit()
            return cur.rowcount == 1

    def mark_done(self, event_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE processed_events SET status = 'done', updated_at = ? WHERE event_id = ?",
                (int(time.time()), event_id),
            )
            self._conn.commit()

    def release(self, event_id: str) -> None:
        """Release an in-progress claim on transient failure so a later retry can run."""
        with self._lock:
            self._conn.execute(
                "DELETE FROM processed_events WHERE event_id = ? AND status = 'in_progress'",
                (event_id,),
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Never follow redirects when sending a Bearer PAT."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise urllib.error.HTTPError(req.full_url, code, f"redirect refused ({code})", headers, fp)


class BiblioFlowClient:
    """Minimal stdlib HTTP client for GET/PATCH /api/v1/papers/{id} using a PAT."""

    def __init__(self, api_url: str, pat: str, *, timeout: float = API_TIMEOUT_SECONDS) -> None:
        self._api_url = api_url.rstrip("/")
        self._pat = pat
        self._timeout = timeout
        self._opener = urllib.request.build_opener(_NoRedirectHandler())

    def _request_json(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self._api_url}{path}"
        headers = {
            "Authorization": f"Bearer {self._pat}",
            "Accept": "application/json",
            "User-Agent": "BiblioFlow-MetadataPlugin-Example/1",
        }
        data: bytes | None = None
        if payload is not None:
            data = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with self._opener.open(req, timeout=self._timeout) as resp:
            raw = resp.read(MAX_API_RESPONSE + 1)
            if len(raw) > MAX_API_RESPONSE:
                raise ValueError("API response exceeded maximum size")
            parsed = json.loads(raw.decode("utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError("API response must be a JSON object")
            return parsed

    def get_paper(self, paper_id: str) -> dict[str, Any]:
        return self._request_json("GET", f"/api/v1/papers/{paper_id}")

    def patch_paper(self, paper_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        return self._request_json("PATCH", f"/api/v1/papers/{paper_id}", payload=patch)


def load_enrichment_map(path: str | None) -> dict[str, dict[str, Any]]:
    """Load an optional local JSON map of identifier -> bibliographic fields."""
    if not path:
        return {}
    raw = Path(path).read_text(encoding="utf-8")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("enrichment map must be a JSON object")
    out: dict[str, dict[str, Any]] = {}
    for key, val in data.items():
        if isinstance(key, str) and isinstance(val, dict):
            out[key.strip().lower()] = val
    return out


def lookup_enrichment(paper: dict[str, Any], enrichment_map: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Find a matching enrichment record by DOI, arXiv ID, or identifier (local only)."""
    for field in ("doi", "arxiv_id", "identifier"):
        val = paper.get(field)
        if isinstance(val, str) and val.strip():
            hit = enrichment_map.get(val.strip().lower())
            if hit:
                return hit
    return {}


def compute_enrichment_patch(paper: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """Build a fill-missing-only PaperPatch payload. Returns {} when nothing needs updating."""
    patch: dict[str, Any] = {}
    if not candidate:
        return patch

    if "year" in candidate and paper.get("year") is None:
        year = candidate["year"]
        if isinstance(year, int) and not isinstance(year, bool) and 1 <= year <= 9999:
            patch["year"] = year

    for field in ("venue", "publisher", "abstract"):
        if field in candidate and not (isinstance(paper.get(field), str) and paper[field].strip()):
            val = candidate[field]
            if isinstance(val, str) and val.strip() and not _has_nul(val):
                patch[field] = val.strip()

    if "authors" in candidate and not paper.get("authors"):
        raw_authors = candidate["authors"]
        if isinstance(raw_authors, list) and raw_authors:
            cleaned: list[dict[str, str]] = []
            for item in raw_authors:
                if not isinstance(item, dict):
                    continue
                family = item.get("family")
                given = item.get("given", "")
                if (
                    isinstance(family, str)
                    and family.strip()
                    and not _has_nul(family)
                    and isinstance(given, str)
                    and not _has_nul(given)
                ):
                    cleaned.append({"family": family.strip(), "given": given.strip()})
            if cleaned:
                patch["authors"] = cleaned

    if "tags" in candidate and isinstance(candidate["tags"], list):
        existing = [t for t in (paper.get("tags") or []) if isinstance(t, str)]
        seen_lower = {t.casefold() for t in existing}
        merged = list(existing)
        for tag in candidate["tags"]:
            if not isinstance(tag, str) or not tag.strip() or _has_nul(tag):
                continue
            norm = tag.strip()
            if norm.casefold() not in seen_lower and len(merged) < MAX_TAGS:
                merged.append(norm)
                seen_lower.add(norm.casefold())
        if len(merged) > len(existing):
            patch["tags"] = merged

    return {k: v for k, v in patch.items() if k in ALLOWED_PATCH_FIELDS}


@dataclass(frozen=True)
class PluginConfig:
    webhook_secret: str
    biblioflow_api_url: str
    biblioflow_pat: str
    state_db_path: str = "/tmp/metadata-plugin-state.db"
    enrichment_map_path: str | None = None
    subscribed_events: frozenset[str] = DEFAULT_SUBSCRIBED_EVENTS
    host: str = "0.0.0.0"
    port: int = 8080

    @classmethod
    def from_env(cls) -> PluginConfig:
        secret = os.environ.get("BIBLIOFLOW_WEBHOOK_SECRET", "").strip()
        api_url = os.environ.get("BIBLIOFLOW_API_URL", "").strip()
        pat = os.environ.get("BIBLIOFLOW_PAT", "").strip()
        if not secret:
            raise ValueError("BIBLIOFLOW_WEBHOOK_SECRET is required")
        if not api_url:
            raise ValueError("BIBLIOFLOW_API_URL is required")
        if not pat:
            raise ValueError("BIBLIOFLOW_PAT is required")
        raw_events = os.environ.get("PLUGIN_EVENTS", "paper.created")
        events = frozenset(e.strip() for e in raw_events.split(",") if e.strip()) or DEFAULT_SUBSCRIBED_EVENTS
        port = int(os.environ.get("PLUGIN_PORT", "8080"))
        return cls(
            webhook_secret=secret,
            biblioflow_api_url=api_url,
            biblioflow_pat=pat,
            state_db_path=os.environ.get("STATE_DB_PATH", "/tmp/metadata-plugin-state.db"),
            enrichment_map_path=os.environ.get("ENRICHMENT_MAP_PATH") or None,
            subscribed_events=events,
            host=os.environ.get("PLUGIN_HOST", "0.0.0.0"),
            port=port,
        )


class EnrichmentPlugin:
    """Handles verified webhook events asynchronously with SQLite idempotency."""

    def __init__(
        self,
        config: PluginConfig,
        *,
        client: BiblioFlowClient | None = None,
        store: EventStore | None = None,
        enrichment_map: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self.config = config
        self.client = client or BiblioFlowClient(config.biblioflow_api_url, config.biblioflow_pat)
        self.store = store or EventStore(config.state_db_path)
        self.enrichment_map = (
            enrichment_map if enrichment_map is not None else load_enrichment_map(config.enrichment_map_path)
        )
        self._queue: queue.Queue[tuple[str, str] | None] = queue.Queue()
        self._worker = threading.Thread(target=self._run_worker, name="enrichment-worker", daemon=True)
        self._worker.start()

    def submit_event(self, event: dict[str, Any]) -> str:
        """Validate subscription, deduplicate by event id, and enqueue enrichment.

        Returns one of: ``'queued'``, ``'duplicate'``, ``'ignored'``.
        Raises ``ValueError`` if ``subject_id`` is not a valid UUID for a subscribed event.
        """
        event_type = event["type"]
        if event_type not in self.config.subscribed_events:
            return "ignored"
        subject_id = event["subject_id"]
        if not _is_valid_uuid(subject_id):
            raise ValueError("subject_id must be a valid UUID")
        event_id = event["id"]
        if not self.store.claim(event_id, subject_id, event_type):
            logger.info("duplicate event %s for paper %s skipped", event_id, subject_id)
            return "duplicate"
        self._queue.put((event_id, subject_id))
        return "queued"

    def _run_worker(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                self._queue.task_done()
                return
            event_id, paper_id = item
            try:
                self._process_one(event_id, paper_id)
                self.store.mark_done(event_id)
            except Exception as exc:  # noqa: BLE001 - worker must stay alive; never log secrets
                self.store.release(event_id)
                logger.warning("enrichment failed for event %s paper %s (%s)", event_id, paper_id, type(exc).__name__)
            finally:
                self._queue.task_done()

    def _process_one(self, event_id: str, paper_id: str) -> None:
        paper = self.client.get_paper(paper_id)
        candidate = lookup_enrichment(paper, self.enrichment_map)
        patch = compute_enrichment_patch(paper, candidate)
        if not patch:
            logger.info("event %s paper %s: nothing to enrich", event_id, paper_id)
            return
        self.client.patch_paper(paper_id, patch)
        logger.info("event %s paper %s: enriched fields %s", event_id, paper_id, sorted(patch))

    def wait_idle(self) -> None:
        self._queue.join()

    def close(self) -> None:
        self._queue.put(None)
        self._worker.join(timeout=5.0)
        self.store.close()


def make_handler(plugin: EnrichmentPlugin, *, now_fn=None) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            # Avoid printing raw request headers/URLs via default stderr logging.
            logger.info("http %s", fmt % args)

        def _send_json(self, status: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802 (http.server naming)
            if self.path == "/healthz":
                self._send_json(200, {"status": "ok"})
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:  # noqa: N802 (http.server naming)
            if self.path not in ("/", "/webhook"):
                self.send_response(404)
                self.end_headers()
                return

            raw_length = self.headers.get("Content-Length", "")
            try:
                length = int(raw_length)
            except ValueError:
                length = -1
            if not 0 <= length <= MAX_BODY:
                self.send_response(413 if length > MAX_BODY else 400)
                self.end_headers()
                return

            body = self.rfile.read(length)
            if len(body) != length:
                self.send_response(400)
                self.end_headers()
                return

            now = now_fn() if now_fn is not None else None
            ok = verify_signature(
                plugin.config.webhook_secret,
                self.headers.get("X-BiblioFlow-Timestamp", ""),
                body,
                self.headers.get("X-BiblioFlow-Signature", ""),
                now=now,
            )
            if not ok:
                self.send_response(401)
                self.end_headers()
                return

            try:
                event = validate_event_payload(
                    body,
                    header_event_id=self.headers.get("X-BiblioFlow-Event-Id"),
                    header_event_type=self.headers.get("X-BiblioFlow-Event"),
                )
                outcome = plugin.submit_event(event)
            except ValueError:
                self.send_response(400)
                self.end_headers()
                return

            self.send_response(202 if outcome == "queued" else 204)
            self.end_headers()

    return Handler


def create_server(plugin: EnrichmentPlugin, *, now_fn=None) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((plugin.config.host, plugin.config.port), make_handler(plugin, now_fn=now_fn))


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        config = PluginConfig.from_env()
    except ValueError as exc:
        logger.error("configuration error: %s", exc)
        return 2
    plugin = EnrichmentPlugin(config)
    server = create_server(plugin)

    def _shutdown(_signum: int, _frame: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    logger.info("listening on %s:%d", config.host, config.port)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        plugin.wait_idle()
        plugin.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
