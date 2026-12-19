// The save flow: PDF in hand -> upload; otherwise -> metadata-only (wishlist). Pure apart from `client`.

import { ApiError } from "./api.js";

export function splitAuthor(name) {
  const s = String(name).trim();
  if (s.includes(",")) {
    const [family, ...rest] = s.split(",");
    return { family: family.trim().slice(0, 200), given: rest.join(",").trim().slice(0, 200) || null };
  }
  const parts = s.split(/\s+/);
  if (parts.length === 1) return { family: parts[0].slice(0, 200), given: null };
  return { family: parts.pop().slice(0, 200), given: parts.join(" ").slice(0, 200) };
}

function abstractValue(meta) {
  return typeof meta.abstract === "string" && meta.abstract.trim() ? meta.abstract.slice(0, 50_000) : undefined;
}

export function titlePayload(meta, workspaceId) {
  return {
    title: meta.title.slice(0, 1000),
    authors: meta.authors.slice(0, 500).filter(Boolean).map(splitAuthor).filter((a) => a.family),
    year: meta.year || undefined,
    venue: meta.venue ? meta.venue.slice(0, 500) : undefined,
    abstract: abstractValue(meta),
    workspace_id: workspaceId || undefined,
  };
}

// A 409 that names an existing, visible paper. `paper_in_trash` also carries the trashed paper's id, but that paper
// cannot be opened (404), so it is an error, not "already in your library".
function existingPaperId(e) {
  return e instanceof ApiError && e.code === "conflict" && e.paperId && e.message !== "paper_in_trash" ? e.paperId : null;
}

// Report success only for a body that names the saved paper; anything else would show a link to /papers/undefined.
function savedPaper(paper) {
  if (!paper || typeof paper !== "object" || typeof paper.id !== "string" || !paper.id) {
    throw new ApiError("server", "unexpected response");
  }
  return paper;
}

/**
 * @param {object} p
 * @param {object} p.meta result of extract()
 * @param {{bytes: ArrayBuffer|Uint8Array}|{reason: string}} p.pdf
 * @returns {Promise<{kind: 'new'|'matched'|'wishlist'|'exists', paper: object|null, paperId: string, hasPdf: boolean, pdfReason?: string}>}
 */
export async function save({ meta, pdf, client, workspaceId, now = Date.now() }) {
  if (pdf && pdf.bytes) {
    try {
      const paper = savedPaper(await client.uploadPdf({ bytes: pdf.bytes, workspaceId, identifier: meta.identifier }));
      // The server answers 201 whether it created the paper or linked the PDF to an older (wishlist) one.
      const created = Date.parse(paper.created_at);
      const matched = Number.isFinite(created) && created < now - 10_000;
      return { kind: matched ? "matched" : "new", paper, paperId: paper.id, hasPdf: paper.has_pdf };
    } catch (e) {
      if (existingPaperId(e)) {
        return { kind: "exists", paper: null, paperId: e.paperId, hasPdf: true };
      }
      throw e;
    }
  }

  const reason = (pdf && pdf.reason) || "no_pdf";
  const attempts = [];
  if (meta.identifier) {
    attempts.push({
      identifier: meta.identifier,
      abstract: abstractValue(meta),
      workspace_id: workspaceId || undefined,
    });
  }
  if (meta.title) attempts.push(titlePayload(meta, workspaceId));
  if (!attempts.length) throw new ApiError("invalid", "nothing to save");
  let last;
  for (const body of attempts) {
    let paper;
    try {
      paper = await client.metadataOnly(body);
    } catch (e) {
      if (existingPaperId(e)) {
        return { kind: "exists", paper: null, paperId: e.paperId, hasPdf: false, pdfReason: reason };
      }
      // An identifier the server cannot resolve (422/404/502): fall back to the title.
      if (e instanceof ApiError && (e.status === 422 || e.status === 404 || e.status === 502 || e.code === "server")) {
        last = e;
        continue;
      }
      throw e;
    }
    // Checked outside the try: a 2xx may have created the paper, so it must not fall back to the title (a second paper).
    paper = savedPaper(paper);
    return { kind: "wishlist", paper, paperId: paper.id, hasPdf: paper.has_pdf, pdfReason: reason };
  }
  throw last;
}
