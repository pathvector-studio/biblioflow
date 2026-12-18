"""More outgoing-webhook boundaries (specs/plugin-system.md, stage 1) that tests/test_webhooks.py does not cover:
authentication / CSRF / malformed ids, owners who lose the role, the per-user rate limits, URL forms that only a
resolver can judge (numeric / hex IPv4 hosts, a trailing dot, invalid IDNA labels), field length and PATCH
semantics at the API, and races between a delivery in flight and a delete / turn-off / rotation / another delivery.

No packet leaves: DNS is faked and receivers are ``httpx.MockTransport``."""

import asyncio
import uuid

import httpx
import pytest
from sqlalchemy import delete, func, select

from app.db.session import get_sessionmaker
from app.models.webhook import Webhook
from app.models.workspace import Workspace
from app.services import webhooks as svc
from tests.helpers import FakePool, join_workspace
from tests.test_webhooks import (
    HOOK_URL,
    PUBLIC_IP,
    Receiver,
    _deliver,
    _deliveries,
    _hook,
    _hook_row,
    _set_failures,
    create_hook,
    personal_ws,
)

API = "/api/v1"


@pytest.fixture
def dns(monkeypatch):
    """Registration-time DNS without the network: ``dns[host]`` or a public address."""
    table: dict[str, str] = {}

    async def fake(host, port):
        return [table.get(host, PUBLIC_IP)]

    monkeypatch.setattr(svc, "_getaddrinfo", fake)
    return table


def _routes(base: str, hid: str) -> list[tuple[str, str, dict | None]]:
    return [
        ("get", base, None),
        ("post", base, {"url": HOOK_URL}),
        ("patch", f"{base}/{hid}", {"enabled": False}),
        ("post", f"{base}/{hid}/rotate-secret", None),
        ("post", f"{base}/{hid}/test", None),
        ("get", f"{base}/{hid}/deliveries", None),
        ("delete", f"{base}/{hid}", None),
    ]


async def _call(client, method, url, body):
    kw = {"json": body} if body is not None else {}
    return await getattr(client, method)(url, **kw)


async def _count_hooks(ws: str | None = None) -> int:
    q = select(func.count()).select_from(Webhook)
    if ws is not None:
        q = q.where(Webhook.workspace_id == uuid.UUID(ws))
    async with get_sessionmaker()() as db:
        return (await db.execute(q)).scalar_one()


# ------------------------------------------------------------------ authentication, CSRF, malformed ids
async def test_unauthenticated_foreign_origin_and_malformed_ids(login, dns, make_client, enqueued):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    hook = await create_hook(c, ws, description="kept")
    hid, base = hook["id"], f"{API}/workspaces/{ws}/webhooks"

    anonymous = make_client()
    for method, url, body in _routes(base, hid):
        assert (await _call(anonymous, method, url, body)).status_code == 401, (method, url)

    # The owner's own cookie from a page on another origin: every unsafe method is refused (CSRF), reads still work.
    foreign = make_client(origin="https://evil.example.net")
    foreign.cookies = c.cookies
    for method, url, body in _routes(base, hid):
        r = await _call(foreign, method, url, body)
        assert r.status_code == (200 if method == "get" else 403), (method, url, r.status_code)

    for method, url, body in (
        ("get", f"{API}/workspaces/not-a-uuid/webhooks", None),
        ("patch", f"{base}/not-a-uuid", {"enabled": False}),
        ("post", f"{base}/not-a-uuid/rotate-secret", None),
        ("post", f"{base}/not-a-uuid/test", None),
        ("get", f"{base}/not-a-uuid/deliveries", None),
        ("delete", f"{base}/not-a-uuid", None),
    ):
        assert (await _call(c, method, url, body)).status_code == 422, (method, url)

    after = await _hook(hid)
    assert (after.enabled, after.description, after.secret) == (True, "kept", hook["secret"])
    assert await _count_hooks() == 1 and enqueued.jobs == []


async def test_an_owner_who_loses_the_role_loses_the_webhooks_but_they_keep_running(login, dns, enqueued):
    """Access follows the current role. The webhook belongs to the workspace, not to the owner who created it."""
    _, first = await login("first@example.com")
    ws = (await first.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    second_user, second = await login("second@example.com")
    await join_workspace(first, second, ws, "second@example.com", "owner")
    hook = await create_hook(second, ws, events=["paper.created"])
    base = f"{API}/workspaces/{ws}/webhooks"

    r = await first.patch(f"{API}/workspaces/{ws}/members/{second_user.id}", json={"role": "editor"})
    assert r.status_code == 200, r.text
    for method, url, body in _routes(base, hook["id"]):
        assert (await _call(second, method, url, body)).status_code == 404, (method, url)
    assert [h["id"] for h in (await first.get(base)).json()] == [hook["id"]]

    assert (await first.delete(f"{API}/workspaces/{ws}/members/{second_user.id}")).status_code == 204
    assert (await second.get(base)).status_code == 404
    hook_row = await _hook(hook["id"])
    assert hook_row.enabled and hook_row.created_by == second_user.id

    pool = FakePool()
    assert await svc.emit(ws, "paper.created", [uuid.uuid4()], pool=pool) == 1  # still delivers for the workspace


# ------------------------------------------------------------------ rate limits
async def test_test_endpoint_rate_limit_is_per_user_and_queues_nothing_once_exceeded(login, dns, enqueued):
    from app.api.v1.webhooks import TESTS_PER_MINUTE

    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    hook = await create_hook(c, ws)
    url = f"{API}/workspaces/{ws}/webhooks/{hook['id']}/test"
    for _ in range(TESTS_PER_MINUTE):
        assert (await c.post(url)).status_code == 202
    r = await c.post(url)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    assert len(enqueued.jobs) == TESTS_PER_MINUTE

    # The test budget is separate from the write budget, and from other users'.
    assert (await c.patch(f"{API}/workspaces/{ws}/webhooks/{hook['id']}", json={"description": "x"})).status_code == 200
    _, other = await login("other@example.com")
    other_ws = await personal_ws(other)
    other_hook = await create_hook(other, other_ws)
    assert (await other.post(f"{API}/workspaces/{other_ws}/webhooks/{other_hook['id']}/test")).status_code == 202


async def test_write_rate_limit_is_shared_by_create_patch_and_rotate_but_not_delete(login, dns):
    from app.api.v1.webhooks import WRITES_PER_MINUTE

    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    base = f"{API}/workspaces/{ws}/webhooks"
    hook = await create_hook(c, ws)  # 1
    spare = await create_hook(c, ws)  # 2
    assert (await c.post(f"{base}/{hook['id']}/rotate-secret")).status_code == 200  # 3
    for i in range(WRITES_PER_MINUTE - 3):
        assert (await c.patch(f"{base}/{hook['id']}", json={"description": f"d{i}"})).status_code == 200

    for method, url, body in (
        ("post", base, {"url": HOOK_URL}),
        ("patch", f"{base}/{hook['id']}", {"description": "over"}),
        ("post", f"{base}/{hook['id']}/rotate-secret", None),
    ):
        r = await _call(c, method, url, body)
        assert r.status_code == 429, (method, url, r.status_code)
    assert await _count_hooks(ws) == 2
    assert (await _hook(hook["id"])).description == f"d{WRITES_PER_MINUTE - 4}"

    # Reading and deleting stay available (turning a leaking webhook off must never be rate-limited away).
    assert (await c.get(base)).status_code == 200
    assert (await c.get(f"{base}/{hook['id']}/deliveries")).status_code == 200
    assert (await c.delete(f"{base}/{spare['id']}")).status_code == 204


# ------------------------------------------------------------------ URL forms
@pytest.mark.parametrize(
    ("host", "resolved"),
    [
        ("2130706433", "127.0.0.1"),  # decimal IPv4: inet_aton-style resolvers return loopback
        ("0x7f.0.0.1", "127.0.0.1"),
        ("127.1", "127.0.0.1"),
        ("0xa9fea9fe", "169.254.169.254"),
        ("167772161", "10.0.0.1"),
    ],
)
async def test_numeric_hosts_that_are_not_ip_literals_are_judged_by_their_resolved_address(login, dns, host, resolved):
    """They pass the static check as host names; the address they resolve to is what is refused."""
    dns[host] = resolved
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    url = f"https://{host}/x"
    svc.validate_webhook_url(url, svc.AddressPolicy())  # not an IP literal for the static check ...
    r = await c.post(f"{API}/workspaces/{ws}/webhooks", json={"url": url})
    assert r.status_code == 422 and resolved not in r.text  # ... refused by its address, which is not echoed
    hook = await create_hook(c, ws)
    assert (await c.patch(f"{API}/workspaces/{ws}/webhooks/{hook['id']}", json={"url": url})).status_code == 422
    assert (await _hook(hook["id"])).url == HOOK_URL


async def test_trailing_dot_ip_literal_is_refused_without_dns(login, monkeypatch):
    async def no_dns(host, port):
        raise AssertionError(f"resolved {host}")

    monkeypatch.setattr(svc, "_getaddrinfo", no_dns)
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    for url in ("https://127.0.0.1./x", "https://169.254.169.254./x", "https://10.0.0.5./x"):
        r = await c.post(f"{API}/workspaces/{ws}/webhooks", json={"url": url})
        assert r.status_code == 422, (url, r.text)
    assert await _count_hooks(ws) == 0


@pytest.mark.parametrize(
    "url",
    [
        "https://xn--n3h.example.com/x",  # a valid punycode label that IDNA 2008 refuses (U+2603)
        "https://xn--a.example.com/x",  # not valid punycode at all
    ],
)
async def test_invalid_idna_host_is_422_not_500(login, dns, url):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    with pytest.raises(svc.BlockedDestination):
        svc.validate_webhook_url(url, svc.AddressPolicy())
    r = await c.post(f"{API}/workspaces/{ws}/webhooks", json={"url": url})
    assert r.status_code == 422, r.text
    hook = await create_hook(c, ws)
    r = await c.patch(f"{API}/workspaces/{ws}/webhooks/{hook['id']}", json={"url": url})
    assert r.status_code == 422, r.text
    assert await _count_hooks(ws) == 1 and (await _hook(hook["id"])).url == HOOK_URL


async def test_crlf_tab_and_backslash_userinfo_never_reach_a_request(login, dns):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    for url in (
        "https://hooks.example.com/a\r\nX-Injected: 1",
        "https://hooks.example.com/a\tb",
        "https://hooks.example.com\\@127.0.0.1/x",
        " https://hooks.example.com/x",
        "https:hooks.example.com/x",
        "//hooks.example.com/x",
        "https://hooks.example.com:0/x",
        "https://hooks.example.com:65536/x",
    ):
        r = await c.post(f"{API}/workspaces/{ws}/webhooks", json={"url": url})
        assert r.status_code == 422, (url, r.text)
    assert await _count_hooks(ws) == 0


# ------------------------------------------------------------------ field boundaries and PATCH semantics
async def test_field_length_whitespace_and_patch_semantics(login, dns):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    base = f"{API}/workspaces/{ws}/webhooks"
    prefix = "https://hooks.example.com/"
    exact = prefix + "a" * (2000 - len(prefix))
    assert len(exact) == 2000
    hook = await create_hook(c, ws, url=exact, description="d" * 200)
    assert hook["description"] == "d" * 200 and hook["url_display"] == "https://hooks.example.com/…"
    for body in (
        {"url": exact + "a"},
        {"url": HOOK_URL, "description": "d" * 201},
        {"url": HOOK_URL, "events": None},
        {"url": None},
        {"url": HOOK_URL, "enabled": False},  # not a field of creation: ignored, created enabled
    ):
        r = await c.post(base, json=body)
        if "enabled" in body:
            assert r.status_code == 201 and r.json()["enabled"] is True
            assert (await c.delete(f"{base}/{r.json()['id']}")).status_code == 204
        else:
            assert r.status_code == 422, body

    hid = hook["id"]
    created = await _hook(hid)
    r = await c.patch(f"{base}/{hid}", json={"description": "   "})
    assert r.status_code == 200 and r.json()["description"] == ""
    # An empty PATCH and explicit nulls change nothing (null means "not given", it does not clear).
    for body in ({}, {"url": None, "description": None, "events": None, "enabled": None}):
        r = await c.patch(f"{base}/{hid}", json=body)
        assert r.status_code == 200, body
        assert (r.json()["enabled"], r.json()["events"], r.json()["description"]) == (True, hook["events"], "")
    # A refused URL in the same PATCH leaves every other field as it was.
    r = await c.patch(f"{base}/{hid}", json={"description": "new", "events": ["paper.deleted"], "enabled": False,
                                             "url": "https://127.0.0.1/x"})
    assert r.status_code == 422
    row = await _hook(hid)
    assert (row.url, row.description, row.events, row.enabled, row.secret) == (
        created.url, "", created.events, True, created.secret
    )
    for body in ({"url": exact + "a"}, {"description": "d" * 201}, {"events": None, "enabled": "maybe"}):
        assert (await c.patch(f"{base}/{hid}", json=body)).status_code == 422, body


async def test_turning_off_by_hand_clears_the_automatic_reason(login, dns):
    """A webhook stopped after failures and then turned off by hand is a manual stop (it shows no reason)."""
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    hid, _ = await _hook_row(ws)
    await _set_failures(hid, svc.AUTO_DISABLE_AFTER - 1)
    await _deliver(hid, Receiver(400))
    assert (await _hook(hid)).disabled_reason == "failures"
    r = await c.patch(f"{API}/workspaces/{ws}/webhooks/{hid}", json={"enabled": False})
    assert r.status_code == 200
    assert (r.json()["enabled"], r.json()["disabled_reason"], r.json()["consecutive_failures"]) == (
        False, None, svc.AUTO_DISABLE_AFTER
    )


# ------------------------------------------------------------------ deliveries list
async def test_deliveries_are_newest_first_and_per_webhook(login, dns):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    a = await create_hook(c, ws)
    b = await create_hook(c, ws, url="https://other.example.com/b")
    sent: list[str] = []
    for status in (204, 500, 204):
        ev = svc.make_event("paper.created", ws, uuid.uuid4())
        sent.append(ev["id"])
        await _deliver(a["id"], Receiver(status), attempt=svc.MAX_ATTEMPTS, event=ev)
        await asyncio.sleep(0.002)  # distinct created_at
    await _deliver(b["id"], Receiver(exc=httpx.ConnectError("refused")), attempt=svc.MAX_ATTEMPTS)

    rows = (await c.get(f"{API}/workspaces/{ws}/webhooks/{a['id']}/deliveries")).json()
    assert [r["event_id"] for r in rows] == sent[::-1]
    assert [r["outcome"] for r in rows] == ["success", "http_error", "success"]
    (only_b,) = (await c.get(f"{API}/workspaces/{ws}/webhooks/{b['id']}/deliveries")).json()
    assert only_b["host"] == "other.example.com" and only_b["status_code"] is None

    listed = {h["id"]: h for h in (await c.get(f"{API}/workspaces/{ws}/webhooks")).json()}
    assert listed[a["id"]]["last_delivery_ok"] is True and listed[b["id"]]["last_delivery_ok"] is False
    assert (listed[a["id"]]["consecutive_failures"], listed[b["id"]]["consecutive_failures"]) == (0, 1)


# ------------------------------------------------------------------ races with a delivery in flight
class InFlight:
    """A receiver whose handler runs ``during`` (a coroutine) before it answers ``status``."""

    def __init__(self, during, status=204):
        self.during, self.status = during, status
        self.requests: list[httpx.Request] = []

    def factory(self, policy):
        async def handler(request):
            self.requests.append(request)
            await self.during()
            return httpx.Response(self.status)

        return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)


async def test_webhook_deleted_while_its_request_is_in_flight_leaves_no_record(login, dns, caplog):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    hook = await create_hook(c, ws)
    hid = hook["id"]

    async def owner_deletes():
        assert (await c.delete(f"{API}/workspaces/{ws}/webhooks/{hid}")).status_code == 204

    for status in (204, 500):  # success and a (would-be retried) failure: neither is recorded
        receiver = InFlight(owner_deletes, status=status)
        if status == 500:
            hid, _ = await _hook_row(ws)
        _, result = await _deliver(hid, receiver, attempt=1, ws=ws)
        assert len(receiver.requests) == 1 and result.status_code == status
        assert await _hook(hid) is None and await _deliveries(hid) == []
    # The queued retry of the deleted webhook is a no-op.
    receiver = Receiver(204)
    _, result = await _deliver(hid, receiver, attempt=2, ws=ws)
    assert result.outcome == "skipped" and receiver.requests == []
    assert hook["secret"] not in caplog.text


async def test_turned_off_by_hand_during_the_final_failure_stays_a_manual_stop(login, dns):
    """The failure is still counted, but the automatic stop does not overwrite the owner's own decision."""
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    hid, _ = await _hook_row(ws)
    await _set_failures(hid, svc.AUTO_DISABLE_AFTER - 1)

    async def owner_turns_off():
        r = await c.patch(f"{API}/workspaces/{ws}/webhooks/{hid}", json={"enabled": False})
        assert r.status_code == 200

    _, result = await _deliver(hid, InFlight(owner_turns_off, status=400), attempt=1)
    assert result.outcome == "http_error" and not result.retry
    row = await _hook(hid)
    assert (row.enabled, row.disabled_reason, row.consecutive_failures) == (False, None, svc.AUTO_DISABLE_AFTER)
    r = await c.patch(f"{API}/workspaces/{ws}/webhooks/{hid}", json={"enabled": True})
    assert (r.json()["enabled"], r.json()["consecutive_failures"], r.json()["disabled_reason"]) == (True, 0, None)


async def test_rotation_during_a_request_affects_only_later_attempts(login, dns):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    hook = await create_hook(c, ws)
    hid, old = hook["id"], hook["secret"]
    new: list[str] = []

    async def owner_rotates():
        r = await c.post(f"{API}/workspaces/{ws}/webhooks/{hid}/rotate-secret")
        new.append(r.json()["secret"])

    receiver = InFlight(owner_rotates)
    await _deliver(hid, receiver)
    (req,) = receiver.requests
    ts = req.headers[svc.TIMESTAMP_HEADER]
    assert req.headers[svc.SIGNATURE_HEADER] == svc.sign(old, ts, req.content)  # read before the request started

    later = Receiver(204)
    await _deliver(hid, later)
    (req,) = later.requests
    ts = req.headers[svc.TIMESTAMP_HEADER]
    assert req.headers[svc.SIGNATURE_HEADER] == svc.sign(new[0], ts, req.content)
    assert req.headers[svc.SIGNATURE_HEADER] != svc.sign(old, ts, req.content)


async def test_concurrent_final_failures_cross_the_threshold_exactly_once(login):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    hid, _ = await _hook_row(ws)
    await _set_failures(hid, svc.AUTO_DISABLE_AFTER - 2)
    gate = asyncio.Event()
    arrived = 0

    async def wait_for_both():
        nonlocal arrived
        arrived += 1
        if arrived == 2:
            gate.set()
        await asyncio.wait_for(gate.wait(), 5)

    r1, r2 = await asyncio.gather(
        _deliver(hid, InFlight(wait_for_both, status=410), attempt=1),
        _deliver(hid, InFlight(wait_for_both, status=410), attempt=1),
    )
    assert {r1[1].outcome, r2[1].outcome} == {"http_error"}
    row = await _hook(hid)
    assert (row.consecutive_failures, row.enabled, row.disabled_reason) == (svc.AUTO_DISABLE_AFTER, False, "failures")
    assert len(await _deliveries(hid)) == 2


# ------------------------------------------------------------------ limit under concurrency, workspace removal
async def test_concurrent_creates_never_exceed_the_per_workspace_limit(login, dns, monkeypatch):
    _, c = await login("owner@example.com")
    ws = await personal_ws(c)
    for _ in range(svc.MAX_WEBHOOKS_PER_WORKSPACE - 1):
        await create_hook(c, ws)

    slow = asyncio.Event()
    arrived = 0

    async def slow_dns(host, port):  # both requests have counted before either has inserted
        nonlocal arrived
        arrived += 1
        if arrived >= 2:
            slow.set()
        try:
            await asyncio.wait_for(slow.wait(), 1)
        except TimeoutError:
            pass
        return [PUBLIC_IP]

    monkeypatch.setattr(svc, "_getaddrinfo", slow_dns)
    r1, r2 = await asyncio.gather(
        c.post(f"{API}/workspaces/{ws}/webhooks", json={"url": HOOK_URL}),
        c.post(f"{API}/workspaces/{ws}/webhooks", json={"url": HOOK_URL}),
    )
    assert sorted((r1.status_code, r2.status_code)) == [201, 409]
    assert await _count_hooks(ws) == svc.MAX_WEBHOOKS_PER_WORKSPACE


async def test_removed_workspace_takes_its_webhooks_and_their_queued_work_with_it(login, dns):
    _, c = await login("owner@example.com")
    ws = (await c.post(f"{API}/workspaces", json={"name": "Gone"})).json()["id"]
    hook = await create_hook(c, ws)
    hid = hook["id"]
    await _deliver(hid, Receiver(204), ws=ws)
    queued = [svc.make_event("paper.created", ws, uuid.uuid4())]

    async with get_sessionmaker()() as db:
        await db.execute(delete(Workspace).where(Workspace.id == uuid.UUID(ws)))
        await db.commit()
    assert await _hook(hid) is None and await _deliveries(hid) == []

    pool = FakePool()
    assert await svc.emit(ws, "paper.created", [uuid.uuid4()], pool=pool) == 0
    assert await svc.dispatch(ws, queued, sessionmaker=get_sessionmaker(), pool=pool) == 0
    receiver = Receiver(204)
    _, result = await _deliver(hid, receiver, event=queued[0])
    assert result.outcome == "skipped" and receiver.requests == [] and pool.jobs == []
    assert (await c.get(f"{API}/workspaces/{ws}/webhooks")).status_code == 404
