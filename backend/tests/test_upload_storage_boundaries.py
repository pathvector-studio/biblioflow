"""Boundary tests for PDF upload, library placement, file download and the explain-region image checks.

Complements test_upload.py / test_paths.py / test_images.py / test_papers_api.py: empty and exact-size files,
the magic-byte window, hostile filenames and form fields, collision exhaustion, hostile library layouts
(files / symlinks where directories are expected), cross-workspace attach, viewer / PAT download, and the exact
byte / pixel limits of the image checks. No network is used.
"""

import base64
import io
import uuid

import pytest
from PIL import Image
from sqlalchemy import update

from app.db.session import get_sessionmaker
from app.models import Paper
from tests.helpers import join_workspace, pdf_files
from tests.pdfgen import make_pdf

API = "/api/v1"
ARXIV_LINES = ["Scalable BGP Routing in Clos Fabrics", "arXiv:2405.12345v1 [cs.NI] 20 May 2024"]
REL = "2024/2405.12345_scalable-bgp-routing-in-clos-fabrics.pdf"
LIMIT = 1024 * 1024  # MAX_UPLOAD_MB=1 in conftest


async def upload(c, data, name="paper.pdf", ctype="application/pdf", **form):
    return await c.post(f"{API}/papers/upload", files={"file": (name, data, ctype)}, data=form)


async def raw_upload(c, filename: bytes, data: bytes, extra: bytes = b""):
    """multipart body built by hand (httpx would escape / refuse some filenames)."""
    body = (
        extra
        + b'--B\r\nContent-Disposition: form-data; name="file"; filename="' + filename + b'"\r\n'
        + b"Content-Type: application/pdf\r\n\r\n" + data + b"\r\n--B--\r\n"
    )
    return await c.post(f"{API}/papers/upload", content=body, headers={"content-type": "multipart/form-data; boundary=B"})


def incoming_empty(root):
    d = root / ".incoming"
    return not d.exists() or not list(d.iterdir())


def files_outside(storage, tmp_path):
    """Regular files written under tmp_path but outside the library / watch / export / import dirs."""
    roots = (storage.library, storage.watch, storage.exports, storage.imports)
    return [
        p for p in tmp_path.rglob("*")
        if p.is_file() and not any(p.is_relative_to(r) for r in roots)
    ]


def pdf_of_size(size: int, lines=None) -> bytes:
    """A valid PDF of exactly ``size`` bytes (the /Keywords string pads it; xref offsets stay correct)."""
    pad = max(1, size - len(make_pdf(lines, nonce="a")))
    for _ in range(5):
        data = make_pdf(lines, nonce="a" * pad)
        if len(data) == size:
            return data
        pad += size - len(data)
    raise AssertionError("could not hit the exact size")


# ================================================================ upload: size and content
async def test_empty_file_is_415_without_leftovers(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    r = await upload(c, b"")
    assert r.status_code == 415
    assert pdf_files(storage.library) == [] and incoming_empty(storage.library) and enqueued.jobs == []


async def test_upload_size_limit_counts_the_whole_request_body(login, resolver, storage, enqueued):
    """MAX_UPLOAD_MB limits the request body (README: "Request bodies are limited to MAX_UPLOAD_MB"), so the
    multipart envelope counts too: a file of exactly the limit is refused, one that leaves room for it is not."""
    _, c = await login("a@example.com")
    for size in (LIMIT + 1, LIMIT):
        r = await upload(c, pdf_of_size(size, ["over"]))
        assert r.status_code == 413 and "1 MiB" in r.json()["detail"], (size, r.text)
        assert pdf_files(storage.library) == [] and incoming_empty(storage.library)

    near = pdf_of_size(LIMIT - 4096, ["near"])
    r = await upload(c, near)
    assert r.status_code == 201, r.text
    assert r.json()["file_size"] == LIMIT - 4096
    [placed] = pdf_files(storage.library)
    assert placed.read_bytes() == near and incoming_empty(storage.library)


async def test_magic_must_be_inside_the_first_kib(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    # "%PDF-" starting at byte 1020 ends past the 1024-byte window: not a PDF
    r = await upload(c, b" " * 1020 + make_pdf(["late"]))
    assert r.status_code == 415
    # a PDF-looking name and type with HTML (or nothing but whitespace) inside
    assert (await upload(c, b"\n" * 2000)).status_code == 415
    assert (await upload(c, b"<!doctype html><title>%PDF</title>")).status_code == 415
    assert pdf_files(storage.library) == [] and incoming_empty(storage.library) and enqueued.jobs == []


async def test_only_magic_header_is_invalid_pdf(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    for data in (b"%PDF-", b"%PDF-1.7\n%%EOF\n", b"%PDF-1.4\n" + b"\x00" * 4096):
        r = await upload(c, data)
        assert r.status_code == 422, (data[:20], r.status_code)
        assert r.json()["detail"].startswith("Invalid PDF")
    assert pdf_files(storage.library) == [] and incoming_empty(storage.library) and enqueued.jobs == []


async def test_zero_page_pdf_is_422(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    r = await upload(c, make_pdf(["unused"], pages=0))
    assert r.status_code == 422 and r.json()["detail"] == "Invalid PDF: PDF has no pages"
    assert pdf_files(storage.library) == [] and incoming_empty(storage.library) and enqueued.jobs == []


@pytest.mark.parametrize("name", ["PAPER.PDF", "Paper.Pdf", "x.tar.pdf"])
async def test_extension_check_is_case_insensitive(login, resolver, storage, enqueued, name):
    _, c = await login("a@example.com")
    assert (await upload(c, make_pdf(ARXIV_LINES), name=name)).status_code == 201


@pytest.mark.parametrize("name", ["paper.pdf ", "paper.pdf.", "paper", "paper.pdfx", ".pdf.html", ""])
async def test_extension_must_be_last(login, resolver, storage, enqueued, name):
    _, c = await login("a@example.com")
    r = await upload(c, make_pdf(ARXIV_LINES), name=name)
    assert r.status_code in (415, 422)  # "" may be read as a plain field by the multipart parser (Missing file)
    assert pdf_files(storage.library) == [] and incoming_empty(storage.library)


# ================================================================ upload: hostile filenames and form fields
@pytest.mark.parametrize(
    "name",
    [
        b"../../../../outside.pdf",
        b"..\\..\\..\\outside.pdf",
        b"/etc/outside.pdf",
        b"C:\\Windows\\outside.pdf",
        b"..pdf",
        b".pdf",
        b"a\x01\x1fb.pdf",
        "\u202egnp.pdf".encode(),  # right-to-left override
        "論文 タイトル.pdf".encode(),
    ],
)
async def test_hostile_filenames_never_leave_the_library(login, resolver, storage, enqueued, tmp_path, name):
    _, c = await login("a@example.com")
    r = await raw_upload(c, name, make_pdf(["no identifiers here"]))
    assert r.status_code == 201, r.text
    p = r.json()
    rel = p["relative_file_path"]
    assert rel.startswith("Unknown/BF-") and ".." not in rel and "\\" not in rel and rel.endswith(".pdf")
    assert pdf_files(storage.library) == [storage.library / rel]
    assert files_outside(storage, tmp_path) == []
    assert incoming_empty(storage.library)
    # the fallback title comes from the sanitised base name: no path parts, separators or control characters
    assert "/" not in p["title"] and "\\" not in p["title"] and ".." not in p["title"]
    assert not any(ord(ch) < 0x20 for ch in p["title"])


async def test_nul_in_filename_is_not_a_500(login, resolver, storage, enqueued, tmp_path):
    _, c = await login("a@example.com")
    r = await raw_upload(c, b"evil\x00.pdf", make_pdf(["nul name"]))
    assert r.status_code == 201, r.text  # the name only feeds the fallback title, after safe_original_name
    assert r.json()["title"] == "evil" and "\x00" not in r.json()["relative_file_path"]
    assert files_outside(storage, tmp_path) == [] and incoming_empty(storage.library)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("paper_id", "not-a-uuid"),
        ("paper_id", "\x00"),
        ("workspace_id", "../../etc"),
        ("workspace_id", "\x00"),
        ("status", "archived"),
        ("status", "unread\x00"),
        ("identifier", "x" * 501),
        ("identifier", "free text title"),
    ],
)
async def test_bad_form_fields_are_422_and_leave_nothing(login, resolver, storage, enqueued, field, value):
    _, c = await login("a@example.com")
    r = await upload(c, make_pdf(ARXIV_LINES), **{field: value})
    assert r.status_code == 422, r.text
    assert pdf_files(storage.library) == [] and incoming_empty(storage.library) and enqueued.jobs == []


@pytest.mark.parametrize("value", ["2405.12345\x00", "\x0010.1145/3651890", "10.1145/36\x0051890", "10.1145/3651890\x00"])
async def test_nul_in_identifier_hint_is_422(login, resolver, storage, enqueued, value):
    """``10.1145/36\\x0051890`` parses as a DOI with the NUL kept; it used to reach PostgreSQL (500). Same 422 as
    metadata-only (schema) and lookup."""
    _, c = await login("a@example.com")
    r = await upload(c, make_pdf(ARXIV_LINES), identifier=value)
    assert r.status_code == 422, r.text
    assert "NUL" in r.json()["detail"]
    assert pdf_files(storage.library) == [] and incoming_empty(storage.library) and enqueued.jobs == []
    assert (await c.get(f"{API}/papers/light")).headers["X-Total-Count"] == "0"


async def test_identifier_hint_at_length_limit_is_not_rejected_for_length(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    hint = "  2405.12345" + " " * 488  # stripped before the 500-char check
    assert len(hint) == 500
    r = await upload(c, make_pdf(ARXIV_LINES), identifier=hint + "    ")  # 504 raw, 10 after strip
    assert r.status_code == 201 and r.json()["identifier"] == "2405.12345"


async def test_two_files_in_one_request_are_refused(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    r = await c.post(
        f"{API}/papers/upload",
        files=[("file", ("a.pdf", make_pdf(["a"]), "application/pdf")), ("file", ("b.pdf", make_pdf(["b"]), "application/pdf"))],
    )
    assert r.status_code == 400
    assert pdf_files(storage.library) == [] and incoming_empty(storage.library) and enqueued.jobs == []


# ================================================================ upload: workspace boundaries
async def test_paper_id_from_another_editable_workspace_is_404(login, resolver, storage, enqueued):
    """Editor of both workspaces: the paper must belong to the *target* workspace."""
    _, c = await login("a@example.com")
    lab = (await c.post(f"{API}/workspaces", json={"name": "Lab"})).json()
    w = (await c.post(f"{API}/papers/metadata-only", json={"title": "Lab wish", "workspace_id": lab["id"]})).json()
    assert w["workspace_id"] == lab["id"]
    r = await upload(c, make_pdf(["x"]), paper_id=w["id"])  # target = personal workspace
    assert r.status_code == 404
    assert pdf_files(storage.library) == [] and incoming_empty(storage.library)
    r = await upload(c, make_pdf(["x"]), paper_id=w["id"], workspace_id=lab["id"])
    assert r.status_code == 201 and r.json()["id"] == w["id"]


async def test_paper_id_in_trash_is_404(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    w = (await c.post(f"{API}/papers/metadata-only", json={"title": "Binned"})).json()
    assert (await c.delete(f"{API}/papers/{w['id']}")).status_code in (200, 204)
    r = await upload(c, make_pdf(["x"]), paper_id=w["id"])
    assert r.status_code == 404
    assert pdf_files(storage.library) == [] and incoming_empty(storage.library)


async def test_viewer_cannot_attach_pdf_to_shared_wishlist(login, resolver, storage, enqueued):
    _, owner = await login("a@example.com")
    _, viewer = await login("v@example.com")
    lab = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()
    await join_workspace(owner, viewer, lab["id"], "v@example.com", "viewer")
    w = (await owner.post(f"{API}/papers/metadata-only", json={"title": "Shared wish", "workspace_id": lab["id"]})).json()
    r = await upload(viewer, make_pdf(["x"]), paper_id=w["id"], workspace_id=lab["id"])
    assert r.status_code == 404
    # without workspace_id the target is the viewer's personal workspace, where the paper is not
    assert (await upload(viewer, make_pdf(["x"]), paper_id=w["id"])).status_code == 404
    assert pdf_files(storage.library) == [] and incoming_empty(storage.library)
    assert (await owner.get(f"{API}/papers/{w['id']}")).json()["has_pdf"] is False


# ================================================================ placement: collisions and hostile layouts
async def _staged(root, data: bytes):
    from app.services.storage.files import receive_stream

    async def gen():
        yield data

    return await receive_stream(gen(), root, 10 * 1024 * 1024)


async def test_place_file_exhausts_collision_indexes(tmp_path):
    from app.services.storage.files import MAX_COLLISION_INDEX, PlacementError, place_file
    from app.services.storage.paths import with_collision_index

    rel = "2024/x_y.pdf"
    (tmp_path / "2024").mkdir()
    taken = [rel] + [with_collision_index(rel, n) for n in range(2, MAX_COLLISION_INDEX + 1)]
    for i, cand in enumerate(taken):
        (tmp_path / cand).write_bytes(b"%PDF-other " + str(i).encode())
    staged = await _staged(tmp_path, b"%PDF-new")
    with pytest.raises(PlacementError):
        place_file(staged, rel, tmp_path)
    assert not staged.path.exists() and incoming_empty(tmp_path)
    assert not (tmp_path / with_collision_index(rel, MAX_COLLISION_INDEX + 1)).exists()
    # the last free slot is used
    (tmp_path / taken[-1]).unlink()
    staged = await _staged(tmp_path, b"%PDF-new")
    assert place_file(staged, rel, tmp_path).relative == taken[-1]


async def test_place_file_reuses_identical_content_only(tmp_path):
    from app.services.storage.files import place_file

    first = place_file(await _staged(tmp_path, b"%PDF-same"), "2024/a.pdf", tmp_path)
    assert first.created and first.relative == "2024/a.pdf"
    again = place_file(await _staged(tmp_path, b"%PDF-same"), "2024/a.pdf", tmp_path)
    assert not again.created and again.relative == "2024/a.pdf"
    # same size, different bytes -> new slot
    other = place_file(await _staged(tmp_path, b"%PDF-diff"), "2024/a.pdf", tmp_path)
    assert other.created and other.relative == "2024/a_2.pdf"
    assert (tmp_path / "2024/a.pdf").read_bytes() == b"%PDF-same" and incoming_empty(tmp_path)


async def test_place_file_skips_directories_and_symlinks_at_the_target(tmp_path):
    from app.services.storage.files import place_file

    (tmp_path / "2024" / "a.pdf").mkdir(parents=True)  # a directory where the file should go
    same = tmp_path / "elsewhere.pdf"
    same.write_bytes(b"%PDF-same")
    (tmp_path / "2024" / "a_2.pdf").symlink_to(same)  # identical content, but a symlink: never reused
    placed = place_file(await _staged(tmp_path, b"%PDF-same"), "2024/a.pdf", tmp_path)
    assert placed.created and placed.relative == "2024/a_3.pdf"
    assert (tmp_path / "2024/a_2.pdf").is_symlink() and same.read_bytes() == b"%PDF-same"


@pytest.mark.parametrize("rel", ["../escape.pdf", "2024/../../escape.pdf", "/abs.pdf", "a\x00.pdf"])
async def test_place_file_rejects_escaping_relative_paths(tmp_path, rel):
    from app.services.storage.files import PlacementError, place_file

    root = tmp_path / "lib"
    root.mkdir()
    staged = await _staged(root, b"%PDF-x")
    with pytest.raises((PlacementError, ValueError)):
        place_file(staged, rel, root)
    assert not staged.path.exists()
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


async def test_year_directory_symlinked_outside_is_500_and_writes_nothing_outside(login, resolver, storage, enqueued, tmp_path):
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    (storage.library / "2024").symlink_to(outside, target_is_directory=True)
    _, c = await login("a@example.com")
    r = await upload(c, make_pdf(ARXIV_LINES))
    assert r.status_code == 500 and r.json()["detail"] == "Could not store file"
    assert list(outside.iterdir()) == [] and incoming_empty(storage.library) and enqueued.jobs == []
    assert (await c.get(f"{API}/papers/light")).headers["X-Total-Count"] == "0"


async def test_year_path_is_a_regular_file_is_500_without_leftovers(login, resolver, storage, enqueued):
    (storage.library / "2024").write_bytes(b"not a directory")
    _, c = await login("a@example.com")
    r = await upload(c, make_pdf(ARXIV_LINES))
    assert r.status_code == 500 and r.json()["detail"] == "Could not store file"
    assert (storage.library / "2024").read_bytes() == b"not a directory"
    assert incoming_empty(storage.library) and enqueued.jobs == []
    assert (await c.get(f"{API}/papers/light")).headers["X-Total-Count"] == "0"


async def test_upload_collision_exhaustion_is_500_without_db_row(login, resolver, storage, enqueued):
    from app.services.storage.files import MAX_COLLISION_INDEX
    from app.services.storage.paths import with_collision_index

    (storage.library / "2024").mkdir()
    for cand in [REL] + [with_collision_index(REL, n) for n in range(2, MAX_COLLISION_INDEX + 1)]:
        (storage.library / cand).write_bytes(b"%PDF-someone else")
    _, c = await login("a@example.com")
    r = await upload(c, make_pdf(ARXIV_LINES))
    assert r.status_code == 500 and r.json()["detail"] == "Could not store file"
    assert incoming_empty(storage.library) and enqueued.jobs == []
    assert (await c.get(f"{API}/papers/light")).headers["X-Total-Count"] == "0"


# ================================================================ receive_stream boundaries
async def _chunks(*parts):
    for p in parts:
        yield p


async def test_receive_stream_exact_limit_empty_and_tiny_chunks(storage):
    from app.services.pdf import PDF_MAGIC_WINDOW
    from app.services.storage.files import TooLarge, discard, receive_stream

    st = await receive_stream(_chunks(b"a" * 10), storage.library, 10)
    assert st.size == 10
    discard(st)
    with pytest.raises(TooLarge):
        await receive_stream(_chunks(b"a" * 10, b"b"), storage.library, 10)
    assert incoming_empty(storage.library)

    st = await receive_stream(_chunks(), storage.library, 10)
    assert st.size == 0 and st.head == b"" and st.path.read_bytes() == b""
    discard(st)
    st = await receive_stream(_chunks(b"", b"", b"%PDF-"), storage.library, 10)  # empty chunks are skipped
    assert st.size == 5 and st.head == b"%PDF-"
    discard(st)

    # the head is assembled across 1-byte chunks and capped at the window
    data = b"%PDF-1.7\n" + bytes(range(256)) * 8
    st = await receive_stream(_chunks(*(data[i : i + 1] for i in range(len(data)))), storage.library, len(data))
    assert st.head == data[:PDF_MAGIC_WINDOW] and st.path.read_bytes() == data
    discard(st)
    assert incoming_empty(storage.library)


async def test_receive_stream_error_mid_stream_removes_partial_file(storage):
    from app.services.storage.files import receive_stream

    async def broken():
        yield b"%PDF-partial"
        raise ConnectionResetError("client went away")

    with pytest.raises(ConnectionResetError):
        await receive_stream(broken(), storage.library, 1000)
    assert incoming_empty(storage.library)


# ================================================================ file download: roles, scopes, hostile paths
async def test_shared_file_download_by_role_and_pat_scope(login, pat_client, resolver, storage, enqueued):
    _, owner = await login("a@example.com")
    _, viewer = await login("v@example.com")
    _, outsider = await login("o@example.com")
    lab = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()
    await join_workspace(owner, viewer, lab["id"], "v@example.com", "viewer")
    data = make_pdf(ARXIV_LINES)
    pid = (await upload(owner, data, workspace_id=lab["id"])).json()["id"]

    r = await viewer.get(f"{API}/papers/{pid}/file")
    assert r.status_code == 200 and r.content == data
    assert (await outsider.get(f"{API}/papers/{pid}/file")).status_code == 404

    assert (await (await pat_client(viewer, ("read:papers",))).get(f"{API}/papers/{pid}/file")).content == data
    assert (await (await pat_client(viewer, ("write:papers",))).get(f"{API}/papers/{pid}/file")).status_code == 403
    assert (await (await pat_client(outsider, ("read:papers",))).get(f"{API}/papers/{pid}/file")).status_code == 404

    # the viewer may read but never replace the file
    assert (await upload(viewer, make_pdf(["x"], nonce="v"), paper_id=pid, workspace_id=lab["id"])).status_code == 404
    assert (await viewer.get(f"{API}/papers/{pid}/file")).content == data


@pytest.mark.parametrize("bad", ["/etc/passwd", "2024/../../x.pdf", "2024", ".incoming", ""])
async def test_file_download_with_hostile_stored_path_is_404(login, resolver, storage, bad):
    _, a = await login("a@example.com")
    (storage.library / "2024").mkdir()
    p = (await a.post(f"{API}/papers/metadata-only", json={"title": "Evil"})).json()
    async with get_sessionmaker()() as db:
        await db.execute(update(Paper).where(Paper.id == uuid.UUID(p["id"])).values(has_pdf=True, relative_file_path=bad))
        await db.commit()
    assert (await a.get(f"{API}/papers/{p['id']}/file")).status_code == 404


async def test_file_download_through_symlink_out_of_library_is_404(login, resolver, storage, enqueued, tmp_path):
    _, a = await login("a@example.com")
    pid = (await upload(a, make_pdf(ARXIV_LINES))).json()["id"]
    secret = tmp_path / "outside.pdf"
    secret.write_bytes(b"%PDF-not yours")
    target = storage.library / REL
    target.unlink()
    target.symlink_to(secret)
    r = await a.get(f"{API}/papers/{pid}/file")
    assert r.status_code == 404 and b"not yours" not in r.content


# ================================================================ images: exact limits and modes
def _png(size=(4, 4), mode="RGB", **save) -> bytes:
    out = io.BytesIO()
    Image.new(mode, size).save(out, format="PNG", **save)
    return out.getvalue()


def _url(raw: bytes, mime="image/png") -> str:
    return f"data:{mime};base64," + base64.b64encode(raw).decode()


def test_decode_accepts_exactly_max_bytes_and_refuses_one_more():
    from app.services import images

    magic = b"\x89PNG\r\n\x1a\n"
    exact = magic + b"\0" * (images.MAX_BYTES - len(magic))
    assert images._decode(_url(exact)) == exact
    assert len(base64.b64encode(exact)) <= images._MAX_B64_CHARS
    with pytest.raises(images.InvalidImage):
        images._decode(_url(exact + b"\0"))


@pytest.mark.parametrize(
    "bad",
    [
        "data:image/png;base64,",  # empty payload
        "data:image/png;base64,====",
        "data:image/png;charset=utf-8;base64," + base64.b64encode(_png()).decode(),  # parameters are not accepted
        "data:image/jpg;base64," + base64.b64encode(b"\xff\xd8\xff").decode(),  # only image/jpeg
        "data:image/png;base64," + base64.urlsafe_b64encode(b"\x89PNG\r\n\x1a\n\xfb\xff").decode(),  # url-safe alphabet
        " data:image/png;base64," + base64.b64encode(_png()).decode(),
    ],
)
def test_more_malformed_data_urls(bad):
    from app.services.images import InvalidImage, prepare_image_sync

    with pytest.raises(InvalidImage):
        prepare_image_sync(bad)


def test_pixel_limit_is_inclusive():
    from app.services import images

    side = int(images.MAX_PIXELS**0.5)
    assert side * side == images.MAX_PIXELS
    out = images.prepare_image_sync(_url(_png((side, side), "L")))
    assert Image.open(io.BytesIO(out)).size == (images.MAX_SIDE, images.MAX_SIDE)
    with pytest.raises(images.InvalidImage):
        images.prepare_image_sync(_url(_png((side, side + 1), "L")))


@pytest.mark.parametrize(
    ("mode", "fmt", "mime", "expect"),
    [
        ("1", "PNG", "image/png", "RGB"),
        ("L", "PNG", "image/png", "RGB"),
        ("LA", "PNG", "image/png", "RGBA"),
        ("I;16", "PNG", "image/png", "RGB"),
        ("CMYK", "JPEG", "image/jpeg", "RGB"),
        ("L", "JPEG", "image/jpeg", "RGB"),
    ],
)
def test_image_modes_are_normalised(mode, fmt, mime, expect):
    from app.services.images import prepare_image_sync

    out = io.BytesIO()
    Image.new(mode, (3, 2)).save(out, format=fmt)
    img = Image.open(io.BytesIO(prepare_image_sync(_url(out.getvalue(), mime))))
    assert img.format == "PNG" and img.mode == expect and img.size == (3, 2)


def test_palette_with_transparency_keeps_alpha_and_1px_image_works():
    from app.services.images import prepare_image_sync

    pal = Image.new("P", (2, 1))
    pal.putpalette([255, 0, 0, 0, 255, 0])
    pal.putpixel((1, 0), 1)
    out = io.BytesIO()
    pal.save(out, format="PNG", transparency=0)
    img = Image.open(io.BytesIO(prepare_image_sync(_url(out.getvalue()))))
    assert img.mode == "RGBA" and img.getpixel((0, 0))[3] == 0 and img.getpixel((1, 0)) == (0, 255, 0, 255)
    assert Image.open(io.BytesIO(prepare_image_sync(_url(_png((1, 1)))))).size == (1, 1)


def test_png_with_trailing_data_and_wrong_crc_are_handled():
    from app.services.images import InvalidImage, prepare_image_sync

    good = _png((8, 8))
    # junk appended after IEND: the re-encoded output never carries it
    marker = b"TRAILING-" + b"JUNK"
    out = prepare_image_sync(_url(good + marker))
    assert marker not in out
    # a flipped byte inside the IHDR chunk breaks its CRC: refused
    broken = bytearray(good)
    broken[16] ^= 0xFF
    with pytest.raises(InvalidImage):
        prepare_image_sync(_url(bytes(broken)))
