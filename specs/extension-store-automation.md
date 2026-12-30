# Browser Extension Store Submission Automation (Chrome Web Store & Firefox AMO)

> Status: **Draft (2026-12-30)**. Not active until the maintainer completes Section 2. Nothing has been submitted.
>
> Related: `.github/workflows/publish-extension.yml`, `scripts/publish-extension.mjs`, `specs/extension-store-listing.md` (listing copy, privacy answers, the manual first submission), `extension/store/`, `.github/workflows/publish-mcp.yml` (same trigger and gate style).

## 1. What it does

On a push of a stable release tag `vX.Y.Z` (`-rc.N` prereleases are ignored), `publish-extension.yml`:

1. **build** (`contents: read`): checks the tag format and `scripts/version.py check --tag`, runs the extension tests, `node extension/build.mjs`, `node scripts/check-extension.mjs` (no dependencies, zip contents allow-list), and `node scripts/publish-extension.mjs verify <tag>` (MV3, manifest version = `VERSION` = tag, Firefox gecko id present, no `browser_specific_settings` in the Chrome zip). Uploads both zips as an artifact (7 days).
2. **chrome-web-store** (environment `chrome-web-store`, `permissions: {}`): after a reviewer approves, exchanges the refresh token for an access token, uploads the zip to the existing item, waits for the upload to finish, then calls publish (`DEFAULT_PUBLISH`: goes live automatically when the review passes).
3. **firefox-amo** (environment `firefox-amo`, `permissions: {}`): after a reviewer approves, uploads the zip to AMO (`channel=listed`), waits for validation, then creates a new version of the existing add-on (identified by the gecko id `{6e3f1c52-8b7a-4d4e-9a55-3b1c0a7d2f10}` from the manifest).

The two submit jobs are independent: approving / failing one does not affect the other.

`workflow_dispatch`:
- `dry_run` (default **true**): build + validate only; the submit jobs are skipped and need no secrets. `tag` may be empty (builds the selected ref without the tag check).
- `dry_run=false` + `tag=vX.Y.Z`: fallback for a failed tag run (e.g. a missing secret). Same environment gates. Run it from the tag so the environments' deployment-tag rule (`v*.*.*`) allows it.

No new dependencies: `scripts/publish-extension.mjs` uses only Node 22 built-ins (`fetch`, `FormData`, `crypto`). `web-ext sign` was not used to avoid adding an npm dependency to CI.

Missing secrets are a hard failure (`::error::missing required secret(s): ...`), never a silent skip. Secret values are never printed; API errors print the response body (which does not echo credentials).

### APIs used

| Store | Step | Endpoint |
|---|---|---|
| CWS | token | `POST https://oauth2.googleapis.com/token` (`grant_type=refresh_token`, scope granted at consent time: `https://www.googleapis.com/auth/chromewebstore`) |
| CWS | upload | `POST https://chromewebstore.googleapis.com/upload/v2/publishers/{publisherId}/items/{itemId}:upload` (body: zip) |
| CWS | status | `GET https://chromewebstore.googleapis.com/v2/publishers/{publisherId}/items/{itemId}:fetchStatus` (while `uploadState` is `IN_PROGRESS`) |
| CWS | publish | `POST https://chromewebstore.googleapis.com/v2/publishers/{publisherId}/items/{itemId}:publish` (`{"publishType":"DEFAULT_PUBLISH"}`) |
| AMO | upload | `POST https://addons.mozilla.org/api/v5/addons/upload/` (multipart `upload`, `channel=listed`) |
| AMO | status | `GET https://addons.mozilla.org/api/v5/addons/upload/{uuid}/` (until `processed`; must be `valid`) |
| AMO | version | `POST https://addons.mozilla.org/api/v5/addons/addon/{guid}/versions/` (`{"upload": uuid}`; license and listing inherited) |
| AMO | auth | `Authorization: JWT <HS256 token>` with `iss` = issuer, random `jti`, `iat`, `exp = iat + 60` |

The Chrome Web Store API v1.1 (`www.googleapis.com/chromewebstore/v1.1`) is deprecated in favor of v2, so v2 is used (it needs the publisher ID in addition to the item ID). **Verify these endpoints against the official docs on the first real run** (https://developer.chrome.com/docs/webstore/api, https://mozilla.github.io/addons-server/topics/api/addons.html); they were written from documentation knowledge, not exercised against the live services.

## 2. Maintainer setup (one time, before the next stable tag)

Do these in order. Until they are done, a stable tag push will run the build job and then fail the submit jobs on missing secrets (and GitHub auto-creates the environments **without** protection rules — set them up first).

### 2.1 First submission (manual)

Follow `specs/extension-store-listing.md` Section 5 for both stores. The API can only update existing items:
- CWS assigns the **item ID** (32 letters `a`–`p`) on the first upload. Copy it from the Developer Dashboard URL / item page.
- CWS **publisher ID**: Developer Dashboard → Account (or the `publishers/<id>` part of the dashboard URL).
- AMO: the add-on is created by the first submission; the API addresses it by the gecko id in the manifest (no extra setting).

### 2.2 Chrome Web Store credentials

1. Google Cloud Console → create (or pick) a project → enable **Chrome Web Store API**.
2. OAuth consent screen: type *External*, add your Google account as a test user, **publish the app to "In production"** (a refresh token issued while the consent screen is in *Testing* expires after 7 days).
3. Credentials → Create OAuth client ID. Type *Web application* with redirect URI `https://developers.google.com/oauthplayground` (or *Desktop app* with a loopback flow) → gives `CWS_CLIENT_ID`, `CWS_CLIENT_SECRET`.
4. Get a refresh token with the account that owns the CWS item, scope `https://www.googleapis.com/auth/chromewebstore` (e.g. OAuth 2.0 Playground → settings → "Use your own OAuth credentials" → authorize the scope → exchange code) → `CWS_REFRESH_TOKEN`. Revoke the Playground's access afterwards only if you used the Playground's own client (not needed with your own client).
5. Store the client secret and refresh token in 1Password (they cannot be regenerated identically).

### 2.3 Firefox AMO credentials

1. https://addons.mozilla.org/developers/addon/api/key/ (signed in as an add-on owner) → **Generate new credentials**.
2. "JWT issuer" → `AMO_JWT_ISSUER`, "JWT secret" → `AMO_JWT_SECRET`. Store both in 1Password.

### 2.4 GitHub Environments

Settings → Environments:

| Environment | Protection | Secrets |
|---|---|---|
| `chrome-web-store` | Required reviewers (maintainer); Deployment branches and tags: *Selected* → tag pattern `v*.*.*`; disallow admins bypass if desired | `CWS_CLIENT_ID`, `CWS_CLIENT_SECRET`, `CWS_REFRESH_TOKEN`, `CWS_PUBLISHER_ID`, `CWS_ITEM_ID` |
| `firefox-amo` | same | `AMO_JWT_ISSUER`, `AMO_JWT_SECRET` |

Store them as **environment** secrets (not repository secrets) so only the gated job can read them. `CWS_PUBLISHER_ID` / `CWS_ITEM_ID` are not sensitive, but keeping them as environment secrets keeps all store settings in one place and makes the missing-value check uniform.

### 2.5 First automated run checklist

- [ ] Run the workflow manually with `dry_run=true` (no tag) on `main`: build job green, submit jobs skipped.
- [ ] Bump `VERSION` above the version already in both stores (the stores reject a version that is not higher).
- [ ] Push the stable tag (per `RELEASING.md`), approve `chrome-web-store` and `firefox-amo`.
- [ ] Check the job logs: CWS `state` (expect a pending-review state), AMO version created.
- [ ] Confirm in both dashboards that the new version is in review, and that listing copy / screenshots are unchanged.
- [ ] Record any endpoint/field correction needed against the live API in this spec.

## 3. What stays manual

- The store review itself, and responding to reviewer feedback / rejections.
- Listing copy, screenshots, promo tiles, store icon, categories, privacy practices / data-usage answers, privacy policy URL — edit them in the dashboards (`extension/store/` is the source). The workflow only uploads the package.
- The **trader / non-trader declaration** (EU DSA) and developer account verification on CWS; AMO account settings.
- Reviewer notes for a version: AMO keeps the add-on-level notes; if a release needs new notes, add them in the AMO dashboard. CWS test instructions are on the item.
- Approving each environment run (deliberately a human gate).

## 4. Risks

- **Refresh token expiry / revocation**: Google refresh tokens stop working if the consent screen is left in *Testing* (7 days), the user revokes access, the password is changed (for some scopes), the token is unused for 6 months, or the client secret is rotated. Symptom: `CWS token refresh: HTTP 400 ... invalid_grant`. Fix: repeat 2.2 step 4 and update `CWS_REFRESH_TOKEN`, then re-run via `workflow_dispatch` (`dry_run=false`, same tag).
- **AMO key leak / rotation**: regenerating credentials on AMO invalidates the old pair; update both secrets together.
- **Review rejection**: the job only reports the submission state; a rejection arrives by e-mail / dashboard later. Fix the issue, bump to a new patch version and tag again (a rejected version number cannot be resubmitted on AMO; CWS also requires a higher version for a new upload).
- **Partial submission**: one store can succeed while the other fails. Re-run only the failed job (GitHub "Re-run failed jobs") or `workflow_dispatch` with `dry_run=false`; uploading the same version again to the store that already has it fails harmlessly (version must increase).
- **Pending review blocks uploads (CWS)**: an item already in review may reject a new upload; wait for or cancel the pending review in the dashboard, then re-run.
- **API drift**: CWS v2 / AMO v5 field names could change; failures print the response body. Update `scripts/publish-extension.mjs` and Section 1.
- **Supply chain**: the submit jobs check out only `scripts/publish-extension.mjs` and `VERSION` (sparse) and submit the zip built and verified in the build job; actions are pinned by SHA. A compromised tag would still need an environment approval.

## 5. Rollback

Neither store supports deleting a published version back to the previous package by API.
- **CWS**: if the bad version is still in review, cancel the review in the dashboard. If it is live, either use the dashboard's rollback to the previous version (where offered) or ship a fixed higher version (revert the commit, bump patch, tag). Unpublishing the item is a last resort (users keep the installed version).
- **AMO**: if still awaiting review, delete/disable that version in the Developer Hub. If approved, disable the bad version (users fall back to the previous approved version on next update check) and ship a fixed higher version.
- To stop automation entirely: remove the environment secrets, or disable the workflow (Actions → Publish browser extension to stores → Disable). The build job keeps working for dry runs.
