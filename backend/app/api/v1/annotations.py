from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Principal, get_paper_for_user, require_scopes
from app.core.errors import not_found
from app.core.security import SCOPE_READ_PAPERS, SCOPE_WRITE_PAPERS
from app.db.session import get_db
from app.models.annotation import Annotation, AnnotationKind
from app.models.paper import Paper
from app.models.user import User
from app.models.workspace import WorkspaceMember, WorkspaceRole
from app.schemas.annotation import (
    AnnotationCreate,
    AnnotationExportIn,
    AnnotationExportOut,
    AnnotationExportResult,
    AnnotationOut,
    AnnotationPatch,
)
from app.services.annotation_export import ExportItem, Lang, format_annotations

router = APIRouter(tags=["annotations"])

DEFAULT_COLOR = "#ffe066"
MAX_NOTES_CHARS = 500_000  # same cap as PATCH /papers/{id} and notes/append


def _out(a: Annotation, display_name: str) -> AnnotationOut:
    return AnnotationOut(
        id=a.id, paper_id=a.paper_id, user_id=a.user_id, user_display_name=display_name, kind=a.kind,
        page_number=a.page_number, position=a.position, content_text=a.content_text, comment=a.comment,
        color=a.color, created_at=a.created_at, updated_at=a.updated_at,
    )


async def _owned_annotation(db: AsyncSession, annotation_id: uuid.UUID, principal: Principal) -> tuple[Annotation, str]:
    """Annotation + author name; 404 if the paper is invisible, 403 if not allowed to modify it."""
    row = (
        await db.execute(
            select(Annotation, User.display_name, WorkspaceMember.role)
            .join(Paper, Paper.id == Annotation.paper_id)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Paper.workspace_id)
            .join(User, User.id == Annotation.user_id)
            .where(
                Annotation.id == annotation_id,
                WorkspaceMember.user_id == principal.user.id,
                Paper.deleted_at.is_(None),
            )
            # Lock the row: a PATCH racing a DELETE otherwise updated a deleted row (StaleDataError, 500);
            # now the later request waits and sees 404. Only the annotation row is locked.
            .with_for_update(of=Annotation)
        )
    ).first()
    if row is None:
        raise not_found()
    ann, name, role = row
    # Editing needs editor+ (an author later demoted to viewer loses it), and only the author or the owner.
    if not role.at_least(WorkspaceRole.editor) or (ann.user_id != principal.user.id and role != WorkspaceRole.owner):
        raise HTTPException(status_code=403, detail="Not allowed to modify this annotation")
    return ann, name


@router.get("/papers/{paper_id}/annotations", response_model=list[AnnotationOut])
async def list_annotations(
    paper_id: uuid.UUID,
    principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> list[AnnotationOut]:
    await get_paper_for_user(db, paper_id, principal, WorkspaceRole.viewer)
    rows = (
        await db.execute(
            select(Annotation, User.display_name)
            .join(User, User.id == Annotation.user_id)
            .where(Annotation.paper_id == paper_id)
            .order_by(Annotation.page_number, Annotation.created_at)
        )
    ).all()
    return [_out(a, n) for a, n in rows]


async def _export_markdown(
    db: AsyncSession, paper_id: uuid.UUID, principal: Principal, author: str, lang: Lang
) -> tuple[str, int]:
    query = (
        select(Annotation, User.display_name)
        .join(User, User.id == Annotation.user_id)
        .where(Annotation.paper_id == paper_id)
    )
    if author == "me":
        query = query.where(Annotation.user_id == principal.user.id)
    items = [
        ExportItem(
            kind=a.kind.value, page_number=a.page_number, position=a.position, content_text=a.content_text,
            comment=a.comment, author=name, created_at=a.created_at,
        )
        for a, name in (await db.execute(query)).all()
    ]
    return format_annotations(items, lang)


@router.get("/papers/{paper_id}/annotations/export", response_model=AnnotationExportOut)
async def preview_annotation_export(
    paper_id: uuid.UUID,
    author: Literal["all", "me"] = Query("all"),
    lang: Literal["en", "ja"] = Query("en"),
    principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> AnnotationExportOut:
    """The Markdown that ``export-to-notes`` would append (annotations in page order); nothing is written."""
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.viewer)
    markdown, count = await _export_markdown(db, paper.id, principal, author, lang)
    return AnnotationExportOut(
        markdown=markdown, count=count, length=len(markdown),
        already_in_notes=bool(markdown) and markdown in (paper.notes_md or ""),
    )


@router.post("/papers/{paper_id}/annotations/export-to-notes", response_model=AnnotationExportResult)
async def export_annotations_to_notes(
    paper_id: uuid.UUID,
    body: AnnotationExportIn,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> AnnotationExportResult:
    """Append the annotations as Markdown to ``notes_md`` in one SQL statement; existing notes are never replaced.

    Does nothing (``appended: false``) when there are no annotations or the same Markdown is already in the notes.
    """
    paper = await get_paper_for_user(db, paper_id, principal, WorkspaceRole.editor)
    markdown, count = await _export_markdown(db, paper.id, principal, body.author, body.lang)
    if not markdown:
        return AnnotationExportResult(appended=False, count=0, notes_length=len(paper.notes_md or ""))
    new_notes = case((Paper.notes_md == "", markdown), else_=Paper.notes_md + "\n\n" + markdown)
    length = (
        await db.execute(
            update(Paper)
            .where(
                Paper.id == paper.id,
                Paper.deleted_at.is_(None),
                func.strpos(Paper.notes_md, markdown) == 0,
                func.length(Paper.notes_md) + len(markdown) + 2 <= MAX_NOTES_CHARS,
            )
            .values(notes_md=new_notes)
            .returning(func.length(Paper.notes_md))
        )
    ).scalar_one_or_none()
    if length is None:
        current, deleted_at = (
            await db.execute(select(Paper.notes_md, Paper.deleted_at).where(Paper.id == paper.id))
        ).one()
        await db.rollback()
        if deleted_at is not None:  # moved to the trash meanwhile
            raise not_found()
        if markdown in current:
            return AnnotationExportResult(appended=False, count=count, notes_length=len(current))
        raise HTTPException(status_code=422, detail="Notes would exceed the size limit")
    await db.commit()
    return AnnotationExportResult(appended=True, count=count, notes_length=length)


@router.post("/papers/{paper_id}/annotations", response_model=AnnotationOut, status_code=201)
async def create_annotation(
    paper_id: uuid.UUID,
    body: AnnotationCreate,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> AnnotationOut:
    await get_paper_for_user(db, paper_id, principal, WorkspaceRole.editor)
    ann = Annotation(
        paper_id=paper_id, user_id=principal.user.id, kind=body.kind, page_number=body.page_number,
        position=body.position, content_text=body.content_text, comment=body.comment,
        color=body.color or DEFAULT_COLOR,
    )
    db.add(ann)
    await db.commit()
    await db.refresh(ann)
    return _out(ann, principal.user.display_name)


@router.patch("/annotations/{annotation_id}", response_model=AnnotationOut)
async def patch_annotation(
    annotation_id: uuid.UUID,
    body: AnnotationPatch,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> AnnotationOut:
    ann, name = await _owned_annotation(db, annotation_id, principal)
    if "position" in body.model_fields_set and body.position is not None and "ink" in body.position:
        if ann.kind != AnnotationKind.area:
            raise HTTPException(status_code=422, detail="ink position is only allowed for area annotations")
        if body.position["boundingRect"]["pageNumber"] != ann.page_number:
            raise HTTPException(status_code=422, detail="boundingRect.pageNumber must match page_number")
    for field in body.model_fields_set:
        value = getattr(body, field)
        if field in ("color", "position") and value is None:
            continue  # non-nullable columns
        setattr(ann, field, value)
    # Refresh (server-side updated_at) while the row is still locked: refreshing after commit failed with 500
    # when a DELETE waiting on the lock removed the row in between.
    await db.flush()
    await db.refresh(ann)
    await db.commit()
    return _out(ann, name)


@router.delete("/annotations/{annotation_id}", status_code=204)
async def delete_annotation(
    annotation_id: uuid.UUID,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    ann, _ = await _owned_annotation(db, annotation_id, principal)
    await db.delete(ann)
    await db.commit()
    return Response(status_code=204)
