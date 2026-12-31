// Prepare a capture-only copy of the Chrome build for the store screenshots.
//
//   node extension/store/screenshots/capture/prepare-extension.mjs <instance-origin> <out-dir>
//   e.g. node .../prepare-extension.mjs http://localhost:3190 /tmp/clipper-shots
//
// Runs extension/build.mjs, copies dist/chrome to <out-dir>, and adds host_permissions for the
// throwaway instance and arxiv.org to the COPY's manifest only, so headless Chromium never shows
// the optional-permission prompt. The shipped manifest and dist/ are left unchanged.
// <out-dir> must not exist yet (nothing is overwritten). No dependencies (node: built-ins only).
import { cpSync, existsSync, readFileSync, writeFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const ext = resolve(here, "..", "..", "..");

const [origin, outArg] = process.argv.slice(2);
if (!origin || !outArg) {
  console.error("usage: prepare-extension.mjs <instance-origin> <out-dir>");
  process.exit(2);
}
let url;
try {
  url = new URL(origin);
} catch {
  console.error(`not a URL: ${origin}`);
  process.exit(2);
}
// Screenshots must not show a real deployment: only a local throwaway instance is accepted.
if (!["localhost", "127.0.0.1"].includes(url.hostname)) {
  console.error("use a throwaway instance on localhost / 127.0.0.1 (the URL is visible in 03-settings.png)");
  process.exit(2);
}
const out = resolve(outArg);
if (existsSync(out)) {
  console.error(`${out} already exists; pass a new directory`);
  process.exit(2);
}

execFileSync(process.execPath, [join(ext, "build.mjs")], { stdio: "inherit" });
cpSync(join(ext, "dist", "chrome"), out, { recursive: true });

const manifestPath = join(out, "manifest.json");
const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
manifest.host_permissions = [`${url.origin}/*`, "https://arxiv.org/*"];
writeFileSync(manifestPath, JSON.stringify(manifest, null, 2) + "\n");
console.log(`capture copy: ${out}  (host_permissions: ${manifest.host_permissions.join(", ")})`);
