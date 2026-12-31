"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { FileSearch } from "lucide-react";
import { api, describeError } from "@/lib/api";
import { fmt, useI18n } from "@/lib/i18n";
import { groupHitsByPaper, highlightParts, hitHref } from "@/lib/search";
import type { SearchHit } from "@/lib/types";

const LIMIT = 20;

/** Matches for the library's search box inside the indexed PDF text (`GET /search`, keyword mode). */
export function FulltextResults({ workspaceId, q }: { workspaceId: string; q: string }) {
  const query = q.trim();
  // 1 文字では API が 422 を返すので、問い合わせ自体をしない
  if (query.length < 2) return null;
  return <Results workspaceId={workspaceId} query={query} />;
}

function Results({ workspaceId, query }: { workspaceId: string; query: string }) {
  const { t } = useI18n();
  const hits = useQuery({
    queryKey: ["fulltext", workspaceId, query],
    queryFn: () => api.get<SearchHit[]>("/search", { q: query, mode: "keyword", workspace_id: workspaceId, limit: LIMIT }),
    retry: false,
    staleTime: 30_000,
  });

  const groups = groupHitsByPaper(hits.data ?? []);
  return (
    <section aria-labelledby="fulltext-title" className="space-y-2 rounded-md border p-3">
      <div className="flex flex-wrap items-baseline gap-x-2">
        <h2 id="fulltext-title" className="flex items-center gap-1.5 text-sm font-medium">
          <FileSearch className="h-4 w-4 text-muted-foreground" aria-hidden />
          {t.library.fulltextTitle}
        </h2>
        <span className="text-xs text-muted-foreground">{t.library.fulltextHint}</span>
      </div>
      {hits.isPending ? (
        <p className="text-xs text-muted-foreground">{t.library.fulltextLoading}</p>
      ) : hits.isError ? (
        <p className="text-xs text-destructive">{describeError(t, hits.error)}</p>
      ) : groups.length === 0 ? (
        <p className="text-xs text-muted-foreground">{t.library.fulltextNone}</p>
      ) : (
        <ul className="space-y-3">
          {groups.map((g) => (
            <li key={g.paperId} className="space-y-1">
              <Link href={`/papers/${g.paperId}`} className="text-sm font-medium hover:underline">
                {g.title}
              </Link>
              {g.year && <span className="ml-1.5 text-xs text-muted-foreground">{g.year}</span>}
              <ul className="space-y-1">
                {g.hits.map((h) => (
                  <li key={h.chunk_id} className="text-xs">
                    <Link
                      href={hitHref(h)}
                      className="mr-1.5 inline-block rounded border px-1 font-mono text-[11px] hover:bg-muted"
                      title={h.section ?? undefined}
                    >
                      {fmt(t.library.fulltextPage, { n: h.page_number })}
                    </Link>
                    <span className="text-muted-foreground [overflow-wrap:anywhere]">
                      {highlightParts(h.snippet, query).map((p, i) =>
                        p.match ? (
                          <mark key={i} className="rounded-sm bg-yellow-200/70 px-0.5 text-foreground dark:bg-yellow-500/30">
                            {p.text}
                          </mark>
                        ) : (
                          <span key={i}>{p.text}</span>
                        ),
                      )}
                    </span>
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
