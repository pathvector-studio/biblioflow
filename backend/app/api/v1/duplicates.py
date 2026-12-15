"""Duplicate candidates and the explicit merge (``specs/duplicate-merge.md``).

Included before the papers router so ``/papers/duplicates`` is not matched by ``/papers/{paper_id}``.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Principal, get_paper_for_user, require_scopes
from app.api.v1.papers import _authors, _detail, _rate_limit, _tags_by_paper, _workspace
from app.core.config import get_settings
from app.core.security import SCOPE_READ_PAPERS, SCOPE_WRITE_PAPERS
from app.db.session import get_db
from app.models.annotation import Annotation
from app.models.paper import Paper
from app.models.workspace import WorkspaceRole
from app.schemas.duplicates import DuplicateGroup, DuplicateGroups, DuplicatePaper, MergeIn, MergeOut
from app.services import duplicates, webhooks
from app.services.ingest import IngestError
from app.services.storage.paths import PathTraversalError, resolve_in_library

router = APIRouter(prefix="/papers", tags=["papers"])


@router.get("/duplicates", response_model=DuplicateGroups)
async def list_duplicates(
    workspace_id: uuid.UUID | None = None,
    principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> DuplicateGroups:
    """Candidate duplicates in one workspace (default: personal), grouped, with the reasons they matched.
    Nothing is merged automatically."""
    ws = await _workspace(db, principal, workspace_id, WorkspaceRole.viewer)
    groups, truncated = await duplicates.find_duplicate_groups(db, ws.id)
    ids = [pid for g, _ in groups for pid in g]
    papers: dict[uuid.UUID, Paper] = {}
    counts: dict[uuid.UUID, int] = {}
    if ids:
        papers = {p.id: p for p in (await db.execute(select(Paper).where(Paper.id.in_(ids)))).scalars()}
        counts = dict(
            (
                await db.execute(
                    select(Annotation.paper_id, func.count()).where(Annotation.paper_id.in_(ids)).group_by(Annotation.paper_id)
                )
            ).all()
        )
    tags = await _tags_by_paper(db, ids)

    def out(p: Paper) -> DuplicatePaper:
        return DuplicatePaper(
            id=p.id, identifier=p.identifier, citekey=p.citekey, title=p.title, authors=_authors(p.authors),
            year=p.year, venue=p.venue, doi=p.doi, arxiv_id=p.arxiv_id, status=p.status, has_pdf=p.has_pdf,
            file_sha256=p.file_sha256 if p.has_pdf else None, page_count=p.page_count, tags=tags[p.id],
            annotation_count=counts.get(p.id, 0), notes_length=len(p.notes_md or ""), created_at=p.created_at,
        )

    return DuplicateGroups(
        workspace_id=ws.id,
        groups=[DuplicateGroup(reasons=reasons, papers=[out(papers[i]) for i in g]) for g, reasons in groups],
        truncated=truncated,
    )


@router.post("/merge", response_model=MergeOut)
async def merge_papers(
    body: MergeIn,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> MergeOut:
    """Merge ``duplicate_id`` into ``primary_id`` and delete the duplicate (irreversible).

    PDF, chunks, annotations, tags, collections, notes, reading status, empty bibliographic fields and chat
    references move to the primary. Different PDFs on both papers are a 409 ``pdf_conflict`` unless
    ``discard_duplicate_pdf`` is true."""
    if body.primary_id == body.duplicate_id:
        raise HTTPException(status_code=422, detail="primary_id and duplicate_id must differ")
    primary = await get_paper_for_user(db, body.primary_id, principal, WorkspaceRole.editor)
    dup = await get_paper_for_user(db, body.duplicate_id, principal, WorkspaceRole.editor)
    if primary.workspace_id != dup.workspace_id:
        raise HTTPException(status_code=422, detail="Papers must be in the same workspace")
    await _rate_limit(principal, "papers_merge", 30)
    try:
        result = await duplicates.merge_papers(
            db,
            primary_id=primary.id,
            duplicate_id=dup.id,
            discard_duplicate_pdf=body.discard_duplicate_pdf,
            user_id=principal.user.id,
        )
        await db.commit()
    except IngestError as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Conflict") from None
    await webhooks.emit(primary.workspace_id, "paper.deleted", [body.duplicate_id])
    if result.pdf == "moved_from_duplicate":
        await webhooks.emit(primary.workspace_id, "paper.pdf_attached", [primary.id])
    if result.orphaned_file:
        try:
            resolve_in_library(result.orphaned_file, get_settings().library_root).unlink(missing_ok=True)
        except (PathTraversalError, OSError):
            pass  # the DB is consistent; a stray file is harmless
    return MergeOut(
        paper=await _detail(db, result.primary),
        merged_id=body.duplicate_id,
        pdf=result.pdf,
        annotations_moved=result.annotations_moved,
        annotations_discarded=result.annotations_discarded,
        conversations_moved=result.conversations_moved,
    )
