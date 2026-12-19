// i18n consistency: _locales/en vs _locales/ja vs the keys the manifest and the extension's code reference.
// Detection only. When one of these fails, add the missing key from existing wording or fix the reference;
// do not loosen the check.
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { buildManifest } from "../manifest.mjs";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (rel) => readFileSync(join(root, rel), "utf8");
const LOCALES = ["en", "ja"];
const catalogs = Object.fromEntries(LOCALES.map((l) => [l, JSON.parse(read(`_locales/${l}/messages.json`))]));

// Every shipped script and page, found on disk so a new file cannot slip past the scan.
const SOURCES = [
  ...readdirSync(root).filter((f) => /\.(?:js|html)$/.test(f)),
  ...readdirSync(join(root, "src")).filter((f) => f.endsWith(".js")).map((f) => `src/${f}`),
].sort();
const text = Object.fromEntries(SOURCES.map((f) => [f, read(f)]));

// Calls whose key is computed at runtime. Each one is listed here with the prefix it builds, so adding a new
// computed key is a deliberate change (and its possible values are checked below).
const DYNAMIC_CALLS = [
  { file: "src/ui.js", call: "t(el.dataset.i18n)", prefix: null }, // data-i18n attributes, scanned in the HTML
  { file: "src/ui.js", call: "getMessage(key, subs)", prefix: null }, // the t() helper itself
  { file: "src/ui.js", call: "getMessage(`err_${code}`)", prefix: "err_" },
  { file: "popup.js", call: "t(`result_${r.kind}`)", prefix: "result_" },
  { file: "popup.js", call: "t(`pdf_reason_${r.pdfReason || \"no_pdf\"}`)", prefix: "pdf_reason_" },
];

const CALL_RE = /\b(t|getMessage)\(\s*/g;

// Literal key + number of substitutions for every t("...")/getMessage("...") call; anything else must be in DYNAMIC_CALLS.
function scanCalls() {
  const literal = [];
  const dynamic = [];
  for (const [file, src] of Object.entries(text)) {
    for (const m of src.matchAll(CALL_RE)) {
      const start = m.index + m[0].length;
      const lit = /^(["'])([A-Za-z0-9_@]+)\1\s*(\)|,\s*\[([^\]]*)\]\s*\))/.exec(src.slice(start));
      if (lit) {
        const subs = lit[4] === undefined ? 0 : splitTopLevel(lit[4]).length;
        literal.push({ file, key: lit[2], subs });
        continue;
      }
      // Skip the definitions (`const t = (key, subs) =>` is not a call; `function t(` neither).
      if (/(?:function\s+|const\s+)$/.test(src.slice(0, m.index))) continue;
      dynamic.push({ file, call: `${m[1]}(${balanced(src, start)})` });
    }
  }
  return { literal, dynamic };
}

function balanced(src, i) {
  let depth = 1;
  let j = i;
  while (j < src.length && depth > 0) {
    if (src[j] === "(") depth++;
    else if (src[j] === ")") depth--;
    j++;
  }
  return src.slice(i, j - 1);
}

function splitTopLevel(s) {
  const out = [];
  let depth = 0;
  let cur = "";
  for (const ch of s) {
    if ("([{".includes(ch)) depth++;
    if (")]}".includes(ch)) depth--;
    if (ch === "," && depth === 0) {
      out.push(cur);
      cur = "";
    } else cur += ch;
  }
  if (cur.trim()) out.push(cur);
  return out.filter((x) => x.trim());
}

function manifestKeys() {
  const out = new Set();
  const walk = (v) => {
    if (typeof v === "string") for (const m of v.matchAll(/__MSG_([A-Za-z0-9_@]+)__/g)) out.add(m[1]);
    else if (v && typeof v === "object") Object.values(v).forEach(walk);
  };
  for (const browser of ["chrome", "firefox"]) walk(buildManifest(browser, "1.0.0"));
  return out;
}

function htmlKeys() {
  const out = new Set();
  for (const [file, src] of Object.entries(text)) {
    if (!file.endsWith(".html")) continue;
    for (const m of src.matchAll(/\bdata-i18n="([^"]*)"/g)) out.add(m[1]);
    for (const m of src.matchAll(/__MSG_([A-Za-z0-9_@]+)__/g)) out.add(m[1]);
  }
  return out;
}

// Values the computed keys can take, read from where the code produces them.
function dynamicValues() {
  const strings = (s) => [...s.matchAll(/"([a-z_]+)"/g)].map((m) => m[1]);
  const all = Object.values(text).join("\n");
  const err = new Set(["unknown"]);
  for (const m of all.matchAll(/new ApiError\(\s*"([a-z_]+)"/g)) err.add(m[1]);
  for (const m of all.matchAll(/\berror:\s*"([a-z_]+)"/g)) err.add(m[1]);
  for (const m of all.matchAll(/errorText\(\s*"([a-z_]+)"\s*\)/g)) err.add(m[1]);
  // The ApiError code comment in api.js documents the full set; keep it in the scan too.
  const doc = /this\.code = code; \/\/ (.*)$/m.exec(text["src/api.js"]);
  assert.ok(doc, "api.js documents the ApiError codes");
  for (const c of doc[1].split("|")) err.add(c.trim());

  const reason = new Set(["no_pdf"]);
  for (const f of ["src/background.js", "src/page.js", "src/save.js"]) {
    for (const m of text[f].matchAll(/\breason:\s*([^,}\n]*)/g)) strings(m[1]).forEach((v) => reason.add(v));
    for (const m of text[f].matchAll(/\breason\)\s*\|\|\s*"([a-z_]+)"/g)) reason.add(m[1]);
  }

  const kind = new Set();
  for (const m of text["src/save.js"].matchAll(/\bkind:\s*([^,}\n]*)/g)) strings(m[1]).forEach((v) => kind.add(v));
  return { err_: err, pdf_reason_: reason, result_: kind };
}

// $1..$9 the message consumes, directly or through a placeholder's content.
function substitutions(entry) {
  const used = new Set();
  const addFrom = (s) => {
    for (const m of s.replaceAll("$$", "").matchAll(/\$(\d)(?!\$)/g)) used.add(Number(m[1]));
  };
  addFrom(entry.message.replace(/\$[A-Za-z0-9_@]+\$/g, ""));
  for (const ph of Object.values(entry.placeholders || {})) addFrom(ph.content || "");
  return used;
}

test("en and ja define exactly the same keys", () => {
  const en = new Set(Object.keys(catalogs.en));
  const ja = new Set(Object.keys(catalogs.ja));
  assert.deepEqual([...en].filter((k) => !ja.has(k)), [], "keys only in en");
  assert.deepEqual([...ja].filter((k) => !en.has(k)), [], "keys only in ja");
  for (const l of LOCALES) {
    for (const [k, v] of Object.entries(catalogs[l])) {
      assert.match(k, /^[A-Za-z0-9_@]+$/, `${l}: key ${k} uses only the characters chrome.i18n allows`);
      assert.equal(typeof v.message, "string", `${l}.${k}.message is a string`);
      assert.ok(v.message.trim(), `${l}.${k} is non-empty`);
    }
  }
  // Key lookup is case-insensitive in chrome.i18n; two keys differing only in case would shadow each other.
  const lower = Object.keys(catalogs.en).map((k) => k.toLowerCase());
  assert.equal(new Set(lower).size, lower.length, "no keys that differ only in case");
});

test("every computed message key is a reviewed one", () => {
  const { dynamic } = scanCalls();
  const allowed = DYNAMIC_CALLS.map((d) => `${d.file}|${d.call}`);
  for (const d of dynamic) {
    assert.ok(allowed.includes(`${d.file}|${d.call}`), `${d.file}: computed message key ${d.call} is not listed in DYNAMIC_CALLS`);
  }
  for (const a of allowed) {
    assert.ok(dynamic.some((d) => `${d.file}|${d.call}` === a), `DYNAMIC_CALLS entry ${a} no longer exists in the code`);
  }
});

test("every key the manifest, pages and code reference exists in both locales", () => {
  const { literal } = scanCalls();
  const refs = new Map();
  const add = (k, where) => refs.set(k, [...(refs.get(k) || []), where]);
  for (const k of manifestKeys()) add(k, "manifest");
  for (const k of htmlKeys()) add(k, "html");
  for (const c of literal) add(c.key, c.file);
  for (const [prefix, values] of Object.entries(dynamicValues())) {
    assert.ok(values.size > 0, `found values for ${prefix}*`);
    for (const v of values) add(`${prefix}${v}`, `computed ${prefix}*`);
  }
  assert.ok(refs.has("ext_name") && refs.has("action_title"), "scanner sees the manifest keys");
  for (const l of LOCALES) {
    const missing = [...refs].filter(([k]) => !(k in catalogs[l])).map(([k, w]) => `${k} (${[...new Set(w)].join(", ")})`);
    assert.deepEqual(missing, [], `keys referenced but missing from _locales/${l}`);
  }
});

test("no message key is defined but never referenced", () => {
  const { literal } = scanCalls();
  const used = new Set([...manifestKeys(), ...htmlKeys(), ...literal.map((c) => c.key)]);
  const prefixes = DYNAMIC_CALLS.map((d) => d.prefix).filter(Boolean);
  const orphans = Object.keys(catalogs.en).filter((k) => !used.has(k) && !prefixes.some((p) => k.startsWith(p)));
  assert.deepEqual(orphans, [], "unreferenced keys in _locales");
});

test("placeholders agree between locales and with the substitutions the code passes", () => {
  for (const key of Object.keys(catalogs.en)) {
    const per = {};
    for (const l of LOCALES) {
      const entry = catalogs[l][key];
      const defined = Object.keys(entry.placeholders || {}).map((n) => n.toLowerCase());
      for (const n of defined) assert.match(n, /^[a-z0-9_@]+$/, `${l}.${key}: placeholder name ${n}`);
      // $NAME$ references in the message must be defined (names are case-insensitive).
      const named = [...entry.message.replaceAll("$$", "").matchAll(/\$([A-Za-z0-9_@]+)\$/g)].map((m) => m[1].toLowerCase());
      for (const n of named) assert.ok(defined.includes(n), `${l}.${key}: $${n}$ has no placeholder definition`);
      for (const [n, ph] of Object.entries(entry.placeholders || {})) {
        assert.equal(typeof ph.content, "string", `${l}.${key}: placeholder ${n} has content`);
      }
      per[l] = { defined: defined.sort(), named: [...new Set(named)].sort(), subs: [...substitutions(entry)].sort() };
    }
    assert.deepEqual(per.ja, per.en, `placeholders and $n substitutions of ${key} match between en and ja`);
  }

  const { literal } = scanCalls();
  for (const c of literal) {
    const entry = catalogs.en[c.key];
    if (!entry) continue; // reported by the "exists in both locales" test
    const needed = Math.max(0, ...substitutions(entry));
    assert.equal(c.subs, needed, `${c.file}: ${c.key} uses $1..$${needed} but the call passes ${c.subs} substitution(s)`);
  }
  // Computed keys and data-i18n / manifest keys are looked up without substitutions.
  const computed = DYNAMIC_CALLS.map((d) => d.prefix).filter(Boolean);
  const literalKeys = new Set(literal.map((c) => c.key));
  for (const key of Object.keys(catalogs.en)) {
    if (literalKeys.has(key)) continue;
    const viaNoSubs = [...manifestKeys(), ...htmlKeys()].includes(key) || computed.some((p) => key.startsWith(p));
    if (viaNoSubs) assert.equal(substitutions(catalogs.en[key]).size, 0, `${key} needs substitutions but is looked up without them`);
  }
});
