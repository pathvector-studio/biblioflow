"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Eye, Globe, Trash2, X } from "lucide-react";
import { toast } from "sonner";
import { api, describeError } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import type { WebSnapshot } from "@/lib/types";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function SnapshotsTab({ paperId, canEdit }: { paperId: string; canEdit: boolean }) {
  const { t, locale } = useI18n();
  const queryClient = useQueryClient();
  const [url, setUrl] = useState("");
  const [viewing, setViewing] = useState<WebSnapshot | null>(null);
  const [deleting, setDeleting] = useState<WebSnapshot | null>(null);

  const list = useQuery({
    queryKey: ["snapshots", paperId],
    queryFn: () => api.get<WebSnapshot[]>(`/papers/${paperId}/snapshots`),
  });

  const content = useQuery({
    queryKey: ["snapshot-content", paperId, viewing?.id],
    queryFn: () => api.getText(`/papers/${paperId}/snapshots/${viewing!.id}/content`),
    enabled: viewing !== null,
  });

  const capture = useMutation({
    mutationFn: (targetUrl: string) => api.post<WebSnapshot>(`/papers/${paperId}/snapshots`, { url: targetUrl }),
    onSuccess: (created) => {
      setUrl("");
      queryClient.setQueryData<WebSnapshot[]>(["snapshots", paperId], (old) => [created, ...(old ?? [])]);
      toast.success(t.snapshots.saved);
    },
    onError: (e) =>
      toast.error(
        describeError(t, e, {
          400: t.snapshots.errBlocked,
          409: t.snapshots.errLimit,
          413: t.snapshots.errTooLarge,
          415: t.snapshots.errNotHtml,
          502: t.snapshots.errFetch,
          504: t.snapshots.errTimeout,
        }),
      ),
  });

  const remove = useMutation({
    mutationFn: (snap: WebSnapshot) => api.del(`/papers/${paperId}/snapshots/${snap.id}`),
    onSuccess: (_, snap) => {
      queryClient.setQueryData<WebSnapshot[]>(["snapshots", paperId], (old) => (old ?? []).filter((s) => s.id !== snap.id));
      if (viewing?.id === snap.id) setViewing(null);
      setDeleting(null);
      toast.success(t.snapshots.deleted);
    },
    onError: (e) => toast.error(describeError(t, e)),
  });

  function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    const trimmed = url.trim();
    if (!trimmed) return;
    capture.mutate(trimmed);
  }

  return (
    <div className="space-y-4">
      {canEdit && (
        <form onSubmit={onSubmit} className="space-y-2 rounded-md border p-3">
          <Label htmlFor="snapshot-url">{t.snapshots.urlLabel}</Label>
          <div className="flex gap-2">
            <Input
              id="snapshot-url"
              type="url"
              required
              maxLength={2000}
              placeholder={t.snapshots.urlPlaceholder}
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              disabled={capture.isPending}
            />
            <Button type="submit" size="sm" disabled={capture.isPending || !url.trim()}>
              <Globe className="mr-1.5 h-4 w-4" />
              {capture.isPending ? t.snapshots.saving : t.snapshots.save}
            </Button>
          </div>
          <p className="text-xs text-muted-foreground">{t.snapshots.hint}</p>
        </form>
      )}

      {list.isLoading && <p className="text-sm text-muted-foreground">{t.common.loading}</p>}
      {list.isError && <p className="text-sm text-destructive">{describeError(t, list.error)}</p>}
      {list.isSuccess && list.data.length === 0 && (
        <p className="text-sm text-muted-foreground">{t.snapshots.empty}</p>
      )}

      {list.isSuccess && list.data.length > 0 && (
        <ul className="space-y-2">
          {list.data.map((snap) => {
            const isOpen = viewing?.id === snap.id;
            return (
              <li key={snap.id} className="rounded-md border p-3">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium">{snap.title || snap.final_url}</p>
                    <p className="truncate text-xs text-muted-foreground">{snap.final_url}</p>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {new Date(snap.captured_at).toLocaleString(locale === "ja" ? "ja-JP" : "en-US")} ·{" "}
                      {formatSize(snap.size)}
                    </p>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    <Button
                      type="button"
                      variant={isOpen ? "secondary" : "outline"}
                      size="sm"
                      onClick={() => setViewing(isOpen ? null : snap)}
                    >
                      {isOpen ? <X className="mr-1 h-3.5 w-3.5" /> : <Eye className="mr-1 h-3.5 w-3.5" />}
                      {isOpen ? t.snapshots.close : t.snapshots.view}
                    </Button>
                    {canEdit && (
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        aria-label={t.common.delete}
                        onClick={() => setDeleting(snap)}
                      >
                        <Trash2 className="h-4 w-4 text-muted-foreground" />
                      </Button>
                    )}
                  </div>
                </div>
              </li>
            );
          })}
        </ul>
      )}

      {viewing && (
        <div className="space-y-2 rounded-md border p-3">
          <div className="flex items-center justify-between gap-2">
            <p className="truncate text-xs font-medium">{viewing.title || viewing.final_url}</p>
            <Button type="button" variant="ghost" size="sm" onClick={() => setViewing(null)}>
              <X className="mr-1 h-3.5 w-3.5" />
              {t.snapshots.close}
            </Button>
          </div>
          <p className="text-xs text-muted-foreground">{t.snapshots.sandboxNotice}</p>
          {content.isLoading && <p className="text-sm text-muted-foreground">{t.snapshots.loadingContent}</p>}
          {content.isError && <p className="text-sm text-destructive">{describeError(t, content.error)}</p>}
          {content.isSuccess && (
            <iframe
              sandbox=""
              srcDoc={content.data.text}
              title={viewing.title || viewing.final_url}
              className="h-[55vh] w-full rounded border bg-white"
            />
          )}
        </div>
      )}

      <AlertDialog open={deleting !== null} onOpenChange={(o) => !o && setDeleting(null)}>
        <AlertDialogContent>
          <AlertDialogTitle>{t.snapshots.deleteTitle}</AlertDialogTitle>
          <AlertDialogDescription>{t.snapshots.deleteBody}</AlertDialogDescription>
          <AlertDialogFooter>
            <AlertDialogCancel>{t.common.cancel}</AlertDialogCancel>
            <AlertDialogAction onClick={() => deleting && remove.mutate(deleting)}>{t.common.delete}</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
