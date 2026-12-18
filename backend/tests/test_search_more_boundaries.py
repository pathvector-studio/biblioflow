"""More boundaries of GET /search and /search/status (round 2, after ``test_search_boundaries.py``): the rate limit
shared by session and PAT but kept apart per user and per endpoint, revoked / expired / ``use:ai``-only PATs,
deactivated users, a system admin who is not a member, pending invitations, a deleted workspace, NUL and malformed
values in every parameter, length counted before whitespace is collapsed, ordering and ``limit=1``, chunk-level
hits, the title not being searched, and hit fields following later edits."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, update

from app.db.session import get_sessionmaker
from app.models import ApiKey, User
from app.models.workspace import Workspace
from tests.helpers import join_workspace
from tests.test_search_api import API, make_paper

NUL = "\x00"
DEGRADED = "x-search-degraded"
PASSWORD = "correct-horse-battery"


async def ids(c, **params) -> list[str]:
    r = await c.get(f"{API}/search", params=params)
    assert r.status_code == 200, r.text
    return [h["paper_id"] for h in r.json()]


async def new_token(c, scopes=("read:papers",)) -> tuple[str, str]:
    r = await c.post(f"{API}/tokens", json={"name": "search", "scopes": list(scopes), "expires_in_days": 1})
    assert r.status_code == 201, r.text
    return r.json()["id"], r.json()["token"]


def bearer(make_client, token: str):
    c = make_client(origin=None)
    c.headers["Authorization"] = f"Bearer {token}"
    return c


# ---------------------------------------------------------------- rate limits
async def test_rate_limit_is_per_user_shared_by_cookie_and_pat_and_apart_per_endpoint(
    login, make_client, resolver, monkeypatch
):
    from app.api.v1 import search

    monkeypatch.setattr(search, "SEARCH_RATE_LIMIT", 3)
    _, a = await login("a@example.com")
    _, b = await login("b@example.com")
    _, token = await new_token(a)
    pat = bearer(make_client, token)

    # 422s are rejected before the handler runs and never spend the budget
    for _ in range(5):
        assert (await a.get(f"{API}/search", params={"q": "x"})).status_code == 422
        assert (await pat.get(f"{API}/search", params={"q": "zebra", "limit": 0})).status_code == 422
    # a probe for someone else's paper is a 404, and does spend it (no free enumeration)
    foreign = await make_paper(b, "Theirs", [(1, None, "zebra")])
    assert (await a.get(f"{API}/search", params={"q": "zebra", "paper_id": foreign})).status_code == 404
    assert (await pat.get(f"{API}/search", params={"q": "zebra"})).status_code == 200
    assert (await a.get(f"{API}/search", params={"q": "zebra"})).status_code == 200
    r = await pat.get(f"{API}/search", params={"q": "zebra"})
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    assert (await a.get(f"{API}/search", params={"q": "zebra"})).status_code == 429

    # another user and the status endpoint have their own budgets
    assert (await b.get(f"{API}/search", params={"q": "zebra"})).status_code == 200
    for _ in range(3):
        assert (await a.get(f"{API}/search/status")).status_code == 200
    r = await pat.get(f"{API}/search/status")
    assert r.status_code == 429 and "retry-after" in r.headers


# ---------------------------------------------------------------- credentials
async def test_revoked_expired_and_ai_only_tokens(login, make_client, resolver):
    _, a = await login("a@example.com")
    pid = await make_paper(a, "P", [(1, None, "zebra crossing")])

    revoked_id, revoked = await new_token(a)
    revoked_client = bearer(make_client, revoked)
    assert await ids(revoked_client, q="zebra") == [pid]
    assert (await a.delete(f"{API}/tokens/{revoked_id}")).status_code == 204

    expired_id, expired = await new_token(a)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(ApiKey)
            .where(ApiKey.id == uuid.UUID(expired_id))
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await db.commit()
    expired_client = bearer(make_client, expired)

    _, ai_only = await new_token(a, scopes=("use:ai",))
    _, read_ai = await new_token(a, scopes=("read:papers", "use:ai"))
    for path in ("/search", "/search/status"):
        params = {"q": "zebra"} if path == "/search" else {}
        for client in (revoked_client, expired_client):
            r = await client.get(f"{API}{path}", params=params)
            assert r.status_code == 401 and "zebra" not in r.text, path
        assert (await bearer(make_client, ai_only).get(f"{API}{path}", params=params)).status_code == 403
        assert (await bearer(make_client, read_ai).get(f"{API}{path}", params=params)).status_code == 200

    # a write-only Bearer is not rescued by a valid cookie on the same request
    _, write_only = await new_token(a, scopes=("write:papers",))
    both = make_client(origin=None)
    both.cookies.set("bf_session", a.cookies.get("bf_session"))
    both.headers["Authorization"] = f"Bearer {write_only}"
    assert (await both.get(f"{API}/search", params={"q": "zebra"})).status_code == 403


async def test_deactivated_user_and_logged_out_cookie_are_401(login, make_client, resolver):
    user, a = await login("a@example.com")
    await make_paper(a, "P", [(1, None, "zebra crossing")])
    _, token = await new_token(a)
    pat = bearer(make_client, token)

    cookie = a.cookies.get("bf_session")
    assert (await a.post(f"{API}/auth/logout")).status_code == 204
    stale = make_client(origin=None)
    stale.cookies.set("bf_session", cookie)
    assert (await stale.get(f"{API}/search", params={"q": "zebra"})).status_code == 401
    assert (await pat.get(f"{API}/search", params={"q": "zebra"})).status_code == 200

    async with get_sessionmaker()() as db:
        await db.execute(update(User).where(User.id == user.id).values(is_active=False))
        await db.commit()
    for path in ("/search", "/search/status"):
        r = await pat.get(f"{API}{path}", params={"q": "zebra"})
        assert r.status_code == 401 and "zebra crossing" not in r.text


async def test_unsafe_methods_and_foreign_origin_get(login, make_client, resolver):
    _, a = await login("a@example.com")
    pid = await make_paper(a, "P", [(1, None, "zebra crossing")])
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert (await a.request(method, f"{API}/search", params={"q": "zebra"})).status_code == 405, method
        assert (await a.request(method, f"{API}/search/status")).status_code == 405, method
    # GET is safe: a cookie with a foreign or no Origin still reads (CSRF only guards unsafe methods)
    for origin in (None, "https://foreign.example.com"):
        c = make_client(origin=origin)
        c.cookies.set("bf_session", a.cookies.get("bf_session"))
        assert await ids(c, q="zebra") == [pid]


# ---------------------------------------------------------------- membership
async def test_system_admin_who_is_not_a_member_sees_nothing(create_user, make_client, login, resolver):
    _, a = await login("a@example.com")
    lab = (await a.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    private = await make_paper(a, "Private", [(1, None, "quokka private")])
    shared = await make_paper(a, "Shared", [(1, None, "quokka shared")], workspace_id=lab)

    await create_user("admin@example.com", admin=True)
    admin = make_client()
    r = await admin.post(f"{API}/auth/login", json={"email": "admin@example.com", "password": PASSWORD})
    assert r.status_code == 200, r.text
    for mode in ("hybrid", "keyword", "semantic"):
        assert await ids(admin, q="quokka", mode=mode) == []
    missing = await admin.get(f"{API}/search", params={"q": "quokka", "paper_id": str(uuid.uuid4())})
    for key, value in (("paper_id", private), ("paper_id", shared), ("workspace_id", lab)):
        r = await admin.get(f"{API}/search", params={"q": "quokka", key: value})
        assert r.status_code == 404, (key, value)
        if key == "paper_id":
            assert r.json() == missing.json()  # indistinguishable from an unknown id
    body = (await admin.get(f"{API}/search/status")).json()
    assert (body["chunks_total"], body["chunks_embedded"]) == (0, 0)


async def test_pending_invitation_grants_nothing_until_accepted(login, resolver):
    _, a = await login("a@example.com")
    _, inv = await login("inv@example.com")
    lab = (await a.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    shared = await make_paper(a, "Shared", [(1, None, "quokka shared"), (2, None, "quokka again")], workspace_id=lab)
    r = await a.post(f"{API}/workspaces/{lab}/members", json={"email": "inv@example.com", "role": "editor"})
    assert r.status_code == 202, r.text

    assert await ids(inv, q="quokka") == []
    assert (await inv.get(f"{API}/search", params={"q": "quokka", "workspace_id": lab})).status_code == 404
    assert (await inv.get(f"{API}/search", params={"q": "quokka", "paper_id": shared})).status_code == 404
    assert (await inv.get(f"{API}/search/status")).json()["chunks_total"] == 0

    inv_id = (await inv.get(f"{API}/invitations")).json()[0]["id"]
    assert (await inv.post(f"{API}/invitations/{inv_id}/accept")).status_code == 200
    assert await ids(inv, q="quokka", workspace_id=lab) == [shared, shared]
    assert (await inv.get(f"{API}/search/status")).json()["chunks_total"] == 2


async def test_deleted_workspace_disappears_for_every_member(login, make_client, resolver):
    _, a = await login("a@example.com")
    _, v = await login("v@example.com")
    lab = (await a.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    kept = await make_paper(a, "Kept", [(1, None, "quokka kept")])
    gone = await make_paper(a, "Gone", [(1, None, "quokka gone")], workspace_id=lab)
    await join_workspace(a, v, lab, "v@example.com", "viewer")
    _, token = await new_token(v)
    v_pat = bearer(make_client, token)
    assert await ids(v_pat, q="quokka") == [gone]

    async with get_sessionmaker()() as db:
        await db.execute(delete(Workspace).where(Workspace.id == uuid.UUID(lab)))
        await db.commit()
    assert await ids(a, q="quokka") == [kept]
    for c in (v, v_pat):
        assert await ids(c, q="quokka") == []
        for key, value in (("workspace_id", lab), ("paper_id", gone)):
            assert (await c.get(f"{API}/search", params={"q": "quokka", key: value})).status_code == 404
        assert (await c.get(f"{API}/search/status")).json()["chunks_total"] == 0


# ---------------------------------------------------------------- malformed input
async def test_nul_and_malformed_values_in_every_parameter_are_422(login, resolver):
    _, a = await login("a@example.com")
    pid = await make_paper(a, "P", [(1, None, "zebra crossing")])
    bad = [
        {"paper_id": NUL},
        {"paper_id": pid + NUL},
        {"workspace_id": NUL + str(uuid.uuid4())},
        {"mode": "hybrid" + NUL},
        {"mode": ""},
        {"limit": "5" + NUL},
        {"limit": ""},
        {"paper_id": ""},
    ]
    for extra in bad:
        r = await a.get(f"{API}/search", params={"q": "zebra", **extra})
        assert r.status_code == 422, (extra, r.text)
    # upper-case UUIDs are the same ids
    ws = (await a.get(f"{API}/search", params={"q": "zebra"})).json()[0]["workspace_id"]
    assert await ids(a, q="zebra", paper_id=pid.upper(), workspace_id=ws.upper()) == [pid]


async def test_length_is_counted_before_whitespace_and_nul_are_collapsed(login, resolver):
    _, a = await login("a@example.com")
    pid = await make_paper(a, "P", [(1, None, "zebra crossing")])
    # 201 characters that would collapse to nothing are still over the limit
    assert (await a.get(f"{API}/search", params={"q": " " * 201})).status_code == 422
    assert (await a.get(f"{API}/search", params={"q": "zebra" + NUL * 196})).status_code == 422
    # exactly 200 is allowed and is searched after normalisation
    assert await ids(a, q="zebra" + NUL * 195) == [pid]
    assert await ids(a, q=" " * 95 + "zebra" + "\t" * 100) == [pid]
    # Unicode whitespace (ideographic space, NBSP) collapses too: too short, so empty and never degraded
    for q in ("　　", " z "):
        r = await a.get(f"{API}/search", params={"q": q, "mode": "semantic"})
        assert r.status_code == 200 and r.json() == [] and DEGRADED not in r.headers, repr(q)


async def test_undecodable_percent_escapes_never_fail(login, resolver):
    _, a = await login("a@example.com")
    await make_paper(a, "P", [(1, None, "zebra crossing")])
    # invalid UTF-8 and a lone surrogate, sent raw in the query string: decoded with U+FFFD, never a 500
    for raw in ("%FF%FE%FD", "%ED%A0%80%ED%A0%80", "%E3%81%E3%81"):
        r = await a.get(f"{API}/search?q={raw}")
        assert r.status_code == 200 and r.json() == [], (raw, r.status_code, r.text)
    # a stray byte after a real word does not hide the word from the full-text search
    r = await a.get(f"{API}/search?q=zebra%C0&mode=keyword")
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- ordering and shape
async def test_phrase_outranks_scattered_words_and_limit_one_keeps_the_top(login, resolver):
    _, a = await login("a@example.com")
    scattered = await make_paper(a, "Scattered", [(1, None, "crossing over the zebra stripes")])
    phrase = await make_paper(a, "Phrase", [(1, None, "a zebra crossing in town")])
    hits = (await a.get(f"{API}/search", params={"q": "zebra crossing", "mode": "keyword"})).json()
    assert [h["paper_id"] for h in hits] == [phrase, scattered]
    assert hits[0]["matched"] == ["keyword", "substring"] and hits[1]["matched"] == ["keyword"]
    assert hits[0]["score"] > hits[1]["score"]
    for mode in ("hybrid", "keyword"):
        assert await ids(a, q="zebra crossing", mode=mode, limit=1) == [phrase]


async def test_hits_are_chunks_case_insensitive_and_titles_are_not_searched(login, resolver):
    _, a = await login("a@example.com")
    pid = await make_paper(a, "Quokka habits", [
        (1, "1 Intro", "Zebra crossings are striped."),
        (3, "2 Method", "We counted every ZEBRA."),
        (5, None, "Nothing relevant here."),
    ])
    hits = (await a.get(f"{API}/search", params={"q": "zebra"})).json()
    assert [h["paper_id"] for h in hits] == [pid, pid]
    assert sorted(h["page_number"] for h in hits) == [1, 3] and len({h["chunk_id"] for h in hits}) == 2
    assert {h["section"] for h in hits} == {"1 Intro", "2 Method"}
    assert any("ZEBRA" in h["snippet"] for h in hits) and any("Zebra" in h["snippet"] for h in hits)
    # the title (and other metadata) is not part of the full-text index
    assert await ids(a, q="quokka habits") == []


async def test_hit_fields_follow_later_edits(login, resolver):
    _, a = await login("a@example.com")
    pid = await make_paper(a, "Old title", [(1, None, "zebra crossing")])
    hit = (await a.get(f"{API}/search", params={"q": "zebra"})).json()[0]
    assert hit["title"] == "Old title"
    r = await a.patch(f"{API}/papers/{pid}", json={"title": "New title", "year": 2001})
    assert r.status_code == 200, r.text
    hit = (await a.get(f"{API}/search", params={"q": "zebra"})).json()[0]
    assert (hit["title"], hit["year"], hit["citekey"]) == ("New title", 2001, r.json()["citekey"])


async def test_papers_without_chunks_and_concurrent_searches(login, resolver):
    _, a = await login("a@example.com")
    await make_paper(a, "Wishlist only", [])
    assert await ids(a, q="wishlist") == []
    body = (await a.get(f"{API}/search/status")).json()
    assert (body["chunks_total"], body["chunks_embedded"]) == (0, 0)

    pid = await make_paper(a, "P", [(1, None, "zebra crossing")])
    results = await asyncio.gather(*(a.get(f"{API}/search", params={"q": "zebra crossing"}) for _ in range(8)))
    assert all(r.status_code == 200 for r in results)
    assert all([h["paper_id"] for h in r.json()] == [pid] for r in results)
    assert len({r.json()[0]["chunk_id"] for r in results}) == 1
