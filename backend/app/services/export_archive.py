"""Portable ZIP archive export: Zotero RDF + manifest.json + PDF, EPUB and Web snapshot binaries (stdlib only)."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import uuid
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from app.services import epubs, export as export_svc, snapshots
from app.services.storage.paths import PathTraversalError, resolve_in_library

ARCHIVE_FORMAT = "biblitide-export-archive"
ARCHIVE_VERSION = 1
ARCHIVE_MEDIA_TYPE = "application/zip"
ARCHIVE_DOWNLOAD_CSP = "sandbox; default-src 'none'"
BIBLIOGRAPHY_FILENAME = "biblioflow-export.rdf"
MANIFEST_FILENAME = "manifest.json"
ATTACHMENTS_PREFIX = "attachments"
MAX_ARCHIVE_BYTES = 512 * 1024 * 1024  # 512 MiB cap on uncompressed archive payload
READ_CHUNK = 64 * 1024

_RESERVED_TOP_LEVEL = frozenset({BIBLIOGRAPHY_FILENAME, MANIFEST_FILENAME, ATTACHMENTS_PREFIX})


class ArchiveTooLarge(Exception):
    """Raised when the archive payload would exceed ``max_archive_bytes``."""


@dataclass(frozen=True)
class ArchivePaper:
    paper_id: uuid.UUID
    record: export_svc.ExportRecord


@dataclass(frozen=True)
class ArchiveBuildResult:
    path: Path
    paper_count: int
    files_count: int
    skipped_count: int
    total_bytes: int


def cleanup_archive_file(path: Path) -> None:
    """Best-effort removal of a temporary export archive file."""
    path.unlink(missing_ok=True)


def _safe_pdf_archive_path(relative_path: str) -> str:
    """Validate and normalize a library-relative POSIX path for inclusion in the ZIP archive."""
    rel = (relative_path or "").strip()
    if not rel or "\x00" in rel or "\\" in rel or rel.startswith("/") or rel.endswith("/") or "//" in rel:
        raise ValueError("invalid relative path")
    parts = PurePosixPath(rel).parts
    if not parts:
        raise ValueError("empty relative path")
    for part in parts:
        if part in ("", ".", "..") or "/" in part or part.startswith("."):
            raise ValueError(f"unsafe path segment: {part!r}")
    if parts[0] in _RESERVED_TOP_LEVEL:
        raise ValueError(f"reserved top-level path: {parts[0]!r}")
    return "/".join(parts)


def _open_regular_nofollow(path: Path) -> int:
    """Open ``path`` without following symlinks and verify it is a regular file."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError("not a regular file")
    except Exception:
        os.close(fd)
        raise
    return fd


def _stream_file_to_zip(
    zf: zipfile.ZipFile,
    *,
    disk_path: Path,
    archive_path: str,
    compress_type: int,
    remaining_bytes: int,
) -> tuple[int, str]:
    """Stream a regular file into ``zf`` at ``archive_path``, returning ``(size, sha256_hex)``."""
    fd = _open_regular_nofollow(disk_path)
    try:
        st = os.fstat(fd)
        if st.st_size > remaining_bytes:
            raise ArchiveTooLarge("archive exceeds maximum allowed size")
        hasher = hashlib.sha256()
        written = 0
        info = zipfile.ZipInfo(filename=archive_path)
        info.compress_type = compress_type
        with os.fdopen(fd, "rb", closefd=False) as src:
            with zf.open(info, "w") as dst:
                while chunk := src.read(READ_CHUNK):
                    written += len(chunk)
                    if written > remaining_bytes:
                        raise ArchiveTooLarge("archive exceeds maximum allowed size")
                    hasher.update(chunk)
                    dst.write(chunk)
        return written, hasher.hexdigest()
    finally:
        os.close(fd)


def build_export_archive(
    items: Sequence[ArchivePaper],
    *,
    library_root: str | Path,
    max_archive_bytes: int = MAX_ARCHIVE_BYTES,
) -> ArchiveBuildResult:
    """Build a portable ZIP archive on disk containing Zotero RDF, manifest.json, and actual attachment files.

    Layout:
    - ``biblioflow-export.rdf``: Zotero RDF with metadata, tags, nested collections, notes, and PDF paths.
    - ``manifest.json``: structured index of exported papers, bundled files (with sha256/size/metadata), and
      any skipped files.
    - ``<relative_file_path>``: PDF binaries (matching ``z:path`` in ``biblioflow-export.rdf`` so extracting
      into ``{IMPORT_DIR}/{workspace_slug}/`` works directly with server-folder import jobs).
    - ``attachments/epubs/<paper_id>/<epub_id>.epub``: EPUB binaries.
    - ``attachments/snapshots/<paper_id>/<snapshot_id>.html``: Web snapshot HTML files.
    """
    root = Path(library_root)
    fd, tmp_name = tempfile.mkstemp(prefix="biblitide-export-", suffix=".zip")
    os.close(fd)
    tmp_path = Path(tmp_name)

    files_manifest: list[dict[str, Any]] = []
    skipped_files: list[dict[str, Any]] = []
    written_members: dict[str, tuple[int, str]] = {}
    total_bytes = 0

    try:
        rdf_bytes = export_svc.to_zotero_rdf([item.record for item in items]).encode("utf-8")
        if len(rdf_bytes) > max_archive_bytes:
            raise ArchiveTooLarge("archive exceeds maximum allowed size")
        total_bytes += len(rdf_bytes)

        with zipfile.ZipFile(tmp_path, mode="w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            zf.writestr(BIBLIOGRAPHY_FILENAME, rdf_bytes, compress_type=zipfile.ZIP_DEFLATED)

            for item in items:
                rec = item.record
                paper_id_str = str(item.paper_id)

                # 1. PDF binary (at <relative_file_path>, matching z:path in biblioflow-export.rdf)
                if rec.has_pdf and rec.relative_file_path and rec.relative_file_path.strip():
                    raw_rel = rec.relative_file_path.strip()
                    try:
                        archive_path = _safe_pdf_archive_path(raw_rel)
                        resolve_in_library(archive_path, root)
                        disk_path = root / PurePosixPath(archive_path)
                        cur = root
                        for part in PurePosixPath(archive_path).parts[:-1]:
                            cur = cur / part
                            if cur.is_symlink():
                                raise PathTraversalError("symlink directory not allowed")
                    except (ValueError, PathTraversalError):
                        skipped_files.append(
                            {
                                "kind": "pdf",
                                "paper_id": paper_id_str,
                                "paper_identifier": rec.identifier,
                                "path": raw_rel,
                                "reason": "unsafe_path",
                            }
                        )
                    else:
                        if archive_path in written_members:
                            size, sha256 = written_members[archive_path]
                            files_manifest.append(
                                {
                                    "kind": "pdf",
                                    "archive_path": archive_path,
                                    "paper_id": paper_id_str,
                                    "paper_identifier": rec.identifier,
                                    "paper_title": rec.title,
                                    "size": size,
                                    "sha256": sha256,
                                }
                            )
                        else:
                            try:
                                size, sha256 = _stream_file_to_zip(
                                    zf,
                                    disk_path=disk_path,
                                    archive_path=archive_path,
                                    compress_type=zipfile.ZIP_STORED,
                                    remaining_bytes=max_archive_bytes - total_bytes,
                                )
                            except FileNotFoundError:
                                skipped_files.append(
                                    {
                                        "kind": "pdf",
                                        "paper_id": paper_id_str,
                                        "paper_identifier": rec.identifier,
                                        "path": archive_path,
                                        "reason": "missing",
                                    }
                                )
                            except OSError:
                                skipped_files.append(
                                    {
                                        "kind": "pdf",
                                        "paper_id": paper_id_str,
                                        "paper_identifier": rec.identifier,
                                        "path": archive_path,
                                        "reason": "unreadable",
                                    }
                                )
                            else:
                                total_bytes += size
                                written_members[archive_path] = (size, sha256)
                                files_manifest.append(
                                    {
                                        "kind": "pdf",
                                        "archive_path": archive_path,
                                        "paper_id": paper_id_str,
                                        "paper_identifier": rec.identifier,
                                        "paper_title": rec.title,
                                        "size": size,
                                        "sha256": sha256,
                                    }
                                )

                # 2. EPUB attachments
                paper_epubs = sorted(
                    epubs.list_epubs(item.paper_id, root),
                    key=lambda e: (e.uploaded_at, str(e.id)),
                )
                for ep in paper_epubs:
                    archive_path = f"{ATTACHMENTS_PREFIX}/epubs/{paper_id_str}/{ep.id}.epub"
                    try:
                        epub_path, safe_filename, _ = epubs.get_epub_file(item.paper_id, ep.id, root)
                        size, sha256 = _stream_file_to_zip(
                            zf,
                            disk_path=epub_path,
                            archive_path=archive_path,
                            compress_type=zipfile.ZIP_STORED,
                            remaining_bytes=max_archive_bytes - total_bytes,
                        )
                    except FileNotFoundError:
                        skipped_files.append(
                            {
                                "kind": "epub",
                                "paper_id": paper_id_str,
                                "paper_identifier": rec.identifier,
                                "path": archive_path,
                                "reason": "missing",
                            }
                        )
                    except OSError:
                        skipped_files.append(
                            {
                                "kind": "epub",
                                "paper_id": paper_id_str,
                                "paper_identifier": rec.identifier,
                                "path": archive_path,
                                "reason": "unreadable",
                            }
                        )
                    else:
                        total_bytes += size
                        written_members[archive_path] = (size, sha256)
                        files_manifest.append(
                            {
                                "kind": "epub",
                                "archive_path": archive_path,
                                "paper_id": paper_id_str,
                                "paper_identifier": rec.identifier,
                                "paper_title": rec.title,
                                "epub_id": str(ep.id),
                                "filename": safe_filename,
                                "title": ep.title,
                                "authors": list(ep.authors),
                                "isbn": ep.isbn,
                                "uploaded_at": ep.uploaded_at.isoformat(),
                                "size": size,
                                "sha256": sha256,
                            }
                        )

                # 3. Web snapshot attachments
                paper_snaps = sorted(
                    snapshots.list_snapshots(item.paper_id, root),
                    key=lambda s: (s.captured_at, str(s.id)),
                )
                for snap in paper_snaps:
                    archive_path = f"{ATTACHMENTS_PREFIX}/snapshots/{paper_id_str}/{snap.id}.html"
                    try:
                        html_path, _, _ = snapshots.get_snapshot_content(item.paper_id, snap.id, root)
                        size, sha256 = _stream_file_to_zip(
                            zf,
                            disk_path=html_path,
                            archive_path=archive_path,
                            compress_type=zipfile.ZIP_DEFLATED,
                            remaining_bytes=max_archive_bytes - total_bytes,
                        )
                    except FileNotFoundError:
                        skipped_files.append(
                            {
                                "kind": "snapshot",
                                "paper_id": paper_id_str,
                                "paper_identifier": rec.identifier,
                                "path": archive_path,
                                "reason": "missing",
                            }
                        )
                    except OSError:
                        skipped_files.append(
                            {
                                "kind": "snapshot",
                                "paper_id": paper_id_str,
                                "paper_identifier": rec.identifier,
                                "path": archive_path,
                                "reason": "unreadable",
                            }
                        )
                    else:
                        total_bytes += size
                        written_members[archive_path] = (size, sha256)
                        files_manifest.append(
                            {
                                "kind": "snapshot",
                                "archive_path": archive_path,
                                "paper_id": paper_id_str,
                                "paper_identifier": rec.identifier,
                                "paper_title": rec.title,
                                "snapshot_id": str(snap.id),
                                "url": snap.url,
                                "final_url": snap.final_url,
                                "title": snap.title,
                                "content_type": snap.content_type,
                                "captured_at": snap.captured_at.isoformat(),
                                "size": size,
                                "sha256": sha256,
                            }
                        )

            manifest_payload = {
                "format": ARCHIVE_FORMAT,
                "version": ARCHIVE_VERSION,
                "exported_at": datetime.now(UTC).isoformat(),
                "paper_count": len(items),
                "bibliography": BIBLIOGRAPHY_FILENAME,
                "files": files_manifest,
                "skipped_files": skipped_files,
            }
            manifest_bytes = (json.dumps(manifest_payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            zf.writestr(MANIFEST_FILENAME, manifest_bytes, compress_type=zipfile.ZIP_DEFLATED)

        return ArchiveBuildResult(
            path=tmp_path,
            paper_count=len(items),
            files_count=len(written_members),
            skipped_count=len(skipped_files),
            total_bytes=total_bytes,
        )
    except Exception:
        cleanup_archive_file(tmp_path)
        raise
