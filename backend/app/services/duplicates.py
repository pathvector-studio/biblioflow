"""Duplicate detection within a workspace and the explicit merge of one paper into another."""

from __future__ import annotations

import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import cast, delete, func, select, update
from sqlalchemy.dialects.postgresql import JSONB, insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.annotation import Annotation
from app.models.chat import ChatConversation, ChatMessage
from app.models.chunk import PaperChunk
from app.models.collection import paper_collections
from app.models.paper import IdentifierType, Paper, PaperStatus
from app.models.paper_relation import PaperRelation
from app.models.tag import Tag, paper_tags
from app.services import ingest
from app.services.ingest import IngestError
from app.services.metadata import identifiers

logger = logging.getLogger("biblioflow.duplicates")

Reason = Literal["doi", "arxiv", "file", "title_year"]
REASON_ORDER: tuple[Reason, ...] = ("doi", "arxiv", "file", "title_year")
MAX_GROUPS = 200
TITLE_MIN_WORDS = 4
TITLE_MIN_CHARS = 20
MAX_NOTES_CHARS = 500_000
NOTES_SEPARATOR = "\n\n---\n\n"
STATUS_RANK = {PaperStatus.wishlist: 0, PaperStatus.unread: 1, PaperStatus.reading: 2, PaperStatus.read: 3}
FILL_FIELDS = ("doi", "arxiv_id", "year", "venue", "abstract", "authors")


# ------------------------------------------------------------------ normalization
def _id_key(raw: str | None) -> tuple[Reason, str] | None:
    """``("doi", ...)`` / ``("arxiv", ...)`` for a DOI or arXiv id (an arXiv DOI counts as the arXiv id)."""
    if not raw or not raw.strip():
        return None
    parsed = identifiers.parse_query(raw)
    if parsed.kind == "doi":
        return ("doi", parsed.value.lower())
    if parsed.kind == "arxiv":
        return ("arxiv", parsed.value.lower())
    return None


def normalize_title(title: str) -> str:
    text = unicodedata.normalize("NFKC", title or "").casefold()
    return " ".join(re.sub(r"[\W_]+", " ", text).split())


def _title_key(title: str, year: int | None) -> str | None:
    if year is None:
        return None
    norm = normalize_title(title)
    if len(norm.split()) < TITLE_MIN_WORDS and len(norm.replace(" ", "")) < TITLE_MIN_CHARS:
        return None
    return f"{year}:{norm}"


@dataclass(frozen=True)
class _Row:
    id: uuid.UUID
    identifier: str
    identifier_type: IdentifierType
    doi: str | None
    arxiv_id: str | None
    title: str
    year: int | None
    has_pdf: bool
    file_sha256: str | None


def _keys(row: _Row) -> list[tuple[Reason, str]]:
    keys: list[tuple[Reason, str]] = []
    raw_ids = [row.doi, row.arxiv_id]
    if row.identifier_type in (IdentifierType.doi, IdentifierType.arxiv):
        raw_ids.append(row.identifier)
    for raw in raw_ids:
        k = _id_key(raw)
        if k is not None and k not in keys:
            keys.append(k)
    if row.has_pdf and row.file_sha256:
        keys.append(("file", row.file_sha256.lower()))
    tk = _title_key(row.title, row.year)
    if tk is not None:
        keys.append(("title_year", tk))
    return keys


def group_duplicates(rows: list[_Row]) -> list[tuple[list[uuid.UUID], list[Reason]]]:
    """Connected components over "shares a key"; ids keep the input order (callers pass oldest first)."""
    parent: dict[uuid.UUID, uuid.UUID] = {r.id: r.id for r in rows}

    def find(x: uuid.UUID) -> uuid.UUID:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    first_by_key: dict[tuple[Reason, str], uuid.UUID] = {}
    edge_reasons: list[tuple[uuid.UUID, Reason]] = []
    for r in rows:
        for key in _keys(r):
            other = first_by_key.setdefault(key, r.id)
            if other != r.id:
                parent[find(r.id)] = find(other)
                edge_reasons.append((r.id, key[0]))

    members: dict[uuid.UUID, list[uuid.UUID]] = {}
    for r in rows:
        members.setdefault(find(r.id), []).append(r.id)
    reasons: dict[uuid.UUID, set[Reason]] = {}
    for pid, reason in edge_reasons:
        reasons.setdefault(find(pid), set()).add(reason)
    return [
        (ids, [x for x in REASON_ORDER if x in reasons.get(root, set())])
        for root, ids in members.items()
        if len(ids) > 1
    ]


async def find_duplicate_groups(
    db: AsyncSession, workspace_id: uuid.UUID
) -> tuple[list[tuple[list[uuid.UUID], list[Reason]]], bool]:
    result = await db.execute(
        select(
            Paper.id, Paper.identifier, Paper.identifier_type, Paper.doi, Paper.arxiv_id, Paper.title, Paper.year,
            Paper.has_pdf, Paper.file_sha256,
        )
        .where(Paper.workspace_id == workspace_id, Paper.deleted_at.is_(None))
        .order_by(Paper.created_at, Paper.id)
    )
    rows = [_Row(**r._mapping) for r in result.all()]
    groups = group_duplicates(rows)
    return groups[:MAX_GROUPS], len(groups) > MAX_GROUPS


# ------------------------------------------------------------------ merge
PdfOutcome = Literal["none", "kept_primary", "moved_from_duplicate", "discarded_duplicate"]


@dataclass
class MergeResult:
    primary: Paper
    pdf: PdfOutcome
    annotations_moved: int
    annotations_discarded: int
    conversations_moved: int
    orphaned_file: str | None  # relative path to unlink after the commit


async def _lock_pair(db: AsyncSession, a: uuid.UUID, b: uuid.UUID) -> dict[uuid.UUID, Paper]:
    rows = (
        await db.execute(
            select(Paper)
            .where(Paper.id.in_([a, b]), Paper.deleted_at.is_(None))
            .order_by(Paper.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalars()
    return {p.id: p for p in rows}


def _merged_notes(primary: str, duplicate: str) -> str:
    if not duplicate.strip() or duplicate.strip() in primary:
        return primary
    if not primary.strip():
        return duplicate
    return primary + NOTES_SEPARATOR + duplicate


async def merge_papers(
    db: AsyncSession, *, primary_id: uuid.UUID, duplicate_id: uuid.UUID, discard_duplicate_pdf: bool, user_id: uuid.UUID
) -> MergeResult:
    """Move the duplicate's data onto the primary and delete the duplicate, in the caller's transaction.

    The caller has checked editor access to both papers and that they share a workspace. Nothing is
    committed here; on ``IngestError`` the caller rolls back.
    """
    locked = await _lock_pair(db, primary_id, duplicate_id)
    primary, dup = locked.get(primary_id), locked.get(duplicate_id)
    if primary is None or dup is None:
        raise IngestError(404, "Not found")  # deleted concurrently
    if primary.workspace_id != dup.workspace_id:
        raise IngestError(422, "Papers must be in the same workspace")

    # --- PDF and chunks
    orphan_candidate: str | None = None
    move_annotations = True
    if not dup.has_pdf:
        pdf: PdfOutcome = "kept_primary" if primary.has_pdf else "none"
    elif not primary.has_pdf:
        pdf = "moved_from_duplicate"
        await db.execute(delete(PaperChunk).where(PaperChunk.paper_id == primary.id))
        await db.execute(update(PaperChunk).where(PaperChunk.paper_id == dup.id).values(paper_id=primary.id))
        for name in ("has_pdf", "relative_file_path", "file_sha256", "file_size", "page_count", "index_status"):
            setattr(primary, name, getattr(dup, name))
    elif primary.file_sha256 and primary.file_sha256 == dup.file_sha256:
        pdf = "kept_primary"
        orphan_candidate = dup.relative_file_path
    elif not discard_duplicate_pdf:
        raise IngestError(409, "pdf_conflict")
    else:
        pdf = "discarded_duplicate"
        orphan_candidate = dup.relative_file_path
        move_annotations = False

    # --- annotations
    n_dup_annotations = (
        await db.execute(select(func.count()).select_from(Annotation).where(Annotation.paper_id == dup.id))
    ).scalar_one()
    if move_annotations and n_dup_annotations:
        await db.execute(update(Annotation).where(Annotation.paper_id == dup.id).values(paper_id=primary.id))
    moved = n_dup_annotations if move_annotations else 0
    discarded = 0 if move_annotations else n_dup_annotations

    # --- tags and collections (union)
    tag_rows = (
        await db.execute(
            select(paper_tags.c.tag_id)
            .join(Tag, Tag.id == paper_tags.c.tag_id)
            .where(paper_tags.c.paper_id == dup.id, Tag.workspace_id == primary.workspace_id)
        )
    ).scalars().all()
    if tag_rows:
        await db.execute(
            pg_insert(paper_tags).values([{"paper_id": primary.id, "tag_id": t} for t in tag_rows]).on_conflict_do_nothing()
        )
    coll_rows = (
        await db.execute(select(paper_collections.c.collection_id).where(paper_collections.c.paper_id == dup.id))
    ).scalars().all()
    if coll_rows:
        await db.execute(
            pg_insert(paper_collections)
            .values([{"paper_id": primary.id, "collection_id": c} for c in coll_rows])
            .on_conflict_do_nothing()
        )

    # --- related-paper links (union; the primary-duplicate link would point at itself, so it is dropped)
    links = (
        await db.execute(
            select(PaperRelation.paper_a_id, PaperRelation.paper_b_id, PaperRelation.created_by).where(
                (PaperRelation.paper_a_id == dup.id) | (PaperRelation.paper_b_id == dup.id)
            )
        )
    ).all()
    others = {(b if a == dup.id else a): by for a, b, by in links}
    others.pop(primary.id, None)
    if others:
        await db.execute(
            pg_insert(PaperRelation)
            .values(
                [
                    {"paper_a_id": min(primary.id, o), "paper_b_id": max(primary.id, o), "created_by": by}
                    for o, by in others.items()
                ]
            )
            .on_conflict_do_nothing()
        )

    # --- notes, status, empty bibliographic fields
    notes = _merged_notes(primary.notes_md or "", dup.notes_md or "")
    if len(notes) > MAX_NOTES_CHARS:
        raise IngestError(422, "Notes would exceed the size limit")
    primary.notes_md = notes
    if STATUS_RANK[dup.status] > STATUS_RANK[primary.status]:
        primary.status = dup.status
    filled = False
    for name in FILL_FIELDS:
        current, other = getattr(primary, name), getattr(dup, name)
        if current in (None, "", []) and other not in (None, "", []):
            setattr(primary, name, other)
            filled = True
    if filled:
        ingest.regenerate_bibtex(primary)

    # --- chat: conversations and citations
    conversations = (
        await db.execute(
            update(ChatConversation)
            .where(ChatConversation.paper_id == dup.id)
            .values(paper_id=primary.id)
            .returning(ChatConversation.id)
        )
    ).scalars().all()
    dup_str, primary_str = str(dup.id), str(primary.id)
    messages = (
        await db.execute(
            select(ChatMessage).where(ChatMessage.citations.op("@>")(cast([{"paper_id": dup_str}], JSONB)))
        )
    ).scalars()
    for msg in messages:
        msg.citations = [_rewrite_citation(c, dup_str, primary_str) for c in msg.citations]

    # --- delete the duplicate (its remaining chunks, links and annotations cascade)
    dup_rel = orphan_candidate
    dup_ws = dup.workspace_id
    await db.delete(dup)
    await db.flush()
    orphaned: str | None = None
    if dup_rel and dup_rel != primary.relative_file_path:
        still_used = (await db.execute(select(Paper.id).where(Paper.relative_file_path == dup_rel).limit(1))).first()
        orphaned = None if still_used else dup_rel
    logger.info(
        "merged paper %s into %s (workspace %s, user %s, pdf=%s)", duplicate_id, primary_id, dup_ws, user_id, pdf
    )
    return MergeResult(
        primary=primary,
        pdf=pdf,
        annotations_moved=moved,
        annotations_discarded=discarded,
        conversations_moved=len(conversations),
        orphaned_file=orphaned,
    )


def _rewrite_citation(c: Any, old: str, new: str) -> Any:
    if isinstance(c, dict) and c.get("paper_id") == old:
        return {**c, "paper_id": new}
    return c
