"""Additional boundary tests for duplicate detection and merge (specs/duplicate-merge.md).

Covers non-overlapping edges beyond test_duplicates.py and test_trash_duplicates_boundaries.py:
- Service/unit: DOI/arXiv URL & prefix normalization, legacy arXiv IDs, non-ID rejection,
  CJK/combining/casefold/control-char title normalization, empty/single/multi-reason grouping,
  ISBN identifier non-matching, and citation-rewriting preservation.
- Auth / RBAC / CSRF: anonymous, logged-out, deactivated, revoked/expired PATs, full PAT scope
  matrix (including write-only PAT on merge and Bearer-over-cookie precedence), CSRF Origin
  checks, non-member system-admin, pending invitation, editor->viewer demotion, and member removal.
- Input validation & workspace boundaries: malformed/NUL/unknown/uppercase UUIDs, deleted
  workspace, personal default isolation, same-ID case insensitivity, cross-workspace asymmetric
  roles, and unsupported HTTP methods.
- Listing details: stale file_sha256 hiding when has_pdf=False, annotation_count/notes_length/tags,
  equal created_at deterministic id tie-breaking, and book/ISBN items.
- Rate limiting: 30/min budget, Retry-After on 429, session+PAT sharing, per-user isolation, and
  422/404 pre-checks not consuming budget.
- Merge semantics, files, webhooks, privacy & concurrency: exact 500,000 / 500,001 notes boundary
  and substring dedup, all FILL_FIELDS & BibTeX preservation when unfilled, full STATUS_RANK chain,
  stale primary chunks, same-hash different-path orphan cleanup, null-hash conflict, trashed paper
  protecting shared file, traversal path safety, multi-user chat/citation rewriting, 3-way
  sequential merge, webhook emission per PDF outcome, log privacy, concurrent opposite-order
  merges (no deadlock), and hard-delete race.

Attachments (EPUB / web snapshots) of a merged duplicate are deliberately not covered here:
their handling is still pending a maintainer decision (specs/duplicate-merge.md).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, update

from app.db.session import get_sessionmaker
from app.models import Annotation, IdentifierType, Paper, User, Workspace
from app.models.annotation import AnnotationKind
from app.models.api_key import ApiKey
from app.models.chat import ChatConversation, ChatMessage, ChatRole
from app.models.chunk import PaperChunk
from app.models.collection import Collection, paper_collections
from app.models.paper import IndexStatus, ItemType, PaperStatus
from app.models.webhook import Webhook
from app.services import duplicates as dup_svc
from app.services.duplicates import (
    MAX_NOTES_CHARS,
    NOTES_SEPARATOR,
    _id_key,
    _keys,
    _rewrite_citation,
    _Row,
    _title_key,
    group_duplicates,
    normalize_title,
)
from tests.helpers import join_workspace

API = "/api/v1"
TITLE = "Scalable BGP Routing in Clos Fabrics"


def _row(**kw) -> _Row:
    base = dict(
        id=uuid.uuid4(),
        identifier="BF-x",
        identifier_type=IdentifierType.internal,
        doi=None,
        arxiv_id=None,
        title="t",
        year=None,
        has_pdf=False,
        file_sha256=None,
    )
    base.update(kw)
    return _Row(**base)


async def _personal_ws(c) -> str:
    return next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


async def _paper(workspace_id, **kw) -> uuid.UUID:
    fields = {
        "identifier": f"BF-{uuid.uuid4().hex[:10]}",
        "identifier_type": IdentifierType.internal,
        "title": TITLE,
        "year": 2024,
    }
    fields.update(kw)
    async with get_sessionmaker()() as db:
        p = Paper(workspace_id=uuid.UUID(str(workspace_id)), **fields)
        db.add(p)
        await db.commit()
        return p.id


def _pdf(storage, name: str, data: bytes) -> dict:
    rel = f"2024/{name}.pdf"
    path = storage.library / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {
        "has_pdf": True,
        "relative_file_path": rel,
        "file_sha256": hashlib.sha256(data).hexdigest(),
        "file_size": len(data),
        "page_count": 3,
        "index_status": IndexStatus.ready,
    }


async def _merge(c, primary, duplicate, **kw):
    return await c.post(
        f"{API}/papers/merge", json={"primary_id": str(primary), "duplicate_id": str(duplicate), **kw}
    )


async def _new_pat(c, scopes=("read:papers",)) -> tuple[str, str]:
    r = await c.post(f"{API}/tokens", json={"name": "dup-boundary", "scopes": list(scopes), "expires_in_days": 1})
    assert r.status_code == 201, r.text
    return r.json()["id"], r.json()["token"]


def _bearer(make_client, token: str, origin: str | None = None):
    c = make_client(origin=origin)
    c.headers["Authorization"] = f"Bearer {token}"
    return c


# ================================================================== service / unit boundaries (no DB)


def test_id_key_prefixes_trailing_punctuation_legacy_arxiv_and_non_ids():
    # DOI prefixes, URLs, case and trailing punctuation all collapse to the same key.
    for raw in (
        "10.1145/3651890",
        "DOI:10.1145/3651890.",
        "doi: 10.1145/3651890;",
        "https://doi.org/10.1145/3651890)",
        "http://dx.doi.org/10.1145/3651890,",
        "  https://www.doi.org/10.1145/3651890]  ",
    ):
        assert _id_key(raw) == ("doi", "10.1145/3651890"), raw

    # Modern arXiv prefixes, URLs, versions and arXiv DOIs collapse to the same arXiv key.
    for raw in (
        "2405.12345",
        "2405.12345v1",
        "arXiv:2405.12345v4",
        "https://arxiv.org/abs/2405.12345v2",
        "https://arxiv.org/pdf/2405.12345.pdf",
        "10.48550/arXiv.2405.12345",
        "https://doi.org/10.48550/ARXIV.2405.12345v3",
    ):
        assert _id_key(raw) == ("arxiv", "2405.12345"), raw

    # Legacy arXiv IDs (subject-class/YYMMNNN) are normalized case-insensitively without version.
    assert _id_key("cs/0601001v1") == ("arxiv", "cs/0601001")
    assert _id_key("CS/0601001") == ("arxiv", "cs/0601001")
    assert _id_key("hep-th/9901001v2") == ("arxiv", "hep-th/9901001")
    assert _id_key("10.48550/arXiv.hep-th/9901001") == ("arxiv", "hep-th/9901001")

    # Non-DOI / non-arXiv strings produce no key.
    for raw in (
        None,
        "",
        "   ",
        "S0142061525003874",
        "BF-1234567890",
        "9780131103627",
        "Just a plain paper title",
        "https://example.com/10.1145/3651890",
    ):
        assert _id_key(raw) is None, raw


def test_normalize_title_and_title_key_unicode_cjk_and_control_chars():
    # Combining marks (NFD) vs precomposed (NFC) normalize identically under NFKC.
    assert normalize_title("Cafe\u0301 Routing in Clos Fabrics") == normalize_title("Caf\u00e9 Routing in Clos Fabrics")
    # Casefold handles German sharp s.
    assert normalize_title("Stra\u00dfe Network Topology Study") == normalize_title("STRASSE Network Topology Study")
    # Control characters and NUL act as separators rather than crashing.
    assert normalize_title("Scalable\x00BGP\tRouting\nFabrics") == "scalable bgp routing fabrics"

    # CJK titles without spaces rely on the 20-char threshold.
    cjk_20 = "\u5206\u6563\u30b7\u30b9\u30c6\u30e0\u306b\u304a\u3051\u308b\u9ad8\u901f\u7d4c\u8def\u5236\u5fa1\u624b\u6cd5\u306e\u7814"
    assert len(cjk_20) == 20
    assert _title_key(cjk_20, 2024) == f"2024:{cjk_20}"
    assert _title_key(cjk_20[:-1], 2024) is None

    # year=0 is a non-None int (falsy check must not discard it), whereas year=None is rejected.
    assert _title_key("a b c d", 0) == "0:a b c d"
    assert _title_key("a b c d", None) is None


def test_keys_and_group_duplicates_edge_cases():
    assert group_duplicates([]) == []
    single = _row(
        identifier="10.1145/same",
        identifier_type=IdentifierType.doi,
        doi="https://doi.org/10.1145/SAME.",
        arxiv_id="2405.12345",
        title="Scalable BGP Routing in Clos Fabrics",
        year=2024,
        has_pdf=True,
        file_sha256="aa" * 32,
    )
    # Duplicate keys on the same paper are deduplicated and never produce a 1-paper group.
    assert len(_keys(single)) == len(set(_keys(single)))
    assert group_duplicates([single]) == []

    # ISBN identifier_type does not treat identifier as DOI/arXiv.
    isbn_row = _row(identifier="10.1145/not-a-doi", identifier_type=IdentifierType.isbn)
    doi_row = _row(identifier="10.1145/not-a-doi", identifier_type=IdentifierType.doi)
    assert group_duplicates([isbn_row, doi_row]) == []

    # All four reasons shared across a 3-paper group appear once each in canonical REASON_ORDER.
    p1 = _row(
        doi="10.1145/all",
        arxiv_id="2405.11111",
        title="Scalable BGP Routing in Clos Fabrics",
        year=2024,
        has_pdf=True,
        file_sha256="ab" * 32,
    )
    p2 = _row(
        doi="10.1145/ALL",
        arxiv_id="2405.11111v2",
        title="scalable bgp routing in clos fabrics!",
        year=2024,
        has_pdf=True,
        file_sha256="AB" * 32,
    )
    p3 = _row(
        doi="10.1145/all",
        arxiv_id="2405.11111v3",
        title="Scalable BGP Routing in Clos Fabrics",
        year=2024,
        has_pdf=True,
        file_sha256="ab" * 32,
    )
    assert group_duplicates([p1, p2, p3]) == [([p1.id, p2.id, p3.id], ["doi", "arxiv", "file", "title_year"])]

    # _rewrite_citation rewrites only matching paper_id dicts and leaves everything else intact.
    assert _rewrite_citation({"ref": 1, "paper_id": "old", "page": 4}, "old", "new") == {
        "ref": 1,
        "paper_id": "new",
        "page": 4,
    }
    assert _rewrite_citation({"ref": 2, "paper_id": "other"}, "old", "new") == {"ref": 2, "paper_id": "other"}
    assert _rewrite_citation({"ref": 3}, "old", "new") == {"ref": 3}
    assert _rewrite_citation("not-a-dict", "old", "new") == "not-a-dict"


# ================================================================== auth / PAT / CSRF / RBAC


async def test_unauthenticated_logged_out_deactivated_and_revoked_expired_pats(login, make_client):
    user, c = await login("a@example.com")
    ws = await _personal_ws(c)
    p1 = await _paper(ws, doi="10.1145/auth-edge")
    p2 = await _paper(ws, doi="10.1145/auth-edge")
    payload = {"primary_id": str(p1), "duplicate_id": str(p2)}

    # Anonymous client -> 401 on both endpoints.
    anon = make_client()
    assert (await anon.get(f"{API}/papers/duplicates")).status_code == 401
    assert (await anon.post(f"{API}/papers/merge", json=payload)).status_code == 401

    # Revoked PAT -> 401 on both endpoints.
    revoked_id, revoked_tok = await _new_pat(c, scopes=("read:papers", "write:papers"))
    assert (await c.delete(f"{API}/tokens/{revoked_id}")).status_code == 204
    revoked_c = _bearer(make_client, revoked_tok)
    assert (await revoked_c.get(f"{API}/papers/duplicates")).status_code == 401
    assert (await revoked_c.post(f"{API}/papers/merge", json=payload)).status_code == 401

    # Expired PAT -> 401 on both endpoints.
    expired_id, expired_tok = await _new_pat(c, scopes=("read:papers", "write:papers"))
    async with get_sessionmaker()() as db:
        await db.execute(
            update(ApiKey).where(ApiKey.id == uuid.UUID(expired_id)).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await db.commit()
    expired_c = _bearer(make_client, expired_tok)
    assert (await expired_c.get(f"{API}/papers/duplicates")).status_code == 401
    assert (await expired_c.post(f"{API}/papers/merge", json=payload)).status_code == 401

    # Active PAT created before deactivation + logged-out session.
    _, active_tok = await _new_pat(c, scopes=("read:papers", "write:papers"))
    active_pat = _bearer(make_client, active_tok)

    # Deactivate user -> both session cookie and active PAT get 401.
    async with get_sessionmaker()() as db:
        await db.execute(update(User).where(User.id == user.id).values(is_active=False))
        await db.commit()
    assert (await c.get(f"{API}/papers/duplicates")).status_code == 401
    assert (await c.post(f"{API}/papers/merge", json=payload)).status_code == 401
    assert (await active_pat.get(f"{API}/papers/duplicates")).status_code == 401
    assert (await active_pat.post(f"{API}/papers/merge", json=payload)).status_code == 401

    # Reactivate, then log out -> session cookie gets 401.
    async with get_sessionmaker()() as db:
        await db.execute(update(User).where(User.id == user.id).values(is_active=True))
        await db.commit()
    assert (await c.post(f"{API}/auth/logout")).status_code == 204
    assert (await c.get(f"{API}/papers/duplicates")).status_code == 401
    assert (await c.post(f"{API}/papers/merge", json=payload)).status_code == 401


async def test_pat_scope_matrix_and_bearer_precedence(login, make_client):
    _, c = await login("a@example.com")
    ws = await _personal_ws(c)
    p1 = await _paper(ws, doi="10.1145/pat-matrix")
    p2 = await _paper(ws, doi="10.1145/pat-matrix")
    payload = {"primary_id": str(p1), "duplicate_id": str(p2)}

    _, ro_tok = await _new_pat(c, scopes=("read:papers",))
    _, wo_tok = await _new_pat(c, scopes=("write:papers",))
    _, ai_tok = await _new_pat(c, scopes=("use:ai",))
    ro, wo, ai = _bearer(make_client, ro_tok), _bearer(make_client, wo_tok), _bearer(make_client, ai_tok)

    # read:papers allows list, denies merge.
    r = await ro.get(f"{API}/papers/duplicates")
    assert r.status_code == 200 and len(r.json()["groups"]) == 1
    assert (await ro.post(f"{API}/papers/merge", json=payload)).status_code == 403

    # use:ai denies both.
    assert (await ai.get(f"{API}/papers/duplicates")).status_code == 403
    assert (await ai.post(f"{API}/papers/merge", json=payload)).status_code == 403

    # write:papers-only denies list (403) but allows merge (200).
    assert (await wo.get(f"{API}/papers/duplicates")).status_code == 403

    # Bearer takes precedence over a valid session cookie on the same client.
    bogus_tok = "bf_" + "pat_" + "0" * 32
    r = await c.post(f"{API}/papers/merge", json=payload, headers={"Authorization": f"Bearer {ro_tok}"})
    assert r.status_code == 403
    r = await c.get(f"{API}/papers/duplicates", headers={"Authorization": f"Bearer {bogus_tok}"})
    assert r.status_code == 401

    # Now execute the merge using write:papers-only PAT.
    r = await wo.post(f"{API}/papers/merge", json=payload)
    assert r.status_code == 200, r.text
    assert r.json()["merged_id"] == str(p2)


async def test_csrf_origin_enforcement_on_merge_and_exemptions(login, make_client):
    _, c = await login("a@example.com")
    ws = await _personal_ws(c)
    p1 = await _paper(ws, doi="10.1145/csrf-dup")
    p2 = await _paper(ws, doi="10.1145/csrf-dup")
    payload = {"primary_id": str(p1), "duplicate_id": str(p2)}

    # Copy session cookie onto a client with no Origin and one with a foreign Origin.
    cookie_jar = c.cookies
    no_origin = make_client(origin=None)
    no_origin.cookies.update(cookie_jar)
    foreign_origin = make_client(origin="https://evil.example")
    foreign_origin.cookies.update(cookie_jar)

    # Safe GET is allowed regardless of Origin.
    assert (await foreign_origin.get(f"{API}/papers/duplicates")).status_code == 200

    # Unsafe POST with session cookie requires an allowed Origin.
    assert (await no_origin.post(f"{API}/papers/merge", json=payload)).status_code == 403
    assert (await foreign_origin.post(f"{API}/papers/merge", json=payload)).status_code == 403

    # PAT is CSRF-exempt even with a foreign Origin.
    _, wo_tok = await _new_pat(c, scopes=("write:papers",))
    pat_foreign = _bearer(make_client, wo_tok, origin="https://evil.example")
    assert (await pat_foreign.post(f"{API}/papers/merge", json=payload)).status_code == 200


async def test_system_admin_non_member_pending_invite_demotion_and_removal(create_user, login, make_client):
    _, owner = await login("owner@example.com")
    editor_user, editor = await login("editor@example.com")
    _, invitee = await login("invitee@example.com")

    # System admin who is NOT a member of owner's workspace.
    await create_user("sysadmin@example.com", admin=True)
    sysadmin = make_client()
    assert (
        await sysadmin.post(f"{API}/auth/login", json={"email": "sysadmin@example.com", "password": "correct-horse-battery"})
    ).status_code == 200

    ws = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await join_workspace(owner, editor, ws, "editor@example.com", "editor")
    # Invite invitee without accepting.
    inv = await owner.post(f"{API}/workspaces/{ws}/members", json={"email": "invitee@example.com", "role": "editor"})
    assert inv.status_code == 202, inv.text

    p1 = await _paper(ws, doi="10.1145/rbac-edge")
    p2 = await _paper(ws, doi="10.1145/rbac-edge")
    payload = {"primary_id": str(p1), "duplicate_id": str(p2)}

    # Non-member system admin and pending invitee both get 404 (never 403 or 200).
    for actor in (sysadmin, invitee):
        assert (await actor.get(f"{API}/papers/duplicates", params={"workspace_id": ws})).status_code == 404
        assert (await actor.post(f"{API}/papers/merge", json=payload)).status_code == 404

    # Demote editor -> viewer: listing stays 200, merge immediately becomes 404.
    r = await owner.patch(f"{API}/workspaces/{ws}/members/{editor_user.id}", json={"role": "viewer"})
    assert r.status_code == 200, r.text
    assert (await editor.get(f"{API}/papers/duplicates", params={"workspace_id": ws})).status_code == 200
    assert (await editor.post(f"{API}/papers/merge", json=payload)).status_code == 404

    # Remove member completely: both listing and merge immediately become 404.
    r = await owner.delete(f"{API}/workspaces/{ws}/members/{editor_user.id}")
    assert r.status_code == 204, r.text
    assert (await editor.get(f"{API}/papers/duplicates", params={"workspace_id": ws})).status_code == 404
    assert (await editor.post(f"{API}/papers/merge", json=payload)).status_code == 404


# ================================================================== validation / workspace / methods


async def test_list_duplicates_query_validation_and_workspace_boundaries(login):
    _, c = await login("a@example.com")
    personal = await _personal_ws(c)
    lab = (await c.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await _paper(lab, doi="10.1145/only-in-lab")
    await _paper(lab, doi="10.1145/only-in-lab")

    # Default omits workspace_id -> returns personal workspace only, not shared lab duplicates.
    r = await c.get(f"{API}/papers/duplicates")
    assert r.status_code == 200
    assert r.json()["workspace_id"] == personal and r.json()["groups"] == []

    # Uppercase UUID is accepted and normalized.
    r = await c.get(f"{API}/papers/duplicates", params={"workspace_id": lab.upper()})
    assert r.status_code == 200
    assert r.json()["workspace_id"] == lab and len(r.json()["groups"]) == 1

    # Malformed / empty / NUL workspace_id -> 422; unknown UUID -> 404.
    for bad in ("not-a-uuid", "", f"{lab}\x00", "\x00"):
        assert (await c.get(f"{API}/papers/duplicates", params={"workspace_id": bad})).status_code == 422, repr(bad)
    assert (await c.get(f"{API}/papers/duplicates", params={"workspace_id": str(uuid.uuid4())})).status_code == 404

    # Deleted workspace -> 404.
    async with get_sessionmaker()() as db:
        await db.execute(delete(Workspace).where(Workspace.id == uuid.UUID(lab)))
        await db.commit()
    assert (await c.get(f"{API}/papers/duplicates", params={"workspace_id": lab})).status_code == 404


async def test_merge_input_validation_nul_uppercase_and_asymmetric_roles(login):
    _, owner = await login("o@example.com")
    _, member = await login("m@example.com")
    _, outsider = await login("x@example.com")

    ws_view = (await owner.post(f"{API}/workspaces", json={"name": "ViewWS"})).json()["id"]
    ws_edit = (await owner.post(f"{API}/workspaces", json={"name": "EditWS"})).json()["id"]
    await join_workspace(owner, member, ws_view, "m@example.com", "viewer")
    await join_workspace(owner, member, ws_edit, "m@example.com", "editor")

    p_view = await _paper(ws_view, doi="10.1145/asym")
    p_edit1 = await _paper(ws_edit, doi="10.1145/asym")
    p_edit2 = await _paper(ws_edit, doi="10.1145/asym")
    p_foreign = await _paper(await _personal_ws(outsider), doi="10.1145/asym")

    # Malformed bodies, missing primary_id, null values, NUL in UUID, and invalid JSON -> 422.
    for body in (
        {},
        {"duplicate_id": str(p_edit1)},
        {"primary_id": None, "duplicate_id": str(p_edit1)},
        {"primary_id": str(p_edit1), "duplicate_id": None},
        {"primary_id": f"{p_edit1}\x00", "duplicate_id": str(p_edit2)},
        {"primary_id": str(p_edit1), "duplicate_id": f"{p_edit2}\x00"},
    ):
        assert (await member.post(f"{API}/papers/merge", json=body)).status_code == 422, body
    r = await member.post(f"{API}/papers/merge", content=b"{not-json", headers={"Content-Type": "application/json"})
    assert r.status_code == 422

    # Same unknown UUID -> 422 (checked before DB lookup).
    ghost = str(uuid.uuid4())
    assert (await _merge(member, ghost, ghost)).status_code == 422
    # Same UUID differing only by hex case -> 422.
    assert (await _merge(member, str(p_edit1).upper(), str(p_edit1).lower())).status_code == 422

    # Cross-workspace with viewer role on either side -> 404 (not 422, must not confirm existence).
    assert (await _merge(member, p_edit1, p_view)).status_code == 404
    assert (await _merge(member, p_view, p_edit1)).status_code == 404
    # Foreign primary + own duplicate -> 404 (reverse of existing test).
    assert (await _merge(member, p_foreign, p_edit1)).status_code == 404

    # Unsupported methods never 500.
    assert (await member.post(f"{API}/papers/duplicates")).status_code == 405
    assert (await member.put(f"{API}/papers/duplicates")).status_code == 405
    assert (await member.get(f"{API}/papers/merge")).status_code in (405, 422)
    assert (await member.delete(f"{API}/papers/merge")).status_code in (405, 422)

    # Uppercase UUIDs succeed for a valid merge.
    r = await _merge(member, str(p_edit1).upper(), str(p_edit2).upper())
    assert r.status_code == 200, r.text
    assert r.json()["paper"]["id"] == str(p_edit1) and r.json()["merged_id"] == str(p_edit2)


# ================================================================== listing details


async def test_list_duplicates_hides_stale_sha256_orders_ties_and_includes_books(login):
    user, c = await login("a@example.com")
    ws = await _personal_ws(c)

    # Two papers with identical created_at and stale file_sha256 on has_pdf=False.
    p1 = await _paper(
        ws,
        doi="10.1145/detail-check",
        has_pdf=False,
        file_sha256="ff" * 32,
        notes_md="hello",
        authors=[{"family": "Ada", "given": "Lovelace"}],
    )
    p2 = await _paper(ws, doi="10.1145/detail-check", has_pdf=False, notes_md="")
    assert (await c.patch(f"{API}/papers/{p1}", json={"tags": ["Zeta", "alpha"]})).status_code == 200

    same_ts = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    async with get_sessionmaker()() as db:
        await db.execute(update(Paper).where(Paper.id.in_([p1, p2])).values(created_at=same_ts))
        db.add(Annotation(paper_id=p1, user_id=user.id, kind=AnnotationKind.highlight, page_number=1, position={"x": 1}))
        db.add(Annotation(paper_id=p1, user_id=user.id, kind=AnnotationKind.area, page_number=1, position={}))
        await db.commit()

    # Two books with ISBN identifiers sharing title + year are grouped by title_year only.
    b1 = await _paper(
        ws,
        identifier="9780131103627",
        identifier_type=IdentifierType.isbn,
        item_type=ItemType.book,
        title="The C Programming Language Second Edition",
        year=1988,
    )
    b2 = await _paper(
        ws,
        identifier="9780131103702",
        identifier_type=IdentifierType.isbn,
        item_type=ItemType.book,
        title="the c programming language second edition",
        year=1988,
    )

    groups = (await c.get(f"{API}/papers/duplicates")).json()["groups"]
    by_ids = {frozenset(p["id"] for p in g["papers"]): g for g in groups}

    doi_group = by_ids[frozenset({str(p1), str(p2)})]
    assert [p["id"] for p in doi_group["papers"]] == sorted([str(p1), str(p2)])
    by_id = {p["id"]: p for p in doi_group["papers"]}
    assert by_id[str(p1)]["file_sha256"] is None  # hidden when has_pdf=False
    assert by_id[str(p1)]["annotation_count"] == 2
    assert by_id[str(p1)]["notes_length"] == 5
    assert by_id[str(p1)]["tags"] == ["alpha", "Zeta"]
    assert by_id[str(p2)]["annotation_count"] == 0 and by_id[str(p2)]["notes_length"] == 0

    book_group = by_ids[frozenset({str(b1), str(b2)})]
    assert book_group["reasons"] == ["title_year"]


# ================================================================== rate limiting


async def test_merge_rate_limit_budget_sharing_isolation_and_prechecks(login, make_client, storage):
    _, a = await login("a@example.com")
    _, b = await login("b@example.com")
    ws_a, ws_b = await _personal_ws(a), await _personal_ws(b)

    # Conflicting PDFs hit 409 after the rate limiter, so we can exhaust the 30/min budget cleanly.
    p1 = await _paper(ws_a, **_pdf(storage, "rl_p", b"%PDF-1.4 rl-p"))
    p2 = await _paper(ws_a, **_pdf(storage, "rl_d", b"%PDF-1.4 rl-d"))

    # Pre-check failures (422 same-id, 404 missing) happen BEFORE _rate_limit and do not consume budget.
    for _ in range(5):
        assert (await _merge(a, p1, p1)).status_code == 422
        assert (await _merge(a, p1, uuid.uuid4())).status_code == 404

    _, tok_a = await _new_pat(a, scopes=("write:papers",))
    pat_a = _bearer(make_client, tok_a)

    # 20 via session + 10 via PAT = 30 total hits for user A.
    for _ in range(20):
        assert (await _merge(a, p1, p2)).status_code == 409
    for _ in range(10):
        assert (await _merge(pat_a, p1, p2)).status_code == 409

    # 31st hit returns 429 with Retry-After on both session and PAT.
    r = await _merge(a, p1, p2)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    r_pat = await _merge(pat_a, p1, p2)
    assert r_pat.status_code == 429 and int(r_pat.headers["Retry-After"]) >= 1

    # User B has an independent budget and succeeds.
    b1 = await _paper(ws_b, doi="10.1145/user-b")
    b2 = await _paper(ws_b, doi="10.1145/user-b")
    assert (await _merge(b, b1, b2)).status_code == 200


# ================================================================== merge semantics & limits


async def test_merge_notes_exact_limit_boundary_and_substring_dedup(login):
    _, c = await login("a@example.com")
    ws = await _personal_ws(c)

    # Exact MAX_NOTES_CHARS -> 200.
    half_p = 250_000
    half_d = MAX_NOTES_CHARS - half_p - len(NOTES_SEPARATOR)
    p_ok = await _paper(ws, notes_md="a" * half_p)
    d_ok = await _paper(ws, notes_md="b" * half_d)
    r = await _merge(c, p_ok, d_ok)
    assert r.status_code == 200, r.text
    assert len(r.json()["paper"]["notes_md"]) == MAX_NOTES_CHARS

    # MAX_NOTES_CHARS + 1 -> 422 and rollback.
    p_over = await _paper(ws, notes_md="a" * half_p)
    d_over = await _paper(ws, notes_md="b" * (half_d + 1), venue="ShouldNotApply")
    r = await _merge(c, p_over, d_over)
    assert r.status_code == 422
    async with get_sessionmaker()() as db:
        assert await db.get(Paper, d_over) is not None
        assert (await db.get(Paper, p_over)).venue is None

    # Substring dedup: primary is near limit, dup is already contained -> 200 without exceeding limit.
    big = ("x" * 100) + ("y" * (MAX_NOTES_CHARS - 105))
    p_sub = await _paper(ws, notes_md=big)
    d_sub = await _paper(ws, notes_md="x" * 100)
    r = await _merge(c, p_sub, d_sub)
    assert r.status_code == 200, r.text
    assert r.json()["paper"]["notes_md"] == big


async def test_merge_fills_all_empty_fields_preserves_bibtex_when_unfilled_and_status_rank(login):
    _, c = await login("a@example.com")
    ws = await _personal_ws(c)

    # Primary has empty doi, arxiv_id, authors -> filled from dup; identifier/citekey/title stay untouched.
    p = await _paper(
        ws,
        identifier="BF-keepid",
        citekey="keep_citekey",
        title="Original Primary Title Here",
        doi=None,
        arxiv_id=None,
        authors=[],
        year=2024,
        venue="NSDI",
        abstract="Primary abstract",
        status=PaperStatus.wishlist,
    )
    d = await _paper(
        ws,
        identifier="10.1145/dup-id",
        identifier_type=IdentifierType.doi,
        citekey="dup_citekey",
        title="Different Duplicate Title Here",
        doi="10.1145/dup-id",
        arxiv_id="2405.54321",
        authors=[{"family": "Knuth", "given": "Donald"}],
        year=2020,
        venue="SIGCOMM",
        abstract="Dup abstract",
        status=PaperStatus.unread,
    )
    r = await _merge(c, p, d)
    assert r.status_code == 200, r.text
    out = r.json()["paper"]
    assert out["identifier"] == "BF-keepid"
    assert out["citekey"] == "keep_citekey"
    assert out["title"] == "Original Primary Title Here"
    assert out["doi"] == "10.1145/dup-id"
    assert out["arxiv_id"] == "2405.54321"
    assert [a["family"] for a in out["authors"]] == ["Knuth"]
    assert out["year"] == 2024 and out["venue"] == "NSDI" and out["abstract"] == "Primary abstract"
    assert out["status"] == "unread"

    # When nothing in FILL_FIELDS is filled, custom bibtex is NOT regenerated.
    custom_bib = "@misc{custom_kept, title={Do Not Overwrite}}"
    p_full = await _paper(
        ws,
        doi="10.1145/full",
        arxiv_id="2405.00001",
        year=2024,
        venue="SOSP",
        abstract="Abs",
        authors=[{"family": "A", "given": "B"}],
        bibtex=custom_bib,
        status=PaperStatus.unread,
    )
    d_extra = await _paper(ws, doi="10.1145/full", status=PaperStatus.reading)
    r = await _merge(c, p_full, d_extra)
    assert r.status_code == 200, r.text
    assert r.json()["paper"]["bibtex"] == custom_bib
    assert r.json()["paper"]["status"] == "reading"

    # reading -> read
    d_read = await _paper(ws, doi="10.1145/full", status=PaperStatus.read)
    r = await _merge(c, p_full, d_read)
    assert r.status_code == 200 and r.json()["paper"]["status"] == "read"


async def test_merge_pdf_edges_stale_chunks_same_hash_distinct_path_null_hash_trashed_ref_and_traversal(
    login, storage, tmp_path
):
    user, c = await login("a@example.com")
    ws = await _personal_ws(c)

    # 1) Primary has has_pdf=False with a stale PaperChunk; dup has PDF + chunk -> stale chunk replaced.
    p_stale = await _paper(ws, has_pdf=False, index_status=IndexStatus.failed)
    d_pdf = await _paper(ws, **_pdf(storage, "moved", b"%PDF-1.4 moved-content"))
    async with get_sessionmaker()() as db:
        db.add(PaperChunk(paper_id=p_stale, chunk_index=0, page_number=1, text="stale chunk"))
        db.add(PaperChunk(paper_id=d_pdf, chunk_index=0, page_number=1, text="fresh chunk"))
        await db.commit()
    r = await _merge(c, p_stale, d_pdf)
    assert r.status_code == 200, r.text
    assert r.json()["pdf"] == "moved_from_duplicate"
    assert r.json()["paper"]["index_status"] == "ready" and r.json()["paper"]["page_count"] == 3
    async with get_sessionmaker()() as db:
        texts = (await db.execute(select(PaperChunk.text).where(PaperChunk.paper_id == p_stale))).scalars().all()
    assert texts == ["fresh chunk"]

    # 2) Same file_sha256 at DIFFERENT relative paths -> kept_primary, annotations move, dup's path unlinked.
    same_bytes = b"%PDF-1.4 identical-bytes"
    p_same = await _paper(ws, **_pdf(storage, "copy_primary", same_bytes))
    d_same = await _paper(ws, **_pdf(storage, "copy_dup", same_bytes))
    async with get_sessionmaker()() as db:
        db.add(Annotation(paper_id=d_same, user_id=user.id, kind=AnnotationKind.highlight, page_number=1, position={"x": 1}))
        await db.commit()
    r = await _merge(c, p_same, d_same)
    assert r.status_code == 200, r.text
    assert r.json()["pdf"] == "kept_primary" and r.json()["annotations_moved"] == 1
    assert (storage.library / "2024/copy_primary.pdf").exists()
    assert not (storage.library / "2024/copy_dup.pdf").exists()

    # 3) Primary has has_pdf=True with file_sha256=None -> 409 pdf_conflict unless discard_duplicate_pdf=True.
    p_null = await _paper(ws, has_pdf=True, relative_file_path="2024/null_sha.pdf", file_sha256=None)
    d_other = await _paper(ws, **_pdf(storage, "other_sha", b"%PDF-1.4 other-sha"))
    assert (await _merge(c, p_null, d_other)).status_code == 409
    r = await _merge(c, p_null, d_other, discard_duplicate_pdf=True)
    assert r.status_code == 200 and r.json()["pdf"] == "discarded_duplicate"
    assert not (storage.library / "2024/other_sha.pdf").exists()

    # 4) Another TRASHED paper referencing the same relative_file_path protects it from deletion.
    shared_pdf = _pdf(storage, "trashed_shared", b"%PDF-1.4 trashed-shared")
    p_keep = await _paper(ws, **_pdf(storage, "keep_other", b"%PDF-1.4 keep-other"))
    d_shared = await _paper(ws, **shared_pdf)
    await _paper(ws, **shared_pdf, deleted_at=datetime.now(UTC))
    r = await _merge(c, p_keep, d_shared, discard_duplicate_pdf=True)
    assert r.status_code == 200
    assert (storage.library / shared_pdf["relative_file_path"]).exists()

    # 5) Hostile traversal relative_file_path on dup is ignored safely (outside file untouched).
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(b"%PDF-1.4 outside")
    p_safe = await _paper(ws, **_pdf(storage, "safe_p", b"%PDF-1.4 safe-p"))
    d_hostile = await _paper(
        ws,
        has_pdf=True,
        relative_file_path="../outside.pdf",
        file_sha256=hashlib.sha256(b"hostile").hexdigest(),
    )
    r = await _merge(c, p_safe, d_hostile, discard_duplicate_pdf=True)
    assert r.status_code == 200 and r.json()["pdf"] == "discarded_duplicate"
    assert outside.exists()


async def test_merge_multi_user_chats_mixed_citations_and_three_way_sequential(login):
    owner_user, owner = await login("o@example.com")
    editor_user, editor = await login("e@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await join_workspace(owner, editor, ws, "e@example.com", "editor")

    p1 = await _paper(ws, doi="10.1145/three-way", notes_md="n1")
    p2 = await _paper(ws, doi="10.1145/three-way", notes_md="n2")
    p3 = await _paper(ws, doi="10.1145/three-way", notes_md="n3")
    unrelated = await _paper(ws, title="Completely Unrelated Paper Title", year=2020)

    async with get_sessionmaker()() as db:
        col = Collection(workspace_id=uuid.UUID(ws), name="C3")
        db.add(col)
        await db.flush()
        await db.execute(paper_collections.insert().values(paper_id=p3, collection_id=col.id))
        c_owner = ChatConversation(user_id=owner_user.id, workspace_id=uuid.UUID(ws), paper_id=p2, title="owner q")
        c_editor = ChatConversation(user_id=editor_user.id, workspace_id=uuid.UUID(ws), paper_id=p2, title="editor q")
        c_cross = ChatConversation(user_id=owner_user.id, workspace_id=uuid.UUID(ws), paper_id=None, title="owner cross")
        db.add_all([c_owner, c_editor, c_cross])
        await db.flush()
        db.add(
            ChatMessage(
                conversation_id=c_cross.id,
                role=ChatRole.assistant,
                content="mixed",
                citations=[
                    {"ref": 1, "paper_id": str(p2), "page": 2},
                    {"ref": 2, "paper_id": str(unrelated), "page": 5},
                    {"ref": 3},
                ],
            )
        )
        await db.commit()
        col_id, c_owner_id, c_editor_id, c_cross_id = col.id, c_owner.id, c_editor.id, c_cross.id

    # Editor merges p3 -> p2, then p2 -> p1 (sequential 3-way merge).
    r1 = await _merge(editor, p2, p3)
    assert r1.status_code == 200, r1.text
    r2 = await _merge(editor, p1, p2)
    assert r2.status_code == 200, r2.text
    assert r2.json()["conversations_moved"] == 2
    assert r2.json()["paper"]["collection_ids"] == [str(col_id)]
    assert r2.json()["paper"]["notes_md"] == "n1\n\n---\n\nn2\n\n---\n\nn3"

    async with get_sessionmaker()() as db:
        assert (await db.get(ChatConversation, c_owner_id)).paper_id == p1
        assert (await db.get(ChatConversation, c_editor_id)).paper_id == p1
        msg = (await db.execute(select(ChatMessage).where(ChatMessage.conversation_id == c_cross_id))).scalar_one()
        assert msg.citations == [
            {"ref": 1, "paper_id": str(p1), "page": 2},
            {"ref": 2, "paper_id": str(unrelated), "page": 5},
            {"ref": 3},
        ]
    assert (await editor.get(f"{API}/papers/duplicates", params={"workspace_id": ws})).json()["groups"] == []


async def test_merge_webhooks_per_pdf_outcome_and_log_privacy(login, storage, enqueued, caplog):
    _, c = await login("privacy-user@example.com")
    ws = await _personal_ws(c)

    # Register an enabled webhook listening to both paper.deleted and paper.pdf_attached.
    async with get_sessionmaker()() as db:
        db.add(
            Webhook(
                workspace_id=uuid.UUID(ws),
                url="https://hooks.example.test/bf",
                events=["paper.deleted", "paper.pdf_attached"],
                secret="test-hook-" + "placeholder-value",
                enabled=True,
            )
        )
        await db.commit()

    def events_since(start: int) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for fn, *args in enqueued.jobs[start:]:
            if fn == "dispatch_webhook_events":
                for ev in args[1]:
                    out.append((ev["type"], ev["subject_id"]))
        return out

    # 1) moved_from_duplicate -> emits BOTH paper.deleted and paper.pdf_attached.
    secret_title = "Confidential Merge Title Sentinel"
    secret_notes = "Confidential Merge Notes Sentinel"
    p_no = await _paper(ws, title=secret_title, notes_md=secret_notes)
    d_yes = await _paper(ws, title=secret_title, **_pdf(storage, "wh_move", b"%PDF-1.4 wh-move"))
    mark = len(enqueued.jobs)
    with caplog.at_level(logging.INFO, logger="biblioflow.duplicates"):
        r = await _merge(c, p_no, d_yes)
    assert r.status_code == 200, r.text
    assert events_since(mark) == [("paper.deleted", str(d_yes)), ("paper.pdf_attached", str(p_no))]

    # Log privacy: IDs + pdf outcome logged; title, notes, and user email never logged.
    log_text = "\n".join(rec.getMessage() for rec in caplog.records if rec.name == "biblioflow.duplicates")
    assert str(p_no) in log_text and str(d_yes) in log_text and "pdf=moved_from_duplicate" in log_text
    for sensitive in (secret_title, secret_notes, "privacy-user@example.com"):
        assert sensitive not in log_text

    # 2) 409 pdf_conflict -> emits NO webhooks.
    p_c = await _paper(ws, **_pdf(storage, "wh_p", b"%PDF-1.4 wh-p"))
    d_c = await _paper(ws, **_pdf(storage, "wh_d", b"%PDF-1.4 wh-d"))
    mark = len(enqueued.jobs)
    assert (await _merge(c, p_c, d_c)).status_code == 409
    assert events_since(mark) == []

    # 3) discarded_duplicate -> emits ONLY paper.deleted (no paper.pdf_attached).
    mark = len(enqueued.jobs)
    assert (await _merge(c, p_c, d_c, discard_duplicate_pdf=True)).status_code == 200
    assert events_since(mark) == [("paper.deleted", str(d_c))]


async def test_merge_concurrent_opposite_order_no_deadlock_and_hard_delete_race(login, monkeypatch):
    _, c = await login("a@example.com")
    ws = await _personal_ws(c)

    # Concurrent opposite-order merges: _lock_pair locks by Paper.id ASC -> one 200, one 404, no deadlock/500.
    p1 = await _paper(ws, doi="10.1145/concurrent-race")
    p2 = await _paper(ws, doi="10.1145/concurrent-race")
    r1, r2 = await asyncio.gather(_merge(c, p1, p2), _merge(c, p2, p1))
    assert sorted([r1.status_code, r2.status_code]) == [200, 404], (r1.status_code, r2.status_code)
    async with get_sessionmaker()() as db:
        remaining = (await db.execute(select(Paper.id).where(Paper.id.in_([p1, p2])))).scalars().all()
    assert len(remaining) == 1

    # Hard-delete race between access check and merge_papers/_lock_pair -> 404, primary untouched.
    p3 = await _paper(ws, doi="10.1145/hard-del-race", venue=None)
    p4 = await _paper(ws, doi="10.1145/hard-del-race", venue="GoneVenue")
    real_merge = dup_svc.merge_papers

    async def hard_delete_then_merge(*args, **kwargs):
        async with get_sessionmaker()() as other_db:
            await other_db.execute(delete(Paper).where(Paper.id == p4))
            await other_db.commit()
        return await real_merge(*args, **kwargs)

    monkeypatch.setattr(dup_svc, "merge_papers", hard_delete_then_merge)
    r = await _merge(c, p3, p4)
    assert r.status_code == 404
    async with get_sessionmaker()() as db:
        assert (await db.get(Paper, p3)).venue is None
        assert await db.get(Paper, p4) is None
