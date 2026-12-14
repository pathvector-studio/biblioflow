"use client";

import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpen, Download, Trash2, Upload } from "lucide-react";
import { toast } from "sonner";
import { api, describeError, uploadEpub } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import type { EpubAttachment } from "@/lib/types";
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

export function EpubsTab({ paperId, canEdit }: { paperId: string; canEdit: boolean }) {
  const { t, locale } = useI18n();
  const queryClient = useQueryClient();
  const inputRef = useRef<HTMLInputElement>(null);
  const [selected, setSelected] = useState<File | null>(null);
  const [deleting, setDeleting] = useState<EpubAttachment | null>(null);

  const list = useQuery({
    queryKey: ["epubs", paperId],
    queryFn: () => api.get<EpubAttachment[]>(`/papers/${paperId}/epubs`),
  });

  const upload = useMutation({
    mutationFn: (file: File) => uploadEpub(paperId, file),
    onSuccess: (created) => {
      setSelected(null);
      if (inputRef.current) inputRef.current.value = "";
      queryClient.setQueryData<EpubAttachment[]>(["epubs", paperId], (old) => [created, ...(old ?? [])]);
      toast.success(t.epubs.uploaded);
    },
    onError: (e) =>
      toast.error(
        describeError(t, e, {
          409: t.epubs.errLimit,
          413: t.epubs.errTooLarge,
          422: t.epubs.errInvalid,
        }),
      ),
  });

  const remove = useMutation({
    mutationFn: (item: EpubAttachment) => api.del(`/papers/${paperId}/epubs/${item.id}`),
    onSuccess: (_, item) => {
      queryClient.setQueryData<EpubAttachment[]>(["epubs", paperId], (old) =>
        (old ?? []).filter((x) => x.id !== item.id),
      );
      setDeleting(null);
      toast.success(t.epubs.deleted);
    },
    onError: (e) => toast.error(describeError(t, e)),
  });

  async function onDownload(item: EpubAttachment) {
    try {
      await api.download(`/papers/${paperId}/epubs/${item.id}/download`, undefined, item.filename);
    } catch (e) {
      toast.error(describeError(t, e));
    }
  }

  function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!selected) return;
    upload.mutate(selected);
  }

  return (
    <div className="space-y-4">
      {canEdit && (
        <form onSubmit={onSubmit} className="space-y-2 rounded-md border p-3">
          <Label htmlFor="epub-file">{t.epubs.fileLabel}</Label>
          <div className="flex gap-2">
            <Input
              ref={inputRef}
              id="epub-file"
              type="file"
              accept=".epub,application/epub+zip"
              disabled={upload.isPending}
              onChange={(e) => setSelected(e.target.files?.[0] ?? null)}
            />
            <Button type="submit" size="sm" disabled={upload.isPending || !selected}>
              <Upload className="mr-1.5 h-4 w-4" />
              {upload.isPending ? t.epubs.uploading : t.epubs.upload}
            </Button>
          </div>
          <p className="text-xs text-muted-foreground">{t.epubs.hint}</p>
        </form>
      )}

      {list.isLoading && <p className="text-sm text-muted-foreground">{t.common.loading}</p>}
      {list.isError && <p className="text-sm text-destructive">{describeError(t, list.error)}</p>}
      {list.isSuccess && list.data.length === 0 && (
        <p className="text-sm text-muted-foreground">{t.epubs.empty}</p>
      )}

      {list.isSuccess && list.data.length > 0 && (
        <ul className="space-y-2">
          {list.data.map((item) => (
            <li key={item.id} className="rounded-md border p-3">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <p className="flex items-center gap-1.5 truncate text-sm font-medium">
                    <BookOpen className="h-4 w-4 shrink-0 text-muted-foreground" />
                    <span className="truncate">{item.title || item.filename}</span>
                  </p>
                  {item.authors.length > 0 && (
                    <p className="truncate text-xs text-muted-foreground">{item.authors.join(", ")}</p>
                  )}
                  <p className="mt-1 truncate text-xs text-muted-foreground">
                    {[
                      item.isbn ? `ISBN ${item.isbn}` : null,
                      item.filename,
                      formatSize(item.size),
                      new Date(item.uploaded_at).toLocaleString(locale === "ja" ? "ja-JP" : "en-US"),
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </p>
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  <Button type="button" variant="outline" size="sm" onClick={() => void onDownload(item)}>
                    <Download className="mr-1 h-3.5 w-3.5" />
                    {t.epubs.download}
                  </Button>
                  {canEdit && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      aria-label={t.common.delete}
                      onClick={() => setDeleting(item)}
                    >
                      <Trash2 className="h-4 w-4 text-muted-foreground" />
                    </Button>
                  )}
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}

      <AlertDialog open={deleting !== null} onOpenChange={(o) => !o && setDeleting(null)}>
        <AlertDialogContent>
          <AlertDialogTitle>{t.epubs.deleteTitle}</AlertDialogTitle>
          <AlertDialogDescription>{t.epubs.deleteBody}</AlertDialogDescription>
          <AlertDialogFooter>
            <AlertDialogCancel>{t.common.cancel}</AlertDialogCancel>
            <AlertDialogAction onClick={() => deleting && remove.mutate(deleting)}>{t.common.delete}</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
