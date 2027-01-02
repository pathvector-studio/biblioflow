"""Background tasks: post-ingest processing and the watch-folder scanner."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import shutil
import stat
import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from arq import Retry
from sqlalchemy import bindparam, delete, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.queue import embed_job_id, enqueue_embed_paper
from app.db.session import get_sessionmaker
from app.models.chunk import PaperChunk
from app.models.paper import IndexStatus, Paper
from app.models.workspace import Workspace
from app.schemas.metadata import MetadataResolver
from app.services import citations, embedding, webhooks
from app.services.embedding import EmbeddingError, ModelNotReady
from app.services.ingest import IngestError, ingest_pdf, safe_original_name
from app.services.metadata import get_resolver
from app.services.pdf import InvalidPdf, extract_chunks_isolated
from app.services.storage.files import TooLarge, receive_stream, sha256_file
from app.services.storage.paths import PathTraversalError, resolve_in_library

logger = logging.getLogger("biblioflow.worker")

REJECTED_DIR = "_rejected"
ROOT_BUCKET = "_root"
STABLE_SECONDS = 5.0
LOCK_TTL = 600
SEEN_KEY = "bf:watch:seen"
LOCK_PREFIX = "bf:watch:lock:"
ATTEMPT_PREFIX = "bf:watch:attempts:"
ATTEMPT_TTL = 24 * 3600
MAX_ATTEMPTS = 5
READ_CHUNK = 64 * 1024
_SAFE_COMPONENT = re.compile(r"[^A-Za-z0-9._-]+")


# ------------------------------------------------------------------ process_paper
async def process_paper(ctx: dict[str, Any], paper_id: str) -> str:
    """Verify the stored file and extract its text chunks (with page coordinates).

    The paper is ``ready`` as soon as the chunks are committed: keyword search works from then on. Embedding is
    tracked separately (see ``/search/status``): with a provider ``embed_paper`` is queued, and the backfill cron
    picks the paper up later if that did not happen or the model was not there yet."""
    sessionmaker = get_sessionmaker()
    settings = get_settings()
    async with sessionmaker() as db:
        paper = await db.get(Paper, uuid.UUID(paper_id))
        if paper is None or not paper.has_pdf or not paper.relative_file_path:
            return "skipped"
        try:
            path = resolve_in_library(paper.relative_file_path, settings.library_root)
            if not path.is_file() or path.is_symlink():
                raise FileNotFoundError(path)
            size = path.stat().st_size
            sha = await asyncio.to_thread(sha256_file, path)
            if sha != paper.file_sha256 or size != paper.file_size:
                logger.error("file for paper %s changed on disk", paper_id)
                paper.index_status = IndexStatus.failed
                await db.commit()
                return "failed"
            extracted = await extract_chunks_isolated(path)
        except (PathTraversalError, OSError, InvalidPdf):
            logger.exception("process_paper failed for %s", paper_id)
            paper.index_status = IndexStatus.failed
            await db.commit()
            return "failed"
        paper.page_count = extracted.page_count
        await db.execute(delete(PaperChunk).where(PaperChunk.paper_id == paper.id))
        rows = [
            {
                "paper_id": paper.id, "chunk_index": i, "page_number": c.page_number, "section": c.section,
                "text": c.text, "bboxes": c.bboxes, "token_count": None,
            }
            for i, c in enumerate(extracted.chunks)
        ]
        for start in range(0, len(rows), 500):
            await db.execute(insert(PaperChunk), rows[start : start + 500])
        await citations.sync_paper_citations(db, paper, extracted.chunks)
        embeds = embedding.get_embedder() is not None and bool(rows)
        paper.index_status = IndexStatus.ready
        await db.commit()
        await webhooks.emit(paper.workspace_id, "paper.indexed", [paper.id], pool=ctx.get("redis"), sessionmaker=sessionmaker)
        if embeds and not await enqueue_embed_paper(paper.id, ctx.get("redis")):
            logger.warning("could not queue embed_paper for %s; the backfill cron will", paper_id)
        return "ok"


# ------------------------------------------------------------------ embed_paper
EMBED_BATCH = 8
EMBED_MAX_TRIES = 3
EMBED_TIMEOUT = 30 * 60


async def embed_paper(ctx: dict[str, Any], paper_id: str) -> str:
    """Embed the chunks of one paper that have no vector from the current model.

    ``index_status`` is about the text index and is not touched here (a paper that still says ``processing``
    from before that change is promoted to ``ready``). All vectors are written in one transaction at the end.
    Returns ``"waiting"`` without using up a retry when the local embedder has no model yet (the backfill cron
    tries again). A provider error is retried with a growing delay (``EMBED_MAX_TRIES`` attempts in all); the
    chunks stay searchable by keyword whatever happens."""
    sessionmaker = get_sessionmaker()
    embedder = embedding.get_embedder()
    try_no = int(ctx.get("job_try", 1))
    async with sessionmaker() as db:
        paper = await db.get(Paper, uuid.UUID(paper_id))
        if paper is None or not paper.has_pdf:
            return "skipped"
        if embedder is None:
            await _promote(db, paper)
            return "ok"
        stale = or_(PaperChunk.embedding.is_(None), PaperChunk.embedding_model.is_distinct_from(embedder.model_id))
        rows = (
            await db.execute(
                select(PaperChunk.id, PaperChunk.text).where(PaperChunk.paper_id == paper.id, stale).order_by(PaperChunk.chunk_index)
            )
        ).all()
        try:
            vectors: list[list[float]] = []
            for start in range(0, len(rows), EMBED_BATCH):
                vectors += await embedder.embed([r.text for r in rows[start : start + EMBED_BATCH]], "document")
            if rows:
                await db.execute(
                    update(PaperChunk.__table__)  # Core: no ORM bulk-by-primary-key handling
                    .where(PaperChunk.__table__.c.id == bindparam("b_id"))
                    .values(embedding=bindparam("b_vec"), embedding_model=embedder.model_id),
                    [{"b_id": r.id, "b_vec": v} for r, v in zip(rows, vectors, strict=True)],
                )
                missing = (
                    await db.execute(select(func.count()).select_from(PaperChunk).where(PaperChunk.paper_id == paper.id, stale))
                ).scalar_one()
                if missing:  # the chunks were replaced (process_paper ran again) while we were embedding
                    raise EmbeddingError(f"{missing} chunk(s) changed during embedding")
            await _promote(db, paper)
            return "ok"
        except ModelNotReady:
            await db.rollback()
            logger.info("embed_paper %s: the embedding model is not ready yet; the backfill cron will retry", paper_id)
            return "waiting"
        except EmbeddingError as exc:
            await db.rollback()
            logger.warning("embed_paper %s: attempt %d/%d failed: %s", paper_id, try_no, EMBED_MAX_TRIES, exc)
            if try_no < EMBED_MAX_TRIES:
                raise Retry(defer=30 * try_no) from None
            return "failed"


async def _promote(db: AsyncSession, paper: Paper) -> None:
    if paper.index_status == IndexStatus.processing:
        paper.index_status = IndexStatus.ready
    await db.commit()


# ------------------------------------------------------------------ backfill
BACKFILL_BATCH = 50


async def backfill_embeddings_core(*, sessionmaker: async_sessionmaker[AsyncSession], pool: Any, embedder: Any, state: str) -> int:
    """Queue ``embed_paper`` for papers that have chunks without a vector from the current model.

    Does nothing unless the embedder is ``ready``. At most ``BACKFILL_BATCH`` papers per call; the job id is
    deterministic, so a paper that is already queued or running is not queued twice. Returns how many were
    queued. This is what fills in vectors after the model has been downloaded, after a model change, and for
    papers whose ``embed_paper`` gave up. It is system-wide on purpose: workspace permissions apply to who can
    *read* results, not to which papers get indexed."""
    async with sessionmaker() as db:
        # Papers left "processing" by the version that waited for embeddings: the text index is complete.
        await db.execute(
            update(Paper)
            .where(Paper.index_status == IndexStatus.processing, select(PaperChunk.id).where(PaperChunk.paper_id == Paper.id).exists())
            .values(index_status=IndexStatus.ready)
        )
        await db.commit()
        if embedder is None or state != "ready":
            return 0
        stale = or_(PaperChunk.embedding.is_(None), PaperChunk.embedding_model.is_distinct_from(embedder.model_id))
        ids = (
            await db.execute(
                select(Paper.id)
                .where(
                    Paper.has_pdf,
                    Paper.deleted_at.is_(None),  # restored papers are picked up on a later run
                    select(PaperChunk.id).where(PaperChunk.paper_id == Paper.id, stale).exists(),
                )
                .order_by(Paper.created_at, Paper.id)
                .limit(BACKFILL_BATCH)
            )
        ).scalars().all()
    queued = 0
    for pid in ids:
        if await pool.enqueue_job("embed_paper", str(pid), _job_id=embed_job_id(pid)) is not None:
            queued += 1
    return queued


async def backfill_embeddings(ctx: dict[str, Any]) -> int:
    embedder = embedding.get_embedder()
    state = await embedding.model_state(embedder)
    queued = await backfill_embeddings_core(
        sessionmaker=get_sessionmaker(), pool=ctx["redis"], embedder=embedder, state=state
    )
    if queued:
        logger.info("backfill: queued embed_paper for %d paper(s)", queued)
    return queued


# ------------------------------------------------------------------ watch folder
@dataclass
class ScanResult:
    ingested: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    retried: list[str] = field(default_factory=list)


def _component(name: str, default: str) -> str:
    """Filesystem-safe single path component (basename only, no leading dots)."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    base = _SAFE_COMPONENT.sub("_", base).lstrip(".")[:200]
    return base or default


def _reject_file(watch_dir: Path, bucket: str, src: Path, reason: str) -> Path:
    dest_dir = watch_dir / REJECTED_DIR / _component(bucket, "_unknown")
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = _component(src.name, "file.pdf")
    stem, suffix = os.path.splitext(name)
    dest = dest_dir / name
    n = 1
    while dest.exists() or dest.is_symlink() or Path(f"{dest}.error.txt").exists():
        n += 1
        dest = dest_dir / f"{stem}_{n}{suffix}"
    shutil.move(str(src), str(dest))
    Path(f"{dest}.error.txt").write_text(reason.strip() + "\n", encoding="utf-8")
    return dest


async def _file_chunks(path: Path) -> AsyncIterator[bytes]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    fd = await asyncio.to_thread(os.open, path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise IngestError(422, "not a regular file")
        with os.fdopen(fd, "rb", closefd=False) as fh:
            while chunk := await asyncio.to_thread(fh.read, READ_CHUNK):
                yield chunk
    finally:
        os.close(fd)


def _dec(v: Any) -> str | None:
    return v.decode() if isinstance(v, bytes) else v


async def _ingest_one(
    path: Path,
    slug: str,
    *,
    sessionmaker: async_sessionmaker[AsyncSession],
    library_root: Path,
    max_bytes: int,
    resolver: MetadataResolver,
    enqueue_pool: Any,
) -> None:
    async with sessionmaker() as db:
        ws = (await db.execute(select(Workspace).where(Workspace.slug == slug))).scalar_one_or_none()
        if ws is None:
            raise IngestError(404, f"No workspace with slug {slug!r}")
        staged = await receive_stream(_file_chunks(path), library_root, max_bytes)
        await ingest_pdf(
            db,
            staged=staged,
            workspace=ws,
            user_id=ws.owner_id,
            resolver=resolver,
            original_filename=safe_original_name(path.name),
            redis_pool_for_enqueue=enqueue_pool,
        )


def _list_candidates(watch_dir: Path) -> list[tuple[str, Path, os.stat_result]]:
    """Regular, non-hidden ``*.pdf`` files: directly under ``watch_dir`` (bucket ``_root``) or one level down.

    Symlinks (files or directories) are never followed.
    """
    out: list[tuple[str, Path, os.stat_result]] = []
    try:
        entries = sorted(os.scandir(watch_dir), key=lambda e: e.name)
    except FileNotFoundError:
        return out

    def consider(bucket: str, entry: os.DirEntry[str]) -> None:
        if entry.name.startswith(".") or not entry.name.lower().endswith(".pdf"):
            return
        try:
            st = os.lstat(entry.path)
        except OSError:
            return
        if stat.S_ISREG(st.st_mode):
            out.append((bucket, Path(entry.path), st))

    for entry in entries:
        if entry.name.startswith("."):
            continue
        if entry.is_symlink():
            continue
        if entry.is_file(follow_symlinks=False):
            consider(ROOT_BUCKET, entry)
        elif entry.is_dir(follow_symlinks=False) and entry.name != REJECTED_DIR:
            try:
                children = sorted(os.scandir(entry.path), key=lambda e: e.name)
            except OSError:
                continue
            for child in children:
                if child.is_file(follow_symlinks=False) and not child.is_symlink():
                    consider(entry.name, child)
    return out


def _is_permanent(exc: Exception) -> bool:
    """Validation-type failures never succeed on retry; anything else (DB/IO/unexpected, 5xx) may."""
    if isinstance(exc, IngestError):
        return exc.status_code < 500
    return isinstance(exc, (InvalidPdf, TooLarge, PathTraversalError))


def _reason(exc: Exception) -> str:
    reason = exc.detail if isinstance(exc, IngestError) else f"{type(exc).__name__}: {exc}"
    if isinstance(exc, IngestError) and exc.extra.get("paper_id"):
        reason += f" (paper_id={exc.extra['paper_id']})"
    return reason


async def _reject(watch_dir: Path, bucket: str, path: Path, reason: str, key: str, result: "ScanResult") -> None:
    dest = await asyncio.to_thread(_reject_file, watch_dir, bucket, path, reason)
    logger.warning("watch: rejected %s -> %s (%s)", path, dest, reason)
    result.rejected.append(key)


async def scan_watch_folder_core(
    *,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Any,
    watch_dir: Path,
    library_root: Path,
    max_bytes: int,
    resolver: MetadataResolver,
    enqueue_pool: Any,
    now: Callable[[], float] = time.time,
    stable_seconds: float = STABLE_SECONDS,
) -> ScanResult:
    """One scan pass. A file is processed only when its (size, mtime) is unchanged since the previous
    pass and its mtime is at least ``stable_seconds`` old. One file's failure never stops the pass."""
    result = ScanResult()
    watch_dir = Path(watch_dir)
    candidates = await asyncio.to_thread(_list_candidates, watch_dir)
    for bucket, path, st in candidates:
        key = str(path)
        sig = f"{st.st_size}:{st.st_mtime_ns}"
        try:
            prev = _dec(await redis.hget(SEEN_KEY, key))
            await redis.hset(SEEN_KEY, key, sig)
            if prev != sig or now() - st.st_mtime < stable_seconds:
                result.skipped.append(key)
                continue
            lock = LOCK_PREFIX + hashlib.sha256(key.encode()).hexdigest()
            if not await redis.set(lock, "1", nx=True, ex=LOCK_TTL):
                result.skipped.append(key)
                continue
            try:
                attempt_key = ATTEMPT_PREFIX + hashlib.sha256(key.encode()).hexdigest()
                try:
                    if bucket == ROOT_BUCKET:
                        raise IngestError(422, "Files must be placed in a workspace subdirectory (watch/<workspace-slug>/)")
                    await _ingest_one(
                        path, bucket, sessionmaker=sessionmaker, library_root=library_root, max_bytes=max_bytes,
                        resolver=resolver, enqueue_pool=enqueue_pool,
                    )
                except Exception as exc:  # noqa: BLE001 - classified below
                    reason = _reason(exc)
                    if _is_permanent(exc):
                        await redis.delete(attempt_key)
                        await _reject(watch_dir, bucket, path, reason, key, result)
                    else:
                        attempts = await redis.incr(attempt_key)
                        await redis.expire(attempt_key, ATTEMPT_TTL)
                        if attempts >= MAX_ATTEMPTS:
                            await redis.delete(attempt_key)
                            await _reject(
                                watch_dir, bucket, path, f"{reason} (gave up after {attempts} attempts)", key, result
                            )
                        else:
                            logger.warning("watch: transient failure %d/%d for %s: %s", attempts, MAX_ATTEMPTS, path, reason)
                            result.retried.append(key)
                else:
                    await redis.delete(attempt_key)
                    try:
                        await asyncio.to_thread(path.unlink)
                    except OSError:
                        logger.exception("watch: ingested but could not remove %s", path)
                    result.ingested.append(key)
                await redis.hdel(SEEN_KEY, key)  # transient failures are re-evaluated from scratch next pass
            finally:
                await redis.delete(lock)
        except Exception:  # noqa: BLE001 - isolate failures per file
            logger.exception("watch: unexpected error handling %s", path)
    return result


async def scan_watch_folder(ctx: dict[str, Any]) -> dict[str, int]:
    settings = get_settings()
    res = await scan_watch_folder_core(
        sessionmaker=get_sessionmaker(),
        redis=ctx["redis"],
        watch_dir=settings.watch_dir,
        library_root=settings.library_root,
        max_bytes=settings.max_upload_bytes,
        resolver=get_resolver(),
        enqueue_pool=ctx["redis"],
    )
    return {"ingested": len(res.ingested), "rejected": len(res.rejected), "skipped": len(res.skipped)}


# ------------------------------------------------------------------ chat retention
async def purge_old_conversations(ctx: dict[str, Any]) -> int:
    """Daily: delete chat conversations idle for longer than ``CHAT_RETENTION_DAYS`` (0 = keep forever)."""
    from app.services.chat import delete_expired_conversations

    n = await delete_expired_conversations(get_sessionmaker(), retention_days=get_settings().chat_retention_days)
    if n:
        logger.info("chat retention: deleted %d conversation(s)", n)
    return n


# ------------------------------------------------------------------ update notice
async def check_for_update(ctx: dict[str, Any]) -> bool:
    """Daily and at startup: with ``UPDATE_CHECK=true``, store the latest GitHub release; otherwise do nothing."""
    from app.core.redis import get_redis
    from app.services.update_check import run_update_check

    return await run_update_check(get_redis(), enabled=get_settings().update_check)


# ------------------------------------------------------------------ auto-export
async def auto_export_sync(ctx: dict[str, Any]) -> dict[str, int]:
    """Every minute: rewrite each auto-export file whose papers changed (see ``services.auto_export``)."""
    from app.services.auto_export import sync_auto_exports

    res = await sync_auto_exports(get_sessionmaker(), get_settings().export_dir)
    return {"written": len(res.written), "skipped": len(res.skipped), "failed": len(res.failed)}


# ------------------------------------------------------------------ import from the server folder
IMPORT_JOB_TIMEOUT = 6 * 3600


async def run_import_job(ctx: dict[str, Any], job_id: str) -> str:
    """Apply a bibliography file from ``IMPORT_DIR/<workspace slug>/`` and store the PDFs it points to."""
    from app.services.import_job import run_import_job as run

    settings = get_settings()
    status = await run(
        uuid.UUID(job_id),
        sessionmaker=get_sessionmaker(),
        import_dir=settings.import_dir,
        library_root=settings.library_root,
        max_bytes=settings.max_upload_bytes,
        resolver=get_resolver(),
        enqueue_pool=ctx["redis"],
    )
    logger.info("import job %s: %s", job_id, status)
    return status


# ------------------------------------------------------------------ outgoing webhooks
WEBHOOK_DELIVERY_TIMEOUT = 30


async def dispatch_webhook_events(ctx: dict[str, Any], workspace_id: str, events: list[dict[str, str]]) -> int:
    """Fan events out into one ``deliver_webhook`` job per subscribed, enabled webhook of the workspace."""
    from app.services import webhooks

    return await webhooks.dispatch(workspace_id, events, sessionmaker=get_sessionmaker(), pool=ctx["redis"])


async def deliver_webhook(ctx: dict[str, Any], webhook_id: str, event: dict[str, str]) -> str:
    """One signed POST; transient failures are retried with a growing delay up to ``webhooks.MAX_ATTEMPTS``."""
    from app.services import webhooks

    attempt = int(ctx.get("job_try", 1))
    result = await webhooks.deliver(webhook_id, event, attempt=attempt, sessionmaker=get_sessionmaker())
    if result.retry:
        raise Retry(defer=webhooks.retry_delay(attempt))
    return result.outcome


# ------------------------------------------------------------------ metadata plugins (stage 2)
async def enrich_paper(ctx: dict[str, Any], paper_id: str) -> str:
    """Fill the empty bibliographic fields of one paper from ``METADATA_PLUGINS`` (job id ``enrich:<paper_id>``).

    A transient plugin failure retries the whole try (``enrich.ENRICH_MAX_TRIES`` in all); the last try applies
    what the plugins that answered gave. See ``app.services.metadata_plugins.enrich``."""
    from app.services.metadata_plugins import enrich

    attempt = int(ctx.get("job_try", 1))
    result = await enrich.enrich(paper_id, attempt=attempt, sessionmaker=get_sessionmaker(), redis=ctx.get("redis"))
    if result.retry:
        raise Retry(defer=enrich.retry_delay(attempt))
    return result.outcome
