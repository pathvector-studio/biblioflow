"""Additional boundary tests for the workspace Atom 1.0 / RSS 2.0 feed service and API.

Covers non-overlapping edges beyond test_feed_service.py, test_feed_api.py, and
test_feed_saved_search_boundaries.py:
- Service: object authors, given-only/blank authors, control-only author bug (xfail),
  control-only tags, summary part combinations, cross-item/timezone updated max,
  base_url normalization, self_url escaping, and XML declaration/supplementary Unicode.
- API: system-admin non-member and pending-invitation 404s, editor->viewer demotion,
  PAT scope matrix and Bearer-over-cookie precedence, logged-out session and deactivated
  user 401s, alternative query-param token rejection, 405 on unsafe methods, cross-origin
  safe GET, case-insensitive tag ordering and tag detachment, exact 50/51 default limit
  and ignored pagination params, uppercase UUID normalization, all item types and minimal
  metadata, 422 not consuming rate-limit budget plus Retry-After on 429, workspace
  deletion 404, empty-after-trash timestamp fallback, and concurrent read/mutation safety.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace

import defusedxml.ElementTree as DET
import pytest
from sqlalchemy import delete, update

from app.db.session import get_sessionmaker
from app.models import IdentifierType, Paper, User, Workspace
from app.services.feed import ATOM_NS, FeedItem, format_authors, render_feed, sanitize_xml_text
from tests.helpers import join_workspace

API = "/api/v1"
NS = {"atom": ATOM_NS}


def _feed_url(ws: str) -> str:
    return f"{API}/workspaces/{ws}/feed"


async def _personal_ws(c) -> str:
    return next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


async def _add(c, title: str, **kw) -> dict:
    r = await c.post(f"{API}/papers/metadata-only", json={"title": title, **kw})
    assert r.status_code == 201, r.text
    return r.json()


async def _new_token(c, scopes=("read:papers",)) -> tuple[str, str]:
    r = await c.post(f"{API}/tokens", json={"name": "feed-boundary", "scopes": list(scopes), "expires_in_days": 1})
    assert r.status_code == 201, r.text
    return r.json()["id"], r.json()["token"]


def _bearer(make_client, token: str):
    c = make_client(origin=None)
    c.headers["Authorization"] = f"Bearer {token}"
    return c


def _sample_item(**overrides) -> FeedItem:
    base = dict(
        id=uuid.UUID("33333333-3333-4333-8333-333333333333"),
        title="Sample Paper",
        authors=("Ada Lovelace",),
        year=2025,
        venue="SOSP",
        identifier="2501.00001",
        abstract="Sample abstract.",
        tags=("systems",),
        created_at=datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC),
        updated_at=datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC),
    )
    base.update(overrides)
    return FeedItem(**base)


# ---------------------------------------------------------------- service boundaries (no DB)


def test_format_authors_none_empty_objects_and_given_only():
    assert format_authors(None) == ()
    assert format_authors([]) == ()
    assert format_authors(
        [
            SimpleNamespace(family="Knuth", given="Donald"),
            SimpleNamespace(family="Plato", given=None),
            SimpleNamespace(family=None, given="Aristotle"),
            SimpleNamespace(family="   ", given="  "),
            {"given": "Euclid"},
            {"family": None, "given": None},
            {"family": "  ", "given": "\t"},
        ]
    ) == ("Donald Knuth", "Plato", "Aristotle", "Euclid")


@pytest.mark.xfail(
    strict=True,
    reason="bug in app/services/feed.py: format_authors strips before sanitize_xml_text and never drops names "
    "that become empty after control-character stripping, so control-only authors produce '' and Atom emits "
    "an empty <author><name /> element (unlike tags and _summary_text).",
)
def test_format_authors_drops_control_only_names_and_trims_after_sanitization():
    # Control-only author should be dropped completely, and a control-only given name must not leave a leading space.
    assert format_authors([{"family": "\x01\x1f", "given": ""}, {"family": "Doe", "given": "\x01"}]) == ("Doe",)

    ws_id = uuid.uuid4()
    item = _sample_item(authors=format_authors([{"family": "\x01\x1f"}]))
    raw = render_feed(
        "atom",
        workspace_id=ws_id,
        workspace_name="Lab",
        workspace_updated_at=datetime(2026, 6, 1, 0, 0, 0, tzinfo=UTC),
        items=[item],
        base_url="https://papers.example.com",
        self_url=f"https://papers.example.com/api/v1/workspaces/{ws_id}/feed",
    )
    root = DET.fromstring(raw)
    assert root.findall("atom:entry/atom:author", NS) == []


def test_render_feed_drops_control_only_tags_and_handles_summary_combinations():
    ws_id = uuid.uuid4()
    ts = datetime(2026, 6, 1, 0, 0, 0, tzinfo=UTC)

    only_abstract = _sample_item(
        id=uuid.UUID("44444444-4444-4444-8444-444444444441"),
        authors=(),
        year=None,
        venue=None,
        identifier="",
        abstract="  Only abstract text.  ",
        tags=("\x00\x1f", "\x08\ufffe", "kept"),
    )
    only_zero_year = _sample_item(
        id=uuid.UUID("44444444-4444-4444-8444-444444444442"),
        authors=("\x01\x02", "   "),
        year=0,
        venue="  \x0b  ",
        identifier=" \x1f ",
        abstract=" \x00\x0c ",
        tags=("\x00",),
    )
    blank_all = _sample_item(
        id=uuid.UUID("44444444-4444-4444-8444-444444444443"),
        authors=("  ",),
        year=None,
        venue=" \x1f ",
        identifier="",
        abstract=" \x01 ",
        tags=(),
    )

    for fmt in ("atom", "rss"):
        raw = render_feed(
            fmt,
            workspace_id=ws_id,
            workspace_name="Summary Lab",
            workspace_updated_at=ts,
            items=[only_abstract, only_zero_year, blank_all],
            base_url="https://papers.example.com",
            self_url=f"https://papers.example.com/api/v1/workspaces/{ws_id}/feed?format={fmt}",
        )
        root = DET.fromstring(raw)
        if fmt == "atom":
            entries = root.findall("atom:entry", NS)
            assert [e.attrib["term"] for e in entries[0].findall("atom:category", NS)] == ["kept"]
            assert entries[0].findtext("atom:summary", namespaces=NS) == "Only abstract text."
            assert entries[1].findall("atom:category", NS) == []
            assert entries[1].findtext("atom:summary", namespaces=NS) == "0"
            assert entries[2].find("atom:summary", NS) is None
        else:
            items = root.findall("channel/item")
            assert [c.text for c in items[0].findall("category")] == ["kept"]
            assert items[0].findtext("description") == "Only abstract text."
            assert items[1].findall("category") == []
            assert items[1].findtext("description") == "0"
            assert items[2].find("description") is None


def test_render_feed_updated_picks_true_utc_max_across_items_and_timezones():
    ws_id = uuid.uuid4()
    est = timezone(timedelta(hours=-5))
    jst = timezone(timedelta(hours=9))

    # items[0] is older; items[1] has created_at > updated_at in EST (which is 2026-06-10 17:00 UTC, the true max).
    older = _sample_item(
        id=uuid.UUID("55555555-5555-4555-8555-555555555551"),
        created_at=datetime(2026, 6, 10, 12, 0, 0, tzinfo=UTC),
        updated_at=datetime(2026, 6, 10, 13, 0, 0, tzinfo=UTC),
    )
    newer_by_created = _sample_item(
        id=uuid.UUID("55555555-5555-4555-8555-555555555552"),
        created_at=datetime(2026, 6, 10, 12, 0, 0, tzinfo=est),  # 17:00 UTC
        updated_at=datetime(2026, 6, 10, 10, 0, 0, tzinfo=est),  # 15:00 UTC
    )

    atom = DET.fromstring(
        render_feed(
            "atom",
            workspace_id=ws_id,
            workspace_name="TZ Lab",
            workspace_updated_at=datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC),
            items=[older, newer_by_created],
            base_url="https://papers.example.com",
            self_url=f"https://papers.example.com/api/v1/workspaces/{ws_id}/feed",
        )
    )
    assert atom.findtext("atom:updated", namespaces=NS) == "2026-06-10T17:00:00Z"

    rss = DET.fromstring(
        render_feed(
            "rss",
            workspace_id=ws_id,
            workspace_name="TZ Lab",
            workspace_updated_at=datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC),
            items=[older, newer_by_created],
            base_url="https://papers.example.com",
            self_url=f"https://papers.example.com/api/v1/workspaces/{ws_id}/feed?format=rss",
        )
    )
    assert rss.findtext("channel/lastBuildDate") == "Wed, 10 Jun 2026 17:00:00 GMT"

    # Empty feed with non-UTC workspace_updated_at converts cleanly to UTC/GMT.
    empty_atom = DET.fromstring(
        render_feed(
            "atom",
            workspace_id=ws_id,
            workspace_name="TZ Empty",
            workspace_updated_at=datetime(2026, 6, 10, 9, 0, 0, tzinfo=jst),  # 00:00 UTC
            items=[],
            base_url="https://papers.example.com",
            self_url=f"https://papers.example.com/api/v1/workspaces/{ws_id}/feed",
        )
    )
    assert empty_atom.findtext("atom:updated", namespaces=NS) == "2026-06-10T00:00:00Z"


def test_render_feed_url_normalization_self_link_escaping_and_unicode():
    ws_id = uuid.UUID("66666666-6666-4666-8666-666666666666")
    item = _sample_item(title="論文 📚 \t\n\r αβγ")
    self_url = f"https://papers.example.com/api/v1/workspaces/{ws_id}/feed?format=atom&limit=10"

    assert sanitize_xml_text("ok\t\n\r📚\x00\x08\x0b\x0c\x0e\x1f\ufffe\uffff") == "ok\t\n\r📚"

    for fmt in ("atom", "rss"):
        raw = render_feed(
            fmt,
            workspace_id=ws_id,
            workspace_name="Unicode Lab 📚",
            workspace_updated_at=datetime(2026, 6, 1, 0, 0, 0, tzinfo=UTC),
            items=[item],
            base_url="https://papers.example.com///",
            self_url=self_url,
        )
        assert raw.startswith(b"<?xml version='1.0' encoding='utf-8'?>")
        assert b"&amp;limit=10" in raw
        root = DET.fromstring(raw)
        if fmt == "atom":
            links = {el.attrib["rel"]: el.attrib["href"] for el in root.findall("atom:link", NS)}
            assert links["alternate"] == "https://papers.example.com/"
            assert links["self"] == self_url
            entry = root.find("atom:entry", NS)
            assert entry is not None
            assert entry.find("atom:link", NS).attrib["href"] == f"https://papers.example.com/papers/{item.id}"
            assert "📚" in (entry.findtext("atom:title", namespaces=NS) or "")
        else:
            channel = root.find("channel")
            assert channel is not None
            assert channel.findtext("link") == "https://papers.example.com/"
            assert channel.find("atom:link", NS).attrib["href"] == self_url
            assert channel.findtext("item/link") == f"https://papers.example.com/papers/{item.id}"


# ---------------------------------------------------------------- API boundaries


async def test_feed_system_admin_non_member_and_pending_invitation_are_404(create_user, make_client, login, resolver):
    _, owner = await login("feed-adm-owner@example.com")
    ws_personal = await _personal_ws(owner)
    ws_shared = (await owner.post(f"{API}/workspaces", json={"name": "Admin Hidden Lab"})).json()["id"]
    await _add(owner, "Personal Paper", workspace_id=ws_personal)
    await _add(owner, "Shared Paper", workspace_id=ws_shared)

    # System admin who is NOT a member still gets 404 (membership is never bypassed).
    await create_user("feed-sysadmin@example.com", admin=True)
    admin_client = make_client()
    r = await admin_client.post(
        f"{API}/auth/login",
        json={"email": "feed-sysadmin@example.com", "password": "correct-horse-battery"},
    )
    assert r.status_code == 200, r.text
    missing = await admin_client.get(_feed_url(str(uuid.uuid4())))
    for ws in (ws_personal, ws_shared):
        resp = await admin_client.get(_feed_url(ws))
        assert resp.status_code == 404
        assert resp.json() == missing.json()

    # Pending (unaccepted) invitation does not grant access until accepted.
    _, invitee = await login("feed-invitee@example.com")
    inv_resp = await owner.post(
        f"{API}/workspaces/{ws_shared}/members",
        json={"email": "feed-invitee@example.com", "role": "viewer"},
    )
    assert inv_resp.status_code == 202, inv_resp.text
    assert (await invitee.get(_feed_url(ws_shared))).status_code == 404

    inv_id = (await invitee.get(f"{API}/invitations")).json()[0]["id"]
    assert (await invitee.post(f"{API}/invitations/{inv_id}/accept")).status_code == 200
    ok = await invitee.get(_feed_url(ws_shared))
    assert ok.status_code == 200 and "Shared Paper" in ok.text


async def test_feed_role_demotion_editor_to_viewer_keeps_read_access(login, make_client, resolver):
    _, owner = await login("feed-demote-owner@example.com")
    member_user, member = await login("feed-demote-member@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Demote Lab"})).json()["id"]
    await _add(owner, "Demote Paper", workspace_id=ws)
    await join_workspace(owner, member, ws, "feed-demote-member@example.com", role="editor")

    _, tok = await _new_token(member, scopes=("read:papers",))
    member_pat = _bearer(make_client, tok)
    assert (await member.get(_feed_url(ws))).status_code == 200
    assert (await member_pat.get(_feed_url(ws))).status_code == 200

    # Demote editor -> viewer: feed remains readable by both session and PAT.
    r = await owner.patch(f"{API}/workspaces/{ws}/members/{member_user.id}", json={"role": "viewer"})
    assert r.status_code == 200, r.text
    assert (await member.get(_feed_url(ws))).status_code == 200
    assert (await member_pat.get(_feed_url(ws))).status_code == 200


async def test_feed_pat_scope_matrix_and_bearer_precedence_over_cookie(login, make_client, resolver):
    _, owner = await login("feed-scope@example.com")
    ws = await _personal_ws(owner)
    await _add(owner, "Scoped Paper", workspace_id=ws)

    # use:ai-only PAT lacks read:papers -> 403; read:papers + use:ai -> 200.
    _, ai_only = await _new_token(owner, scopes=("use:ai",))
    assert (await _bearer(make_client, ai_only).get(_feed_url(ws))).status_code == 403
    _, read_ai = await _new_token(owner, scopes=("read:papers", "use:ai"))
    assert (await _bearer(make_client, read_ai).get(_feed_url(ws))).status_code == 200

    # Bearer takes precedence over a valid session cookie (never silently falls back to cookie).
    cookie = owner.cookies.get("bf_session")
    assert cookie

    _, write_only = await _new_token(owner, scopes=("write:papers",))
    both_bad_scope = make_client(origin=None)
    both_bad_scope.cookies.set("bf_session", cookie)
    both_bad_scope.headers["Authorization"] = f"Bearer {write_only}"
    assert (await both_bad_scope.get(_feed_url(ws))).status_code == 403

    bad_pat = "bf_" + "pat_" + "0" * 24
    both_bad_token = make_client(origin=None)
    both_bad_token.cookies.set("bf_session", cookie)
    both_bad_token.headers["Authorization"] = f"Bearer {bad_pat}"
    assert (await both_bad_token.get(_feed_url(ws))).status_code == 401

    # Non-Bearer Authorization scheme is rejected even with a valid session cookie.
    basic_auth = make_client(origin=None)
    basic_auth.cookies.set("bf_session", cookie)
    basic_auth.headers["Authorization"] = "Basic dXNlcjpwYXNz"
    assert (await basic_auth.get(_feed_url(ws))).status_code == 401


async def test_feed_logged_out_session_and_deactivated_user_are_401(login, make_client, resolver):
    user, c = await login("feed-logout@example.com")
    ws = await _personal_ws(c)
    await _add(c, "Secret Feed Paper", workspace_id=ws)

    cookie = c.cookies.get("bf_session")
    assert cookie
    assert (await c.post(f"{API}/auth/logout")).status_code == 204

    stale_cookie = make_client(origin=None)
    stale_cookie.cookies.set("bf_session", cookie)
    r = await stale_cookie.get(_feed_url(ws))
    assert r.status_code == 401 and "Secret Feed Paper" not in r.text

    # Re-login, issue a PAT, then deactivate the user: both session and PAT become 401.
    r_login = await c.post(
        f"{API}/auth/login",
        json={"email": "feed-logout@example.com", "password": "correct-horse-battery"},
    )
    assert r_login.status_code == 200
    _, pat_token = await _new_token(c, scopes=("read:papers",))
    pat = _bearer(make_client, pat_token)
    assert (await pat.get(_feed_url(ws))).status_code == 200

    async with get_sessionmaker()() as db:
        await db.execute(update(User).where(User.id == user.id).values(is_active=False))
        await db.commit()

    for client in (c, pat):
        resp = await client.get(_feed_url(ws))
        assert resp.status_code == 401 and "Secret Feed Paper" not in resp.text


async def test_feed_query_param_tokens_never_authenticate_and_methods_and_origin(login, make_client, resolver):
    _, owner = await login("feed-methods@example.com")
    ws = await _personal_ws(owner)
    await _add(owner, "Method Paper", workspace_id=ws)
    _, tok = await _new_token(owner, scopes=("read:papers",))

    # Alternative query parameter names must never authenticate a feed request.
    anon = make_client(origin=None)
    for key in ("access_token", "api_key", "pat", "auth", "key"):
        r = await anon.get(_feed_url(ws), params={key: tok})
        assert r.status_code == 401, key

    # Only GET is supported on /feed.
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        r = await owner.request(method, _feed_url(ws))
        assert r.status_code == 405, (method, r.status_code)

    # GET is a safe method: cookie auth works with foreign or omitted Origin (CSRF-exempt).
    cookie = owner.cookies.get("bf_session")
    assert cookie
    for origin in (None, "https://foreign.example.com"):
        cli = make_client(origin=origin)
        cli.cookies.set("bf_session", cookie)
        r = await cli.get(_feed_url(ws))
        assert r.status_code == 200 and "Method Paper" in r.text


async def test_feed_tags_case_insensitive_order_per_paper_isolation_and_removal(login, resolver):
    _, c = await login("feed-tags@example.com")
    ws = await _personal_ws(c)
    p_a = await _add(c, "Paper A", workspace_id=ws, tags=["zebra", "Alpha", "beta"])
    p_b = await _add(c, "Paper B", workspace_id=ws, tags=["only-b"])
    p_c = await _add(c, "Paper C", workspace_id=ws)

    # Distinct timestamps: C newest, B middle, A oldest.
    t0 = datetime(2026, 6, 1, 10, 0, 0, tzinfo=UTC)
    async with get_sessionmaker()() as db:
        for idx, pid in enumerate((p_a["id"], p_b["id"], p_c["id"])):
            ts = t0 + timedelta(minutes=idx)
            await db.execute(update(Paper).where(Paper.id == uuid.UUID(pid)).values(created_at=ts, updated_at=ts))
        await db.commit()

    # Atom: tags sorted by lower(name), isolated per paper.
    atom = DET.fromstring((await c.get(_feed_url(ws))).content)
    atom_entries = atom.findall("atom:entry", NS)
    assert [e.attrib["term"] for e in atom_entries[0].findall("atom:category", NS)] == []
    assert [e.attrib["term"] for e in atom_entries[1].findall("atom:category", NS)] == ["only-b"]
    assert [e.attrib["term"] for e in atom_entries[2].findall("atom:category", NS)] == ["Alpha", "beta", "zebra"]

    # RSS: same ordering and isolation.
    rss = DET.fromstring((await c.get(_feed_url(ws), params={"format": "rss"})).content)
    rss_items = rss.findall("channel/item")
    assert [el.text for el in rss_items[0].findall("category")] == []
    assert [el.text for el in rss_items[1].findall("category")] == ["only-b"]
    assert [el.text for el in rss_items[2].findall("category")] == ["Alpha", "beta", "zebra"]

    # Detaching a tag updates the feed immediately.
    patch = await c.patch(f"{API}/papers/{p_a['id']}", json={"tags": ["zebra"]})
    assert patch.status_code == 200, patch.text
    atom_after = DET.fromstring((await c.get(_feed_url(ws))).content)
    assert [e.attrib["term"] for e in atom_after.findall("atom:entry", NS)[2].findall("atom:category", NS)] == ["zebra"]


async def test_feed_paging_boundaries_exact_50_51_ignored_offset_and_uppercase_uuid(login, resolver):
    _, c = await login("feed-page@example.com")
    ws = (await c.post(f"{API}/workspaces", json={"name": "Page Lab"})).json()["id"]

    t0 = datetime(2026, 2, 1, 0, 0, 0, tzinfo=UTC)
    async with get_sessionmaker()() as db:
        for i in range(50):
            ts = t0 + timedelta(minutes=i)
            db.add(
                Paper(
                    workspace_id=uuid.UUID(ws),
                    identifier=f"BF-PG{i:04d}",
                    identifier_type=IdentifierType.internal,
                    title=f"Page {i:03d}",
                    created_at=ts,
                    updated_at=ts,
                )
            )
        await db.commit()

    # Exactly 50 papers: default limit returns all 50.
    r50 = await c.get(_feed_url(ws))
    assert r50.status_code == 200 and r50.headers["x-total-count"] == "50"
    titles50 = [e.findtext("atom:title", namespaces=NS) for e in DET.fromstring(r50.content).findall("atom:entry", NS)]
    assert titles50[0] == "Page 049" and titles50[-1] == "Page 000"

    # Add 51st (newest) paper: default limit still caps at 50 and omits Page 000.
    async with get_sessionmaker()() as db:
        ts50 = t0 + timedelta(minutes=50)
        db.add(
            Paper(
                workspace_id=uuid.UUID(ws),
                identifier="BF-PG0050",
                identifier_type=IdentifierType.internal,
                title="Page 050",
                created_at=ts50,
                updated_at=ts50,
            )
        )
        await db.commit()

    r51 = await c.get(_feed_url(ws))
    assert r51.status_code == 200 and r51.headers["x-total-count"] == "50"
    titles51 = [e.findtext("atom:title", namespaces=NS) for e in DET.fromstring(r51.content).findall("atom:entry", NS)]
    assert titles51[0] == "Page 050" and titles51[-1] == "Page 001" and "Page 000" not in titles51

    # Unsupported pagination query params (offset/page/cursor) are ignored, always returning top newest.
    r_off = await c.get(_feed_url(ws), params={"limit": 2, "offset": 10, "page": 3, "cursor": "next"})
    assert r_off.status_code == 200 and r_off.headers["x-total-count"] == "2"
    off_titles = [
        e.findtext("atom:title", namespaces=NS) for e in DET.fromstring(r_off.content).findall("atom:entry", NS)
    ]
    assert off_titles == ["Page 050", "Page 049"]

    # Uppercase UUID resolves the same workspace; XML <id> is canonical lowercase and self link escapes '&'.
    r_up = await c.get(_feed_url(ws.upper()), params={"format": "atom", "limit": 2})
    assert r_up.status_code == 200 and b"&amp;limit=2" in r_up.content
    root_up = DET.fromstring(r_up.content)
    assert root_up.findtext("atom:id", namespaces=NS) == f"urn:uuid:{ws.lower()}"


async def test_feed_all_item_types_and_minimal_paper_metadata(login, resolver):
    _, c = await login("feed-types@example.com")
    ws = await _personal_ws(c)

    book = await c.post(
        f"{API}/books",
        json={"isbn": "9780262033848", "title": "Intro to Algorithms", "workspace_id": ws, "year": 2009},
    )
    assert book.status_code == 201, book.text
    await _add(c, "A Book Chapter", workspace_id=ws, item_type="chapter")
    await _add(c, "A PhD Thesis", workspace_id=ws, item_type="phdthesis")
    await _add(c, "A Masters Thesis", workspace_id=ws, item_type="mastersthesis")
    minimal = await _add(c, "Bare Minimal Item", workspace_id=ws)

    for fmt in ("atom", "rss"):
        r = await c.get(_feed_url(ws), params={"format": fmt})
        assert r.status_code == 200 and r.headers["x-total-count"] == "5"
        root = DET.fromstring(r.content)
        if fmt == "atom":
            entries = root.findall("atom:entry", NS)
            titles = {e.findtext("atom:title", namespaces=NS) for e in entries}
            minimal_el = next(e for e in entries if e.findtext("atom:title", namespaces=NS) == "Bare Minimal Item")
            assert minimal_el.findall("atom:author", NS) == []
            assert minimal_el.findall("atom:category", NS) == []
            assert minimal_el.findtext("atom:summary", namespaces=NS) == minimal["identifier"]
        else:
            items = root.findall("channel/item")
            titles = {el.findtext("title") for el in items}
            minimal_el = next(el for el in items if el.findtext("title") == "Bare Minimal Item")
            assert minimal_el.findall("category") == []
            assert minimal_el.findtext("description") == minimal["identifier"]
        assert titles == {
            "Intro to Algorithms",
            "A Book Chapter",
            "A PhD Thesis",
            "A Masters Thesis",
            "Bare Minimal Item",
        }


async def test_feed_422_does_not_spend_rate_limit_and_429_sets_retry_after(login, resolver, monkeypatch):
    from app.api.v1 import feed as feed_api

    monkeypatch.setattr(feed_api, "FEED_RATE_LIMIT", 2)
    _, c = await login("feed-rl-422@example.com")
    ws = await _personal_ws(c)
    await _add(c, "Budget Paper", workspace_id=ws)

    # Validation errors happen before workspace_feed runs and must not spend the user's rate-limit budget.
    for url, params in (
        (_feed_url(ws), {"limit": 0}),
        (_feed_url(ws), {"limit": 101}),
        (_feed_url(ws), {"format": "xml"}),
        (_feed_url("not-a-uuid"), None),
    ):
        assert (await c.get(url, params=params)).status_code == 422

    # Full budget of 2 valid calls is still intact.
    assert (await c.get(_feed_url(ws))).status_code == 200
    assert (await c.get(_feed_url(ws))).status_code == 200

    # 3rd valid call hits 429 with positive Retry-After and leaks no paper title.
    r429 = await c.get(_feed_url(ws))
    assert r429.status_code == 429
    assert int(r429.headers["retry-after"]) >= 1
    assert "Budget Paper" not in r429.text


async def test_feed_workspace_deletion_empty_trash_fallback_and_concurrent_mutations(login, make_client, resolver):
    _, owner = await login("feed-del@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Ephemeral Lab"})).json()["id"]
    p1 = await _add(owner, "Concurrent Paper 1", workspace_id=ws)
    p2 = await _add(owner, "Concurrent Paper 2", workspace_id=ws)
    _, tok = await _new_token(owner, scopes=("read:papers",))
    pat = _bearer(make_client, tok)

    # Concurrent feed reads while papers are trashed and restored never 500 and always return valid XML.
    async def _toggle_trash():
        assert (await owner.delete(f"{API}/papers/{p1['id']}")).status_code == 204
        assert (await owner.post(f"{API}/papers/{p1['id']}/restore")).status_code == 200

    results = await asyncio.gather(
        owner.get(_feed_url(ws), params={"format": "atom"}),
        pat.get(_feed_url(ws), params={"format": "rss"}),
        _toggle_trash(),
        owner.get(_feed_url(ws), params={"format": "atom"}),
    )
    for resp in (results[0], results[1], results[3]):
        assert resp.status_code == 200
        DET.fromstring(resp.content)

    # Trashing all papers makes the feed empty and falls back to workspace.updated_at.
    ws_ts = datetime(2026, 4, 5, 6, 7, 8, tzinfo=UTC)
    async with get_sessionmaker()() as db:
        await db.execute(update(Workspace).where(Workspace.id == uuid.UUID(ws)).values(updated_at=ws_ts))
        await db.commit()
    assert (await owner.delete(f"{API}/papers/{p1['id']}")).status_code == 204
    assert (await owner.delete(f"{API}/papers/{p2['id']}")).status_code == 204

    empty_atom = await owner.get(_feed_url(ws))
    assert empty_atom.status_code == 200 and empty_atom.headers["x-total-count"] == "0"
    assert DET.fromstring(empty_atom.content).findtext("atom:updated", namespaces=NS) == "2026-04-05T06:07:08Z"

    empty_rss = await owner.get(_feed_url(ws), params={"format": "rss"})
    assert empty_rss.status_code == 200 and empty_rss.headers["x-total-count"] == "0"
    assert DET.fromstring(empty_rss.content).findtext("channel/lastBuildDate") == "Sun, 05 Apr 2026 06:07:08 GMT"

    # Deleting the workspace immediately turns feed reads into 404 for both session and PAT.
    async with get_sessionmaker()() as db:
        await db.execute(delete(Workspace).where(Workspace.id == uuid.UUID(ws)))
        await db.commit()

    missing = await owner.get(_feed_url(str(uuid.uuid4())))
    for client in (owner, pat):
        gone = await client.get(_feed_url(ws))
        assert gone.status_code == 404
        assert gone.json() == missing.json()
        assert "Ephemeral Lab" not in gone.text
