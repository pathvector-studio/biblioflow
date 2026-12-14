"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { toast } from "sonner";
import { api, describeError } from "@/lib/api";
import { fmt, useI18n } from "@/lib/i18n";
import type { PaperDetail, RetractionCheckReason, RetractionCheckResult } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { RetractionBadge, isRetractionWarning } from "@/components/paper/retraction-badge";

export function RetractionPanel({ paper, canEdit }: { paper: PaperDetail; canEdit: boolean }) {
  const { t, locale } = useI18n();
  const queryClient = useQueryClient();
  const [errorReason, setErrorReason] = useState<RetractionCheckReason | null>(null);

  function syncPaper(updated: PaperDetail) {
    queryClient.setQueryData<PaperDetail>(["paper", paper.id], (old) => ({
      ...updated,
      notes_md: old?.notes_md ?? updated.notes_md,
    }));
    void queryClient.invalidateQueries({ queryKey: ["papers"] });
  }

  const check = useMutation({
    mutationFn: () => api.post<RetractionCheckResult>(`/papers/${paper.id}/retraction-check`),
    onMutate: () => setErrorReason(null),
    onSuccess: (res) => {
      if (res.outcome === "checked" && res.paper) {
        syncPaper(res.paper);
        toast.success(t.retraction.checkedToast);
      } else if (res.reason) {
        setErrorReason(res.reason);
      }
    },
    onError: (e) => toast.error(describeError(t, e)),
  });

  const dismiss = useMutation({
    mutationFn: () => api.post<PaperDetail>(`/papers/${paper.id}/retraction-dismiss`),
    onSuccess: (updated) => {
      syncPaper(updated);
      toast.success(t.retraction.dismissed);
    },
    onError: (e) => toast.error(describeError(t, e)),
  });

  const restore = useMutation({
    mutationFn: () => api.delJson<PaperDetail>(`/papers/${paper.id}/retraction-dismiss`),
    onSuccess: (updated) => {
      syncPaper(updated);
      toast.success(t.retraction.restored);
    },
    onError: (e) => toast.error(describeError(t, e)),
  });

  const hasWarning = isRetractionWarning(paper.retraction_status);
  const busy = check.isPending || dismiss.isPending || restore.isPending;
  const checkedLabel = paper.retraction_checked_at
    ? new Date(paper.retraction_checked_at).toLocaleString(locale === "ja" ? "ja-JP" : "en-US")
    : null;

  return (
    <div className="space-y-2 rounded-md border p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Label>{t.retraction.title}</Label>
        {canEdit && paper.doi && (
          <Button size="sm" variant="outline" disabled={busy} onClick={() => check.mutate()}>
            <RefreshCw className={`h-3.5 w-3.5 ${check.isPending ? "animate-spin" : ""}`} />
            {check.isPending
              ? t.retraction.checking
              : paper.retraction_checked_at
                ? t.retraction.recheck
                : t.retraction.check}
          </Button>
        )}
      </div>

      <p className="text-xs text-muted-foreground">{t.retraction.help}</p>

      {!paper.doi && !paper.retraction_status && (
        <p className="text-xs text-muted-foreground">{t.retraction.noDoi}</p>
      )}

      {paper.doi && !paper.retraction_status && (
        <p className="text-xs text-muted-foreground">{t.retraction.notChecked}</p>
      )}

      {paper.retraction_status === "none" && (
        <p className="text-xs text-foreground">{t.retraction.statusNone}</p>
      )}

      {hasWarning && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <RetractionBadge status={paper.retraction_status} />
            {canEdit && !paper.retraction_dismissed && (
              <Button size="sm" variant="ghost" className="h-7 text-xs" disabled={busy} onClick={() => dismiss.mutate()}>
                {t.retraction.dismiss}
              </Button>
            )}
            {canEdit && paper.retraction_dismissed && (
              <Button size="sm" variant="outline" className="h-7 text-xs" disabled={busy} onClick={() => restore.mutate()}>
                {t.retraction.restore}
              </Button>
            )}
          </div>

          {paper.retraction_dismissed && (
            <p className="text-xs text-muted-foreground">{t.retraction.dismissedNotice}</p>
          )}

          {paper.retraction_notices.length > 0 && (
            <ul className="space-y-1 text-xs">
              {paper.retraction_notices.map((n, idx) => (
                <li key={`${n.kind}-${n.doi ?? idx}`} className="rounded bg-muted/60 px-2 py-1.5">
                  <div className="font-medium">
                    {n.label || n.type || t.retraction.badge[n.kind]}
                    {n.date && <span className="ml-1.5 font-normal text-muted-foreground">({n.date})</span>}
                  </div>
                  <div className="text-muted-foreground">
                    {n.doi && (
                      <span>
                        {t.retraction.noticeDoi}: <span className="font-mono">{n.doi}</span>
                      </span>
                    )}
                    {n.doi && n.source && <span> · </span>}
                    {n.source && (
                      <span>
                        {t.retraction.noticeSource}: {n.source}
                      </span>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {checkedLabel && (
        <p className="text-xs text-muted-foreground">{fmt(t.retraction.checkedAt, { date: checkedLabel })}</p>
      )}

      {errorReason && <p className="text-xs text-destructive">{t.retraction.reasons[errorReason]}</p>}
    </div>
  );
}
