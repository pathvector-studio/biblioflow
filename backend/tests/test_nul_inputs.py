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
        {"title": "T", "authors": [{"family": bad}]},
        {"title": "T", "authors": [{"family": "Smith", "given": bad}]},
        {"identifier": f"10.1145/{bad}"},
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
