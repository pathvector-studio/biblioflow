# BiblioFlow Clipper — Privacy Policy & Store Disclosure

Draft disclosure for Chrome Web Store ("Privacy practices") and Firefox Add-ons (AMO) privacy policy.

> **Note for maintainer**: Published at <https://biblioflow.pathvector.dev/privacy> (2026-12-30). When this file changes, update that page (`biblioflow-web`) to the same text before the next store submission.

---

## Single Purpose Statement (Chrome Web Store)

> Save bibliographic metadata and PDFs of academic papers from the active browser tab to the user's own self-hosted BiblioFlow server when the user clicks the toolbar button.

## Data Collection & Telemetry

**The developers collect no user data through BiblioFlow Clipper.** The data the extension handles (below) goes only to your own server.

- The developers (`pathvector-studio`) and third parties receive **zero** data from this extension.
- There is no analytics, no crash reporting, no telemetry, no advertising, and no browsing-history collection.
- In Firefox, this is declared in `manifest.json` via `browser_specific_settings.gecko.data_collection_permissions: { "required": ["none"] }`.

## Data the Extension Handles on Your Behalf

To do its single purpose, the extension handles two kinds of data. Both go **only** to the BiblioFlow server that you run and configure, never to the developers or any third party, and neither is sold, shared, or used for anything else:

- **Website content**: when you click the toolbar button, the bibliographic metadata of the active tab (title, authors, year, DOI / arXiv ID, PDF link, page URL); when you press **Save**, that metadata and the paper's PDF (if your browser can download it). In the Chrome Web Store "Privacy practices" form this is declared as *Website content*.
- **Authentication information**: your BiblioFlow Personal Access Token and, if you set one, your Cloudflare Access service token. They are stored only in the extension's local storage area in your browser profile, are sent only as request headers (`Authorization: Bearer ...`, `CF-Access-Client-Id` / `CF-Access-Client-Secret`) to your configured BiblioFlow server origin, are never exposed to web pages, and are not forwarded across redirects. Changing the server URL requires entering the token again, so a stored token is never sent to a different host. In the Chrome Web Store "Privacy practices" form this is declared as *Authentication information*.

## Local Storage

The extension stores only the settings you explicitly enter on its Options page, using the browser's local extension storage (`chrome.storage` / `browser.storage` local area):

- Your self-hosted BiblioFlow server URL
- Your BiblioFlow Personal Access Token (PAT)
- Optional Cloudflare Access service token (`CF-Access-Client-Id` and `CF-Access-Client-Secret`)
- Maximum PDF upload size (MB)
- Last selected workspace ID

This data stays strictly in your local browser profile and is never synced to external cloud services by the extension.

## Network Communication

Network requests occur **only when you explicitly interact with the extension**:

1. **When you click "Test connection" in Settings**: The extension requests host permission for your entered origin (if not already granted) and sends `GET <your-biblioflow-url>/api/v1/workspaces` using your configured token to verify connectivity. If the test succeeds, the settings are saved in the extension's local storage area, as with "Save settings". Clicking "Save settings" only requests host permission and saves your settings in the extension's local storage area without making a network request.
2. **When you click the toolbar button**:
   - The extension reads bibliographic metadata from the active tab.
   - If a BiblioFlow server and token are configured, the extension sends `GET <your-biblioflow-url>/api/v1/workspaces` to populate the workspace selector in the popup.
3. **When you press "Save" in the popup**:
   - If a PDF URL is present, the extension fetches the PDF inside the active tab's browser session (or, when the active tab is a built-in PDF viewer where script injection is unavailable, directly from the background script if that origin was granted).
   - The extension sends the extracted metadata (and PDF, if retrieved) exclusively to your configured BiblioFlow server (`POST /api/v1/papers/upload` or `POST /api/v1/papers/metadata-only`).
   - Your Personal Access Token and optional Cloudflare Access service token are sent only to your configured BiblioFlow server origin and are never exposed to web pages.
   - Public deployments should use `https://` so all transmitted metadata, PDFs, and tokens are encrypted in transit (`http://` is permitted only for local/LAN/private-network self-hosted setups such as `http://localhost:3000`).

## Permission Justifications (Chrome Web Store / AMO)

| Permission | Justification |
|---|---|
| `activeTab` | Reads the active tab's URL, title, and bibliographic meta tags (`citation_*`, `dc.*`, `prism.*`) only when the user explicitly clicks the extension toolbar button. |
| `scripting` | Executes a one-shot script in the active tab on user click to extract bibliographic metadata and fetch the paper's PDF using the user's own browser session. No persistent `content_scripts` are injected, and no credentials or API tokens are ever passed to page scripts. |
| `storage` | Stores the user's BiblioFlow server URL, personal access token, optional Cloudflare Access service token, maximum PDF size, and last selected workspace locally in the extension's local storage area. |
| `optional_host_permissions` (`https://*/*`, `http://*/*`) | BiblioFlow is self-hosted, so each user's server URL is different and unknown at build time. The extension requests host permission at runtime only for the single origin entered by the user in Settings; no `host_permissions` are requested at install time. |
| **Remote code** | **Not used.** The extension consists solely of plain local JavaScript (ES modules) bundled in the package, with zero third-party dependencies. |

## Contact

- Security reports: <https://github.com/pathvector-studio/biblioflow/blob/main/SECURITY.md>
- Issues & questions: <https://github.com/pathvector-studio/biblioflow/issues>
