"""Boundary tests for Watch Folder and server-side import folder that test_watch.py, test_import_folder.py and
test_import_boundaries.py leave open: empty/missing folders, unsupported extensions, re-dropping the same filename,
partially written files and stability boundaries, dangling/internal/slug-directory symlinks, nested folder depth and
listing caps, truncated/zero-byte/oversized PDFs, and idempotency on duplicate or repaired re-runs."""

from __future__ import annotations

import os
import time
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.redis import get_redis
from app.db.session import get_sessionmaker
from app.models import Paper
from app.services import import_folder, import_job
from app.services.import_folder import (
    MAX_DEPTH,
    MAX_SOURCE_LEN,
    UnsafePath,
    list_candidates,
    resolve_in_folder,
    validate_source_name,
)
from app.services.ingest import IngestError
from app.workers import tasks
from tests.helpers import FakePool, make_meta, pdf_files
from tests.pdfgen import make_pdf

API = "/api/v1"
LINES = ["Scalable BGP Routing in Clos Fabrics", "arXiv:2405.12345v1 [cs.NI]"]
LINES_2 = ["Congestion Control in Datacenter Fabrics", "arXiv:2406.54321v1 [cs.NI]"]


@pytest.fixture(autouse=True)
def _relaxed_rate_limit(monkeypatch):
    from app.api.v1 import import_jobs

    monkeypatch.setattr(import_jobs, "START_RATE_LIMIT", 1000)


def age(path: Path, seconds: float = 60) -> float:
    t = time.time() - seconds
    os.utime(path, (t, t), follow_symlinks=False)
    return t


async def scan(storage, resolver, pool, *, watch_dir: Path | None = None, max_bytes: int | None = None, now=time.time):
    from app.core.config import get_settings

    return await tasks.scan_watch_folder_core(
        sessionmaker=get_sessionmaker(),
        redis=get_redis(),
        watch_dir=watch_dir if watch_dir is not None else storage.watch,
        library_root=storage.library,
        max_bytes=max_bytes if max_bytes is not None else get_settings().max_upload_bytes,
        resolver=resolver,
        enqueue_pool=pool,
        now=now,
    )


async def personal(c) -> tuple[str, str]:
    wid = next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")
    return wid, (await c.get(f"{API}/workspaces/{wid}")).json()["slug"]


def put(watch_dir: Path, slug: str, name: str, data: bytes, *, old: bool = True) -> Path:
    d = watch_dir / slug
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    p.write_bytes(data)
    if old:
        age(p)
    return p


def write_pdf(path: Path, label: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(make_pdf([label], title=label, nonce=label))


async def run_folder_job(c, wid, source, resolver, storage, *, pool=None, max_bytes: int | None = None):
    from app.core.config import get_settings

    r = await c.post(f"{API}/workspaces/{wid}/import-jobs", json={"source": source})
    assert r.status_code == 202, r.text
    jid = r.json()["id"]
    pool = pool if pool is not None else FakePool()
    await import_job.run_import_job(
        uuid.UUID(jid),
        sessionmaker=get_sessionmaker(),
        import_dir=storage.imports,
        library_root=storage.library,
        max_bytes=max_bytes if max_bytes is not None else get_settings().max_upload_bytes,
        resolver=resolver,
        enqueue_pool=pool,
    )
    got = await c.get(f"{API}/workspaces/{wid}/import-jobs/{jid}")
    assert got.status_code == 200, got.text
    return got.json(), pool


# ================================================================== Watch Folder (unit)
def test_watch_list_candidates_empty_and_missing_dirs(tmp_path):
    assert tasks._list_candidates(tmp_path / "does-not-exist") == []
    empty = tmp_path / "watch"
    empty.mkdir()
    assert tasks._list_candidates(empty) == []
    (empty / "personal-ws").mkdir()
    (empty / "lab-ws").mkdir()
    assert tasks._list_candidates(empty) == []


def test_watch_list_candidates_unsupported_extensions_and_pdf_named_dirs(tmp_path):
    watch = tmp_path / "watch"
    ws = watch / "lab"
    ws.mkdir(parents=True)
    for name in ("paper.pdf.part", "paper.pdf.tmp", "paper.crdownload", "readme.txt", "image.png", "noext", ".pdf"):
        (watch / name).write_bytes(b"%PDF-1.4")
        (ws / name).write_bytes(b"%PDF-1.4")
    (watch / "dir-at-root.pdf").mkdir()
    (ws / "dir-in-ws.pdf").mkdir()
    valid = ws / "Paper.PDF"
    valid.write_bytes(b"%PDF-1.4")

    found = tasks._list_candidates(watch)
    assert [(bucket, path) for bucket, path, _ in found] == [("lab", valid)]


def test_watch_list_candidates_symlinks_dangling_internal_and_slug_dir(tmp_path):
    watch = tmp_path / "watch"
    ws = watch / "lab"
    ws.mkdir(parents=True)
    real = ws / "real.pdf"
    real.write_bytes(b"%PDF-1.4")
    os.symlink(tmp_path / "nonexistent.pdf", watch / "dangling-root.pdf")
    os.symlink(tmp_path / "nonexistent.pdf", ws / "dangling.pdf")
    os.symlink(real, ws / "internal-alias.pdf")
    external_dir = tmp_path / "external_ws"
    external_dir.mkdir()
    (external_dir / "outside.pdf").write_bytes(b"%PDF-1.4")
    os.symlink(external_dir, watch / "linked-ws")

    found = tasks._list_candidates(watch)
    assert [(bucket, path) for bucket, path, _ in found] == [("lab", real)]


def test_watch_list_candidates_deeply_nested_and_hidden_dirs(tmp_path):
    watch = tmp_path / "watch"
    ws = watch / "lab"
    (ws / "a" / "b" / "c").mkdir(parents=True)
    (ws / "a" / "b" / "c" / "deep.pdf").write_bytes(b"%PDF-1.4")
    (watch / ".hidden").mkdir(parents=True)
    (watch / ".hidden" / "secret.pdf").write_bytes(b"%PDF-1.4")
    (ws / ".hidden").mkdir(parents=True)
    (ws / ".hidden" / "secret.pdf").write_bytes(b"%PDF-1.4")
    top = ws / "top.pdf"
    top.write_bytes(b"%PDF-1.4")

    found = tasks._list_candidates(watch)
    assert [(bucket, path) for bucket, path, _ in found] == [("lab", top)]


async def test_watch_file_chunks_refuses_symlink_and_directory(tmp_path):
    real = tmp_path / "real.pdf"
    real.write_bytes(b"%PDF-1.4")
    link = tmp_path / "link.pdf"
    os.symlink(real, link)
    subdir = tmp_path / "subdir.pdf"
    subdir.mkdir()

    with pytest.raises(OSError):
        async for _ in tasks._file_chunks(link):
            pass

    with pytest.raises((IngestError, OSError)):
        async for _ in tasks._file_chunks(subdir):
            pass


def test_watch_reject_file_collision_and_orphan_error_sidecar(tmp_path):
    watch = tmp_path / "watch"
    ws = watch / "lab"
    ws.mkdir(parents=True)

    destinations = []
    for i in range(3):
        src = ws / "dup.pdf"
        src.write_bytes(f"attempt-{i}".encode())
        destinations.append(tasks._reject_file(watch, "lab", src, f"reason {i}"))

    assert [d.name for d in destinations] == ["dup.pdf", "dup_2.pdf", "dup_3.pdf"]
    for i, d in enumerate(destinations):
        assert d.read_bytes() == f"attempt-{i}".encode()
        assert Path(f"{d}.error.txt").read_text(encoding="utf-8") == f"reason {i}\n"

    # An orphan .error.txt without the corresponding PDF must still not be overwritten.
    orphan_err = watch / "_rejected" / "lab" / "dup_4.pdf.error.txt"
    orphan_err.write_text("existing error\n", encoding="utf-8")
    src = ws / "dup.pdf"
    src.write_bytes(b"attempt-4")
    dest = tasks._reject_file(watch, "lab", src, "reason 4")
    assert dest.name == "dup_5.pdf"
    assert orphan_err.read_text(encoding="utf-8") == "existing error\n"

    # Unusual characters in the filename are sanitized into a single safe component.
    weird = ws / "my paper (v1).pdf"
    weird.write_bytes(b"bad")
    dest_weird = tasks._reject_file(watch, "lab", weird, "invalid")
    assert dest_weird.parent == watch / "_rejected" / "lab"
    assert dest_weird.name == "my_paper_v1_.pdf"


# ================================================================== Import Folder (unit)
def test_import_folder_empty_and_unsupported_extensions(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert list_candidates(empty) == []
    (empty / "sub").mkdir()
    assert list_candidates(empty) == []

    folder = tmp_path / "mixed"
    folder.mkdir()
    expected = {
        "a.BIB": "bibtex",
        "b.BibTeX": "bibtex",
        "c.RIS": "ris",
        "d.JSON": "csljson",
        "e.RDF": "zotero_rdf",
        "f.XML": "zotero_rdf",
    }
    for name in expected:
        (folder / name).write_text("x", encoding="utf-8")
    for skip in ("paper.pdf", "a.bib.bak", "a.bib.tmp", "snap.html", "notes.txt", "noext", ".bib"):
        (folder / skip).write_text("x", encoding="utf-8")
    (folder / "dir.bib").mkdir()

    assert {c.name: c.format for c in list_candidates(folder)} == expected

    for bad in ("", "paper.pdf", "a.bib.bak", ".bib", "/a.bib", "a\\b.bib", "x" * (MAX_SOURCE_LEN - 3) + ".bib"):
        with pytest.raises(UnsafePath):
            validate_source_name(bad)
    exact = "x" * (MAX_SOURCE_LEN - 4) + ".bib"
    assert len(exact) == MAX_SOURCE_LEN
    assert validate_source_name(exact) == exact


def test_import_folder_nested_depth_and_limits(tmp_path, monkeypatch):
    folder = tmp_path / "nested"
    folder.mkdir()
    cur = folder
    for depth in range(MAX_DEPTH + 2):
        (cur / f"d{depth}.bib").write_text("x", encoding="utf-8")
        cur = cur / f"lv{depth + 1}"
        cur.mkdir()
    (folder / ".hidden").mkdir()
    (folder / ".hidden" / "h0.bib").write_text("x", encoding="utf-8")
    (folder / "lv1" / ".hidden").mkdir()
    (folder / "lv1" / ".hidden" / "h1.bib").write_text("x", encoding="utf-8")
    # A path longer than MAX_SOURCE_LEN is skipped by list_candidates.
    long_dir = folder / ("a" * 150) / ("b" * 150)
    long_dir.mkdir(parents=True)
    (long_dir / "too_long.bib").write_text("x", encoding="utf-8")

    names = [c.name for c in list_candidates(folder)]
    assert "d0.bib" in names
    assert "lv1/d1.bib" in names
    assert "lv1/lv2/d2.bib" in names
    assert "lv1/lv2/lv3/d3.bib" in names
    assert "lv1/lv2/lv3/lv4/d4.bib" not in names
    assert not any(".hidden" in n or "too_long.bib" in n for n in names)

    # Listing stops cleanly at MAX_LISTED_FILES.
    capped = tmp_path / "capped"
    capped.mkdir()
    for i in range(10):
        (capped / f"{i:02d}.bib").write_text("x", encoding="utf-8")
    monkeypatch.setattr(import_folder, "MAX_LISTED_FILES", 5)
    assert len(list_candidates(capped)) == 5


async def test_import_folder_symlinks_dangling_nested_and_internal(tmp_path):
    folder = tmp_path / "imp"
    (folder / "a" / "b" / "files" / "sub").mkdir(parents=True)
    real_pdf = folder / "a" / "b" / "files" / "sub" / "p.pdf"
    real_pdf.write_bytes(b"%PDF-1.4")
    ok_bib = folder / "ok.bib"
    ok_bib.write_text("@misc{a, title={T}}", encoding="utf-8")
    (folder / "other.pdf").write_bytes(b"%PDF-1.4")

    os.symlink(tmp_path / "missing.bib", folder / "dangling.bib")
    os.symlink(real_pdf, folder / "internal.pdf")
    os.symlink(ok_bib, folder / "a" / "alias.bib")
    os.symlink(folder / "a" / "b" / "files", folder / "a" / "linkdir")

    assert [c.name for c in list_candidates(folder)] == ["ok.bib"]

    for raw in ("dangling.bib", "internal.pdf", "a/alias.bib", "a/linkdir/sub/p.pdf"):
        with pytest.raises(UnsafePath, match="symbolic links"):
            resolve_in_folder(folder, raw)

    # Nested base resolves downward and rejects escaping with "..".
    resolved, rel = resolve_in_folder(folder, "files/sub/p.pdf", base="a/b")
    assert resolved == real_pdf and rel == "a/b/files/sub/p.pdf"
    with pytest.raises(UnsafePath, match=r"\.\."):
        resolve_in_folder(folder, "../../other.pdf", base="a/b")

    # Direct file readers refuse symlinks (O_NOFOLLOW) and directories.
    with pytest.raises(OSError):
        import_job._read_regular_file(folder / "internal.pdf", 1024)
    with pytest.raises(UnsafePath, match="not a regular file"):
        import_job._read_regular_file(folder / "a", 1024)
    with pytest.raises(OSError):
        async for _ in import_job._file_chunks(folder / "internal.pdf"):
            pass
    with pytest.raises(UnsafePath, match="not a regular file"):
        async for _ in import_job._file_chunks(folder / "a"):
            pass


# ================================================================== Watch Folder (integration)
async def test_watch_empty_and_missing_watch_dir(login, resolver, storage):
    _, c = await login("a@example.com")
    _, slug = await personal(c)
    pool = FakePool()

    # Non-existent watch_dir.
    res = await scan(storage, resolver, pool, watch_dir=storage.watch / "missing")
    assert (res.ingested, res.rejected, res.skipped, res.retried) == ([], [], [], [])

    # Existing empty watch_dir and empty workspace subdirectory.
    (storage.watch / slug).mkdir()
    for _ in range(2):
        res = await scan(storage, resolver, pool)
        assert (res.ingested, res.rejected, res.skipped, res.retried) == ([], [], [], [])
    assert not (storage.watch / "_rejected").exists() and pool.jobs == []


async def test_watch_unsupported_extensions_at_root_and_workspace_ignored(login, resolver, storage):
    _, c = await login("a@example.com")
    _, slug = await personal(c)
    pool = FakePool()

    root_files = [storage.watch / "readme.txt", storage.watch / "draft.pdf.part"]
    for p in root_files:
        p.write_bytes(make_pdf(LINES))
        age(p)
    ws_files = [
        put(storage.watch, slug, "downloading.pdf.crdownload", make_pdf(LINES)),
        put(storage.watch, slug, "temp.pdf.tmp", make_pdf(LINES)),
        put(storage.watch, slug, ".pdf", make_pdf(LINES)),
    ]
    pdf_dir = storage.watch / slug / "folder.pdf"
    pdf_dir.mkdir()

    for _ in range(3):
        res = await scan(storage, resolver, pool)
        assert (res.ingested, res.rejected, res.skipped) == ([], [], [])
    assert all(p.exists() for p in root_files + ws_files) and pdf_dir.is_dir()
    assert not (storage.watch / "_rejected").exists() and pdf_files(storage.library) == []


async def test_watch_same_filename_redropped_with_new_paper(login, resolver, storage):
    _, c = await login("a@example.com")
    _, slug = await personal(c)
    resolver.add(make_meta(identifier="2406.54321", title="Congestion Control in Datacenter Fabrics", year=2024))
    pool = FakePool()

    src = put(storage.watch, slug, "paper.pdf", make_pdf(LINES))
    assert (await scan(storage, resolver, pool)).ingested == []
    assert (await scan(storage, resolver, pool)).ingested == [str(src)]
    assert not src.exists()

    # Re-dropping a different paper under the exact same filename requires a fresh stability pair.
    src2 = put(storage.watch, slug, "paper.pdf", make_pdf(LINES_2))
    first = await scan(storage, resolver, pool)
    assert first.ingested == [] and first.skipped == [str(src2)] and src2.exists()
    second = await scan(storage, resolver, pool)
    assert second.ingested == [str(src2)] and not src2.exists()

    rows = (await c.get(f"{API}/papers/light")).json()
    assert {r["identifier"] for r in rows} == {"2405.12345", "2406.54321"}
    assert len(pdf_files(storage.library)) == 2 and len(pool.jobs) == 2


async def test_watch_partially_written_same_size_mtime_change_and_exact_stable_boundary(login, resolver, storage):
    _, c = await login("a@example.com")
    _, slug = await personal(c)
    pool = FakePool()
    pdf = make_pdf(LINES)
    src = put(storage.watch, slug, "stable.pdf", pdf, old=False)
    t0 = 1_700_000_000.0
    os.utime(src, (t0, t0), follow_symlinks=False)

    # First sighting at t0 + 10s records signature; then same-size rewrite advances mtime to t0 + 1s.
    assert (await scan(storage, resolver, pool, now=lambda: t0 + 10.0)).skipped == [str(src)]
    src.write_bytes(pdf)
    os.utime(src, (t0 + 1.0, t0 + 1.0), follow_symlinks=False)
    assert (await scan(storage, resolver, pool, now=lambda: t0 + 10.0)).skipped == [str(src)]

    # Same signature now, but 0.1s shy of STABLE_SECONDS -> still skipped.
    just_before = t0 + 1.0 + tasks.STABLE_SECONDS - 0.1
    assert (await scan(storage, resolver, pool, now=lambda: just_before)).skipped == [str(src)]
    assert src.exists()

    # At exactly STABLE_SECONDS elapsed -> ingested.
    exact = t0 + 1.0 + tasks.STABLE_SECONDS
    res = await scan(storage, resolver, pool, now=lambda: exact)
    assert res.ingested == [str(src)] and not src.exists()


async def test_watch_zero_byte_truncated_and_oversized_pdfs_rejected(login, resolver, storage):
    _, c = await login("a@example.com")
    _, slug = await personal(c)
    pool = FakePool()

    valid_pdf = make_pdf(LINES)
    truncated = valid_pdf[: len(valid_pdf) // 2]
    assert truncated.startswith(b"%PDF-")

    empty_p = put(storage.watch, slug, "empty.pdf", b"")
    trunc_p = put(storage.watch, slug, "truncated.pdf", truncated)
    good_p = put(storage.watch, slug, "good.pdf", valid_pdf)

    await scan(storage, resolver, pool)
    res = await scan(storage, resolver, pool)
    assert res.ingested == [str(good_p)]
    assert sorted(res.rejected) == sorted([str(empty_p), str(trunc_p)])
    rej = storage.watch / "_rejected" / slug
    assert "not a PDF" in (rej / "empty.pdf.error.txt").read_text()
    assert "Invalid PDF" in (rej / "truncated.pdf.error.txt").read_text()

    # Oversized file is permanently rejected (TooLarge).
    big_p = put(storage.watch, slug, "oversized.pdf", make_pdf(LINES_2))
    await scan(storage, resolver, pool, max_bytes=128)
    res2 = await scan(storage, resolver, pool, max_bytes=128)
    assert res2.rejected == [str(big_p)] and not big_p.exists()
    assert "TooLarge" in (rej / "oversized.pdf.error.txt").read_text()
    assert len(pdf_files(storage.library)) == 1


async def test_watch_symlinked_valid_workspace_dir_and_dangling_symlink_ignored(login, resolver, storage, tmp_path):
    _, c = await login("a@example.com")
    _, slug = await personal(c)
    pool = FakePool()

    # Watch directory has a symlink whose name matches the real workspace slug.
    outside_dir = tmp_path / "outside_ws"
    outside_dir.mkdir()
    outside_pdf = outside_dir / "escape.pdf"
    outside_pdf.write_bytes(make_pdf(LINES))
    age(outside_pdf)
    os.symlink(outside_dir, storage.watch / slug)

    for _ in range(3):
        res = await scan(storage, resolver, pool)
        assert (res.ingested, res.rejected, res.skipped) == ([], [], [])
    assert outside_pdf.exists() and not (storage.watch / "_rejected").exists() and pdf_files(storage.library) == []

    # Replace the symlink with a real workspace dir containing a dangling symlink + a valid PDF.
    (storage.watch / slug).unlink()
    good = put(storage.watch, slug, "good.pdf", make_pdf(LINES))
    dangling = storage.watch / slug / "broken.pdf"
    os.symlink(tmp_path / "does-not-exist.pdf", dangling)

    await scan(storage, resolver, pool)
    res = await scan(storage, resolver, pool)
    assert res.ingested == [str(good)] and res.rejected == []
    assert dangling.is_symlink() and not good.exists()


async def test_watch_duplicate_identical_bytes_and_wishlist_idempotency(login, resolver, storage):
    _, c = await login("a@example.com")
    _, slug = await personal(c)
    pool = FakePool()

    # Wishlist paper exists first (no PDF yet).
    r = await c.post(f"{API}/papers/metadata-only", json={"identifier": "2405.12345"})
    assert r.status_code == 201, r.text
    wish_id = r.json()["id"]

    pdf_bytes = make_pdf(LINES)
    first = put(storage.watch, slug, "first.pdf", pdf_bytes)
    await scan(storage, resolver, pool)
    res1 = await scan(storage, resolver, pool)
    assert res1.ingested == [str(first)] and res1.rejected == []

    rows = (await c.get(f"{API}/papers/light")).json()
    assert len(rows) == 1 and rows[0]["id"] == wish_id and rows[0]["has_pdf"] is True and rows[0]["status"] == "unread"
    assert pool.jobs == [("process_paper", wish_id)]
    async with get_sessionmaker()() as db:
        sha_before = (await db.execute(select(Paper.file_sha256).where(Paper.id == uuid.UUID(wish_id)))).scalar_one()

    # Dropping the exact same bytes again (same or different filename) is rejected without touching the paper or queue.
    for name in ("first.pdf", "copy.pdf"):
        dup = put(storage.watch, slug, name, pdf_bytes)
        await scan(storage, resolver, pool)
        res = await scan(storage, resolver, pool)
        assert res.ingested == [] and res.rejected == [str(dup)]
    assert len((await c.get(f"{API}/papers/light")).json()) == 1
    assert len(pdf_files(storage.library)) == 1
    assert pool.jobs == [("process_paper", wish_id)]
    async with get_sessionmaker()() as db:
        sha_after = (await db.execute(select(Paper.file_sha256).where(Paper.id == uuid.UUID(wish_id)))).scalar_one()
    assert sha_after == sha_before


async def test_watch_same_pdf_in_two_workspaces_isolated_and_deduplicated(login, resolver, storage):
    _, ca = await login("a@example.com")
    _, cb = await login("b@example.com")
    _, slug_a = await personal(ca)
    _, slug_b = await personal(cb)
    pool = FakePool()

    pdf_bytes = make_pdf(LINES)
    pa = put(storage.watch, slug_a, "shared.pdf", pdf_bytes)
    pb = put(storage.watch, slug_b, "shared.pdf", pdf_bytes)

    await scan(storage, resolver, pool)
    res = await scan(storage, resolver, pool)
    assert sorted(res.ingested) == sorted([str(pa), str(pb)]) and res.rejected == []

    rows_a = (await ca.get(f"{API}/papers/light")).json()
    rows_b = (await cb.get(f"{API}/papers/light")).json()
    assert len(rows_a) == 1 and len(rows_b) == 1 and rows_a[0]["id"] != rows_b[0]["id"]
    assert rows_a[0]["relative_file_path"] == rows_b[0]["relative_file_path"]
    assert len(pdf_files(storage.library)) == 1


async def test_watch_transient_failure_retries_then_rejects(login, resolver, storage, monkeypatch):
    _, c = await login("a@example.com")
    _, slug = await personal(c)
    pool = FakePool()
    src = put(storage.watch, slug, "flaky.pdf", make_pdf(LINES))

    async def boom(*args, **kwargs):
        raise RuntimeError("transient store error")

    monkeypatch.setattr(tasks, "_ingest_one", boom)
    monkeypatch.setattr(tasks, "MAX_ATTEMPTS", 2)

    # Attempt 1: stable after 2 scans -> retried, file remains in watch folder.
    assert (await scan(storage, resolver, pool)).skipped == [str(src)]
    r1 = await scan(storage, resolver, pool)
    assert r1.retried == [str(src)] and r1.rejected == [] and src.exists()

    # Attempt 2: SEEN_KEY was cleared after attempt 1, so it re-verifies stability then gives up and rejects.
    assert (await scan(storage, resolver, pool)).skipped == [str(src)]
    r2 = await scan(storage, resolver, pool)
    assert r2.rejected == [str(src)] and not src.exists()
    err = (storage.watch / "_rejected" / slug / "flaky.pdf.error.txt").read_text()
    assert "gave up after 2 attempts" in err


# ================================================================== Import Folder (integration)
async def test_import_folder_existing_empty_and_non_bib_folder_listing(login, storage):
    _, c = await login("a@example.com")
    wid, slug = await personal(c)
    root = storage.imports / slug
    root.mkdir()

    assert (await c.get(f"{API}/workspaces/{wid}/import-folder")).json() == {"slug": slug, "exists": True, "files": []}

    (root / "empty_sub").mkdir()
    (root / "paper.pdf").write_bytes(b"%PDF-1.4")
    (root / "readme.txt").write_text("hello", encoding="utf-8")
    assert (await c.get(f"{API}/workspaces/{wid}/import-folder")).json() == {"slug": slug, "exists": True, "files": []}


async def test_import_folder_non_pdf_only_attachments_skipped_not_failed(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    wid, slug = await personal(c)
    root = storage.imports / slug
    (root / "files").mkdir(parents=True)
    (root / "files" / "snap.html").write_text("<html></html>", encoding="utf-8")
    (root / "files" / "note.txt").write_text("notes", encoding="utf-8")
    (root / "refs.bib").write_text(
        "@article{snap2024, title={Snapshot only}, year={2024}, doi={10.5000/snap}, "
        "file={:files/snap.html:text/html;:files/note.txt:text/plain}}\n",
        encoding="utf-8",
    )

    job, pool = await run_folder_job(c, wid, "refs.bib", resolver, storage)
    assert job["status"] == "done" and job["problems"] == []
    assert (job["new"], job["with_attachments"], job["pdfs_processed"], job["pdfs_attached"], job["pdfs_failed"]) == (
        1, 1, 1, 0, 0
    )
    (p,) = (await c.get(f"{API}/papers/light", params={"workspace_id": wid})).json()
    assert p["has_pdf"] is False and p["status"] == "wishlist" and pool.jobs == []


async def test_import_folder_corrupt_truncated_zero_and_oversized_pdf_attachments(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    wid, slug = await personal(c)
    root = storage.imports / slug
    (root / "files").mkdir(parents=True)

    valid_pdf = make_pdf(["Good paper text"], title="Good paper")
    (root / "files" / "good.pdf").write_bytes(valid_pdf)
    (root / "files" / "truncated.pdf").write_bytes(valid_pdf[: len(valid_pdf) // 2])
    (root / "files" / "empty.pdf").write_bytes(b"")
    write_pdf(root / "files" / "fallback.pdf", "Fallback paper text")

    (root / "refs.bib").write_text(
        "@article{g1, title={Valid PDF paper}, year={2024}, doi={10.5001/g1}, file={:files/good.pdf:application/pdf}}\n"
        "@article{t1, title={Truncated PDF paper}, year={2024}, doi={10.5001/t1}, file={:files/truncated.pdf:application/pdf}}\n"
        "@article{z1, title={Zero byte PDF paper}, year={2024}, doi={10.5001/z1}, file={:files/empty.pdf:application/pdf}}\n"
        "@article{f1, title={Fallback PDF paper}, year={2024}, doi={10.5001/f1}, "
        "file={:files/truncated.pdf:application/pdf;:files/fallback.pdf:application/pdf}}\n",
        encoding="utf-8",
    )

    job, _ = await run_folder_job(c, wid, "refs.bib", resolver, storage)
    assert job["status"] == "done"
    assert (job["total"], job["new"], job["pdfs_attached"], job["pdfs_failed"]) == (4, 4, 2, 2)
    failed = {p["ref"]: p["reason"] for p in job["problems"] if p["stage"] == "pdf"}
    assert set(failed) == {"t1", "z1"}
    assert "Invalid PDF" in failed["t1"] and "not a PDF" in failed["z1"]

    by_title = {p["title"]: p for p in (await c.get(f"{API}/papers/light", params={"workspace_id": wid})).json()}
    assert {t for t, p in by_title.items() if p["has_pdf"]} == {"Valid PDF paper", "Fallback PDF paper"}
    assert {t for t, p in by_title.items() if not p["has_pdf"]} == {"Truncated PDF paper", "Zero byte PDF paper"}

    # Oversized attachment fails that PDF cleanly while still importing the metadata.
    (root / "big.bib").write_text(
        "@article{b1, title={Oversized PDF paper}, year={2024}, doi={10.5001/b1}, file={:files/good.pdf:application/pdf}}\n",
        encoding="utf-8",
    )
    job2, _ = await run_folder_job(c, wid, "big.bib", resolver, storage, max_bytes=128)
    assert job2["status"] == "done" and (job2["new"], job2["pdfs_attached"], job2["pdfs_failed"]) == (1, 0, 1)
    assert "file too large" in job2["problems"][0]["reason"]


async def test_import_folder_nested_source_and_repair_rerun_idempotency(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    wid, slug = await personal(c)
    root = storage.imports / slug
    base_dir = root / "a" / "b"
    (base_dir / "files" / "sub").mkdir(parents=True)
    write_pdf(base_dir / "files" / "sub" / "p1.pdf", "Paper one text")
    (base_dir / "files" / "sub" / "p2.pdf").write_bytes(b"%PDF-1.4\ntruncated")
    write_pdf(root / "escape.pdf", "Outside nested base")

    (base_dir / "refs.bib").write_text(
        "@article{p1, title={Nested one}, year={2024}, doi={10.5002/p1}, file={:files/sub/p1.pdf:application/pdf}}\n"
        "@article{p2, title={Nested two}, year={2024}, doi={10.5002/p2}, file={:files/sub/p2.pdf:application/pdf}}\n"
        "@article{p3, title={Escape attempt}, year={2024}, doi={10.5002/p3}, file={:../../escape.pdf:application/pdf}}\n",
        encoding="utf-8",
    )

    # Run 1: p1 succeeds, p2 fails (corrupt), p3 fails (traversal).
    job1, pool1 = await run_folder_job(c, wid, "a/b/refs.bib", resolver, storage)
    assert job1["status"] == "done" and (job1["new"], job1["pdfs_attached"], job1["pdfs_failed"]) == (3, 1, 2)
    assert len(pool1.jobs) == 1
    async with get_sessionmaker()() as db:
        p1_row = (await db.execute(select(Paper).where(Paper.identifier == "10.5002/p1"))).scalar_one()
        p1_sha = p1_row.file_sha256

    # Repair p2 and re-run: p1 is untouched, p2 now attaches, p3 still fails.
    write_pdf(base_dir / "files" / "sub" / "p2.pdf", "Paper two repaired")
    job2, pool2 = await run_folder_job(c, wid, "a/b/refs.bib", resolver, storage)
    assert job2["status"] == "done"
    assert (job2["new"], job2["matched"], job2["pdfs_attached"], job2["pdfs_failed"]) == (0, 3, 1, 1)
    assert len(pool2.jobs) == 1
    async with get_sessionmaker()() as db:
        p1_after = (await db.execute(select(Paper).where(Paper.identifier == "10.5002/p1"))).scalar_one()
        p2_after = (await db.execute(select(Paper).where(Paper.identifier == "10.5002/p2"))).scalar_one()
    assert p1_after.file_sha256 == p1_sha and p2_after.has_pdf is True

    # Run 3: nothing new attached, no process_paper jobs enqueued.
    job3, pool3 = await run_folder_job(c, wid, "a/b/refs.bib", resolver, storage)
    assert (job3["new"], job3["matched"], job3["pdfs_attached"], job3["pdfs_failed"]) == (0, 3, 0, 1)
    assert pool3.jobs == []


async def test_import_folder_empty_source_and_swapped_symlink_fail_job_cleanly(login, resolver, storage, enqueued, tmp_path):
    _, c = await login("a@example.com")
    wid, slug = await personal(c)
    root = storage.imports / slug
    root.mkdir()
    (root / "empty.bib").write_bytes(b"   \n")

    job_empty, _ = await run_folder_job(c, wid, "empty.bib", resolver, storage)
    assert job_empty["status"] == "failed" and "empty" in (job_empty["error"] or "").lower()

    # Source passes API validation as a regular file, then is replaced by a symlink before the worker runs.
    swap = root / "swap.bib"
    swap.write_text("@misc{k, title={Safe}}", encoding="utf-8")
    r = await c.post(f"{API}/workspaces/{wid}/import-jobs", json={"source": "swap.bib"})
    assert r.status_code == 202, r.text
    jid = r.json()["id"]

    outside = tmp_path / "outside.bib"
    outside.write_text("@misc{k, title={Leaked}}", encoding="utf-8")
    swap.unlink()
    os.symlink(outside, swap)

    from app.core.config import get_settings

    status = await import_job.run_import_job(
        uuid.UUID(jid),
        sessionmaker=get_sessionmaker(),
        import_dir=storage.imports,
        library_root=storage.library,
        max_bytes=get_settings().max_upload_bytes,
        resolver=resolver,
        enqueue_pool=FakePool(),
    )
    assert status == "failed"
    got = (await c.get(f"{API}/workspaces/{wid}/import-jobs/{jid}")).json()
    assert got["status"] == "failed" and "symbolic links" in (got["error"] or "")
    assert (await c.get(f"{API}/papers/light", params={"workspace_id": wid})).json() == []
