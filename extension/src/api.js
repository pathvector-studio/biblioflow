// Biblitide API client. Talks to one configured origin only. `fetchImpl` is injectable for tests.

export class ApiError extends Error {
  constructor(code, message, { status = 0, paperId = null } = {}) {
    super(message || code);
    this.code = code; // bad_token | token_expired | token_revoked | forbidden | access_login | network | too_large | conflict | rate_limited | server | invalid | bad_url | no_permission
    this.status = status;
    this.paperId = paperId;
  }
}

// Hosts that are usually served over plain http when the user types them without a scheme: localhost, IPv4
// literals (a LAN install) and mDNS names. Everything else gets https.
const PLAIN_HTTP_HOST = /^(?:localhost|\d{1,3}(?:\.\d{1,3}){3}|\[[0-9a-f:.]+\]|[a-z0-9-]+\.local)$/i;

// Accepts a full http(s) URL, or a bare host such as `papers.example.com` or `localhost:3000` (the most common
// first-run input). A bare host must look like one: contain a dot, be localhost / an IP literal, or carry a port.
export function normalizeBaseUrl(raw) {
  const s = String(raw ?? "").trim();
  let u;
  try {
    if (/^[a-z][a-z0-9+.-]*:\/\//i.test(s)) {
      if (/^[a-z][a-z0-9+.-]*:\/\/[/\\]/i.test(s)) throw new Error("empty host");
      u = new URL(s);
    } else {
      if (/^[/\\]/.test(s)) throw new Error("not a host");
      u = new URL(`https://${s}`);
      if (!/[.:[]/.test(u.host) && u.hostname.toLowerCase() !== "localhost") throw new Error("not a host");
      if (PLAIN_HTTP_HOST.test(u.hostname)) u = new URL(`http://${s}`);
    }
  } catch {
    throw new ApiError("bad_url", "invalid URL");
  }
  if (u.protocol !== "https:" && u.protocol !== "http:") throw new ApiError("bad_url", "invalid URL");
  if (u.username || u.password) throw new ApiError("bad_url", "invalid URL");
  if (!u.hostname || u.hostname.startsWith(".") || u.hostname.includes("..")) throw new ApiError("bad_url", "invalid URL");
  return u.origin;
}

export function createClient({ baseUrl, pat, cfClientId, cfClientSecret, fetchImpl = globalThis.fetch }) {
  const origin = normalizeBaseUrl(baseUrl);

  function headers() {
    const h = { Authorization: `Bearer ${pat}`, Accept: "application/json" };
    if (cfClientId && cfClientSecret) {
      h["CF-Access-Client-Id"] = cfClientId;
      h["CF-Access-Client-Secret"] = cfClientSecret;
    }
    return h;
  }

  async function request(path, init = {}) {
    let res;
    try {
      res = await fetchImpl(origin + path, {
        ...init,
        headers: { ...headers(), ...(init.headers || {}) },
        credentials: "include",
        redirect: "manual",
      });
    } catch (e) {
      throw new ApiError("network", e && e.message);
    }
    // Cloudflare Access (and similar) answers an unauthenticated browser with a redirect to a login page.
    if (res.type === "opaqueredirect" || (res.status >= 300 && res.status < 400)) {
      throw new ApiError("access_login", "redirected to a login page", { status: res.status });
    }
    const ctype = (res.headers.get("content-type") || "").toLowerCase();
    let body = null;
    if (ctype.includes("application/json")) {
      try {
        body = await res.json();
      } catch {
        body = null;
      }
    }
    if (res.ok) {
      if (body === null) throw new ApiError("access_login", "not a Biblitide API response", { status: res.status });
      return body;
    }
    const detail = body && typeof body.detail === "string" ? body.detail : "";
    const paperId = body && typeof body.paper_id === "string" ? body.paper_id : null;
    if (res.status === 401) {
      const code = detail === "Token expired" ? "token_expired" : detail === "Token revoked" ? "token_revoked" : "bad_token";
      throw new ApiError(code, detail, { status: 401 });
    }
    if (res.status === 403) {
      throw new ApiError(body === null ? "access_login" : "forbidden", detail, { status: 403 });
    }
    if (res.status === 409) throw new ApiError("conflict", detail, { status: 409, paperId });
    if (res.status === 413) throw new ApiError("too_large", detail, { status: 413 });
    if (res.status === 429) throw new ApiError("rate_limited", detail, { status: 429 });
    if (res.status >= 500) throw new ApiError("server", detail, { status: res.status });
    throw new ApiError("invalid", detail, { status: res.status });
  }

  return {
    origin,
    listWorkspaces: () => request("/api/v1/workspaces"),
    // An authenticated GET: proves the URL, the token and the read:papers scope.
    testConnection: async () => {
      const ws = await request("/api/v1/workspaces");
      return { workspaces: Array.isArray(ws) ? ws.length : 0 };
    },
    uploadPdf({ bytes, workspaceId, identifier, paperId, status, filename = "paper.pdf" }) {
      const form = new FormData();
      form.append("file", new Blob([bytes], { type: "application/pdf" }), filename);
      if (workspaceId) form.append("workspace_id", workspaceId);
      if (identifier) form.append("identifier", identifier);
      if (paperId) form.append("paper_id", paperId);
      if (status) form.append("status", status);
      return request("/api/v1/papers/upload", { method: "POST", body: form });
    },
    metadataOnly(payload) {
      return request("/api/v1/papers/metadata-only", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    },
    paperUrl: (id) => `${origin}/papers/${encodeURIComponent(id)}`,
  };
}
