"""EPUB validation, metadata extraction, and library storage (``specs/epub.md``).

Validates uploaded ``.epub`` archives using only the Python standard library (``zipfile`` and
``xml.etree.ElementTree`` with Expat entity declarations disabled), extracts Dublin Core title,
authors, and ISBN, and stores the raw file + metadata under ``{library_root}/epubs/{paper_id}/``
without requiring any database migration.
"""

from __future__ import annotations

import json
import logging
import os
import posixpath
import re
import shutil
import uuid
import zipfile
import zlib
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET
from xml.parsers import expat

from app.schemas.epub import EpubAttachment
from app.services.storage.files import TooLarge, discard, incoming_dir, receive_stream
from app.services.storage.paths import PathTraversalError, resolve_in_library

logger = logging.getLogger("biblioflow.epubs")

EPUB_MEDIA_TYPE = "application/epub+zip"
EPUB_DOWNLOAD_CSP = "sandbox; default-src 'none'"
MAX_EPUBS_PER_PAPER = 20
MAX_ZIP_ENTRIES = 10_000
MAX_MIMETYPE_BYTES = 64
MAX_XML_BYTES = 512 * 1024  # 512 KiB
MAX_TITLE_LEN = 500
MAX_AUTHOR_LEN = 200
MAX_AUTHORS = 50
MAX_FILENAME_LEN = 200

_DC_NS = "http://purl.org/dc/elements/1.1/"
_OPF_NS = "http://www.idpf.org/2007/opf"
_CONTAINER_NS = "urn:oasis:names:tc:opendocument:xmlns:container"

_WS_RE = re.compile(r"\s+")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_UNSAFE_FILENAME_RE = re.compile(r'[\x00-\x1f\x7f"\\/:*?<>|]+')
_ISBN_CANDIDATE_RE = re.compile(r"(?:urn:isbn:)?([0-9][0-9\-\s]{8,16}[0-9Xx])", re.I)


class EpubError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True)
class EpubMetadata:
    title: str | None
    authors: list[str]
    isbn: str | None


def _clean_text(value: str | None, max_len: int) -> str | None:
    if not value:
        return None
    cleaned = _WS_RE.sub(" ", value).strip()
    if not cleaned:
        return None
    return cleaned[:max_len]


def _sanitize_filename(name: str | None, fallback_id: uuid.UUID) -> str:
    """Produce a safe basename ending in ``.epub`` suitable for display and Content-Disposition."""
    if name:
        base = name.replace("\\", "/").rsplit("/", 1)[-1].strip()
        base = _UNSAFE_FILENAME_RE.sub("_", base).strip(". ")
    else:
        base = ""
    if not base:
        return f"{fallback_id}.epub"
    if not base.lower().endswith(".epub"):
        base = f"{base}.epub"
    if len(base) > MAX_FILENAME_LEN:
        stem = base[: MAX_FILENAME_LEN - 5].rstrip(". ")
        base = f"{stem or fallback_id}.epub"
    return base


def _validate_zip_member_name(name: str) -> None:
    """Reject empty names, absolute paths, backslashes, null bytes, drive letters, and ``..`` segments."""
    if not name or "\x00" in name or "\\" in name:
        raise EpubError(422, "Invalid path in EPUB archive")
    if name.startswith("/") or _DRIVE_RE.match(name):
        raise EpubError(422, "Absolute path not allowed in EPUB archive")
    parts = PurePosixPath(name).parts
    if ".." in parts:
        raise EpubError(422, "Path traversal not allowed in EPUB archive")


def _is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0o170000
    return mode == 0o120000


def _read_member_limited(zf: zipfile.ZipFile, info: zipfile.ZipInfo, max_bytes: int) -> bytes:
    """Read a ZIP member into memory with a strict byte cap (protects against zip bombs)."""
    if info.file_size > max_bytes:
        raise EpubError(422, "EPUB metadata entry exceeds size limit")
    try:
        with zf.open(info, "r") as fh:
            data = fh.read(max_bytes + 1)
    except (zipfile.BadZipFile, RuntimeError, zlib.error, OSError, EOFError):
        raise EpubError(422, "Corrupted or encrypted EPUB archive") from None
    if len(data) > max_bytes:
        raise EpubError(422, "EPUB metadata entry exceeds size limit")
    return data


def _parse_xml_safe(data: bytes) -> ET.Element:
    """Parse XML using stdlib Expat with DTD/entity declarations and external entity references disabled."""
    if len(data) > MAX_XML_BYTES:
        raise EpubError(422, "EPUB XML metadata exceeds size limit")

    checker = expat.ParserCreate(namespace_separator=" ")

    def _forbid(*_args: object) -> None:
        raise EpubError(422, "DTD/ENTITY declarations are not allowed in EPUB metadata")

    checker.StartDoctypeDeclHandler = _forbid
    checker.EntityDeclHandler = _forbid
    checker.UnparsedEntityDeclHandler = _forbid
    checker.ExternalEntityRefHandler = lambda *_args: 0
    try:
        checker.Parse(data, True)
    except EpubError:
        raise
    except expat.ExpatError:
        raise EpubError(422, "Invalid XML in EPUB metadata") from None

    try:
        return ET.fromstring(data)
    except ET.ParseError:
        raise EpubError(422, "Invalid XML in EPUB metadata") from None


def _is_valid_isbn10(digits: str) -> bool:
    if len(digits) != 10 or not digits[:9].isdigit():
        return False
    last = digits[9]
    if not (last.isdigit() or last == "X"):
        return False
    total = sum((10 - i) * int(ch) for i, ch in enumerate(digits[:9]))
    total += 10 if last == "X" else int(last)
    return total % 11 == 0


def _is_valid_isbn13(digits: str) -> bool:
    if len(digits) != 13 or not digits.isdigit() or not digits.startswith(("978", "979")):
        return False
    total = sum((1 if i % 2 == 0 else 3) * int(ch) for i, ch in enumerate(digits))
    return total % 10 == 0


def _normalize_isbn(raw: str) -> str | None:
    m = _ISBN_CANDIDATE_RE.search(raw.strip())
    if not m:
        return None
    compact = re.sub(r"[\-\s]", "", m.group(1)).upper()
    if _is_valid_isbn13(compact) or _is_valid_isbn10(compact):
        return compact
    return None


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _find_rootfile_path(container_root: ET.Element) -> str:
    for elem in container_root.iter():
        if elem.tag == f"{{{_CONTAINER_NS}}}rootfile" or _local_name(elem.tag) == "rootfile":
            full_path = (elem.attrib.get("full-path") or "").strip()
            if full_path:
                _validate_zip_member_name(full_path)
                normalized = posixpath.normpath(full_path)
                _validate_zip_member_name(normalized)
                return normalized
    raise EpubError(422, "EPUB container.xml missing rootfile")


def _extract_opf_metadata(opf_root: ET.Element) -> EpubMetadata:
    title: str | None = None
    authors: list[str] = []
    seen_authors: set[str] = set()
    explicit_isbn: str | None = None
    fallback_isbn: str | None = None

    metadata_elem: ET.Element | None = None
    for child in opf_root:
        if _local_name(child.tag) == "metadata":
            metadata_elem = child
            break
    target = metadata_elem if metadata_elem is not None else opf_root

    for elem in target.iter():
        local = _local_name(elem.tag)
        is_dc = elem.tag.startswith(f"{{{_DC_NS}}}")
        if not is_dc and local not in {"title", "creator", "identifier"}:
            continue
        text = "".join(elem.itertext())
        if local == "title" and title is None:
            title = _clean_text(text, MAX_TITLE_LEN)
        elif local == "creator":
            author = _clean_text(text, MAX_AUTHOR_LEN)
            if author and author not in seen_authors and len(authors) < MAX_AUTHORS:
                seen_authors.add(author)
                authors.append(author)
        elif local == "identifier":
            scheme = (elem.attrib.get(f"{{{_OPF_NS}}}scheme") or elem.attrib.get("scheme") or "").strip().lower()
            ident_id = (elem.attrib.get("id") or "").strip().lower()
            raw = text.strip()
            isbn = _normalize_isbn(raw)
            if isbn is not None:
                if scheme == "isbn" or raw.lower().startswith("urn:isbn:") or "isbn" in ident_id:
                    if explicit_isbn is None:
                        explicit_isbn = isbn
                elif fallback_isbn is None:
                    fallback_isbn = isbn

    return EpubMetadata(title=title, authors=authors, isbn=explicit_isbn or fallback_isbn)


def extract_epub_metadata(path: Path) -> EpubMetadata:
    """Validate an EPUB archive at ``path`` and return its extracted Dublin Core metadata."""
    try:
        with zipfile.ZipFile(path, "r") as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise EpubError(422, "EPUB archive contains too many entries")

            by_name: dict[str, zipfile.ZipInfo] = {}
            for info in infos:
                _validate_zip_member_name(info.filename)
                if _is_zip_symlink(info):
                    raise EpubError(422, "Symbolic links are not allowed in EPUB archive")
                normalized = posixpath.normpath(info.filename)
                if normalized not in by_name:
                    by_name[normalized] = info

            mimetype_info = by_name.get("mimetype")
            if mimetype_info is None:
                raise EpubError(422, "EPUB archive missing mimetype entry")
            mimetype_bytes = _read_member_limited(zf, mimetype_info, MAX_MIMETYPE_BYTES)
            if mimetype_bytes.strip() != EPUB_MEDIA_TYPE.encode("ascii"):
                raise EpubError(422, "Invalid EPUB mimetype")

            container_info = by_name.get("META-INF/container.xml")
            if container_info is None:
                raise EpubError(422, "EPUB archive missing META-INF/container.xml")
            container_xml = _read_member_limited(zf, container_info, MAX_XML_BYTES)
            container_root = _parse_xml_safe(container_xml)
            opf_path = _find_rootfile_path(container_root)

            opf_info = by_name.get(opf_path)
            if opf_info is None:
                raise EpubError(422, "EPUB OPF package document not found in archive")
            opf_xml = _read_member_limited(zf, opf_info, MAX_XML_BYTES)
            opf_root = _parse_xml_safe(opf_xml)
            return _extract_opf_metadata(opf_root)
    except EpubError:
        raise
    except (zipfile.BadZipFile, OSError, zlib.error, RuntimeError):
        raise EpubError(422, "Invalid EPUB file") from None


def _paper_dir(paper_id: uuid.UUID, root: str | Path) -> Path:
    return resolve_in_library(f"epubs/{paper_id}", root)


def _epub_paths(paper_id: uuid.UUID, epub_id: uuid.UUID, root: str | Path) -> tuple[Path, Path]:
    epub_path = resolve_in_library(f"epubs/{paper_id}/{epub_id}.epub", root)
    meta_path = resolve_in_library(f"epubs/{paper_id}/{epub_id}.meta.json", root)
    return epub_path, meta_path


def _read_meta(meta_path: Path) -> EpubAttachment | None:
    if meta_path.is_symlink() or not meta_path.is_file():
        return None
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        return EpubAttachment(
            id=uuid.UUID(data["id"]),
            filename=str(data["filename"]),
            title=data.get("title"),
            authors=[str(a) for a in data.get("authors", []) if isinstance(a, str)],
            isbn=data.get("isbn"),
            size=int(data["size"]),
            sha256=str(data["sha256"]),
            uploaded_at=datetime.fromisoformat(data["uploaded_at"]),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def list_epubs(paper_id: uuid.UUID, root: str | Path) -> list[EpubAttachment]:
    """List EPUB attachments for ``paper_id``, newest first."""
    epub_dir = _paper_dir(paper_id, root)
    if not epub_dir.is_dir():
        return []
    entries = {entry.name: entry for entry in epub_dir.iterdir()}
    out: list[EpubAttachment] = []
    for name, meta_path in entries.items():
        if not name.endswith(".meta.json"):
            continue
        item = _read_meta(meta_path)
        if item is None:
            continue
        epub_path = entries.get(f"{item.id}.epub")
        if epub_path is None or epub_path.is_symlink() or not epub_path.is_file():
            continue
        out.append(item)
    out.sort(key=lambda e: e.uploaded_at, reverse=True)
    return out


def _find_epub_files(paper_id: uuid.UUID, epub_id: uuid.UUID, root: str | Path) -> tuple[Path | None, Path | None]:
    """Locate ``(epub_path, meta_path)`` by matching entries from ``iterdir()`` rather than joining request input."""
    epub_dir = _paper_dir(paper_id, root)
    if not epub_dir.is_dir():
        return None, None
    want_epub = f"{epub_id}.epub"
    want_meta = f"{epub_id}.meta.json"
    epub_path: Path | None = None
    meta_path: Path | None = None
    for entry in epub_dir.iterdir():
        if entry.name == want_epub:
            epub_path = entry
        elif entry.name == want_meta:
            meta_path = entry
    return epub_path, meta_path


def get_epub_file(paper_id: uuid.UUID, epub_id: uuid.UUID, root: str | Path) -> tuple[Path, str, str]:
    """Return ``(epub_path, safe_filename, sha256)`` or raise ``FileNotFoundError``."""
    epub_path, meta_path = _find_epub_files(paper_id, epub_id, root)
    if epub_path is None or meta_path is None:
        raise FileNotFoundError("epub not found")
    item = _read_meta(meta_path)
    if item is None or epub_path.is_symlink() or not epub_path.is_file():
        raise FileNotFoundError("epub not found")
    return epub_path, _sanitize_filename(item.filename, epub_id), item.sha256


def delete_epub(paper_id: uuid.UUID, epub_id: uuid.UUID, root: str | Path) -> bool:
    """Remove an EPUB attachment and its metadata file. Return True if anything was removed."""
    epub_path, meta_path = _find_epub_files(paper_id, epub_id, root)
    existed = False
    for path in (meta_path, epub_path):
        if path is not None and (path.exists() or path.is_symlink()):
            path.unlink(missing_ok=True)
            existed = True
    epub_dir = _paper_dir(paper_id, root)
    if epub_dir.is_dir():
        try:
            epub_dir.rmdir()  # only removes if empty
        except OSError:
            pass
    return existed


def purge_for_paper(paper_id: uuid.UUID, root: str | Path) -> None:
    """Best-effort removal of all EPUB attachments belonging to a permanently deleted paper."""
    try:
        epub_dir = _paper_dir(paper_id, root)
    except PathTraversalError:
        return
    if epub_dir.is_dir():
        shutil.rmtree(epub_dir, ignore_errors=True)


async def save_epub(
    chunks: AsyncIterator[bytes],
    *,
    paper_id: uuid.UUID,
    filename: str | None,
    root: str | Path,
    max_bytes: int,
) -> EpubAttachment:
    """Receive an uploaded EPUB stream, validate it, extract metadata, and save it under ``library_root``."""
    if len(list_epubs(paper_id, root)) >= MAX_EPUBS_PER_PAPER:
        raise EpubError(409, f"At most {MAX_EPUBS_PER_PAPER} EPUBs per paper")

    try:
        staged = await receive_stream(chunks, root, max_bytes)
    except TooLarge:
        logger.info("epub paper=%s outcome=too_large", paper_id)
        raise EpubError(413, "EPUB exceeds size limit") from None

    if staged.size == 0:
        discard(staged)
        raise EpubError(422, "Empty EPUB file")

    try:
        meta = extract_epub_metadata(staged.path)
    except EpubError:
        discard(staged)
        logger.info("epub paper=%s outcome=invalid", paper_id)
        raise

    if len(list_epubs(paper_id, root)) >= MAX_EPUBS_PER_PAPER:
        discard(staged)
        raise EpubError(409, f"At most {MAX_EPUBS_PER_PAPER} EPUBs per paper")

    epub_id = uuid.uuid4()
    uploaded_at = datetime.now(UTC)
    safe_name = _sanitize_filename(filename, epub_id)
    epub_path, meta_path = _epub_paths(paper_id, epub_id, root)
    tmp_meta = incoming_dir(root) / f"{uuid.uuid4().hex}.meta.part"
    try:
        meta_payload = {
            "id": str(epub_id),
            "filename": safe_name,
            "title": meta.title,
            "authors": meta.authors,
            "isbn": meta.isbn,
            "size": staged.size,
            "sha256": staged.sha256,
            "uploaded_at": uploaded_at.isoformat(),
        }
        tmp_meta.write_text(json.dumps(meta_payload, ensure_ascii=False), encoding="utf-8")
        epub_path.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
        os.replace(staged.path, epub_path)
        os.replace(tmp_meta, meta_path)
    except Exception:
        discard(staged)
        tmp_meta.unlink(missing_ok=True)
        epub_path.unlink(missing_ok=True)
        meta_path.unlink(missing_ok=True)
        raise

    logger.info("epub paper=%s epub=%s outcome=saved", paper_id, epub_id)
    return EpubAttachment(
        id=epub_id,
        filename=safe_name,
        title=meta.title,
        authors=meta.authors,
        isbn=meta.isbn,
        size=staged.size,
        sha256=staged.sha256,
        uploaded_at=uploaded_at,
    )
