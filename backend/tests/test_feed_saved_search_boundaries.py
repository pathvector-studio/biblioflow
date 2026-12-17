"""More boundaries for the workspace feed and saved searches: what the responses must never carry (tokens,
cookies, webhook secrets, notes, member e-mails), NUL / malformed query and body values, rate limits shared across
credentials, tie ordering, revoked / expired PATs, and ids of another workspace in the body."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import defusedxml.ElementTree as DET
from sqlalchemy import update

from app.db.session import get_sessionmaker
from app.models import ApiKey, Paper, Webhook
from app.services.feed import ATOM_NS
from tests.helpers import join_workspace

API = "/api/v1"
NS = {"atom": ATOM_NS}
NUL = "\x00"


async def personal_ws(c) -> str:
    return next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


async def add(c, title, **kw) -> dict:
    r = await c.post(f"{API}/papers/metadata-only", json={"title": title, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def feed_url(ws: str) -> str:
    return f"{API}/workspaces/{ws}/feed"


def ss_url(ws: str, sid: str | None = None) -> str:
    base = f"{API}/workspaces/{ws}/saved-searches"
    return f"{base}/{sid}" if sid else base


async def new_token(c, scopes=("read:papers",)) -> tuple[str, str]:
    r = await c.post(f"{API}/tokens", json={"name": "feed", "scopes": list(scopes), "expires_in_days": 1})
    assert r.status_code == 201, r.text
    return r.json()["id"], r.json()["token"]


def bearer(make_client, token: str):
    c = make_client(origin=None)
    c.headers["Authorization"] = f"Bearer {token}"
    return c


# ---------------------------------------------------------------- feed: nothing sensitive in the body


async def test_feed_never_carries_tokens_cookies_secrets_notes_or_emails(login, make_client, resolver):
    owner_user, owner = await login("feed-leak-owner@example.com")
    _, viewer = await login("feed-leak-viewer@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Leak Lab"})).json()["id"]
    await join_workspace(owner, viewer, ws, "feed-leak-viewer@example.com", role="viewer")
    p = await add(owner, "Visible Title", workspace_id=ws, tags=["vis"])

    # private material attached to the workspace / paper that the feed must not include
    note_marker = "-".join(["private", "note", "marker"])
    r = await owner.post(f"{API}/papers/{p['id']}/notes/append", json={"text": note_marker})
    assert r.status_code == 200, r.text
    hook_marker = "-".join(["webhook", "signing", "marker"])
    bibtex_marker = "-".join(["bibtex", "only", "marker"])
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Paper)
            .where(Paper.id == uuid.UUID(p["id"]))
            .values(abstract="Visible abstract.", bibtex=f"@misc{{{bibtex_marker}, title={{T}}}}")
        )
        db.add(
            Webhook(
                workspace_id=uuid.UUID(ws),
                url="https://hooks.example.test/receive",
                events=["paper.created"],
                secret=hook_marker,
                created_by=owner_user.id,
            )
        )
        await db.commit()
    ss = await owner.post(ss_url(ws), json={"name": "ss-name-marker", "q": "ss-query-marker"})
    assert ss.status_code == 201, ss.text

    _, token = await new_token(viewer)
    via_pat = bearer(make_client, token)
    cookie = viewer.cookies.get("bf_session")
    assert cookie

    for client in (viewer, via_pat):
        for fmt in ("atom", "rss"):
            r = await client.get(feed_url(ws), params={"format": fmt})
            assert r.status_code == 200, r.text
            assert "Visible Title" in r.text and "Visible abstract." in r.text
            wire = r.text + "\n".join(f"{k}: {v}" for k, v in r.headers.items())
            for leaked in (
                token,
                token[:12],
                cookie,
                note_marker,
                hook_marker,
                bibtex_marker,
                "hooks.example.test",
                "ss-name-marker",
                "ss-query-marker",
                "feed-leak-owner@example.com",
                "feed-leak-viewer@example.com",
                "bf_pat_",
                "bf_session",
            ):
                assert leaked not in wire, (fmt, leaked[:16])
            assert "set-cookie" not in r.headers


async def test_feed_errors_do_not_reveal_the_workspace(login, resolver):
    _, owner = await login("feed-err-owner@example.com")
    _, other = await login("feed-err-other@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Hidden Workspace Name"})).json()["id"]
    await add(owner, "Hidden Paper Title", workspace_id=ws)

    missing = await other.get(feed_url(str(uuid.uuid4())))
    hidden = await other.get(feed_url(ws))
    assert missing.status_code == hidden.status_code == 404
    # same answer whether the workspace exists or not, and none of its content
    assert missing.json() == hidden.json()
    assert "Hidden" not in hidden.text and not hidden.headers["content-type"].startswith("application/atom")


# ---------------------------------------------------------------- feed: malformed query values


async def test_feed_nul_and_malformed_query_values_are_422_not_500(login, resolver):
    _, c = await login("feed-nul@example.com")
    ws = await personal_ws(c)
    await add(c, "Only Paper")
    for params in (
        {"format": f"atom{NUL}"},
        {"format": NUL},
        {"limit": f"1{NUL}"},
        {"limit": NUL},
        {"limit": "1e2"},
        {"limit": "5 5"},
        {"limit": "0x10"},
        {"limit": "9" * 30},
    ):
        r = await c.get(feed_url(ws), params=params)
        assert r.status_code == 422, (params, r.status_code, r.text)
    # a NUL or garbage workspace id is a validation error too
    for bad in (f"{ws}%00", "%00", f"{ws[:-1]}"):
        assert (await c.get(feed_url(bad))).status_code == 422, repr(bad)
    # unknown query parameters are ignored, not treated as filters or credentials
    r = await c.get(feed_url(ws), params={"tag": "nothing-matches", "workspace_id": str(uuid.uuid4()), "q": NUL})
    assert r.status_code == 200 and r.headers["x-total-count"] == "1"


# ---------------------------------------------------------------- feed: ordering ties and updated_at


async def test_feed_ties_on_created_at_break_by_id_and_updates_do_not_reorder(login, resolver):
    _, c = await login("feed-tie@example.com")
    ws = (await c.post(f"{API}/workspaces", json={"name": "Tie Lab"})).json()["id"]
    ids = [uuid.UUID((await add(c, f"Tie {i}", workspace_id=ws))["id"]) for i in range(3)]
    old = await add(c, "Old but edited", workspace_id=ws)
    same = datetime(2026, 6, 1, 9, 0, 0, tzinfo=UTC)
    async with get_sessionmaker()() as db:
        for pid in ids:
            await db.execute(update(Paper).where(Paper.id == pid).values(created_at=same, updated_at=same))
        await db.execute(
            update(Paper)
            .where(Paper.id == uuid.UUID(old["id"]))
            .values(created_at=same - timedelta(days=30), updated_at=same + timedelta(days=30))
        )
        await db.commit()

    expected = [f"Tie {ids.index(pid)}" for pid in sorted(ids, reverse=True)] + ["Old but edited"]
    r = await c.get(feed_url(ws))
    root = DET.fromstring(r.content)
    assert [e.findtext("atom:title", namespaces=NS) for e in root.findall("atom:entry", NS)] == expected
    rss = await c.get(feed_url(ws), params={"format": "rss"})
    assert [el.findtext("title") for el in DET.fromstring(rss.content).findall("channel/item")] == expected
    # limit=1 picks the same first entry each time (deterministic, not DB-order dependent)
    for _ in range(3):
        one = DET.fromstring((await c.get(feed_url(ws), params={"limit": 1})).content)
        assert [e.findtext("atom:title", namespaces=NS) for e in one.findall("atom:entry", NS)] == expected[:1]
    # a recent edit to an old paper moves the feed's <updated>, not its position
    assert root.findtext("atom:updated", namespaces=NS) == "2026-07-01T09:00:00Z"


# ---------------------------------------------------------------- feed: rate limit and credentials


async def test_feed_rate_limit_is_per_user_across_session_pat_and_404s(login, make_client, resolver, monkeypatch):
    from app.api.v1 import feed as feed_api

    monkeypatch.setattr(feed_api, "FEED_RATE_LIMIT", 3)
    _, c = await login("feed-rl@example.com")
    _, other = await login("feed-rl-other@example.com")
    ws = await personal_ws(c)
    other_ws = await personal_ws(other)
    _, token = await new_token(c)
    pat = bearer(make_client, token)

    # probing ids that do not exist / are not visible spends the same budget as reading the feed
    assert (await c.get(feed_url(ws))).status_code == 200
    assert (await pat.get(feed_url(str(uuid.uuid4())))).status_code == 404
    assert (await c.get(feed_url(other_ws))).status_code == 404
    assert (await c.get(feed_url(ws))).status_code == 429
    assert (await pat.get(feed_url(ws))).status_code == 429
    # another user has their own budget
    assert (await other.get(feed_url(other_ws))).status_code == 200


async def test_feed_revoked_and_expired_pats_are_401(login, make_client, resolver):
    _, c = await login("feed-pat@example.com")
    ws = await personal_ws(c)
    await add(c, "Pat Paper")

    revoked_id, revoked = await new_token(c)
    revoked_client = bearer(make_client, revoked)
    assert (await revoked_client.get(feed_url(ws))).status_code == 200
    assert (await c.delete(f"{API}/tokens/{revoked_id}")).status_code == 204
    r = await revoked_client.get(feed_url(ws))
    assert r.status_code == 401 and "Pat Paper" not in r.text

    expired_id, expired = await new_token(c)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(ApiKey)
            .where(ApiKey.id == uuid.UUID(expired_id))
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await db.commit()
    r = await bearer(make_client, expired).get(feed_url(ws))
    assert r.status_code == 401 and "Pat Paper" not in r.text

    # a malformed bearer value or a token sent as a cookie does not authenticate either
    assert (await bearer(make_client, "bf_pat_" + "x" * 8).get(feed_url(ws))).status_code == 401
    as_cookie = make_client(origin=None)
    as_cookie.cookies.set("bf_session", revoked)
    assert (await as_cookie.get(feed_url(ws))).status_code == 401


# ---------------------------------------------------------------- saved searches


async def test_saved_search_response_fields_and_unauthenticated_access(login, make_client, resolver):
    user, c = await login("ss-fields@example.com")
    ws = await personal_ws(c)
    created = await c.post(ss_url(ws), json={"name": "fields", "q": "bgp"})
    assert created.status_code == 201, created.text
    # only the documented fields: no creator id / e-mail, no updated_at
    expected = {"id", "workspace_id", "name", "q", "tag", "collection_id", "year", "status", "created_at"}
    assert set(created.json()) == expected
    listed = (await c.get(ss_url(ws))).json()
    assert [set(s) for s in listed] == [expected]
    for body in (created.text, (await c.get(ss_url(ws))).text):
        assert str(user.id) not in body and "ss-fields@example.com" not in body

    anon = make_client()
    sid = created.json()["id"]
    assert (await anon.get(ss_url(ws))).status_code == 401
    assert (await anon.post(ss_url(ws), json={"name": "x", "q": "x"})).status_code == 401
    assert (await anon.delete(ss_url(ws, sid))).status_code == 401
    # a PAT in the query string is not a credential here either
    _, token = await new_token(c, scopes=("read:papers", "write:papers"))
    assert (await anon.get(ss_url(ws), params={"token": token})).status_code == 401
    assert (await anon.get(ss_url(ws), params={"access_token": token})).status_code == 401
    # cookie writes from a foreign origin are refused before anything is stored
    foreign = make_client(origin="https://evil.example.com")
    foreign.cookies.set("bf_session", c.cookies.get("bf_session"))
    assert (await foreign.post(ss_url(ws), json={"name": "csrf", "q": "x"})).status_code == 403
    assert (await foreign.delete(ss_url(ws, sid))).status_code == 403
    assert [s["name"] for s in (await c.get(ss_url(ws))).json()] == ["fields"]


async def test_saved_search_body_ids_and_types_cannot_move_it(login, resolver):
    _, owner = await login("ss-ids@example.com")
    _, other = await login("ss-ids-other@example.com")
    ws = await personal_ws(owner)
    other_ws = await personal_ws(other)

    # workspace_id / id / created_by in the body are ignored: the row lands in the path's workspace
    forced_id = str(uuid.uuid4())
    r = await owner.post(
        ss_url(ws),
        json={"name": "pinned", "q": "x", "workspace_id": other_ws, "id": forced_id, "created_by": str(uuid.uuid4())},
    )
    assert r.status_code == 201, r.text
    assert r.json()["workspace_id"] == ws and r.json()["id"] != forced_id
    assert (await other.get(ss_url(other_ws))).json() == []

    # malformed or wrongly typed values are 422 (nothing stored), not coerced into strings
    for body in (
        {"name": 123, "q": "x"},
        {"name": ["a"], "q": "x"},
        {"name": None, "q": "x"},
        {"name": "t", "q": 5},
        {"name": "t", "tag": {"a": 1}},
        {"name": "t", "year": 2024.5},
        {"name": "t", "year": "twenty"},
        {"name": "t", "collection_id": "not-a-uuid"},
        {"name": "t", "collection_id": f"{uuid.uuid4()}{NUL}"},
        {"name": "t", "status": "READING"},
        {"name": "t", "status": f"reading{NUL}"},
    ):
        resp = await owner.post(ss_url(ws), json=body)
        assert resp.status_code == 422, (body, resp.status_code, resp.text)
    # a (percent-encoded) NUL in the path id is a validation error
    assert (await owner.delete(ss_url(ws, f"{r.json()['id']}%00"))).status_code == 422
    assert [s["name"] for s in (await owner.get(ss_url(ws))).json()] == ["pinned"]


async def test_saved_search_lengths_count_after_stripping(login, resolver):
    _, c = await login("ss-strip@example.com")
    ws = await personal_ws(c)
    r = await c.post(ss_url(ws), json={"name": "  " + "n" * 100 + "\t", "q": " " + "q" * 200 + " ", "tag": " t "})
    assert r.status_code == 201, r.text
    assert len(r.json()["name"]) == 100 and len(r.json()["q"]) == 200 and r.json()["tag"] == "t"
    # one over the limit after stripping is still too long
    assert (await c.post(ss_url(ws), json={"name": " a ", "q": " " + "q" * 201 + " "})).status_code == 422
    # whitespace-only tag next to a real condition becomes null rather than a blank filter
    r = await c.post(ss_url(ws), json={"name": "blank-tag", "tag": " \t\n ", "year": 2024})
    assert r.status_code == 201 and r.json()["tag"] is None


async def test_saved_search_viewer_pat_and_removed_member(login, make_client, resolver):
    _, owner = await login("ss-vpat-owner@example.com")
    viewer_user, viewer = await login("ss-vpat-viewer@example.com")
    lab = (await owner.post(f"{API}/workspaces", json={"name": "VLab"})).json()["id"]
    await join_workspace(owner, viewer, lab, "ss-vpat-viewer@example.com", role="viewer")
    s = (await owner.post(ss_url(lab), json={"name": "lab", "q": "x"})).json()

    # a viewer's write-scoped PAT does not lift the viewer role
    _, token = await new_token(viewer, scopes=("read:papers", "write:papers"))
    pat = bearer(make_client, token)
    assert [x["id"] for x in (await pat.get(ss_url(lab))).json()] == [s["id"]]
    assert (await pat.post(ss_url(lab), json={"name": "v", "q": "x"})).status_code == 404
    assert (await pat.delete(ss_url(lab, s["id"]))).status_code == 404

    # once removed, the existing PAT sees nothing either; the search stays for the workspace
    assert (await owner.delete(f"{API}/workspaces/{lab}/members/{viewer_user.id}")).status_code == 204
    assert (await pat.get(ss_url(lab))).status_code == 404
    assert [x["name"] for x in (await owner.get(ss_url(lab))).json()] == ["lab"]


async def test_saved_search_rerun_after_trash_and_restore(login, resolver):
    _, c = await login("ss-trash@example.com")
    ws = await personal_ws(c)
    p = await add(c, "Trash Target", tags=["tt"])
    s = (await c.post(ss_url(ws), json={"name": "tt", "tag": "tt"})).json()
    params = {"tag": s["tag"], "workspace_id": ws}

    assert [x["id"] for x in (await c.get(f"{API}/papers/light", params=params)).json()] == [p["id"]]
    assert (await c.delete(f"{API}/papers/{p['id']}")).status_code == 204
    assert (await c.get(f"{API}/papers/light", params=params)).json() == []
    assert (await c.post(f"{API}/papers/{p['id']}/restore")).status_code == 200
    assert [x["id"] for x in (await c.get(f"{API}/papers/light", params=params)).json()] == [p["id"]]
    # permanently deleting the only match leaves the saved search in place with an empty result
    assert (await c.delete(f"{API}/papers/{p['id']}")).status_code == 204
    assert (await c.delete(f"{API}/papers/{p['id']}/permanent")).status_code == 204
    assert (await c.get(f"{API}/papers/light", params=params)).json() == []
    assert [x["id"] for x in (await c.get(ss_url(ws))).json()] == [s["id"]]
