"""More boundary cases of ``GET /export`` and auto-export that the other export tests (test_export_api.py,
test_export_boundaries.py, test_auto_export*.py) do not cover: the per-user rate limit, NUL and LIKE wildcards in
the filters, the paper cap of the download, every create-time limit of an auto-export, blank filters, the status
filter, the CSRF check, symlinks inside the export directory, and a definition deleted while its file is written."""

import asyncio
import json
import uuid

import pytest
from sqlalchemy import func, select

from app.db.session import get_sessionmaker
from app.models import AutoExport
from app.services import auto_export
from app.services.auto_export import sync_auto_exports
from tests.helpers import join_workspace

API = "/api/v1"
FOREIGN_ORIGIN = "https://" + "evil.example.org"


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


async def count_definitions() -> int:
    async with get_sessionmaker()() as db:
        return (await db.execute(select(func.count()).select_from(AutoExport))).scalar_one()


async def titles(c, **params) -> list[str]:
    r = await c.get(f"{API}/export", params={"format": "csljson", **params})
    assert r.status_code == 200, r.text
    return sorted(i["title"] for i in json.loads(r.text))


# ------------------------------------------------------------------ GET /export
async def test_export_rate_limit_is_per_user_and_shared_by_cookie_and_pat(login, pat_client, resolver):
    from app.api.v1 import export as export_api

    _, a = await login("a@example.com")
    _, b = await login("b@example.com")
    await add(a, "Rate limited paper")
    pat = await pat_client(a, scopes=("read:papers",))
    limit = export_api.EXPORT_RATE_LIMIT
    for i in range(limit - 1):
        assert (await a.get(f"{API}/export")).status_code == 200, i
    assert (await pat.get(f"{API}/export")).status_code == 200  # the PAT counts against the same user
    r = await a.get(f"{API}/export")
    assert r.status_code == 429 and "Rate limited paper" not in r.text
    assert (await pat.get(f"{API}/export")).status_code == 429
    # another user has a bucket of their own
    assert (await b.get(f"{API}/export")).status_code == 200


async def test_export_filters_with_nul_and_like_wildcards(login, resolver):
    _, c = await login("a@example.com")
    await add(c, "Alpha paper", tags=["b gp"])
    await add(c, "Load at 100% capacity")
    await add(c, "Load at 1000 nodes")
    await add(c, "snake_case names")
    await add(c, "snakeXcase names")

    # NUL is treated like a space (stored text cannot hold it): no 500, and it still matches
    assert await titles(c, q="Alpha\x00paper") == ["Alpha paper"]
    assert await titles(c, tag="b\x00gp") == ["Alpha paper"]
    assert await titles(c, q="\x00") == await titles(c)  # nothing left: no filter
    # % and _ are literal characters, not LIKE wildcards
    assert await titles(c, q="100%") == ["Load at 100% capacity"]
    assert await titles(c, q="snake_case") == ["snake_case names"]
    assert await titles(c, q="%") == ["Load at 100% capacity"]


async def test_export_cap_limits_the_body_and_the_total_count(login, resolver, monkeypatch):
    from app.api.v1 import export as export_api

    _, c = await login("a@example.com")
    for t in ("Alpha paper", "Beta paper", "Gamma paper"):
        await add(c, t)
    monkeypatch.setattr(export_api, "MAX_EXPORT_PAPERS", 2)
    r = await c.get(f"{API}/export", params={"format": "csljson"})
    assert r.status_code == 200 and r.headers["x-total-count"] == "2"
    assert [i["title"] for i in json.loads(r.text)] == ["Alpha paper", "Beta paper"]  # oldest first
    r = await c.get(f"{API}/export", params={"format": "ris"})
    assert r.headers["x-total-count"] == "2" and r.text.count("ER  - ") == 2


async def test_export_rejects_unknown_workspace_methods_and_format_spelling(login, pat_client, resolver):
    _, owner = await login("a@example.com")
    ws = await personal_ws(owner)
    await add(owner, "Owner paper")
    _, other = await login("b@example.com")
    other_pat = await pat_client(other, scopes=("read:papers",))
    # a workspace that does not exist and one the caller cannot see are the same 404
    assert (await owner.get(f"{API}/export", params={"workspace_id": str(uuid.uuid4())})).status_code == 404
    r = await other_pat.get(f"{API}/export", params={"workspace_id": ws["id"]})
    assert r.status_code == 404 and "Owner paper" not in r.text
    for fmt in ("BIBTEX", "BibTeX", "csl-json", "json", ""):
        assert (await owner.get(f"{API}/export", params={"format": fmt})).status_code == 422, fmt
    assert (await owner.post(f"{API}/export")).status_code == 405


# ------------------------------------------------------------------ auto-export: create-time limits
async def test_auto_export_create_limits(login, storage, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    bad_bodies = [
        {"q": "a\x00b"},
        {"tag": "a\x00b"},
        {"q": "x" * 201},
        {"tag": "t" * 101},
        {"year": 0},
        {"year": 10000},
        {"status": "lost"},
        {"filename": "a" * 97 + ".bib"},  # 101 characters
        {"filename": ""},
        {"filename": "refs.BIB"},
        {"filename": "-refs.bib"},
        {"filename": "refs.bib "},
        {"filename": "refs.json"},  # extension of another format
        {"format": "csljson", "filename": "refs.bib"},
        {"format": "ris", "filename": "refs.json"},
        {"collection_id": "nope"},
        {"filename": None},
        {"format": None},
    ]
    for body in bad_bodies:
        r = await make(c, ws["id"], **body)
        assert r.status_code == 422, (body, r.status_code)
    assert (await c.post(f"{API}/workspaces/{ws['id']}/auto-exports", json={"filename": "x.bib"})).status_code == 422
    # a collection or workspace that does not exist is a 404, a malformed id in the path is a 422
    assert (await make(c, ws["id"], collection_id=str(uuid.uuid4()))).status_code == 404
    assert (await make(c, str(uuid.uuid4()))).status_code == 404
    assert (await make(c, "not-a-uuid")).status_code == 422
    assert await count_definitions() == 0

    # the largest accepted values
    ok = {
        "filename": "a" * 96 + ".bib",  # 100 characters
        "q": "x" * 200,
        "tag": "t" * 100,
        "year": 9999,
        "status": "wishlist",
    }
    r = await make(c, ws["id"], **ok)
    assert r.status_code == 201, r.text
    got = r.json()
    assert (got["filename"], got["q"], got["tag"], got["year"], got["status"]) == (
        ok["filename"], ok["q"], ok["tag"], 9999, "wishlist"
    )
    r = await make(c, ws["id"], filename="b.bib", year=1)
    assert r.status_code == 201 and r.json()["year"] == 1
    await sync(storage)
    assert (storage.exports / ws["slug"] / ok["filename"]).is_file()


async def test_blank_filters_are_stored_as_none_and_select_everything(login, storage, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    await add(c, "Alpha paper")
    await add(c, "Beta paper")
    r = await make(c, ws["id"], q="   ", tag=" \t ")
    assert r.status_code == 201, r.text
    assert (r.json()["q"], r.json()["tag"]) == (None, None)
    r = await make(c, ws["id"], filename="alpha.bib", q="  alpha  ", tag="  ")
    assert (r.json()["q"], r.json()["tag"]) == ("alpha", None)
    await sync(storage)
    everything = (storage.exports / ws["slug"] / "refs.bib").read_text(encoding="utf-8")
    assert "Alpha paper" in everything and "Beta paper" in everything
    only = (storage.exports / ws["slug"] / "alpha.bib").read_text(encoding="utf-8")
    assert "Alpha paper" in only and "Beta paper" not in only


async def test_status_filter_follows_status_changes(login, storage, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    p = await add(c, "Alpha paper")
    await add(c, "Beta paper")
    ae = (await make(c, ws["id"], status="read")).json()
    assert ae["status"] == "read"
    await sync(storage)
    path = storage.exports / ws["slug"] / "refs.bib"
    assert path.read_text(encoding="utf-8") == ""
    assert (await c.patch(f"{API}/papers/{p['id']}", json={"status": "read"})).status_code == 200
    assert len((await sync(storage)).written) == 1
    text = path.read_text(encoding="utf-8")
    assert "Alpha paper" in text and "Beta paper" not in text
    expected = (await c.get(f"{API}/export", params={"status": "read", "workspace_id": ws["id"]})).text
    assert text == expected


async def test_cookie_requests_from_a_foreign_origin_cannot_create_or_delete(login, make_client, storage, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    ae = (await make(c, ws["id"])).json()
    await sync(storage)
    path = storage.exports / ws["slug"] / "refs.bib"
    assert path.is_file()

    c.headers["Origin"] = FOREIGN_ORIGIN
    assert (await make(c, ws["id"], filename="other.bib")).status_code == 403
    assert (await c.delete(f"{API}/workspaces/{ws['id']}/auto-exports/{ae['id']}")).status_code == 403
    assert (await c.get(f"{API}/workspaces/{ws['id']}/auto-exports")).status_code == 200  # reads are not affected
    assert await count_definitions() == 1 and path.is_file()


async def test_delete_when_the_file_is_already_gone_and_malformed_ids(login, storage, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    ae = (await make(c, ws["id"])).json()
    await sync(storage)
    (storage.exports / ws["slug"] / "refs.bib").unlink()
    assert (await c.delete(f"{API}/workspaces/{ws['id']}/auto-exports/not-a-uuid")).status_code == 422
    assert (await c.delete(f"{API}/workspaces/not-a-uuid/auto-exports/{ae['id']}")).status_code == 422
    assert (await c.delete(f"{API}/workspaces/{ws['id']}/auto-exports/{ae['id']}")).status_code == 204
    assert await count_definitions() == 0


async def test_viewer_pat_can_list_but_not_create(login, pat_client, storage, resolver):
    _, owner = await login("a@example.com")
    _, viewer = await login("v@example.com")
    shared = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()
    await join_workspace(owner, viewer, shared["id"], "v@example.com", role="viewer")
    assert (await make(owner, shared["id"])).status_code == 201
    # even a PAT with write:papers cannot raise the viewer's role
    pat = await pat_client(viewer, scopes=("read:papers", "write:papers"))
    assert [a["filename"] for a in (await pat.get(f"{API}/workspaces/{shared['id']}/auto-exports")).json()] == [
        "refs.bib"
    ]
    assert (await make(pat, shared["id"], filename="mine.bib")).status_code == 404
    assert await count_definitions() == 1


# ------------------------------------------------------------------ auto-export: symlinks in the export directory
async def test_symlinked_workspace_directory_is_not_written_through(login, storage, resolver, tmp_path):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    await add(c, "Alpha paper")
    ae = (await make(c, ws["id"])).json()
    outside = tmp_path / "outside"
    outside.mkdir()
    (storage.exports / ws["slug"]).symlink_to(outside, target_is_directory=True)

    res = await sync(storage)
    assert res.failed == [uuid.UUID(ae["id"])] and not res.written
    assert list(outside.iterdir()) == []
    listed = (await c.get(f"{API}/workspaces/{ws['id']}/auto-exports")).json()
    assert listed[0]["last_error"].startswith("ExportPathError") and listed[0]["last_written_at"] is None


async def test_symlinked_target_file_is_neither_overwritten_nor_deleted(login, storage, resolver, tmp_path):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    await add(c, "Alpha paper")
    ae = (await make(c, ws["id"])).json()
    outside = tmp_path / "outside.bib"
    outside.write_text("keep me", encoding="utf-8")
    (storage.exports / ws["slug"]).mkdir()
    link = storage.exports / ws["slug"] / "refs.bib"
    link.symlink_to(outside)

    res = await sync(storage)
    assert res.failed == [uuid.UUID(ae["id"])]
    assert outside.read_text(encoding="utf-8") == "keep me" and link.is_symlink()

    assert (await c.delete(f"{API}/workspaces/{ws['id']}/auto-exports/{ae['id']}")).status_code == 204
    assert outside.read_text(encoding="utf-8") == "keep me"


# ------------------------------------------------------------------ auto-export: delete during a write
async def test_definition_deleted_while_its_file_is_written_leaves_no_file(login, storage, resolver, monkeypatch):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    await add(c, "Alpha paper")
    ae = (await make(c, ws["id"])).json()
    path = storage.exports / ws["slug"] / "refs.bib"

    real = auto_export.render_for
    deleting: list[asyncio.Task] = []

    async def render_while_deleted(db, ae_):
        # The user deletes the definition from the API while the worker is rendering its file.
        deleting.append(
            asyncio.create_task(c.delete(f"{API}/workspaces/{ws['id']}/auto-exports/{ae['id']}"))
        )
        await asyncio.sleep(0.5)
        return await real(db, ae_)

    monkeypatch.setattr(auto_export, "render_for", render_while_deleted)
    await sync(storage)
    (task,) = deleting
    r = await asyncio.wait_for(task, timeout=10)
    assert r.status_code == 204
    assert await count_definitions() == 0
    # Nothing is left behind for a definition that no longer exists (no later pass would ever remove it).
    assert not path.exists(), "orphaned export file"
    assert not path.parent.exists() or list(path.parent.iterdir()) == []


@pytest.mark.parametrize("fmt,name", [("ris", "refs.ris"), ("csljson", "refs.json")])
async def test_each_format_file_matches_the_download_with_filters(login, storage, resolver, fmt, name):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    await add(c, "Alpha paper", year=2024, tags=["bgp"])
    await add(c, "Beta paper", year=2023, tags=["bgp"])
    await add(c, "Gamma paper", year=2024)
    assert (await make(c, ws["id"], format=fmt, filename=name, tag="BGP", year=2024)).status_code == 201
    await sync(storage)
    text = (storage.exports / ws["slug"] / name).read_bytes().decode("utf-8")  # RIS lines end with CRLF
    params = {"format": fmt, "tag": "BGP", "year": 2024, "workspace_id": ws["id"]}
    assert text == (await c.get(f"{API}/export", params=params)).text
    assert "Alpha paper" in text and "Beta paper" not in text and "Gamma paper" not in text
