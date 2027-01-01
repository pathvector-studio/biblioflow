"use client";

import { useRef, useState } from "react";
import Link from "next/link";
import { BookOpenCheck, Upload } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api, describeError, describeUploadError, uploadPdf } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { useOpenAccessStatus } from "@/lib/queries";
import type { OpenAccessResult, PaperDetail } from "@/lib/types";
import { cn } from "@/lib/utils";

/** PDF のない論文（Wishlist など）にファイルを紐付ける */
export function UploadBox({
  paper,
  canEdit,
  onUploaded,
}: {
  paper: PaperDetail;
  canEdit: boolean;
  onUploaded: (p: PaperDetail) => void;
}) {
  const { t } = useI18n();
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [progress, setProgress] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [errorHref, setErrorHref] = useState<string | null>(null);
  const [oaBusy, setOaBusy] = useState(false);
  const [oaMessage, setOaMessage] = useState<string | null>(null);
  const oaStatus = useOpenAccessStatus(canEdit && !!paper.doi);
  const showOa = canEdit && !!paper.doi && oaStatus.data?.enabled === true;

  async function fetchOpenAccess() {
    setError(null);
    setErrorHref(null);
    setOaMessage(null);
    setOaBusy(true);
    try {
      const r = await api.post<OpenAccessResult>(`/papers/${paper.id}/open-access-pdf`);
      if (r.outcome === "attached" && r.paper) onUploaded(r.paper);
      else setOaMessage(t.reader.oaReasons[r.reason ?? "download_failed"]);
    } catch (e) {
      setError(describeError(t, e, { 409: t.add.duplicate }));
    } finally {
      setOaBusy(false);
    }
  }

  async function upload(file: File | undefined) {
    if (!file) return;
    setError(null);
    setErrorHref(null);
    setProgress(0);
    try {
      onUploaded(await uploadPdf(file, { workspaceId: paper.workspace_id, paperId: paper.id }, setProgress));
    } catch (e) {
      const { message, href } = describeUploadError(t, e, paper.id);
      setError(message);
      setErrorHref(href);
    } finally {
      setProgress(null);
    }
  }

  if (!canEdit) return <p className="p-6 text-sm text-muted-foreground">{t.reader.noPdf}</p>;

  return (
    <div className="p-4">
      <p className="mb-3 text-sm text-muted-foreground">{t.reader.noPdf}</p>
      <div
        role="button"
        tabIndex={0}
        onClick={() => input.current?.click()}
        onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && input.current?.click()}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          void upload(e.dataTransfer.files[0]);
        }}
        className={cn(
          "flex cursor-pointer flex-col items-center gap-2 rounded-lg border-2 border-dashed p-8 text-center text-sm text-muted-foreground hover:bg-accent/50",
          dragging && "border-primary bg-accent",
        )}
      >
        <Upload className="h-6 w-6" />
        <span>{t.reader.uploadPdf}</span>
        <input
          ref={input}
          type="file"
          accept="application/pdf,.pdf"
          hidden
          onChange={(e) => {
            void upload(e.target.files?.[0]);
            e.target.value = "";
          }}
        />
      </div>
      {progress !== null && (
        <div className="mt-3 h-1.5 overflow-hidden rounded bg-muted">
          <div className="h-full bg-primary transition-all" style={{ width: `${Math.round(progress * 100)}%` }} />
        </div>
      )}
      {showOa && (
        <div className="mt-4 space-y-2">
          <Button variant="outline" size="sm" onClick={() => void fetchOpenAccess()} disabled={oaBusy || progress !== null}>
            <BookOpenCheck className="mr-2 h-4 w-4" />
            {oaBusy ? t.reader.oaFetching : t.reader.oaFetch}
          </Button>
          <p className="text-xs text-muted-foreground">{t.reader.oaHint}</p>
          {oaMessage && (
            <p role="status" className="text-sm text-muted-foreground">
              {oaMessage}
            </p>
          )}
        </div>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-destructive">
          {error}{" "}
          {errorHref && (
            <Link href={errorHref} className="text-primary hover:underline">
              {errorHref.startsWith("/library") ? t.add.openTrash : t.add.openExisting}
            </Link>
          )}
        </p>
      )}
    </div>
  );
}
