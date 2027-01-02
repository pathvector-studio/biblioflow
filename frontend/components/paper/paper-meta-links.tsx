"use client";

import { Fragment, useMemo } from "react";
import Link from "next/link";
import { Folder } from "lucide-react";
import { fmt, useI18n } from "@/lib/i18n";
import {
  displayAuthorName,
  libraryAuthorHref,
  libraryCollectionHref,
  libraryTagHref,
  resolvePaperCollections,
} from "@/lib/paper-links";
import { useCollections } from "@/lib/queries";
import { useWorkspace } from "@/lib/session";
import type { PaperDetail } from "@/lib/types";

const MAX_HEADER_AUTHORS = 3;

export function PaperMetaLinks({ paper }: { paper: PaperDetail }) {
  const { t } = useI18n();
  const { current, setCurrentId } = useWorkspace();
  const collections = useCollections(paper.workspace_id);

  const authorItems = useMemo(
    () =>
      paper.authors
        .map((a) => ({ name: displayAuthorName(a), href: libraryAuthorHref(a) }))
        .filter((x): x is { name: string; href: string } => Boolean(x.name && x.href)),
    [paper.authors],
  );
  const visibleAuthors = authorItems.slice(0, MAX_HEADER_AUTHORS);
  const hasMoreAuthors = authorItems.length > MAX_HEADER_AUTHORS;

  const resolvedCollections = useMemo(
    () => resolvePaperCollections(paper.collection_ids, collections.data ?? []),
    [paper.collection_ids, collections.data],
  );

  const tagItems = useMemo(() => {
    const seen = new Set<string>();
    const out: { tag: string; href: string }[] = [];
    for (const raw of paper.tags) {
      const tag = raw.trim();
      const href = libraryTagHref(tag);
      if (!tag || !href || seen.has(tag)) continue;
      seen.add(tag);
      out.push({ tag, href });
    }
    return out;
  }, [paper.tags]);

  const syncWorkspace = () => {
    if (paper.workspace_id && current.id !== paper.workspace_id) {
      setCurrentId(paper.workspace_id);
    }
  };

  const trailingMeta = [paper.year?.toString(), paper.venue?.trim()].filter(Boolean);
  const hasByline = visibleAuthors.length > 0 || trailingMeta.length > 0;
  const hasChips = resolvedCollections.length > 0 || tagItems.length > 0;

  return (
    <>
      {hasByline && (
        <p className="truncate text-xs text-muted-foreground">
          {visibleAuthors.map((a, idx) => {
            const label = fmt(t.paper.filterByAuthor, { name: a.name });
            return (
              <Fragment key={`${a.name}-${idx}`}>
                {idx > 0 && ", "}
                <Link
                  href={a.href}
                  onClick={syncWorkspace}
                  title={label}
                  aria-label={label}
                  className="hover:text-foreground hover:underline"
                >
                  {a.name}
                </Link>
              </Fragment>
            );
          })}
          {hasMoreAuthors && ", et al."}
          {visibleAuthors.length > 0 && trailingMeta.length > 0 && " · "}
          {trailingMeta.join(" · ")}
        </p>
      )}
      {hasChips && (
        <div className="mt-1 flex flex-wrap items-center gap-1">
          {resolvedCollections.map((c) => {
            const href = libraryCollectionHref(c.id);
            if (!href) return null;
            const label = fmt(t.paper.filterByCollection, { name: c.name });
            return (
              <Link
                key={c.id}
                href={href}
                onClick={syncWorkspace}
                title={label}
                aria-label={label}
                className="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium text-foreground transition-colors hover:bg-accent"
              >
                <Folder className="h-3 w-3 shrink-0 text-muted-foreground" aria-hidden />
                <span>{c.name}</span>
              </Link>
            );
          })}
          {tagItems.map(({ tag, href }) => {
            const label = fmt(t.paper.filterByTag, { tag });
            return (
              <Link
                key={tag}
                href={href}
                onClick={syncWorkspace}
                title={label}
                aria-label={label}
                className="inline-flex items-center rounded-full border border-transparent bg-secondary px-2 py-0.5 text-xs font-medium text-secondary-foreground transition-colors hover:bg-secondary/80"
              >
                {tag}
              </Link>
            );
          })}
        </div>
      )}
    </>
  );
}
