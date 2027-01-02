import { describe, it, afterEach } from "node:test";
import assert from "node:assert/strict";
import { ApiError, api, describeError, describeUploadError, importBibliography, uploadEpub, uploadPdf } from "@/lib/api";
import { en } from "../lib/i18n/en.ts";
import { ja } from "../lib/i18n/ja.ts";

const origFetch = globalThis.fetch;
const origWindow = globalThis.window;
const origDocument = globalThis.document;
const origCreateObjectURL = URL.createObjectURL;
const origRevokeObjectURL = URL.revokeObjectURL;

function installWindow(pathname = "/library", search = "") {
  const assigned = [];
  globalThis.window = {
    location: {
      origin: "http://127.0.0.1:3000",
      pathname,
      search,
      assign(url) {
        assigned.push(url);
      },
    },
  };
  return assigned;
}

afterEach(() => {
  globalThis.fetch = origFetch;
  if (origWindow === undefined) delete globalThis.window;
  else globalThis.window = origWindow;
  if (origDocument === undefined) delete globalThis.document;
  else globalThis.document = origDocument;
  URL.createObjectURL = origCreateObjectURL;
  URL.revokeObjectURL = origRevokeObjectURL;
});

describe("ApiError and describeError", () => {
  it("constructs ApiError with detail fallback and optional paperId", () => {
    const withDetail = new ApiError(409, "duplicate_paper", "paper-42");
    assert.equal(withDetail.status, 409);
    assert.equal(withDetail.detail, "duplicate_paper");
    assert.equal(withDetail.paperId, "paper-42");
    assert.equal(withDetail.message, "duplicate_paper");

    const withoutDetail = new ApiError(502, null);
    assert.equal(withoutDetail.paperId, null);
    assert.equal(withoutDetail.message, "HTTP 502");
  });

  it("maps every HTTP status and non-ApiError in both en and ja", () => {
    for (const dict of [en, ja]) {
      assert.equal(describeError(dict, new Error("boom")), dict.errors.unknown);
      assert.equal(describeError(dict, null), dict.errors.unknown);
      assert.equal(describeError(dict, "plain string"), dict.errors.unknown);
      assert.equal(describeError(dict, new ApiError(0, null)), dict.errors.network);
      assert.equal(describeError(dict, new ApiError(401, null)), dict.errors.e401);
      assert.equal(describeError(dict, new ApiError(403, null)), dict.errors.e403);
      assert.equal(describeError(dict, new ApiError(404, null)), dict.errors.e404);
      assert.equal(describeError(dict, new ApiError(409, null)), dict.errors.e409);
      assert.equal(describeError(dict, new ApiError(409, "paper_in_trash")), dict.errors.inTrash);
      assert.equal(describeError(dict, new ApiError(413, null)), dict.errors.e413);
      assert.equal(describeError(dict, new ApiError(415, null)), dict.errors.e415);
      assert.equal(describeError(dict, new ApiError(422, null)), dict.errors.e422);
      assert.equal(describeError(dict, new ApiError(422, "")), dict.errors.e422);
      assert.equal(describeError(dict, new ApiError(422, "invalid year <2025>")), `${dict.errors.e422}: invalid year <2025>`);
      assert.equal(describeError(dict, new ApiError(429, null)), dict.errors.e429);
      assert.equal(describeError(dict, new ApiError(500, null)), dict.errors.e5xx);
      assert.equal(describeError(dict, new ApiError(502, "bad gateway")), dict.errors.e5xx);
      assert.equal(describeError(dict, new ApiError(599, null)), dict.errors.e5xx);
      assert.equal(describeError(dict, new ApiError(400, "bad")), dict.errors.unknown);
      assert.equal(describeError(dict, new ApiError(418, "teapot")), dict.errors.unknown);
    }
  });

  it("explains the CSRF origin 403 as a CORS_ALLOWED_ORIGINS setting, not a missing permission", () => {
    installWindow();
    for (const dict of [en, ja]) {
      const msg = describeError(dict, new ApiError(403, "Origin not allowed"));
      assert.notEqual(msg, dict.errors.e403);
      assert.ok(msg.includes("http://127.0.0.1:3000"), msg);
      assert.ok(msg.includes("CORS_ALLOWED_ORIGINS"), msg);
      // A caller's 403 override must not hide the configuration hint.
      assert.equal(describeError(dict, new ApiError(403, "Origin not allowed"), { 403: "custom" }), msg);
      // Other 403s keep the generic permission message.
      assert.equal(describeError(dict, new ApiError(403, "Session authentication required")), dict.errors.e403);
    }
    delete globalThis.window;
    assert.ok(describeError(en, new ApiError(403, "Origin not allowed")).includes("from ?."));
  });

  it("applies status overrides and falls back when override is empty", () => {
    assert.equal(describeError(en, new ApiError(409, "paper_in_trash"), { 409: "Custom conflict" }), "Custom conflict");
    assert.equal(describeError(en, new ApiError(422, "bad field"), { 422: "Invalid login" }), "Invalid login");
    assert.equal(describeError(en, new ApiError(401, null), { 401: "" }), en.errors.e401);
  });
});

describe("api client boundaries", () => {
  it("omits null/undefined/empty query params, preserves 0, and encodes special chars", async () => {
    installWindow();
    let seenUrl = "";
    globalThis.fetch = async (url) => {
      seenUrl = String(url);
      return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { "Content-Type": "application/json" } });
    };

    const res = await api.get("/papers/light", {
      q: "a&b=c#d 日本語",
      offset: 0,
      limit: 50,
      tag: "",
      year: null,
      status: undefined,
    });
    assert.deepEqual(res, { ok: true });
    const parsed = new URL(seenUrl);
    assert.equal(parsed.pathname, "/api/v1/papers/light");
    assert.equal(parsed.searchParams.get("q"), "a&b=c#d 日本語");
    assert.equal(parsed.searchParams.get("offset"), "0");
    assert.equal(parsed.searchParams.get("limit"), "50");
    assert.equal(parsed.searchParams.has("tag"), false);
    assert.equal(parsed.searchParams.has("year"), false);
    assert.equal(parsed.searchParams.has("status"), false);
  });

  it("returns undefined on 204 No Content without parsing JSON", async () => {
    installWindow();
    globalThis.fetch = async () => new Response(null, { status: 204 });
    const res = await api.del("/papers/paper-1");
    assert.equal(res, undefined);
  });

  it("converts network failures to ApiError(0, null)", async () => {
    installWindow();
    globalThis.fetch = async () => {
      throw new TypeError("Failed to fetch");
    };
    await assert.rejects(() => api.get("/papers/light"), (err) => {
      assert.ok(err instanceof ApiError);
      assert.equal(err.status, 0);
      assert.equal(err.detail, null);
      return true;
    });
  });

  it("handles non-JSON error bodies and non-string detail/paper_id safely", async () => {
    installWindow();
    globalThis.fetch = async () => new Response("<html>502 Bad Gateway</html>", { status: 502 });
    await assert.rejects(() => api.get("/papers/light"), (err) => {
      assert.ok(err instanceof ApiError);
      assert.equal(err.status, 502);
      assert.equal(err.detail, null);
      assert.equal(err.paperId, null);
      return true;
    });

    globalThis.fetch = async () =>
      new Response(JSON.stringify({ detail: [{ loc: ["body", "title"], msg: "required" }], paper_id: 12345 }), {
        status: 422,
        headers: { "Content-Type": "application/json" },
      });
    await assert.rejects(() => api.post("/papers/metadata-only", {}), (err) => {
      assert.ok(err instanceof ApiError);
      assert.equal(err.status, 422);
      assert.equal(err.detail, null);
      assert.equal(err.paperId, null);
      return true;
    });
  });

  it("extracts string paper_id on 409 conflicts", async () => {
    installWindow();
    globalThis.fetch = async () =>
      new Response(JSON.stringify({ detail: "paper_in_trash", paper_id: "p-99" }), {
        status: 409,
        headers: { "Content-Type": "application/json" },
      });
    await assert.rejects(() => api.post("/papers/metadata-only", { identifier: "2405.12345" }), (err) => {
      assert.ok(err instanceof ApiError);
      assert.equal(err.status, 409);
      assert.equal(err.detail, "paper_in_trash");
      assert.equal(err.paperId, "p-99");
      return true;
    });
  });

  it("redirects on 401 unless noAuthRedirect is set or already on /login", async () => {
    const assigned = installWindow("/library", "?q=test&page=2");
    globalThis.fetch = async () => new Response(JSON.stringify({ detail: "unauthorized" }), { status: 401 });

    await assert.rejects(() => api.get("/papers/light"), ApiError);
    assert.deepEqual(assigned, ["/login?next=%2Flibrary%3Fq%3Dtest%26page%3D2"]);

    assigned.length = 0;
    await assert.rejects(() => api.post("/auth/login", {}, { noAuthRedirect: true }), ApiError);
    assert.deepEqual(assigned, []);

    const loginAssigned = installWindow("/login", "?next=%2Flibrary");
    await assert.rejects(() => api.get("/auth/me"), ApiError);
    assert.deepEqual(loginAssigned, []);
  });

  it("reads X-Total-Count in getWithTotal and getText with fallbacks", async () => {
    installWindow();
    globalThis.fetch = async () =>
      new Response(JSON.stringify([{ id: "1" }, { id: "2" }]), {
        status: 200,
        headers: { "Content-Type": "application/json", "X-Total-Count": "123" },
      });
    assert.deepEqual(await api.getWithTotal("/papers/light", {}), { items: [{ id: "1" }, { id: "2" }], total: 123 });

    globalThis.fetch = async () =>
      new Response(JSON.stringify([]), {
        status: 200,
        headers: { "Content-Type": "application/json", "X-Total-Count": "0" },
      });
    assert.deepEqual(await api.getWithTotal("/papers/light", {}), { items: [], total: 0 });

    globalThis.fetch = async () =>
      new Response(JSON.stringify([{ id: "1" }]), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    assert.deepEqual(await api.getWithTotal("/papers/light", {}), { items: [{ id: "1" }], total: 1 });

    globalThis.fetch = async () => new Response("<div class='csl-entry'>Ref</div>", { status: 200 });
    assert.deepEqual(await api.getText("/bibliography"), { text: "<div class='csl-entry'>Ref</div>", total: 0 });
  });

  it("downloads using Content-Disposition filename or fallback and revokes blob URL", async () => {
    installWindow();
    const clicks = [];
    const revoked = [];
    const createdAnchor = {
      href: "",
      download: "",
      click() {
        clicks.push({ href: this.href, download: this.download });
      },
      remove() {},
    };
    globalThis.document = {
      createElement: () => createdAnchor,
      body: { appendChild: () => {} },
    };
    URL.createObjectURL = () => "blob:test-url";
    URL.revokeObjectURL = (u) => revoked.push(u);

    globalThis.fetch = async () =>
      new Response("bib content", {
        status: 200,
        headers: { "Content-Disposition": 'attachment; filename="library-2026.bib"' },
      });
    await api.download("/export", { format: "bibtex" }, "fallback.bib");
    assert.deepEqual(clicks, [{ href: "blob:test-url", download: "library-2026.bib" }]);
    assert.deepEqual(revoked, ["blob:test-url"]);

    clicks.length = 0;
    globalThis.fetch = async () => new Response("bib content", { status: 200 });
    await api.download("/export", { format: "bibtex" }, "fallback.bib");
    assert.deepEqual(clicks, [{ href: "blob:test-url", download: "fallback.bib" }]);
  });

  it("handles importBibliography and uploadEpub endpoints, network errors, and 401 redirects", async () => {
    const assigned = installWindow("/add");
    const calls = [];
    globalThis.fetch = async (url, init) => {
      calls.push({ url: String(url), method: init.method });
      return new Response(JSON.stringify({ total: 1, created: 1, skipped: 0, errors: [] }), { status: 200 });
    };
    const file = new File(["@article{a, title={T}}"], "refs.bib", { type: "text/plain" });
    await importBibliography(file, "ws-1", true);
    await importBibliography(file, "ws-1", false);
    assert.deepEqual(
      calls.map((c) => c.url),
      ["/api/v1/imports/preview", "/api/v1/imports"],
    );

    globalThis.fetch = async () => {
      throw new TypeError("offline");
    };
    await assert.rejects(() => uploadEpub("paper-1", file), (err) => err instanceof ApiError && err.status === 0);

    globalThis.fetch = async () => new Response(JSON.stringify({ detail: "auth" }), { status: 401 });
    await assert.rejects(() => uploadEpub("paper-1", file), (err) => err instanceof ApiError && err.status === 401);
    assert.equal(assigned.length, 1);
  });
});

describe("PDF upload errors for first-time users", () => {
  const origXhr = globalThis.XMLHttpRequest;
  afterEach(() => {
    if (origXhr === undefined) delete globalThis.XMLHttpRequest;
    else globalThis.XMLHttpRequest = origXhr;
  });

  function fakeXhr(status, response) {
    globalThis.XMLHttpRequest = class {
      upload = {};
      open() {}
      send() {
        this.status = status;
        this.response = response;
        queueMicrotask(() => this.onload());
      }
    };
  }

  it("keeps the existing paper's id from a 409 upload response", async () => {
    installWindow("/add");
    fakeXhr(409, { detail: "Paper already has a PDF", paper_id: "paper-7" });
    const file = new File(["%PDF-1.7"], "a.pdf", { type: "application/pdf" });
    await assert.rejects(
      () => uploadPdf(file, { workspaceId: "ws-1" }, () => {}),
      (err) => err instanceof ApiError && err.status === 409 && err.paperId === "paper-7",
    );
  });

  it("links a duplicate to the existing paper, a trashed one to the trash, and names the size setting", () => {
    for (const dict of [en, ja]) {
      assert.deepEqual(describeUploadError(dict, new ApiError(409, "Paper already exists", "p-1")), {
        message: dict.add.duplicateExisting,
        href: "/papers/p-1",
      });
      assert.deepEqual(describeUploadError(dict, new ApiError(409, "paper_in_trash", "p-1")), {
        message: dict.errors.inTrash,
        href: "/library?tab=trash",
      });
      // No id (a citekey race), or the id is the paper being attached to: no link, plain duplicate text
      assert.deepEqual(describeUploadError(dict, new ApiError(409, "Conflict")), {
        message: dict.add.duplicate,
        href: null,
      });
      assert.deepEqual(describeUploadError(dict, new ApiError(409, "Paper already has a PDF", "self"), "self"), {
        message: dict.add.duplicate,
        href: null,
      });
      const tooLarge = describeUploadError(dict, new ApiError(413, null));
      assert.equal(tooLarge.href, null);
      assert.match(tooLarge.message, /MAX_UPLOAD_MB/);
      assert.deepEqual(describeUploadError(dict, new ApiError(415, "File is not a PDF")), {
        message: dict.errors.e415,
        href: null,
      });
      // Out of disk space: a message the user can act on, not the generic server error.
      const diskFull = describeUploadError(dict, new ApiError(507, "Insufficient storage"));
      assert.deepEqual(diskFull, { message: dict.errors.e507, href: null });
      assert.notEqual(diskFull.message, dict.errors.e5xx);
      // Broken / password-protected PDFs: a localised reason and what to do, not the raw English detail
      for (const detail of ["Invalid PDF: password-protected PDF", "Invalid PDF: encrypted PDF"]) {
        assert.deepEqual(describeUploadError(dict, new ApiError(422, detail)), { message: dict.add.encryptedPdf, href: null });
      }
      for (const detail of ["Invalid PDF: unreadable PDF", "Invalid PDF: PDF has no pages", "Invalid PDF: PDF took too long to parse"]) {
        assert.deepEqual(describeUploadError(dict, new ApiError(422, detail)), { message: dict.add.invalidPdf, href: null });
      }
      // Other 422s (a bad identifier hint, form fields) keep the generic text with the server's detail
      assert.match(describeUploadError(dict, new ApiError(422, "Unrecognised identifier")).message, /Unrecognised identifier/);
    }
  });
});
