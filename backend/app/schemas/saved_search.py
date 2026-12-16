import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.paper import PaperStatus
from app.schemas.paper import reject_nul


class SavedSearchCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    # The same filters as GET /papers/light (pass them back unchanged to re-run the search).
    q: str | None = Field(default=None, max_length=200)
    tag: str | None = Field(default=None, max_length=100)
    collection_id: uuid.UUID | None = None
    year: int | None = Field(default=None, ge=1, le=9999)
    status: PaperStatus | None = None

    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, v: object) -> object:
        return v.strip() if isinstance(v, str) else v

    @field_validator("q", "tag", mode="before")
    @classmethod
    def _blank_to_none(cls, v: object) -> object:
        if isinstance(v, str):
            return v.strip() or None
        return v

    _no_nul = field_validator("name", "q", "tag")(reject_nul)

    @model_validator(mode="after")
    def _has_condition(self) -> "SavedSearchCreate":
        if all(v is None for v in (self.q, self.tag, self.collection_id, self.year, self.status)):
            raise ValueError("A saved search needs at least one condition")
        return self


class SavedSearchOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    q: str | None
    tag: str | None
    collection_id: uuid.UUID | None
    year: int | None
    status: PaperStatus | None
    created_at: datetime
