"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import { toast } from "sonner";
import type { ScaledPosition } from "react-pdf-highlighter-extended";
import { api, describeError } from "@/lib/api";
import { formatAuthors } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { useMe, useWorkspaceRole } from "@/lib/session";
import { cn } from "@/lib/utils";
import type { RegionCapture } from "@/lib/ai/crop";
import type { Annotation, AnnotationDraft, ChatStatus, Citation, PaperChunks, PaperDetail } from "@/lib/types";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { AnnotationEditDialog } from "@/components/paper/annotation-edit-dialog";
import { AnnotationExportDialog } from "@/components/paper/annotation-export-dialog";
import { AiTab, type ExplainRequest } from "@/components/paper/ai-tab";
import { AnnotationsTab } from "@/components/paper/annotations-tab";
import { BibliographyTab } from "@/components/paper/bibliography-tab";
import { EpubsTab } from "@/components/paper/epubs-tab";
import { ItemTypeBadge } from "@/components/paper/item-type-badge";
import { NotesTab, type NoteAppend } from "@/components/paper/notes-tab";
import { PdfLoadError } from "@/components/paper/pdf-load-error";
import { RelatedTab } from "@/components/paper/related-tab";
import { RetractionBadge } from "@/components/paper/retraction-badge";
import { SnapshotsTab } from "@/components/paper/snapshots-tab";
import { UploadBox } from "@/components/paper/upload-box";
import type { CitationRequest } from "@/components/paper/pdf-pane";

// pdf.js はブラウザ専用のため SSR では読み込まない
const PdfPane = dynamic(() => import("@/components/paper/pdf-pane").then((m) => m.PdfPane), {
  ssr: false,
  loading: () => null,
});

export function PaperView({ paperId }: { paperId: string }) {
  const { t } = useI18n();
  const me = useMe();
  const queryClient = useQueryClient();

  const paper = useQuery({ queryKey: ["paper", paperId], queryFn: () => api.get<PaperDetail>(`/papers/${paperId}`) });
  // 権限は論文のワークスペースで決める（ヘッダーで選んでいるワークスペースではない）
  const { canEdit, isOwner } = useWorkspaceRole(paper.data?.workspace_id);
  const annotations = useQuery({
    queryKey: ["annotations", paperId],
    // 論文の取得を待たずに並行して取りに行く（PDF がない論文でも空配列が返るだけ）
    queryFn: () => api.get<Annotation[]>(`/papers/${paperId}/annotations`),
  });

  const [split, setSplit] = useState(58);
  const [focus, setFocus] = useState<{ id: string; nonce: number } | null>(null);
  const [citation, setCitation] = useState<CitationRequest | null>(null);
  const [tab, setTab] = useState("notes");
  // 狭い画面（md 未満）では PDF と右ペインを切り替えて片方だけを出す。null は「既定」（PDF があれば PDF）
  const [mobilePane, setMobilePane] = useState<"pdf" | "side" | null>(null);
  const [editing, setEditing] = useState<Annotation | null>(null);
  const [deleting, setDeleting] = useState<Annotation | null>(null);
  const container = useRef<HTMLDivElement>(null);

  // AI で解説は、チャットが有効でモデルが画像に対応しているときだけ出す（AI タブと同じ問い合わせを共有する）
  const chatStatus = useQuery({
    queryKey: ["chat-status"],
    queryFn: () => api.get<ChatStatus>("/chat/status"),
    retry: false,
    staleTime: 30_000,
  });
  const explainEnabled = chatStatus.data?.enabled === true && chatStatus.data.vision_available;
  // 選んだ文章の翻訳はチャットが有効なら出す（画像対応は要らない）。無効のときは admin にだけ手順を案内する
  const translateEnabled = chatStatus.data?.enabled === true;
  const aiSetupHint = chatStatus.isSuccess && !chatStatus.data.enabled && me.data?.user.is_admin === true;
  const [noteAppend, setNoteAppend] = useState<NoteAppend | null>(null);
  const onAddToNote = useCallback(
    (markdown: string) => {
      setNoteAppend({ markdown, nonce: Date.now() });
      toast.success(t.translate.addedToNote);
    },
    [t],
  );
  const [exporting, setExporting] = useState(false);
  const onExportConfirm = useCallback(
    (markdown: string) => {
      // ノートタブの入力中の内容の末尾に足して保存する（翻訳の「ノートに追加」と同じ経路）
      setNoteAppend({ markdown, nonce: Date.now() });
      setExporting(false);
      setTab("notes");
      setMobilePane("side");
      toast.success(t.reader.exportAdded);
    },
    [t],
  );
  const [explainRequest, setExplainRequest] = useState<ExplainRequest | null>(null);
  const onExplain = useCallback((capture: RegionCapture, question: string) => {
    setTab("ai");
    setMobilePane("side");
    setExplainRequest({ capture, question, nonce: Date.now() });
  }, []);

  // 別の画面（AI 画面の引用）から `?page=4&hl=<chunk_id>` で開かれたら、そのページへ移ってハイライトする
  const searchParams = useSearchParams();
  const wantPage = Number(searchParams.get("page"));
  const wantChunk = searchParams.get("hl");
  const hasPdf = paper.data?.has_pdf === true;
  const jumped = useRef<string | null>(null);
  useEffect(() => {
    if (!hasPdf || !Number.isInteger(wantPage) || wantPage < 1) return;
    const marker = `${paperId}:${wantPage}:${wantChunk ?? ""}`;
    if (jumped.current === marker) return;
    jumped.current = marker;
    let cancelled = false;
    void (async () => {
      let bboxes: Citation["bboxes"] = [];
      if (wantChunk) {
        try {
          const r = await api.get<PaperChunks>(`/papers/${paperId}/chunks`, { page_from: wantPage, page_to: wantPage });
          bboxes = r.chunks.find((c) => c.id === wantChunk)?.bboxes ?? [];
        } catch {
          // チャンクが取れなくてもページには移る
        }
      }
      if (!cancelled) setCitation({ pageNumber: wantPage, bboxes, nonce: Date.now() });
    })();
    return () => {
      cancelled = true;
      // 開発時の StrictMode の再実行で、取り消した分をやり直せるようにする
      if (jumped.current === marker) jumped.current = null;
    };
  }, [hasPdf, paperId, wantPage, wantChunk]);

  const key = ["annotations", paperId];
  const replace = (a: Annotation) =>
    queryClient.setQueryData<Annotation[]>(key, (old) => (old ?? []).map((x) => (x.id === a.id ? a : x)));

  const create = useMutation({
    mutationFn: (d: AnnotationDraft) => api.post<Annotation>(`/papers/${paperId}/annotations`, d),
    onSuccess: (a) => queryClient.setQueryData<Annotation[]>(key, (old) => [...(old ?? []), a]),
    onError: (e) => toast.error(describeError(t, e)),
  });
  const update = useMutation({
    mutationFn: ({ id, patch }: { id: string; patch: Record<string, unknown> }) =>
      api.patch<Annotation>(`/annotations/${id}`, patch),
    onSuccess: (a) => {
      replace(a);
      setEditing(null);
    },
    onError: (e) => toast.error(describeError(t, e)),
  });
  const remove = useMutation({
    mutationFn: (a: Annotation) => api.del(`/annotations/${a.id}`),
    onSuccess: (_, a) => queryClient.setQueryData<Annotation[]>(key, (old) => (old ?? []).filter((x) => x.id !== a.id)),
    onError: (e) => toast.error(describeError(t, e)),
  });

  // 以下は PdfPane のハイライト用 React ルートに渡るので、参照が変わらないようにしておく
  const { mutate: createAnnotation } = create;
  const { mutate: updateAnnotation } = update;
  const onMove = useCallback(
    (a: Annotation, position: ScaledPosition) => updateAnnotation({ id: a.id, patch: { position } }),
    [updateAnnotation],
  );
  const onEdit = useCallback((a: Annotation) => setEditing(a), []);
  const onDelete = useCallback((a: Annotation) => setDeleting(a), []);
  const onCite = useCallback((c: Citation) => {
    setMobilePane("pdf");
    setCitation({ pageNumber: c.page_number, bboxes: c.bboxes, nonce: Date.now() });
  }, []);
  const onCreate = useCallback((d: AnnotationDraft) => createAnnotation(d), [createAnnotation]);

  function onDividerPointerDown(e: React.PointerEvent<HTMLDivElement>) {
    e.currentTarget.setPointerCapture(e.pointerId);
  }
  function onDividerPointerMove(e: React.PointerEvent<HTMLDivElement>) {
    if (!e.currentTarget.hasPointerCapture(e.pointerId) || !container.current) return;
    const rect = container.current.getBoundingClientRect();
    setSplit(Math.min(75, Math.max(25, ((e.clientX - rect.left) / rect.width) * 100)));
  }

  if (paper.isError) {
    return <PdfLoadError title={describeError(t, paper.error)} onRetry={() => void paper.refetch()} />;
  }
  if (!paper.data) return <p className="p-6 text-sm text-muted-foreground">{t.common.loading}</p>;
  const p = paper.data;
  const pane = mobilePane ?? (p.has_pdf ? "pdf" : "side");

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-3 border-b px-3 py-1.5">
        <Link href="/library" className="text-muted-foreground hover:text-foreground" aria-label={t.nav.library}>
          <ArrowLeft className="h-4 w-4" />
        </Link>
        <div className="min-w-0 max-md:flex-1">
          <div className="flex items-center gap-2">
            <h1 className="truncate text-sm font-semibold">{p.title}</h1>
            <ItemTypeBadge type={p.item_type} className="shrink-0" />
            <RetractionBadge status={p.retraction_status} dismissed={p.retraction_dismissed} className="shrink-0" />
          </div>
          <p className="truncate text-xs text-muted-foreground">
            {[formatAuthors(p.authors), p.year, p.venue].filter(Boolean).join(" · ")}
          </p>
        </div>
        <div role="group" aria-label={t.reader.paneSwitch} className="flex shrink-0 rounded-md border p-0.5 md:hidden">
          {(["pdf", "side"] as const).map((v) => (
            <button
              key={v}
              type="button"
              aria-pressed={pane === v}
              onClick={() => setMobilePane(v)}
              className={cn(
                "rounded px-2 py-1 text-xs",
                pane === v ? "bg-accent font-medium" : "text-muted-foreground",
              )}
            >
              {v === "pdf" ? t.reader.panePdf : t.reader.paneSide}
            </button>
          ))}
        </div>
      </div>
      <div ref={container} className="flex min-h-0 flex-1 flex-col md:flex-row" style={{ "--split": `${split}%` } as React.CSSProperties}>
        <div
          className={cn(
            "shrink-0 overflow-auto max-md:min-h-0 max-md:flex-1 md:h-auto md:basis-[var(--split)]",
            pane !== "pdf" && "max-md:hidden",
          )}
        >
          {p.has_pdf ? (
            <PdfPane
              key={p.id}
              paperId={p.id}
              annotations={annotations.data ?? []}
              canEdit={canEdit}
              myUserId={me.data?.user.id}
              isOwner={isOwner}
              focusRequest={focus}
              citationRequest={citation}
              explainEnabled={explainEnabled}
              onExplain={onExplain}
              translateEnabled={translateEnabled}
              aiSetupHint={aiSetupHint}
              onAddToNote={onAddToNote}
              onCreate={onCreate}
              onEdit={onEdit}
              onDelete={onDelete}
              onMove={onMove}
            />
          ) : (
            <UploadBox
              paper={p}
              canEdit={canEdit}
              onUploaded={(updated) => {
                queryClient.setQueryData(["paper", paperId], updated);
                void queryClient.invalidateQueries({ queryKey: ["papers"] });
              }}
            />
          )}
        </div>
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label={t.reader.resize}
          tabIndex={0}
          onPointerDown={onDividerPointerDown}
          onPointerMove={onDividerPointerMove}
          onKeyDown={(e) => {
            if (e.key === "ArrowLeft") setSplit((s) => Math.max(25, s - 3));
            if (e.key === "ArrowRight") setSplit((s) => Math.min(75, s + 3));
          }}
          className="hidden w-1.5 shrink-0 cursor-col-resize bg-border hover:bg-primary/40 focus-visible:bg-primary/40 md:block"
        />
        <Tabs
          value={tab}
          onValueChange={setTab}
          className={cn("flex min-h-0 min-w-0 flex-1 flex-col p-3", pane !== "side" && "max-md:hidden")}
        >
          <TabsList className="self-start max-md:max-w-full max-md:justify-start max-md:overflow-x-auto">
            <TabsTrigger value="notes">{t.reader.tabNotes}</TabsTrigger>
            <TabsTrigger value="bibliography">{t.reader.tabBibliography}</TabsTrigger>
            <TabsTrigger value="annotations">{t.reader.tabAnnotations}</TabsTrigger>
            <TabsTrigger value="related">{t.reader.tabRelated}</TabsTrigger>
            <TabsTrigger value="snapshots">{t.reader.tabSnapshots}</TabsTrigger>
            <TabsTrigger value="epubs">{t.reader.tabEpubs}</TabsTrigger>
            <TabsTrigger value="ai">{t.reader.tabAi}</TabsTrigger>
          </TabsList>
          <TabsContent value="notes" forceMount className="mt-3 min-h-0 flex-1 data-[state=inactive]:hidden">
            <NotesTab key={p.id} paper={p} canEdit={canEdit} append={noteAppend} />
          </TabsContent>
          <TabsContent value="bibliography" forceMount className="mt-3 min-h-0 flex-1 overflow-auto data-[state=inactive]:hidden">
            <BibliographyTab key={p.updated_at} paper={p} />
          </TabsContent>
          <TabsContent value="annotations" forceMount className="mt-3 min-h-0 flex-1 overflow-auto data-[state=inactive]:hidden">
            <AnnotationsTab
              annotations={annotations.data ?? []}
              canEdit={canEdit}
              isOwner={isOwner}
              onFocus={(a) => {
                setMobilePane("pdf");
                setFocus({ id: a.id, nonce: Date.now() });
              }}
              onEdit={onEdit}
              onDelete={onDelete}
              onExport={() => setExporting(true)}
            />
          </TabsContent>
          <TabsContent value="related" className="mt-3 min-h-0 flex-1 overflow-auto">
            <RelatedTab key={p.id} paper={p} />
          </TabsContent>
          <TabsContent value="snapshots" className="mt-3 min-h-0 flex-1 overflow-auto">
            <SnapshotsTab key={p.id} paperId={p.id} canEdit={canEdit} />
          </TabsContent>
          <TabsContent value="epubs" className="mt-3 min-h-0 flex-1 overflow-auto">
            <EpubsTab key={p.id} paperId={p.id} canEdit={canEdit} />
          </TabsContent>
          <TabsContent value="ai" forceMount className="mt-3 min-h-0 flex-1 data-[state=inactive]:hidden">
            <AiTab key={p.id} paperId={p.id} active={tab === "ai"} onCite={onCite} explainRequest={explainRequest} />
          </TabsContent>
        </Tabs>
      </div>

      <AnnotationEditDialog
        annotation={editing}
        onClose={() => setEditing(null)}
        onSave={(a, patch) => update.mutate({ id: a.id, patch })}
      />
      <AnnotationExportDialog
        key={p.id}
        paperId={p.id}
        open={exporting && canEdit}
        notesLength={p.notes_md.length}
        hasOthers={(annotations.data ?? []).some((a) => a.user_id !== me.data?.user.id)}
        onClose={() => setExporting(false)}
        onConfirm={onExportConfirm}
      />
      <AlertDialog open={deleting !== null} onOpenChange={(o) => !o && setDeleting(null)}>
        <AlertDialogContent>
          <AlertDialogTitle>{t.reader.deleteAnnotationTitle}</AlertDialogTitle>
          <AlertDialogDescription>{t.reader.deleteAnnotationBody}</AlertDialogDescription>
          <AlertDialogFooter>
            <AlertDialogCancel>{t.common.cancel}</AlertDialogCancel>
            <AlertDialogAction onClick={() => deleting && remove.mutate(deleting)}>{t.common.delete}</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
