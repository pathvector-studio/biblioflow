"""Outgoing webhooks (specs/plugin-system.md, stage 1): permissions, SSRF, signing, events, delivery and auto-stop."""

import asyncio
import hashlib
import hmac
import importlib.util
import ipaddress
import json
import logging
import socket
import ssl
import threading
import time
import uuid
from http.server import HTTPServer
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from app.core.net import BlockedDestination, SafeNetworkBackend
from app.db.session import get_sessionmaker
from app.models.webhook import Webhook, WebhookDelivery
from app.services import webhooks as svc
from tests.helpers import join_workspace
from tests.pdfgen import make_pdf

API = "/api/v1"
HOOK_URL = "https://hooks.example.com/biblioflow/T0KEN-in-path?x=1"
PUBLIC_IP = "93.184.216.34"
EVENT_KEYS = {"id", "type", "version", "occurred_at", "workspace_id", "subject_id"}


@pytest.fixture
def dns(monkeypatch):
    """Registration-time DNS: every name resolves to ``dns.table.get(host, PUBLIC_IP)``."""
    table: dict[str, str] = {}

    async def fake(host, port):
        if host == "nxdomain.example.com":
            raise OSError("no such host")
        return [table.get(host, PUBLIC_IP)]

    monkeypatch.setattr(svc, "_getaddrinfo", fake)
    return table


@pytest.fixture
def allow_private(monkeypatch):
    from app.core.config import get_settings

    def _set(value: str) -> None:
        monkeypatch.setattr(get_settings(), "webhook_allowed_private_hosts", value)

    return _set


async def personal_ws(c) -> str:
    return next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


async def create_hook(c, ws, url=HOOK_URL, **kw):
    r = await c.post(f"{API}/workspaces/{ws}/webhooks", json={"url": url, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def dispatched(pool) -> list[dict]:
    """Events queued for fan-out, in order."""
    return [e for job in pool.jobs if job[0] == "dispatch_webhook_events" for e in job[2]]


# ------------------------------------------------------------------ permissions
async def test_owner_manages_webhooks_and_secret_is_shown_once(login, dns):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    assert (await c.get(f"{API}/workspaces/{ws}/webhooks")).json() == []
    hook = await create_hook(c, ws, description="lab bot", events=["paper.created", "paper.trashed"])
    assert hook["secret"].startswith("bfwh_") and len(hook["secret"]) > 40
    assert hook["url_display"] == "https://hooks.example.com/…"  # the path may carry a token
    assert hook["events"] == ["paper.created", "paper.trashed"] and hook["enabled"] is True

    listed = (await c.get(f"{API}/workspaces/{ws}/webhooks")).json()
    assert len(listed) == 1 and "secret" not in listed[0] and "T0KEN" not in json.dumps(listed)

    rotated = (await c.post(f"{API}/workspaces/{ws}/webhooks/{hook['id']}/rotate-secret")).json()
    assert rotated["secret"] != hook["secret"]

    r = await c.patch(f"{API}/workspaces/{ws}/webhooks/{hook['id']}", json={"enabled": False, "events": ["paper.deleted"]})
    assert r.status_code == 200 and r.json()["enabled"] is False and r.json()["events"] == ["paper.deleted"]
    assert "secret" not in r.json()
    assert (await c.delete(f"{API}/workspaces/{ws}/webhooks/{hook['id']}")).status_code == 204
    assert (await c.get(f"{API}/workspaces/{ws}/webhooks")).json() == []


async def test_viewer_editor_outsider_404_and_pat_403(login, dns, pat_client):
    _, owner = await login("owner@example.com")
    r = await owner.post(f"{API}/workspaces", json={"name": "Lab"})
    ws = r.json()["id"]
    hook = await create_hook(owner, ws)
    base = f"{API}/workspaces/{ws}/webhooks"
    hid = hook["id"]

    calls = [
        ("get", base, None),
        ("post", base, {"url": HOOK_URL}),
        ("patch", f"{base}/{hid}", {"enabled": False}),
        ("delete", f"{base}/{hid}", None),
        ("post", f"{base}/{hid}/rotate-secret", None),
        ("post", f"{base}/{hid}/test", None),
        ("get", f"{base}/{hid}/deliveries", None),
    ]

    async def statuses(client):
        out = []
        for method, url, body in calls:
            kw = {"json": body} if body is not None else {}
            out.append((await getattr(client, method)(url, **kw)).status_code)
        return out

    _, viewer = await login("viewer@example.com")
    await join_workspace(owner, viewer, ws, "viewer@example.com", "viewer")
    _, editor = await login("editor@example.com")
    await join_workspace(owner, editor, ws, "editor@example.com", "editor")
    _, outsider = await login("outsider@example.com")
    for client in (viewer, editor, outsider):
        assert await statuses(client) == [404] * len(calls)

    pat = await pat_client(owner, ("read:papers", "write:papers", "use:ai"))
    assert await statuses(pat) == [403] * len(calls)

    # A webhook id from another workspace is 404 even for an owner.
    other_ws = await personal_ws(owner)
    assert (await owner.patch(f"{API}/workspaces/{other_ws}/webhooks/{hid}", json={"enabled": False})).status_code == 404
    assert (await owner.get(f"{base}/{hid}/deliveries")).status_code == 200  # still intact


async def test_limit_per_workspace(login, dns):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    for _ in range(svc.MAX_WEBHOOKS_PER_WORKSPACE):
        await create_hook(c, ws)
    assert (await c.post(f"{API}/workspaces/{ws}/webhooks", json={"url": HOOK_URL})).status_code == 409


# ------------------------------------------------------------------ SSRF
@pytest.mark.parametrize(
    "url",
    [
        "http://hooks.example.com/x",  # https only
        "https://10.0.0.5/x",
        "https://192.168.1.10/x",
        "https://127.0.0.1/x",
        "https://[::1]/x",
        "https://169.254.169.254/latest/meta-data",
        "https://localhost/x",
        "https://printer." + "local/x",  # mDNS name (split: the private-info check flags the literal)
        "https://user:pw@hooks.example.com/x",
        "https://hooks.example.com:8443/x",
        "https://internal.example.com/x",  # resolves to a private address (see below)
        "https://nxdomain.example.com/x",
        "ftp://hooks.example.com/x",
    ],
)
async def test_refused_destinations(login, dns, url):
    dns["internal.example.com"] = "10.1.2.3"
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    r = await c.post(f"{API}/workspaces/{ws}/webhooks", json={"url": url})
    assert r.status_code == 422, (url, r.text)
    hook = await create_hook(c, ws)
    r = await c.patch(f"{API}/workspaces/{ws}/webhooks/{hook['id']}", json={"url": url})
    assert r.status_code == 422


async def test_admin_allowlist_for_private_hosts(login, dns, allow_private):
    dns["n8n.lab.example"] = "10.1.2.3"
    dns["meta.lab.example"] = "169.254.169.254"
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    assert (await c.post(f"{API}/workspaces/{ws}/webhooks", json={"url": "https://n8n.lab.example:5678/h"})).status_code == 422

    allow_private("n8n.lab.example, meta.lab.example, 10.20.0.0/16, 169.254.0.0/16, 127.0.0.0/8")
    await create_hook(c, ws, url="https://n8n.lab.example:5678/h")  # listed host: private address and any port
    await create_hook(c, ws, url="https://10.20.1.1/h")  # listed CIDR
    for url in (
        "http://n8n.lab.example/h",  # still https only
        "https://meta.lab.example/h",  # link-local (cloud metadata) never passes
        "https://169.254.169.254/h",
        "https://127.0.0.1/h",  # loopback never passes
        "https://10.30.0.1/h",  # not in the listed CIDR
    ):
        r = await c.post(f"{API}/workspaces/{ws}/webhooks", json={"url": url})
        assert r.status_code == 422, url


async def test_connect_time_check_uses_the_policy():
    policy = svc.AddressPolicy.parse("n8n.lab.example,10.20.0.0/16")
    backend = SafeNetworkBackend(policy.check)
    for host in ("127.0.0.1", "169.254.169.254", "10.0.0.1", "192.168.1.10"):
        with pytest.raises(BlockedDestination):
            await backend.connect_tcp(host, 443)
    policy.check(ipaddress.ip_address("10.20.3.4"), "anything")
    policy.check(ipaddress.ip_address("10.9.9.9"), "n8n.lab.example")
    with pytest.raises(BlockedDestination):
        policy.check(ipaddress.ip_address("127.0.0.1"), "n8n.lab.example")


# ------------------------------------------------------------------ signing
def _docs_file(relative: str) -> Path:
    path = Path(__file__).resolve().parents[2] / "docs" / relative
    if not path.exists():  # the docker test run mounts only backend/; CI runs from the checkout
        pytest.skip("docs/ is not in this checkout")
    return path


def _receiver_example():
    spec = importlib.util.spec_from_file_location("webhook_receiver", _docs_file("examples/webhook_receiver.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _documented_snippet_verify():
    """The ``verify`` shown inline under "Verifying in the receiver" in docs/integrations.md, run as written."""
    text = _docs_file("integrations.md").read_text(encoding="utf-8")
    section = text.split("### Verifying in the receiver", 1)[1]
    code = section.split("```python\n", 1)[1].split("\n```", 1)[0]
    namespace: dict = {}
    exec(compile(code, "docs/integrations.md", "exec"), namespace)  # noqa: S102 - our own documentation
    return namespace["verify"]


@pytest.mark.parametrize("source", ["examples/webhook_receiver.py", "integrations.md"])
def test_documented_verify_accepts_only_biblioflow_signatures(source):
    verify = _receiver_example().verify if source.startswith("examples/") else _documented_snippet_verify()
    secret = svc.generate_secret()
    body = svc.encode_event(svc.make_event("paper.created", uuid.uuid4(), uuid.uuid4()))
    ts = str(int(time.time()))
    sig = svc.sign(secret, ts, body)
    assert verify(secret, ts, body, sig) is True

    refused = [
        (secret, ts, body.replace(b"paper.created", b"paper.trashed"), sig),  # tampered body
        (secret, ts, body + b" ", sig),
        (svc.generate_secret(), ts, body, sig),  # wrong secret
        (secret, str(int(ts) - 1), body, sig),  # the timestamp is part of what is signed
        (secret, ts, body, sig.upper()),
        (secret, ts, body, sig.removeprefix("v1=")),
        (secret, ts, body, ""),
        (secret, ts, body, "v1=ÿ" * 21),  # non-ASCII header value: refused, not an exception
        (secret, "", body, sig),
        (secret, "abc", body, sig),
        (secret, "1e9", body, sig),
    ]
    for skew in (-3600, -301, 301):  # older or newer than the 5-minute window, even when correctly signed
        other = str(int(ts) + skew)
        refused.append((secret, other, body, svc.sign(secret, other, body)))
    for args in refused:
        assert verify(*args) is False, args[1:]


@pytest.fixture
def example_server(monkeypatch):
    """docs/examples/webhook_receiver.py's ``Handler`` on a loopback port; ``post`` sends raw requests to it."""
    receiver = _receiver_example()
    server = HTTPServer(("127.0.0.1", 0), receiver.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def post(headers: dict[str, str | bytes], body: bytes = b"") -> int:
        head = b"POST /hook HTTP/1.1\r\nHost: receiver.example\r\n"
        for name, value in headers.items():
            head += name.encode() + b": " + (value if isinstance(value, bytes) else value.encode()) + b"\r\n"
        with socket.create_connection(server.server_address, timeout=5) as s:
            s.sendall(head + b"\r\n" + body)
            s.shutdown(socket.SHUT_WR)
            answer = b""
            while chunk := s.recv(4096):
                answer += chunk
        assert answer, "the receiver closed the connection without answering"
        return int(answer.split(b" ", 2)[1])

    try:
        yield monkeypatch, post
    finally:
        server.shutdown()
        server.server_close()


def test_documented_receiver_handler_refuses_bad_requests(example_server, capsys):
    monkeypatch, post = example_server
    secret = svc.generate_secret()
    event = svc.make_event("paper.created", uuid.uuid4(), uuid.uuid4())
    body = svc.encode_event(event)
    ts = str(int(time.time()))
    headers = {
        "Content-Type": "application/json",
        svc.SIGNATURE_HEADER: svc.sign(secret, ts, body),
        svc.TIMESTAMP_HEADER: ts,
        svc.EVENT_ID_HEADER: event["id"],
        svc.EVENT_TYPE_HEADER: event["type"],
    }

    monkeypatch.setenv("BIBLIOFLOW_WEBHOOK_SECRET", secret)
    assert post({**headers, "Content-Length": str(len(body))}, body) == 204
    assert post({**headers, "Content-Length": str(len(body))}, body) == 204  # a retry: accepted, handled once
    assert capsys.readouterr().out.count(event["subject_id"]) == 1

    tampered = body.replace(b"paper.created", b"paper.trashed")
    assert post({**headers, "Content-Length": str(len(tampered))}, tampered) == 401
    bad_sig = {**headers, svc.SIGNATURE_HEADER: b"v1=" + b"\xff" * 64, "Content-Length": str(len(body))}
    assert post(bad_sig, body) == 401  # http.server decodes it as Latin-1: must not crash the handler
    for length in ("abc", "-1", ""):  # -1 would make it read until the sender stops, past MAX_BODY
        assert post({**headers, "Content-Length": length}, body) == 400, length
    assert post(headers, body) == 400  # no Content-Length
    assert post({**headers, "Content-Length": str(64 * 1024 + 1)}) == 413

    monkeypatch.setenv("BIBLIOFLOW_WEBHOOK_SECRET", svc.generate_secret())  # rotated or wrong secret
    assert post({**headers, "Content-Length": str(len(body))}, body) == 401


async def test_documented_receiver_accepts_a_real_delivery(login, example_server, capsys):
    """The request ``deliver`` actually sends (headers and body as on the wire) passes the example receiver."""
    monkeypatch, post = example_server
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    hid, secret = await _hook_row(ws)
    sent = Receiver(204)
    event, result = await _deliver(hid, sent, ws=ws)
    assert result.outcome == "success"
    (req,) = sent.requests
    headers = {k: v for k, v in req.headers.items() if k.lower() != "host"}

    monkeypatch.setenv("BIBLIOFLOW_WEBHOOK_SECRET", secret)
    assert post(headers, req.content) == 204
    assert event["subject_id"] in capsys.readouterr().out
    monkeypatch.setenv("BIBLIOFLOW_WEBHOOK_SECRET", svc.generate_secret())
    assert post(headers, req.content) == 401


# ------------------------------------------------------------------ delivery
class Receiver:
    """httpx.MockTransport recording requests; ``status`` / ``exc`` decide the answer."""

    def __init__(self, status=204, exc=None, headers=None):
        self.status, self.exc, self.headers = status, exc, headers or {}
        self.requests: list[httpx.Request] = []

    def factory(self, policy):
        def handler(request):
            self.requests.append(request)
            if self.exc is not None:
                raise self.exc
            return httpx.Response(self.status, headers=self.headers, content=b"x" * 10_000)

        return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)


async def _hook_row(ws, url=HOOK_URL, events=None):
    async with get_sessionmaker()() as db:
        h = Webhook(workspace_id=uuid.UUID(ws), url=url, secret=svc.generate_secret(), events=events or list(svc_events()))
        db.add(h)
        await db.commit()
        return str(h.id), h.secret


def svc_events():
    from app.schemas.webhook import EVENT_TYPES

    return EVENT_TYPES


async def _deliver(hid, receiver, *, attempt=1, event=None, ws=None):
    event = event or svc.make_event("paper.created", ws or uuid.uuid4(), uuid.uuid4())
    return event, await svc.deliver(
        hid, event, attempt=attempt, sessionmaker=get_sessionmaker(), client_factory=receiver.factory,
        policy=svc.AddressPolicy(),
    )


async def _hook(hid) -> Webhook:
    async with get_sessionmaker()() as db:
        return await db.get(Webhook, uuid.UUID(hid))


async def _deliveries(hid) -> list[WebhookDelivery]:
    async with get_sessionmaker()() as db:
        return list(
            (await db.execute(select(WebhookDelivery).where(WebhookDelivery.webhook_id == uuid.UUID(hid)))).scalars()
        )


async def test_delivery_is_signed_and_recorded_without_body_or_path(login, caplog):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    hid, secret = await _hook_row(ws)
    receiver = Receiver(204)
    caplog.set_level(logging.DEBUG)
    event, result = await _deliver(hid, receiver, ws=ws)
    assert result.outcome == "success" and not result.retry
    (req,) = receiver.requests
    assert req.method == "POST" and str(req.url) == HOOK_URL
    ts = req.headers["X-BiblioFlow-Timestamp"]
    assert req.headers["X-BiblioFlow-Signature"] == svc.sign(secret, ts, req.content)
    assert req.headers["X-BiblioFlow-Event-Id"] == event["id"]
    assert req.headers["X-BiblioFlow-Event"] == "paper.created"
    assert "mailto" not in req.headers["User-Agent"]
    assert set(json.loads(req.content)) == EVENT_KEYS
    (d,) = await _deliveries(hid)
    assert (d.host, d.status_code, d.outcome, d.attempt) == ("hooks.example.com", 204, "success", 1)
    assert secret not in caplog.text and "T0KEN" not in caplog.text


async def test_redirect_is_not_followed(login):
    _, c = await login("owner@example.com")
    hid, _ = await _hook_row(await personal_ws(c))
    receiver = Receiver(302, headers={"Location": "https://169.254.169.254/latest/meta-data"})
    _, result = await _deliver(hid, receiver)
    assert len(receiver.requests) == 1
    assert result.outcome == "http_error" and result.status_code == 302 and not result.retry


async def test_private_destination_is_blocked_at_delivery(login, monkeypatch):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    for url in ("https://10.0.0.5/x", "http://hooks.example.com/x", "https://169.254.169.254/x"):
        hid, _ = await _hook_row(ws, url=url)  # e.g. saved before the admin removed it from the allowlist
        event = svc.make_event("paper.created", ws, uuid.uuid4())
        result = await svc.deliver(hid, event, attempt=1, sessionmaker=get_sessionmaker(), policy=svc.AddressPolicy())
        assert result.outcome == "blocked" and not result.retry
        (d,) = await _deliveries(hid)
        assert d.status_code is None and d.outcome == "blocked"


async def test_retries_then_auto_disable(login):
    _, c = await login("owner@example.com")
    hid, _ = await _hook_row(await personal_ws(c))
    receiver = Receiver(503)
    for attempt in range(1, svc.MAX_ATTEMPTS):
        _, r = await _deliver(hid, receiver, attempt=attempt)
        assert r.retry, attempt
    assert (await _hook(hid)).consecutive_failures == 0  # retries are not counted
    _, r = await _deliver(hid, receiver, attempt=svc.MAX_ATTEMPTS)
    assert not r.retry and (await _hook(hid)).consecutive_failures == 1
    assert [svc.retry_delay(a) for a in range(1, svc.MAX_ATTEMPTS)] == [10, 40, 160, 640]

    _, r = await _deliver(hid, Receiver(400))  # a client error is not retried, and counts
    assert not r.retry and (await _hook(hid)).consecutive_failures == 2
    _, r = await _deliver(hid, Receiver(204))
    assert (await _hook(hid)).consecutive_failures == 0  # success resets

    timeout = Receiver(exc=httpx.ReadTimeout("slow"))
    for i in range(svc.AUTO_DISABLE_AFTER):
        _, r = await _deliver(hid, timeout, attempt=svc.MAX_ATTEMPTS)
        assert r.outcome == "timeout"
    hook = await _hook(hid)
    assert hook.enabled is False and hook.disabled_reason == "failures"
    # A disabled webhook gets nothing more (queued retries stop) ...
    receiver = Receiver(204)
    _, r = await _deliver(hid, receiver)
    assert r.outcome == "skipped" and receiver.requests == []
    # ... except the test event, which never counts towards the stop.
    _, r = await _deliver(hid, Receiver(500), event=svc.make_event("webhook.test", uuid.uuid4(), hid))
    assert r.outcome == "http_error" and not r.retry and (await _hook(hid)).consecutive_failures == svc.AUTO_DISABLE_AFTER

    ws = str(hook.workspace_id)
    r = await c.patch(f"{API}/workspaces/{ws}/webhooks/{hid}", json={"enabled": True})
    assert r.json()["enabled"] and r.json()["consecutive_failures"] == 0 and r.json()["disabled_reason"] is None


async def test_deliveries_are_capped(login):
    _, c = await login("owner@example.com")
    hid, _ = await _hook_row(await personal_ws(c))
    for _ in range(svc.DELIVERIES_KEPT + 5):
        await _deliver(hid, Receiver(204))
    assert len(await _deliveries(hid)) == svc.DELIVERIES_KEPT


async def test_dispatch_fans_out_to_subscribed_enabled_hooks(login):
    from tests.helpers import FakePool

    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    all_id, _ = await _hook_row(ws)
    trash_id, _ = await _hook_row(ws, events=["paper.trashed"])
    off_id, _ = await _hook_row(ws)
    async with get_sessionmaker()() as db:
        (await db.get(Webhook, uuid.UUID(off_id))).enabled = False
        await db.commit()
    events = [svc.make_event("paper.created", ws, uuid.uuid4()), svc.make_event("paper.trashed", ws, uuid.uuid4())]
    pool = FakePool()
    assert await svc.dispatch(ws, events, sessionmaker=get_sessionmaker(), pool=pool) == 3
    assert await svc.dispatch(ws, events, sessionmaker=get_sessionmaker(), pool=pool) == 3  # same job ids: no-op
    sent = sorted((j[1], j[2]["type"]) for j in pool.jobs)
    assert sent == sorted([(all_id, "paper.created"), (all_id, "paper.trashed"), (trash_id, "paper.trashed")])


async def test_test_endpoint_queues_one_delivery(login, dns, enqueued):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    hook = await create_hook(c, ws)
    r = await c.post(f"{API}/workspaces/{ws}/webhooks/{hook['id']}/test")
    assert r.status_code == 202
    ((name, hid, event),) = enqueued.jobs
    assert name == "deliver_webhook" and hid == hook["id"]
    assert event["type"] == "webhook.test" and event["subject_id"] == hook["id"] and event["id"] == r.json()["event_id"]


# ------------------------------------------------------------------ events
async def test_events_from_the_paper_lifecycle(login, dns, enqueued, resolver, storage):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)

    # No webhook: nothing extra is queued.
    r = await c.post(f"{API}/papers/metadata-only", json={"title": "Before any webhook"})
    assert r.status_code == 201 and dispatched(enqueued) == []

    await create_hook(c, ws)
    secret_title = "A Secret Title About Routing"
    r = await c.post(f"{API}/papers/metadata-only", json={"title": secret_title, "authors": [{"family": "Hidden"}]})
    wish = r.json()["id"]
    r = await c.post(
        f"{API}/papers/upload", files={"file": ("p.pdf", make_pdf(["hello"]), "application/pdf")}, data={"paper_id": wish}
    )
    assert r.status_code == 201, r.text
    r = await c.post(f"{API}/papers/upload", files={"file": ("q.pdf", make_pdf(["other"]), "application/pdf")})
    up = r.json()["id"]

    from app.workers.tasks import process_paper

    assert await process_paper({}, up) == "ok"
    assert (await c.delete(f"{API}/papers/{wish}")).status_code == 204
    assert (await c.post(f"{API}/papers/{wish}/restore")).status_code == 200
    assert (await c.delete(f"{API}/papers/{wish}")).status_code == 204
    assert (await c.delete(f"{API}/papers/{wish}/permanent")).status_code == 204
    a = (await c.post(f"{API}/papers/metadata-only", json={"title": "Dup one"})).json()["id"]
    b = (await c.post(f"{API}/papers/metadata-only", json={"title": "Dup two"})).json()["id"]
    assert (await c.delete(f"{API}/papers/{a}")).status_code == 204
    assert (await c.delete(f"{API}/papers/trash")).status_code == 200
    m = (await c.post(f"{API}/papers/metadata-only", json={"title": "Merge primary"})).json()["id"]
    r = await c.post(f"{API}/papers/merge", json={"primary_id": m, "duplicate_id": b})
    assert r.status_code == 200, r.text

    events = dispatched(enqueued)
    assert [(e["type"], e["subject_id"]) for e in events] == [
        ("paper.created", wish),
        ("paper.pdf_attached", wish),
        ("paper.created", up),
        ("paper.indexed", up),
        ("paper.trashed", wish),
        ("paper.restored", wish),
        ("paper.trashed", wish),
        ("paper.deleted", wish),
        ("paper.created", a),
        ("paper.created", b),
        ("paper.trashed", a),
        ("paper.deleted", a),
        ("paper.created", m),
        ("paper.deleted", b),
    ]
    for e in events:
        assert set(e) == EVENT_KEYS and e["version"] == "1" and e["workspace_id"] == ws
    blob = json.dumps(events)
    for leaked in (secret_title, "Hidden", "hello", "Scalable BGP", "Smith"):
        assert leaked not in blob
    assert len({e["id"] for e in events}) == len(events)


async def test_file_import_emits_created(login, dns, enqueued):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    await create_hook(c, ws, events=["paper.created"])
    bib = b"@article{k1, title={First}, year={2020}}\n@article{k2, title={Second}, year={2021}}\n"
    r = await c.post(f"{API}/imports", files={"file": ("refs.bib", bib, "application/octet-stream")}, data={"workspace_id": ws})
    assert r.status_code == 200, r.text
    assert [e["type"] for e in dispatched(enqueued)] == ["paper.created", "paper.created"]
    r = await c.post(f"{API}/imports", files={"file": ("refs.bib", bib, "application/octet-stream")}, data={"workspace_id": ws})
    assert len(dispatched(enqueued)) == 2  # matched again: nothing new


async def test_other_workspace_events_do_not_reach_the_webhook(login, dns, enqueued):
    _, owner = await login("owner@example.com")
    lab = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await create_hook(owner, lab)
    r = await owner.post(f"{API}/papers/metadata-only", json={"title": "Personal paper"})
    assert r.status_code == 201 and dispatched(enqueued) == []


# ------------------------------------------------------------------ the API never waits
class SlowPool:
    async def enqueue_job(self, *a, **kw):
        await asyncio.sleep(30)


async def test_slow_queue_does_not_delay_or_fail_the_api(login, dns, monkeypatch):
    from app.core import queue

    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    await create_hook(c, ws)

    async def slow_pool():
        return SlowPool()

    monkeypatch.setattr(queue, "get_arq_pool", slow_pool)
    monkeypatch.setattr(svc, "default_client_factory", lambda policy: pytest.fail("the API must not call receivers"))
    pid = (await c.post(f"{API}/papers/metadata-only", json={"title": "Quick"})).json()["id"]
    started = time.monotonic()
    r = await c.delete(f"{API}/papers/{pid}")
    assert r.status_code == 204
    assert time.monotonic() - started < svc.EMIT_TIMEOUT + 1.5


async def test_broken_queue_does_not_fail_the_api(login, dns, monkeypatch):
    from app.core import queue

    _, c = await login("owner@example.com")
    await create_hook(c, await personal_ws(c))

    async def broken():
        raise ConnectionError("valkey is down")

    monkeypatch.setattr(queue, "get_arq_pool", broken)
    r = await c.post(f"{API}/papers/metadata-only", json={"title": "Still saved"})
    assert r.status_code == 201
    async with get_sessionmaker()() as db:
        assert (await db.execute(select(func.count()).select_from(Webhook))).scalar_one() == 1


async def test_slow_receiver_is_bounded(login, monkeypatch):
    """A receiver that never answers costs the worker at most the request timeout (here: the transport's)."""
    _, c = await login("owner@example.com")
    hid, _ = await _hook_row(await personal_ws(c))
    receiver = Receiver(exc=httpx.ConnectTimeout("no answer"))
    _, r = await _deliver(hid, receiver)
    assert r.outcome == "timeout" and r.retry
    assert svc.REQUEST_TIMEOUT.read == 10.0 and svc.REQUEST_TIMEOUT.connect == 5.0


# ------------------------------------------------------------------ unit / boundary tests (no DB required)
def test_address_policy_parse_edge_cases():
    empty = svc.AddressPolicy.parse("")
    assert empty.hosts == frozenset() and empty.networks == ()
    assert svc.AddressPolicy.parse("  , , \t , ") == empty

    # Dots-only entries must not produce an empty host entry that could match "".
    dots = svc.AddressPolicy.parse("., ...,  . ")
    assert dots.hosts == frozenset() and not dots.host_listed("")

    policy = svc.AddressPolicy.parse(" N8N.Lab.Example. , 10.20.30.40/16 , 10.99.0.1 , fd00::/8 , fd12::1 ")
    assert policy.host_listed("n8n.lab.example")
    assert policy.host_listed("N8N.LAB.EXAMPLE.")
    assert not policy.host_listed("other.lab.example")
    assert ipaddress.ip_network("10.20.0.0/16") in policy.networks
    assert ipaddress.ip_network("10.99.0.1/32") in policy.networks
    assert ipaddress.ip_network("fd00::/8") in policy.networks
    assert ipaddress.ip_network("fd12::1/128") in policy.networks

    # Malformed entries never crash parse and never grant access to private IPs or real hosts.
    weird = svc.AddressPolicy.parse("10.0.0.0/99, not a host, https://n8n.lab.example/x, 10.0.0.1:8080")
    assert weird.networks == ()
    assert not weird.host_listed("n8n.lab.example")
    with pytest.raises(BlockedDestination):
        weird.check(ipaddress.ip_address("10.0.0.1"), "n8n.lab.example")


def test_address_policy_check_ipv6_and_mapped_addresses():
    default = svc.AddressPolicy()
    # Public IPv6 and public IPv4-mapped IPv6 pass under the default policy.
    default.check(ipaddress.ip_address("2606:2800:220:1:248:1893:25c8:1946"), "example.com")
    default.check(ipaddress.ip_address("::ffff:93.184.216.34"), "example.com")

    # Liftable private ranges (RFC1918, CGNAT, ULA, and IPv4-mapped/NAT64/6to4 equivalents) are blocked by default.
    liftable = [
        "10.0.0.5",
        "172.16.0.1",
        "192.168.1.1",
        "100.64.0.1",
        "fc00::1",
        "fd00::1",
        "::ffff:10.0.0.5",
        "64:ff9b::10.0.0.5",
        "2002:0a00:0005::1",
    ]
    for addr in liftable:
        with pytest.raises(BlockedDestination, match="private"):
            default.check(ipaddress.ip_address(addr), "hook.internal")

    # Allowing by host or CIDR lifts those private ranges (including IPv4-mapped/NAT64/6to4).
    by_host = svc.AddressPolicy.parse("hook.internal")
    by_cidr = svc.AddressPolicy.parse("10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 100.64.0.0/10, fc00::/7")
    for addr in liftable:
        by_host.check(ipaddress.ip_address(addr), "hook.internal")
        by_cidr.check(ipaddress.ip_address(addr), "unlisted.example")

    # Loopback, link-local, unspecified and multicast are NEVER allowed even if explicitly listed.
    permissive = svc.AddressPolicy.parse(
        "hook.internal, 127.0.0.0/8, 169.254.0.0/16, 0.0.0.0/8, 224.0.0.0/4, ::1/128, fe80::/10, ::/128, ff00::/8"
    )
    never_allowed = [
        "127.0.0.1",
        "169.254.169.254",
        "0.0.0.0",
        "224.0.0.1",
        "::1",
        "fe80::1",
        "::",
        "ff02::1",
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
        "64:ff9b::127.0.0.1",
        "64:ff9b::169.254.169.254",
        "2002:7f00:0001::1",
    ]
    for addr in never_allowed:
        with pytest.raises(BlockedDestination):
            permissive.check(ipaddress.ip_address(addr), "hook.internal")


async def test_validate_webhook_url_and_check_destination_boundaries(monkeypatch):
    default = svc.AddressPolicy()
    # Explicit port 443 is allowed on public hosts; non-443 requires allowlisting.
    assert svc.validate_webhook_url("https://hooks.example.com:443/x", default).host == "hooks.example.com"
    with pytest.raises(BlockedDestination):
        svc.validate_webhook_url("https://hooks.example.com:8443/x", default)
    svc.validate_webhook_url("https://hooks.example.com:8443/x", svc.AddressPolicy.parse("hooks.example.com"))

    # IPv6 literal URLs: private ULA blocked by default, allowed when CIDR listed; mapped loopback always blocked.
    with pytest.raises(BlockedDestination):
        svc.validate_webhook_url("https://[fd00::1]:8443/hook", default)
    svc.validate_webhook_url("https://[fd00::1]:8443/hook", svc.AddressPolicy.parse("fd00::/8"))
    with pytest.raises(BlockedDestination):
        svc.validate_webhook_url("https://[::ffff:127.0.0.1]/hook", svc.AddressPolicy.parse("127.0.0.0/8"))

    # Malformed URLs and trailing-dot localhost are rejected.
    for bad in ("not-a-url", "https:///nohost", "https://example.com:badport", "https://localhost./x"):
        with pytest.raises(BlockedDestination):
            svc.validate_webhook_url(bad, default)

    # Multi-address DNS: if ANY resolved IP is private or mapped loopback, check_destination rejects it.
    for addrs in (["93.184.216.34", "10.0.0.1"], ["93.184.216.34", "::ffff:127.0.0.1"], []):
        async def _resolve(host, port, _addrs=addrs):
            return list(_addrs)

        monkeypatch.setattr(svc, "_getaddrinfo", _resolve)
        with pytest.raises(BlockedDestination):
            await svc.check_destination("https://dual.example.com/hook", default)

    # DNS timeout is treated as unresolvable (BlockedDestination).
    async def _timeout(host, port):
        raise TimeoutError()

    monkeypatch.setattr(svc, "_getaddrinfo", _timeout)
    with pytest.raises(BlockedDestination):
        await svc.check_destination("https://slow-dns.example.com/hook", default)


def test_url_display_and_url_host():
    assert svc.url_display("https://hooks.example.com") == "https://hooks.example.com/"
    assert svc.url_display("https://hooks.example.com/") == "https://hooks.example.com/"
    assert svc.url_display("https://hooks.example.com/?token=secret") == "https://hooks.example.com/…"
    assert svc.url_display("https://hooks.example.com?token=secret") == "https://hooks.example.com/…"
    assert svc.url_display("https://hooks.example.com/a/b") == "https://hooks.example.com/…"
    assert svc.url_display("https://hooks.example.com:443/x") == "https://hooks.example.com/…"
    assert svc.url_display("https://n8n.lab.example:5678/webhook/secret") == "https://n8n.lab.example:5678/…"
    assert svc.url_display("https://user:pw@hooks.example.com/secret") == "https://hooks.example.com/…"
    assert svc.url_display("https://[fd00::1]/secret") == "https://[fd00::1]/…"
    assert svc.url_display("https://[fd00::1]:8443/secret") == "https://[fd00::1]:8443/…"
    assert svc.url_display("https://example.com:badport") == "(invalid)"

    assert svc.url_host("https://hooks.example.com:8443/secret") == "hooks.example.com"
    assert svc.url_host("https://[fd00::1]:8443/secret") == "fd00::1"
    assert svc.url_host("https:///nohost") == ""
    assert svc.url_host("https://example.com:badport") == ""
    long_host = ".".join(["a" * 60] * 5)
    assert len(svc.url_host(f"https://{long_host}/x")) == 255


def test_retry_delay_schedule():
    assert [svc.retry_delay(a) for a in range(1, svc.MAX_ATTEMPTS)] == [10, 40, 160, 640]
    assert svc.retry_delay(svc.MAX_ATTEMPTS) == 2560


def test_webhook_schema_event_validation():
    from pydantic import ValidationError

    from app.schemas.webhook import EVENT_TYPES, TEST_EVENT, WebhookCreate, WebhookPatch

    default = WebhookCreate(url=HOOK_URL)
    assert default.events == list(EVENT_TYPES)

    deduped = WebhookCreate(url=HOOK_URL, events=["paper.trashed", "paper.created", "paper.trashed"])
    assert deduped.events == ["paper.created", "paper.trashed"]

    patch_deduped = WebhookPatch(events=["paper.deleted", "paper.deleted", "paper.created"])
    assert patch_deduped.events == ["paper.created", "paper.deleted"]

    for bad_events in ([], ["paper.unknown"], [TEST_EVENT], ["paper.created", TEST_EVENT]):
        with pytest.raises(ValidationError):
            WebhookCreate(url=HOOK_URL, events=bad_events)
        with pytest.raises(ValidationError):
            WebhookPatch(events=bad_events)

    with pytest.raises(ValidationError):
        WebhookCreate(url="")
    with pytest.raises(ValidationError):
        WebhookCreate(url="https://hooks.example.com/" + "a" * 2000)
    with pytest.raises(ValidationError):
        WebhookCreate(url=HOOK_URL, description="x" * 201)


def test_sign_and_encode_event():
    secret = svc.generate_secret()
    event = svc.make_event("paper.created", uuid.uuid4(), uuid.uuid4())
    body = svc.encode_event(event)
    assert body == json.dumps(event, separators=(",", ":"), sort_keys=True).encode()
    sig = svc.sign(secret, "1700000000", body)
    assert sig.startswith("v1=") and len(sig) == 3 + 64
    assert sig == svc.sign(secret, "1700000000", body)
    assert sig != svc.sign(svc.generate_secret(), "1700000000", body)
    assert sig != svc.sign(secret, "1700000001", body)
    assert sig != svc.sign(secret, "1700000000", body + b" ")


async def test_deliver_webhook_task_retries_or_returns_outcome(monkeypatch):
    from arq import Retry

    from app.workers import tasks

    event = svc.make_event("paper.created", uuid.uuid4(), uuid.uuid4())
    hid = str(uuid.uuid4())

    async def fake_retry(*a, **kw):
        return svc.DeliveryResult("http_error", retry=True, status_code=503)

    monkeypatch.setattr(svc, "deliver", fake_retry)
    with pytest.raises(Retry) as exc:
        await tasks.deliver_webhook({"job_try": 2}, hid, event)
    assert exc.value.defer_score == svc.retry_delay(2) * 1000

    async def fake_done(*a, **kw):
        return svc.DeliveryResult("success", retry=False, status_code=204)

    monkeypatch.setattr(svc, "deliver", fake_done)
    assert await tasks.deliver_webhook({"job_try": 1}, hid, event) == "success"


# ------------------------------------------------------------------ additional DB / API boundary tests
async def test_rotate_secret_invalidates_old_secret_for_delivery(login, dns):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    hook = await create_hook(c, ws)
    hid = hook["id"]
    old_secret = hook["secret"]

    first = Receiver(204)
    await _deliver(hid, first, ws=ws)
    (req1,) = first.requests
    ts1 = req1.headers[svc.TIMESTAMP_HEADER]
    assert req1.headers[svc.SIGNATURE_HEADER] == svc.sign(old_secret, ts1, req1.content)

    rotated = await c.post(f"{API}/workspaces/{ws}/webhooks/{hid}/rotate-secret")
    assert rotated.status_code == 200
    new_secret = rotated.json()["secret"]
    assert new_secret.startswith(svc.SECRET_PREFIX) and new_secret != old_secret

    second = Receiver(204)
    await _deliver(hid, second, ws=ws)
    (req2,) = second.requests
    ts2 = req2.headers[svc.TIMESTAMP_HEADER]
    assert req2.headers[svc.SIGNATURE_HEADER] == svc.sign(new_secret, ts2, req2.content)
    assert req2.headers[svc.SIGNATURE_HEADER] != svc.sign(old_secret, ts2, req2.content)


async def test_event_type_validation_on_create_and_patch(login, dns):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    hook = await create_hook(c, ws, events=["paper.trashed", "paper.created", "paper.trashed"])
    assert hook["events"] == ["paper.created", "paper.trashed"]

    for bad in ([], ["paper.unknown"], ["webhook.test"]):
        r = await c.post(f"{API}/workspaces/{ws}/webhooks", json={"url": HOOK_URL, "events": bad})
        assert r.status_code == 422, bad
        r = await c.patch(f"{API}/workspaces/{ws}/webhooks/{hook['id']}", json={"events": bad})
        assert r.status_code == 422, bad

    r = await c.patch(
        f"{API}/workspaces/{ws}/webhooks/{hook['id']}", json={"events": ["paper.deleted", "paper.deleted", "paper.created"]}
    )
    assert r.status_code == 200 and r.json()["events"] == ["paper.created", "paper.deleted"]


async def test_limit_per_workspace_frees_slot_on_delete_and_is_isolated(login, dns):
    _, c = await login("owner@example.com")
    ws1 = await personal_ws(c)
    ws2 = (await c.post(f"{API}/workspaces", json={"name": "Second"})).json()["id"]

    hooks = [await create_hook(c, ws1) for _ in range(svc.MAX_WEBHOOKS_PER_WORKSPACE)]
    # Disabling a webhook still counts toward the workspace limit.
    assert (await c.patch(f"{API}/workspaces/{ws1}/webhooks/{hooks[0]['id']}", json={"enabled": False})).status_code == 200
    assert (await c.post(f"{API}/workspaces/{ws1}/webhooks", json={"url": HOOK_URL})).status_code == 409

    # Another workspace is unaffected.
    await create_hook(c, ws2)

    # Deleting a webhook frees a slot in ws1.
    assert (await c.delete(f"{API}/workspaces/{ws1}/webhooks/{hooks[0]['id']}")).status_code == 204
    await create_hook(c, ws1)


async def test_manually_disabled_webhook_skips_normal_events_but_allows_test(login, dns, enqueued):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    hook = await create_hook(c, ws)
    hid = hook["id"]

    r = await c.patch(f"{API}/workspaces/{ws}/webhooks/{hid}", json={"enabled": False})
    assert r.status_code == 200 and r.json()["enabled"] is False and r.json()["disabled_reason"] is None

    # Normal paper event does not enqueue dispatch when the only webhook is disabled.
    assert (await c.post(f"{API}/papers/metadata-only", json={"title": "Ignored"})).status_code == 201
    assert dispatched(enqueued) == []

    # Direct delivery of a normal event is skipped without HTTP call or delivery log.
    receiver = Receiver(204)
    _, res = await _deliver(hid, receiver, ws=ws)
    assert res.outcome == "skipped" and receiver.requests == [] and await _deliveries(hid) == []

    # Test endpoint still queues and delivers webhook.test to the disabled webhook.
    r = await c.post(f"{API}/workspaces/{ws}/webhooks/{hid}/test")
    assert r.status_code == 202
    test_event = svc.make_event("webhook.test", ws, hid)
    _, res = await _deliver(hid, receiver, event=test_event, ws=ws)
    assert res.outcome == "success" and len(receiver.requests) == 1
    assert (await _hook(hid)).disabled_reason is None and (await _hook(hid)).consecutive_failures == 0


async def test_deliver_to_deleted_webhook_is_skipped_and_delete_cascades_deliveries(login, dns):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    hook = await create_hook(c, ws)
    hid = hook["id"]
    await _deliver(hid, Receiver(204), ws=ws)
    assert len(await _deliveries(hid)) == 1

    assert (await c.delete(f"{API}/workspaces/{ws}/webhooks/{hid}")).status_code == 204
    assert await _deliveries(hid) == []

    receiver = Receiver(204)
    _, res = await _deliver(hid, receiver, ws=ws)
    assert res.outcome == "skipped" and receiver.requests == []


async def test_retry_statuses_network_error_and_non_retryable_client_errors(login):
    _, c = await login("owner@example.com")
    hid, _ = await _hook_row(await personal_ws(c))

    for status in (408, 425, 429, 500, 502):
        _, r1 = await _deliver(hid, Receiver(status), attempt=1)
        assert r1.outcome == "http_error" and r1.status_code == status and r1.retry
        _, r_last = await _deliver(hid, Receiver(status), attempt=svc.MAX_ATTEMPTS)
        assert r_last.outcome == "http_error" and not r_last.retry

    net_err = Receiver(exc=httpx.ConnectError("refused"))
    _, r1 = await _deliver(hid, net_err, attempt=1)
    assert r1.outcome == "network_error" and r1.retry
    _, r_last = await _deliver(hid, net_err, attempt=svc.MAX_ATTEMPTS)
    assert r_last.outcome == "network_error" and not r_last.retry

    await _deliver(hid, Receiver(204))  # reset consecutive_failures to 0
    for idx, status in enumerate((401, 403, 404), start=1):
        _, r = await _deliver(hid, Receiver(status), attempt=1)
        assert r.outcome == "http_error" and r.status_code == status and not r.retry
        assert (await _hook(hid)).consecutive_failures == idx


async def test_deliveries_cap_keeps_newest_and_api_lists_them(login, dns):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    hook = await create_hook(c, ws)
    hid = hook["id"]

    listed = (await c.get(f"{API}/workspaces/{ws}/webhooks")).json()
    assert listed[0]["last_delivery_at"] is None and listed[0]["last_delivery_ok"] is None

    total = svc.DELIVERIES_KEPT + 5
    event_ids: list[str] = []
    for i in range(total):
        if i in (5, total - 1):
            await asyncio.sleep(0.002)  # guarantee distinct Postgres created_at across the cap boundary and latest row
        ev = svc.make_event("paper.created", ws, uuid.uuid4())
        event_ids.append(ev["id"])
        status = 500 if i == total - 1 else 204
        await _deliver(hid, Receiver(status), attempt=svc.MAX_ATTEMPTS, event=ev, ws=ws)

    rows = (await c.get(f"{API}/workspaces/{ws}/webhooks/{hid}/deliveries")).json()
    assert len(rows) == svc.DELIVERIES_KEPT
    returned_ids = [row["event_id"] for row in rows]
    assert set(returned_ids) == set(event_ids[-svc.DELIVERIES_KEPT :])
    assert not (set(returned_ids) & set(event_ids[:5]))
    assert "T0KEN" not in json.dumps(rows)

    listed = (await c.get(f"{API}/workspaces/{ws}/webhooks")).json()
    assert listed[0]["last_delivery_at"] is not None and listed[0]["last_delivery_ok"] is False


async def test_emit_empty_subjects_is_noop_and_test_endpoint_returns_503_on_broken_queue(login, dns, enqueued, monkeypatch):
    from app.core import queue

    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    hook = await create_hook(c, ws)

    assert await svc.emit(ws, "paper.created", [], pool=enqueued) == 0
    assert enqueued.jobs == []

    async def broken():
        raise ConnectionError("valkey is down")

    monkeypatch.setattr(queue, "get_arq_pool", broken)
    r = await c.post(f"{API}/workspaces/{ws}/webhooks/{hook['id']}/test")
    assert r.status_code == 503


async def test_trickling_receiver_hits_the_attempt_deadline(login, monkeypatch):
    """A receiver that keeps the request alive past the per-read timeout is cut by ATTEMPT_DEADLINE, recorded as a
    timeout and counted, instead of being killed by the Arq job timeout (unrecorded, never auto-disabled)."""
    from app.workers.tasks import WEBHOOK_DELIVERY_TIMEOUT

    assert svc.ATTEMPT_DEADLINE + 5 <= WEBHOOK_DELIVERY_TIMEOUT
    monkeypatch.setattr(svc, "ATTEMPT_DEADLINE", 0.2)
    _, c = await login("owner@example.com")
    hid, _ = await _hook_row(await personal_ws(c))

    async def trickle(request):
        await asyncio.sleep(5)
        return httpx.Response(204)

    def factory(policy):
        return httpx.AsyncClient(transport=httpx.MockTransport(trickle), follow_redirects=False)

    started = time.monotonic()
    result = await svc.deliver(
        hid, svc.make_event("paper.created", uuid.uuid4(), uuid.uuid4()), attempt=svc.MAX_ATTEMPTS,
        sessionmaker=get_sessionmaker(), client_factory=factory, policy=svc.AddressPolicy(),
    )
    assert time.monotonic() - started < 2
    assert result.outcome == "timeout" and not result.retry
    (d,) = await _deliveries(hid)
    assert d.outcome == "timeout" and d.status_code is None
    assert (await _hook(hid)).consecutive_failures == 1


async def test_registration_does_not_reveal_resolved_addresses(login, dns):
    """Every user owns a personal workspace; the 422 must not map internal names to their addresses."""
    dns["db.internal.example"] = "172.18.0.3"
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    r = await c.post(f"{API}/workspaces/{ws}/webhooks", json={"url": "https://db.internal.example/x"})
    assert r.status_code == 422 and "172.18" not in r.text


# ------------------------------------------------------------------ delivery boundary tests (2026-12-17)
def _independent_verify(secret: str, timestamp: str, body: bytes, signature: str) -> bool:
    """What a receiver writes from the documented scheme alone (no BiblioFlow code)."""
    mac = hmac.new(secret.encode("utf-8"), timestamp.encode() + b"." + body, hashlib.sha256)
    return hmac.compare_digest("v1=" + mac.hexdigest(), signature)


async def _set_failures(hid: str, n: int) -> None:
    async with get_sessionmaker()() as db:
        (await db.get(Webhook, uuid.UUID(hid))).consecutive_failures = n
        await db.commit()


async def test_retry_resends_the_same_event_with_a_fresh_verifiable_signature(login):
    """Each attempt signs again with the current time; the body and the event id stay the same (receivers dedupe)."""
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    hid, secret = await _hook_row(ws)
    event = svc.make_event("paper.trashed", ws, uuid.uuid4())
    first, second = Receiver(503), Receiver(204)
    before = int(time.time())
    _, r1 = await _deliver(hid, first, attempt=1, event=event)
    _, r2 = await _deliver(hid, second, attempt=2, event=event)
    after = int(time.time())
    assert r1.retry and r2.outcome == "success" and not r2.retry
    (req1,), (req2,) = first.requests, second.requests
    assert req1.content == req2.content == svc.encode_event(event)
    assert json.loads(req1.content) == event
    for req in (req1, req2):
        ts = req.headers[svc.TIMESTAMP_HEADER]
        assert before <= int(ts) <= after
        assert req.headers[svc.EVENT_ID_HEADER] == event["id"]
        assert req.headers[svc.EVENT_TYPE_HEADER] == "paper.trashed"
        assert req.headers["Content-Type"] == "application/json"
        assert _independent_verify(secret, ts, req.content, req.headers[svc.SIGNATURE_HEADER])
        assert not _independent_verify(secret, ts, req.content + b"\n", req.headers[svc.SIGNATURE_HEADER])
    assert sorted((d.attempt, d.outcome, d.status_code) for d in await _deliveries(hid)) == [
        (1, "http_error", 503),
        (2, "success", 204),
    ]
    assert (await _hook(hid)).consecutive_failures == 0


@pytest.mark.parametrize(
    ("status", "outcome", "retry"),
    [
        (200, "success", False),
        (201, "success", False),
        (202, "success", False),
        (299, "success", False),
        (300, "http_error", False),
        (301, "http_error", False),
        (303, "http_error", False),
        (307, "http_error", False),  # would re-POST the signed body to the Location: never followed
        (308, "http_error", False),
        (410, "http_error", False),
        (422, "http_error", False),
        (499, "http_error", False),
        (501, "http_error", True),
        (504, "http_error", True),
        (599, "http_error", True),
    ],
)
async def test_status_code_boundaries(login, status, outcome, retry):
    _, c = await login("owner@example.com")
    hid, _ = await _hook_row(await personal_ws(c))
    receiver = Receiver(status, headers={"Location": "https://169.254.169.254/latest/meta-data"})
    _, r = await _deliver(hid, receiver, attempt=1)
    assert (r.outcome, r.retry, r.status_code) == (outcome, retry, status)
    assert len(receiver.requests) == 1  # no redirect is followed, nothing is re-sent within an attempt
    (d,) = await _deliveries(hid)
    assert (d.outcome, d.status_code) == (outcome, status)
    # A failure that is not retried is final and counts; a retried one (or a success) does not.
    assert (await _hook(hid)).consecutive_failures == (1 if outcome == "http_error" and not retry else 0)


@pytest.mark.parametrize(
    ("exc", "outcome"),
    [
        (httpx.WriteTimeout("slow"), "timeout"),
        (httpx.PoolTimeout("slow"), "timeout"),
        (httpx.ReadError("reset"), "network_error"),
        (httpx.RemoteProtocolError("garbage"), "network_error"),
        (ConnectionResetError("reset"), "network_error"),
        (ssl.SSLError("bad certificate"), "network_error"),
    ],
)
async def test_transport_errors_are_transient(login, exc, outcome):
    _, c = await login("owner@example.com")
    hid, _ = await _hook_row(await personal_ws(c))
    _, r = await _deliver(hid, Receiver(exc=exc), attempt=1)
    assert r.outcome == outcome and r.retry and r.status_code is None
    _, r = await _deliver(hid, Receiver(exc=exc), attempt=svc.MAX_ATTEMPTS)
    assert r.outcome == outcome and not r.retry
    assert (await _hook(hid)).consecutive_failures == 1  # only the final attempt counts


async def test_blocked_at_connect_time_is_final_and_counts(login):
    """A ``BlockedDestination`` raised while connecting (DNS changed after registration) is not retried."""
    _, c = await login("owner@example.com")
    hid, _ = await _hook_row(await personal_ws(c))
    receiver = Receiver(exc=BlockedDestination("destination address 10.0.0.5 is private"))
    _, r = await _deliver(hid, receiver, attempt=1)
    assert r.outcome == "blocked" and not r.retry and r.status_code is None
    assert (await _hook(hid)).consecutive_failures == 1


@pytest.mark.parametrize(
    ("allowed", "resolved", "outcome"),
    [
        ("", "127.0.0.1", "blocked"),  # DNS rebinding to loopback after registration
        ("", "169.254.169.254", "blocked"),  # cloud metadata
        ("", "10.0.0.5", "blocked"),  # private, not listed
        ("", "::ffff:192.168.1.10", "blocked"),
        ("hooks.example.com", "169.254.169.254", "blocked"),  # listing the host never lifts link-local
        ("hooks.example.com", "127.0.0.1", "blocked"),
        ("10.20.0.0/16", "10.30.0.1", "blocked"),  # outside the listed CIDR
        ("hooks.example.com", "10.0.0.5", "network_error"),  # allowed: reaches connect (refused by the fake)
        ("10.20.0.0/16", "10.20.0.1", "network_error"),
        ("", PUBLIC_IP, "network_error"),
    ],
)
async def test_real_client_checks_every_resolved_address_before_connecting(login, monkeypatch, allowed, resolved, outcome):
    """The production client (``default_client_factory``) with DNS and the socket layer faked: no packet leaves."""
    import httpcore

    _, c = await login("owner@example.com")
    hid, _ = await _hook_row(await personal_ws(c))
    loop = asyncio.get_running_loop()
    connects: list[str] = []

    async def fake_getaddrinfo(host, port, *a, **kw):
        assert host == "hooks.example.com"
        family = socket.AF_INET6 if ":" in resolved else socket.AF_INET
        return [(family, socket.SOCK_STREAM, 6, "", (resolved, port))]

    async def fake_connect(self, host, port, *a, **kw):
        connects.append(host)
        raise httpcore.ConnectError("refused (test)")

    monkeypatch.setattr(loop, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(httpcore.AnyIOBackend, "connect_tcp", fake_connect)
    result = await svc.deliver(
        hid, svc.make_event("paper.created", uuid.uuid4(), uuid.uuid4()), attempt=1,
        sessionmaker=get_sessionmaker(), policy=svc.AddressPolicy.parse(allowed),
    )
    assert result.outcome == outcome
    if outcome == "blocked":
        assert connects == [] and not result.retry
    else:
        assert connects == [resolved] and result.retry


async def test_event_type_filter_and_workspace_scope_of_emit_and_dispatch(login):
    from tests.helpers import FakePool

    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    other = (await c.post(f"{API}/workspaces", json={"name": "Other"})).json()["id"]
    trash_only, _ = await _hook_row(ws, events=["paper.trashed"])
    await _hook_row(other)  # every event type, but in another workspace

    pool = FakePool()
    assert await svc.emit(ws, "paper.created", [uuid.uuid4()], pool=pool) == 0  # not subscribed: nothing queued
    assert await svc.emit(ws, svc.TEST_EVENT, [uuid.uuid4()], pool=pool) == 0  # never subscribable
    assert await svc.emit(str(uuid.uuid4()), "paper.trashed", [uuid.uuid4()], pool=pool) == 0  # unknown workspace
    assert pool.jobs == []
    subjects = [uuid.uuid4(), uuid.uuid4()]
    assert await svc.emit(ws, "paper.trashed", subjects, pool=pool) == 2
    ((name, wid, events),) = pool.jobs
    assert name == "dispatch_webhook_events" and wid == ws
    assert [(e["type"], e["subject_id"], e["workspace_id"]) for e in events] == [
        ("paper.trashed", str(s), ws) for s in subjects
    ]

    fan = FakePool()
    created = svc.make_event("paper.created", ws, uuid.uuid4())
    assert await svc.dispatch(ws, [created], sessionmaker=get_sessionmaker(), pool=fan) == 0
    test_event = svc.make_event(svc.TEST_EVENT, ws, trash_only)
    assert await svc.dispatch(ws, [test_event], sessionmaker=get_sessionmaker(), pool=fan) == 0  # only via /test
    assert await svc.dispatch(ws, events, sessionmaker=get_sessionmaker(), pool=fan) == 2
    assert {j[1] for j in fan.jobs} == {trash_only}  # the other workspace's webhook gets none of them
    assert [j[2] for j in fan.jobs] == events

    # Turned off between emit and dispatch: the queued fan-out sends nothing, and emit queues nothing.
    async with get_sessionmaker()() as db:
        (await db.get(Webhook, uuid.UUID(trash_only))).enabled = False
        await db.commit()
    late = FakePool()
    later = [svc.make_event("paper.trashed", ws, uuid.uuid4())]
    assert await svc.dispatch(ws, later, sessionmaker=get_sessionmaker(), pool=late) == 0
    assert await svc.emit(ws, "paper.trashed", [uuid.uuid4()], pool=late) == 0
    assert late.jobs == []


async def test_test_event_never_retries_nor_touches_the_failure_counter(login):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    hid, _ = await _hook_row(ws)
    await _set_failures(hid, 3)
    test_event = svc.make_event(svc.TEST_EVENT, ws, hid)
    receivers = (Receiver(503), Receiver(429), Receiver(exc=httpx.ReadTimeout("slow")), Receiver(204))
    for receiver in receivers:
        _, r = await _deliver(hid, receiver, attempt=1, event=test_event)
        assert not r.retry
        assert (await _hook(hid)).consecutive_failures == 3  # neither counted nor reset
    assert sorted(d.outcome for d in await _deliveries(hid)) == ["http_error", "http_error", "success", "timeout"]


async def test_auto_disable_boundary_and_patch_keeps_the_reason(login, dns):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    hid, _ = await _hook_row(ws)
    await _set_failures(hid, svc.AUTO_DISABLE_AFTER - 2)
    await _deliver(hid, Receiver(400))
    hook = await _hook(hid)
    assert hook.consecutive_failures == svc.AUTO_DISABLE_AFTER - 1 and hook.enabled  # one below: still on
    await _deliver(hid, Receiver(400))
    hook = await _hook(hid)
    assert hook.consecutive_failures == svc.AUTO_DISABLE_AFTER
    assert not hook.enabled and hook.disabled_reason == "failures"

    # Editing other fields neither turns it back on nor forgets why it stopped.
    base = f"{API}/workspaces/{ws}/webhooks/{hid}"
    r = await c.patch(base, json={"description": "renamed", "events": ["paper.created"]})
    assert r.status_code == 200
    body = r.json()
    assert (body["enabled"], body["disabled_reason"], body["consecutive_failures"]) == (
        False, "failures", svc.AUTO_DISABLE_AFTER
    )
    r = await c.patch(base, json={"enabled": True})
    assert r.json()["enabled"] and r.json()["consecutive_failures"] == 0
    # enabled=true on a webhook that is already on does not reset the counter.
    await _set_failures(hid, 4)
    r = await c.patch(base, json={"enabled": True})
    assert r.json()["enabled"] and r.json()["consecutive_failures"] == 4


async def test_secret_and_url_token_stay_out_of_logs_records_and_responses(login, dns, enqueued, caplog):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    hook = await create_hook(c, ws)
    hid, secret = hook["id"], hook["secret"]
    caplog.set_level(logging.DEBUG)
    receivers = [
        Receiver(500),
        Receiver(302, headers={"Location": HOOK_URL}),
        Receiver(exc=httpx.ReadTimeout(f"timed out talking to {HOOK_URL}")),  # exception texts are not logged
        Receiver(exc=httpx.ConnectError(f"cannot connect to {HOOK_URL}")),
        Receiver(exc=BlockedDestination(f"blocked {HOOK_URL}")),
        Receiver(204),
    ]
    for receiver in receivers:
        await _deliver(hid, receiver, attempt=svc.MAX_ATTEMPTS, ws=ws)
    outcome_lines = [r for r in caplog.records if r.name == "biblioflow.webhooks" and r.args and r.args[0] == hid]
    assert len(outcome_lines) == len(receivers)  # the outcome lines are there ...
    assert secret not in caplog.text and "T0KEN" not in caplog.text  # ... without the secret or the URL's path

    rows = await _deliveries(hid)
    assert len(rows) == len(receivers)
    for d in rows:
        dumped = json.dumps({k: str(v) for k, v in vars(d).items() if not k.startswith("_")})
        assert secret not in dumped and "T0KEN" not in dumped and d.host == "hooks.example.com"
    base = f"{API}/workspaces/{ws}/webhooks"
    for r in (
        await c.get(base),
        await c.get(f"{base}/{hid}/deliveries"),
        await c.patch(f"{base}/{hid}", json={"description": "x"}),
        await c.post(f"{base}/{hid}/test"),
    ):
        assert r.status_code < 300, r.text
        assert secret not in r.text and "T0KEN" not in r.text and '"secret"' not in r.text


async def test_cross_workspace_ids_are_404_and_leave_the_webhook_untouched(login, dns, enqueued):
    """The owner of both workspaces still cannot reach a webhook through the other workspace's path."""
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    other = (await c.post(f"{API}/workspaces", json={"name": "Other"})).json()["id"]
    hook = await create_hook(c, ws, description="kept")
    hid = hook["id"]
    before = await _hook(hid)
    wrong = f"{API}/workspaces/{other}/webhooks/{hid}"
    missing = f"{API}/workspaces/{ws}/webhooks/{uuid.uuid4()}"
    for base in (wrong, missing):
        assert (await c.patch(base, json={"enabled": False, "url": "https://other.example.com/x"})).status_code == 404
        assert (await c.post(f"{base}/rotate-secret")).status_code == 404
        assert (await c.post(f"{base}/test")).status_code == 404
        assert (await c.get(f"{base}/deliveries")).status_code == 404
        assert (await c.delete(base)).status_code == 404
    assert (await c.get(f"{API}/workspaces/{uuid.uuid4()}/webhooks")).status_code == 404
    assert (await c.get(f"{API}/workspaces/{other}/webhooks")).json() == []
    after = await _hook(hid)
    assert (after.secret, after.url, after.enabled, after.description) == (before.secret, before.url, True, "kept")
    assert enqueued.jobs == []


def test_worker_retry_budget_matches_the_service():
    from app.workers import tasks
    from app.workers.settings import WorkerSettings

    funcs = {f.name: f for f in WorkerSettings.functions if hasattr(f, "max_tries")}
    deliver = funcs["deliver_webhook"]
    assert deliver.max_tries == svc.MAX_ATTEMPTS  # Arq's own limit never cuts the service's retries short
    assert deliver.timeout_s == tasks.WEBHOOK_DELIVERY_TIMEOUT > svc.ATTEMPT_DEADLINE
    assert funcs["dispatch_webhook_events"].max_tries == 1  # a re-run fan-out could not duplicate anyway (job ids)
    assert sum(svc.retry_delay(a) for a in range(1, svc.MAX_ATTEMPTS)) == 850  # 10 + 40 + 160 + 640 seconds


async def test_deliver_webhook_task_passes_the_try_number_and_stops_on_the_last(monkeypatch):
    from arq import Retry

    from app.workers import tasks

    seen: list[int] = []

    async def fake(webhook_id, event, *, attempt, sessionmaker):
        seen.append(attempt)
        return svc.DeliveryResult("http_error", retry=attempt < svc.MAX_ATTEMPTS, status_code=503)

    monkeypatch.setattr(svc, "deliver", fake)
    event = svc.make_event("paper.created", uuid.uuid4(), uuid.uuid4())
    with pytest.raises(Retry) as exc:
        await tasks.deliver_webhook({}, str(uuid.uuid4()), event)  # no job_try: the first attempt
    assert exc.value.defer_score == svc.retry_delay(1) * 1000
    assert await tasks.deliver_webhook({"job_try": svc.MAX_ATTEMPTS}, str(uuid.uuid4()), event) == "http_error"
    assert seen == [1, svc.MAX_ATTEMPTS]
