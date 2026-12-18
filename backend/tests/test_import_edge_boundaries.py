"""More boundary cases of the file import (metadata only, ``/api/v1/imports``) that test_import_api.py and
test_import_boundaries.py do not cover: webhooks only on a real commit, the exact file-size boundary, the per-user
parse slot on every error path, near-empty files, format sniffing through the API, hostile file names, the
session-only CSRF check, the role checked on every request, rate-limit buckets, and papers that change (created,
trashed, restored, deleted) while the file is being parsed."""

import uuid

import pytest

from app.core.redis import get_redis
from tests.helpers import join_workspace, make_meta

API = "/api/v1"


@pytest.fixture(autouse=True)
def _relaxed_rate_limits(monkeypatch):
    from app.api.v1 import imports

    monkeypatch.setattr(imports, "PREVIEW_RATE_LIMIT", 1000)
    monkeypatch.setattr(imports, "COMMIT_RATE_LIMIT", 1000)


@pytest.fixture
def emitted(monkeypatch):
    """Record ``webhooks.emit`` calls made by the import route as ``(workspace_id, type, [ids])``."""
    from app.api.v1 import imports

    calls = []

    async def emit(workspace_id, event_type, subject_ids, **kw):
        calls.append((str(workspace_id), event_type, [str(i) for i in subject_ids]))

    monkeypatch.setattr(imports.webhooks, "emit", emit)
    return calls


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


def slot_key(user) -> str:
    return f"bf:import:parsing:{user.id}"


# ------------------------------------------------------------------ webhooks
async def test_preview_never_emits_and_commit_emits_only_new_papers(login, emitted):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    await ok(c, "", b"@article{old, title={Already here}, doi={10.4100/old}}\n")
    emitted.clear()

    bib = (
        b"@article{old, title={Already here}, doi={10.4100/old}}\n"  # matched
        b"@article{fresh, title={Brand new}, doi={10.4100/new}}\n"  # new
        b"@article{broken, author={Nobody}}\n"  # unreadable
    )
    pv = await ok(c, "/preview", bib)
    assert (pv["new"], pv["matched"], pv["unreadable"]) == (1, 1, 1)
    assert emitted == []  # a preview writes nothing and announces nothing

    done = await ok(c, "", bib)
    assert (done["new"], done["matched"], done["unreadable"]) == (1, 1, 1)
    fresh = next(p for p in await papers(c) if p["identifier"] == "10.4100/new")
    assert [(w, t, ids) for w, t, ids in emitted if ids] == [(ws, "paper.created", [fresh["id"]])]


async def test_rejected_commit_emits_nothing(login, emitted, monkeypatch):
    from app.api.v1 import imports

    _, c = await login("a@example.com")
    assert (await post(c, "", b"just some text", "notes.txt")).status_code == 422
    monkeypatch.setattr(imports, "MAX_ITEMS", 1)
    two = b"@article{a, title={A}, doi={10.4101/a}}\n@article{b, title={B}, doi={10.4101/b}}\n"
    assert (await post(c, "", two)).status_code == 422
    assert emitted == [] and await papers(c) == []


# ------------------------------------------------------------------ size and near-empty files
async def test_file_size_limit_is_inclusive_to_the_byte(login, monkeypatch):
    from app.api.v1 import imports

    monkeypatch.setattr(imports, "MAX_IMPORT_FILE", 200)
    _, c = await login("a@example.com")
    entry = b"@article{k, title={Exactly at the limit}, doi={10.4102/edge}}\n"
    exact = entry + b"\n" * (200 - len(entry))
    assert len(exact) == 200
    assert (await ok(c, "/preview", exact))["new"] == 1
    r = await post(c, "", exact + b"\n")
    assert r.status_code == 413 and "4 MiB" in r.json()["detail"]
    assert await papers(c) == []
    assert (await ok(c, "", exact))["new"] == 1


@pytest.mark.parametrize(
    ("data", "name"),
    [
        (b"", "x.bib"),
        (b"\t\r\n \x0b\x0c", "x.bib"),
        (b"\xef\xbb\xbf", "x.bib"),  # UTF-8 BOM only
        (b"\xef\xbb\xbf \n", "x.ris"),
        (b"\xff\xfe", "x.ris"),  # UTF-16 BOM only
        (b"[]", "x.json"),
        (b'{"items": []}', "x.json"),
        (b"@comment{only a comment}\n", "x.bib"),
        (b"<x/>", "x.xml"),
    ],
)
async def test_empty_or_contentless_files_are_422_and_write_nothing(login, data, name):
    _, c = await login("a@example.com")
    for path in ("/preview", ""):
        r = await post(c, path, data, name)
        assert r.status_code == 422, (path, r.text)
    assert await papers(c) == []


# ------------------------------------------------------------------ the parse slot
async def test_parse_slot_is_released_or_never_taken_on_every_error(login, monkeypatch):
    from app.api.v1 import imports

    user, c = await login("a@example.com")
    key = slot_key(user)
    assert (await post(c, "", b"   \n")).status_code == 422  # empty: rejected before the slot
    assert await get_redis().get(key) is None
    monkeypatch.setattr(imports, "MAX_IMPORT_FILE", 10)
    assert (await post(c, "", b"@article{k, title={T}}\n")).status_code == 413  # too large: before the slot
    assert await get_redis().get(key) is None
    monkeypatch.setattr(imports, "MAX_IMPORT_FILE", 4 * 1024 * 1024)
    assert (await post(c, "", b"[1, 2", "x.json")).status_code == 422  # parse error: slot given back
    assert await get_redis().get(key) is None
    monkeypatch.setattr(imports, "MAX_ITEMS", 1)
    two = b"@article{a, title={A}, doi={10.4103/a}}\n@article{b, title={B}, doi={10.4103/b}}\n"
    assert (await post(c, "", two)).status_code == 422  # too many records: after the slot was released
    assert await get_redis().get(key) is None
    assert (await post(c, "", two, workspace_id=str(uuid.uuid4()))).status_code == 404  # before the slot
    assert await get_redis().get(key) is None


async def test_parse_slot_is_per_user(login):
    user_a, a = await login("a@example.com")
    _, b = await login("b@example.com")
    await get_redis().set(slot_key(user_a), 1)
    try:
        assert (await post(a, "/preview", b"@article{k, title={T}, doi={10.4104/t}}\n")).status_code == 429
        assert (await ok(b, "", b"@article{k, title={T}, doi={10.4104/t}}\n"))["new"] == 1  # another user is not held
    finally:
        await get_redis().delete(slot_key(user_a))


# ------------------------------------------------------------------ format sniffing and file names
async def test_content_wins_over_the_file_extension(login):
    _, c = await login("a@example.com")
    bib = b"@article{bibkey, title={BibTeX named ris}, doi={10.4105/bib}}\n"
    assert (await ok(c, "/preview", bib, "refs.ris"))["format"] == "bibtex"
    ris = b"TY  - JOUR\nTI  - RIS named json\nDO  - 10.4105/ris\nER  - \n"
    assert (await ok(c, "/preview", ris, "refs.json"))["format"] == "ris"
    csl = b'[{"type": "article-journal", "title": "CSL named bib", "DOI": "10.4105/csl"}]'
    assert (await ok(c, "/preview", csl, "refs.bib"))["format"] == "csljson"
    # Content that looks like JSON is read as JSON whatever the name says: broken JSON is a 422, not BibTeX.
    assert (await post(c, "/preview", b"{not json, @article{k, title={T}}", "refs.bib")).status_code == 422
    # The extension only decides when the content says nothing; a .xml that is not RDF is refused.
    assert (await post(c, "/preview", b"<html><body>hi</body></html>", "refs.xml")).status_code == 422
    assert await papers(c) == []


@pytest.mark.parametrize(
    "name",
    [
        "../../../../etc/passwd.bib",
        "..\\..\\windows\\refs.bib",
        "/absolute/path/refs.bib",
        "a" * 1000 + ".bib",
        "refs",  # no extension: the content decides
        ".bib",
        "refs.BIB;rm -rf",
        "réfs ✓ (2024).bib",
    ],
)
async def test_hostile_or_odd_file_names_are_only_a_hint(login, storage, name):
    _, c = await login("a@example.com")
    bib = b"@article{named, title={Odd file name}, doi={10.4106/name}}\n"
    done = await ok(c, "", bib, name)
    assert (done["format"], done["new"]) == ("bibtex", 1)
    (p,) = await papers(c)
    assert p["has_pdf"] is False and p["relative_file_path"] is None
    for root in (storage.library, storage.watch, storage.imports):
        assert not root.exists() or not any(root.rglob("*")), root  # the name is never used as a path


# ------------------------------------------------------------------ authentication and roles
async def test_cookie_import_from_a_foreign_or_missing_origin_is_403(login, make_client):
    _, c = await login("a@example.com")
    bib = b"@article{k, title={CSRF}, doi={10.4107/csrf}}\n"
    for origin in ("https://evil.example.net", None):
        other = make_client(origin=origin)
        other.cookies = c.cookies
        for path in ("/preview", ""):
            assert (await post(other, path, bib)).status_code == 403, (origin, path)
    assert await papers(c) == []


async def test_pat_without_write_scope_cannot_preview_either(login, pat_client):
    _, c = await login("a@example.com")
    bib = b"@article{k, title={T}, doi={10.4108/t}}\n"
    for scopes in (("read:papers",), ("use:ai",), ("read:papers", "use:ai")):
        client = await pat_client(c, scopes=scopes)
        for path in ("/preview", ""):
            assert (await post(client, path, bib)).status_code == 403, (scopes, path)
    assert await papers(c) == []


async def test_role_is_checked_on_every_request(login):
    _, owner = await login("a@example.com")
    lab = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    editor_user, editor = await login("e@example.com")
    await join_workspace(owner, editor, lab, "e@example.com", role="editor")
    assert (await ok(editor, "", b"@article{k1, title={While editor}, doi={10.4109/1}}\n", workspace_id=lab))["new"] == 1

    r = await owner.patch(f"{API}/workspaces/{lab}/members/{editor_user.id}", json={"role": "viewer"})
    assert r.status_code == 200, r.text
    second = b"@article{k2, title={After demotion}, doi={10.4109/2}}\n"
    for path in ("/preview", ""):
        assert (await post(editor, path, second, workspace_id=lab)).status_code == 404

    assert (await owner.delete(f"{API}/workspaces/{lab}/members/{editor_user.id}")).status_code == 204
    for path in ("/preview", ""):
        assert (await post(editor, path, second, workspace_id=lab)).status_code == 404
    assert [p["title"] for p in await papers(owner, workspace_id=lab)] == ["While editor"]


async def test_nul_or_padded_workspace_id_is_422(login):
    _, c = await login("a@example.com")
    ws = await personal_ws(c)
    bib = b"@article{k, title={T}, doi={10.4110/t}}\n"
    for bad in (ws + "\x00", "\x00", ws[:-1], ws + "0"):
        assert (await post(c, "", bib, workspace_id=bad)).status_code == 422, repr(bad)
    assert await papers(c) == []


# ------------------------------------------------------------------ rate limits
async def test_rate_limit_buckets_are_per_action_and_per_user_not_per_workspace(login, monkeypatch):
    from app.api.v1 import imports

    monkeypatch.setattr(imports, "PREVIEW_RATE_LIMIT", 2)
    _, a = await login("a@example.com")
    lab = (await a.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    bib = b"@article{k, title={T}, doi={10.4111/t}}\n"
    assert [(await post(a, "/preview", bib)).status_code for _ in range(2)] == [200, 200]
    assert (await post(a, "/preview", bib, workspace_id=lab)).status_code == 429  # another workspace, same user
    assert (await ok(a, "", bib, workspace_id=lab))["new"] == 1  # the commit bucket is separate
    _, b = await login("b@example.com")
    assert (await post(b, "/preview", bib)).status_code == 200  # another user is not held


# ------------------------------------------------------------------ papers changing while the file is parsed
@pytest.fixture
def during_parse(monkeypatch):
    """``during_parse.hook = async fn`` runs after the file was parsed, before it is matched and applied."""
    from types import SimpleNamespace

    from app.api.v1 import imports

    state = SimpleNamespace(hook=None)
    real = imports.parse_file_isolated

    async def parse(data, filename):
        parsed = await real(data, filename)
        if state.hook:
            hook, state.hook = state.hook, None
            await hook()
        return parsed

    monkeypatch.setattr(imports, "parse_file_isolated", parse)
    return state


async def test_paper_created_during_the_parse_is_matched_not_duplicated(login, resolver, during_parse):
    _, c = await login("a@example.com")
    resolver.add(make_meta(identifier="10.4112/race", title="Created meanwhile", year=2020))

    async def create():
        r = await c.post(f"{API}/papers/metadata-only", json={"identifier": "10.4112/race", "tags": ["mine"]})
        assert r.status_code == 201, r.text

    during_parse.hook = create
    done = await ok(c, "", b"@article{k, title={From the file}, doi={10.4112/RACE}, keywords={imported}}\n")
    assert (done["new"], done["matched"], done["unreadable"]) == (0, 1, 0)
    (p,) = await papers(c)
    assert p["title"] == "Created meanwhile" and sorted(p["tags"]) == ["imported", "mine"]


async def test_paper_trashed_during_the_parse_is_reported_not_revived(login, during_parse):
    _, c = await login("a@example.com")
    await ok(c, "", b"@article{k, title={Will be trashed}, doi={10.4113/t}}\n")
    (p,) = await papers(c)

    async def trash():
        assert (await c.delete(f"{API}/papers/{p['id']}")).status_code == 204

    during_parse.hook = trash
    done = await ok(c, "", b"@article{k, title={Will be trashed}, doi={10.4113/t}, keywords={late}}\n")
    assert (done["new"], done["matched"], done["unreadable"]) == (0, 0, 1)
    assert done["problems"][0]["reason"] == "in trash"
    assert await papers(c) == []
    trashed = (await c.get(f"{API}/papers/trash")).json()
    assert [t["id"] for t in trashed] == [p["id"]]


async def test_paper_restored_during_the_parse_is_matched(login, during_parse):
    _, c = await login("a@example.com")
    await ok(c, "", b"@article{k, title={Restored}, doi={10.4114/r}}\n")
    (p,) = await papers(c)
    assert (await c.delete(f"{API}/papers/{p['id']}")).status_code == 204

    async def restore():
        assert (await c.post(f"{API}/papers/{p['id']}/restore")).status_code == 200

    during_parse.hook = restore
    done = await ok(c, "", b"@article{k, title={Restored}, doi={10.4114/r}, keywords={back}}\n")
    assert (done["new"], done["matched"], done["unreadable"]) == (0, 1, 0)
    (again,) = await papers(c)
    assert again["id"] == p["id"] and again["tags"] == ["back"]


async def test_paper_deleted_for_good_during_the_parse_is_imported_anew(login, during_parse):
    _, c = await login("a@example.com")
    await ok(c, "", b"@article{gone, title={Deleted for good}, doi={10.4115/g}}\n")
    (p,) = await papers(c)
    assert (await c.delete(f"{API}/papers/{p['id']}")).status_code == 204

    async def purge():
        assert (await c.delete(f"{API}/papers/{p['id']}/permanent")).status_code == 204

    during_parse.hook = purge
    done = await ok(c, "", b"@article{gone, title={Deleted for good}, doi={10.4115/g}}\n")
    assert (done["new"], done["matched"], done["unreadable"]) == (1, 0, 0)
    (fresh,) = await papers(c)
    assert fresh["id"] != p["id"] and fresh["citekey"] == "gone"  # the citekey was freed with the paper
