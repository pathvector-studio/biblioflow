"""Explicit retraction / correction check via Crossref (``specs/retraction-warning.md``).

Queries ``https://api.crossref.org/works/{doi}`` only when explicitly requested by a user. Inspects structured
fields (``updated-by``, which includes Crossmark ``update-to`` inverses and Retraction Watch records, plus
``relation["is-retracted-by"]``) and records the highest-severity status on the paper.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import not_found
from app.core.net import BlockedDestination, UpstreamHTTPError, safe_get_json
from app.models.paper import Paper
from app.schemas.metadata import UpstreamError
from app.schemas.retraction import (
    RetractionCheckResult,
    RetractionNotice,
    RetractionNoticeKind,
    RetractionStatus,
)

logger = logging.getLogger("biblioflow.retraction")

CROSSREF_HOST = "api.crossref.org"
CROSSREF_WORKS_BASE = f"https://{CROSSREF_HOST}/works/"
MAX_LOOKUP_BYTES = 2 * 1024 * 1024
MAX_NOTICES = 10
MAX_FIELD_LEN = 200
TOTAL_TIMEOUT = 30.0

WARNING_STATUSES: frozenset[str] = frozenset({"retracted", "concern", "corrected"})
_SEVERITY: dict[RetractionNoticeKind, int] = {"retracted": 3, "concern": 2, "corrected": 1}

_RETRACT_RE = re.compile(r"\b(?:retract\w*|withdraw\w*|remov(?:al|ed))\b", re.IGNORECASE)
_CONCERN_RE = re.compile(r"\b(?:expression\s+of\s+concern|concern)\b", re.IGNORECASE)
_CORRECT_RE = re.compile(r"\b(?:correct\w*|errat\w*|corrigend\w*)\b", re.IGNORECASE)


class LookupFailed(Exception):
    pass


def crossref_work_url(doi: str) -> str:
    return CROSSREF_WORKS_BASE + quote(doi.strip(), safe="/")


def _clean_str(value: Any, *, max_len: int = MAX_FIELD_LEN) -> str | None:
    if not isinstance(value, str):
        return None
    s = " ".join(value.replace("\x00", "").split())
    return s[:max_len] if s else None


def _normalize_label(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"[-_]+", " ", value).strip().lower()


def _classify_kind(raw_type: str | None, raw_label: str | None) -> RetractionNoticeKind | None:
    text = f"{_normalize_label(raw_type)} {_normalize_label(raw_label)}".strip()
    if not text:
        return None
    if _RETRACT_RE.search(text):
        return "retracted"
    if _CONCERN_RE.search(text):
        return "concern"
    if _CORRECT_RE.search(text):
        return "corrected"
    return None


def _extract_date(raw: Any) -> str | None:
    if not isinstance(raw, dict):
        return None
    parts = raw.get("date-parts")
    if isinstance(parts, list) and parts and isinstance(parts[0], list) and parts[0]:
        nums = [p for p in parts[0][:3] if isinstance(p, int)]
        if nums and 1000 <= nums[0] <= 3000:
            if len(nums) == 1:
                return f"{nums[0]:04d}"
            if len(nums) == 2:
                return f"{nums[0]:04d}-{nums[1]:02d}"
            return f"{nums[0]:04d}-{nums[1]:02d}-{nums[2]:02d}"
    dt = _clean_str(raw.get("date-time"), max_len=32)
    if dt and len(dt) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}", dt):
        return dt[:10]
    return None


def parse_crossref_message(message: dict[str, Any]) -> tuple[RetractionStatus, list[RetractionNotice]]:
    """Extract retraction/concern/correction notices and overall status from a Crossref work ``message``."""
    notices: list[RetractionNotice] = []
    seen: set[tuple[str, str | None, str | None]] = set()

    def _add(notice: RetractionNotice) -> None:
        key = (notice.kind, (notice.doi or "").lower() or None, (notice.type or "").lower() or None)
        if key in seen:
            return
        seen.add(key)
        notices.append(notice)

    updated_by = message.get("updated-by")
    if isinstance(updated_by, list):
        for entry in updated_by:
            if not isinstance(entry, dict):
                continue
            raw_type = _clean_str(entry.get("type"))
            raw_label = _clean_str(entry.get("label"))
            kind = _classify_kind(raw_type, raw_label)
            if kind is None:
                continue
            _add(
                RetractionNotice(
                    kind=kind,
                    type=raw_type,
                    label=raw_label,
                    doi=_clean_str(entry.get("DOI")),
                    date=_extract_date(entry.get("updated")),
                    source=_clean_str(entry.get("source")),
                )
            )

    relation = message.get("relation")
    if isinstance(relation, dict):
        retracted_by = relation.get("is-retracted-by")
        if isinstance(retracted_by, list):
            for rel in retracted_by:
                if not isinstance(rel, dict):
                    continue
                rel_doi = _clean_str(rel.get("id")) if _clean_str(rel.get("id-type")) == "doi" else None
                _add(
                    RetractionNotice(
                        kind="retracted",
                        type="is-retracted-by",
                        label="Retraction",
                        doi=rel_doi,
                        date=None,
                        source="crossref-relation",
                    )
                )

    notices.sort(key=lambda n: (-_SEVERITY[n.kind], n.date or "", n.doi or ""))
    notices = notices[:MAX_NOTICES]
    status: RetractionStatus = notices[0].kind if notices else "none"
    return status, notices


def parse_stored_notices(info: dict[str, Any] | None) -> list[RetractionNotice]:
    if not isinstance(info, dict):
        return []
    raw = info.get("notices")
    if not isinstance(raw, list):
        return []
    out: list[RetractionNotice] = []
    for item in raw[:MAX_NOTICES]:
        if not isinstance(item, dict):
            continue
        try:
            out.append(RetractionNotice.model_validate(item))
        except Exception:
            continue
    return out


async def lookup_crossref(
    client: httpx.AsyncClient, doi: str, *, mailto: str | None = None
) -> dict[str, Any] | None:
    """Fetch Crossref work ``message`` for ``doi``, or None on 404. Raises ``LookupFailed`` on upstream error."""
    params: dict[str, str] = {}
    if mailto and mailto.strip():
        params["mailto"] = mailto.strip()
    try:
        data = await safe_get_json(
            client,
            crossref_work_url(doi),
            max_bytes=MAX_LOOKUP_BYTES,
            allowed_hosts={CROSSREF_HOST},
            params=params or None,
        )
    except UpstreamHTTPError as exc:
        if exc.status_code == 404:
            return None
        raise LookupFailed(f"HTTP {exc.status_code}") from None
    except (UpstreamError, BlockedDestination) as exc:
        raise LookupFailed(type(exc).__name__) from None
    msg = data.get("message") if isinstance(data, dict) else None
    if not isinstance(msg, dict):
        raise LookupFailed("unexpected response")
    return msg


async def check_for_paper(
    db: AsyncSession,
    *,
    paper_id: uuid.UUID,
    workspace_id: uuid.UUID,
    doi: str,
    settings: Settings,
    client_factory: Callable[[], httpx.AsyncClient],
) -> tuple[RetractionCheckResult, Paper | None]:
    """Query Crossref for ``doi`` and persist the result on the paper.

    The caller has checked access and ended any read transaction so no DB connection is held during network I/O.
    Returns ``(result_without_paper, updated_paper_or_none)``.
    """
    assert doi

    async def run_lookup() -> dict[str, Any] | None | RetractionCheckResult:
        async with client_factory() as client:
            try:
                return await lookup_crossref(client, doi, mailto=settings.crossref_mailto)
            except LookupFailed:
                return RetractionCheckResult(outcome="failed", reason="lookup_failed")

    try:
        raw = await asyncio.wait_for(run_lookup(), TOTAL_TIMEOUT)
    except TimeoutError:
        logger.info("retraction check paper=%s outcome=failed reason=timeout", paper_id)
        return RetractionCheckResult(outcome="failed", reason="timeout"), None

    if isinstance(raw, RetractionCheckResult):
        logger.info("retraction check paper=%s outcome=%s reason=%s", paper_id, raw.outcome, raw.reason)
        return raw, None
    if raw is None:
        logger.info("retraction check paper=%s outcome=not_found reason=unknown_doi", paper_id)
        return RetractionCheckResult(outcome="not_found", reason="unknown_doi"), None

    status, notices = parse_crossref_message(raw)
    paper = (
        await db.execute(
            select(Paper).where(Paper.id == paper_id, Paper.workspace_id == workspace_id, Paper.deleted_at.is_(None))
        )
    ).scalar_one_or_none()
    if paper is None:
        raise not_found()
    now = datetime.now(UTC)
    paper.retraction_status = status
    paper.retraction_checked_at = now
    paper.retraction_info = {"source": "crossref", "notices": [n.model_dump(mode="json") for n in notices]}
    paper.retraction_dismissed_at = None
    await db.commit()

    logger.info("retraction check paper=%s outcome=checked status=%s", paper_id, status)
    return (
        RetractionCheckResult(outcome="checked", status=status, notices=notices, checked_at=now),
        paper,
    )
