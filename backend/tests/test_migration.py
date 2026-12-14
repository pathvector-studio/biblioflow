import asyncio
import os
import uuid

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import select, text

from app.db.base import Base
import app.models  # noqa: F401
from app.db.session import dispose_engine, get_engine, get_sessionmaker
from app.models.annotation import Annotation, AnnotationKind
from app.models.paper import IdentifierType, Paper
from app.models.workspace import Workspace


async def test_migration_matches_models(infra):
    def _diff(sync_conn):
        mc = MigrationContext.configure(sync_conn, opts={"compare_type": True, "compare_server_default": False})
        return compare_metadata(mc, Base.metadata)

    async with get_engine().connect() as conn:
        diff = await conn.run_sync(_diff)
    assert diff == [], diff


async def test_downgrade_0012_converts_underline_annotations_to_highlight(clean, create_user):
    user = await create_user("mig0012@example.com")
    async with get_sessionmaker()() as db:
        ws = (await db.execute(select(Workspace).where(Workspace.owner_id == user.id))).scalar_one()
        paper = Paper(
            workspace_id=ws.id,
            identifier=f"BF-{uuid.uuid4().hex[:10]}",
            identifier_type=IdentifierType.internal,
            title="Underline downgrade test",
        )
        db.add(paper)
        await db.flush()
        ann = Annotation(
            paper_id=paper.id,
            user_id=user.id,
            kind=AnnotationKind.underline,
            page_number=1,
            position={"x": 0},
            content_text="underlined",
        )
        db.add(ann)
        await db.commit()
        ann_id = ann.id

    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "alembic"))
    try:
        await asyncio.to_thread(command.downgrade, cfg, "0011")
        async with get_engine().connect() as conn:
            kind = (await conn.execute(text("SELECT kind::text FROM annotations WHERE id = :id"), {"id": ann_id})).scalar_one()
        assert kind == "highlight"
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
        # Dropping/recreating the annotation_kind enum changes its PostgreSQL OID; clear pooled asyncpg caches.
        await dispose_engine()
