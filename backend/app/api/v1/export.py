from __future__ import annotations

import asyncio
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from app.api.deps import Principal, require_scopes
from app.api.v1.papers import paper_filter
from app.core.config import get_settings
from app.core.ratelimit import enforce_rate_limit
from app.core.redis import get_redis
from app.core.security import SCOPE_READ_PAPERS
from app.db.session import get_db
from app.models.collection import Collection, paper_collections
from app.models.paper import Paper, PaperStatus
from app.models.tag import Tag, paper_tags
from app.services import export as export_svc, export_archive as export_archive_svc

router = APIRouter(prefix="/export", tags=["export"])

EXPORT_RATE_LIMIT = 10  # per minute per user
ARCHIVE_RATE_LIMIT = 5  # per minute per user
MAX_EXPORT_PAPERS = 20000


async def _load_relations(
    db: AsyncSession, papers: list[Paper]
) -> tuple[dict[uuid.UUID, list[str]], dict[uuid.UUID, list[list[str]]]]:
    """Batch-load tags and root-to-leaf collection paths for ``papers`` (no N+1)."""
    if not papers:
        return {}, {}
    paper_ids = [p.id for p in papers]
    workspace_ids = sorted({p.workspace_id for p in papers})

    tags_by_paper: dict[uuid.UUID, list[str]] = {}
    tag_rows = (
        await db.execute(
            select(paper_tags.c.paper_id, Tag.name)
            .join(Tag, Tag.id == paper_tags.c.tag_id)
            .where(paper_tags.c.paper_id.in_(paper_ids))
            .order_by(Tag.name)
        )
    ).all()
    for pid, name in tag_rows:
        tags_by_paper.setdefault(pid, []).append(name)

    col_rows = (
        await db.execute(
            select(Collection.id, Collection.parent_id, Collection.name).where(
                Collection.workspace_id.in_(workspace_ids)
            )
        )
    ).all()
    col_map: dict[uuid.UUID, tuple[uuid.UUID | None, str]] = {cid: (parent_id, name) for cid, parent_id, name in col_rows}

    def _path(cid: uuid.UUID) -> list[str]:
        parts: list[str] = []
        seen: set[uuid.UUID] = set()
        cur: uuid.UUID | None = cid
        while cur is not None and cur not in seen and cur in col_map:
            seen.add(cur)
            parent_id, name = col_map[cur]
            parts.append(name)
            cur = parent_id
        parts.reverse()
        return parts

    link_rows = (
        await db.execute(
            select(paper_collections.c.paper_id, paper_collections.c.collection_id).where(
                paper_collections.c.paper_id.in_(paper_ids)
            )
        )
    ).all()
    cols_by_paper: dict[uuid.UUID, list[list[str]]] = {}
    for pid, cid in link_rows:
        path = _path(cid)
        if path:
            cols_by_paper.setdefault(pid, []).append(path)
    for paths in cols_by_paper.values():
        paths.sort()
    return tags_by_paper, cols_by_paper


@router.get("")
async def export_papers(
    format: Literal["bibtex", "ris", "csljson", "zotero_rdf"] = "bibtex",
    q: str | None = Query(None, max_length=200),
    tag: str | None = Query(None, max_length=100),
    collection_id: uuid.UUID | None = None,
    year: int | None = Query(None, ge=1, le=9999),
    status: PaperStatus | None = None,
    workspace_id: uuid.UUID | None = None,
    principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Download the papers matching the same filters as ``/papers/light`` as BibTeX, RIS, CSL JSON or Zotero RDF."""
    await enforce_rate_limit(get_redis(), "export", (str(principal.user.id),), EXPORT_RATE_LIMIT)
    where = await paper_filter(
        db, principal, q=q, tag=tag, collection_id=collection_id, year=year, status=status, workspace_id=workspace_id
    )
    papers = list(
        (await db.execute(select(Paper).where(where).order_by(Paper.created_at, Paper.id).limit(MAX_EXPORT_PAPERS)))
        .scalars()
        .all()
    )
    if format == "zotero_rdf":
        tags_by_paper, cols_by_paper = await _load_relations(db, papers)
        records = [
            export_svc.record_from_paper(p, tags=tags_by_paper.get(p.id), collection_paths=cols_by_paper.get(p.id))
            for p in papers
        ]
    else:
        records = [export_svc.record_from_paper(p) for p in papers]
    body = export_svc.render(format, records)
    media_type, ext = export_svc.FORMATS[format]
    return Response(
        content=body.encode("utf-8"),
        media_type=f"{media_type}; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="biblioflow-export.{ext}"',
            "X-Total-Count": str(len(papers)),
            "Cache-Control": "no-store",
        },
    )


@router.get("/archive", response_model=None)
async def export_archive(
    q: str | None = Query(None, max_length=200),
    tag: str | None = Query(None, max_length=100),
    collection_id: uuid.UUID | None = None,
    year: int | None = Query(None, ge=1, le=9999),
    status: PaperStatus | None = None,
    workspace_id: uuid.UUID | None = None,
    principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> FileResponse:
    """Download a portable ZIP archive containing Zotero RDF, manifest.json, and actual PDF/EPUB/Web snapshot files."""
    await enforce_rate_limit(get_redis(), "export_archive", (str(principal.user.id),), ARCHIVE_RATE_LIMIT)
    where = await paper_filter(
        db, principal, q=q, tag=tag, collection_id=collection_id, year=year, status=status, workspace_id=workspace_id
    )
    papers = list(
        (await db.execute(select(Paper).where(where).order_by(Paper.created_at, Paper.id).limit(MAX_EXPORT_PAPERS)))
        .scalars()
        .all()
    )
    tags_by_paper, cols_by_paper = await _load_relations(db, papers)
    items = [
        export_archive_svc.ArchivePaper(
            paper_id=p.id,
            record=export_svc.record_from_paper(
                p, tags=tags_by_paper.get(p.id), collection_paths=cols_by_paper.get(p.id)
            ),
        )
        for p in papers
    ]
    library_root = get_settings().library_root
    try:
        result = await asyncio.to_thread(
            export_archive_svc.build_export_archive,
            items,
            library_root=library_root,
            max_archive_bytes=export_archive_svc.MAX_ARCHIVE_BYTES,
        )
    except export_archive_svc.ArchiveTooLarge:
        raise HTTPException(
            status_code=413,
            detail="Export archive exceeds the size limit; narrow your filter or use scripts/backup.sh",
        ) from None

    return FileResponse(
        result.path,
        media_type=export_archive_svc.ARCHIVE_MEDIA_TYPE,
        filename="biblioflow-export.zip",
        content_disposition_type="attachment",
        headers={
            "Content-Security-Policy": export_archive_svc.ARCHIVE_DOWNLOAD_CSP,
            "Cache-Control": "no-store",
            "X-Total-Count": str(result.paper_count),
            "X-Files-Count": str(result.files_count),
        },
        background=BackgroundTask(export_archive_svc.cleanup_archive_file, result.path),
    )
