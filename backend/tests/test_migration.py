import ast
import asyncio
import os
from pathlib import Path
import uuid

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import select, text

from app.db.base import Base
import app.models  # noqa: F401
from app.db.session import dispose_engine, get_engine, get_sessionmaker
from app.models.annotation import Annotation, AnnotationKind
from app.models.paper import IdentifierType, Paper
from app.models.workspace import Workspace


def _extract_revision_id(path: Path) -> str | None:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "revision":
                    if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                        return node.value.value
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == "revision":
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    return node.value.value
    return None


def test_alembic_single_head_and_unique_revisions():
    backend_dir = Path(__file__).resolve().parent.parent
    versions_dir = backend_dir / "alembic" / "versions"
    version_files = sorted(p for p in versions_dir.glob("*.py") if p.name != "__init__.py")
    assert version_files, "no alembic migration files found"

    seen: dict[str, str] = {}
    duplicates: list[tuple[str, str, str]] = []
    for path in version_files:
        rev = _extract_revision_id(path)
        assert rev is not None, f"migration {path.name} does not define a string revision ID"
        if rev in seen:
            duplicates.append((rev, seen[rev], path.name))
        else:
            seen[rev] = path.name
    assert not duplicates, f"duplicate alembic revision IDs: {duplicates}"

    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert len(heads) == 1, f"expected a single alembic head, got {heads}"
    walked = {rev.revision for rev in script.walk_revisions()}
    assert walked == set(seen.keys()), f"migration graph mismatch: walked={walked} files={set(seen.keys())}"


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
