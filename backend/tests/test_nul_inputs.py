"""NUL characters in the remaining free-text inputs: PostgreSQL text / jsonb cannot hold them, so request bodies
answer 422 and list filters treat NUL like a space (as the tag filter and /search already do), never 500."""

API = "/api/v1"
NUL = "\x00"


async def personal_ws(c) -> str:
    return next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


async def add(c, title, **kw) -> str:
    r = await c.post(f"{API}/papers/metadata-only", json={"title": title, **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def test_nul_in_the_list_query_is_a_space_not_a_server_error(login, resolver):
    _, c = await login("a@example.com")
    pid = await add(c, "Clos Fabrics at Scale")
    other = await add(c, "Unrelated")

    r = await c.get(f"{API}/papers/light", params={"q": f"Clos{NUL}Fabrics"})
    assert r.status_code == 200, r.text
    assert [p["id"] for p in r.json()] == [pid]
    r = await c.get(f"{API}/papers/light", params={"q": NUL})
    assert r.status_code == 200, r.text  # only NUL: no text condition at all
    assert sorted(p["id"] for p in r.json()) == sorted([pid, other])

    # export and bibliography share the same filter
    r = await c.get(f"{API}/export", params={"format": "csljson", "q": f"Clos{NUL}Fabrics"})
    assert r.status_code == 200, r.text
    assert [x["title"] for x in r.json()] == ["Clos Fabrics at Scale"]
    r = await c.get(f"{API}/bibliography", params={"q": f"Clos{NUL}Fabrics"})
    assert r.status_code == 200, r.text
    assert "Clos Fabrics at Scale" in r.text


async def test_nul_in_metadata_only_fields_is_rejected(login, resolver):
    _, c = await login("a@example.com")
    bad = f"a{NUL}b"
    for body in (
        {"title": bad},
        {"title": "T", "venue": bad},
        {"title": "T", "abstract": bad},
        {"title": "T", "authors": [{"family": bad}]},
        {"title": "T", "authors": [{"family": "Smith", "given": bad}]},
        {"identifier": f"10.1145/{bad}"},
        {"identifier": "2405.12345", "abstract": bad},
    ):
        r = await c.post(f"{API}/papers/metadata-only", json=body)
        assert r.status_code == 422, (body, r.status_code, r.text)
    r = await c.get(f"{API}/papers/light")
    assert r.status_code == 200 and r.json() == []


async def test_nul_in_patched_authors_is_rejected(login, resolver):
    _, c = await login("a@example.com")
    pid = await add(c, "P", authors=[{"family": "Keep", "given": "Me"}])
    for authors in ([{"family": f"a{NUL}b"}], [{"family": "Smith", "given": f"a{NUL}b"}]):
        r = await c.patch(f"{API}/papers/{pid}", json={"authors": authors})
        assert r.status_code == 422, r.text
    r = await c.get(f"{API}/papers/{pid}")
    assert r.json()["authors"] == [{"family": "Keep", "given": "Me"}]


async def test_nul_in_saved_searches_is_rejected(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    url = f"{API}/workspaces/{ws}/saved-searches"
    for body in (
        {"name": f"a{NUL}b", "q": "x"},
        {"name": "n", "q": f"a{NUL}b"},
        {"name": "n", "tag": f"a{NUL}b"},
    ):
        r = await c.post(url, json=body)
        assert r.status_code == 422, (body, r.status_code, r.text)
    r = await c.get(url)
    assert r.status_code == 200 and r.json() == []


async def test_nul_in_manual_books_is_rejected(login, resolver):
    _, c = await login("a@example.com")
    bad = f"a{NUL}b"
    isbn = "9784000000000"
    for body in (
        {"isbn": isbn, "title": bad},
        {"isbn": isbn, "title": "T", "publisher": bad},
        {"isbn": isbn, "title": "T", "authors": [{"family": bad}]},
        {"isbn": f"978{NUL}4000000000", "title": "T"},
    ):
        r = await c.post(f"{API}/books", json=body)
        assert r.status_code == 422, (body, r.status_code, r.text)
    r = await c.get(f"{API}/papers/light")
    assert r.status_code == 200 and r.json() == []


async def test_nul_in_auto_export_filters_is_rejected(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    url = f"{API}/workspaces/{ws}/auto-exports"
    for body in (
        {"format": "bibtex", "filename": "refs.bib", "q": f"a{NUL}b"},
        {"format": "bibtex", "filename": "refs.bib", "tag": f"a{NUL}b"},
        {"format": "bibtex", "filename": f"re{NUL}fs.bib"},
    ):
        r = await c.post(url, json=body)
        assert r.status_code == 422, (body, r.status_code, r.text)
    r = await c.get(url)
    assert r.status_code == 200 and r.json() == []


async def test_nul_in_annotation_text_and_position_is_rejected(login, resolver):
    _, c = await login("a@example.com")
    pid = await add(c, "Annotated")
    url = f"{API}/papers/{pid}/annotations"
    base = {"kind": "highlight", "page_number": 1, "position": {"a": 1}}
    bad = f"a{NUL}b"
    for body in (
        {**base, "content_text": bad},
        {**base, "comment": bad},
        {**base, "position": {"label": bad}},  # jsonb cannot hold NUL either, in values or keys, at any depth
        {**base, "position": {bad: 1}},
        {**base, "position": {"rects": [{"note": [bad]}]}},
    ):
        r = await c.post(url, json=body)
        assert r.status_code == 422, (body, r.status_code, r.text)
    assert (await c.get(url)).json() == []

    r = await c.post(url, json={**base, "comment": "keep"})
    assert r.status_code == 201, r.text
    aurl = f"{API}/annotations/{r.json()['id']}"
    for body in ({"comment": bad}, {"position": {"label": bad}}, {"position": {bad: 1}}):
        r = await c.patch(aurl, json=body)
        assert r.status_code == 422, (body, r.status_code, r.text)
    [ann] = (await c.get(url)).json()
    assert ann["comment"] == "keep" and ann["position"] == {"a": 1}


async def test_nul_in_token_name_is_rejected(login):
    _, c = await login("a@example.com")
    r = await c.post(f"{API}/tokens", json={"name": f"a{NUL}b", "scopes": ["read:papers"]})
    assert r.status_code == 422, r.text
    assert (await c.get(f"{API}/tokens")).json() == []


async def test_nul_in_registered_display_name_is_rejected(client, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "allow_registration", True)
    body = {"email": "new@example.com", "password": "correct-horse-battery", "display_name": f"a{NUL}b"}
    r = await client.post(f"{API}/auth/register", json=body)
    assert r.status_code == 422, r.text
    # nothing was created: the same email can still register
    r = await client.post(f"{API}/auth/register", json={**body, "display_name": "New"})
    assert r.status_code == 201, r.text


async def test_nul_in_webhook_fields_is_rejected(login, monkeypatch):
    from app.services import webhooks as svc

    async def fake_dns(host, port):  # registration-time DNS without the network
        return ["93.184.216.34"]

    monkeypatch.setattr(svc, "_getaddrinfo", fake_dns)
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    url = f"{API}/workspaces/{ws}/webhooks"
    hook_url = "https://hooks.example.com/h"
    for body in (
        {"url": hook_url, "description": f"a{NUL}b"},
        {"url": f"https://hooks.example.com/a{NUL}b"},  # already refused by httpx before anything is stored
    ):
        r = await c.post(url, json=body)
        assert r.status_code == 422, (body, r.status_code, r.text)
    assert (await c.get(url)).json() == []

    r = await c.post(url, json={"url": hook_url, "description": "keep"})
    assert r.status_code == 201, r.text
    hurl = f"{url}/{r.json()['id']}"
    for body in ({"description": f"a{NUL}b"}, {"url": f"https://hooks.example.com/a{NUL}b"}):
        r = await c.patch(hurl, json=body)
        assert r.status_code == 422, (body, r.status_code, r.text)
    [hook] = (await c.get(url)).json()
    assert hook["description"] == "keep"


def _recording_resolver(calls: list):
    """The real resolver over a mock transport that records every upstream request (no network)."""
    import httpx

    from app.services.metadata.arxiv import ArxivClient
    from app.services.metadata.crossref import CrossrefClient
    from app.services.metadata.resolver import DefaultResolver
    from app.services.metadata.semantic_scholar import SemanticScholarClient

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        if req.url.host == "export.arxiv.org":
            return httpx.Response(200, content=b'<feed xmlns="http://www.w3.org/2005/Atom"></feed>')
        if req.url.host == "api.crossref.org" and req.url.path == "/works":
            return httpx.Response(200, json={"message": {"items": []}})
        return httpx.Response(404)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return DefaultResolver(ArxivClient(http), CrossrefClient(http), SemanticScholarClient(http), None)


async def test_nul_in_the_lookup_query_is_rejected_before_any_upstream_request(login):
    from app.main import app
    from app.services.metadata import get_resolver

    calls: list = []
    app.dependency_overrides[get_resolver] = lambda: _recording_resolver(calls)
    try:
        _, c = await login("a@example.com")
        for query in (
            f"10.1145/36{NUL}51890",  # a DOI: would go into the CrossRef URL path as %00
            f"doi:10.1145/3651890{NUL}",
            f"Scalable BGP{NUL}routing in Clos fabrics",  # a title: would go to CrossRef and Semantic Scholar
            f"2405.12345{NUL}",
            f"https://doi.org/10.1145/{NUL}3651890",
            NUL,
        ):
            r = await c.get(f"{API}/papers/lookup", params={"query": query})
            assert r.status_code == 422, (query, r.status_code, r.text)
        assert calls == []

        # other control characters are passed on percent-encoded, as before: never a server error
        for query in ("10.1145/36\x0151890", "Scalable\x1fBGP\x7frouting"):
            r = await c.get(f"{API}/papers/lookup", params={"query": query})
            assert r.status_code == 200, (query, r.status_code, r.text)
            assert r.json()["results"] == []
        # a normal query still reaches the upstream
        r = await c.get(f"{API}/papers/lookup", params={"query": "10.1145/3651890"})
        assert r.status_code == 200 and r.json()["kind"] == "doi"
        assert calls and all("%00" not in str(req.url) for req in calls)
    finally:
        app.dependency_overrides.pop(get_resolver, None)


async def test_control_characters_in_list_and_search_filters_are_not_server_errors(login, resolver, monkeypatch):
    from app.api.v1 import bibliography, export

    monkeypatch.setattr(export, "EXPORT_RATE_LIMIT", 1000)  # many requests from one user below
    monkeypatch.setattr(bibliography, "BIBLIOGRAPHY_RATE_LIMIT", 1000)
    _, c = await login("a@example.com")
    pid = await add(c, "Clos Fabrics at Scale", tags=["net"])
    for ch in ("\x01", "\x08", "\x1b", "\x1f", "\x7f", " ", "﻿"):
        for params in ({"q": f"Clos{ch}"}, {"tag": f"net{ch}"}, {"q": ch}):
            for url in (f"{API}/papers/light", f"{API}/export", f"{API}/bibliography"):
                r = await c.get(url, params=params)
                assert r.status_code == 200, (url, params, r.status_code, r.text)
        r = await c.get(f"{API}/search", params={"q": f"Clos{ch}Fabrics", "mode": "keyword"})
        assert r.status_code == 200, (ch, r.status_code, r.text)
    r = await c.get(f"{API}/papers/light", params={"q": "Clos Fabrics"})
    assert [p["id"] for p in r.json()] == [pid]
