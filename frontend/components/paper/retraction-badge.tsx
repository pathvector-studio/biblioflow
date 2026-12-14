"use client";

import { AlertTriangle } from "lucide-react";
import { useI18n } from "@/lib/i18n";
import type { RetractionNoticeKind, RetractionStatus } from "@/lib/types";
import { cn } from "@/lib/utils";

const STYLES: Record<RetractionNoticeKind, string> = {
  retracted: "border-red-500/40 bg-red-500/15 text-red-700 dark:text-red-300",
  concern: "border-amber-500/40 bg-amber-500/15 text-amber-800 dark:text-amber-300",
  corrected: "border-blue-500/40 bg-blue-500/15 text-blue-700 dark:text-blue-300",
};

export function isRetractionWarning(status: RetractionStatus | null | undefined): status is RetractionNoticeKind {
  return status === "retracted" || status === "concern" || status === "corrected";
}

export function RetractionBadge({
  status,
  dismissed = false,
  className,
}: {
  status: RetractionStatus | null | undefined;
  dismissed?: boolean;
  className?: string;
}) {
  const { t } = useI18n();
  if (dismissed || !isRetractionWarning(status)) return null;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium",
        STYLES[status],
        className,
      )}
    >
      <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
      {t.retraction.badge[status]}
    </span>
  );
}
