#!/usr/bin/env bash
# Re-render the generated store images in this directory from src/*.html with
# headless Chromium inside a digest-pinned container (no repository dependencies),
# strip alpha from the promo tiles, then run verify.mjs.
#
#   extension/store/assets/render.sh
#
# The container gets no network (--network none), runs as the invoking user, and
# mounts extension/ read-only; only this directory is writable.
set -euo pipefail

# Playwright's image is used only for its bundled Chromium headless shell and fonts.
IMAGE="mcr.microsoft.com/playwright:v1.57.0-noble@sha256:3bed4b1a12f2338642f3d8cba28e291deef3c66bd4a964bbeb3e57bbff511dbd"

here="$(cd "$(dirname "$0")" && pwd)"
ext="$(cd "$here/../.." && pwd)"

# name width height background(RRGGBBAA)
TARGETS="
promo-small:promo-small-440x280:440:280:ffffffff
promo-marquee:promo-marquee-1400x560:1400:560:ffffffff
store-icon:store-icon-128:128:128:00000000
"

docker run --rm --network none \
  --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$ext:/ext:ro" -v "$here:/out" \
  -e TARGETS="$TARGETS" \
  "$IMAGE" bash -c '
    set -euo pipefail
    shell=$(ls -d /ms-playwright/chromium_headless_shell-*/chrome-linux/headless_shell | head -n1)
    for t in $TARGETS; do
      IFS=: read -r src out w h bg <<<"$t"
      "$shell" --no-sandbox --headless --disable-gpu --hide-scrollbars \
        --force-device-scale-factor=1 --window-size="$w,$h" \
        --default-background-color="$bg" --run-all-compositor-stages-before-draw \
        --virtual-time-budget=3000 \
        --screenshot="/out/$out.png" "file:///ext/store/assets/src/$src.html" 2>/dev/null
      echo "rendered $out.png"
    done
  '

node "$here/png.mjs" flatten "$here/promo-small-440x280.png" "$here/promo-marquee-1400x560.png"
node "$here/verify.mjs"
