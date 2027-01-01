"""Unit tests for portable ZIP export archive generation (no DB required)."""

from __future__ import annotations

import hashlib
import io
import json
import uuid
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from app.core.net import safe_client
from app.models.paper import IdentifierType
from app.schemas.metadata import Author
from app.services import epubs, export as export_svc, export_archive as archive_svc, snapshots
from app.services.importers import parse_file

DEFAULT_CONTAINER_XML = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""

DEFAULT_OPF_XML = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="pub-id">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:title>Portable Book</dc:title>
    <dc:creator>Ada Lovelace</dc:creator>
    <dc:identifier id="pub-id" opf:scheme="ISBN">978-0-13-110362-7</dc:identifier>
  </metadata>
</package>
"""

SAMPLE_HTML = b"<!doctype html><html><head><title>Archived Web Page</title></head><body><p>Hello</p></body></html>"


def _make_epub_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", DEFAULT_CONTAINER_XML)
        zf.writestr("OEBPS/content.opf", DEFAULT_OPF_XML)
    return buf.getvalue()


async def _chunks(data: bytes) -> AsyncIterator[bytes]:
    yield data


def _mock_web(url: str, html_bytes: bytes):
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == url:
            return httpx.Response(200, content=html_bytes, headers={"content-type": "text/html; charset=utf-8"})
        return httpx.Response(404, content=b"not found")

    def factory() -> httpx.AsyncClient:
        client = safe_client()
        client._transport = httpx.MockTransport(handler)
        return client

    return factory


def _rec(**kw) -> export_svc.ExportRecord:
    base = dict(
        identifier="10.4100/clos",
        identifier_type=IdentifierType.doi,
        doi="10.4100/clos",
        title="Scalable BGP in Clos Fabrics",
        authors=[Author(family="Müller", given="Zoë")],
        citekey="muller2024scalable",
        year=2024,
        venue="SIGCOMM",
    )
    base.update(kw)
    return export_svc.ExportRecord(**base)


async def test_build_archive_bundles_rdf_manifest_pdf_epub_and_snapshot(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    lib.mkdir()

    # Paper 1: PDF + EPUB + Web snapshot + tags + nested collections + notes
    p1_id = uuid.uuid4()
    pdf_rel = "2024/10.4100_clos_scalable-bgp.pdf"
    pdf_bytes = b"%PDF-1.4\n1 0 obj <<>> endobj\n%%EOF\n"
    pdf_disk = lib / pdf_rel
    pdf_disk.parent.mkdir(parents=True, exist_ok=True)
    pdf_disk.write_bytes(pdf_bytes)

    epub_bytes = _make_epub_bytes()
    saved_epub = await epubs.save_epub(
        _chunks(epub_bytes), paper_id=p1_id, filename="handbook.epub", root=lib, max_bytes=1024 * 1024
    )

    snap_url = "https://example.org/blog/bgp"
    saved_snap = await snapshots.capture_snapshot(
        _mock_web(snap_url, SAMPLE_HTML), paper_id=p1_id, url=snap_url, root=lib
    )

    # Paper 2: shares the exact same deduplicated PDF path (must NOT create duplicate ZIP member)
    p2_id = uuid.uuid4()
    # Paper 3: wishlist paper with no files
    p3_id = uuid.uuid4()

    items = [
        archive_svc.ArchivePaper(
            paper_id=p1_id,
            record=_rec(
                tags=["bgp", "networking"],
                collection_paths=[["Thesis", "Related work"]],
                notes_md="Notes with a < b.",
                has_pdf=True,
                relative_file_path=pdf_rel,
            ),
        ),
        archive_svc.ArchivePaper(
            paper_id=p2_id,
            record=_rec(
                identifier="10.4100/clos-copy",
                doi="10.4100/clos-copy",
                title="Clos Duplicate Ref",
                has_pdf=True,
                relative_file_path=pdf_rel,
            ),
        ),
        archive_svc.ArchivePaper(
            paper_id=p3_id,
            record=_rec(
                identifier="2405.00001",
                identifier_type=IdentifierType.arxiv,
                doi=None,
                arxiv_id="2405.00001",
                title="Wishlist Preprint",
                has_pdf=False,
                relative_file_path=None,
            ),
        ),
    ]

    result = archive_svc.build_export_archive(items, library_root=lib)
    try:
        assert result.paper_count == 3
        assert result.files_count == 3  # 1 unique PDF + 1 EPUB + 1 snapshot
        assert result.skipped_count == 0
        assert result.path.is_file()

        with zipfile.ZipFile(result.path, "r") as zf:
            names = zf.namelist()
            # No duplicate ZIP member names
            assert len(names) == len(set(names))
            assert archive_svc.BIBLIOGRAPHY_FILENAME in names
            assert archive_svc.MANIFEST_FILENAME in names
            assert pdf_rel in names
            epub_arc = f"attachments/epubs/{p1_id}/{saved_epub.id}.epub"
            snap_arc = f"attachments/snapshots/{p1_id}/{saved_snap.id}.html"
            assert epub_arc in names
            assert snap_arc in names

            # Verify Zotero RDF parses cleanly
            parsed = parse_file(zf.read(archive_svc.BIBLIOGRAPHY_FILENAME), archive_svc.BIBLIOGRAPHY_FILENAME)
            assert parsed.format == "zotero_rdf" and not parsed.problems and len(parsed.items) == 3
            by_title = {i.title: i for i in parsed.items}
            assert by_title["Scalable BGP in Clos Fabrics"].attachments == [pdf_rel]
            assert by_title["Scalable BGP in Clos Fabrics"].tags == ["bgp", "networking"]
            assert by_title["Scalable BGP in Clos Fabrics"].collections == [["Thesis", "Related work"]]
            assert by_title["Scalable BGP in Clos Fabrics"].notes == ["Notes with a < b."]

            # Verify exact binary payloads
            assert zf.read(pdf_rel) == pdf_bytes
            assert zf.read(epub_arc) == epub_bytes
            assert zf.read(snap_arc) == SAMPLE_HTML

            # Verify manifest.json structure and checksums
            manifest = json.loads(zf.read(archive_svc.MANIFEST_FILENAME).decode("utf-8"))
            assert manifest["format"] == archive_svc.ARCHIVE_FORMAT
            assert manifest["version"] == archive_svc.ARCHIVE_VERSION
            assert manifest["paper_count"] == 3
            assert manifest["bibliography"] == archive_svc.BIBLIOGRAPHY_FILENAME
            assert manifest["skipped_files"] == []
            assert len(manifest["files"]) == 4  # 2 PDF refs (deduped in ZIP) + 1 EPUB + 1 snapshot

            by_kind = {}
            for entry in manifest["files"]:
                by_kind.setdefault(entry["kind"], []).append(entry)

            assert len(by_kind["pdf"]) == 2
            assert all(e["sha256"] == hashlib.sha256(pdf_bytes).hexdigest() for e in by_kind["pdf"])
            assert all(e["archive_path"] == pdf_rel for e in by_kind["pdf"])

            (ep_entry,) = by_kind["epub"]
            assert ep_entry["archive_path"] == epub_arc
            assert ep_entry["filename"] == "handbook.epub"
            assert ep_entry["title"] == "Portable Book"
            assert ep_entry["authors"] == ["Ada Lovelace"]
            assert ep_entry["isbn"] == "9780131103627"
            assert ep_entry["sha256"] == hashlib.sha256(epub_bytes).hexdigest()

            (sn_entry,) = by_kind["snapshot"]
            assert sn_entry["archive_path"] == snap_arc
            assert sn_entry["url"] == snap_url
            assert sn_entry["title"] == "Archived Web Page"
            assert sn_entry["sha256"] == hashlib.sha256(SAMPLE_HTML).hexdigest()
    finally:
        archive_svc.cleanup_archive_file(result.path)
        assert not result.path.exists()


def test_build_archive_skips_symlinks_traversal_reserved_and_missing_files(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    lib.mkdir()
    outside_secret = tmp_path / "secret.txt"
    outside_secret.write_text("TOP SECRET", encoding="utf-8")

    # Symlink inside library pointing outside
    sym_rel = "2024/symlink.pdf"
    (lib / "2024").mkdir()
    (lib / sym_rel).symlink_to(outside_secret)

    # Symlink inside library pointing to another file inside library
    real_rel = "2024/real.pdf"
    (lib / real_rel).write_bytes(b"%PDF-1.4\n%%EOF\n")
    in_sym_rel = "2024/internal-sym.pdf"
    (lib / in_sym_rel).symlink_to(lib / real_rel)

    items = [
        archive_svc.ArchivePaper(
            paper_id=uuid.uuid4(),
            record=_rec(identifier="id-sym", title="Symlink Paper", has_pdf=True, relative_file_path=sym_rel),
        ),
        archive_svc.ArchivePaper(
            paper_id=uuid.uuid4(),
            record=_rec(
                identifier="id-insym", title="Internal Symlink Paper", has_pdf=True, relative_file_path=in_sym_rel
            ),
        ),
        archive_svc.ArchivePaper(
            paper_id=uuid.uuid4(),
            record=_rec(
                identifier="id-trav", title="Traversal Paper", has_pdf=True, relative_file_path="../secret.txt"
            ),
        ),
        archive_svc.ArchivePaper(
            paper_id=uuid.uuid4(),
            record=_rec(
                identifier="id-res", title="Reserved Paper", has_pdf=True, relative_file_path="manifest.json"
            ),
        ),
        archive_svc.ArchivePaper(
            paper_id=uuid.uuid4(),
            record=_rec(
                identifier="id-miss", title="Missing Paper", has_pdf=True, relative_file_path="2024/does-not-exist.pdf"
            ),
        ),
    ]

    result = archive_svc.build_export_archive(items, library_root=lib)
    try:
        assert result.files_count == 0
        assert result.skipped_count == 5
        with zipfile.ZipFile(result.path, "r") as zf:
            assert set(zf.namelist()) == {archive_svc.BIBLIOGRAPHY_FILENAME, archive_svc.MANIFEST_FILENAME}
            manifest = json.loads(zf.read(archive_svc.MANIFEST_FILENAME).decode("utf-8"))
            assert manifest["files"] == []
            reasons = {s["paper_identifier"]: s["reason"] for s in manifest["skipped_files"]}
            assert reasons == {
                "id-sym": "unsafe_path",
                "id-insym": "unreadable",
                "id-trav": "unsafe_path",
                "id-res": "unsafe_path",
                "id-miss": "missing",
            }
    finally:
        archive_svc.cleanup_archive_file(result.path)


def test_build_archive_enforces_size_limit_and_cleans_up_temp_file(tmp_path: Path, monkeypatch) -> None:
    lib = tmp_path / "library"
    lib.mkdir()
    pdf_rel = "2024/big.pdf"
    (lib / "2024").mkdir()
    (lib / pdf_rel).write_bytes(b"%PDF-1.4\n" + b"X" * 4096)

    created_tmp: list[Path] = []
    real_mkstemp = archive_svc.tempfile.mkstemp

    def _spy_mkstemp(*args, **kwargs):
        fd, name = real_mkstemp(*args, **kwargs)
        created_tmp.append(Path(name))
        return fd, name

    monkeypatch.setattr(archive_svc.tempfile, "mkstemp", _spy_mkstemp)

    item = archive_svc.ArchivePaper(
        paper_id=uuid.uuid4(),
        record=_rec(has_pdf=True, relative_file_path=pdf_rel),
    )
    with pytest.raises(archive_svc.ArchiveTooLarge):
        archive_svc.build_export_archive([item], library_root=lib, max_archive_bytes=2048)

    assert len(created_tmp) == 1
    assert not created_tmp[0].exists()


def test_build_archive_empty_items(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    lib.mkdir()
    result = archive_svc.build_export_archive([], library_root=lib)
    try:
        assert (result.paper_count, result.files_count, result.skipped_count) == (0, 0, 0)
        with zipfile.ZipFile(result.path, "r") as zf:
            assert set(zf.namelist()) == {archive_svc.BIBLIOGRAPHY_FILENAME, archive_svc.MANIFEST_FILENAME}
            manifest = json.loads(zf.read(archive_svc.MANIFEST_FILENAME).decode("utf-8"))
            assert manifest["paper_count"] == 0
            assert manifest["files"] == []
            assert manifest["skipped_files"] == []
    finally:
        archive_svc.cleanup_archive_file(result.path)
