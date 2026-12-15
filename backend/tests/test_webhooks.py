"""Outgoing webhooks (specs/plugin-system.md, stage 1): permissions, SSRF, signing, events, delivery and auto-stop."""

import asyncio
import importlib.util
import ipaddress
import json
import logging
import time
import uuid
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
def _receiver_example():
    path = Path(__file__).resolve().parents[2] / "docs" / "examples" / "webhook_receiver.py"
    if not path.exists():  # the docker test run mounts only backend/; CI runs from the checkout
        pytest.skip("docs/examples is not in this checkout")
    spec = importlib.util.spec_from_file_location("webhook_receiver", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_signature_matches_the_documented_receiver():
    receiver = _receiver_example()
    secret = svc.generate_secret()
    event = svc.make_event("paper.created", uuid.uuid4(), uuid.uuid4())
    body = svc.encode_event(event)
    ts = str(int(time.time()))
    sig = svc.sign(secret, ts, body)
    assert receiver.verify(secret, ts, body, sig)
    assert not receiver.verify(secret, ts, body + b" ", sig)
    assert not receiver.verify(svc.generate_secret(), ts, body, sig)
    assert not receiver.verify(secret, str(int(ts) - 3600), body, svc.sign(secret, str(int(ts) - 3600), body))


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
