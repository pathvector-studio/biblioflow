"""Web page snapshot attachments (``specs/web-snapshot.md``)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Principal, get_paper_for_user, require_scopes
from app.api.v1.papers import FILE_CACHE_CONTROL, _etag_matches, _rate_limit
from app.core.config import get_settings
from app.core.errors import not_found
from app.core.net import safe_client
from app.core.security import SCOPE_READ_PAPERS, SCOPE_WRITE_PAPERS
from app.db.session import get_db
from app.models.workspace import WorkspaceRole
from app.schemas.snapshot import WebSnapshot, WebSnapshotCreate
from app.services import snapshots
from app.services.snapshots import SNAPSHOT_CSP, SnapshotError

router = APIRouter(prefix="/papers", tags=["papers"])

USER_RATE_LIMIT = 10  # per user and minute

# Tests replace this with a factory returning a client backed by httpx.MockTransport.
_http_client_factory = safe_client


@router.get("/{paper_id}/snapshots", response_model=list[WebSnapshot])
async def list_paper_snapshots(
    paper_id: uuid.UUID,
    principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> list[WebSnapshot]:
    """List web page snapshots attached to a paper, newest first."""
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.viewer)
    return snapshots.list_snapshots(paper.id, get_settings().library_root)


@router.post("/{paper_id}/snapshots", response_model=WebSnapshot, status_code=201)
async def create_paper_snapshot(
    paper_id: uuid.UUID,
    body: WebSnapshotCreate,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> WebSnapshot:
    """Explicitly fetch a web page's HTML (SSRF-safe, size-capped) and attach it to a paper."""
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.editor)
    await _rate_limit(principal, "papers_web_snapshot", USER_RATE_LIMIT)
    try:
        return await snapshots.capture_snapshot(
            _http_client_factory,
            paper_id=paper.id,
            url=body.url,
            root=get_settings().library_root,
        )
    except SnapshotError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None


@router.get("/{paper_id}/snapshots/{snapshot_id}/content", response_model=None)
async def get_paper_snapshot_content(
    paper_id: uuid.UUID,
    snapshot_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> FileResponse | Response:
    """Serve a saved HTML snapshot with a strict sandbox CSP so scripts and external loads cannot run."""
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.viewer)
    try:
        path, media_type, sha256 = snapshots.get_snapshot_content(
            paper.id, snapshot_id, get_settings().library_root
        )
    except FileNotFoundError:
        raise not_found() from None
    etag = f'"{sha256}"'
    headers = {
        "Cache-Control": FILE_CACHE_CONTROL,
        "Content-Security-Policy": SNAPSHOT_CSP,
        "ETag": etag,
    }
    if _etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    return FileResponse(
        path,
        media_type=media_type,
        filename=f"{snapshot_id}.html",
        content_disposition_type="inline",
        headers=headers,
    )


@router.delete("/{paper_id}/snapshots/{snapshot_id}", status_code=204)
async def delete_paper_snapshot(
    paper_id: uuid.UUID,
    snapshot_id: uuid.UUID,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Delete a saved web page snapshot."""
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.editor)
    if not snapshots.delete_snapshot(paper.id, snapshot_id, get_settings().library_root):
        raise not_found()
    return Response(status_code=204)
