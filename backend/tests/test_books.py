"""Books by ISBN (specs/book-isbn.md). All HTTP is mocked; no real network."""

import httpx
import pytest

from app.api.v1 import books as books_api
from app.core.config import get_settings
from app.core.net import USER_AGENT
from app.services import books
from app.services.metadata.isbn import isbn10_of, normalize_isbn
from tests.helpers import join_workspace

API = "/api/v1"
ISBN13 = "9780262033848"  # Introduction to Algorithms, 3rd ed.
ISBN10 = "0262033844"
OL_URL = "https://openlibrary.org/api/books"


# ------------------------------------------------------------------ ISBN normalization
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("978-0-262-03384-8", ISBN13),
        ("ISBN 978-0262033848", ISBN13),
        ("ISBN-13: 9780262033848", ISBN13),
        ("0-262-03384-4", ISBN13),
        ("isbn:0262033844", ISBN13),
        ("4-00-310101-4", "9784003101018"),
        ("0-8044-2957-x", "9780804429573"),  # ISBN-10 check digit X, lower case
        ("979-10-90636-07-1", "9791090636071"),
        ("9780262033849", None),  # bad check digit
        ("0262033845", None),
        ("978026203384", None),  # 12 digits
        ("1234567890123", None),  # not 978/979
        ("97802620338X8", None),
        ("", None),
        ("abc", None),
    ],
)
def test_normalize_isbn(raw, expected):
    assert normalize_isbn(raw) == expected


def test_isbn10_of():
    assert isbn10_of(ISBN13) == ISBN10
    assert isbn10_of("9780804429573") == "080442957X"
    assert isbn10_of("9791090636071") is None


# ------------------------------------------------------------------ fixtures
@pytest.fixture
def lookup_on(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "book_lookup_enabled", True)
    return s


@pytest.fixture
def web(monkeypatch):
    """Every outgoing request goes through ``web.handler`` (``web.response`` or a callable)."""

    class Web:
        def __init__(self) -> None:
            self.response: httpx.Response | Exception | None = None
            self.seen: list[httpx.Request] = []

        def handler(self, request: httpx.Request) -> httpx.Response:
            self.seen.append(request)
            if isinstance(self.response, Exception):
                raise self.response
            return self.response if self.response is not None else httpx.Response(404)

        def factory(self):
            client = books.lookup_client()  # same class/options/headers as production, but no real network
            client._transport = httpx.MockTransport(self.handler)
            return client

    w = Web()
    monkeypatch.setattr(books_api, "_lookup_client_factory", w.factory)
    return w


def ol_record(**over):
    rec = {
        "title": "Introduction to Algorithms",
        "subtitle": "Third Edition",
        "authors": [{"name": "Thomas H. Cormen"}, {"name": "夏目 漱石"}, {"name": ""}, {"url": "x"}],
        "publishers": [{"name": "  MIT  Press "}, {"name": "Other"}],
        "publish_date": "July 31, 2009",
    }
    rec.update(over)
    return rec


async def lookup(c, isbn):
    return await c.post(f"{API}/books/lookup", json={"isbn": isbn})


async def add_book(c, isbn=ISBN13, **kw):
    body = {"isbn": isbn, "title": "Introduction to Algorithms", "authors": [{"family": "Cormen", "given": "Thomas H."}],
            "year": 2009, "publisher": "MIT Press", **kw}
    return await c.post(f"{API}/books", json=body)


async def personal_ws(c) -> dict:
    return next(w for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


# ------------------------------------------------------------------ lookup
async def test_disabled_by_default(login, web, monkeypatch):
    assert type(get_settings()).model_fields["book_lookup_enabled"].default is False
    monkeypatch.setattr(get_settings(), "book_lookup_enabled", False)
    _, c = await login("a@example.com")
    r = await c.get(f"{API}/books/lookup/status")
    assert r.status_code == 200 and r.json() == {"enabled": False, "problem": "BOOK_LOOKUP_ENABLED is false"}
    assert (await lookup(c, ISBN13)).status_code == 404
    assert web.seen == []  # neither the status nor a disabled lookup contacts anyone


async def test_lookup_found(login, lookup_on, web):
    web.response = httpx.Response(200, json={f"ISBN:{ISBN13}": ol_record()})
    _, c = await login("a@example.com")
    assert (await c.get(f"{API}/books/lookup/status")).json() == {"enabled": True, "problem": None}
    r = await lookup(c, "978-0-262-03384-8")
    assert r.status_code == 200, r.text
    assert r.json() == {
        "outcome": "found",
        "reason": None,
        "isbn": ISBN13,
        "book": {
            "isbn": ISBN13,
            "title": "Introduction to Algorithms: Third Edition",
            "authors": [{"family": "Cormen", "given": "Thomas H."}, {"family": "夏目 漱石", "given": None}],
            "year": 2009,
            "publisher": "MIT Press",
            "source": "openlibrary",
        },
    }
    (req,) = web.seen
    assert req.url.host == "openlibrary.org" and req.url.path == "/api/books"
    assert req.url.params["bibkeys"] == f"ISBN:{ISBN13},ISBN:{ISBN10}"
    assert req.url.params["jscmd"] == "data" and req.url.params["format"] == "json"
    assert req.headers["user-agent"] == USER_AGENT and "mailto" not in req.headers["user-agent"]


async def test_lookup_uses_isbn10_key(login, lookup_on, web):
    web.response = httpx.Response(200, json={f"ISBN:{ISBN10}": ol_record(subtitle=None, publish_date="1990")})
    _, c = await login("a@example.com")
    body = (await lookup(c, ISBN10)).json()
    assert body["outcome"] == "found" and body["isbn"] == ISBN13
    assert body["book"]["title"] == "Introduction to Algorithms" and body["book"]["year"] == 1990


@pytest.mark.parametrize(
    "response, outcome, reason",
    [
        (httpx.Response(200, json={}), "not_found", None),
        (httpx.Response(200, json={f"ISBN:{ISBN13}": {"publishers": [{"name": "X"}]}}), "not_found", None),
        (httpx.Response(503, text="down"), "failed", "lookup_failed"),
        (httpx.Response(200, text="<html>"), "failed", "lookup_failed"),
        (httpx.Response(200, json=["not", "a", "dict"]), "failed", "lookup_failed"),
        (httpx.ConnectError("boom"), "failed", "lookup_failed"),
        (httpx.Response(302, headers={"location": "https://evil.example.com/"}), "failed", "blocked"),
    ],
)
async def test_lookup_not_found_and_failures(login, lookup_on, web, response, outcome, reason):
    web.response = response
    _, c = await login("a@example.com")
    r = await lookup(c, ISBN13)
    assert r.status_code == 200, r.text
    assert r.json() == {"outcome": outcome, "reason": reason, "isbn": ISBN13, "book": None}


async def test_lookup_invalid_isbn_and_scopes(login, lookup_on, web, pat_client):
    _, c = await login("a@example.com")
    assert (await lookup(c, "9780262033849")).status_code == 422
    assert web.seen == []
    web.response = httpx.Response(200, json={})
    reader = await pat_client(c, scopes=("read:papers",))
    assert (await lookup(reader, ISBN13)).status_code == 200


# ------------------------------------------------------------------ register
async def test_create_book_without_network(login, storage, web, pat_client):
    _, c = await login("a@example.com")
    r = await add_book(c, "0-262-03384-4", tags=["algorithms"])
    assert r.status_code == 201, r.text
    book = r.json()
    assert web.seen == []  # registering never contacts anyone
    assert book["item_type"] == "book" and book["identifier_type"] == "isbn" and book["identifier"] == ISBN13
    assert book["publisher"] == "MIT Press" and book["status"] == "unread" and book["has_pdf"] is False
    assert book["tags"] == ["algorithms"] and book["citekey"] == "cormen2009introduction"
    assert book["bibtex"].startswith("@book{cormen2009introduction,")
    assert "publisher = {MIT Press}" in book["bibtex"] and f"isbn = {{{ISBN13}}}" in book["bibtex"]

    # the same ISBN again (as ISBN-13 with hyphens): 409 with the existing id
    r = await add_book(c, "978-0-262-03384-8")
    assert r.status_code == 409 and r.json()["paper_id"] == book["id"]
    assert (await add_book(c, "0262033845")).status_code == 422
    assert (await add_book(c, ISBN13, title="   ")).status_code == 422

    # in the trash: still reserved
    assert (await c.delete(f"{API}/papers/{book['id']}")).status_code == 204
    r = await add_book(c)
    assert r.status_code == 409 and r.json()["detail"] == "paper_in_trash"

    reader = await pat_client(c, scopes=("read:papers",))
    assert (await add_book(reader, "9784003101018")).status_code == 403


async def test_book_permissions(login, storage):
    _, owner = await login("owner@example.com")
    _, other = await login("other@example.com")
    shared = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()
    await join_workspace(owner, other, shared["id"], "other@example.com", role="viewer")
    assert (await add_book(other, workspace_id=shared["id"])).status_code == 404  # viewer
    r = await add_book(owner, workspace_id=shared["id"], status="wishlist")
    assert r.status_code == 201 and r.json()["status"] == "wishlist"
    _, stranger = await login("stranger@example.com")
    assert (await stranger.get(f"{API}/papers/{r.json()['id']}")).status_code == 404
    # the same ISBN in another workspace is fine
    assert (await add_book(owner)).status_code == 201


async def test_book_in_library_features(login, storage):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    book = (await add_book(c)).json()
    article = (await c.post(f"{API}/papers/metadata-only", json={"title": "A paper about 9780262033848"})).json()
    assert article["item_type"] == "paper" and article["publisher"] is None

    rows = (await c.get(f"{API}/papers/light")).json()
    assert {r["id"]: r["item_type"] for r in rows} == {book["id"]: "book", article["id"]: "paper"}
    # an ISBN in any form finds the book (and the paper whose title contains the digits)
    found = (await c.get(f"{API}/papers/light", params={"q": "0-262-03384-4"})).json()
    assert [r["id"] for r in found] == [book["id"]]
    found = (await c.get(f"{API}/papers/light", params={"q": "978-0-262-03384-8"})).json()
    assert [r["id"] for r in found] == [book["id"]]
    found = {r["id"] for r in (await c.get(f"{API}/papers/light", params={"q": ISBN13})).json()}
    assert found == {book["id"], article["id"]}

    coll = (await c.post(f"{API}/collections", json={"workspace_id": ws["id"], "name": "Shelf"})).json()
    r = await c.patch(
        f"{API}/papers/{book['id']}",
        json={"tags": ["textbook"], "collection_ids": [coll["id"]], "notes_md": "ch. 3", "publisher": "The MIT Press"},
    )
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["tags"] == ["textbook"] and b["collection_ids"] == [coll["id"]] and b["notes_md"] == "ch. 3"
    assert b["publisher"] == "The MIT Press" and "publisher = {The MIT Press}" in b["bibtex"]
    assert b["item_type"] == "book" and b["identifier"] == ISBN13
    rows = (await c.get(f"{API}/papers/light", params={"collection_id": coll["id"]})).json()
    assert [r["id"] for r in rows] == [book["id"]]
    assert (await c.patch(f"{API}/papers/{book['id']}", json={"publisher": None})).json()["publisher"] is None


async def test_book_exports(login, storage):
    _, c = await login("a@example.com")
    await add_book(c)
    bib = (await c.get(f"{API}/export", params={"format": "bibtex"})).text
    assert bib.startswith("@book{cormen2009introduction,") and "publisher = {MIT Press}" in bib
    ris = (await c.get(f"{API}/export", params={"format": "ris"})).text
    assert "TY  - BOOK\r\n" in ris and "PB  - MIT Press\r\n" in ris and f"SN  - {ISBN13}\r\n" in ris
    (item,) = (await c.get(f"{API}/export", params={"format": "csljson"})).json()
    assert item["type"] == "book" and item["publisher"] == "MIT Press" and item["ISBN"] == ISBN13
    assert "container-title" not in item


def test_record_to_book_author_cap_and_missing_fields():
    rec = {
        "title": "  Many Authors Book  ",
        "authors": [{"name": f"Author {i}"} for i in range(150)] + ["not-a-dict", {"name": "   "}],
        "publishers": [{"name": ""}, "bad"],
        "publish_date": "unknown date",
    }
    book = books._record_to_book(ISBN13, rec)
    assert book is not None
    assert book.title == "Many Authors Book"
    assert len(book.authors) == books.MAX_AUTHORS
    assert book.publisher is None
    assert book.year is None


async def test_lookup_979_isbn_timeout_and_rate_limit(login, lookup_on, web, monkeypatch):
    import asyncio

    isbn979 = "9791090636071"
    web.response = httpx.Response(200, json={f"ISBN:{isbn979}": ol_record(subtitle=None)})
    _, c = await login("book-979@example.com")
    r = await lookup(c, isbn979)
    assert r.status_code == 200 and r.json()["outcome"] == "found"
    # 979 ISBN has no ISBN-10, so bibkeys only queries ISBN-13
    assert web.seen[0].url.params["bibkeys"] == f"ISBN:{isbn979}"

    # Timeout returns outcome=failed, reason=timeout
    async def slow_query(*a, **kw):
        await asyncio.sleep(5)

    monkeypatch.setattr(books, "TOTAL_TIMEOUT", 0.05)
    monkeypatch.setattr(books, "_query", slow_query)
    r_to = await lookup(c, ISBN13)
    assert r_to.status_code == 200 and r_to.json() == {
        "outcome": "failed",
        "reason": "timeout",
        "isbn": ISBN13,
        "book": None,
    }

    # Rate limit returns 429
    monkeypatch.setattr(books_api, "USER_RATE_LIMIT", 1)
    _, limited = await login("book-lim@example.com")
    assert (await lookup(limited, ISBN13)).status_code == 200
    assert (await lookup(limited, ISBN13)).status_code == 429


async def test_book_editor_role_validation_item_type_lock_and_trash(login, storage):
    _, owner = await login("book-owner@example.com")
    _, editor = await login("book-editor@example.com")
    _, outsider = await login("book-outsider@example.com")
    shared = (await owner.post(f"{API}/workspaces", json={"name": "Book Lab"})).json()
    await join_workspace(owner, editor, shared["id"], "book-editor@example.com", role="editor")

    # Editor can register a book in shared workspace; outsider gets 404
    assert (await add_book(outsider, workspace_id=shared["id"])).status_code == 404
    r = await add_book(editor, workspace_id=shared["id"])
    assert r.status_code == 201, r.text
    book = r.json()

    # Cannot change item_type of a book (422)
    assert (await editor.patch(f"{API}/papers/{book['id']}", json={"item_type": "paper"})).status_code == 422

    # Validation errors on year / status
    assert (await add_book(editor, "9784003101018", year=0)).status_code == 422
    assert (await add_book(editor, "9784003101018", year=10000)).status_code == 422
    assert (await add_book(editor, "9784003101018", status="nope")).status_code == 422

    # Trashed book is excluded from ISBN search and export
    assert (await editor.delete(f"{API}/papers/{book['id']}")).status_code == 204
    assert (await editor.get(f"{API}/papers/light", params={"q": ISBN13, "workspace_id": shared["id"]})).json() == []
    assert (await editor.get(f"{API}/export", params={"format": "csljson", "workspace_id": shared["id"]})).json() == []


# ------------------------------------------------------------------ boundaries (#144)
@pytest.mark.parametrize(
    "raw",
    [
        "０２６２０３３８４4",  # full-width digits with an ASCII check digit: was "978０２６２０３３８４8"
        "٠٢٦٢٠٣٣٨٤4",  # Arabic-Indic digits: same
        "²262033844",  # superscript two: isdigit() but int() raised ValueError (500 from the API)
        "０２６２０３３８４４",
        "９７８０２６２０３３８４８",
    ],
)
def test_normalize_isbn_rejects_non_ascii_digits(raw):
    # Only ASCII digits make an ISBN; anything else is None (never a non-ASCII "ISBN-13", never an exception).
    assert normalize_isbn(raw) is None


def test_normalize_isbn_length_and_prefix_boundaries():
    assert normalize_isbn("9" * 64) is None  # 64 chars: inspected, rejected as not an ISBN
    assert normalize_isbn(" " * 51 + ISBN13) == ISBN13  # exactly 64 chars with separators
    assert normalize_isbn(" " * 52 + ISBN13) is None  # 65 chars: refused before parsing
    assert normalize_isbn(None) is None
    assert normalize_isbn("ISBN-10: 0-262-03384-4") == ISBN13
    assert normalize_isbn("978–0–262–03384–8") == ISBN13  # en dash separators
    assert normalize_isbn("ISBN-12: 9780262033848") is None  # unknown prefix is not stripped


async def test_book_isbn_forms_trash_restore_and_permanent_delete(login, storage, web):
    _, c = await login("book-bound@example.com")
    # Non-ASCII digits: 422 (not 500, not a second copy under a different identifier)
    for raw in ("０２６２０３３８４4", "²262033844"):
        assert (await add_book(c, raw)).status_code == 422, raw
    assert (await add_book(c, "9" * 65)).status_code == 422  # over max_length
    assert (await c.get(f"{API}/papers/light", params={"q": "²262033844"})).status_code == 200

    # ISBN-10 with an X check digit is stored as ISBN-13; every other form of it collides
    r = await add_book(c, "0-8044-2957-x", title="Some Book")
    assert r.status_code == 201, r.text
    book = r.json()
    assert book["identifier"] == "9780804429573"
    for raw in ("9780804429573", "080442957X", "ISBN 978-0-8044-2957-3"):
        dup = await add_book(c, raw, title="Some Book")
        assert dup.status_code == 409 and dup.json()["paper_id"] == book["id"], raw
    found = (await c.get(f"{API}/papers/light", params={"q": "080442957X"})).json()
    assert [x["id"] for x in found] == [book["id"]]

    # trash -> paper_in_trash; restore -> plain duplicate again; permanent delete -> free to add
    assert (await c.delete(f"{API}/papers/{book['id']}")).status_code == 204
    r = await add_book(c, "080442957X", title="Some Book")
    assert r.status_code == 409 and r.json()["detail"] == "paper_in_trash" and r.json()["paper_id"] == book["id"]
    restored = await c.post(f"{API}/papers/{book['id']}/restore")
    assert restored.status_code == 200 and restored.json()["item_type"] == "book"
    r = await add_book(c, "080442957X", title="Some Book")
    assert r.status_code == 409 and r.json()["detail"] != "paper_in_trash" and r.json()["paper_id"] == book["id"]
    assert (await c.delete(f"{API}/papers/{book['id']}")).status_code == 204
    assert (await c.delete(f"{API}/papers/{book['id']}/permanent")).status_code == 204
    again = await add_book(c, "080442957X", title="Some Book")
    assert again.status_code == 201 and again.json()["id"] != book["id"]
    assert web.seen == []


async def test_book_item_type_patch_and_viewer(login, storage):
    _, owner = await login("book-pt-owner@example.com")
    viewer_user, viewer = await login("book-pt-viewer@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Book PT"})).json()
    await join_workspace(owner, viewer, ws["id"], viewer_user.email, role="viewer")
    book = (await add_book(owner, workspace_id=ws["id"])).json()
    url = f"{API}/papers/{book['id']}"

    for value in ("book", "chapter", "phdthesis", None):
        assert (await owner.patch(url, json={"item_type": value})).status_code == 422, value
    # a viewer cannot edit at all (404, like any other insufficient role)
    assert (await viewer.patch(url, json={"publisher": "Hijack"})).status_code == 404
    after = (await owner.get(url)).json()
    assert after["item_type"] == "book" and after["publisher"] == "MIT Press"
    assert after["bibtex"].startswith("@book{")
    # changing bibliographic fields keeps @book and the ISBN
    patched = (await owner.patch(url, json={"title": "Introduction to Algorithms, 4th ed.", "year": 2022})).json()
    assert patched["item_type"] == "book" and patched["bibtex"].startswith("@book{")
    assert f"isbn = {{{ISBN13}}}" in patched["bibtex"]
    # a regular paper cannot be turned into a book
    article = (await owner.post(f"{API}/papers/metadata-only", json={"title": "X", "workspace_id": ws["id"]})).json()
    assert (await owner.patch(f"{API}/papers/{article['id']}", json={"item_type": "book"})).status_code == 422


async def test_lookup_isbn_unit_429_timeout_oversize_redirect_and_fallback(monkeypatch):
    import asyncio

    def make_factory(outcome, hosts: list[str]):
        def handler(req: httpx.Request) -> httpx.Response:
            hosts.append(req.url.host)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        def factory():
            c = books.lookup_client()
            c._transport = httpx.MockTransport(handler)
            return c

        return factory

    for outcome, expected_reason in (
        (httpx.Response(429, content=b"rate limited"), "lookup_failed"),
        (httpx.ReadTimeout("slow"), "lookup_failed"),
        (httpx.Response(200, headers={"content-length": str(books.MAX_RESPONSE_BYTES + 1)}, content=b"{}"), "lookup_failed"),
        (httpx.Response(302, headers={"location": "https://evil.example.com/books"}), "blocked"),
        (httpx.Response(302, headers={"location": "http://127.0.0.1/books"}), "blocked"),
    ):
        hosts: list[str] = []
        res = await books.lookup_isbn(ISBN13, client_factory=make_factory(outcome, hosts))
        assert (res.outcome, res.reason, res.book) == ("failed", expected_reason, None)
        assert hosts == [books.OPENLIBRARY_HOST]

    # Overall timeout -> outcome="failed", reason="timeout"
    async def slow_query(client, isbn13):
        await asyncio.sleep(5)

    monkeypatch.setattr(books, "TOTAL_TIMEOUT", 0.05)
    monkeypatch.setattr(books, "_query", slow_query)
    res_timeout = await books.lookup_isbn(ISBN13, client_factory=make_factory(httpx.Response(200, json={}), []))
    assert (res_timeout.outcome, res_timeout.reason) == ("failed", "timeout")

    # ISBN-13 record unusable (non-dict or missing title) falls back to ISBN-10 key
    monkeypatch.undo()
    fallback_json = {
        f"ISBN:{ISBN13}": {"publishers": [{"name": "No Title"}]},
        f"ISBN:{ISBN10}": {"title": "Fallback Title", "publish_date": "1999"},
    }
    res_fb = await books.lookup_isbn(ISBN13, client_factory=make_factory(httpx.Response(200, json=fallback_json), []))
    assert res_fb.outcome == "found" and res_fb.book is not None
    assert res_fb.book.title == "Fallback Title" and res_fb.book.year == 1999


def test_record_to_book_truncation_author_cap_and_date_boundaries():
    rec = {
        "title": "T" * 1200,
        "authors": [{"name": f"Author {i}"} for i in range(books.MAX_AUTHORS + 20)],
        "publishers": [{"name": "P" * 600}],
        "publish_date": "circa 999 or 3005",
    }
    book = books._record_to_book(ISBN13, rec)
    assert book is not None
    assert len(book.title) == 1000
    assert len(book.authors) == books.MAX_AUTHORS
    assert len(book.publisher or "") == 500
    assert book.year is None

    # Non-string publish_date does not raise
    book2 = books._record_to_book(ISBN13, {"title": "Ok", "publish_date": 2024})
    assert book2 is not None and book2.year is None
