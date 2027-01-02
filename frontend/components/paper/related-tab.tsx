"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link2, Search, X } from "lucide-react";
import { toast } from "sonner";
import { api, describeError } from "@/lib/api";
import { formatAuthors } from "@/lib/format";
import { fmt, useI18n } from "@/lib/i18n";
import { formatReasonList, relatedReasons, type RelatedReason } from "@/lib/related-reasons";
import { useWorkspaceRole } from "@/lib/session";
import type { PaperDetail, PaperLight, RelatedPaper } from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const id = setTimeout(() => setV(value), ms);
    return () => clearTimeout(id);
  }, [value, ms]);
  return v;
}

function byline(p: PaperLight): string {
  return [formatAuthors(p.authors), p.year?.toString()].filter(Boolean).join(" · ");
}

function ReasonBadges({ reasons }: { reasons: RelatedReason[] }) {
  const { t } = useI18n();
  if (reasons.length === 0) return null;
  return (
    <div className="mt-1 flex flex-wrap gap-1">
      {reasons.map((r) => {
        const label =
          r.kind === "shared_authors"
            ? fmt(t.related.reasons.sharedAuthors, { names: formatReasonList(r.authors) })
            : r.kind === "same_venue"
              ? fmt(t.related.reasons.sameVenue, { venue: r.venue })
              : r.kind === "shared_tags"
                ? fmt(t.related.reasons.sharedTags, { tags: formatReasonList(r.tags) })
                : t.related.reasons.manual;
        return (
          <Badge key={r.kind} variant={r.kind === "manual" ? "outline" : "default"} className="font-normal">
            {label}
          </Badge>
        );
      })}
    </div>
  );
}

/** 関連文献（同じワークスペースの論文との向きのないリンク。specs/related-papers.md） */
export function RelatedTab({ paper }: { paper: PaperDetail }) {
  const { t } = useI18n();
  // 権限は論文のワークスペースで決める（ヘッダーで選んでいるワークスペースではない）
  const { canEdit } = useWorkspaceRole(paper.workspace_id);
  const queryClient = useQueryClient();
  const key = ["related", paper.id];
  const related = useQuery({
    queryKey: key,
    queryFn: () => api.get<RelatedPaper[]>(`/papers/${paper.id}/related`),
  });

  const [q, setQ] = useState("");
  const query = useDebounced(q.trim(), 300);
  const candidates = useQuery({
    queryKey: ["related-candidates", paper.workspace_id, query],
    queryFn: () => api.get<PaperLight[]>("/papers/light", { workspace_id: paper.workspace_id, q: query, limit: 20 }),
    enabled: canEdit && query.length > 0,
  });

  // 相手の論文の一覧も変わるので、関連文献のキャッシュはまとめて捨てる
  const invalidate = () => queryClient.invalidateQueries({ queryKey: ["related"] });

  const link = useMutation({
    mutationFn: (otherId: string) => api.put<RelatedPaper>(`/papers/${paper.id}/related/${otherId}`),
    onSuccess: () => {
      void invalidate();
      toast.success(t.related.linked);
    },
    onError: (e) => toast.error(describeError(t, e, { 409: t.related.tooMany })),
  });

  const unlink = useMutation({
    mutationFn: (otherId: string) => api.del(`/papers/${paper.id}/related/${otherId}`),
    onSuccess: () => {
      void invalidate();
      toast.success(t.related.unlinked);
    },
    onError: (e) => toast.error(describeError(t, e)),
  });

  const items = related.data ?? [];
  const linked = new Set(items.map((p) => p.id));
  const options = (candidates.data ?? []).filter((p) => p.id !== paper.id && !linked.has(p.id));

  return (
    <div className="space-y-4">
      {related.isError ? (
        <p className="text-sm text-destructive">{describeError(t, related.error)}</p>
      ) : related.isPending ? null : items.length === 0 ? (
        <p className="text-sm text-muted-foreground">{canEdit ? t.related.emptyEditor : t.related.empty}</p>
      ) : (
        <ul className="divide-y rounded-md border">
          {items.map((p) => (
            <li key={p.id} className="flex items-start gap-2 p-2">
              <div className="min-w-0 flex-1">
                <Link href={`/papers/${p.id}`} className="font-medium hover:underline">
                  {p.title}
                </Link>
                <p className="truncate text-xs text-muted-foreground">{byline(p)}</p>
                <ReasonBadges reasons={relatedReasons(paper, p)} />
              </div>
              {canEdit && (
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-7 w-7 shrink-0"
                  title={t.related.unlink}
                  aria-label={fmt(t.related.unlinkLabel, { title: p.title })}
                  disabled={unlink.isPending}
                  onClick={() => unlink.mutate(p.id)}
                >
                  <X className="h-4 w-4" />
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}

      {canEdit && (
        <section className="space-y-2">
          <h3 className="text-sm font-medium">{t.related.add}</h3>
          <div className="relative">
            <Search className="pointer-events-none absolute left-2 top-2.5 h-4 w-4 text-muted-foreground" />
            <Input
              className="pl-8"
              type="search"
              maxLength={200}
              aria-label={t.related.add}
              placeholder={t.related.searchPlaceholder}
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
          </div>
          {query && candidates.isSuccess && options.length === 0 && (
            <p className="text-sm text-muted-foreground">{t.related.noMatches}</p>
          )}
          {options.length > 0 && (
            <ul className="divide-y rounded-md border">
              {options.map((p) => (
                <li key={p.id} className="flex items-start gap-2 p-2">
                  <div className="min-w-0 flex-1">
                    <p className="text-sm">{p.title}</p>
                    <p className="truncate text-xs text-muted-foreground">{byline(p)}</p>
                    <ReasonBadges reasons={relatedReasons(paper, p, { includeManual: false })} />
                  </div>
                  <Button
                    variant="outline"
                    size="sm"
                    className="shrink-0"
                    disabled={link.isPending}
                    onClick={() => link.mutate(p.id)}
                  >
                    <Link2 className="mr-1 h-4 w-4" />
                    {t.related.link}
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
    </div>
  );
}
