from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.paper import PaperDetail, RetractionNotice, RetractionNoticeKind, RetractionStatus

__all__ = [
    "RetractionCheckReason",
    "RetractionCheckResult",
    "RetractionNotice",
    "RetractionNoticeKind",
    "RetractionStatus",
]

RetractionCheckReason = Literal["unknown_doi", "lookup_failed", "timeout"]


class RetractionCheckResult(BaseModel):
    outcome: Literal["checked", "not_found", "failed"]
    status: RetractionStatus | None = None
    notices: list[RetractionNotice] = Field(default_factory=list)
    checked_at: datetime | None = None
    reason: RetractionCheckReason | None = None
    paper: PaperDetail | None = None
