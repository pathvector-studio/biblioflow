"""Extract and resolve citation edges from a paper's References/Bibliography chunks."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import delete, insert, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.paper import Paper
from app.models.paper_citation import PaperCitation
from app.services.chunking import _REFERENCES, _heading_key
from app.services.metadata import identifiers

_ARXIV_URL = re.compile(
    r"https?://(?:www\.|export\.)?arxiv\.org/(?:abs|pdf)/([A-Za-z\-]+(?:\.[A-Za-z]{2})?/\d{7}|\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?",
    re.IGNORECASE,
)


def is_references_section(section: str | None) -> bool:
    """Return True if ``section`` is a References / Bibliography heading."""
    if not section:
        return False
    return _heading_key(section) in _REFERENCES


def extract_reference_identifiers(
    chunks: Sequence[Any],
    *,
    exclude_doi: str | None = None,
    exclude_arxiv_id: str | None = None,
) -> tuple[list[str], list[str]]:
    """Return deduplicated ``(dois, arxiv_ids)`` found in References/Bibliography chunks."""
    seen_dois: dict[str, None] = {}
    seen_arxiv: dict[str, None] = {}
    own_doi = identifiers._norm_doi(exclude_doi) if exclude_doi else None
    own_arxiv = identifiers._norm_arxiv(exclude_arxiv_id) if exclude_arxiv_id else None

    for chunk in chunks:
        if not is_references_section(getattr(chunk, "section", None)):
            continue
        raw_text = getattr(chunk, "text", None) or ""
        if not raw_text:
            continue
        text = identifiers.compact_letter_spacing(raw_text)

        for m in identifiers._ARXIV_STAMP.finditer(text):
            aid = identifiers._norm_arxiv(m.group(1))
            if aid and aid != own_arxiv:
                seen_arxiv.setdefault(aid, None)

        for m in _ARXIV_URL.finditer(text):
            aid = identifiers._norm_arxiv(m.group(1))
            if aid and aid != own_arxiv:
                seen_arxiv.setdefault(aid, None)

        for pattern in (identifiers._DOI_PREFIXED, identifiers._DOI_BARE):
            for m in pattern.finditer(text):
                doi = identifiers._norm_doi(m.group(1))
                if not doi:
                    continue
                if doi.startswith(identifiers._ARXIV_DOI_PREFIX):
                    aid_match = identifiers._ARXIV_FULL.match(doi[len(identifiers._ARXIV_DOI_PREFIX) :])
                    if aid_match:
                        aid = identifiers._norm_arxiv(aid_match.group(1))
                        if aid and aid != own_arxiv:
                            seen_arxiv.setdefault(aid, None)
                    continue
                if doi != own_doi:
                    seen_dois.setdefault(doi, None)

    return list(seen_dois), list(seen_arxiv)


async def sync_paper_citations(db: AsyncSession, paper: Paper, chunks: Sequence[Any]) -> int:
    """Replace ``paper``'s extracted citation edges and resolve targets within the same workspace."""
    await db.execute(delete(PaperCitation).where(PaperCitation.source_paper_id == paper.id))
    dois, arxiv_ids = extract_reference_identifiers(
        chunks, exclude_doi=paper.doi, exclude_arxiv_id=paper.arxiv_id
    )
    if not dois and not arxiv_ids:
        return 0

    conditions = []
    if dois:
        conditions.append(Paper.doi.in_(dois))
    if arxiv_ids:
        conditions.append(Paper.arxiv_id.in_(arxiv_ids))

    stmt = select(Paper.id, Paper.doi, Paper.arxiv_id).where(
        Paper.workspace_id == paper.workspace_id,
        Paper.deleted_at.is_(None),
        Paper.id != paper.id,
        or_(*conditions),
    )
    by_doi: dict[str, uuid.UUID] = {}
    by_arxiv: dict[str, uuid.UUID] = {}
    for pid, p_doi, p_arxiv in (await db.execute(stmt)).all():
        if p_doi:
            by_doi.setdefault(p_doi.lower(), pid)
        if p_arxiv:
            by_arxiv.setdefault(p_arxiv, pid)

    rows: list[dict[str, Any]] = []
    for doi in dois:
        rows.append(
            {
                "workspace_id": paper.workspace_id,
                "source_paper_id": paper.id,
                "target_paper_id": by_doi.get(doi),
                "target_doi": doi[:255],
                "target_arxiv_id": None,
            }
        )
    for aid in arxiv_ids:
        rows.append(
            {
                "workspace_id": paper.workspace_id,
                "source_paper_id": paper.id,
                "target_paper_id": by_arxiv.get(aid),
                "target_doi": None,
                "target_arxiv_id": aid[:64],
            }
        )

    for start in range(0, len(rows), 500):
        await db.execute(insert(PaperCitation), rows[start : start + 500])
    return len(rows)
