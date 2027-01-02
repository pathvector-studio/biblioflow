"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText, Merge } from "lucide-react";
import { toast } from "sonner";
import { api, describeError } from "@/lib/api";
import { duplicateDiffs } from "@/lib/duplicate-diffs";
import { formatAuthors } from "@/lib/format";
import { fmt, useI18n } from "@/lib/i18n";
import { useWorkspace } from "@/lib/session";
import type { DuplicateGroup, DuplicateGroups, DuplicatePaper, MergeResult } from "@/lib/types";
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

interface PendingMerge {
  primary: DuplicatePaper;
  duplicate: DuplicatePaper;
  discardPdf: boolean;
}

/** 2 つとも PDF があって中身が違えば、統合すると削除する側の PDF と注釈を捨てることになる */
function pdfsDiffer(a: DuplicatePaper, b: DuplicatePaper): boolean {
  return a.has_pdf && b.has_pdf && a.file_sha256 !== b.file_sha256;
}

/** 既定で残す論文: PDF があり、注釈とノートが多いもの。同じなら古いもの（API は古い順に返す） */
function defaultPrimary(papers: DuplicatePaper[]): string {
  const score = (p: DuplicatePaper) => (p.has_pdf ? 1_000_000_000 : 0) + p.annotation_count * 1_000_000 + p.notes_length;
  return papers.reduce((best, p) => (score(p) > score(best) ? p : best), papers[0]).id;
}

export function DuplicatesView() {
  const { t } = useI18n();
  const { current, canEdit } = useWorkspace();
  const queryClient = useQueryClient();
  const [pending, setPending] = useState<PendingMerge | null>(null);

  const groups = useQuery({
    queryKey: ["duplicates", current.id],
    queryFn: () => api.get<DuplicateGroups>("/papers/duplicates", { workspace_id: current.id }),
  });

  const merge = useMutation({
    mutationFn: (m: PendingMerge) =>
      api.post<MergeResult>("/papers/merge", {
        primary_id: m.primary.id,
        duplicate_id: m.duplicate.id,
        discard_duplicate_pdf: m.discardPdf,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["duplicates"] });
      void queryClient.invalidateQueries({ queryKey: ["papers"] });
      void queryClient.invalidateQueries({ queryKey: ["paper"] });
      void queryClient.invalidateQueries({ queryKey: ["tags"] });
      void queryClient.invalidateQueries({ queryKey: ["collections"] });
      toast.success(t.duplicates.merged);
    },
    onError: (e) => toast.error(describeError(t, e)),
    onSettled: () => setPending(null),
  });

  const data = groups.data;
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">{t.duplicates.intro}</p>
      {!canEdit && <p className="text-sm text-muted-foreground">{t.duplicates.viewOnly}</p>}
      {groups.isError && <p className="text-sm text-destructive">{describeError(t, groups.error)}</p>}
      {data?.truncated && <p className="text-sm text-muted-foreground">{t.duplicates.truncated}</p>}
      {data && data.groups.length === 0 && (
        <p className="rounded-md border px-2 py-8 text-center text-sm text-muted-foreground">{t.duplicates.empty}</p>
      )}
      {data?.groups.map((g) => (
        <GroupCard
          key={g.papers.map((p) => p.id).join(":")}
          group={g}
          canEdit={canEdit}
          busy={merge.isPending}
          onMerge={(primary, duplicate) => setPending({ primary, duplicate, discardPdf: pdfsDiffer(primary, duplicate) })}
        />
      ))}

      <AlertDialog open={pending !== null} onOpenChange={(o) => !o && !merge.isPending && setPending(null)}>
        <AlertDialogContent>
          <AlertDialogTitle>{t.duplicates.confirmTitle}</AlertDialogTitle>
          <AlertDialogDescription>
            {pending &&
              fmt(t.duplicates.confirmBody, { primary: pending.primary.title, duplicate: pending.duplicate.title })}
            {pending?.discardPdf && (
              <>
                <br />
                <strong>{fmt(t.duplicates.confirmDiscard, { n: pending.duplicate.annotation_count })}</strong>
              </>
            )}
          </AlertDialogDescription>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={merge.isPending}>{t.common.cancel}</AlertDialogCancel>
            <AlertDialogAction
              disabled={merge.isPending}
              onClick={(e) => {
                e.preventDefault(); // 結果が返るまでダイアログを閉じない
                if (pending) merge.mutate(pending);
              }}
            >
              {t.duplicates.confirm}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

function GroupCard({
  group,
  canEdit,
  busy,
  onMerge,
}: {
  group: DuplicateGroup;
  canEdit: boolean;
  busy: boolean;
  onMerge: (primary: DuplicatePaper, duplicate: DuplicatePaper) => void;
}) {
  const { t } = useI18n();
  const [primaryId, setPrimaryId] = useState(() => defaultPrimary(group.papers));
  const primary = group.papers.find((p) => p.id === primaryId) ?? group.papers[0];
  const radioName = `keep-${group.papers[0].id}`;
  const diffs = duplicateDiffs(group.papers);
  const diffSet = new Set(diffs);

  return (
    <section className="rounded-md border">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b bg-muted px-2 py-1.5">
        <div className="flex flex-wrap gap-1">
          {group.reasons.map((r) => (
            <Badge key={r}>{t.duplicates.reasons[r]}</Badge>
          ))}
        </div>
        {diffs.length > 0 && (
          <div className="flex flex-wrap items-center gap-1">
            <span className="text-xs text-muted-foreground">{t.duplicates.diffLabel}</span>
            {diffs.map((d) => (
              <Badge key={d} variant="outline">
                {t.duplicates.diffs[d]}
              </Badge>
            ))}
          </div>
        )}
      </div>
      <ul>
        {group.papers.map((p) => {
          const authorsText = formatAuthors(p.authors);
          const metaParts: Array<{ key: string; text: string; highlight: boolean }> = [];
          if (authorsText) metaParts.push({ key: "authors", text: authorsText, highlight: diffSet.has("authors") });
          if (p.year !== null) metaParts.push({ key: "year", text: String(p.year), highlight: diffSet.has("year") });
          if (p.venue) metaParts.push({ key: "venue", text: p.venue, highlight: diffSet.has("venue") });

          return (
            <li key={p.id} className="flex items-start gap-3 border-t px-2 py-2 text-sm first:border-t-0">
              {canEdit && (
                <label className="flex shrink-0 items-center gap-1 pt-0.5 text-xs text-muted-foreground">
                  <input
                    type="radio"
                    name={radioName}
                    checked={p.id === primary.id}
                    onChange={() => setPrimaryId(p.id)}
                  />
                  {t.duplicates.keep}
                </label>
              )}
              <div className="min-w-0 flex-1">
                <Link href={`/papers/${p.id}`} className="font-medium hover:underline">
                  {p.title}
                </Link>
                {metaParts.length > 0 && (
                  <div className="text-xs text-muted-foreground">
                    {metaParts.map((part, idx) => (
                      <span key={part.key}>
                        {idx > 0 && " · "}
                        <span className={part.highlight ? "font-medium text-foreground" : undefined}>{part.text}</span>
                      </span>
                    ))}
                  </div>
                )}
                <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
                  <span className="font-mono">{p.identifier}</span>
                  {diffSet.has("doi") && (
                    <span className={p.doi ? "font-mono text-foreground" : undefined}>
                      DOI: {p.doi ?? t.duplicates.missingValue}
                    </span>
                  )}
                  {(diffSet.has("arxiv_id") || diffSet.has("arxiv_version")) && (
                    <span className={p.arxiv_id ? "font-mono text-foreground" : undefined}>
                      arXiv: {p.arxiv_id ?? t.duplicates.missingValue}
                    </span>
                  )}
                  <span>{t.status[p.status]}</span>
                  <span
                    className={
                      diffSet.has("pdf")
                        ? "inline-flex items-center gap-1 font-medium text-foreground"
                        : "inline-flex items-center gap-1"
                    }
                  >
                    <FileText className="h-3.5 w-3.5" aria-hidden />
                    {p.has_pdf ? (p.page_count ? `${p.page_count} p.` : "PDF") : t.duplicates.noPdf}
                  </span>
                  <span>{fmt(t.duplicates.annotations, { n: p.annotation_count })}</span>
                  <span>{fmt(t.duplicates.notes, { n: p.notes_length })}</span>
                  {p.id !== primary.id && pdfsDiffer(primary, p) && (
                    <span className="text-destructive">{t.duplicates.pdfConflict}</span>
                  )}
                </div>
                {p.tags.length > 0 && (
                  <div className="mt-1 flex flex-wrap gap-1">
                    {p.tags.map((tg) => (
                      <Badge key={tg}>{tg}</Badge>
                    ))}
                  </div>
                )}
              </div>
              {canEdit && p.id !== primary.id && (
                <Button size="sm" variant="outline" disabled={busy} onClick={() => onMerge(primary, p)}>
                  <Merge className="h-3.5 w-3.5" />
                  {t.duplicates.mergeOne}
                </Button>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
