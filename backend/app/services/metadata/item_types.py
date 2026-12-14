"""Bibliographic item type normalization and BibTeX entry-type inference (no DB migration required)."""

from __future__ import annotations

import re

from app.models.paper import ItemType

ITEM_TYPES: tuple[ItemType, ...] = (
    ItemType.paper,
    ItemType.book,
    ItemType.chapter,
    ItemType.phdthesis,
    ItemType.mastersthesis,
)

# Matches the first real BibTeX entry (@incollection{..., @phdthesis(..., etc.), skipping @string/@comment/@preamble.
_BIBTEX_ENTRY_TYPE = re.compile(
    r"(?:^|\n)[ \t]*@(?!string\b|comment\b|preamble\b)([A-Za-z]+)[ \t\r\n]*[{(]",
    re.IGNORECASE,
)

_CHAPTER_TYPES = frozenset({
    "chapter",
    "incollection",
    "inbook",
    "book-chapter",
    "book-section",
    "book-part",
    "booksection",
    "chap",
    "sect",
})

_PHD_TYPES = frozenset({
    "phdthesis",
    "phd",
    "dissertation",
    "doctoral",
})

_MASTERS_TYPES = frozenset({
    "mastersthesis",
    "masters",
    "master",
    "mathesis",
})

_GENERIC_THESIS_TYPES = frozenset({
    "thesis",
    "thes",
})

_MASTERS_HINT = re.compile(r"\b(?:master'?s?|m\.?\s?(?:sc|a|s|eng|phil)|mathesis)\b|修士", re.IGNORECASE)


def _is_masters_hint(hint: str | None) -> bool:
    return bool(hint and _MASTERS_HINT.search(hint))


def normalize_item_type(raw: str | None, *, hint: str | None = None) -> ItemType:
    """Map BibTeX / RIS / CSL JSON / Zotero RDF / Crossref type names to a canonical ``ItemType``."""
    val = (raw or "").strip().lower()
    if not val:
        return ItemType.paper
    if val in _CHAPTER_TYPES:
        return ItemType.chapter
    if val in _MASTERS_TYPES:
        return ItemType.mastersthesis
    if val in _PHD_TYPES:
        return ItemType.phdthesis
    if val in _GENERIC_THESIS_TYPES:
        return ItemType.mastersthesis if _is_masters_hint(hint) else ItemType.phdthesis
    return ItemType.paper


def item_type_from_bibtex(bibtex: str | None) -> ItemType:
    """Infer the canonical ``ItemType`` from a stored BibTeX string (defaults to ``"paper"``)."""
    if not bibtex:
        return ItemType.paper
    m = _BIBTEX_ENTRY_TYPE.search(bibtex)
    if not m:
        return ItemType.paper
    entry_type = m.group(1).lower()
    if entry_type == "thesis":
        # BibLaTeX @thesis may specify type = {mathesis} or {Master's thesis}
        type_match = re.search(r"\btype\s*=\s*[\{\"]([^\}\"]+)[\}\"]", bibtex, re.IGNORECASE)
        return normalize_item_type(entry_type, hint=type_match.group(1) if type_match else None)
    return normalize_item_type(entry_type)
