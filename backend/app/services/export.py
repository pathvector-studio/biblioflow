"""Bulk export of bibliographic records as BibTeX, RIS and CSL JSON (stdlib only, no network)."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.models.paper import IdentifierType, ItemType
from app.schemas.metadata import Author, PaperMetadata
from app.services.metadata.bibtex import citekey_base, make_bibtex
from app.services.metadata.item_types import item_type_from_bibtex

FORMATS = {
    "bibtex": ("application/x-bibtex", "bib"),
    "ris": ("application/x-research-info-systems", "ris"),
    "csljson": ("application/vnd.citationstyles.csl+json", "json"),
}

_ENTRY_HEAD = re.compile(r"(@(?!string\b)[A-Za-z]+\s*\{)[^,\s{}]*,", re.IGNORECASE)  # not an @string definition
_KEY_CLEAN = re.compile(r"[^A-Za-z0-9_:.\-]")


@dataclass
class ExportRecord:
    identifier: str
    identifier_type: IdentifierType
    title: str
    authors: list[Author] = field(default_factory=list)
    citekey: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    year: int | None = None
    venue: str | None = None
    abstract: str | None = None
    bibtex: str | None = None
    item_type: ItemType | str | None = None
    publisher: str | None = None

    @property
    def isbn(self) -> str | None:
        return self.identifier if self.identifier_type == IdentifierType.isbn else None


def _item_type(r: ExportRecord) -> ItemType:
    return ItemType(r.item_type) if r.item_type is not None else item_type_from_bibtex(r.bibtex)


def record_from_paper(p) -> ExportRecord:
    return ExportRecord(
        identifier=p.identifier,
        identifier_type=p.identifier_type,
        title=p.title,
        authors=[Author.model_validate(a) for a in (p.authors or [])],
        citekey=p.citekey,
        doi=p.doi,
        arxiv_id=p.arxiv_id,
        year=p.year,
        venue=p.venue,
        abstract=p.abstract,
        bibtex=p.bibtex,
        item_type=(
            p.item_type
            if p.item_type is not None and p.item_type != ItemType.paper
            else item_type_from_bibtex(p.bibtex)
        ),
        publisher=p.publisher,
    )


def _meta(r: ExportRecord) -> PaperMetadata:
    return PaperMetadata(
        identifier=r.identifier, identifier_type=r.identifier_type, doi=r.doi, arxiv_id=r.arxiv_id,
        title=r.title, authors=r.authors, year=r.year, venue=r.venue, abstract=r.abstract,
        item_type=_item_type(r), publisher=r.publisher, source="manual",
    )


def _suffix(n: int) -> str:
    s = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        s = chr(ord("a") + rem) + s
    return s


def unique_keys(records: Sequence[ExportRecord]) -> list[str]:
    """One citekey per record, unique within the list (collisions get a, b, ... appended; the first keeps its key)."""
    used: set[str] = set()
    out: list[str] = []
    for r in records:
        base = _KEY_CLEAN.sub("", r.citekey or "") or citekey_base(_meta(r))
        key, n = base, 0
        while key in used:
            n += 1
            key = base + _suffix(n)
        used.add(key)
        out.append(key)
    return out


def to_bibtex(records: Sequence[ExportRecord]) -> str:
    entries: list[str] = []
    for r, key in zip(records, unique_keys(records)):
        stored = (r.bibtex or "").strip()
        if stored and _ENTRY_HEAD.search(stored):
            entries.append(_ENTRY_HEAD.sub(lambda m: f"{m.group(1)}{key},", stored, count=1) + "\n")
        else:
            entries.append(make_bibtex(_meta(r), key))
    return "\n".join(entries)


# ------------------------------------------------------------------ RIS
def _ris_line(tag: str, value: str) -> str:
    return f"{tag}  - {' '.join(value.split())}\r\n"


def _arxiv_id(r: ExportRecord) -> str | None:
    return r.arxiv_id or (r.identifier if r.identifier_type == IdentifierType.arxiv else None)


def to_ris(records: Sequence[ExportRecord]) -> str:
    out: list[str] = []
    for r, key in zip(records, unique_keys(records)):
        itype = _item_type(r)
        is_arxiv = r.identifier_type == IdentifierType.arxiv
        is_book = itype == ItemType.book
        if is_book:
            ty, venue_tag = "BOOK", "T3"
        elif itype == ItemType.chapter:
            ty, venue_tag = "CHAP", "T2"
        elif itype in (ItemType.phdthesis, ItemType.mastersthesis):
            ty, venue_tag = "THES", "PB"
        else:
            ty, venue_tag = ("JOUR" if r.venue and not is_arxiv else "GEN"), "JO"
        out.append(_ris_line("TY", ty))
        out.append(_ris_line("ID", key))
        out.append(_ris_line("TI", r.title))
        for a in r.authors:
            out.append(_ris_line("AU", f"{a.family}, {a.given}" if a.given else a.family))
        if r.year:
            out.append(_ris_line("PY", str(r.year)))
        if r.venue:
            out.append(_ris_line(venue_tag, r.venue))
        if is_book and r.publisher:
            out.append(_ris_line("PB", r.publisher))
        if r.isbn:
            out.append(_ris_line("SN", r.isbn))
        if r.doi:
            out.append(_ris_line("DO", r.doi))
        aid = _arxiv_id(r)
        if aid:
            out.append(_ris_line("UR", f"https://arxiv.org/abs/{aid}"))
        elif r.doi:
            out.append(_ris_line("UR", f"https://doi.org/{r.doi}"))
        if r.abstract and r.abstract.strip():
            out.append(_ris_line("AB", r.abstract))
        out.append("ER  - \r\n\r\n")
    return "".join(out)


# ------------------------------------------------------------------ CSL JSON
def to_csl_items(records: Sequence[ExportRecord]) -> list[dict]:
    items: list[dict] = []
    for r, key in zip(records, unique_keys(records)):
        itype = _item_type(r)
        is_arxiv = r.identifier_type == IdentifierType.arxiv
        is_book = itype == ItemType.book
        if is_book:
            csl_type = "book"
        elif itype == ItemType.chapter:
            csl_type = "chapter"
        elif itype in (ItemType.phdthesis, ItemType.mastersthesis):
            csl_type = "thesis"
        else:
            csl_type = "article-journal" if r.venue and not is_arxiv else "article"
        item: dict = {
            "id": key,
            "type": csl_type,
            "title": r.title,
            "author": [{"family": a.family, **({"given": a.given} if a.given else {})} for a in r.authors],
        }
        if itype == "phdthesis":
            item["genre"] = "Doctoral dissertation"
        elif itype == "mastersthesis":
            item["genre"] = "Master's thesis"
        if r.year:
            item["issued"] = {"date-parts": [[r.year]]}
        if r.venue:
            if is_book:
                item["collection-title"] = r.venue
            elif csl_type == "thesis":
                item["publisher"] = r.venue
            else:
                item["container-title"] = r.venue
        if is_book and r.publisher:
            item["publisher"] = r.publisher
        if r.isbn:
            item["ISBN"] = r.isbn
        if r.doi:
            item["DOI"] = r.doi
        aid = _arxiv_id(r)
        if aid:
            item["URL"] = f"https://arxiv.org/abs/{aid}"
            item["number"] = aid
            item["archive"] = "arXiv"
        elif r.doi:
            item["URL"] = f"https://doi.org/{r.doi}"
        if r.abstract and r.abstract.strip():
            item["abstract"] = r.abstract
        items.append(item)
    return items


def to_csl_json(records: Sequence[ExportRecord]) -> str:
    return json.dumps(to_csl_items(records), ensure_ascii=False, indent=2) + "\n"


def render(fmt: str, records: Sequence[ExportRecord]) -> str:
    if fmt == "bibtex":
        return to_bibtex(records)
    if fmt == "ris":
        return to_ris(records)
    if fmt == "csljson":
        return to_csl_json(records)
    raise ValueError(fmt)
