import assert from "node:assert/strict";
import { existsSync, mkdtempSync, readFileSync, readdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { inflateRawSync } from "node:zlib";
import { build, readVersion, zipDir } from "../build.mjs";
import { buildManifest, ICONS, OPTIONAL_HOSTS, PERMISSIONS } from "../manifest.mjs";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const ALLOWED = ["activeTab", "scripting", "storage"];

for (const browser of ["chrome", "firefox"]) {
  test(`manifest (${browser})`, () => {
    const m = buildManifest(browser, readVersion());
    assert.equal(m.manifest_version, 3);
    assert.equal(m.author, "Storydrift");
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
      strict_min_version: "140.0",
      data_collection_permissions: { required: ["none"] },
    },
    gecko_android: { strict_min_version: "142.0" },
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

// ---- Firefox MV3 & Chrome MV3 built-artifact verification (zip + dist)

function readZipEntries(buf) {
  const end = buf.lastIndexOf(Buffer.from([0x50, 0x4b, 0x05, 0x06]));
  assert.ok(end >= 0, "EOCD signature");
  const count = buf.readUInt16LE(end + 10);
  let p = buf.readUInt32LE(end + 16);
  const entries = new Map();
  for (let i = 0; i < count; i++) {
    assert.equal(buf.readUInt32LE(p), 0x02014b50, "central directory signature");
    const method = buf.readUInt16LE(p + 10);
    const compSize = buf.readUInt32LE(p + 20);
    const uncompSize = buf.readUInt32LE(p + 24);
    const nameLen = buf.readUInt16LE(p + 28);
    const extraLen = buf.readUInt16LE(p + 30);
    const commentLen = buf.readUInt16LE(p + 32);
    const localOffset = buf.readUInt32LE(p + 42);
    const name = buf.subarray(p + 46, p + 46 + nameLen).toString("utf8");
    p += 46 + nameLen + extraLen + commentLen;

    assert.equal(buf.readUInt32LE(localOffset), 0x04034b50, `local header signature for ${name}`);
    const lhNameLen = buf.readUInt16LE(localOffset + 26);
    const lhExtraLen = buf.readUInt16LE(localOffset + 28);
    const dataStart = localOffset + 30 + lhNameLen + lhExtraLen;
    const raw = buf.subarray(dataStart, dataStart + compSize);
    let content;
    if (method === 0) content = Buffer.from(raw);
    else if (method === 8) content = inflateRawSync(raw);
    else assert.fail(`unsupported zip compression method ${method} for ${name}`);
    assert.equal(content.length, uncompSize, `uncompressed size for ${name}`);
    entries.set(name, content);
  }
  return entries;
}

function assertSafeRelativePath(rel, label) {
  assert.equal(typeof rel, "string", `${label} is a string`);
  assert.ok(rel.length > 0, `${label} is non-empty`);
  assert.ok(!rel.startsWith("/") && !rel.includes("\\") && !rel.split("/").includes(".."), `${label} is a safe relative path`);
}

function assertPngDimensions(buf, px, label) {
  assert.ok(buf && buf.length >= 24, `${label} exists and has PNG IHDR`);
  assert.deepEqual([...buf.subarray(0, 8)], [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a], `${label} PNG signature`);
  assert.equal(buf.readUInt32BE(16), px, `${label} width`);
  assert.equal(buf.readUInt32BE(20), px, `${label} height`);
}

function collectManifestMsgKeys(value, out = new Set()) {
  if (typeof value === "string") {
    for (const m of value.matchAll(/__MSG_([A-Za-z0-9_]+)__/g)) out.add(m[1]);
  } else if (Array.isArray(value)) {
    for (const item of value) collectManifestMsgKeys(item, out);
  } else if (value && typeof value === "object") {
    for (const v of Object.values(value)) collectManifestMsgKeys(v, out);
  }
  return out;
}

function collectRelativeImports(source) {
  const specs = [];
  const re = /(?:^|[;\s])(?:import|export)\s[^"'`]*?from\s*["']([^"']+)["']|(?:^|[;\s])import\s*["']([^"']+)["']/gm;
  for (const m of source.matchAll(re)) specs.push(m[1] ?? m[2]);
  return specs;
}

function resolveZipRelative(fromFile, spec) {
  const parts = fromFile.split("/").slice(0, -1);
  for (const seg of spec.split("/")) {
    if (seg === "." || seg === "") continue;
    if (seg === "..") parts.pop();
    else parts.push(seg);
  }
  return parts.join("/");
}

test("firefox MV3 build artifact: manifest, background, gecko settings, permissions, icons, and locales", () => {
  const ver = readVersion();
  const files = build();
  const zipPath = files.find((f) => f.endsWith(`biblioflow-clipper-firefox-${ver}.zip`));
  assert.ok(zipPath, "firefox zip produced");

  const entries = readZipEntries(readFileSync(zipPath));
  const rawManifest = entries.get("manifest.json");
  assert.ok(rawManifest, "manifest.json present in firefox zip");
  assert.deepEqual(rawManifest, readFileSync(join(root, "dist", "firefox", "manifest.json")));

  const m = JSON.parse(rawManifest.toString("utf8"));
  assert.deepEqual(m, buildManifest("firefox", ver));

  // Top-level Firefox MV3 requirements.
  assert.equal(m.manifest_version, 3);
  assert.match(m.version, /^(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){2}$/);
  assert.equal(m.version, ver);
  assert.ok(m.homepage_url.startsWith("https://"), "homepage_url uses HTTPS");
  assert.equal(m.minimum_chrome_version, undefined, "no Chrome-only minimum_chrome_version in Firefox manifest");
  assert.equal(m.key, undefined, "no Chrome-only key field in Firefox manifest");
  assert.equal(m.update_url, undefined, "no Chrome-only update_url field in Firefox manifest");

  // Background format: Firefox MV3 uses background.scripts (non-persistent event page), not service_worker.
  assert.ok(m.background && typeof m.background === "object");
  assert.deepEqual(m.background.scripts, ["src/background.js"]);
  assert.equal(m.background.type, "module");
  assert.equal(m.background.service_worker, undefined);
  assert.equal(m.background.page, undefined);
  assert.equal(m.background.persistent, undefined);
  for (const script of m.background.scripts) {
    assertSafeRelativePath(script, "background.scripts entry");
    const scriptBuf = entries.get(script);
    assert.ok(scriptBuf && scriptBuf.length > 0, `${script} present in firefox zip`);
    for (const spec of collectRelativeImports(scriptBuf.toString("utf8"))) {
      assert.ok(spec.startsWith("./") || spec.startsWith("../"), `${script} only uses relative imports (${spec})`);
      const target = resolveZipRelative(script, spec);
      assert.ok(entries.has(target), `import ${spec} from ${script} resolves to ${target} in firefox zip`);
    }
  }

  // browser_specific_settings.gecko and data_collection_permissions (AMO MV3 requirements).
  assert.ok(m.browser_specific_settings && m.browser_specific_settings.gecko);
  const gecko = m.browser_specific_settings.gecko;
  assert.match(gecko.id, /^\{[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\}$/i, "gecko.id is a valid braced UUID");
  assert.match(gecko.strict_min_version, /^\d+\.\d+(?:\.\d+)?$/);
  assert.ok(Number(gecko.strict_min_version.split(".")[0]) >= 109, "strict_min_version supports Firefox MV3 (>= 109)");
  // data_collection_permissions is native from Firefox 140 / Firefox for Android 142 (web-ext lint: 0 warnings).
  assert.equal(gecko.strict_min_version, "140.0", "strict_min_version matches data_collection_permissions support (desktop)");
  assert.deepEqual(m.browser_specific_settings.gecko_android, { strict_min_version: "142.0" }, "Android minimum matches data_collection_permissions support");
  assert.deepEqual(Object.keys(gecko.data_collection_permissions), ["required"]);
  assert.deepEqual(gecko.data_collection_permissions, { required: ["none"] });

  // Permissions: minimal MV3 API permissions, runtime-only optional_host_permissions, no content_scripts.
  assert.deepEqual([...m.permissions].sort(), ALLOWED);
  for (const perm of m.permissions) {
    assert.ok(!/[:/*<>]/.test(perm), `permission ${perm} is an API permission, not a host match pattern`);
  }
  assert.equal(m.host_permissions, undefined);
  assert.equal(m.optional_permissions, undefined);
  assert.deepEqual(m.optional_host_permissions, ["https://*/*", "http://*/*"]);
  for (const pat of m.optional_host_permissions) {
    assert.match(pat, /^https?:\/\/\*\/\*$/, `valid MV3 host pattern: ${pat}`);
  }
  assert.equal(m.content_scripts, undefined);

  // Icons and UI entrypoints exist inside the Firefox zip with valid PNG headers and exact dimensions.
  assert.deepEqual(Object.keys(m.icons).sort(), ["128", "16", "48", "96"]);
  assert.deepEqual(Object.keys(m.action.default_icon).sort(), ["128", "16", "48"]);
  for (const [label, iconMap] of [["icons", m.icons], ["action.default_icon", m.action.default_icon]]) {
    for (const [size, rel] of Object.entries(iconMap)) {
      assertSafeRelativePath(rel, `${label}[${size}]`);
      assertPngDimensions(entries.get(rel), Number(size), `firefox zip ${rel}`);
    }
  }
  assertSafeRelativePath(m.action.default_popup, "action.default_popup");
  assert.ok(entries.has(m.action.default_popup), "popup.html in firefox zip");
  assertSafeRelativePath(m.options_ui.page, "options_ui.page");
  assert.equal(m.options_ui.open_in_tab, true);
  assert.ok(entries.has(m.options_ui.page), "options.html in firefox zip");
  for (const asset of ["popup.js", "options.js", "ui.css"]) {
    assert.ok(entries.has(asset), `${asset} in firefox zip`);
  }

  // Locales inside the Firefox zip cover default_locale and every __MSG_*__ key in manifest.json.
  assert.equal(m.default_locale, "en");
  const localeFiles = [...entries.keys()].filter((n) => n.startsWith("_locales/") && n.endsWith("/messages.json")).sort();
  assert.deepEqual(localeFiles, ["_locales/en/messages.json", "_locales/ja/messages.json"]);
  assert.ok(entries.has(`_locales/${m.default_locale}/messages.json`), "default_locale messages.json in firefox zip");

  const msgKeysInManifest = collectManifestMsgKeys(m);
  assert.deepEqual([...msgKeysInManifest].sort(), ["action_title", "ext_description", "ext_name"]);

  let baselineKeys = null;
  for (const lf of localeFiles) {
    const localeCode = lf.split("/")[1];
    assert.match(localeCode, /^[a-z]{2}(_[A-Z]{2})?$/, `valid locale code: ${localeCode}`);
    const catalog = JSON.parse(entries.get(lf).toString("utf8"));
    const keys = Object.keys(catalog).sort();
    if (baselineKeys === null) baselineKeys = keys;
    else assert.deepEqual(keys, baselineKeys, `${lf} keys match other locales`);

    for (const k of msgKeysInManifest) {
      assert.ok(k in catalog, `${lf} defines __MSG_${k}__`);
      assert.equal(typeof catalog[k].message, "string");
      assert.ok(catalog[k].message.trim().length > 0, `${lf}.${k} is non-empty`);
    }
    assert.ok(catalog.ext_name.message.length <= 45, `${lf}.ext_name fits AMO name limit`);
    assert.ok(catalog.ext_description.message.length <= 132, `${lf}.ext_description fits store description limit`);
  }
});

test("chrome MV3 build artifact: no regression and exact manifest diff from firefox", () => {
  const ver = readVersion();
  const files = build();
  const chromeZip = files.find((f) => f.endsWith(`biblioflow-clipper-chrome-${ver}.zip`));
  const firefoxZip = files.find((f) => f.endsWith(`biblioflow-clipper-firefox-${ver}.zip`));
  assert.ok(chromeZip && firefoxZip, "both chrome and firefox zips produced");

  const chromeEntries = readZipEntries(readFileSync(chromeZip));
  const firefoxEntries = readZipEntries(readFileSync(firefoxZip));

  const rawChromeManifest = chromeEntries.get("manifest.json");
  assert.ok(rawChromeManifest, "manifest.json present in chrome zip");
  assert.deepEqual(rawChromeManifest, readFileSync(join(root, "dist", "chrome", "manifest.json")));

  const chrome = JSON.parse(rawChromeManifest.toString("utf8"));
  const firefox = JSON.parse(firefoxEntries.get("manifest.json").toString("utf8"));
  assert.deepEqual(chrome, buildManifest("chrome", ver));

  // Chrome MV3 specific fields intact.
  assert.equal(chrome.manifest_version, 3);
  assert.equal(chrome.minimum_chrome_version, "110");
  assert.deepEqual(chrome.background, { service_worker: "src/background.js", type: "module" });
  assert.equal(chrome.background.scripts, undefined);
  assert.equal(chrome.background.page, undefined);
  assert.equal(chrome.background.persistent, undefined);
  assert.equal(chrome.browser_specific_settings, undefined);
  assert.ok(chromeEntries.has(chrome.background.service_worker), "service_worker present in chrome zip");
  assert.ok(chromeEntries.has(chrome.action.default_popup), "popup.html present in chrome zip");
  assert.ok(chromeEntries.has(chrome.options_ui.page), "options.html present in chrome zip");

  for (const [size, rel] of Object.entries(chrome.icons)) {
    assertPngDimensions(chromeEntries.get(rel), Number(size), `chrome zip ${rel}`);
  }
  for (const [size, rel] of Object.entries(chrome.action.default_icon)) {
    assertPngDimensions(chromeEntries.get(rel), Number(size), `chrome zip action ${rel}`);
  }

  // Every non-manifest file in the Chrome zip is byte-for-byte identical to Firefox.
  assert.deepEqual([...chromeEntries.keys()].sort(), [...firefoxEntries.keys()].sort());
  for (const [name, buf] of chromeEntries.entries()) {
    if (name === "manifest.json") continue;
    assert.deepEqual(buf, firefoxEntries.get(name), `shared asset ${name} identical in chrome and firefox zips`);
  }

  // Manifest diff between Chrome and Firefox is strictly limited to the three browser-specific keys.
  const stripBrowserSpecific = (obj) => {
    const copy = { ...obj };
    delete copy.minimum_chrome_version;
    delete copy.background;
    delete copy.browser_specific_settings;
    return copy;
  };
  assert.deepEqual(stripBrowserSpecific(chrome), stripBrowserSpecific(firefox));
});
