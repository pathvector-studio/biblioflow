"""Boundary tests for the trash and for duplicate detection / merge that the main suites leave open: list filters
and the trash order, unknown ids and workspaces, purge cascades, the exact thresholds of the duplicate keys, and
how notes, status, bibliographic fields, tags, collections, annotations and related links come out of a merge.

Attachments (EPUB / web snapshots) of a merged duplicate are deliberately not covered here: their handling is
still undecided (specs/duplicate-merge.md)."""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update

from app.db.session import get_sessionmaker
from app.models import Annotation, IdentifierType, Paper
from app.models.annotation import AnnotationKind
from app.models.chunk import PaperChunk
from app.models.paper import PaperStatus
from app.models.paper_relation import PaperRelation
from app.services import duplicates as dup_svc
from app.services.duplicates import _Row, _title_key, group_duplicates
from tests.helpers import join_workspace

API = "/api/v1"
TITLE = "Scalable BGP Routing in Clos Fabrics"


async def personal_ws(c) -> str:
    return next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


async def add(c, title, **kw) -> str:
    r = await c.post(f"{API}/papers/metadata-only", json={"title": title, **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def light_ids(c, **params) -> set[str]:
    r = await c.get(f"{API}/papers/light", params={"limit": 200, **params})
    assert r.status_code == 200, r.text
    return {p["id"] for p in r.json()}


async def db_paper(workspace_id, **kw) -> uuid.UUID:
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


def pdf_fields(storage, name: str, data: bytes) -> dict:
    rel = f"2024/{name}.pdf"
    path = storage.library / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {
        "has_pdf": True, "relative_file_path": rel, "file_sha256": hashlib.sha256(data).hexdigest(),
        "file_size": len(data), "page_count": 1,
    }


async def merge(c, primary, duplicate, **kw):
    return await c.post(f"{API}/papers/merge", json={"primary_id": str(primary), "duplicate_id": str(duplicate), **kw})


# ================================================================== trash
async def test_every_light_filter_leaves_trashed_papers_out(login, resolver):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    col = (await c.post(f"{API}/collections", json={"workspace_id": ws, "name": "C"})).json()["id"]
    kept = await add(c, "Zebra routing kept", year=2021, tags=["t"])
    gone = await add(c, "Zebra routing trashed", year=2021, tags=["t"])
    for pid in (kept, gone):
        r = await c.patch(f"{API}/papers/{pid}", json={"collection_ids": [col], "status": "reading"})
        assert r.status_code == 200, r.text
    assert (await c.delete(f"{API}/papers/{gone}")).status_code == 204

    for params in (
        {}, {"q": "Zebra"}, {"tag": "t"}, {"collection_id": col}, {"year": 2021}, {"status": "reading"},
        {"workspace_id": ws},
    ):
        assert await light_ids(c, **params) == {kept}, params
    r = await c.get(f"{API}/papers/light", params={"q": "Zebra"})
    assert r.headers["X-Total-Count"] == "1"
    # the trashed paper itself can still be found in the trash with what it had
    item = (await c.get(f"{API}/papers/trash")).json()[0]
    assert item["id"] == gone and item["tags"] == ["t"] and item["status"] == "reading"


async def test_trash_order_and_deleter_follow_the_latest_trashing(login, resolver):
    owner_user, owner = await login("o@example.com")
    editor_user, editor = await login("e@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await join_workspace(owner, editor, ws, "e@example.com", "editor")
    first, second = await add(owner, "First", workspace_id=ws), await add(owner, "Second", workspace_id=ws)

    assert (await owner.delete(f"{API}/papers/{first}")).status_code == 204
    assert (await editor.delete(f"{API}/papers/{second}")).status_code == 204
    items = (await owner.get(f"{API}/papers/trash", params={"workspace_id": ws})).json()
    assert [(i["id"], i["deleted_by_name"]) for i in items] == [
        (second, editor_user.display_name), (first, owner_user.display_name),
    ]

    # restoring clears the trash fields; trashing again records the new time and deleter
    r = await owner.post(f"{API}/papers/{first}/restore")
    assert r.status_code == 200 and r.json()["id"] == first
    async with get_sessionmaker()() as db:
        p = await db.get(Paper, uuid.UUID(first))
        assert p.deleted_at is None and p.deleted_by is None
    assert (await editor.delete(f"{API}/papers/{first}")).status_code == 204
    items = (await owner.get(f"{API}/papers/trash", params={"workspace_id": ws})).json()
    assert [(i["id"], i["deleted_by_name"]) for i in items] == [
        (first, editor_user.display_name), (second, editor_user.display_name),
    ]

    # equal deletion times are ordered by id, so paging is stable
    same = datetime.now(UTC) - timedelta(days=1)
    async with get_sessionmaker()() as db:
        await db.execute(update(Paper).where(Paper.id.in_([uuid.UUID(first), uuid.UUID(second)])).values(deleted_at=same))
        await db.commit()
    pages = []
    for offset in (0, 1):
        r = await owner.get(f"{API}/papers/trash", params={"workspace_id": ws, "limit": 1, "offset": offset})
        assert r.headers["X-Total-Count"] == "2"
        pages += [i["id"] for i in r.json()]
    assert pages == sorted([first, second])
    r = await owner.get(f"{API}/papers/trash", params={"workspace_id": ws, "offset": 2})
    assert r.json() == [] and r.headers["X-Total-Count"] == "2"


async def test_empty_and_unknown_targets(login, resolver):
    _, c = await login("a@example.com")
    r = await c.get(f"{API}/papers/trash")
    assert r.status_code == 200 and r.json() == [] and r.headers["X-Total-Count"] == "0"
    assert (await c.delete(f"{API}/papers/trash")).json() == {"deleted": 0}

    missing = str(uuid.uuid4())
    assert (await c.get(f"{API}/papers/trash", params={"workspace_id": missing})).status_code == 404
    assert (await c.delete(f"{API}/papers/trash", params={"workspace_id": missing})).status_code == 404
    for method, path in (("post", "/restore"), ("delete", "/permanent"), ("delete", "")):
        assert (await getattr(c, method)(f"{API}/papers/{missing}{path}")).status_code == 404, path
        assert (await getattr(c, method)(f"{API}/papers/not-a-uuid{path}")).status_code == 422, path
    assert (await c.get(f"{API}/papers/trash", params={"workspace_id": "not-a-uuid"})).status_code == 422


async def test_identifier_reservation_is_per_workspace(login, resolver):
    _, c = await login("a@example.com")
    lab = (await c.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    r = await c.post(f"{API}/papers/metadata-only", json={"identifier": "2405.12345"})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    assert (await c.delete(f"{API}/papers/{pid}")).status_code == 204
    # the same identifier is free in another workspace even while it sits in the personal trash
    r = await c.post(f"{API}/papers/metadata-only", json={"identifier": "2405.12345", "workspace_id": lab})
    assert r.status_code == 201, r.text
    assert r.json()["id"] != pid
    # the personal copy is still reserved, and once purged it is free there too
    r = await c.post(f"{API}/papers/metadata-only", json={"identifier": "2405.12345"})
    assert r.status_code == 409 and r.json()["detail"] == "paper_in_trash"
    assert (await c.delete(f"{API}/papers/{pid}/permanent")).status_code == 204
    r = await c.post(f"{API}/papers/metadata-only", json={"identifier": "2405.12345"})
    assert r.status_code == 201 and r.json()["id"] != pid


async def test_purge_cascades_rows_but_spares_the_active_partner(login, resolver):
    user, c = await login("a@example.com")
    gone, partner = await add(c, "Gone for good", tags=["shared"]), await add(c, "Partner", tags=["shared"])
    assert (await c.put(f"{API}/papers/{gone}/related/{partner}")).status_code == 200
    async with get_sessionmaker()() as db:
        for pid in (gone, partner):
            db.add(Annotation(paper_id=uuid.UUID(pid), user_id=user.id, kind=AnnotationKind.highlight,
                              page_number=1, position={"x": 1}))
            db.add(PaperChunk(paper_id=uuid.UUID(pid), chunk_index=0, page_number=1, text="body"))
        await db.commit()
    assert (await c.delete(f"{API}/papers/{gone}")).status_code == 204
    assert (await c.delete(f"{API}/papers/trash")).json() == {"deleted": 1}

    async with get_sessionmaker()() as db:
        for model in (Annotation, PaperChunk):
            rows = (await db.execute(select(model.paper_id))).scalars().all()
            assert rows == [uuid.UUID(partner)], model
        assert (await db.execute(select(func.count()).select_from(PaperRelation))).scalar_one() == 0
    p = (await c.get(f"{API}/papers/{partner}")).json()
    assert p["tags"] == ["shared"]
    tags = (await c.get(f"{API}/tags", params={"workspace_id": await personal_ws(c)})).json()
    assert [(t["name"], t["paper_count"]) for t in tags] == [("shared", 1)]


# ================================================================== duplicate detection
def _row(**kw) -> _Row:
    base = dict(
        id=uuid.uuid4(), identifier="BF-x", identifier_type=IdentifierType.internal, doi=None, arxiv_id=None,
        title="t", year=None, has_pdf=False, file_sha256=None,
    )
    base.update(kw)
    return _Row(**base)


def test_title_key_thresholds():
    assert _title_key("a b c d", 2024) == "2024:a b c d"  # four words are enough, however short
    assert _title_key("a b c", 2024) is None  # three short words are not
    assert _title_key("abcdefg hijklmn opqrst", 2024) is not None  # three words, exactly 20 letters
    assert _title_key("abcdefg hijklmn opqrs", 2024) is None  # three words, 19 letters
    assert _title_key("Internationalization", 2024) is not None  # one long word
    assert _title_key("a b c d", None) is None  # no year, no key
    assert _title_key("a-b_c.d", 2024) == "2024:a b c d"  # punctuation and underscores separate words
    assert _title_key("", 2024) is None and _title_key("!!! ---", 2024) is None


def test_group_keys_boundaries():
    # a DOI-looking identifier only counts when the identifier type says so; blank DOIs are no key
    internal = _row(identifier="10.1145/same", identifier_type=IdentifierType.internal)
    typed = _row(identifier="10.1145/same", identifier_type=IdentifierType.doi)
    blank1, blank2 = _row(doi="  "), _row(doi="")
    # a stored hash without a PDF is ignored; a PDF hash is compared case-insensitively
    no_pdf = _row(has_pdf=False, file_sha256="ab" * 32)
    upper = _row(has_pdf=True, file_sha256="AB" * 32)
    lower = _row(has_pdf=True, file_sha256="ab" * 32)
    groups = group_duplicates([internal, typed, blank1, blank2, no_pdf, upper, lower])
    assert groups == [([upper.id, lower.id], ["file"])]


def test_group_is_transitive_and_keeps_input_order():
    # a-b share a DOI, b-c a title and year, c-d an arXiv id: one group, every reason, oldest first
    a = _row(doi="10.1145/chain", title="First paper title here", year=2020)
    b = _row(doi="10.1145/CHAIN", title="Same title of the chain", year=2021)
    c = _row(title="same title of the chain!", year=2021, arxiv_id="2401.00001")
    d = _row(identifier="2401.00001v2", identifier_type=IdentifierType.arxiv, title="Other", year=2023)
    lone = _row(title="Same title of the chain", year=2022)  # same title, different year
    groups = group_duplicates([a, b, c, d, lone])
    assert groups == [([a.id, b.id, c.id, d.id], ["doi", "arxiv", "title_year"])]


async def test_detection_truncates_after_max_groups(login, monkeypatch):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    for n in range(3):
        for i in range(2):
            await db_paper(ws, doi=f"10.1145/group-{n}", title=f"Unique title {n} {i}")
    monkeypatch.setattr(dup_svc, "MAX_GROUPS", 2)
    body = (await c.get(f"{API}/papers/duplicates")).json()
    assert len(body["groups"]) == 2 and body["truncated"] is True
    monkeypatch.setattr(dup_svc, "MAX_GROUPS", 3)
    body = (await c.get(f"{API}/papers/duplicates")).json()
    assert len(body["groups"]) == 3 and body["truncated"] is False


async def test_trashed_paper_does_not_bridge_a_group(login):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    a = await db_paper(ws, doi="10.1145/bridge", title="Alpha paper one")
    bridge = await db_paper(ws, doi="10.1145/bridge", title="Bridging paper of the chain")
    b = await db_paper(ws, title="Bridging paper of the chain")
    groups = (await c.get(f"{API}/papers/duplicates")).json()["groups"]
    assert [{p["id"] for p in g["papers"]} for g in groups] == [{str(a), str(bridge), str(b)}]
    assert (await c.delete(f"{API}/papers/{bridge}")).status_code == 204
    assert (await c.get(f"{API}/papers/duplicates")).json()["groups"] == []


# ================================================================== merge
async def test_merge_notes_status_and_fields_never_lose_primary_data(login):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    cases = [
        # (primary notes, duplicate notes, expected)
        ("primary\nincludes dup text", "dup text", "primary\nincludes dup text"),
        ("", "only dup", "only dup"),
        ("only primary", "  \n ", "only primary"),
        (None, None, ""),
    ]
    for p_notes, d_notes, expected in cases:
        p = await db_paper(ws, notes_md=p_notes, status=PaperStatus.read, venue="Kept venue",
                           authors=[{"family": "Primary", "given": "P"}])
        d = await db_paper(ws, notes_md=d_notes, status=PaperStatus.reading, venue="Dup venue",
                           authors=[{"family": "Dup", "given": "D"}], abstract="Dup abstract")
        r = await merge(c, p, d)
        assert r.status_code == 200, r.text
        out = r.json()["paper"]
        assert out["notes_md"] == expected, (p_notes, d_notes)
        assert out["status"] == "read"  # a less advanced status never wins
        assert out["venue"] == "Kept venue" and [a["family"] for a in out["authors"]] == ["Primary"]
        assert r.json()["pdf"] == "none"
        async with get_sessionmaker()() as db:
            assert (await db.get(Paper, p)).abstract == "Dup abstract"  # empty fields are filled
            assert await db.get(Paper, d) is None


async def test_merge_keeps_primary_pdf_and_moves_annotations_of_every_user(login, storage):
    owner_user, owner = await login("o@example.com")
    editor_user, editor = await login("e@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await join_workspace(owner, editor, ws, "e@example.com", "editor")
    pdf = pdf_fields(storage, "primary", b"%PDF-1.4 primary")
    primary = await db_paper(ws, **pdf)
    dup = await db_paper(ws)
    async with get_sessionmaker()() as db:
        for u in (owner_user, editor_user):
            db.add(Annotation(paper_id=dup, user_id=u.id, kind=AnnotationKind.highlight, page_number=1,
                              position={"x": 1}))
        db.add(Annotation(paper_id=primary, user_id=owner_user.id, kind=AnnotationKind.area, page_number=1,
                          position={}))
        await db.commit()

    r = await merge(editor, primary, dup)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["pdf"] == "kept_primary" and body["annotations_moved"] == 2 and body["annotations_discarded"] == 0
    assert body["paper"]["relative_file_path"] == pdf["relative_file_path"]
    assert (storage.library / pdf["relative_file_path"]).exists()
    async with get_sessionmaker()() as db:
        owners = (await db.execute(select(Annotation.user_id).where(Annotation.paper_id == primary))).scalars().all()
    assert sorted(map(str, owners)) == sorted(map(str, [owner_user.id, owner_user.id, editor_user.id]))


async def test_merge_unions_tags_and_collections_without_doubling(login):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    both = (await c.post(f"{API}/collections", json={"workspace_id": ws, "name": "Both"})).json()["id"]
    dup_only = (await c.post(f"{API}/collections", json={"workspace_id": ws, "name": "Dup"})).json()["id"]
    prim_only = (await c.post(f"{API}/collections", json={"workspace_id": ws, "name": "Prim"})).json()["id"]
    primary = await add(c, "Primary", tags=["shared", "p"])
    dup = await add(c, "Duplicate", tags=["shared", "d"])
    assert (await c.patch(f"{API}/papers/{primary}", json={"collection_ids": [both, prim_only]})).status_code == 200
    assert (await c.patch(f"{API}/papers/{dup}", json={"collection_ids": [both, dup_only]})).status_code == 200

    r = await merge(c, primary, dup)
    assert r.status_code == 200, r.text
    out = r.json()["paper"]
    assert sorted(out["tags"]) == ["d", "p", "shared"]
    assert sorted(out["collection_ids"]) == sorted([both, dup_only, prim_only])
    tags = (await c.get(f"{API}/tags", params={"workspace_id": ws})).json()
    assert sorted((t["name"], t["paper_count"]) for t in tags) == [("d", 1), ("p", 1), ("shared", 1)]
    cols = (await c.get(f"{API}/collections", params={"workspace_id": ws})).json()
    assert sorted((x["name"], x["paper_count"]) for x in cols) == [("Both", 1), ("Dup", 1), ("Prim", 1)]


async def test_merge_related_links_drop_self_link_and_do_not_double(login):
    _, c = await login("a@example.com")
    primary, dup = await add(c, "Primary"), await add(c, "Duplicate")
    common, dup_side = await add(c, "Common neighbour"), await add(c, "Only the duplicate's neighbour")
    for a, b in ((primary, dup), (primary, common), (dup, common), (dup, dup_side)):
        assert (await c.put(f"{API}/papers/{a}/related/{b}")).status_code == 200

    r = await merge(c, primary, dup)
    assert r.status_code == 200, r.text
    related = [p["id"] for p in (await c.get(f"{API}/papers/{primary}/related")).json()]
    assert sorted(related) == sorted([common, dup_side])
    assert [p["id"] for p in (await c.get(f"{API}/papers/{common}/related")).json()] == [primary]
    async with get_sessionmaker()() as db:
        rows = (await db.execute(select(PaperRelation.paper_a_id, PaperRelation.paper_b_id))).all()
    assert len(rows) == 2 and all(uuid.UUID(dup) not in row for row in rows)


async def test_merge_missing_or_trashed_primary_is_404_and_changes_nothing(login):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    dup = await db_paper(ws, venue="V", notes_md="dup notes")
    r = await merge(c, uuid.uuid4(), dup)
    assert r.status_code == 404
    primary = await db_paper(ws)
    assert (await c.delete(f"{API}/papers/{primary}")).status_code == 204
    assert (await merge(c, primary, dup)).status_code == 404
    async with get_sessionmaker()() as db:
        d = await db.get(Paper, dup)
        assert d is not None and d.deleted_at is None and d.notes_md == "dup notes"
        assert (await db.get(Paper, primary)).venue is None
    # the remaining body checks are validation errors, not 404s
    assert (await c.post(f"{API}/papers/merge", json={"primary_id": "nope", "duplicate_id": str(dup)})).status_code == 422
    r = await c.post(f"{API}/papers/merge", json={"primary_id": str(primary), "duplicate_id": str(dup),
                                                   "discard_duplicate_pdf": "maybe"})
    assert r.status_code == 422


async def test_merge_across_workspaces_is_rejected_even_when_both_are_mine(login):
    _, c = await login("a@example.com")
    lab = (await c.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    mine = await db_paper(await personal_ws(c), doi="10.1145/cross", notes_md="mine")
    lab_paper = await db_paper(lab, doi="10.1145/cross", notes_md="lab")
    for a, b in ((mine, lab_paper), (lab_paper, mine)):
        r = await merge(c, a, b)
        assert r.status_code == 422, r.text
    async with get_sessionmaker()() as db:
        assert (await db.get(Paper, mine)).notes_md == "mine"
        assert (await db.get(Paper, lab_paper)).notes_md == "lab"
    # and the duplicates list of either workspace does not pair them
    assert (await c.get(f"{API}/papers/duplicates")).json()["groups"] == []
    assert (await c.get(f"{API}/papers/duplicates", params={"workspace_id": lab})).json()["groups"] == []
