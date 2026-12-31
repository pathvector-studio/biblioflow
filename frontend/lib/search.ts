import type { SearchHit } from "@/lib/types";

export interface PaperHits {
  paperId: string;
  title: string;
  year: number | null;
  hits: SearchHit[];
}

/** Group chunk hits by paper, keeping the order of each paper's best hit and at most `perPaper` hits each. */
export function groupHitsByPaper(hits: SearchHit[], perPaper = 3): PaperHits[] {
  const groups = new Map<string, PaperHits>();
  for (const h of hits) {
    let g = groups.get(h.paper_id);
    if (!g) {
      g = { paperId: h.paper_id, title: h.title, year: h.year, hits: [] };
      groups.set(h.paper_id, g);
    }
    if (g.hits.length < perPaper) g.hits.push(h);
  }
  return [...groups.values()];
}

/** The URL that opens the paper at the hit's page and highlights the chunk (handled by the paper view). */
export function hitHref(h: Pick<SearchHit, "paper_id" | "page_number" | "chunk_id">): string {
  return `/papers/${encodeURIComponent(h.paper_id)}?page=${h.page_number}&hl=${encodeURIComponent(h.chunk_id)}`;
}

export interface SnippetPart {
  text: string;
  match: boolean;
}

/** Split a snippet into plain and matching parts (case-insensitive, words of 2+ characters in the query). */
export function highlightParts(snippet: string, q: string): SnippetPart[] {
  const words = [...new Set(q.split(/\s+/).filter((w) => w.length >= 2))].sort((a, b) => b.length - a.length);
  if (words.length === 0 || snippet === "") return snippet ? [{ text: snippet, match: false }] : [];
  const re = new RegExp(words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|"), "gi");
  const parts: SnippetPart[] = [];
  let last = 0;
  for (const m of snippet.matchAll(re)) {
    const i = m.index ?? 0;
    if (i > last) parts.push({ text: snippet.slice(last, i), match: false });
    parts.push({ text: m[0], match: true });
    last = i + m[0].length;
  }
  if (last < snippet.length) parts.push({ text: snippet.slice(last), match: false });
  return parts;
}
