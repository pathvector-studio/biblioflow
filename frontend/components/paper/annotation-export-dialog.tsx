"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, describeError } from "@/lib/api";
import { fmt, useI18n } from "@/lib/i18n";
import type { AnnotationExportPreview } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";

/** PATCH /papers/{id} と同じノートの上限 */
const MAX_NOTES_CHARS = 500_000;

/**
 * 注釈をページ順に整えた Markdown をサーバーで作ってプレビューし、確定したらノートの末尾に足す。
 * 足すのはノートタブの入力中の内容に対して行う（`onConfirm`）。サーバーで足すと、ノートタブの次の自動保存が
 * 古い内容で上書きしてしまうため。
 */
export function AnnotationExportDialog({
  paperId,
  open,
  notesLength,
  hasOthers,
  onClose,
  onConfirm,
}: {
  paperId: string;
  open: boolean;
  /** 今のノートの文字数（上限の確認用） */
  notesLength: number;
  /** ほかの人の注釈があるか（「自分の注釈だけ」を出す） */
  hasOthers: boolean;
  onClose: () => void;
  onConfirm: (markdown: string) => void;
}) {
  const { t, locale } = useI18n();
  const [mineOnly, setMineOnly] = useState(false);
  const author = hasOthers && mineOnly ? "me" : "all";
  const preview = useQuery({
    queryKey: ["annotation-export", paperId, author, locale],
    queryFn: () =>
      api.get<AnnotationExportPreview>(`/papers/${paperId}/annotations/export`, { author, lang: locale }),
    enabled: open,
    gcTime: 0,
  });
  const data = preview.data;
  const tooLong = data !== undefined && notesLength + 2 + data.length > MAX_NOTES_CHARS;
  const canConfirm = data !== undefined && data.count > 0 && !tooLong;

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent closeLabel={t.common.close} className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>{t.reader.exportTitle}</DialogTitle>
        </DialogHeader>
        <p className="text-sm text-muted-foreground">{t.reader.exportDescription}</p>
        {hasOthers && (
          <label className="flex items-center gap-1.5 text-sm">
            <input type="checkbox" checked={mineOnly} onChange={(e) => setMineOnly(e.target.checked)} />
            {t.reader.exportMineOnly}
          </label>
        )}
        {preview.isPending ? (
          <p className="text-sm text-muted-foreground">{t.common.loading}</p>
        ) : preview.isError ? (
          <p role="alert" className="text-sm text-destructive">
            {describeError(t, preview.error)}
          </p>
        ) : data && data.count === 0 ? (
          <p className="text-sm text-muted-foreground">{t.reader.exportEmpty}</p>
        ) : data ? (
          <>
            <p className="text-xs text-muted-foreground">{fmt(t.reader.exportCount, { count: data.count })}</p>
            <pre
              aria-label={t.reader.exportPreview}
              className="max-h-[50vh] overflow-auto whitespace-pre-wrap rounded-md border bg-muted/40 p-3 font-mono text-xs"
            >
              {data.markdown}
            </pre>
            {data.already_in_notes && <p className="text-sm text-amber-700 dark:text-amber-400">{t.reader.exportAlready}</p>}
            {tooLong && (
              <p role="alert" className="text-sm text-destructive">
                {t.reader.exportTooLong}
              </p>
            )}
          </>
        ) : null}
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            {t.common.cancel}
          </Button>
          <Button disabled={!canConfirm} onClick={() => data && onConfirm(data.markdown)}>
            {t.reader.exportConfirm}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
