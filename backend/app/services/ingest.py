"""Shared ingest pipeline for upload, import-url and the watch folder, plus metadata-only creation."""

from __future__ import annotations

import asyncio
import difflib
import logging
import re
import uuid
from pathlib import Path
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import queue
from app.core.config import get_settings
from app.db.sql import LIKE_ESCAPE, escape_like
from app.models.paper import IdentifierType, IndexStatus, ItemType, Paper, PaperStatus
from app.models.tag import Tag, paper_tags
from app.models.workspace import Workspace
from app.schemas.metadata import Author, MetadataResolver, PaperMetadata, UpstreamError
from app.schemas.paper import MAX_TAG_LEN, MAX_TAGS
from app.services import webhooks
from app.services.metadata import identifiers
from app.services.metadata.bibtex import citekey_base, make_bibtex
from app.services.metadata.item_types import item_type_from_bibtex
from app.services.metadata_plugins.trigger import request_enrichment
from app.services.pdf import InvalidPdf, PdfInfo, has_pdf_magic, inspect_pdf_isolated
from app.services.storage.files import (
    DISK_FULL_DETAIL,
    PlacementError,
    StagedFile,
    discard,
    is_disk_full,
    place_file,
)
from app.services.storage.paths import (
    PathTraversalError,
    build_relative_path,
    generate_internal_identifier,
    resolve_in_library,
)

logger = logging.getLogger("biblioflow.ingest")

MAX_TITLE_LEN = 1000
CITEKEY_CONSTRAINT = "uq_papers_workspace_id_citekey"
MAX_CITEKEY_ATTEMPTS = 5
TITLE_MATCH_RATIO = 0.6
MIN_TITLE_WORD_LEN = 3
# Title search (no identifier anywhere): only titles this specific, and only near-identical matches.
TITLE_SEARCH_MIN_WORDS = 4
TITLE_SEARCH_MAX_LEN = 300
TITLE_SEARCH_SIMILARITY = 0.9


class IngestError(Exception):
    """Domain error with an HTTP status; the API maps it to a response, the watcher to a rejection reason."""

    def __init__(self, status_code: int, detail: str, **extra: Any) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.extra = extra

    def body(self) -> dict[str, Any]:
        return {"detail": self.detail, **{k: str(v) if isinstance(v, uuid.UUID) else v for k, v in self.extra.items()}}


# ------------------------------------------------------------------ helpers
def meta_from_paper(paper: Paper, *, item_type: ItemType | str | None = None) -> PaperMetadata:
    resolved_item_type = (
        ItemType(item_type)
        if item_type is not None
        else (
            paper.item_type
            if paper.item_type is not None and paper.item_type != ItemType.paper
            else item_type_from_bibtex(paper.bibtex)
        )
    )
    return PaperMetadata(
        identifier=paper.identifier,
        identifier_type=paper.identifier_type,
        doi=paper.doi,
        arxiv_id=paper.arxiv_id,
        title=paper.title,
        authors=[Author.model_validate(a) for a in (paper.authors or [])],
        year=paper.year,
        venue=paper.venue,
        abstract=paper.abstract,
        item_type=resolved_item_type,
        publisher=paper.publisher,
        source="manual",
    )


def regenerate_bibtex(paper: Paper, *, item_type: ItemType | str | None = None) -> None:
    paper.bibtex = make_bibtex(meta_from_paper(paper, item_type=item_type), paper.citekey or "paper")


def _is_missing_title(title: str | None) -> bool:
    return not (title or "").strip() or title.strip().lower() == "untitled"


def _generated_bibtex(paper: Paper) -> str | None:
    try:
        return make_bibtex(meta_from_paper(paper), paper.citekey or "paper")
    except ValueError:
        return None


def fill_missing_metadata(paper: Paper, meta: PaperMetadata) -> bool:
    """Fill empty bibliographic fields on ``paper`` from ``meta`` without overwriting existing values."""
    bibtex_was_generated = paper.bibtex is None or paper.bibtex == _generated_bibtex(paper)
    filled = False
    if _is_missing_title(paper.title) and not _is_missing_title(meta.title):
        paper.title = meta.title.strip()[:MAX_TITLE_LEN]
        filled = True
    if not paper.authors and meta.authors:
        paper.authors = [a.model_dump() for a in meta.authors]
        filled = True
    if paper.year is None and meta.year is not None:
        paper.year = meta.year
        filled = True
    for name, max_len in (("venue", None), ("publisher", None), ("abstract", None), ("doi", 255), ("arxiv_id", 64)):
        current = getattr(paper, name)
        incoming = (getattr(meta, name) or "").strip()
        if not (current or "").strip() and incoming and (max_len is None or len(incoming) <= max_len):
            setattr(paper, name, incoming)
            filled = True
    if filled and bibtex_was_generated:
        regenerate_bibtex(paper)
    return filled


async def unique_citekey(
    db: AsyncSession, workspace_id: uuid.UUID, meta: PaperMetadata, exclude_id: uuid.UUID | None = None
) -> str:
    """``citekey_base`` plus the first free suffix (``a``..``z``, then numbers) within the workspace."""
    base = citekey_base(meta) or "paper"
    like = escape_like(base) + "%"
    stmt = select(Paper.citekey).where(Paper.workspace_id == workspace_id, Paper.citekey.like(like, escape=LIKE_ESCAPE))
    if exclude_id is not None:
        stmt = stmt.where(Paper.id != exclude_id)
    taken = {c for (c,) in (await db.execute(stmt)).all()}
    candidates = [base] + [base + c for c in "abcdefghijklmnopqrstuvwxyz"] + [f"{base}{n}" for n in range(2, 1000)]
    for cand in candidates:
        if cand not in taken:
            return cand
    return f"{base}-{uuid.uuid4().hex[:6]}"


def normalize_tags(names: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in names:
        name = " ".join(raw.split()) if isinstance(raw, str) else ""
        if not name:
            continue
        if len(name) > MAX_TAG_LEN:
            raise IngestError(422, f"tag longer than {MAX_TAG_LEN} characters")
        if name.lower() in seen:
            continue
        seen.add(name.lower())
        out.append(name)
    if len(out) > MAX_TAGS:
        raise IngestError(422, f"at most {MAX_TAGS} tags")
    return out


async def set_paper_tags(db: AsyncSession, paper: Paper, names: list[str]) -> None:
    """Replace the paper's tags with ``names`` (case-insensitive dedupe; missing tags are created in its workspace).

    The paper row must already be flushed.
    """
    wanted = normalize_tags(names)
    # Replacing the links runs one at a time per paper: two concurrent PATCHes both deleted nothing new and then
    # either collided on the link's primary key (409) or left the union of both lists. NO KEY UPDATE does not block
    # the links' foreign keys (KEY SHARE).
    await db.execute(select(Paper.id).where(Paper.id == paper.id).with_for_update(key_share=True))
    await db.execute(delete(paper_tags).where(paper_tags.c.paper_id == paper.id))
    if not wanted:
        return
    # Fold case in PostgreSQL on both sides: Python's str.lower differs for some letters (capital dotted I), and a
    # name whose two foldings differ was created but never linked.
    lowered = list((await db.execute(select(*(func.lower(n) for n in wanted)))).one())
    query = (
        select(Tag.id, func.lower(Tag.name))
        .where(Tag.workspace_id == paper.workspace_id, func.lower(Tag.name).in_(lowered))
        .order_by(Tag.created_at, Tag.id)
    )
    have = {key for _, key in (await db.execute(query)).all()}
    # Only names with no tag of any case are created, so "ml" reuses an existing "ML" instead of adding a twin.
    missing = [n for n, key in zip(wanted, lowered) if key not in have]
    if missing:
        await db.execute(
            pg_insert(Tag).values([{"workspace_id": paper.workspace_id, "name": n} for n in missing]).on_conflict_do_nothing()
        )
    by_lower: dict[str, uuid.UUID] = {}
    for tid, key in (await db.execute(query)).all():
        by_lower.setdefault(key, tid)  # case-variant twins (older data, races) collapse onto the oldest
    ids = {by_lower[key] for key in lowered if key in by_lower}
    if ids:
        await db.execute(pg_insert(paper_tags).values([{"paper_id": paper.id, "tag_id": i} for i in ids]))


def _conflict_from(exc: IntegrityError) -> IngestError:
    return IngestError(409, "Conflict: paper identifier or citekey already exists")


def _violates(exc: IntegrityError, constraint: str) -> bool:
    """True if the DB error was raised for the named constraint (driver attribute, else message text)."""
    orig = exc.orig
    for err in (orig, getattr(orig, "__cause__", None)):
        if getattr(err, "constraint_name", None) == constraint:
            return True
    return constraint in str(orig)


async def _flush_retrying_citekey(db: AsyncSession, attempt: Callable[[], Awaitable[None]]) -> None:
    """Run ``attempt`` (which assigns a citekey and flushes) in a SAVEPOINT.

    A concurrent request can take the same citekey between our SELECT and INSERT; on that specific unique
    violation, ``attempt`` is re-run (and picks the next free key). Other integrity errors propagate.
    """
    for n in range(MAX_CITEKEY_ATTEMPTS):
        try:
            async with db.begin_nested():
                await attempt()
            return
        except IntegrityError as exc:
            if n + 1 < MAX_CITEKEY_ATTEMPTS and _violates(exc, CITEKEY_CONSTRAINT):
                logger.info("citekey collision, retrying (%d)", n + 1)
                continue
            raise


async def _find_by_identifier(db: AsyncSession, workspace_id: uuid.UUID, identifier: str) -> Paper | None:
    return (
        await db.execute(select(Paper).where(Paper.workspace_id == workspace_id, Paper.identifier == identifier))
    ).scalar_one_or_none()


async def _find_existing(db: AsyncSession, workspace_id: uuid.UUID, meta: PaperMetadata) -> Paper | None:
    paper = await _find_by_identifier(db, workspace_id, meta.identifier)
    if paper is not None:
        return paper
    if meta.doi:
        doi_low = meta.doi.strip().lower()
        paper = (
            await db.execute(
                select(Paper)
                .where(
                    Paper.workspace_id == workspace_id,
                    (func.lower(Paper.doi) == doi_low) | (func.lower(Paper.identifier) == doi_low),
                )
                .order_by(Paper.deleted_at.is_not(None), Paper.created_at, Paper.id)
                .limit(1)
            )
        ).scalar_one_or_none()
        if paper is not None:
            return paper
    if meta.arxiv_id:
        arxiv_low = meta.arxiv_id.strip().lower()
        return (
            await db.execute(
                select(Paper)
                .where(
                    Paper.workspace_id == workspace_id,
                    (func.lower(Paper.arxiv_id) == arxiv_low) | (func.lower(Paper.identifier) == arxiv_low),
                )
                .order_by(Paper.deleted_at.is_not(None), Paper.created_at, Paper.id)
                .limit(1)
            )
        ).scalar_one_or_none()
    return None


async def _find_by_file(db: AsyncSession, workspace_id: uuid.UUID, sha256: str) -> Paper | None:
    """A paper of the workspace that already holds these exact bytes (a retried or double-submitted upload).

    Takes a transaction-scoped advisory lock on (workspace, sha256) first, so two concurrent uploads of the same
    file serialize here: the second one sees the first one's committed row instead of adding a twin.
    """
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"ingest:{workspace_id}:{sha256}", 0))))
    return (
        await db.execute(
            select(Paper)
            .where(Paper.workspace_id == workspace_id, Paper.has_pdf.is_(True), Paper.file_sha256 == sha256)
            .order_by(Paper.created_at, Paper.id)
            .limit(1)
        )
    ).scalar_one_or_none()


def _remove_placed(relative: str, root: str | Path) -> None:
    """Remove a library file this ingest created but never recorded (failed or cancelled before COMMIT)."""
    try:
        resolve_in_library(relative, root)  # validates the path; unlink the slot itself (never a link's target)
        (Path(root) / relative).unlink(missing_ok=True)
    except (OSError, PathTraversalError):
        logger.warning("orphaned file left in library: %s", relative)


def _reject_trashed(paper: Paper | None) -> None:
    """The identifier is still held by a paper in the trash: never revive it (or add a second row) silently."""
    if paper is not None and paper.deleted_at is not None:
        raise IngestError(409, "paper_in_trash", paper_id=paper.id)


def _new_paper_fields(meta: PaperMetadata) -> dict[str, Any]:
    return {
        "identifier": meta.identifier,
        "identifier_type": meta.identifier_type,
        "doi": meta.doi,
        "arxiv_id": meta.arxiv_id,
        "title": meta.title[:MAX_TITLE_LEN],
        "authors": [a.model_dump() for a in meta.authors],
        "year": meta.year,
        "venue": meta.venue,
        "abstract": meta.abstract,
        "item_type": meta.item_type,
        "publisher": meta.publisher,
    }


async def _resolve_first(resolver: MetadataResolver, query: str) -> PaperMetadata | None:
    try:
        result = await resolver.resolve(query, limit=1)
    except (UpstreamError, ValueError):
        logger.warning("metadata resolution failed for %r", query, exc_info=True)
        return None
    except Exception:  # noqa: BLE001 - never let a metadata backend abort an ingest
        logger.exception("unexpected resolver error for %r", query)
        return None
    if not result.results:
        return None
    return PaperMetadata.model_validate(result.results[0].model_dump(exclude={"bibtex"}))


def _fallback_title(info: PdfInfo, original_filename: str) -> str:
    if info.title:
        return info.title[:MAX_TITLE_LEN]
    stem = identifiers.strip_download_suffix(Path(original_filename or "").stem.replace("_", " ")).strip()
    return (stem or "Untitled")[:MAX_TITLE_LEN]


def _filename_identifiers(original_filename: str) -> list[str]:
    """arXiv id (``2405.12345v1.pdf``) or ScienceDirect PII (``... - 1-s2.0-<PII>-main.pdf``) in the file name."""
    stem = Path(original_filename or "").stem.strip()
    if not stem:
        return []
    pii = identifiers.find_pii(stem)
    if pii:
        return [pii]
    parsed = identifiers.parse_query(stem)
    return [parsed.value] if parsed.kind == "arxiv" else []


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _title_coverage(title: str, text: str) -> float:
    wanted = {w for w in _words(title) if len(w) >= MIN_TITLE_WORD_LEN}
    if not wanted:
        return 0.0
    return len(wanted & set(_words(text))) / len(wanted)


def _compact_coverage(title: str, text: str) -> float:
    """``_title_coverage`` for letter-spaced text whose word boundaries are lost: substring matches."""
    wanted = {w for w in _words(title) if len(w) >= MIN_TITLE_WORD_LEN}
    if not wanted:
        return 0.0
    compact = re.sub(r"[^a-z0-9]", "", identifiers.compact_letter_spacing(text).lower())
    return sum(w in compact for w in wanted) / len(wanted)


def _belongs_to_pdf(meta: PaperMetadata, info: PdfInfo, file_title: str = "") -> bool:
    """An identifier scraped from PDF text may belong to a cited reference: require the resolved title
    to show up on the first page (or match the PDF's own metadata title / the file name)."""
    texts = (info.first_page_text, info.title or "", file_title)
    return any(_title_coverage(meta.title, t) >= TITLE_MATCH_RATIO for t in texts) or (
        _compact_coverage(meta.title, info.first_page_text) >= TITLE_MATCH_RATIO
    )


def _normalized_title(title: str) -> str:
    return " ".join(_words(title))


def _same_title(a: str, b: str) -> bool:
    return difflib.SequenceMatcher(None, _normalized_title(a), _normalized_title(b)).ratio() >= TITLE_SEARCH_SIMILARITY


async def _resolve_metadata(
    resolver: MetadataResolver,
    info: PdfInfo,
    original_filename: str,
    identifier_hint: str | None,
    hint_strict: bool = True,
) -> PaperMetadata:
    """Precedence: explicit identifier -> identifiers in the PDF or its file name (verified against the first
    page) -> title search (near-identical title only) -> PDF title/filename + internal id."""
    fallback_title = _fallback_title(info, original_filename)
    if identifier_hint:
        parsed = identifiers.parse_query(identifier_hint)
        if parsed.kind == "title" and hint_strict:
            raise IngestError(422, "identifier must be a DOI or arXiv id")
        meta = await _resolve_first(resolver, identifier_hint) if parsed.kind != "title" else None
        if meta is not None:
            return meta
        # Resolver unavailable: still honour an explicit DOI/arXiv id. A PII cannot become an identifier,
        # and a DOI seen only in a URL is too weak a signal (fall through to the PDF's own identifiers).
        if parsed.kind == "arxiv":
            return PaperMetadata(
                identifier=parsed.value, identifier_type=IdentifierType.arxiv, arxiv_id=parsed.value,
                title=fallback_title, source="pdf",
            )
        if parsed.kind == "doi" and hint_strict:
            return PaperMetadata(
                identifier=parsed.value, identifier_type=IdentifierType.doi, doi=parsed.value,
                title=fallback_title, source="pdf",
            )
    candidates = [q for q in (info.arxiv_id, info.doi, info.pii, *_filename_identifiers(original_filename)) if q]
    for query in dict.fromkeys(candidates):
        meta = await _resolve_first(resolver, query)
        if meta is not None and _belongs_to_pdf(meta, info, fallback_title):
            return meta
        if meta is not None:
            logger.info("ignoring identifier %s found in the PDF: title not on first page", query)
    # No usable identifier: look the title up, and accept only a near-identical title.
    if len([w for w in _words(fallback_title) if len(w) >= MIN_TITLE_WORD_LEN]) >= TITLE_SEARCH_MIN_WORDS:
        meta = await _resolve_first(resolver, fallback_title[:TITLE_SEARCH_MAX_LEN])
        if meta is not None and _same_title(meta.title, fallback_title):
            return meta
    return PaperMetadata(
        identifier=generate_internal_identifier(), identifier_type=IdentifierType.internal,
        title=fallback_title, source="pdf",
    )


# ------------------------------------------------------------------ pipeline
async def ingest_pdf(
    db: AsyncSession,
    *,
    staged: StagedFile,
    workspace: Workspace,
    user_id: uuid.UUID,
    resolver: MetadataResolver,
    original_filename: str,
    identifier_hint: str | None = None,
    identifier_hint_strict: bool = True,
    paper_id: uuid.UUID | None = None,
    status: PaperStatus | None = None,
    redis_pool_for_enqueue: Any | None = None,
) -> Paper:
    """Validate a staged PDF, resolve metadata, place it in the library, persist and enqueue indexing.

    The staged temp file is always consumed (placed or deleted). Raises ``IngestError``.
    """
    settings = get_settings()
    placed_relative: str | None = None
    created_file = committing = False
    try:
        if not has_pdf_magic(staged.head):
            raise IngestError(415, "File is not a PDF")
        try:
            info = await inspect_pdf_isolated(staged.path)
        except InvalidPdf as exc:
            raise IngestError(422, f"Invalid PDF: {exc}") from None

        paper: Paper | None = None
        meta: PaperMetadata | None = None
        if paper_id is not None:
            paper = (
                await db.execute(select(Paper).where(Paper.id == paper_id, Paper.workspace_id == workspace.id))
            ).scalar_one_or_none()
            if paper is None or paper.deleted_at is not None:
                raise IngestError(404, "Not found")
        else:
            meta = await _resolve_metadata(resolver, info, original_filename, identifier_hint, identifier_hint_strict)
            paper = await _find_existing(db, workspace.id, meta)
            if paper is None:
                # No identifier match (e.g. a PDF without DOI/arXiv gets a fresh BF- id each time): the same bytes
                # already in the workspace are the same paper, so a retry or double submit lands on it.
                paper = await _find_by_file(db, workspace.id, staged.sha256)
            _reject_trashed(paper)
        if paper is not None and paper.has_pdf:
            raise IngestError(409, "Paper already has a PDF", paper_id=paper.id)

        if paper is not None:
            path_meta = meta_from_paper(paper)
            if meta is not None:
                updates: dict[str, Any] = {}
                if path_meta.year is None and meta.year is not None:
                    updates["year"] = meta.year
                if _is_missing_title(path_meta.title) and not _is_missing_title(meta.title):
                    updates["title"] = meta.title.strip()[:MAX_TITLE_LEN]
                if updates:
                    path_meta = path_meta.model_copy(update=updates)
        else:
            assert meta is not None
            path_meta = meta
        try:
            relative = build_relative_path(
                path_meta.year, path_meta.identifier, path_meta.title, settings.filename_template
            )
        except ValueError:
            raise IngestError(422, "Cannot derive a storage path for this paper") from None
        # Held until commit / rollback: a concurrent ingest cannot reuse a file we just placed until we know
        # whether our row landed, so a failure below may remove the file it created (see the except block).
        await db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"library:{relative}", 0))))
        try:
            placed = await asyncio.to_thread(place_file, staged, relative, settings.library_root)
        except (PlacementError, PathTraversalError, OSError) as exc:
            if is_disk_full(exc):
                logger.error("library volume is full: %s", exc)
                raise IngestError(507, DISK_FULL_DETAIL) from None
            logger.exception("failed to place file")
            raise IngestError(500, "Could not store file") from None
        placed_relative = placed.relative
        created_file = placed.created

        workspace_id = workspace.id
        existing = paper
        new_paper: Paper | None = None
        attempts = 0

        async def attempt() -> None:
            nonlocal new_paper, attempts
            attempts += 1
            target = existing
            if target is None:
                assert meta is not None
                citekey = await unique_citekey(db, workspace_id, meta)
                target = new_paper = Paper(
                    id=uuid.uuid4(),
                    workspace_id=workspace_id,
                    created_by=user_id,
                    citekey=citekey,
                    bibtex=make_bibtex(meta, citekey),
                    status=status or PaperStatus.unread,
                    **_new_paper_fields(meta),
                )
                db.add(target)
            else:
                if attempts > 1:
                    await db.refresh(target)  # the rolled-back SAVEPOINT expired it
                if meta is not None:
                    fill_missing_metadata(target, meta)
                if status is not None:
                    target.status = status
                elif target.status == PaperStatus.wishlist:
                    target.status = PaperStatus.unread
                if not target.citekey:
                    target.citekey = await unique_citekey(db, workspace_id, meta_from_paper(target), exclude_id=target.id)
                    regenerate_bibtex(target)
            target.has_pdf = True
            target.relative_file_path = placed.relative
            target.file_sha256 = staged.sha256
            target.file_size = staged.size
            target.page_count = info.page_count
            target.index_status = IndexStatus.pending
            await db.flush()

        try:
            await _flush_retrying_citekey(db, attempt)
        except IntegrityError as exc:
            raise _conflict_from(exc) from None  # rolled back below, after the placed file is dealt with
        committing = True
        try:
            await db.commit()
        except IntegrityError as exc:
            raise _conflict_from(exc) from None
        paper = existing or new_paper
        event = "paper.pdf_attached" if existing is not None else "paper.created"
    except BaseException:
        discard(staged)
        if placed_relative is not None:
            if created_file and not committing:
                # Still under the path lock and before COMMIT: no row can reference the file we just created.
                _remove_placed(placed_relative, settings.library_root)
            else:
                # A reused file belongs to someone else; after an interrupted COMMIT our row may have landed.
                logger.warning("orphaned file left in library: %s", placed_relative)
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
    await webhooks.emit(paper.workspace_id, event, [paper.id], pool=redis_pool_for_enqueue)
    if event == "paper.created":
        await request_enrichment([paper.id], pool=redis_pool_for_enqueue)
    await queue.enqueue_process_paper(paper.id, redis_pool_for_enqueue)
    return paper


async def create_metadata_only(
    db: AsyncSession,
    *,
    workspace: Workspace,
    user_id: uuid.UUID,
    meta: PaperMetadata,
    tags: list[str],
    status: PaperStatus = PaperStatus.wishlist,
) -> Paper:
    """Persist a paper (or book) without a PDF, as a wishlist entry unless ``status`` says otherwise.
    409 if the identifier already exists in the workspace."""
    tags = normalize_tags(tags)
    existing = await _find_existing(db, workspace.id, meta)
    _reject_trashed(existing)
    if existing is not None:
        raise IngestError(409, "Paper already exists", paper_id=existing.id)
    workspace_id = workspace.id
    created: Paper | None = None

    async def attempt() -> None:
        nonlocal created
        citekey = await unique_citekey(db, workspace_id, meta)
        created = Paper(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            created_by=user_id,
            citekey=citekey,
            bibtex=make_bibtex(meta, citekey),
            status=status,
            has_pdf=False,
            **_new_paper_fields(meta),
        )
        db.add(created)
        await db.flush()
        await set_paper_tags(db, created, tags)

    try:
        await _flush_retrying_citekey(db, attempt)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise _conflict_from(exc) from None
    assert created is not None
    await webhooks.emit(workspace_id, "paper.created", [created.id])
    await request_enrichment([created.id])
    return created


_BIBTEX_HEAD = re.compile(r"(@(?!string\b)[A-Za-z]+\s*\{)[^,\s{}]*,", re.IGNORECASE)  # not an @string definition


def align_bibtex_key(bibtex: str, citekey: str) -> str:
    """Replace the citekey in the first entry head of ``bibtex`` (``@article{old,`` -> ``@article{new,``)."""
    key = re.sub(r"[^A-Za-z0-9_:.\-]", "", citekey) or "paper"
    return _BIBTEX_HEAD.sub(lambda m: f"{m.group(1)}{key},", bibtex, count=1)


async def stage_wishlist_paper(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    meta: PaperMetadata,
    citekey: str | None = None,
    bibtex: str | None = None,
    notes_md: str = "",
) -> Paper:
    """Add a wishlist paper (no PDF) and flush, without committing (file imports run many in one transaction).

    ``citekey`` is used when given (the caller has checked it is free), otherwise one is generated; a citekey
    collision with a concurrent request is retried with the next free key. An existing identifier raises
    ``IntegrityError``.
    """
    created: Paper | None = None
    attempts = 0

    async def attempt() -> None:
        nonlocal created, attempts
        attempts += 1
        key = citekey if (citekey and attempts == 1) else await unique_citekey(db, workspace_id, meta)
        created = Paper(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            created_by=user_id,
            citekey=key,
            bibtex=align_bibtex_key(bibtex, key) if bibtex else make_bibtex(meta, key),
            status=PaperStatus.wishlist,
            has_pdf=False,
            notes_md=notes_md,
            **_new_paper_fields(meta),
        )
        db.add(created)
        await db.flush()

    await _flush_retrying_citekey(db, attempt)
    assert created is not None
    return created


_SAFE_NAME = re.compile(r"[^A-Za-z0-9._ -]+")


def safe_original_name(name: str | None, default: str = "upload.pdf") -> str:
    base = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    base = _SAFE_NAME.sub("_", base).strip(" .")[:200]
    return base or default
