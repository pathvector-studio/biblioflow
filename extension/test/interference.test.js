// Headless resilience checks for browser-extension / content-blocker interference.
// Tests what can be verified without a real browser profile:
//   1. popup.js rendering, localization, and save flow when third-party extensions mutate
//      popup.html's DOM (Dark Reader / Grammarly / cosmetic-filter attributes, injected
//      <style> and sibling nodes, unknown data-i18n attributes).
//   2. Graceful error display and button re-enabling when a content blocker blocks network
//      requests during inspect/save.
//   3. collectPage() + extract() resilience against extension-injected <meta> and <script>
//      elements on academic publisher pages.
//   4. fetchPdfInPage() graceful fallback when a blocker aborts fetch, returns 403, or
//      substitutes an HTML interstitial instead of %PDF-.
//
// What still requires a real browser profile (cannot be verified here): live third-party
// extension runtimes (uBlock Origin filter lists, password-manager overlays, Firefox ETP /
// Safari ITP cookie partitioning) and real browser toolbar popup chrome.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { extract } from "../src/extract.js";
import { collectPage, fetchPdfInPage } from "../src/page.js";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const popupHtml = readFileSync(join(root, "popup.html"), "utf8");
const enMessages = JSON.parse(readFileSync(join(root, "_locales/en/messages.json"), "utf8"));

function makeElement(tag, attrs = {}) {
  const listeners = new Map();
  const el = {
    tagName: tag.toUpperCase(),
    id: attrs.id || "",
    className: attrs.class || "",
    hidden: Object.hasOwn(attrs, "hidden"),
    disabled: false,
    value: "",
    href: "",
    target: "",
    rel: "",
    textContent: "",
    dataset: {},
    attributes: { ...attrs },
    children: [],
    setAttribute(name, val) {
      this.attributes[name] = String(val);
      if (name === "id") this.id = String(val);
      if (name === "class") this.className = String(val);
      if (name.startsWith("data-")) {
        const camel = name.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
        this.dataset[camel] = String(val);
      }
    },
    getAttribute(name) {
      return Object.hasOwn(this.attributes, name) ? this.attributes[name] : null;
    },
    append(...nodes) {
      for (const n of nodes) this.children.push(n);
    },
    replaceChildren(...nodes) {
      this.children = [...nodes];
    },
    addEventListener(type, fn) {
      const list = listeners.get(type) || [];
      list.push(fn);
      listeners.set(type, list);
    },
    async dispatch(type, event = { preventDefault() {} }) {
      for (const fn of listeners.get(type) || []) await fn(event);
    },
  };
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith("data-")) {
      const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
      el.dataset[camel] = v;
    }
  }
  return el;
}

// Parse all elements from popup.html into a lightweight document harness.
function createPopupDocument() {
  const byId = new Map();
  const all = [];
  const tagRe = /<([a-z][a-z0-9-]*)(\s[^>]*?)?\/?>/gi;
  for (const m of popupHtml.matchAll(tagRe)) {
    const tag = m[1].toLowerCase();
    const rawAttrs = m[2] || "";
    const attrs = {};
    for (const a of rawAttrs.matchAll(/([a-zA-Z0-9:-]+)(?:="([^"]*)")?/g)) {
      attrs[a[1]] = a[2] ?? "";
    }
    const el = makeElement(tag, attrs);
    all.push(el);
    if (el.id) byId.set(el.id, el);
  }
  const htmlEl = all.find((e) => e.tagName === "HTML") || makeElement("html");
  const bodyEl = all.find((e) => e.tagName === "BODY") || makeElement("body");
  return {
    documentElement: htmlEl,
    body: bodyEl,
    all,
    getElementById: (id) => byId.get(id) ?? null,
    querySelectorAll: (sel) => {
      if (sel === "[data-i18n]") return all.filter((e) => Object.hasOwn(e.dataset, "i18n"));
      return [];
    },
    createElement: (tag) => makeElement(tag),
    inject(el) {
      all.push(el);
      if (el.id && !byId.has(el.id)) byId.set(el.id, el);
      bodyEl.append(el);
      return el;
    },
  };
}

let activeSendMessage = async () => ({ ok: false, error: "network" });

const sharedExtStub = {
  i18n: {
    getUILanguage: () => "en-US",
    getMessage(key, subs) {
      const entry = enMessages[key];
      if (!entry) return "";
      let msg = entry.message;
      if (Array.isArray(subs)) {
        subs.forEach((s, i) => {
          msg = msg.replaceAll(`$${i + 1}`, String(s));
        });
      }
      return msg;
    },
  },
  runtime: {
    sendMessage: (msg) => activeSendMessage(msg),
    openOptionsPage() {},
  },
};

async function runPopup(doc, sendMessage, caseTag) {
  const prevDoc = globalThis.document;
  const prevBrowser = globalThis.browser;
  const prevChrome = globalThis.chrome;
  activeSendMessage = sendMessage;
  globalThis.document = doc;
  globalThis.browser = sharedExtStub;
  delete globalThis.chrome;
  try {
    await import(`../popup.js?interference=${caseTag}-${Date.now()}-${Math.random()}`);
    // Let main()'s microtasks settle.
    await new Promise((r) => setTimeout(r, 10));
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
    if (prevBrowser === undefined) delete globalThis.browser;
    else globalThis.browser = prevBrowser;
    if (prevChrome === undefined) delete globalThis.chrome;
    else globalThis.chrome = prevChrome;
  }
}

async function clickSave(doc) {
  const prevDoc = globalThis.document;
  const prevBrowser = globalThis.browser;
  globalThis.document = doc;
  globalThis.browser = sharedExtStub;
  try {
    await doc.getElementById("save").dispatch("click");
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
    if (prevBrowser === undefined) delete globalThis.browser;
    else globalThis.browser = prevBrowser;
  }
}

test("popup renders and saves cleanly under Dark Reader / Grammarly / content-blocker DOM mutations", async () => {
  const doc = createPopupDocument();

  // Simulate common third-party extension DOM mutations before popup.js runs:
  // 1. Dark Reader attributes & injected <style>
  doc.documentElement.setAttribute("data-darkreader-mode", "dynamic");
  doc.documentElement.setAttribute("data-darkreader-scheme", "dark");
  doc.inject(makeElement("style", { class: "darkreader darkreader--fallback" }));
  // 2. Grammarly / password-manager attributes and injected overlay container
  doc.body.setAttribute("data-new-gr-c-s-check-loaded", "14.1200.0");
  doc.body.setAttribute("data-gr-ext-installed", "");
  doc.inject(makeElement("div", { "data-grammarly-shadow-root": "true", class: "adblock-cosmetic-stub" }));
  // 3. Content-blocker attribute on existing popup elements + injected unknown data-i18n node
  doc.getElementById("detected").setAttribute("data-adblock-checked", "1");
  doc.getElementById("save").setAttribute("data-ext-overlay", "1");
  const foreignI18n = doc.inject(makeElement("span", { "data-i18n": "third_party_unknown_key" }));

  const messages = [];
  await runPopup(
    doc,
    async (msg) => {
      messages.push(msg);
      if (msg.type === "inspect") {
        return {
          ok: true,
          configured: true,
          meta: {
            found: true,
            title: "Resilient Paper Under Extension Noise",
            authors: ["Alice Smith", "Bob Jones"],
            year: 2026,
            identifier: "10.1145/3651890",
          },
          pdfCandidate: "https://arxiv.org/pdf/2405.12345.pdf",
          workspaces: [
            { id: "ws-viewer", name: "Read Only", role: "viewer" },
            { id: "ws-main", name: "Personal", role: "owner" },
          ],
          lastWorkspaceId: "ws-main",
        };
      }
      if (msg.type === "save") {
        return {
          ok: true,
          kind: "new",
          hasPdf: true,
          url: "https://localhost:18443/papers/p1",
        };
      }
      throw new Error(`unexpected message: ${msg.type}`);
    },
    "dom-mutations",
  );

  assert.equal(doc.documentElement.lang, "en");
  assert.equal(foreignI18n.textContent, "third_party_unknown_key");
  assert.equal(doc.getElementById("detected").hidden, false);
  assert.equal(doc.getElementById("d-title").textContent, "Resilient Paper Under Extension Noise");
  assert.equal(doc.getElementById("d-authors").textContent, "Alice Smith, Bob Jones");
  assert.equal(doc.getElementById("d-year").textContent, "2026");
  assert.equal(doc.getElementById("d-id").textContent, "10.1145/3651890");
  assert.equal(doc.getElementById("workspace").value, "ws-main");

  // Trigger save click and verify result link renders despite the injected DOM noise.
  await clickSave(doc);

  assert.equal(doc.getElementById("save").disabled, false);
  assert.equal(doc.getElementById("result").hidden, false);
  assert.equal(doc.getElementById("result").className, "ok");
  const link = doc.getElementById("result").children.find((c) => c.tagName === "A");
  assert.ok(link, "result should contain Open in BiblioFlow link");
  assert.equal(link.href, "https://localhost:18443/papers/p1");
  assert.deepEqual(
    messages.map((m) => m.type),
    ["inspect", "save"],
  );
});

test("popup shows network error and re-enables Save when a content blocker blocks the request", async () => {
  const doc = createPopupDocument();
  await runPopup(
    doc,
    async (msg) => {
      if (msg.type === "inspect") {
        return {
          ok: true,
          configured: true,
          meta: { found: true, title: "Blocked Save Paper", authors: [], year: 2025, identifier: "2405.12345" },
          pdfCandidate: null,
          workspaces: [{ id: "ws-1", name: "Personal", role: "owner" }],
          lastWorkspaceId: "ws-1",
        };
      }
      if (msg.type === "save") return { ok: false, error: "network" };
      throw new Error(`unexpected: ${msg.type}`);
    },
    "blocked-save",
  );

  await clickSave(doc);

  assert.equal(doc.getElementById("save").disabled, false);
  assert.equal(doc.getElementById("result").hidden, false);
  assert.equal(doc.getElementById("result").className, "error");
  assert.equal(doc.getElementById("result").textContent, enMessages.err_network.message);
});

test("collectPage() + extract() stay clean when extensions inject noisy meta and script tags", () => {
  const prevDoc = globalThis.document;
  const prevLoc = globalThis.location;
  const fakeMetas = [
    // Extension-injected noise: missing content, missing name, dark-mode / tracker tags
    { getAttribute: (k) => (k === "name" ? "darkreader-lock" : null) },
    { getAttribute: (k) => (k === "property" ? "ext:injected" : k === "content" ? "1" : null) },
    { getAttribute: () => null },
    // Real academic citation tags
    { getAttribute: (k) => (k === "name" ? "citation_title" : k === "content" ? "Noise-Resistant Extraction" : null) },
    { getAttribute: (k) => (k === "name" ? "citation_author" : k === "content" ? "Jane Doe" : null) },
    { getAttribute: (k) => (k === "name" ? "citation_publication_date" : k === "content" ? "2026/05/01" : null) },
    { getAttribute: (k) => (k === "name" ? "citation_doi" : k === "content" ? "10.1145/3651890" : null) },
    {
      getAttribute: (k) =>
        k === "name"
          ? "citation_pdf_url"
          : k === "content"
            ? "https://dl.acm.org/doi/pdf/10.1145/3651890"
            : null,
    },
  ];
  globalThis.location = {
    href: "https://dl.acm.org/doi/10.1145/3651890",
    hostname: "dl.acm.org",
  };
  globalThis.document = {
    title: "Noise-Resistant Extraction | ACM",
    contentType: "text/html",
    querySelectorAll: (sel) => (sel === "meta" ? fakeMetas : []),
    scripts: [
      { src: "chrome-extension://fake/inject.js", textContent: "" },
      { src: "", textContent: "window.__adblockInjected = true;" },
    ],
  };
  try {
    const page = collectPage();
    const meta = extract(page);
    assert.equal(meta.found, true);
    assert.equal(meta.title, "Noise-Resistant Extraction");
    assert.deepEqual(meta.authors, ["Jane Doe"]);
    assert.equal(meta.year, 2026);
    assert.equal(meta.doi, "10.1145/3651890");
    assert.equal(meta.pdfUrl, "https://dl.acm.org/doi/pdf/10.1145/3651890");
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
    if (prevLoc === undefined) delete globalThis.location;
    else globalThis.location = prevLoc;
  }
});

test("fetchPdfInPage() degrades cleanly when a content blocker aborts, returns 403, or injects HTML", async () => {
  const prevFetch = globalThis.fetch;
  try {
    // 1. Content blocker aborts fetch (TypeError)
    globalThis.fetch = async () => {
      throw new TypeError("Failed to fetch");
    };
    assert.deepEqual(await fetchPdfInPage("https://example.org/paper.pdf", 1024 * 1024), {
      ok: false,
      reason: "network",
    });

    // 2. Privacy/blocker extension or paywall returns 403
    globalThis.fetch = async () => ({ ok: false, status: 403, headers: new Headers() });
    assert.deepEqual(await fetchPdfInPage("https://example.org/paper.pdf", 1024 * 1024), {
      ok: false,
      reason: "forbidden",
    });

    // 3. Blocker / captive interstitial returns 200 HTML instead of %PDF-
    const htmlBytes = new TextEncoder().encode("<!doctype html><html><body>Blocked</body></html>");
    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      headers: new Headers({ "content-length": String(htmlBytes.byteLength) }),
      blob: async () => new Blob([htmlBytes], { type: "text/html" }),
    });
    assert.deepEqual(await fetchPdfInPage("https://example.org/paper.pdf", 1024 * 1024), {
      ok: false,
      reason: "not_pdf",
    });
  } finally {
    if (prevFetch === undefined) delete globalThis.fetch;
    else globalThis.fetch = prevFetch;
  }
});
