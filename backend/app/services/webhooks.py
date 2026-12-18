"""Outgoing webhooks (specs/plugin-system.md, stage 1).

Flow: the API or the worker calls :func:`emit` after committing a change. ``emit`` checks (one indexed query) whether
the workspace has an enabled webhook for that event type and, only then, queues one Arq job
``dispatch_webhook_events``. The worker fans that out into one ``deliver_webhook`` job per (event, webhook), which
signs the body, POSTs it through ``safe_client`` and records the outcome. ``emit`` never raises and is bounded in
time, so a slow or broken receiver (or a broken queue) never slows down or fails the request that caused the event.

Security: https only; the destination is validated when the webhook is saved and again at every delivery (the
connect-time IP check of ``SafeNetworkBackend`` covers DNS changes); redirects are not followed; the response body
is never read. Private ranges are refused unless the admin listed the host or a CIDR in
``WEBHOOK_ALLOWED_PRIVATE_HOSTS``; loopback, link-local (cloud metadata) and unspecified addresses never pass.
Events carry ids only (no titles, authors, text or notes). The secret is never logged or recorded.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import secrets
import socket
import time
import uuid
from collections.abc import Callable, Iterable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import any_, delete, exists, literal, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import __version__
from app.core.config import get_settings
from app.core.net import (
    BlockedDestination,
    IPAddress,
    _parse_ip_literal,
    _unwrap,
    check_ip,
    safe_client,
    validate_url,
)
from app.models.webhook import Webhook, WebhookDelivery
from app.schemas.webhook import EVENT_VERSION, TEST_EVENT

logger = logging.getLogger("biblioflow.webhooks")

# httpx logs every request with its full URL at INFO; webhook URLs often carry a token in the path or query
# (Slack, n8n, ...). Drop those records while a delivery is in flight; our own log line names the host only.
_delivering: ContextVar[bool] = ContextVar("bf_webhook_delivering", default=False)


class _HideWebhookRequests(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return not _delivering.get()


logging.getLogger("httpx").addFilter(_HideWebhookRequests())
logging.getLogger("httpcore").addFilter(_HideWebhookRequests())

SECRET_PREFIX = "bfwh_"
SIGNATURE_HEADER = "X-BiblioFlow-Signature"
TIMESTAMP_HEADER = "X-BiblioFlow-Timestamp"
EVENT_ID_HEADER = "X-BiblioFlow-Event-Id"
EVENT_TYPE_HEADER = "X-BiblioFlow-Event"
USER_AGENT = f"BiblioFlow-Webhook/{__version__}"

MAX_WEBHOOKS_PER_WORKSPACE = 10
MAX_ATTEMPTS = 5  # per event; delays 10 s, 40 s, 160 s, 640 s
AUTO_DISABLE_AFTER = 10  # failed deliveries in a row (after their retries) turn the webhook off
DELIVERIES_KEPT = 50  # per webhook
REQUEST_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
# Wall-clock bound of one attempt (DNS, every address's connect, TLS, a receiver trickling its response). Shorter
# than the Arq job timeout (tasks.WEBHOOK_DELIVERY_TIMEOUT): if Arq killed the job instead, the attempt would be
# neither recorded nor retried nor counted towards the automatic stop.
ATTEMPT_DEADLINE = 20.0
EMIT_TIMEOUT = 2.0  # seconds emit() may take before it gives up (the caller's request must not wait longer)
RESOLVE_TIMEOUT = 3.0
RETRY_STATUSES = frozenset({408, 425, 429})

_LIFTABLE = tuple(
    ipaddress.ip_network(n)
    for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7")
)


def retry_delay(attempt: int) -> int:
    """Seconds before attempt ``attempt + 1``."""
    return 10 * 4 ** (attempt - 1)


# ------------------------------------------------------------------ destination policy
@dataclass(frozen=True)
class AddressPolicy:
    """Which private destinations the admin allowed (``WEBHOOK_ALLOWED_PRIVATE_HOSTS``). Empty = public only."""

    hosts: frozenset[str] = frozenset()
    networks: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = ()

    @classmethod
    def parse(cls, raw: str) -> AddressPolicy:
        hosts: set[str] = set()
        nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        for item in (p.strip() for p in raw.split(",")):
            if not item:
                continue
            try:
                nets.append(ipaddress.ip_network(item, strict=False))
            except ValueError:
                host = item.rstrip(".").lower()
                if host:
                    hosts.add(host)
        return cls(frozenset(hosts), tuple(nets))

    def host_listed(self, host: str) -> bool:
        return host.rstrip(".").lower() in self.hosts

    def check(self, ip: IPAddress, host: str) -> None:
        """Connect-time check (``SafeNetworkBackend``): public addresses, or a liftable private one the admin listed."""
        try:
            check_ip(ip)
            return
        except BlockedDestination:
            pass
        ip = _unwrap(ip)
        if not any(ip in n for n in _LIFTABLE if n.version == ip.version):
            raise BlockedDestination(f"destination address {ip} is not allowed")  # loopback, link-local, ...
        if self.host_listed(host) or any(ip in n for n in self.networks if n.version == ip.version):
            return
        raise BlockedDestination(
            f"destination address {ip} is private (an admin can allow it with WEBHOOK_ALLOWED_PRIVATE_HOSTS)"
        )


def current_policy() -> AddressPolicy:
    return AddressPolicy.parse(get_settings().webhook_allowed_private_hosts)


def validate_webhook_url(url: str, policy: AddressPolicy) -> httpx.URL:
    """Static checks (no DNS). https only; no credentials; port 443 unless the admin listed the host / its network."""
    try:
        u = httpx.URL(url)
        raw_host = u.host  # decodes IDNA: a bad "xn--" label raises idna.IDNAError (a UnicodeError), not InvalidURL
    except (httpx.InvalidURL, UnicodeError) as exc:
        raise BlockedDestination("invalid URL") from exc
    if u.scheme != "https":
        raise BlockedDestination("only https URLs are allowed")
    if u.userinfo:
        raise BlockedDestination("credentials in URL are not allowed")
    host = (raw_host or "").rstrip(".").lower()
    if not host:
        raise BlockedDestination("URL has no host")
    literal = _parse_ip_literal(host)
    listed = policy.host_listed(host) or (
        literal is not None and any(_unwrap(literal) in n for n in policy.networks if n.version == _unwrap(literal).version)
    )
    if listed:
        if literal is not None:
            policy.check(literal, host)
        return u
    if u.port is not None and u.port != 443:
        raise BlockedDestination(f"port {u.port} is not allowed")
    validate_url(u)  # localhost / *.local / private IP literals
    return u


async def _getaddrinfo(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [info[4][0].split("%", 1)[0] for info in infos]


async def check_destination(url: str, policy: AddressPolicy) -> httpx.URL:
    """Registration-time check: the static checks plus every address the host resolves to now (early feedback;
    delivery checks again at connect time)."""
    u = validate_webhook_url(url, policy)
    host = u.host.rstrip(".").lower()
    literal = _parse_ip_literal(host)
    if literal is not None:
        addrs: list[IPAddress] = [literal]
    else:
        try:
            raw = await asyncio.wait_for(_getaddrinfo(host, u.port or 443), RESOLVE_TIMEOUT)
        except (OSError, TimeoutError):
            raise BlockedDestination("the host name does not resolve") from None
        addrs = [ipaddress.ip_address(a) for a in raw]
        if not addrs:
            raise BlockedDestination("the host name does not resolve")
    for a in addrs:
        try:
            policy.check(a, host)
        except BlockedDestination:
            if literal is not None:
                raise
            # Do not echo the resolved address: any user owns a personal workspace, and the message would map
            # internal names (compose services, LAN hosts) to their addresses.
            raise BlockedDestination(
                "the host name resolves to an address that is not allowed "
                "(an admin can allow private ones with WEBHOOK_ALLOWED_PRIVATE_HOSTS)"
            ) from None
    return u


def url_display(url: str) -> str:
    """Scheme, host and port only: paths and queries of webhook URLs often carry a token."""
    try:
        u = httpx.URL(url)
    except httpx.InvalidURL:
        return "(invalid)"
    host = f"[{u.host}]" if ":" in (u.host or "") else (u.host or "")
    port = f":{u.port}" if u.port else ""
    rest = "/…" if (u.path not in ("", "/") or u.query) else "/"
    return f"{u.scheme}://{host}{port}{rest}"


def url_host(url: str) -> str:
    try:
        return (httpx.URL(url).host or "")[:255]
    except httpx.InvalidURL:
        return ""


# ------------------------------------------------------------------ signing
def generate_secret() -> str:
    return SECRET_PREFIX + secrets.token_urlsafe(32)


def sign(secret: str, timestamp: str, body: bytes) -> str:
    """``v1=`` + hex HMAC-SHA256 of ``f"{timestamp}.".encode() + body`` with the secret's UTF-8 bytes as the key."""
    mac = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256)
    return "v1=" + mac.hexdigest()


def encode_event(event: dict[str, Any]) -> bytes:
    return json.dumps(event, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode()


def make_event(event_type: str, workspace_id: uuid.UUID | str, subject_id: uuid.UUID | str) -> dict[str, str]:
    now = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return {
        "id": str(uuid.uuid4()),
        "type": event_type,
        "version": EVENT_VERSION,
        "occurred_at": now,
        "workspace_id": str(workspace_id),
        "subject_id": str(subject_id),
    }


# ------------------------------------------------------------------ emit (API / worker, after commit)
async def emit(
    workspace_id: uuid.UUID | str,
    event_type: str,
    subject_ids: Iterable[uuid.UUID | str],
    *,
    pool: Any | None = None,
    sessionmaker: async_sessionmaker[AsyncSession] | None = None,
) -> int:
    """Queue ``event_type`` for each subject if the workspace has a webhook for it. Never raises; gives up after
    ``EMIT_TIMEOUT`` seconds. Returns how many events were queued. Call it only after the change is committed."""
    ids = [str(s) for s in subject_ids]
    if not ids:
        return 0
    try:
        return await asyncio.wait_for(_emit(str(workspace_id), event_type, ids, pool, sessionmaker), EMIT_TIMEOUT)
    except Exception:  # noqa: BLE001 - an event must never break the change that caused it
        logger.warning("could not queue webhook event %s for workspace %s", event_type, workspace_id, exc_info=True)
        return 0


async def _emit(
    workspace_id: str, event_type: str, ids: list[str], pool: Any | None, sessionmaker: async_sessionmaker[AsyncSession] | None
) -> int:
    from app.core import queue
    from app.db.session import get_sessionmaker

    sm = sessionmaker or get_sessionmaker()
    async with sm() as db:
        wanted = (
            await db.execute(
                select(
                    exists().where(
                        Webhook.workspace_id == uuid.UUID(workspace_id),
                        Webhook.enabled.is_(True),
                        literal(event_type) == any_(Webhook.events),
                    )
                )
            )
        ).scalar_one()
    if not wanted:
        return 0
    events = [make_event(event_type, workspace_id, sid) for sid in ids]
    pool = pool if pool is not None else await queue.get_arq_pool()
    await pool.enqueue_job("dispatch_webhook_events", workspace_id, events)
    return len(events)


# ------------------------------------------------------------------ worker: fan-out
def delivery_job_id(event_id: str, webhook_id: uuid.UUID | str) -> str:
    return f"webhook:{event_id}:{webhook_id}"


async def dispatch(
    workspace_id: str, events: list[dict[str, str]], *, sessionmaker: async_sessionmaker[AsyncSession], pool: Any
) -> int:
    """One ``deliver_webhook`` job per (event, enabled webhook subscribed to its type). Job ids are deterministic,
    so re-running a dispatch never sends an event twice to the same webhook."""
    async with sessionmaker() as db:
        hooks = (
            await db.execute(
                select(Webhook.id, Webhook.events).where(
                    Webhook.workspace_id == uuid.UUID(workspace_id), Webhook.enabled.is_(True)
                )
            )
        ).all()
    queued = 0
    for event in events:
        for hook_id, types in hooks:
            if event["type"] in types:
                await pool.enqueue_job(
                    "deliver_webhook", str(hook_id), event, _job_id=delivery_job_id(event["id"], hook_id)
                )
                queued += 1
    return queued


# ------------------------------------------------------------------ worker: delivery
ClientFactory = Callable[[AddressPolicy], httpx.AsyncClient]


def default_client_factory(policy: AddressPolicy) -> httpx.AsyncClient:
    return safe_client(timeout=REQUEST_TIMEOUT, headers={"User-Agent": USER_AGENT}, ip_check=policy.check)


@dataclass
class DeliveryResult:
    outcome: str  # success | http_error | timeout | network_error | blocked | skipped
    retry: bool = False
    status_code: int | None = None


async def deliver(
    webhook_id: str,
    event: dict[str, str],
    *,
    attempt: int,
    sessionmaker: async_sessionmaker[AsyncSession],
    client_factory: ClientFactory = default_client_factory,
    policy: AddressPolicy | None = None,
) -> DeliveryResult:
    """One attempt. No database connection is held while the request is in flight."""
    is_test = event.get("type") == TEST_EVENT
    async with sessionmaker() as db:
        hook = await db.get(Webhook, uuid.UUID(webhook_id))
        if hook is None or (not hook.enabled and not is_test):
            return DeliveryResult("skipped")
        url, secret = hook.url, hook.secret
    policy = policy or current_policy()
    body = encode_event(event)
    timestamp = str(int(time.time()))
    headers = {
        "Content-Type": "application/json",
        SIGNATURE_HEADER: sign(secret, timestamp, body),
        TIMESTAMP_HEADER: timestamp,
        EVENT_ID_HEADER: event["id"],
        EVENT_TYPE_HEADER: event["type"],
    }
    status: int | None = None
    started = time.monotonic()
    token = _delivering.set(True)
    try:
        validate_webhook_url(url, policy)
        async with asyncio.timeout(ATTEMPT_DEADLINE), client_factory(policy) as client:
            request = client.build_request("POST", url, content=body, headers=headers)
            response = await client.send(request, stream=True, follow_redirects=False)
            status = response.status_code
            await response.aclose()  # the body is never read
        outcome = "success" if 200 <= status < 300 else "http_error"
    except BlockedDestination:
        outcome = "blocked"
    except (httpx.TimeoutException, TimeoutError):
        status = None  # the deadline may hit after the status line, while the client closes
        outcome = "timeout"
    except (httpx.HTTPError, OSError):
        outcome = "network_error"
    finally:
        _delivering.reset(token)
    duration_ms = int((time.monotonic() - started) * 1000)

    transient = outcome in ("timeout", "network_error") or (
        outcome == "http_error" and status is not None and (status >= 500 or status in RETRY_STATUSES)
    )
    retry = transient and not is_test and attempt < MAX_ATTEMPTS
    await _record(
        sessionmaker, uuid.UUID(webhook_id), event, attempt=attempt, host=url_host(url), status=status,
        outcome=outcome, duration_ms=duration_ms, count=not is_test, final=not retry,
    )
    logger.info(
        "webhook %s: %s attempt %d to %s -> %s%s", webhook_id, event["type"], attempt, url_host(url), outcome,
        f" ({status})" if status is not None else "",
    )
    return DeliveryResult(outcome, retry=retry, status_code=status)


async def _record(
    sessionmaker: async_sessionmaker[AsyncSession],
    webhook_id: uuid.UUID,
    event: dict[str, str],
    *,
    attempt: int,
    host: str,
    status: int | None,
    outcome: str,
    duration_ms: int,
    count: bool,
    final: bool,
) -> None:
    async with sessionmaker() as db:
        if await db.get(Webhook, webhook_id) is None:
            return  # deleted while the request was in flight
        db.add(
            WebhookDelivery(
                webhook_id=webhook_id, event_id=uuid.UUID(event["id"]), event_type=event["type"][:64],
                attempt=attempt, host=host, status_code=status, outcome=outcome, duration_ms=duration_ms,
            )
        )
        await db.flush()
        keep = (
            select(WebhookDelivery.id)
            .where(WebhookDelivery.webhook_id == webhook_id)
            .order_by(WebhookDelivery.created_at.desc(), WebhookDelivery.id.desc())
            .limit(DELIVERIES_KEPT)
        )
        await db.execute(
            delete(WebhookDelivery).where(WebhookDelivery.webhook_id == webhook_id, WebhookDelivery.id.not_in(keep))
        )
        if count and outcome == "success":
            await db.execute(update(Webhook).where(Webhook.id == webhook_id).values(consecutive_failures=0))
        elif count and final:
            failures = (
                await db.execute(
                    update(Webhook)
                    .where(Webhook.id == webhook_id)
                    .values(consecutive_failures=Webhook.consecutive_failures + 1)
                    .returning(Webhook.consecutive_failures)
                )
            ).scalar_one()
            if failures >= AUTO_DISABLE_AFTER:
                disabled = (
                    await db.execute(
                        update(Webhook)
                        .where(Webhook.id == webhook_id, Webhook.enabled.is_(True))
                        .values(enabled=False, disabled_reason="failures")
                        .returning(Webhook.id)
                    )
                ).first()
                if disabled:
                    logger.warning("webhook %s disabled after %d failed deliveries in a row", webhook_id, failures)
        await db.commit()
