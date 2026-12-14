"""Schemas for web page snapshot attachments (``specs/web-snapshot.md``)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator


class WebSnapshotCreate(BaseModel):
    url: str = Field(min_length=1, max_length=2000)

    @field_validator("url")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("url must not be empty")
        return v


class WebSnapshot(BaseModel):
    id: uuid.UUID
    url: str
    final_url: str
    title: str | None = None
    content_type: str
    size: int
    sha256: str
    captured_at: datetime
