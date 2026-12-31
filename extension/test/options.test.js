// Options page: a successful "Test connection" also saves the settings (first users test, see "Connected" and close
// the page; before, the popup then said "not configured"). A failed test saves nothing.
import assert from "node:assert/strict";
import test from "node:test";

// One stubbed browser for the whole file: src/settings.js and src/ui.js capture it when first imported.
const state = { store: {}, sent: [], reply: null, els: {} };
const el = (id) =>
  (state.els[id] ??= {
    id,
    value: "",
    placeholder: "",
    textContent: "",
    className: "",
    listeners: {},
    addEventListener(type, fn) {
      this.listeners[type] = fn;
    },
  });
globalThis.document = { getElementById: el, querySelectorAll: () => [], documentElement: {} };
globalThis.chrome = {
  i18n: { getMessage: (k) => k, getUILanguage: () => "en" },
  storage: {
    local: {
      get: async (keys) => Object.fromEntries(keys.filter((k) => k in state.store).map((k) => [k, state.store[k]])),
      set: async (patch) => Object.assign(state.store, patch),
    },
  },
  permissions: { request: async () => true },
  runtime: {
    sendMessage: async (m) => {
      state.sent.push(m);
      return state.reply;
    },
  },
};

await import("../options.js");
await new Promise((r) => setTimeout(r, 0)); // let init() finish

function reset(reply) {
  state.store = {};
  state.sent = [];
  state.reply = reply;
  for (const e of Object.values(state.els)) {
    e.value = "";
    e.className = "";
  }
}

test("a successful connection test saves the URL and token", async () => {
  reset({ ok: true, workspaces: 2 });
  el("baseUrl").value = "http://localhost:3000/";
  el("pat").value = "bf_pat_example";
  await el("test").listeners.click();
  assert.equal(state.sent.length, 1);
  assert.equal(state.sent[0].type, "testConnection");
  assert.equal(state.store.baseUrl, "http://localhost:3000");
  assert.equal(state.store.pat, "bf_pat_example");
  assert.equal(el("pat").value, "", "the token is not left in the form");
  assert.equal(el("msg").className, "ok");
});

test("a failed connection test saves nothing", async () => {
  reset({ ok: false, error: "unauthorized" });
  el("baseUrl").value = "http://localhost:3000";
  el("pat").value = "bf_pat_wrong";
  await el("test").listeners.click();
  assert.equal(state.sent.length, 1);
  assert.equal(state.store.baseUrl, undefined);
  assert.equal(state.store.pat, undefined);
  assert.equal(el("msg").className, "error");
});
