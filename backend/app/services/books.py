"""Book metadata from an ISBN via the Open Library Books API (``specs/book-isbn.md``).

Only called when a user presses the lookup button and ``BOOK_LOOKUP_ENABLED`` is on. Registering a book never
contacts anyone: the user sends the values they checked to ``POST /books``.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

import httpx

from app.core.net import USER_AGENT, BlockedDestination, safe_client, safe_get_json
from app.schemas.book import BookLookupResult, BookMetadata
from app.schemas.metadata import Author, UpstreamError
from app.services.metadata.isbn import isbn10_of
from app.services.metadata.names import clean, split_name

logger = logging.getLogger("biblioflow.books")

OPENLIBRARY_HOST = "openlibrary.org"
OPENLIBRARY_BOOKS_URL = f"https://{OPENLIBRARY_HOST}/api/books"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
TOTAL_TIMEOUT = 15.0
MAX_AUTHORS = 100
_YEAR = re.compile(r"(?<!\d)([12]\d{3})(?!\d)")
# Han, kana, hangul: names written family-first without spaces, so they are not split.
_CJK = re.compile(r"[぀-ヿ㐀-䶿一-鿿가-힯豈-﫿]")


def lookup_client() -> httpx.AsyncClient:
    # The plain BiblioFlow User-Agent: CROSSREF_MAILTO is consent for CrossRef only, not for Open Library.
    return safe_client(allowed_hosts={OPENLIBRARY_HOST}, headers={"User-Agent": USER_AGENT})


def _author(name: Any) -> Author | None:
    if not isinstance(name, str):
        return None
    name = clean(name)
    if not name:
        return None
    if _CJK.search(name):
        return Author(family=name[:200])
    return split_name(name)


def _record_to_book(isbn13: str, rec: dict[str, Any]) -> BookMetadata | None:
    title = clean(rec.get("title") if isinstance(rec.get("title"), str) else "")
    if not title:
        return None
    subtitle = clean(rec.get("subtitle") if isinstance(rec.get("subtitle"), str) else "")
    if subtitle:
        title = f"{title}: {subtitle}"
    authors: list[Author] = []
    for a in rec.get("authors") or []:
        author = _author(a.get("name")) if isinstance(a, dict) else None
        if author is not None:
            authors.append(author)
        if len(authors) >= MAX_AUTHORS:
            break
    publisher = None
    for p in rec.get("publishers") or []:
        name = clean(p.get("name")) if isinstance(p, dict) and isinstance(p.get("name"), str) else ""
        if name:
            publisher = name[:500]
            break
    year = None
    date = rec.get("publish_date")
    if isinstance(date, str):
        m = _YEAR.search(date)
        if m:
            year = int(m.group(1))
    return BookMetadata(isbn=isbn13, title=title[:1000], authors=authors, year=year, publisher=publisher)


async def _query(client: httpx.AsyncClient, isbn13: str) -> BookMetadata | None:
    keys = [f"ISBN:{isbn13}"]
    isbn10 = isbn10_of(isbn13)
    if isbn10:
        keys.append(f"ISBN:{isbn10}")
    data = await safe_get_json(
        client,
        OPENLIBRARY_BOOKS_URL,
        max_bytes=MAX_RESPONSE_BYTES,
        params={"bibkeys": ",".join(keys), "format": "json", "jscmd": "data"},
    )
    if not isinstance(data, dict):
        raise UpstreamError("unexpected Open Library response")
    for key in keys:
        rec = data.get(key)
        if isinstance(rec, dict):
            book = _record_to_book(isbn13, rec)
            if book is not None:
                return book
    return None


async def lookup_isbn(isbn13: str, *, client_factory=lookup_client) -> BookLookupResult:
    """One Open Library request for a normalized ISBN-13. Failures come back as ``outcome="failed"``."""
    try:
        async with client_factory() as client:
            book = await asyncio.wait_for(_query(client, isbn13), TOTAL_TIMEOUT)
    except BlockedDestination:
        result = BookLookupResult(outcome="failed", reason="blocked", isbn=isbn13)
    except TimeoutError:
        result = BookLookupResult(outcome="failed", reason="timeout", isbn=isbn13)
    except (UpstreamError, httpx.HTTPError, ValueError):
        result = BookLookupResult(outcome="failed", reason="lookup_failed", isbn=isbn13)
    else:
        result = (
            BookLookupResult(outcome="found", isbn=isbn13, book=book)
            if book is not None
            else BookLookupResult(outcome="not_found", isbn=isbn13)
        )
    logger.info("book lookup: %s%s", result.outcome, f" ({result.reason})" if result.reason else "")
    return result
