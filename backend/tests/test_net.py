from __future__ import annotations

import asyncio
import ipaddress
import socket

import httpx
import pytest

from app.core import net
from app.core.net import (
    BlockedDestination,
    SafeNetworkBackend,
    check_ip,
    safe_client,
    safe_get_bytes,
    safe_stream,
    validate_url,
)
from app.schemas.metadata import UpstreamError


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1",
        "0.0.0.0", "::1", "::ffff:127.0.0.1", "::ffff:10.0.0.1", "fd00::1", "fe80::1",
        "64:ff9b::7f00:1", "224.0.0.1", "2002:7f00:1::1", "::",
    ],
)
def test_check_ip_blocks(ip: str) -> None:
    with pytest.raises(BlockedDestination):
        check_ip(ipaddress.ip_address(ip))


@pytest.mark.parametrize("ip", ["8.8.8.8", "2606:4700::1111", "::ffff:8.8.8.8"])
def test_check_ip_allows(ip: str) -> None:
    check_ip(ipaddress.ip_address(ip))


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd", "ftp://example.com/x", "http://user:pw@example.com/",
        "https://example.com:22/", "http://example.com:8080/", "http://127.0.0.1/",
        "http://[::1]/", "http://[::ffff:7f00:1]/", "https:///nohost",
    ],
)
def test_validate_url_rejects(url: str) -> None:
    with pytest.raises(BlockedDestination):
        validate_url(url)


def test_validate_url_ok_and_allowlist() -> None:
    assert validate_url("https://Example.com:443/x").host == "example.com"
    assert validate_url("http://example.com:80/").scheme == "http"
    validate_url("https://api.crossref.org/works", {"api.crossref.org"})
    with pytest.raises(BlockedDestination):
        validate_url("https://evil.test/", {"api.crossref.org"})


def _fake_getaddrinfo(mapping: dict[str, list[str]]):
    async def fake(host, port, **kw):
        return [
            (socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port))
            for a in mapping[host]
        ]

    return fake


async def test_backend_blocks_mixed_resolution(monkeypatch) -> None:
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(
        loop, "getaddrinfo", _fake_getaddrinfo({"mixed.test": ["8.8.8.8", "10.0.0.5"], "evil.test": ["127.0.0.1"]})
    )
    backend = SafeNetworkBackend()
    for host in ("mixed.test", "evil.test"):
        with pytest.raises(BlockedDestination):
            await backend.connect_tcp(host, 80)
    with pytest.raises(BlockedDestination):
        await backend.connect_unix_socket("/var/run/docker.sock")


async def test_dns_name_to_loopback_blocked_via_client(monkeypatch) -> None:
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", _fake_getaddrinfo({"evil.test": ["127.0.0.1"]}))
    async with safe_client() as client:
        with pytest.raises(BlockedDestination):
            await client.get("http://evil.test/")


async def test_real_request_to_loopback_never_connects() -> None:
    connections = 0

    async def handler(reader, writer):
        nonlocal connections
        connections += 1
        writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        async with safe_client() as client:
            with pytest.raises(BlockedDestination):
                await client.get(f"http://127.0.0.1:{port}/")
        await asyncio.sleep(0.05)
    finally:
        server.close()
        await server.wait_closed()
    assert connections == 0


def test_client_settings() -> None:
    c = safe_client(allowed_hosts={"A.test"})
    assert c.allowed_hosts == {"a.test"}
    assert c.follow_redirects is False
    assert c.headers["user-agent"].startswith("BiblioFlow/0.2")


def _mock_client(handler, allowed=None) -> httpx.AsyncClient:
    c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    c.allowed_hosts = allowed  # type: ignore[attr-defined]
    return c


async def test_stream_follows_safe_redirect() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/a":
            return httpx.Response(302, headers={"location": "/b"})
        return httpx.Response(200, content=b"ok")

    async with _mock_client(handler) as c:
        async with safe_stream(c, "https://example.com/a") as r:
            assert r.url.path == "/b"
            assert await r.aread() == b"ok"


@pytest.mark.parametrize("target", ["http://169.254.169.254/latest", "http://[::1]/", "ftp://example.com/", "https://example.com:22/"])
async def test_stream_blocks_bad_redirect(target: str) -> None:
    async with _mock_client(lambda req: httpx.Response(302, headers={"location": target})) as c:
        with pytest.raises(BlockedDestination):
            async with safe_stream(c, "https://example.com/a"):
                pass


async def test_stream_blocks_non_allowlisted_redirect() -> None:
    async with _mock_client(lambda req: httpx.Response(301, headers={"location": "https://other.test/"}), {"example.com"}) as c:
        with pytest.raises(BlockedDestination):
            async with safe_stream(c, "https://example.com/a"):
                pass


async def test_stream_too_many_redirects() -> None:
    async with _mock_client(lambda req: httpx.Response(302, headers={"location": "/loop"})) as c:
        with pytest.raises(BlockedDestination):
            async with safe_stream(c, "https://example.com/a"):
                pass


async def test_get_bytes_cap_and_status() -> None:
    async with _mock_client(lambda req: httpx.Response(200, content=b"x" * 100)) as c:
        _, body = await safe_get_bytes(c, "https://example.com/", max_bytes=100)
        assert len(body) == 100
        with pytest.raises(UpstreamError):
            await safe_get_bytes(c, "https://example.com/", max_bytes=99)
    async with _mock_client(lambda req: httpx.Response(500)) as c:
        with pytest.raises(UpstreamError):
            await safe_get_bytes(c, "https://example.com/", max_bytes=10)


async def test_get_bytes_chunked_cap() -> None:
    async def gen():
        for _ in range(5):
            yield b"y" * 50

    async with _mock_client(lambda req: httpx.Response(200, content=gen())) as c:
        with pytest.raises(UpstreamError):
            await safe_get_bytes(c, "https://example.com/", max_bytes=120)


async def test_get_bytes_transport_error_is_upstream() -> None:
    def boom(req):
        raise httpx.ConnectError("nope")

    async with _mock_client(boom) as c:
        with pytest.raises(UpstreamError):
            await safe_get_bytes(c, "https://example.com/", max_bytes=10)


def test_module_exports() -> None:
    assert net.ALLOWED_PORTS == {80, 443}


@pytest.mark.parametrize(
    "url",
    [
        "http://0.0.0.0/",
        "http://0.1.2.3/",
        "http://100.64.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://172.16.0.1/",
        "http://192.168.0.1/",
        "http://localhost/",
        "http://LOCALHOST/",
        "http://localhost./",
        "http://sub.localhost/",
        "http://mdns-host" + ".local/",
        "http://mdns-host" + ".local./",
        "http://[fc00::1]/",
        "http://[fd00::1]/",
        "http://[fe80::1]/",
        "http://[64:ff9b::7f00:1]/",
        "http://[2002:7f00:1::1]/",
        "http://[::]/",
        "http://user@example.com/",
        "javascript:alert(1)",
        "data:text/html,hi",
        "gopher://127.0.0.1:6379/",
        "",
    ],
)
def test_validate_url_rejects_ssrf_bypass_variants(url: str) -> None:
    with pytest.raises(BlockedDestination):
        validate_url(url)


def test_validate_url_allowlist_rejects_trailing_dot_and_subdomain() -> None:
    with pytest.raises(BlockedDestination):
        validate_url("https://api.crossref.org./works", {"api.crossref.org"})
    with pytest.raises(BlockedDestination):
        validate_url("https://sub.api.crossref.org/works", {"api.crossref.org"})
    with pytest.raises(BlockedDestination):
        validate_url("https://evilapi.crossref.org/works", {"api.crossref.org"})


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize(
    "location",
    [
        "//127.0.0.1/secret",
        "//localhost/secret",
        "http://[::ffff:127.0.0.1]/secret",
        "http://0.0.0.0/secret",
    ],
)
async def test_stream_blocks_redirect_bypass_variants(status: int, location: str) -> None:
    async with _mock_client(lambda req: httpx.Response(status, headers={"location": location})) as c:
        with pytest.raises(BlockedDestination):
            async with safe_stream(c, "https://example.com/start"):
                pass


async def test_stream_blocks_missing_location_and_second_hop_ssrf() -> None:
    async with _mock_client(lambda req: httpx.Response(302)) as c:
        with pytest.raises(BlockedDestination):
            async with safe_stream(c, "https://example.com/no-loc"):
                pass

    def two_hop(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/hop1":
            return httpx.Response(302, headers={"location": "/hop2"})
        return httpx.Response(307, headers={"location": "http://169.254.169.254/latest/meta-data/"})

    async with _mock_client(two_hop) as c:
        with pytest.raises(BlockedDestination):
            async with safe_stream(c, "https://example.com/hop1"):
                pass


@pytest.mark.parametrize("resolved", [["::ffff:127.0.0.1"], ["64:ff9b::10.0.0.1"], ["fe80::1%eth0"]])
async def test_backend_blocks_special_ipv6_dns_results(monkeypatch, resolved: list[str]) -> None:
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "getaddrinfo", _fake_getaddrinfo({"rebind.test": resolved}))
    backend = SafeNetworkBackend()
    with pytest.raises(BlockedDestination):
        await backend.connect_tcp("rebind.test", 443)


async def test_backend_raises_connect_error_on_empty_dns(monkeypatch) -> None:
    import httpcore

    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "getaddrinfo", _fake_getaddrinfo({"empty.test": []}))
    backend = SafeNetworkBackend()
    with pytest.raises(httpcore.ConnectError):
        await backend.connect_tcp("empty.test", 443)


async def test_safe_get_bytes_status_timeouts_content_length_and_secret_non_leakage() -> None:
    from app.core.net import UpstreamHTTPError, safe_get_json

    secret_param = "secret-query-param-123"
    secret_header = \"x\" * 16

    # 429 raises UpstreamHTTPError with status_code and never leaks params/headers
    async with _mock_client(lambda req: httpx.Response(429, content=b"rate limited")) as c:
        with pytest.raises(UpstreamHTTPError) as exc_info:
            await safe_get_bytes(
                c,
                "https://example.com/api",
                max_bytes=1024,
                params={"api_key": secret_param},
                headers={"x-api-key": secret_header},
            )
        assert exc_info.value.status_code == 429
        assert secret_param not in str(exc_info.value) and secret_header not in str(exc_info.value)

    # ReadTimeout / ConnectTimeout map to UpstreamError without leaking URL or secrets
    for exc_cls in (httpx.ReadTimeout, httpx.ConnectTimeout):
        def _boom(req: httpx.Request, cls=exc_cls):
            raise cls(f"timed out requesting https://example.com/?key={secret_param}")

        async with _mock_client(_boom) as c:
            with pytest.raises(UpstreamError) as exc_info:
                await safe_get_bytes(
                    c,
                    "https://example.com/api",
                    max_bytes=1024,
                    params={"key": secret_param},
                )
            assert str(exc_info.value) == f"upstream request failed: {exc_cls.__name__}"
            assert secret_param not in str(exc_info.value)

    # Declared Content-Length over max_bytes aborts before reading stream
    read_chunks = 0

    async def tracked_stream():
        nonlocal read_chunks
        read_chunks += 1
        yield b"x" * 10

    async with _mock_client(
        lambda req: httpx.Response(200, headers={"content-length": "999"}, content=tracked_stream())
    ) as c:
        with pytest.raises(UpstreamError, match="too large"):
            await safe_get_bytes(c, "https://example.com/", max_bytes=100)
    assert read_chunks == 0

    # Non-numeric Content-Length is ignored and streaming cap still enforced
    async with _mock_client(
        lambda req: httpx.Response(200, headers={"content-length": "not-a-number"}, content=b"a" * 50)
    ) as c:
        _, body = await safe_get_bytes(c, "https://example.com/", max_bytes=50)
        assert len(body) == 50
        with pytest.raises(UpstreamError, match="too large"):
            await safe_get_bytes(c, "https://example.com/", max_bytes=49)

    # Invalid URL raises BlockedDestination
    async with _mock_client(lambda req: httpx.Response(200)) as c:
        with pytest.raises(BlockedDestination, match="invalid URL"):
            await safe_get_bytes(c, "http://[::1", max_bytes=10)

    # safe_get_json valid / invalid / oversized
    async with _mock_client(lambda req: httpx.Response(200, content=b'{"ok":true}')) as c:
        assert await safe_get_json(c, "https://example.com/", max_bytes=64) == {"ok": True}
        with pytest.raises(UpstreamError, match="too large"):
            await safe_get_json(c, "https://example.com/", max_bytes=5)
    async with _mock_client(lambda req: httpx.Response(200, content=b"{bad")) as c:
        with pytest.raises(UpstreamError, match="invalid JSON"):
            await safe_get_json(c, "https://example.com/", max_bytes=64)


async def test_safe_stream_redirect_hop_edges_post_to_get_and_invalid_target() -> None:
    # max_redirects=0 rejects any redirect
    async with _mock_client(lambda req: httpx.Response(302, headers={"location": "/next"})) as c:
        with pytest.raises(BlockedDestination, match="too many redirects"):
            async with safe_stream(c, "https://example.com/start", max_redirects=0):
                pass

    # Exact 3 hops succeed; 4th hop fails
    def hop_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/h0":
            return httpx.Response(302, headers={"location": "/h1"})
        if req.url.path == "/h1":
            return httpx.Response(302, headers={"location": "/h2"})
        if req.url.path == "/h2":
            return httpx.Response(302, headers={"location": "/h3"})
        return httpx.Response(200, content=b"done")

    async with _mock_client(hop_handler) as c:
        async with safe_stream(c, "https://example.com/h0", max_redirects=3) as r:
            assert r.url.path == "/h3" and await r.aread() == b"done"
        with pytest.raises(BlockedDestination, match="too many redirects"):
            async with safe_stream(c, "https://example.com/h0", max_redirects=2):
                pass

    # POST switches to GET after redirect
    methods: list[str] = []

    def post_redir(req: httpx.Request) -> httpx.Response:
        methods.append(req.method)
        if req.url.path == "/submit":
            return httpx.Response(303, headers={"location": "/done"})
        return httpx.Response(200, content=b"ok")

    async with _mock_client(post_redir) as c:
        async with safe_stream(c, "https://example.com/submit", method="POST") as r:
            assert await r.aread() == b"ok"
    assert methods == ["POST", "GET"]

    # Invalid redirect Location raises RemoteProtocolError in safe_stream and UpstreamError in safe_get_bytes
    async with _mock_client(lambda req: httpx.Response(302, headers={"location": "http://[::1"})) as c:
        with pytest.raises(httpx.RemoteProtocolError):
            async with safe_stream(c, "https://example.com/start"):
                pass
        with pytest.raises(UpstreamError, match="RemoteProtocolError"):
            await safe_get_bytes(c, "https://example.com/start", max_bytes=64)

    # Off-host redirect blocked by allowlist never delivers sensitive headers to target host
    seen_hosts: list[str] = []

    def off_host(req: httpx.Request) -> httpx.Response:
        seen_hosts.append(req.url.host)
        return httpx.Response(302, headers={"location": "https://evil.test/steal"})

    async with _mock_client(off_host, {"api.semanticscholar.org"}) as c:
        with pytest.raises(BlockedDestination):
            async with safe_stream(c, "https://api.semanticscholar.org/x", headers={"x-api-key": "top-secret"}):
                pass
    assert seen_hosts == ["api.semanticscholar.org"]


async def test_backend_dns_oserror_and_public_ip_fallback(monkeypatch) -> None:
    import httpcore

    loop = asyncio.get_running_loop()

    async def fail_dns(host, port, **kw):
        raise socket.gaierror("NXDOMAIN")

    monkeypatch.setattr(loop, "getaddrinfo", fail_dns)
    backend = SafeNetworkBackend()
    with pytest.raises(httpcore.ConnectError, match="cannot resolve"):
        await backend.connect_tcp("nxdomain.test", 443)

    # Multiple public IPs: first ConnectError falls back to second public IP
    monkeypatch.setattr(loop, "getaddrinfo", _fake_getaddrinfo({"multi.test": ["8.8.8.8", "1.1.1.1"]}))
    attempted: list[str] = []
    sentinel = object()

    async def fake_connect(host, port, **kw):
        attempted.append(host)
        if host == "8.8.8.8":
            raise httpcore.ConnectError("first unreachable")
        return sentinel

    monkeypatch.setattr(backend._inner, "connect_tcp", fake_connect)
    stream = await backend.connect_tcp("multi.test", 443)
    assert stream is sentinel
    assert attempted == ["8.8.8.8", "1.1.1.1"]


def test_safe_client_ignores_env_proxy_and_includes_mailto(monkeypatch) -> None:
    from app.core.config import get_settings

    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9999")
    monkeypatch.setattr(get_settings(), "crossref_mailto", "lab@example.org")
    c = safe_client()
    assert "mailto:lab@example.org" in c.headers["user-agent"]
    assert c._mounts == {}
