"use client";

import { Book, BookOpen, GraduationCap } from "lucide-react";
import { useI18n } from "@/lib/i18n";
import type { ItemType } from "@/lib/types";
import { cn } from "@/lib/utils";

type SpecialItemType = Exclude<ItemType, "paper">;

const STYLES: Record<SpecialItemType, string> = {
  book: "border-amber-500/40 bg-amber-500/15 text-amber-700 dark:text-amber-300",
  chapter: "border-indigo-500/40 bg-indigo-500/15 text-indigo-700 dark:text-indigo-300",
  phdthesis: "border-emerald-500/40 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300",
  mastersthesis: "border-teal-500/40 bg-teal-500/15 text-teal-700 dark:text-teal-300",
};

function isSpecialItemType(type: ItemType | null | undefined): type is SpecialItemType {
  return type === "book" || type === "chapter" || type === "phdthesis" || type === "mastersthesis";
}

export function ItemTypeBadge({ type, className }: { type: ItemType | null | undefined; className?: string }) {
  const { t } = useI18n();
  if (!isSpecialItemType(type)) return null;
  const Icon = type === "book" ? Book : type === "chapter" ? BookOpen : GraduationCap;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium",
        STYLES[type],
        className,
      )}
    >
      <Icon className="h-3 w-3 shrink-0" aria-hidden="true" />
      {t.itemTypes[type]}
    </span>
  );
}
