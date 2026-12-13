from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from app.schemas.paper import PaperDetail

OaOutcome = Literal["attached", "not_found", "failed"]
OaReason = Literal[
    "unknown_doi",
    "not_open_access",
    "lookup_failed",
    "download_failed",
    "blocked",
    "too_large",
    "invalid_pdf",
    "timeout",
]


class OpenAccessStatus(BaseModel):
    enabled: bool
    problem: str | None  # why it is off (setting names only), or null


class OaSource(BaseModel):
    url: str
    host_type: str | None  # "publisher" | "repository" (as reported by Unpaywall)
    version: str | None  # "publishedVersion" | "acceptedVersion" | "submittedVersion"
    license: str | None


class OpenAccessResult(BaseModel):
    outcome: OaOutcome
    reason: OaReason | None = None  # set for not_found / failed
    attempts: int = 0  # PDF locations tried
    source: OaSource | None = None  # the location the PDF came from (attached only)
    paper: PaperDetail | None = None  # the paper with its PDF attached (attached only)
