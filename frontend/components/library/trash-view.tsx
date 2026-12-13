"use client";

import { useState } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, FileText, RotateCcw, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { api, describeError } from "@/lib/api";
import { formatAuthors } from "@/lib/format";
import { fmt, useI18n } from "@/lib/i18n";
import { useWorkspace } from "@/lib/session";
import type { TrashedPaper } from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";

const PAGE_SIZE = 50;

/** 完全に削除する対象: 1 件か、ゴミ箱全体 */
type Pending = { kind: "one"; paper: TrashedPaper } | { kind: "all"; total: number };

export function TrashView() {
  const { t, locale } = useI18n();
  const { current, canEdit } = useWorkspace();
  const queryClient = useQueryClient();
  const [page, setPage] = useState(0);
  const [pending, setPending] = useState<Pending | null>(null);

  const trash = useQuery({
    queryKey: ["trash", current.id, page],
    queryFn: () =>
      api.getWithTotal<TrashedPaper>("/papers/trash", {
        workspace_id: current.id,
        limit: PAGE_SIZE,
        offset: page * PAGE_SIZE,
      }),
    placeholderData: keepPreviousData,
  });

  function refresh() {
    for (const key of ["trash", "papers", "paper", "tags", "collections", "duplicates"]) {
      void queryClient.invalidateQueries({ queryKey: [key] });
    }
  }

  const restore = useMutation({
    mutationFn: (p: TrashedPaper) => api.post(`/papers/${p.id}/restore`),
    onSuccess: () => {
      refresh();
      toast.success(t.trash.restored);
    },
    onError: (e) => toast.error(describeError(t, e)),
  });

  const purge = useMutation({
    mutationFn: async (p: Pending) => {
      if (p.kind === "one") {
        await api.del(`/papers/${p.paper.id}/permanent`);
        return 1;
      }
      const res = await api.delJson<{ deleted: number }>("/papers/trash", { workspace_id: current.id });
      return res.deleted;
    },
    onSuccess: (n, p) => {
      if (p.kind === "all") setPage(0);
      refresh();
      toast.success(p.kind === "one" ? t.trash.purged : fmt(t.trash.emptied, { n }));
    },
    onError: (e) => toast.error(describeError(t, e)),
    onSettled: () => setPending(null),
  });

  const items = trash.data?.items ?? [];
  const total = trash.data?.total ?? 0;
  const lastPage = Math.max(0, Math.ceil(total / PAGE_SIZE) - 1);
  const busy = restore.isPending || purge.isPending;

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-start gap-2">
        <p className="min-w-0 flex-1 text-sm text-muted-foreground">{t.trash.intro}</p>
        {canEdit && total > 0 && (
          <Button size="sm" variant="outline" disabled={busy} onClick={() => setPending({ kind: "all", total })}>
            <Trash2 className="h-3.5 w-3.5" />
            {t.trash.emptyTrash}
          </Button>
        )}
      </div>
      {!canEdit && <p className="text-sm text-muted-foreground">{t.trash.viewOnly}</p>}
      {trash.isError && <p className="text-sm text-destructive">{describeError(t, trash.error)}</p>}
      {trash.data && items.length === 0 && (
        <p className="rounded-md border px-2 py-8 text-center text-sm text-muted-foreground">{t.trash.empty}</p>
      )}

      {items.length > 0 && (
        <ul className="rounded-md border">
          {items.map((p) => (
            <li key={p.id} className="flex items-start gap-3 border-t px-2 py-2 text-sm first:border-t-0">
              <div className="min-w-0 flex-1">
                <div className="font-medium">{p.title}</div>
                <div className="text-xs text-muted-foreground">
                  {[formatAuthors(p.authors), p.year, p.venue].filter(Boolean).join(" · ")}
                </div>
                <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
                  <span>{fmt(t.trash.deletedAt, { date: new Date(p.deleted_at).toLocaleString(locale) })}</span>
                  {p.deleted_by_name && <span>{fmt(t.trash.deletedBy, { name: p.deleted_by_name })}</span>}
                  <span className="font-mono">{p.identifier}</span>
                  {p.has_pdf && <FileText className="h-3.5 w-3.5" aria-label={t.library.hasPdf} />}
                </div>
                {p.tags.length > 0 && (
                  <div className="mt-1 flex flex-wrap gap-1">
                    {p.tags.map((tg) => (
                      <Badge key={tg}>{tg}</Badge>
                    ))}
                  </div>
                )}
              </div>
              {canEdit && (
                <div className="flex shrink-0 gap-1">
                  <Button size="sm" variant="outline" disabled={busy} onClick={() => restore.mutate(p)}>
                    <RotateCcw className="h-3.5 w-3.5" />
                    {t.trash.restore}
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={busy}
                    onClick={() => setPending({ kind: "one", paper: p })}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    {t.trash.deleteForever}
                  </Button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}

      {total > PAGE_SIZE && (
        <div className="flex items-center justify-between text-xs text-muted-foreground">
          <span>
            {fmt(t.library.count, {
              from: page * PAGE_SIZE + 1,
              to: Math.min(total, (page + 1) * PAGE_SIZE),
              total,
            })}
          </span>
          <div className="flex gap-1">
            <Button
              size="icon"
              variant="outline"
              aria-label={t.library.prev}
              disabled={page === 0}
              onClick={() => setPage((n) => Math.max(0, n - 1))}
            >
              <ChevronLeft className="h-4 w-4" />
            </Button>
            <Button
              size="icon"
              variant="outline"
              aria-label={t.library.next}
              disabled={page >= lastPage}
              onClick={() => setPage((n) => n + 1)}
            >
              <ChevronRight className="h-4 w-4" />
            </Button>
          </div>
        </div>
      )}

      <AlertDialog open={pending !== null} onOpenChange={(o) => !o && !purge.isPending && setPending(null)}>
        <AlertDialogContent>
          <AlertDialogTitle>{pending?.kind === "all" ? t.trash.confirmEmptyTitle : t.trash.confirmTitle}</AlertDialogTitle>
          <AlertDialogDescription>
            {pending?.kind === "one" && fmt(t.trash.confirmBody, { title: pending.paper.title })}
            {pending?.kind === "all" && fmt(t.trash.confirmEmptyBody, { n: pending.total })}
          </AlertDialogDescription>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={purge.isPending}>{t.common.cancel}</AlertDialogCancel>
            <AlertDialogAction
              disabled={purge.isPending}
              onClick={(e) => {
                e.preventDefault(); // 結果が返るまでダイアログを閉じない
                if (pending) purge.mutate(pending);
              }}
            >
              {pending?.kind === "all" ? t.trash.emptyTrash : t.trash.deleteForever}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
