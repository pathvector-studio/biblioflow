import { flattenCollections } from "@/lib/collections";
import type { Author, Collection } from "@/lib/types";

const MAX_QUERY_LENGTH = 200;

export function displayAuthorName(a: Author): string {
  return [a.given?.trim(), a.family?.trim()].filter(Boolean).join(" ");
}

export function libraryAuthorHref(author: Author): string | null {
  const name = displayAuthorName(author);
  if (!name) return null;
  return `/library?${new URLSearchParams({ q: name.slice(0, MAX_QUERY_LENGTH) }).toString()}`;
}

export function libraryTagHref(tag: string): string | null {
  const cleaned = tag.trim();
  if (!cleaned) return null;
  return `/library?${new URLSearchParams({ tag: cleaned }).toString()}`;
}

export function libraryCollectionHref(collectionId: string): string | null {
  const cleaned = collectionId.trim();
  if (!cleaned) return null;
  return `/library?${new URLSearchParams({ collection: cleaned }).toString()}`;
}

/** 論文に紐づくコレクションを、ワークスペースの一覧から表示順（flattenCollections 順）で解決する */
export function resolvePaperCollections(collectionIds: string[], allCollections: Collection[]): Collection[] {
  if (collectionIds.length === 0 || allCollections.length === 0) return [];
  const wanted = new Set(collectionIds);
  return flattenCollections(allCollections)
    .map((item) => item.collection)
    .filter((c) => wanted.has(c.id));
}
