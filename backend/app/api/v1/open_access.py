"""Open-access PDF fetch via Unpaywall (``specs/oa-pdf-fetch.md``).

Included before the papers router so ``/papers/open-access/status`` is never matched by a ``/papers/{paper_id}`` route.
"""

from __future__ import annotations

import uuid

import httpx
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Principal, get_paper_for_user, require_scopes
from app.api.v1.papers import _detail, _rate_limit
from app.core.config import get_settings
from app.core.errors import not_found
from app.core.net import safe_client
from app.core.ratelimit import enforce_rate_limit
from app.core.redis import get_redis
from app.core.security import SCOPE_READ_PAPERS, SCOPE_WRITE_PAPERS
from app.db.session import get_db
from app.models.workspace import WorkspaceRole
from app.schemas.open_access import OpenAccessResult, OpenAccessStatus
from app.services import open_access
from app.services.metadata import get_resolver

router = APIRouter(prefix="/papers", tags=["papers"])

USER_RATE_LIMIT = 10  # per user and minute
INSTANCE_RATE_LIMIT = 60  # per instance and minute (politeness towards Unpaywall)


def _lookup_client() -> httpx.AsyncClient:
    return safe_client(allowed_hosts={open_access.UNPAYWALL_HOST})


# Tests replace these with factories returning clients backed by httpx.MockTransport.
_lookup_client_factory = _lookup_client
_download_client_factory = safe_client


@router.get("/open-access/status", response_model=OpenAccessStatus)
async def open_access_status(principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS))) -> OpenAccessStatus:
    """Is the open-access PDF fetch on? Never contacts anyone. ``problem`` names settings only, never values."""
    problem = get_settings().oa_fetch_problem
    return OpenAccessStatus(enabled=problem is None, problem=problem)


@router.post("/{paper_id}/open-access-pdf", response_model=OpenAccessResult)
async def fetch_open_access_pdf(
    paper_id: uuid.UUID,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
    resolver=Depends(get_resolver),
) -> OpenAccessResult:
    """Ask Unpaywall for an open-access copy of the paper's DOI and attach the first PDF found.

    Lookup/download results come back as 200 with ``outcome`` = ``attached`` | ``not_found`` | ``failed`` (and a
    ``reason``). Request errors: 404 when the feature is off or the paper is not editable by the caller, 409 when the
    paper already has a PDF, 422 when it has no DOI."""
    settings = get_settings()
    if settings.oa_fetch_problem is not None:
        raise not_found()
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.editor)
    if paper.has_pdf:
        raise HTTPException(status_code=409, detail="Paper already has a PDF")
    doi = (paper.doi or "").strip()
    if not doi:
        raise HTTPException(status_code=422, detail="Paper has no DOI")
    workspace_id = paper.workspace_id
    user_id = principal.user.id
    await _rate_limit(principal, "papers_open_access", USER_RATE_LIMIT)
    await enforce_rate_limit(get_redis(), "unpaywall", ("instance",), INSTANCE_RATE_LIMIT)
    # Release the read transaction and DB connection before Unpaywall/PDF network I/O (up to 120s).
    await db.rollback()
    result, updated = await open_access.fetch_for_paper(
        db,
        paper_id=paper_id,
        doi=doi,
        workspace_id=workspace_id,
        user_id=user_id,
        resolver=resolver,
        settings=settings,
        lookup_client_factory=_lookup_client_factory,
        download_client_factory=_download_client_factory,
    )
    if updated is not None:
        result.paper = await _detail(db, updated)
    return result
