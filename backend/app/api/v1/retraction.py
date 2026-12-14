"""Explicit retraction / correction check via Crossref (``specs/retraction-warning.md``)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import httpx
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Principal, get_paper_for_user, require_scopes
from app.api.v1.papers import _detail, _rate_limit
from app.core.config import get_settings
from app.core.net import safe_client
from app.core.ratelimit import enforce_rate_limit
from app.core.redis import get_redis
from app.core.security import SCOPE_WRITE_PAPERS
from app.db.session import get_db
from app.models.workspace import WorkspaceRole
from app.schemas.paper import PaperDetail
from app.schemas.retraction import RetractionCheckResult
from app.services import retraction

router = APIRouter(prefix="/papers", tags=["papers"])

USER_RATE_LIMIT = 20  # per user and minute
INSTANCE_RATE_LIMIT = 60  # per instance and minute (politeness towards Crossref)


def _lookup_client() -> httpx.AsyncClient:
    return safe_client(allowed_hosts={retraction.CROSSREF_HOST})


# Tests replace this with a factory returning a client backed by httpx.MockTransport.
_lookup_client_factory = _lookup_client


@router.post("/{paper_id}/retraction-check", response_model=RetractionCheckResult)
async def check_paper_retraction(
    paper_id: uuid.UUID,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> RetractionCheckResult:
    """Explicitly query Crossref for retraction / expression-of-concern / correction notices for the paper's DOI.

    Lookup results come back as 200 with ``outcome`` = ``checked`` | ``not_found`` | ``failed``.
    Request errors: 404 when the paper is not editable by the caller, 422 when it has no DOI, 429 on rate limit.
    """
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.editor)
    doi = (paper.doi or "").strip()
    if not doi:
        raise HTTPException(status_code=422, detail="Paper has no DOI")
    workspace_id = paper.workspace_id
    await _rate_limit(principal, "papers_retraction_check", USER_RATE_LIMIT)
    await enforce_rate_limit(get_redis(), "crossref_retraction", ("instance",), INSTANCE_RATE_LIMIT)
    # Release the read transaction and DB connection before the Crossref network request.
    await db.rollback()

    result, updated = await retraction.check_for_paper(
        db,
        paper_id=paper_id,
        workspace_id=workspace_id,
        doi=doi,
        settings=get_settings(),
        client_factory=_lookup_client_factory,
    )
    if updated is not None:
        result.paper = await _detail(db, updated)
    return result


@router.post("/{paper_id}/retraction-dismiss", response_model=PaperDetail)
async def dismiss_retraction_warning(
    paper_id: uuid.UUID,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> PaperDetail:
    """Hide a retraction / concern / correction warning badge for this paper (e.g. false positive)."""
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.editor)
    if paper.retraction_status not in retraction.WARNING_STATUSES:
        raise HTTPException(status_code=409, detail="Paper has no retraction warning")
    if paper.retraction_dismissed_at is None:
        paper.retraction_dismissed_at = datetime.now(UTC)
        await db.commit()
    return await _detail(db, paper)


@router.delete("/{paper_id}/retraction-dismiss", response_model=PaperDetail)
async def restore_retraction_warning(
    paper_id: uuid.UUID,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> PaperDetail:
    """Restore a previously dismissed retraction / concern / correction warning badge."""
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.editor)
    if paper.retraction_dismissed_at is not None:
        paper.retraction_dismissed_at = None
        await db.commit()
    return await _detail(db, paper)
