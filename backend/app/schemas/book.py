from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.models.paper import PaperStatus
from app.schemas.metadata import Author
from app.schemas.paper import _check_authors, _check_tags, reject_nul

BookLookupOutcome = Literal["found", "not_found", "failed"]
BookLookupReason = Literal["lookup_failed", "blocked", "timeout"]


class BookLookupStatus(BaseModel):
    enabled: bool
    problem: str | None  # why it is off (setting names only), or null


class BookLookupIn(BaseModel):
    isbn: str = Field(min_length=1, max_length=64)


class BookMetadata(BaseModel):
    isbn: str = Field(description="ISBN-13, digits only")
    title: str
    authors: list[Author] = Field(default_factory=list)
    year: int | None = None
    publisher: str | None = None
    source: Literal["openlibrary"] = "openlibrary"


class BookLookupResult(BaseModel):
    outcome: BookLookupOutcome
    reason: BookLookupReason | None = None  # set for failed
    isbn: str = Field(description="The requested ISBN normalized to ISBN-13")
    book: BookMetadata | None = None  # found only


class BookIn(BaseModel):
    """Register a book from values the user has checked. Never contacts anyone (lookup is a separate call)."""

    isbn: str = Field(min_length=1, max_length=64, description="ISBN-10 or ISBN-13 (hyphens allowed)")
    title: str = Field(min_length=1, max_length=1000)
    authors: list[Author] = Field(default_factory=list, max_length=500)
    year: int | None = Field(default=None, ge=1, le=9999)
    publisher: str | None = Field(default=None, max_length=500)
    status: PaperStatus = PaperStatus.unread
    workspace_id: uuid.UUID | None = None
    tags: list[str] = Field(default_factory=list)

    _tags = field_validator("tags")(_check_tags)
    _authors = field_validator("authors")(_check_authors)
    _no_nul = field_validator("isbn", "title", "publisher")(reject_nul)

    @field_validator("title")
    @classmethod
    def _strip_title(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("title is empty")
        return v

    @field_validator("publisher")
    @classmethod
    def _strip_publisher(cls, v: str | None) -> str | None:
        v = v.strip() if v is not None else None
        return v or None
