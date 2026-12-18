"""More metadata-client / identifier / SSRF boundary tests (follow-up to #202 and #217).

All HTTP goes through ``httpx.MockTransport`` or a loopback server that must never be contacted; DNS is replaced by
numeric-only ``getaddrinfo`` (``AI_NUMERICHOST``), so nothing here touches the external network.
"""

from __future__ import annotations

import asyncio
import gzip
import ipaddress
import socket
import uuid
from pathlib import Path

import httpx
import pytest

from app.core.net import (
    BlockedDestination,
    UpstreamHTTPError,
    check_ip,
    safe_client,
    safe_get_bytes,
    safe_get_json,
    safe_stream,
    validate_url,
)
from app.schemas.metadata import UpstreamError
from app.services import snapshots
from app.services.metadata.arxiv import ArxivClient
from app.services.metadata.crossref import CrossrefClient, to_metadata
from app.services.metadata.identifiers import parse_query
from app.services.metadata.resolver import ALLOWED_HOSTS, DefaultResolver
from app.services.metadata.semantic_scholar import SemanticScholarClient
from app.services.snapshots import SnapshotError

PII = "S0142061525003874"


def _client(handler, allowed: set[str] | None = None) -> httpx.AsyncClient:
    c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    c.allowed_hosts = allowed  # type: ignore[attr-defined]
    return c


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    async def get(self, k):
        return self.store.get(k)

    async def set(self, k, v, ex=None):
        self.store[k] = v


# ------------------------------------------------------------------ check_ip / validate_url


@pytest.mark.parametrize(
    "ip",
    [
        "100.127.255.255",  # last address of the CGNAT range
        "198.18.0.1",  # benchmarking
        "192.0.0.1",  # IETF protocol assignments
        "192.0.2.1",  # TEST-NET-1
        "198.51.100.1",  # TEST-NET-2
        "203.0.113.1",  # TEST-NET-3
        "240.0.0.1",  # reserved
        "255.255.255.255",  # broadcast
        "::ffff:0.0.0.0",
        "::ffff:169.254.169.254",  # IPv4-mapped metadata endpoint
        "::7f00:1",  # deprecated IPv4-compatible loopback
        "2002:a00:1::1",  # 6to4 wrapping 10.0.0.1
        "2001::1",  # Teredo
        "2001:db8::1",  # documentation
        "64:ff9b:1::a00:1",  # local-use NAT64 prefix (not unwrapped, still not global)
        "ff02::1",  # IPv6 multicast
    ],
)
def test_check_ip_blocks_more_special_ranges(ip: str) -> None:
    with pytest.raises(BlockedDestination):
        check_ip(ipaddress.ip_address(ip))


@pytest.mark.parametrize(
    "ip",
    [
        "100.128.0.1",  # just past CGNAT
        "172.15.255.255",  # just below 172.16/12
        "172.32.0.1",  # just past 172.16/12
        "1.1.1.1",
        "2001:4860:4860::8888",
        "64:ff9b::808:808",  # well-known NAT64 wrapping a public address
        "2002:808:808::1",  # 6to4 wrapping a public address
    ],
)
def test_check_ip_allows_public_range_edges(ip: str) -> None:
    check_ip(ipaddress.ip_address(ip))


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com\x00/",
        "http://example.com\r\n/",
        "https://example.com:0/",
        "https://example.com:65536/",
        "http:/example.com/",
        "http:example.com",
        "http://１２７.０.０.１/",  # full-width digits
        "http://0177.0.0.1/",
        "http://example.com@127.0.0.1/",
        "http://[::127.0.0.1]/",
        "http://[::ffff:a9fe:a9fe]/",
        "http://[fe80::1%25eth0]/",
    ],
)
def test_validate_url_rejects_malformed_and_disguised_hosts(url: str) -> None:
    with pytest.raises(BlockedDestination):
        validate_url(url)


def test_validate_url_normalizes_scheme_host_case_and_allows_either_standard_port() -> None:
    assert validate_url("HTTP://example.com/").scheme == "http"
    assert validate_url("https://API.CROSSREF.ORG/works", {"api.crossref.org"}).host == "api.crossref.org"
    assert validate_url("http://example.com:443/").port == 443
    assert validate_url("https://example.com:80/").port == 80


@pytest.mark.parametrize("host", ["2130706433", "127.1", "0x7f000001", "017700000001", "0x7f.0.0.1"])
async def test_numeric_loopback_spellings_pass_url_check_but_never_connect(monkeypatch, host: str) -> None:
    """``validate_url`` does not recognise these as IP literals; the connect-time check is what stops them."""
    validate_url(f"http://{host}/")  # not an error: the host is treated as a name
    loop = asyncio.get_running_loop()
    real = loop.getaddrinfo
    resolved: list[str] = []

    async def numeric_only(h, port, **kw):  # the OS parser, without any DNS query
        resolved.append(h)
        return await real(h, port, type=kw.get("type", 0), flags=socket.AI_NUMERICHOST)

    monkeypatch.setattr(loop, "getaddrinfo", numeric_only)
    connections = 0

    async def handler(reader, writer):
        nonlocal connections
        connections += 1
        writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        async with safe_client() as client:
            with pytest.raises(BlockedDestination, match="127.0.0.1"):
                await client.get(f"http://{host}:{port}/")
        await asyncio.sleep(0.05)
    finally:
        server.close()
        await server.wait_closed()
    assert resolved == [host]
    assert connections == 0


# ------------------------------------------------------------------ redirects


@pytest.mark.parametrize(
    "location", ["data:text/plain,x", "javascript:alert(1)", "mailto:you@example.com", "about:blank"]
)
async def test_redirect_to_non_hierarchical_scheme_is_blocked_not_a_raw_error(location: str) -> None:
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        return httpx.Response(302, headers={"location": location})

    async with _client(handler) as c:
        with pytest.raises(BlockedDestination):
            async with safe_stream(c, "https://example.com/start"):
                pass
        with pytest.raises((BlockedDestination, UpstreamError)):
            await safe_get_bytes(c, "https://example.com/start", max_bytes=64)
    assert seen == ["https://example.com/start"] * 2

    # The metadata clients surface it as UpstreamError (the API maps that to 502, not 500).
    with pytest.raises(UpstreamError):
        await CrossrefClient(_client(handler, set(ALLOWED_HOSTS))).get("10.1145/3651890")


@pytest.mark.parametrize("location", ["data:text/html,<h1>x</h1>", "javascript:alert(1)"])
async def test_snapshot_redirect_to_non_hierarchical_scheme_is_400(tmp_path: Path, location: str) -> None:
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        return httpx.Response(302, headers={"location": location})

    def factory() -> httpx.AsyncClient:
        client = safe_client()
        client._transport = httpx.MockTransport(handler)
        return client

    with pytest.raises(SnapshotError) as exc:
        await snapshots.capture_snapshot(factory, paper_id=uuid.uuid4(), url="https://example.org/r", root=tmp_path)
    assert exc.value.status_code == 400
    assert seen == ["https://example.org/r"]


@pytest.mark.parametrize("location", ["\\\\127.0.0.1\\x", "/\\127.0.0.1/", "\\/127.0.0.1/"])
async def test_backslash_redirects_stay_on_the_original_host(location: str) -> None:
    hosts: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        hosts.append(req.url.host)
        if req.url.path == "/start":
            return httpx.Response(302, headers={"location": location})
        return httpx.Response(200, content=b"ok")

    async with _client(handler, {"example.com"}) as c:
        _, body = await safe_get_bytes(c, "https://example.com/start", max_bytes=64)
    assert body == b"ok"
    assert hosts == ["example.com", "example.com"]


async def test_redirect_with_empty_location_header_is_blocked() -> None:
    async with _client(lambda r: httpx.Response(301, headers={"location": ""})) as c:
        with pytest.raises(BlockedDestination, match="without Location"):
            async with safe_stream(c, "https://example.com/start"):
                pass


@pytest.mark.parametrize("status", [300, 304, 305, 306])
async def test_non_redirect_3xx_is_not_followed(status: int) -> None:
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.host)
        return httpx.Response(status, headers={"location": "http://127.0.0.1/admin"})

    async with _client(handler) as c:
        with pytest.raises(UpstreamHTTPError) as exc:
            await safe_get_bytes(c, "https://example.com/x", max_bytes=64)
    assert exc.value.status_code == status
    assert seen == ["example.com"]


# ------------------------------------------------------------------ response size / encoding / timeouts


async def test_declared_length_exactly_at_cap_is_read_and_one_over_is_refused() -> None:
    async with _client(lambda r: httpx.Response(200, headers={"content-length": "10"}, content=b"x" * 10)) as c:
        _, body = await safe_get_bytes(c, "https://example.com/", max_bytes=10)
        assert body == b"x" * 10
        with pytest.raises(UpstreamError, match="too large"):
            await safe_get_bytes(c, "https://example.com/", max_bytes=9)


async def test_gzip_bomb_is_capped_on_decoded_size_and_bad_gzip_is_upstream_error() -> None:
    bomb = gzip.compress(b"a" * (3 * 1024 * 1024))
    assert len(bomb) < 64 * 1024  # the declared (compressed) length passes the pre-check
    headers = {"content-encoding": "gzip", "content-length": str(len(bomb))}
    async with _client(lambda r: httpx.Response(200, headers=headers, content=bomb)) as c:
        with pytest.raises(UpstreamError, match="too large"):
            await safe_get_bytes(c, "https://example.com/", max_bytes=2 * 1024 * 1024)

    async with _client(lambda r: httpx.Response(200, headers={"content-encoding": "gzip"}, content=b"not gzip")) as c:
        with pytest.raises(UpstreamError, match="DecodingError"):
            await safe_get_bytes(c, "https://example.com/", max_bytes=1024)

    # The arXiv client goes through the same cap.
    with pytest.raises(UpstreamError):
        await ArxivClient(_client(lambda r: httpx.Response(200, headers=headers, content=bomb))).get("2405.12345")


async def test_timeout_in_the_middle_of_the_body_is_upstream_error() -> None:
    async def body():
        yield b'{"message": {'
        raise httpx.ReadTimeout("stalled")

    with pytest.raises(UpstreamError, match="ReadTimeout"):
        await safe_get_bytes(_client(lambda r: httpx.Response(200, content=body())), "https://example.com/", max_bytes=1024)
    with pytest.raises(UpstreamError):
        await CrossrefClient(_client(lambda r: httpx.Response(200, content=body()))).get("10.1145/3651890")


@pytest.mark.parametrize(
    "payload",
    [
        b"[" * 100_000 + b"]" * 100_000,  # nested past the recursion limit, still well under 2 MiB
        b'{"message": ' * 50_000 + b"1" + b"}" * 50_000,
    ],
)
async def test_deeply_nested_json_is_upstream_error(payload: bytes) -> None:
    assert len(payload) < 2 * 1024 * 1024
    with pytest.raises(UpstreamError, match="invalid JSON"):
        await safe_get_json(_client(lambda r: httpx.Response(200, content=payload)), "https://example.com/", max_bytes=2 * 1024 * 1024)
    with pytest.raises(UpstreamError):
        await CrossrefClient(_client(lambda r: httpx.Response(200, content=payload))).get("10.1145/3651890")


@pytest.mark.parametrize("content", [b'{"message": "\xff\xfe"}', b"", b"NaN", b"[]"])
async def test_crossref_undecodable_empty_or_scalar_json_is_upstream_error(content: bytes) -> None:
    with pytest.raises(UpstreamError):
        await CrossrefClient(_client(lambda r: httpx.Response(200, content=content))).get("10.1145/3651890")


async def test_crossref_204_no_content_is_upstream_error() -> None:
    with pytest.raises(UpstreamError, match="invalid JSON"):
        await CrossrefClient(_client(lambda r: httpx.Response(204))).get("10.1145/3651890")


# ------------------------------------------------------------------ malformed CrossRef / Semantic Scholar payloads


@pytest.mark.parametrize("items", [5, True, {"0": {"DOI": "10.1/x", "title": ["T"]}}, "abc"])
async def test_crossref_items_that_are_not_a_list_are_upstream_errors(items) -> None:
    c = _client(lambda r: httpx.Response(200, json={"message": {"items": items}}))
    with pytest.raises(UpstreamError):
        await CrossrefClient(c).get_by_pii(PII)
    with pytest.raises(UpstreamError):
        await CrossrefClient(c).search("scalable bgp")


@pytest.mark.parametrize("items", [None, []])
async def test_crossref_missing_or_empty_items_are_no_results(items) -> None:
    c = _client(lambda r: httpx.Response(200, json={"message": {"items": items}}))
    assert await CrossrefClient(c).get_by_pii(PII) is None
    assert await CrossrefClient(c).search("scalable bgp") == []


@pytest.mark.parametrize("doi", [123, ["10.1/x"], {"value": "10.1/x"}, None, True])
def test_crossref_non_string_doi_is_skipped(doi) -> None:
    assert to_metadata({"DOI": doi, "title": ["T"]}) is None


@pytest.mark.parametrize("authors", [5, "Ada Lovelace", {"family": "Lovelace"}, None, True])
def test_crossref_non_list_author_field_yields_no_authors(authors) -> None:
    meta = to_metadata({"DOI": "10.1/x", "title": ["T"], "author": authors})
    assert meta is not None and meta.authors == []


async def test_crossref_malformed_work_via_resolver_is_not_a_crash() -> None:
    """DOI and PII lookups go straight to CrossRef (no gather); malformed fields must not raise TypeError."""

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.startswith("/works/"):
            return httpx.Response(200, json={"message": {"DOI": 10, "title": ["T"], "author": 7}})
        return httpx.Response(200, json={"message": {"items": 3}})

    c = _client(handler)
    r = DefaultResolver(ArxivClient(c), CrossrefClient(c), SemanticScholarClient(c), _FakeRedis())
    res = await r.resolve("10.1145/3651890")
    assert res.kind == "doi" and res.results == []
    with pytest.raises(UpstreamError):
        await r.resolve(PII)


@pytest.mark.parametrize(
    "row",
    [
        {"title": "T", "externalIds": ["DOI", "10.1/x"]},
        {"title": 123, "externalIds": {"DOI": "10.1/x"}},
        {"title": "T", "externalIds": {"DOI": 5}},
        {"title": "T", "externalIds": {"DOI": "10.1/x"}, "authors": 5},
    ],
)
async def test_resolver_tolerates_malformed_semantic_scholar_rows(caplog, row) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "api.semanticscholar.org":
            return httpx.Response(200, json={"data": [row]})
        return httpx.Response(200, json={"message": {"items": [{"DOI": "10.1/ok", "title": ["Crossref Hit"]}]}})

    c = _client(handler)
    redis = _FakeRedis()
    with caplog.at_level("WARNING"):
        res = await DefaultResolver(ArxivClient(c), CrossrefClient(c), SemanticScholarClient(c), redis).resolve(
            "some long title words"
        )
    assert [m.doi for m in res.results] == ["10.1/ok"]
    # Either S2 returned "no match" (cached) or failed (not cached, logged by class name only); never a crash.
    if "semantic scholar match failed" in caplog.text:
        assert redis.store == {}


# ------------------------------------------------------------------ identifiers and what reaches the wire


@pytest.mark.parametrize(
    "q,expected",
    [
        ("10.123/x", ("title", "10.123/x")),  # registrant code shorter than 4 digits
        ("10.1234567890/x", ("title", "10.1234567890/x")),  # longer than 9 digits
        ("10.1145/ 3651890", ("title", "10.1145/ 3651890")),  # whitespace inside the suffix
        ("2405.123456", ("title", "2405.123456")),  # 6-digit arXiv number
        ("2405.12345v", ("title", "2405.12345v")),  # version marker without a number
        ("arXiv:2405.12345v2v3", ("title", "arXiv:2405.12345v2v3")),
        ("2405.1234", ("arxiv", "2405.1234")),  # 4-digit numbers (2007-2014)
        (" \t2405.12345\n", ("arxiv", "2405.12345")),
        ("arxiv:", ("title", "arxiv:")),
        ("doi:", ("title", "doi:")),
        ("doi:doi:10.1145/3651890", ("title", "doi:doi:10.1145/3651890")),
        ("https://", ("title", "https://")),
        ("https://doi.org/", ("title", "https://doi.org/")),
        ("https://doi.org/10.1145/3651890?utm=x#frag", ("doi", "10.1145/3651890")),
        ("https://arxiv.org/abs/2405.12345?context=cs", ("arxiv", "2405.12345")),
        ("https://arxiv.org/abs/2405.12345.pdf", ("arxiv", "2405.12345")),
        ("https://arxiv.org/abs/", ("title", "https://arxiv.org/abs/")),
        ("https://arxiv.org/html/2405.12345", ("title", "https://arxiv.org/html/2405.12345")),
        ("https://arxiv.org/abs/2405.12345%00", ("title", "https://arxiv.org/abs/2405.12345%00")),
        ("https://user" + "@" + "arxiv.org:8443/abs/2405.12345", ("arxiv", "2405.12345")),  # only the id is kept
        ("ftp://arxiv.org/abs/2405.12345", ("title", "ftp://arxiv.org/abs/2405.12345")),
        (f"https://sciencedirect.com/pii/{PII}", ("pii", PII)),
        (f"https://example.com/?pii=junk&pii={PII}", ("pii", PII)),
        ("https://doi.org/10.1/%2e%2e/%2e%2e/members", ("title", "https://doi.org/10.1/%2e%2e/%2e%2e/members")),
    ],
)
def test_parse_query_more_boundaries(q: str, expected: tuple[str, str]) -> None:
    p = parse_query(q)
    assert (p.kind, p.value) == expected


async def test_percent_encoded_nul_in_doi_url_is_never_sent_raw() -> None:
    """``%00`` in a doi.org URL passes the API's raw-NUL check (#217); it must reach CrossRef only encoded."""
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(404)

    c = _client(handler, set(ALLOWED_HOSTS))
    res = await DefaultResolver(ArxivClient(c), CrossrefClient(c), SemanticScholarClient(c)).resolve(
        "https://doi.org/10.1145%2F3651890%00"
    )
    assert res.kind == "doi" and res.results == []
    assert [r.url.host for r in seen] == ["api.crossref.org"]
    assert b"\x00" not in seen[0].url.raw_path and seen[0].url.raw_path.startswith(b"/works/10.1145/3651890%00")


async def test_dot_segments_in_a_doi_stay_on_the_crossref_host() -> None:
    """A DOI suffix may contain ``..``; whatever path httpx normalises it to, the request stays on CrossRef and a
    non-work payload is not turned into metadata."""
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"message": {"items": [], "total-results": 0}})

    c = _client(handler, set(ALLOWED_HOSTS))
    assert parse_query("10.1145/../../members").kind == "doi"
    assert await CrossrefClient(c).get("10.1145/../../members") is None
    assert [r.url.host for r in seen] == ["api.crossref.org"]
