// Check every store image against the Chrome Web Store / Firefox AMO image rules.
//   node extension/store/assets/verify.mjs      (exit 1 on any error)
//
// Rules (checked 2026-12-30; see README.md for sources):
//   CWS screenshots      1280x800 or 640x400, PNG/JPEG, no alpha (24-bit PNG)
//   CWS small promo      440x280, no alpha
//   CWS marquee promo    1400x560, no alpha (optional asset)
//   CWS store icon       128x128 PNG; guideline: 96x96 artwork + 16 px transparent padding
//   AMO screenshots      reuse the CWS ones (1.6:1, 1280x800 is the recommended size)
// Also: no tEXt/iTXt/zTXt/tIME/eXIf chunks, so nothing about the capture machine leaks.
import { readFileSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { decode } from "./png.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const store = join(here, "..");
const repo = join(store, "..", "..");

const MAX_BYTES = 4 * 1024 * 1024; // stay well below both stores' upload limits
const METADATA_CHUNKS = new Set(["tEXt", "iTXt", "zTXt", "tIME", "eXIf"]);

const ASSETS = [
  { file: join(store, "screenshots", "01-popup-on-paper.png"), kind: "screenshot" },
  { file: join(store, "screenshots", "02-saved-open-in-biblioflow.png"), kind: "screenshot" },
  { file: join(store, "screenshots", "03-settings.png"), kind: "screenshot" },
  { file: join(here, "promo-small-440x280.png"), kind: "tile", size: [440, 280] },
  { file: join(here, "promo-marquee-1400x560.png"), kind: "tile", size: [1400, 560] },
  { file: join(here, "store-icon-128.png"), kind: "icon" },
];

let errors = 0;
const fail = (name, msg) => { errors++; console.log(`  FAIL ${msg}`); };

// Width of the fully transparent border (min over the four sides).
function transparentPadding(img) {
  if (img.channels !== 4) return 0;
  const opaque = (x, y) => img.pixels[(y * img.width + x) * 4 + 3] !== 0;
  let top = img.height, bottom = -1, left = img.width, right = -1;
  for (let y = 0; y < img.height; y++)
    for (let x = 0; x < img.width; x++)
      if (opaque(x, y)) {
        top = Math.min(top, y); bottom = Math.max(bottom, y);
        left = Math.min(left, x); right = Math.max(right, x);
      }
  if (bottom < 0) return img.width;
  return Math.min(top, left, img.height - 1 - bottom, img.width - 1 - right);
}

for (const a of ASSETS) {
  const name = relative(repo, a.file);
  let img, bytes;
  try {
    bytes = statSync(a.file).size;
    img = decode(readFileSync(a.file));
  } catch (e) {
    console.log(`${name}`);
    fail(name, `cannot read: ${e.message}`);
    continue;
  }
  console.log(`${name}  ${img.width}x${img.height}  colorType=${img.colorType}  ${bytes} B`);
  if (bytes > MAX_BYTES) fail(name, `larger than ${MAX_BYTES} bytes`);
  const meta = img.chunkTypes.filter((t) => METADATA_CHUNKS.has(t));
  if (meta.length) fail(name, `metadata chunks present: ${meta.join(", ")}`);
  if (img.bitDepth !== 8) fail(name, `bit depth ${img.bitDepth}, expected 8`);

  if (a.kind === "screenshot") {
    const ok = (img.width === 1280 && img.height === 800) || (img.width === 640 && img.height === 400);
    if (!ok) fail(name, "CWS screenshots must be 1280x800 or 640x400");
    if (img.colorType !== 2) fail(name, "must be 24-bit RGB without alpha (run: node png.mjs flatten)");
  } else if (a.kind === "tile") {
    if (img.width !== a.size[0] || img.height !== a.size[1]) fail(name, `expected ${a.size.join("x")}`);
    if (img.colorType !== 2) fail(name, "must be 24-bit RGB without alpha (run: node png.mjs flatten)");
  } else if (a.kind === "icon") {
    if (img.width !== 128 || img.height !== 128) fail(name, "store icon must be 128x128");
    const pad = transparentPadding(img);
    console.log(`  transparent padding: ${pad} px`);
    if (pad < 16) fail(name, "CWS guideline: 96x96 artwork with 16 px transparent padding");
  }
}

console.log(errors ? `\n${errors} problem(s)` : "\nall store images OK");
process.exit(errors ? 1 : 0);
