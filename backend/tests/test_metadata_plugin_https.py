"""Metadata plugin client over a real TLS connection (specs/plugin-stage2-metadata.md 2.2, 2.3, 5.2, 5.3; 12 章).

``test_metadata_plugin_client.py`` covers the classification with ``httpx.MockTransport``. Here the plugin is a local
HTTPS server on 127.0.0.1 (a thread in this process) with a throwaway CA made by the ``openssl`` command at test time,
so the TLS handshake, certificate and host name checks, redirects, timeouts and the request headers go through the
real httpx / httpcore / ssl stack. Nothing leaves the machine. No database.

The plugins are built directly as ``MetadataPlugin`` objects: ``METADATA_PLUGINS`` itself refuses loopback addresses
(``config._check_url``), and that check is tested elsewhere.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import socket
import ssl
import subprocess
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from app.services import webhooks
from app.services.metadata_plugins import client as pc
from app.services.metadata_plugins.client import PaperFacts, build_query, call_plugin, default_client_factory
from app.services.metadata_plugins.config import MetadataPlugin

TITLE = "Scalable Routing in Example Datacenter Fabrics"
DOI = "10.1145/3651890"
PAPER = PaperFacts(title=TITLE, doi=DOI, year=2024)
FOUND = {"results": [{"title": TITLE, "doi": DOI, "venue": "Example Conference", "publisher": "Example Publisher"}]}

# What actually goes over the wire (httpx adds host / accept-encoding / connection / content-length).
WIRE_HEADERS = {
    "host",
    "accept",
    "accept-encoding",
    "connection",
    "user-agent",
    "content-type",
    "content-length",
    "x-biblioflow-request-id",
}


# ------------------------------------------------------------------ throwaway CA and server certificates


@dataclass(frozen=True)
class Pki:
    ca_cert: Path
    ip_cert: Path  # subjectAltName IP:127.0.0.1, DNS:localhost
    ip_cert_key: Path
    name_cert: Path  # subjectAltName DNS:plugin.test only (wrong name for 127.0.0.1)
    name_cert_key: Path
    self_signed: Path  # its own issuer, IP:127.0.0.1 (no CA anyone trusts)
    self_signed_key: Path


def _openssl(*args: str, cwd: Path) -> None:
    subprocess.run(["openssl", *args], cwd=cwd, check=True, capture_output=True, timeout=60)


def _leaf(d: Path, name: str, san: str) -> tuple[Path, Path]:
    ext = d / f"{name}.ext"
    ext.write_text(
        "basicConstraints=critical,CA:FALSE\n"
        "keyUsage=critical,digitalSignature,keyEncipherment\n"
        "extendedKeyUsage=serverAuth\n"
        f"subjectAltName={san}\n"
        "subjectKeyIdentifier=hash\n"
        "authorityKeyIdentifier=keyid\n"
    )
    _openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{name}.pem.k", "-out", f"{name}.csr",
             "-subj", f"/CN={name}", cwd=d)  # fmt: skip
    _openssl("x509", "-req", "-in", f"{name}.csr", "-CA", "ca.pem", "-CAkey", "ca.pem.k", "-CAcreateserial",
             "-days", "2", "-sha256", "-extfile", ext.name, "-out", f"{name}.pem", cwd=d)  # fmt: skip
    return d / f"{name}.pem", d / f"{name}.pem.k"


@pytest.fixture(scope="module")
def pki(tmp_path_factory) -> Pki:
    assert shutil.which("openssl"), "the openssl command is needed to make the test certificates"
    d = tmp_path_factory.mktemp("plugin-tls")
    (d / "ca.ext").write_text(
        "basicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\nsubjectKeyIdentifier=hash\n"
    )
    _openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.pem.k", "-out", "ca.csr",
             "-subj", "/CN=BiblioFlow test CA", cwd=d)  # fmt: skip
    _openssl("x509", "-req", "-in", "ca.csr", "-signkey", "ca.pem.k", "-days", "2", "-sha256",
             "-extfile", "ca.ext", "-out", "ca.pem", cwd=d)  # fmt: skip
    ip_cert, ip_k = _leaf(d, "ip", "IP:127.0.0.1,DNS:localhost")
    name_cert, name_k = _leaf(d, "name", "DNS:plugin.test")
    (d / "self.ext").write_text(
        "basicConstraints=critical,CA:FALSE\nextendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1\n"
    )
    _openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", "self.pem.k", "-out", "self.csr",
             "-subj", "/CN=self", cwd=d)  # fmt: skip
    _openssl("x509", "-req", "-in", "self.csr", "-signkey", "self.pem.k", "-days", "2", "-sha256",
             "-extfile", "self.ext", "-out", "self.pem", cwd=d)  # fmt: skip
    return Pki(d / "ca.pem", ip_cert, ip_k, name_cert, name_k, d / "self.pem", d / "self.pem.k")


# ------------------------------------------------------------------ a local HTTPS plugin


@dataclass
class Seen:
    path: str
    headers: dict[str, str]
    body: bytes
    tls_version: str | None


Respond = Callable[[BaseHTTPRequestHandler, "Seen"], None]


@dataclass
class Plugin:
    base_url: str
    requests: list[Seen] = field(default_factory=list)
    handshake_failures: list[str] = field(default_factory=list)
    respond: Respond | None = None


def _json(h: BaseHTTPRequestHandler, status: int, payload: object, **headers: str) -> None:
    data = json.dumps(payload).encode()
    h.send_response(status)
    h.send_header("Content-Type", "application/json")
    h.send_header("Content-Length", str(len(data)))
    for k, v in headers.items():
        h.send_header(k, v)
    h.end_headers()
    h.wfile.write(data)


def _found(h: BaseHTTPRequestHandler, seen: Seen) -> None:
    _json(h, 200, FOUND)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: _TlsServer

    def log_message(self, *args) -> None:  # keep pytest output clean
        pass

    def _record(self) -> Seen:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        version = self.connection.version() if isinstance(self.connection, ssl.SSLSocket) else None
        seen = Seen(self.path, {k.lower(): v for k, v in self.headers.items()}, body, version)
        self.server.plugin.requests.append(seen)
        return seen

    def do_POST(self) -> None:  # noqa: N802 - http.server naming
        seen = self._record()
        (self.server.plugin.respond or _found)(self, seen)

    do_GET = do_POST  # noqa: N815


class _TlsServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, ctx: ssl.SSLContext | None, plugin: Plugin):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.ctx = ctx
        self.plugin = plugin

    def finish_request(self, request, client_address) -> None:
        # Handshake in the request thread so a stalled or failing client never blocks the accept loop.
        if self.ctx is not None:
            request.settimeout(10)
            try:
                request = self.ctx.wrap_socket(request, server_side=True)
            except (ssl.SSLError, OSError) as exc:
                self.plugin.handshake_failures.append(type(exc).__name__)
                return
        super().finish_request(request, client_address)


def _server_context(cert: Path, key: Path) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    return ctx


@pytest.fixture
def serve(pki) -> Iterator[Callable[..., Plugin]]:
    servers: list[_TlsServer] = []

    def start(cert: str = "ip", *, tls: bool = True, host: str = "127.0.0.1", path: str = "/lab") -> Plugin:
        ctx = None
        if tls:
            pair = {
                "ip": (pki.ip_cert, pki.ip_cert_key),
                "name": (pki.name_cert, pki.name_cert_key),
                "self": (pki.self_signed, pki.self_signed_key),
            }[cert]
            ctx = _server_context(*pair)
        plugin = Plugin(base_url="")
        server = _TlsServer(ctx, plugin)
        port = server.server_address[1]
        plugin.base_url = f"{'https' if tls else 'http'}://{host}:{port}{path}"
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        servers.append(server)
        return plugin

    yield start
    for s in servers:
        s.shutdown()
        s.server_close()


def trusting(pki: Pki) -> Callable[[], httpx.AsyncClient]:
    """The production client (same timeouts, no env, no redirects) but trusting the test CA."""

    def make() -> httpx.AsyncClient:
        base = default_client_factory()
        ctx = ssl.create_default_context(cafile=str(pki.ca_cert))
        return httpx.AsyncClient(
            timeout=base.timeout, trust_env=base.trust_env, follow_redirects=base.follow_redirects, verify=ctx
        )

    return make


async def call(plugin: Plugin, factory=default_client_factory, paper: PaperFacts = PAPER):
    target = MetadataPlugin(name="labdb", base_url=plugin.base_url)
    return await call_plugin(target, build_query(paper), paper, client_factory=factory)


# ------------------------------------------------------------------ TLS: success and what is sent


async def test_found_over_tls_with_a_trusted_certificate(serve, pki):
    plugin = serve()
    result = await call(plugin, trusting(pki))
    assert result.outcome == "found" and result.status_code == 200
    assert result.result is not None and result.result.venue == "Example Conference"
    (seen,) = plugin.requests
    assert seen.tls_version in ("TLSv1.2", "TLSv1.3")
    assert seen.path == "/lab/resolve"
    assert json.loads(seen.body) == {"version": "1", "query": DOI, "kind": "doi", "limit": 1}


async def test_request_headers_over_tls_are_fixed_and_carry_no_credentials_or_signature(serve, pki):
    plugin = serve()
    result = await call(plugin, trusting(pki))
    assert result.outcome == "found"
    (seen,) = plugin.requests
    assert set(seen.headers) == WIRE_HEADERS
    assert seen.headers["content-type"] == "application/json"
    assert seen.headers["accept"] == "application/json"
    assert seen.headers["user-agent"].startswith("BiblioFlow-Plugin/")
    # The webhook signature headers (stage 1) are not reused for plugins (3 章, P3), nor any credentials.
    for absent in (
        webhooks.SIGNATURE_HEADER,
        webhooks.TIMESTAMP_HEADER,
        webhooks.EVENT_ID_HEADER,
        webhooks.EVENT_TYPE_HEADER,
        "authorization",
        "cookie",
        "proxy-authorization",
        "cf-access-client-id",
    ):
        assert absent.lower() not in seen.headers


async def test_each_call_opens_its_own_tls_connection(serve, pki):
    plugin = serve()
    for _ in range(2):
        assert (await call(plugin, trusting(pki))).outcome == "found"
    ids = {s.headers["x-biblioflow-request-id"] for s in plugin.requests}
    assert len(plugin.requests) == 2 and len(ids) == 2


# ------------------------------------------------------------------ TLS: certificate checks


async def test_production_client_refuses_a_certificate_from_an_unknown_ca(serve):
    """``default_client_factory`` trusts the certifi bundle only; a lab CA it does not know fails the handshake."""
    plugin = serve()
    result = await call(plugin)
    assert result.outcome == "transient" and result.status_code is None and result.result is None
    assert plugin.requests == []  # nothing (query included) was sent before the certificate was checked


async def test_self_signed_certificate_is_refused(serve):
    plugin = serve("self")
    result = await call(plugin)
    assert result.outcome == "transient" and plugin.requests == []


async def test_ssl_cert_file_is_not_read_by_the_production_client(serve, pki, monkeypatch):
    # trust_env=False (5.2) also turns off SSL_CERT_FILE / SSL_CERT_DIR: an administrator cannot add a CA that way.
    monkeypatch.setenv("SSL_CERT_FILE", str(pki.ca_cert))
    monkeypatch.setenv("SSL_CERT_DIR", str(pki.ca_cert.parent))
    plugin = serve()
    result = await call(plugin)
    assert result.outcome == "transient" and plugin.requests == []


async def test_host_name_must_match_the_certificate(serve, pki):
    plugin = serve("name")  # valid chain, but issued for plugin.test, not 127.0.0.1
    result = await call(plugin, trusting(pki))
    assert result.outcome == "transient" and plugin.requests == []


CERT_HINT = "the TLS certificate was not trusted"


@pytest.mark.parametrize(("cert", "trusted"), [("ip", False), ("self", False), ("name", True)])
async def test_untrusted_certificate_is_logged_as_such_without_the_url(serve, pki, caplog, cert, trusted):
    # A lab server with a private CA fails every try the same way; the log says it is the certificate (12 章).
    plugin = serve(cert, path="/plain-sentinel-value")
    caplog.set_level("INFO", logger="biblioflow.metadata_plugins")
    result = await call(plugin, trusting(pki) if trusted else default_client_factory)
    assert result.outcome == "transient" and plugin.requests == []
    hints = [r for r in caplog.records if CERT_HINT in r.getMessage()]
    assert len(hints) == 1 and hints[0].levelname == "WARNING"
    for record in caplog.records:
        message = record.getMessage()
        assert "plain-sentinel-value" not in message and "127.0.0.1" not in message and DOI not in message


async def test_other_connection_failures_do_not_blame_the_certificate(serve, pki, caplog):
    caplog.set_level("INFO", logger="biblioflow.metadata_plugins")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]  # nothing listens here once the socket is closed
    refused = await call(Plugin(base_url=f"https://127.0.0.1:{port}/lab"))
    plain = serve(tls=False)
    downgraded = await call(Plugin(base_url=plain.base_url.replace("http://", "https://", 1)), trusting(pki))
    assert refused.outcome == "transient" and downgraded.outcome == "transient"
    assert not [r for r in caplog.records if CERT_HINT in r.getMessage()]


async def test_https_url_to_a_plain_http_server_is_not_downgraded(serve, pki):
    plain = serve(tls=False)
    plugin = Plugin(base_url=plain.base_url.replace("http://", "https://", 1))
    result = await call(plugin, trusting(pki))
    assert result.outcome == "transient" and result.status_code is None
    assert plain.requests == []


# ------------------------------------------------------------------ redirects over TLS (5.2)


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
async def test_redirect_to_the_same_https_server_is_not_followed(serve, pki, status):
    plugin = serve()

    def respond(h, seen):
        if seen.path.endswith("/resolve"):
            _json(h, status, {}, Location=plugin.base_url + "/elsewhere")
        else:
            _found(h, seen)

    plugin.respond = respond
    result = await call(plugin, trusting(pki))
    assert result.outcome == "http_error" and result.status_code == status
    assert [s.path for s in plugin.requests] == ["/lab/resolve"]


async def test_redirect_from_https_to_plain_http_is_not_followed(serve, pki):
    plugin = serve()
    plain = serve(tls=False)
    plugin.respond = lambda h, seen: _json(h, 307, {}, Location=plain.base_url + "/resolve")
    result = await call(plugin, trusting(pki))
    assert result.outcome == "http_error" and result.status_code == 307
    assert plain.requests == []


# ------------------------------------------------------------------ statuses and bodies over TLS (2.3)


@pytest.mark.parametrize(("status", "outcome"), [(503, "transient"), (429, "transient"), (404, "http_error")])
async def test_statuses_over_tls(serve, pki, status, outcome):
    plugin = serve()
    plugin.respond = lambda h, seen: _json(h, status, {"results": []})
    result = await call(plugin, trusting(pki))
    assert result.outcome == outcome and result.status_code == status


async def test_oversized_chunked_response_over_tls_is_invalid(serve, pki):
    plugin = serve()

    def respond(h, seen):
        h.send_response(200)
        h.send_header("Content-Type", "application/json")
        h.send_header("Transfer-Encoding", "chunked")  # no Content-Length: the cap must hold while streaming
        h.end_headers()
        chunk = b" " * 32768
        head = b'{"results": ['
        try:
            h.wfile.write(b"%x\r\n%s\r\n" % (len(head), head))
            for _ in range(pc.MAX_RESPONSE_BYTES // len(chunk) + 4):
                h.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
            h.wfile.write(b"0\r\n\r\n")
        except OSError:
            pass  # the client hung up after the cap

    plugin.respond = respond
    result = await call(plugin, trusting(pki))
    assert result.outcome == "invalid" and result.status_code == 200


async def test_mismatching_result_over_tls_is_discarded(serve, pki):
    plugin = serve()
    plugin.respond = lambda h, seen: _json(h, 200, {"results": [{"title": TITLE, "doi": "10.1000/other"}]})
    result = await call(plugin, trusting(pki))
    assert result.outcome == "mismatch" and result.result is None


# ------------------------------------------------------------------ timeouts over TLS (4 章)


async def test_trickling_tls_response_is_cut_at_the_deadline(serve, pki, monkeypatch):
    monkeypatch.setattr(pc, "CALL_DEADLINE", 0.5)
    plugin = serve()
    stop = threading.Event()

    def respond(h, seen):
        h.send_response(200)
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", "100000")
        h.end_headers()
        try:
            h.wfile.write(b'{"results": [')
            while not stop.wait(0.05):
                h.wfile.write(b" ")
                h.wfile.flush()
        except OSError:
            pass

    plugin.respond = respond
    loop = asyncio.get_running_loop()
    started = loop.time()
    try:
        result = await call(plugin, trusting(pki))
    finally:
        stop.set()
    assert result.outcome == "transient" and result.status_code is None
    assert loop.time() - started < 3


async def test_tls_handshake_that_never_completes_is_transient():
    """A server that accepts the TCP connection but never answers the ClientHello: the connect timeout (2 s) applies."""
    listener = socket.create_server(("127.0.0.1", 0))
    held: list[socket.socket] = []
    done = threading.Event()

    def accept() -> None:
        listener.settimeout(0.1)
        while not done.is_set():
            try:
                conn, _ = listener.accept()
                held.append(conn)  # keep it open, say nothing
            except TimeoutError:
                continue
            except OSError:
                return

    t = threading.Thread(target=accept, daemon=True)
    t.start()
    port = listener.getsockname()[1]
    loop = asyncio.get_running_loop()
    started = loop.time()
    try:
        result = await call(Plugin(base_url=f"https://127.0.0.1:{port}/lab"))
    finally:
        done.set()
        t.join(timeout=2)
        for c in held:
            c.close()
        listener.close()
    elapsed = loop.time() - started
    assert result.outcome == "transient" and result.status_code is None
    assert elapsed < pc.CALL_DEADLINE  # cut by httpx's connect timeout, well before the 8 s deadline
    assert len(held) >= 1


async def test_tls_server_that_stalls_after_the_request_is_cut_at_the_deadline(serve, pki, monkeypatch):
    monkeypatch.setattr(pc, "CALL_DEADLINE", 0.5)
    plugin = serve()
    release = threading.Event()
    plugin.respond = lambda h, seen: release.wait(5)  # read the request, never answer
    loop = asyncio.get_running_loop()
    started = loop.time()
    try:
        result = await call(plugin, trusting(pki))
    finally:
        release.set()
    assert result.outcome == "transient" and result.status_code is None
    assert loop.time() - started < 3
    assert len(plugin.requests) == 1
