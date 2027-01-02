from __future__ import annotations

import asyncio
import logging
import os
import re
import stat
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO

import anyio
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from starlette.datastructures import UploadFile as StarletteUploadFile
from sqlalchemy import and_, case, exists, func, not_, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    Principal,
    accessible_workspace_ids,
    get_paper_for_user,
    get_workspace_for_user,
    require_scopes,
)
from app.core.config import get_settings
from app.core.errors import not_found
from app.core.middleware import format_size_limit
from app.core.net import BlockedDestination, safe_client
from app.core.ratelimit import enforce_rate_limit
from app.core.redis import get_redis
from app.core.security import SCOPE_READ_PAPERS, SCOPE_WRITE_PAPERS
from app.db.session import get_db
from app.db.sql import LIKE_ESCAPE, escape_like
from app.models.chunk import PaperChunk
from app.models.collection import Collection, paper_collections
from app.models.paper import IdentifierType, ItemType, Paper, PaperStatus
from app.models.paper_relation import PaperRelation
from app.models.tag import Tag, paper_tags
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceKind, WorkspaceRole
from app.schemas.chunk import ChunkOut, ChunksOut, NoteAppendIn, NoteAppendOut
from app.schemas.metadata import Author, LookupResult, PaperMetadata, UpstreamError
from app.schemas.paper import (
    ImportUrlIn,
    MetadataOnlyIn,
    PaperDetail,
    PaperLight,
    PaperPatch,
    TrashedPaper,
    TrashEmptied,
)
from app.services import ingest, remote_pdf, retraction as retraction_service, webhooks
from app.services.ingest import IngestError
from app.services.metadata import get_resolver, identifiers
from app.services.metadata.isbn import normalize_isbn
from app.services.storage.files import DISK_FULL_DETAIL, TooLarge, is_disk_full, receive_stream
from app.services.storage.paths import PathTraversalError, generate_internal_identifier, resolve_in_library

router = APIRouter(prefix="/papers", tags=["papers"])
trash_logger = logging.getLogger("biblioflow.trash")

CHUNK = 64 * 1024
IMPORT_TOTAL_TIMEOUT = 120.0

# Tests replace this with a factory returning a client backed by httpx.MockTransport.
_http_client_factory = safe_client


async def ingest_error_handler(request: Request, exc: IngestError) -> JSONResponse:
    return JSONResponse(exc.body(), status_code=exc.status_code)


# ------------------------------------------------------------------ helpers
async def _workspace(
    db: AsyncSession, principal: Principal, workspace_id: uuid.UUID | None, min_role: WorkspaceRole
) -> Workspace:
    if workspace_id is None:
        workspace_id = (
            await db.execute(
                select(Workspace.id).where(
                    Workspace.kind == WorkspaceKind.personal, Workspace.owner_id == principal.user.id
                )
            )
        ).scalar_one_or_none()
        if workspace_id is None:
            raise not_found()
    ws, _ = await get_workspace_for_user(db, workspace_id, principal, min_role)
    return ws


def _authors(raw: list[Any] | None) -> list[Author]:
    return [Author.model_validate(a) for a in (raw or [])]


async def _tags_by_paper(db: AsyncSession, paper_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
    out: dict[uuid.UUID, list[str]] = {pid: [] for pid in paper_ids}
    if not paper_ids:
        return out
    rows = await db.execute(
        select(paper_tags.c.paper_id, Tag.name)
        .join(Tag, Tag.id == paper_tags.c.tag_id)
        .where(paper_tags.c.paper_id.in_(paper_ids))
        .order_by(func.lower(Tag.name))
    )
    for pid, name in rows.all():
        out[pid].append(name)
    return out


async def _detail(db: AsyncSession, paper: Paper) -> PaperDetail:
    await db.refresh(paper)  # server-side defaults / onupdate columns may be expired after a flush
    tags = (await _tags_by_paper(db, [paper.id]))[paper.id]
    cids = (
        await db.execute(select(paper_collections.c.collection_id).where(paper_collections.c.paper_id == paper.id))
    ).scalars()
    return PaperDetail(
        id=paper.id,
        workspace_id=paper.workspace_id,
        identifier=paper.identifier,
        identifier_type=paper.identifier_type,
        doi=paper.doi,
        arxiv_id=paper.arxiv_id,
        citekey=paper.citekey,
        title=paper.title,
        authors=_authors(paper.authors),
        year=paper.year,
        venue=paper.venue,
        item_type=paper.item_type,
        publisher=paper.publisher,
        abstract=paper.abstract,
        bibtex=paper.bibtex,
        notes_md=paper.notes_md,
        tags=tags,
        status=paper.status,
        has_pdf=paper.has_pdf,
        relative_file_path=paper.relative_file_path,
        file_size=paper.file_size,
        file_sha256=paper.file_sha256 if paper.has_pdf else None,
        page_count=paper.page_count,
        index_status=paper.index_status,
        retraction_status=paper.retraction_status,  # type: ignore[arg-type]
        retraction_dismissed=paper.retraction_dismissed_at is not None,
        retraction_checked_at=paper.retraction_checked_at,
        retraction_dismissed_at=paper.retraction_dismissed_at,
        retraction_notices=retraction_service.parse_stored_notices(paper.retraction_info),
        collection_ids=sorted(cids),
        created_at=paper.created_at,
        updated_at=paper.updated_at,
    )


def _like_pattern(q: str) -> str:
    return "%" + escape_like(q) + "%"


def _author_matches(pat: str) -> Any:
    """EXISTS over the authors JSONB array: family, given, or "given family" matches ``pat``."""
    elem = func.jsonb_array_elements(Paper.authors).table_valued("value").alias("author")
    value = elem.c.value
    full = func.concat_ws(" ", value.op("->>")("given"), value.op("->>")("family"))
    return exists().select_from(elem).where(
        or_(
            value.op("->>")("family").ilike(pat, escape=LIKE_ESCAPE),
            value.op("->>")("given").ilike(pat, escape=LIKE_ESCAPE),
            full.ilike(pat, escape=LIKE_ESCAPE),
        )
    )


def filter_conditions(
    *,
    q: str | None = None,
    tag: str | None = None,
    collection_id: uuid.UUID | None = None,
    year: int | None = None,
    status: PaperStatus | None = None,
    isolated: bool = False,
) -> list[Any]:
    """The filter conditions shared by the list, export and auto-export queries (no access check).
    Papers in the trash are always left out."""
    conds: list[Any] = [Paper.deleted_at.is_(None)]
    if q:
        q = q.replace("\x00", " ")  # stored text cannot hold NUL; treat it like a space (as the tag filter does)
    if q and q.strip():
        pat = _like_pattern(q.strip())
        matches = [
            Paper.title.ilike(pat, escape=LIKE_ESCAPE),
            Paper.identifier.ilike(pat, escape=LIKE_ESCAPE),
            Paper.citekey.ilike(pat, escape=LIKE_ESCAPE),
            _author_matches(pat),
        ]
        isbn = normalize_isbn(q)  # "978-4-00-..." or an ISBN-10 also finds the book stored as ISBN-13
        if isbn is not None:
            matches.append(and_(Paper.identifier_type == IdentifierType.isbn, Paper.identifier == isbn))
        conds.append(or_(*matches))
    if tag:
        # Stored tag names have their whitespace collapsed (ingest.normalize_tags) and cannot hold NUL.
        wanted = " ".join(tag.replace("\x00", " ").split())
        conds.append(
            exists().where(
                paper_tags.c.paper_id == Paper.id,
                paper_tags.c.tag_id == Tag.id,
                func.lower(Tag.name) == func.lower(wanted),  # fold both in PostgreSQL (Python differs for some letters)
            )
        )
    if collection_id is not None:
        conds.append(
            exists().where(paper_collections.c.paper_id == Paper.id, paper_collections.c.collection_id == collection_id)
        )
    if year is not None:
        conds.append(Paper.year == year)
    if status is not None:
        conds.append(Paper.status == status)
    if isolated:
        conds.append(not_(exists().where(or_(PaperRelation.paper_a_id == Paper.id, PaperRelation.paper_b_id == Paper.id))))
        conds.append(not_(exists().where(paper_tags.c.paper_id == Paper.id)))
        conds.append(not_(exists().where(paper_collections.c.paper_id == Paper.id)))
    return conds


async def paper_filter(
    db: AsyncSession,
    principal: Principal,
    *,
    q: str | None = None,
    tag: str | None = None,
    collection_id: uuid.UUID | None = None,
    year: int | None = None,
    status: PaperStatus | None = None,
    isolated: bool = False,
    workspace_id: uuid.UUID | None = None,
) -> Any:
    """WHERE clause shared by the list and export endpoints (always limited to the caller's workspaces)."""
    conds = [Paper.workspace_id.in_(accessible_workspace_ids(principal.user.id))]
    if workspace_id is not None:
        await get_workspace_for_user(db, workspace_id, principal, WorkspaceRole.viewer)
        conds.append(Paper.workspace_id == workspace_id)
    conds.extend(filter_conditions(q=q, tag=tag, collection_id=collection_id, year=year, status=status, isolated=isolated))
    return and_(*conds)


async def _rate_limit(principal: Principal, name: str, limit: int) -> None:
    await enforce_rate_limit(get_redis(), name, (str(principal.user.id),), limit)


async def _upload_chunks(file: UploadFile) -> AsyncIterator[bytes]:
    while chunk := await file.read(CHUNK):
        yield chunk


# ------------------------------------------------------------------ list / lookup / create
@router.get("/light", response_model=list[PaperLight])
async def list_papers_light(
    response: Response,
    q: str | None = Query(None, max_length=200),
    tag: str | None = Query(None, max_length=100),
    collection_id: uuid.UUID | None = None,
    year: int | None = Query(None, ge=1, le=9999),
    status: PaperStatus | None = None,
    isolated: bool = False,
    workspace_id: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> list[PaperLight]:
    where = await paper_filter(
        db, principal, q=q, tag=tag, collection_id=collection_id, year=year, status=status, isolated=isolated, workspace_id=workspace_id
    )

    total = (await db.execute(select(func.count()).select_from(Paper).where(where))).scalar_one()
    rows = (
        await db.execute(
            select(
                Paper.id, Paper.identifier, Paper.citekey, Paper.title, Paper.authors, Paper.year, Paper.venue,
                Paper.status, Paper.has_pdf, Paper.relative_file_path, Paper.item_type,
                Paper.retraction_status, Paper.retraction_dismissed_at,
            )
            .where(where)
            .order_by(Paper.created_at.desc(), Paper.id)
            .limit(limit)
            .offset(offset)
        )
    ).all()
    tags = await _tags_by_paper(db, [r.id for r in rows])
    response.headers["X-Total-Count"] = str(total)
    return [
        PaperLight(
            id=r.id, identifier=r.identifier, citekey=r.citekey, title=r.title, authors=_authors(r.authors),
            year=r.year, venue=r.venue, tags=tags[r.id], status=r.status, has_pdf=r.has_pdf,
            relative_file_path=r.relative_file_path,
            item_type=r.item_type,
            retraction_status=r.retraction_status,  # type: ignore[arg-type]
            retraction_dismissed=r.retraction_dismissed_at is not None,
        )
        for r in rows
    ]


@router.get("/lookup", response_model=LookupResult)
async def lookup(
    query: str = Query(..., min_length=1, max_length=500),
    principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS)),
    resolver=Depends(get_resolver),
) -> LookupResult:
    await _rate_limit(principal, "papers_lookup", 30)
    if "\x00" in query:  # no identifier or title holds NUL; refuse it rather than send it to CrossRef / arXiv / S2
        raise HTTPException(status_code=422, detail="query must not contain NUL characters")
    try:
        return await resolver.resolve(query.strip())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc) or "Invalid query") from None
    except UpstreamError:
        raise HTTPException(status_code=502, detail="upstream error") from None


@router.post("/metadata-only", response_model=PaperDetail, status_code=201)
async def create_metadata_only(
    body: MetadataOnlyIn,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
    resolver=Depends(get_resolver),
) -> PaperDetail:
    await _rate_limit(principal, "papers_metadata_only", 30)
    ws = await _workspace(db, principal, body.workspace_id, WorkspaceRole.editor)
    if body.identifier is not None:
        if identifiers.parse_query(body.identifier).kind == "title":
            raise HTTPException(status_code=422, detail="identifier must be a DOI or arXiv id")
        try:
            result = await resolver.resolve(body.identifier, limit=1)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc) or "Invalid identifier") from None
        except UpstreamError:
            raise HTTPException(status_code=502, detail="upstream error") from None
        if not result.results:
            raise HTTPException(status_code=404, detail="No metadata found")
        meta = PaperMetadata.model_validate(result.results[0].model_dump(exclude={"bibtex"}))
        if body.item_type is not None:
            meta = meta.model_copy(update={"item_type": ItemType(body.item_type)})
        if not meta.abstract and body.abstract and body.abstract.strip():
            meta = meta.model_copy(update={"abstract": body.abstract})
    else:
        assert body.title is not None
        meta = PaperMetadata(
            identifier=generate_internal_identifier(),
            identifier_type=IdentifierType.internal,
            title=body.title,
            authors=body.authors,
            year=body.year,
            venue=body.venue,
            abstract=body.abstract,
            item_type=ItemType(body.item_type) if body.item_type is not None else ItemType.paper,
            source="manual",
        )
    paper = await ingest.create_metadata_only(db, workspace=ws, user_id=principal.user.id, meta=meta, tags=body.tags)
    return await _detail(db, paper)


# ------------------------------------------------------------------ PDF intake
_PDF_CONTENT_TYPES = {"application/pdf", "application/x-pdf", "application/octet-stream", ""}
_UPLOAD_OPENAPI = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {
                        "file": {"type": "string", "format": "binary", "description": "The PDF (.pdf, %PDF- magic checked)"},
                        "workspace_id": {"type": "string", "format": "uuid"},
                        "paper_id": {"type": "string", "format": "uuid", "description": "Attach to an existing wishlist paper"},
                        "identifier": {"type": "string", "maxLength": 500, "description": "DOI or arXiv id hint"},
                        "status": {"type": "string", "enum": [s.value for s in PaperStatus]},
                    },
                }
            }
        },
    }
}


def _form_uuid(form: Any, name: str) -> uuid.UUID | None:
    raw = form.get(name)
    if raw is None or raw == "":
        return None
    try:
        return uuid.UUID(str(raw))
    except ValueError:
        raise HTTPException(status_code=422, detail=f"Invalid {name}") from None


@router.post("/upload", response_model=PaperDetail, status_code=201, openapi_extra=_UPLOAD_OPENAPI)
async def upload_paper(
    request: Request,
    workspace_id: uuid.UUID | None = Query(None, description="Target workspace (a form field of the same name also works)"),
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
    resolver=Depends(get_resolver),
) -> PaperDetail:
    """Upload a PDF (multipart/form-data). Auth and the rate limit run before the body is parsed."""
    await _rate_limit(principal, "papers_upload", 60)
    form = await request.form(max_files=1, max_fields=10)
    try:
        file = form.get("file")
        if not isinstance(file, StarletteUploadFile):
            raise HTTPException(status_code=422, detail="Missing file")
        ws = await _workspace(db, principal, _form_uuid(form, "workspace_id") or workspace_id, WorkspaceRole.editor)
        paper_id = _form_uuid(form, "paper_id")
        identifier = form.get("identifier")
        identifier = identifier.strip() if isinstance(identifier, str) else ""
        if len(identifier) > 500:
            raise HTTPException(status_code=422, detail="identifier too long")
        if "\x00" in identifier:  # a DOI keeps it (``10.1/a\x00b``) and PostgreSQL text cannot hold it (was a 500)
            raise HTTPException(status_code=422, detail="identifier must not contain NUL characters")
        status_raw = form.get("status")
        try:
            status = PaperStatus(status_raw) if isinstance(status_raw, str) and status_raw else None
        except ValueError:
            raise HTTPException(status_code=422, detail="Invalid status") from None
        name = file.filename or ""
        ctype = (file.content_type or "").split(";", 1)[0].strip().lower()
        if not name.lower().endswith(".pdf") or ctype not in _PDF_CONTENT_TYPES:
            raise HTTPException(status_code=415, detail="Only PDF files are accepted")
        settings = get_settings()
        try:
            staged = await receive_stream(_upload_chunks(file), settings.library_root, settings.max_upload_bytes)
        except TooLarge:
            raise HTTPException(
                status_code=413,
                detail=f"File too large ({format_size_limit(settings.max_upload_bytes)} at most)",
            ) from None
        except OSError as exc:
            if is_disk_full(exc):  # the partial .part file is already removed by receive_stream
                raise HTTPException(status_code=507, detail=DISK_FULL_DETAIL) from None
            raise
        paper = await ingest.ingest_pdf(
            db,
            staged=staged,
            workspace=ws,
            user_id=principal.user.id,
            resolver=resolver,
            original_filename=ingest.safe_original_name(name),
            identifier_hint=identifier or None,
            paper_id=paper_id,
            status=status,
        )
    finally:
        await form.close()
    return await _detail(db, paper)


@router.post("/import-url", response_model=PaperDetail, status_code=201)
async def import_url(
    body: ImportUrlIn,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
    resolver=Depends(get_resolver),
) -> PaperDetail:
    """Download a PDF and register it. ``url`` may be a PDF URL, a landing page (its
    ``citation_pdf_url`` is followed), ``arxiv.org/abs/...``, a DOI, an arXiv id or a PII.
    Identifiers found in the input drive metadata resolution and attach to a matching wishlist entry."""
    settings = get_settings()
    if not settings.url_import_enabled:
        raise not_found()
    await _rate_limit(principal, "papers_import_url", 10)
    ws = await _workspace(db, principal, body.workspace_id, WorkspaceRole.editor)
    try:
        source = remote_pdf.resolve_source(body.url)
        staged, filename = await asyncio.wait_for(
            remote_pdf.fetch_pdf(
                _http_client_factory, source.url, root=settings.library_root, max_bytes=settings.max_upload_bytes
            ),
            IMPORT_TOTAL_TIMEOUT,
        )
    except remote_pdf.RemoteFetchError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None
    except BlockedDestination:
        raise HTTPException(status_code=400, detail="URL not allowed") from None
    except TooLarge:
        raise HTTPException(
            status_code=413,
            detail=f"File too large ({format_size_limit(settings.max_upload_bytes)} at most)",
        ) from None
    except (httpx.HTTPError, TimeoutError):
        raise HTTPException(status_code=502, detail="Failed to fetch URL") from None
    except OSError as exc:
        if is_disk_full(exc):
            raise HTTPException(status_code=507, detail=DISK_FULL_DETAIL) from None
        raise
    paper = await ingest.ingest_pdf(
        db,
        staged=staged,
        workspace=ws,
        user_id=principal.user.id,
        resolver=resolver,
        original_filename=ingest.safe_original_name(filename),
        identifier_hint=source.identifier_hint,
        identifier_hint_strict=False,
        paper_id=body.paper_id,
    )
    return await _detail(db, paper)


# ------------------------------------------------------------------ trash
# Declared before ``/{paper_id}`` so that "trash" is not parsed as a paper id.
@router.get("/trash", response_model=list[TrashedPaper])
async def list_trash(
    response: Response,
    workspace_id: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> list[TrashedPaper]:
    """Papers in the trash of one workspace (personal if omitted), most recently deleted first."""
    ws = await _workspace(db, principal, workspace_id, WorkspaceRole.viewer)
    where = and_(Paper.workspace_id == ws.id, Paper.deleted_at.is_not(None))
    total = (await db.execute(select(func.count()).select_from(Paper).where(where))).scalar_one()
    rows = (
        await db.execute(
            select(
                Paper.id, Paper.identifier, Paper.citekey, Paper.title, Paper.authors, Paper.year, Paper.venue,
                Paper.status, Paper.has_pdf, Paper.relative_file_path, Paper.item_type, Paper.deleted_at,
                User.display_name,
            )
            .outerjoin(User, User.id == Paper.deleted_by)
            .where(where)
            .order_by(Paper.deleted_at.desc(), Paper.id)
            .limit(limit)
            .offset(offset)
        )
    ).all()
    tags = await _tags_by_paper(db, [r.id for r in rows])
    response.headers["X-Total-Count"] = str(total)
    return [
        TrashedPaper(
            id=r.id, identifier=r.identifier, citekey=r.citekey, title=r.title, authors=_authors(r.authors),
            year=r.year, venue=r.venue, tags=tags[r.id], status=r.status, has_pdf=r.has_pdf,
            relative_file_path=r.relative_file_path, item_type=r.item_type, deleted_at=r.deleted_at,
            deleted_by_name=r.display_name,
        )
        for r in rows
    ]


@router.delete("/trash", response_model=TrashEmptied)
async def empty_trash(
    workspace_id: uuid.UUID | None = None,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> TrashEmptied:
    """Delete every paper in the workspace's trash for good (irreversible), in one transaction."""
    ws = await _workspace(db, principal, workspace_id, WorkspaceRole.editor)
    papers = list(
        (
            await db.execute(
                select(Paper)
                .where(Paper.workspace_id == ws.id, Paper.deleted_at.is_not(None))
                .order_by(Paper.id)
                .with_for_update()
            )
        ).scalars()
    )
    ids = [p.id for p in papers]
    await _purge(db, papers)
    trash_logger.info("trash of workspace %s emptied by %s (%d papers)", ws.id, principal.user.id, len(papers))
    await webhooks.emit(ws.id, "paper.deleted", ids)
    return TrashEmptied(deleted=len(papers))


# ------------------------------------------------------------------ single paper
@router.get("/{paper_id}", response_model=PaperDetail)
async def get_paper(
    paper_id: uuid.UUID,
    principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> PaperDetail:
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.viewer)
    return await _detail(db, paper)


MAX_CHUNK_PAGES_PER_REQUEST = 10
MAX_NOTES_CHARS = 500_000


@router.get("/{paper_id}/chunks", response_model=ChunksOut)
async def get_paper_chunks(
    paper_id: uuid.UUID,
    page_from: int = Query(1, ge=1),
    page_to: int | None = Query(None, ge=1),
    principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> ChunksOut:
    """Extracted text and coordinates for ``page_from``..``page_to`` (at most 10 pages, default one page)."""
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.viewer)
    last = page_from if page_to is None else page_to
    if last < page_from or last - page_from + 1 > MAX_CHUNK_PAGES_PER_REQUEST:
        raise HTTPException(
            status_code=422, detail=f"page range must be 1..{MAX_CHUNK_PAGES_PER_REQUEST} pages and page_to >= page_from"
        )
    rows = (
        await db.execute(
            select(PaperChunk)
            .where(PaperChunk.paper_id == paper.id, PaperChunk.page_number.between(page_from, last))
            .order_by(PaperChunk.page_number, PaperChunk.chunk_index)
        )
    ).scalars()
    return ChunksOut(
        paper_id=paper.id, index_status=paper.index_status, page_count=paper.page_count,
        file_sha256=paper.file_sha256 if paper.has_pdf else None, page_from=page_from,
        page_to=last, chunks=[ChunkOut.model_validate(c, from_attributes=True) for c in rows],
    )


@router.post("/{paper_id}/notes/append", response_model=NoteAppendOut)
async def append_note(
    paper_id: uuid.UUID,
    body: NoteAppendIn,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> NoteAppendOut:
    """Append to ``notes_md`` in SQL so a note being edited in the UI is never overwritten."""
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.editor)
    added = len(body.text)
    new_notes = case((Paper.notes_md == "", body.text), else_=Paper.notes_md + "\n\n" + body.text)
    length = (
        await db.execute(
            update(Paper)
            .where(Paper.id == paper.id, func.length(Paper.notes_md) + added + 2 <= MAX_NOTES_CHARS)
            .values(notes_md=new_notes)
            .returning(func.length(Paper.notes_md))
        )
    ).scalar_one_or_none()
    if length is None:
        await db.rollback()
        raise HTTPException(status_code=422, detail="Notes would exceed the size limit")
    await db.commit()
    return NoteAppendOut(paper_id=paper.id, notes_length=length)


_BIB_FIELDS = {"title", "authors", "year", "venue", "publisher", "citekey", "item_type"}


@router.patch("/{paper_id}", response_model=PaperDetail)
async def patch_paper(
    paper_id: uuid.UUID,
    body: PaperPatch,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> PaperDetail:
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.editor)
    fields = body.model_fields_set

    if "collection_ids" in fields and body.collection_ids is not None:
        wanted = set(body.collection_ids)
        if wanted:
            found = set(
                (
                    await db.execute(
                        select(Collection.id).where(Collection.id.in_(wanted), Collection.workspace_id == paper.workspace_id)
                    )
                ).scalars()
            )
            if found != wanted:
                raise HTTPException(status_code=422, detail="Unknown collection")
    if "citekey" in fields and body.citekey != paper.citekey:
        clash = (
            await db.execute(
                select(Paper.id).where(
                    Paper.workspace_id == paper.workspace_id, Paper.citekey == body.citekey, Paper.id != paper.id
                )
            )
        ).first()
        if clash is not None:
            raise HTTPException(status_code=409, detail="Citekey already in use")

    if "item_type" in fields and paper.item_type == ItemType.book:
        raise HTTPException(status_code=422, detail="Cannot change item_type of a book")

    try:
        for name in ("title", "authors", "year", "venue", "publisher", "abstract", "status", "citekey", "notes_md"):
            if name in fields:
                value = getattr(body, name)
                if name == "authors":
                    value = [a.model_dump() for a in value]
                setattr(paper, name, value)
        if "item_type" in fields and body.item_type is not None:
            paper.item_type = ItemType(body.item_type)
        if fields & _BIB_FIELDS:
            ingest.regenerate_bibtex(
                paper, item_type=ItemType(body.item_type) if "item_type" in fields and body.item_type is not None else None
            )
        if "tags" in fields and body.tags is not None:
            await ingest.set_paper_tags(db, paper, body.tags)
        if "collection_ids" in fields and body.collection_ids is not None:
            await db.execute(paper_collections.delete().where(paper_collections.c.paper_id == paper.id))
            if body.collection_ids:
                await db.execute(
                    paper_collections.insert(),
                    [{"paper_id": paper.id, "collection_id": c} for c in set(body.collection_ids)],
                )
        await db.commit()
    except IngestError:
        await db.rollback()
        raise
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Conflict") from None
    return await _detail(db, paper)


@router.delete("/{paper_id}", status_code=204)
async def delete_paper(
    paper_id: uuid.UUID,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Move the paper to the trash. Nothing is removed (annotations, PDF, chunks and links all stay) until it is
    deleted permanently from the trash; ``POST /papers/{id}/restore`` brings it back."""
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.editor)
    paper.deleted_at = func.now()
    paper.deleted_by = principal.user.id
    await db.commit()
    trash_logger.info("paper %s moved to the trash by %s", paper.id, principal.user.id)
    await webhooks.emit(paper.workspace_id, "paper.trashed", [paper.id])
    return Response(status_code=204)


@router.post("/{paper_id}/restore", response_model=PaperDetail)
async def restore_paper(
    paper_id: uuid.UUID,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> PaperDetail:
    """Take a paper out of the trash (404 if it is not in the trash). Its identifier and citekey stayed reserved
    while it was there, so restoring never conflicts."""
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.editor, trashed=True)
    paper.deleted_at = None
    paper.deleted_by = None
    await db.commit()
    trash_logger.info("paper %s restored by %s", paper.id, principal.user.id)
    await webhooks.emit(paper.workspace_id, "paper.restored", [paper.id])
    return await _detail(db, paper)


async def _purge(db: AsyncSession, papers: list[Paper]) -> None:
    """Delete rows for good (annotations, tag/collection links and chunks go via ON DELETE CASCADE), commit, then
    remove each PDF no other paper (trashed ones included) still refers to."""
    paper_ids = [p.id for p in papers]
    paths = {p.relative_file_path for p in papers if p.relative_file_path}
    for p in papers:
        await db.delete(p)
    await db.flush()
    still_used: set[str] = set()
    if paths:
        still_used = set(
            (await db.execute(select(Paper.relative_file_path).where(Paper.relative_file_path.in_(paths)))).scalars()
        )
    await db.commit()
    root = get_settings().library_root
    for rel in sorted(paths - still_used):
        try:
            resolve_in_library(rel, root).unlink(missing_ok=True)
        except (PathTraversalError, OSError):
            pass  # the DB rows are already gone; a stray file is harmless
    from app.services import epubs as epubs_svc
    from app.services import snapshots as snapshots_svc

    for pid in paper_ids:
        snapshots_svc.purge_for_paper(pid, root)
        epubs_svc.purge_for_paper(pid, root)


@router.delete("/{paper_id}/permanent", status_code=204)
async def delete_paper_permanently(
    paper_id: uuid.UUID,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Delete a paper in the trash for good (irreversible). Papers not in the trash are 404: trash them first."""
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.editor, trashed=True)
    pid, wid = paper.id, paper.workspace_id
    await _purge(db, [paper])
    trash_logger.info("paper %s deleted permanently by %s", pid, principal.user.id)
    await webhooks.emit(wid, "paper.deleted", [pid])
    return Response(status_code=204)


# A paper's PDF never changes once attached (a second upload is a 409), so the browser may keep it.
# "no-cache" still sends every open to the API (access is re-checked), which answers 304 from the ETag.
FILE_CACHE_CONTROL = "private, no-cache"


def _etag_matches(header: str | None, etag: str) -> bool:
    if not header:
        return False
    return header.strip() == "*" or etag in {t.strip().removeprefix("W/") for t in header.split(",")}


class OpenedFileResponse(FileResponse):
    """A ``FileResponse`` that streams a file already opened by the handler.

    Plain ``FileResponse`` stats and opens the path only when it is sent, after the handler has returned,
    so a concurrent delete in between turns into a 500 (``RuntimeError``) or a cut-off 200. Opening first
    lets the handler answer a clean 404, and once open the descriptor keeps the whole file readable even if
    it is unlinked. Streaming, ranges and HEAD are Starlette's; only the path-based steps are replaced.
    """

    def __init__(self, file: BinaryIO, stat_result: os.stat_result, path: Path, **kwargs: Any) -> None:
        self._file = file
        super().__init__(path, stat_result=stat_result, **kwargs)

    @classmethod
    def open(cls, path: Path, **kwargs: Any) -> OpenedFileResponse:
        """Open ``path`` now; raise ``FileNotFoundError`` if it is gone or not a regular file."""
        try:
            file = open(path, "rb")  # noqa: SIM115 - closed by __call__
        except (IsADirectoryError, NotADirectoryError):
            raise FileNotFoundError(path) from None
        try:
            st = os.fstat(file.fileno())
            if not stat.S_ISREG(st.st_mode):
                raise FileNotFoundError(path)
            return cls(file, st, path, **kwargs)
        except BaseException:
            file.close()
            raise

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        # "http.response.pathsend" would make the server reopen the path; serve from the descriptor instead.
        extensions = {k: v for k, v in scope.get("extensions", {}).items() if k != "http.response.pathsend"}
        try:
            await super().__call__({**scope, "extensions": extensions}, receive, send)
        finally:
            self._file.close()

    @asynccontextmanager
    async def _open_file(self) -> AsyncIterator[anyio.AsyncFile[bytes]]:
        yield anyio.AsyncFile(self._file)  # closed by __call__ (Starlette opens at most once per response)


@router.get("/{paper_id}/file", response_model=None)
async def get_paper_file(
    paper_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> FileResponse | Response:
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.viewer)
    if not paper.has_pdf or not paper.relative_file_path:
        raise not_found()
    try:
        path = resolve_in_library(paper.relative_file_path, get_settings().library_root)
    except PathTraversalError:
        raise not_found() from None
    if not path.is_file():
        raise not_found()
    headers = {"Cache-Control": FILE_CACHE_CONTROL}
    if paper.file_sha256:
        headers["ETag"] = f'"{paper.file_sha256}"'
        if _etag_matches(request.headers.get("if-none-match"), headers["ETag"]):
            return Response(status_code=304, headers=headers)
    filename = re.sub(r"[^A-Za-z0-9._-]", "_", PurePosixPath(paper.relative_file_path).name) or "paper.pdf"
    try:
        # Opened here so a file removed after the check above is a 404, not a 500 or a cut-off 200.
        return OpenedFileResponse.open(
            path,
            media_type="application/pdf",
            filename=filename,
            content_disposition_type="inline",
            headers=headers,
        )
    except FileNotFoundError:
        raise not_found() from None
