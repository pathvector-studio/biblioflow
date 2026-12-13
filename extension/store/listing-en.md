# BiblioFlow Clipper — Store Listing (English)

Draft copy for the Chrome Web Store and Firefox Add-ons (AMO).

## Metadata

- **Name**: BiblioFlow Clipper
- **Short description / Summary** (61 chars; CWS limit 132 chars, AMO limit 250 chars):
  > Save the paper you are reading to your own BiblioFlow server.
- **Category**:
  - Chrome Web Store: `Productivity` (or `Workflow & Planning`)
  - Firefox AMO: `Research & Reference` (or `Bookmarks` / `Tabs`)
- **Homepage URL**: `https://biblioflow.pathvector.dev`
- **Support URL**: `https://github.com/pathvector-studio/biblioflow/issues`
- **Source code**: `https://github.com/pathvector-studio/biblioflow` (MIT License)

## Detailed Description

BiblioFlow Clipper saves academic papers from your browser directly to your own self-hosted [BiblioFlow](https://biblioflow.pathvector.dev) server with one click.

### How it works

1. Open an academic paper page (arXiv, publisher pages, institutional repositories, or direct PDF links).
2. Click the **BiblioFlow Clipper** toolbar button.
3. The extension reads the active tab's bibliographic metadata (`citation_*`, `dc.*`, `prism.*`, DOI, arXiv ID, or PDF link) and previews it in the popup.
4. Choose a BiblioFlow workspace and click **Save**:
   - If the PDF is accessible in your browser session (including via your university or institutional subscription), the extension fetches the PDF and uploads it to your BiblioFlow server.
   - If the PDF is not accessible (e.g., paywalled), the paper's bibliographic metadata is saved to your BiblioFlow **Wishlist** so you can attach the PDF later.
   - If the paper already exists in your wishlist, uploading the PDF automatically attaches it to the existing entry.

### Key properties

- **Self-hosted only**: Connects solely to the BiblioFlow server URL you configure. Requires a running BiblioFlow instance and a Personal Access Token (`read:papers`, `write:papers`).
- **Cloudflare Access compatible**: Works automatically with your browser's Cloudflare Access session cookie, or with an optional Cloudflare Access service token in Settings.
- **Minimal, on-demand permissions**: No persistent content scripts and no install-time host permissions. Pages are read only when you click the toolbar button, and host access is requested at runtime only for your own BiblioFlow server origin.
- **No tracking, zero dependencies**: Plain ES modules with no third-party libraries, no analytics, and no telemetry. Open source (MIT).
