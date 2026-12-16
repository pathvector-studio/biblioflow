"""Boundaries of GET /search and /search/status: query shapes, filter combinations, workspaces and roles,
the trash, limits, and the degraded answer when semantic search is off or the model is missing."""

import uuid

import pytest
from sqlalchemy import text

from app.api.v1.search import SNIPPET_RADIUS, make_snippet
from app.core.config import get_settings
from app.db.session import get_sessionmaker
from app.models.paper import Paper
from app.services import embedding
from app.services.embedding import EmbeddingError, FakeEmbedder
from app.workers.tasks import embed_paper
from tests.helpers import join_workspace
from tests.test_search_api import API, make_paper

MODEL = "fake@test"
DEGRADED = "x-search-degraded"


@pytest.fixture
def fake(monkeypatch):
    embedder = FakeEmbedder(MODEL)
    monkeypatch.setattr(embedding, "get_embedder", lambda: embedder)
    return embedder


async def embed_all(*pids):
    for pid in pids:
        async with get_sessionmaker()() as db:
            (await db.get(Paper, uuid.UUID(pid))).has_pdf = True
            await db.commit()
        assert await embed_paper({}, pid) == "ok"


async def search(c, **params):
    r = await c.get(f"{API}/search", params=params)
    assert r.status_code == 200, r.text
    return r


async def ids(c, **params):
    return [h["paper_id"] for h in (await search(c, **params)).json()]


async def personal_ws(c) -> str:
    return next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


# ---------------------------------------------------------------- query shapes
async def test_whitespace_is_normalised_and_short_queries_are_empty(login, resolver):
    _, a = await login("a@example.com")
    pid = await make_paper(a, "P", [(1, None, "zebra crossing ahead")])

    # passes the length check as sent, but is shorter than 2 once spaces are collapsed: empty, not an error
    for q in ("  ", " z ", "\t\n", "z\n"):
        r = await search(a, q=q)
        assert r.json() == [] and DEGRADED not in r.headers, repr(q)
    # tabs, newlines and runs of spaces become single spaces: still a phrase match
    hits = (await search(a, q="zebra\t\n   crossing")).json()
    assert [h["paper_id"] for h in hits] == [pid] and "substring" in hits[0]["matched"]


async def test_length_limits_count_characters(login, resolver):
    _, a = await login("a@example.com")
    pid = await make_paper(a, "P", [(1, None, "ab " + "検" * 200)])
    assert await ids(a, q="ab") == [pid]  # exactly the minimum
    assert await ids(a, q="検" * 200) == [pid]  # 200 characters (600 bytes) is allowed
    assert (await a.get(f"{API}/search", params={"q": "検" * 201})).status_code == 422
    assert (await search(a, q="z" * 200)).json() == []


@pytest.mark.parametrize(
    "q",
    [
        '"unclosed phrase',
        "zebra OR",
        "-zebra",
        "!zebra & | :* ( )",
        "zebra:*",
        "<->",
        "\\\\",
        "\\x",
        "' OR 1=1 --",
        "%_%_",
        "a\\%b",
        "(.*)+[",
        "🦓🦓",
        "\u200b\u200b",
    ],
)
async def test_special_characters_never_fail(login, resolver, q):
    _, a = await login("a@example.com")
    await make_paper(a, "P", [(1, None, "zebra crossing")])
    r = await a.get(f"{API}/search", params={"q": q})
    assert r.status_code == 200, (q, r.text)
    assert isinstance(r.json(), list)


async def test_backslash_and_quotes_match_literally(login, resolver):
    _, a = await login("a@example.com")
    path = await make_paper(a, "Path", [(1, None, r"stored under C:\data\zebra on disk")])
    quote = await make_paper(a, "Quote", [(1, None, "the 'zebra' quote")])
    other = await make_paper(a, "Other", [(1, None, "Cdatazebra without separators")])
    assert await ids(a, q=r"C:\data\zebra", mode="keyword") == [path]
    # the full-text parser drops the quotes (both match "zebra"); only the literal substring ranks the quote first
    hits = (await search(a, q="'zebra'", mode="keyword")).json()
    assert [h["paper_id"] for h in hits] == [quote, path]
    assert hits[0]["matched"] == ["keyword", "substring"] and hits[1]["matched"] == ["keyword"]
    # a backslash is not a LIKE escape from the user's side
    assert other not in await ids(a, q=r"\data", mode="keyword")


async def test_null_byte_in_query_is_whitespace_not_a_500(login, resolver):
    # Regression: PostgreSQL rejects NUL in text, so the query used to fail with a 500.
    _, a = await login("a@example.com")
    pid = await make_paper(a, "P", [(1, None, "zebra crossing")])
    for mode in ("hybrid", "keyword", "semantic"):
        r = await a.get(f"{API}/search", params={"q": "zebra\x00crossing", "mode": mode})
        assert r.status_code == 200, r.text
        assert [h["paper_id"] for h in r.json()] == [pid]
    assert (await search(a, q="\x00\x00")).json() == []
    assert (await search(a, q="z\x00")).json() == []


# ---------------------------------------------------------------- snippets
def test_make_snippet_edges():
    # no match at all: the start of the text, no leading ellipsis
    assert make_snippet("short text", "zz") == "short text"
    # match at the very start and the very end: no ellipsis on the near side
    long = "needle " + "x" * 1000
    assert make_snippet(long, "needle").startswith("needle") and make_snippet(long, "needle").endswith("...")
    tail = "x" * 1000 + " needle"
    assert make_snippet(tail, "needle").startswith("...") and make_snippet(tail, "needle").endswith("needle")
    # regex metacharacters in the query are literal
    assert "a+b(c)" in make_snippet("y" * 500 + " a+b(c) " + "y" * 500, "a+b(c)")
    # one-character words are ignored when the whole query does not match
    words = make_snippet("z" * 800 + " routing", "x routing")
    assert "routing" in words and words.startswith("...")
    one_char = make_snippet("abc " + "q" * 1000 + " x", "x y")
    assert one_char.startswith("abc")  # falls back to the start, not to the lone "x"
    # never longer than the window (plus the ellipses)
    assert len(make_snippet("w" * 5000 + " hit " + "w" * 5000, "hit")) <= 2 * SNIPPET_RADIUS + len("hit") + 6
    assert make_snippet("", "ab") == ""


# ---------------------------------------------------------------- filters
async def test_paper_and_workspace_filters_combined(login, resolver):
    _, a = await login("a@example.com")
    personal = await personal_ws(a)
    lab = (await a.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    mine = await make_paper(a, "Mine", [(1, None, "zebra notes")])
    shared = await make_paper(a, "Shared", [(1, None, "zebra results")], workspace_id=lab)

    assert await ids(a, q="zebra", workspace_id=personal) == [mine]
    assert await ids(a, q="zebra", workspace_id=lab, paper_id=shared) == [shared]
    # a paper outside the chosen workspace: both filters apply, so nothing (not a 404: both are visible)
    for mode in ("hybrid", "keyword", "semantic"):
        assert await ids(a, q="zebra", workspace_id=lab, paper_id=mine, mode=mode) == []
    # unknown and malformed ids
    assert (await a.get(f"{API}/search", params={"q": "zebra", "workspace_id": str(uuid.uuid4())})).status_code == 404
    assert (await a.get(f"{API}/search", params={"q": "zebra", "paper_id": str(uuid.uuid4())})).status_code == 404
    for key in ("workspace_id", "paper_id"):
        assert (await a.get(f"{API}/search", params={"q": "zebra", key: "not-a-uuid"})).status_code == 422
    assert (await a.get(f"{API}/search", params={"q": "zebra", "mode": "KEYWORD"})).status_code == 422


async def test_filters_with_semantic_candidates(login, resolver, storage, enqueued, fake):
    _, a = await login("a@example.com")
    lab = (await a.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    mine = await make_paper(a, "Mine", [(1, None, "alpha beta gamma")])
    shared = await make_paper(a, "Shared", [(1, None, "alpha beta gamma")], workspace_id=lab)
    await embed_all(mine, shared)
    assert set(await ids(a, q="alpha beta gamma", mode="semantic")) == {mine, shared}
    assert await ids(a, q="alpha beta gamma", mode="semantic", workspace_id=lab) == [shared]
    assert await ids(a, q="alpha beta gamma", mode="semantic", workspace_id=lab, paper_id=mine) == []


# ---------------------------------------------------------------- workspaces and roles
async def test_viewer_and_membership_changes(login, resolver, storage, enqueued, fake):
    _, a = await login("a@example.com")
    v_user, v = await login("v@example.com")
    lab = (await a.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    a_personal = await personal_ws(a)
    private = await make_paper(a, "Private", [(1, None, "quokka private")])
    shared = await make_paper(a, "Shared", [(1, None, "quokka shared")], workspace_id=lab)
    await embed_all(private, shared)
    await join_workspace(a, v, lab, "v@example.com", "viewer")

    for mode in ("hybrid", "keyword", "semantic"):
        assert await ids(v, q="quokka", mode=mode) == [shared]
        assert await ids(v, q="quokka", mode=mode, workspace_id=lab) == [shared]
    # another member's personal workspace is a 404, as is their private paper
    assert (await v.get(f"{API}/search", params={"q": "quokka", "workspace_id": a_personal})).status_code == 404
    r = await v.get(f"{API}/search", params={"q": "quokka", "workspace_id": lab, "paper_id": private})
    assert r.status_code == 404

    # removed from the workspace: the shared paper disappears and the workspace filter becomes a 404
    assert (await a.delete(f"{API}/workspaces/{lab}/members/{v_user.id}")).status_code == 204
    for mode in ("hybrid", "keyword", "semantic"):
        assert await ids(v, q="quokka", mode=mode) == []
    assert (await v.get(f"{API}/search", params={"q": "quokka", "workspace_id": lab})).status_code == 404
    assert (await v.get(f"{API}/search", params={"q": "quokka", "paper_id": shared})).status_code == 404
    # ...and the status counts follow
    assert (await v.get(f"{API}/search/status")).json()["chunks_total"] == 0


async def test_read_token_sees_shared_workspaces_too(login, resolver, pat_client):
    _, a = await login("a@example.com")
    _, v = await login("v@example.com")
    lab = (await a.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    shared = await make_paper(a, "Shared", [(1, None, "quokka shared")], workspace_id=lab)
    await join_workspace(a, v, lab, "v@example.com", "viewer")
    token = await pat_client(v, scopes=("read:papers",))
    assert [h["paper_id"] for h in (await token.get(f"{API}/search", params={"q": "quokka"})).json()] == [shared]
    assert (await token.get(f"{API}/search/status")).status_code == 200
    no_read = await pat_client(v, scopes=("write:papers",))
    assert (await no_read.get(f"{API}/search/status")).status_code == 403


# ---------------------------------------------------------------- the trash
async def test_trashed_papers_are_hidden_in_every_mode_and_from_status(login, resolver, storage, enqueued, fake):
    _, a = await login("a@example.com")
    lab = (await a.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    kept = await make_paper(a, "Kept", [(1, None, "alpha beta gamma")])
    gone = await make_paper(a, "Gone", [(1, None, "alpha beta gamma"), (2, None, "alpha beta")], workspace_id=lab)
    await embed_all(kept, gone)
    assert (await a.get(f"{API}/search/status")).json()["chunks_total"] == 3

    assert (await a.delete(f"{API}/papers/{gone}")).status_code == 204
    for mode in ("hybrid", "keyword", "semantic"):
        assert await ids(a, q="alpha beta gamma", mode=mode) == [kept], mode
        assert await ids(a, q="alpha beta gamma", mode=mode, workspace_id=lab) == []
        r = await a.get(f"{API}/search", params={"q": "alpha", "mode": mode, "paper_id": gone})
        assert r.status_code == 404
    body = (await a.get(f"{API}/search/status")).json()
    assert (body["chunks_total"], body["chunks_embedded"]) == (1, 1)  # the vectors are kept, but not counted

    assert (await a.post(f"{API}/papers/{gone}/restore")).status_code == 200
    assert set(await ids(a, q="alpha beta gamma", mode="semantic")) == {kept, gone}


# ---------------------------------------------------------------- limits
async def test_limit_bounds_and_many_candidates(login, resolver):
    _, a = await login("a@example.com")
    pid = await make_paper(a, "Many", [(i % 30 + 1, None, f"zebra row {i}") for i in range(160)])

    hits = (await search(a, q="zebra", limit=50)).json()
    assert len(hits) == 50 and len({h["chunk_id"] for h in hits}) == 50
    assert all(h["paper_id"] == pid for h in hits)
    scores = [h["score"] for h in hits]
    assert scores == sorted(scores, reverse=True)
    assert len((await search(a, q="zebra")).json()) == 20  # the default
    # the same query gives the same order (ties are broken by id)
    assert [h["chunk_id"] for h in (await search(a, q="zebra", limit=50)).json()] == [h["chunk_id"] for h in hits]
    for bad in (0, -1, 51, "ten", 1.5):
        assert (await a.get(f"{API}/search", params={"q": "zebra", "limit": bad})).status_code == 422, bad


# ---------------------------------------------------------------- degraded answers
async def test_degraded_header_even_without_hits(login, resolver, monkeypatch):
    _, a = await login("a@example.com")
    await make_paper(a, "P", [(1, None, "zebra crossing")])
    monkeypatch.setattr(embedding, "get_embedder", lambda: None)
    r = await search(a, q="nothing matches this", mode="semantic")
    assert r.json() == [] and r.headers[DEGRADED] == "semantic-unavailable"
    # a query that is empty after normalisation never reaches the embedder: no header
    r = await search(a, q="  ", mode="semantic")
    assert r.json() == [] and DEGRADED not in r.headers


async def test_model_absent_or_unreachable_degrades_search_and_status(login, resolver, storage, enqueued, monkeypatch):
    from tests.test_model_lifecycle import local_embedder

    _, a = await login("a@example.com")
    lab = (await a.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    mine = await make_paper(a, "Mine", [(1, None, "zebra crossing")])
    other = await make_paper(a, "Other", [(1, None, "zebra crossing")], workspace_id=lab)
    monkeypatch.setattr(get_settings(), "embedding_provider", "local")
    for state in ("absent", "loading", None):
        monkeypatch.setattr(embedding, "get_embedder", lambda state=state: local_embedder(state))
        for mode in ("hybrid", "semantic"):
            r = await search(a, q="zebra crossing", mode=mode, workspace_id=lab)
            assert r.headers[DEGRADED] == "semantic-unavailable", (state, mode)
            hits = r.json()
            assert [h["paper_id"] for h in hits] == [other]  # the filter still applies to the fallback
            assert hits[0]["matched"] == ["keyword", "substring"]
        r = await search(a, q="zebra crossing", mode="keyword")
        assert DEGRADED not in r.headers and {h["paper_id"] for h in r.json()} == {mine, other}
        status = (await a.get(f"{API}/search/status")).json()
        assert status["degraded"] is True and status["model_state"] == (state or "unreachable")
        assert (status["chunks_total"], status["chunks_embedded"]) == (2, 0)


async def test_embedder_with_the_wrong_vector_size_degrades(login, resolver, monkeypatch):
    class Wrong(FakeEmbedder):
        async def embed(self, texts, kind, timeout=None):
            raise EmbeddingError("embedding provider returned vectors of the wrong size (need 1024)")

    _, a = await login("a@example.com")
    pid = await make_paper(a, "P", [(1, None, "zebra crossing")])
    monkeypatch.setattr(embedding, "get_embedder", lambda: Wrong(MODEL))
    r = await search(a, q="zebra crossing", mode="semantic")
    assert r.headers[DEGRADED] == "semantic-unavailable" and [h["paper_id"] for h in r.json()] == [pid]


async def test_model_ready_but_nothing_embedded_is_not_degraded(login, resolver, storage, enqueued, fake):
    # the model is ready but no chunk has a vector yet: an honest empty answer, not a fallback
    _, a = await login("a@example.com")
    await make_paper(a, "P", [(1, None, "zebra crossing")])
    r = await search(a, q="zebra crossing", mode="semantic")
    assert r.json() == [] and DEGRADED not in r.headers
    hybrid = await search(a, q="zebra crossing")
    assert hybrid.json()[0]["matched"] == ["keyword", "substring"] and DEGRADED not in hybrid.headers
    async with get_sessionmaker()() as db:
        assert (await db.execute(text("select count(*) from paper_chunks where embedding is null"))).scalar_one() == 1
