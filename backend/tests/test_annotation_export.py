from datetime import UTC, datetime, timedelta

from app.services.annotation_export import ExportItem, escape_inline, format_annotations
from tests.helpers import join_workspace

API = "/api/v1"
T0 = datetime(2026, 1, 1, tzinfo=UTC)


def pos(page, y1, x1=10.0, height=800.0):
    return {"boundingRect": {"x1": x1, "y1": y1, "x2": x1 + 100, "y2": y1 + 20, "width": 600, "height": height,
                             "pageNumber": page}, "rects": []}


def item(kind="highlight", page=1, position=None, text=None, comment=None, author="Alice", minutes=0):
    return ExportItem(kind=kind, page_number=page, position=position if position is not None else pos(page, 100),
                      content_text=text, comment=comment, author=author, created_at=T0 + timedelta(minutes=minutes))


# ---------------------------------------------------------------- formatting
def test_order_by_page_then_position():
    md, n = format_annotations([
        item(page=2, position=pos(2, 50), text="page two"),
        item(page=1, position=pos(1, 500), text="lower", minutes=0),
        item(page=1, position=pos(1, 100), text="upper", minutes=5),
        item(kind="note", page=1, position={}, comment="unpositioned note"),
    ])
    assert n == 4
    assert md == (
        "## Annotations\n\n### p. 1\n\n> upper\n\n> lower\n\nunpositioned note\n\n### p. 2\n\n> page two"
    )


def test_position_is_relative_to_page_height():
    # different render scales: 300/1000 is above 300/600
    md, _ = format_annotations([
        item(position=pos(1, 300, height=600), text="B"),
        item(position=pos(1, 300, height=1000), text="A"),
    ])
    assert md.index("> A") < md.index("> B")


def test_escape_and_collapse_pdf_text():
    md, _ = format_annotations([item(text="# Heading\n  ![x](http://evil/x.png) <script>a_b</script>")])
    assert "> \\# Heading \\!\\[x\\](http://evil/x.png) \\<script\\>a\\_b\\</script\\>" in md
    assert "\n#" not in md.replace("\n## Annotations", "").replace("\n### p.", "")
    assert escape_inline("a  \n b") == "a b"


def test_area_comment_and_authors():
    md, n = format_annotations([
        item(kind="area", comment="a figure\n\n- point", author="Alice"),
        item(text="quote", position=pos(1, 200), author="Bob"),
        item(text="   ", position=pos(1, 300)),  # nothing to export
    ])
    assert n == 2
    assert "> *[Area]*\n\na figure\n\n- point\n\n— Alice" in md
    assert "> quote\n\n— Bob" in md


def test_single_author_has_no_name_and_ja_labels():
    md, _ = format_annotations([item(text="x"), item(kind="area", page=3, position=pos(3, 1))], "ja")
    assert md == "## 注釈\n\n### 1 ページ\n\n> x\n\n### 3 ページ\n\n> *[図・範囲]*"


def test_empty():
    assert format_annotations([]) == ("", 0)
    assert format_annotations([item(text="")]) == ("", 0)
    assert format_annotations([item(kind="underline", text="   ")]) == ("", 0)


def test_underline_formatting():
    items = [
        item(kind="highlight", position=pos(1, 100), text="highlighted"),
        item(kind="underline", position=pos(1, 200), text="underlined *a_b*", comment="important"),
        item(kind="underline", position=pos(1, 300), text="   ", comment="comment only"),
    ]
    md_en, n_en = format_annotations(items, "en")
    assert n_en == 3
    assert md_en == (
        "## Annotations\n\n### p. 1\n\n> highlighted\n\n"
        "> *[Underline]* underlined \\*a\\_b\\*\n\nimportant\n\ncomment only"
    )
    md_ja, n_ja = format_annotations(items, "ja")
    assert n_ja == 3
    assert md_ja == (
        "## 注釈\n\n### 1 ページ\n\n> highlighted\n\n"
        "> *[下線]* underlined \\*a\\_b\\*\n\nimportant\n\ncomment only"
    )


# ---------------------------------------------------------------- API
async def add_paper(c, workspace_id=None):
    body = {"title": "Annotated paper"}
    if workspace_id:
        body["workspace_id"] = workspace_id
    r = await c.post(f"{API}/papers/metadata-only", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def annotate(c, pid, page, y1, **kw):
    body = {"kind": "highlight", "page_number": page, "position": pos(page, y1), **kw}
    r = await c.post(f"{API}/papers/{pid}/annotations", json=body)
    assert r.status_code == 201, r.text


async def test_preview_and_append(login, resolver, pat_client):
    _, a = await login("a@example.com")
    pid = await add_paper(a)
    url = f"{API}/papers/{pid}/annotations/export"

    empty = (await a.get(url)).json()
    assert empty == {"markdown": "", "count": 0, "length": 0, "already_in_notes": False}
    r = await a.post(f"{url}-to-notes", json={})
    assert r.status_code == 200 and r.json() == {"appended": False, "count": 0, "notes_length": 0}

    await annotate(a, pid, 2, 10, content_text="second page")
    await annotate(a, pid, 1, 10, content_text="first page", comment="my *comment*")
    await a.patch(f"{API}/papers/{pid}", json={"notes_md": "existing notes"})

    prev = (await a.get(url)).json()
    assert prev["count"] == 2 and not prev["already_in_notes"]
    assert prev["markdown"] == "## Annotations\n\n### p. 1\n\n> first page\n\nmy *comment*\n\n### p. 2\n\n> second page"
    assert prev["length"] == len(prev["markdown"])

    r = await a.post(f"{url}-to-notes", json={})
    assert r.status_code == 200, r.text
    notes = (await a.get(f"{API}/papers/{pid}")).json()["notes_md"]
    assert notes == "existing notes\n\n" + prev["markdown"]
    assert r.json() == {"appended": True, "count": 2, "notes_length": len(notes)}

    # second time: already there, nothing changes
    assert (await a.get(url)).json()["already_in_notes"] is True
    r = await a.post(f"{url}-to-notes", json={})
    assert r.json() == {"appended": False, "count": 2, "notes_length": len(notes)}
    assert (await a.get(f"{API}/papers/{pid}")).json()["notes_md"] == notes

    ja = (await a.get(url, params={"lang": "ja"})).json()["markdown"]
    assert ja.startswith("## 注釈\n\n### 1 ページ")
    assert (await a.get(url, params={"lang": "fr"})).status_code == 422

    ro = await pat_client(a, scopes=("read:papers",))
    assert (await ro.get(url)).status_code == 200
    assert (await ro.post(f"{url}-to-notes", json={})).status_code == 403


async def test_append_into_empty_notes_and_size_cap(login, resolver):
    _, a = await login("a@example.com")
    pid = await add_paper(a)
    await annotate(a, pid, 1, 10, content_text="hello")
    url = f"{API}/papers/{pid}/annotations/export-to-notes"
    assert (await a.post(url, json={"lang": "ja"})).json()["appended"] is True
    assert (await a.get(f"{API}/papers/{pid}")).json()["notes_md"] == "## 注釈\n\n### 1 ページ\n\n> hello"

    big = "n" * 499_990
    await a.patch(f"{API}/papers/{pid}", json={"notes_md": big})
    r = await a.post(url, json={})
    assert r.status_code == 422
    assert (await a.get(f"{API}/papers/{pid}")).json()["notes_md"] == big


async def test_shared_workspace_authors_and_permissions(login, resolver):
    ua, a = await login("a@example.com")
    ub, b = await login("b@example.com")
    _, v = await login("v@example.com")
    _, x = await login("x@example.com")
    ws = (await a.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await join_workspace(a, b, ws, "b@example.com", "editor")
    await join_workspace(a, v, ws, "v@example.com", "viewer")
    pid = await add_paper(a, ws)
    await annotate(a, pid, 1, 10, content_text="from a")
    await annotate(b, pid, 1, 20, content_text="from b")
    url = f"{API}/papers/{pid}/annotations/export"

    md = (await v.get(url)).json()["markdown"]
    assert f"> from a\n\n— {ua.display_name}" in md and f"> from b\n\n— {ub.display_name}" in md

    mine = (await b.get(url, params={"author": "me"})).json()
    assert mine["count"] == 1 and mine["markdown"] == "## Annotations\n\n### p. 1\n\n> from b"

    assert (await v.post(f"{url}-to-notes", json={})).status_code == 404  # viewer
    assert (await x.get(url)).status_code == 404  # outsider
    assert (await x.post(f"{url}-to-notes", json={})).status_code == 404

    r = await b.post(f"{url}-to-notes", json={"author": "me"})
    assert r.status_code == 200 and r.json()["count"] == 1
    assert (await a.get(f"{API}/papers/{pid}")).json()["notes_md"] == mine["markdown"]


async def test_trashed_paper_is_404_and_notes_kept(login, resolver):
    _, a = await login("a@example.com")
    pid = await add_paper(a)
    await annotate(a, pid, 1, 10, content_text="hello")
    await a.patch(f"{API}/papers/{pid}", json={"notes_md": "kept"})
    url = f"{API}/papers/{pid}/annotations/export"

    assert (await a.delete(f"{API}/papers/{pid}")).status_code == 204  # moves it to the trash
    assert (await a.get(url)).status_code == 404
    assert (await a.post(f"{url}-to-notes", json={})).status_code == 404

    assert (await a.post(f"{API}/papers/{pid}/restore")).status_code == 200
    assert (await a.get(f"{API}/papers/{pid}")).json()["notes_md"] == "kept"
    assert (await a.get(url)).json()["count"] == 1
    assert (await a.post(f"{url}-to-notes", json={})).json()["appended"] is True
    assert (await a.get(f"{API}/papers/{pid}")).json()["notes_md"].startswith("kept\n\n## Annotations")


async def test_underline_export_api(login, resolver):
    _, a = await login("a@example.com")
    pid = await add_paper(a)
    await annotate(a, pid, 1, 10, kind="highlight", content_text="hi")
    await annotate(a, pid, 1, 20, kind="underline", content_text="ul", comment="key point")
    url = f"{API}/papers/{pid}/annotations/export"

    en = (await a.get(url)).json()
    assert en["count"] == 2
    assert en["markdown"] == "## Annotations\n\n### p. 1\n\n> hi\n\n> *[Underline]* ul\n\nkey point"
    ja = (await a.get(url, params={"lang": "ja"})).json()
    assert ja["markdown"] == "## 注釈\n\n### 1 ページ\n\n> hi\n\n> *[下線]* ul\n\nkey point"
    assert (await a.post(f"{url}-to-notes", json={})).json()["appended"] is True
    assert (await a.get(f"{API}/papers/{pid}")).json()["notes_md"] == en["markdown"]


async def test_underline_permissions_pat_and_trash(login, pat_client, resolver):
    _, owner = await login("ul-owner@example.com")
    ed1_user, ed1 = await login("ul-ed1@example.com")
    ed2_user, ed2 = await login("ul-ed2@example.com")
    viewer_user, viewer = await login("ul-viewer@example.com")
    _, outsider = await login("ul-outsider@example.com")

    ws = (await owner.post(f"{API}/workspaces", json={"name": "UL Lab"})).json()["id"]
    await join_workspace(owner, ed1, ws, ed1_user.email, "editor")
    await join_workspace(owner, ed2, ws, ed2_user.email, "editor")
    await join_workspace(owner, viewer, ws, viewer_user.email, "viewer")
    pid = await add_paper(owner, ws)

    body = {"kind": "underline", "page_number": 1, "position": pos(1, 50), "content_text": "claim", "color": "#93c5fd"}
    assert (await viewer.post(f"{API}/papers/{pid}/annotations", json=body)).status_code == 404
    assert (await outsider.post(f"{API}/papers/{pid}/annotations", json=body)).status_code == 404

    ro = await pat_client(ed1, scopes=("read:papers",))
    assert (await ro.post(f"{API}/papers/{pid}/annotations", json=body)).status_code == 403

    created = await ed1.post(f"{API}/papers/{pid}/annotations", json=body)
    assert created.status_code == 201
    aid = created.json()["id"]

    # Other editor and viewer cannot modify/delete (403); outsider gets 404
    assert (await ed2.patch(f"{API}/annotations/{aid}", json={"comment": "no"})).status_code == 403
    assert (await ed2.delete(f"{API}/annotations/{aid}")).status_code == 403
    assert (await viewer.patch(f"{API}/annotations/{aid}", json={"comment": "no"})).status_code == 403
    assert (await viewer.delete(f"{API}/annotations/{aid}")).status_code == 403
    assert (await outsider.patch(f"{API}/annotations/{aid}", json={"comment": "no"})).status_code == 404
    assert (await ro.patch(f"{API}/annotations/{aid}", json={"comment": "no"})).status_code == 403
    assert (await ro.delete(f"{API}/annotations/{aid}")).status_code == 403

    # Trashed paper returns 404 for underline annotation endpoints; restore restores access
    assert (await owner.delete(f"{API}/papers/{pid}")).status_code == 204
    assert (await ed1.patch(f"{API}/annotations/{aid}", json={"comment": "x"})).status_code == 404
    assert (await owner.post(f"{API}/papers/{pid}/restore")).status_code == 200
    assert (await owner.delete(f"{API}/annotations/{aid}")).status_code == 204


async def test_export_author_me_empty_invalid_params_and_exact_size_cap(login, resolver):
    _, owner = await login("exp-owner@example.com")
    ed_user, ed = await login("exp-ed@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Exp Lab"})).json()["id"]
    await join_workspace(owner, ed, ws, ed_user.email, "editor")
    pid = await add_paper(owner, ws)
    await annotate(owner, pid, 1, 10, content_text="owner note")

    url = f"{API}/papers/{pid}/annotations/export"
    # Editor has no annotations of their own: author=me yields empty and does not append
    prev_me = (await ed.get(url, params={"author": "me"})).json()
    assert prev_me == {"markdown": "", "count": 0, "length": 0, "already_in_notes": False}
    r_me = await ed.post(f"{url}-to-notes", json={"author": "me"})
    assert r_me.status_code == 200 and r_me.json() == {"appended": False, "count": 0, "notes_length": 0}

    # Invalid author param -> 422
    assert (await ed.get(url, params={"author": "someone"})).status_code == 422
    assert (await ed.post(f"{url}-to-notes", json={"author": "someone"})).status_code == 422

    # Exact size cap: len(existing) + 2 ("\n\n") + len(markdown) == 500_000 succeeds
    md = (await owner.get(url)).json()["markdown"]
    exact_existing = "x" * (500_000 - len(md) - 2)
    assert (await owner.patch(f"{API}/papers/{pid}", json={"notes_md": exact_existing})).status_code == 200
    r_ok = await owner.post(f"{url}-to-notes", json={})
    assert r_ok.status_code == 200 and r_ok.json() == {"appended": True, "count": 1, "notes_length": 500_000}


# ---------------------------------------------------------------- boundaries (#154)
async def test_trashed_paper_hides_annotation_list_and_restore_keeps_them(login, resolver):
    _, owner = await login("tr-owner@example.com")
    vu, viewer = await login("tr-viewer@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Trash Lab"})).json()["id"]
    await join_workspace(owner, viewer, ws, vu.email, "viewer")
    pid = await add_paper(owner, ws)
    await annotate(owner, pid, 1, 10, content_text="kept", comment="c")
    url = f"{API}/papers/{pid}/annotations"
    before = (await owner.get(url)).json()

    assert (await owner.delete(f"{API}/papers/{pid}")).status_code == 204
    for c in (owner, viewer):
        assert (await c.get(url)).status_code == 404
        assert (await c.get(f"{url}/export")).status_code == 404
    assert (await owner.post(url, json={"kind": "highlight", "page_number": 1, "position": pos(1, 50)})).status_code == 404

    assert (await owner.post(f"{API}/papers/{pid}/restore")).status_code == 200
    after = (await viewer.get(url)).json()
    assert after == before  # same rows, same content, nothing touched by the round trip

    # permanent delete removes the annotations with the paper
    aid = before[0]["id"]
    assert (await owner.delete(f"{API}/papers/{pid}")).status_code == 204
    assert (await owner.delete(f"{API}/papers/{pid}/permanent")).status_code == 204
    assert (await owner.patch(f"{API}/annotations/{aid}", json={"comment": "x"})).status_code == 404
    assert (await owner.delete(f"{API}/annotations/{aid}")).status_code == 404
    assert (await owner.get(url)).status_code == 404


async def test_annotation_roles_do_not_cross_workspaces(login, resolver):
    ua, a = await login("xw-a@example.com")
    ub, b = await login("xw-b@example.com")
    ws_a = (await a.post(f"{API}/workspaces", json={"name": "A Lab"})).json()["id"]
    ws_b = (await b.post(f"{API}/workspaces", json={"name": "B Lab"})).json()["id"]
    # b owns B Lab but is only an editor in A Lab; a owns A Lab but is only a viewer in B Lab
    await join_workspace(a, b, ws_a, ub.email, "editor")
    await join_workspace(b, a, ws_b, ua.email, "viewer")
    pa = await add_paper(a, ws_a)
    pb = await add_paper(b, ws_b)
    await annotate(a, pa, 1, 10, content_text="by a in A")
    await annotate(b, pb, 1, 10, content_text="by b in B")
    a_ann = (await a.get(f"{API}/papers/{pa}/annotations")).json()[0]["id"]
    b_ann = (await b.get(f"{API}/papers/{pb}/annotations")).json()[0]["id"]

    # being an owner elsewhere grants nothing here
    assert (await b.patch(f"{API}/annotations/{a_ann}", json={"comment": "x"})).status_code == 403
    assert (await b.delete(f"{API}/annotations/{a_ann}")).status_code == 403
    assert (await a.patch(f"{API}/annotations/{b_ann}", json={"comment": "x"})).status_code == 403
    assert (await a.delete(f"{API}/annotations/{b_ann}")).status_code == 403
    body = {"kind": "highlight", "page_number": 1, "position": pos(1, 50)}
    assert (await a.post(f"{API}/papers/{pb}/annotations", json=body)).status_code == 404

    # personal workspaces are private to their owner
    pp = await add_paper(a)
    await annotate(a, pp, 1, 10, content_text="private")
    p_ann = (await a.get(f"{API}/papers/{pp}/annotations")).json()[0]["id"]
    assert (await b.get(f"{API}/papers/{pp}/annotations")).status_code == 404
    assert (await b.get(f"{API}/papers/{pp}/annotations/export")).status_code == 404
    assert (await b.patch(f"{API}/annotations/{p_ann}", json={"comment": "x"})).status_code == 404

    # once removed from A Lab, b loses even their own annotations there (404), but they stay for A Lab
    b_in_a = (await b.post(f"{API}/papers/{pa}/annotations", json=body)).json()["id"]
    assert (await a.delete(f"{API}/workspaces/{ws_a}/members/{ub.id}")).status_code == 204
    assert (await b.patch(f"{API}/annotations/{b_in_a}", json={"comment": "x"})).status_code == 404
    assert (await b.delete(f"{API}/annotations/{b_in_a}")).status_code == 404
    assert (await b.get(f"{API}/papers/{pa}/annotations")).status_code == 404
    listed = (await a.get(f"{API}/papers/{pa}/annotations")).json()
    assert b_in_a in {x["id"] for x in listed}
    assert (await a.delete(f"{API}/annotations/{b_in_a}")).status_code == 204  # the owner can still clean up


async def test_unknown_ids_are_404(login, resolver):
    import uuid

    _, a = await login("unk@example.com")
    missing = uuid.uuid4()
    body = {"kind": "highlight", "page_number": 1, "position": pos(1, 50)}
    assert (await a.get(f"{API}/papers/{missing}/annotations")).status_code == 404
    assert (await a.post(f"{API}/papers/{missing}/annotations", json=body)).status_code == 404
    assert (await a.patch(f"{API}/annotations/{missing}", json={"comment": "x"})).status_code == 404
    assert (await a.delete(f"{API}/annotations/{missing}")).status_code == 404
    assert (await a.patch(f"{API}/annotations/not-a-uuid", json={"comment": "x"})).status_code == 422
