"use client";

import Link from "next/link";
import { Plus } from "lucide-react";
import { useI18n } from "@/lib/i18n";
import { Button } from "@/components/ui/button";

/** First-run guide shown when the workspace has no papers at all (no filters applied). */
export function LibraryEmptyStart({ canEdit }: { canEdit: boolean }) {
  const { t } = useI18n();
  const s = t.library.start;
  if (!canEdit) {
    return (
      <div className="mx-auto max-w-md space-y-1 text-left">
        <p className="font-medium text-foreground">{s.title}</p>
        <p>{s.viewerBody}</p>
      </div>
    );
  }
  return (
    <div className="mx-auto max-w-md space-y-3 text-left">
      <p className="font-medium text-foreground">{s.title}</p>
      <p>{s.intro}</p>
      <ul className="list-disc space-y-1 pl-5">
        <li>{s.upload}</li>
        <li>{s.wishlist}</li>
        <li>{s.importFile}</li>
        <li>
          {s.extension}{" "}
          <Link href="/settings" className="text-primary hover:underline">
            {s.openSettings}
          </Link>
        </li>
      </ul>
      <Button asChild size="sm">
        <Link href="/add">
          <Plus className="h-3.5 w-3.5" aria-hidden />
          {s.addFirst}
        </Link>
      </Button>
      <p className="text-xs">{s.next}</p>
    </div>
  );
}
