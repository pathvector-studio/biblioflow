import assert from "node:assert/strict";
import { existsSync, mkdtempSync, readFileSync, readdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { build, readVersion, zipDir } from "../build.mjs";
import { buildManifest, ICONS, OPTIONAL_HOSTS, PERMISSIONS } from "../manifest.mjs";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const ALLOWED = ["activeTab", "scripting", "storage"];

for (const browser of ["chrome", "firefox"]) {
  test(`manifest (${browser})`, () => {
    const m = buildManifest(browser, readVersion());
    assert.equal(m.manifest_version, 3);
    assert.deepEqual([...m.permissions].sort(), ALLOWED);
    assert.equal(m.host_permissions, undefined, "no install-time host permissions");
    assert.ok(m.optional_host_permissions.length > 0);
    assert.equal(m.content_scripts, undefined, "no persistent content scripts");
    assert.match(m.version, /^\d+\.\d+\.\d+$/);
    assert.equal(m.homepage_url, "https://biblioflow.pathvector.dev");
    for (const f of [m.action.default_popup, m.options_ui.page]) assert.ok(existsSync(join(root, f)), f);
    for (const iconMap of [m.icons, m.action.default_icon]) {
      assert.ok(iconMap && Object.keys(iconMap).length > 0, "icons declared");
      for (const [size, rel] of Object.entries(iconMap)) {
        const buf = readFileSync(join(root, rel));
        assert.deepEqual([...buf.subarray(0, 8)], [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a], `${rel} PNG header`);
        const px = Number(size);
        assert.equal(buf.readUInt32BE(16), px, `${rel} width`);
        assert.equal(buf.readUInt32BE(20), px, `${rel} height`);
      }
    }
    const bg = browser === "chrome" ? m.background.service_worker : m.background.scripts[0];
    assert.ok(existsSync(join(root, bg)), bg);
    if (browser === "chrome") assert.equal(m.background.scripts, undefined);
    else {
      assert.equal(m.background.service_worker, undefined);
      assert.ok(m.browser_specific_settings.gecko.id);
      assert.deepEqual(m.browser_specific_settings.gecko.data_collection_permissions, { required: ["none"] });
    }
  });
}

test("locales have the same keys and cover every message used", () => {
  const load = (l) => JSON.parse(readFileSync(join(root, "_locales", l, "messages.json"), "utf8"));
  const en = load("en");
  const ja = load("ja");
  assert.deepEqual(Object.keys(en).sort(), Object.keys(ja).sort());
  const used = new Set();
  const sources = ["popup.html", "options.html", "popup.js", "options.js", "src/ui.js", "src/background.js"];
  for (const f of sources) {
    const text = readFileSync(join(root, f), "utf8");
    for (const m of text.matchAll(/(?:data-i18n="|\bt\(")([a-z_]+)"/g)) used.add(m[1]);
  }
  for (const k of ["ext_name", "ext_description", "action_title"]) used.add(k);
  for (const k of used) assert.ok(k in en, `missing message: ${k}`);
  for (const code of ["bad_token", "forbidden", "access_login", "network", "too_large", "conflict", "rate_limited", "server", "invalid", "not_configured", "nothing_found", "unknown"]) {
    assert.ok(`err_${code}` in en, `err_${code}`);
  }
  for (const r of ["no_pdf", "forbidden", "not_pdf", "too_large", "network", "http"]) assert.ok(`pdf_reason_${r}` in en);
  for (const r of ["new", "matched", "wishlist", "exists"]) assert.ok(`result_${r}` in en);
});

test("background never exposes secrets to pages or the popup", () => {
  const bg = readFileSync(join(root, "src/background.js"), "utf8");
  const page = readFileSync(join(root, "src/page.js"), "utf8");
  assert.ok(!/pat|cfClientSecret|Authorization/.test(page), "page.js must not touch secrets");
  assert.ok(!/runInTab\([^)]*(pat|Secret|settings)/.test(bg), "no secret is passed to a page script");
  for (const f of ["popup.js"]) assert.ok(!/loadSettings|\.pat\b/.test(readFileSync(join(root, f), "utf8")));
});

test("build produces both zips", () => {
  const files = build();
  assert.equal(files.length, 2);
  for (const z of files) {
    const buf = readFileSync(z);
    assert.equal(buf.readUInt32LE(0), 0x04034b50, "zip header");
    assert.equal(buf.readUInt32LE(buf.length - 22), 0x06054b50, "zip end record");
  }
  for (const b of ["chrome", "firefox"]) {
    const dir = join(root, "dist", b);
    assert.ok(readdirSync(dir).includes("manifest.json"));
    assert.equal(JSON.parse(readFileSync(join(dir, "manifest.json"), "utf8")).manifest_version, 3);
  }
});

// ---- boundary tests: Chrome/Firefox diff, permissions, version, zip reproducibility, locale values

test("manifest: unknown browser rejected, Chrome/Firefox diff, permissions, and mutation isolation", () => {
  for (const bad of ["safari", "", "Chrome", "FIREFOX", null, undefined]) {
    assert.throws(() => buildManifest(bad, "1.0.0"), /unknown browser/);
  }

  const chrome = buildManifest("chrome", "1.2.3");
  const firefox = buildManifest("firefox", "1.2.3");

  assert.equal(chrome.version, "1.2.3");
  assert.equal(firefox.version, "1.2.3");
  assert.equal(chrome.default_locale, "en");
  assert.equal(chrome.options_ui.open_in_tab, true);
  assert.deepEqual(chrome.optional_host_permissions, ["https://*/*", "http://*/*"]);
  assert.deepEqual(firefox.optional_host_permissions, ["https://*/*", "http://*/*"]);
  assert.ok(!chrome.optional_host_permissions.includes("<all_urls>"));
  assert.deepEqual(Object.keys(chrome.icons).sort(), ["128", "16", "48", "96"]);
  assert.deepEqual(Object.keys(chrome.action.default_icon).sort(), ["128", "16", "48"]);

  // Explicit Chrome vs Firefox differences.
  assert.equal(chrome.minimum_chrome_version, "110");
  assert.deepEqual(chrome.background, { service_worker: "src/background.js", type: "module" });
  assert.equal(chrome.browser_specific_settings, undefined);

  assert.equal(firefox.minimum_chrome_version, undefined);
  assert.deepEqual(firefox.background, { scripts: ["src/background.js"], type: "module" });
  assert.deepEqual(firefox.browser_specific_settings, {
    gecko: {
      id: "{6e3f1c52-8b7a-4d4e-9a55-3b1c0a7d2f10}",
      strict_min_version: "128.0",
      data_collection_permissions: { required: ["none"] },
    },
  });

  // Mutating a returned manifest does not leak into exported constants or future calls.
  chrome.permissions.push("tabs");
  chrome.optional_host_permissions.push("<all_urls>");
  chrome.icons[16] = "mutated.png";
  assert.deepEqual(PERMISSIONS, ["activeTab", "scripting", "storage"]);
  assert.deepEqual(OPTIONAL_HOSTS, ["https://*/*", "http://*/*"]);
  assert.equal(ICONS[16], "icons/icon-16.png");
  assert.deepEqual(buildManifest("chrome", "1.2.3").permissions, ["activeTab", "scripting", "storage"]);
});

test("build: readVersion matches VERSION prefix, dist manifests match browser, and zips are reproducible", () => {
  const rawVersion = readFileSync(join(root, "..", "VERSION"), "utf8").trim();
  const ver = readVersion();
  assert.ok(rawVersion.startsWith(ver), `readVersion()=${ver} should be x.y.z prefix of VERSION=${rawVersion}`);

  const files = build();
  const zipEntryNames = (buf) => {
    const end = buf.lastIndexOf(Buffer.from([0x50, 0x4b, 0x05, 0x06]));
    assert.ok(end >= 0, "EOCD signature");
    const count = buf.readUInt16LE(end + 10);
    let p = buf.readUInt32LE(end + 16);
    const names = [];
    for (let i = 0; i < count; i++) {
      assert.equal(buf.readUInt32LE(p), 0x02014b50, "central directory signature");
      const n = buf.readUInt16LE(p + 28);
      const x = buf.readUInt16LE(p + 30);
      const c = buf.readUInt16LE(p + 32);
      names.push(buf.subarray(p + 46, p + 46 + n).toString("utf8"));
      p += 46 + n + x + c;
    }
    return names;
  };

  const entryLists = {};
  for (const browser of ["chrome", "firefox"]) {
    const dir = join(root, "dist", browser);
    const builtManifest = JSON.parse(readFileSync(join(dir, "manifest.json"), "utf8"));
    assert.deepEqual(builtManifest, buildManifest(browser, ver));

    // Reproducible zip output.
    const z1 = zipDir(dir);
    const z2 = zipDir(dir);
    assert.deepEqual(z1, z2, `${browser} zipDir is reproducible`);

    const zipPath = files.find((f) => f.includes(`-${browser}-`));
    assert.ok(zipPath, `${browser} zip path`);
    const names = zipEntryNames(readFileSync(zipPath));
    entryLists[browser] = names;
    assert.ok(names.includes("manifest.json"));
    for (const forbidden of ["package.json", "build.mjs", "manifest.mjs"]) {
      assert.ok(!names.includes(forbidden), `${browser} zip must not include ${forbidden}`);
    }
    assert.ok(!names.some((n) => n.startsWith("test/") || n.startsWith("store/") || n.startsWith(".")));
  }
  assert.deepEqual(entryLists.chrome, entryLists.firefox, "chrome and firefox zips ship the same file list");

  // Empty directory produces a valid 22-byte EOCD-only zip.
  const emptyDir = mkdtempSync(join(tmpdir(), "bf-ext-empty-"));
  try {
    const emptyZip = zipDir(emptyDir);
    assert.equal(emptyZip.length, 22);
    assert.equal(emptyZip.readUInt32LE(0), 0x06054b50);
    assert.equal(emptyZip.readUInt16LE(10), 0);
  } finally {
    rmSync(emptyDir, { recursive: true, force: true });
  }
});

test("locales: non-empty messages and matching placeholders between en and ja", () => {
  const en = JSON.parse(readFileSync(join(root, "_locales", "en", "messages.json"), "utf8"));
  const ja = JSON.parse(readFileSync(join(root, "_locales", "ja", "messages.json"), "utf8"));
  for (const key of Object.keys(en)) {
    assert.equal(typeof en[key].message, "string");
    assert.equal(typeof ja[key].message, "string");
    assert.ok(en[key].message.trim().length > 0, `en.${key} non-empty`);
    assert.ok(ja[key].message.trim().length > 0, `ja.${key} non-empty`);
    const enPh = Object.keys(en[key].placeholders || {}).sort();
    const jaPh = Object.keys(ja[key].placeholders || {}).sort();
    assert.deepEqual(enPh, jaPh, `placeholders match for ${key}`);
  }
});
