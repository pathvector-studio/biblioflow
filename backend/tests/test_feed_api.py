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


# ------------------------------------------------------------------ boundary reinforcement


async def _bulk_papers(workspace_id: str, n: int, prefix: str) -> list[uuid.UUID]:
    """Insert ``n`` papers straight into the DB with strictly increasing created_at (index 0 is the oldest)."""
    from app.models import IdentifierType

    t0 = datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)
    ids: list[uuid.UUID] = []
    async with get_sessionmaker()() as db:
        for i in range(n):
            ts = t0 + timedelta(minutes=i)
            p = Paper(
                workspace_id=uuid.UUID(workspace_id),
                identifier=f"BF-{prefix}{i:04d}",
                identifier_type=IdentifierType.internal,
                title=f"{prefix} {i:03d}",
                created_at=ts,
                updated_at=ts,
            )
            db.add(p)
            await db.flush()
            ids.append(p.id)
        await db.commit()
    return ids


def _atom_titles(content: bytes) -> list[str]:
    root = DET.fromstring(content)
    return [e.findtext("atom:title", namespaces=NS) for e in root.findall("atom:entry", NS)]


def _rss_titles(content: bytes) -> list[str]:
    return [el.findtext("title") for el in DET.fromstring(content).findall("channel/item")]


async def test_feed_limit_boundaries_with_more_papers_than_the_maximum(login, resolver):
    _, c = await login("a@example.com")
    ws = (await c.post(f"{API}/workspaces", json={"name": "Big Lab"})).json()["id"]
    await _bulk_papers(ws, 101, "Bulk")
    url = f"{API}/workspaces/{ws}/feed"

    # default limit is 50, newest first
    r = await c.get(url)
    assert r.status_code == 200 and r.headers["x-total-count"] == "50"
    titles = _atom_titles(r.content)
    assert titles[0] == "Bulk 100" and titles[-1] == "Bulk 051" and len(titles) == 50

    # limit=100 (the maximum) returns exactly 100 and leaves out only the oldest one, in both formats
    for fmt, parse in (("atom", _atom_titles), ("rss", _rss_titles)):
        r = await c.get(url, params={"format": fmt, "limit": 100})
        assert r.status_code == 200, r.text
        assert r.headers["x-total-count"] == "100"
        titles = parse(r.content)
        assert len(titles) == 100 and titles[0] == "Bulk 100" and titles[-1] == "Bulk 001"
        assert "Bulk 000" not in titles

    # limit=1 (the minimum) returns only the newest
    r = await c.get(url, params={"limit": 1, "format": "rss"})
    assert r.status_code == 200 and _rss_titles(r.content) == ["Bulk 100"]

    # out of range or malformed limits are rejected, never clamped
    for bad in (0, -1, 101, 1000, "abc", "1.5", ""):
        assert (await c.get(url, params={"limit": bad})).status_code == 422, bad
    # format is an exact, case-sensitive choice
    for bad in ("ATOM", "Rss", "rss2", "json", "atom ", ""):
        assert (await c.get(url, params={"format": bad})).status_code == 422, repr(bad)


async def test_feed_trash_does_not_count_toward_the_limit(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    ids = await _bulk_papers(ws, 101, "Item")
    url = f"{API}/workspaces/{ws}/feed"

    # trash the newest: limit=1 shows the next one, in RSS as well as Atom
    assert (await c.delete(f"{API}/papers/{ids[-1]}")).status_code == 204
    for fmt, parse in (("atom", _atom_titles), ("rss", _rss_titles)):
        r = await c.get(url, params={"format": fmt, "limit": 1})
        assert r.status_code == 200 and parse(r.content) == ["Item 099"]
        assert "Item 100" not in r.text

    # with one of 101 in the trash, limit=100 now reaches the oldest paper
    r = await c.get(url, params={"format": "rss", "limit": 100})
    titles = _rss_titles(r.content)
    assert r.headers["x-total-count"] == "100" and titles[0] == "Item 099" and titles[-1] == "Item 000"

    # permanently deleting it does not bring it back; restoring another trashed one does
    assert (await c.delete(f"{API}/papers/{ids[-1]}/permanent")).status_code == 204
    assert (await c.delete(f"{API}/papers/{ids[0]}")).status_code == 204
    r = await c.get(url, params={"limit": 100})
    assert "Item 000" not in _atom_titles(r.content) and "Item 100" not in r.text
    assert (await c.post(f"{API}/papers/{ids[0]}/restore")).status_code == 200
    assert _atom_titles((await c.get(url, params={"limit": 100})).content)[-1] == "Item 000"


async def test_feed_viewer_pat_membership_changes_and_workspace_isolation(login, pat_client, resolver):
    _, owner = await login("o@example.com")
    viewer_user, viewer = await login("v@example.com")
    ws_a = (await owner.post(f"{API}/workspaces", json={"name": "Lab A"})).json()["id"]
    ws_b = (await owner.post(f"{API}/workspaces", json={"name": "Lab B"})).json()["id"]
    await add(owner, "Paper in A", workspace_id=ws_a, tags=["shared-tag"])
    await add(owner, "Paper in B", workspace_id=ws_b, tags=["shared-tag"])
    await join_workspace(owner, viewer, ws_a, "v@example.com", role="viewer")

    # each workspace's feed only has its own papers and tags, even when the names collide
    for ws, mine, other in ((ws_a, "Paper in A", "Paper in B"), (ws_b, "Paper in B", "Paper in A")):
        r = await owner.get(f"{API}/workspaces/{ws}/feed", params={"format": "rss", "limit": 100})
        assert r.status_code == 200 and r.headers["x-total-count"] == "1"
        item = DET.fromstring(r.content).find("channel/item")
        assert item.findtext("title") == mine and other not in r.text
        assert [el.text for el in item.findall("category")] == ["shared-tag"]

    # a viewer's own PAT reads the shared feed with read:papers; write scopes do not change the role
    viewer_pat = await pat_client(viewer, scopes=("read:papers",))
    r = await viewer_pat.get(f"{API}/workspaces/{ws_a}/feed")
    assert r.status_code == 200 and "Paper in A" in r.text
    viewer_rw = await pat_client(viewer)
    assert (await viewer_rw.get(f"{API}/workspaces/{ws_a}/feed")).status_code == 200
    # ...but not a workspace the viewer is not a member of, nor the owner's personal one
    owner_personal = await personal_ws(owner)
    for ws in (ws_b, owner_personal):
        assert (await viewer.get(f"{API}/workspaces/{ws}/feed")).status_code == 404
        assert (await viewer_pat.get(f"{API}/workspaces/{ws}/feed")).status_code == 404
    # a malformed workspace id is a validation error, not a lookup
    assert (await viewer.get(f"{API}/workspaces/not-a-uuid/feed")).status_code == 422

    # once removed from the workspace, neither the session nor the existing PAT can read it
    r = await owner.delete(f"{API}/workspaces/{ws_a}/members/{viewer_user.id}")
    assert r.status_code == 204, r.text
    assert (await viewer.get(f"{API}/workspaces/{ws_a}/feed")).status_code == 404
    assert (await viewer_pat.get(f"{API}/workspaces/{ws_a}/feed")).status_code == 404


async def test_feed_strips_xml_invalid_characters_stored_in_the_db(login, resolver):
    from app.models import Tag, Workspace

    _, c = await login("a@example.com")
    ws = (await c.post(f"{API}/workspaces", json={"name": "Ctl Lab"})).json()["id"]
    p = await add(c, "placeholder", workspace_id=ws, tags=["placeholder-tag"])
    bad = "\x01\x08\x0b\x0c\x0e\x1f￾￿"
    # Postgres text cannot hold NUL; every other XML-1.0-illegal character goes straight into the rows.
    async with get_sessionmaker()() as db:
        await db.execute(update(Workspace).where(Workspace.id == uuid.UUID(ws)).values(name=f"Ctl{bad} Lab"))
        await db.execute(
            update(Paper)
            .where(Paper.id == uuid.UUID(p["id"]))
            .values(
                title=f"Title{bad}\tTab",
                abstract=f"Abs{bad}tract",
                venue=f"Ven{bad}ue",
                authors=[{"family": f"Fam{bad}ily", "given": f"Gi{bad}ven"}],
            )
        )
        await db.execute(update(Tag).where(Tag.workspace_id == uuid.UUID(ws)).values(name=f"tag{bad}x"))
        await db.commit()

    for fmt in ("atom", "rss"):
        r = await c.get(f"{API}/workspaces/{ws}/feed", params={"format": fmt})
        assert r.status_code == 200, r.text
        for ch in bad:
            assert ch not in r.text, repr(ch)
        root = DET.fromstring(r.content)  # well-formed despite the stored control characters
        if fmt == "atom":
            assert root.findtext("atom:title", namespaces=NS) == "BiblioFlow — Ctl Lab"
            entry = root.find("atom:entry", NS)
            assert entry.findtext("atom:title", namespaces=NS) == "Title\tTab"
            assert entry.findtext("atom:author/atom:name", namespaces=NS) == "Given Family"
            assert entry.find("atom:category", NS).attrib["term"] == "tagx"
            summary = entry.findtext("atom:summary", namespaces=NS) or ""
        else:
            channel = root.find("channel")
            assert channel.findtext("title") == "BiblioFlow — Ctl Lab"
            item = channel.find("item")
            assert item.findtext("title") == "Title\tTab"
            assert item.findtext("category") == "tagx"
            summary = item.findtext("description") or ""
        assert "Given Family" in summary and "Venue" in summary and "Abstract" in summary
