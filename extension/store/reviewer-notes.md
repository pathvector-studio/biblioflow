# Reviewer Notes (Chrome Web Store & Firefox AMO)

This document provides technical context and verification steps for store reviewers evaluating **BiblioFlow Clipper**.

## 1. Source Code & Build Transparency

- **No bundler, no transpiler, no minifier, no third-party dependencies**: Every `.js`, `.html`, and `.css` file in the extension package is plain, human-readable ES modules copied directly from the public MIT-licensed repository:
  <https://github.com/pathvector-studio/biblioflow/tree/main/extension>
- `extension/package.json` has zero dependencies (enforced in CI by `scripts/check-extension.mjs`).
- Because no build transformation or minification is performed, the uploaded archive is identical to the source code and requires no separate source-code archive.
- To reproduce the exact archives locally from the repository root (Node.js 22+, zero npm installs):
  ```bash
  node extension/build.mjs
  ```

## 2. Why `optional_host_permissions` (`https://*/*`, `http://*/*`) Is Needed

- BiblioFlow is a **self-hosted** academic paper manager. Every user runs their own server at a different hostname or LAN address (e.g., `http://localhost:3000`, `https://papers.lab.example`, or a Tailscale / Cloudflare Tunnel URL), so the server origin cannot be hardcoded at build time.
- The extension requests **no install-time `host_permissions`**.
- When the user enters their BiblioFlow URL in `options.html` and clicks **Save settings** or **Test connection**, the extension calls `permissions.request({ origins: [origin + "/*"] })` for **that single origin only**.

## 3. Why `activeTab` + `scripting` Is Used (and Credential Isolation)

- The extension has **no persistent `content_scripts`**.
- Only when the user clicks the toolbar icon does the background script inject `src/page.js` once into the active tab via `scripting.executeScript` to:
  1. Read bibliographic `<meta>` tags (`citation_*`, `dc.*`, `prism.*`), DOI / arXiv IDs, and PDF links.
  2. When the user clicks **Save**, fetch the paper's PDF from the page's context so institutional / university subscriptions work via the user's own browser session.
- **Credential isolation**: The Personal Access Token (`pat`) and optional Cloudflare Access service token are read only inside the extension's background script (`src/background.js`) and are **never** passed to `src/page.js` or `popup.js`. This invariant is verified automatically by `extension/test/manifest.test.js`.

## 4. Data Collection Declaration (Firefox AMO)

- `browser_specific_settings.gecko.data_collection_permissions` is set to `{ "required": ["none"] }`.
- Neither the developer nor any third party collects any data, analytics, or telemetry.
- Data is transmitted exclusively to the user's own self-hosted BiblioFlow server when the user explicitly interacts with the extension (clicking the toolbar button when configured to list workspaces, clicking **Save** in the popup, or clicking **Test connection** in Settings).

## 5. How to Test Without Running a BiblioFlow Server

1. Install the extension. Note that no host permission prompt appears at install time.
2. Open any public open-access paper page (for example, <https://arxiv.org/abs/1706.03762>) and click the **BiblioFlow Clipper** toolbar button:
   - Because no BiblioFlow server is configured yet, the popup prompts `"Set your BiblioFlow URL and API token first."` and provides a **Settings** link without making any network requests.
3. Click **Settings** (`options.html`) to inspect the server URL, API token, optional Cloudflare Access service token, and max PDF size fields. Entering a server URL and clicking **Save settings** or **Test connection** triggers the browser's runtime host-permission prompt for that single origin only.
4. To verify the metadata extraction and save flow without a live server, run the repository's zero-dependency unit test suite (`node --test extension/test/*.test.js`), which tests metadata extraction across 40 publisher HTML fixtures and the full popup/background/save flow.

*(Optional: If a reviewer would like to test end-to-end saving against a BiblioFlow instance, a local instance can be started with Docker Compose from the repository root via `cp .env.example .env && docker compose up -d`.)*
