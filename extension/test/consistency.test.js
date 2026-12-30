// Cross-file consistency: manifest.mjs vs the extension's source, package.json, build.mjs, store/ docs and the spec.
// Detection only. When one of these fails, decide which side is right; do not widen permissions to make it pass.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { readVersion } from "../build.mjs";
import { buildManifest, OPTIONAL_HOSTS, PERMISSIONS } from "../manifest.mjs";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const repo = join(root, "..");
const read = (rel) => readFileSync(join(root, rel), "utf8");
const SOURCES = ["popup.js", "options.js", "src/api.js", "src/background.js", "src/bytes.js", "src/extract.js", "src/page.js", "src/save.js", "src/settings.js", "src/ui.js"];

// Which manifest permission each extension API namespace needs. A namespace missing here fails the test,
// so adding a new API forces a deliberate decision (and a store justification) instead of a silent drift.
const NAMESPACE_PERMISSION = {
  runtime: null,
  i18n: null,
  permissions: null,
  tabs: null, // tabs.query on the active tab; activeTab grants url/title, the "tabs" permission is not needed
  scripting: "scripting",
  storage: "storage",
};

test("manifest permissions match the extension APIs the source uses", () => {
  const used = new Set();
  for (const f of SOURCES) {
    for (const m of read(f).matchAll(/\b(?:ext|chrome|browser)\.([a-zA-Z]+)\./g)) used.add(m[1]);
  }
  for (const ns of used) assert.ok(ns in NAMESPACE_PERMISSION, `extension API namespace "${ns}" has no permission mapping`);
  const required = new Set([...used].map((ns) => NAMESPACE_PERMISSION[ns]).filter(Boolean));
  // scripting.executeScript on the clicked tab is only allowed through activeTab (there are no host permissions).
  if (required.has("scripting")) required.add("activeTab");
  for (const browser of ["chrome", "firefox"]) {
    const m = buildManifest(browser, "1.0.0");
    assert.deepEqual([...m.permissions].sort(), [...required].sort(), `${browser}: declared vs used permissions`);
  }
});

test("runtime permission requests stay within optional_host_permissions", () => {
  let calls = 0;
  for (const f of SOURCES) {
    const text = read(f);
    for (const m of text.matchAll(/permissions\.request\(\s*\{(.*?)\}\s*\)/g)) {
      calls++;
      const body = m[1];
      assert.ok(!/\bpermissions\s*:/.test(body), `${f}: requests API permissions at runtime (optional_permissions is not declared)`);
      assert.match(body, /^\s*origins:\s*\[`\$\{o\}\/\*`\]\s*$/, `${f}: requests a single origin + "/*"`);
    }
  }
  assert.equal(calls, 1, "exactly one permissions.request call (options page)");
  // normalizeBaseUrl returns http(s) origins only; both schemes must be requestable and nothing wider.
  const api = read("src/api.js");
  assert.match(api, /u\.protocol !== "https:" && u\.protocol !== "http:"/);
  assert.deepEqual([...OPTIONAL_HOSTS].sort(), ["http://*/*", "https://*/*"]);
});

test("package.json and build.mjs agree on name and leave the version to VERSION", () => {
  const pkg = JSON.parse(read("package.json"));
  assert.equal(pkg.private, true);
  assert.equal(pkg.version, undefined, "extension version comes only from the repository VERSION file");
  for (const field of ["manifest", "permissions", "host_permissions", "browser"]) assert.equal(pkg[field], undefined, `package.json has no ${field}`);
  assert.ok(read("build.mjs").includes(`\`${pkg.name}-\${browser}-\${version}.zip\``), `zip name uses package name ${pkg.name}`);
  const v = readVersion();
  for (const browser of ["chrome", "firefox"]) assert.equal(buildManifest(browser, v).version, v);
});

test("store docs describe the same permissions, name, homepage and data declaration as the manifest", () => {
  const privacy = read("store/privacy.md");
  const reviewer = read("store/reviewer-notes.md");
  const chrome = buildManifest("chrome", "1.0.0");
  const firefox = buildManifest("firefox", "1.0.0");

  // privacy.md's justification table: one row per API permission plus the optional host row, nothing else.
  const rows = [...privacy.matchAll(/^\| `([a-zA-Z_]+)`(?: \(([^)]*)\))? \|/gm)];
  const tablePerms = rows.map((r) => r[1]).filter((p) => p !== "optional_host_permissions");
  assert.deepEqual(tablePerms.sort(), [...PERMISSIONS].sort(), "privacy.md permission rows");
  const hostRow = rows.find((r) => r[1] === "optional_host_permissions");
  assert.ok(hostRow, "privacy.md has an optional_host_permissions row");
  const hostsIn = (s) => [...s.matchAll(/`([^`]+)`/g)].map((x) => x[1]).sort();
  assert.deepEqual(hostsIn(hostRow[2]), [...OPTIONAL_HOSTS].sort(), "privacy.md optional host patterns");
  const reviewerHeading = /^## \d+\. Why `optional_host_permissions` \(([^)]*)\)/m.exec(reviewer);
  assert.ok(reviewerHeading, "reviewer-notes.md explains optional_host_permissions");
  assert.deepEqual(hostsIn(reviewerHeading[1]), [...OPTIONAL_HOSTS].sort(), "reviewer-notes.md optional host patterns");
  for (const doc of [privacy, reviewer]) {
    assert.ok(!/`<all_urls>`/.test(doc), "store docs do not claim <all_urls>");
  }

  // Firefox data collection declaration quoted in the docs matches the manifest.
  const declared = JSON.stringify(firefox.browser_specific_settings.gecko.data_collection_permissions);
  for (const [name, doc] of [["privacy.md", privacy], ["reviewer-notes.md", reviewer]]) {
    const m = /data_collection_permissions`?(?::| is set to)\s*`?(\{[^}`]*\})`/.exec(doc);
    assert.ok(m, `${name} quotes data_collection_permissions`);
    assert.equal(JSON.stringify(JSON.parse(m[1])), declared, `${name} data_collection_permissions`);
  }

  // Listing name and homepage vs manifest/locales.
  for (const [file, label, locale] of [["store/listing-en.md", "Name", "en"], ["store/listing-ja.md", "拡張機能名", "ja"]]) {
    const doc = read(file);
    const name = new RegExp(`^- \\*\\*${label}\\*\\*: (.+)$`, "m").exec(doc);
    assert.ok(name, `${file} has a name line`);
    const messages = JSON.parse(read(`_locales/${locale}/messages.json`));
    assert.equal(name[1].trim(), messages.ext_name.message, `${file} name matches _locales/${locale} ext_name`);
    const home = /^- \*\*(?:Homepage URL|ホームページ URL)\*\*: `([^`]+)`/m.exec(doc);
    assert.ok(home, `${file} has a homepage line`);
    assert.equal(home[1], chrome.homepage_url, `${file} homepage matches manifest`);
  }
});

test("reviewer notes and README state the manifest's minimum Firefox versions", () => {
  const bss = buildManifest("firefox", "1.0.0").browser_specific_settings;
  const desktop = bss.gecko.strict_min_version.split(".")[0];
  const android = bss.gecko_android.strict_min_version.split(".")[0];
  const reviewer = read("store/reviewer-notes.md");
  assert.match(reviewer, new RegExp(`Firefox ${desktop} \\(\`strict_min_version\``), "reviewer-notes.md desktop minimum");
  assert.match(reviewer, new RegExp(`Firefox for Android ${android} \\(\`gecko_android\\.strict_min_version\``), "reviewer-notes.md Android minimum");
  const readme = readFileSync(join(repo, "README.md"), "utf8");
  assert.match(readme, new RegExp(`\\(Firefox ${desktop} or later[^)]*Firefox for Android ${android} or later`), "README.md Firefox minimums");
});

test("spec R6 lists the same API permissions as the manifest", () => {
  const spec = readFileSync(join(repo, "specs", "browser-extension.md"), "utf8");
  const r6 = /^- \[[ x]\] R6: .*$/m.exec(spec);
  assert.ok(r6, "R6 line in specs/browser-extension.md");
  const perms = /権限は ((?:`[a-zA-Z]+`・?)+) と/.exec(r6[0]);
  assert.ok(perms, "R6 names the API permissions");
  assert.deepEqual([...perms[1].matchAll(/`([a-zA-Z]+)`/g)].map((x) => x[1]).sort(), [...PERMISSIONS].sort());
});
