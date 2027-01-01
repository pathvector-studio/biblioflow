"use client";

import Link from "next/link";
import { AlertCircle, ArrowLeft, RotateCcw } from "lucide-react";
import { useI18n } from "@/lib/i18n";
import type { Dict } from "@/lib/i18n/ja";
import { Button } from "@/components/ui/button";

/** pdf.js のエラー種別から利用者向けの案内文を選ぶ */
export function describePdfLoadError(t: Dict, error: unknown): string {
  if (error && typeof error === "object") {
    const name = "name" in error && typeof error.name === "string" ? error.name : "";
    const status = "status" in error && typeof error.status === "number" ? error.status : null;
    if (name === "InvalidPDFException" || name === "FormatError") {
      return t.reader.pdfFailedCorrupt;
    }
    if (name === "MissingPDFException" || name === "UnexpectedResponseException" || (status !== null && status >= 400)) {
      return t.reader.pdfFailedFetch;
    }
  }
  return t.reader.pdfFailedHint;
}

export interface PdfLoadErrorProps {
  error?: unknown;
  title?: string;
  hint?: string;
  onRetry?: () => void;
  backHref?: string;
}

/** PDF または論文の読み込みに失敗したときのフォールバック表示（再試行・一覧へ戻る導線つき） */
export function PdfLoadError({ error, title, hint, onRetry, backHref = "/library" }: PdfLoadErrorProps) {
  const { t } = useI18n();
  const heading = title ?? t.reader.pdfFailed;
  const detail = hint ?? (title ? null : describePdfLoadError(t, error));

  return (
    <div role="alert" className="flex h-full min-h-[240px] flex-col items-center justify-center gap-3 p-6 text-center text-sm">
      <AlertCircle className="h-6 w-6 text-destructive" aria-hidden />
      <p className="font-medium text-destructive">{heading}</p>
      {detail && <p className="max-w-md text-muted-foreground">{detail}</p>}
      <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
        {onRetry && (
          <Button type="button" variant="outline" size="sm" onClick={onRetry}>
            <RotateCcw className="h-3.5 w-3.5" aria-hidden />
            {t.common.retry}
          </Button>
        )}
        <Button asChild variant="ghost" size="sm">
          <Link href={backHref}>
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden />
            {t.reader.backToLibrary}
          </Link>
        </Button>
      </div>
    </div>
  );
}
