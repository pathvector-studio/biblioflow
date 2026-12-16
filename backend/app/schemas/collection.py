import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.schemas.paper import reject_nul


def _clean_name(v: object) -> object:
    """Strip before the length check so a blank name is a 422, not an empty collection name."""
    return reject_nul(v.strip()) if isinstance(v, str) else v


class CollectionOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    parent_id: uuid.UUID | None
    paper_count: int
    created_at: datetime
    updated_at: datetime


class CollectionCreate(BaseModel):
    workspace_id: uuid.UUID
    name: str = Field(min_length=1, max_length=200)
    parent_id: uuid.UUID | None = None

    _name = field_validator("name", mode="before")(_clean_name)


class CollectionPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    parent_id: uuid.UUID | None = None

    _name = field_validator("name", mode="before")(_clean_name)


class TagOut(BaseModel):
    id: uuid.UUID
    name: str
    color: str | None
    paper_count: int
