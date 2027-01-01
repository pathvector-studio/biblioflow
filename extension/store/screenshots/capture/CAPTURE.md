# Re-capturing the store screenshots (Biblitide Clipper / Storydrift)

> **Status (2027-01-01): waiting for capture.** `01-popup-on-paper.png`, `02-saved-open-in-biblitide.png` and `03-settings.png` are still the #168 captures and show the **old name "BiblioFlow"** (popup header, "Open in BiblioFlow", "BiblioFlow Clipper settings", "BiblioFlow URL"). The shipped extension already says "Biblitide" (`extension/_locales/*/messages.json`), so the images no longer match the product. **Do not upload them; re-capture first.** The promo tiles and store icon in `../../assets/` are already regenerated with the new name.

These must be real captures of the shipped extension against a throwaway instance with fake data (see `../../assets/README.md`, "Rules for the images"). Only the composition (dimmed page + popup with a drop shadow) is generated.

## Materials in this directory

| File | What it does |
|---|---|
| `prepare-extension.mjs` | `node prepare-extension.mjs <http://localhost:PORT> <new-dir>`: runs `extension/build.mjs` and makes a capture-only copy of `dist/chrome` with `host_permissions` for the instance and arxiv.org (no permission prompt headless). Refuses non-local URLs and existing directories. The shipped manifest is not changed. |
| `composite.html` | 1280×800 layout: `page.png` dimmed, the popup capture top-right with a drop shadow. Draws no UI. |
| `composite.sh` | `composite.sh <raw-dir>`: renders 01 and 02 from the raw captures with the Chromium image pinned in `../../assets/render.sh` (`--network none`), copies 03, strips alpha, runs `verify.mjs`. |

## Steps

1. **Throwaway instance** — separate directory and `.env`; never reuse the dev or production instance:
   - `BF_INSTANCE=biblioflow-shots`, `COMPOSE_PROJECT_NAME=biblioflow-shots`, `FRONTEND_PORT=3190`, `BIND_ADDRESS=127.0.0.1`, `EMBEDDING_PROVIDER=none`, `LLM_PROVIDER=none`, and `http://localhost:3190` in `CORS_ALLOWED_ORIGINS`.
   - Fake user `demo@example.com` (`docker compose exec biblioflow-api python -m app.cli create-user --email demo@example.com`), workspace left as `Personal`, plus one shared workspace so "Test connection" reports 2 workspaces (optional).
   - A PAT with `read:papers` + `write:papers`, expiry 1 day.
2. **Capture copy**: `node extension/store/screenshots/capture/prepare-extension.mjs http://localhost:3190 <scratch>/ext`.
3. **Capture** with full (non-headless-shell) Chromium at 1280×800, device scale factor 1, loading `<scratch>/ext` (`--load-extension`, `--headless=new`). Headless Chromium cannot screenshot the toolbar popup, so open `chrome-extension://<id>/popup.html` in a tab and make its "active tab" lookup return the paper tab (harness only). Save into `<scratch>/raw/`:
   - `page.png` — `https://arxiv.org/abs/1810.04805`, viewport screenshot.
   - `popup-detected.png` — element screenshot of the popup after it read the page. Must show header **"Biblitide"**, title / authors / year / identifier, PDF line, workspace `Personal`, Save, Settings.
   - `popup-saved.png` — after **Save** (PDF actually uploaded): **"Saved as a new paper."** and **"Open in Biblitide"**.
   - `settings.png` — `options.html` viewport screenshot after saving the URL and PAT and pressing **Test connection**: heading **"Biblitide Clipper settings"**, field **"Biblitide URL"** = `http://localhost:3190`, token field **empty**, green "Connected." line.
4. **Compose**: `extension/store/screenshots/capture/composite.sh <scratch>/raw` (writes 01 / 02 / 03 here and runs `verify.mjs`).
5. **Review every image by eye**: only `http://localhost:3190`, `Personal`, and public arXiv content; no old name "BiblioFlow" anywhere in the UI; no real hostname, IP, email or token (`scripts/check-private-info.py` does not scan PNGs).
6. **Clean up**: revoke the PAT, `docker compose down -v` the throwaway instance, delete `<scratch>`. Commit only the three PNGs, then remove the "waiting for capture" status above and in `../../assets/README.md`.
