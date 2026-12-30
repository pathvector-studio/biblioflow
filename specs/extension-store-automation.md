# Browser Extension Store Submission Automation (Chrome Web Store First, Firefox AMO Deferred)

> Status: **Chrome-ready draft (2026-12-31)**.
> - **Chrome Web Store (CWS)**: initial review passed and published (**BiblioFlow Clipper `0.5.0`**, Item ID `pocegcmegkelkbabfbicaachflcgccgn`). Automated submission is prepared for Chrome first; inactive until the maintainer completes Section 3 (nothing submitted by automation).
> - **Firefox AMO**: initial review pending. Per maintainer decision (2026-12-31), tag pushes do **not** submit to AMO; `firefox-amo` only runs when explicitly chosen via manual `workflow_dispatch`, and will be added to tag pushes after AMO review passes.
>
> Related: `.github/workflows/publish-extension.yml`, `scripts/publish-extension.mjs`, `specs/extension-store-listing.md` (listing copy, privacy answers, manual first submission), `extension/store/`, `.github/workflows/publish-mcp.yml` (same trigger and gate style).

---

## 1. What the workflow does

On a push of a stable release tag `vX.Y.Z` (`-rc.N` prereleases are ignored), `.github/workflows/publish-extension.yml` runs:

1. **`build`** (`contents: read`): validates the tag format and `scripts/version.py check --tag`, runs `node --test 'extension/test/*.test.js'`, builds both zips (`node extension/build.mjs`), verifies zero dependencies and zip contents allow-list (`node scripts/check-extension.mjs`), and runs `node scripts/publish-extension.mjs verify <tag>` (MV3, manifest version = `VERSION` = tag, Firefox gecko ID present, no `browser_specific_settings` in the Chrome zip). Uploads both zips as an artifact (7 days).
2. **`chrome-web-store`** (environment `chrome-web-store`, `permissions: {}`): runs on stable tag pushes (and on `workflow_dispatch` with `dry_run=false` and `target` in `chrome-only` / `both`). After a maintainer approves the environment gate, exchanges the OAuth2 refresh token for an access token, uploads the Chrome zip to the existing item via CWS API v2, polls until upload processing succeeds, and calls `:publish` (`DEFAULT_PUBLISH`).
3. **`firefox-amo`** (environment `firefox-amo`, `permissions: {}`): **never runs on tag push while AMO initial review is pending.** Only runs on `workflow_dispatch` with `dry_run=false` and `target=firefox-only` or `both`, behind the `firefox-amo` approval gate. Uploads the Firefox zip to AMO API v5 (`channel=listed`), waits for validation, and creates a new version on the existing add-on (gecko ID `{6e3f1c52-8b7a-4d4e-9a55-3b1c0a7d2f10}`).

### `workflow_dispatch` modes

| Inputs | `build` | `chrome-web-store` | `firefox-amo` | Secrets needed |
|---|---|---|---|---|
| `dry_run=true` (default), `tag` empty or `vX.Y.Z` | Runs (tag check skipped if `tag` empty) | Skipped | Skipped | **None** |
| `dry_run=false`, `tag=vX.Y.Z`, `target=chrome-only` (default) | Runs | Runs (approval gate) | Skipped | `chrome-web-store` env |
| `dry_run=false`, `tag=vX.Y.Z`, `target=firefox-only` | Runs | Skipped | Runs (approval gate) | `firefox-amo` env |
| `dry_run=false`, `tag=vX.Y.Z`, `target=both` | Runs | Runs (approval gate) | Runs (approval gate) | Both envs |

Run `workflow_dispatch` with `dry_run=false` from the target tag ref so the environment's deployment-tag rule (`v*.*.*`) permits it.

No new dependencies: `scripts/publish-extension.mjs` uses only Node 22 built-ins (`fetch`, `FormData`, `crypto`, `zlib`). Missing secrets fail immediately (`::error::missing required secret(s): ...`), never silently skip. Secret values are never printed.

---

## 2. Chrome Web Store API v2 Specification (Current)

The legacy v1.1 API (`www.googleapis.com/chromewebstore/v1.1`) is deprecated. `scripts/publish-extension.mjs` uses **Chrome Web Store API v2** (`https://chromewebstore.googleapis.com`):

- **Publisher ID is required in v2**: unlike v1.1 (which addressed items by item ID alone), every v2 resource path uses `publishers/{publisherId}/items/{itemId}`. Both `CWS_PUBLISHER_ID` (UUID from Developer Dashboard → Account) and `CWS_ITEM_ID` (`pocegcmegkelkbabfbicaachflcgccgn`) are mandatory.
- **Existing items only**: API v2 does not support creating new store items. BiblioFlow Clipper `0.5.0` is already published on CWS, so API updates are ready.
- **Required OAuth 2.0 scope**: `https://www.googleapis.com/auth/chromewebstore` (read/write). The `.readonly` scope (`.../chromewebstore.readonly`) cannot upload or publish.
- **OAuth token exchange**: `POST https://oauth2.googleapis.com/token` with `application/x-www-form-urlencoded` body (`grant_type=refresh_token`, `client_id`, `client_secret`, `refresh_token`).
- **API v2 endpoints and fields used**:

| Step | Method & Endpoint | Request / Key Response Fields |
|---|---|---|
| Token | `POST https://oauth2.googleapis.com/token` | `grant_type=refresh_token` → `access_token` |
| Upload | `POST https://chromewebstore.googleapis.com/upload/v2/publishers/{publisherId}/items/{itemId}:upload` | `Authorization: Bearer <token>`, `Content-Type: application/zip`, raw zip body → `uploadState` (`IN_PROGRESS` / `SUCCEEDED` / `FAILED`), `crxVersion` |
| Poll status | `GET https://chromewebstore.googleapis.com/v2/publishers/{publisherId}/items/{itemId}:fetchStatus` | Polled every 10 s (up to 10 min) while `uploadState == "IN_PROGRESS"` → `lastAsyncUploadState` (`IN_PROGRESS` / `SUCCEEDED` / `FAILED`) |
| Publish | `POST https://chromewebstore.googleapis.com/v2/publishers/{publisherId}/items/{itemId}:publish` | JSON `{"publishType": "DEFAULT_PUBLISH"}` (auto-publishes after review passes; `STAGED_PUBLISH` holds for manual release) → `state` |

- **Required GitHub Environment Secrets (`chrome-web-store`)**:

| Secret name | What it holds | Sensitive? |
|---|---|---|
| `CWS_CLIENT_ID` | Google Cloud OAuth 2.0 client ID | Low (keep in env secret) |
| `CWS_CLIENT_SECRET` | Google Cloud OAuth 2.0 client secret | **Yes** (never log/commit) |
| `CWS_REFRESH_TOKEN` | OAuth 2.0 refresh token for the item-owning Google account (`chromewebstore` scope) | **Yes** (never log/commit) |
| `CWS_PUBLISHER_ID` | CWS Developer Dashboard Publisher ID (UUID) | Low (keep in env secret) |
| `CWS_ITEM_ID` | Published CWS Item ID (`pocegcmegkelkbabfbicaachflcgccgn`) | Public (keep in env secret for uniform config) |

*(Reference docs: https://developer.chrome.com/docs/webstore/api — verify response fields on the first real automated run and record any adjustment here.)*

### Firefox AMO API v5 (for reference when AMO review passes)

| Step | Method & Endpoint | Notes |
|---|---|---|
| Auth | `Authorization: JWT <HS256>` | `iss` = `AMO_JWT_ISSUER`, signed with `AMO_JWT_SECRET`, random `jti`, `iat`, `exp = iat + 60` |
| Upload | `POST https://addons.mozilla.org/api/v5/addons/upload/` | Multipart `upload` (zip), `channel=listed` |
| Status | `GET https://addons.mozilla.org/api/v5/addons/upload/{uuid}/` | Poll until `processed == true`; requires `valid == true` |
| Version | `POST https://addons.mozilla.org/api/v5/addons/addon/{guid}/versions/` | `{"upload": uuid}`; listing/license inherited from existing add-on |

Secrets needed later on `firefox-amo`: `AMO_JWT_ISSUER`, `AMO_JWT_SECRET`.

---

## 3. Maintainer Remaining Setup — One-Page Runbook (Chrome First)

Complete steps 3.1–3.4 **before pushing the next stable release tag** after PR #331 is merged (otherwise GitHub auto-creates the `chrome-web-store` environment without protection rules and the job fails on missing secrets). Do not paste secret values into chat, issues, PRs, or the repository.

### 3.1 Google Cloud Project & OAuth Client

- [ ] Open [Google Cloud Console](https://console.cloud.google.com/) and create (or select) a project dedicated to BiblioFlow release automation.
- [ ] Enable **Chrome Web Store API** (*APIs & Services → Library → Chrome Web Store API → Enable*).
- [ ] Configure **OAuth consent screen** (*Google Auth Platform / OAuth consent screen*):
  - User Type: **External**.
  - Add the Google account that owns the CWS item as a test user (if prompted).
  - **Publish the app to "In production"** — critical: refresh tokens issued while the consent screen is in *Testing* expire after 7 days.
- [ ] Create OAuth credentials (*Clients / Credentials → Create OAuth client ID*):
  - Application type: **Web application** (recommended for OAuth 2.0 Playground).
  - Authorized redirect URI: `https://developers.google.com/oauthplayground` (alternatively, use **Desktop app** with a local loopback script).
  - Save the issued **Client ID** (`CWS_CLIENT_ID`) and **Client Secret** (`CWS_CLIENT_SECRET`) in 1Password.

### 3.2 Obtain OAuth Refresh Token

- [ ] Open [OAuth 2.0 Playground](https://developers.google.com/oauthplayground/).
- [ ] Click the gear icon (**OAuth 2.0 Configuration**, top right):
  - Check **Use your own OAuth credentials**.
  - Enter your `CWS_CLIENT_ID` and `CWS_CLIENT_SECRET`.
- [ ] In **Step 1 (Select & authorize APIs)**, type the scope:
  `https://www.googleapis.com/auth/chromewebstore`
  and click **Authorize APIs**.
- [ ] Sign in with the Google account that owns BiblioFlow Clipper on the Chrome Web Store and grant access (if Google shows an unverified-app warning for your own Cloud project, continue via *Advanced*).
- [ ] In **Step 2 (Exchange authorization code for tokens)**, click **Exchange authorization code for tokens**.
- [ ] Copy the returned **Refresh token** (`CWS_REFRESH_TOKEN`) directly into 1Password.

### 3.3 Confirm CWS Publisher ID & Item ID

- [ ] Open [Chrome Web Store Developer Dashboard](https://chrome.google.com/webstore/devconsole) → **Account** (or inspect `publishers/<id>` in the dashboard URL) and copy your **Publisher ID** (UUID) → `CWS_PUBLISHER_ID`.
- [ ] Confirm **Item ID** for BiblioFlow Clipper (`0.5.0`, already live): `pocegcmegkelkbabfbicaachflcgccgn` → `CWS_ITEM_ID`.

### 3.4 Create GitHub Environment & Register Secrets

- [ ] Go to GitHub repository **Settings → Environments → New environment** and create **`chrome-web-store`**.
- [ ] Configure deployment protection rules on `chrome-web-store`:
  - **Required reviewers**: add maintainer (yourself).
  - **Deployment branches and tags**: select *Selected branches and tags* → add tag pattern `v*.*.*`.
  - Optionally disable admin bypass so every submission requires explicit approval.
- [ ] Under **Environment secrets** (NOT repository secrets) of `chrome-web-store`, add all 5 secrets:
  1. `CWS_CLIENT_ID`
  2. `CWS_CLIENT_SECRET`
  3. `CWS_REFRESH_TOKEN`
  4. `CWS_PUBLISHER_ID`
  5. `CWS_ITEM_ID`
- *(Do not create `firefox-amo` yet; wait until AMO initial review passes.)*

### 3.5 Verify Dry Run & First Automated Chrome Release

- [ ] After merging PR #331, run **Actions → Publish browser extension to stores → Run workflow** with defaults (`dry_run=true`, `tag` empty) on `main`: confirm `build` is green and both submit jobs are skipped without any secrets.
- [ ] On the next stable release (version strictly higher than `0.5.0`, e.g. `v0.5.2` or `v0.6.0`), push the tag per `RELEASING.md`.
- [ ] Confirm `firefox-amo` is skipped and `chrome-web-store` pauses for approval.
- [ ] Approve `chrome-web-store` and check the job log for `CWS upload succeeded` and `CWS submitted for review: state ...`.
- [ ] Confirm in the CWS Developer Dashboard that the new version is in review and listing copy / screenshots are unchanged.
- [ ] Record any live API response-field adjustments in Section 2.

---

## 4. Enabling Firefox AMO Later (After Initial Review Passes)

Once Mozilla approves the initial `0.5.0` AMO submission:

1. Sign in at https://addons.mozilla.org/developers/addon/api/key/ as the add-on owner → **Generate new credentials** → save **JWT issuer** (`AMO_JWT_ISSUER`) and **JWT secret** (`AMO_JWT_SECRET`) in 1Password.
2. Create GitHub Environment **`firefox-amo`** with the same protection rules (`Required reviewers`, tag pattern `v*.*.*`) and register `AMO_JWT_ISSUER` and `AMO_JWT_SECRET` as environment secrets.
3. Test once via `workflow_dispatch` on a new stable tag (`dry_run=false`, `target=firefox-only`) and verify the new version appears in AMO Developer Hub.
4. Update `.github/workflows/publish-extension.yml` so `firefox-amo` also triggers on `github.event_name == 'push'`.

---

## 5. What stays manual

- The store review itself, and responding to reviewer feedback / rejections.
- Listing copy, screenshots, promo tiles, store icon, categories, privacy practices / data-usage answers, privacy policy URL — edit them in the dashboards (`extension/store/` is the source). The workflow only uploads the package.
- The **trader / non-trader declaration** (EU DSA) and developer account verification on CWS; AMO account settings.
- Reviewer notes for a version (CWS test instructions are on the item; AMO keeps add-on-level notes).
- Approving each environment run (deliberately a human gate).

---

## 6. Risks & Rollback

### Risks

- **Refresh token expiry / revocation**: Google refresh tokens stop working if the consent screen is left in *Testing* (7 days), access is revoked, the token is unused for 6 months, or the client secret is rotated. Symptom: `CWS token refresh: HTTP 400 ... invalid_grant`. Fix: repeat Section 3.2, update `CWS_REFRESH_TOKEN`, and re-run via `workflow_dispatch` (`dry_run=false`, `target=chrome-only`, same tag).
- **Review rejection**: the job only reports the submission state; a rejection arrives later by e-mail / dashboard. Fix the issue, bump to a new patch version and tag again (CWS requires a strictly higher version for a new upload).
- **Pending review blocks uploads (CWS)**: an item already in review may reject a new upload; wait for or cancel the pending review in the dashboard, then re-run.
- **API drift**: CWS v2 / AMO v5 field names could change; failures print the response body (never secrets). Update `scripts/publish-extension.mjs` and Section 2.
- **Supply chain**: the submit jobs check out only `scripts/publish-extension.mjs` and `VERSION` (sparse) and submit the zip built and verified in `build`; actions are pinned by SHA. A compromised tag still requires human environment approval.

### Rollback

Neither store supports deleting a published version back to the previous package by API.
- **CWS**: if the bad version is still in review, cancel the review in the dashboard. If it is live, either use the dashboard's rollback to the previous version (where offered) or ship a fixed higher version (revert, bump patch, tag). Unpublishing the item is a last resort (users keep the installed version).
- **AMO** (once enabled): if awaiting review, delete/disable that version in Developer Hub; if approved, disable the bad version and ship a fixed higher version.
- To stop automation entirely: remove the environment secrets, or disable the workflow (*Actions → Publish browser extension to stores → Disable*). The `build` job keeps working for dry runs.
