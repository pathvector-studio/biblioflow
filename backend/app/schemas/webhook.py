"""Webhook management API and the event payload (specs/plugin-system.md, stage 1)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.paper import reject_nul

# Event types a webhook can subscribe to. Removing one is a breaking change (scripts/openapi.py diffs `webhooks`).
EVENT_TYPES: tuple[str, ...] = (
    "paper.created",
    "paper.pdf_attached",
    "paper.indexed",
    "paper.trashed",
    "paper.restored",
    "paper.deleted",
    "import_job.finished",
)
TEST_EVENT = "webhook.test"  # sent only by POST .../test, to that one webhook; not subscribable
EVENT_VERSION = "1"

EventType = Literal[
    "paper.created",
    "paper.pdf_attached",
    "paper.indexed",
    "paper.trashed",
    "paper.restored",
    "paper.deleted",
    "import_job.finished",
]


class WebhookEvent(BaseModel):
    """The body of every delivery. Deliberately thin: no title, authors, text or notes. Fetch details with a PAT.

    Receivers must ignore event types and properties they do not know (new ones are added in minor versions)."""

    id: uuid.UUID = Field(description="Event id; the same on every retry (use it to drop duplicates)")
    type: Literal[
        "paper.created",
        "paper.pdf_attached",
        "paper.indexed",
        "paper.trashed",
        "paper.restored",
        "paper.deleted",
        "import_job.finished",
        "webhook.test",
    ]
    version: Literal["1"] = Field(description="Shape of this payload; raised only on a breaking change")
    occurred_at: datetime
    workspace_id: uuid.UUID
    subject_id: uuid.UUID = Field(
        description="The paper (paper.*), the import job (import_job.*) or the webhook itself (webhook.test)"
    )


class WebhookCreate(BaseModel):
    url: str = Field(min_length=1, max_length=2000, description="https only")
    description: str = Field(default="", max_length=200)
    events: list[EventType] = Field(default_factory=lambda: list(EVENT_TYPES), min_length=1)

    _no_nul = field_validator("description")(reject_nul)  # the URL is refused by httpx (invalid URL, 422)

    @field_validator("events")
    @classmethod
    def _dedupe(cls, v: list[str]) -> list[str]:
        return sorted(set(v))


class WebhookPatch(BaseModel):
    url: str | None = Field(default=None, min_length=1, max_length=2000)
    description: str | None = Field(default=None, max_length=200)
    events: list[EventType] | None = Field(default=None, min_length=1)
    enabled: bool | None = None

    _no_nul = field_validator("description")(reject_nul)

    @field_validator("events")
    @classmethod
    def _dedupe(cls, v: list[str] | None) -> list[str] | None:
        return sorted(set(v)) if v is not None else None


class WebhookOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    url_display: str = Field(description="Scheme, host and port only: the path and query may carry a token")
    description: str
    events: list[str]
    enabled: bool
    disabled_reason: Literal["failures"] | None
    consecutive_failures: int
    last_delivery_at: datetime | None
    last_delivery_ok: bool | None
    created_at: datetime
    updated_at: datetime


class WebhookWithSecret(WebhookOut):
    secret: str = Field(description="Shown only in this response (creation or rotation)")


class WebhookTestQueued(BaseModel):
    event_id: uuid.UUID


class WebhookDeliveryOut(BaseModel):
    id: uuid.UUID
    event_id: uuid.UUID
    event_type: str
    attempt: int
    host: str
    status_code: int | None
    outcome: Literal["success", "http_error", "timeout", "network_error", "blocked"]
    duration_ms: int
    created_at: datetime
