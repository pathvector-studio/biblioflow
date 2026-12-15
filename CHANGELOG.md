# Changelog

All notable changes to BiblioFlow are written here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/) as defined for BiblioFlow in [RELEASING.md](RELEASING.md#versioning).

Each pull request adds its lines under `[Unreleased]` (CI checks it; see RELEASING.md). Sections: Added, Changed, Deprecated, Removed, Fixed, Security, and **Upgrade notes** for anything an operator has to do (new `.env` keys, manual steps).

## [Unreleased]

### Added
- Handwriting annotations: editors can toggle Draw mode in the PDF viewer to sketch freehand ink strokes directly on PDF pages with selectable pen colors and stroke widths (mouse, touch, and stylus via Pointer Events), view them zoomed with the PDF, edit comments/colors or delete them with the same permissions as other annotations, and export them as `*[Handwriting]*` / `*[手書き]*` (`position.ink` SVG paths on `kind: "area"` with strict SVG path validation and no database migration).
- EPUB attachments: editors can upload `.epub` files to attach to any item (validated with Python's standard library against broken archives, DTD/entity expansion, and ZIP path traversal, extracting Dublin Core title, authors and ISBN) and members can view the metadata and download the `.epub` as an attachment (`GET`/`POST /api/v1/papers/{id}/epubs`, `GET .../epubs/{epub_id}/download`, `DELETE .../epubs/{epub_id}`).
- Thesis and book chapter item types (`chapter`, `phdthesis`, `mastersthesis`, alongside default `paper`): detected automatically on BibTeX / RIS / CSL JSON / Zotero RDF import and Crossref lookup (`book-chapter`, `dissertation`), editable in the Bibliography tab and manual add form, displayed as badges in the library list and paper header, and exported with matching types in BibTeX (`@incollection`/`@phdthesis`/`@mastersthesis`), RIS (`CHAP`/`THES`), CSL JSON (`chapter`/`thesis`), and formatted CSL bibliographies without requiring a database migration.
- Web page snapshots: editors can explicitly fetch a web page's HTML by URL (with SSRF checks on private IPs, localhost and redirects, HTML-only content-type check, 5 MiB size cap and 30 s timeout) and attach it to any item to read later in a sandboxed viewer (`GET`/`POST /api/v1/papers/{id}/snapshots`, `GET .../snapshots/{snapshot_id}/content`, `DELETE .../snapshots/{snapshot_id}`). Nothing is fetched automatically or periodically.
- Retraction & correction warnings: editors can explicitly check a paper with a DOI against Crossref (`updated-by`, including Retraction Watch records, and `relation.is-retracted-by`) to record retractions, expressions of concern, or corrections and display warning badges in the library list and paper header; false positives can be manually dismissed and restored. Nothing is queried automatically. The API is `POST /api/v1/papers/{id}/retraction-check`, `POST /api/v1/papers/{id}/retraction-dismiss`, and `DELETE /api/v1/papers/{id}/retraction-dismiss` (`write:papers`).
- The HTTP API is published as an OpenAPI file, `docs/api/openapi.json`, attached to each release from this one on. CI checks every change against the previous release and stops changes that would break existing scripts, MCP setups or the browser extension unless they are announced under Breaking here.
- Duplicate papers: the library's new Duplicates tab lists papers in a workspace that share a DOI, arXiv ID or PDF, or have the same title and year. Editors choose the paper to keep and merge the other into it after a confirmation: its PDF, annotations, tags, collections, notes, reading status, missing bibliographic fields and AI conversations move over, and it is deleted. Nothing is merged automatically. The API is `GET /api/v1/papers/duplicates` and `POST /api/v1/papers/merge` (`write:papers`).
- Open-access PDFs: a paper without a PDF that has a DOI (for example a wishlist entry) gets a "Find an open-access PDF" button. BiblioFlow asks Unpaywall where a free copy is published, downloads the first PDF it can get (up to 3 locations, the usual upload size limit and SSRF checks) and attaches it; otherwise it says why (not open access, unknown DOI, download refused, ...). Off by default: set `OA_PDF_FETCH_ENABLED=true` and `UNPAYWALL_EMAIL` (Unpaywall requires a contact address with each request). The API is `POST /api/v1/papers/{id}/open-access-pdf` (`write:papers`) and `GET /api/v1/papers/open-access/status`.
- Export annotations to the note: the Annotations tab of a paper has an "Export to note" button (editors) that shows the paper's highlights, areas and comments as Markdown in page order, optionally only your own, and adds it to the end of the note after you confirm. The existing note is never replaced. The API is `GET /api/v1/papers/{id}/annotations/export` (preview) and `POST /api/v1/papers/{id}/annotations/export-to-notes` (`write:papers`).
- Underline annotations: when selecting text in the PDF viewer, editors can now choose Underline alongside Highlight; underlines appear as colored bottom lines on the PDF, are marked distinctly in the Annotations tab, and export with `*[Underline]*` / `*[下線]*` when exporting annotations to the note (`kind: "underline"` in the annotations API).
- Trash: deleting a paper now moves it to the trash instead of removing it. Its PDF, annotations, tags, collections, notes and AI conversations are kept, and it no longer shows up in the list, search, exports or duplicate detection. The library's new Trash tab lets editors restore a paper or delete it permanently, or empty the trash, each after a confirmation (nothing is deleted automatically). Adding a paper whose identifier is in the trash answers 409 `paper_in_trash`. The API is `GET`/`DELETE /api/v1/papers/trash`, `POST /api/v1/papers/{id}/restore` and `DELETE /api/v1/papers/{id}/permanent`.
- Saved searches: editors can save the library's current filters (text, reading status, year, tag, collection) under a name; everyone in the workspace sees them under the collections and re-runs one with a click. The API is `GET`/`POST /api/v1/workspaces/{id}/saved-searches` and `DELETE /api/v1/workspaces/{id}/saved-searches/{saved_search_id}` (`write:papers` to change); pass the saved fields to `GET /api/v1/papers/light` to re-run one from a script.
- Related papers: a paper's new Related tab lists the papers linked to it. Editors find papers of the same workspace by title, author or identifier and link them, or remove a link; a link shows on both papers. Papers in the trash are hidden and their links come back when they are restored; merging duplicates keeps the links. The API is `GET /api/v1/papers/{id}/related` and `PUT`/`DELETE /api/v1/papers/{id}/related/{other_id}` (`write:papers` to change).
- Books by ISBN: the Add page registers a book from its ISBN, title, authors, year and publisher; it then works like any paper (list with a "Book" badge, ISBN search, tags, collections, notes, `@book` / RIS `BOOK` / CSL `book` exports). Fetching the details from Open Library is off by default (`BOOK_LOOKUP_ENABLED=true` to enable; only the ISBN is sent, when you press the button). The API is `POST /api/v1/books`, `POST /api/v1/books/lookup` and `GET /api/v1/books/lookup/status`.
- Workspace RSS / Atom feeds: `GET /api/v1/workspaces/{id}/feed` (`format=atom|rss`, `limit=1..100`) returns recently added non-trashed papers in the workspace using the existing session cookie or `read:papers` PAT (`Authorization: Bearer`, never in URL query parameters), with a link in the library toolbar.
- Outgoing webhooks (first stage of `specs/plugin-system.md`): a workspace owner can register up to 10 https URLs under Settings > Webhooks, choose the events (`paper.created`, `paper.pdf_attached`, `paper.indexed`, `paper.trashed`, `paper.restored`, `paper.deleted`, `import_job.finished`), send a test, rotate the secret and see the last 50 delivery attempts. Each event is a small JSON with ids only (no titles, authors or text), signed with HMAC-SHA256 (`X-BiblioFlow-Signature`, `X-BiblioFlow-Timestamp`). The worker delivers it with retries (5 attempts) and turns a webhook off after 10 failed events in a row; private and internal addresses are refused unless the administrator allows them. Nothing is sent unless a webhook is registered. The API is `/api/v1/workspaces/{id}/webhooks` (owner, session only); `docs/integrations.md` documents the events, the signature with a receiver example, and every other way to connect tools to BiblioFlow.
- Plugin system design (`specs/plugin-system.md`, design only, no behaviour change yet): extensions run outside BiblioFlow, starting with signed workspace webhooks that carry only IDs, and adding metadata sources later as isolated containers; open questions are listed for the maintainer.
- A checklist of what remains for 1.0 (`specs/v1-remaining.md`, documentation only): proven daily use, a real restore and outside users (criterion 5), and the Chrome Web Store, Firefox Add-ons and PyPI releases (criterion 6), with what the maintainer must do and what can be prepared in the repository.
- New `SUPPORT.md`: community support, sponsorship, and paid fixed-scope setup help for labs and small teams (install, initial configuration, library import, handover; no ongoing operations or hosting). The README Sponsoring section links to it.

### Changed
- Recorded the pre-publish inspection of `biblioflow-mcp` (0.4.0) in `specs/v1-remaining.md` (6-1): `uv build` and `scripts/check-mcp-dist.py` passed, sdist/wheel contents and `publish-mcp.yml` (manual trigger, minimal permissions, SHA-pinned actions) verified with no issues (documentation only, no behaviour change).
- Synced client distribution documentation (`specs/dist-clients.md` and `mcp/README.md`) with the current pre-release state so `specs/dist-clients.md` reflects the merged #134 preparations and `mcp/README.md` uses the working `git+` `uvx`/`pipx` install commands (matching `README.md`) until `biblioflow-mcp` is published to PyPI.
- Synced remaining project documentation (`AGENTS.md` 6.1, `specs/security-baseline.md`, and `specs/community.md`) with the current repository state (roadmap D completion except plugin implementation pending maintainer decisions on `specs/plugin-system.md`, and verified requirement checklists).
- Recorded the Firefox `web-ext lint` result for the browser extension after declaring `data_collection_permissions` (0 errors, 2 warnings caused by `strict_min_version` 128; documentation only, no behaviour change).
- The roadmap (`specs/roadmap.md`) marks the track D items (Zotero feature gaps) as done, with the pull request for each; a plugin mechanism is the only one left.
- Strengthened backend test coverage for roadmap D features (trash/restore, saved searches, RSS/Atom feeds, web snapshots, EPUB attachments, handwriting/underline annotations and note export, open-access PDF fetch, retraction warnings, books by ISBN, related papers) and SSRF defenses, covering editor/viewer/PAT permission boundaries, cross-workspace/cross-paper isolation, trash exclusion, rate limits, and input/redirect bypass edge cases.
- Phones (about 375px wide): the header shows icon-only navigation, the library folds collections and saved searches behind a button and shows year, PDF and reading status under each title, and a paper shows either the PDF or the notes/AI panel with a switch in its header. Wider screens look the same as before.
- The backend now uses pypdf 7 and bibtexparser 2 (both MIT). The BibTeX import reads the same files as before (`@string`, `#` concatenation, month abbreviations, LaTeX accents).
- Prepared `biblioflow-mcp` (PyPI metadata, bundled `LICENSE`, standalone `README.md`, CI wheel/sdist build & smoke check, manual-only OIDC publish workflow) and the browser extension (16/48/96/128 icons, `homepage_url`, Firefox `data_collection_permissions`, store listing/privacy/reviewer drafts, and `-rc.N` zip version handling) for store and PyPI distribution.

### Fixed
- `scripts/restore.sh --check` now verifies EPUB (`library/epubs/{paper_id}/*.epub` + `.meta.json`) and web snapshot (`library/snapshots/{paper_id}/*.html` + `.meta.json`) attachment pairs and counts against `MANIFEST` (`epub_files`, `snapshot_files` recorded by `scripts/backup.sh`, optional for legacy snapshots) in addition to database-referenced PDFs.
- `scripts/backup.sh` now appends a sequential `-NN` suffix when multiple snapshots are taken in the same UTC second instead of failing with `snapshot already exists`, while keeping the `YYYYMMDDTHHMMSSZ` name for non-colliding snapshots and reading/retaining existing snapshots; `scripts/upgrade-test.sh` also separates the pre-upgrade and deploy backup directories so upgrades from earlier releases cannot collide.
- `scripts/deploy.sh` now compares the database migration revision before and after deploy and instructs operators to restore the pre-deploy backup (`scripts/restore.sh --yes`) when a migration ran (also documented in `RELEASING.md`); open-access PDF fetch and retraction checks now release the database connection before external network requests; duplicate merge now rejects papers moved to the trash concurrently; and migration `0012` downgrade converts `underline` annotations to `highlight` before narrowing the enum.
- When a deploy fails, the restore command `scripts/deploy.sh` prints now names the backup that deploy just took, including a same-second `-NN` snapshot; before, it could name an older snapshot from the same second.
- Formatted bibliographies are about four times faster (1,000 papers in APA: about 2 s instead of 8 s), and a record without a type is reported as an error again instead of printing "(n.d.).". An import file that hits the parser's time limit now gets the "took too long" error instead of a server error (500).

### Security
- Removed an overlapping Unicode range in the CSL CJK name regex (CodeQL `py/overly-large-range`) and stabilized third-party image scan SARIF categories without image tags so tag updates replace previous code scanning analyses instead of leaving stale alerts.
- Image scan results for BiblioFlow's own images (api, frontend, gateway) are now uploaded to code scanning; the upload step was always skipped before. The high/critical gate was already enforced.

### Upgrade notes
- New optional `.env` keys, all off by default: `OA_PDF_FETCH_ENABLED` (default `false`), `UNPAYWALL_EMAIL` (default empty) and `BOOK_LOOKUP_ENABLED` (default `false`). An existing `.env` without them works unchanged and BiblioFlow sends nothing new outside. With `OA_PDF_FETCH_ENABLED=true` and a valid `UNPAYWALL_EMAIL` (both are needed; otherwise the feature stays off and the API still starts), pressing "Find an open-access PDF" sends the paper's DOI and that e-mail address to `api.unpaywall.org`, then downloads the PDF from the publisher or repository it names. With `BOOK_LOOKUP_ENABLED=true`, pressing the Open Library button sends only the ISBN to `openlibrary.org`. See `.env.example`.
- New optional `.env` key `WEBHOOK_ALLOWED_PRIVATE_HOSTS` (default empty: webhooks go only to public https addresses). List host names or CIDRs (comma separated) to let webhooks reach receivers inside your network; loopback and link-local addresses are never allowed. Webhook secrets are stored in the database and so are in backups: rotate them after restoring a backup elsewhere.
- Database migrations `0010` to `0016` (trash, saved searches, underline annotations, retraction warnings, books, related papers, webhooks) run automatically when the API starts; there is nothing to run by hand. Going back to 0.4.0 after they ran needs the backup taken before the update: when a deploy fails after a migration, `scripts/deploy.sh` now says so and prints the restore steps (check out the previous commit, `docker compose up -d --no-start`, `scripts/restore.sh --yes <backup>`, start the stack) instead of suggesting `scripts/deploy.sh <previous commit>`, which would fail with "Can't locate revision".
- EPUB attachments and web page snapshots are stored in two new folders inside the library, `data/library/epubs/` and `data/library/snapshots/`, created when first used. No new directory or `.env` key is needed, and `scripts/backup.sh` copies them with the rest of `data/library`. Tools that read the library folder (Obsidian, scripts) see these folders next to the year folders.
- The gateway's `deploy/Caddyfile` gains an upload limit for EPUB attachments (`MAX_UPLOAD_MB`, as for PDFs). It is part of the update; if you keep your own copy of the Caddyfile, add the `/api/v1/papers/*/epubs` rule.

## [0.4.0] - 2026-12-10

### Added
- Select text in the PDF viewer and press Translate to read it in your language next to the PDF (`POST /api/v1/papers/{id}/translate`). It uses the AI settings of the chat, sends only the selection and up to 1,000 characters around it from the same page, and stores nothing; editors can add the translation to the paper's notes.
- Bibliography in a citation style: Export > "Bibliography (citation style)" turns the current filters (or the papers you ticked) into a reference list in APA 7th, IEEE, Chicago (author-date), Nature, Vancouver or ACM style, in English or Japanese, to copy with formatting into Word / Google Docs or to save as `.html` / `.txt`; a paper's Bibliography tab shows its own citation. The API is `GET /api/v1/bibliography` (and `/bibliography/styles`) with a `read:papers` token, and MCP gets a `format_bibliography` tool.
- Optional update notice: with `UPDATE_CHECK=true` the worker asks GitHub once a day for the latest release, and administrators see under Settings > Updates when a newer version exists and whether it contains security fixes (`GET /api/v1/system/update-status`, admin and session only). Off by default; nothing identifying is sent.

### Changed
- The README starts with what BiblioFlow does, a three-line quick start and screenshots, and the export / import instructions have their own section. New `CONTRIBUTING.md`, issue forms (bug, feature) and a pull request template; questions go to GitHub Discussions.

### Fixed
- Importing a Zotero RDF export from Zotero 7 or later now brings the PDFs along and keeps the articles' DOIs. Before, such an export came in without any PDF and with internal `BF-` identifiers instead of DOIs (found with a real Zotero 10 export; the BibTeX export was not affected).

### Security
- The gateway image is now built from `gateway/Dockerfile`: the pinned Caddy 2.11.9 image plus Alpine's security updates, which fix a critical zlib issue (CVE-2026-4738) and high OpenSSL issues in the stock image. cloudflared is updated to 2026.12.0 and Tailscale to v1.106.4 (optional profiles).
- A URL on a look-alike host (such as `evilsciencedirect.com`) is no longer read as a ScienceDirect link when looking up a paper's identifier (found by code scanning; nothing was fetched from such hosts).
- The API, worker and frontend images install the base system's security updates when they are built, and the frontend image no longer contains npm (it is not used at runtime). Every pull request and a weekly run now scan the images and the code for known vulnerabilities.
- CI checks that the browser extension still has no dependencies and that its Chrome and Firefox packages contain only the extension's own files.

### Upgrade notes
- New optional `.env` key `UPDATE_CHECK` (default `false`). Add it to your `.env` only if you want the update notice.

## [0.3.0] - 2026-11-12

### Added
- Import references from a BibTeX, RIS (Mendeley Reference Manager included), CSL JSON or Zotero RDF file (up to 4 MiB) on the Add screen, or with `POST /api/v1/imports/preview` and `POST /api/v1/imports`: a preview of new, already-present and unreadable records, then wishlist papers with their tags, collections (Zotero nesting kept) and notes. Existing papers are never overwritten, and importing a file twice adds nothing. Nothing is fetched from the internet.
- Export the library (or any filtered view: workspace, collection, tag, status, year, search) as BibTeX, RIS or CSL JSON from the library screen, or with `GET /api/v1/export?format=bibtex|ris|csljson` and a token with `read:papers`. BibTeX citekeys match the ones shown in the app and are unique within the file.
- Browser extension (`extension/`, Chrome and Firefox): save the paper you are reading with one click. It uses your own browser session to fetch the PDF and sends it with its DOI / arXiv ID to your server with an API token; if the PDF is not available, the paper goes to your wishlist. It reads a page only when you press the button. See the README's "Browser extension" section.
- `read_pages` and `get_paper` (MCP) and the chunks and paper detail APIs return the PDF's SHA-256, so citations can be pinned to the exact file.
- AI chat settings (`LLM_PROVIDER`, default `none` = off; `LLM_MODEL`, `LLM_API_KEY`, `LLM_API_BASE`, daily limits) and `GET /api/v1/chat/status`. Nothing is sent to a model until you choose a provider. The README's "AI chat and figure explanations" section lists the provider settings and exactly what is sent.
- Stored AI conversations: `GET /api/v1/chat/conversations`, `GET /api/v1/chat/conversations/{id}` and `DELETE`. Only the author can read a conversation; it is deleted after `CHAT_RETENTION_DAYS` (default 90, `0` keeps it forever).
- `POST /api/v1/chat`: ask one paper a question and get a streamed answer (server-sent events) with citations that point at the page and position in the PDF. API tokens need the new `use:ai` scope; there are per-minute, per-day and concurrency limits.
- `POST /api/v1/chat` without `paper_id` asks the whole library (hybrid search over every workspace you belong to, or one with `workspace_id`); citations carry the paper they come from. Library-wide conversations are listed with the others (`paper_id` is null).
- `POST /api/v1/papers/{id}/explain-region`: send a rectangle cut from a PDF page (figure, equation, table) to a vision model and get a streamed explanation in the context of that page. The image is checked and re-encoded on the server (PNG/JPEG up to 1.5 MiB, long side scaled to 2048 px, metadata dropped) and is never stored; it needs a vision-capable model (`GET /api/v1/chat/status` shows `vision_available`) and the `use:ai` scope for tokens, with a 5 per minute limit.
- The paper screen has an AI tab: ask about the paper and watch the answer stream in (with a Stop button). Citations appear as badges like `p.4, Sec 3.2`; click one to jump to that page and highlight the cited passage in the PDF. Your earlier conversations for the paper can be reopened, continued and deleted.
- An "AI" page in the top navigation asks the whole library (all workspaces or one): citations show the paper title, and clicking one opens that paper at the cited page with the passage highlighted. Library-wide conversations can be reopened, continued and deleted there.
- Select an area of the PDF (figure, table, equation) and press "Explain with AI" to get a streamed explanation in the AI tab, with an optional question. Viewers who cannot annotate can use it too; nothing is saved to the paper. It only appears when the model supports images.
- Auto-export (Settings > Auto-export): register a format, a filename and filters per workspace and the worker keeps `data/exports/<workspace-slug>/<filename>` (BibTeX, RIS or CSL JSON) up to date, rewriting it within a minute or two of any paper being added, edited or deleted. Editors can add and delete; the API is `GET/POST /api/v1/workspaces/{id}/auto-exports` and `DELETE .../{auto_export_id}`.
- Import with PDFs from a server folder (Add > "Import with PDFs from the server folder"): put a Zotero "Export Files" output (RDF or BibTeX + `files/`) or a BibTeX / RIS file with `file` fields in `data/import/<workspace-slug>/`, pick it on screen, and a worker job adds the references and stores and indexes the PDFs, with progress and per-record failures shown. Paths outside the folder (`..`, absolute paths elsewhere, symlinks) are refused for that record only, and importing again never duplicates a paper or replaces a PDF. API: `GET /api/v1/workspaces/{id}/import-folder`, `POST` and `GET /api/v1/workspaces/{id}/import-jobs`.

### Upgrade notes
- Auto-export needs a new `./data/exports` directory writable by the container user (`APP_UID`). The installer creates it; on an existing install run `mkdir -p data/exports` (and `chown` it like `data/library` if the host user differs) before `docker compose up -d`. `EXPORT_DIR` (default `/data/exports`) is optional in `.env`.
- Importing from a server folder needs a new `./data/import` directory, created and owned like `data/exports` (`mkdir -p data/import`, `chown` to `APP_UID` if the host user differs). `IMPORT_DIR` (default `/data/import`) is optional in `.env`. Its contents are not part of the backup.

### Fixed
- The installer's closing message no longer says AI chat is on the roadmap (it says how to turn it on when it is off), and it no longer tells you to create your first user when it updated an existing install.
- The paper screen decides who may edit (notes, bibliography, annotations, PDF upload) by the paper's own workspace, not by the workspace picked in the header. Before, a viewer of a shared workspace saw editing tools on its papers when their own workspace was selected (the server still refused the changes), and the bibliography tab offered the header workspace's tags and collections.
- An old `.env` that still has `LLM_PROVIDER=openai` without `LLM_API_KEY` (the former `.env.example` placeholder) no longer stops the API from starting: AI chat stays off and a warning is logged naming the missing setting.
- Browser extension: IEEE Xplore pages (which have no `citation_*` tags) now give the DOI, title, authors and PDF link, and ACM Digital Library pages give the PDF link and correctly split author names. Checked against the live pages of arXiv, PLOS, Nature, SpringerLink, Wiley, ACM and IEEE.
- BibTeX export: DOIs, URLs and arXiv ids are written as they are (`10.1007/978-3-030-58452-8_13`, not `…\_13`), a title with unbalanced braces no longer breaks the entry, and an institution or a name containing "and" stays one author (`{World Health Organization}`). Checked with `biber --tool` and `bibtex`; the CSL JSON export passes the official CSL schema.
- An imported BibTeX entry that uses `@string` abbreviations keeps those definitions, so exporting it again no longer loses the journal or book title.

### Security
- The gateway image is now Caddy 2.11.9. The 2.11.7 image carried a critical, actively exploited brotli vulnerability and several curl ones (found by scanning the images; the gateway is the only service exposed to the host). Update to get it.
- `SECURITY.md`: report vulnerabilities privately through GitHub (Security → Report a vulnerability), with response times and what is in scope. The README has a short Security section.
- Imported bibliography files (BibTeX, RIS, CSL JSON, Zotero RDF) are now read in a separate, resource-limited process (60 s for an upload, 10 min for a file in the import folder, 1 GiB of memory) and one file at a time per user. Before, a small crafted file (a Zotero RDF with collections listed under many parents, or a BibTeX file with thousands of `@string` lines) could keep the server busy indefinitely. This only affected unreleased code (file import was added after 0.2.0).
- Browser extension: a stored API token or Cloudflare Access secret is no longer reused after you change the server URL in the settings; type it again for the new server.
- AI answers no longer show clickable external links (the URL is shown as text), so text hidden in a paper cannot get the model to build a link that sends your question elsewhere. Notes no longer load remote images automatically (they appear as a link), so an image added by another workspace member or through MCP cannot tell an outside server when you open the note.

## [0.2.0] - 2026-11-07

### Added
- Hybrid search: local bge-m3 embeddings (opt-in) combined with keyword search (`GET /api/v1/search?mode=hybrid|keyword|semantic`, `GET /api/v1/search/status`); the MCP `search_library` tool takes `mode`.
- The int8 bge-m3 model is downloaded prebuilt from this repository's GitHub Release, verified by size and sha256, in the background; search stays keyword-only until it is ready.
- The installer asks whether to enable semantic search (default no) and installs the latest release tag by default (`BIBLIOFLOW_REF=main` for unreleased changes).
- `scripts/version.py`: `VERSION` is the one place the version is set; CI checks every copy and the release tag.

### Changed
- README: how to update an installer install (backup, then run the installer again).
- Secrets and local notes for development live outside the checkout (`scripts/dev-setup.sh`, `LOCAL_DEV.md`).
- CI checks every commit on main for local-environment details and runs gitleaks on the whole history.

### Upgrade notes
- New `.env` keys with defaults: `EMBEDDING_PROVIDER` (default `none`; set `local` to download the model, which is the consent), `EMBEDDING_LOCAL_PRECISION`, `EMBEDDING_QUERY_TIMEOUT`, `SEARCH_MIN_SIMILARITY`, `MODEL_INIT_MEM_LIMIT`, `EMBEDDER_MEM_LIMIT`. See `.env.example`.
- Two new services, `biblioflow-embedder` and `biblioflow-model-init`. Migrations run when the API starts.
- Updating from 0.1.0 keeps semantic search off (keyword search only). To turn it on, set `EMBEDDING_PROVIDER=local` in `.env` and run `docker compose up -d`; existing papers are embedded in the background.
- How to update: [README, Updating](https://github.com/pathvector-studio/biblioflow#updating).

## [0.1.0] - 2026-11-06

First public preview.

### Added
- PDFs stored as plain files at `{Year}/{Identifier}_{SlugTitle}.pdf` (`FILENAME_TEMPLATE`), shared between workspaces when identical.
- Upload, Watch Folder import and (disabled by default) URL import, all through one ingest pipeline; metadata from arXiv, DOI (CrossRef), ScienceDirect PII and title search; BibTeX; a wishlist for papers without a PDF.
- Lightweight metadata API (`/api/v1/papers/light`, `metadata-only`, `lookup`, `upload`), personal access tokens with scopes and expiry.
- Web UI: library with filters, PDF reader with highlights, area annotations and Markdown notes, settings (tokens, workspaces).
- Workspaces shared by invitation, with roles; private data returns 404 to others.
- Full-text keyword search with page and position, and the `biblioflow-mcp` server.
- Deployment: Caddy gateway as the only published port, Cloudflare Tunnel (with Access) and Tailscale profiles, backup and restore scripts, `scripts/deploy.sh`, `install.sh`.

### Security
- Untrusted PDFs are parsed in a resource-limited child process; SSRF guard on outgoing requests; Origin check for cookie-authenticated writes; rate limits on login; containers run as non-root.

[Unreleased]: https://github.com/pathvector-studio/biblioflow/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/pathvector-studio/biblioflow/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/pathvector-studio/biblioflow/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/pathvector-studio/biblioflow/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/pathvector-studio/biblioflow/releases/tag/v0.1.0
