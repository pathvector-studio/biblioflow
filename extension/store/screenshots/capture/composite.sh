#!/usr/bin/env bash
# Build the store screenshots 01 / 02 from raw captures, and copy 03 as is, then run verify.mjs.
#
#   extension/store/screenshots/capture/composite.sh <raw-dir>
#
# <raw-dir> must contain (all real captures from the throwaway instance, see CAPTURE.md):
#   page.png            the arXiv abstract page, 1280x800
#   popup-detected.png  popup.html after it read the page (element screenshot of the popup body)
#   popup-saved.png     popup.html after Save: "Saved as a new paper." + "Open in Biblitide"
#   settings.png        options.html after "Test connection", token field empty, 1280x800
#
# Uses the same digest-pinned Chromium image as ../../assets/render.sh, with --network none,
# the invoking user, the raw directory and extension/ read-only; only screenshots/ is writable.
set -euo pipefail

IMAGE="$(sed -n 's/^IMAGE="\(.*\)"$/\1/p' "$(dirname "$0")/../../assets/render.sh")"
[ -n "$IMAGE" ] || { echo "composite: cannot read IMAGE from render.sh" >&2; exit 2; }

[ $# -eq 1 ] || { echo "usage: composite.sh <raw-dir>" >&2; exit 2; }
raw="$(cd "$1" && pwd)"
for f in page.png popup-detected.png popup-saved.png settings.png; do
  [ -f "$raw/$f" ] || { echo "composite: missing $raw/$f" >&2; exit 2; }
done

here="$(cd "$(dirname "$0")" && pwd)"
shots="$(cd "$here/.." && pwd)"
ext="$(cd "$here/../../.." && pwd)"

docker run --rm --network none \
  --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$ext:/ext:ro" -v "$raw:/raw:ro" -v "$shots:/out" \
  "$IMAGE" bash -c '
    set -euo pipefail
    shell=$(ls -d /ms-playwright/chromium_headless_shell-*/chrome-linux/headless_shell | head -n1)
    for t in 01-popup-on-paper:popup-detected 02-saved-open-in-biblitide:popup-saved; do
      IFS=: read -r out popup <<<"$t"
      "$shell" --no-sandbox --headless --disable-gpu --hide-scrollbars --allow-file-access-from-files \
        --force-device-scale-factor=1 --window-size=1280,800 \
        --default-background-color=ffffffff --run-all-compositor-stages-before-draw \
        --virtual-time-budget=3000 \
        --screenshot="/out/$out.png" \
        "file:///ext/store/screenshots/capture/composite.html?page=page.png&popup=$popup.png" 2>/dev/null
      echo "composited $out.png"
    done
  '
cp "$raw/settings.png" "$shots/03-settings.png"

node "$ext/store/assets/png.mjs" flatten \
  "$shots/01-popup-on-paper.png" "$shots/02-saved-open-in-biblitide.png" "$shots/03-settings.png"
node "$ext/store/assets/verify.mjs"
