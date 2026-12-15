"""Describe the outgoing webhook events in the OpenAPI document (``webhooks``), so that docs/api/openapi.json and
``scripts/openapi.py diff`` cover the event shape like a response (BiblioFlow sends it, the receiver reads it)."""

from fastapi import FastAPI, Response

from app.schemas.webhook import EVENT_TYPES, TEST_EVENT, WebhookEvent

_SIGNATURE = (
    "Headers: `X-BiblioFlow-Signature: v1=<hex HMAC-SHA256>` of `<timestamp>.<raw body>` keyed with the webhook "
    "secret, `X-BiblioFlow-Timestamp` (Unix seconds), `X-BiblioFlow-Event-Id`, `X-BiblioFlow-Event`. Reply 2xx "
    "quickly; the response body is ignored. See docs/integrations.md."
)

_DESCRIPTIONS = {
    "paper.created": "A paper (or book) was added to the workspace: upload, metadata-only, Watch Folder, import.",
    "paper.pdf_attached": "A PDF was attached to a paper that had none (e.g. a wishlist entry).",
    "paper.indexed": "The text of the paper's PDF was indexed (keyword search works; embeddings may follow later).",
    "paper.trashed": "The paper was moved to the trash.",
    "paper.restored": "The paper was taken out of the trash.",
    "paper.deleted": "The paper was deleted for good (from the trash, or merged into another paper).",
    "import_job.finished": "An import from the server folder finished (done or failed).",
    TEST_EVENT: "Sent by the test button to one webhook only.",
}


def _register(app: FastAPI, name: str) -> None:
    async def receiver(body: WebhookEvent) -> Response:  # documentation only; never routed
        return Response(status_code=204)

    receiver.__name__ = name.replace(".", "_")
    app.webhooks.post(
        name,
        summary=_DESCRIPTIONS[name],
        description=_SIGNATURE,
        responses={204: {"description": "Any 2xx: delivered"}},
        status_code=204,
    )(receiver)


def register_webhook_docs(app: FastAPI) -> None:
    for name in (*EVENT_TYPES, TEST_EVENT):
        _register(app, name)
