"""Web page snapshot fetching and library storage (``specs/web-snapshot.md``).

Fetches a user-specified HTML page through the SSRF-safe ``safe_stream`` client, enforces content-type,
size and timeout limits, and stores the HTML + metadata under ``{library_root}/snapshots/{paper_id}/``
without requiring any database migration.
"""

from __future__ import annotations

import asyncio
import codecs
import html
import json
import logging
import os
import re
import shutil
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx

from app.core.net import BlockedDestination, safe_stream, validate_url
from app.schemas.snapshot import WebSnapshot
from app.services.storage.files import TooLarge, discard, incoming_dir, receive_stream
from app.services.storage.paths import PathTraversalError, resolve_in_library

logger = logging.getLogger("biblioflow.snapshots")

ALLOWED_CONTENT_TYPES = frozenset({"text/html", "application/xhtml+xml"})
MAX_SNAPSHOT_BYTES = 5 * 1024 * 1024  # 5 MiB
SNAPSHOT_TOTAL_TIMEOUT = 30.0
MAX_SNAPSHOTS_PER_PAPER = 20
CHUNK_SIZE = 64 * 1024
TITLE_SCAN_BYTES = 128 * 1024
MAX_TITLE_LEN = 500
SNAPSHOT_CSP = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:"

_CHARSET_RE = re.compile(r"(?:^|;)\s*charset\s*=\s*\"?([A-Za-z0-9._-]{1,40})\"?", re.I)
_TITLE_RE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.I | re.S)
_WS_RE = re.compile(r"\s+")


class SnapshotError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _parse_content_type(header: str) -> tuple[str, str]:
    """Return ``(media_type, safe_charset)`` from a ``Content-Type`` header."""
    media_type = header.split(";", 1)[0].strip().lower()
    charset = "utf-8"
    m = _CHARSET_RE.search(header)
    if m:
        candidate = m.group(1).strip()
        try:
            codecs.lookup(candidate)
            charset = candidate
        except LookupError:
            pass
    return media_type, charset


def extract_title(raw_bytes: bytes, charset: str = "utf-8") -> str | None:
    """Extract and clean ``<title>...</title>`` from the leading bytes of an HTML document."""
    try:
        text = raw_bytes[:TITLE_SCAN_BYTES].decode(charset, errors="replace")
    except LookupError:
        text = raw_bytes[:TITLE_SCAN_BYTES].decode("utf-8", errors="replace")
    m = _TITLE_RE.search(text)
    if not m:
        return None
    cleaned = _WS_RE.sub(" ", html.unescape(m.group(1))).strip()
    if not cleaned:
        return None
    return cleaned[:MAX_TITLE_LEN]


def _paper_dir(paper_id: uuid.UUID, root: str | Path) -> Path:
    return resolve_in_library(f"snapshots/{paper_id}", root)


def _snapshot_paths(paper_id: uuid.UUID, snapshot_id: uuid.UUID, root: str | Path) -> tuple[Path, Path]:
    html_path = resolve_in_library(f"snapshots/{paper_id}/{snapshot_id}.html", root)
    meta_path = resolve_in_library(f"snapshots/{paper_id}/{snapshot_id}.meta.json", root)
    return html_path, meta_path


def _read_meta(meta_path: Path) -> tuple[WebSnapshot, str] | None:
    if meta_path.is_symlink() or not meta_path.is_file():
        return None
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        snap = WebSnapshot(
            id=uuid.UUID(data["id"]),
            url=data["url"],
            final_url=data["final_url"],
            title=data.get("title"),
            content_type=data["content_type"],
            size=int(data["size"]),
            sha256=data["sha256"],
            captured_at=datetime.fromisoformat(data["captured_at"]),
        )
        charset = data.get("charset") or "utf-8"
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", charset):
            charset = "utf-8"
        return snap, charset
    except (OSError, ValueError, KeyError, TypeError):
        return None


def list_snapshots(paper_id: uuid.UUID, root: str | Path) -> list[WebSnapshot]:
    """List saved snapshots for ``paper_id``, newest first."""
    snap_dir = _paper_dir(paper_id, root)
    if not snap_dir.is_dir():
        return []
    entries = {entry.name: entry for entry in snap_dir.iterdir()}
    out: list[WebSnapshot] = []
    for name, meta_path in entries.items():
        if not name.endswith(".meta.json"):
            continue
        parsed = _read_meta(meta_path)
        if parsed is None:
            continue
        snap, _ = parsed
        html_path = entries.get(f"{snap.id}.html")
        if html_path is None or html_path.is_symlink() or not html_path.is_file():
            continue
        out.append(snap)
    out.sort(key=lambda s: s.captured_at, reverse=True)
    return out


def _find_snapshot_files(
    paper_id: uuid.UUID, snapshot_id: uuid.UUID, root: str | Path
) -> tuple[Path | None, Path | None]:
    """Locate ``(html_path, meta_path)`` by matching entries from ``iterdir()`` rather than joining request input."""
    snap_dir = _paper_dir(paper_id, root)
    if not snap_dir.is_dir():
        return None, None
    want_html = f"{snapshot_id}.html"
    want_meta = f"{snapshot_id}.meta.json"
    html_path: Path | None = None
    meta_path: Path | None = None
    for entry in snap_dir.iterdir():
        if entry.name == want_html:
            html_path = entry
        elif entry.name == want_meta:
            meta_path = entry
    return html_path, meta_path


def get_snapshot_content(paper_id: uuid.UUID, snapshot_id: uuid.UUID, root: str | Path) -> tuple[Path, str, str]:
    """Return ``(html_path, media_type_header, sha256)`` or raise ``FileNotFoundError``."""
    html_path, meta_path = _find_snapshot_files(paper_id, snapshot_id, root)
    if html_path is None or meta_path is None:
        raise FileNotFoundError("snapshot not found")
    parsed = _read_meta(meta_path)
    if parsed is None or html_path.is_symlink() or not html_path.is_file():
        raise FileNotFoundError("snapshot not found")
    snap, charset = parsed
    return html_path, f"text/html; charset={charset}", snap.sha256


def delete_snapshot(paper_id: uuid.UUID, snapshot_id: uuid.UUID, root: str | Path) -> bool:
    """Remove a snapshot's HTML and metadata files. Return True if anything was removed."""
    html_path, meta_path = _find_snapshot_files(paper_id, snapshot_id, root)
    existed = False
    for path in (meta_path, html_path):
        if path is not None and (path.exists() or path.is_symlink()):
            path.unlink(missing_ok=True)
            existed = True
    snap_dir = _paper_dir(paper_id, root)
    if snap_dir.is_dir():
        try:
            snap_dir.rmdir()  # only removes if empty
        except OSError:
            pass
    return existed


def purge_for_paper(paper_id: uuid.UUID, root: str | Path) -> None:
    """Best-effort removal of all snapshots belonging to a permanently deleted paper."""
    try:
        snap_dir = _paper_dir(paper_id, root)
    except PathTraversalError:
        return
    if snap_dir.is_dir():
        shutil.rmtree(snap_dir, ignore_errors=True)


async def capture_snapshot(
    client_factory: Callable[[], httpx.AsyncClient],
    *,
    paper_id: uuid.UUID,
    url: str,
    root: str | Path,
    max_bytes: int = MAX_SNAPSHOT_BYTES,
    total_timeout: float = SNAPSHOT_TOTAL_TIMEOUT,
) -> WebSnapshot:
    """Fetch ``url`` (SSRF-safe, HTML only, size-capped) and store it as an attachment to ``paper_id``."""
    try:
        parsed_url = validate_url(url)
    except (BlockedDestination, ValueError):
        raise SnapshotError(400, "URL not allowed") from None

    if len(list_snapshots(paper_id, root)) >= MAX_SNAPSHOTS_PER_PAPER:
        raise SnapshotError(409, f"At most {MAX_SNAPSHOTS_PER_PAPER} snapshots per paper")

    async def _fetch():
        async with client_factory() as client:
            async with safe_stream(client, parsed_url, headers={"Accept": "text/html,application/xhtml+xml;q=0.9"}) as resp:
                if not 200 <= resp.status_code < 300:
                    raise SnapshotError(502, f"Remote server returned HTTP {resp.status_code}")
                media_type, charset = _parse_content_type(resp.headers.get("content-type", ""))
                if media_type not in ALLOWED_CONTENT_TYPES:
                    raise SnapshotError(415, "URL did not return an HTML page")
                declared = resp.headers.get("content-length")
                if declared and declared.isdigit() and int(declared) > max_bytes:
                    raise TooLarge("declared length too large")
                staged = await receive_stream(resp.aiter_bytes(CHUNK_SIZE), root, max_bytes)
                return staged, str(resp.url), media_type, charset

    try:
        staged, final_url, media_type, charset = await asyncio.wait_for(_fetch(), total_timeout)
    except SnapshotError:
        raise
    except BlockedDestination:
        logger.info("snapshot paper=%s outcome=blocked host=%s", paper_id, parsed_url.host)
        raise SnapshotError(400, "URL not allowed") from None
    except TooLarge:
        logger.info("snapshot paper=%s outcome=too_large host=%s", paper_id, parsed_url.host)
        raise SnapshotError(413, "Snapshot exceeds size limit") from None
    except TimeoutError:
        logger.info("snapshot paper=%s outcome=timeout host=%s", paper_id, parsed_url.host)
        raise SnapshotError(504, "Timed out fetching URL") from None
    except httpx.HTTPError:
        logger.info("snapshot paper=%s outcome=fetch_failed host=%s", paper_id, parsed_url.host)
        raise SnapshotError(502, "Failed to fetch URL") from None

    if staged.size == 0:
        discard(staged)
        raise SnapshotError(422, "Empty HTML response")

    # Re-check count before committing to disk (guards against concurrent requests).
    if len(list_snapshots(paper_id, root)) >= MAX_SNAPSHOTS_PER_PAPER:
        discard(staged)
        raise SnapshotError(409, f"At most {MAX_SNAPSHOTS_PER_PAPER} snapshots per paper")

    snapshot_id = uuid.uuid4()
    captured_at = datetime.now(UTC)
    html_path, meta_path = _snapshot_paths(paper_id, snapshot_id, root)
    tmp_meta = incoming_dir(root) / f"{uuid.uuid4().hex}.meta.part"
    try:
        with open(staged.path, "rb") as fh:
            head_bytes = fh.read(TITLE_SCAN_BYTES)
        title = extract_title(head_bytes, charset)
        meta_payload = {
            "id": str(snapshot_id),
            "url": str(parsed_url),
            "final_url": final_url,
            "title": title,
            "content_type": media_type,
            "charset": charset,
            "size": staged.size,
            "sha256": staged.sha256,
            "captured_at": captured_at.isoformat(),
        }
        tmp_meta.write_text(json.dumps(meta_payload, ensure_ascii=False), encoding="utf-8")
        html_path.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
        os.replace(staged.path, html_path)
        os.replace(tmp_meta, meta_path)
    except Exception:
        discard(staged)
        tmp_meta.unlink(missing_ok=True)
        html_path.unlink(missing_ok=True)
        meta_path.unlink(missing_ok=True)
        raise

    logger.info("snapshot paper=%s snapshot=%s outcome=saved host=%s", paper_id, snapshot_id, httpx.URL(final_url).host)
    return WebSnapshot(
        id=snapshot_id,
        url=str(parsed_url),
        final_url=final_url,
        title=title,
        content_type=media_type,
        size=staged.size,
        sha256=staged.sha256,
        captured_at=captured_at,
    )
