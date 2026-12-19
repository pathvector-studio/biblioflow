"""EPUB attachment validation, metadata extraction, storage, and API tests (specs/epub.md)."""

from __future__ import annotations

import hashlib
import io
import uuid
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from app.services import epubs
from app.services.epubs import EPUB_DOWNLOAD_CSP, EPUB_MEDIA_TYPE, EpubError
from tests.helpers import join_workspace, make_meta

API = "/api/v1"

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
    <dc:title>  Distributed   Systems Handbook  </dc:title>
    <dc:creator>Ada Lovelace</dc:creator>
    <dc:creator>Grace Hopper</dc:creator>
    <dc:identifier id="pub-id" opf:scheme="ISBN">978-0-13-110362-7</dc:identifier>
  </metadata>
</package>
"""


def _build_epub(
    *,
    mimetype: bytes | None = b"application/epub+zip",
    container_xml: bytes | str | None = DEFAULT_CONTAINER_XML,
    opf_path: str = "OEBPS/content.opf",
    opf_xml: bytes | str | None = DEFAULT_OPF_XML,
    extra_entries: dict[str, bytes] | None = None,
    symlink_entry: str | None = None,
) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if mimetype is not None:
            zf.writestr("mimetype", mimetype, compress_type=zipfile.ZIP_STORED)
        if container_xml is not None:
            zf.writestr("META-INF/container.xml", container_xml)
        if opf_xml is not None:
            zf.writestr(opf_path, opf_xml)
        for name, data in (extra_entries or {}).items():
            zf.writestr(name, data)
        if symlink_entry is not None:
            info = zipfile.ZipInfo(symlink_entry)
            info.external_attr = (0o120777) << 16
            zf.writestr(info, "/etc/passwd")
    return buf.getvalue()


async def _chunks(data: bytes, chunk_size: int = 4096) -> AsyncIterator[bytes]:
    for i in range(0, len(data), chunk_size):
        yield data[i : i + chunk_size]


def _no_leftovers(root: Path, paper_id: uuid.UUID) -> bool:
    inc = root / ".incoming"
    epub_dir = root / "epubs" / str(paper_id)
    inc_empty = (not inc.exists()) or not list(inc.iterdir())
    epub_empty = (not epub_dir.exists()) or not list(epub_dir.iterdir())
    return inc_empty and epub_empty


# ------------------------------------------------------------------ unit / service tests (no DB required)


async def test_service_save_list_download_delete_and_purge(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()
    raw = _build_epub()

    saved = await epubs.save_epub(
        _chunks(raw),
        paper_id=paper_id,
        filename="my-book.epub",
        root=tmp_path,
        max_bytes=5 * 1024 * 1024,
    )
    assert saved.filename == "my-book.epub"
    assert saved.title == "Distributed Systems Handbook"
    assert saved.authors == ["Ada Lovelace", "Grace Hopper"]
    assert saved.isbn == "9780131103627"
    assert saved.size == len(raw)
    assert len(saved.sha256) == 64

    listed = epubs.list_epubs(paper_id, tmp_path)
    assert [e.id for e in listed] == [saved.id]

    path, dl_name, sha = epubs.get_epub_file(paper_id, saved.id, tmp_path)
    assert path.read_bytes() == raw
    assert dl_name == "my-book.epub"
    assert sha == saved.sha256

    assert epubs.delete_epub(paper_id, saved.id, tmp_path) is True
    assert epubs.delete_epub(paper_id, saved.id, tmp_path) is False
    assert epubs.list_epubs(paper_id, tmp_path) == []

    # Re-save and verify purge_for_paper removes everything
    saved2 = await epubs.save_epub(
        _chunks(raw),
        paper_id=paper_id,
        filename="second.epub",
        root=tmp_path,
        max_bytes=5 * 1024 * 1024,
    )
    assert len(epubs.list_epubs(paper_id, tmp_path)) == 1
    epubs.purge_for_paper(paper_id, tmp_path)
    assert epubs.list_epubs(paper_id, tmp_path) == []
    with pytest.raises(FileNotFoundError):
        epubs.get_epub_file(paper_id, saved2.id, tmp_path)


async def test_service_extracts_isbn10_and_urn_and_handles_missing_metadata(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()
    opf_isbn10 = """<?xml version="1.0" encoding="UTF-8"?>
    <package xmlns="http://www.idpf.org/2007/opf" version="2.0">
      <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
        <dc:title>The C Programming Language</dc:title>
        <dc:creator>Brian W. Kernighan</dc:creator>
        <dc:creator>Brian W. Kernighan</dc:creator>
        <dc:identifier>urn:isbn:0-13-110362-8</dc:identifier>
      </metadata>
    </package>
    """
    saved = await epubs.save_epub(
        _chunks(_build_epub(opf_xml=opf_isbn10)),
        paper_id=paper_id,
        filename="../evil/path/book",
        root=tmp_path,
        max_bytes=5 * 1024 * 1024,
    )
    assert saved.title == "The C Programming Language"
    assert saved.authors == ["Brian W. Kernighan"]  # deduplicated
    assert saved.isbn == "0131103628"
    assert saved.filename == "book.epub"  # sanitized basename + .epub

    opf_minimal = """<?xml version="1.0" encoding="UTF-8"?>
    <package xmlns="http://www.idpf.org/2007/opf" version="3.0">
      <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
        <dc:identifier>urn:uuid:12345678-1234-1234-1234-123456789abc</dc:identifier>
      </metadata>
    </package>
    """
    saved_min = await epubs.save_epub(
        _chunks(_build_epub(opf_xml=opf_minimal)),
        paper_id=paper_id,
        filename="minimal.epub",
        root=tmp_path,
        max_bytes=5 * 1024 * 1024,
    )
    assert saved_min.title is None
    assert saved_min.authors == []
    assert saved_min.isbn is None


@pytest.mark.parametrize(
    "bad_bytes",
    [
        b"",  # empty
        b"not a zip file at all",  # non-ZIP
        _build_epub()[:32],  # truncated ZIP
        _build_epub(mimetype=None),  # missing mimetype
        _build_epub(mimetype=b"application/pdf"),  # wrong mimetype
        _build_epub(container_xml=None),  # missing container.xml
        _build_epub(container_xml=b"<container><not-valid-xml"),  # malformed container XML
        _build_epub(opf_xml=None),  # missing OPF referenced by container.xml
        _build_epub(opf_xml=b"<package><broken"),  # malformed OPF XML
        _build_epub(
            opf_xml=(
                b'<?xml version="1.0"?>'
                b'<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;">]>'
                b'<package xmlns:dc="http://purl.org/dc/elements/1.1/"><metadata><dc:title>&lol2;</dc:title></metadata></package>'
            )
        ),  # DTD / ENTITY expansion attack
    ],
)
async def test_service_rejects_broken_epubs_without_leftovers(tmp_path: Path, bad_bytes: bytes) -> None:
    paper_id = uuid.uuid4()
    with pytest.raises(EpubError) as exc:
        await epubs.save_epub(
            _chunks(bad_bytes),
            paper_id=paper_id,
            filename="broken.epub",
            root=tmp_path,
            max_bytes=5 * 1024 * 1024,
        )
    assert exc.value.status_code == 422
    assert _no_leftovers(tmp_path, paper_id)


@pytest.mark.parametrize(
    "bad_epub",
    [
        _build_epub(extra_entries={"../evil.txt": b"pwn"}),
        _build_epub(extra_entries={"OEBPS/../../evil.txt": b"pwn"}),
        _build_epub(extra_entries={"/etc/passwd": b"root:x:0:0"}),
        _build_epub(extra_entries={"OEBPS\\evil.txt": b"pwn"}),
        _build_epub(extra_entries={"C:evil.txt": b"pwn"}),
        _build_epub(symlink_entry="OEBPS/link.txt"),
        _build_epub(
            container_xml=(
                '<?xml version="1.0"?>'
                '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                '<rootfiles><rootfile full-path="../OEBPS/content.opf"/></rootfiles>'
                "</container>"
            )
        ),
    ],
)
async def test_service_rejects_path_traversal_and_symlinks_in_zip(tmp_path: Path, bad_epub: bytes) -> None:
    paper_id = uuid.uuid4()
    with pytest.raises(EpubError) as exc:
        await epubs.save_epub(
            _chunks(bad_epub),
            paper_id=paper_id,
            filename="traversal.epub",
            root=tmp_path,
            max_bytes=5 * 1024 * 1024,
        )
    assert exc.value.status_code == 422
    assert _no_leftovers(tmp_path, paper_id)


async def test_service_enforces_size_and_per_paper_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paper_id = uuid.uuid4()
    raw = _build_epub()

    with pytest.raises(EpubError) as e_big:
        await epubs.save_epub(
            _chunks(raw),
            paper_id=paper_id,
            filename="too-big.epub",
            root=tmp_path,
            max_bytes=100,
        )
    assert e_big.value.status_code == 413
    assert _no_leftovers(tmp_path, paper_id)

    monkeypatch.setattr(epubs, "MAX_EPUBS_PER_PAPER", 2)
    await epubs.save_epub(_chunks(raw), paper_id=paper_id, filename="a.epub", root=tmp_path, max_bytes=1024 * 1024)
    await epubs.save_epub(_chunks(raw), paper_id=paper_id, filename="b.epub", root=tmp_path, max_bytes=1024 * 1024)
    with pytest.raises(EpubError) as e_lim:
        await epubs.save_epub(_chunks(raw), paper_id=paper_id, filename="c.epub", root=tmp_path, max_bytes=1024 * 1024)
    assert e_lim.value.status_code == 409


# ------------------------------------------------------------------ API integration tests (require DB)


async def _create_paper(c, resolver, doi="10.1145/3651891"):
    resolver.add(make_meta(doi))
    r = await c.post(f"{API}/papers/metadata-only", json={"identifier": doi})
    assert r.status_code == 201, r.text
    return r.json()


async def test_api_lifecycle_and_download_headers(login, resolver, storage) -> None:
    _, c = await login("epub-owner@example.com")
    paper = await _create_paper(c, resolver)
    pid = paper["id"]
    raw = _build_epub()

    # Initially empty
    r0 = await c.get(f"{API}/papers/{pid}/epubs")
    assert r0.status_code == 200 and r0.json() == []

    # Upload
    r1 = await c.post(
        f"{API}/papers/{pid}/epubs",
        files={"file": ("handbook.epub", raw, EPUB_MEDIA_TYPE)},
    )
    assert r1.status_code == 201, r1.text
    item = r1.json()
    assert item["filename"] == "handbook.epub"
    assert item["title"] == "Distributed Systems Handbook"
    assert item["authors"] == ["Ada Lovelace", "Grace Hopper"]
    assert item["isbn"] == "9780131103627"
    eid = item["id"]

    # List
    r2 = await c.get(f"{API}/papers/{pid}/epubs")
    assert r2.status_code == 200
    assert [e["id"] for e in r2.json()] == [eid]

    # Download with attachment disposition, strict sandbox CSP, and ETag / 304
    r3 = await c.get(f"{API}/papers/{pid}/epubs/{eid}/download")
    assert r3.status_code == 200
    assert r3.content == raw
    assert r3.headers["content-type"].startswith(EPUB_MEDIA_TYPE)
    assert "attachment" in r3.headers["content-disposition"]
    assert r3.headers["content-security-policy"] == EPUB_DOWNLOAD_CSP
    assert r3.headers["x-content-type-options"] == "nosniff"
    etag = r3.headers["etag"]
    r3_304 = await c.get(f"{API}/papers/{pid}/epubs/{eid}/download", headers={"If-None-Match": etag})
    assert r3_304.status_code == 304

    # Broken EPUB and path traversal ZIP rejected with 422
    r_bad = await c.post(
        f"{API}/papers/{pid}/epubs",
        files={"file": ("bad.epub", b"not-a-zip", EPUB_MEDIA_TYPE)},
    )
    assert r_bad.status_code == 422
    r_trav = await c.post(
        f"{API}/papers/{pid}/epubs",
        files={"file": ("trav.epub", _build_epub(extra_entries={"../escape.txt": b"x"}), EPUB_MEDIA_TYPE)},
    )
    assert r_trav.status_code == 422

    # Delete
    r4 = await c.delete(f"{API}/papers/{pid}/epubs/{eid}")
    assert r4.status_code == 204
    assert (await c.delete(f"{API}/papers/{pid}/epubs/{eid}")).status_code == 404
    assert (await c.get(f"{API}/papers/{pid}/epubs/{eid}/download")).status_code == 404


async def test_api_rbac_scopes_and_permanent_delete_purge(login, pat_client, resolver, storage) -> None:
    _, c_owner = await login("epub-ws-owner@example.com")
    _, c_viewer = await login("epub-ws-viewer@example.com")
    _, c_outsider = await login("epub-ws-outsider@example.com")

    ws_id = (await c_owner.post(f"{API}/workspaces", json={"name": "EPUB Lab"})).json()["id"]
    await join_workspace(c_owner, c_viewer, ws_id, "epub-ws-viewer@example.com", "viewer")

    resolver.add(make_meta("10.1145/8888888"))
    paper = (
        await c_owner.post(f"{API}/papers/metadata-only", json={"identifier": "10.1145/8888888", "workspace_id": ws_id})
    ).json()
    pid = paper["id"]
    raw = _build_epub()

    # Owner uploads EPUB
    item = (
        await c_owner.post(
            f"{API}/papers/{pid}/epubs",
            files={"file": ("lab.epub", raw, EPUB_MEDIA_TYPE)},
        )
    ).json()
    eid = item["id"]

    # Viewer can list and download, cannot upload or delete (404)
    assert (await c_viewer.get(f"{API}/papers/{pid}/epubs")).status_code == 200
    assert (await c_viewer.get(f"{API}/papers/{pid}/epubs/{eid}/download")).status_code == 200
    assert (
        await c_viewer.post(f"{API}/papers/{pid}/epubs", files={"file": ("v.epub", raw, EPUB_MEDIA_TYPE)})
    ).status_code == 404
    assert (await c_viewer.delete(f"{API}/papers/{pid}/epubs/{eid}")).status_code == 404

    # Outsider gets 404 everywhere
    assert (await c_outsider.get(f"{API}/papers/{pid}/epubs")).status_code == 404
    assert (await c_outsider.get(f"{API}/papers/{pid}/epubs/{eid}/download")).status_code == 404
    assert (
        await c_outsider.post(f"{API}/papers/{pid}/epubs", files={"file": ("o.epub", raw, EPUB_MEDIA_TYPE)})
    ).status_code == 404

    # Read-only PAT can list/download, gets 403 on write endpoints
    c_ro = await pat_client(c_owner, scopes=("read:papers",))
    assert (await c_ro.get(f"{API}/papers/{pid}/epubs")).status_code == 200
    assert (await c_ro.get(f"{API}/papers/{pid}/epubs/{eid}/download")).status_code == 200
    assert (
        await c_ro.post(f"{API}/papers/{pid}/epubs", files={"file": ("ro.epub", raw, EPUB_MEDIA_TYPE)})
    ).status_code == 403
    assert (await c_ro.delete(f"{API}/papers/{pid}/epubs/{eid}")).status_code == 403

    # Owner trash + permanent delete -> epubs directory purged
    assert (await c_owner.delete(f"{API}/papers/{pid}")).status_code == 204
    assert (await c_owner.get(f"{API}/papers/{pid}/epubs")).status_code == 404  # trashed
    assert (await c_owner.delete(f"{API}/papers/{pid}/permanent")).status_code == 204
    assert not (storage.library / "epubs" / pid).exists()


async def test_service_xml_dtd_in_container_null_entry_and_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paper_id = uuid.uuid4()
    dtd_container = (
        b'<?xml version="1.0"?>'
        b'<!DOCTYPE c [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        b'<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        b'<rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>'
    )
    for bad in (
        _build_epub(container_xml=dtd_container),
        _build_epub(mimetype=b"application/epub+zip" + b" " * 100),  # > MAX_MIMETYPE_BYTES
    ):
        with pytest.raises(EpubError) as exc:
            await epubs.save_epub(_chunks(bad), paper_id=paper_id, filename="bad.epub", root=tmp_path, max_bytes=1024 * 1024)
        assert exc.value.status_code == 422
        assert _no_leftovers(tmp_path, paper_id)

    # Null byte in member name is rejected directly (Python's ZipInfo strips NUL on write)
    with pytest.raises(EpubError) as exc_nul:
        epubs._validate_zip_member_name("OEBPS/bad\x00name.txt")
    assert exc_nul.value.status_code == 422

    # Too many ZIP entries
    monkeypatch.setattr(epubs, "MAX_ZIP_ENTRIES", 4)
    many = _build_epub(extra_entries={f"OEBPS/f{i}.xhtml": b"<html/>" for i in range(5)})
    with pytest.raises(EpubError) as exc_many:
        await epubs.save_epub(_chunks(many), paper_id=paper_id, filename="many.epub", root=tmp_path, max_bytes=1024 * 1024)
    assert exc_many.value.status_code == 422
    assert _no_leftovers(tmp_path, paper_id)


async def test_service_filename_sanitization_and_author_cap(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()
    creators = "".join(f"<dc:creator>Author {i}</dc:creator>" for i in range(60))
    opf = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">'
        f"<dc:title>Book</dc:title>{creators}"
        "<dc:identifier>9780262033849</dc:identifier>"  # invalid checksum
        "<dc:identifier>9780262033848</dc:identifier>"  # fallback valid ISBN
        '<dc:identifier opf:scheme="ISBN">978-0-13-110362-7</dc:identifier>'  # explicit preferred
        "</metadata></package>"
    )
    raw = _build_epub(opf_xml=opf)
    saved = await epubs.save_epub(_chunks(raw), paper_id=paper_id, filename="...", root=tmp_path, max_bytes=1024 * 1024)
    assert saved.filename.endswith(".epub") and saved.filename != ".epub"
    assert len(saved.authors) == epubs.MAX_AUTHORS
    assert saved.isbn == "9780131103627"

    long_name = "a" * 250 + ".epub"
    saved_long = await epubs.save_epub(_chunks(raw), paper_id=paper_id, filename=long_name, root=tmp_path, max_bytes=1024 * 1024)
    assert len(saved_long.filename) <= epubs.MAX_FILENAME_LEN
    assert saved_long.filename.endswith(".epub")


async def test_api_editor_cross_paper_idor_trash_restore_and_rate_limit(
    login, resolver, storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api.v1 import epubs as epubs_api

    _, owner = await login("epub-ed-owner@example.com")
    _, editor = await login("epub-ed@example.com")
    ws_id = (await owner.post(f"{API}/workspaces", json={"name": "EPUB Shared"})).json()["id"]
    await join_workspace(owner, editor, ws_id, "epub-ed@example.com", "editor")

    p1 = (await owner.post(f"{API}/papers/metadata-only", json={"title": "Book 1", "workspace_id": ws_id})).json()
    p2 = (await owner.post(f"{API}/papers/metadata-only", json={"title": "Book 2", "workspace_id": ws_id})).json()
    raw = _build_epub()

    # Editor can upload
    r = await editor.post(f"{API}/papers/{p1['id']}/epubs", files={"file": ("b1.epub", raw, EPUB_MEDIA_TYPE)})
    assert r.status_code == 201, r.text
    eid = r.json()["id"]

    # Cross-paper IDOR: epub of p1 is not reachable via p2
    assert (await editor.get(f"{API}/papers/{p2['id']}/epubs/{eid}/download")).status_code == 404
    assert (await editor.delete(f"{API}/papers/{p2['id']}/epubs/{eid}")).status_code == 404

    # Trashed paper blocks all epub endpoints; restore brings epub back
    assert (await owner.delete(f"{API}/papers/{p1['id']}")).status_code == 204
    assert (
        await editor.post(f"{API}/papers/{p1['id']}/epubs", files={"file": ("b.epub", raw, EPUB_MEDIA_TYPE)})
    ).status_code == 404
    assert (await editor.get(f"{API}/papers/{p1['id']}/epubs/{eid}/download")).status_code == 404
    assert (await editor.delete(f"{API}/papers/{p1['id']}/epubs/{eid}")).status_code == 404
    assert (await owner.post(f"{API}/papers/{p1['id']}/restore")).status_code == 200
    assert (await editor.get(f"{API}/papers/{p1['id']}/epubs/{eid}/download")).status_code == 200
    assert (await editor.delete(f"{API}/papers/{p1['id']}/epubs/{eid}")).status_code == 204

    # Rate limit returns 429
    monkeypatch.setattr(epubs_api, "USER_RATE_LIMIT", 1)
    assert (
        await owner.post(f"{API}/papers/{p2['id']}/epubs", files={"file": ("ok.epub", raw, EPUB_MEDIA_TYPE)})
    ).status_code == 201
    assert (
        await owner.post(f"{API}/papers/{p2['id']}/epubs", files={"file": ("lim.epub", raw, EPUB_MEDIA_TYPE)})
    ).status_code == 429


# ------------------------------------------------------------------ additional boundary tests


async def test_service_size_exact_boundary_and_xml_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paper_id = uuid.uuid4()
    raw = _build_epub()

    # Exact file size limit succeeds; 1 byte over fails with 413 and leaves no leftovers.
    saved = await epubs.save_epub(
        _chunks(raw), paper_id=paper_id, filename="exact.epub", root=tmp_path, max_bytes=len(raw)
    )
    assert saved.size == len(raw)
    assert epubs.delete_epub(paper_id, saved.id, tmp_path) is True

    with pytest.raises(EpubError) as exc_over:
        await epubs.save_epub(
            _chunks(raw), paper_id=paper_id, filename="over.epub", root=tmp_path, max_bytes=len(raw) - 1
        )
    assert exc_over.value.status_code == 413
    assert _no_leftovers(tmp_path, paper_id)

    # Exact MAX_MIMETYPE_BYTES (64) succeeds; 65 bytes fails with 422.
    pad_exact = b" " * (epubs.MAX_MIMETYPE_BYTES - len(EPUB_MEDIA_TYPE))
    ok_mime = _build_epub(mimetype=EPUB_MEDIA_TYPE.encode("ascii") + pad_exact)
    saved_mime = await epubs.save_epub(
        _chunks(ok_mime), paper_id=paper_id, filename="mime64.epub", root=tmp_path, max_bytes=1024 * 1024
    )
    assert epubs.delete_epub(paper_id, saved_mime.id, tmp_path) is True

    bad_mime = _build_epub(mimetype=EPUB_MEDIA_TYPE.encode("ascii") + pad_exact + b" ")
    with pytest.raises(EpubError) as exc_mime:
        await epubs.save_epub(
            _chunks(bad_mime), paper_id=paper_id, filename="mime65.epub", root=tmp_path, max_bytes=1024 * 1024
        )
    assert exc_mime.value.status_code == 422
    assert _no_leftovers(tmp_path, paper_id)

    # MAX_XML_BYTES boundary for both container.xml and OPF.
    opf_bytes = DEFAULT_OPF_XML.encode("utf-8")
    container_bytes = DEFAULT_CONTAINER_XML.encode("utf-8")
    monkeypatch.setattr(epubs, "MAX_XML_BYTES", max(len(opf_bytes), len(container_bytes)))
    saved_xml = await epubs.save_epub(
        _chunks(_build_epub()), paper_id=paper_id, filename="xml-ok.epub", root=tmp_path, max_bytes=1024 * 1024
    )
    assert epubs.delete_epub(paper_id, saved_xml.id, tmp_path) is True

    monkeypatch.setattr(epubs, "MAX_XML_BYTES", len(opf_bytes) - 1)
    with pytest.raises(EpubError) as exc_opf:
        await epubs.save_epub(
            _chunks(_build_epub()), paper_id=paper_id, filename="opf-big.epub", root=tmp_path, max_bytes=1024 * 1024
        )
    assert exc_opf.value.status_code == 422
    assert _no_leftovers(tmp_path, paper_id)

    monkeypatch.setattr(epubs, "MAX_XML_BYTES", len(container_bytes) - 1)
    with pytest.raises(EpubError) as exc_cont:
        await epubs.save_epub(
            _chunks(_build_epub()), paper_id=paper_id, filename="cont-big.epub", root=tmp_path, max_bytes=1024 * 1024
        )
    assert exc_cont.value.status_code == 422
    assert _no_leftovers(tmp_path, paper_id)


def _build_encrypted_entry_epub() -> bytes:
    """Create a ZIP whose OPF entry has the encryption flag bit (0x1) set."""
    raw = bytearray(_build_epub())
    # Mark both local file header and central directory general-purpose bit flag for OEBPS/content.opf.
    target = b"OEBPS/content.opf"
    lfh = raw.find(b"PK\x03\x04", 0)
    while lfh != -1:
        name_len = int.from_bytes(raw[lfh + 26 : lfh + 28], "little")
        if raw[lfh + 30 : lfh + 30 + name_len] == target:
            raw[lfh + 6] |= 0x01
            break
        lfh = raw.find(b"PK\x03\x04", lfh + 4)
    cdh = raw.find(b"PK\x01\x02", 0)
    while cdh != -1:
        name_len = int.from_bytes(raw[cdh + 28 : cdh + 30], "little")
        if raw[cdh + 46 : cdh + 46 + name_len] == target:
            raw[cdh + 8] |= 0x01
            break
        cdh = raw.find(b"PK\x01\x02", cdh + 4)
    return bytes(raw)


def _build_corrupt_crc_epub() -> bytes:
    """Flip bytes inside the compressed OPF stream so ZipFile.open().read() fails CRC/zlib checks."""
    raw = bytearray(_build_epub())
    target = b"OEBPS/content.opf"
    lfh = raw.find(b"PK\x03\x04", 0)
    while lfh != -1:
        name_len = int.from_bytes(raw[lfh + 26 : lfh + 28], "little")
        extra_len = int.from_bytes(raw[lfh + 28 : lfh + 30], "little")
        if raw[lfh + 30 : lfh + 30 + name_len] == target:
            data_start = lfh + 30 + name_len + extra_len
            raw[data_start] ^= 0xFF
            raw[data_start + 1] ^= 0xFF
            break
        lfh = raw.find(b"PK\x03\x04", lfh + 4)
    return bytes(raw)


@pytest.mark.parametrize(
    "bad_epub",
    [
        _build_encrypted_entry_epub(),
        _build_corrupt_crc_epub(),
        _build_epub(
            container_xml=(
                '<?xml version="1.0"?>'
                '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                "<rootfiles></rootfiles></container>"
            )
        ),
        _build_epub(
            container_xml=(
                '<?xml version="1.0"?>'
                '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                '<rootfiles><rootfile full-path="   "/></rootfiles></container>'
            )
        ),
        _build_epub(
            container_xml=(
                '<?xml version="1.0"?>'
                '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                '<rootfiles><rootfile full-path="/OEBPS/content.opf"/></rootfiles></container>'
            )
        ),
        _build_epub(
            container_xml=(
                '<?xml version="1.0"?>'
                '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                '<rootfiles><rootfile full-path="OEBPS\\content.opf"/></rootfiles></container>'
            )
        ),
        _build_epub(
            container_xml=(
                '<?xml version="1.0"?>'
                '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                '<rootfiles><rootfile full-path="C:content.opf"/></rootfiles></container>'
            )
        ),
        _build_epub(
            opf_xml=(
                b'<?xml version="1.0"?>'
                b"<!DOCTYPE package>"
                b'<package xmlns="http://www.idpf.org/2007/opf" version="3.0"><metadata/></package>'
            )
        ),
        _build_epub(
            opf_xml=(
                b'<?xml version="1.0"?>'
                b'<!DOCTYPE package SYSTEM "http://127.0.0.1/evil.dtd">'
                b'<package xmlns="http://www.idpf.org/2007/opf" version="3.0"><metadata/></package>'
            )
        ),
    ],
)
async def test_service_rejects_encrypted_corrupt_rootfile_and_dtd_variants(tmp_path: Path, bad_epub: bytes) -> None:
    paper_id = uuid.uuid4()
    with pytest.raises(EpubError) as exc:
        await epubs.save_epub(
            _chunks(bad_epub), paper_id=paper_id, filename="bad.epub", root=tmp_path, max_bytes=1024 * 1024
        )
    assert exc.value.status_code == 422
    assert _no_leftovers(tmp_path, paper_id)


@pytest.mark.parametrize(
    "raw_name",
    [
        "..\\..\\evil.epub",
        'bad"\r\nX-Injected: 1.epub',
        "   ",
        "",
        None,
    ],
)
async def test_service_sanitizes_traversal_and_control_char_filenames(tmp_path: Path, raw_name: str | None) -> None:
    paper_id = uuid.uuid4()
    saved = await epubs.save_epub(
        _chunks(_build_epub()), paper_id=paper_id, filename=raw_name, root=tmp_path, max_bytes=1024 * 1024
    )
    assert saved.filename.endswith(".epub")
    assert saved.filename != ".epub"
    for forbidden in ("/", "\\", "\r", "\n", '"', "\x00", ".."):
        assert forbidden not in saved.filename


async def test_service_duplicate_attachment_real_limit_and_freeing_slot(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()
    raw = _build_epub()

    # Uploading identical bytes twice creates two distinct attachments with the same sha256.
    first = await epubs.save_epub(
        _chunks(raw), paper_id=paper_id, filename="dup.epub", root=tmp_path, max_bytes=1024 * 1024
    )
    second = await epubs.save_epub(
        _chunks(raw), paper_id=paper_id, filename="dup.epub", root=tmp_path, max_bytes=1024 * 1024
    )
    assert first.id != second.id
    assert first.sha256 == second.sha256
    listed = epubs.list_epubs(paper_id, tmp_path)
    assert [e.id for e in listed] == [second.id, first.id]

    # Deleting one duplicate leaves the other intact.
    assert epubs.delete_epub(paper_id, first.id, tmp_path) is True
    path, _, sha = epubs.get_epub_file(paper_id, second.id, tmp_path)
    assert path.read_bytes() == raw and sha == second.sha256

    # Fill up to the real MAX_EPUBS_PER_PAPER (20) limit.
    saved_ids = [second.id]
    for i in range(epubs.MAX_EPUBS_PER_PAPER - 1):
        item = await epubs.save_epub(
            _chunks(raw), paper_id=paper_id, filename=f"book-{i}.epub", root=tmp_path, max_bytes=1024 * 1024
        )
        saved_ids.append(item.id)
    assert len(epubs.list_epubs(paper_id, tmp_path)) == epubs.MAX_EPUBS_PER_PAPER

    # 21st fails with 409 and leaves no staging leftovers.
    with pytest.raises(EpubError) as exc_lim:
        await epubs.save_epub(
            _chunks(raw), paper_id=paper_id, filename="overflow.epub", root=tmp_path, max_bytes=1024 * 1024
        )
    assert exc_lim.value.status_code == 409
    inc = tmp_path / ".incoming"
    assert (not inc.exists()) or not list(inc.iterdir())

    # Deleting one frees a slot so a new upload succeeds.
    assert epubs.delete_epub(paper_id, saved_ids[0], tmp_path) is True
    replacement = await epubs.save_epub(
        _chunks(raw), paper_id=paper_id, filename="replacement.epub", root=tmp_path, max_bytes=1024 * 1024
    )
    assert len(epubs.list_epubs(paper_id, tmp_path)) == epubs.MAX_EPUBS_PER_PAPER
    assert replacement.id not in saved_ids


async def test_service_skips_corrupted_meta_and_symlinked_files(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()
    saved = await epubs.save_epub(
        _chunks(_build_epub()), paper_id=paper_id, filename="ok.epub", root=tmp_path, max_bytes=1024 * 1024
    )
    epub_dir = tmp_path / "epubs" / str(paper_id)

    # Corrupted .meta.json is skipped by list_epubs.
    bad_meta_id = uuid.uuid4()
    (epub_dir / f"{bad_meta_id}.meta.json").write_text("{not-json", encoding="utf-8")
    (epub_dir / f"{bad_meta_id}.epub").write_bytes(b"x")

    # Symlinked .epub is skipped by list_epubs and rejected by get_epub_file.
    sym_id = uuid.uuid4()
    outside = tmp_path / "secret.txt"
    outside.write_text("secret", encoding="utf-8")
    (epub_dir / f"{sym_id}.epub").symlink_to(outside)
    (epub_dir / f"{sym_id}.meta.json").write_text(
        (epub_dir / f"{saved.id}.meta.json").read_text(encoding="utf-8").replace(str(saved.id), str(sym_id)),
        encoding="utf-8",
    )

    assert [e.id for e in epubs.list_epubs(paper_id, tmp_path)] == [saved.id]
    with pytest.raises(FileNotFoundError):
        epubs.get_epub_file(paper_id, bad_meta_id, tmp_path)
    with pytest.raises(FileNotFoundError):
        epubs.get_epub_file(paper_id, sym_id, tmp_path)


async def test_api_size_limit_dtd_duplicate_and_limit_slot_freeing(
    login, resolver, storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, c = await login("epub-bound@example.com")
    paper = await _create_paper(c, resolver, doi="10.1145/3651892")
    pid = paper["id"]
    raw = _build_epub()

    # Over MAX_UPLOAD_MB (1 MiB in test settings) -> 413 with no leftovers.
    oversized = b"0" * (1024 * 1024 + 1)
    r_big = await c.post(
        f"{API}/papers/{pid}/epubs",
        files={"file": ("huge.epub", oversized, EPUB_MEDIA_TYPE)},
    )
    assert r_big.status_code == 413
    assert _no_leftovers(storage.library, uuid.UUID(pid))

    # DTD/ENTITY inside OPF -> 422 with no leftovers.
    dtd_epub = _build_epub(
        opf_xml=(
            b'<?xml version="1.0"?>'
            b'<!DOCTYPE d [<!ENTITY e "boom">]>'
            b'<package xmlns="http://www.idpf.org/2007/opf" version="3.0"><metadata/></package>'
        )
    )
    r_dtd = await c.post(
        f"{API}/papers/{pid}/epubs",
        files={"file": ("dtd.epub", dtd_epub, EPUB_MEDIA_TYPE)},
    )
    assert r_dtd.status_code == 422
    assert _no_leftovers(storage.library, uuid.UUID(pid))

    # Traversal + header-injection filename is sanitized on upload and safe on download.
    r_name = await c.post(
        f"{API}/papers/{pid}/epubs",
        files={"file": ('../../bad"\r\nX-Evil: 1.epub', raw, EPUB_MEDIA_TYPE)},
    )
    assert r_name.status_code == 201, r_name.text
    first = r_name.json()
    assert ".." not in first["filename"] and "/" not in first["filename"] and "\r" not in first["filename"]
    dl1 = await c.get(f"{API}/papers/{pid}/epubs/{first['id']}/download")
    assert dl1.status_code == 200
    assert "x-evil" not in {k.lower() for k in dl1.headers}
    etag1 = dl1.headers["etag"]

    # Duplicate upload (same bytes) succeeds with a distinct ID; listed newest-first.
    r_dup = await c.post(
        f"{API}/papers/{pid}/epubs",
        files={"file": ("dup.epub", raw, EPUB_MEDIA_TYPE)},
    )
    assert r_dup.status_code == 201, r_dup.text
    second = r_dup.json()
    assert second["id"] != first["id"]
    assert second["sha256"] == first["sha256"]
    listed = (await c.get(f"{API}/papers/{pid}/epubs")).json()
    assert [e["id"] for e in listed] == [second["id"], first["id"]]

    # Per-paper limit returns 409; deleting one frees a slot and deleted ID returns 404 even with old ETag.
    monkeypatch.setattr(epubs, "MAX_EPUBS_PER_PAPER", 2)
    r_over = await c.post(
        f"{API}/papers/{pid}/epubs",
        files={"file": ("third.epub", raw, EPUB_MEDIA_TYPE)},
    )
    assert r_over.status_code == 409

    assert (await c.delete(f"{API}/papers/{pid}/epubs/{first['id']}")).status_code == 204
    assert (
        await c.get(f"{API}/papers/{pid}/epubs/{first['id']}/download", headers={"If-None-Match": etag1})
    ).status_code == 404
    assert (await c.get(f"{API}/papers/{pid}/epubs/{second['id']}/download")).status_code == 200

    r_freed = await c.post(
        f"{API}/papers/{pid}/epubs",
        files={"file": ("freed.epub", raw, EPUB_MEDIA_TYPE)},
    )
    assert r_freed.status_code == 201


async def test_api_permissions_demotion_removal_pat_scopes_and_cross_workspace(
    login, pat_client, resolver, storage
) -> None:
    owner_u, c_owner = await login("epub-perm-owner@example.com")
    member_u, c_member = await login("epub-perm-member@example.com")
    _, c_other = await login("epub-perm-other@example.com")
    _ = owner_u

    ws1 = (await c_owner.post(f"{API}/workspaces", json={"name": "WS One"})).json()["id"]
    ws2 = (await c_other.post(f"{API}/workspaces", json={"name": "WS Two"})).json()["id"]
    await join_workspace(c_owner, c_member, ws1, "epub-perm-member@example.com", "editor")

    p1 = (await c_owner.post(f"{API}/papers/metadata-only", json={"title": "W1 Book", "workspace_id": ws1})).json()
    p2 = (await c_other.post(f"{API}/papers/metadata-only", json={"title": "W2 Book", "workspace_id": ws2})).json()
    raw = _build_epub()

    # Editor uploads EPUB in WS1.
    e1 = (
        await c_member.post(f"{API}/papers/{p1['id']}/epubs", files={"file": ("ed.epub", raw, EPUB_MEDIA_TYPE)})
    ).json()["id"]

    # Cross-workspace isolation: WS2 owner gets 404 on WS1 paper and cannot reach e1 via WS2 paper.
    assert (await c_other.get(f"{API}/papers/{p1['id']}/epubs")).status_code == 404
    assert (await c_other.get(f"{API}/papers/{p1['id']}/epubs/{e1}/download")).status_code == 404
    assert (
        await c_other.post(f"{API}/papers/{p1['id']}/epubs", files={"file": ("x.epub", raw, EPUB_MEDIA_TYPE)})
    ).status_code == 404
    assert (await c_other.delete(f"{API}/papers/{p1['id']}/epubs/{e1}")).status_code == 404
    assert (await c_other.get(f"{API}/papers/{p2['id']}/epubs/{e1}/download")).status_code == 404
    assert (await c_other.delete(f"{API}/papers/{p2['id']}/epubs/{e1}")).status_code == 404

    # Demote editor -> viewer: can still list/download, cannot upload/delete (even with write:papers PAT).
    r_demote = await c_owner.patch(f"{API}/workspaces/{ws1}/members/{member_u.id}", json={"role": "viewer"})
    assert r_demote.status_code == 200
    assert (await c_member.get(f"{API}/papers/{p1['id']}/epubs")).status_code == 200
    assert (await c_member.get(f"{API}/papers/{p1['id']}/epubs/{e1}/download")).status_code == 200
    assert (
        await c_member.post(f"{API}/papers/{p1['id']}/epubs", files={"file": ("d.epub", raw, EPUB_MEDIA_TYPE)})
    ).status_code == 404
    assert (await c_member.delete(f"{API}/papers/{p1['id']}/epubs/{e1}")).status_code == 404

    c_viewer_rw = await pat_client(c_member, scopes=("read:papers", "write:papers"))
    assert (
        await c_viewer_rw.post(f"{API}/papers/{p1['id']}/epubs", files={"file": ("p.epub", raw, EPUB_MEDIA_TYPE)})
    ).status_code == 404
    assert (await c_viewer_rw.delete(f"{API}/papers/{p1['id']}/epubs/{e1}")).status_code == 404

    # Remove member from workspace: 404 everywhere.
    assert (await c_owner.delete(f"{API}/workspaces/{ws1}/members/{member_u.id}")).status_code == 204
    assert (await c_member.get(f"{API}/papers/{p1['id']}/epubs")).status_code == 404
    assert (await c_member.get(f"{API}/papers/{p1['id']}/epubs/{e1}/download")).status_code == 404
    assert (
        await c_member.post(f"{API}/papers/{p1['id']}/epubs", files={"file": ("r.epub", raw, EPUB_MEDIA_TYPE)})
    ).status_code == 404
    assert (await c_member.delete(f"{API}/papers/{p1['id']}/epubs/{e1}")).status_code == 404

    # Write-only PAT: 403 on read endpoints, allowed on upload and delete.
    c_wo = await pat_client(c_owner, scopes=("write:papers",))
    assert (await c_wo.get(f"{API}/papers/{p1['id']}/epubs")).status_code == 403
    assert (await c_wo.get(f"{API}/papers/{p1['id']}/epubs/{e1}/download")).status_code == 403
    r_wo = await c_wo.post(f"{API}/papers/{p1['id']}/epubs", files={"file": ("wo.epub", raw, EPUB_MEDIA_TYPE)})
    assert r_wo.status_code == 201
    assert (await c_wo.delete(f"{API}/papers/{p1['id']}/epubs/{r_wo.json()['id']}")).status_code == 204

    # Malformed and nonexistent UUIDs.
    assert (await c_owner.get(f"{API}/papers/{p1['id']}/epubs/not-a-uuid/download")).status_code == 422
    assert (await c_owner.get(f"{API}/papers/{p1['id']}/epubs/{uuid.uuid4()}/download")).status_code == 404


async def test_api_empty_trash_purges_epubs_and_preserves_active_papers(login, resolver, storage) -> None:
    _, c = await login("epub-trash@example.com")
    p_trashed = (await c.post(f"{API}/papers/metadata-only", json={"title": "Trash Me"})).json()
    p_active = (await c.post(f"{API}/papers/metadata-only", json={"title": "Keep Me"})).json()
    raw = _build_epub()

    e_trashed = (
        await c.post(f"{API}/papers/{p_trashed['id']}/epubs", files={"file": ("t.epub", raw, EPUB_MEDIA_TYPE)})
    ).json()["id"]
    e_active = (
        await c.post(f"{API}/papers/{p_active['id']}/epubs", files={"file": ("a.epub", raw, EPUB_MEDIA_TYPE)})
    ).json()["id"]

    # Soft-delete p_trashed: upload to trashed paper returns 404 and leaves existing count unchanged.
    assert (await c.delete(f"{API}/papers/{p_trashed['id']}")).status_code == 204
    assert (
        await c.post(f"{API}/papers/{p_trashed['id']}/epubs", files={"file": ("nope.epub", raw, EPUB_MEDIA_TYPE)})
    ).status_code == 404
    assert [e.id for e in epubs.list_epubs(uuid.UUID(p_trashed["id"]), storage.library)] == [uuid.UUID(e_trashed)]

    # Empty trash purges trashed paper's EPUB directory while keeping active paper's EPUB intact.
    r_empty = await c.delete(f"{API}/papers/trash")
    assert r_empty.status_code == 200
    assert not (storage.library / "epubs" / p_trashed["id"]).exists()
    assert (storage.library / "epubs" / p_active["id"]).is_dir()
    assert (await c.get(f"{API}/papers/{p_active['id']}/epubs/{e_active}/download")).status_code == 200


# ------------------------------------------------------------------ further boundary tests (archive, metadata, races)


def _container_with(full_path: str) -> str:
    return (
        '<?xml version="1.0"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        f'<rootfiles><rootfile full-path="{full_path}"/></rootfiles></container>'
    )


async def test_service_rootfile_path_normalization_and_mimetype_whitespace(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()

    # "./" segments in full-path are normalized and still find the OPF entry.
    ok = _build_epub(container_xml=_container_with("OEBPS/./content.opf"))
    saved = await epubs.save_epub(_chunks(ok), paper_id=paper_id, filename="dot.epub", root=tmp_path, max_bytes=1024 * 1024)
    assert saved.title == "Distributed Systems Handbook"

    # A trailing newline in the mimetype entry is tolerated (stripped before comparison).
    nl = _build_epub(mimetype=b"application/epub+zip\n")
    saved_nl = await epubs.save_epub(_chunks(nl), paper_id=paper_id, filename="nl.epub", root=tmp_path, max_bytes=1024 * 1024)
    assert saved_nl.title == "Distributed Systems Handbook"

    # The first rootfile wins when container.xml lists several (a second, missing one is ignored).
    multi = _build_epub(
        container_xml=(
            '<?xml version="1.0"?>'
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
            '<rootfile full-path="OEBPS/content.opf"/><rootfile full-path="missing/other.opf"/>'
            "</rootfiles></container>"
        )
    )
    await epubs.save_epub(_chunks(multi), paper_id=paper_id, filename="multi.epub", root=tmp_path, max_bytes=1024 * 1024)
    assert len(epubs.list_epubs(paper_id, tmp_path)) == 3


@pytest.mark.parametrize(
    "bad_epub",
    [
        # ".." in the middle of full-path is rejected before normalization could collapse it.
        _build_epub(container_xml=_container_with("OEBPS/sub/../content.opf")),
        # full-path naming a directory that is not an entry of the archive.
        _build_epub(container_xml=_container_with("OEBPS/")),
        # The mimetype entry name is case-sensitive.
        _build_epub(mimetype=None, extra_entries={"MIMETYPE": b"application/epub+zip"}),
        # Leading junk before the media type is not stripped away.
        _build_epub(mimetype=b"xapplication/epub+zip"),
        # container.xml under a differently cased directory is not accepted.
        _build_epub(container_xml=None, extra_entries={"meta-inf/container.xml": DEFAULT_CONTAINER_XML.encode()}),
        # A ".." directory entry.
        _build_epub(extra_entries={"OEBPS/../": b""}),
        # Whitespace-only OPF is invalid XML.
        _build_epub(opf_xml=b"   \n  "),
        # Undecodable bytes in the OPF are invalid XML.
        _build_epub(opf_xml=b"\xff\xfe\x00<\x00p"),
    ],
)
async def test_service_rejects_more_archive_and_rootfile_variants(tmp_path: Path, bad_epub: bytes) -> None:
    paper_id = uuid.uuid4()
    with pytest.raises(EpubError) as exc:
        await epubs.save_epub(_chunks(bad_epub), paper_id=paper_id, filename="bad.epub", root=tmp_path, max_bytes=1024 * 1024)
    assert exc.value.status_code == 422
    assert _no_leftovers(tmp_path, paper_id)


async def test_service_metadata_fallbacks_truncation_and_isbn_rules(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()
    long_title = "T" * (epubs.MAX_TITLE_LEN + 50)
    long_author = "A" * (epubs.MAX_AUTHOR_LEN + 50)
    # No <metadata> wrapper, a blank first title, a whitespace-only creator, an ISBN marked only by
    # its id attribute, and an ISBN-13 with a checksum-valid but non-ISBN 977 prefix.
    opf = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/" version="3.0">'
        "<dc:title>   </dc:title>"
        f"<dc:title>{long_title}</dc:title>"
        "<dc:creator> \t\n </dc:creator>"
        f"<dc:creator>{long_author}</dc:creator>"
        "<dc:creator>Line\nBroken\tName</dc:creator>"
        "<dc:identifier>9771234567003</dc:identifier>"
        '<dc:identifier id="isbn-id">0-13-110362-8</dc:identifier>'
        "</package>"
    )
    saved = await epubs.save_epub(
        _chunks(_build_epub(opf_xml=opf)), paper_id=paper_id, filename="meta.epub", root=tmp_path, max_bytes=1024 * 1024
    )
    assert saved.title == "T" * epubs.MAX_TITLE_LEN
    assert saved.authors == ["A" * epubs.MAX_AUTHOR_LEN, "Line Broken Name"]
    assert saved.isbn == "0131103628"

    # Metadata is persisted and re-read verbatim (non-ASCII and unescaped XML entities kept).
    opf_unicode = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<dc:title>分散システム &amp; &lt;入門&gt;</dc:title><dc:creator>山田 太郎</dc:creator>"
        "<dc:identifier>not-an-isbn-1234567890</dc:identifier>"
        "</metadata></package>"
    )
    saved_u = await epubs.save_epub(
        _chunks(_build_epub(opf_xml=opf_unicode)), paper_id=paper_id, filename="u.epub", root=tmp_path, max_bytes=1024 * 1024
    )
    assert saved_u.title == "分散システム & <入門>"
    assert saved_u.isbn is None
    listed = {e.id: e for e in epubs.list_epubs(paper_id, tmp_path)}
    assert listed[saved_u.id].title == "分散システム & <入門>"
    assert listed[saved_u.id].authors == ["山田 太郎"]


@pytest.mark.parametrize(
    ("raw_name", "expected"),
    [
        ("a\x00b.epub", "a_b.epub"),
        ("Book.EPUB", "Book.EPUB"),
        ("book.epub.exe", "book.epub.exe.epub"),
        ("論文 第1版.epub", "論文 第1版.epub"),
        ("C:\\Users\\x\\book.epub", "book.epub"),
        ("<script>.epub", "_script_.epub"),
    ],
)
def test_service_sanitize_filename_specific_outputs(raw_name: str, expected: str) -> None:
    assert epubs._sanitize_filename(raw_name, uuid.uuid4()) == expected


async def test_service_concurrent_uploads_cannot_exceed_per_paper_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    paper_id = uuid.uuid4()
    raw = _build_epub()
    monkeypatch.setattr(epubs, "MAX_EPUBS_PER_PAPER", 1)

    async def _slow_chunks() -> AsyncIterator[bytes]:
        # Yield between chunks so every upload passes the first limit check before any is stored.
        for i in range(0, len(raw), 256):
            await asyncio.sleep(0)
            yield raw[i : i + 256]

    results = await asyncio.gather(
        *(
            epubs.save_epub(_slow_chunks(), paper_id=paper_id, filename=f"c{n}.epub", root=tmp_path, max_bytes=1024 * 1024)
            for n in range(3)
        ),
        return_exceptions=True,
    )
    ok = [r for r in results if not isinstance(r, BaseException)]
    errors = [r for r in results if isinstance(r, EpubError)]
    assert len(ok) == 1
    assert len(errors) == 2 and all(e.status_code == 409 for e in errors)
    assert [e.id for e in epubs.list_epubs(paper_id, tmp_path)] == [ok[0].id]
    inc = tmp_path / ".incoming"
    assert (not inc.exists()) or not list(inc.iterdir())


async def test_service_orphan_halves_and_symlinked_meta_delete(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()
    raw = _build_epub()
    epub_dir = tmp_path / "epubs" / str(paper_id)
    a = await epubs.save_epub(_chunks(raw), paper_id=paper_id, filename="a.epub", root=tmp_path, max_bytes=1024 * 1024)
    b = await epubs.save_epub(_chunks(raw), paper_id=paper_id, filename="b.epub", root=tmp_path, max_bytes=1024 * 1024)
    keep = await epubs.save_epub(_chunks(raw), paper_id=paper_id, filename="keep.epub", root=tmp_path, max_bytes=1024 * 1024)

    # Meta missing (e.g. a crash between the two renames) or EPUB missing with meta left behind:
    # hidden from the list, 404 on download, and delete cleans up the remaining half.
    (epub_dir / f"{a.id}.meta.json").unlink()
    (epub_dir / f"{b.id}.epub").unlink()
    assert {e.id for e in epubs.list_epubs(paper_id, tmp_path)} == {keep.id}
    for eid in (a.id, b.id):
        with pytest.raises(FileNotFoundError):
            epubs.get_epub_file(paper_id, eid, tmp_path)
        assert epubs.delete_epub(paper_id, eid, tmp_path) is True
        assert epubs.delete_epub(paper_id, eid, tmp_path) is False
    assert not (epub_dir / f"{a.id}.epub").exists()
    assert not (epub_dir / f"{b.id}.meta.json").exists()

    # A symlinked meta pointing outside the library: delete removes only the link, never its target.
    outside = tmp_path / "outside-meta.json"
    outside.write_text((epub_dir / f"{keep.id}.meta.json").read_text(encoding="utf-8"), encoding="utf-8")
    (epub_dir / f"{keep.id}.meta.json").unlink()
    (epub_dir / f"{keep.id}.meta.json").symlink_to(outside)
    assert epubs.list_epubs(paper_id, tmp_path) == []
    with pytest.raises(FileNotFoundError):
        epubs.get_epub_file(paper_id, keep.id, tmp_path)
    assert epubs.delete_epub(paper_id, keep.id, tmp_path) is True
    assert outside.is_file()
    # The now-empty per-paper directory is removed.
    assert not epub_dir.exists()


async def test_service_symlinked_paper_dir_outside_library_is_never_followed(tmp_path: Path) -> None:
    from app.services.storage.paths import PathTraversalError

    root = tmp_path / "library"
    root.mkdir()
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    victim = outside / "victim.txt"
    victim.write_text("keep", encoding="utf-8")
    paper_id = uuid.uuid4()
    (root / "epubs").mkdir()
    (root / "epubs" / str(paper_id)).symlink_to(outside, target_is_directory=True)

    epubs.purge_for_paper(paper_id, root)
    assert victim.read_text(encoding="utf-8") == "keep"
    with pytest.raises(PathTraversalError):
        epubs.list_epubs(paper_id, root)
    with pytest.raises(PathTraversalError):
        epubs.get_epub_file(paper_id, uuid.uuid4(), root)
    with pytest.raises(PathTraversalError):
        epubs.delete_epub(paper_id, uuid.uuid4(), root)
    with pytest.raises(PathTraversalError):
        await epubs.save_epub(_chunks(_build_epub()), paper_id=paper_id, filename="x.epub", root=root, max_bytes=1024 * 1024)
    assert sorted(p.name for p in outside.iterdir()) == ["victim.txt"]


async def test_api_input_validation_csrf_ai_only_pat_and_response_shape(
    login, pat_client, make_client, resolver, storage
) -> None:
    _, c = await login("epub-input@example.com")
    paper = await _create_paper(c, resolver, doi="10.1145/3651893")
    pid = paper["id"]
    raw = _build_epub()
    r0 = await c.post(f"{API}/papers/{pid}/epubs", files={"file": ("in.epub", raw, EPUB_MEDIA_TYPE)})
    assert r0.status_code == 201, r0.text
    eid = r0.json()["id"]

    # Missing file part / wrong field name / plain form value / empty upload -> 422 and nothing stored.
    assert (await c.post(f"{API}/papers/{pid}/epubs")).status_code == 422
    assert (
        await c.post(f"{API}/papers/{pid}/epubs", files={"upload": ("in.epub", raw, EPUB_MEDIA_TYPE)})
    ).status_code == 422
    assert (await c.post(f"{API}/papers/{pid}/epubs", data={"file": "not-a-file"})).status_code == 422
    assert (
        await c.post(f"{API}/papers/{pid}/epubs", files={"file": ("empty.epub", b"", EPUB_MEDIA_TYPE)})
    ).status_code == 422
    # Malformed UUIDs on every route -> 422; unknown paper / attachment -> 404.
    assert (await c.get(f"{API}/papers/not-a-uuid/epubs")).status_code == 422
    assert (await c.delete(f"{API}/papers/{pid}/epubs/not-a-uuid")).status_code == 422
    assert (
        await c.post(f"{API}/papers/not-a-uuid/epubs", files={"file": ("x.epub", raw, EPUB_MEDIA_TYPE)})
    ).status_code == 422
    assert (await c.get(f"{API}/papers/{uuid.uuid4()}/epubs")).status_code == 404
    assert (await c.delete(f"{API}/papers/{pid}/epubs/{uuid.uuid4()}")).status_code == 404
    assert [e["id"] for e in (await c.get(f"{API}/papers/{pid}/epubs")).json()] == [eid]
    inc = storage.library / ".incoming"
    assert (not inc.exists()) or not list(inc.iterdir())

    # The client-declared content type is not trusted either way: the bytes decide.
    assert (
        await c.post(f"{API}/papers/{pid}/epubs", files={"file": ("ct.epub", b"%PDF-1.7\n", EPUB_MEDIA_TYPE)})
    ).status_code == 422
    r_ct = await c.post(f"{API}/papers/{pid}/epubs", files={"file": ("ct.epub", raw, "application/octet-stream")})
    assert r_ct.status_code == 201
    assert (await c.delete(f"{API}/papers/{pid}/epubs/{r_ct.json()['id']}")).status_code == 204

    # List items expose only the schema fields (no server paths).
    item = (await c.get(f"{API}/papers/{pid}/epubs")).json()[0]
    assert set(item) == {"id", "filename", "title", "authors", "isbn", "size", "sha256", "uploaded_at"}
    assert str(storage.library) not in str(item)

    # Cookie session from a foreign Origin: unsafe methods are refused and nothing changes.
    evil = make_client(origin="https://evil.example")
    evil.cookies = c.cookies
    assert (
        await evil.post(f"{API}/papers/{pid}/epubs", files={"file": ("e.epub", raw, EPUB_MEDIA_TYPE)})
    ).status_code == 403
    assert (await evil.delete(f"{API}/papers/{pid}/epubs/{eid}")).status_code == 403
    assert [e["id"] for e in (await c.get(f"{API}/papers/{pid}/epubs")).json()] == [eid]

    # A PAT with only use:ai cannot touch EPUBs at all.
    c_ai = await pat_client(c, scopes=("use:ai",))
    assert (await c_ai.get(f"{API}/papers/{pid}/epubs")).status_code == 403
    assert (await c_ai.get(f"{API}/papers/{pid}/epubs/{eid}/download")).status_code == 403
    assert (
        await c_ai.post(f"{API}/papers/{pid}/epubs", files={"file": ("ai.epub", raw, EPUB_MEDIA_TYPE)})
    ).status_code == 403
    assert (await c_ai.delete(f"{API}/papers/{pid}/epubs/{eid}")).status_code == 403

    # Unauthenticated -> 401.
    anon = make_client()
    assert (await anon.get(f"{API}/papers/{pid}/epubs")).status_code == 401
    assert (await anon.get(f"{API}/papers/{pid}/epubs/{eid}/download")).status_code == 401
    assert [e["id"] for e in (await c.get(f"{API}/papers/{pid}/epubs")).json()] == [eid]


async def test_api_download_filename_encoding_and_conditional_variants(login, resolver, storage) -> None:
    _, c = await login("epub-dl@example.com")
    paper = await _create_paper(c, resolver, doi="10.1145/3651894")
    pid = paper["id"]
    raw = _build_epub()

    r = await c.post(f"{API}/papers/{pid}/epubs", files={"file": ("論文 第1版.epub", raw, EPUB_MEDIA_TYPE)})
    assert r.status_code == 201, r.text
    eid = r.json()["id"]
    assert r.json()["filename"] == "論文 第1版.epub"

    dl = await c.get(f"{API}/papers/{pid}/epubs/{eid}/download")
    assert dl.status_code == 200
    cd = dl.headers["content-disposition"]
    assert cd.startswith("attachment")
    assert "filename*=utf-8''" in cd.lower()
    assert "%E8%AB%96%E6%96%87" in cd  # 論文, percent-encoded
    cd.encode("ascii")  # the header stays ASCII
    etag = dl.headers["etag"]
    assert etag == '"' + r.json()["sha256"] + '"'

    # Weak validator, lists, and "*" all match; a different tag does not.
    for inm in ("W/" + etag, '"other", ' + etag, "*"):
        r304 = await c.get(f"{API}/papers/{pid}/epubs/{eid}/download", headers={"If-None-Match": inm})
        assert r304.status_code == 304, inm
        assert r304.content == b""
        assert r304.headers["etag"] == etag
        assert r304.headers["content-security-policy"] == EPUB_DOWNLOAD_CSP
    r_other = await c.get(f"{API}/papers/{pid}/epubs/{eid}/download", headers={"If-None-Match": '"nope"'})
    assert r_other.status_code == 200 and r_other.content == raw


async def test_api_concurrent_deletes_of_the_same_attachment(login, resolver, storage) -> None:
    import asyncio

    _, c = await login("epub-race@example.com")
    paper = await _create_paper(c, resolver, doi="10.1145/3651895")
    pid = paper["id"]
    raw = _build_epub()
    eid = (await c.post(f"{API}/papers/{pid}/epubs", files={"file": ("r.epub", raw, EPUB_MEDIA_TYPE)})).json()["id"]
    keep = (await c.post(f"{API}/papers/{pid}/epubs", files={"file": ("k.epub", raw, EPUB_MEDIA_TYPE)})).json()["id"]

    # Exactly one of several concurrent deletes succeeds; the others are clean 404s.
    codes = sorted(
        r.status_code for r in await asyncio.gather(*(c.delete(f"{API}/papers/{pid}/epubs/{eid}") for _ in range(4)))
    )
    assert codes == [204, 404, 404, 404]
    # The sibling attachment is untouched.
    assert [e["id"] for e in (await c.get(f"{API}/papers/{pid}/epubs")).json()] == [keep]
    dl = await c.get(f"{API}/papers/{pid}/epubs/{keep}/download")
    assert dl.status_code == 200 and dl.content == raw

    # Concurrent deletes of the last attachment also remove the per-paper directory.
    codes2 = sorted(
        r.status_code for r in await asyncio.gather(*(c.delete(f"{API}/papers/{pid}/epubs/{keep}") for _ in range(3)))
    )
    assert codes2 == [204, 404, 404]
    assert (await c.get(f"{API}/papers/{pid}/epubs")).json() == []
    assert not (storage.library / "epubs" / pid).exists()


async def test_api_download_racing_delete_returns_404(login, resolver, storage, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api.v1 import epubs as epubs_api

    _, c = await login("epub-race-dl@example.com")
    paper = await _create_paper(c, resolver, doi="10.1145/3651896")
    pid = paper["id"]
    raw = _build_epub()
    eid = (await c.post(f"{API}/papers/{pid}/epubs", files={"file": ("r.epub", raw, EPUB_MEDIA_TYPE)})).json()["id"]

    real_get = epubs.get_epub_file

    def _get_then_concurrent_delete(paper_id, epub_id, root):
        found = real_get(paper_id, epub_id, root)
        # Deterministically reproduce a DELETE that completes right after the path was resolved.
        assert epubs.delete_epub(paper_id, epub_id, root) is True
        return found

    monkeypatch.setattr(epubs_api.epubs, "get_epub_file", _get_then_concurrent_delete)
    r = await c.get(f"{API}/papers/{pid}/epubs/{eid}/download")
    # Used to be a 500 (FileResponse's RuntimeError) or a cut-off 200; the handler now opens the file itself.
    assert r.status_code == 404
    assert r.json() == {"detail": "Not found"}
    assert (await c.get(f"{API}/papers/{pid}/epubs")).json() == []


async def test_api_download_deleted_after_open_is_served_whole(
    login, resolver, storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api.v1 import epubs as epubs_api

    _, c = await login("epub-race-open@example.com")
    paper = await _create_paper(c, resolver, doi="10.1145/3651897")
    pid = paper["id"]
    raw = _build_epub()
    eid = (await c.post(f"{API}/papers/{pid}/epubs", files={"file": ("r.epub", raw, EPUB_MEDIA_TYPE)})).json()["id"]

    real_open = epubs_api.OpenedFileResponse.open.__func__

    def _open_then_concurrent_delete(cls, path, **kwargs):
        response = real_open(cls, path, **kwargs)
        # A DELETE that completes after the handler opened the file but before the body is sent.
        assert epubs.delete_epub(uuid.UUID(pid), uuid.UUID(eid), storage.library) is True
        assert not path.exists()
        return response

    monkeypatch.setattr(epubs_api.OpenedFileResponse, "open", classmethod(_open_then_concurrent_delete))
    r = await c.get(f"{API}/papers/{pid}/epubs/{eid}/download")
    # The open descriptor keeps the whole file: a complete 200 with the headers of the normal download.
    assert r.status_code == 200 and r.content == raw
    assert r.headers["content-length"] == str(len(raw))
    assert r.headers["etag"] == '"' + hashlib.sha256(raw).hexdigest() + '"'
    assert r.headers["content-security-policy"] == EPUB_DOWNLOAD_CSP
    assert r.headers["content-disposition"].startswith("attachment")
    # Afterwards it is gone for good.
    assert (await c.get(f"{API}/papers/{pid}/epubs/{eid}/download")).status_code == 404
