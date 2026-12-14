"""Books registered by ISBN (``specs/book-isbn.md``).

``POST /books/lookup`` asks Open Library (only when ``BOOK_LOOKUP_ENABLED`` is on and the user presses the button);
``POST /books`` stores the values the user checked and never contacts anyone.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Principal, require_scopes
from app.api.v1.papers import _detail, _rate_limit, _workspace
from app.core.config import get_settings
from app.core.errors import not_found
from app.core.ratelimit import enforce_rate_limit
from app.core.redis import get_redis
from app.core.security import SCOPE_READ_PAPERS, SCOPE_WRITE_PAPERS
from app.db.session import get_db
from app.models.paper import IdentifierType, ItemType
from app.models.workspace import WorkspaceRole
from app.schemas.book import BookIn, BookLookupIn, BookLookupResult, BookLookupStatus
from app.schemas.metadata import PaperMetadata
from app.schemas.paper import PaperDetail
from app.services import books, ingest
from app.services.metadata.isbn import normalize_isbn

router = APIRouter(prefix="/books", tags=["books"])

USER_RATE_LIMIT = 20  # per user and minute
INSTANCE_RATE_LIMIT = 60  # per instance and minute (politeness towards Open Library)

# Tests replace this with a factory returning a client backed by httpx.MockTransport.
_lookup_client_factory = books.lookup_client


def _isbn13(raw: str) -> str:
    isbn = normalize_isbn(raw)
    if isbn is None:
        raise HTTPException(status_code=422, detail="Invalid ISBN")
    return isbn


@router.get("/lookup/status", response_model=BookLookupStatus)
async def book_lookup_status(principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS))) -> BookLookupStatus:
    """Is the ISBN lookup on? Never contacts anyone. ``problem`` names settings only."""
    problem = get_settings().book_lookup_problem
    return BookLookupStatus(enabled=problem is None, problem=problem)


@router.post("/lookup", response_model=BookLookupResult)
async def lookup_book(
    body: BookLookupIn,
    principal: Principal = Depends(require_scopes(SCOPE_READ_PAPERS)),
) -> BookLookupResult:
    """Look an ISBN up in Open Library without saving anything. 404 when the feature is off, 422 for an invalid
    ISBN; otherwise 200 with ``outcome`` = ``found`` | ``not_found`` | ``failed`` (and a ``reason``)."""
    if get_settings().book_lookup_problem is not None:
        raise not_found()
    isbn = _isbn13(body.isbn)
    await _rate_limit(principal, "books_lookup", USER_RATE_LIMIT)
    await enforce_rate_limit(get_redis(), "openlibrary", ("instance",), INSTANCE_RATE_LIMIT)
    return await books.lookup_isbn(isbn, client_factory=_lookup_client_factory)


@router.post("", response_model=PaperDetail, status_code=201)
async def create_book(
    body: BookIn,
    principal: Principal = Depends(require_scopes(SCOPE_WRITE_PAPERS)),
    db: AsyncSession = Depends(get_db),
) -> PaperDetail:
    """Register a book from the given values (no network). 409 if the workspace already has this ISBN."""
    isbn = _isbn13(body.isbn)
    await _rate_limit(principal, "books_create", 30)
    ws = await _workspace(db, principal, body.workspace_id, WorkspaceRole.editor)
    meta = PaperMetadata(
        identifier=isbn,
        identifier_type=IdentifierType.isbn,
        title=body.title,
        authors=body.authors,
        year=body.year,
        publisher=body.publisher,
        item_type=ItemType.book,
        source="manual",
    )
    paper = await ingest.create_metadata_only(
        db, workspace=ws, user_id=principal.user.id, meta=meta, tags=body.tags, status=body.status
    )
    return await _detail(db, paper)
