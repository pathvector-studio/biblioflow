"""Tests for citation extraction from References/Bibliography and GET /api/v1/papers/{paper_id}/citations."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

import pytest

from app.models.paper import IdentifierType, Paper, PaperStatus
from app.models.paper_citation import PaperCitation
from app.services.citations import extract_reference_identifiers, sync_paper_citations


@dataclass
class _Chunk:
    section: str | None
    text: str


def test_extract_reference_identifiers_parses_and_dedupes():
    chunks = [
        _Chunk(
            "Introduction",
            "See doi:10.9999/should-be-ignored and arXiv:2301.00001.",
        ),
        _Chunk(
            "References",
            (
                "[1] Foo, doi:10.1145/3651890.\n"
                "[2] Bar, https://doi.org/10.1145/3651890.\n"
                "[3] Baz, arXiv:2405.12345v2 and https://arxiv.org/abs/2302.09999.\n"
                "[4] Qux, https://doi.org/10.48550/arXiv.2401.11111.\n"
                "[5] Self, 10.1000/self-doi and arXiv:2405.00001.\n"
            ),
        ),
        _Chunk(
            "Bibliography",
            "Extra: 10.5555/extra-bib.",
        ),
    ]
    dois, arxiv_ids = extract_reference_identifiers(
        chunks, exclude_doi="10.1000/self-doi", exclude_arxiv_id="2405.00001"
    )
    assert dois == ["10.1145/3651890", "10.5555/extra-bib"]
    assert arxiv_ids == ["2405.12345", "2302.09999", "2401.11111"]


async def _make_paper(db, workspace_id, *, title: str, doi: str | None = None, arxiv_id: str | None = None) -> Paper:
    p = Paper(
        workspace_id=workspace_id,
        identifier=doi or arxiv_id or f"BF-{uuid.uuid4().hex[:8]}",
        identifier_type=IdentifierType.doi if doi else (IdentifierType.arxiv if arxiv_id else IdentifierType.internal),
        citekey=f"key_{uuid.uuid4().hex[:8]}",
        title=title,
        authors=[],
        doi=doi,
        arxiv_id=arxiv_id,
        status=PaperStatus.unread,
        has_pdf=False,
    )
    db.add(p)
    await db.flush()
    return p


@pytest.mark.asyncio
async def test_sync_and_list_citations_workspace_and_trash(client, db_session, user_with_workspace, other_user_with_workspace):
    _, ws = user_with_workspace
    _, other_ws = other_user_with_workspace

    p_src = await _make_paper(db_session, ws.id, title="Source Paper", doi="10.1000/src")
    p_ref = await _make_paper(db_session, ws.id, title="Cited Paper", doi="10.1000/ref")
    p_arxiv = await _make_paper(db_session, ws.id, title="Arxiv Paper", arxiv_id="2405.12345")
    p_trashed = await _make_paper(db_session, ws.id, title="Trashed Paper", doi="10.1000/trashed")
    p_trashed.deleted_at = datetime.now(timezone.utc)
    await _make_paper(db_session, other_ws.id, title="Other WS Paper", doi="10.1000/other")
    await db_session.commit()

    chunks = [
        _Chunk(
            "References",
            "10.1000/ref, arXiv:2405.12345, 10.1000/trashed, 10.1000/other, 10.1000/external-only",
        )
    ]
    count = await sync_paper_citations(db_session, p_src, chunks)
    await db_session.commit()
    assert count == 5

    resp = await client.get(f"/api/v1/papers/{p_src.id}/citations")
    assert resp.status_code == 200
    data = resp.json()
    ref_ids = [r["id"] for r in data["references"]]
    assert ref_ids == sorted([str(p_arxiv.id), str(p_ref.id)], key=lambda x: ("Arxiv Paper" if x == str(p_arxiv.id) else "Cited Paper").lower())
    assert data["cited_by"] == []

    resp_ref = await client.get(f"/api/v1/papers/{p_ref.id}/citations")
    assert resp_ref.status_code == 200
    assert [r["id"] for r in resp_ref.json()["cited_by"]] == [str(p_src.id)]

    # Other workspace paper cannot be accessed
    other_papers = (await db_session.execute(
        Paper.__table__.select().where(Paper.workspace_id == other_ws.id)
    )).all()
    resp_other = await client.get(f"/api/v1/papers/{other_papers[0].id}/citations")
    assert resp_other.status_code == 404
