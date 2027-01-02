import { authorName } from "@/lib/format";
import type { Author, PaperLight } from "@/lib/types";

export type RelatedReason =
  | { kind: "shared_authors"; authors: string[] }
  | { kind: "same_venue"; venue: string }
  | { kind: "shared_tags"; tags: string[] }
  | { kind: "manual" };

type PaperSummary = Pick<PaperLight, "authors" | "venue" | "tags">;

function norm(value: string | null | undefined): string {
  return (value ?? "").normalize("NFKC").trim().replace(/\s+/g, " ").toLowerCase();
}

function authorKey(author: Author): string | null {
  const family = norm(author.family);
  if (!family) return null;
  const given = norm(author.given);
  return `${family}\0${given}`;
}

export function formatReasonList(items: string[], max = 2): string {
  if (items.length <= max) return items.join(", ");
  return `${items.slice(0, max).join(", ")} +${items.length - max}`;
}

/**
 * Derive human-readable reasons why two papers are related from existing metadata
 * (shared authors, same venue, shared tags), falling back to "manual" when linked
 * without metadata overlap.
 */
export function relatedReasons(
  current: PaperSummary,
  other: PaperSummary,
  options: { includeManual?: boolean } = {},
): RelatedReason[] {
  const { includeManual = true } = options;
  const reasons: RelatedReason[] = [];

  const otherAuthors = new Set<string>();
  for (const a of other.authors) {
    const key = authorKey(a);
    if (key) otherAuthors.add(key);
  }
  const sharedAuthors: string[] = [];
  const seenAuthors = new Set<string>();
  for (const a of current.authors) {
    const key = authorKey(a);
    if (!key || !otherAuthors.has(key) || seenAuthors.has(key)) continue;
    seenAuthors.add(key);
    sharedAuthors.push(authorName(a).trim());
  }
  if (sharedAuthors.length > 0) {
    reasons.push({ kind: "shared_authors", authors: sharedAuthors });
  }

  const currentVenue = norm(current.venue);
  const otherVenue = norm(other.venue);
  if (currentVenue && currentVenue === otherVenue) {
    reasons.push({ kind: "same_venue", venue: (current.venue ?? other.venue ?? "").trim() });
  }

  const otherTags = new Set(other.tags.map((tag) => norm(tag)).filter(Boolean));
  const sharedTags: string[] = [];
  const seenTags = new Set<string>();
  for (const tag of current.tags) {
    const key = norm(tag);
    if (!key || !otherTags.has(key) || seenTags.has(key)) continue;
    seenTags.add(key);
    sharedTags.push(tag.trim());
  }
  if (sharedTags.length > 0) {
    reasons.push({ kind: "shared_tags", tags: sharedTags });
  }

  if (includeManual && reasons.length === 0) {
    reasons.push({ kind: "manual" });
  }

  return reasons;
}
