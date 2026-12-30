# Browser Extension Store Submission Prep (Chrome Web Store & Firefox AMO)

> Status: **Submission-ready draft (2026-12-30, VERSION `0.5.0`)**. Covers v1.0 criterion 6 (`RELEASING.md`) for the browser extension (`extension/`, **BiblioFlow Clipper**). Actual developer account registration, store upload, privacy policy hosting, and clicking "Submit for review" remain manual maintainer actions.
>
> Related docs: `specs/browser-extension.md`, `specs/dist-clients.md`, `extension/store/listing-en.md`, `extension/store/listing-ja.md`, `extension/store/privacy.md`, `extension/store/reviewer-notes.md`.

---

## 1. Review Requirements Audit (Chrome Web Store & Firefox AMO)

Inspected `extension/manifest.mjs`, `extension/build.mjs`, `extension/package.json`, `extension/_locales/{en,ja}/messages.json`, `extension/icons/`, `extension/store/`, and all runtime source files (`extension/popup.js`, `extension/options.js`, `extension/src/*.js`) against Chrome Web Store (CWS) and Firefox Add-ons (AMO) review requirements.

| Requirement | Current State | CWS | AMO | Gaps / Notes |
|---|---|---|---|---|
| **Manifest version** | MV3 (`manifest_version: 3`) | Pass | Pass | Chrome uses `background.service_worker` (`type: "module"`, `minimum_chrome_version: "110"`); Firefox uses `background.scripts` (`type: "module"`). |
| **Extension ID** | Firefox `browser_specific_settings.gecko.id`: `{6e3f1c52-8b7a-4d4e-9a55-3b1c0a7d2f10}` | N/A | Pass | Valid braced UUID. Chrome assigns ID on upload. |
| **Name & short description** | `BiblioFlow Clipper` (18 chars); EN desc 61 chars; JA desc 35 chars | Pass (<=75 / <=132) | Pass (<=45 / <=250) | Localized via `_locales/{en,ja}/messages.json` (`default_locale: "en"`). On CWS, short description is auto-populated from `manifest.json` (`description`). |
| **Version** | `0.5.0` (derived from root `VERSION` by `readVersion()`) | Pass | Pass | `x.y.z` numeric format; `-rc.N` suffix stripped automatically if present. |
| **Homepage URL** | `https://biblioflow.pathvector.dev` | Pass | Pass | Valid HTTPS URL. |
| **Icons** | `16×16`, `48×48`, `96×96`, `128×128` valid PNGs in `extension/icons/` | Pass | Pass | `icon-128.png` also serves as the 128×128 store icon. |
| **Permission minimization** | `permissions`: `["activeTab", "scripting", "storage"]`; no `host_permissions`, no `content_scripts`, no `optional_permissions` | Pass | Pass | Enforced by `extension/test/consistency.test.js`: every declared permission maps to an API namespace actually used in `extension/src/`. `tabs.query` on active tab does not require `"tabs"`. |
| **Host permissions** | `optional_host_permissions`: `["https://*/*", "http://*/*"]` | Needs clear justification | Needs clear justification | Self-hosted server origin is unknown at build time. `options.js` requests only `[`${origin}/*`]` for the single user-entered origin at runtime. |
| **Single purpose** | Save active tab's paper metadata/PDF to user's BiblioFlow server on click | Pass | Pass | Draft statement in Section 3 below. |
| **Remote code / dependencies** | Zero dependencies, plain unminified ES modules, no remote code | Pass | Pass | Enforced by `scripts/check-extension.mjs`. No separate source archive needed for AMO. |
| **Data collection disclosure** | Zero developer/third-party data collection; Firefox declares `data_collection_permissions: { required: ["none"] }` | **保守者判断待ち** (see Section 3 CWS note) | Pass (with `strict_min_version` note) | **保守者判断待ち**: (1) CWS checkbox choice for self-hosted off-device transmission (`Website content` / `Authentication information` — see Section 3); (2) Firefox `strict_min_version` is `"128.0"` (ESR 128). `web-ext lint` emits 2 compatibility warnings because `data_collection_permissions` was added in Firefox 140 / Android 142 (`specs/dist-clients.md` R8). Maintainer decides whether to keep `"128.0"` or bump to `"140.0"`/`"142.0"`. |
| **Privacy policy URL** | Draft in `extension/store/privacy.md` | **Needs public URL (保守者判断待ち)** | **Recommended public URL** | Maintainer must publish at `https://biblioflow.pathvector.dev/privacy` (recommended) or use the public GitHub blob URL before clicking Submit. Required by CWS whenever any data-usage box is checked or sensitive/website data is handled. |
| **Screenshots & promo tiles** | `extension/store/screenshots/`: 3× `1280×800` PNG (real captures); `extension/store/assets/`: `440×280` small promo tile, optional `1400×560` marquee tile, `128×128` store icon with 16 px padding | Pass (>=1 required) | Pass (recommended) | Screenshots captured on a throwaway instance with fake data (`specs/dist-clients.md` R10). Tiles and store icon are rendered reproducibly by `extension/store/assets/render.sh`; `node extension/store/assets/verify.mjs` checks sizes, no-alpha, and metadata for all of them (see `extension/store/assets/README.md`). |
| **Real Firefox manual check** | Automated MV3/zip tests pass; real Firefox dialog/save test pending | N/A | Recommended before submit | Procedure and record template in `specs/dist-clients.md` (R11). |

### Discrepancies Found & Fixed During This Audit

1. **`extension/store/privacy.md`**: Previously stated that clicking "Save settings" sends `GET /api/v1/workspaces`. In `extension/options.js`, **Save settings** only requests host permission and writes to the extension's local storage area; **Test connection** sends `GET /api/v1/workspaces`, and opening the popup when configured also calls `GET /api/v1/workspaces` (`extension/src/background.js`). Fixed to match the code.
2. **`extension/store/reviewer-notes.md`**: Previously claimed that clicking the toolbar button on an arXiv page before configuring a server displays the extracted Title/Authors/Year/Identifier with a disabled Save button. In `extension/popup.js`, when `!r.configured`, the popup immediately displays `"Set your BiblioFlow URL and API token first."` and returns early without rendering `#detected` or making any network calls. Fixed to match the code.
3. **`extension/package.json`**: Added zero-dependency npm scripts (`build`, `test`, `check`) so packaging and verification can be run with standard `npm --prefix extension run build|check|test` commands alongside `node extension/build.mjs`.
4. **Independent double-check fixes (2026-12-30)**:
   - **Store categories**: Replaced non-existent Firefox AMO category `Research & Reference` with official AMO category `Bookmarks` (optional secondary: `Other`), and updated Chrome Web Store category to `Workflow & Planning` (under Productivity) across `specs/extension-store-listing.md`, `extension/store/listing-en.md`, and `extension/store/listing-ja.md`.
   - **JA short description & char count**: Fixed JA `ext_description` length (`35` chars, not `31`) and aligned `extension/store/listing-ja.md` with `extension/_locales/ja/messages.json` (noting CWS auto-populates Short description from `manifest.json`).
   - **Plain-text store descriptions**: Converted Detailed Description blocks in `extension/store/listing-en.md` and `extension/store/listing-ja.md` to paste-ready plain text (` ```text `) because neither CWS nor AMO renders Markdown.
   - **`extension/store/reviewer-notes.md`**: Aligned Section 2 (host permission requested on both Save settings and Test connection) and Section 4 (network requests also occur when clicking the toolbar button while configured to call `GET /api/v1/workspaces`) with `options.js`, `background.js`, and `privacy.md`.
   - **CWS Data Usage nuance**: Documented the CWS self-hosted `Website content` / `Authentication information` disclosure grey area as **保守者判断待ち** below, and verified all screenshot/promo PNGs are 24-bit RGB (no alpha channel) and icons are 32-bit RGBA with exact dimensions.

---

## 2. Code-Verified Privacy & Data-Flow Facts

Every claim in the store copy and privacy answers below is verified against the implementation in `extension/`:

- **No developer or third-party servers**: The extension contains no hardcoded analytics, telemetry, crash-reporting, or developer endpoints (`extension/src/api.js` talks only to `normalizeBaseUrl(baseUrl)` from user settings).
- **Local storage only (`extension/src/settings.js`)**: Uses the browser's local extension storage area exclusively (never sync storage). Stores only: `baseUrl`, `pat`, `cfClientId`, `cfClientSecret`, `maxPdfMb`, and `lastWorkspaceId`.
- **Network requests occur only on explicit user action**:
  - **Settings -> Test connection (`options.js` -> `background.js` -> `api.js`)**: Requests host permission for the entered origin and sends `GET <baseUrl>/api/v1/workspaces`.
  - **Settings -> Save settings (`options.js`)**: Requests host permission for the entered origin and writes to local extension storage (no network request). Changing `baseUrl` requires re-entering the token so a stored PAT/secret is never sent to a different host.
  - **Toolbar click (`popup.js` -> `background.js`)**: Injects `collectPage` (`src/page.js`) once into the active tab via `scripting.executeScript` to read `<meta>` tags, `document.title`, `location.href`, `document.contentType`, and (only on `ieeexplore.ieee.org`) the inline script containing `xplGlobal.document.metadata`. If configured, sends `GET <baseUrl>/api/v1/workspaces` to populate the workspace list.
  - **Popup -> Save (`popup.js` -> `background.js` -> `save.js`)**: If a PDF URL was found, runs `fetchPdfInPage` (`src/page.js`) in the active tab with `credentials: "include"` to fetch the PDF using the user's browser session (or falls back to `fetch` in `background.js` for built-in PDF viewer tabs if that origin was granted). Sends the PDF + identifier to `POST <baseUrl>/api/v1/papers/upload`, or falls back to `POST <baseUrl>/api/v1/papers/metadata-only` (wishlist) with the extracted metadata.
- **Credential isolation (`extension/test/manifest.test.js`)**: `pat` and `cfClientSecret` are never passed to `src/page.js` or `popup.js`. `api.js` uses `redirect: "manual"` so credentials are not silently forwarded across redirects.
- **Zero dependencies & no remote code (`scripts/check-extension.mjs`)**: No `dependencies`/`devDependencies`, no lockfile, no bundler, no minifier, only relative ES module imports.

---

## 3. Store Listing Copy (English — Ready for CWS & AMO)

### Basic Metadata

- **Name**: `BiblioFlow Clipper`
- **Short Description / Summary** (61 chars; CWS limit 132, AMO limit 250):
  > Save the paper you are reading to your own BiblioFlow server.
- **Category**:
  - Chrome Web Store: `Workflow & Planning` (under Productivity)
  - Firefox AMO: `Bookmarks` (optional secondary: `Other`)
- **Homepage URL**: `https://biblioflow.pathvector.dev`
- **Support URL**: `https://github.com/pathvector-studio/biblioflow/issues`
- **Source Code URL**: `https://github.com/pathvector-studio/biblioflow`
- **License**: `MIT`
- **Privacy Policy URL**: `https://biblioflow.pathvector.dev/privacy` *(or `https://github.com/pathvector-studio/biblioflow/blob/main/extension/store/privacy.md` — see Section 5)*

### Detailed Description (English — Plain Text, Paste Ready)

> Note: Chrome Web Store and Firefox AMO do not render Markdown in the description field. Paste the plain text below verbatim.

```text
BiblioFlow Clipper saves academic papers from your browser directly to your own self-hosted BiblioFlow server (https://biblioflow.pathvector.dev) in one click.

How it works:
1. Open an academic paper page (arXiv, publisher pages, institutional repositories, or direct PDF links).
2. Click the BiblioFlow Clipper toolbar button.
3. The extension reads the active tab's bibliographic metadata (citation_*, dc.*, prism.*, DOI, arXiv ID, or PDF link) and previews it in the popup.
4. Choose a BiblioFlow workspace and click Save:
   - If the PDF is accessible in your browser session (including via your university or institutional subscription), the extension fetches the PDF and uploads it to your BiblioFlow server.
   - If the PDF is not accessible (for example, paywalled), the paper's bibliographic metadata is saved to your BiblioFlow Wishlist so you can attach the PDF later.
   - If the paper is already in your wishlist, uploading the PDF attaches it to the existing entry.

Key properties:
- Self-hosted only: Connects exclusively to the BiblioFlow server URL you configure. Requires a running BiblioFlow instance and a Personal Access Token with read:papers and write:papers scopes.
- Cloudflare Access compatible: Works automatically with your browser's Cloudflare Access session cookie, or with an optional Cloudflare Access service token in Settings.
- Minimal, on-demand permissions: No persistent content scripts and no install-time host permissions. Pages are read only when you click the toolbar button, and host access is requested at runtime only for your own BiblioFlow server origin.
- No tracking, zero dependencies: Plain, unminified ES modules with no third-party libraries, no analytics, and no telemetry. Open source under the MIT License.
```

### Single Purpose Statement (Chrome Web Store — "Privacy practices" tab)

```text
Save bibliographic metadata and PDFs of academic papers from the active browser tab to the user's own self-hosted BiblioFlow server when the user clicks the toolbar button.
```

### Permission Justifications (Chrome Web Store & AMO Reviewer Form)

- **`activeTab`**:
  > Reads the active tab's URL, title, and bibliographic metadata only when the user explicitly clicks the extension toolbar button.
- **`scripting`**:
  > Executes a one-shot script in the active tab on user click to extract bibliographic metadata (citation_*, dc.*, prism.*, DOI, arXiv ID) and, when the user clicks Save, fetch the paper's PDF using the user's own browser session. No persistent content scripts are injected, and no credentials or API tokens are ever passed to page scripts.
- **`storage`**:
  > Stores the user's self-hosted BiblioFlow server URL, Personal Access Token, optional Cloudflare Access service token, maximum PDF upload size, and last selected workspace locally in the browser profile's local extension storage area. Nothing is synced to external cloud services.
- **`optional_host_permissions` (`https://*/*`, `http://*/*`)**:
  > BiblioFlow is self-hosted, so each user runs their own server at a different hostname or local address (such as localhost, a LAN address, or a custom domain) that is unknown at build time. The extension requests no host permissions at install time and requests host access at runtime only for the single origin entered by the user in Settings.
- **Are you using remote code?** -> **No, I am not using remote code.**
  > All code is plain local JavaScript (ES modules) bundled in the package, with zero third-party dependencies.

### Chrome Web Store "Privacy practices" — Data Usage & Certifications Draft (**保守者判断待ち**)

- **Does the extension collect or transmit user data? (Important CWS nuance — 保守者判断待ち)**:
  - The extension sends **zero** data to the developer (`pathvector-studio`) or third parties.
  - **CWS review risk**: Because the extension reads active-tab metadata/PDFs (`scripting.executeScript`) and transmits them off-device to a remote server (even though that server is the user's own self-hosted BiblioFlow instance), CWS reviewers sometimes flag submissions if **Website content** (and occasionally **Authentication information** for the PAT header) is left unchecked, citing *"disclosures do not match extension behavior"*.
  - **Maintainer decision (保守者判断待ち)**:
    - **Option A (conservative, lowest CWS rejection risk)**: Check **Website content** (and optionally **Authentication information** if preferred), keep all other boxes unchecked, publish the Privacy Policy URL explaining that data is sent *only* to the user's own self-hosted BiblioFlow server on explicit click, and check all three certifications below.
    - **Option B (strictly zero-collection)**: Leave all boxes unchecked and rely on the Privacy Policy + Reviewer Notes explaining self-hosted-only transmission; if CWS rejects on disclosure mismatch, switch to Option A and resubmit.
  - Checklist reference:
    - [ ] Personally identifiable information
    - [ ] Health information
    - [ ] Financial and payment information
    - [ ] Authentication information *(stored locally in the extension's local storage area and sent only to the user's own configured BiblioFlow server; never collected by the developer or third parties — see Option A/B above)*
    - [ ] Personal communications
    - [ ] Location
    - [ ] Web history
    - [ ] User activity
    - [ ] Website content *(active tab metadata/PDF is read only on user click and sent exclusively to the user's own configured BiblioFlow server; never collected by the developer or third parties — see Option A/B above)*
- **Certifications (check all three)**:
  - [x] I do not sell or transfer user data to third parties, outside of the approved use cases
  - [x] I do not use or transfer user data for purposes that are unrelated to the item's single purpose
  - [x] I do not use or transfer user data to determine creditworthiness or for lending purposes
- **Privacy policy URL**: Enter the public URL chosen in Section 5 (content based on `extension/store/privacy.md`). Required by CWS if Option A is chosen (and strongly recommended under Option B).

### Firefox AMO — Data Collection & Reviewer Notes Draft

- **Data collection declaration**: Already declared in `manifest.json` as:
  ```json
  "data_collection_permissions": {
    "required": ["none"]
  }
  ```
- **Source code upload**: Select **No** (no minification, transpilation, or bundling is performed; all files in the zip are plain ES modules copied directly from `extension/`).
- **Notes for Reviewers**: Paste the contents of `extension/store/reviewer-notes.md`.

---

## 4. Packaging Procedure & Verification Record

### Build & Verify Commands (Zero Dependencies)

From the repository root:

```bash
npm --prefix extension run build
npm --prefix extension run check
npm --prefix extension test
unzip -t extension/dist/biblioflow-clipper-chrome-$(cat VERSION).zip
unzip -t extension/dist/biblioflow-clipper-firefox-$(cat VERSION).zip
```

*(Equivalent direct Node command: `node extension/build.mjs` and `node scripts/check-extension.mjs`. Generated files live under `extension/dist/`, which is listed in `.gitignore` and must never be committed.)*

### Verification Record (`VERSION = 0.5.0`, 2026-12-30)

- **Built archives** (`extension/dist/`, gitignored):
  - `biblioflow-clipper-chrome-0.5.0.zip`: `25,891` bytes (20 files, `56,144` bytes uncompressed)
  - `biblioflow-clipper-firefox-0.5.0.zip`: `25,983` bytes (20 files, `56,362` bytes uncompressed)
- **Archive contents (identical 20 files in both zips; only `manifest.json` differs)**:
  - `manifest.json` (Chrome: 918 B, Firefox: 1,136 B)
  - `_locales/en/messages.json`, `_locales/ja/messages.json`
  - `icons/icon-16.png`, `icons/icon-48.png`, `icons/icon-96.png`, `icons/icon-128.png`
  - `popup.html`, `popup.js`, `options.html`, `options.js`, `ui.css`
  - `src/api.js`, `src/background.js`, `src/bytes.js`, `src/extract.js`, `src/page.js`, `src/save.js`, `src/settings.js`, `src/ui.js`
- **Automated checks**:
  - `npm --prefix extension run check` (`scripts/check-extension.mjs`): passed (zero dependencies, 20 allowlisted files in each zip; no `test/`, `store/`, `package.json`, `build.mjs`, `manifest.mjs`, or dotfiles).
  - `unzip -t` on both zips: `No errors detected in compressed data`.
  - `npm --prefix extension test`: all unit, manifest, i18n, and cross-file consistency tests pass.
  - `python3 scripts/check-private-info.py`: passed (0 findings).

---

## 5. Maintainer Checklist (Remaining Manual Steps)

Everything below requires maintainer decisions, accounts, billing, or external submission and is intentionally not executed by agents.

### Pre-Submission Decisions (**保守者判断待ち**)

- [ ] **Privacy Policy public URL（保守者判断待ち）**: Publish `extension/store/privacy.md` at `https://biblioflow.pathvector.dev/privacy` (via `biblioflow-web`, recommended) or confirm using `https://github.com/pathvector-studio/biblioflow/blob/main/extension/store/privacy.md`.
- [ ] **CWS Data Usage checkbox choice（保守者判断待ち）**: Decide between Option A (check `Website content` to avoid CWS bounce for off-device transmission to a self-hosted server) and Option B (leave all boxes unchecked and explain in Reviewer Notes; see Section 3).
- [ ] **Firefox `strict_min_version` (`extension/manifest.mjs`)（保守者判断待ち）**: Decide whether to keep `"128.0"` (ESR 128 support; `web-ext lint` shows 2 compatibility warnings for `data_collection_permissions`) or bump to `"140.0"` / `"142.0"` (0 `web-ext lint` warnings; see `specs/dist-clients.md` R8).
- [ ] **Temporary demo server for store reviewers（保守者判断待ち）**: Decide whether to submit with `extension/store/reviewer-notes.md` + screenshots only, or also provide a temporary review-period test account/server (`specs/dist-clients.md`「承認時に決めること」5).
- [ ] **Review store copy & screenshots**: Final read-through of Section 3 above, `extension/store/listing-ja.md` (if adding Japanese localization on CWS/AMO), and the PNGs in `extension/store/screenshots/` and `extension/store/assets/`.
- [ ] **Firefox real-browser verification (R11, recommended)**: Load `extension/dist/firefox/manifest.json` via `about:debugging#/runtime/this-firefox` and run the 5-step check in `specs/dist-clients.md` ("Firefox R11 事前確認の手順"), recording the result.

### Chrome Web Store Submission

- [ ] Register / sign in to the [Chrome Web Store Developer Dashboard](https://chrome.google.com/webstore/devconsole) (one-time $5 registration fee, identity verification, EU DSA non-trader / trader declaration).
- [ ] Build the latest release zip locally (`npm --prefix extension run build && npm --prefix extension run check`).
- [ ] Create a new item and upload `extension/dist/biblioflow-clipper-chrome-<version>.zip`.
- [ ] Fill **Store listing**:
  - Name, Short description, Detailed description (Section 3; optionally add Japanese locale from `extension/store/listing-ja.md`).
  - Category (`Workflow & Planning` under Productivity), Language (`English`, plus `Japanese` if localized).
  - Store icon: `extension/store/assets/store-icon-128.png` (`128×128`, 96×96 artwork + 16 px transparent padding per CWS guideline).
  - Screenshots: `extension/store/screenshots/01-popup-on-paper.png`, `02-saved-open-in-biblioflow.png`, `03-settings.png` (`1280×800`).
  - Small promo tile: `extension/store/assets/promo-small-440x280.png` (`440×280`).
  - Marquee promo tile (optional): `extension/store/assets/promo-marquee-1400x560.png` (`1400×560`).
  - Run `node extension/store/assets/verify.mjs` first (all images must pass).
  - Homepage URL & Support URL (Section 3).
- [ ] Fill **Privacy practices**:
  - Single purpose statement (Section 3).
  - Permission justifications for `activeTab`, `scripting`, `storage`, `optional_host_permissions`, and "Not using remote code" (Section 3).
  - Data usage checkboxes (none collected) and 3 certifications (Section 3).
  - Privacy policy URL.
- [ ] Paste `extension/store/reviewer-notes.md` into the reviewer instructions field (if prompted / under Test instructions).
- [ ] Click **Submit for review** and respond to any reviewer feedback.

### Firefox Add-ons (AMO) Submission

- [ ] Register / sign in to [Mozilla Add-ons Developer Hub](https://addons.mozilla.org/developers/).
- [ ] Build the latest release zip locally (`npm --prefix extension run build && npm --prefix extension run check`), and optionally run `npx -y web-ext@10.10.0 lint --source-dir extension/dist/firefox` to double-check lint output.
- [ ] Submit a new add-on ("On this site"), upload `extension/dist/biblioflow-clipper-firefox-<version>.zip`.
- [ ] When asked whether source code submission is needed: select **No** (plain unminified ES modules, zero dependencies).
- [ ] Paste `extension/store/reviewer-notes.md` into **Notes to Reviewer**.
- [ ] Fill **Listing details**:
  - Name, Summary, Description (Section 3; optionally add Japanese locale from `extension/store/listing-ja.md`).
  - Category (`Bookmarks`, optional secondary `Other`), License (`MIT`), Homepage URL, Support URL.
  - Privacy Policy (paste `extension/store/privacy.md` or link to the public URL).
  - Icon (`extension/icons/icon-128.png`) and Screenshots (`extension/store/screenshots/01-*.png`–`03-*.png`).
- [ ] Click **Submit** and respond to any reviewer feedback.

### Post-Approval Follow-up

- [ ] Install the published extension from both CWS and AMO in clean browser profiles and smoke-test saving a paper.
- [ ] Add CWS and AMO install links to `README.md` and `biblioflow-web`.
- [ ] Update `RELEASING.md` v1.0 criterion 6 status once CWS, AMO, and PyPI (`biblioflow-mcp`) are all published.
