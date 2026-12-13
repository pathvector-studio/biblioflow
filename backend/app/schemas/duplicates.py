from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.paper import PaperStatus
from app.schemas.metadata import Author
from app.schemas.paper import PaperDetail

DuplicateReason = Literal["doi", "arxiv", "file", "title_year"]
MergePdfOutcome = Literal["none", "kept_primary", "moved_from_duplicate", "discarded_duplicate"]


class DuplicatePaper(BaseModel):
    id: uuid.UUID
    identifier: str
    citekey: str | None
    title: str
    authors: list[Author]
    year: int | None
    venue: str | None
    doi: str | None
    arxiv_id: str | None
    status: PaperStatus
    has_pdf: bool
    file_sha256: str | None
    page_count: int | None
    tags: list[str]
    annotation_count: int
    notes_length: int
    created_at: datetime


class DuplicateGroup(BaseModel):
    reasons: list[DuplicateReason]
    papers: list[DuplicatePaper]


class DuplicateGroups(BaseModel):
    workspace_id: uuid.UUID
    groups: list[DuplicateGroup]
    truncated: bool


class MergeIn(BaseModel):
    primary_id: uuid.UUID = Field(description="The paper that is kept")
    duplicate_id: uuid.UUID = Field(description="The paper whose data moves to the primary; it is then deleted")
    discard_duplicate_pdf: bool = Field(
        False, description="Required when both papers have different PDFs: drop the duplicate's PDF and annotations"
    )


class MergeOut(BaseModel):
    paper: PaperDetail
    merged_id: uuid.UUID
    pdf: MergePdfOutcome
    annotations_moved: int
    annotations_discarded: int
    conversations_moved: int
