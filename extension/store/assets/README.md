# Store image assets (Chrome Web Store / Firefox AMO)

Images to upload with the **Biblitide Clipper** listing (by Storydrift), how each one is made, and how to check them. Nothing in `extension/store/` goes into the extension zip (`scripts/check-extension.mjs` allowlist).

## What to upload

| Store field | File | Size | How it is made |
|---|---|---|---|
| CWS screenshots / AMO screenshots | `../screenshots/01-popup-on-paper.png` | 1280×800 | Real capture — **waiting for re-capture** (still shows "BiblioFlow") |
| | `../screenshots/02-saved-open-in-biblitide.png` | 1280×800 | Real capture — **waiting for re-capture** |
| | `../screenshots/03-settings.png` | 1280×800 | Real capture — **waiting for re-capture** |
| CWS small promo tile | `promo-small-440x280.png` | 440×280 | `render.sh` from `src/promo-small.html` |
| CWS marquee promo tile (optional) | `promo-marquee-1400x560.png` | 1400×560 | `render.sh` from `src/promo-marquee.html` |
| CWS store icon | `store-icon-128.png` | 128×128 | `render.sh`: shipped `icons/icon-96.png` + 16 px transparent padding |
| AMO icon | taken from the manifest (`icons/icon-128.png`) | — | — |

The promo tiles and store icon were regenerated with the new name (Biblitide Clipper, by Storydrift) on 2027-01-01. The three screenshots are still the #168 captures with the old name: **do not upload them until they are re-captured** with `../screenshots/capture/CAPTURE.md`.

`../screenshots/promo-small-440x280.png` is the earlier hand-made tile from #168 with the old name; it is superseded by `promo-small-440x280.png` here and must not be uploaded (delete it).

Requirements checked by `verify.mjs` (as of 2026-12-30, from the Chrome Web Store "Supplying images" guide and the AMO listing form):

- CWS screenshots: 1280×800 or 640×400, 24-bit PNG or JPEG **without alpha**. At least 1, up to 5.
- CWS promo tiles: small 440×280 (shown on the listing), marquee 1400×560 (optional, only used for featuring). No alpha.
- CWS store icon: 128×128 PNG; guideline is 96×96 artwork with 16 px transparent padding.
- AMO screenshots: 1.6:1, 1280×800 recommended — the CWS screenshots are reused as is.
- Every file: 8-bit, under 4 MiB, and no PNG text/time/EXIF chunks.

## Rules for the images

- Show only behavior the shipped extension has. The tile copy comes from `extension/store/listing-en.md`; if a bullet in `src/promo-marquee.html` stops being true, change or remove it.
- No personal URLs, IP addresses, email addresses, hostnames, or tokens. `scripts/check-private-info.py` does not scan PNGs, so look at every image before committing.
- Keep binaries to what the stores need. Do not commit intermediate renders.

## Regenerate the tiles and store icon

Requirements: Docker and Node.js (no npm packages; the scripts use only `node:` built-ins).

```bash
extension/store/assets/render.sh
```

This runs the Chromium headless shell from the Playwright image pinned by digest in `render.sh` (`--network none`, your UID, `extension/` mounted read-only, only this directory writable), renders each `src/*.html` at its exact window size, strips any alpha channel from the tiles (`node png.mjs flatten`), and runs `verify.mjs`. Fonts come from that image (Liberation Sans), so the output only changes when `src/` or the image digest changes. To update the image, pull the new tag, replace the digest in `render.sh`, re-render, and look at the results.

## Check all store images

```bash
node extension/store/assets/verify.mjs
```

Exits 1 and prints `FAIL ...` lines if any file is missing, has the wrong size, has an alpha channel where the store forbids it, carries metadata chunks, or (store icon) has less than 16 px transparent padding.

## Re-taking the screenshots

The three screenshots are real captures of the extension saving an open-access arXiv paper (1810.04805) into a throwaway instance with fake data, not mock-ups. The step-by-step checklist and the helper scripts (`prepare-extension.mjs`, `composite.sh`) are in `../screenshots/capture/CAPTURE.md`. Summary (first done in `specs/dist-clients.md` R10):

1. Start a throwaway instance with a separate `.env` (`BF_INSTANCE`, `COMPOSE_PROJECT_NAME`, `FRONTEND_PORT` distinct from your dev instance; `EMBEDDING_PROVIDER=none`, `LLM_PROVIDER=none`), a fake user such as `demo@example.com`, and a short-lived PAT with `read:papers` and `write:papers`.
2. `node extension/build.mjs`, copy `extension/dist/chrome` to a scratch directory, and in that copy only add `host_permissions` for the throwaway instance and arXiv (avoids the permission prompt headless; the shipped manifest is unchanged).
3. Load the copy in headless Chromium (e.g. the image pinned in `render.sh`) at 1280×800. Headless Chromium cannot capture the toolbar popup, so open `popup.html` in a tab and point the "active tab" lookup at the paper tab.
4. Capture: the popup over the paper page (01), the saved result with "Open in Biblitide" (02), the settings page after "Test connection" with the token field empty (03). 01 and 02 overlay the real popup capture on the real page capture, with the page slightly dimmed and a drop shadow — the UI itself is not drawn.
5. Run `node extension/store/assets/verify.mjs`, look at every image for personal information, and delete the throwaway instance and its PAT.
