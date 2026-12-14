"""API integration tests for workspace Atom / RSS feeds."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import defusedxml.ElementTree as DET
from sqlalchemy import update

from app.db.session import get_sessionmaker
from app.models import Paper
from app.services.feed import ATOM_NS
from tests.helpers import join_workspace

API = "/api/v1"
NS = {"atom": ATOM_NS}


async def personal_ws(c) -> str:
    return next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


async def add(c, title, **kw):
    r = await c.post(f"{API}/papers/metadata-only", json={"title": title, **kw})
    assert r.status_code == 201, r.text
    return r.json()


async def test_feed_atom_and_rss_ordering_limit_and_trash(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)

    p1 = await add(c, "Older Paper", year=2023, tags=["alpha"])
    p2 = await add(c, "Middle Paper", year=2024, authors=[{"family": "Müller", "given": "Zoë"}], tags=["beta"])
    p3 = await add(c, "Newest Paper", year=2025, venue="NSDI", tags=["gamma"])
    trashed = await add(c, "Trashed Paper", year=2025)
    assert (await c.delete(f"{API}/papers/{trashed['id']}")).status_code == 204

    # Set distinct created_at timestamps so ordering is deterministic regardless of DB clock resolution.
    t0 = datetime(2026, 5, 1, 10, 0, 0, tzinfo=UTC)
    async with get_sessionmaker()() as db:
        for idx, pid in enumerate((p1["id"], p2["id"], p3["id"], trashed["id"])):
            ts = t0 + timedelta(minutes=idx)
            await db.execute(update(Paper).where(Paper.id == uuid.UUID(pid)).values(created_at=ts, updated_at=ts))
        await db.commit()

    # Default format is Atom 1.0, newest first, excluding trashed paper.
    r = await c.get(f"{API}/workspaces/{ws}/feed")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/atom+xml")
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-total-count"] == "3"
    root = DET.fromstring(r.content)
    titles = [e.findtext("atom:title", namespaces=NS) for e in root.findall("atom:entry", NS)]
    assert titles == ["Newest Paper", "Middle Paper", "Older Paper"]
    assert "Trashed Paper" not in r.text

    # RSS 2.0 with limit=2.
    r = await c.get(f"{API}/workspaces/{ws}/feed", params={"format": "rss", "limit": 2})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/rss+xml")
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-total-count"] == "2"
    rss_root = DET.fromstring(r.content)
    rss_titles = [el.findtext("title") for el in rss_root.findall("channel/item")]
    assert rss_titles == ["Newest Paper", "Middle Paper"]

    # Validation errors for invalid format / limit.
    assert (await c.get(f"{API}/workspaces/{ws}/feed", params={"format": "json"})).status_code == 422
    assert (await c.get(f"{API}/workspaces/{ws}/feed", params={"limit": 0})).status_code == 422
    assert (await c.get(f"{API}/workspaces/{ws}/feed", params={"limit": 101})).status_code == 422


async def test_feed_authorization_and_workspace_isolation(login, pat_client, resolver):
    _, owner = await login("a@example.com")
    ws_personal = await personal_ws(owner)
    await add(owner, "Personal Secret Paper")

    ws_shared = (await owner.post(f"{API}/workspaces", json={"name": "Shared Lab"})).json()["id"]
    await add(owner, "Shared Paper", workspace_id=ws_shared)

    _, other = await login("b@example.com")
    # Other user cannot see owner's personal or shared workspace (404, never 403).
    assert (await other.get(f"{API}/workspaces/{ws_personal}/feed")).status_code == 404
    assert (await other.get(f"{API}/workspaces/{ws_shared}/feed")).status_code == 404
    assert (await other.get(f"{API}/workspaces/{uuid.uuid4()}/feed")).status_code == 404

    # Once invited as viewer, other can read the shared workspace feed, and only its papers appear.
    await join_workspace(owner, other, ws_shared, "b@example.com", role="viewer")
    r = await other.get(f"{API}/workspaces/{ws_shared}/feed")
    assert r.status_code == 200, r.text
    assert "Shared Paper" in r.text and "Personal Secret Paper" not in r.text

    # PAT with read:papers works; PAT without read:papers gets 403.
    ok_pat = await pat_client(owner, scopes=("read:papers",))
    r = await ok_pat.get(f"{API}/workspaces/{ws_personal}/feed")
    assert r.status_code == 200 and "Personal Secret Paper" in r.text

    no_scope_pat = await pat_client(owner, scopes=("write:papers",))
    assert (await no_scope_pat.get(f"{API}/workspaces/{ws_personal}/feed")).status_code == 403

    # Unauthenticated request gets 401; passing a PAT in query string must NOT authenticate.
    token = ok_pat.headers["Authorization"].removeprefix("Bearer ")
    anon = await pat_client(owner)
    anon.headers.pop("Authorization")
    assert (await anon.get(f"{API}/workspaces/{ws_personal}/feed")).status_code == 401
    assert (await anon.get(f"{API}/workspaces/{ws_personal}/feed", params={"token": token})).status_code == 401


async def test_feed_xml_escaping_end_to_end(login, resolver):
    _, c = await login("a@example.com")
    ws = (await c.post(f"{API}/workspaces", json={"name": 'Lab <A & "B">'})).json()["id"]
    tricky_title = '<script>alert("x")</script> & \'quotes\' ]]>'
    await add(
        c,
        tricky_title,
        workspace_id=ws,
        authors=[{"family": "O'Brien & <Co>", "given": "Pat"}],
        venue='Conf "1 & 2"',
        abstract="Abstract with <tags> & 'entities'",
        tags=["a&b<c>"],
    )

    for fmt in ("atom", "rss"):
        r = await c.get(f"{API}/workspaces/{ws}/feed", params={"format": fmt})
        assert r.status_code == 200, r.text
        assert "<script>" not in r.text
        root = DET.fromstring(r.content)
        if fmt == "atom":
            assert root.findtext("atom:title", namespaces=NS) == 'BiblioFlow — Lab <A & "B">'
            entry = root.find("atom:entry", NS)
            assert entry is not None and entry.findtext("atom:title", namespaces=NS) == tricky_title
            assert entry.find("atom:category", NS).attrib["term"] == "a&b<c>"
        else:
            channel = root.find("channel")
            assert channel is not None and channel.findtext("title") == 'BiblioFlow — Lab <A & "B">'
            item = channel.find("item")
            assert item is not None and item.findtext("title") == tricky_title
            assert item.findtext("category") == "a&b<c>"


async def test_feed_empty_limits_restore_editor_and_rate_limit(login, resolver, monkeypatch):
    from app.api.v1 import feed as feed_api

    _, owner = await login("feed-owner@example.com")
    _, editor = await login("feed-editor@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Empty Lab"})).json()["id"]
    await join_workspace(owner, editor, ws, "feed-editor@example.com", role="editor")

    # Empty workspace returns valid empty Atom & RSS feeds with X-Total-Count: 0
    for fmt in ("atom", "rss"):
        r = await editor.get(f"{API}/workspaces/{ws}/feed", params={"format": fmt, "limit": 100})
        assert r.status_code == 200, r.text
        assert r.headers["x-total-count"] == "0"
        DET.fromstring(r.content)

    # Boundary limit=1 and restore brings a trashed paper back into the feed
    p = await add(owner, "Restorable Feed Paper", workspace_id=ws)
    assert (await owner.delete(f"{API}/papers/{p['id']}")).status_code == 204
    r_trashed = await editor.get(f"{API}/workspaces/{ws}/feed", params={"limit": 1})
    assert r_trashed.status_code == 200 and r_trashed.headers["x-total-count"] == "0"
    assert (await owner.post(f"{API}/papers/{p['id']}/restore")).status_code == 200
    r_restored = await editor.get(f"{API}/workspaces/{ws}/feed", params={"limit": 1})
    assert r_restored.status_code == 200 and r_restored.headers["x-total-count"] == "1"
    assert "Restorable Feed Paper" in r_restored.text

    # Rate limit returns 429
    monkeypatch.setattr(feed_api, "FEED_RATE_LIMIT", 2)
    _, limited = await login("feed-limited@example.com")
    ws_lim = await personal_ws(limited)
    assert (await limited.get(f"{API}/workspaces/{ws_lim}/feed")).status_code == 200
    assert (await limited.get(f"{API}/workspaces/{ws_lim}/feed")).status_code == 200
    assert (await limited.get(f"{API}/workspaces/{ws_lim}/feed")).status_code == 429
