"""Web page snapshot attachments (specs/web-snapshot.md). All HTTP is mocked; no real network."""

from __future__ import annotations

import asyncio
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
