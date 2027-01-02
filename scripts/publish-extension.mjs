// Store submission for the browser extension (specs/extension-store-automation.md). No dependencies (Node 22+).
//
//   node scripts/publish-extension.mjs verify <tag|->        # check built zips (version, gecko id); "-" skips the tag check
//   node scripts/publish-extension.mjs chrome <zip>           # upload + submit to the Chrome Web Store (API v2)
//   node scripts/publish-extension.mjs firefox <zip>          # upload + create a listed version on AMO (API v5)
//
// Credentials come only from environment variables (GitHub Environment secrets). A missing one is a hard error,
// never a silent skip. Secret values are never printed.
import { createHmac, randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { basename, dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { inflateRawSync } from "node:zlib";

const repo = join(dirname(fileURLToPath(import.meta.url)), "..");
const CWS_TOKEN_URL = "https://oauth2.googleapis.com/token";
const CWS_API = "https://chromewebstore.googleapis.com";
const AMO_API = "https://addons.mozilla.org/api/v5";
const POLL_INTERVAL_MS = 10_000;
const POLL_LIMIT = 60; // 10 minutes

const fail = (msg) => {
  console.log(`::error::${msg}`);
  process.exit(1);
};

export function requireEnv(names, env = process.env) {
  const missing = names.filter((n) => !env[n] || !env[n].trim());
  if (missing.length) {
    throw new Error(
      `missing required secret(s): ${missing.join(", ")}. Set them in the GitHub Environment for this job (specs/extension-store-automation.md).`,
    );
  }
  return Object.fromEntries(names.map((n) => [n, env[n].trim()]));
}

// Reads manifest.json out of a zip written by extension/build.mjs (deflate, no data descriptors).
export function readZipManifest(buf) {
  let off = 0;
  while (off + 30 <= buf.length && buf.readUInt32LE(off) === 0x04034b50) {
    const method = buf.readUInt16LE(off + 8);
    const compSize = buf.readUInt32LE(off + 18);
    const nameLen = buf.readUInt16LE(off + 26);
    const extraLen = buf.readUInt16LE(off + 28);
    const name = buf.subarray(off + 30, off + 30 + nameLen).toString("utf8");
    const start = off + 30 + nameLen + extraLen;
    const data = buf.subarray(start, start + compSize);
    if (name === "manifest.json") return JSON.parse((method === 8 ? inflateRawSync(data) : data).toString("utf8"));
    off = start + compSize;
  }
  throw new Error("manifest.json not found in zip");
}

export function amoJwt(issuer, secret, now = Math.floor(Date.now() / 1000)) {
  const b64 = (o) => Buffer.from(JSON.stringify(o)).toString("base64url");
  const head = b64({ alg: "HS256", typ: "JWT" });
  // AMO accepts at most 5 minutes between iat and exp; 60 s is plenty for one request.
  const body = b64({ iss: issuer, jti: randomUUID(), iat: now, exp: now + 60 });
  const sig = createHmac("sha256", secret).update(`${head}.${body}`).digest("base64url");
  return `${head}.${body}.${sig}`;
}

async function call(label, url, init) {
  const res = await fetch(url, { redirect: "error", ...init });
  const text = await res.text();
  let json;
  try {
    json = text ? JSON.parse(text) : {};
  } catch {
    json = { raw: text.slice(0, 500) };
  }
  if (!res.ok) throw new Error(`${label}: HTTP ${res.status} ${JSON.stringify(json).slice(0, 1000)}`);
  return json;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export function verify(tag, distDir = join(repo, "extension", "dist")) {
  // Read VERSION as-is (build.mjs strips -rc.N; a prerelease must never reach the stores).
  const version = readFileSync(join(repo, "VERSION"), "utf8").trim();
  if (tag !== "-" && tag !== `v${version}`) throw new Error(`tag ${tag} does not match VERSION ${version}`);
  if (!/^\d+\.\d+\.\d+$/.test(version)) throw new Error(`VERSION must be a stable x.y.z to submit: ${version}`);
  const out = {};
  for (const browser of ["chrome", "firefox"]) {
    const zip = join(distDir, `biblioflow-clipper-${browser}-${version}.zip`);
    const manifest = readZipManifest(readFileSync(zip));
    if (manifest.manifest_version !== 3) throw new Error(`${basename(zip)}: manifest_version is not 3`);
    if (manifest.version !== version) throw new Error(`${basename(zip)}: manifest version ${manifest.version} != ${version}`);
    const gecko = manifest.browser_specific_settings?.gecko?.id;
    if (browser === "firefox" && !/^\{[0-9a-f-]{36}\}$/.test(gecko ?? "")) throw new Error(`${basename(zip)}: gecko id missing`);
    if (browser === "chrome" && manifest.browser_specific_settings) throw new Error(`${basename(zip)}: has browser_specific_settings`);
    out[browser] = { zip, version, gecko };
    console.log(`ok ${basename(zip)} (version ${version}${gecko ? `, gecko id ${gecko}` : ""})`);
  }
  return out;
}

async function chrome(zip) {
  const env = requireEnv(["CWS_CLIENT_ID", "CWS_CLIENT_SECRET", "CWS_REFRESH_TOKEN", "CWS_PUBLISHER_ID", "CWS_ITEM_ID"]);
  const token = await call("CWS token refresh", CWS_TOKEN_URL, {
    method: "POST",
    headers: { "content-type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      client_id: env.CWS_CLIENT_ID,
      client_secret: env.CWS_CLIENT_SECRET,
      refresh_token: env.CWS_REFRESH_TOKEN,
      grant_type: "refresh_token",
    }),
  });
  if (!token.access_token) throw new Error("CWS token refresh: no access_token (refresh token revoked or expired?)");
  const auth = { authorization: `Bearer ${token.access_token}` };
  const item = `publishers/${encodeURIComponent(env.CWS_PUBLISHER_ID)}/items/${encodeURIComponent(env.CWS_ITEM_ID)}`;

  let up = await call("CWS upload", `${CWS_API}/upload/v2/${item}:upload`, {
    method: "POST",
    headers: { ...auth, "content-type": "application/zip" },
    body: readFileSync(zip),
  });
  for (let i = 0; up.uploadState === "IN_PROGRESS" && i < POLL_LIMIT; i++) {
    await sleep(POLL_INTERVAL_MS);
    const st = await call("CWS fetchStatus", `${CWS_API}/v2/${item}:fetchStatus`, { headers: auth });
    up = { ...up, uploadState: st.lastAsyncUploadState ?? up.uploadState };
  }
  if (up.uploadState !== "SUCCEEDED") throw new Error(`CWS upload did not succeed: ${JSON.stringify(up).slice(0, 1000)}`);
  console.log(`CWS upload succeeded (crxVersion ${up.crxVersion ?? "?"})`);

  // DEFAULT_PUBLISH: goes live automatically once the review passes.
  const pub = await call("CWS publish", `${CWS_API}/v2/${item}:publish`, {
    method: "POST",
    headers: { ...auth, "content-type": "application/json" },
    body: JSON.stringify({ publishType: "DEFAULT_PUBLISH" }),
  });
  console.log(`CWS submitted for review: state ${pub.state ?? JSON.stringify(pub).slice(0, 300)}`);
}

async function firefox(zip) {
  const env = requireEnv(["AMO_JWT_ISSUER", "AMO_JWT_SECRET"]);
  const gecko = readZipManifest(readFileSync(zip)).browser_specific_settings?.gecko?.id;
  if (!gecko) throw new Error("gecko id missing from the Firefox manifest");
  const auth = () => ({ authorization: `JWT ${amoJwt(env.AMO_JWT_ISSUER, env.AMO_JWT_SECRET)}` });

  const form = new FormData();
  form.append("upload", new Blob([readFileSync(zip)], { type: "application/zip" }), basename(zip));
  form.append("channel", "listed");
  let up = await call("AMO upload", `${AMO_API}/addons/upload/`, { method: "POST", headers: auth(), body: form });
  for (let i = 0; !up.processed && i < POLL_LIMIT; i++) {
    await sleep(POLL_INTERVAL_MS);
    up = await call("AMO upload status", `${AMO_API}/addons/upload/${encodeURIComponent(up.uuid)}/`, { headers: auth() });
  }
  if (!up.processed) throw new Error("AMO upload was not processed within 10 minutes");
  if (!up.valid) throw new Error(`AMO validation failed: ${JSON.stringify(up.validation ?? {}).slice(0, 2000)}`);
  console.log(`AMO upload validated (uuid ${up.uuid})`);

  // The add-on must already exist (first submission is manual); this adds a listed version to it.
  // License, categories and listing copy are inherited from the existing listing.
  const ver = await call("AMO create version", `${AMO_API}/addons/addon/${encodeURIComponent(gecko)}/versions/`, {
    method: "POST",
    headers: { ...auth(), "content-type": "application/json" },
    body: JSON.stringify({ upload: up.uuid }),
  });
  console.log(`AMO version ${ver.version ?? "?"} created (status ${ver.file?.status ?? "?"}), awaiting review`);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const [cmd, arg] = process.argv.slice(2);
  try {
    if (cmd === "verify" && arg) verify(arg);
    else if (cmd === "chrome" && arg) await chrome(arg);
    else if (cmd === "firefox" && arg) await firefox(arg);
    else fail("usage: publish-extension.mjs verify <tag|-> | chrome <zip> | firefox <zip>");
  } catch (e) {
    fail(e.message);
  }
}
