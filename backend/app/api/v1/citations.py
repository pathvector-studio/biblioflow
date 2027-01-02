"""Read extracted citation edges (references and cited_by) for a paper."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Principal, get_paper_for_user, require_scopes
from app.api.v1.papers import _authors, _tags_by_paper
from app.core.security import SCOPE_READ_PAPERS
from app.db.session import get_db
from app.models.paper import Paper
from app.models.paper_citation import PaperCitation
from app.models.workspace import WorkspaceRole
from app.schemas.paper import RelatedPaper

router = APIRouter(prefix="/papers/{paper_id}/citations", tags=["citations"])


class PaperCitationsOut(BaseModel):
    references: list[RelatedPaper]
    cited_by: list[RelatedPaper]


async def _load_citation_papers(
    db: AsyncSession, paper: Paper, *, direction: str
) -> list[RelatedPaper]:
    if direction == "references":
        join_cond = PaperCitation.target_paper_id == Paper.id
        filter_cond = PaperCitation.source_paper_id == paper.id
    else:
        join_cond = PaperCitation.source_paper_id == Paper.id
        filter_cond = PaperCitation.target_paper_id == paper.id

    stmt = (
        select(
            Paper.id,
            Paper.identifier,
            Paper.citekey,
            Paper.title,
            Paper.authors,
            Paper.year,
            Paper.venue,
            Paper.status,
            Paper.has_pdf,
            Paper.relative_file_path,
            Paper.item_type,
            Paper.retraction_status,
            Paper.retraction_dismissed_at,
            PaperCitation.created_at,
        )
        .join(PaperCitation, join_cond)
        .where(
            filter_cond,
            Paper.workspace_id == paper.workspace_id,
            Paper.deleted_at.is_(None),
        )
        .order_by(func.lower(Paper.title), Paper.id)
        .distinct(func.lower(Paper.title), Paper.id)
    )
    rows = (await db.execute(stmt)).all()
    tags = await _tags_by_paper(db, [r.id for r in rows])
    return [
        RelatedPaper(
            id=r.id,
            identifier=r.identifier,
            citekey=r.citekey,
            title=r.title,
            authors=_authors(r.authors),
            year=r.year,
            venue=r.venue,
            tags=tags[r.id],
            status=r.status,
            has_pdf=r.has_pdf,
            relative_file_path=r.relative_file_path,
            item_type=r.item_type,
            retraction_status=r.retraction_status,  # type: ignore[arg-type]
            retraction_dismissed=r.retraction_dismissed_at is not None,
            related_at=r.created_at,
        )
        for r in rows
    ]


@router.get("", response_model=PaperCitationsOut)
async def list_citations(
    paper_id: uuid.UUID,
    principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> PaperCitationsOut:
    """Return resolved ``references`` and ``cited_by`` papers in the same workspace, excluding trashed papers."""
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.viewer)
    references = await _load_citation_papers(db, paper, direction="references")
    cited_by = await _load_citation_papers(db, paper, direction="cited_by")
    return PaperCitationsOut(references=references, cited_by=cited_by)
