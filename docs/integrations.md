# Integrations: connecting other tools to BiblioFlow

BiblioFlow has no in-process plugins: nobody else's code runs inside the API, the worker or the web app. Other tools
work with BiblioFlow **from the outside**, through the documented interfaces below. The design and its reasons are
in [`specs/plugin-system.md`](../specs/plugin-system.md). Everything on this page is part of the public interface
(see [RELEASING.md](../RELEASING.md#versioning)): it changes only under semver.

| You want to… | Use |
|---|---|
| Read or change papers from a script, a bot, Obsidian, a notebook | The HTTP API `/api/v1` with a **personal access token** ([below](#the-http-api-and-personal-access-tokens), [`docs/api/openapi.json`](api/openapi.json)) |
| Let an AI assistant (Claude, …) search and read your library | The **MCP server** [`mcp/`](../mcp/README.md) |
| React when something happens (new paper, PDF indexed, trashed …) | **Outgoing webhooks** ([below](#outgoing-webhooks)) |
| Drop PDFs in from another program or a scanner | The **Watch Folder**: `data/watch/<workspace-slug>/*.pdf` is picked up, renamed and filed; files that fail go to `data/watch/_rejected/` |
| Follow new papers in a feed reader | The workspace **Atom / RSS feed** `GET /api/v1/workspaces/{id}/feed` |
| Keep a `.bib` / RIS / CSL JSON file up to date for LaTeX, Pandoc, Zotero … | **Auto-export** to `data/exports/<workspace-slug>/` (Settings) or `GET /api/v1/export` |
| Save papers from the browser | The **browser extension** [`extension/`](../extension/) |

## The HTTP API and personal access tokens

- Create a token under Settings > API tokens. Choose only the scopes the tool needs: `read:papers`, `write:papers`,
  `use:ai`. The token is shown once; BiblioFlow keeps only its SHA-256 hash.
- Send it as `Authorization: Bearer bf_pat_...`. Never put it in a URL.
- A token reaches every workspace its user can see (there are no per-workspace tokens yet). For a shared bot, a
  separate user that is a member of only the shared workspace limits what the token can touch.
- Behind Cloudflare Access, the client also sends `CF-Access-Client-Id` / `CF-Access-Client-Secret` of a service
  token (README, "Deployment modes", C).
- Text that comes from papers (titles, abstracts, body text, notes, annotations) is untrusted data. If you pass it to
  an LLM, keep it separate from your instructions (BiblioFlow and its MCP server wrap it in
  `<paper_context>...</paper_context>` and tell the model not to follow instructions inside).

## Outgoing webhooks

A workspace **owner** can register up to 10 https URLs under Settings > Webhooks (or
`/api/v1/workspaces/{id}/webhooks`, session only: a token gets 403, non-owners 404). BiblioFlow then POSTs a small
signed JSON event to each URL when something happens in that workspace. By default no workspace has a webhook and
nothing is sent anywhere.

### Events

| Type | When | `subject_id` |
|---|---|---|
| `paper.created` | A paper or book was added: upload, metadata only, Watch Folder, bibliography import, browser extension | paper |
| `paper.pdf_attached` | A PDF was attached to a paper that had none (a wishlist entry, or a merge that moved the PDF) | paper |
| `paper.indexed` | The PDF's text was indexed; keyword search finds it (embeddings may come later) | paper |
| `paper.trashed` | Moved to the trash | paper |
| `paper.restored` | Taken out of the trash | paper |
| `paper.deleted` | Deleted for good: from the trash, by emptying the trash, or merged into another paper | paper |
| `import_job.finished` | An import from the server folder finished (`done` or `failed`; read it with `GET /api/v1/workspaces/{id}/import-jobs`) | import job |
| `webhook.test` | The Test button, to that webhook only | the webhook |

A webhook subscribes to a list of types (all of them by default). The body is the same for every type:

```json
{
  "id": "1f0c3f1e-6a0e-4d43-9a39-3d1e9a1bd6c2",
  "type": "paper.created",
  "version": "1",
  "occurred_at": "2026-12-15T09:30:12.345Z",
  "workspace_id": "5b0e…",
  "subject_id": "a7c2…"
}
```

The events are **thin on purpose**: no title, authors, text, notes or annotations. The receiver fetches what it
needs with its own token (`GET /api/v1/papers/{subject_id}`), so a webhook never shows more than the token
allows, a leaked secret only lets someone send fake "something changed" pings, and no paper text (which could carry
prompt injection) travels in the event.

Compatibility: receivers **must ignore event types and fields they do not know**; new ones are added in minor
releases. Removing a type or a field, or changing a field's type, is a breaking change: it is announced under
"Breaking" in the changelog and `version` goes up. The event shapes are in the `webhooks` section of
[`docs/api/openapi.json`](api/openapi.json), and CI checks them like API responses.

### Delivery

- `POST` with `Content-Type: application/json` and these headers:
  - `X-BiblioFlow-Signature: v1=<hex>`: HMAC-SHA256 of `<timestamp>.<raw body>` with the webhook secret as the key
  - `X-BiblioFlow-Timestamp`: Unix time in seconds when this attempt was signed
  - `X-BiblioFlow-Event-Id`: the event `id` (the same on every retry: use it to drop duplicates)
  - `X-BiblioFlow-Event`: the event type
- Any 2xx counts as delivered. BiblioFlow waits at most 10 seconds for each read (5 to connect), 20 seconds
  for the whole attempt, and **never reads the response body**; answer at once and do slow work afterwards.
- Redirects are not followed (a 3xx is a failure).
- Timeouts, network errors, 5xx, 408, 425 and 429 are retried, 5 attempts in all, after 10 s, 40 s, 160 s and 640 s.
  Other answers are not retried. Events can arrive out of order.
- After **10 events in a row** that failed (after their retries), the webhook is turned off and Settings shows why.
  Fix the receiver, press Test, and turn it on again (that resets the counter). Test deliveries are never retried and
  never count.
- Settings shows the last 50 attempts per webhook: time, event type, attempt, host, status code and outcome. The body,
  the URL path and the secret are never recorded or logged (paths often carry tokens, so the list shows only
  `https://host/…`).
- Delivery runs in the worker. A slow or broken receiver never delays or fails anything in BiblioFlow itself.

### The secret

The secret (`bfwh_…`) is shown once, when the webhook is created or the secret is rotated. Rotating takes effect
immediately (queued retries are signed with the new one). BiblioFlow needs the original value to sign, so it is stored
in the database as is and is therefore **in your backups**: after restoring a backup on another machine, or if a backup
may have leaked, rotate the secrets.

### Verifying in the receiver

[`docs/examples/webhook_receiver.py`](examples/webhook_receiver.py) is a complete receiver using only the Python
standard library. The check itself:

```python
import hashlib, hmac, time

def verify(secret: str, timestamp: str, body: bytes, signature: str) -> bool:
    try:
        if abs(time.time() - int(timestamp)) > 300:  # refuse replays older than 5 minutes
            return False
    except ValueError:
        return False
    expected = "v1=" + hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), signature.encode())
```

Compute it over the **raw** body bytes as received (not re-serialized JSON) and compare in constant time (as bytes:
`compare_digest` raises on a `str` with non-ASCII characters).

### Destinations and the network

- `https://` only, with a valid certificate; no user name or password in the URL; port 443.
- The address is checked when the webhook is saved and again at every delivery, when connecting (so a DNS change
  cannot point it inside): private, loopback, link-local (including the cloud metadata address `169.254.169.254`),
  CGNAT and other non-public addresses are refused.
- To deliver to a service in your own network (n8n, Node-RED, a lab bot), the **administrator** lists its host
  name or network in `.env`, for example `WEBHOOK_ALLOWED_PRIVATE_HOSTS=n8n.lab.example,10.20.0.0/16`, and restarts
  the API and the worker. Listed hosts may use any port; https is still required. Loopback and link-local addresses
  are never allowed, even when listed. Workspace owners cannot change this list. Alternatively, publish the receiver
  through Cloudflare Tunnel or Tailscale Funnel and use that https name.
