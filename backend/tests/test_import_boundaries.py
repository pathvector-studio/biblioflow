"""Boundary cases of the file import (metadata only) that test_import_api.py does not cover: workspace isolation of
matching, the trash in a preview, citekeys reserved by trashed papers, hostile bytes, per-file limits and the caps
on tags and notes."""

import uuid

import pytest
from sqlalchemy import select

from app.db.session import get_sessionmaker
from app.models import Paper
from tests.helpers import join_workspace

API = "/api/v1"


@pytest.fixture(autouse=True)
def _relaxed_rate_limits(monkeypatch):
    from app.api.v1 import imports

    monkeypatch.setattr(imports, "PREVIEW_RATE_LIMIT", 1000)
    monkeypatch.setattr(imports, "COMMIT_RATE_LIMIT", 1000)


async def personal_ws(c) -> str:
    return next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


async def post(c, path, data, name="x.bib", **form):
    return await c.post(f"{API}/imports{path}", files={"file": (name, data, "application/octet-stream")}, data=form)


async def ok(c, path, data, name="x.bib", **form):
    r = await post(c, path, data, name, **form)
    assert r.status_code == 200, r.text
    return r.json()


async def papers(c, **params):
    r = await c.get(f"{API}/papers/light", params={"limit": 200, **params})
    assert r.status_code == 200, r.text
    return r.json()


# ------------------------------------------------------------------ workspaces
async def test_matching_never_crosses_workspaces(login):
    """The same DOI in another workspace of the same user is a new paper here; the other copy is left untouched."""
    _, c = await login("a@example.com")
    personal = await personal_ws(c)
    lab = (await c.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    first = b"@article{k1, title={Shared DOI paper}, doi={10.4000/same}, keywords={personal-tag}, note={personal note}}\n"
    assert (await ok(c, "", first, workspace_id=personal))["new"] == 1

    second = b"@article{k1, title={Shared DOI paper}, doi={10.4000/SAME}, keywords={lab-tag}, note={lab note}}\n"
    pv = await ok(c, "/preview", second, workspace_id=lab)
    assert (pv["new"], pv["matched"]) == (1, 0)
    done = await ok(c, "", second, workspace_id=lab)
    assert (done["new"], done["matched"]) == (1, 0)

    (mine,) = await papers(c, workspace_id=personal)
    (theirs,) = await papers(c, workspace_id=lab)
    assert mine["id"] != theirs["id"] and mine["identifier"] == theirs["identifier"] == "10.4000/same"
    assert mine["tags"] == ["personal-tag"] and theirs["tags"] == ["lab-tag"]
    assert (await c.get(f"{API}/papers/{mine['id']}")).json()["notes_md"] == "personal note"
    # Each workspace has its own citekey namespace: the hint from the file is kept in both.
    assert mine["citekey"] == theirs["citekey"] == "k1"


async def test_viewer_with_a_write_pat_still_cannot_import(login, pat_client):
    _, owner = await login("a@example.com")
    lab = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    _, viewer = await login("v@example.com")
    await join_workspace(owner, viewer, lab, "v@example.com", role="viewer")
    rw = await pat_client(viewer, scopes=("read:papers", "write:papers"))
    bib = b"@article{k, title={T}, doi={10.4001/t}}\n"
    for path in ("/preview", ""):
        assert (await post(rw, path, bib, workspace_id=lab)).status_code == 404  # the scope does not lift the role
    assert await papers(owner, workspace_id=lab) == []
    # The same PAT imports into the viewer's own personal workspace.
    assert (await post(rw, "", bib)).json()["new"] == 1


async def test_unknown_workspace_id_is_404_and_bad_uuid_is_422(login):
    _, c = await login("a@example.com")
    bib = b"@article{k, title={T}, doi={10.4002/t}}\n"
    assert (await post(c, "", bib, workspace_id=str(uuid.uuid4()))).status_code == 404
    assert (await post(c, "", bib, workspace_id="not-a-uuid")).status_code == 422
    assert await papers(c) == []


# ------------------------------------------------------------------ trash
async def test_preview_reports_trashed_matches_like_the_commit(login):
    _, c = await login("a@example.com")
    bib = b"@article{k1, title={Soon trashed}, doi={10.4003/t}, keywords={a}}\n@article{k2, title={Fresh}, doi={10.4003/f}}\n"
    await ok(c, "", bib[: bib.index(b"\n") + 1])
    (p,) = await papers(c)
    assert (await c.delete(f"{API}/papers/{p['id']}")).status_code == 204

    pv = await ok(c, "/preview", bib)
    done = await ok(c, "", bib)
    for r in (pv, done):
        assert (r["new"], r["matched"], r["unreadable"]) == (1, 0, 1)
        assert [(x["ref"], x["reason"]) for x in r["problems"]] == [("k1", "in trash")]
    assert [x["title"] for x in await papers(c)] == ["Fresh"]


async def test_trashed_paper_without_doi_is_matched_by_its_internal_id(login):
    """A record without DOI / arXiv id gets the same BF- id on every import, so a trashed copy is still recognised."""
    _, c = await login("a@example.com")
    bib = b"@article{plain, title={No identifiers here}, author={Doe, Jane}, year={2020}}\n"
    await ok(c, "", bib)
    (p,) = await papers(c)
    assert p["identifier"].startswith("BF-")
    assert (await c.delete(f"{API}/papers/{p['id']}")).status_code == 204
    done = await ok(c, "", bib)
    assert (done["new"], done["unreadable"]) == (0, 1) and done["problems"][0]["reason"] == "in trash"


async def test_citekey_of_a_trashed_paper_is_not_reused(login):
    _, c = await login("a@example.com")
    await ok(c, "", b"@article{reserved2020, title={Old one}, doi={10.4004/old}}\n")
    (old,) = await papers(c)
    assert old["citekey"] == "reserved2020"
    assert (await c.delete(f"{API}/papers/{old['id']}")).status_code == 204

    done = await ok(c, "", b"@article{reserved2020, title={Another paper}, doi={10.4004/new}}\n")
    assert done["new"] == 1
    (new,) = await papers(c)
    assert new["citekey"] and new["citekey"] != "reserved2020"


# ------------------------------------------------------------------ hostile bytes and encodings
async def test_nul_bytes_do_not_break_the_import(login):
    """PostgreSQL text cannot hold NUL. A record carrying one must not fail the request (500) or the other records."""
    _, c = await login("a@example.com")
    bib = b"@article{nul, title={Before\x00After}, doi={10.4005/nul}}\n@article{fine, title={Fine}, doi={10.4005/ok}}\n"
    pv = await ok(c, "/preview", bib)
    done = await ok(c, "", bib)
    assert (pv["new"], pv["matched"], pv["unreadable"]) == (done["new"], done["matched"], done["unreadable"]) == (2, 0, 0)
    assert {p["title"] for p in await papers(c)} == {"BeforeAfter", "Fine"}

    csl = b'[{"title": "Json\\u0000title", "DOI": "10.4005/json", "author": [{"family": "Nu\\u0000ll"}], "note": "a\\u0000b"}]'
    pv = await ok(c, "/preview", csl, "x.json")
    done = await ok(c, "", csl, "x.json")
    assert (pv["new"], pv["unreadable"]) == (done["new"], done["unreadable"]) == (1, 0)
    p = next(p for p in await papers(c) if p["identifier"] == "10.4005/json")
    assert p["title"] == "Jsontitle" and p["authors"][0]["family"] == "Null"


def test_parser_drops_nul_from_every_field():
    from app.services.importers import parse_file

    item = parse_file(b"@article{k, title={A\x00B}, author={Do\x00e, J}, abstract={x\x00y}, keywords={t\x00ag}}\n", "x.bib").items[0]
    assert (item.title, item.authors[0].family, item.abstract, item.tags) == ("AB", "Doe", "xy", ["tag"])
    assert "\x00" not in item.bibtex
    (item,) = parse_file(b'[{"title": "T\\u0000", "abstract": "a\\u0000", "keyword": "k\\u0000"}]', "x.json").items
    assert (item.title, item.abstract, item.tags) == ("T", "a", ["k"])


async def test_invalid_utf8_falls_back_and_a_bom_is_ignored(login):
    _, c = await login("a@example.com")
    latin1 = "@article{l1, title={Café routing}, doi={10.4006/l}}\n".encode("latin-1")
    bom = b"\xef\xbb\xbf@article{b1, title={With BOM}, doi={10.4006/b}}\n"
    assert (await ok(c, "", latin1))["new"] == 1
    assert (await ok(c, "", bom))["new"] == 1
    titles = {p["title"]: p for p in await papers(c)}
    assert set(titles) == {"Café routing", "With BOM"}
    assert titles["With BOM"]["citekey"] == "b1"  # the BOM is not part of the first entry's key


async def test_binary_garbage_is_422_and_writes_nothing(login):
    _, c = await login("a@example.com")
    for name in ("x.bin", "x.pdf"):
        assert (await post(c, "", b"%PDF-1.7\n\x00\x01\x02\xff\xfe binary", name)).status_code == 422
    assert (await post(c, "", b"\x00" * 64, "x.txt")).status_code == 422
    assert await papers(c) == []


# ------------------------------------------------------------------ limits
async def test_record_count_limit_is_inclusive(login, monkeypatch):
    from app.api.v1 import imports

    monkeypatch.setattr(imports, "MAX_ITEMS", 3)
    _, c = await login("a@example.com")
    three = b"".join(b"@article{k%d, title={T %d}, doi={10.4007/%d}}\n" % (i, i, i) for i in range(3))
    assert (await ok(c, "/preview", three))["total"] == 3
    # A broken record counts toward the limit as well.
    four = three + b"@article{broken, author={Nobody}}\n"
    r = await post(c, "", four)
    assert r.status_code == 422 and "Too many records" in r.json()["detail"]
    assert await papers(c) == []


async def test_problem_list_and_item_sample_are_capped(login):
    from app.api.v1 import imports

    _, c = await login("a@example.com")
    broken = b"".join(b"@article{bad%d, author={X}}\n" % i for i in range(imports.MAX_LISTED + 5))
    good = b"".join(b"@article{g%d, title={Good %d}, doi={10.4008/%d}}\n" % (i, i, i) for i in range(imports.SAMPLE_SIZE + 5))
    pv = await ok(c, "/preview", broken + good)
    assert pv["unreadable"] == imports.MAX_LISTED + 5 and pv["new"] == imports.SAMPLE_SIZE + 5
    assert len(pv["problems"]) == imports.MAX_LISTED and pv["problems_truncated"] is True
    assert len(pv["items"]) == imports.SAMPLE_SIZE
    small = await ok(c, "/preview", b"@article{bad, author={X}}\n@article{g, title={G}, doi={10.4008/x}}\n")
    assert small["problems_truncated"] is False and len(small["problems"]) == 1


async def test_long_ref_and_title_are_truncated_in_the_summary(login):
    _, c = await login("a@example.com")
    long_title = "W" * 2000
    bib = b"@article{k, title={%s}, doi={10.4009/long}}\n" % long_title.encode()
    pv = await ok(c, "/preview", bib)
    assert pv["new"] == 1 and len(pv["items"][0]["title"]) == 300
    done = await ok(c, "", bib)
    assert done["new"] == 1
    (p,) = await papers(c)
    assert len(p["title"]) == 1000  # stored title is capped by the parser (MAX_TITLE)


async def test_tags_on_a_matched_paper_stop_at_the_tag_limit(login):
    from app.schemas.paper import MAX_TAGS

    _, c = await login("a@example.com")
    first = ", ".join(f"a{i}" for i in range(MAX_TAGS - 2)).encode()
    await ok(c, "", b"@article{k, title={Tagged}, doi={10.4010/t}, keywords={%s}}\n" % first)
    more = ", ".join(f"b{i}" for i in range(10)).encode()
    done = await ok(c, "", b"@article{k, title={Tagged}, doi={10.4010/t}, keywords={%s}}\n" % more)
    assert done["matched"] == 1 and done["tags_added"] == 2
    (p,) = await papers(c)
    assert len(p["tags"]) == MAX_TAGS and {"b0", "b1"} <= set(p["tags"]) and "b2" not in p["tags"]


async def test_notes_that_would_overflow_skip_only_that_record(login, monkeypatch):
    from app.services import import_apply

    monkeypatch.setattr(import_apply, "MAX_NOTES_CHARS", 100)
    _, c = await login("a@example.com")
    await ok(c, "", b"@article{k, title={Noted}, doi={10.4011/n}, note={%s}}\n" % (b"x" * 80))
    bib = (
        b"@article{k, title={Noted}, doi={10.4011/n}, note={%s}, keywords={dropped}}\n" % (b"y" * 80)
        + b"@article{other, title={Other}, doi={10.4011/o}}\n"
    )
    done = await ok(c, "", bib)
    assert (done["new"], done["matched"], done["unreadable"]) == (1, 0, 1)
    assert done["problems"][0]["reason"] == "notes would exceed the size limit"
    rows = {p["title"]: p for p in await papers(c)}
    assert set(rows) == {"Noted", "Other"}
    assert rows["Noted"]["tags"] == []  # the record's SAVEPOINT was rolled back as a whole
    async with get_sessionmaker()() as db:
        notes = (await db.execute(select(Paper.notes_md).where(Paper.id == uuid.UUID(rows["Noted"]["id"])))).scalar_one()
    assert notes == "x" * 80


# ------------------------------------------------------------------ duplicates
async def test_arxiv_and_doi_of_one_record_match_records_that_carry_either(login):
    _, c = await login("a@example.com")
    await ok(c, "", b"@article{both, title={Both ids}, doi={10.4012/both}, eprint={2401.00001}, archivePrefix={arXiv}}\n")
    (p,) = await papers(c)
    assert p["identifier"] == "2401.00001"
    by_doi = await ok(c, "", b"@article{d, title={Only DOI}, doi={10.4012/BOTH}, keywords={via-doi}}\n")
    by_arxiv = await ok(c, "", b"@misc{a, title={Only arXiv}, eprint={2401.00001}, archivePrefix={arXiv}, keywords={via-arxiv}}\n")
    assert by_doi["matched"] == by_arxiv["matched"] == 1
    (p,) = await papers(c)
    assert p["title"] == "Both ids" and sorted(p["tags"]) == ["via-arxiv", "via-doi"]
