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
| Fill in bibliographic fields from another source (a lab database, DBLP, INSPIRE …) | A **metadata plugin**: a container the administrator adds ([below](#metadata-plugins)) |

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

## Metadata plugins

A metadata plugin is a small HTTP service in **its own container** that BiblioFlow asks about new papers. It can fill
in bibliographic fields that arXiv, Crossref and Semantic Scholar left empty, from any source you choose (a lab
database, DBLP, INSPIRE, CiNii …). The **administrator** adds plugins with a compose override file and
`METADATA_PLUGINS` in `.env`; workspace owners cannot add, choose or turn them off, and they apply to every
workspace. By default `METADATA_PLUGINS` is empty: no plugin is asked and nothing is sent. The design is in
[`specs/plugin-stage2-metadata.md`](../specs/plugin-stage2-metadata.md). BiblioFlow does not ship plugins of its own.

### What it does

- When a paper or book is **added** (the same moments as the `paper.created` webhook event), the worker asks the
  plugins once, in the background. Adding the paper never waits for a plugin, and `GET /api/v1/papers/lookup` does
  not use plugins.
- It fills **only empty fields**: `doi`, `arxiv_id`, `year`, `venue`, `publisher`, `abstract`, and `authors` when
  there are none. A field with a value is **never overwritten**, whether the value came from the default lookup, from
  the user, or from another plugin. The title, identifier, citekey, item type, file path, tags, notes and status
  never change. A BibTeX entry BiblioFlow generated is rebuilt from the filled fields; one imported from a
  bibliography file is kept.
- Priority is the order in `METADATA_PLUGINS`: for each field, the first plugin that answered wins; later plugins
  fill only what is still empty.
- An answer is used only when it is about the same work: the same DOI or arXiv ID, or, for a title query, a nearly
  identical title and a year at most one apart. Otherwise it is ignored.
- If the user edits the paper while a plugin is being asked, the edit wins: a field filled meanwhile is skipped, and
  if the DOI, arXiv ID or title changed, the answers are dropped. Papers in the trash or deleted are left alone.
- Nothing is filled later for papers added before the plugin was configured, or for papers that are restored from
  the trash.

### What is sent

- To each plugin, for a new paper: **one** of its DOI, its arXiv ID, or its title (the first 300 characters, only if it
  has at least 4 words of 3 or more letters), in that order of preference. This is the same kind of data the default
  lookup sends to arXiv, Crossref and Semantic Scholar. If the plugin calls a service on the internet, that service
  receives it too. Titles of private documents are sent as well; there is no per-workspace switch.
- Never sent: the workspace, the user, the paper's id, tags, notes, the internal identifier, any token, cookie,
  password or API key of BiblioFlow, or `CROSSREF_MAILTO`.

### The protocol (version `1`)

The plugin answers two requests. The JSON Schema of both bodies is
[`docs/api/plugin-protocol.json`](api/plugin-protocol.json); CI checks it like the API.

- `GET /healthz`: 200 when the plugin is up (for the container's health check; BiblioFlow does not call it).
- `POST /resolve` with `Content-Type: application/json`:

  ```json
  {"version": "1", "query": "10.1145/3651890", "kind": "doi", "limit": 1}
  ```

  `kind` is `doi`, `arxiv` or `title`. Headers: `User-Agent: BiblioFlow-Plugin/<version>` and
  `X-BiblioFlow-Request-Id` (a random id per request, for your logs; not the paper's id). There is no
  authentication: the network is the boundary (below).
- Answer `200` with `Content-Type: application/json`:

  ```json
  {
    "results": [
      {
        "title": "An Example Paper Title",
        "doi": "10.1145/3651890",
        "authors": [{"family": "Example", "given": "Ada"}],
        "year": 2024,
        "venue": "Proceedings of an Example Conference",
        "publisher": "Example Publisher"
      }
    ]
  }
  ```

  `results` is required and `[]` means "not found". Only the first result is used; its `title` is required, the
  other fields (`doi`, `arxiv_id`, `authors`, `year`, `venue`, `abstract`, `publisher`) are optional. Other
  properties (`query`, `kind`, `bibtex`, `source` …) are ignored, so the output of BiblioFlow's own lookup is accepted
  as is. The answer is checked like user input (lengths as in `PATCH /papers/{id}`, no control characters); a bad
  answer is ignored as a whole.
- `/resolve` must only read (no side effects) and must accept the same request more than once: BiblioFlow may ask
  again after a failure. Ignore request properties you do not know; new ones are added in minor releases. A breaking
  change of the protocol is announced under "Breaking" in the changelog and `version` goes up.

### Timeouts, retries and pausing

- Each request: 2 seconds to connect, 5 seconds per read, **8 seconds in all**, and at most 256 KiB of answer.
  Redirects are not followed.
- Timeouts, network errors, 5xx, 408, 425 and 429 are retried: the whole round (all plugins, to keep the priority)
  runs at most 3 times, 30 s and 120 s apart. On the last try, the answers of the plugins that did respond are used.
  Other status codes, invalid answers and answers about another work are not retried.
- After **5 failures in a row**, a plugin is not asked for **5 minutes** (counted in Valkey; a success resets the
  count). This keeps a broken plugin from holding the worker during a large import. To stop a plugin for longer,
  remove it from `METADATA_PLUGINS` and restart the API and the worker (`docker compose up -d`).
- Plugins run in the same worker as PDF indexing, embeddings and webhook delivery. A slow plugin (up to 8 seconds
  per paper) slows those down during large imports.
- Papers that were not filled (Valkey was down, or every try failed) are not picked up again later.
- The worker logs the plugin name, the paper id, the outcome, the status code, the time taken and the names of the
  filled fields; never the query, the values, or the path of the plugin URL.

### Adding a plugin

1. Put the plugin in an override file next to `docker-compose.yml`, for example `compose.override.yml` (compose reads
   it automatically) or a file you pass with `-f`:

   ```yaml
   services:
     biblioflow-plugin-labdb:
       image: registry.example.com/labdb-resolver@sha256:<digest>
       container_name: ${BF_INSTANCE:-biblioflow}-plugin-labdb
       env_file: plugins/labdb.env          # this plugin's own settings only; never BiblioFlow's .env
       user: "1000:1000"
       read_only: true
       tmpfs: [/tmp]
       cap_drop: [ALL]
       security_opt: [no-new-privileges:true]
       mem_limit: 256m
       cpus: 0.5
       networks: [biblioflow-plugins]       # add biblioflow-plugins-egress if it must reach the internet
       logging:
         driver: json-file
         options: {max-size: "10m", max-file: "5"}
       restart: unless-stopped
   ```

   The `logging` block is written out because YAML anchors (`*logging`) do not reach across files.
2. Add it to `.env`, for example `METADATA_PLUGINS=labdb=http://biblioflow-plugin-labdb:8080`: up to 4 `name=url`
   pairs separated by commas, in priority order. The name is a lowercase letter followed by up to 31 lowercase
   letters, digits or hyphens (it appears in logs). The URL is `http` or `https`, with a host and no user name,
   password, query or fragment.
3. `docker compose up -d`. A malformed `METADATA_PLUGINS` stops the API and the worker from starting, with an error
   that names the problem (not the value).

### The network and SSRF

- The plugin network `biblioflow-plugins` is internal (no internet) and, of BiblioFlow's containers, **only the
  worker** is on it. The worker listens on no port, so a plugin cannot reach the API, the web app, the gateway, the
  database, Valkey or the embedder. Do not put a plugin on `biblioflow-edge` (the API is there, and it trusts
  forwarded client addresses) or on `biblioflow-internal` (the database and Valkey).
- A plugin that must reach the internet also joins a network of its own, defined in the override file:

  ```yaml
  networks:
    biblioflow-plugins-egress:
      name: ${BF_INSTANCE:-biblioflow}-plugins-egress
      driver: bridge
  ```

  From there it can also reach your host and LAN: BiblioFlow's own SSRF checks do not apply to what the plugin
  does. Only run plugins whose code you trust.
- BiblioFlow sends requests only to the URLs in `METADATA_PLUGINS`; users and plugin answers cannot change where it
  connects, and the query never becomes part of a URL. Loopback and link-local IP addresses (including
  `169.254.169.254`) are refused at startup, proxy environment variables are ignored, and redirects are not
  followed.
- An `https` plugin URL needs a certificate from a **public CA** that matches the host name. A self-signed
  certificate or a lab's private CA is refused, and `SSL_CERT_FILE` / `SSL_CERT_DIR` are ignored (proxy and other
  environment variables are off for plugin calls). The worker then logs `the TLS certificate was not trusted` for
  that plugin, and each paper is retried and finally left as it is. On the plugin network, which has no internet
  access and only the worker on it, use an `http` URL to the plugin container; if the plugin talks to a lab server
  with a private CA, give that CA to the plugin, not to BiblioFlow.
- **Pin the image by digest** (`image: …@sha256:…`), not by a tag that can move, and update it deliberately, the way
  BiblioFlow pins its own images.
- The plugin's own API keys go in its own env file (`plugins/<name>.env`, kept out of git), never in BiblioFlow's
  `.env`: that file is loaded into the API and the worker. No BiblioFlow credential (tokens, the database or Valkey
  password, the JWT key, LLM or embedding keys, webhook secrets) is given to a plugin, and a plugin cannot write to
  BiblioFlow; it only answers.
