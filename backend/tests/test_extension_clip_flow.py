"""The browser extension's save flow against the real API, ending in the library search.

extension/test/publisher-flow.test.js runs every publisher fixture through the extension (page reader -> inspect
-> save) against an in-memory API that always answers 201 with a fixed id. This file is the other half: the same
requests the extension sends (extension/src/api.js and save.js) reach the real API with a PAT and no cookie or
Origin, the answers carry the fields the extension reads, and the saved paper is then found by the library's search
(GET /papers/light, which the library page's search box uses) in the workspace chosen in the popup.

If the extension's requests change, change REQUEST_* below as well.
"""

import uuid
from datetime import datetime

from tests.helpers import make_meta
from tests.pdfgen import make_pdf

API = "/api/v1"
# What createClient() sends on every request (besides Authorization: Bearer <PAT>), with credentials: "include".
REQUEST_HEADERS = {"Accept": "application/json"}
# uploadPdf(): multipart with the PDF as `file` named paper.pdf (Blob type application/pdf), then workspace_id, identifier.
REQUEST_FILENAME = "paper.pdf"
ARXIV = "2405.12345"
DOI = "10.1145/3651890"


async def ext_client(login, pat_client, email):
    """A logged-in user's session (to issue the PAT) and a PAT-only client shaped like the extension."""
    _, session = await login(email)
    ext = await pat_client(session, ("read:papers", "write:papers"))
    ext.headers.update(REQUEST_HEADERS)
    assert "Origin" not in ext.headers and not ext.cookies
    return session, ext


async def ext_upload(ext, data, workspace_id, identifier):
    return await ext.post(
        f"{API}/papers/upload",
        files={"file": (REQUEST_FILENAME, data, "application/pdf")},
        data={"workspace_id": workspace_id, "identifier": identifier},
    )


async def ext_wishlist(ext, workspace_id, identifier, abstract=None):
    body = {"identifier": identifier, "workspace_id": workspace_id}
    if abstract is not None:
        body["abstract"] = abstract
    return await ext.post(f"{API}/papers/metadata-only", json=body)


async def library_search(c, q, **params):
    r = await c.get(f"{API}/papers/light", params={"q": q, **params})
    assert r.status_code == 200, r.text
    return r.json()


def saved_paper(r):
    """What save.js accepts as saved: a 2xx JSON object with a non-empty string id (and has_pdf, created_at)."""
    assert r.status_code == 201, r.text
    assert r.headers["content-type"].startswith("application/json")
    p = r.json()
    assert isinstance(p, dict) and isinstance(p["id"], str) and p["id"]
    assert isinstance(p["has_pdf"], bool)
    datetime.fromisoformat(p["created_at"].replace("Z", "+00:00"))  # save.js: Date.parse(created_at)
    return p


async def personal_workspace(ext):
    """testConnection() / the popup's workspace list: GET /workspaces with the PAT."""
    r = await ext.get(f"{API}/workspaces")
    assert r.status_code == 200, r.text
    ws = r.json()
    assert isinstance(ws, list) and len(ws) == 1
    return ws[0]["id"]


async def test_clip_with_pdf_is_found_by_the_library_search(login, pat_client, resolver, storage, enqueued):
    session, ext = await ext_client(login, pat_client, "a@example.com")
    ws = await personal_workspace(ext)
    # The page's PDF carries no identifier of its own: the one the extension read from the page's <meta> is used.
    data = make_pdf(["A PDF fetched from the publisher page"], nonce="clip")
    p = saved_paper(await ext_upload(ext, data, ws, ARXIV))
    assert p["has_pdf"] is True and p["identifier"] == ARXIV and p["workspace_id"] == ws
    assert enqueued.jobs == [("process_paper", p["id"])]

    # The popup's "open in library" link is /papers/<id>; the library finds it by identifier, title and author,
    # with the session (the browser) and with the same PAT (scripts, MCP).
    for c in (session, ext):
        for q in (ARXIV, "scalable bgp", "Smith"):
            hits = await library_search(c, q, workspace_id=ws)
            assert [h["id"] for h in hits] == [p["id"]], (q, hits)
            assert hits[0]["has_pdf"] is True and hits[0]["status"] == "unread"
        assert (await c.get(f"{API}/papers/{p['id']}")).status_code == 200
    assert await library_search(session, "no such paper") == []

    # Saving the same page again: 409 with the existing paper's id (the popup's "already in your library").
    again = await ext_upload(ext, make_pdf(["A PDF fetched from the publisher page"], nonce="clip-2"), ws, ARXIV)
    assert again.status_code == 409
    assert again.json() == {"detail": "Paper already has a PDF", "paper_id": p["id"]}
    assert len(await library_search(session, ARXIV)) == 1


async def test_clip_without_pdf_is_a_wishlist_entry_then_the_pdf_attaches(
    login, pat_client, resolver, storage, enqueued
):
    resolver.add(make_meta(identifier=DOI, title="Routing at Scale"))
    session, ext = await ext_client(login, pat_client, "a@example.com")
    ws = await personal_workspace(ext)

    w = saved_paper(await ext_wishlist(ext, ws, DOI, abstract="Read from the page."))
    assert w["has_pdf"] is False and w["status"] == "wishlist"
    hits = await library_search(session, "routing at scale", status="wishlist")
    assert [(h["id"], h["has_pdf"]) for h in hits] == [(w["id"], False)]
    assert [h["id"] for h in await library_search(session, DOI)] == [w["id"]]

    # The same page saved again without a PDF: 409 with the paper's id, no second entry.
    again = await ext_wishlist(ext, ws, DOI)
    assert again.status_code == 409 and again.json()["paper_id"] == w["id"]
    assert again.json()["detail"] != "paper_in_trash"

    # Later the PDF is reachable: the upload links to the wishlist entry (save.js reports "matched" by created_at).
    up = saved_paper(await ext_upload(ext, make_pdf(["Routing at Scale body"], nonce="later"), ws, DOI))
    assert up["id"] == w["id"] and up["has_pdf"] is True and up["created_at"] == w["created_at"]
    hits = await library_search(session, "routing at scale")
    assert [(h["id"], h["has_pdf"], h["status"]) for h in hits] == [(w["id"], True, "unread")]


async def test_unresolvable_identifier_falls_back_to_the_title_and_is_found(
    login, pat_client, resolver, storage, enqueued
):
    session, ext = await ext_client(login, pat_client, "a@example.com")
    ws = await personal_workspace(ext)
    # save.js: an identifier the server cannot resolve (404/422/502) is retried once with titlePayload().
    first = await ext_wishlist(ext, ws, "10.9999/unknown.1")
    assert first.status_code in (404, 422, 502), first.text
    body = {
        "title": "A Paper Only the Page Knows",
        "authors": [{"family": "Doe", "given": "Jane"}, {"family": "Roe", "given": "Richard"}],
        "year": 2023,
        "venue": "Some Venue",
        "abstract": "Read from the page.",
        "workspace_id": ws,
    }
    w = saved_paper(await ext.post(f"{API}/papers/metadata-only", json=body))
    assert w["status"] == "wishlist" and w["has_pdf"] is False
    for q in ("only the page knows", "Roe"):
        assert [h["id"] for h in await library_search(session, q)] == [w["id"]], q


async def test_clip_into_a_trashed_paper_is_a_conflict_and_not_found(login, pat_client, resolver, storage, enqueued):
    session, ext = await ext_client(login, pat_client, "a@example.com")
    ws = await personal_workspace(ext)
    p = saved_paper(await ext_upload(ext, make_pdf(["trash me"], nonce="t"), ws, ARXIV))
    assert (await session.delete(f"{API}/papers/{p['id']}")).status_code in (200, 204)
    assert await library_search(session, ARXIV) == []

    # save.js treats detail "paper_in_trash" as an error (the id opens as 404), never as "already in your library".
    for r in (
        await ext_upload(ext, make_pdf(["trash me"], nonce="t2"), ws, ARXIV),
        await ext_wishlist(ext, ws, ARXIV),
    ):
        assert r.status_code == 409, r.text
        assert r.json()["detail"] == "paper_in_trash"
        assert (await session.get(f"{API}/papers/{r.json()['paper_id']}")).status_code == 404
    assert await library_search(session, ARXIV) == []


async def test_clip_scopes_and_workspace_isolation(login, pat_client, resolver, storage, enqueued):
    session, ext = await ext_client(login, pat_client, "a@example.com")
    ws = await personal_workspace(ext)

    # A read-only token passes the connection test but cannot save (popup: "forbidden", not a login page).
    _, ro = await login("ro@example.com")
    ro_ext = await pat_client(ro, ("read:papers",))
    ro_ws = await personal_workspace(ro_ext)
    r = await ext_upload(ro_ext, make_pdf(["ro"], nonce="ro"), ro_ws, ARXIV)
    assert r.status_code == 403 and r.headers["content-type"].startswith("application/json")
    assert (await ext_wishlist(ro_ext, ro_ws, ARXIV)).status_code == 403
    assert await library_search(ro, ARXIV) == []

    # A stale workspace_id from another account (lastWorkspaceId) is 404, and nothing lands anywhere.
    for r in (
        await ext_upload(ext, make_pdf(["other"], nonce="o"), ro_ws, ARXIV),
        await ext_wishlist(ext, ro_ws, ARXIV),
        await ext_wishlist(ext, str(uuid.uuid4()), ARXIV),
    ):
        assert r.status_code == 404, r.text
    assert await library_search(session, ARXIV) == [] and await library_search(ro, ARXIV) == []

    # A bad token: 401 JSON (popup: "bad_token").
    bad = await pat_client(session)
    bad.headers["Authorization"] = "Bearer bf_pat_" + "x" * 40
    r = await ext_upload(bad, make_pdf(["bad"], nonce="b"), ws, ARXIV)
    assert r.status_code == 401 and r.headers["content-type"].startswith("application/json")
