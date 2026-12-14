"""Schemas for EPUB attachments (``specs/epub.md``)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class EpubAttachment(BaseModel):
    id: uuid.UUID
    filename: str
    title: str | None = None
    authors: list[str] = Field(default_factory=list)
    isbn: str | None = None
    size: int
    sha256: str
    uploaded_at: datetime
