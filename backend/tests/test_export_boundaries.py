"""Boundary cases of the export that test_export_api.py / test_export_service.py do not cover: missing fields, values
that try to break out of the format, empty results, the trash, and a round trip through the importer."""

import json
import re
import uuid

import bibtexparser
import pytest
from sqlalchemy import update

from app.db.session import get_sessionmaker
from app.models import Paper
from app.models.paper import IdentifierType
from app.schemas.metadata import Author
from app.services import export as ex
from app.services.importers import parse_file
from tests.helpers import join_workspace

API = "/api/v1"


def bare(**kw):
    base = dict(identifier="BF-AAAAAAAAAA", identifier_type=IdentifierType.internal, title="Only a title")
    base.update(kw)
    return ex.ExportRecord(**base)


# ------------------------------------------------------------------ service: missing fields
def test_record_with_only_a_title_is_valid_in_every_format():
    r = bare()
    bib = ex.to_bibtex([r])
    assert bib == "@misc{ndonly,\n  title = {Only a title}\n}\n"
    lib = bibtexparser.parse_string(bib)
    assert not lib.failed_blocks and lib.entries[0]["title"] == "Only a title"

    ris = ex.to_ris([r]).split("\r\n")
    assert ris[:3] == ["TY  - GEN", "ID  - ndonly", "TI  - Only a title"]
    assert not [ln for ln in ris if ln[:2] in ("AU", "PY", "JO", "DO", "UR", "AB", "SN")]
    assert ris.count("ER  - ") == 1

    (item,) = json.loads(ex.to_csl_json([r]))
    assert item == {"id": "ndonly", "type": "article", "title": "Only a title", "author": []}


def test_title_without_any_ascii_word_still_gets_a_key():
    keys = ex.unique_keys([bare(title="論文"), bare(title="論文"), bare(title="!!!", year=2020)])
    assert keys == ["paper", "papera", "2020"]
    assert all(re.fullmatch(r"[A-Za-z0-9_:.\-]+", k) for k in keys)


def test_citekey_with_unsafe_characters_is_cleaned_everywhere():
    r = bare(citekey="evil,key}{ \n@misc{x")
    (key,) = ex.unique_keys([r])
    assert key == "evilkeymiscx"
    assert ex.to_bibtex([r]).startswith("@misc{evilkeymiscx,\n")
    assert "ID  - evilkeymiscx\r\n" in ex.to_ris([r])
    stored = ex.to_bibtex([bare(citekey="a b", bibtex="@article{old,\n  title = {T}\n}\n")])
    assert stored.startswith("@article{ab,")


def test_empty_author_parts_and_blank_abstract_are_left_out():
    r = bare(authors=[Author(family="Solo"), Author(family="Doe", given="")], abstract="  \n\t ", venue="")
    ris = ex.to_ris([r])
    assert "AU  - Solo\r\n" in ris and "AU  - Doe\r\n" in ris and "AB  -" not in ris and "JO  -" not in ris
    (item,) = json.loads(ex.to_csl_json([r]))
    assert item["author"] == [{"family": "Solo"}, {"family": "Doe"}] and "abstract" not in item
    assert "container-title" not in item and item["type"] == "article"
    assert "abstract" not in ex.to_bibtex([r])


def test_empty_list_renders_an_empty_document():
    assert ex.render("bibtex", []) == ""
    assert ex.render("ris", []) == ""
    assert json.loads(ex.render("csljson", [])) == []
    with pytest.raises(ValueError):
        ex.render("docx", [])


# ------------------------------------------------------------------ service: values that try to break the format
def test_ris_values_cannot_start_a_new_record():
    evil = "Title\r\nER  - \r\n\r\nTY  - JOUR\r\nTI  - Injected"
    r = bare(title=evil, venue="J\nER  - ", abstract="a\rER  - ", authors=[Author(family="X\nTY  - BOOK")])
    lines = ex.to_ris([r]).split("\r\n")
    assert [ln for ln in lines if ln.startswith("ER")] == ["ER  - "]
    assert [ln for ln in lines if ln.startswith("TY")] == ["TY  - JOUR"]  # the record's own type line only
    # And the importer reads it back as one record.
    parsed = parse_file(ex.to_ris([r]).encode(), "x.ris")
    assert len(parsed.items) == 1 and not parsed.problems


def test_bibtex_values_cannot_close_the_entry():
    r = bare(
        title="Close } here @misc{injected, title={x}} and { unbalanced",
        venue="V}}\n@article{evil,", authors=[Author(family="A}", given="{B")], identifier_type=IdentifierType.doi,
        doi="10.1/a}b{", identifier="10.1/a}b{",
    )
    out = ex.to_bibtex([r])
    lib = bibtexparser.parse_string(out)
    assert not lib.failed_blocks and [e.key for e in lib.entries] == [ex.unique_keys([r])[0]]
    assert "injected" not in [e.key for e in lib.entries] and "evil" not in [e.key for e in lib.entries]
    # Control characters are dropped from field values.
    assert "\x07" not in ex.to_bibtex([bare(title="bell\x07ring")])


def test_csl_json_escapes_control_characters_and_keeps_unicode():
    r = bare(title='Quote " backslash \\ tab\t nul\x00 ü 論文')
    text = ex.to_csl_json([r])
    (item,) = json.loads(text)
    assert item["title"] == r.title and "ü 論文" in text


# ------------------------------------------------------------------ API
async def personal_ws(c) -> str:
    return next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


async def add(c, title, **kw):
    r = await c.post(f"{API}/papers/metadata-only", json={"title": title, **kw})
    assert r.status_code == 201, r.text
    return r.json()


async def test_empty_library_exports_an_empty_document(login, resolver):
    _, c = await login("a@example.com")
    for fmt, body in (("bibtex", ""), ("ris", ""), ("csljson", "[]\n")):
        r = await c.get(f"{API}/export", params={"format": fmt})
        assert r.status_code == 200 and r.text == body, fmt
        assert r.headers["x-total-count"] == "0" and r.headers["cache-control"] == "no-store"


async def test_default_format_is_bibtex_and_bad_filters_are_422(login, resolver):
    _, c = await login("a@example.com")
    await add(c, "Default format")
    r = await c.get(f"{API}/export")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-bibtex")
    assert r.headers["x-total-count"] == "1"
    for params in ({"year": 0}, {"year": 10000}, {"status": "lost"}, {"q": "x" * 201}, {"tag": "t" * 101},
                   {"collection_id": "nope"}, {"workspace_id": "nope"}):
        assert (await c.get(f"{API}/export", params=params)).status_code == 422, params


async def test_trashed_papers_and_their_citekeys_are_not_exported(login, resolver):
    _, c = await login("a@example.com")
    gone = await add(c, "Trashed routing paper", year=2024, authors=[{"family": "Gone"}])
    kept = await add(c, "Kept routing paper", year=2024, authors=[{"family": "Kept"}])
    assert (await c.delete(f"{API}/papers/{gone['id']}")).status_code == 204
    for fmt in ("bibtex", "ris", "csljson"):
        r = await c.get(f"{API}/export", params={"format": fmt, "q": "routing"})
        assert r.status_code == 200 and r.headers["x-total-count"] == "1", fmt
        assert "Trashed routing paper" not in r.text and gone["citekey"] not in r.text, fmt
        assert "Kept routing paper" in r.text and kept["citekey"] in r.text, fmt


async def test_filters_cannot_reach_into_another_workspace(login, resolver):
    _, a = await login("a@example.com")
    _, b = await login("b@example.com")
    secret = await add(b, "Secret of b", tags=["shared-name"])
    await add(a, "Paper of a", tags=["shared-name"])
    # Filters with another user's ids or tag names only narrow the caller's own papers.
    r = await a.get(f"{API}/export", params={"format": "csljson", "tag": "shared-name"})
    assert [i["title"] for i in r.json()] == ["Paper of a"]
    async with get_sessionmaker()() as db:
        from app.models import Collection
        from app.models.collection import paper_collections

        col = Collection(workspace_id=uuid.UUID(secret["workspace_id"]), name="B only")
        db.add(col)
        await db.flush()
        await db.execute(paper_collections.insert().values(paper_id=uuid.UUID(secret["id"]), collection_id=col.id))
        await db.commit()
        cid = str(col.id)
    r = await a.get(f"{API}/export", params={"format": "csljson", "collection_id": cid})
    assert r.status_code == 200 and r.json() == []
    assert (await a.get(f"{API}/export", params={"workspace_id": secret["workspace_id"]})).status_code == 404


async def test_removed_member_can_no_longer_export(login, resolver):
    owner_user, owner = await login("a@example.com")
    lab = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await add(owner, "Lab paper", workspace_id=lab)
    member_user, member = await login("b@example.com")
    await join_workspace(owner, member, lab, "b@example.com", role="viewer")
    r = await member.get(f"{API}/export", params={"format": "csljson"})
    assert [i["title"] for i in r.json()] == ["Lab paper"]  # no workspace_id: every workspace the caller can see
    assert (await owner.delete(f"{API}/workspaces/{lab}/members/{member_user.id}")).status_code == 204
    assert (await member.get(f"{API}/export", params={"workspace_id": lab})).status_code == 404
    assert (await member.get(f"{API}/export", params={"format": "csljson"})).json() == []


async def test_stored_bibtex_that_is_not_an_entry_falls_back_to_a_generated_one(login, resolver):
    _, c = await login("a@example.com")
    p = await add(c, "Odd stored entry", year=2021)
    async with get_sessionmaker()() as db:
        await db.execute(update(Paper).where(Paper.id == uuid.UUID(p["id"])).values(bibtex="% just a comment\n"))
        await db.commit()
    text = (await c.get(f"{API}/export", params={"format": "bibtex"})).text
    assert text.startswith(f"@misc{{{p['citekey']},") and "title = {Odd stored entry}" in text


# ------------------------------------------------------------------ round trip
@pytest.mark.parametrize("fmt,name", [("bibtex", "x.bib"), ("ris", "x.ris"), ("csljson", "x.json")])
async def test_export_then_import_into_another_workspace_round_trips(login, resolver, monkeypatch, fmt, name):
    from app.api.v1 import imports

    monkeypatch.setattr(imports, "COMMIT_RATE_LIMIT", 1000)
    _, c = await login("a@example.com")
    src = await personal_ws(c)
    # Seeded with a DOI and an arXiv id: those are what an export carries for matching (a random BF- id is not).
    seed = (
        "@article{m, title={Clos \\& 100\\% fabrics\\_v2}, author={M{\\\"u}ller, Zo{\\\"e}}, year={2023},"
        " journal={J}, doi={10.4100/clos}}\n"
        "@misc{y, title={論文のタイトル}, author={山田, 太郎}, year={2020}, eprint={2001.00001}, archivePrefix={arXiv}}\n"
    ).encode()
    r = await c.post(f"{API}/imports", files={"file": ("s.bib", seed, "application/octet-stream")})
    assert r.status_code == 200 and r.json()["new"] == 2, r.text
    exported = await c.get(f"{API}/export", params={"format": fmt, "workspace_id": src})
    assert exported.status_code == 200

    lab = (await c.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    files = {"file": (name, exported.content, "application/octet-stream")}
    r = await c.post(f"{API}/imports", files=files, data={"workspace_id": lab})
    assert r.status_code == 200, r.text
    assert (r.json()["new"], r.json()["unreadable"]) == (2, 0)

    def summary(rows):
        return sorted((p["title"], p["year"], p["identifier"]) for p in rows)

    src_rows = (await c.get(f"{API}/papers/light", params={"workspace_id": src})).json()
    lab_rows = (await c.get(f"{API}/papers/light", params={"workspace_id": lab})).json()
    assert summary(lab_rows) == summary(src_rows)
    # Importing the same file back into the source workspace matches every record and adds nothing.
    r = await c.post(f"{API}/imports", files=files, data={"workspace_id": src})
    assert (r.json()["new"], r.json()["matched"]) == (0, 2)
