"""Bulk export of bibliographic records as BibTeX, RIS and CSL JSON (stdlib only, no network)."""

from __future__ import annotations

import html
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from xml.etree import ElementTree as ET

from app.models.paper import IdentifierType, ItemType
from app.schemas.metadata import Author, PaperMetadata
from app.services.metadata.bibtex import citekey_base, make_bibtex
from app.services.metadata.item_types import item_type_from_bibtex

FORMATS = {
    "bibtex": ("application/x-bibtex", "bib"),
    "ris": ("application/x-research-info-systems", "ris"),
    "csljson": ("application/vnd.citationstyles.csl+json", "json"),
    "zotero_rdf": ("application/rdf+xml", "rdf"),
}

_RDF_NS = {
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "z": "http://www.zotero.org/namespaces/export#",
    "dc": "http://purl.org/dc/elements/1.1/",
    "dcterms": "http://purl.org/dc/terms/",
    "bib": "http://purl.org/net/biblio#",
    "foaf": "http://xmlns.com/foaf/0.1/",
    "link": "http://purl.org/rss/1.0/modules/link/",
    "prism": "http://prismstandard.org/namespaces/1.2/basic/",
}
for _prefix, _uri in _RDF_NS.items():
    ET.register_namespace(_prefix, _uri)

_XML_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffe\uffff]")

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
    tags: list[str] = field(default_factory=list)
    collection_paths: list[list[str]] = field(default_factory=list)
    notes_md: str | None = None
    has_pdf: bool = False
    relative_file_path: str | None = None

    @property
    def isbn(self) -> str | None:
        return self.identifier if self.identifier_type == IdentifierType.isbn else None


def _item_type(r: ExportRecord) -> ItemType:
    return ItemType(r.item_type) if r.item_type is not None else item_type_from_bibtex(r.bibtex)


def record_from_paper(
    p,
    *,
    tags: list[str] | None = None,
    collection_paths: list[list[str]] | None = None,
) -> ExportRecord:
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
        tags=list(tags) if tags else [],
        collection_paths=[list(path) for path in collection_paths] if collection_paths else [],
        notes_md=getattr(p, "notes_md", None),
        has_pdf=bool(getattr(p, "has_pdf", False)),
        relative_file_path=getattr(p, "relative_file_path", None),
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


# ------------------------------------------------------------------ Zotero RDF
def _q(name: str) -> str:
    prefix, local = name.split(":")
    return f"{{{_RDF_NS[prefix]}}}{local}"


def _xml_safe(value: str) -> str:
    return _XML_ILLEGAL.sub("", value)


def _sub(parent: ET.Element, tag: str, text: str | None = None, attrib: dict[str, str] | None = None) -> ET.Element:
    el = ET.SubElement(parent, _q(tag), attrib or {})
    if text is not None:
        el.text = _xml_safe(text)
    return el


def to_zotero_rdf(records: Sequence[ExportRecord]) -> str:
    """Zotero RDF 1.0 XML carrying metadata, tags, nested collections, notes, and PDF attachment paths."""
    root = ET.Element(_q("rdf:RDF"))

    # Collections are collected across all records and emitted at the end in deterministic order.
    col_ids: dict[tuple[str, ...], str] = {}
    col_children: dict[tuple[str, ...], list[tuple[str, ...]]] = {}
    col_members: dict[tuple[str, ...], list[str]] = {}
    memos: list[ET.Element] = []
    attachments: list[ET.Element] = []

    for idx, r in enumerate(records, 1):
        item_id = f"item_{idx}"
        itype = _item_type(r)
        is_arxiv = r.identifier_type == IdentifierType.arxiv
        if itype == ItemType.book:
            el_tag, z_type, z_hint = "bib:Book", "book", None
        elif itype == ItemType.chapter:
            el_tag, z_type, z_hint = "bib:BookSection", "bookSection", None
        elif itype == ItemType.phdthesis:
            el_tag, z_type, z_hint = "bib:Thesis", "thesis", "Doctoral dissertation"
        elif itype == ItemType.mastersthesis:
            el_tag, z_type, z_hint = "bib:Thesis", "thesis", "Master's thesis"
        elif r.venue and not is_arxiv:
            el_tag, z_type, z_hint = "bib:Article", "journalArticle", None
        else:
            el_tag, z_type, z_hint = "bib:Document", "preprint" if is_arxiv else "journalArticle", None

        item_el = _sub(root, el_tag, attrib={_q("rdf:about"): f"#{item_id}"})
        _sub(item_el, "z:itemType", z_type)
        if z_hint:
            _sub(item_el, "z:type", z_hint)
        _sub(item_el, "dc:title", r.title)

        if r.authors:
            authors_el = _sub(item_el, "bib:authors")
            seq_el = _sub(authors_el, "rdf:Seq")
            for a in r.authors:
                li = _sub(seq_el, "rdf:li")
                person = _sub(li, "foaf:Person")
                _sub(person, "foaf:surname", a.family)
                if a.given:
                    _sub(person, "foaf:givenName", a.given)

        if r.year:
            _sub(item_el, "dc:date", str(r.year))

        if r.venue:
            if itype in (ItemType.phdthesis, ItemType.mastersthesis):
                pub = _sub(item_el, "dc:publisher")
                org = _sub(pub, "foaf:Organization")
                _sub(org, "foaf:name", r.venue)
            else:
                part_of = _sub(item_el, "dcterms:isPartOf")
                container_tag = "bib:Book" if itype == ItemType.chapter else "bib:Journal"
                container = _sub(part_of, container_tag)
                _sub(container, "dc:title", r.venue)

        if itype == ItemType.book and r.publisher:
            pub = _sub(item_el, "dc:publisher")
            org = _sub(pub, "foaf:Organization")
            _sub(org, "foaf:name", r.publisher)

        if r.doi:
            _sub(item_el, "dc:identifier", f"DOI {r.doi}")
        aid = _arxiv_id(r)
        if aid:
            ident = _sub(item_el, "dc:identifier")
            uri_el = _sub(ident, "dcterms:URI")
            _sub(uri_el, "rdf:value", f"https://arxiv.org/abs/{aid}")
        if r.isbn:
            _sub(item_el, "dc:identifier", f"ISBN {r.isbn}")

        if r.abstract and r.abstract.strip():
            _sub(item_el, "dcterms:abstract", r.abstract)

        for tag in r.tags:
            if tag and tag.strip():
                _sub(item_el, "dc:subject", tag)

        if r.notes_md and r.notes_md.strip():
            memo_id = f"memo_{len(memos) + 1}"
            _sub(item_el, "dcterms:isReferencedBy", attrib={_q("rdf:resource"): f"#{memo_id}"})
            memo = ET.Element(_q("bib:Memo"), {_q("rdf:about"): f"#{memo_id}"})
            note_text = _xml_safe(r.notes_md.strip())
            # Zotero memos are HTML; raw text without "<" passes through html_to_text untouched, while text
            # containing "<" is wrapped in <pre> with HTML-escaped entities so "<" is not stripped as a tag.
            memo_body = f"<pre>{html.escape(note_text)}</pre>" if "<" in note_text else note_text
            _sub(memo, "rdf:value", memo_body)
            memos.append(memo)

        if r.has_pdf and r.relative_file_path and r.relative_file_path.strip():
            att_id = f"att_{len(attachments) + 1}"
            rel_path = _xml_safe(r.relative_file_path.strip())
            _sub(item_el, "link:link", attrib={_q("rdf:resource"): f"#{att_id}"})
            att = ET.Element(_q("z:Attachment"), {_q("rdf:about"): f"#{att_id}"})
            _sub(att, "z:itemType", "attachment")
            _sub(att, "z:linkMode", "0")
            _sub(att, "z:path", attrib={_q("rdf:resource"): rel_path})
            _sub(att, "dc:title", PurePosixPath(rel_path).name or "attachment.pdf")
            attachments.append(att)

        for path in r.collection_paths:
            clean_path = tuple(p.strip() for p in path if p and p.strip())
            if not clean_path:
                continue
            for depth in range(1, len(clean_path) + 1):
                prefix = clean_path[:depth]
                if prefix not in col_ids:
                    col_ids[prefix] = f"col_{len(col_ids) + 1}"
                    col_children[prefix] = []
                    col_members[prefix] = []
                    if depth > 1:
                        parent = clean_path[: depth - 1]
                        if prefix not in col_children[parent]:
                            col_children[parent].append(prefix)
            if item_id not in col_members[clean_path]:
                col_members[clean_path].append(item_id)

    for memo in memos:
        root.append(memo)
    for att in attachments:
        root.append(att)
    for path, cid in col_ids.items():
        col_el = _sub(root, "z:Collection", attrib={_q("rdf:about"): f"#{cid}"})
        _sub(col_el, "dc:title", path[-1])
        for child_path in col_children[path]:
            _sub(col_el, "dcterms:hasPart", attrib={_q("rdf:resource"): f"#{col_ids[child_path]}"})
        for member_id in col_members[path]:
            _sub(col_el, "dcterms:hasPart", attrib={_q("rdf:resource"): f"#{member_id}"})

    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def render(fmt: str, records: Sequence[ExportRecord]) -> str:
    if fmt == "bibtex":
        return to_bibtex(records)
    if fmt == "ris":
        return to_ris(records)
    if fmt == "csljson":
        return to_csl_json(records)
    if fmt == "zotero_rdf":
        return to_zotero_rdf(records)
    raise ValueError(fmt)
