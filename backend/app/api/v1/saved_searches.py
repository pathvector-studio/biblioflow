from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Principal, get_workspace_for_user, require_scopes
from app.core.errors import not_found
from app.core.security import SCOPE_READ_PAPERS, SCOPE_WRITE_PAPERS
from app.db.session import get_db
from app.models.collection import Collection
from app.models.saved_search import SavedSearch
from app.models.workspace import WorkspaceRole
from app.schemas.saved_search import SavedSearchCreate, SavedSearchOut

router = APIRouter(prefix="/workspaces/{workspace_id}/saved-searches", tags=["saved-searches"])

MAX_PER_WORKSPACE = 100


def _out(s: SavedSearch) -> SavedSearchOut:
    return SavedSearchOut(
        id=s.id, workspace_id=s.workspace_id, name=s.name, q=s.q, tag=s.tag, collection_id=s.collection_id,
        year=s.year, status=s.status, created_at=s.created_at,
    )


@router.get("", response_model=list[SavedSearchOut])
async def list_saved_searches(
    workspace_id: uuid.UUID,
    principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> list[SavedSearchOut]:
    """Saved searches of the workspace. Re-run one by passing its filters to GET /papers/light."""
    ws, _ = await get_workspace_for_user(db, workspace_id, principal, WorkspaceRole.viewer)
    rows = (
        (
            await db.execute(
                select(SavedSearch)
                .where(SavedSearch.workspace_id == ws.id)
                .order_by(func.lower(SavedSearch.name), SavedSearch.name)
            )
        )
        .scalars()
        .all()
    )
    return [_out(s) for s in rows]


@router.post("", response_model=SavedSearchOut, status_code=201)
async def create_saved_search(
    workspace_id: uuid.UUID,
    body: SavedSearchCreate,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> SavedSearchOut:
    ws, _ = await get_workspace_for_user(db, workspace_id, principal, WorkspaceRole.editor)
    if body.collection_id is not None:
        owned = (
            await db.execute(
                select(Collection.id).where(Collection.id == body.collection_id, Collection.workspace_id == ws.id)
            )
        ).first()
        if owned is None:
            raise not_found()
    n = (
        await db.execute(select(func.count()).select_from(SavedSearch).where(SavedSearch.workspace_id == ws.id))
    ).scalar_one()
    if n >= MAX_PER_WORKSPACE:
        raise HTTPException(status_code=409, detail=f"At most {MAX_PER_WORKSPACE} saved searches per workspace")
    s = SavedSearch(
        workspace_id=ws.id, name=body.name, q=body.q, tag=body.tag, collection_id=body.collection_id,
        year=body.year, status=body.status.value if body.status else None, created_by=principal.user.id,
    )
    db.add(s)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="A saved search with this name already exists") from None
    await db.refresh(s)
    return _out(s)


@router.delete("/{saved_search_id}", status_code=204)
async def delete_saved_search(
    workspace_id: uuid.UUID,
    saved_search_id: uuid.UUID,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    ws, _ = await get_workspace_for_user(db, workspace_id, principal, WorkspaceRole.editor)
    s = (
        await db.execute(
            select(SavedSearch).where(SavedSearch.id == saved_search_id, SavedSearch.workspace_id == ws.id)
        )
    ).scalar_one_or_none()
    if s is None:
        raise not_found()
    await db.delete(s)
    await db.commit()
    return Response(status_code=204)
