import json
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.schemas.annotation import AnnotationCreate, AnnotationPatch
from app.services.annotation_export import ExportItem, format_annotations
from tests.helpers import join_workspace

API = "/api/v1"
T0 = datetime(2026, 1, 1, tzinfo=UTC)


def ink_position(
    *,
    page: int = 1,
    paths: list[str] | None = None,
    stroke_width: float = 4,
    version: object = 1,
    bounding_rect: dict | None = None,
    extra_ink: dict | None = None,
) -> dict:
    rect = (
        bounding_rect
        if bounding_rect is not None
        else {"x1": 96.0, "y1": 196.0, "x2": 304.0, "y2": 264.0, "width": 1000.0, "height": 1414.0, "pageNumber": page}
    )
    ink: dict = {
        "version": version,
        "strokeWidth": stroke_width,
        "paths": paths if paths is not None else ["M 100 200 L 200 230 L 300 260"],
    }
    if extra_ink:
        ink.update(extra_ink)
    return {"boundingRect": rect, "rects": [], "ink": ink}


# ---------------------------------------------------------------- schema validation
def test_valid_ink_paths_accepted():
    pos = ink_position(
        paths=[
            "M 0 0 L 1000 1414",
            "M 10.5 20.2 Q 50 60 100.5 200.5 L 120 220",
        ],
        stroke_width=0.5,
    )
    ann = AnnotationCreate(kind="area", page_number=1, position=pos, color="#ef4444")
    assert ann.position["ink"]["strokeWidth"] == 0.5
    assert len(ann.position["ink"]["paths"]) == 2


@pytest.mark.parametrize(
    "bad_path",
    [
        "",
        "   ",
        "L 100 200",  # missing initial M
        "M 100 200",  # no L or Q drawing segment
        "M 100",  # incomplete M
        "M 100 200 L 300",  # incomplete L
        "M 100 200 Q 150 210 200",  # incomplete Q
        "M 100 200 L 300 250 400",  # trailing stray arg
        "M 100 200 Z",  # unsupported command
        "M 100 200 C 110 210 120 220 130 230",  # unsupported command
        "M 100 200 l 10 10",  # lowercase relative command rejected
        "M -1 200 L 100 200",  # negative coordinate
        "M 100 200 L 1000.1 200",  # x > width
        "M 100 200 L 200 1415",  # y > height
        "M 1e2 200 L 200 250",  # scientific notation rejected
        "M NaN 200 L 200 250",
        "M 100,200 L 200,250",  # comma-separated rejected
        "M 100 200 L 200 250 <script>alert(1)</script>",
        "javascript:alert(1)",
    ],
)
def test_invalid_ink_paths_rejected(bad_path):
    with pytest.raises(ValidationError):
        AnnotationCreate(kind="area", page_number=1, position=ink_position(paths=[bad_path]))


@pytest.mark.parametrize(
    "bad_position",
    [
        {"boundingRect": {"x1": 0, "y1": 0, "x2": 10, "y2": 10, "width": 100, "height": 100, "pageNumber": 1}, "ink": None},
        {"boundingRect": {"x1": 0, "y1": 0, "x2": 10, "y2": 10, "width": 100, "height": 100, "pageNumber": 1}, "ink": "bad"},
        {"ink": {"version": 1, "strokeWidth": 3, "paths": ["M 1 1 L 2 2"]}},  # missing boundingRect
        ink_position(version=2),
        ink_position(version=True),
        ink_position(stroke_width=0),
        ink_position(stroke_width=33),
        ink_position(stroke_width=True),
        ink_position(paths=[]),
        ink_position(extra_ink={"onload": "alert(1)"}),
        ink_position(
            bounding_rect={"x1": 200, "y1": 100, "x2": 100, "y2": 200, "width": 1000, "height": 1000, "pageNumber": 1}
        ),  # x2 <= x1
        ink_position(
            bounding_rect={"x1": 0, "y1": 0, "x2": 1001, "y2": 100, "width": 1000, "height": 1000, "pageNumber": 1}
        ),  # x2 > width
    ],
)
def test_invalid_ink_metadata_rejected(bad_position):
    with pytest.raises(ValidationError):
        AnnotationCreate(kind="area", page_number=1, position=bad_position)


@pytest.mark.parametrize("kind", ["highlight", "underline", "note"])
def test_ink_only_allowed_for_area_kind(kind):
    with pytest.raises(ValidationError):
        AnnotationCreate(kind=kind, page_number=1, position=ink_position())


def test_ink_page_number_mismatch_rejected():
    with pytest.raises(ValidationError):
        AnnotationCreate(kind="area", page_number=2, position=ink_position(page=1))


def test_ink_too_many_points_rejected():
    # 5001 points (1 M + 5000 L) exceeds MAX_INK_POINTS (5000)
    many = "M 1 1 " + " ".join("L 2 2" for _ in range(5000))
    with pytest.raises(ValidationError):
        AnnotationCreate(kind="area", page_number=1, position=ink_position(paths=[many]))


def test_patch_validates_ink_position():
    with pytest.raises(ValidationError):
        AnnotationPatch(position=ink_position(paths=["<svg onload=alert(1)>"]))


# ---------------------------------------------------------------- export formatting
def test_export_formats_handwriting_distinctly():
    items = [
        ExportItem(
            kind="area",
            page_number=1,
            position=ink_position(page=1),
            content_text=None,
            comment="margin sketch",
            author="Alice",
            created_at=T0,
        ),
        ExportItem(
            kind="area",
            page_number=1,
            position={"boundingRect": {"x1": 10, "y1": 400, "x2": 100, "y2": 500, "width": 1000, "height": 1414, "pageNumber": 1}, "rects": []},
            content_text=None,
            comment=None,
            author="Alice",
            created_at=T0,
        ),
    ]
    md_en, n_en = format_annotations(items, "en")
    assert n_en == 2
    assert "> *[Handwriting]*\n\nmargin sketch" in md_en
    assert "> *[Area]*" in md_en

    md_ja, n_ja = format_annotations(items, "ja")
    assert n_ja == 2
    assert "> *[手書き]*\n\nmargin sketch" in md_ja
    assert "> *[図・範囲]*" in md_ja


# ---------------------------------------------------------------- API & authorization
async def test_handwriting_crud_validation_and_authorization(login, pat_client, resolver):
    _, owner = await login("ink-owner@example.com")
    ed1_user, ed1 = await login("ink-ed1@example.com")
    ed2_user, ed2 = await login("ink-ed2@example.com")
    viewer_user, viewer = await login("ink-viewer@example.com")
    _, outsider = await login("ink-outsider@example.com")

    ws = (await owner.post(f"{API}/workspaces", json={"name": "Ink Lab"})).json()
    await join_workspace(owner, ed1, ws["id"], ed1_user.email, "editor")
    await join_workspace(owner, ed2, ws["id"], ed2_user.email, "editor")
    await join_workspace(owner, viewer, ws["id"], viewer_user.email, "viewer")

    paper = (
        await owner.post(f"{API}/papers/metadata-only", json={"title": "Ink Paper", "workspace_id": ws["id"]})
    ).json()
    pid = paper["id"]
    url = f"{API}/papers/{pid}/annotations"

    valid_body = {
        "kind": "area",
        "page_number": 2,
        "position": ink_position(page=2, stroke_width=4),
        "color": "#ef4444",
        "comment": "see diagram",
    }

    # Viewer and outsider cannot create (get_paper_for_user returns 404 when role is insufficient)
    assert (await viewer.post(url, json=valid_body)).status_code == 404
    assert (await outsider.post(url, json=valid_body)).status_code == 404

    # Invalid path data is rejected with 422
    bad_body = {**valid_body, "position": ink_position(page=2, paths=["M 10 10 <script>"])}
    assert (await ed1.post(url, json=bad_body)).status_code == 422
    bad_kind = {**valid_body, "kind": "highlight"}
    assert (await ed1.post(url, json=bad_kind)).status_code == 422

    # Editor creates handwriting annotation
    created = await ed1.post(url, json=valid_body)
    assert created.status_code == 201, created.text
    ann = created.json()
    assert ann["kind"] == "area"
    assert ann["page_number"] == 2
    assert ann["color"] == "#ef4444"
    assert ann["position"]["ink"]["paths"] == ["M 100 200 L 200 230 L 300 260"]
    assert ann["position"]["ink"]["strokeWidth"] == 4

    # Viewer and owner can list; outsider gets 404
    listed = await viewer.get(url)
    assert listed.status_code == 200
    assert len(listed.json()) == 1 and listed.json()[0]["id"] == ann["id"]
    assert (await outsider.get(url)).status_code == 404

    # Authorization on PATCH / DELETE
    aurl = f"{API}/annotations/{ann['id']}"
    assert (await viewer.patch(aurl, json={"comment": "no"})).status_code == 403
    assert (await viewer.delete(aurl)).status_code == 403
    assert (await ed2.patch(aurl, json={"comment": "no"})).status_code == 403
    assert (await ed2.delete(aurl)).status_code == 403
    assert (await outsider.patch(aurl, json={"comment": "no"})).status_code == 404
    assert (await outsider.delete(aurl)).status_code == 404

    # Author can patch color, comment, and valid ink position; invalid ink patch is rejected
    assert (await ed1.patch(aurl, json={"position": ink_position(page=2, paths=["BAD"])})).status_code == 422
    assert (await ed1.patch(aurl, json={"position": ink_position(page=3)})).status_code == 422
    patched = await ed1.patch(
        aurl,
        json={"color": "#2563eb", "comment": "updated", "position": ink_position(page=2, stroke_width=7)},
    )
    assert patched.status_code == 200
    assert patched.json()["color"] == "#2563eb"
    assert patched.json()["position"]["ink"]["strokeWidth"] == 7

    # Cannot attach ink position to an existing highlight annotation via PATCH
    hl = (
        await ed1.post(
            url,
            json={"kind": "highlight", "page_number": 1, "position": {"boundingRect": {"x1": 1, "y1": 1, "x2": 10, "y2": 10, "width": 100, "height": 100, "pageNumber": 1}, "rects": []}, "content_text": "hi"},
        )
    ).json()
    assert (await ed1.patch(f"{API}/annotations/{hl['id']}", json={"position": ink_position(page=1)})).status_code == 422

    # PAT scopes respected
    ro_pat = await pat_client(ed1, scopes=("read:papers",))
    assert (await ro_pat.get(url)).status_code == 200
    assert (await ro_pat.post(url, json=valid_body)).status_code == 403
    rw_pat = await pat_client(ed1, scopes=("write:papers",))
    pat_ann = await rw_pat.post(url, json=valid_body)
    assert pat_ann.status_code == 201
    assert (await rw_pat.delete(f"{API}/annotations/{pat_ann.json()['id']}")).status_code == 204

    # Workspace owner can delete another member's handwriting annotation
    assert (await owner.delete(aurl)).status_code == 204
    remaining = (await owner.get(url)).json()
    assert [x["id"] for x in remaining] == [hl["id"]]


def test_ink_exact_boundaries_and_multi_subpath():
    # Exact boundary values pass: strokeWidth=32.0, 200 paths, 5000 points, multi-M subpath
    pos_max_paths = ink_position(paths=["M 0 0 L 1 1" for _ in range(200)], stroke_width=32.0)
    assert len(AnnotationCreate(kind="area", page_number=1, position=pos_max_paths).position["ink"]["paths"]) == 200

    pos_multi_m = ink_position(paths=["M 0 0 L 10 10 M 20 20 Q 30 30 40 40"])
    AnnotationCreate(kind="area", page_number=1, position=pos_multi_m)

    # 201 paths exceeds MAX_INK_PATHS
    with pytest.raises(ValidationError):
        AnnotationCreate(
            kind="area", page_number=1, position=ink_position(paths=["M 0 0 L 1 1" for _ in range(201)])
        )

    # Single path exceeding MAX_INK_PATH_CHARS (16 KiB)
    long_path = "M 0 0 " + " ".join("L 1 1" for _ in range(3000))
    assert len(long_path) > 16 * 1024
    with pytest.raises(ValidationError):
        AnnotationCreate(kind="area", page_number=1, position=ink_position(paths=[long_path]))

    # Non-string path entry, Q control point out of bounds, invalid boundingRect/rects/NaN
    for bad in (
        ink_position(paths=[123]),  # type: ignore[list-item]
        ink_position(paths=["M 10 10 Q 1001 10 20 20"]),
        ink_position(stroke_width=float("nan")),
        ink_position(stroke_width=float("inf")),
        {**ink_position(), "rects": "not-a-list"},
        ink_position(bounding_rect={"x1": 0, "y1": 0, "x2": 10, "y2": 10, "width": 0, "height": 100, "pageNumber": 1}),
        ink_position(bounding_rect={"x1": 0, "y1": 20, "x2": 10, "y2": 10, "width": 100, "height": 100, "pageNumber": 1}),
        ink_position(bounding_rect={"x1": -1, "y1": 0, "x2": 10, "y2": 10, "width": 100, "height": 100, "pageNumber": 1}),
        ink_position(bounding_rect={"x1": 0, "y1": 0, "x2": 10, "y2": 10, "width": 100, "height": 100, "pageNumber": 0}),
        ink_position(bounding_rect={"x1": 0, "y1": 0, "x2": 10, "y2": 10, "width": 100, "height": 100, "pageNumber": True}),
    ):
        with pytest.raises(ValidationError):
            AnnotationCreate(kind="area", page_number=1, position=bad)


async def test_handwriting_trash_demotion_and_export_api(login, resolver):
    _, owner = await login("ink2-owner@example.com")
    ed_user, ed = await login("ink2-ed@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Ink Lab 2"})).json()
    await join_workspace(owner, ed, ws["id"], ed_user.email, "editor")
    pid = (
        await owner.post(f"{API}/papers/metadata-only", json={"title": "Ink Export Paper", "workspace_id": ws["id"]})
    ).json()["id"]

    created = await ed.post(
        f"{API}/papers/{pid}/annotations",
        json={"kind": "area", "page_number": 1, "position": ink_position(page=1), "comment": "sketch"},
    )
    assert created.status_code == 201
    aid = created.json()["id"]

    # Export API formats handwriting in both en and ja
    en = (await owner.get(f"{API}/papers/{pid}/annotations/export", params={"lang": "en"})).json()
    assert "*[Handwriting]*" in en["markdown"] and "sketch" in en["markdown"]
    ja = (await owner.get(f"{API}/papers/{pid}/annotations/export", params={"lang": "ja"})).json()
    assert "*[手書き]*" in ja["markdown"]

    # Demoted author loses permission to PATCH or DELETE their own handwriting annotation (403)
    r_demote = await owner.patch(f"{API}/workspaces/{ws['id']}/members/{ed_user.id}", json={"role": "viewer"})
    assert r_demote.status_code == 200, r_demote.text
    assert (await ed.patch(f"{API}/annotations/{aid}", json={"comment": "edit"})).status_code == 403
    assert (await ed.delete(f"{API}/annotations/{aid}")).status_code == 403

    # Trashed paper hides handwriting creation/modification/deletion (404)
    assert (await owner.delete(f"{API}/papers/{pid}")).status_code == 204
    assert (
        await owner.post(f"{API}/papers/{pid}/annotations", json={"kind": "area", "page_number": 1, "position": ink_position(page=1)})
    ).status_code == 404
    assert (await owner.patch(f"{API}/annotations/{aid}", json={"comment": "x"})).status_code == 404
    assert (await owner.delete(f"{API}/annotations/{aid}")).status_code == 404


# ---------------------------------------------------------------- boundaries (#154)
def _rect(x1, y1, x2, y2, width=1000.0, height=1414.0, page=1):
    return {"x1": x1, "y1": y1, "x2": x2, "y2": y2, "width": width, "height": height, "pageNumber": page}


def test_ink_bounding_rect_edges():
    # the rect may touch every page edge
    AnnotationCreate(kind="area", page_number=1, position=ink_position(bounding_rect=_rect(0, 0, 1000, 1414)))
    # a path point exactly on the far corner is in bounds
    AnnotationCreate(kind="area", page_number=1, position=ink_position(paths=["M 1000 1414 L 0 0"]))
    for bad in (
        _rect(100, 100, 100, 200),  # zero width (x1 == x2)
        _rect(100, 200, 300, 200),  # zero height (y1 == y2)
        _rect(0, 0, 1000, 1414.5),  # y2 > height
        _rect(0, 0, 10, 10, height=-5),
        _rect(0, 0, 10, 10, width=float("inf")),
        _rect("0", 0, 10, 10),  # strings are not numbers
        _rect(0, 0, 10, 10, page=1.0),  # float page number
        _rect(0, 0, 10, 10, page="1"),
    ):
        with pytest.raises(ValidationError):
            AnnotationCreate(kind="area", page_number=1, position=ink_position(bounding_rect=bad))
    # paths are checked against the rect's page size, not a fixed size
    small = _rect(0, 0, 100, 100, width=100, height=100)
    with pytest.raises(ValidationError):
        AnnotationCreate(kind="area", page_number=1, position=ink_position(bounding_rect=small, paths=["M 0 0 L 101 50"]))
    AnnotationCreate(kind="area", page_number=1, position=ink_position(bounding_rect=small, paths=["M 0 0 L 100 100"]))


def test_ink_points_counted_across_paths_and_q_counts_two():
    # 5000 points split over two paths: OK; one more: rejected
    half = "M 1 1 " + " ".join("L 2 2" for _ in range(2499))  # 2500 points
    AnnotationCreate(kind="area", page_number=1, position=ink_position(paths=[half, half]))
    with pytest.raises(ValidationError):
        AnnotationCreate(kind="area", page_number=1, position=ink_position(paths=[half, half + " L 3 3"]))
    # a Q segment carries two points (control + end): 1 + 2 * 2500 = 5001
    quads = "M 1 1 " + " ".join("Q 2 2 3 3" for _ in range(2500))
    with pytest.raises(ValidationError):
        AnnotationCreate(kind="area", page_number=1, position=ink_position(paths=[quads]))


@pytest.mark.parametrize("page", [0, -1])
def test_page_number_must_be_positive(page):
    pos = {"boundingRect": _rect(1, 1, 10, 10, page=1), "rects": []}
    with pytest.raises(ValidationError):
        AnnotationCreate(kind="highlight", page_number=page, position=pos)


def test_position_size_limit_boundary():
    from app.schemas.annotation import MAX_POSITION_BYTES

    base = {"boundingRect": _rect(1, 1, 10, 10), "rects": [], "pad": ""}
    overhead = len(json.dumps(base, separators=(",", ":")).encode())
    exact = {**base, "pad": "a" * (MAX_POSITION_BYTES - overhead)}
    AnnotationCreate(kind="highlight", page_number=1, position=exact)
    with pytest.raises(ValidationError):
        AnnotationCreate(kind="highlight", page_number=1, position={**base, "pad": "a" * (MAX_POSITION_BYTES - overhead + 1)})
    # non-ASCII characters count by their encoded size, not as one character each
    with pytest.raises(ValidationError):
        AnnotationCreate(kind="highlight", page_number=1, position={**base, "pad": "あ" * (MAX_POSITION_BYTES // 3 + 1)})
    with pytest.raises(ValidationError):
        AnnotationPatch(position={**base, "pad": "a" * (MAX_POSITION_BYTES - overhead + 1)})


async def test_ink_patch_without_ink_and_null_fields(login, resolver):
    _, c = await login("ink3@example.com")
    pid = (await c.post(f"{API}/papers/metadata-only", json={"title": "Ink 3"})).json()["id"]
    r = await c.post(
        f"{API}/papers/{pid}/annotations",
        json={"kind": "area", "page_number": 3, "position": ink_position(page=3), "color": "#ef4444"},
    )
    assert r.status_code == 201, r.text
    aurl = f"{API}/annotations/{r.json()['id']}"
    # null color / position are ignored (non-nullable columns); comment can be cleared
    p = await c.patch(aurl, json={"color": None, "position": None, "comment": None})
    assert p.status_code == 200
    assert p.json()["color"] == "#ef4444" and p.json()["position"]["ink"]["strokeWidth"] == 4
    assert p.json()["comment"] is None and p.json()["page_number"] == 3
    # ink on the wrong page via PATCH is refused and nothing changes
    assert (await c.patch(aurl, json={"position": ink_position(page=1)})).status_code == 422
    assert (await c.get(f"{API}/papers/{pid}/annotations")).json()[0]["position"]["boundingRect"]["pageNumber"] == 3
    # a highlight on a page beyond int32 is a validation error, not a server error
    big = {"kind": "highlight", "page_number": 2**31, "position": {"boundingRect": _rect(1, 1, 10, 10), "rects": []}}
    assert (await c.post(f"{API}/papers/{pid}/annotations", json=big)).status_code == 422
    top = await c.post(f"{API}/papers/{pid}/annotations", json={**big, "page_number": 2**31 - 1})
    assert top.status_code == 201 and top.json()["page_number"] == 2**31 - 1
