import { authorName } from "@/lib/format";
import type { Author, DuplicatePaper } from "@/lib/types";

export type DuplicateDiffField =
  | "year"
  | "venue"
  | "authors"
  | "title"
  | "doi"
  | "arxiv_version"
  | "arxiv_id"
  | "pdf";

function normalizeText(value: string | null | undefined): string {
  return (value ?? "").normalize("NFKC").trim().replace(/\s+/g, " ").toLowerCase();
}

function normalizeDoi(value: string | null | undefined): string {
  let text = (value ?? "").normalize("NFKC").trim();
  if (!text) return "";
  text = text.replace(/^https?:\/\/(?:dx\.)?doi\.org\//i, "").replace(/^doi:\s*/i, "");
  text = text.replace(/[.,;:)\]]+$/, "").trim();
  return text.toLowerCase();
}

function normalizeArxiv(value: string | null | undefined): string {
  let text = (value ?? "").normalize("NFKC").trim();
  if (!text) return "";
  text = text.replace(/^https?:\/\/arxiv\.org\/(?:abs|pdf)\//i, "").replace(/^arxiv:\s*/i, "");
  text = text.replace(/\.pdf$/i, "").trim();
  return text.toLowerCase();
}

function arxivBase(normalized: string): string {
  return normalized.replace(/v\d+$/, "");
}

function normalizeAuthors(authors: Author[]): string {
  return authors
    .map((a) => normalizeText(authorName(a)))
    .filter(Boolean)
    .join("|");
}

function pdfSignature(paper: DuplicatePaper): string {
  if (!paper.has_pdf) return "none";
  if (paper.file_sha256 && paper.file_sha256.trim()) {
    return `sha:${paper.file_sha256.trim().toLowerCase()}`;
  }
  return `pdf:${paper.page_count ?? ""}`;
}

function hasMultiple<T>(values: T[]): boolean {
  return new Set(values).size > 1;
}

/**
 * Derive which bibliographic / file fields actually differ across a duplicate group,
 * using only data already returned by `GET /api/v1/papers/duplicates`.
 */
export function duplicateDiffs(papers: DuplicatePaper[]): DuplicateDiffField[] {
  if (papers.length < 2) return [];

  const diffs: DuplicateDiffField[] = [];

  if (hasMultiple(papers.map((p) => p.year ?? null))) {
    diffs.push("year");
  }
  if (hasMultiple(papers.map((p) => normalizeText(p.venue)))) {
    diffs.push("venue");
  }
  if (hasMultiple(papers.map((p) => normalizeAuthors(p.authors)))) {
    diffs.push("authors");
  }
  if (hasMultiple(papers.map((p) => normalizeText(p.title)))) {
    diffs.push("title");
  }
  if (hasMultiple(papers.map((p) => normalizeDoi(p.doi)))) {
    diffs.push("doi");
  }

  const arxivs = papers.map((p) => normalizeArxiv(p.arxiv_id));
  if (hasMultiple(arxivs)) {
    const allPresent = arxivs.every((a) => a.length > 0);
    if (allPresent && new Set(arxivs.map(arxivBase)).size === 1) {
      diffs.push("arxiv_version");
    } else {
      diffs.push("arxiv_id");
    }
  }

  if (hasMultiple(papers.map(pdfSignature))) {
    diffs.push("pdf");
  }

  return diffs;
}
