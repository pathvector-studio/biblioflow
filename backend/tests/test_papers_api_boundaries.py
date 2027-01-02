"""Boundary tests for the papers API (list / light, lookup, metadata-only, detail, chunks, update, delete).

Complements test_papers_api.py, test_rbac.py, test_nul_inputs.py, test_notes_tags_boundaries.py,
test_trash_duplicates_boundaries.py and test_upload_storage_boundaries.py without duplicating them:
exact field/query limits, deterministic tie-break paging, backslash/whitespace/combined filters,
full PAT-scope and CSRF matrices, immediate member-removal revocation, detail/chunks edges,
nullable vs non-nullable PATCH fields, BibTeX/file-path stability, and delete/update concurrency.
All external metadata resolution is mocked; no real network calls.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import uuid

from sqlalchemy import update

from app.db.session import get_sessionmaker
from app.models import Collection, Paper
from app.models.chunk import PaperChunk
from tests.helpers import join_workspace, make_meta
from tests.pdfgen import make_pdf

API = "/api/v1"
NUL = "\x00"


async def personal_ws(c) -> str:
    return next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


async def add_wishlist(c, title: str, **kw) -> dict:
    r = await c.post(f"{API}/papers/metadata-only", json={"title": title, **kw})
    assert r.status_code == 201, r.text
    return r.json()


# ================================================================ /light: paging, limits & filters
async def test_light_paging_exact_limits_offset_past_end_and_tie_break_order(login, resolver):
    _, c = await login("a@example.com")
    p1 = await add_wishlist(c, "Tie A", year=1)
    p2 = await add_wishlist(c, "Tie B", year=9999)
    p3 = await add_wishlist(c, "Tie C", year=2024)

    # Exact valid query boundaries: limit=1/200, year=1/9999, q=200 chars, tag=100 chars
    r_min = await c.get(f"{API}/papers/light", params={"year": 1, "limit": 1})
    assert r_min.status_code == 200 and [x["id"] for x in r_min.json()] == [p1["id"]]
    r_max = await c.get(f"{API}/papers/light", params={"year": 9999, "limit": 200})
    assert r_max.status_code == 200 and [x["id"] for x in r_max.json()] == [p2["id"]]
    assert (await c.get(f"{API}/papers/light", params={"q": "x" * 200})).status_code == 200
    assert (await c.get(f"{API}/papers/light", params={"tag": "t" * 100})).status_code == 200

    # Invalid / over-limit query parameters -> 422
    for bad in (
        {"q": "x" * 201},
        {"tag": "t" * 101},
        {"year": 10000},
        {"year": -1},
        {"year": "abc"},
        {"workspace_id": "not-a-uuid"},
        {"collection_id": "not-a-uuid"},
    ):
        assert (await c.get(f"{API}/papers/light", params=bad)).status_code == 422, bad

    # Offset past total returns empty list while preserving X-Total-Count
    past = await c.get(f"{API}/papers/light", params={"limit": 10, "offset": 3})
    assert past.status_code == 200 and past.json() == [] and past.headers["X-Total-Count"] == "3"
    way_past = await c.get(f"{API}/papers/light", params={"limit": 10, "offset": 100})
    assert way_past.status_code == 200 and way_past.json() == [] and way_past.headers["X-Total-Count"] == "3"

    # Identical created_at timestamps tie-break deterministically by Paper.id ascending across pages
    same_ts = datetime.now(UTC) - timedelta(hours=1)
    ids = [p1["id"], p2["id"], p3["id"]]
    async with get_sessionmaker()() as db:
        await db.execute(update(Paper).where(Paper.id.in_([uuid.UUID(i) for i in ids])).values(created_at=same_ts))
        await db.commit()
    paged = []
    for offset in range(3):
        r = await c.get(f"{API}/papers/light", params={"limit": 1, "offset": offset})
        assert r.status_code == 200 and r.headers["X-Total-Count"] == "3"
        paged.extend(x["id"] for x in r.json())
    assert paged == sorted(ids)


async def test_light_filter_edges_and_combined_intersection(login, resolver):
    _, a = await login("a@example.com")
    _, b = await login("b@example.com")
    ws_own = await personal_ws(a)
    ws_lab = (await a.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    col_own = (await a.post(f"{API}/collections", json={"workspace_id": ws_own, "name": "OwnCol"})).json()["id"]
    col_lab = (await a.post(f"{API}/collections", json={"workspace_id": ws_lab, "name": "LabCol"})).json()["id"]
    col_b = (await b.post(f"{API}/collections", json={"workspace_id": await personal_ws(b), "name": "BCol"})).json()["id"]

    p_match = await add_wishlist(a, r"Path\to\routing", authors=[{"family": "Solo"}], year=2024, tags=["net"])
    p_other_year = await add_wishlist(a, r"Path\to\routing", year=2023, tags=["net"])
    p_lab = await add_wishlist(a, r"Path\to\routing", year=2024, tags=["net"], workspace_id=ws_lab)
    p_b = await add_wishlist(b, r"Path\to\routing", year=2024, tags=["net"])

    assert (await a.patch(f"{API}/papers/{p_match['id']}", json={"collection_ids": [col_own], "status": "reading"})).status_code == 200
    assert (await a.patch(f"{API}/papers/{p_other_year['id']}", json={"collection_ids": [col_own], "status": "reading"})).status_code == 200
    assert (await a.patch(f"{API}/papers/{p_lab['id']}", json={"collection_ids": [col_lab], "status": "reading"})).status_code == 200
    assert (await b.patch(f"{API}/papers/{p_b['id']}", json={"collection_ids": [col_b], "status": "reading"})).status_code == 200

    # Backslash (LIKE escape char) matches literally; family-only author (given=None) still matches
    r_bs = await a.get(f"{API}/papers/light", params={"q": "\\to\\"})
    assert r_bs.status_code == 200 and {x["id"] for x in r_bs.json()} == {p_match["id"], p_other_year["id"], p_lab["id"]}
    r_solo = await a.get(f"{API}/papers/light", params={"q": "solo"})
    assert [x["id"] for x in r_solo.json()] == [p_match["id"]]

    # Whitespace-only q and empty tag="" do not restrict results; whitespace-only tag="   " matches nothing
    for params in ({"q": "   "}, {"q": "\t\n"}, {"tag": ""}):
        r = await a.get(f"{API}/papers/light", params=params)
        assert r.status_code == 200 and r.headers["X-Total-Count"] == "3", params
    r_blank_tag = await a.get(f"{API}/papers/light", params={"tag": "   "})
    assert r_blank_tag.status_code == 200 and r_blank_tag.json() == [] and r_blank_tag.headers["X-Total-Count"] == "0"

    # Combined filters intersect and X-Total-Count reflects filtered count
    r_combo = await a.get(
        f"{API}/papers/light",
        params={
            "q": "routing",
            "tag": "NET",
            "collection_id": col_own,
            "year": 2024,
            "status": "reading",
            "workspace_id": ws_own,
            "limit": 1,
        },
    )
    assert r_combo.status_code == 200 and r_combo.headers["X-Total-Count"] == "1"
    assert [x["id"] for x in r_combo.json()] == [p_match["id"]]

    # Collection from another workspace (outsider's or another workspace of the same user) never matches across workspaces
    r_foreign_col = await a.get(f"{API}/papers/light", params={"collection_id": col_b})
    assert r_foreign_col.status_code == 200 and r_foreign_col.json() == [] and r_foreign_col.headers["X-Total-Count"] == "0"
    r_mismatch = await a.get(f"{API}/papers/light", params={"workspace_id": ws_own, "collection_id": col_lab})
    assert r_mismatch.status_code == 200 and r_mismatch.json() == [] and r_mismatch.headers["X-Total-Count"] == "0"

    # Multi-workspace scoping: omitted workspace_id spans all accessible workspaces; explicit workspace_id isolates one
    r_all = await a.get(f"{API}/papers/light")
    assert r_all.headers["X-Total-Count"] == "3"
    r_lab_only = await a.get(f"{API}/papers/light", params={"workspace_id": ws_lab})
    assert r_lab_only.headers["X-Total-Count"] == "1" and [x["id"] for x in r_lab_only.json()] == [p_lab["id"]]


# ================================================================ permissions: PAT scopes, CSRF, member removal
async def test_papers_pat_scope_matrix_and_unauthenticated(login, make_client, pat_client, resolver):
    _, owner = await login("a@example.com")
    p = await add_wishlist(owner, "Scoped paper")
    pid = p["id"]

    # Unauthenticated client -> 401 on every paper endpoint
    anon = make_client()
    for method, path, kw in (
        ("get", "/papers/light", {}),
        ("get", "/papers/lookup", {"params": {"query": "2405.12345"}}),
        ("post", "/papers/metadata-only", {"json": {"title": "x"}}),
        ("get", f"/papers/{pid}", {}),
        ("get", f"/papers/{pid}/chunks", {}),
        ("patch", f"/papers/{pid}", {"json": {"title": "y"}}),
        ("delete", f"/papers/{pid}", {}),
        ("post", f"/papers/{pid}/restore", {}),
        ("delete", f"/papers/{pid}/permanent", {}),
        ("get", "/papers/trash", {}),
        ("delete", "/papers/trash", {}),
    ):
        r = await getattr(anon, method)(f"{API}{path}", **kw)
        assert r.status_code == 401, (method, path, r.status_code)

    # write:papers-only PAT: refused (403) on read endpoints, allowed on write/trash-mutation endpoints
    wo = await pat_client(owner, ("write:papers",))
    for path, kw in (
        ("/papers/lookup", {"params": {"query": "2405.12345"}}),
        (f"/papers/{pid}", {}),
        (f"/papers/{pid}/file", {}),
        ("/papers/trash", {}),
    ):
        assert (await wo.get(f"{API}{path}", **kw)).status_code == 403, path
    assert (await wo.patch(f"{API}/papers/{pid}", json={"status": "reading"})).status_code == 200
    assert (await wo.delete(f"{API}/papers/{pid}")).status_code == 204
    assert (await wo.post(f"{API}/papers/{pid}/restore")).status_code == 200
    assert (await wo.delete(f"{API}/papers/{pid}")).status_code == 204
    assert (await wo.delete(f"{API}/papers/{pid}/permanent")).status_code == 204
    assert (await wo.delete(f"{API}/papers/trash")).status_code == 200

    # read:papers-only PAT: allowed on reads, refused (403) on delete and notes/append
    p2 = await add_wishlist(owner, "Readonly target")
    ro = await pat_client(owner, ("read:papers",))
    assert (await ro.get(f"{API}/papers/lookup", params={"query": "2405.12345"})).status_code == 200
    assert (await ro.get(f"{API}/papers/{p2['id']}")).status_code == 200
    assert (await ro.get(f"{API}/papers/{p2['id']}/chunks")).status_code == 200
    assert (await ro.delete(f"{API}/papers/{p2['id']}")).status_code == 403
    assert (await ro.post(f"{API}/papers/{p2['id']}/notes/append", json={"text": "no"})).status_code == 403

    # use:ai-only PAT: refused (403) on all paper read and write endpoints
    ai_only = await pat_client(owner, ("use:ai",))
    assert (await ai_only.get(f"{API}/papers/light")).status_code == 403
    assert (await ai_only.get(f"{API}/papers/lookup", params={"query": "2405.12345"})).status_code == 403
    assert (await ai_only.post(f"{API}/papers/metadata-only", json={"title": "no"})).status_code == 403
    assert (await ai_only.get(f"{API}/papers/{p2['id']}")).status_code == 403
    assert (await ai_only.patch(f"{API}/papers/{p2['id']}", json={"title": "no"})).status_code == 403
    assert (await ai_only.delete(f"{API}/papers/{p2['id']}")).status_code == 403


async def test_papers_cookie_csrf_enforced_on_unsafe_methods(login, make_client, resolver):
    _, a = await login("a@example.com")
    p = await add_wishlist(a, "CSRF target")
    pid = p["id"]

    # Copy session cookie to a client with a disallowed Origin
    bad_origin = make_client(origin="https://evil.example.net")
    bad_origin.cookies.update(a.cookies)

    # Safe methods succeed with session cookie even from another Origin
    assert (await bad_origin.get(f"{API}/papers/light")).status_code == 200
    assert (await bad_origin.get(f"{API}/papers/{pid}")).status_code == 200

    # Unsafe methods are rejected with 403 CSRF
    for method, path, kw in (
        ("post", "/papers/metadata-only", {"json": {"title": "Blocked"}}),
        ("patch", f"/papers/{pid}", {"json": {"title": "Blocked"}}),
        ("delete", f"/papers/{pid}", {}),
        ("post", f"/papers/{pid}/restore", {}),
        ("delete", f"/papers/{pid}/permanent", {}),
        ("delete", "/papers/trash", {}),
    ):
        r = await getattr(bad_origin, method)(f"{API}{path}", **kw)
        assert r.status_code == 403, (method, path, r.status_code)

    # Paper remains untouched
    assert (await a.get(f"{API}/papers/{pid}")).json()["title"] == "CSRF target"


async def test_removed_member_loses_detail_chunks_and_update_immediately(login, pat_client, resolver):
    _, owner = await login("o@example.com")
    member_user, member = await login("m@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await join_workspace(owner, member, ws, "m@example.com", "editor")

    p_lab = await add_wishlist(owner, "Shared Lab Paper", workspace_id=ws)
    p_own = await add_wishlist(member, "Member Personal Paper")
    member_pat = await pat_client(member, ("read:papers", "write:papers"))

    # Before removal: both session and PAT can read and edit the shared paper
    for c in (member, member_pat):
        assert (await c.get(f"{API}/papers/{p_lab['id']}")).status_code == 200
        assert (await c.get(f"{API}/papers/{p_lab['id']}/chunks")).status_code == 200
    assert (await member.patch(f"{API}/papers/{p_lab['id']}", json={"status": "reading"})).status_code == 200

    # Remove member from workspace
    assert (await owner.delete(f"{API}/workspaces/{ws}/members/{member_user.id}")).status_code == 204

    # Immediately after removal: both session and PAT get 404 on shared paper & workspace, and /light drops it
    for c in (member, member_pat):
        assert (await c.get(f"{API}/papers/{p_lab['id']}")).status_code == 404
        assert (await c.get(f"{API}/papers/{p_lab['id']}/chunks")).status_code == 404
        assert (await c.patch(f"{API}/papers/{p_lab['id']}", json={"title": "After removal"})).status_code == 404
        assert (await c.delete(f"{API}/papers/{p_lab['id']}")).status_code == 404
        assert (await c.post(f"{API}/papers/metadata-only", json={"title": "No", "workspace_id": ws})).status_code == 404
        assert (await c.get(f"{API}/papers/light", params={"workspace_id": ws})).status_code == 404
        assert [x["id"] for x in (await c.get(f"{API}/papers/light")).json()] == [p_own["id"]]


# ================================================================ /lookup & /metadata-only
async def test_lookup_query_length_and_whitespace_boundaries(login, resolver):
    _, c = await login("a@example.com")
    assert (await c.get(f"{API}/papers/lookup", params={"query": "a" * 500})).status_code == 200
    assert (await c.get(f"{API}/papers/lookup", params={"query": "a" * 501})).status_code == 422

    # Whitespace-only query passes Query(min_length=1), then resolver receives "" and rejects with ValueError -> 422
    resolver.error = ValueError("empty query")
    r = await c.get(f"{API}/papers/lookup", params={"query": "   "})
    assert r.status_code == 422 and resolver.calls[-1] == ""


async def test_metadata_only_exact_limits_and_workspace_boundaries(login, resolver):
    _, c = await login("a@example.com")
    lab = (await c.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]

    # Exact upper/lower limits accepted
    r_ok = await c.post(
        f"{API}/papers/metadata-only",
        json={
            "title": "T" * 1000,
            "venue": "V" * 500,
            "abstract": "A" * 50_000,
            "year": 1,
            "authors": [{"family": f"A{i}"} for i in range(500)],
        },
    )
    assert r_ok.status_code == 201, r_ok.text
    assert len(r_ok.json()["title"]) == 1000 and len(r_ok.json()["authors"]) == 500
    assert len(r_ok.json()["abstract"]) == 50_000

    r_y9999 = await c.post(f"{API}/papers/metadata-only", json={"title": "Year max", "year": 9999})
    assert r_y9999.status_code == 201 and r_y9999.json()["year"] == 9999

    # Over-limit and invalid inputs -> 422
    for bad in (
        {"title": "T" * 1001},
        {"title": "T", "venue": "V" * 501},
        {"title": "T", "abstract": "A" * 50_001},
        {"identifier": "2405.12345", "abstract": "A" * 50_001},
        {"title": "T", "year": 10000},
        {"title": "T", "authors": [{"family": f"A{i}"} for i in range(501)]},
        {"identifier": "10.1145/" + "a" * 500},
        {"identifier": "   "},
        {"identifier": "   ", "title": "   "},
        {"title": "Book type", "item_type": "book"},
        {"title": "Bad ws", "workspace_id": "not-a-uuid"},
    ):
        assert (await c.post(f"{API}/papers/metadata-only", json=bad)).status_code == 422, bad

    # Unknown workspace_id -> 404
    assert (await c.post(f"{API}/papers/metadata-only", json={"title": "Missing ws", "workspace_id": str(uuid.uuid4())})).status_code == 404

    # Identifier with item_type override + same identifier allowed in another workspace
    r_id = await c.post(f"{API}/papers/metadata-only", json={"identifier": "2405.12345", "item_type": "phdthesis"})
    assert r_id.status_code == 201 and r_id.json()["item_type"] == "phdthesis"
    r_lab = await c.post(f"{API}/papers/metadata-only", json={"identifier": "2405.12345", "workspace_id": lab})
    assert r_lab.status_code == 201 and r_lab.json()["id"] != r_id.json()["id"]

    # Resolver raising ValueError maps to 422
    resolver.error = ValueError("malformed identifier")
    r_val = await c.post(f"{API}/papers/metadata-only", json={"identifier": "2405.12345"})
    assert r_val.status_code == 422


async def test_metadata_only_abstract_handling(login, resolver):
    _, c = await login("a@example.com")

    # Title path: omitted -> None, non-empty -> saved, null -> None, empty string -> "" (matches PaperPatch/venue)
    p_omitted = await add_wishlist(c, "No abstract field")
    assert p_omitted["abstract"] is None

    p_text = await add_wishlist(c, "With abstract", abstract="Extracted summary.")
    assert p_text["abstract"] == "Extracted summary."

    p_null = await add_wishlist(c, "Null abstract", abstract=None)
    assert p_null["abstract"] is None

    p_empty = await add_wishlist(c, "Empty abstract", abstract="")
    assert p_empty["abstract"] == ""

    # Identifier path: upstream abstract wins when present
    r_upstream = await c.post(
        f"{API}/papers/metadata-only",
        json={"identifier": "2405.12345", "abstract": "Client summary"},
    )
    assert r_upstream.status_code == 201, r_upstream.text
    assert r_upstream.json()["abstract"] == "An abstract."

    # Identifier path: client abstract fills in when upstream has no abstract
    resolver.add(
        make_meta(identifier="10.1145/1000001", title="No upstream abstract").model_copy(update={"abstract": None})
    )
    r_fill = await c.post(
        f"{API}/papers/metadata-only",
        json={"identifier": "10.1145/1000001", "abstract": "Page abstract"},
    )
    assert r_fill.status_code == 201, r_fill.text
    assert r_fill.json()["abstract"] == "Page abstract"

    # Identifier path: empty/whitespace client abstract does not replace None with blank
    resolver.add(
        make_meta(identifier="10.1145/1000002", title="Blank client abstract").model_copy(update={"abstract": None})
    )
    r_blank = await c.post(
        f"{API}/papers/metadata-only",
        json={"identifier": "10.1145/1000002", "abstract": "   "},
    )
    assert r_blank.status_code == 201, r_blank.text
    assert r_blank.json()["abstract"] is None

    # Duplicate identifier still returns 409 and does not backfill the existing paper's empty abstract
    r_dup = await c.post(
        f"{API}/papers/metadata-only",
        json={"identifier": "10.1145/1000002", "abstract": "Late abstract"},
    )
    assert r_dup.status_code == 409
    assert (await c.get(f"{API}/papers/{r_blank.json()['id']}")).json()["abstract"] is None


async def test_metadata_only_rate_limit(login, resolver):
    _, c = await login("a@example.com")
    codes = [
        (await c.post(f"{API}/papers/metadata-only", json={"title": f"Rate paper {i}"})).status_code
        for i in range(31)
    ]
    assert codes[:30] == [201] * 30 and codes[30] == 429


# ================================================================ detail & chunks
async def test_detail_hides_sha256_without_pdf_and_sorts_tags_and_collections(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    p = await add_wishlist(c, "Detail edges", tags=["gamma", "Alpha", "beta"])
    c1 = (await c.post(f"{API}/collections", json={"workspace_id": ws, "name": "C1"})).json()["id"]
    c2 = (await c.post(f"{API}/collections", json={"workspace_id": ws, "name": "C2"})).json()["id"]
    c3 = (await c.post(f"{API}/collections", json={"workspace_id": ws, "name": "C3"})).json()["id"]
    assert (await c.patch(f"{API}/papers/{p['id']}", json={"collection_ids": [c3, c1, c2]})).status_code == 200

    # Even if file_sha256 is set in DB while has_pdf is False, detail hides it
    async with get_sessionmaker()() as db:
        await db.execute(update(Paper).where(Paper.id == uuid.UUID(p["id"])).values(file_sha256="a" * 64))
        await db.commit()

    detail = (await c.get(f"{API}/papers/{p['id']}")).json()
    assert detail["has_pdf"] is False and detail["file_sha256"] is None
    assert detail["collection_ids"] == sorted([c1, c2, c3])
    assert detail["tags"] == ["Alpha", "beta", "gamma"]

    light = (await c.get(f"{API}/papers/light")).json()[0]
    assert light["tags"] == ["Alpha", "beta", "gamma"]


async def test_chunks_exact_ten_page_window_and_viewer_access(login, resolver):
    _, owner = await login("o@example.com")
    _, viewer = await login("v@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await join_workspace(owner, viewer, ws, "v@example.com", "viewer")
    p = await add_wishlist(owner, "Chunked", workspace_id=ws)
    pid = p["id"]

    async with get_sessionmaker()() as db:
        for idx, page in enumerate((1, 10, 11)):
            db.add(PaperChunk(paper_id=uuid.UUID(pid), chunk_index=idx, page_number=page, text=f"page {page}", bboxes=[]))
        await db.commit()

    # Exact 10-page window (1..10) succeeds for viewer and excludes page 11
    r = await viewer.get(f"{API}/papers/{pid}/chunks", params={"page_from": 1, "page_to": 10})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["page_from"] == 1 and body["page_to"] == 10
    assert [ch["page_number"] for ch in body["chunks"]] == [1, 10]

    # Invalid page_to and malformed paper_id -> 422
    assert (await viewer.get(f"{API}/papers/{pid}/chunks", params={"page_to": 0})).status_code == 422
    assert (await viewer.get(f"{API}/papers/not-a-uuid/chunks")).status_code == 422


# ================================================================ PATCH update boundaries
async def test_patch_nullable_vs_non_nullable_and_empty_body(login, resolver):
    _, c = await login("a@example.com")
    p = await add_wishlist(c, "Original", authors=[{"family": "Doe", "given": "Jane"}], year=2024, venue="SOSP")
    pid = p["id"]
    r_init = await c.patch(
        f"{API}/papers/{pid}",
        json={"publisher": "ACM", "abstract": "Summary", "notes_md": "note", "tags": ["t1"]},
    )
    assert r_init.status_code == 200
    before = r_init.json()

    # Empty PATCH body is a no-op
    r_empty = await c.patch(f"{API}/papers/{pid}", json={})
    assert r_empty.status_code == 200
    after_empty = r_empty.json()
    for key in ("title", "authors", "year", "venue", "publisher", "abstract", "bibtex", "notes_md", "tags", "status"):
        assert after_empty[key] == before[key], key

    # Every non-nullable field explicitly set to null -> 422, leaving paper unchanged
    for field in ("title", "authors", "status", "item_type", "citekey", "notes_md", "tags", "collection_ids"):
        r = await c.patch(f"{API}/papers/{pid}", json={field: None})
        assert r.status_code == 422, (field, r.status_code, r.text)
    assert (await c.get(f"{API}/papers/{pid}")).json()["title"] == "Original"

    # Every nullable field can be cleared to null
    r_clear = await c.patch(f"{API}/papers/{pid}", json={"year": None, "venue": None, "publisher": None, "abstract": None})
    assert r_clear.status_code == 200
    cleared = r_clear.json()
    assert cleared["year"] is None and cleared["venue"] is None
    assert cleared["publisher"] is None and cleared["abstract"] is None


async def test_patch_exact_field_limits_and_citekey_rules(login, resolver):
    _, c = await login("a@example.com")
    p = await add_wishlist(c, "Limits")
    pid = p["id"]

    # Exact max limits accepted
    r_ok = await c.patch(
        f"{API}/papers/{pid}",
        json={
            "title": "T" * 1000,
            "venue": "V" * 500,
            "publisher": "P" * 500,
            "abstract": "A" * 50_000,
            "year": 1,
            "citekey": "k" * 100,
            "authors": [{"family": "F" * 200, "given": "G" * 200}] + [{"family": f"A{i}"} for i in range(499)],
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    assert len(r_ok.json()["authors"]) == 500 and r_ok.json()["citekey"] == "k" * 100

    # Min valid citekey (1 char) and max valid year (9999)
    r_min = await c.patch(f"{API}/papers/{pid}", json={"citekey": "a", "year": 9999})
    assert r_min.status_code == 200 and r_min.json()["citekey"] == "a" and r_min.json()["year"] == 9999

    # Over-limit / invalid fields -> 422
    for bad in (
        {"title": "T" * 1001},
        {"venue": "V" * 501},
        {"publisher": "P" * 501},
        {"abstract": "A" * 50_001},
        {"authors": [{"family": f"A{i}"} for i in range(501)]},
        {"authors": [{"family": "F" * 201}]},
        {"authors": [{"family": "Smith", "given": "G" * 201}]},
        {"citekey": ""},
        {"citekey": "k" * 101},
        {"citekey": "a/b"},
        {"citekey": "a@b"},
        {"citekey": "a{b}"},
        {"citekey": f"a{NUL}b"},
        {"citekey": "日本語"},
        {"item_type": "book"},
    ):
        assert (await c.patch(f"{API}/papers/{pid}", json=bad)).status_code == 422, bad

    # Missing / malformed paper_id on PATCH
    assert (await c.patch(f"{API}/papers/{uuid.uuid4()}", json={"title": "x"})).status_code == 404
    assert (await c.patch(f"{API}/papers/not-a-uuid", json={"title": "x"})).status_code == 422


async def test_patch_bibtex_regeneration_and_file_path_stability(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    lab = (await c.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]

    # Upload a paper so it has a real relative_file_path
    r_up = await c.post(
        f"{API}/papers/upload",
        files={"file": ("p.pdf", make_pdf(["arXiv:2405.12345v1 [cs.NI]"]), "application/pdf")},
    )
    assert r_up.status_code == 201, r_up.text
    p = r_up.json()
    pid = p["id"]
    orig_path = p["relative_file_path"]
    assert orig_path is not None

    # Set a custom sentinel bibtex directly in DB to verify non-bib PATCH does not touch it
    sentinel_bib = "@article{custom_kept, title={Do Not Touch}}"
    async with get_sessionmaker()() as db:
        await db.execute(update(Paper).where(Paper.id == uuid.UUID(pid)).values(bibtex=sentinel_bib))
        await db.commit()

    r_non_bib = await c.patch(
        f"{API}/papers/{pid}",
        json={"status": "read", "abstract": "New abstract", "notes_md": "My note", "tags": ["t1"]},
    )
    assert r_non_bib.status_code == 200
    assert r_non_bib.json()["bibtex"] == sentinel_bib

    # Patching a bibliographic field regenerates bibtex, while keeping relative_file_path and PDF file unchanged
    r_bib = await c.patch(f"{API}/papers/{pid}", json={"title": "Renamed Title", "publisher": "IEEE", "citekey": "shared_key"})
    assert r_bib.status_code == 200
    d = r_bib.json()
    assert d["bibtex"] != sentinel_bib and "Renamed Title" in d["bibtex"] and "shared_key" in d["bibtex"]
    assert d["relative_file_path"] == orig_path
    assert (storage.library / orig_path).is_file()

    # Same citekey in another workspace is allowed
    p_lab = await add_wishlist(c, "Lab paper", workspace_id=lab)
    r_same_key = await c.patch(f"{API}/papers/{p_lab['id']}", json={"citekey": "shared_key"})
    assert r_same_key.status_code == 200 and r_same_key.json()["citekey"] == "shared_key"


# ================================================================ delete / update conflicts & concurrency
async def test_delete_patch_restore_and_purge_state_conflicts(login, resolver):
    _, c = await login("a@example.com")
    p = await add_wishlist(c, "Lifecycle target")
    pid = p["id"]

    # Soft-delete -> subsequent mutations/reads on active path return 404
    assert (await c.delete(f"{API}/papers/{pid}")).status_code == 204
    assert (await c.delete(f"{API}/papers/{pid}")).status_code == 404
    assert (await c.patch(f"{API}/papers/{pid}", json={"title": "Stale"})).status_code == 404
    assert (await c.get(f"{API}/papers/{pid}")).status_code == 404
    assert (await c.get(f"{API}/papers/{pid}/chunks")).status_code == 404
    assert (await c.post(f"{API}/papers/{pid}/notes/append", json={"text": "stale"})).status_code == 404

    # Permanent delete -> second permanent delete / restore return 404; empty trash sees 0
    assert (await c.delete(f"{API}/papers/{pid}/permanent")).status_code == 204
    assert (await c.delete(f"{API}/papers/{pid}/permanent")).status_code == 404
    assert (await c.post(f"{API}/papers/{pid}/restore")).status_code == 404
    assert (await c.delete(f"{API}/papers/trash")).json() == {"deleted": 0}


async def test_concurrent_citekey_patch_and_delete_races_never_500(login, make_client, resolver):
    _, c1 = await login("a@example.com")
    c2 = make_client()
    c2.cookies.update(c1.cookies)

    # Concurrent citekey collision on two papers in the same workspace: exactly one 200 and one 409
    p1 = await add_wishlist(c1, "Race One")
    p2 = await add_wishlist(c1, "Race Two")
    r1, r2 = await asyncio.gather(
        c1.patch(f"{API}/papers/{p1['id']}", json={"citekey": "race_key"}),
        c2.patch(f"{API}/papers/{p2['id']}", json={"citekey": "race_key"}),
    )
    assert sorted([r1.status_code, r2.status_code]) == [200, 409]

    # Concurrent double soft-delete: never 500, paper ends up in trash
    p3 = await add_wishlist(c1, "Double Delete")
    d1, d2 = await asyncio.gather(
        c1.delete(f"{API}/papers/{p3['id']}"),
        c2.delete(f"{API}/papers/{p3['id']}"),
    )
    assert {d1.status_code, d2.status_code} <= {204, 404} and 204 in (d1.status_code, d2.status_code)
    assert (await c1.get(f"{API}/papers/{p3['id']}")).status_code == 404
    assert any(x["id"] == p3["id"] for x in (await c1.get(f"{API}/papers/trash")).json())

    # Concurrent soft-delete vs patch: neither 500, paper ends up in trash
    p4 = await add_wishlist(c1, "Delete vs Patch")
    rd, rp = await asyncio.gather(
        c1.delete(f"{API}/papers/{p4['id']}"),
        c2.patch(f"{API}/papers/{p4['id']}", json={"title": "Racing Edit"}),
    )
    assert rd.status_code == 204
    assert rp.status_code in (200, 404)
    assert (await c1.get(f"{API}/papers/{p4['id']}")).status_code == 404


async def test_list_papers_light_isolated_filter(client: AsyncClient) -> None:
    """isolated=true returns only papers with no related links, no tags, and no collections."""
    await signup(client, "isolated@example.com")
    isolated = await add_wishlist(client, "Isolated Paper")
    tagged = await add_wishlist(client, "Tagged Paper")
    collected = await add_wishlist(client, "Collected Paper")
    linked_a = await add_wishlist(client, "Linked A")
    linked_b = await add_wishlist(client, "Linked B")

    assert (await client.patch(f"{API}/papers/{tagged['id']}", json={"tags": ["topic"]})).status_code == 200
    col = await client.post(f"{API}/collections", json={"workspace_id": isolated["workspace_id"], "name": "Reading"})
    assert col.status_code == 201
    assert (
        await client.post(f"{API}/collections/{col.json()['id']}/papers", json={"paper_id": collected["id"]})
    ).status_code in (200, 201, 204)
    assert (
        await client.post(f"{API}/papers/{linked_a['id']}/related", json={"related_paper_id": linked_b["id"]})
    ).status_code in (200, 201)

    res_isolated = await client.get(f"{API}/papers/light", params={"isolated": "true"})
    assert res_isolated.status_code == 200
    assert [p["id"] for p in res_isolated.json()] == [isolated["id"]]
    assert res_isolated.headers["X-Total-Count"] == "1"

    res_all = await client.get(f"{API}/papers/light", params={"isolated": "false"})
    assert res_all.status_code == 200
    assert len(res_all.json()) == 5
