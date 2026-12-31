# Reviewer Notes (Chrome Web Store & Firefox AMO)

This document provides technical context and verification steps for store reviewers evaluating **Biblitide Clipper** (developed by **Storydrift**; formerly BiblioFlow Clipper).

**Summary**: Biblitide Clipper is the companion extension of Biblitide, a **self-hosted** (open source, MIT) academic paper manager. When the user clicks the toolbar button, it reads the bibliographic metadata of the active tab and saves the paper (metadata, and the PDF if the user's browser can download it) to **the Biblitide server the user configured**. There is no developer-operated server, no account with the developer, no analytics, and no telemetry. Because every user runs their own server, we do not operate a public demo server; Section 6 shows how to start a complete local server in a few minutes, and Section 5 shows what can be checked without one.

## 1. Source Code & Build Transparency

- **No bundler, no transpiler, no minifier, no third-party dependencies**: Every `.js`, `.html`, and `.css` file in the extension package is plain, human-readable ES modules copied directly from the public MIT-licensed repository:
  <https://github.com/storydrift/biblitide/tree/main/extension>
- `extension/package.json` has zero dependencies (enforced in CI by `scripts/check-extension.mjs`).
- Because no build transformation or minification is performed, the uploaded archive is identical to the source code and requires no separate source-code archive.
- To reproduce the exact archives locally from the repository root (Node.js 22+, zero npm installs):
  ```bash
  node extension/build.mjs          # writes extension/dist/{chrome,firefox}/ and the two zips
  node scripts/check-extension.mjs  # zero dependencies, zip contents match the allowlist
  ```
- Minimum browser versions: Chrome 110 (`minimum_chrome_version`); Firefox 140 (`strict_min_version`, the first version that supports `data_collection_permissions`; covers Firefox ESR 140) and Firefox for Android 142 (`gecko_android.strict_min_version`). `web-ext lint` reports 0 errors, 0 notices, and 0 warnings.

## 2. Why `optional_host_permissions` (`https://*/*`, `http://*/*`) Is Needed

- Biblitide is a **self-hosted** academic paper manager. Every user runs their own server at a different hostname or LAN address (e.g., `http://localhost:3000`, `https://papers.example.com`, or a Tailscale / Cloudflare Tunnel URL), so the server origin cannot be hardcoded at build time.
- The extension requests **no install-time `host_permissions`**.
- When the user enters their Biblitide URL in `options.html` and clicks **Save settings** or **Test connection**, the extension calls `permissions.request({ origins: [origin + "/*"] })` for **that single origin only**. This is the only `permissions.request` call in the code (checked by `extension/test/consistency.test.js`).
- `http://` is allowed because many users run Biblitide only on `localhost` or a private LAN. Public deployments are documented to use `https://`.

## 3. Why `activeTab` + `scripting` + `storage` Are Used (and Credential Isolation)

| Permission | Used for | Where in the code |
|---|---|---|
| `activeTab` | Access to the tab the user clicked the toolbar button on (URL, title, and the right to inject the one-shot script below). | `src/background.js` |
| `scripting` | `scripting.executeScript` once per click: `collectPage` reads `<meta>` tags; on **Save**, `fetchPdfInPage` downloads the PDF in the page's context so the user's own institutional access works. | `src/page.js`, `src/background.js`, `src/save.js` |
| `storage` | Local extension storage only (never sync storage): server URL, Personal Access Token, optional Cloudflare Access service token, max PDF size, last workspace. | `src/settings.js` |

- The extension has **no persistent `content_scripts`** and does nothing on a page until the toolbar button is clicked.
- **Credential isolation**: The Personal Access Token (`pat`) and optional Cloudflare Access service token are read only inside the extension's background script (`src/background.js`) and are **never** passed to `src/page.js` (page context) or `popup.js`. They are sent only as request headers (`Authorization: Bearer ...`, `CF-Access-Client-Id` / `CF-Access-Client-Secret`) to the configured server origin. Requests use `redirect: "manual"` so the headers are not forwarded to another host by a redirect, and changing the server URL requires re-entering the token. These invariants are verified by `extension/test/manifest.test.js` and `extension/test/background.test.js`.
- Every declared permission maps to an API actually used in the source, and no other API namespace is used (checked by `extension/test/consistency.test.js`).

## 4. Data Handling Declarations

- **Firefox AMO**: `browser_specific_settings.gecko.data_collection_permissions` is set to `{ "required": ["none"] }`, because neither the developer nor any third party receives any data. Data goes only to the server the user operates and configures, which is the extension's single purpose.
- **Chrome Web Store**: In "Privacy practices" we check **Website content** (the active tab's bibliographic metadata and, on Save, the PDF are transmitted off the device to the user's own Biblitide server) and **Authentication information** (the user's Biblitide Personal Access Token and optional Cloudflare Access service token are stored locally and sent as request headers to that same server). We disclose these conservatively even though the destination is a server the user runs, not the developer. Nothing is sold, shared with third parties, or used for any other purpose.
- No analytics, crash reporting, telemetry, advertising, or browsing-history collection. No remote code.
- Data is transmitted exclusively to the user's own self-hosted Biblitide server when the user explicitly interacts with the extension (opening the popup when configured, to list workspaces; clicking **Save** in the popup; or clicking **Test connection** in Settings).
- Privacy policy: <https://biblioflow.pathvector.dev/privacy>

## 5. What Can Be Checked Without a Biblitide Server

1. Install the extension. No host permission prompt appears at install time.
2. Open any public open-access paper page (for example, <https://arxiv.org/abs/1706.03762>) and click the **Biblitide Clipper** toolbar button:
   - Because no Biblitide server is configured yet, the popup shows `"Set your Biblitide URL and API token first."` with a **Settings** link, and makes no network requests.
3. Click **Settings** (`options.html`) to inspect the server URL, API token, optional Cloudflare Access service token, and max PDF size fields. Entering a server URL (for example `http://localhost:3000`) and clicking **Save settings** or **Test connection** triggers the browser's runtime host-permission prompt for that single origin only. With no server running and any placeholder token entered, **Test connection** reports `"Could not reach the server. Check the URL and your connection."` (without a token it asks for one first and sends nothing).
4. Optionally, run the repository's zero-dependency test suite from the repository root (Node.js 22+, no npm install): `node --test 'extension/test/*.test.js'`. It covers metadata extraction across 40 publisher HTML fixtures, the full popup/background/save flow against a fake server, credential isolation, and the manifest/zip contents.

## 6. End-to-End Test With a Local Biblitide Server (about 5–10 minutes)

Requirements: Docker with Compose v2, about 2 GB of free disk space. Nothing is sent anywhere except to the local server; semantic search and AI features stay disabled.

1. **Start a local server** (installs into `~/biblioflow`, writes a `.env` with freshly generated secrets, and starts the stack on `http://localhost:3000`):
   ```bash
   curl -sSL https://biblioflow.pathvector.dev/install.sh | BIBLIOFLOW_SEMANTIC_SEARCH=no bash
   ```
   (Equivalent from a clone: `git clone https://github.com/storydrift/biblitide && cd biblitide && BIBLIOFLOW_SEMANTIC_SEARCH=no ./install.sh`. Use `BIBLIOFLOW_PORT=3001` if port 3000 is taken, and use that port below.)
2. **Create a user** (the command asks for a password):
   ```bash
   cd ~/biblioflow && docker compose exec biblioflow-api python -m app.cli create-user --email reviewer@example.com --admin
   ```
3. **Create an API token**: open `http://localhost:3000`, sign in, go to **Settings → API tokens (Personal Access Tokens)**, and create a token with the scopes `read:papers` and `write:papers`. Copy the token (it starts with `bf_pat_` and is shown once).
4. **Configure the extension**: open the extension's Settings, enter `http://localhost:3000` and the token, click **Test connection**, and allow the host permission prompt for `http://localhost:3000/*`. Expected: `"Connected and saved. 1 workspace(s) visible."` (a successful test also saves the settings).
5. **Save an open-access paper with its PDF**: open <https://arxiv.org/abs/1706.03762>, click the toolbar button, check the detected Title/Authors/Year/Identifier/PDF, keep the default workspace, and click **Save**. Expected: `"Saved as a new paper."` and an **Open in Biblitide** link that opens the paper with its PDF.
6. **Save metadata only (wishlist)**: on a page whose PDF is not accessible to the browser (for example a paywalled publisher page, or any page where the popup shows `"No PDF link found"`), click **Save**. Expected: `"Saved to your wishlist."` (the PDF can be attached later).
7. **Clean up**: `cd ~/biblioflow && docker compose down -v`, then delete `~/biblioflow`.

## 7. Screenshots

| File | What it shows | Reproduce with |
|---|---|---|
| `01-popup-on-paper.png` | Popup on an arXiv open-access paper with the detected metadata, PDF status, and workspace selector | Section 6, step 5 (before clicking **Save**) |
| `02-saved-open-in-biblitide.png` | Result after **Save**: `"Saved as a new paper."` and the **Open in Biblitide** link (re-capture before store submission with `screenshots/capture/CAPTURE.md`; current PNG still shows the previous name) | Section 6, step 5 |
| `03-settings.png` | Settings page after **Test connection** (the token field is a password field and is empty after saving; re-capture before store submission) | Section 6, step 4 |

The screenshots were taken on a throwaway local instance with fake data, as described in Section 6.

## 8. Contact

- Issues & questions: <https://github.com/storydrift/biblitide/issues>
- Security reports: <https://github.com/storydrift/biblitide/blob/main/SECURITY.md>
