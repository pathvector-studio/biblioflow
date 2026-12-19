# Metadata Enrichment Plugin Example (Outgoing Webhook Receiver)

A minimal, standard-library-only example of an external metadata enrichment plugin for BiblioFlow's **stage 1 outgoing webhooks** (`specs/plugin-system.md`, `docs/integrations.md`).

It runs in its own container (or process) completely outside BiblioFlow:

1. Receives signed `POST /webhook` (or `POST /`) deliveries from BiblioFlow.
2. Verifies `X-BiblioFlow-Signature` (HMAC-SHA256 over `<timestamp>.<raw body>`) and `X-BiblioFlow-Timestamp` (±300 s replay window).
3. Deduplicates retries by `event.id` in a local SQLite database and replies immediately (`202` when queued, `204` when duplicate or ignored) so BiblioFlow's 10 s / 20 s delivery budget is never blocked.
4. In a background worker, fetches the paper from `GET /api/v1/papers/{subject_id}` with a Personal Access Token (PAT), looks up missing bibliographic fields from a local JSON map (`enrichment-map.example.json`), and sends a minimal **fill-missing-only** `PATCH /api/v1/papers/{subject_id}` (skipped if nothing is missing).

> **Note:** This example uses stage 1 outgoing webhooks (asynchronous post-processing via `PATCH /api/v1/papers/{id}`). It does not implement the stage 2 metadata plugin protocol (`POST /resolve`, configured by the administrator with `METADATA_PLUGINS`; see "Metadata plugins" in `docs/integrations.md` and `specs/plugin-stage2-metadata.md`).

## Files

- `plugin.py` — Webhook receiver, HMAC verification, SQLite idempotency store, background enrichment worker, and BiblioFlow API client (Python 3.12 standard library only).
- `enrichment-map.example.json` — Local identifier-to-metadata mapping used in place of an external lookup service (replace or extend `lookup_enrichment` for an internal lab catalog, DBLP, INSPIRE, CiNii, etc.).
- `Dockerfile` — Non-root `python:3.12-slim` image with no third-party dependencies.
- `compose.example.yml` — Standalone Docker Compose fragment isolated from BiblioFlow's internal network and `.env`.
- `test_plugin.py` — Local `unittest` suite covering signature verification, idempotency, invalid inputs, and loopback end-to-end delivery.

## Prerequisites

1. **HTTPS endpoint in front of this container**: BiblioFlow only delivers outgoing webhooks to `https://` URLs with valid TLS certificates, and refuses loopback and link-local addresses. Terminate TLS with a reverse proxy (e.g. Caddy / nginx), Cloudflare Tunnel, or Tailscale Funnel forwarding to `127.0.0.1:8080`.
   - If the HTTPS receiver is on a private LAN address, the BiblioFlow administrator must also list its hostname or CIDR in `WEBHOOK_ALLOWED_PRIVATE_HOSTS` in BiblioFlow's `.env` and restart the API and worker.
2. **BiblioFlow Personal Access Token (PAT)**: Create a token under **Settings > API tokens** with `read:papers` and `write:papers` scopes.
   - Because PATs reach every workspace their user can access, create a dedicated bot user that belongs only to the target shared workspace when running a lab-wide plugin (`docs/integrations.md`).
3. **Workspace webhook**: As workspace owner, register the receiver's `https://` URL under **Settings > Webhooks**, subscribe to `paper.created` (and optionally `paper.pdf_attached`), and copy the signing secret (`bfwh_...`) shown once on creation.

## Configuration

| Variable | Required | Default | Description |
|---|---|---|---|
| `BIBLIOFLOW_WEBHOOK_SECRET` | Yes | — | Webhook signing secret (`bfwh_...`) from Settings > Webhooks |
| `BIBLIOFLOW_PAT` | Yes | — | Personal Access Token (`bf_pat_...`) with `read:papers` and `write:papers` |
| `BIBLIOFLOW_API_URL` | Yes | — | Base URL of BiblioFlow (e.g. `https://papers.example.com`) |
| `PLUGIN_EVENTS` | No | `paper.created` | Comma-separated event types to enrich (other types are acknowledged with `204` and ignored) |
| `PLUGIN_HOST` | No | `0.0.0.0` | Listen address inside the container |
| `PLUGIN_PORT` | No | `8080` | Listen port |
| `STATE_DB_PATH` | No | `/tmp/metadata-plugin-state.db` | SQLite file path for processed event IDs |
| `ENRICHMENT_MAP_PATH` | No | *(empty)* | Path to local JSON mapping (`doi` / `arxiv_id` / `identifier` -> fields) |

## Running with Docker Compose

From `docs/examples/metadata-enrichment-plugin/`:

```sh
# Store secrets in a private (0600) env file outside the repository, e.g. ~/.config/biblioflow/metadata-plugin.env:
#   BIBLIOFLOW_WEBHOOK_SECRET=bfwh_...
#   BIBLIOFLOW_PAT=bf_pat_...
#   BIBLIOFLOW_API_URL=https://papers.example.com

docker compose -f compose.example.yml --env-file ~/.config/biblioflow/metadata-plugin.env up -d --build
```

Check health:

```sh
curl -fsS http://127.0.0.1:8080/healthz
```

## Running locally without Docker

```sh
BIBLIOFLOW_WEBHOOK_SECRET=bfwh_... \
BIBLIOFLOW_PAT=bf_pat_... \
BIBLIOFLOW_API_URL=https://papers.example.com \
ENRICHMENT_MAP_PATH=docs/examples/metadata-enrichment-plugin/enrichment-map.example.json \
python3 docs/examples/metadata-enrichment-plugin/plugin.py
```

## Running tests locally

No external network or third-party packages are required:

```sh
python3 -m unittest discover -s docs/examples/metadata-enrichment-plugin -v
```

## Idempotency and Compatibility

- **Event deduplication**: Every claimed `event.id` is stored in SQLite (`processed_events`). Retries with the same `event.id` return `204` immediately without calling BiblioFlow's API again, even across container restarts (when `STATE_DB_PATH` is on a persistent volume).
- **Fill-missing-only `PATCH`**: Even if a second event arrives for the same paper with a new `event.id`, `compute_enrichment_patch` only fills missing fields (`year`, `venue`, `publisher`, `abstract`, `authors`) or adds new tags, and skips `PATCH` entirely when nothing is missing.
- **Forward compatibility**: Unknown event types (including `webhook.test`) and unknown JSON properties are ignored, as required by `docs/integrations.md`.

## Security Boundaries

- Never connect this container to `biblioflow-internal` (PostgreSQL / Valkey) and never mount BiblioFlow's `.env` or `data/` volumes.
- `BiblioFlowClient` refuses HTTP redirects so the `Authorization: Bearer` header is never forwarded to another host.
- Neither `BIBLIOFLOW_WEBHOOK_SECRET` nor `BIBLIOFLOW_PAT` is logged.
- Paper metadata fetched from BiblioFlow is untrusted data; if you extend this example to call an LLM, wrap paper-derived text in `<paper_context>...</paper_context>` and instruct the model not to follow instructions inside it.

## Verification Scope

- **Verified locally**: HMAC-SHA256 signature verification (valid, tampered, expired/future timestamp, non-ASCII), invalid input rejection (`400`/`401`/`404`/`413`), SQLite event deduplication across retries and restarts, fill-missing-only `PATCH` idempotency, and loopback signed delivery to a mock BiblioFlow HTTP server.
- **Not verified here**: Live end-to-end delivery from a running BiblioFlow worker over real `https://` to a deployed container behind a TLS reverse proxy / tunnel.
