from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Principal, get_workspace_for_user, require_scopes
from app.core.ratelimit import enforce_rate_limit
from app.core.redis import get_redis
from app.core.security import SCOPE_READ_PAPERS
from app.db.session import get_db
from app.models.paper import Paper
from app.models.tag import Tag, paper_tags
from app.models.workspace import WorkspaceRole
from app.services import feed as feed_svc

router = APIRouter(prefix="/workspaces", tags=["feed"])

FEED_RATE_LIMIT = 60  # per minute per user
DEFAULT_FEED_LIMIT = 50
MAX_FEED_LIMIT = 100


async def _tags_by_paper(db: AsyncSession, paper_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[str, ...]]:
    out: dict[uuid.UUID, list[str]] = {pid: [] for pid in paper_ids}
    if not paper_ids:
        return {}
    rows = await db.execute(
        select(paper_tags.c.paper_id, Tag.name)
        .join(Tag, Tag.id == paper_tags.c.tag_id)
        .where(paper_tags.c.paper_id.in_(paper_ids))
        .order_by(func.lower(Tag.name))
    )
    for pid, name in rows.all():
        out[pid].append(name)
    return {pid: tuple(names) for pid, names in out.items()}


@router.get(
    "/{workspace_id}/feed",
    responses={
        200: {
            "description": "Atom 1.0 or RSS 2.0 XML feed of recently added papers in the workspace.",
            "content": {
                "application/atom+xml": {"schema": {"type": "string"}},
                "application/rss+xml": {"schema": {"type": "string"}},
            },
        }
    },
)
async def workspace_feed(
    workspace_id: uuid.UUID,
    request: Request,
    format: Literal["atom", "rss"] = "atom",
    limit: int = Query(DEFAULT_FEED_LIMIT, ge=1, le=MAX_FEED_LIMIT),
    principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Return an Atom 1.0 or RSS 2.0 feed of recently added papers in ``workspace_id``."""
    await enforce_rate_limit(get_redis(), "feed", (str(principal.user.id),), FEED_RATE_LIMIT)
    ws, _ = await get_workspace_for_user(db, workspace_id, principal, WorkspaceRole.viewer)

    papers = (
        await db.execute(
            select(Paper)
            .where(Paper.workspace_id == ws.id, Paper.deleted_at.is_(None))
            .order_by(Paper.created_at.desc(), Paper.id.desc())
            .limit(limit)
        )
    ).scalars().all()

    tags_map = await _tags_by_paper(db, [p.id for p in papers])
    items = [
        feed_svc.FeedItem(
            id=p.id,
            title=p.title,
            authors=feed_svc.format_authors(p.authors),
            year=p.year,
            venue=p.venue,
            identifier=p.identifier,
            abstract=p.abstract,
            tags=tags_map.get(p.id, ()),
            created_at=p.created_at,
            updated_at=p.updated_at,
        )
        for p in papers
    ]

    body = feed_svc.render_feed(
        format,
        workspace_id=ws.id,
        workspace_name=ws.name,
        workspace_updated_at=ws.updated_at,
        items=items,
        base_url=str(request.base_url).rstrip("/"),
        self_url=str(request.url),
    )
    return Response(
        content=body,
        media_type=f"{feed_svc.FORMATS[format]}; charset=utf-8",
        headers={
            "X-Total-Count": str(len(items)),
            "Cache-Control": "no-store",
        },
    )
