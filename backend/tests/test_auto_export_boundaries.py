"""Boundary tests for auto-export (services.auto_export, the worker cron, the API) not covered by test_auto_export.py:
empty libraries and empty filters, missing / unwritable output locations, overwriting, clean-up after a failure,
workspace isolation, roles and PAT scopes, per-workspace limits, and the cron schedule at minute boundaries."""

import json
import os
import shutil
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, select

from app.db.session import get_sessionmaker
from app.models import AutoExport, Collection
from app.models.collection import paper_collections
from app.services import auto_export
from app.services.auto_export import sync_auto_exports
from tests.helpers import join_workspace

API = "/api/v1"


async def personal_ws(c) -> dict:
    return next(w for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


async def add(c, title, **kw):
    r = await c.post(f"{API}/papers/metadata-only", json={"title": title, **kw})
    assert r.status_code == 201, r.text
    return r.json()


async def make(c, ws_id, **body):
    body = {"format": "bibtex", "filename": "refs.bib", **body}
    return await c.post(f"{API}/workspaces/{ws_id}/auto-exports", json=body)


async def sync(storage):
    return await sync_auto_exports(get_sessionmaker(), storage.exports)


async def row(ae_id) -> AutoExport:
    async with get_sessionmaker()() as db:
        return (await db.execute(select(AutoExport).where(AutoExport.id == uuid.UUID(str(ae_id))))).scalar_one()


def temp_files(d):
    return [p.name for p in d.iterdir() if p.name.endswith(".tmp")] if d.is_dir() else []


# ---------------------------------------------------------------- empty library / zero matches
async def test_empty_library_writes_an_empty_file_per_format_matching_export(login, storage, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    defs = {"bibtex": "refs.bib", "ris": "refs.ris", "csljson": "refs.json"}
    ids = {}
    for fmt, name in defs.items():
        r = await make(c, ws["id"], format=fmt, filename=name)
        assert r.status_code == 201, r.text
        ids[fmt] = r.json()["id"]

    res = await sync(storage)
    assert len(res.written) == 3 and not res.failed and not res.skipped
    for fmt, name in defs.items():
        got = (storage.exports / ws["slug"] / name).read_text(encoding="utf-8")
        expected = (await c.get(f"{API}/export", params={"format": fmt, "workspace_id": ws["id"]})).text
        assert got == expected, fmt
        r = await row(ids[fmt])
        assert r.paper_count == 0 and r.last_error is None and r.last_written_at is not None
        assert r.fingerprint and r.fingerprint.startswith("0:-:")  # no papers: count 0, no newest update
    assert json.loads((storage.exports / ws["slug"] / "refs.json").read_text(encoding="utf-8")) == []

    # still empty: nothing is rewritten
    res = await sync(storage)
    assert not res.written and len(res.skipped) == 3

    # the first paper moves the fingerprint off the empty state
    await add(c, "First paper")
    res = await sync(storage)
    assert len(res.written) == 3
    assert len(json.loads((storage.exports / ws["slug"] / "refs.json").read_text(encoding="utf-8"))) == 1


async def test_no_definitions_is_a_no_op(clean, storage):
    res = await sync(storage)
    assert (res.written, res.skipped, res.failed) == ([], [], [])
    assert list(storage.exports.iterdir()) == []


async def test_filters_matching_nothing_give_an_empty_file(login, storage, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    await add(c, "Alpha paper", year=2024, tags=["bgp"])
    for name, flt in {"tag.bib": {"tag": "nothing"}, "year.bib": {"year": 1901}, "q.bib": {"q": "zzzz-no-match"},
                      "st.bib": {"status": "read"}}.items():
        assert (await make(c, ws["id"], filename=name, **flt)).status_code == 201, name
    res = await sync(storage)
    assert len(res.written) == 4 and not res.failed
    for name in ("tag.bib", "year.bib", "q.bib", "st.bib"):
        assert "Alpha paper" not in (storage.exports / ws["slug"] / name).read_text(encoding="utf-8"), name
    listed = (await c.get(f"{API}/workspaces/{ws['id']}/auto-exports")).json()
    assert {a["paper_count"] for a in listed} == {0}


async def test_deleted_collection_leaves_an_empty_export_instead_of_the_whole_library(login, storage, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    p = await add(c, "Alpha paper")
    await add(c, "Beta paper")
    async with get_sessionmaker()() as db:
        col = Collection(workspace_id=uuid.UUID(ws["id"]), name="Reading")
        db.add(col)
        await db.commit()
        cid = col.id
        await db.execute(paper_collections.insert().values(paper_id=uuid.UUID(p["id"]), collection_id=cid))
        await db.commit()
    ae = (await make(c, ws["id"], collection_id=str(cid))).json()
    await sync(storage)
    path = storage.exports / ws["slug"] / "refs.bib"
    assert "Alpha paper" in path.read_text(encoding="utf-8")

    assert (await c.delete(f"{API}/collections/{cid}")).status_code == 204
    res = await sync(storage)
    assert res.written == [uuid.UUID(ae["id"])]
    text = path.read_text(encoding="utf-8")
    assert "Alpha paper" not in text and "Beta paper" not in text
    assert (await row(ae["id"])).paper_count == 0
    # the definition keeps pointing at the (gone) collection; it is not widened
    assert (await c.get(f"{API}/workspaces/{ws['id']}/auto-exports")).json()[0]["collection_id"] == str(cid)


async def test_trash_and_restore_move_the_paper_out_and_back(login, storage, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    p = await add(c, "Alpha paper")
    await add(c, "Beta paper")
    ae = (await make(c, ws["id"])).json()
    await sync(storage)
    path = storage.exports / ws["slug"] / "refs.bib"

    assert (await c.delete(f"{API}/papers/{p['id']}")).status_code == 204  # to the trash
    assert len((await sync(storage)).written) == 1
    assert "Alpha paper" not in path.read_text(encoding="utf-8") and (await row(ae["id"])).paper_count == 1

    assert (await c.post(f"{API}/papers/{p['id']}/restore")).status_code == 200
    assert len((await sync(storage)).written) == 1
    assert "Alpha paper" in path.read_text(encoding="utf-8") and (await row(ae["id"])).paper_count == 2


# ---------------------------------------------------------------- output location
async def test_missing_export_root_is_created(login, storage, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    await add(c, "Alpha paper")
    assert (await make(c, ws["id"])).status_code == 201
    shutil.rmtree(storage.exports)
    res = await sync(storage)
    assert len(res.written) == 1 and not res.failed
    assert "Alpha paper" in (storage.exports / ws["slug"] / "refs.bib").read_text(encoding="utf-8")


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores directory permissions")
async def test_unwritable_directory_is_recorded_leaves_no_temp_and_recovers(login, storage, resolver):
    _, a = await login("a@example.com")
    _, b = await login("b@example.com")
    ws_a, ws_b = await personal_ws(a), await personal_ws(b)
    await add(a, "Alpha paper")
    bad = (await make(a, ws_a["id"])).json()
    good = (await make(b, ws_b["id"])).json()

    locked = storage.exports / ws_a["slug"]
    locked.mkdir()
    locked.chmod(0o500)
    try:
        res = await sync(storage)
        assert res.failed == [uuid.UUID(bad["id"])] and res.written == [uuid.UUID(good["id"])]
        r = await row(bad["id"])
        assert r.last_error.startswith("PermissionError") and r.last_written_at is None and r.fingerprint is None
        assert list(locked.iterdir()) == []
        # the failure stays visible in the API until it is fixed
        listed = (await a.get(f"{API}/workspaces/{ws_a['id']}/auto-exports")).json()
        assert listed[0]["last_error"].startswith("PermissionError")
        # and it is retried on every pass (not skipped)
        res = await sync(storage)
        assert res.failed == [uuid.UUID(bad["id"])] and res.skipped == [uuid.UUID(good["id"])]
    finally:
        locked.chmod(0o700)

    res = await sync(storage)
    assert res.written == [uuid.UUID(bad["id"])] and not res.failed
    assert (await row(bad["id"])).last_error is None
    assert [p.name for p in locked.iterdir()] == ["refs.bib"]


async def test_directory_in_place_of_the_file_fails_without_touching_it(login, storage, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    await add(c, "Alpha paper")
    bad = (await make(c, ws["id"])).json()
    good = (await make(c, ws["id"], filename="other.bib")).json()
    blocker = storage.exports / ws["slug"] / "refs.bib"
    blocker.mkdir(parents=True)
    (blocker / "keep.txt").write_text("mine", encoding="utf-8")

    res = await sync(storage)
    assert res.failed == [uuid.UUID(bad["id"])] and res.written == [uuid.UUID(good["id"])]
    assert (blocker / "keep.txt").read_text(encoding="utf-8") == "mine"
    assert temp_files(blocker.parent) == []
    assert (await row(bad["id"])).last_error


async def test_existing_file_with_the_same_name_is_replaced(login, storage, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    await add(c, "Alpha paper")
    target = storage.exports / ws["slug"] / "refs.bib"
    target.parent.mkdir()
    target.write_text("hand-written content", encoding="utf-8")
    assert (await make(c, ws["id"])).status_code == 201
    assert len((await sync(storage)).written) == 1
    text = target.read_text(encoding="utf-8")
    assert "hand-written content" not in text and "Alpha paper" in text
    assert temp_files(target.parent) == []


async def test_long_error_message_is_truncated(login, storage, resolver, monkeypatch):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    ae = (await make(c, ws["id"])).json()

    def boom(target, data):
        raise OSError("x" * 5000)

    monkeypatch.setattr(auto_export, "write_atomic", boom)
    assert len((await sync(storage)).failed) == 1
    assert (await row(ae["id"])).last_error == "OSError: " + "x" * 200


async def test_failure_after_a_good_write_keeps_the_previous_file_and_state(login, storage, resolver, monkeypatch):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    p = await add(c, "Alpha paper")
    ae = (await make(c, ws["id"])).json()
    await sync(storage)
    path = storage.exports / ws["slug"] / "refs.bib"
    before = await row(ae["id"])

    assert (await c.patch(f"{API}/papers/{p['id']}", json={"title": "Alpha revised"})).status_code == 200

    def render_fails(db, ae_):
        raise RuntimeError("render broke")

    monkeypatch.setattr(auto_export, "render_for", render_fails)
    assert len((await sync(storage)).failed) == 1
    after = await row(ae["id"])
    assert "Alpha paper" in path.read_text(encoding="utf-8")  # the old file stays
    assert after.fingerprint == before.fingerprint and after.last_written_at == before.last_written_at
    assert after.paper_count == before.paper_count and after.last_error == "RuntimeError: render broke"
    assert temp_files(path.parent) == []


async def test_definition_deleted_during_a_pass_is_ignored(login, storage, resolver, monkeypatch):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    first = (await make(c, ws["id"], filename="a.bib")).json()
    second = (await make(c, ws["id"], filename="b.bib")).json()

    real = auto_export.fingerprint
    calls = []

    async def fp_and_delete_the_other(db, ae):
        if not calls:
            other = second["id"] if str(ae.id) == first["id"] else first["id"]
            async with get_sessionmaker()() as s:
                await s.execute(delete(AutoExport).where(AutoExport.id == uuid.UUID(other)))
                await s.commit()
        calls.append(ae.id)
        return await real(db, ae)

    monkeypatch.setattr(auto_export, "fingerprint", fp_and_delete_the_other)
    res = await sync(storage)
    assert len(res.written) == 1 and not res.failed and not res.skipped
    assert len(calls) == 1
    kept = "a.bib" if str(res.written[0]) == first["id"] else "b.bib"
    assert [p.name for p in (storage.exports / ws["slug"]).iterdir()] == [kept]


async def test_paper_cap_limits_the_file_but_not_change_detection(login, storage, resolver, monkeypatch):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    for t in ("Alpha paper", "Beta paper", "Gamma paper"):
        await add(c, t)
    ae = (await make(c, ws["id"], format="csljson", filename="all.json")).json()
    monkeypatch.setattr(auto_export, "MAX_AUTO_EXPORT_PAPERS", 2)
    await sync(storage)
    titles = [e["title"] for e in json.loads((storage.exports / ws["slug"] / "all.json").read_text(encoding="utf-8"))]
    assert titles == ["Alpha paper", "Beta paper"]  # oldest first
    assert (await row(ae["id"])).paper_count == 2
    fp = (await row(ae["id"])).fingerprint
    assert fp.startswith("3:")  # the fingerprint still covers every matching paper


# ---------------------------------------------------------------- workspaces and roles
async def test_workspaces_are_isolated_and_may_reuse_a_filename(login, storage, resolver):
    _, a = await login("a@example.com")
    _, b = await login("b@example.com")
    ws_a, ws_b = await personal_ws(a), await personal_ws(b)
    await add(a, "Alpha paper")
    await add(b, "Beta paper")
    shared = (await a.post(f"{API}/workspaces", json={"name": "Lab"})).json()
    for client, ws in ((a, ws_a), (b, ws_b), (a, shared)):
        assert (await make(client, ws["id"])).status_code == 201

    res = await sync(storage)
    assert len(res.written) == 3
    text_a = (storage.exports / ws_a["slug"] / "refs.bib").read_text(encoding="utf-8")
    text_b = (storage.exports / ws_b["slug"] / "refs.bib").read_text(encoding="utf-8")
    text_s = (storage.exports / shared["slug"] / "refs.bib").read_text(encoding="utf-8")
    assert "Alpha paper" in text_a and "Beta paper" not in text_a
    assert "Beta paper" in text_b and "Alpha paper" not in text_b
    assert "Alpha paper" not in text_s and "Beta paper" not in text_s

    # deleting one workspace's definition removes only that workspace's file
    ae_b = (await b.get(f"{API}/workspaces/{ws_b['id']}/auto-exports")).json()[0]
    assert (await b.delete(f"{API}/workspaces/{ws_b['id']}/auto-exports/{ae_b['id']}")).status_code == 204
    assert not (storage.exports / ws_b["slug"] / "refs.bib").exists()
    assert (storage.exports / ws_a["slug"] / "refs.bib").is_file()
    assert (storage.exports / shared["slug"] / "refs.bib").is_file()


async def test_editor_can_manage_viewer_cannot_and_viewer_delete_keeps_the_file(login, storage, resolver):
    _, owner = await login("a@example.com")
    _, editor = await login("e@example.com")
    _, viewer = await login("v@example.com")
    shared = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()
    await join_workspace(owner, editor, shared["id"], "e@example.com", role="editor")
    await join_workspace(owner, viewer, shared["id"], "v@example.com", role="viewer")

    r = await make(editor, shared["id"], filename="ed.bib")
    assert r.status_code == 201, r.text
    ae = r.json()
    await sync(storage)
    path = storage.exports / shared["slug"] / "ed.bib"
    assert path.is_file()

    listed = (await viewer.get(f"{API}/workspaces/{shared['id']}/auto-exports")).json()
    assert [x["path"] for x in listed] == [f"{shared['slug']}/ed.bib"]
    assert (await viewer.delete(f"{API}/workspaces/{shared['id']}/auto-exports/{ae['id']}")).status_code == 404
    assert path.is_file()
    # an unknown id is the same 404 for the viewer (no existence oracle)
    assert (await viewer.delete(f"{API}/workspaces/{shared['id']}/auto-exports/{uuid.uuid4()}")).status_code == 404

    assert (await editor.delete(f"{API}/workspaces/{shared['id']}/auto-exports/{ae['id']}")).status_code == 204
    assert not path.exists()
    assert (await editor.delete(f"{API}/workspaces/{shared['id']}/auto-exports/{ae['id']}")).status_code == 404


async def test_read_only_pat_cannot_delete(login, pat_client, storage, resolver):
    _, owner = await login("a@example.com")
    ws = await personal_ws(owner)
    ae = (await make(owner, ws["id"])).json()
    await sync(storage)
    reader = await pat_client(owner, scopes=("read:papers",))
    assert (await reader.delete(f"{API}/workspaces/{ws['id']}/auto-exports/{ae['id']}")).status_code == 403
    assert (storage.exports / ws["slug"] / "refs.bib").is_file()
    assert len((await owner.get(f"{API}/workspaces/{ws['id']}/auto-exports")).json()) == 1


async def test_per_workspace_limit_counts_each_workspace_separately(login, storage, resolver, monkeypatch):
    from app.api.v1 import auto_exports as api_mod

    monkeypatch.setattr(api_mod, "MAX_PER_WORKSPACE", 2)
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    shared = (await c.post(f"{API}/workspaces", json={"name": "Lab"})).json()
    assert (await make(c, ws["id"], filename="a.bib")).status_code == 201
    assert (await make(c, ws["id"], filename="b.bib")).status_code == 201
    assert (await make(c, ws["id"], filename="c.bib")).status_code == 409
    assert (await make(c, shared["id"], filename="c.bib")).status_code == 201
    # freeing a slot allows one more
    first = (await c.get(f"{API}/workspaces/{ws['id']}/auto-exports")).json()[0]
    assert (await c.delete(f"{API}/workspaces/{ws['id']}/auto-exports/{first['id']}")).status_code == 204
    assert (await make(c, ws["id"], filename="c.bib")).status_code == 201


# ---------------------------------------------------------------- worker task and schedule
async def test_worker_task_uses_the_configured_export_dir_and_reports_counts(login, storage, resolver):
    from app.workers.tasks import auto_export_sync

    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    await add(c, "Alpha paper")
    ae = (await make(c, ws["id"])).json()
    before = datetime.now(UTC)
    assert await auto_export_sync({}) == {"written": 1, "skipped": 0, "failed": 0}
    after = datetime.now(UTC)
    assert (storage.exports / ws["slug"] / "refs.bib").is_file()
    written_at = (await row(ae["id"])).last_written_at
    assert written_at.tzinfo is not None and before <= written_at <= after
    assert await auto_export_sync({}) == {"written": 0, "skipped": 1, "failed": 0}


def test_cron_runs_every_minute_on_second_zero_without_overlap():
    from arq.cron import next_cron

    from app.workers.settings import WorkerSettings
    from app.workers.tasks import auto_export_sync

    job = next(j for j in WorkerSettings.cron_jobs if j.coroutine is auto_export_sync)
    assert job.second == {0} and job.minute is None and job.hour is None
    assert job.run_at_startup and job.unique
    assert 60 < job.timeout_s < 120  # longer than one period, so `unique` (not the timeout) prevents overlap

    kw = {"second": job.second, "microsecond": job.microsecond}
    us = job.microsecond
    # mid-minute -> the start of the next minute, across hour / day / year boundaries too
    assert next_cron(datetime(2026, 12, 17, 12, 0, 30), **kw) == datetime(2026, 12, 17, 12, 1, 0, us)
    assert next_cron(datetime(2026, 12, 17, 12, 59, 30), **kw) == datetime(2026, 12, 17, 13, 0, 0, us)
    assert next_cron(datetime(2026, 12, 31, 23, 59, 30), **kw) == datetime(2027, 1, 1, 0, 0, 0, us)
    # from a run, the next one is exactly one minute later (never twice in the same minute)
    run = datetime(2026, 12, 17, 12, 1, 0, us)
    assert next_cron(run, **kw) == datetime(2026, 12, 17, 12, 2, 0, us)
    # from any instant the next run is in the future, on second 0, at most a minute (and a second) away
    for start in (datetime(2026, 12, 17, 12, 0, 0), datetime(2026, 12, 17, 12, 0, 59, 999999),
                  datetime(2026, 12, 31, 23, 59, 59, 999000), datetime(2027, 2, 28, 23, 59, 59)):
        nxt = next_cron(start, **kw)
        assert start < nxt and nxt.second == 0 and nxt.microsecond == us
        assert (nxt - start).total_seconds() <= 61
