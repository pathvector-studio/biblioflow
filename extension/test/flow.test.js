import assert from "node:assert/strict";
import test from "node:test";
import { ApiError, createClient, normalizeBaseUrl } from "../src/api.js";
import { b64ToBytes, hasPdfMagic, looksLikePdfUrl } from "../src/bytes.js";
import { save, splitAuthor, titlePayload } from "../src/save.js";

function resp(status, body, { type = "basic", json = true } = {}) {
  return {
    status,
    ok: status >= 200 && status < 300,
    type,
    headers: { get: (k) => (k.toLowerCase() === "content-type" ? (json ? "application/json" : "text/html") : null) },
    json: async () => body,
  };
}

function client(handler) {
  const calls = [];
  const fetchImpl = async (url, init) => {
    calls.push({ url, init });
    return handler(url, init, calls.length);
  };
  return { calls, c: createClient({ baseUrl: "https://papers.example.com/", pat: "bf_pat_x", fetchImpl }) };
}

test("client sends bearer token, credentials and optional Access headers to the configured origin only", async () => {
  const calls = [];
  const c = createClient({
    baseUrl: "https://papers.example.com/some/path",
    pat: "bf_pat_x",
    cfClientId: "id",
    cfClientSecret: "secret",
    fetchImpl: async (url, init) => (calls.push({ url, init }), resp(200, [{ id: "w" }])),
  });
  assert.deepEqual(await c.testConnection(), { workspaces: 1 });
  assert.equal(calls[0].url, "https://papers.example.com/api/v1/workspaces");
  assert.equal(calls[0].init.credentials, "include");
  assert.equal(calls[0].init.headers.Authorization, "Bearer bf_pat_x");
  assert.equal(calls[0].init.headers["CF-Access-Client-Id"], "id");
  assert.equal(c.paperUrl("abc"), "https://papers.example.com/papers/abc");
});

test("client error classification", async () => {
  const code = async (handler) => {
    const { c } = client(handler);
    try {
      await c.listWorkspaces();
    } catch (e) {
      assert.ok(e instanceof ApiError);
      return e.code;
    }
    return "ok";
  };
  assert.equal(await code(() => resp(401, { detail: "x" })), "bad_token");
  assert.equal(await code(() => resp(403, { detail: "scope" })), "forbidden");
  assert.equal(await code(() => resp(403, null, { json: false })), "access_login");
  assert.equal(await code(() => resp(0, null, { type: "opaqueredirect" })), "access_login");
  assert.equal(await code(() => resp(200, null, { json: false })), "access_login");
  assert.equal(await code(() => { throw new TypeError("fail"); }), "network");
  assert.equal(await code(() => resp(429, {})), "rate_limited");
  assert.equal(await code(() => resp(502, {})), "server");
});

test("normalizeBaseUrl keeps the origin and rejects other schemes", () => {
  assert.equal(normalizeBaseUrl("https://papers.example.com/x?y"), "https://papers.example.com");
  assert.throws(() => normalizeBaseUrl("file:///etc/passwd"));
  assert.throws(() => normalizeBaseUrl("javascript:alert(1)"));
});

test("upload sends multipart with file, identifier, workspace", async () => {
  const { c, calls } = client(() => resp(201, { id: "p1", has_pdf: true, created_at: new Date().toISOString(), title: "T" }));
  const r = await save({
    meta: { identifier: "2405.12345", title: "T", authors: [] },
    pdf: { bytes: new TextEncoder().encode("%PDF-1.7 x") },
    client: c,
    workspaceId: "11111111-1111-1111-1111-111111111111",
  });
  assert.equal(r.kind, "new");
  assert.equal(r.hasPdf, true);
  const form = calls[0].init.body;
  assert.ok(form instanceof FormData);
  assert.equal(form.get("identifier"), "2405.12345");
  assert.equal(form.get("workspace_id"), "11111111-1111-1111-1111-111111111111");
  assert.equal(form.get("file").name, "paper.pdf");
  assert.equal(calls[0].init.headers["Content-Type"], undefined, "browser sets the multipart boundary");
});

test("upload onto an older paper is reported as matched; 409 as exists", async () => {
  const old = new Date(Date.now() - 3600_000).toISOString();
  const a = client(() => resp(201, { id: "p1", has_pdf: true, created_at: old }));
  const r = await save({ meta: { identifier: "x" }, pdf: { bytes: new Uint8Array([1]) }, client: a.c });
  assert.equal(r.kind, "matched");
  const b = client(() => resp(409, { detail: "Paper already has a PDF", paper_id: "p9" }));
  const r2 = await save({ meta: { identifier: "x" }, pdf: { bytes: new Uint8Array([1]) }, client: b.c });
  assert.deepEqual([r2.kind, r2.paperId], ["exists", "p9"]);
});

test("no PDF goes to metadata-only with the reason; unresolvable identifier falls back to the title", async () => {
  const { c, calls } = client((url, init, n) =>
    n === 1 ? resp(404, { detail: "No metadata found" }) : resp(201, { id: "w1", has_pdf: false, title: "T" }),
  );
  const r = await save({
    meta: { identifier: "S0140673620301835", title: "T", authors: ["Doe, Jane", "Richard Roe"], year: 2020 },
    pdf: { reason: "forbidden" },
    client: c,
  });
  assert.deepEqual([r.kind, r.hasPdf, r.pdfReason], ["wishlist", false, "forbidden"]);
  assert.equal(calls.length, 2);
  assert.equal(JSON.parse(calls[0].init.body).identifier, "S0140673620301835");
  const second = JSON.parse(calls[1].init.body);
  assert.equal(second.identifier, undefined);
  assert.deepEqual(second.authors, [{ family: "Doe", given: "Jane" }, { family: "Roe", given: "Richard" }]);
});

test("a bad token is not retried", async () => {
  const { c, calls } = client(() => resp(401, {}));
  await assert.rejects(save({ meta: { identifier: "x", title: "T", authors: [] }, pdf: { reason: "no_pdf" }, client: c }), { code: "bad_token" });
  assert.equal(calls.length, 1);
});

test("helpers", () => {
  assert.deepEqual(splitAuthor("Doe, Jane Q."), { family: "Doe", given: "Jane Q." });
  assert.deepEqual(splitAuthor("Madonna"), { family: "Madonna", given: null });
  assert.equal(hasPdfMagic(new TextEncoder().encode("%PDF-1.4")), true);
  assert.equal(hasPdfMagic(new TextEncoder().encode("<html>")), false);
  assert.equal(looksLikePdfUrl("https://x.example/a/b.pdf?x=1"), true);
  assert.equal(looksLikePdfUrl("https://x.example/article"), false);
});

// ---- boundary tests: URL normalization, API errors, save fallbacks, payload/byte caps

test("normalizeBaseUrl: http/ports/whitespace and invalid inputs", () => {
  assert.equal(normalizeBaseUrl("  http://localhost:8080/api/v1?x=1#h  "), "http://localhost:8080");
  assert.equal(normalizeBaseUrl("https://papers.example.com:8443/path"), "https://papers.example.com:8443");
  for (const bad of [
    "",
    "   ",
    "not-a-url",
    null,
    undefined,
    "http://",
    "https://",
    "http://:3000",
    ":3000",
    "://papers.example.com",
    "ftp://papers.example.com",
    "ws://papers.example.com",
    "data:text/html,hi",
    "javascript:alert(1)",
    "file:///etc/passwd",
    "mailto:user@example.com",
    "http://user:pass@papers.example.com",
    "user@papers.example.com",
    "/papers.example.com",
    "//papers.example.com",
    "https:///papers.example.com",
    ".",
    "..",
    "https://.",
    "https://..",
    ".example.com",
    "https://example..com",
    "papers example.com",
  ]) {
    assert.throws(() => normalizeBaseUrl(bad), (e) => e instanceof ApiError && e.code === "bad_url", String(bad));
  }
});

test("normalizeBaseUrl: a bare host gets https, or http for localhost and IP literals", () => {
  const cases = [
    ["papers.example.com", "https://papers.example.com"],
    [" papers.example.com/library ", "https://papers.example.com"],
    ["papers.example.com:8443", "https://papers.example.com:8443"],
    ["localhost:3000", "http://localhost:3000"],
    ["localhost", "http://localhost"],
    ["192.168.1.10:3000", "http://192.168.1.10:3000"],
    ["[::1]:3000", "http://[::1]:3000"],
    ["nas:3000", "https://nas:3000"],
    ["HTTP://Papers.Example.com", "http://papers.example.com"],
  ];
  for (const [input, want] of cases) assert.equal(normalizeBaseUrl(input), want, input);
});

test("client: partial CF Access credentials, redirects, broken JSON, error statuses, and helpers", async () => {
  // Partial Cloudflare Access credentials must not send half-configured headers.
  for (const partial of [{ cfClientId: "only-id" }, { cfClientSecret: "only-secret" }]) {
    const calls = [];
    const c = createClient({
      baseUrl: "https://papers.example.com",
      pat: "bf_pat_x",
      ...partial,
      fetchImpl: async (url, init) => (calls.push({ url, init }), resp(200, [])),
    });
    await c.listWorkspaces();
    assert.equal(calls[0].init.redirect, "manual");
    assert.equal(calls[0].init.headers["CF-Access-Client-Id"], undefined);
    assert.equal(calls[0].init.headers["CF-Access-Client-Secret"], undefined);
  }

  const brokenJsonResp = (status) => ({
    status,
    ok: status >= 200 && status < 300,
    type: "basic",
    headers: { get: (k) => (k.toLowerCase() === "content-type" ? "application/json" : null) },
    json: async () => {
      throw new SyntaxError("bad json");
    },
  });

  const catchErr = async (handler) => {
    const { c } = client(handler);
    try {
      await c.listWorkspaces();
      assert.fail("expected ApiError");
    } catch (e) {
      assert.ok(e instanceof ApiError);
      return e;
    }
  };

  const e302 = await catchErr(() => resp(302, null, { json: false }));
  assert.deepEqual([e302.code, e302.status], ["access_login", 302]);

  const e200BadJson = await catchErr(() => brokenJsonResp(200));
  assert.deepEqual([e200BadJson.code, e200BadJson.status], ["access_login", 200]);

  const e403BadJson = await catchErr(() => brokenJsonResp(403));
  assert.deepEqual([e403BadJson.code, e403BadJson.status], ["access_login", 403]);

  const e409NoId = await catchErr(() => resp(409, { detail: "paper_in_trash" }));
  assert.deepEqual([e409NoId.code, e409NoId.status, e409NoId.paperId, e409NoId.message], ["conflict", 409, null, "paper_in_trash"]);

  const e409BadId = await catchErr(() => resp(409, { detail: "dup", paper_id: 123 }));
  assert.equal(e409BadId.paperId, null);

  const e413 = await catchErr(() => resp(413, { detail: "too big" }));
  assert.deepEqual([e413.code, e413.status], ["too_large", 413]);

  for (const status of [400, 404, 422]) {
    const e = await catchErr(() => resp(status, { detail: `err-${status}` }));
    assert.deepEqual([e.code, e.status, e.message], ["invalid", status, `err-${status}`]);
  }

  for (const status of [500, 503]) {
    const e = await catchErr(() => resp(status, { detail: "down" }));
    assert.deepEqual([e.code, e.status], ["server", status]);
  }

  // testConnection handles non-array JSON safely; paperUrl URL-encodes ids; uploadPdf optional fields.
  const nonArr = client(() => resp(200, { unexpected: true }));
  assert.deepEqual(await nonArr.c.testConnection(), { workspaces: 0 });
  assert.equal(nonArr.c.paperUrl("a/b?c=1"), "https://papers.example.com/papers/a%2Fb%3Fc%3D1");

  const up = client(() => resp(201, { id: "p1", has_pdf: true }));
  await up.c.uploadPdf({ bytes: new Uint8Array([1, 2]), paperId: "p0", status: "reading", filename: "custom.pdf" });
  const form = up.calls[0].init.body;
  assert.equal(form.get("workspace_id"), null);
  assert.equal(form.get("identifier"), null);
  assert.equal(form.get("paper_id"), "p0");
  assert.equal(form.get("status"), "reading");
  assert.equal(form.get("file").name, "custom.pdf");
});

test("save: upload matched threshold, missing created_at, 409 without paper_id, and error propagation", async () => {
  const now = Date.parse("2026-12-16T00:00:10.000Z");

  // Exact 10_000 ms boundary: strictly `< now - 10_000` is matched; equal is new.
  const atBoundary = client(() => resp(201, { id: "p1", has_pdf: true, created_at: "2026-12-16T00:00:00.000Z" }));
  assert.equal((await save({ meta: { identifier: "x" }, pdf: { bytes: new Uint8Array([1]) }, client: atBoundary.c, now })).kind, "new");

  const pastBoundary = client(() => resp(201, { id: "p1", has_pdf: true, created_at: "2026-12-15T23:59:59.999Z" }));
  assert.equal((await save({ meta: { identifier: "x" }, pdf: { bytes: new Uint8Array([1]) }, client: pastBoundary.c, now })).kind, "matched");

  // Missing or unparseable created_at defaults to "new".
  const badDate = client(() => resp(201, { id: "p1", has_pdf: true, created_at: "not-a-date" }));
  assert.equal((await save({ meta: { identifier: "x" }, pdf: { bytes: new Uint8Array([1]) }, client: badDate.c, now })).kind, "new");

  // Upload 409 without paper_id (e.g. paper_in_trash) rethrows ApiError.
  const trashConflict = client(() => resp(409, { detail: "paper_in_trash" }));
  await assert.rejects(
    save({ meta: { identifier: "x", title: "T", authors: [] }, pdf: { bytes: new Uint8Array([1]) }, client: trashConflict.c }),
    (e) => e instanceof ApiError && e.code === "conflict" && e.paperId === null,
  );
  assert.equal(trashConflict.calls.length, 1);

  // Upload errors (413, 403, 429, 500, network) propagate directly without falling back to metadata-only.
  for (const [handler, expectedCode] of [
    [() => resp(413, { detail: "too large" }), "too_large"],
    [() => resp(403, { detail: "forbidden" }), "forbidden"],
    [() => resp(429, {}), "rate_limited"],
    [() => resp(500, {}), "server"],
    [() => { throw new TypeError("offline"); }, "network"],
  ]) {
    const { c, calls } = client(handler);
    await assert.rejects(
      save({ meta: { identifier: "x", title: "T", authors: [] }, pdf: { bytes: new Uint8Array([1]) }, client: c }),
      { code: expectedCode },
    );
    assert.equal(calls.length, 1);
  }
});

test("save: metadata-only conflict, fallback matrix, empty meta, and default pdfReason", async () => {
  // 409 with paper_id returns exists with hasPdf=false and preserves pdfReason.
  const dup = client(() => resp(409, { detail: "exists", paper_id: "p7" }));
  const rDup = await save({ meta: { identifier: "10.1145/1", title: "T", authors: [] }, pdf: { reason: "not_pdf" }, client: dup.c });
  assert.deepEqual(rDup, { kind: "exists", paper: null, paperId: "p7", hasPdf: false, pdfReason: "not_pdf" });
  assert.equal(dup.calls.length, 1);

  // 409 without paper_id rethrows and does NOT fall back to title.
  const noId409 = client(() => resp(409, { detail: "paper_in_trash" }));
  await assert.rejects(
    save({ meta: { identifier: "10.1145/1", title: "T", authors: [] }, pdf: { reason: "no_pdf" }, client: noId409.c }),
    { code: "conflict" },
  );
  assert.equal(noId409.calls.length, 1);

  // 422, 502, 500 fall back from identifier to title.
  for (const status of [422, 502, 500]) {
    const { c, calls } = client((_url, _init, n) => (n === 1 ? resp(status, {}) : resp(201, { id: "w1", has_pdf: false })));
    const r = await save({ meta: { identifier: "10.1145/1", title: "T", authors: [] }, pdf: null, client: c });
    assert.deepEqual([r.kind, r.pdfReason, calls.length], ["wishlist", "no_pdf", 2]);
  }

  // 403, 429, network, access_login do NOT fall back to title.
  for (const [handler, code] of [
    [() => resp(403, { detail: "scope" }), "forbidden"],
    [() => resp(429, {}), "rate_limited"],
    [() => resp(0, null, { type: "opaqueredirect" }), "access_login"],
    [() => { throw new TypeError("offline"); }, "network"],
  ]) {
    const { c, calls } = client(handler);
    await assert.rejects(
      save({ meta: { identifier: "10.1145/1", title: "T", authors: [] }, pdf: { reason: "no_pdf" }, client: c }),
      { code },
    );
    assert.equal(calls.length, 1);
  }

  // Identifier fails with 404 and no title -> throws after 1 call.
  const noTitle = client(() => resp(404, { detail: "not found" }));
  await assert.rejects(
    save({ meta: { identifier: "10.1145/1", title: null, authors: [] }, pdf: { reason: "no_pdf" }, client: noTitle.c }),
    (e) => e instanceof ApiError && e.status === 404,
  );
  assert.equal(noTitle.calls.length, 1);

  // Both identifier and title fail -> throws the last error after 2 calls.
  const bothFail = client((_url, _init, n) => (n === 1 ? resp(404, {}) : resp(503, { detail: "still down" })));
  await assert.rejects(
    save({ meta: { identifier: "10.1145/1", title: "T", authors: [] }, pdf: { reason: "no_pdf" }, client: bothFail.c }),
    (e) => e instanceof ApiError && e.code === "server" && e.status === 503,
  );
  assert.equal(bothFail.calls.length, 2);

  // Title-only (no identifier) sends 1 call directly.
  const titleOnly = client(() => resp(201, { id: "w2", has_pdf: false, title: "Only Title" }));
  const rTitle = await save({ meta: { identifier: null, title: "Only Title", authors: [] }, pdf: {}, client: titleOnly.c });
  assert.deepEqual([rTitle.kind, rTitle.paperId, rTitle.pdfReason, titleOnly.calls.length], ["wishlist", "w2", "no_pdf", 1]);

  // Neither identifier nor title -> throws invalid with 0 API calls.
  const nothing = client(() => resp(201, {}));
  await assert.rejects(
    save({ meta: { identifier: null, title: null, authors: [] }, pdf: { reason: "no_pdf" }, client: nothing.c }),
    { code: "invalid" },
  );
  assert.equal(nothing.calls.length, 0);
});

test("splitAuthor, titlePayload, and bytes helpers: boundary cases", () => {
  assert.deepEqual(splitAuthor("Doe, Jane, Jr."), { family: "Doe", given: "Jane, Jr." });
  assert.deepEqual(splitAuthor("Doe,   "), { family: "Doe", given: null });
  assert.deepEqual(splitAuthor("  Jane   Q.   Doe  "), { family: "Doe", given: "Jane Q." });
  const longName = "A".repeat(250);
  assert.equal(splitAuthor(`${longName}, ${longName}`).family.length, 200);
  assert.equal(splitAuthor(`${longName}, ${longName}`).given.length, 200);

  const payload = titlePayload(
    {
      title: "T".repeat(1200),
      authors: ["", null, ", Jane", ...Array.from({ length: 505 }, (_, i) => `Author ${i}`)],
      year: 0,
      venue: "V".repeat(600),
      abstract: "A".repeat(50_005),
    },
    "",
  );
  assert.equal(payload.title.length, 1000);
  assert.equal(payload.venue.length, 500);
  assert.equal(payload.abstract.length, 50_000);
  assert.equal(payload.year, undefined);
  assert.equal(payload.workspace_id, undefined);
  // 500 sliced before filter -> 3 invalid entries dropped -> 497 valid authors.
  assert.equal(payload.authors.length, 497);
  assert.deepEqual(payload.authors[0], { family: "0", given: "Author" });

  for (const emptyAbstract of [undefined, null, "", "   \t\n"]) {
    const p = titlePayload({ title: "T", authors: [], abstract: emptyAbstract });
    assert.equal(p.abstract, undefined);
    assert.equal("abstract" in JSON.parse(JSON.stringify(p)), false);
  }

  assert.equal(b64ToBytes("").length, 0);
  assert.equal(new TextDecoder().decode(b64ToBytes("JVBERi0xLjQ=")), "%PDF-1.4");

  assert.equal(hasPdfMagic(new Uint8Array(0)), false);
  assert.equal(hasPdfMagic(new TextEncoder().encode("%PDF-")), false, "requires > 5 bytes");
  assert.equal(hasPdfMagic(new TextEncoder().encode("%PDF-1")), true);
  assert.equal(hasPdfMagic(new TextEncoder().encode("%PDF-1.7").buffer), true, "accepts ArrayBuffer");
  assert.equal(hasPdfMagic(new TextEncoder().encode(" %PDF-1.4")), false, "must start at offset 0");

  for (const u of [
    "https://arxiv.org/pdf/2405.12345",
    "https://dl.acm.org/doi/pdf/10.1145/3651890",
    "https://onlinelibrary.wiley.com/doi/epdf/10.1002/abc.12345",
    "https://link.springer.com/content/pdf/10.1007/s00000-020-0001-2",
    "https://x.example/FILE.PDF",
  ]) {
    assert.equal(looksLikePdfUrl(u), true, u);
  }
  assert.equal(looksLikePdfUrl("not a url"), false);
  assert.equal(looksLikePdfUrl(""), false);
});

test("save: sends abstract on metadata-only when present and omits it when absent", async () => {
  // Identifier fails -> falls back to title; both requests include abstract when present.
  const withAbs = client((_url, _init, n) =>
    n === 1 ? resp(404, { detail: "No metadata found" }) : resp(201, { id: "w1", has_pdf: false, title: "T" }),
  );
  await save({
    meta: { identifier: "10.1145/1", title: "T", authors: [], abstract: "Extracted summary." },
    pdf: { reason: "no_pdf" },
    client: withAbs.c,
  });
  assert.equal(withAbs.calls.length, 2);
  assert.equal(JSON.parse(withAbs.calls[0].init.body).abstract, "Extracted summary.");
  assert.equal(JSON.parse(withAbs.calls[1].init.body).abstract, "Extracted summary.");

  // Over-50,000-char abstract is truncated on the identifier path as well.
  const longAbs = client(() => resp(201, { id: "w2", has_pdf: false, title: "T" }));
  await save({
    meta: { identifier: "2405.12345", title: "T", authors: [], abstract: "B".repeat(50_010) },
    pdf: { reason: "no_pdf" },
    client: longAbs.c,
  });
  assert.equal(JSON.parse(longAbs.calls[0].init.body).abstract.length, 50_000);

  // Absent / null / empty / whitespace-only abstract is omitted from both identifier and title requests.
  for (const empty of [undefined, null, "", "   "]) {
    const noAbs = client((_url, _init, n) =>
      n === 1 ? resp(404, { detail: "No metadata found" }) : resp(201, { id: "w3", has_pdf: false, title: "T" }),
    );
    await save({
      meta: { identifier: "10.1145/2", title: "T", authors: [], abstract: empty },
      pdf: { reason: "no_pdf" },
      client: noAbs.c,
    });
    assert.equal(noAbs.calls.length, 2);
    assert.equal("abstract" in JSON.parse(noAbs.calls[0].init.body), false);
    assert.equal("abstract" in JSON.parse(noAbs.calls[1].init.body), false);
  }
});

// ---- save-flow error audit: trashed conflicts, malformed success bodies (no false "saved", no second paper)

test("save: a 409 paper_in_trash with the trashed paper's id is an error on both paths, not 'exists'", async () => {
  // The server's ingest service sends paper_id with paper_in_trash; that paper opens as 404, so it is not "in your library".
  const trashedUpload = client(() => resp(409, { detail: "paper_in_trash", paper_id: "p-trash" }));
  await assert.rejects(
    save({ meta: { identifier: "x", title: "T", authors: [] }, pdf: { bytes: new Uint8Array([1]) }, client: trashedUpload.c }),
    (e) => e instanceof ApiError && e.code === "conflict" && e.message === "paper_in_trash",
  );
  assert.equal(trashedUpload.calls.length, 1);

  // Metadata-only: the identifier is in the trash; never fall back to the title (it would add a second paper).
  const trashedWishlist = client(() => resp(409, { detail: "paper_in_trash", paper_id: "p-trash" }));
  await assert.rejects(
    save({ meta: { identifier: "10.1145/1", title: "T", authors: [] }, pdf: { reason: "no_pdf" }, client: trashedWishlist.c }),
    (e) => e instanceof ApiError && e.code === "conflict" && e.paperId === "p-trash",
  );
  assert.equal(trashedWishlist.calls.length, 1);

  // The other 409s with an id are still "exists" (upload: "Paper already has a PDF"; metadata-only: "Paper already exists").
  const hasPdf = client(() => resp(409, { detail: "Paper already has a PDF", paper_id: "p1" }));
  assert.equal((await save({ meta: { identifier: "x" }, pdf: { bytes: new Uint8Array([1]) }, client: hasPdf.c })).kind, "exists");
  const already = client(() => resp(409, { detail: "Paper already exists", paper_id: "p2" }));
  assert.equal((await save({ meta: { identifier: "x", title: "T", authors: [] }, pdf: null, client: already.c })).kind, "exists");
});

test("save: a 2xx JSON body without a paper id is not reported as saved", async () => {
  for (const body of [{}, [], { id: 123 }, { id: "" }, { detail: "ok" }]) {
    const up = client(() => resp(201, body));
    await assert.rejects(
      save({ meta: { identifier: "x", title: "T", authors: [] }, pdf: { bytes: new Uint8Array([1]) }, client: up.c }),
      (e) => e instanceof ApiError && e.code === "server",
      JSON.stringify(body),
    );
    assert.equal(up.calls.length, 1, "no metadata-only fallback after an upload answered 2xx");

    // A 2xx to the identifier request may have created the paper: no second request by title.
    const wl = client(() => resp(201, body));
    await assert.rejects(
      save({ meta: { identifier: "10.1145/1", title: "T", authors: [] }, pdf: { reason: "no_pdf" }, client: wl.c }),
      (e) => e instanceof ApiError && e.code === "server",
      JSON.stringify(body),
    );
    assert.equal(wl.calls.length, 1, JSON.stringify(body));
  }
});

test("save: a network error on the identifier request is not retried by title (could double-save)", async () => {
  const { c, calls } = client(() => {
    throw new TypeError("The network connection was lost.");
  });
  await assert.rejects(
    save({ meta: { identifier: "10.1145/1", title: "T", authors: [] }, pdf: { reason: "no_pdf" }, client: c }),
    { code: "network" },
  );
  assert.equal(calls.length, 1);
});
