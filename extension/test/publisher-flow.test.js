// Publisher pages end to end, without touching any real site: every fixture in test/fixtures/ is turned into a
// minimal document, the real collectPage() and fetchPdfInPage() run against it inside a stubbed
// scripting.executeScript, and the background's save handler talks to an in-memory BiblioFlow API.
// extract.test.js checks the fields extract() returns for each fixture; this file checks that those fields reach
// the right request: the PDF is fetched from the page's own PDF URL with the page's cookies, the upload carries
// the identifier, and a publisher that refuses the PDF still gives a wishlist entry with the identifier.
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { extract } from "../src/extract.js";
import { collectPage } from "../src/page.js";

const EXT_ID = "test-extension";
const API_ORIGIN = "https://papers.example.com";
const PAT = "bf_pat_fixture";
const PDF_BYTES = new TextEncoder().encode("%PDF-1.7\n% fixture\n");
const dir = join(dirname(fileURLToPath(import.meta.url)), "fixtures");
const fixtures = readdirSync(dir)
  .filter((f) => f.endsWith(".html"))
  .map((f) => f.slice(0, -5))
  .sort();

// ---- a document built from a fixture, shaped like what collectPage() reads in a real tab

const unescape = (s) =>
  s.replaceAll("&lt;", "<").replaceAll("&gt;", ">").replaceAll("&quot;", '"').replaceAll("&#39;", "'").replaceAll("&amp;", "&");
const attrsOf = (s) => Object.fromEntries([...s.matchAll(/([\w:-]+)="([^"]*)"/g)].map((a) => [a[1].toLowerCase(), unescape(a[2])]));
const element = (attrs) => ({ getAttribute: (k) => (Object.hasOwn(attrs, k.toLowerCase()) ? attrs[k.toLowerCase()] : null) });

function documentFor(name) {
  const html = readFileSync(join(dir, `${name}.html`), "utf8");
  const url = /<!-- url: (\S+) -->/.exec(html)[1];
  const metas = [...html.matchAll(/<meta\s([^>]*)>/g)].map((m) => element(attrsOf(m[1])));
  // The fixtures are our own files: plain string search for the inline scripts (no tag regex).
  const scripts = [];
  for (let at = html.indexOf("<script"); at >= 0; at = html.indexOf("<script", at + 1)) {
    const open = html.indexOf(">", at);
    const close = html.indexOf("</script", open);
    const attrs = attrsOf(html.slice(at, open));
    scripts.push({ src: attrs.src || "", textContent: html.slice(open + 1, close) });
  }
  const t = /<title>([^<]*)<\/title>/.exec(html);
  const doc = {
    title: t ? unescape(t[1]) : "",
    contentType: "text/html",
    querySelectorAll: (sel) => (sel === "meta" ? metas : []),
    scripts,
  };
  return { url, doc };
}

// ---- stubs: extension APIs, the tab's own fetch (publisher), and the BiblioFlow API

// Node has no FileReader; fetchPdfInPage only uses readAsDataURL.
class FileReaderStub {
  readAsDataURL(blob) {
    blob.arrayBuffer().then(
      (buf) => {
        this.result = `data:${blob.type || "application/octet-stream"};base64,${Buffer.from(buf).toString("base64")}`;
        this.onload();
      },
      (e) => {
        this.error = e;
        this.onerror();
      },
    );
  }
}

const state = {};
function reset(name, publisher) {
  const { url, doc } = documentFor(name);
  Object.assign(state, { url, doc, publisher, pageFetches: [], apiCalls: [], inPage: false });
}

let listener;
globalThis.chrome = {
  runtime: { id: EXT_ID, onMessage: { addListener: (fn) => (listener = fn) } },
  tabs: { query: async () => [{ id: 3, url: state.url, title: state.doc.title }] },
  permissions: { contains: async () => true },
  scripting: {
    // Runs the injected function for real, with the fixture as the page's document and location.
    executeScript: async ({ target, func, args = [] }) => {
      assert.equal(target.tabId, 3);
      const saved = { document: globalThis.document, location: globalThis.location, FileReader: globalThis.FileReader };
      Object.assign(globalThis, { document: state.doc, location: new URL(state.url), FileReader: FileReaderStub });
      state.inPage = true;
      try {
        return [{ result: await func(...args) }];
      } finally {
        state.inPage = false;
        for (const [k, v] of Object.entries(saved)) {
          if (v === undefined) delete globalThis[k];
          else globalThis[k] = v;
        }
      }
    },
  },
  storage: {
    local: {
      get: async () => ({ baseUrl: API_ORIGIN, pat: PAT, maxPdfMb: 50, lastWorkspaceId: "" }),
      set: async () => {},
    },
  },
};

const json = (status, body) => ({
  status,
  ok: status >= 200 && status < 300,
  type: "basic",
  headers: new Headers({ "content-type": "application/json" }),
  json: async () => body,
});

globalThis.fetch = async (url, init = {}) => {
  url = String(url);
  if (url.startsWith(`${API_ORIGIN}/`)) {
    assert.equal(state.inPage, false, "the page context never talks to BiblioFlow");
    const call = { path: url.slice(API_ORIGIN.length), init };
    state.apiCalls.push(call);
    if (call.path === "/api/v1/papers/upload") return json(201, { id: "p-up", has_pdf: true, created_at: new Date().toISOString() });
    if (call.path === "/api/v1/papers/metadata-only") return json(201, { id: "p-wish", has_pdf: false });
    return json(404, { detail: "not found" });
  }
  // Anything else is the publisher, reached only from inside the page (fetchPdfInPage).
  assert.equal(state.inPage, true, `the background does not fetch publisher URLs itself: ${url}`);
  state.pageFetches.push({ url, init });
  return state.publisher(url);
};

await import("../src/background.js");

function send(msg) {
  return new Promise((resolve) => {
    if (!listener(msg, { id: EXT_ID }, resolve)) resolve(undefined);
  });
}

const servesPdf = (pdfUrl) => (url) =>
  url === pdfUrl
    ? new Response(PDF_BYTES, { status: 200, headers: { "content-type": "application/pdf", "content-length": String(PDF_BYTES.length) } })
    : new Response("not here", { status: 404 });

// What the fixture should produce: extract() on the fixture read directly here, not through collectPage(), so a
// change in how collectPage() or the background reads the page shows up as a difference.
function readFixture(name) {
  const { url, doc } = documentFor(name);
  const metas = doc
    .querySelectorAll("meta")
    .map((el) => ({ name: el.getAttribute("name") || el.getAttribute("property"), content: el.getAttribute("content") }))
    .filter((m) => m.name && m.content);
  const script = doc.scripts.find((s) => s.textContent.includes("xplGlobal.document.metadata"));
  const embedded = script && /(^|\.)ieeexplore\.ieee\.org$/.test(new URL(url).hostname) ? script.textContent : null;
  return { url, title: doc.title, metas, embedded };
}
const expected = (name) => extract(readFixture(name));

test("every publisher fixture is exercised and has an identifier", () => {
  assert.ok(fixtures.length >= 40, `found ${fixtures.length} fixtures`);
  for (const name of fixtures) assert.ok(expected(name).identifier, `${name}: no identifier`);
});

for (const name of fixtures) {
  test(`publisher flow: ${name}`, async () => {
    const want = expected(name);

    // 1. collectPage() in the page returns every named <meta> (name or property) and IEEE's inline record.
    reset(name, servesPdf(want.pdfUrl));
    const [{ result: page }] = await globalThis.chrome.scripting.executeScript({ target: { tabId: 3 }, func: collectPage });
    const { url, title, metas, embedded } = readFixture(name);
    assert.deepEqual({ url: page.url, title: page.title, metas: page.metas, embedded: page.embedded }, { url, title, metas, embedded });

    // 2. The popup's inspect finds the paper.
    reset(name, servesPdf(want.pdfUrl));
    const shown = await send({ type: "inspect" });
    assert.equal(shown.ok, true);
    assert.equal(shown.meta.identifier, want.identifier, "identifier shown in the popup");
    assert.equal(shown.meta.title, want.title, "title shown in the popup");
    assert.equal(shown.pdfCandidate, Boolean(want.pdfUrl));
    assert.deepEqual(state.pageFetches, [], "inspect does not download the PDF");

    // 3. Save while the publisher serves the PDF at its advertised URL.
    reset(name, servesPdf(want.pdfUrl));
    const saved = await send({ type: "save", workspaceId: "ws-1" });
    assert.equal(saved.ok, true, JSON.stringify(saved));
    assert.equal(state.apiCalls.length, 1, "exactly one request to BiblioFlow");
    const [call] = state.apiCalls;
    assert.equal(call.init.headers.Authorization, `Bearer ${PAT}`);
    if (want.pdfUrl) {
      assert.deepEqual(
        state.pageFetches.map((f) => f.url),
        [want.pdfUrl],
        "the PDF is fetched once, from the page's PDF URL",
      );
      const pageInit = state.pageFetches[0].init;
      assert.equal(pageInit.credentials, "include", "with the page's cookies");
      assert.equal(pageInit.headers, undefined, "and no BiblioFlow headers (the PAT never goes to the publisher)");
      assert.equal(call.path, "/api/v1/papers/upload");
      const form = call.init.body;
      assert.equal(form.get("identifier"), want.identifier);
      assert.equal(form.get("workspace_id"), "ws-1");
      assert.deepEqual(new Uint8Array(await form.get("file").arrayBuffer()), PDF_BYTES);
      assert.deepEqual([saved.kind, saved.hasPdf], ["new", true]);
    } else {
      assert.deepEqual(state.pageFetches, [], "no PDF URL: nothing is downloaded");
      assert.equal(call.path, "/api/v1/papers/metadata-only");
      assert.equal(JSON.parse(call.init.body).identifier, want.identifier);
      assert.deepEqual([saved.kind, saved.pdfReason], ["wishlist", "no_pdf"]);
    }
    assert.equal(saved.url, `${API_ORIGIN}/papers/${call.path.endsWith("upload") ? "p-up" : "p-wish"}`);

    // 4. The publisher refuses the PDF (paywall) or answers with an HTML page: still saved by identifier.
    if (want.pdfUrl) {
      for (const [publisher, reason] of [
        [() => new Response("denied", { status: 403 }), "forbidden"],
        [() => new Response("<!doctype html><p>Sign in</p>", { status: 200, headers: { "content-type": "text/html" } }), "not_pdf"],
      ]) {
        reset(name, publisher);
        const r = await send({ type: "save", workspaceId: "ws-1" });
        assert.equal(r.ok, true, `${reason}: ${JSON.stringify(r)}`);
        assert.deepEqual([r.kind, r.hasPdf, r.pdfReason], ["wishlist", false, reason]);
        assert.deepEqual(
          state.apiCalls.map((c) => c.path),
          ["/api/v1/papers/metadata-only"],
          `${reason}: no upload is attempted`,
        );
        assert.equal(JSON.parse(state.apiCalls[0].init.body).identifier, want.identifier);
      }
    }
  });
}
