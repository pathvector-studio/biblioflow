"""Outgoing webhooks of a workspace (specs/plugin-system.md, stage 1).

Owner only (viewers and editors get 404, like every role check) and session only (a PAT gets 403, like member
management): sending a workspace's events outside is as weighty a decision as adding a member. The secret is in
the response of creation and rotation only."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Principal, get_session_principal, get_workspace_for_user
from app.core.errors import not_found
from app.core.net import BlockedDestination
from app.core import queue
from app.core.ratelimit import enforce_rate_limit
from app.core.redis import get_redis
from app.db.session import get_db
from app.models.webhook import Webhook, WebhookDelivery
from app.models.workspace import Workspace, WorkspaceRole
from app.schemas.webhook import (
    TEST_EVENT,
    WebhookCreate,
    WebhookDeliveryOut,
    WebhookOut,
    WebhookPatch,
    WebhookTestQueued,
    WebhookWithSecret,
)
from app.services import webhooks as svc

router = APIRouter(prefix="/workspaces/{workspace_id}/webhooks", tags=["webhooks"])

TESTS_PER_MINUTE = 10
WRITES_PER_MINUTE = 30


async def _owner(db: AsyncSession, workspace_id: uuid.UUID, principal: Principal) -> None:
    await get_workspace_for_user(db, workspace_id, principal, WorkspaceRole.owner)


async def _hook(db: AsyncSession, workspace_id: uuid.UUID, webhook_id: uuid.UUID) -> Webhook:
    hook = (
        await db.execute(select(Webhook).where(Webhook.id == webhook_id, Webhook.workspace_id == workspace_id))
    ).scalar_one_or_none()
    if hook is None:
        raise not_found()
    return hook


async def _check_url(url: str) -> str:
    try:
        await svc.check_destination(url, svc.current_policy())
    except BlockedDestination as exc:
        raise HTTPException(status_code=422, detail=f"URL not allowed: {exc}") from None
    return url


async def _limit(principal: Principal, name: str, limit: int) -> None:
    await enforce_rate_limit(get_redis(), name, (str(principal.user.id),), limit)


async def _outs(db: AsyncSession, hooks: list[Webhook]) -> list[WebhookOut]:
    last: dict[uuid.UUID, tuple] = {}
    if hooks:
        newest = (
            select(
                WebhookDelivery.webhook_id,
                WebhookDelivery.created_at,
                WebhookDelivery.outcome,
                func.row_number()
                .over(partition_by=WebhookDelivery.webhook_id, order_by=WebhookDelivery.created_at.desc())
                .label("rn"),
            )
            .where(WebhookDelivery.webhook_id.in_([h.id for h in hooks]))
            .subquery()
        )
        for wid, at, outcome, _ in (await db.execute(select(newest).where(newest.c.rn == 1))).all():
            last[wid] = (at, outcome == "success")
    return [
        WebhookOut(
            id=h.id, workspace_id=h.workspace_id, url_display=svc.url_display(h.url), description=h.description,
            events=sorted(h.events), enabled=h.enabled,
            disabled_reason="failures" if h.disabled_reason == "failures" else None,
            consecutive_failures=h.consecutive_failures,
            last_delivery_at=last.get(h.id, (None, None))[0], last_delivery_ok=last.get(h.id, (None, None))[1],
            created_at=h.created_at, updated_at=h.updated_at,
        )
        for h in hooks
    ]


async def _with_secret(db: AsyncSession, hook: Webhook) -> WebhookWithSecret:
    (out,) = await _outs(db, [hook])
    return WebhookWithSecret(**out.model_dump(), secret=hook.secret)


@router.get("", response_model=list[WebhookOut])
async def list_webhooks(
    workspace_id: uuid.UUID,
    principal: Principal = Depends(get_session_principal),
    db: AsyncSession = Depends(get_db),
) -> list[WebhookOut]:
    await _owner(db, workspace_id, principal)
    hooks = list(
        (
            await db.execute(select(Webhook).where(Webhook.workspace_id == workspace_id).order_by(Webhook.created_at))
        ).scalars()
    )
    return await _outs(db, hooks)


@router.post("", response_model=WebhookWithSecret, status_code=201)
async def create_webhook(
    workspace_id: uuid.UUID,
    body: WebhookCreate,
    principal: Principal = Depends(get_session_principal),
    db: AsyncSession = Depends(get_db),
) -> WebhookWithSecret:
    """Register a webhook. The response carries the signing secret; it is not shown again (rotate to get a new one)."""
    await _owner(db, workspace_id, principal)
    await _limit(principal, "webhooks_write", WRITES_PER_MINUTE)
    # One creation at a time per workspace, until commit: two concurrent requests both counted 9 and stored 11.
    # NO KEY UPDATE does not block rows that only reference the workspace (papers, members: FK KEY SHARE).
    await db.execute(select(Workspace.id).where(Workspace.id == workspace_id).with_for_update(key_share=True))
    count = (
        await db.execute(select(func.count()).select_from(Webhook).where(Webhook.workspace_id == workspace_id))
    ).scalar_one()
    if count >= svc.MAX_WEBHOOKS_PER_WORKSPACE:
        raise HTTPException(status_code=409, detail=f"At most {svc.MAX_WEBHOOKS_PER_WORKSPACE} webhooks per workspace")
    url = await _check_url(body.url)
    hook = Webhook(
        workspace_id=workspace_id, url=url, description=body.description.strip(), secret=svc.generate_secret(),
        events=list(body.events), created_by=principal.user.id,
    )
    db.add(hook)
    await db.commit()
    await db.refresh(hook)
    return await _with_secret(db, hook)


@router.patch("/{webhook_id}", response_model=WebhookOut)
async def update_webhook(
    workspace_id: uuid.UUID,
    webhook_id: uuid.UUID,
    body: WebhookPatch,
    principal: Principal = Depends(get_session_principal),
    db: AsyncSession = Depends(get_db),
) -> WebhookOut:
    """Change the URL, description, events, or turn it on / off. Turning it on clears the failure counter."""
    await _owner(db, workspace_id, principal)
    await _limit(principal, "webhooks_write", WRITES_PER_MINUTE)
    hook = await _hook(db, workspace_id, webhook_id)
    if body.url is not None:
        hook.url = await _check_url(body.url)
    if body.description is not None:
        hook.description = body.description.strip()
    if body.events is not None:
        hook.events = list(body.events)
    if body.enabled is not None:
        if body.enabled and not hook.enabled:
            hook.consecutive_failures = 0
        hook.enabled = body.enabled
        hook.disabled_reason = None
    await db.commit()
    await db.refresh(hook)
    (out,) = await _outs(db, [hook])
    return out


@router.delete("/{webhook_id}", status_code=204)
async def delete_webhook(
    workspace_id: uuid.UUID,
    webhook_id: uuid.UUID,
    principal: Principal = Depends(get_session_principal),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await _owner(db, workspace_id, principal)
    hook = await _hook(db, workspace_id, webhook_id)
    await db.delete(hook)  # its delivery records go with it (ON DELETE CASCADE); queued deliveries are skipped
    await db.commit()
    return Response(status_code=204)


@router.post("/{webhook_id}/rotate-secret", response_model=WebhookWithSecret)
async def rotate_secret(
    workspace_id: uuid.UUID,
    webhook_id: uuid.UUID,
    principal: Principal = Depends(get_session_principal),
    db: AsyncSession = Depends(get_db),
) -> WebhookWithSecret:
    """Replace the signing secret. The old one stops working at once (deliveries still queued use the new one)."""
    await _owner(db, workspace_id, principal)
    await _limit(principal, "webhooks_write", WRITES_PER_MINUTE)
    hook = await _hook(db, workspace_id, webhook_id)
    hook.secret = svc.generate_secret()
    await db.commit()
    await db.refresh(hook)
    return await _with_secret(db, hook)


@router.post("/{webhook_id}/test", response_model=WebhookTestQueued, status_code=202)
async def send_test(
    workspace_id: uuid.UUID,
    webhook_id: uuid.UUID,
    principal: Principal = Depends(get_session_principal),
    db: AsyncSession = Depends(get_db),
) -> WebhookTestQueued:
    """Queue a ``webhook.test`` event to this webhook only (also when it is turned off). One attempt, no retry, and
    it does not count towards the automatic stop. The outcome appears in the deliveries a few seconds later."""
    await _owner(db, workspace_id, principal)
    await _limit(principal, "webhooks_test", TESTS_PER_MINUTE)
    hook = await _hook(db, workspace_id, webhook_id)
    event = svc.make_event(TEST_EVENT, workspace_id, hook.id)
    try:
        pool = await queue.get_arq_pool()
        await pool.enqueue_job(
            "deliver_webhook", str(hook.id), event, _job_id=svc.delivery_job_id(event["id"], hook.id)
        )
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=503, detail="Could not queue the test delivery") from None
    return WebhookTestQueued(event_id=uuid.UUID(event["id"]))


@router.get("/{webhook_id}/deliveries", response_model=list[WebhookDeliveryOut])
async def list_deliveries(
    workspace_id: uuid.UUID,
    webhook_id: uuid.UUID,
    principal: Principal = Depends(get_session_principal),
    db: AsyncSession = Depends(get_db),
) -> list[WebhookDeliveryOut]:
    """The newest delivery attempts (at most 50): host and outcome only, never the body or the full URL."""
    await _owner(db, workspace_id, principal)
    hook = await _hook(db, workspace_id, webhook_id)
    rows = (
        await db.execute(
            select(WebhookDelivery)
            .where(WebhookDelivery.webhook_id == hook.id)
            .order_by(WebhookDelivery.created_at.desc(), WebhookDelivery.id.desc())
            .limit(svc.DELIVERIES_KEPT)
        )
    ).scalars()
    return [
        WebhookDeliveryOut(
            id=d.id, event_id=d.event_id, event_type=d.event_type, attempt=d.attempt, host=d.host,
            status_code=d.status_code, outcome=d.outcome,  # type: ignore[arg-type]
            duration_ms=d.duration_ms, created_at=d.created_at,
        )
        for d in rows
    ]
