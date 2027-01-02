// Drives the background's message handlers (src/background.js) with stubbed extension APIs and fetch.
// No real server or browser: every API call goes to the in-memory `state.api` handler below.
import assert from "node:assert/strict";
import test from "node:test";

const EXT_ID = "test-extension";
const PDF_B64 = Buffer.from("%PDF-1.7 test").toString("base64");
const PAGE_URL = "https://publisher.example/article/1";

const state = {};
function reset() {
  Object.assign(state, {
    settings: { baseUrl: "https://papers.example.com", pat: "bf_pat_test", maxPdfMb: 50, lastWorkspaceId: "" },
    tab: { id: 7, url: PAGE_URL, title: "A Test Paper" },
    storageSetFails: false,
    stored: [],
    metas: [
      { name: "citation_title", content: "A Test Paper" },
      { name: "citation_doi", content: "10.1145/3651890" },
    ],
    hostGranted: true, // permissions.contains for the server origin
    permissionChecks: [],
    inPagePdf: null, // what fetchPdfInPage returns in the page
    api: () => ({ status: 201, body: { id: "p1", has_pdf: false, title: "A Test Paper" } }),
    apiCalls: [],
  });
}
reset();

let listener;
globalThis.chrome = {
  runtime: { id: EXT_ID, onMessage: { addListener: (fn) => (listener = fn) } },
  tabs: { query: async () => [state.tab] },
  permissions: {
    contains: async (p) => {
      state.permissionChecks.push(p);
      if (state.hostGranted instanceof Error) throw state.hostGranted;
      return state.hostGranted;
    },
  },
  scripting: {
    executeScript: async ({ func }) => {
      if (func.name === "collectPage") {
        const page = { url: state.tab.url, title: state.tab.title, contentType: "text/html", metas: state.metas, embedded: null };
        return [{ result: page }];
      }
      return [{ result: state.inPagePdf }];
    },
  },
  storage: {
    local: {
      get: async () => ({ ...state.settings }),
      set: async (patch) => {
        if (state.storageSetFails) throw new Error("storage quota exceeded");
        state.stored.push(patch);
      },
    },
  },
};
globalThis.fetch = async (url, init) => {
  state.apiCalls.push({ url, init });
  const r = state.api(url, init, state.apiCalls.length);
  if (r instanceof Error) throw r;
  return {
    status: r.status,
    ok: r.status >= 200 && r.status < 300,
    type: "basic",
    headers: { get: (k) => (k.toLowerCase() === "content-type" ? "application/json" : null) },
    json: async () => r.body,
  };
};

await import("../src/background.js");

function send(msg, senderId = EXT_ID) {
  return new Promise((resolve) => {
    if (!listener(msg, { id: senderId }, resolve)) resolve(undefined);
  });
}

test("save: success is reported with the paper's link and the chosen workspace is remembered", async () => {
  reset();
  const r = await send({ type: "save", workspaceId: "ws-1" });
  assert.deepEqual(r, {
    ok: true,
    kind: "wishlist",
    hasPdf: false,
    pdfReason: "no_pdf",
    title: "A Test Paper",
    url: "https://papers.example.com/papers/p1",
  });
  assert.equal(state.apiCalls.length, 1);
  assert.match(state.apiCalls[0].url, /\/api\/v1\/papers\/metadata-only$/);
  assert.deepEqual(state.stored, [{ lastWorkspaceId: "ws-1" }]);
});

test("save: failing to remember the workspace does not turn a saved paper into an error", async () => {
  reset();
  state.storageSetFails = true;
  const r = await send({ type: "save", workspaceId: "ws-1" });
  assert.equal(r.ok, true);
  assert.equal(r.url, "https://papers.example.com/papers/p1");
  assert.equal(state.apiCalls.length, 1, "the paper is saved exactly once");
});

test("save: API errors come back as ok:false with the code, never as success", async () => {
  const cases = [
    [() => ({ status: 401, body: { detail: "Invalid token" } }), "bad_token", 401],
    [() => ({ status: 401, body: { detail: "Token expired" } }), "token_expired", 401],
    [() => ({ status: 401, body: { detail: "Token revoked" } }), "token_revoked", 401],
    [() => ({ status: 401, body: {} }), "bad_token", 401],
    [() => ({ status: 403, body: { detail: "Missing scope" } }), "forbidden", 403],
    [() => ({ status: 409, body: { detail: "paper_in_trash", paper_id: "p-trash" } }), "conflict", 409],
    [() => ({ status: 413, body: { detail: "too large" } }), "too_large", 413],
    [() => ({ status: 429, body: {} }), "rate_limited", 429],
    [() => new TypeError("Failed to fetch"), "network", 0],
    [() => ({ status: 201, body: {} }), "server", 0],
  ];
  for (const [api, error, status] of cases) {
    reset();
    state.api = api;
    const r = await send({ type: "save", workspaceId: "ws-1" });
    assert.deepEqual(r, { ok: false, error, status }, error);
    assert.equal(state.apiCalls.length, 1, `${error}: no second request`);
    assert.deepEqual(state.stored, [], `${error}: the workspace is remembered only after a save`);
  }
});

test("save: an upload that fails is not followed by a metadata-only save", async () => {
  for (const [api, error] of [
    [() => ({ status: 413, body: { detail: "too large" } }), "too_large"],
    [() => ({ status: 500, body: {} }), "server"],
    [() => new TypeError("Failed to fetch"), "network"],
  ]) {
    reset();
    state.inPagePdf = { ok: true, b64: PDF_B64, size: 13 };
    state.metas = [...state.metas, { name: "citation_pdf_url", content: `${PAGE_URL}.pdf` }];
    state.api = api;
    const r = await send({ type: "save", workspaceId: "ws-1" });
    assert.deepEqual([r.ok, r.error], [false, error]);
    assert.equal(state.apiCalls.length, 1);
    assert.match(state.apiCalls[0].url, /\/api\/v1\/papers\/upload$/);
  }
});

test("save: not configured and nothing found make no API call", async () => {
  reset();
  state.settings = { ...state.settings, pat: "" };
  assert.deepEqual(await send({ type: "save" }), { ok: false, error: "not_configured", status: 0 });

  reset();
  state.metas = [];
  state.tab = { id: 7, url: "https://publisher.example/", title: "" };
  assert.deepEqual(await send({ type: "save" }), { ok: false, error: "nothing_found" });
  assert.equal(state.apiCalls.length, 0);
});

test("a withdrawn host permission is reported as no_permission, not as an unreachable server", async () => {
  reset();
  state.hostGranted = false;
  assert.deepEqual(await send({ type: "save", workspaceId: "ws-1" }), { ok: false, error: "no_permission", status: 0 });
  assert.deepEqual(state.permissionChecks, [{ origins: ["https://papers.example.com/*"] }]);

  reset();
  state.hostGranted = false;
  const r = await send({ type: "inspect" });
  assert.equal(r.ok, true);
  assert.equal(r.configured, true);
  assert.equal(r.workspaceError, "no_permission");
  assert.deepEqual(r.workspaces, []);
  assert.equal(state.apiCalls.length, 0, "no request is sent without the permission");
});

test("inspect: with the permission (or when it cannot be checked) the workspaces are listed", async () => {
  for (const granted of [true, new Error("permissions API unavailable")]) {
    reset();
    state.hostGranted = granted;
    state.settings.lastWorkspaceId = "ws-1";
    state.api = () => ({ status: 200, body: [{ id: "ws-1", name: "Personal", kind: "personal", role: "owner", extra: "x" }] });
    const r = await send({ type: "inspect" });
    assert.equal(r.workspaceError, undefined);
    assert.deepEqual(r.workspaces, [{ id: "ws-1", name: "Personal", kind: "personal", role: "owner" }]);
    assert.equal(r.lastWorkspaceId, "ws-1");
    assert.equal(state.apiCalls.length, 1);
  }
});

test("inspect: unreachable server or wrong URL reports workspaceError without hiding the detected paper", async () => {
  for (const [api, expected] of [
    [() => new TypeError("Failed to fetch"), "network"],
    [() => ({ status: 404, body: {} }), "invalid"],
    [() => ({ status: 502, body: {} }), "server"],
  ]) {
    reset();
    state.api = api;
    const r = await send({ type: "inspect" });
    assert.equal(r.ok, true);
    assert.equal(r.configured, true);
    assert.equal(r.meta.found, true);
    assert.equal(r.workspaceError, expected, expected);
    assert.deepEqual(r.workspaces, []);
  }
});

test("messages from other senders are ignored", async () => {
  reset();
  assert.equal(await send({ type: "save" }, "another-extension"), undefined);
  assert.equal(state.apiCalls.length, 0);
});
