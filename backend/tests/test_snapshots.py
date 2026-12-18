"""Web page snapshot attachments (specs/web-snapshot.md). All HTTP is mocked; no real network."""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path

import httpx
import pytest

from app.api.v1 import snapshots as snapshots_api
from app.core.net import safe_client
from app.services import snapshots
from app.services.snapshots import SNAPSHOT_CSP, SnapshotError
from tests.helpers import join_workspace, make_meta

API = "/api/v1"
SAMPLE_HTML = b"<!doctype html><html><head><title>  Example   Page &amp; More </title></head><body><h1>Hello</h1></body></html>"


def _make_web(routes: dict[str, httpx.Response | Exception]):
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        resp = routes.get(str(request.url))
        if resp is None:
            return httpx.Response(404, content=b"not found")
        if isinstance(resp, Exception):
            raise resp
        return resp

    def factory() -> httpx.AsyncClient:
        client = safe_client()
        client._transport = httpx.MockTransport(handler)
        return client

    return factory, seen


def _no_leftovers(root: Path, paper_id: uuid.UUID) -> bool:
    inc = root / ".incoming"
    snap_dir = root / "snapshots" / str(paper_id)
    inc_empty = (not inc.exists()) or not list(inc.iterdir())
    snap_empty = (not snap_dir.exists()) or not list(snap_dir.iterdir())
    return inc_empty and snap_empty


# ------------------------------------------------------------------ unit / service tests (no DB required)


async def test_service_capture_list_read_delete_and_purge(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()
    url = "https://example.org/article"
    factory, _ = _make_web(
        {
            url: httpx.Response(
                200,
                content=SAMPLE_HTML,
                headers={"content-type": "text/html; charset=utf-8"},
            )
        }
    )

    snap = await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url, root=tmp_path)
    assert snap.url == url
    assert snap.final_url == url
    assert snap.title == "Example Page & More"
    assert snap.content_type == "text/html"
    assert snap.size == len(SAMPLE_HTML)
    assert len(snap.sha256) == 64

    listed = snapshots.list_snapshots(paper_id, tmp_path)
    assert [s.id for s in listed] == [snap.id]

    html_path, media_type, sha = snapshots.get_snapshot_content(paper_id, snap.id, tmp_path)
    assert html_path.read_bytes() == SAMPLE_HTML
    assert media_type == "text/html; charset=utf-8"
    assert sha == snap.sha256

    assert snapshots.delete_snapshot(paper_id, snap.id, tmp_path) is True
    assert snapshots.delete_snapshot(paper_id, snap.id, tmp_path) is False
    assert snapshots.list_snapshots(paper_id, tmp_path) == []

    # Re-capture and test purge_for_paper
    snap2 = await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url, root=tmp_path)
    assert len(snapshots.list_snapshots(paper_id, tmp_path)) == 1
    snapshots.purge_for_paper(paper_id, tmp_path)
    assert snapshots.list_snapshots(paper_id, tmp_path) == []
    with pytest.raises(FileNotFoundError):
        snapshots.get_snapshot_content(paper_id, snap2.id, tmp_path)


async def test_service_accepts_xhtml_and_safe_redirect(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()
    start = "https://example.org/old"
    final = "https://example.org/new"
    factory, _ = _make_web(
        {
            start: httpx.Response(302, headers={"location": final}),
            final: httpx.Response(
                200,
                content=b"<html><head><title>XHTML</title></head><body>ok</body></html>",
                headers={"content-type": "application/xhtml+xml; charset=utf-8"},
            ),
        }
    )
    snap = await snapshots.capture_snapshot(factory, paper_id=paper_id, url=start, root=tmp_path)
    assert snap.url == start
    assert snap.final_url == final
    assert snap.content_type == "application/xhtml+xml"
    assert snap.title == "XHTML"


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://127.0.0.1/",
        "http://localhost/",
        "http://sub.localhost/page",
        "http://localhost./page",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/internal",
        "http://172.16.0.1/internal",
        "http://192.168.1.1/admin",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "file:///etc/passwd",
        "ftp://example.org/page.html",
        "https://example.org:8080/page",
        "https://user:pass@example.org/page",
    ],
)
async def test_service_ssrf_blocks_direct_urls(tmp_path: Path, bad_url: str) -> None:
    paper_id = uuid.uuid4()
    factory, seen = _make_web({})
    with pytest.raises(SnapshotError) as exc:
        await snapshots.capture_snapshot(factory, paper_id=paper_id, url=bad_url, root=tmp_path)
    assert exc.value.status_code == 400
    assert seen == []
    assert _no_leftovers(tmp_path, paper_id)


@pytest.mark.parametrize(
    "redirect_target",
    [
        "http://127.0.0.1/secret",
        "http://localhost/secret",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/internal",
        "http://[::1]/secret",
        "file:///etc/passwd",
        "https://example.org:8443/secret",
    ],
)
async def test_service_ssrf_blocks_redirect_targets(tmp_path: Path, redirect_target: str) -> None:
    paper_id = uuid.uuid4()
    start = "https://example.org/redirect"
    factory, seen = _make_web({start: httpx.Response(302, headers={"location": redirect_target})})
    with pytest.raises(SnapshotError) as exc:
        await snapshots.capture_snapshot(factory, paper_id=paper_id, url=start, root=tmp_path)
    assert exc.value.status_code == 400
    assert len(seen) == 1  # never contacted the redirect target
    assert _no_leftovers(tmp_path, paper_id)


async def test_service_blocks_too_many_redirects(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()
    url = "https://example.org/loop"
    factory, _ = _make_web({url: httpx.Response(302, headers={"location": url})})
    with pytest.raises(SnapshotError) as exc:
        await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url, root=tmp_path)
    assert exc.value.status_code == 400
    assert _no_leftovers(tmp_path, paper_id)


@pytest.mark.parametrize(
    "ctype",
    ["application/json", "application/pdf", "text/plain", "image/png", ""],
)
async def test_service_rejects_non_html_content_type(tmp_path: Path, ctype: str) -> None:
    paper_id = uuid.uuid4()
    url = "https://example.org/not-html"
    headers = {"content-type": ctype} if ctype else {}
    factory, _ = _make_web({url: httpx.Response(200, content=b"<html>hi</html>", headers=headers)})
    with pytest.raises(SnapshotError) as exc:
        await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url, root=tmp_path)
    assert exc.value.status_code == 415
    assert _no_leftovers(tmp_path, paper_id)


async def test_service_rejects_oversized_declared_and_streamed(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()
    url_declared = "https://example.org/big-header"
    url_stream = "https://example.org/big-stream"
    factory, _ = _make_web(
        {
            url_declared: httpx.Response(
                200,
                content=b"<html>small</html>",
                headers={"content-type": "text/html", "content-length": "99999999"},
            ),
            url_stream: httpx.Response(
                200,
                content=b"<html>" + b"a" * 2048 + b"</html>",
                headers={"content-type": "text/html"},
            ),
        }
    )
    with pytest.raises(SnapshotError) as exc1:
        await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url_declared, root=tmp_path, max_bytes=1024)
    assert exc1.value.status_code == 413

    with pytest.raises(SnapshotError) as exc2:
        await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url_stream, root=tmp_path, max_bytes=1024)
    assert exc2.value.status_code == 413
    assert _no_leftovers(tmp_path, paper_id)


async def test_service_rejects_empty_upstream_error_and_timeout(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()
    url_empty = "https://example.org/empty"
    url_500 = "https://example.org/fail"
    url_err = "https://example.org/boom"
    factory, _ = _make_web(
        {
            url_empty: httpx.Response(200, content=b"", headers={"content-type": "text/html"}),
            url_500: httpx.Response(503, content=b"down", headers={"content-type": "text/html"}),
            url_err: httpx.ConnectError("refused"),
        }
    )
    with pytest.raises(SnapshotError) as e_empty:
        await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url_empty, root=tmp_path)
    assert e_empty.value.status_code == 422

    with pytest.raises(SnapshotError) as e_500:
        await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url_500, root=tmp_path)
    assert e_500.value.status_code == 502

    with pytest.raises(SnapshotError) as e_err:
        await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url_err, root=tmp_path)
    assert e_err.value.status_code == 502

    # Timeout test
    class SlowStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            await asyncio.sleep(1.0)
            yield b"<html>late</html>"

    def slow_factory() -> httpx.AsyncClient:
        client = safe_client()
        client._transport = httpx.MockTransport(
            lambda req: httpx.Response(200, stream=SlowStream(), headers={"content-type": "text/html"})
        )
        return client

    with pytest.raises(SnapshotError) as e_to:
        await snapshots.capture_snapshot(
            slow_factory, paper_id=paper_id, url="https://example.org/slow", root=tmp_path, total_timeout=0.05
        )
    assert e_to.value.status_code == 504
    assert _no_leftovers(tmp_path, paper_id)


async def test_service_enforces_per_paper_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(snapshots, "MAX_SNAPSHOTS_PER_PAPER", 2)
    paper_id = uuid.uuid4()
    url = "https://example.org/p"
    factory, _ = _make_web({url: httpx.Response(200, content=SAMPLE_HTML, headers={"content-type": "text/html"})})
    await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url, root=tmp_path)
    await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url, root=tmp_path)
    with pytest.raises(SnapshotError) as exc:
        await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url, root=tmp_path)
    assert exc.value.status_code == 409


# ------------------------------------------------------------------ API integration tests (require DB)


@pytest.fixture
def web(monkeypatch: pytest.MonkeyPatch):
    routes: dict[str, httpx.Response | Exception] = {}
    factory, seen = _make_web(routes)
    monkeypatch.setattr(snapshots_api, "_http_client_factory", factory)
    return routes, seen


async def _create_paper(c, resolver, doi="10.1145/3651890"):
    resolver.add(make_meta(doi))
    r = await c.post(f"{API}/papers/metadata-only", json={"identifier": doi})
    assert r.status_code == 201, r.text
    return r.json()


async def test_api_lifecycle_and_csp_headers(login, resolver, storage, web) -> None:
    routes, _ = web
    url = "https://example.org/blog-post"
    routes[url] = httpx.Response(200, content=SAMPLE_HTML, headers={"content-type": "text/html; charset=utf-8"})

    _, c = await login("snap@example.com")
    paper = await _create_paper(c, resolver)
    pid = paper["id"]

    # Initially empty
    r0 = await c.get(f"{API}/papers/{pid}/snapshots")
    assert r0.status_code == 200 and r0.json() == []

    # Capture
    r1 = await c.post(f"{API}/papers/{pid}/snapshots", json={"url": url})
    assert r1.status_code == 201, r1.text
    snap = r1.json()
    assert snap["title"] == "Example Page & More"
    assert snap["url"] == url
    sid = snap["id"]

    # List
    r2 = await c.get(f"{API}/papers/{pid}/snapshots")
    assert r2.status_code == 200
    assert [s["id"] for s in r2.json()] == [sid]

    # Read content with strict sandbox CSP + ETag / 304
    r3 = await c.get(f"{API}/papers/{pid}/snapshots/{sid}/content")
    assert r3.status_code == 200
    assert r3.content == SAMPLE_HTML
    assert r3.headers["content-security-policy"] == SNAPSHOT_CSP
    assert r3.headers["x-content-type-options"] == "nosniff"
    etag = r3.headers["etag"]
    r3_304 = await c.get(f"{API}/papers/{pid}/snapshots/{sid}/content", headers={"If-None-Match": etag})
    assert r3_304.status_code == 304

    # Delete
    r4 = await c.delete(f"{API}/papers/{pid}/snapshots/{sid}")
    assert r4.status_code == 204
    assert (await c.delete(f"{API}/papers/{pid}/snapshots/{sid}")).status_code == 404
    assert (await c.get(f"{API}/papers/{pid}/snapshots/{sid}/content")).status_code == 404


async def test_api_ssrf_and_content_type_errors(login, resolver, storage, web) -> None:
    routes, seen = web
    routes["https://example.org/json"] = httpx.Response(
        200, content=b'{"a":1}', headers={"content-type": "application/json"}
    )
    routes["https://example.org/redir"] = httpx.Response(302, headers={"location": "http://127.0.0.1/admin"})

    _, c = await login("ssrf@example.com")
    paper = await _create_paper(c, resolver)
    pid = paper["id"]

    assert (await c.post(f"{API}/papers/{pid}/snapshots", json={"url": "http://127.0.0.1/"})).status_code == 400
    assert (await c.post(f"{API}/papers/{pid}/snapshots", json={"url": "http://localhost/"})).status_code == 400
    assert (await c.post(f"{API}/papers/{pid}/snapshots", json={"url": "https://example.org/redir"})).status_code == 400
    assert (await c.post(f"{API}/papers/{pid}/snapshots", json={"url": "https://example.org/json"})).status_code == 415
    assert all(u.host == "example.org" for u in seen)


async def test_api_rbac_scopes_and_permanent_delete_purge(login, pat_client, resolver, storage, web) -> None:
    routes, _ = web
    url = "https://example.org/paper-page"
    routes[url] = httpx.Response(200, content=SAMPLE_HTML, headers={"content-type": "text/html"})

    _, c_owner = await login("owner@example.com")
    _, c_viewer = await login("viewer@example.com")
    _, c_outsider = await login("outsider@example.com")

    ws_id = (await c_owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await join_workspace(c_owner, c_viewer, ws_id, "viewer@example.com", "viewer")

    resolver.add(make_meta("10.1145/9999999"))
    paper = (
        await c_owner.post(f"{API}/papers/metadata-only", json={"identifier": "10.1145/9999999", "workspace_id": ws_id})
    ).json()
    pid = paper["id"]

    # Owner creates snapshot
    snap = (await c_owner.post(f"{API}/papers/{pid}/snapshots", json={"url": url})).json()
    sid = snap["id"]

    # Viewer can list and view content, cannot create or delete (404)
    assert (await c_viewer.get(f"{API}/papers/{pid}/snapshots")).status_code == 200
    assert (await c_viewer.get(f"{API}/papers/{pid}/snapshots/{sid}/content")).status_code == 200
    assert (await c_viewer.post(f"{API}/papers/{pid}/snapshots", json={"url": url})).status_code == 404
    assert (await c_viewer.delete(f"{API}/papers/{pid}/snapshots/{sid}")).status_code == 404

    # Outsider gets 404 everywhere
    assert (await c_outsider.get(f"{API}/papers/{pid}/snapshots")).status_code == 404
    assert (await c_outsider.get(f"{API}/papers/{pid}/snapshots/{sid}/content")).status_code == 404
    assert (await c_outsider.post(f"{API}/papers/{pid}/snapshots", json={"url": url})).status_code == 404

    # Read-only PAT gets 403 on write endpoints
    c_ro = await pat_client(c_owner, scopes=("read:papers",))
    assert (await c_ro.get(f"{API}/papers/{pid}/snapshots")).status_code == 200
    assert (await c_ro.post(f"{API}/papers/{pid}/snapshots", json={"url": url})).status_code == 403
    assert (await c_ro.delete(f"{API}/papers/{pid}/snapshots/{sid}")).status_code == 403

    # Owner trash + permanent delete -> snapshot directory purged
    assert (await c_owner.delete(f"{API}/papers/{pid}")).status_code == 204
    assert (await c_owner.get(f"{API}/papers/{pid}/snapshots")).status_code == 404  # trashed
    assert (await c_owner.delete(f"{API}/papers/{pid}/permanent")).status_code == 204
    assert not (storage.library / "snapshots" / pid).exists()


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://0.0.0.0/",
        "http://0.1.2.3/",
        "http://100.64.0.1/",
        "http://[fc00::1]/",
        "http://[fd12:3456::1]/",
        "http://[fe80::1]/",
        "http://[64:ff9b::7f00:1]/",
        "http://[2002:7f00:1::1]/",
        "http://mdns-host" + ".local/",
        "http://mdns-host" + ".local./",
        "http://LOCALHOST/",
        "http://[::]/",
        "javascript:alert(1)",
        "",
    ],
)
async def test_service_ssrf_blocks_extended_bypass_urls(tmp_path: Path, bad_url: str) -> None:
    paper_id = uuid.uuid4()
    factory, seen = _make_web({})
    with pytest.raises(SnapshotError) as exc:
        await snapshots.capture_snapshot(factory, paper_id=paper_id, url=bad_url, root=tmp_path)
    assert exc.value.status_code == 400
    assert seen == []
    assert _no_leftovers(tmp_path, paper_id)


@pytest.mark.parametrize("status", [301, 303, 307, 308])
@pytest.mark.parametrize("target", ["//127.0.0.1/secret", "//localhost/secret", "http://[::ffff:127.0.0.1]/x"])
async def test_service_ssrf_blocks_redirect_status_and_protocol_relative(
    tmp_path: Path, status: int, target: str
) -> None:
    paper_id = uuid.uuid4()
    start = "https://example.org/start"
    factory, seen = _make_web({start: httpx.Response(status, headers={"location": target})})
    with pytest.raises(SnapshotError) as exc:
        await snapshots.capture_snapshot(factory, paper_id=paper_id, url=start, root=tmp_path)
    assert exc.value.status_code == 400
    assert len(seen) == 1
    assert _no_leftovers(tmp_path, paper_id)


async def test_service_charset_fallback_and_title_edge_cases(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()
    long_title = "T" * 600
    u_long = "https://example.org/long-title"
    u_empty = "https://example.org/empty-title"
    factory, _ = _make_web(
        {
            u_long: httpx.Response(
                200,
                content=f"<html><head><title>{long_title}</title></head><body>ok</body></html>".encode(),
                headers={"content-type": "TEXT/HTML; CHARSET=bogus-nonexistent-charset"},
            ),
            u_empty: httpx.Response(
                200,
                content=b"<html><head><title>   </title></head><body>no title</body></html>",
                headers={"content-type": "text/html"},
            ),
        }
    )
    snap_long = await snapshots.capture_snapshot(factory, paper_id=paper_id, url=u_long, root=tmp_path)
    assert snap_long.title == "T" * snapshots.MAX_TITLE_LEN
    _, media_type, _ = snapshots.get_snapshot_content(paper_id, snap_long.id, tmp_path)
    assert media_type == "text/html; charset=utf-8"

    snap_empty = await snapshots.capture_snapshot(factory, paper_id=paper_id, url=u_empty, root=tmp_path)
    assert snap_empty.title is None


async def test_api_editor_cross_paper_idor_trash_restore_and_rate_limit(
    login, resolver, storage, web, monkeypatch: pytest.MonkeyPatch
) -> None:
    routes, _ = web
    url = "https://example.org/ed-page"
    routes[url] = httpx.Response(200, content=SAMPLE_HTML, headers={"content-type": "text/html"})

    _, owner = await login("snap-ed-owner@example.com")
    _, editor = await login("snap-ed@example.com")
    ws_id = (await owner.post(f"{API}/workspaces", json={"name": "Snap Lab"})).json()["id"]
    await join_workspace(owner, editor, ws_id, "snap-ed@example.com", "editor")

    p1 = (await owner.post(f"{API}/papers/metadata-only", json={"title": "Paper 1", "workspace_id": ws_id})).json()
    p2 = (await owner.post(f"{API}/papers/metadata-only", json={"title": "Paper 2", "workspace_id": ws_id})).json()

    # Editor can capture snapshot
    r = await editor.post(f"{API}/papers/{p1['id']}/snapshots", json={"url": url})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]

    # Cross-paper IDOR: snapshot of p1 is not reachable via p2
    assert (await editor.get(f"{API}/papers/{p2['id']}/snapshots/{sid}/content")).status_code == 404
    assert (await editor.delete(f"{API}/papers/{p2['id']}/snapshots/{sid}")).status_code == 404

    # Trashed paper blocks all snapshot endpoints; restore brings snapshot back
    assert (await owner.delete(f"{API}/papers/{p1['id']}")).status_code == 204
    assert (await editor.post(f"{API}/papers/{p1['id']}/snapshots", json={"url": url})).status_code == 404
    assert (await editor.get(f"{API}/papers/{p1['id']}/snapshots/{sid}/content")).status_code == 404
    assert (await editor.delete(f"{API}/papers/{p1['id']}/snapshots/{sid}")).status_code == 404
    assert (await owner.post(f"{API}/papers/{p1['id']}/restore")).status_code == 200
    assert (await editor.get(f"{API}/papers/{p1['id']}/snapshots/{sid}/content")).status_code == 200
    assert (await editor.delete(f"{API}/papers/{p1['id']}/snapshots/{sid}")).status_code == 204

    # Rate limit returns 429
    monkeypatch.setattr(snapshots_api, "USER_RATE_LIMIT", 1)
    assert (await owner.post(f"{API}/papers/{p2['id']}/snapshots", json={"url": url})).status_code == 201
    assert (await owner.post(f"{API}/papers/{p2['id']}/snapshots", json={"url": url})).status_code == 429


# ------------------------------------------------------------------ additional boundary tests


async def test_service_size_exact_boundary_and_lying_content_length(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()
    limit = 256
    exact_body = b"<html>" + b"a" * (limit - len(b"<html></html>")) + b"</html>"
    assert len(exact_body) == limit
    over_body = exact_body + b"!"

    u_exact = "https://example.org/exact"
    u_exact_chunked = "https://example.org/exact-chunked"
    u_over_stream = "https://example.org/over-stream"
    u_over_decl = "https://example.org/over-declared"
    u_lying = "https://example.org/lying-cl"
    u_bogus_cl_ok = "https://example.org/bogus-cl-ok"
    u_bogus_cl_big = "https://example.org/bogus-cl-big"

    class _ChunkedBody(httpx.AsyncByteStream):
        def __init__(self, payload: bytes) -> None:
            self._payload = payload

        async def __aiter__(self):
            yield self._payload[:64]
            yield self._payload[64:]

    factory, _ = _make_web(
        {
            u_exact: httpx.Response(
                200, content=exact_body, headers={"content-type": "text/html", "content-length": str(limit)}
            ),
            u_exact_chunked: httpx.Response(200, stream=_ChunkedBody(exact_body), headers={"content-type": "text/html"}),
            u_over_stream: httpx.Response(200, stream=_ChunkedBody(over_body), headers={"content-type": "text/html"}),
            u_over_decl: httpx.Response(
                200, content=b"<html>ok</html>", headers={"content-type": "text/html", "content-length": str(limit + 1)}
            ),
            u_lying: httpx.Response(
                200, stream=_ChunkedBody(over_body), headers={"content-type": "text/html", "content-length": "10"}
            ),
            u_bogus_cl_ok: httpx.Response(
                200, content=exact_body, headers={"content-type": "text/html", "content-length": "not-a-number"}
            ),
            u_bogus_cl_big: httpx.Response(
                200, stream=_ChunkedBody(over_body), headers={"content-type": "text/html", "content-length": "abc"}
            ),
        }
    )

    for ok_url in (u_exact, u_exact_chunked, u_bogus_cl_ok):
        snap = await snapshots.capture_snapshot(factory, paper_id=paper_id, url=ok_url, root=tmp_path, max_bytes=limit)
        assert snap.size == limit
        assert snapshots.delete_snapshot(paper_id, snap.id, tmp_path) is True

    for bad_url in (u_over_stream, u_over_decl, u_lying, u_bogus_cl_big):
        with pytest.raises(SnapshotError) as exc:
            await snapshots.capture_snapshot(factory, paper_id=paper_id, url=bad_url, root=tmp_path, max_bytes=limit)
        assert exc.value.status_code == 413
        assert _no_leftovers(tmp_path, paper_id)


@pytest.mark.parametrize(
    "ctype",
    [
        "image/svg+xml",
        "application/xml",
        "text/xml",
        "text/html-sandboxed",
        "application/octet-stream",
        "multipart/related",
    ],
)
async def test_service_rejects_lookalike_and_svg_content_types(tmp_path: Path, ctype: str) -> None:
    paper_id = uuid.uuid4()
    url = "https://example.org/non-html"
    factory, _ = _make_web({url: httpx.Response(200, content=b"<svg/>", headers={"content-type": ctype})})
    with pytest.raises(SnapshotError) as exc:
        await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url, root=tmp_path)
    assert exc.value.status_code == 415
    assert _no_leftovers(tmp_path, paper_id)


async def test_service_accepts_uppercase_xhtml_and_quoted_charset(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()
    url = "https://example.org/latin1"
    body = "<html><head><title>Caf\xe9</title></head><body>ok</body></html>".encode("iso-8859-1")
    factory, _ = _make_web(
        {
            url: httpx.Response(
                200,
                content=body,
                headers={"content-type": 'APPLICATION/XHTML+XML; charset="iso-8859-1"'},
            )
        }
    )
    snap = await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url, root=tmp_path)
    assert snap.content_type == "application/xhtml+xml"
    assert snap.title == "Café"
    _, media_type, _ = snapshots.get_snapshot_content(paper_id, snap.id, tmp_path)
    assert media_type == "text/html; charset=iso-8859-1"


async def test_service_redirect_exact_hop_limit_and_missing_location(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()
    h0 = "https://example.org/h0"
    h1 = "https://example.org/h1"
    h2 = "https://example.org/h2"
    h3 = "https://example.org/h3"
    h4 = "https://example.org/h4"
    no_loc = "https://example.org/no-location"

    # Exactly 3 redirects succeeds.
    factory_ok, _ = _make_web(
        {
            h0: httpx.Response(302, headers={"location": h1}),
            h1: httpx.Response(302, headers={"location": h2}),
            h2: httpx.Response(302, headers={"location": h3}),
            h3: httpx.Response(200, content=SAMPLE_HTML, headers={"content-type": "text/html"}),
        }
    )
    snap = await snapshots.capture_snapshot(factory_ok, paper_id=paper_id, url=h0, root=tmp_path)
    assert snap.final_url == h3
    assert snapshots.delete_snapshot(paper_id, snap.id, tmp_path) is True

    # 4th redirect exceeds max_redirects=3 -> 400 with no leftovers.
    factory_4, _ = _make_web(
        {
            h0: httpx.Response(302, headers={"location": h1}),
            h1: httpx.Response(302, headers={"location": h2}),
            h2: httpx.Response(302, headers={"location": h3}),
            h3: httpx.Response(302, headers={"location": h4}),
            h4: httpx.Response(200, content=SAMPLE_HTML, headers={"content-type": "text/html"}),
            no_loc: httpx.Response(302),
        }
    )
    for bad_url in (h0, no_loc):
        with pytest.raises(SnapshotError) as exc:
            await snapshots.capture_snapshot(factory_4, paper_id=paper_id, url=bad_url, root=tmp_path)
        assert exc.value.status_code == 400
        assert _no_leftovers(tmp_path, paper_id)


async def test_service_real_limit_freeing_slot_and_corrupted_or_symlinked_files(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()
    url = "https://example.org/page"
    factory, seen = _make_web({url: httpx.Response(200, content=SAMPLE_HTML, headers={"content-type": "text/html"})})

    saved_ids = []
    for _ in range(snapshots.MAX_SNAPSHOTS_PER_PAPER):
        snap = await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url, root=tmp_path)
        saved_ids.append(snap.id)
    assert len(snapshots.list_snapshots(paper_id, tmp_path)) == snapshots.MAX_SNAPSHOTS_PER_PAPER

    # 21st fails with 409 without contacting upstream.
    calls_before = len(seen)
    with pytest.raises(SnapshotError) as exc:
        await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url, root=tmp_path)
    assert exc.value.status_code == 409
    assert len(seen) == calls_before

    # Deleting one frees a slot.
    assert snapshots.delete_snapshot(paper_id, saved_ids[0], tmp_path) is True
    snap_new = await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url, root=tmp_path)
    assert len(snapshots.list_snapshots(paper_id, tmp_path)) == snapshots.MAX_SNAPSHOTS_PER_PAPER

    # Corrupted .meta.json and symlinked .html are ignored by list_snapshots and rejected by get_snapshot_content.
    snap_dir = tmp_path / "snapshots" / str(paper_id)
    bad_meta_id = uuid.uuid4()
    (snap_dir / f"{bad_meta_id}.meta.json").write_text("{broken", encoding="utf-8")
    (snap_dir / f"{bad_meta_id}.html").write_bytes(b"<html/>")

    sym_id = uuid.uuid4()
    outside = tmp_path / "outside.html"
    outside.write_text("<html>secret</html>", encoding="utf-8")
    (snap_dir / f"{sym_id}.html").symlink_to(outside)
    (snap_dir / f"{sym_id}.meta.json").write_text(
        (snap_dir / f"{snap_new.id}.meta.json").read_text(encoding="utf-8").replace(str(snap_new.id), str(sym_id)),
        encoding="utf-8",
    )

    listed_ids = {s.id for s in snapshots.list_snapshots(paper_id, tmp_path)}
    assert bad_meta_id not in listed_ids and sym_id not in listed_ids
    with pytest.raises(FileNotFoundError):
        snapshots.get_snapshot_content(paper_id, bad_meta_id, tmp_path)
    with pytest.raises(FileNotFoundError):
        snapshots.get_snapshot_content(paper_id, sym_id, tmp_path)


async def test_api_size_limit_content_types_and_url_validation(login, resolver, storage, web) -> None:
    routes, seen = web
    u_big = "https://example.org/too-big"
    u_svg = "https://example.org/icon.svg"
    u_txt = "https://example.org/plain.txt"
    u_no_ct = "https://example.org/no-ct"
    u_xhtml = "https://example.org/doc.xhtml"
    routes[u_big] = httpx.Response(
        200,
        content=b"<html>ok</html>",
        headers={"content-type": "text/html", "content-length": str(snapshots.MAX_SNAPSHOT_BYTES + 1)},
    )
    routes[u_svg] = httpx.Response(200, content=b"<svg/>", headers={"content-type": "image/svg+xml"})
    routes[u_txt] = httpx.Response(200, content=b"hello", headers={"content-type": "text/plain"})
    routes[u_no_ct] = httpx.Response(200, content=b"<html>no ct</html>")
    routes[u_xhtml] = httpx.Response(
        200,
        content=b"<html><head><title>XHTML Doc</title></head><body>ok</body></html>",
        headers={"content-type": "application/xhtml+xml; charset=utf-8"},
    )

    _, c = await login("snap-bound@example.com")
    paper = await _create_paper(c, resolver, doi="10.1145/3651893")
    pid = paper["id"]

    # Size limit -> 413, no leftovers.
    assert (await c.post(f"{API}/papers/{pid}/snapshots", json={"url": u_big})).status_code == 413
    assert _no_leftovers(storage.library, uuid.UUID(pid))

    # Non-HTML content types (including SVG and missing header) -> 415, no leftovers.
    for bad in (u_svg, u_txt, u_no_ct):
        assert (await c.post(f"{API}/papers/{pid}/snapshots", json={"url": bad})).status_code == 415
        assert _no_leftovers(storage.library, uuid.UUID(pid))

    # Request body validation: whitespace-only and >2000 chars -> 422 without contacting upstream.
    calls_before = len(seen)
    assert (await c.post(f"{API}/papers/{pid}/snapshots", json={"url": "   "})).status_code == 422
    assert (
        await c.post(f"{API}/papers/{pid}/snapshots", json={"url": "https://example.org/" + "a" * 2000})
    ).status_code == 422
    assert len(seen) == calls_before

    # Surrounding whitespace is trimmed and application/xhtml+xml is served with text/html + sandbox CSP.
    r_ok = await c.post(f"{API}/papers/{pid}/snapshots", json={"url": f"  {u_xhtml}  "})
    assert r_ok.status_code == 201, r_ok.text
    snap = r_ok.json()
    assert snap["url"] == u_xhtml
    assert snap["content_type"] == "application/xhtml+xml"
    r_content = await c.get(f"{API}/papers/{pid}/snapshots/{snap['id']}/content")
    assert r_content.status_code == 200
    assert r_content.headers["content-type"].startswith("text/html")
    assert r_content.headers["content-security-policy"] == SNAPSHOT_CSP


async def test_api_delete_refetch_duplicate_and_limit_slot(
    login, resolver, storage, web, monkeypatch: pytest.MonkeyPatch
) -> None:
    routes, seen = web
    url = "https://example.org/changing"
    routes[url] = httpx.Response(200, content=b"<html><head><title>V1</title></head><body>v1</body></html>", headers={"content-type": "text/html"})

    _, c = await login("snap-refetch@example.com")
    paper = await _create_paper(c, resolver, doi="10.1145/3651894")
    pid = paper["id"]

    # Capture v1, read ETag, then delete.
    s1 = (await c.post(f"{API}/papers/{pid}/snapshots", json={"url": url})).json()
    r_c1 = await c.get(f"{API}/papers/{pid}/snapshots/{s1['id']}/content")
    assert r_c1.status_code == 200
    etag1 = r_c1.headers["etag"]

    assert (await c.delete(f"{API}/papers/{pid}/snapshots/{s1['id']}")).status_code == 204
    assert (await c.get(f"{API}/papers/{pid}/snapshots")).json() == []
    # Deleted snapshot must return 404 even when the old ETag is sent.
    assert (
        await c.get(f"{API}/papers/{pid}/snapshots/{s1['id']}/content", headers={"If-None-Match": etag1})
    ).status_code == 404

    # Re-fetching the same URL after deletion succeeds with a new ID and updated content.
    v2_html = b"<html><head><title>V2</title></head><body>v2</body></html>"
    routes[url] = httpx.Response(200, content=v2_html, headers={"content-type": "text/html"})
    r_s2 = await c.post(f"{API}/papers/{pid}/snapshots", json={"url": url})
    assert r_s2.status_code == 201
    s2 = r_s2.json()
    assert s2["id"] != s1["id"]
    assert s2["title"] == "V2"
    r_c2 = await c.get(f"{API}/papers/{pid}/snapshots/{s2['id']}/content")
    assert r_c2.status_code == 200 and r_c2.content == v2_html

    # Duplicate capture of same URL produces two distinct snapshots, listed newest-first.
    r_s3 = await c.post(f"{API}/papers/{pid}/snapshots", json={"url": url})
    assert r_s3.status_code == 201
    s3 = r_s3.json()
    assert s3["id"] != s2["id"]
    listed = (await c.get(f"{API}/papers/{pid}/snapshots")).json()
    assert [s["id"] for s in listed] == [s3["id"], s2["id"]]

    # Reaching per-paper limit returns 409 without contacting upstream; deleting one frees a slot.
    monkeypatch.setattr(snapshots, "MAX_SNAPSHOTS_PER_PAPER", 2)
    calls_before = len(seen)
    assert (await c.post(f"{API}/papers/{pid}/snapshots", json={"url": url})).status_code == 409
    assert len(seen) == calls_before

    assert (await c.delete(f"{API}/papers/{pid}/snapshots/{s2['id']}")).status_code == 204
    assert (await c.get(f"{API}/papers/{pid}/snapshots/{s3['id']}/content")).status_code == 200
    assert (await c.post(f"{API}/papers/{pid}/snapshots", json={"url": url})).status_code == 201


async def test_api_permissions_demotion_removal_pat_scopes_and_cross_workspace(
    login, pat_client, resolver, storage, web
) -> None:
    routes, seen = web
    url = "https://example.org/shared-doc"
    routes[url] = httpx.Response(200, content=SAMPLE_HTML, headers={"content-type": "text/html"})

    _, c_owner = await login("snap-perm-owner@example.com")
    member_u, c_member = await login("snap-perm-member@example.com")
    _, c_other = await login("snap-perm-other@example.com")

    ws1 = (await c_owner.post(f"{API}/workspaces", json={"name": "Snap WS1"})).json()["id"]
    ws2 = (await c_other.post(f"{API}/workspaces", json={"name": "Snap WS2"})).json()["id"]
    await join_workspace(c_owner, c_member, ws1, "snap-perm-member@example.com", "editor")

    p1 = (await c_owner.post(f"{API}/papers/metadata-only", json={"title": "W1 Paper", "workspace_id": ws1})).json()
    p2 = (await c_other.post(f"{API}/papers/metadata-only", json={"title": "W2 Paper", "workspace_id": ws2})).json()

    s1 = (await c_member.post(f"{API}/papers/{p1['id']}/snapshots", json={"url": url})).json()["id"]

    # Cross-workspace isolation: WS2 owner gets 404 on WS1 paper (and never triggers upstream fetch),
    # and cannot reach s1 via WS2 paper.
    calls_before = len(seen)
    assert (await c_other.get(f"{API}/papers/{p1['id']}/snapshots")).status_code == 404
    assert (await c_other.get(f"{API}/papers/{p1['id']}/snapshots/{s1}/content")).status_code == 404
    assert (await c_other.post(f"{API}/papers/{p1['id']}/snapshots", json={"url": url})).status_code == 404
    assert (await c_other.delete(f"{API}/papers/{p1['id']}/snapshots/{s1}")).status_code == 404
    assert (await c_other.get(f"{API}/papers/{p2['id']}/snapshots/{s1}/content")).status_code == 404
    assert (await c_other.delete(f"{API}/papers/{p2['id']}/snapshots/{s1}")).status_code == 404
    assert len(seen) == calls_before

    # Demote editor -> viewer: can still list/read content, cannot create/delete (even with write:papers PAT).
    assert (await c_owner.patch(f"{API}/workspaces/{ws1}/members/{member_u.id}", json={"role": "viewer"})).status_code == 200
    assert (await c_member.get(f"{API}/papers/{p1['id']}/snapshots")).status_code == 200
    assert (await c_member.get(f"{API}/papers/{p1['id']}/snapshots/{s1}/content")).status_code == 200
    assert (await c_member.post(f"{API}/papers/{p1['id']}/snapshots", json={"url": url})).status_code == 404
    assert (await c_member.delete(f"{API}/papers/{p1['id']}/snapshots/{s1}")).status_code == 404

    c_viewer_rw = await pat_client(c_member, scopes=("read:papers", "write:papers"))
    assert (await c_viewer_rw.post(f"{API}/papers/{p1['id']}/snapshots", json={"url": url})).status_code == 404
    assert (await c_viewer_rw.delete(f"{API}/papers/{p1['id']}/snapshots/{s1}")).status_code == 404
    assert len(seen) == calls_before

    # Remove member: 404 everywhere, no upstream fetch.
    assert (await c_owner.delete(f"{API}/workspaces/{ws1}/members/{member_u.id}")).status_code == 204
    assert (await c_member.get(f"{API}/papers/{p1['id']}/snapshots")).status_code == 404
    assert (await c_member.get(f"{API}/papers/{p1['id']}/snapshots/{s1}/content")).status_code == 404
    assert (await c_member.post(f"{API}/papers/{p1['id']}/snapshots", json={"url": url})).status_code == 404
    assert (await c_member.delete(f"{API}/papers/{p1['id']}/snapshots/{s1}")).status_code == 404
    assert len(seen) == calls_before

    # Read-only PAT can view content; write-only PAT gets 403 on read endpoints and can create/delete.
    c_ro = await pat_client(c_owner, scopes=("read:papers",))
    assert (await c_ro.get(f"{API}/papers/{p1['id']}/snapshots/{s1}/content")).status_code == 200

    c_wo = await pat_client(c_owner, scopes=("write:papers",))
    assert (await c_wo.get(f"{API}/papers/{p1['id']}/snapshots")).status_code == 403
    assert (await c_wo.get(f"{API}/papers/{p1['id']}/snapshots/{s1}/content")).status_code == 403
    r_wo = await c_wo.post(f"{API}/papers/{p1['id']}/snapshots", json={"url": url})
    assert r_wo.status_code == 201
    assert (await c_wo.delete(f"{API}/papers/{p1['id']}/snapshots/{r_wo.json()['id']}")).status_code == 204

    # Malformed and nonexistent UUIDs.
    assert (await c_owner.get(f"{API}/papers/{p1['id']}/snapshots/not-a-uuid/content")).status_code == 422
    assert (await c_owner.get(f"{API}/papers/{p1['id']}/snapshots/{uuid.uuid4()}/content")).status_code == 404


async def test_api_empty_trash_purges_snapshots_and_preserves_active_papers(login, resolver, storage, web) -> None:
    routes, seen = web
    url = "https://example.org/trash-snap"
    routes[url] = httpx.Response(200, content=SAMPLE_HTML, headers={"content-type": "text/html"})

    _, c = await login("snap-trash@example.com")
    p_trashed = (await c.post(f"{API}/papers/metadata-only", json={"title": "Trash Snap"})).json()
    p_active = (await c.post(f"{API}/papers/metadata-only", json={"title": "Keep Snap"})).json()

    await c.post(f"{API}/papers/{p_trashed['id']}/snapshots", json={"url": url})
    s_active = (await c.post(f"{API}/papers/{p_active['id']}/snapshots", json={"url": url})).json()["id"]

    # Soft-delete p_trashed: capture on trashed paper returns 404 without contacting upstream.
    assert (await c.delete(f"{API}/papers/{p_trashed['id']}")).status_code == 204
    calls_before = len(seen)
    assert (await c.post(f"{API}/papers/{p_trashed['id']}/snapshots", json={"url": url})).status_code == 404
    assert len(seen) == calls_before

    # Empty trash purges trashed paper's snapshots directory while keeping active paper's snapshot intact.
    assert (await c.delete(f"{API}/papers/trash")).status_code == 200
    assert not (storage.library / "snapshots" / p_trashed["id"]).exists()
    assert (storage.library / "snapshots" / p_active["id"]).is_dir()
    assert (await c.get(f"{API}/papers/{p_active['id']}/snapshots/{s_active}/content")).status_code == 200


# ------------------------------------------------------------------ boundary tests (round 2)


def _gated_web(body: bytes = SAMPLE_HTML):
    """Async mock transport that holds every response until ``gate`` is set (for concurrency tests)."""
    gate = asyncio.Event()
    arrived: list[httpx.URL] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        arrived.append(request.url)
        await gate.wait()
        return httpx.Response(200, content=body, headers={"content-type": "text/html"})

    def factory() -> httpx.AsyncClient:
        client = safe_client()
        client._transport = httpx.MockTransport(handler)
        return client

    return factory, gate, arrived


async def _wait_for(cond, timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not cond():
        assert loop.time() < deadline, "condition not reached"
        await asyncio.sleep(0.01)


async def test_service_concurrent_captures_at_limit_keep_one_and_leave_no_leftovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Both requests pass the first count check while the upstream is held; the re-check after the
    # fetch must let exactly one through and discard the other's staged file.
    monkeypatch.setattr(snapshots, "MAX_SNAPSHOTS_PER_PAPER", 1)
    paper_id = uuid.uuid4()
    factory, gate, arrived = _gated_web()
    url = "https://example.org/race"

    tasks = [
        asyncio.create_task(snapshots.capture_snapshot(factory, paper_id=paper_id, url=url, root=tmp_path))
        for _ in range(2)
    ]
    await _wait_for(lambda: len(arrived) == 2)
    gate.set()
    results = await asyncio.gather(*tasks, return_exceptions=True)

    saved = [r for r in results if not isinstance(r, BaseException)]
    errors = [r for r in results if isinstance(r, BaseException)]
    assert len(saved) == 1 and len(errors) == 1
    assert isinstance(errors[0], SnapshotError) and errors[0].status_code == 409
    assert [s.id for s in snapshots.list_snapshots(paper_id, tmp_path)] == [saved[0].id]
    inc = tmp_path / ".incoming"
    assert (not inc.exists()) or list(inc.iterdir()) == []
    assert sorted(p.name for p in (tmp_path / "snapshots" / str(paper_id)).iterdir()) == sorted(
        [f"{saved[0].id}.html", f"{saved[0].id}.meta.json"]
    )


async def test_service_tampered_meta_charset_never_reaches_content_type_header(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()
    url = "https://example.org/charset"
    factory, _ = _make_web(
        {url: httpx.Response(200, content=SAMPLE_HTML, headers={"content-type": "text/html; charset=iso-8859-1"})}
    )
    snap = await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url, root=tmp_path)
    meta_path = tmp_path / "snapshots" / str(paper_id) / f"{snap.id}.meta.json"
    original = json.loads(meta_path.read_text(encoding="utf-8"))
    assert original["charset"] == "iso-8859-1"

    for tampered in ("utf-8\r\nX-Injected: 1", "utf-8; foo=bar", "a" * 41, "utf\x008", "", None, 8):
        meta_path.write_text(json.dumps({**original, "charset": tampered}), encoding="utf-8")
        try:
            _, media_type, sha = snapshots.get_snapshot_content(paper_id, snap.id, tmp_path)
        except FileNotFoundError:
            continue  # refusing the snapshot outright is also safe
        assert media_type == "text/html; charset=utf-8", tampered
        assert sha == snap.sha256

    # A missing charset key falls back to utf-8 instead of failing.
    meta_path.write_text(json.dumps({k: v for k, v in original.items() if k != "charset"}), encoding="utf-8")
    assert snapshots.get_snapshot_content(paper_id, snap.id, tmp_path)[1] == "text/html; charset=utf-8"


async def test_service_half_written_snapshots_are_hidden_and_deletable(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()
    url = "https://example.org/half"
    factory, _ = _make_web({url: httpx.Response(200, content=SAMPLE_HTML, headers={"content-type": "text/html"})})
    only_meta = await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url, root=tmp_path)
    only_html = await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url, root=tmp_path)
    snap_dir = tmp_path / "snapshots" / str(paper_id)
    (snap_dir / f"{only_meta.id}.html").unlink()
    (snap_dir / f"{only_html.id}.meta.json").unlink()
    # Stray files that are not snapshot pairs are ignored as well.
    stray = [snap_dir / "notes.txt", snap_dir / f"{uuid.uuid4()}.meta.json.part"]
    for p in stray:
        p.write_text("{}", encoding="utf-8")

    assert snapshots.list_snapshots(paper_id, tmp_path) == []
    for sid in (only_meta.id, only_html.id):
        with pytest.raises(FileNotFoundError):
            snapshots.get_snapshot_content(paper_id, sid, tmp_path)
        # Deleting the leftover half succeeds once, then reports nothing to delete.
        assert snapshots.delete_snapshot(paper_id, sid, tmp_path) is True
        assert snapshots.delete_snapshot(paper_id, sid, tmp_path) is False

    # The directory still holds the stray files, so it is kept; once empty, a delete removes it.
    assert sorted(snap_dir.iterdir()) == sorted(stray)
    for p in stray:
        p.unlink()
    assert snapshots.delete_snapshot(paper_id, uuid.uuid4(), tmp_path) is False
    assert not snap_dir.exists()


async def test_service_meta_renamed_to_another_id_is_not_served(tmp_path: Path) -> None:
    # list_snapshots pairs a meta with the HTML by the id inside it, get_snapshot_content by the filename;
    # a renamed meta must not make the HTML readable under either id.
    paper_id = uuid.uuid4()
    url = "https://example.org/rename"
    factory, _ = _make_web({url: httpx.Response(200, content=SAMPLE_HTML, headers={"content-type": "text/html"})})
    snap = await snapshots.capture_snapshot(factory, paper_id=paper_id, url=url, root=tmp_path)
    snap_dir = tmp_path / "snapshots" / str(paper_id)
    other = uuid.uuid4()
    (snap_dir / f"{snap.id}.meta.json").rename(snap_dir / f"{other}.meta.json")

    with pytest.raises(FileNotFoundError):
        snapshots.get_snapshot_content(paper_id, other, tmp_path)  # no {other}.html
    with pytest.raises(FileNotFoundError):
        snapshots.get_snapshot_content(paper_id, snap.id, tmp_path)  # no {snap.id}.meta.json


async def test_service_title_scan_window_and_entities(tmp_path: Path) -> None:
    paper_id = uuid.uuid4()
    u_late = "https://example.org/late-title"
    u_split = "https://example.org/split-title"
    u_ent = "https://example.org/entities"
    pad = b"<!--" + b"x" * snapshots.TITLE_SCAN_BYTES + b"-->"
    factory, _ = _make_web(
        {
            # A <title> that starts after the scan window is not read (the page is still saved).
            u_late: httpx.Response(
                200,
                content=b"<html><head>" + pad + b"<title>Late</title></head></html>",
                headers={"content-type": "text/html"},
            ),
            # Multi-line titles with attributes and control whitespace collapse to one line.
            u_split: httpx.Response(
                200,
                content=b"<html><head><TITLE lang=en>\n  Line\tone\r\n  line two </TITLE></head></html>",
                headers={"content-type": "text/html"},
            ),
            u_ent: httpx.Response(
                200,
                content=b"<html><head><title>&lt;script&gt;alert(1)&lt;/script&gt; &#x41;</title></head></html>",
                headers={"content-type": "text/html"},
            ),
        }
    )
    late = await snapshots.capture_snapshot(factory, paper_id=paper_id, url=u_late, root=tmp_path)
    assert late.title is None
    assert late.size > snapshots.TITLE_SCAN_BYTES

    split = await snapshots.capture_snapshot(factory, paper_id=paper_id, url=u_split, root=tmp_path)
    assert split.title == "Line one line two"

    ent = await snapshots.capture_snapshot(factory, paper_id=paper_id, url=u_ent, root=tmp_path)
    assert ent.title == "<script>alert(1)</script> A"  # unescaped text; the UI renders it as text, not HTML
    by_id = {s.id: s for s in snapshots.list_snapshots(paper_id, tmp_path)}
    assert by_id[split.id].title == split.title
    assert by_id[ent.id].title == ent.title


async def test_api_url_body_type_nul_control_and_length_boundaries(login, resolver, storage, web) -> None:
    routes, seen = web
    max_url = "https://example.org/" + "a" * (2000 - len("https://example.org/"))
    assert len(max_url) == 2000
    routes[max_url] = httpx.Response(200, content=SAMPLE_HTML, headers={"content-type": "text/html"})

    _, c = await login("snap-input@example.com")
    pid = (await _create_paper(c, resolver, doi="10.1145/3651895"))["id"]
    calls_before = len(seen)

    # Wrong body shapes -> 422 before any fetch.
    for body in ({}, {"url": None}, {"url": 123}, {"url": ["https://example.org/"]}, {"url": {"u": 1}}, []):
        r = await c.post(f"{API}/papers/{pid}/snapshots", json=body)
        assert r.status_code == 422, (body, r.text)
    r = await c.post(
        f"{API}/papers/{pid}/snapshots", content=b"not json", headers={"content-type": "application/json"}
    )
    assert r.status_code == 422

    # NUL / control characters / malformed hosts are refused (400 or 422), never a 500 or a fetch.
    for bad in (
        "https://example.org/a\x00b",
        "https://exa\x00mple.org/",
        "https://example.org/a\nb",
        "https://example.org/a\rHost: evil",
        "https://example.org/\x7f",
        "https://[example.org]/",
        "https:///nohost",
        "https://",
    ):
        r = await c.post(f"{API}/papers/{pid}/snapshots", json={"url": bad})
        assert r.status_code in (400, 422), (bad, r.status_code, r.text)
    assert len(seen) == calls_before
    assert _no_leftovers(storage.library, uuid.UUID(pid))

    # Exactly 2000 characters is accepted.
    r = await c.post(f"{API}/papers/{pid}/snapshots", json={"url": max_url})
    assert r.status_code == 201, r.text
    assert r.json()["url"] == max_url


async def test_api_malformed_and_unknown_ids_on_every_endpoint(login, resolver, storage, web) -> None:
    routes, seen = web
    _, c = await login("snap-ids@example.com")
    pid = (await _create_paper(c, resolver, doi="10.1145/3651896"))["id"]
    url = "https://example.org/ids"
    routes[url] = httpx.Response(200, content=SAMPLE_HTML, headers={"content-type": "text/html"})
    sid = (await c.post(f"{API}/papers/{pid}/snapshots", json={"url": url})).json()["id"]
    calls_before = len(seen)
    ghost = uuid.uuid4()

    for bad_pid in ("not-a-uuid", f"{pid}x", "0" * 31):
        assert (await c.get(f"{API}/papers/{bad_pid}/snapshots")).status_code == 422
        assert (await c.post(f"{API}/papers/{bad_pid}/snapshots", json={"url": url})).status_code == 422
        assert (await c.get(f"{API}/papers/{bad_pid}/snapshots/{sid}/content")).status_code == 422
        assert (await c.delete(f"{API}/papers/{bad_pid}/snapshots/{sid}")).status_code == 422
    for bad_sid in ("not-a-uuid", f"{sid}.meta.json", f"{sid}.html"):
        assert (await c.get(f"{API}/papers/{pid}/snapshots/{bad_sid}/content")).status_code == 422
        assert (await c.delete(f"{API}/papers/{pid}/snapshots/{bad_sid}")).status_code == 422

    # Unknown paper -> 404 on all four (and no upstream fetch); unknown snapshot -> 404.
    assert (await c.get(f"{API}/papers/{ghost}/snapshots")).status_code == 404
    assert (await c.post(f"{API}/papers/{ghost}/snapshots", json={"url": url})).status_code == 404
    assert (await c.get(f"{API}/papers/{ghost}/snapshots/{sid}/content")).status_code == 404
    assert (await c.delete(f"{API}/papers/{ghost}/snapshots/{sid}")).status_code == 404
    assert (await c.delete(f"{API}/papers/{pid}/snapshots/{ghost}")).status_code == 404
    assert len(seen) == calls_before

    # The real snapshot is untouched by all of the above.
    assert [s["id"] for s in (await c.get(f"{API}/papers/{pid}/snapshots")).json()] == [sid]


async def test_api_auth_scopes_csrf_and_revoked_pat(login, pat_client, make_client, resolver, storage, web) -> None:
    routes, seen = web
    url = "https://example.org/auth"
    routes[url] = httpx.Response(200, content=SAMPLE_HTML, headers={"content-type": "text/html"})
    _, c = await login("snap-auth@example.com")
    pid = (await _create_paper(c, resolver, doi="10.1145/3651897"))["id"]
    sid = (await c.post(f"{API}/papers/{pid}/snapshots", json={"url": url})).json()["id"]
    calls_before = len(seen)

    # Unauthenticated -> 401 everywhere.
    anon = make_client()
    assert (await anon.get(f"{API}/papers/{pid}/snapshots")).status_code == 401
    assert (await anon.post(f"{API}/papers/{pid}/snapshots", json={"url": url})).status_code == 401
    assert (await anon.get(f"{API}/papers/{pid}/snapshots/{sid}/content")).status_code == 401
    assert (await anon.delete(f"{API}/papers/{pid}/snapshots/{sid}")).status_code == 401

    # A PAT with only use:ai has neither paper scope -> 403 everywhere.
    c_ai = await pat_client(c, scopes=("use:ai",))
    assert (await c_ai.get(f"{API}/papers/{pid}/snapshots")).status_code == 403
    assert (await c_ai.post(f"{API}/papers/{pid}/snapshots", json={"url": url})).status_code == 403
    assert (await c_ai.get(f"{API}/papers/{pid}/snapshots/{sid}/content")).status_code == 403
    assert (await c_ai.delete(f"{API}/papers/{pid}/snapshots/{sid}")).status_code == 403

    # Cookie session from a foreign Origin -> CSRF 403 on create / delete; reads still work.
    evil = {"Origin": "https://evil.example"}
    assert (await c.post(f"{API}/papers/{pid}/snapshots", json={"url": url}, headers=evil)).status_code == 403
    assert (await c.delete(f"{API}/papers/{pid}/snapshots/{sid}", headers=evil)).status_code == 403
    assert (await c.get(f"{API}/papers/{pid}/snapshots", headers=evil)).status_code == 200
    assert len(seen) == calls_before

    # A revoked PAT stops working immediately.
    r = await c.post(f"{API}/tokens", json={"name": "rev", "scopes": ["read:papers"], "expires_in_days": 1})
    assert r.status_code == 201, r.text
    tok = r.json()
    c_rev = make_client(origin=None)
    c_rev.headers["Authorization"] = "Bearer " + tok["token"]
    assert (await c_rev.get(f"{API}/papers/{pid}/snapshots")).status_code == 200
    assert (await c.delete(f"{API}/tokens/{tok['id']}")).status_code == 204
    assert (await c_rev.get(f"{API}/papers/{pid}/snapshots")).status_code == 401

    assert [s["id"] for s in (await c.get(f"{API}/papers/{pid}/snapshots")).json()] == [sid]


async def test_api_content_headers_conditional_requests_and_response_shape(login, resolver, storage, web) -> None:
    routes, _ = web
    url = "https://example.org/headers"
    nul_title_html = b"<html><head><title>Nul\x00Title</title></head><body>x</body></html>"
    routes[url] = httpx.Response(200, content=nul_title_html, headers={"content-type": "text/html"})
    _, c = await login("snap-headers@example.com")
    pid = (await _create_paper(c, resolver, doi="10.1145/3651898"))["id"]
    r = await c.post(f"{API}/papers/{pid}/snapshots", json={"url": url})
    assert r.status_code == 201, r.text
    snap = r.json()
    sid = snap["id"]

    # Response shape: exactly the public fields; no charset / filesystem path leaks.
    assert set(snap) == {"id", "url", "final_url", "title", "content_type", "size", "sha256", "captured_at"}
    assert snap["title"] == "Nul\x00Title"  # NUL in a title is JSON-escaped (files only, no DB column)
    r_list = await c.get(f"{API}/papers/{pid}/snapshots")
    assert r_list.json() == [snap]
    assert str(storage.library) not in r_list.text

    content = await c.get(f"{API}/papers/{pid}/snapshots/{sid}/content")
    assert content.status_code == 200
    assert content.content == nul_title_html
    assert content.headers["cache-control"] == "private, no-cache"
    assert content.headers["content-disposition"].startswith("inline")
    assert f"{sid}.html" in content.headers["content-disposition"]
    etag = content.headers["etag"]
    assert etag == '"' + snap["sha256"] + '"'

    # Weak, list, "*" and padded tags match -> 304 that still carries the sandbox CSP; others -> full 200.
    for inm in ("W/" + etag, '"nope", ' + etag, "*", "  " + etag + "  "):
        r304 = await c.get(f"{API}/papers/{pid}/snapshots/{sid}/content", headers={"If-None-Match": inm})
        assert r304.status_code == 304, inm
        assert r304.content == b""
        assert r304.headers["content-security-policy"] == SNAPSHOT_CSP
        assert r304.headers["etag"] == etag
    for inm in ('"nope"', etag[1:-1], ""):
        r200 = await c.get(f"{API}/papers/{pid}/snapshots/{sid}/content", headers={"If-None-Match": inm})
        assert r200.status_code == 200, inm
        assert r200.content == nul_title_html


async def test_api_concurrent_deletes_and_delete_during_capture(login, resolver, storage, monkeypatch) -> None:
    _, c = await login("snap-race@example.com")
    pid = (await _create_paper(c, resolver, doi="10.1145/3651899"))["id"]
    factory, gate, arrived = _gated_web()
    monkeypatch.setattr(snapshots_api, "_http_client_factory", factory)
    gate.set()
    sid = (await c.post(f"{API}/papers/{pid}/snapshots", json={"url": "https://example.org/a"})).json()["id"]

    # Two deletes of the same snapshot at once: exactly one 204, the other 404, nothing left behind.
    r1, r2 = await asyncio.gather(
        c.delete(f"{API}/papers/{pid}/snapshots/{sid}"), c.delete(f"{API}/papers/{pid}/snapshots/{sid}")
    )
    assert sorted([r1.status_code, r2.status_code]) == [204, 404]
    assert _no_leftovers(storage.library, uuid.UUID(pid))

    # A capture held upstream while another snapshot of the same paper is deleted: both succeed independently.
    keep = (await c.post(f"{API}/papers/{pid}/snapshots", json={"url": "https://example.org/b"})).json()["id"]
    gate.clear()
    arrived.clear()
    capture = asyncio.create_task(c.post(f"{API}/papers/{pid}/snapshots", json={"url": "https://example.org/c"}))
    await _wait_for(lambda: len(arrived) == 1)
    assert (await c.delete(f"{API}/papers/{pid}/snapshots/{keep}")).status_code == 204
    gate.set()
    r = await capture
    assert r.status_code == 201, r.text
    assert [s["id"] for s in (await c.get(f"{API}/papers/{pid}/snapshots")).json()] == [r.json()["id"]]
    inc = storage.library / ".incoming"
    assert (not inc.exists()) or list(inc.iterdir()) == []
