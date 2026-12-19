"""EPUB attachments (``specs/epub.md``)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Principal, get_paper_for_user, require_scopes
from app.api.v1.papers import FILE_CACHE_CONTROL, OpenedFileResponse, _etag_matches, _rate_limit
from app.core.config import get_settings
from app.core.errors import not_found
from app.core.security import SCOPE_READ_PAPERS, SCOPE_WRITE_PAPERS
from app.db.session import get_db
from app.models.workspace import WorkspaceRole
from app.schemas.epub import EpubAttachment
from app.services import epubs
from app.services.epubs import EPUB_DOWNLOAD_CSP, EPUB_MEDIA_TYPE, EpubError

router = APIRouter(prefix="/papers", tags=["papers"])

USER_RATE_LIMIT = 20  # per user and minute
CHUNK_SIZE = 64 * 1024


async def _upload_chunks(upload: UploadFile) -> AsyncIterator[bytes]:
    while True:
        chunk = await upload.read(CHUNK_SIZE)
        if not chunk:
            break
        yield chunk


@router.get("/{paper_id}/epubs", response_model=list[EpubAttachment])
async def list_paper_epubs(
    paper_id: uuid.UUID,
    principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> list[EpubAttachment]:
    """List EPUB files attached to a paper, newest first."""
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.viewer)
    return epubs.list_epubs(paper.id, get_settings().library_root)


@router.post("/{paper_id}/epubs", response_model=EpubAttachment, status_code=201)
async def upload_paper_epub(
    paper_id: uuid.UUID,
    file: UploadFile = File(...),
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> EpubAttachment:
    """Upload and attach an EPUB file to a paper, extracting its Dublin Core metadata."""
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.editor)
    await _rate_limit(principal, "papers_epub_upload", USER_RATE_LIMIT)
    settings = get_settings()
    try:
        return await epubs.save_epub(
            _upload_chunks(file),
            paper_id=paper.id,
            filename=file.filename,
            root=settings.library_root,
            max_bytes=settings.max_upload_bytes,
        )
    except EpubError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None
    finally:
        await file.close()


@router.get("/{paper_id}/epubs/{epub_id}/download", response_model=None)
async def download_paper_epub(
    paper_id: uuid.UUID,
    epub_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Download a saved EPUB attachment (always as an attachment, never rendered inline)."""
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.viewer)
    try:
        path, filename, sha256 = epubs.get_epub_file(paper.id, epub_id, get_settings().library_root)
    except FileNotFoundError:
        raise not_found() from None
    etag = f'"{sha256}"'
    headers = {
        "Cache-Control": FILE_CACHE_CONTROL,
        "Content-Security-Policy": EPUB_DOWNLOAD_CSP,
        "ETag": etag,
    }
    if _etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    try:
        # Opened here so a DELETE landing after the lookup is a 404, not a 500 or a cut-off 200.
        return OpenedFileResponse.open(
            path,
            media_type=EPUB_MEDIA_TYPE,
            filename=filename,
            content_disposition_type="attachment",
            headers=headers,
        )
    except FileNotFoundError:
        raise not_found() from None


@router.delete("/{paper_id}/epubs/{epub_id}", status_code=204)
async def delete_paper_epub(
    paper_id: uuid.UUID,
    epub_id: uuid.UUID,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Delete an attached EPUB file."""
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.editor)
    if not epubs.delete_epub(paper.id, epub_id, get_settings().library_root):
        raise not_found()
    return Response(status_code=204)
