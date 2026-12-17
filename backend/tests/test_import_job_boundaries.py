"""Boundary tests for the server-folder import job (``services/import_job.py`` and ``api/v1/import_jobs.py``) that
test_import_folder.py and test_watch_import_folder_boundaries.py leave open: state transitions of the job (only a
queued job runs), unexpected errors in either phase, partial success, papers trashed or deleted between the two
phases, a job whose user is gone, workspace isolation of paths / matching / stale-job expiry, viewers with a
write PAT, invalid input (NUL, length, type), and the record / size / problem / listing / staleness limits."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import delete, select, text, update

from app.db.session import get_sessionmaker
from app.models import Paper, Workspace
from app.models.import_job import ImportJob
from app.services import import_apply, import_job, webhooks
from app.services.ingest import IngestError
from tests.helpers import FakePool, join_workspace, pdf_files
from tests.pdfgen import make_pdf

API = "/api/v1"


@pytest.fixture(autouse=True)
def _relaxed_rate_limit(monkeypatch):
    from app.api.v1 import import_jobs

    monkeypatch.setattr(import_jobs, "START_RATE_LIMIT", 1000)


@pytest.fixture
def emitted(monkeypatch):
    """Record webhook emits instead of looking up subscriptions: ``[(event_type, [ids])]``."""
    calls: list[tuple[str, list[str]]] = []

    async def fake(workspace_id, event_type, subject_ids, **kw):
        calls.append((event_type, [str(s) for s in subject_ids]))
        return 0

    monkeypatch.setattr(webhooks, "emit", fake)
    return calls


# ------------------------------------------------------------------ helpers
async def personal(c) -> tuple[str, str]:
    wid = next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")
    return wid, (await c.get(f"{API}/workspaces/{wid}")).json()["slug"]


def write_pdf(path: Path, label: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(make_pdf([label], title=label, nonce=label))


def entry(key: str, title: str, doi: str, file: str | None = None) -> str:
    f = f", file={{:{file}:application/pdf}}" if file else ""
    return f"@article{{{key}, title={{{title}}}, year={{2024}}, doi={{{doi}}}{f}}}\n"


async def start(c, wid, source):
    return await c.post(f"{API}/workspaces/{wid}/import-jobs", json={"source": source})


async def run(job_id, resolver, storage, pool=None) -> str:
    from app.core.config import get_settings

    return await import_job.run_import_job(
        uuid.UUID(str(job_id)), sessionmaker=get_sessionmaker(), import_dir=storage.imports,
        library_root=storage.library, max_bytes=get_settings().max_upload_bytes, resolver=resolver,
        enqueue_pool=pool or FakePool(),
    )


async def start_and_run(c, wid, source, resolver, storage) -> dict:
    r = await start(c, wid, source)
    assert r.status_code == 202, r.text
    await run(r.json()["id"], resolver, storage)
    got = await c.get(f"{API}/workspaces/{wid}/import-jobs/{r.json()['id']}")
    assert got.status_code == 200, got.text
    return got.json()


async def light(c, wid) -> dict[str, dict]:
    r = await c.get(f"{API}/papers/light", params={"workspace_id": wid, "limit": 200})
    assert r.status_code == 200, r.text
    return {p["title"]: p for p in r.json()}


async def job_row(job_id) -> ImportJob | None:
    async with get_sessionmaker()() as db:
        return await db.get(ImportJob, uuid.UUID(str(job_id)))


# ================================================================== state transitions
async def test_only_a_queued_job_runs(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    wid, slug = await personal(c)
    root = storage.imports / slug
    root.mkdir()
    (root / "ok.bib").write_text(entry("a", "A title", "10.6000/a"))

    assert await run(uuid.uuid4(), resolver, storage) == "skipped"  # unknown id

    jid = (await start(c, wid, "ok.bib")).json()["id"]
    async with get_sessionmaker()() as db:
        await db.execute(update(ImportJob).where(ImportJob.id == uuid.UUID(jid)).values(status="running"))
        await db.commit()
    # Another worker already has it: a second run leaves it alone and writes nothing.
    assert await run(jid, resolver, storage) == "skipped"
    row = await job_row(jid)
    assert row is not None and (row.status, row.started_at, row.total) == ("running", None, 0)
    assert await light(c, wid) == {}

    async with get_sessionmaker()() as db:
        await db.execute(update(ImportJob).where(ImportJob.id == uuid.UUID(jid)).values(status="failed"))
        await db.commit()
    assert await run(jid, resolver, storage) == "skipped"  # a failed job is never revived by the queue
    assert (await job_row(jid)).status == "failed" and await light(c, wid) == {}


async def test_queue_failure_leaves_a_failed_job_that_the_worker_skips(login, resolver, storage, monkeypatch):
    from app.core import queue

    _, c = await login("a@example.com")
    wid, slug = await personal(c)
    (storage.imports / slug).mkdir()
    (storage.imports / slug / "ok.bib").write_text(entry("a", "A title", "10.6000/a"))

    async def down():
        raise ConnectionError("queue unavailable")

    monkeypatch.setattr(queue, "get_arq_pool", down)
    r = await start(c, wid, "ok.bib")
    assert r.status_code == 503 and "unavailable" not in r.text
    (job,) = (await c.get(f"{API}/workspaces/{wid}/import-jobs")).json()
    assert job["status"] == "failed" and job["error"] == "The import could not be queued."
    # If Arq delivered it after all, the worker must not run it.
    assert await run(job["id"], resolver, storage) == "skipped"
    assert await light(c, wid) == {}


async def test_unexpected_error_in_phase_one_fails_the_job_and_writes_nothing(
    login, resolver, storage, enqueued, monkeypatch, emitted
):
    _, c = await login("a@example.com")
    wid, slug = await personal(c)
    root = storage.imports / slug
    write_pdf(root / "files/a.pdf", "A text")
    (root / "ok.bib").write_text(entry("a", "A title", "10.6000/a", "files/a.pdf"))
    real = import_apply.run_import

    async def boom(db, **kw):
        await real(db, **kw)  # rows are written in the session, then something goes wrong before the commit
        raise RuntimeError("detail-only-for-the-log")

    monkeypatch.setattr(import_apply, "run_import", boom)
    job = await start_and_run(c, wid, "ok.bib", resolver, storage)
    assert job["status"] == "failed" and job["error"] == "Import failed (RuntimeError)"
    assert job["started_at"] and job["finished_at"] and job["total"] == 0 and job["problems"] == []
    assert await light(c, wid) == {} and pdf_files(storage.library) == []
    assert emitted == [("import_job.finished", [job["id"]])]  # no paper.created for rolled back rows

    monkeypatch.setattr(import_apply, "run_import", real)
    again = await start_and_run(c, wid, "ok.bib", resolver, storage)  # the failed job does not block the next
    assert again["status"] == "done" and (again["new"], again["pdfs_attached"]) == (1, 1)


async def test_unexpected_error_on_one_pdf_is_a_partial_success(login, resolver, storage, enqueued, monkeypatch, emitted):
    _, c = await login("a@example.com")
    wid, slug = await personal(c)
    root = storage.imports / slug
    for name in ("good", "crash", "busy", "bad"):
        write_pdf(root / f"files/{name}.pdf", f"{name} text")
    (root / "refs.bib").write_text(
        entry("good", "Good one", "10.6001/good", "files/good.pdf")
        + entry("crash", "Crash one", "10.6001/crash", "files/crash.pdf")
        + entry("busy", "Busy one", "10.6001/busy", "files/busy.pdf")
        + entry("bad", "Bad one", "10.6001/bad", "files/bad.pdf")
    )
    real = import_job.ingest_pdf

    async def flaky(db, *, staged, original_filename, **kw):
        if original_filename == "crash.pdf":
            staged.path.unlink(missing_ok=True)
            raise RuntimeError("detail-only-for-the-log")
        if original_filename == "busy.pdf":  # a PDF arrived in the meantime (upload, Watch Folder)
            staged.path.unlink(missing_ok=True)
            raise IngestError(409, "Paper already has a PDF")
        if original_filename == "bad.pdf":
            staged.path.unlink(missing_ok=True)
            raise IngestError(422, "Cannot derive a storage path for this paper")
        return await real(db, staged=staged, original_filename=original_filename, **kw)

    monkeypatch.setattr(import_job, "ingest_pdf", flaky)
    job = await start_and_run(c, wid, "refs.bib", resolver, storage)
    assert job["status"] == "done" and job["error"] is None
    assert (job["total"], job["new"], job["with_attachments"], job["pdfs_processed"]) == (4, 4, 4, 4)
    assert (job["pdfs_attached"], job["pdfs_failed"]) == (1, 2)  # the 409 is skipped, not failed
    failed = {p["ref"]: p["reason"] for p in job["problems"]}
    assert failed == {
        "crash": "files/crash.pdf: unexpected error",
        "bad": "files/bad.pdf: Cannot derive a storage path for this paper",
    }
    assert "detail-only-for-the-log" not in str(job)
    rows = await light(c, wid)
    assert {t for t, p in rows.items() if p["has_pdf"]} == {"Good one"}
    assert len(pdf_files(storage.library)) == 1
    assert [e for e, _ in emitted] == ["paper.created", "paper.pdf_attached", "import_job.finished"]
    assert len(emitted[0][1]) == 4 and emitted[1][1] == [rows["Good one"]["id"]] and emitted[2][1] == [job["id"]]


async def test_paper_trashed_or_deleted_between_the_phases_gets_no_pdf(login, resolver, storage, enqueued, monkeypatch):
    _, c = await login("a@example.com")
    wid, slug = await personal(c)
    root = storage.imports / slug
    for name in ("kept", "trashed", "gone"):
        write_pdf(root / f"files/{name}.pdf", f"{name} text")
    (root / "refs.bib").write_text(
        entry("kept", "Kept one", "10.6002/kept", "files/kept.pdf")
        + entry("trashed", "Trashed one", "10.6002/trashed", "files/trashed.pdf")
        + entry("gone", "Gone one", "10.6002/gone", "files/gone.pdf")
    )
    real = import_apply.run_import

    async def then_trash(db, **kw):
        out = await real(db, **kw)
        await db.flush()
        await db.execute(update(Paper).where(Paper.doi == "10.6002/trashed").values(deleted_at=datetime.now(UTC)))
        await db.execute(delete(Paper).where(Paper.doi == "10.6002/gone"))
        return out

    monkeypatch.setattr(import_apply, "run_import", then_trash)
    job = await start_and_run(c, wid, "refs.bib", resolver, storage)
    assert job["status"] == "done"
    assert (job["new"], job["with_attachments"], job["pdfs_processed"]) == (3, 3, 3)
    assert (job["pdfs_attached"], job["pdfs_failed"]) == (1, 1)  # deleted: skipped; trashed: refused
    assert [(p["ref"], p["stage"]) for p in job["problems"]] == [("trashed", "pdf")]
    async with get_sessionmaker()() as db:
        trashed = (await db.execute(select(Paper).where(Paper.doi == "10.6002/trashed"))).scalar_one()
        assert trashed.has_pdf is False and trashed.deleted_at is not None
        assert (await db.execute(select(Paper).where(Paper.doi == "10.6002/gone"))).scalar_one_or_none() is None
    assert set(await light(c, wid)) == {"Kept one"} and len(pdf_files(storage.library)) == 1


async def test_job_whose_user_is_gone_runs_as_the_workspace_owner(login, resolver, storage, enqueued):
    owner, c = await login("a@example.com")
    wid, slug = await personal(c)
    root = storage.imports / slug
    write_pdf(root / "files/a.pdf", "A text")
    (root / "ok.bib").write_text(entry("a", "A title", "10.6003/a", "files/a.pdf"))
    jid = (await start(c, wid, "ok.bib")).json()["id"]
    async with get_sessionmaker()() as db:  # users.id ON DELETE SET NULL
        await db.execute(update(ImportJob).where(ImportJob.id == uuid.UUID(jid)).values(user_id=None))
        await db.commit()
    assert await run(jid, resolver, storage) == "done"
    async with get_sessionmaker()() as db:
        paper = (await db.execute(select(Paper).where(Paper.doi == "10.6003/a"))).scalar_one()
    assert paper.created_by == owner.id and paper.has_pdf is True


async def test_job_of_a_deleted_workspace_is_skipped(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    r = await c.post(f"{API}/workspaces", json={"name": "Lab"})
    wid, slug = r.json()["id"], r.json()["slug"]
    (storage.imports / slug).mkdir()
    (storage.imports / slug / "ok.bib").write_text(entry("a", "A title", "10.6004/a"))
    jid = (await start(c, wid, "ok.bib")).json()["id"]
    async with get_sessionmaker()() as db:
        await db.execute(delete(Workspace).where(Workspace.id == uuid.UUID(wid)))  # the job goes with it (CASCADE)
        await db.commit()
    assert await job_row(jid) is None
    assert await run(jid, resolver, storage) == "skipped"
    async with get_sessionmaker()() as db:
        assert (await db.execute(select(Paper))).scalars().all() == []


async def test_workspace_deleted_while_the_job_runs(login, resolver, storage, enqueued, monkeypatch):
    _, c = await login("a@example.com")
    r = await c.post(f"{API}/workspaces", json={"name": "Lab"})
    wid, slug = r.json()["id"], r.json()["slug"]
    root = storage.imports / slug
    write_pdf(root / "files/a.pdf", "A text")
    (root / "ok.bib").write_text(entry("a", "A title", "10.6016/a", "files/a.pdf"))
    jid = (await start(c, wid, "ok.bib")).json()["id"]
    real = import_job._attach_pdf

    async def delete_first(**kw):
        async with get_sessionmaker()() as db:
            await db.execute(delete(Workspace).where(Workspace.id == uuid.UUID(wid)))
            await db.commit()
        return await real(**kw)

    monkeypatch.setattr(import_job, "_attach_pdf", delete_first)
    # Before the fix the worker task itself raised (InvalidRequestError: Could not refresh instance).
    assert await run(jid, resolver, storage) == "skipped"
    assert await job_row(jid) is None and pdf_files(storage.library) == []


# ================================================================== workspace isolation
async def test_attachment_paths_never_reach_another_workspace_folder(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    wid, slug = await personal(c)
    _, other = await login("b@example.com")
    _, other_slug = await personal(other)
    root = storage.imports / slug
    write_pdf(storage.imports / other_slug / "files/theirs.pdf", "their text")
    write_pdf(storage.imports / f"{slug}-x" / "files/prefix.pdf", "prefix sibling")  # shares the slug as a prefix
    (root / "files").mkdir(parents=True)
    imports = str(storage.imports).replace("\\", "/")
    (root / "refs.bib").write_text(
        entry("abs", "Absolute other", "10.6005/abs", f"{imports}/{other_slug}/files/theirs.pdf")
        + entry("rel", "Relative other", "10.6005/rel", f"../{other_slug}/files/theirs.pdf")
        + entry("pre", "Prefix sibling", "10.6005/pre", f"{imports}/{slug}-x/files/prefix.pdf")
        + entry("uri", "URI other", "10.6005/uri", f"file://{imports}/{other_slug}/files/theirs.pdf")
    )
    job = await start_and_run(c, wid, "refs.bib", resolver, storage)
    assert job["status"] == "done" and (job["new"], job["pdfs_attached"], job["pdfs_failed"]) == (4, 0, 4)
    reasons = {p["ref"]: p["reason"] for p in job["problems"]}
    assert "'..'" in reasons["rel"]
    assert all("outside the import folder" in reasons[k] for k in ("abs", "pre", "uri"))
    assert pdf_files(storage.library) == []


async def test_matching_and_pdfs_stay_in_the_job_workspace(login, resolver, storage, enqueued):
    _, a = await login("a@example.com")
    _, b = await login("b@example.com")
    wid_a, slug_a = await personal(a)
    wid_b, _ = await personal(b)
    bib = entry("x", "Shared DOI paper", "10.6006/x", "files/x.pdf")
    r = await b.post(
        f"{API}/imports", data={"workspace_id": wid_b}, files={"file": ("x.bib", bib.encode(), "application/x-bibtex")}
    )
    assert r.status_code == 200 and r.json()["new"] == 1, r.text
    write_pdf(storage.imports / slug_a / "files/x.pdf", "x text")
    (storage.imports / slug_a / "refs.bib").write_text(bib)

    job = await start_and_run(a, wid_a, "refs.bib", resolver, storage)
    assert (job["new"], job["matched"], job["pdfs_attached"]) == (1, 0, 1)
    (in_a,) = (await light(a, wid_a)).values()
    (in_b,) = (await light(b, wid_b)).values()
    assert in_a["id"] != in_b["id"] and in_a["has_pdf"] is True and in_b["has_pdf"] is False
    # B cannot see A's job, by its id or in its own list.
    assert (await b.get(f"{API}/workspaces/{wid_b}/import-jobs")).json() == []
    assert (await b.get(f"{API}/workspaces/{wid_b}/import-jobs/{job['id']}")).status_code == 404
    assert (await b.get(f"{API}/workspaces/{wid_a}/import-jobs/{job['id']}")).status_code == 404


async def test_stale_expiry_and_the_one_job_rule_are_per_workspace(login, storage, enqueued):
    _, a = await login("a@example.com")
    _, b = await login("b@example.com")
    wid_a, slug_a = await personal(a)
    wid_b, slug_b = await personal(b)
    for slug in (slug_a, slug_b):
        (storage.imports / slug).mkdir()
        (storage.imports / slug / "ok.bib").write_text(entry("a", "A title", "10.6007/a"))
    ja = (await start(a, wid_a, "ok.bib")).json()["id"]
    async with get_sessionmaker()() as db:
        await db.execute(text("UPDATE import_jobs SET updated_at = now() - interval '2 hours'"))
        await db.commit()
    # B starting its own job neither waits for A's job nor expires it.
    assert (await start(b, wid_b, "ok.bib")).status_code == 202
    assert (await job_row(ja)).status == "queued"
    assert (await start(a, wid_a, "ok.bib")).status_code == 202  # A's own start does expire it
    assert (await job_row(ja)).status == "failed"


# ================================================================== permissions
async def test_viewer_with_a_write_pat_cannot_start_and_a_removed_member_cannot_read(
    login, pat_client, storage, enqueued
):
    _, owner = await login("owner@example.com")
    viewer_user, viewer = await login("viewer@example.com")
    r = await owner.post(f"{API}/workspaces", json={"name": "Lab"})
    wid, slug = r.json()["id"], r.json()["slug"]
    await join_workspace(owner, viewer, wid, "viewer@example.com", "viewer")
    (storage.imports / slug).mkdir()
    (storage.imports / slug / "ok.bib").write_text(entry("a", "A title", "10.6008/a"))

    pat = await pat_client(viewer, ("read:papers", "write:papers"))
    assert (await pat.post(f"{API}/workspaces/{wid}/import-jobs", json={"source": "ok.bib"})).status_code == 404
    assert (await pat.get(f"{API}/workspaces/{wid}/import-folder")).status_code == 404
    jid = (await start(owner, wid, "ok.bib")).json()["id"]
    assert (await pat.get(f"{API}/workspaces/{wid}/import-jobs/{jid}")).status_code == 200

    assert (await owner.delete(f"{API}/workspaces/{wid}/members/{viewer_user.id}")).status_code == 204
    for c in (viewer, pat):
        assert (await c.get(f"{API}/workspaces/{wid}/import-jobs")).status_code == 404
        assert (await c.get(f"{API}/workspaces/{wid}/import-jobs/{jid}")).status_code == 404


# ================================================================== invalid input
async def test_invalid_sources_are_422_and_create_no_job(login, storage, enqueued):
    _, c = await login("a@example.com")
    wid, slug = await personal(c)
    root = storage.imports / slug
    root.mkdir()
    (root / "ok.bib").write_text(entry("a", "A title", "10.6009/a"))
    (root / "dir.bib").mkdir()
    for bad in ("ok\x00.bib", "ok.bib\x00", "\x00", "dir.bib", "x" * 297 + ".bib", "", "ok"):
        r = await start(c, wid, bad)
        assert r.status_code == 422, (bad, r.text)
        assert "\x00" not in r.text and "\\u0000" not in r.text
    for body in ({}, {"source": None}, {"source": 123}, {"source": ["ok.bib"]}):
        assert (await c.post(f"{API}/workspaces/{wid}/import-jobs", json=body)).status_code == 422, body
    assert (await c.get(f"{API}/workspaces/{wid}/import-jobs/not-a-uuid")).status_code == 422
    assert (await c.get(f"{API}/workspaces/{wid}/import-jobs/{uuid.uuid4()}")).status_code == 404
    assert (await c.get(f"{API}/workspaces/{wid}/import-jobs")).json() == []
    assert enqueued.jobs == []


async def test_source_name_length_boundary(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    wid, slug = await personal(c)
    # 300 characters exactly (the column and schema limit), split into directories to stay under NAME_MAX.
    name = "a" * 100 + "/" + "b" * 100 + "/" + "c" * 94 + ".bib"
    assert len(name) == 300
    (storage.imports / slug / name).parent.mkdir(parents=True)
    (storage.imports / slug / name).write_text(entry("a", "A title", "10.6010/a"))
    listed = (await c.get(f"{API}/workspaces/{wid}/import-folder")).json()["files"]
    assert [f["name"] for f in listed] == [name]
    job = await start_and_run(c, wid, name, resolver, storage)
    assert job["status"] == "done" and job["source"] == name and job["new"] == 1
    assert (await start(c, wid, "d/" + name)).status_code == 422  # 302


async def test_nul_in_the_file_and_encoded_nul_in_a_path_do_not_break_the_job(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    wid, slug = await personal(c)
    root = storage.imports / slug
    write_pdf(root / "files/ok.pdf", "ok text")
    (root / "refs.bib").write_bytes(
        b"@article{n\x00ul, title={Nul\x00 title}, year={2024}, doi={10.6011/nul}, file={:files/ok.pdf:application/pdf}}\n"
        + entry("enc", "Encoded NUL path", "10.6011/enc", "file://files/ok%00.pdf").encode()
    )
    job = await start_and_run(c, wid, "refs.bib", resolver, storage)
    assert job["status"] == "done" and (job["new"], job["pdfs_attached"], job["pdfs_failed"]) == (2, 1, 1)
    (problem,) = job["problems"]
    assert problem["ref"] == "enc" and "invalid path" in problem["reason"] and "\x00" not in problem["reason"]
    rows = await light(c, wid)
    assert rows["Nul title"]["has_pdf"] is True and rows["Encoded NUL path"]["has_pdf"] is False


# ================================================================== limits
async def test_record_limit_is_inclusive_and_too_many_writes_nothing(login, resolver, storage, enqueued, monkeypatch):
    monkeypatch.setattr(import_job, "MAX_RECORDS", 2)
    _, c = await login("a@example.com")
    wid, slug = await personal(c)
    root = storage.imports / slug
    root.mkdir()
    (root / "two.bib").write_text(entry("a", "Paper A", "10.6012/a") + entry("b", "Paper B", "10.6012/b"))
    (root / "three.bib").write_text(
        entry("c", "Paper C", "10.6012/c") + entry("d", "Paper D", "10.6012/d") + entry("e", "Paper E", "10.6012/e")
    )
    assert (await start_and_run(c, wid, "two.bib", resolver, storage))["status"] == "done"
    job = await start_and_run(c, wid, "three.bib", resolver, storage)
    assert job["status"] == "failed" and job["error"] == "Too many records (at most 2 per file)"
    assert set(await light(c, wid)) == {"Paper A", "Paper B"}


async def test_source_size_limit_is_inclusive(login, resolver, storage, enqueued, monkeypatch):
    _, c = await login("a@example.com")
    wid, slug = await personal(c)
    root = storage.imports / slug
    root.mkdir()
    data = entry("a", "Paper A", "10.6013/a").encode()
    (root / "exact.bib").write_bytes(data)
    (root / "over.bib").write_bytes(data + b" ")
    monkeypatch.setattr(import_job, "MAX_SOURCE_BYTES", len(data))
    assert (await start_and_run(c, wid, "exact.bib", resolver, storage))["status"] == "done"
    job = await start_and_run(c, wid, "over.bib", resolver, storage)
    assert job["status"] == "failed" and job["error"] == "The bibliography file is too large"


async def test_problem_list_is_capped_but_counts_are_not_and_long_texts_are_cut(
    login, resolver, storage, enqueued, monkeypatch
):
    monkeypatch.setattr(import_job, "MAX_PROBLEMS", 2)
    _, c = await login("a@example.com")
    wid, slug = await personal(c)
    root = storage.imports / slug
    root.mkdir()
    long_key = "k" * 250
    long_path = "files/" + "p" * 200 + ".pdf"  # missing: its label is cut to 120 characters
    (root / "refs.bib").write_text(
        entry(long_key, "Paper A", "10.6014/a", long_path)
        + entry("b", "Paper B", "10.6014/b", "files/missing-b.pdf")
        + entry("c", "Paper C", "10.6014/c", "files/missing-c.pdf")
    )
    job = await start_and_run(c, wid, "refs.bib", resolver, storage)
    assert job["status"] == "done" and (job["pdfs_processed"], job["pdfs_failed"]) == (3, 3)
    assert len(job["problems"]) == 2
    first = job["problems"][0]
    assert len(first["ref"]) == 200 and first["ref"].endswith("…") and first["ref"].startswith("k" * 199)
    label = first["reason"].split(": ")[0]
    assert len(label) == 120 and label.endswith("…") and len(first["reason"]) <= 300


async def test_job_list_shows_the_newest_first_up_to_the_limit(login, storage, enqueued, monkeypatch):
    from app.api.v1 import import_jobs

    monkeypatch.setattr(import_jobs, "LIST_LIMIT", 2)
    _, c = await login("a@example.com")
    wid, _ = await personal(c)
    now = datetime.now(UTC)
    async with get_sessionmaker()() as db:
        for i in range(3):
            db.add(ImportJob(
                workspace_id=uuid.UUID(wid), source=f"{i}.bib", status="done", created_at=now - timedelta(hours=3 - i),
                problems=[],
            ))
        await db.commit()
    assert [j["source"] for j in (await c.get(f"{API}/workspaces/{wid}/import-jobs")).json()] == ["2.bib", "1.bib"]


@pytest.mark.parametrize(("minutes", "expired"), [(29, False), (31, True)])
async def test_stale_after_boundary(login, storage, enqueued, minutes, expired):
    _, c = await login("a@example.com")
    wid, slug = await personal(c)
    (storage.imports / slug).mkdir()
    (storage.imports / slug / "ok.bib").write_text(entry("a", "A title", "10.6015/a"))
    jid = (await start(c, wid, "ok.bib")).json()["id"]
    async with get_sessionmaker()() as db:
        await db.execute(
            update(ImportJob).where(ImportJob.id == uuid.UUID(jid))
            .values(status="running", updated_at=datetime.now(UTC) - timedelta(minutes=minutes))
        )
        await db.commit()
    assert (await start(c, wid, "ok.bib")).status_code == (202 if expired else 409)
    old = await job_row(jid)
    if expired:
        assert old.status == "failed" and old.finished_at is not None and "worker stopped" in old.error
    else:
        assert (old.status, old.error, old.finished_at) == ("running", None, None)
