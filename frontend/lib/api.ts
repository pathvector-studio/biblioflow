import type { Dict } from "@/lib/i18n/ja";
import type { EpubAttachment, ImportSummary, PaperDetail } from "@/lib/types";

const BASE = "/api/v1";

export class ApiError extends Error {
  constructor(
    public status: number,
    public detail: string | null,
    /** 409 のとき、すでにある論文の id */
    public paperId: string | null = null,
  ) {
    super(detail ?? `HTTP ${status}`);
  }
}

function redirectToLogin() {
  if (typeof window === "undefined" || window.location.pathname.startsWith("/login")) return;
  const next = window.location.pathname + window.location.search;
  window.location.assign(`/login?next=${encodeURIComponent(next)}`);
}

function detailOf(body: unknown): string | null {
  if (body && typeof body === "object" && "detail" in body) {
    const d = (body as { detail: unknown }).detail;
    return typeof d === "string" ? d : null;
  }
  return null;
}

function paperIdOf(body: unknown): string | null {
  if (body && typeof body === "object" && "paper_id" in body) {
    const id = (body as { paper_id: unknown }).paper_id;
    return typeof id === "string" ? id : null;
  }
  return null;
}

interface RequestOptions {
  method?: string;
  query?: Record<string, string | number | undefined | null>;
  body?: unknown;
  /** ログイン失敗の 401 をログイン画面への遷移にしない */
  noAuthRedirect?: boolean;
}

async function send(path: string, opts: RequestOptions = {}): Promise<Response> {
  const url = new URL(BASE + path, window.location.origin);
  for (const [k, v] of Object.entries(opts.query ?? {})) {
    if (v !== undefined && v !== null && v !== "") url.searchParams.set(k, String(v));
  }
  let res: Response;
  try {
    res = await fetch(url, {
      method: opts.method ?? "GET",
      credentials: "same-origin",
      headers: opts.body !== undefined ? { "Content-Type": "application/json" } : undefined,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    });
  } catch {
    throw new ApiError(0, null);
  }
  if (!res.ok) {
    if (res.status === 401 && !opts.noAuthRedirect) redirectToLogin();
    const body: unknown = await res.json().catch(() => null);
    throw new ApiError(res.status, detailOf(body), paperIdOf(body));
  }
  return res;
}

async function json<T>(path: string, opts?: RequestOptions): Promise<T> {
  const res = await send(path, opts);
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T);
}

export const api = {
  get: <T>(path: string, query?: RequestOptions["query"]) => json<T>(path, { query }),
  post: <T>(path: string, body?: unknown, opts?: Pick<RequestOptions, "noAuthRedirect">) =>
    json<T>(path, { method: "POST", body: body ?? {}, ...opts }),
  patch: <T>(path: string, body: unknown) => json<T>(path, { method: "PATCH", body }),
  put: <T>(path: string, body?: unknown) => json<T>(path, { method: "PUT", body }),
  del: (path: string) => json<void>(path, { method: "DELETE" }),
  /** 応答本文のある DELETE（ゴミ箱を空にする等） */
  delJson: <T>(path: string, query?: RequestOptions["query"]) => json<T>(path, { method: "DELETE", query }),
  /** ファイルとして取得してブラウザのダウンロードを起こす（エラーは ApiError） */
  async download(path: string, query: RequestOptions["query"], fallbackName: string): Promise<void> {
    const res = await send(path, { query });
    const m = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") ?? "");
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = m?.[1] ?? fallbackName;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },
  /** テキスト（整形済みの参考文献・HTML スナップショットなど）の取得。件数は X-Total-Count */
  async getText(path: string, query?: RequestOptions["query"]): Promise<{ text: string; total: number }> {
    const res = await send(path, { query });
    const text = await res.text();
    return { text, total: Number(res.headers.get("X-Total-Count") ?? 0) };
  },
  /** 件数ヘッダ付きの一覧取得 */
  async getWithTotal<T>(path: string, query: RequestOptions["query"]): Promise<{ items: T[]; total: number }> {
    const res = await send(path, { query });
    const items = (await res.json()) as T[];
    return { items, total: Number(res.headers.get("X-Total-Count") ?? items.length) };
  },
};

export function uploadPdf(
  file: File,
  target: { workspaceId: string; paperId?: string },
  onProgress: (fraction: number) => void,
): Promise<PaperDetail> {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    form.append("file", file);
    form.append("workspace_id", target.workspaceId);
    if (target.paperId) form.append("paper_id", target.paperId);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${BASE}/papers/upload`);
    xhr.responseType = "json";
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(e.loaded / e.total);
    };
    xhr.onerror = () => reject(new ApiError(0, null));
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(xhr.response as PaperDetail);
        return;
      }
      if (xhr.status === 401) redirectToLogin();
      reject(new ApiError(xhr.status, detailOf(xhr.response), paperIdOf(xhr.response)));
    };
    xhr.send(form);
  });
}

/** 書誌ファイル（BibTeX / RIS / CSL JSON / Zotero RDF）の取り込み。`dryRun` ならプレビューだけで何も書かない */
export async function importBibliography(file: File, workspaceId: string, dryRun: boolean): Promise<ImportSummary> {
  const form = new FormData();
  form.append("file", file);
  form.append("workspace_id", workspaceId);
  let res: Response;
  try {
    res = await fetch(`${BASE}/imports${dryRun ? "/preview" : ""}`, { method: "POST", credentials: "same-origin", body: form });
  } catch {
    throw new ApiError(0, null);
  }
  const body: unknown = await res.json().catch(() => null);
  if (!res.ok) {
    if (res.status === 401) redirectToLogin();
    throw new ApiError(res.status, detailOf(body));
  }
  return body as ImportSummary;
}

/** EPUB ファイルを既存の文献に添付する */
export async function uploadEpub(paperId: string, file: File): Promise<EpubAttachment> {
  const form = new FormData();
  form.append("file", file);
  let res: Response;
  try {
    res = await fetch(`${BASE}/papers/${paperId}/epubs`, { method: "POST", credentials: "same-origin", body: form });
  } catch {
    throw new ApiError(0, null);
  }
  const body: unknown = await res.json().catch(() => null);
  if (!res.ok) {
    if (res.status === 401) redirectToLogin();
    throw new ApiError(res.status, detailOf(body));
  }
  return body as EpubAttachment;
}

/** backend/app/api/deps.py の enforce_csrf が返す detail */
const ORIGIN_NOT_ALLOWED = "Origin not allowed";

/** API エラーを画面に出す文言にする。`overrides` はステータス別に呼び出し側で差し替える */
/**
 * Error text for a PDF upload, plus where to go next when there is somewhere useful.
 *
 * A 409 carries the existing paper's id (`paper_id`), so the user can open it instead of only reading
 * "duplicate". A paper in the trash gets the trash message and a link to the trash tab (it is not reachable
 * at /papers/<id> until restored). A 413 names the setting that raises the limit. `selfId` is the paper the
 * PDF was being attached to; no link is offered back to the page the user is already on.
 */
export function describeUploadError(
  t: Dict,
  e: unknown,
  selfId?: string,
): { message: string; href: string | null } {
  if (e instanceof ApiError && e.status === 409) {
    if (e.detail === "paper_in_trash") return { message: t.errors.inTrash, href: "/library?tab=trash" };
    const href = e.paperId && e.paperId !== selfId ? `/papers/${e.paperId}` : null;
    return { message: href ? t.add.duplicateExisting : t.add.duplicate, href };
  }
  // ingest_pdf の 422 "Invalid PDF: <理由>"（壊れた・暗号化 PDF）。英語の理由をそのまま見せず、選び直す手順を出す
  if (e instanceof ApiError && e.status === 422 && e.detail?.startsWith("Invalid PDF")) {
    const locked = /password-protected|encrypted/.test(e.detail);
    return { message: locked ? t.add.encryptedPdf : t.add.invalidPdf, href: null };
  }
  return { message: describeError(t, e, { 413: t.add.tooLarge }), href: null };
}

export function describeError(t: Dict, e: unknown, overrides: Partial<Record<number, string>> = {}): string {
  if (!(e instanceof ApiError)) return t.errors.unknown;
  // CSRF の Origin 検査（api/deps.py の enforce_csrf）。権限の問題ではなく、開いている URL が
  // CORS_ALLOWED_ORIGINS にないという設定の問題なので、初めての利用者が直せるように URL と設定名を出す
  if (e.status === 403 && e.detail === ORIGIN_NOT_ALLOWED) {
    const origin = typeof window !== "undefined" ? window.location.origin : "";
    return t.errors.originNotAllowed.replace("{origin}", origin || "?");
  }
  const override = overrides[e.status];
  if (override) return override;
  switch (e.status) {
    case 0:
      return t.errors.network;
    case 401:
      return t.errors.e401;
    case 403:
      return t.errors.e403;
    case 404:
      return t.errors.e404;
    case 409:
      return e.detail === "paper_in_trash" ? t.errors.inTrash : t.errors.e409;
    case 413:
      return t.errors.e413;
    case 415:
      return t.errors.e415;
    case 422:
      return e.detail ? `${t.errors.e422}: ${e.detail}` : t.errors.e422;
    case 429:
      return t.errors.e429;
    case 507:
      return t.errors.e507;
    default:
      return e.status >= 500 ? t.errors.e5xx : t.errors.unknown;
  }
}
