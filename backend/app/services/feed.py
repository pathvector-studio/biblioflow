"""Workspace Atom 1.0 / RSS 2.0 feed renderer (stdlib only, no network)."""

from __future__ import annotations

import re
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import format_datetime
from typing import Any, Literal

ATOM_NS = "http://www.w3.org/2005/Atom"

FORMATS: dict[Literal["atom", "rss"], str] = {
    "atom": "application/atom+xml",
    "rss": "application/rss+xml",
}

# XML 1.0 forbids C0 control characters other than HT (\x09), LF (\x0a) and CR (\x0d), plus \ufffe and \uffff.
_XML_INVALID_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


@dataclass(frozen=True)
class FeedItem:
    id: uuid.UUID
    title: str
    authors: tuple[str, ...]
    year: int | None
    venue: str | None
    identifier: str
    abstract: str | None
    tags: tuple[str, ...]
    created_at: datetime
    updated_at: datetime


def sanitize_xml_text(value: str) -> str:
    """Strip characters that are illegal in XML 1.0 documents."""
    return _XML_INVALID_RE.sub("", value)


def format_authors(raw: Sequence[Any] | None) -> tuple[str, ...]:
    names: list[str] = []
    for entry in raw or ():
        if isinstance(entry, dict):
            family = sanitize_xml_text(str(entry.get("family") or "")).strip()
            given = sanitize_xml_text(str(entry.get("given") or "")).strip()
        else:
            family = sanitize_xml_text(str(getattr(entry, "family", "") or "")).strip()
            given = sanitize_xml_text(str(getattr(entry, "given", "") or "")).strip()
        # Sanitize before stripping so control-only names are dropped (like tags), not emitted as an empty <name/>.
        name = f"{given} {family}".strip() if given else family
        if name:
            names.append(name)
    return tuple(names)


def _utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _rfc3339(dt: datetime) -> str:
    return _utc(dt).strftime("%Y-%m-%dT%H:%M:%SZ")


def _rfc2822(dt: datetime) -> str:
    return format_datetime(_utc(dt), usegmt=True)


def _summary_text(item: FeedItem) -> str:
    meta_parts: list[str] = []
    if item.authors:
        authors_clean = ", ".join(a for a in (sanitize_xml_text(x).strip() for x in item.authors) if a)
        if authors_clean:
            meta_parts.append(authors_clean)
    if item.year is not None:
        meta_parts.append(str(item.year))
    if item.venue:
        venue = sanitize_xml_text(item.venue).strip()
        if venue:
            meta_parts.append(venue)
    if item.identifier:
        ident = sanitize_xml_text(item.identifier).strip()
        if ident:
            meta_parts.append(ident)
    header = " · ".join(meta_parts)
    abstract = sanitize_xml_text(item.abstract).strip() if item.abstract else ""
    if header and abstract:
        return f"{header}\n\n{abstract}"
    return abstract or header


def _feed_updated(items: Sequence[FeedItem], workspace_updated_at: datetime) -> datetime:
    if not items:
        return _utc(workspace_updated_at)
    return max(_utc(max(item.created_at, item.updated_at)) for item in items)


def _render_atom(
    *,
    workspace_id: uuid.UUID,
    workspace_name: str,
    workspace_updated_at: datetime,
    items: Sequence[FeedItem],
    base_url: str,
    self_url: str,
) -> bytes:
    ws_name = sanitize_xml_text(workspace_name)
    root = ET.Element("feed", {"xmlns": ATOM_NS})
    ET.SubElement(root, "id").text = f"urn:uuid:{workspace_id}"
    ET.SubElement(root, "title").text = f"BiblioFlow — {ws_name}"
    ET.SubElement(root, "updated").text = _rfc3339(_feed_updated(items, workspace_updated_at))
    ET.SubElement(root, "link", {"rel": "self", "type": FORMATS["atom"], "href": sanitize_xml_text(self_url)})
    ET.SubElement(root, "link", {"rel": "alternate", "type": "text/html", "href": f"{sanitize_xml_text(base_url)}/"})
    ET.SubElement(root, "generator").text = "BiblioFlow"

    for item in items:
        entry = ET.SubElement(root, "entry")
        ET.SubElement(entry, "id").text = f"urn:uuid:{item.id}"
        ET.SubElement(entry, "title").text = sanitize_xml_text(item.title)
        ET.SubElement(
            entry,
            "link",
            {"rel": "alternate", "type": "text/html", "href": f"{sanitize_xml_text(base_url)}/papers/{item.id}"},
        )
        ET.SubElement(entry, "published").text = _rfc3339(item.created_at)
        ET.SubElement(entry, "updated").text = _rfc3339(item.updated_at)
        for author in item.authors:
            author_el = ET.SubElement(entry, "author")
            ET.SubElement(author_el, "name").text = sanitize_xml_text(author)
        for tag in item.tags:
            clean_tag = sanitize_xml_text(tag)
            if clean_tag:
                ET.SubElement(entry, "category", {"term": clean_tag})
        summary = _summary_text(item)
        if summary:
            ET.SubElement(entry, "summary", {"type": "text"}).text = summary

    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _render_rss(
    *,
    workspace_id: uuid.UUID,
    workspace_name: str,
    workspace_updated_at: datetime,
    items: Sequence[FeedItem],
    base_url: str,
    self_url: str,
) -> bytes:
    del workspace_id  # RSS 2.0 channel has no separate id element; self link identifies the channel
    ws_name = sanitize_xml_text(workspace_name)
    root = ET.Element("rss", {"version": "2.0", "xmlns:atom": ATOM_NS})
    channel = ET.SubElement(root, "channel")
    ET.SubElement(channel, "title").text = f"BiblioFlow — {ws_name}"
    ET.SubElement(channel, "link").text = f"{sanitize_xml_text(base_url)}/"
    ET.SubElement(channel, "description").text = f"Recently added papers in {ws_name}"
    ET.SubElement(channel, "lastBuildDate").text = _rfc2822(_feed_updated(items, workspace_updated_at))
    ET.SubElement(channel, "generator").text = "BiblioFlow"
    ET.SubElement(
        channel,
        "atom:link",
        {"href": sanitize_xml_text(self_url), "rel": "self", "type": FORMATS["rss"]},
    )

    for item in items:
        el = ET.SubElement(channel, "item")
        ET.SubElement(el, "title").text = sanitize_xml_text(item.title)
        ET.SubElement(el, "link").text = f"{sanitize_xml_text(base_url)}/papers/{item.id}"
        ET.SubElement(el, "guid", {"isPermaLink": "false"}).text = f"urn:uuid:{item.id}"
        ET.SubElement(el, "pubDate").text = _rfc2822(item.created_at)
        summary = _summary_text(item)
        if summary:
            ET.SubElement(el, "description").text = summary
        for tag in item.tags:
            clean_tag = sanitize_xml_text(tag)
            if clean_tag:
                ET.SubElement(el, "category").text = clean_tag

    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def render_feed(
    fmt: Literal["atom", "rss"],
    *,
    workspace_id: uuid.UUID,
    workspace_name: str,
    workspace_updated_at: datetime,
    items: Sequence[FeedItem],
    base_url: str,
    self_url: str,
) -> bytes:
    """Render an Atom 1.0 or RSS 2.0 XML document encoded as UTF-8."""
    renderer = _render_atom if fmt == "atom" else _render_rss
    return renderer(
        workspace_id=workspace_id,
        workspace_name=workspace_name,
        workspace_updated_at=workspace_updated_at,
        items=items,
        base_url=base_url.rstrip("/"),
        self_url=self_url,
    )
