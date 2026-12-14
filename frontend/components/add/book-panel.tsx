"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ApiError, api, describeError } from "@/lib/api";
import { authorsToText, textToAuthors } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { useWorkspace } from "@/lib/session";
import { PAPER_STATUSES, type BookLookupResult, type BookLookupStatus, type PaperDetail, type PaperStatus } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";

export function BookPanel() {
  const { t } = useI18n();
  const { current } = useWorkspace();
  const queryClient = useQueryClient();
  const [isbn, setIsbn] = useState("");
  const [title, setTitle] = useState("");
  const [authors, setAuthors] = useState("");
  const [year, setYear] = useState("");
  const [publisher, setPublisher] = useState("");
  const [status, setStatus] = useState<PaperStatus>("unread");
  const [message, setMessage] = useState<string | null>(null);
  const [existingId, setExistingId] = useState<string | null>(null);
  const [createdId, setCreatedId] = useState<string | null>(null);

  const lookupStatus = useQuery({
    queryKey: ["book-lookup-status"],
    queryFn: () => api.get<BookLookupStatus>("/books/lookup/status"),
  });
  const enabled = lookupStatus.data?.enabled === true;

  const lookup = useMutation({
    mutationFn: (value: string) => api.post<BookLookupResult>("/books/lookup", { isbn: value }),
    onSuccess: (r) => {
      if (r.outcome === "found" && r.book) {
        // 取得できた項目だけを埋める（入力済みの欄は、取得できなかった項目では消さない）
        setTitle(r.book.title);
        if (r.book.authors.length > 0) setAuthors(authorsToText(r.book.authors));
        if (r.book.year !== null) setYear(String(r.book.year));
        if (r.book.publisher) setPublisher(r.book.publisher);
        setMessage(t.book.fetched);
      } else if (r.outcome === "not_found") {
        setMessage(t.book.notFound);
      } else {
        setMessage(t.book.failed);
      }
    },
    onError: (e) => toast.error(describeError(t, e)),
  });

  const create = useMutation({
    mutationFn: () =>
      api.post<PaperDetail>("/books", {
        isbn: isbn.trim(),
        title: title.trim(),
        authors: textToAuthors(authors),
        year: year ? Number(year) : null,
        publisher: publisher.trim() || null,
        status,
        tags: [],
        workspace_id: current.id,
      }),
    onSuccess: (paper) => {
      setExistingId(null);
      setCreatedId(paper.id);
      toast.success(t.book.registered);
      void queryClient.invalidateQueries({ queryKey: ["papers"] });
    },
    onError: (e) => {
      if (e instanceof ApiError && e.status === 409) {
        const inTrash = e.detail === "paper_in_trash";
        // 書籍がゴミ箱にあるときは開けない（404）ので、リンクは出さない
        setExistingId(inTrash ? null : e.paperId);
        toast.error(inTrash ? t.errors.inTrash : t.book.exists);
        return;
      }
      toast.error(describeError(t, e));
    },
  });

  return (
    <section className="space-y-3">
      <h2 className="text-base font-semibold">{t.book.title}</h2>
      {lookupStatus.data && !enabled && <p className="text-sm text-muted-foreground">{t.book.disabledNote}</p>}
      <form
        className="space-y-3 rounded-md border p-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (isbn.trim() && title.trim()) create.mutate();
        }}
      >
        <div className="space-y-1.5">
          <Label htmlFor="bk-isbn">{t.book.isbn}</Label>
          <div className="flex gap-2">
            <Input
              id="bk-isbn"
              required
              maxLength={32}
              placeholder={t.book.isbnPlaceholder}
              value={isbn}
              onChange={(e) => {
                setIsbn(e.target.value);
                setCreatedId(null);
                setExistingId(null);
              }}
            />
            {enabled && (
              <Button
                type="button"
                variant="outline"
                disabled={lookup.isPending || !isbn.trim()}
                onClick={() => {
                  setMessage(null);
                  lookup.mutate(isbn.trim());
                }}
              >
                {lookup.isPending ? t.book.fetching : t.book.fetch}
              </Button>
            )}
          </div>
          {message && <p className="text-xs text-muted-foreground">{message}</p>}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="bk-title">{t.paper.title}</Label>
          <Input id="bk-title" required maxLength={1000} value={title} onChange={(e) => setTitle(e.target.value)} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="bk-authors">{t.paper.authors}</Label>
          <Textarea id="bk-authors" placeholder={t.paper.authorsHint} value={authors} onChange={(e) => setAuthors(e.target.value)} />
        </div>
        <div className="flex gap-3">
          <div className="space-y-1.5">
            <Label htmlFor="bk-year">{t.paper.year}</Label>
            <Input
              id="bk-year"
              type="number"
              min={1}
              max={9999}
              className="w-28"
              value={year}
              onChange={(e) => setYear(e.target.value)}
            />
          </div>
          <div className="min-w-0 flex-1 space-y-1.5">
            <Label htmlFor="bk-publisher">{t.book.publisher}</Label>
            <Input id="bk-publisher" maxLength={500} value={publisher} onChange={(e) => setPublisher(e.target.value)} />
          </div>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="bk-status">{t.paper.status}</Label>
          <Select id="bk-status" className="w-40" value={status} onChange={(e) => setStatus(e.target.value as PaperStatus)}>
            {PAPER_STATUSES.map((s) => (
              <option key={s} value={s}>
                {t.status[s]}
              </option>
            ))}
          </Select>
        </div>
        {existingId && (
          <Link href={`/papers/${existingId}`} className="block text-sm text-primary hover:underline">
            {t.book.openExisting}
          </Link>
        )}
        {createdId ? (
          <Link href={`/papers/${createdId}`} className="text-sm text-primary hover:underline">
            {t.add.openPaper}
          </Link>
        ) : (
          <Button type="submit" disabled={create.isPending || !isbn.trim() || !title.trim()}>
            {t.book.add}
          </Button>
        )}
      </form>
    </section>
  );
}
