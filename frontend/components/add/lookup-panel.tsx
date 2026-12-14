"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, describeError } from "@/lib/api";
import { formatAuthors, textToAuthors } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { useWorkspace } from "@/lib/session";
import { ITEM_TYPES, type LookupItem, type LookupResult, type PaperDetail, type PaperItemType } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { ItemTypeBadge } from "@/components/paper/item-type-badge";

export function LookupPanel() {
  const { t } = useI18n();
  const { current } = useWorkspace();
  const queryClient = useQueryClient();
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<LookupResult | null>(null);
  const [registered, setRegistered] = useState<Record<string, string>>({});
  const [manual, setManual] = useState(false);
  const [title, setTitle] = useState("");
  const [authors, setAuthors] = useState("");
  const [year, setYear] = useState("");
  const [itemType, setItemType] = useState<PaperItemType>("paper");
  const [venue, setVenue] = useState("");

  const lookup = useMutation({
    mutationFn: (q: string) => api.get<LookupResult>("/papers/lookup", { query: q }),
    onSuccess: (r) => {
      setResult(r);
      if (r.results.length === 0) setManual(true);
    },
    onError: (e) => toast.error(describeError(t, e, { 502: t.add.upstreamError })),
  });

  const register = useMutation({
    mutationFn: async ({ item, key }: { item?: LookupItem; key: string }) => {
      const base = { workspace_id: current.id };
      const body =
        item && item.identifier_type !== "internal"
          ? { ...base, identifier: item.identifier }
          : item
            ? {
                ...base,
                title: item.title,
                authors: item.authors,
                year: item.year,
                venue: item.venue,
                item_type: item.item_type ?? "paper",
              }
            : {
                ...base,
                title: title.trim(),
                authors: textToAuthors(authors),
                year: year ? Number(year) : null,
                venue: venue.trim() || null,
                item_type: itemType,
              };
      const paper = await api.post<PaperDetail>("/papers/metadata-only", body);
      return { key, paper };
    },
    onSuccess: ({ key, paper }) => {
      setRegistered((r) => ({ ...r, [key]: paper.id }));
      toast.success(t.add.registered);
      void queryClient.invalidateQueries({ queryKey: ["papers"] });
    },
    onError: (e) => toast.error(describeError(t, e, { 409: t.add.alreadyRegistered, 502: t.add.upstreamError })),
  });

  return (
    <section className="space-y-3">
      <h2 className="text-base font-semibold">{t.add.lookupTitle}</h2>
      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (query.trim()) lookup.mutate(query.trim());
        }}
      >
        <Input
          aria-label={t.add.lookupTitle}
          placeholder={t.add.lookupPlaceholder}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <Button type="submit" disabled={lookup.isPending || !query.trim()}>
          {t.add.search}
        </Button>
      </form>

      {result && result.results.length === 0 && <p className="text-sm text-muted-foreground">{t.add.noCandidates}</p>}
      <ul className="space-y-2">
        {result?.results.map((item) => {
          const paperId = registered[item.identifier];
          return (
            <li key={item.identifier} className="rounded-md border p-3 text-sm">
              <p className="font-medium">
                {item.title}
                <ItemTypeBadge type={item.item_type} className="ml-1.5 align-middle" />
              </p>
              <p className="text-xs text-muted-foreground">{formatAuthors(item.authors, 5)}</p>
              <p className="text-xs text-muted-foreground">
                {[item.year, item.venue, item.identifier_type !== "internal" ? item.identifier : null]
                  .filter(Boolean)
                  .join(" · ")}
              </p>
              <div className="mt-2">
                {paperId ? (
                  <Link href={`/papers/${paperId}`} className="text-primary hover:underline">
                    {t.add.openPaper}
                  </Link>
                ) : (
                  <Button size="sm" disabled={register.isPending} onClick={() => register.mutate({ item, key: item.identifier })}>
                    {t.add.registerWishlist}
                  </Button>
                )}
              </div>
            </li>
          );
        })}
      </ul>

      <button type="button" className="text-sm text-primary hover:underline" onClick={() => setManual((m) => !m)}>
        {t.add.manualToggle}
      </button>
      {manual && (
        <form
          className="space-y-3 rounded-md border p-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (title.trim()) register.mutate({ key: "manual" });
          }}
        >
          <div className="space-y-1.5">
            <Label htmlFor="m-title">{t.paper.title}</Label>
            <Input id="m-title" required maxLength={1000} value={title} onChange={(e) => setTitle(e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="m-authors">{t.paper.authors}</Label>
            <Textarea
              id="m-authors"
              placeholder={t.paper.authorsHint}
              value={authors}
              onChange={(e) => setAuthors(e.target.value)}
            />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1.5">
              <Label htmlFor="m-year">{t.paper.year}</Label>
              <Input
                id="m-year"
                type="number"
                min={1}
                max={9999}
                value={year}
                onChange={(e) => setYear(e.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="m-item-type">{t.paper.itemType}</Label>
              <Select
                id="m-item-type"
                className="w-full"
                value={itemType}
                onChange={(e) => setItemType(e.target.value as PaperItemType)}
              >
                {ITEM_TYPES.map((it) => (
                  <option key={it} value={it}>
                    {t.itemTypes[it]}
                  </option>
                ))}
              </Select>
            </div>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="m-venue">
              {itemType === "chapter"
                ? t.paper.venueBook
                : itemType === "phdthesis" || itemType === "mastersthesis"
                  ? t.paper.venueSchool
                  : t.paper.venue}
            </Label>
            <Input id="m-venue" maxLength={500} value={venue} onChange={(e) => setVenue(e.target.value)} />
          </div>
          {registered.manual ? (
            <Link href={`/papers/${registered.manual}`} className="text-sm text-primary hover:underline">
              {t.add.openPaper}
            </Link>
          ) : (
            <Button type="submit" disabled={register.isPending || !title.trim()}>
              {t.add.registerWishlist}
            </Button>
          )}
        </form>
      )}
    </section>
  );
}
