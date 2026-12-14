"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { BookmarkPlus, Search, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { api, ApiError, describeError } from "@/lib/api";
import { fmt, useI18n } from "@/lib/i18n";
import { useCollections, useSavedSearches } from "@/lib/queries";
import { useWorkspace } from "@/lib/session";
import type { PaperStatus, SavedSearch } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";

/** ライブラリの絞り込み（URL の値。空文字・null は条件なし） */
export interface LibraryFilters {
  q: string;
  status: string;
  year: string;
  tag: string;
  collection: string | null;
}

function same(s: SavedSearch, f: LibraryFilters): boolean {
  return (
    (s.q ?? "") === f.q.trim() &&
    (s.status ?? "") === f.status &&
    (s.year === null ? "" : String(s.year)) === f.year &&
    (s.tag ?? "") === f.tag &&
    (s.collection_id ?? null) === (f.collection || null)
  );
}

export function hasFilters(f: LibraryFilters): boolean {
  return Boolean(f.q.trim() || f.status || f.year || f.tag || f.collection);
}

export function SavedSearches({
  filters,
  canSave,
  onApply,
}: {
  filters: LibraryFilters;
  /** 今のタブで絞り込みが意味を持つか（重複・ゴミ箱のタブでは保存を出さない） */
  canSave: boolean;
  onApply: (f: LibraryFilters) => void;
}) {
  const { t } = useI18n();
  const { current, canEdit } = useWorkspace();
  const queryClient = useQueryClient();
  const searches = useSavedSearches(current.id);
  const collections = useCollections(current.id);
  const [naming, setNaming] = useState(false);
  const [name, setName] = useState("");
  const [deleting, setDeleting] = useState<SavedSearch | null>(null);

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ["saved-searches", current.id] });

  const save = useMutation({
    mutationFn: () =>
      api.post<SavedSearch>(`/workspaces/${current.id}/saved-searches`, {
        name: name.trim(),
        q: filters.q.trim() || null,
        status: filters.status || null,
        year: filters.year ? Number(filters.year) : null,
        tag: filters.tag || null,
        collection_id: filters.collection || null,
      }),
    onSuccess: () => {
      setNaming(false);
      void invalidate();
      toast.success(t.savedSearches.saved);
    },
    onError: (e) =>
      toast.error(e instanceof ApiError && e.status === 409 ? t.savedSearches.duplicate : describeError(t, e)),
  });

  const remove = useMutation({
    mutationFn: (s: SavedSearch) => api.del(`/workspaces/${current.id}/saved-searches/${s.id}`),
    onSuccess: () => {
      setDeleting(null);
      void invalidate();
    },
    onError: (e) => toast.error(describeError(t, e)),
  });

  function summary(s: SavedSearch): string {
    const parts: string[] = [];
    if (s.q) parts.push(`${t.savedSearches.q}: ${s.q}`);
    if (s.status) parts.push(`${t.library.status}: ${t.status[s.status as PaperStatus]}`);
    if (s.year !== null) parts.push(`${t.library.year}: ${s.year}`);
    if (s.tag) parts.push(`${t.library.tag}: ${s.tag}`);
    if (s.collection_id) {
      const col = collections.data?.find((c) => c.id === s.collection_id);
      parts.push(`${t.savedSearches.collection}: ${col ? col.name : t.savedSearches.collectionGone}`);
    }
    return `${s.name}\n${t.savedSearches.conditions}: ${parts.join(" / ")}`;
  }

  const items = searches.data ?? [];
  const showSave = canEdit && canSave && hasFilters(filters);

  return (
    <section className="w-full space-y-1">
      <div className="flex items-center justify-between">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{t.savedSearches.title}</h2>
        {showSave && (
          <Button
            variant="ghost"
            size="icon"
            aria-label={t.savedSearches.save}
            title={t.savedSearches.save}
            onClick={() => {
              setName("");
              setNaming(true);
            }}
          >
            <BookmarkPlus className="h-4 w-4" />
          </Button>
        )}
      </div>
      {searches.isError && <p className="text-xs text-destructive">{describeError(t, searches.error)}</p>}
      {searches.isSuccess && items.length === 0 && (
        <p className="px-2 text-xs text-muted-foreground">{t.savedSearches.empty}</p>
      )}
      {items.map((s) => {
        const active = canSave && same(s, filters);
        return (
          <div key={s.id} className={cn("group flex items-center rounded-md hover:bg-accent", active && "bg-accent")}>
            <button
              type="button"
              onClick={() =>
                onApply({
                  q: s.q ?? "",
                  status: s.status ?? "",
                  year: s.year === null ? "" : String(s.year),
                  tag: s.tag ?? "",
                  collection: s.collection_id,
                })
              }
              aria-current={active ? "true" : undefined}
              className={cn(
                "flex min-w-0 flex-1 items-center gap-1.5 px-2 py-1 text-left text-sm",
                active && "font-medium",
              )}
              title={summary(s)}
            >
              <Search className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
              <span className="truncate">{s.name}</span>
            </button>
            {canEdit && (
              <span className="flex opacity-0 focus-within:opacity-100 group-hover:opacity-100 max-md:opacity-100">
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-6 w-6"
                  aria-label={t.common.delete}
                  title={t.common.delete}
                  onClick={() => setDeleting(s)}
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </Button>
              </span>
            )}
          </div>
        );
      })}

      <Dialog open={naming} onOpenChange={setNaming}>
        <DialogContent closeLabel={t.common.close}>
          <DialogHeader>
            <DialogTitle>{t.savedSearches.save}</DialogTitle>
          </DialogHeader>
          <form
            className="grid gap-3"
            onSubmit={(e) => {
              e.preventDefault();
              if (name.trim()) save.mutate();
            }}
          >
            <Input
              autoFocus
              aria-label={t.savedSearches.name}
              placeholder={t.savedSearches.name}
              maxLength={100}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setNaming(false)}>
                {t.common.cancel}
              </Button>
              <Button type="submit" disabled={!name.trim() || save.isPending}>
                {t.common.save}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <AlertDialog open={deleting !== null} onOpenChange={(o) => !o && setDeleting(null)}>
        <AlertDialogContent>
          <AlertDialogTitle>{fmt(t.savedSearches.deleteTitle, { name: deleting?.name ?? "" })}</AlertDialogTitle>
          <AlertDialogDescription>{t.savedSearches.deleteBody}</AlertDialogDescription>
          <AlertDialogFooter>
            <AlertDialogCancel>{t.common.cancel}</AlertDialogCancel>
            <AlertDialogAction onClick={() => deleting && remove.mutate(deleting)}>{t.common.delete}</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}
