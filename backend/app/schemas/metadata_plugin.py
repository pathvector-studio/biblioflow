"""The metadata plugin protocol, version "1" (specs/plugin-stage2-metadata.md 2.2-2.4, stage 2 slice S1).

BiblioFlow (the worker) sends ``MetadataPluginRequest`` as the body of ``POST {base_url}/resolve`` and validates the
reply with ``MetadataPluginResponse``. The protocol lies outside ``/api/v1``: its JSON Schema snapshot is
``docs/api/plugin-protocol.json`` (``scripts/plugin_protocol.py``), compared with the previous release in CI.

Compatibility directions (specs/plugin-stage2-metadata.md 7):
- The request is read by plugins: removing a property, changing a type, making a property optional, removing a
  ``kind`` value or adding a required property breaks them. Plugins must ignore properties they do not know.
- The response is read by BiblioFlow: requiring a new property, narrowing a type or rejecting values accepted
  before breaks plugins. Accepting more is compatible.

The response is untrusted input. Anything a plugin may send beyond the declared fields (``query``, ``kind``,
``bibtex``, ``source``, ``identifier``, ``identifier_type``, ``item_type``, unknown keys) is ignored, not rejected,
so that a plugin may stream a ``LookupResult`` as it is.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.metadata import LookupKind
from app.services.metadata.identifiers import parse_query

PROTOCOL_VERSION = "1"
MAX_QUERY_LEN = 500  # app.services.metadata.resolver.MAX_QUERY_LEN
MAX_LIMIT = 20

# C0 control characters (NUL included). Abstracts may keep line breaks and tabs.
_CONTROL = re.compile(r"[\x00-\x1f]")
_CONTROL_EXCEPT_WHITESPACE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _reject_control(v: str | None) -> str | None:
    if v is not None and _CONTROL.search(v):
        raise ValueError("must not contain NUL or control characters")
    return v


class MetadataPluginRequest(BaseModel):
    """The body of ``POST {base_url}/resolve``. Plugins must ignore properties they do not know."""

    # BiblioFlow always sends every field, so the snapshot marks them all required (plugins may rely on them).
    model_config = ConfigDict(title="MetadataPluginRequest", json_schema_serialization_defaults_required=True)

    version: Literal["1"] = Field(default=PROTOCOL_VERSION, description="Protocol version")
    query: str = Field(min_length=1, max_length=MAX_QUERY_LEN, description="A DOI, an arXiv id or a title")
    kind: LookupKind = Field(description="What `query` is")
    limit: int = Field(default=1, ge=1, le=MAX_LIMIT, description="At most this many results are wanted")


class MetadataPluginAuthor(BaseModel):
    model_config = ConfigDict(extra="ignore", title="MetadataPluginAuthor")

    family: str = Field(min_length=1, max_length=200)
    given: str | None = Field(default=None, max_length=200)

    _no_control = field_validator("family", "given")(_reject_control)


class MetadataPluginResult(BaseModel):
    """One record. Only ``title`` is required; BiblioFlow fills only fields that are empty on the paper."""

    model_config = ConfigDict(extra="ignore", title="MetadataPluginResult")

    title: str = Field(min_length=1, max_length=1000)
    doi: str | None = Field(default=None, max_length=255, description="Normalized to lowercase without the resolver URL")
    arxiv_id: str | None = Field(default=None, max_length=64, description="Normalized without the version suffix")
    authors: list[MetadataPluginAuthor] = Field(default_factory=list, max_length=500)
    year: int | None = Field(default=None, ge=1, le=9999)
    venue: str | None = Field(default=None, max_length=500)
    publisher: str | None = Field(default=None, max_length=500)
    abstract: str | None = Field(default=None, max_length=50_000)

    _no_control = field_validator("title", "doi", "arxiv_id", "venue", "publisher")(_reject_control)

    @field_validator("abstract")
    @classmethod
    def _abstract_text(cls, v: str | None) -> str | None:
        if v is not None and _CONTROL_EXCEPT_WHITESPACE.search(v):
            raise ValueError("must not contain NUL or control characters other than line breaks and tabs")
        return v

    @field_validator("doi")
    @classmethod
    def _doi(cls, v: str | None) -> str | None:
        if v is None:
            return v
        parsed = parse_query(v)
        if parsed.kind != "doi":
            raise ValueError("not a DOI")
        return parsed.value

    @field_validator("arxiv_id")
    @classmethod
    def _arxiv_id(cls, v: str | None) -> str | None:
        if v is None:
            return v
        parsed = parse_query(v)
        if parsed.kind != "arxiv":
            raise ValueError("not an arXiv id")
        return parsed.value


class MetadataPluginResponse(BaseModel):
    """The body of a ``200`` reply to ``/resolve``. An empty ``results`` means "not found"; only the first is used."""

    model_config = ConfigDict(extra="ignore", title="MetadataPluginResponse")

    results: list[MetadataPluginResult]
