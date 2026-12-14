"""Format a paper's annotations as Markdown for appending to its notes (``specs/annotation-export.md``).

Pure functions: the API reads the rows and passes them in. Highlighted text comes from the PDF, so it is collapsed to
one line and Markdown-escaped (it must not become a heading, link, image or raw HTML in the notes). Comments were
written by the user in Markdown and are kept as they are.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

Lang = Literal["en", "ja"]

_LABELS: dict[str, dict[str, str]] = {
    "en": {
        "heading": "## Annotations",
        "page": "### p. {n}",
        "area": "*[Area]*",
        "handwriting": "*[Handwriting]*",
        "underline": "*[Underline]*",
    },
    "ja": {
        "heading": "## 注釈",
        "page": "### {n} ページ",
        "area": "*[図・範囲]*",
        "handwriting": "*[手書き]*",
        "underline": "*[下線]*",
    },
}

_MD_SPECIAL = re.compile(r"([\\`*_\[\]<>#!|~])")
_WS = re.compile(r"\s+")


@dataclass(frozen=True)
class ExportItem:
    kind: str  # highlight | underline | area | note
    page_number: int
    position: dict[str, Any]
    content_text: str | None
    comment: str | None
    author: str
    created_at: datetime


def escape_inline(text: str) -> str:
    """One line of plain text, safe to embed in Markdown."""
    return _MD_SPECIAL.sub(r"\\\1", _WS.sub(" ", text).strip())


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _sort_key(item: ExportItem) -> tuple[int, int, float, float, datetime]:
    rect = item.position.get("boundingRect") if isinstance(item.position, dict) else None
    top = left = None
    if isinstance(rect, dict):
        y1, x1 = _num(rect.get("y1")), _num(rect.get("x1"))
        h, w = _num(rect.get("height")), _num(rect.get("width"))
        top = y1 / h if y1 is not None and h else y1
        left = x1 / w if x1 is not None and w else x1
    # annotations without coordinates (comment-only notes) go after the positioned ones on the page
    return (item.page_number, 0 if top is not None else 1, top or 0.0, left or 0.0, item.created_at)


def _blocks(item: ExportItem, labels: dict[str, str]) -> list[str]:
    parts: list[str] = []
    if item.kind == "area":
        is_ink = isinstance(item.position, dict) and isinstance(item.position.get("ink"), dict)
        parts.append(f"> {labels['handwriting'] if is_ink else labels['area']}")
    elif item.kind == "underline" and item.content_text and item.content_text.strip():
        parts.append(f"> {labels['underline']} {escape_inline(item.content_text)}")
    elif item.kind == "highlight" and item.content_text and item.content_text.strip():
        parts.append(f"> {escape_inline(item.content_text)}")
    comment = (item.comment or "").strip()
    if comment:
        parts.append(comment)
    return parts


def format_annotations(items: list[ExportItem], lang: Lang = "en") -> tuple[str, int]:
    """(Markdown grouped by page in reading order, number of annotations included); ``("", 0)`` if nothing to export."""
    labels = _LABELS[lang]
    rendered = [(item, blocks) for item in sorted(items, key=_sort_key) if (blocks := _blocks(item, labels))]
    if not rendered:
        return "", 0
    show_author = len({item.author for item, _ in rendered}) > 1
    out: list[str] = [labels["heading"]]
    page: int | None = None
    for item, blocks in rendered:
        if item.page_number != page:
            page = item.page_number
            out.append(labels["page"].format(n=page))
        if show_author:
            # its own paragraph: a comment may end in a code block or a list
            blocks = [*blocks, f"— {escape_inline(item.author)}"]
        out.append("\n\n".join(blocks))
    return "\n\n".join(out), len(rendered)
