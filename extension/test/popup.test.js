// Popup UI: unreachable server (stopped or wrong URL) shows an error, keeps the Settings link working,
// and offers a Retry button when inspect cannot reach the server (or re-enables Save when save fails).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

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
    children: [],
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

function createPopupDocument() {
  const byId = new Map();
  const all = [];
  for (const m of popupHtml.matchAll(/<([a-z][a-z0-9-]*)(\s[^>]*?)?\/?>/gi)) {
    const attrs = {};
    for (const a of (m[2] || "").matchAll(/([a-zA-Z0-9:-]+)(?:="([^"]*)")?/g)) attrs[a[1]] = a[2] ?? "";
    const el = makeElement(m[1].toLowerCase(), attrs);
    all.push(el);
    if (el.id) byId.set(el.id, el);
  }
  const htmlEl = all.find((e) => e.tagName === "HTML") || makeElement("html");
  const bodyEl = all.find((e) => e.tagName === "BODY") || makeElement("body");
  return {
    documentElement: htmlEl,
    body: bodyEl,
    getElementById: (id) => byId.get(id) ?? null,
    querySelectorAll: (sel) => (sel === "[data-i18n]" ? all.filter((e) => Object.hasOwn(e.dataset, "i18n")) : []),
    createElement: (tag) => makeElement(tag),
  };
}

let activeSendMessage = async () => ({ ok: false, error: "network" });
let optionsOpened = 0;

const extStub = {
  i18n: {
    getUILanguage: () => "en-US",
    getMessage(key, subs) {
      const entry = enMessages[key];
      if (!entry) return "";
      let msg = entry.message;
      if (Array.isArray(subs)) subs.forEach((s, i) => (msg = msg.replaceAll(`$${i + 1}`, String(s))));
      return msg;
    },
  },
  runtime: {
    sendMessage: (msg) => activeSendMessage(msg),
    openOptionsPage() {
      optionsOpened++;
    },
  },
};

async function withPopupEnv(doc, fn) {
  const prevDoc = globalThis.document;
  const prevBrowser = globalThis.browser;
  const prevChrome = globalThis.chrome;
  globalThis.document = doc;
  globalThis.browser = extStub;
  delete globalThis.chrome;
  try {
    return await fn();
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
    if (prevBrowser === undefined) delete globalThis.browser;
    else globalThis.browser = prevBrowser;
    if (prevChrome === undefined) delete globalThis.chrome;
    else globalThis.chrome = prevChrome;
  }
}

async function openPopup(doc, sendMessage, tag) {
  optionsOpened = 0;
  activeSendMessage = sendMessage;
  await withPopupEnv(doc, async () => {
    await import(`../popup.js?popup=${tag}-${Date.now()}-${Math.random()}`);
    await new Promise((r) => setTimeout(r, 10));
  });
}

const SAMPLE_META = {
  found: true,
  title: "Offline Recovery Paper",
  authors: ["Alice Smith"],
  year: 2026,
  identifier: "2405.12345",
};

test("server unreachable on open shows error, Settings link works, and Retry recovers and allows saving", async () => {
  const doc = createPopupDocument();
  let reachable = false;
  const calls = [];

  await openPopup(
    doc,
    async (msg) => {
      calls.push(msg.type);
      if (msg.type === "inspect") {
        if (!reachable) {
          return {
            ok: true,
            configured: true,
            meta: SAMPLE_META,
            pdfCandidate: true,
            workspaces: [],
            lastWorkspaceId: "",
            workspaceError: "network",
          };
        }
        return {
          ok: true,
          configured: true,
          meta: SAMPLE_META,
          pdfCandidate: true,
          workspaces: [{ id: "ws-1", name: "Personal", role: "owner" }],
          lastWorkspaceId: "ws-1",
        };
      }
      if (msg.type === "save") {
        return { ok: true, kind: "new", hasPdf: true, url: "https://papers.example.com/papers/p1" };
      }
      throw new Error(`unexpected: ${msg.type}`);
    },
    "unreachable-inspect",
  );

  // Failure state: error displayed, Save disabled, Retry visible, Settings opens options page.
  assert.equal(doc.getElementById("detected").hidden, false);
  assert.equal(doc.getElementById("ws-row").hidden, true);
  assert.equal(doc.getElementById("save").disabled, true);
  assert.equal(doc.getElementById("result").hidden, false);
  assert.equal(doc.getElementById("result").className, "error");
  assert.equal(doc.getElementById("result").textContent, enMessages.err_network.message);
  assert.equal(doc.getElementById("retry").hidden, false);
  assert.equal(doc.getElementById("retry").disabled, false);

  await withPopupEnv(doc, () => doc.getElementById("open-options").dispatch("click"));
  assert.equal(optionsOpened, 1);

  // Server comes back up (or user fixed URL in Settings) -> clicking Retry reloads and enables Save.
  reachable = true;
  await withPopupEnv(doc, () => doc.getElementById("retry").dispatch("click"));

  assert.equal(doc.getElementById("retry").hidden, true);
  assert.equal(doc.getElementById("ws-row").hidden, false);
  assert.equal(doc.getElementById("save").disabled, false);
  assert.equal(doc.getElementById("result").hidden, true);
  assert.equal(doc.getElementById("workspace").children.length, 1);
  assert.equal(doc.getElementById("workspace").value, "ws-1");

  // Clicking Save now succeeds.
  await withPopupEnv(doc, () => doc.getElementById("save").dispatch("click"));
  assert.equal(doc.getElementById("result").hidden, false);
  assert.equal(doc.getElementById("result").className, "ok");
  assert.deepEqual(calls, ["inspect", "inspect", "save"]);
});

test("wrong URL (404 invalid or 502 server) on open shows clear error and Retry", async () => {
  for (const [code, key] of [
    ["invalid", "err_invalid"],
    ["server", "err_server"],
  ]) {
    const doc = createPopupDocument();
    await openPopup(
      doc,
      async () => ({
        ok: true,
        configured: true,
        meta: SAMPLE_META,
        pdfCandidate: false,
        workspaces: [],
        lastWorkspaceId: "",
        workspaceError: code,
      }),
      `wrong-url-${code}`,
    );
    assert.equal(doc.getElementById("result").className, "error");
    assert.equal(doc.getElementById("result").textContent, enMessages[key].message);
    assert.equal(doc.getElementById("save").disabled, true);
    assert.equal(doc.getElementById("retry").hidden, false);
  }
});

test("inspect failure itself shows error status with Retry and recovers when retried", async () => {
  const doc = createPopupDocument();
  let attempt = 0;
  await openPopup(
    doc,
    async () => {
      attempt++;
      if (attempt === 1) return { ok: false, error: "bad_url" };
      return {
        ok: true,
        configured: true,
        meta: SAMPLE_META,
        pdfCandidate: false,
        workspaces: [{ id: "ws-1", name: "Personal", role: "owner" }],
        lastWorkspaceId: "ws-1",
      };
    },
    "inspect-error",
  );

  assert.equal(doc.getElementById("detected").hidden, true);
  assert.equal(doc.getElementById("status").className, "error");
  assert.equal(doc.getElementById("status").textContent, enMessages.err_bad_url.message);
  assert.equal(doc.getElementById("retry").hidden, false);

  await withPopupEnv(doc, () => doc.getElementById("retry").dispatch("click"));
  assert.equal(doc.getElementById("detected").hidden, false);
  assert.equal(doc.getElementById("status").hidden, true);
  assert.equal(doc.getElementById("retry").hidden, true);
  assert.equal(doc.getElementById("save").disabled, false);
});

test("server becomes unreachable during Save: shows error, re-enables Save to retry, and Settings link works", async () => {
  const doc = createPopupDocument();
  let saveAttempts = 0;
  await openPopup(
    doc,
    async (msg) => {
      if (msg.type === "inspect") {
        return {
          ok: true,
          configured: true,
          meta: SAMPLE_META,
          pdfCandidate: false,
          workspaces: [{ id: "ws-1", name: "Personal", role: "owner" }],
          lastWorkspaceId: "ws-1",
        };
      }
      if (msg.type === "save") {
        saveAttempts++;
        if (saveAttempts === 1) return { ok: false, error: "network" };
        return { ok: true, kind: "wishlist", hasPdf: false, url: "https://papers.example.com/papers/p2" };
      }
      throw new Error(`unexpected: ${msg.type}`);
    },
    "save-retry",
  );

  await withPopupEnv(doc, () => doc.getElementById("save").dispatch("click"));
  assert.equal(doc.getElementById("result").className, "error");
  assert.equal(doc.getElementById("result").textContent, enMessages.err_network.message);
  assert.equal(doc.getElementById("save").disabled, false);

  await withPopupEnv(doc, () => doc.getElementById("open-options").dispatch("click"));
  assert.equal(optionsOpened, 1);

  await withPopupEnv(doc, () => doc.getElementById("save").dispatch("click"));
  assert.equal(doc.getElementById("result").className, "ok");
  assert.equal(saveAttempts, 2);
});
