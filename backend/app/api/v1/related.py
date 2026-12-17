"""Manual "related" links between papers of the same workspace (specs/related-papers.md)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Principal, get_paper_for_user, require_scopes
from app.api.v1.papers import _authors, _tags_by_paper
from app.core.errors import not_found
from app.core.security import SCOPE_READ_PAPERS, SCOPE_WRITE_PAPERS
from app.db.session import get_db
from app.models.paper import Paper
from app.models.paper_relation import PaperRelation
from app.models.workspace import WorkspaceRole
from app.schemas.paper import RelatedPaper

router = APIRouter(prefix="/papers/{paper_id}/related", tags=["related"])

MAX_PER_PAPER = 200


def _pair(a: uuid.UUID, b: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """The stored order of a link (paper_a_id < paper_b_id). Python orders UUIDs by their 128-bit value, which is
    the same as PostgreSQL's byte-wise uuid comparison."""
    return (a, b) if a < b else (b, a)


def _touches(paper_id: uuid.UUID):  # noqa: ANN202
    return or_(PaperRelation.paper_a_id == paper_id, PaperRelation.paper_b_id == paper_id)


async def _related(db: AsyncSession, paper: Paper, other_id: uuid.UUID | None = None) -> list[RelatedPaper]:
    """Papers linked to ``paper`` (either direction), skipping papers in the trash."""
    other_side = and_(
        _touches(paper.id),
        or_(PaperRelation.paper_a_id == Paper.id, PaperRelation.paper_b_id == Paper.id),
        Paper.id != paper.id,
    )
    stmt = (
        select(
            Paper.id, Paper.identifier, Paper.citekey, Paper.title, Paper.authors, Paper.year, Paper.venue,
            Paper.status, Paper.has_pdf, Paper.relative_file_path, Paper.item_type,
            Paper.retraction_status, Paper.retraction_dismissed_at, PaperRelation.created_at,
        )
        .join(PaperRelation, other_side)
        .where(Paper.workspace_id == paper.workspace_id, Paper.deleted_at.is_(None))
        .order_by(func.lower(Paper.title), Paper.id)
    )
    if other_id is not None:
        stmt = stmt.where(Paper.id == other_id)
    rows = (await db.execute(stmt)).all()
    tags = await _tags_by_paper(db, [r.id for r in rows])
    return [
        RelatedPaper(
            id=r.id, identifier=r.identifier, citekey=r.citekey, title=r.title, authors=_authors(r.authors),
            year=r.year, venue=r.venue, tags=tags[r.id], status=r.status, has_pdf=r.has_pdf,
            relative_file_path=r.relative_file_path, item_type=r.item_type,
            retraction_status=r.retraction_status,  # type: ignore[arg-type]
            retraction_dismissed=r.retraction_dismissed_at is not None,
            related_at=r.created_at,
        )
        for r in rows
    ]


@router.get("", response_model=list[RelatedPaper])
async def list_related(
    paper_id: uuid.UUID,
    principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> list[RelatedPaper]:
    """Papers linked to this one, by title. Links have no direction: a link made from either paper shows on both.
    Papers in the trash are left out (their links come back when they are restored)."""
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.viewer)
    return await _related(db, paper)


async def _count(db: AsyncSession, paper_id: uuid.UUID) -> int:
    return (await db.execute(select(func.count()).select_from(PaperRelation).where(_touches(paper_id)))).scalar_one()


@router.put("/{other_id}", response_model=RelatedPaper)
async def link_related(
    paper_id: uuid.UUID,
    other_id: uuid.UUID,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> RelatedPaper:
    """Link two papers of the same workspace (idempotent). 404 if the other paper is not visible or is in the trash;
    422 for the paper itself or a paper of another workspace."""
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.editor)
    if other_id == paper.id:
        raise HTTPException(status_code=422, detail="A paper cannot be related to itself")
    other = await get_paper_for_user(db, other_id, principal, WorkspaceRole.viewer)
    if other.workspace_id != paper.workspace_id:
        raise HTTPException(status_code=422, detail="Papers must be in the same workspace")
    a, b = _pair(paper.id, other.id)
    exists_ = (
        await db.execute(
            select(PaperRelation.paper_a_id).where(PaperRelation.paper_a_id == a, PaperRelation.paper_b_id == b)
        )
    ).first()
    if exists_ is None:
        if await _count(db, paper.id) >= MAX_PER_PAPER or await _count(db, other.id) >= MAX_PER_PAPER:
            raise HTTPException(status_code=409, detail=f"At most {MAX_PER_PAPER} related papers per paper")
        try:
            await db.execute(
                pg_insert(PaperRelation)
                .values(paper_a_id=a, paper_b_id=b, created_by=principal.user.id)
                .on_conflict_do_nothing()
            )
            await db.commit()
        except IntegrityError:
            await db.rollback()
            raise not_found() from None
    rows = await _related(db, paper, other.id)
    if not rows:
        raise not_found()
    return rows[0]


@router.delete("/{other_id}", status_code=204)
async def unlink_related(
    paper_id: uuid.UUID,
    other_id: uuid.UUID,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Remove a link (from either side). 404 if there is no link or the other paper is not visible / in the trash."""
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.editor)
    other = await get_paper_for_user(db, other_id, principal, WorkspaceRole.viewer)
    a, b = _pair(paper.id, other.id)
    res = await db.execute(delete(PaperRelation).where(PaperRelation.paper_a_id == a, PaperRelation.paper_b_id == b))
    if res.rowcount == 0:
        raise not_found()
    await db.commit()
    return Response(status_code=204)
