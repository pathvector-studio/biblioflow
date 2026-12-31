# Chrome Web Store — "Privacy practices" Form Answers (Final)

Decided 2026-12-30 (maintainer: "Option A"). Paste these answers into the Chrome Web Store Developer Dashboard → item → **Privacy practices**. They match `extension/store/privacy.md` (published at <https://biblioflow.pathvector.dev/privacy>) and `extension/store/reviewer-notes.md`. If the extension's behavior changes, update all three together.

Why Option A: the extension reads the active tab and sends metadata/PDFs and a token off the device. Even though the destination is the user's own self-hosted server (not the developer), leaving every box unchecked risks a "disclosures do not match extension behavior" rejection. Declaring the two categories that are actually handled is accurate and has the lowest rejection risk.

## Single purpose

```text
Save bibliographic metadata and PDFs of academic papers from the active browser tab to the user's own self-hosted Biblitide server when the user clicks the toolbar button.
```

## Permission justifications

- **activeTab**
  ```text
  Reads the active tab's URL, title, and bibliographic metadata only when the user explicitly clicks the extension toolbar button.
  ```
- **scripting**
  ```text
  Executes a one-shot script in the active tab on user click to extract bibliographic metadata (citation_*, dc.*, prism.*, DOI, arXiv ID) and, when the user clicks Save, fetch the paper's PDF using the user's own browser session. No persistent content scripts are injected, and no credentials or API tokens are ever passed to page scripts.
  ```
- **storage**
  ```text
  Stores the user's self-hosted Biblitide server URL, Personal Access Token, optional Cloudflare Access service token, maximum PDF upload size, and last selected workspace locally in the browser profile's local extension storage area. Nothing is synced to external cloud services.
  ```
- **Host permission (optional_host_permissions: https://*/*, http://*/*)**
  ```text
  Biblitide is self-hosted, so each user runs their own server at a different hostname or local address (such as localhost, a LAN address, or a custom domain) that is unknown at build time. The extension requests no host permissions at install time and requests host access at runtime only for the single origin entered by the user in Settings.
  ```
- **Remote code**: **No, I am not using remote code.**
  ```text
  All code is plain local JavaScript (ES modules) bundled in the package, with zero third-party dependencies.
  ```

## Data usage — what user data do you plan to collect from users now or in the future?

| Category | Answer | Why |
|---|---|---|
| Personally identifiable information | ☐ | Not handled. |
| Health information | ☐ | Not handled. |
| Financial and payment information | ☐ | Not handled. |
| **Authentication information** | **☑** | The user's Biblitide Personal Access Token and optional Cloudflare Access service token: stored only in local extension storage, sent only as request headers to the user's configured Biblitide server origin, never exposed to web pages, not forwarded across redirects. |
| Personal communications | ☐ | Not handled. |
| Location | ☐ | Not handled. |
| Web history | ☐ | No browsing history is read or kept; only the tab the user clicked on, at that moment. |
| User activity | ☐ | No clicks, keystrokes, or usage are monitored or recorded. |
| **Website content** | **☑** | On toolbar click, the active tab's bibliographic metadata (title, authors, year, DOI/arXiv ID, PDF link, page URL); on Save, that metadata and the PDF, sent only to the user's own Biblitide server. |

If the dashboard asks for a description of how the checked data is used, paste:

```text
Website content and authentication information are used only to save the paper the user chose to the Biblitide server that the user runs and configured. The extension sends them only to that server, only when the user clicks the toolbar button, Save, or Test connection. The developer (Storydrift) operates no server and receives no data; nothing is sold, shared with third parties, or used for advertising, analytics, or any other purpose.
```

## Certifications (check all three)

- [x] I do not sell or transfer user data to third parties, outside of the approved use cases
- [x] I do not use or transfer user data for purposes that are unrelated to the item's single purpose
- [x] I do not use or transfer user data to determine creditworthiness or for lending purposes

## Privacy policy URL

```text
https://biblioflow.pathvector.dev/privacy
```

## Test instructions (if the dashboard offers a field)

Paste the contents of `extension/store/reviewer-notes.md` (no test account is provided; Sections 5 and 6 explain how to test without one and how to start a local server).
