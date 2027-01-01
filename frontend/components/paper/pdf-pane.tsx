"use client";

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  AreaHighlight,
  MonitoredHighlightContainer,
  PdfHighlighter,
  PdfLoader,
  TextHighlight,
  usePdfHighlighterContext,
  useHighlightContainerContext,
  type Highlight,
  type PdfHighlighterUtils,
  type PdfScaleValue,
  type ScaledPosition,
} from "react-pdf-highlighter-extended";
import { BoxSelect, Highlighter, Languages, Pencil, Sparkles, ChevronLeft, ChevronRight, Minus, Plus, Underline } from "lucide-react";
import { version as pdfjsVersion } from "pdfjs-dist";
import { useI18n } from "@/lib/i18n";
import { pdfBoxToScaled, unionScaled } from "@/lib/ai/geometry";
import { captureRegion, type PageViewLike, type RegionCapture } from "@/lib/ai/crop";
import {
  buildInkPosition,
  DEFAULT_INK_COLOR,
  DEFAULT_INK_STROKE_WIDTH,
  getInkPosition,
  INK_COLORS,
  INK_NORM_WIDTH,
  INK_STROKE_WIDTHS,
  pointsToSvgPath,
  type InkPoint,
} from "@/lib/ink";
import type { Annotation, AnnotationDraft, PdfBox } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { ColorSwatches, DEFAULT_COLOR } from "@/components/paper/colors";
import { AI_SETUP_URL } from "@/components/ai/status-notice";
import { PdfLoadError } from "@/components/paper/pdf-load-error";
import { TranslatePanel, type TranslateRequest } from "@/components/paper/translate-panel";

// public/ にコピーした worker（scripts/copy-pdf-worker.mjs）。バージョンを URL に含め、長期キャッシュさせる（next.config.ts）
const WORKER_SRC = `/pdf.worker.min.mjs?v=${pdfjsVersion}`;

interface AnnotationHighlight extends Highlight {
  /** AI の引用の一時ハイライトには注釈がない */
  annotation?: Annotation;
}

/** AI の回答の引用。ページと、その範囲（PDF のポイント、原点左下）。nonce が変わるたびに移動する */
export interface CitationRequest {
  pageNumber: number;
  bboxes: PdfBox[];
  nonce: number;
}

const CITATION_ID = "bf-citation";
const CITATION_MS = 6000;

function citationHighlight(req: CitationRequest): AnnotationHighlight | null {
  if (req.bboxes.length === 0) return null;
  const rects = req.bboxes.map((b) => pdfBoxToScaled(b, req.pageNumber));
  return { id: CITATION_ID, type: "text", position: { boundingRect: unionScaled(rects), rects } };
}

function isScaledPosition(p: unknown): p is ScaledPosition {
  if (!p || typeof p !== "object") return false;
  const { boundingRect, rects } = p as Partial<ScaledPosition>;
  return !!boundingRect && typeof boundingRect.pageNumber === "number" && Array.isArray(rects);
}

function toHighlights(annotations: Annotation[]): AnnotationHighlight[] {
  const out: AnnotationHighlight[] = [];
  for (const a of annotations) {
    if (a.kind === "note" || !isScaledPosition(a.position)) continue;
    out.push({ id: a.id, type: a.kind === "area" ? "area" : "text", position: a.position, annotation: a });
  }
  return out;
}

interface TipLabels {
  noComment: string;
  edit: string;
  delete: string;
}

/** ハイライト自体は別の React ルートに描画されるため、i18n などの context に頼らず props だけで作る */
function HighlightContainer({
  labels,
  canEdit,
  myUserId,
  isOwner,
  onEdit,
  onDelete,
  onMove,
}: {
  labels: TipLabels;
  canEdit: boolean;
  myUserId: string | undefined;
  isOwner: boolean;
  onEdit: (a: Annotation) => void;
  onDelete: (a: Annotation) => void;
  onMove: (a: Annotation, p: ScaledPosition) => void;
}) {
  const { highlight, isScrolledTo, viewportToScaled } = useHighlightContainerContext<AnnotationHighlight>();
  const a = highlight.annotation;
  if (!a) {
    // 引用の一時ハイライト。注釈ではないので、ツールチップも編集もない
    return <TextHighlight highlight={highlight} isScrolledTo={false} style={{ background: "rgba(250,204,21,0.5)" }} />;
  }
  const color = a.color ?? DEFAULT_COLOR;
  // バックエンドと同じ規則: editor 以上で、作成者本人かワークスペース owner
  const canModify = canEdit && (a.user_id === myUserId || isOwner);

  const tip = {
    position: highlight.position,
    content: (
      <div className="max-w-64 rounded-md border bg-popover p-2 text-xs text-popover-foreground shadow-md">
        <p className="whitespace-pre-wrap">{a.comment || labels.noComment}</p>
        {canModify && (
          <div className="mt-2 flex gap-1">
            <Button size="sm" variant="outline" className="h-6 px-2" onClick={() => onEdit(a)}>
              {labels.edit}
            </Button>
            <Button size="sm" variant="outline" className="h-6 px-2" onClick={() => onDelete(a)}>
              {labels.delete}
            </Button>
          </div>
        )}
      </div>
    ),
  };

  const inkPos = highlight.type === "area" ? getInkPosition(a.position) : null;
  const vp = highlight.position.boundingRect;

  return (
    <MonitoredHighlightContainer highlightTip={tip}>
      {inkPos ? (
        <div
          className="absolute cursor-pointer"
          style={{
            left: vp.left,
            top: vp.top,
            width: vp.width,
            height: vp.height,
            outline: isScrolledTo ? `2px solid ${color}` : undefined,
            borderRadius: isScrolledTo ? 4 : undefined,
          }}
        >
          <svg
            width="100%"
            height="100%"
            viewBox={`${inkPos.boundingRect.x1} ${inkPos.boundingRect.y1} ${inkPos.boundingRect.x2 - inkPos.boundingRect.x1} ${inkPos.boundingRect.y2 - inkPos.boundingRect.y1}`}
            preserveAspectRatio="none"
            className="overflow-visible"
          >
            {inkPos.ink.paths.map((d, idx) => (
              <path
                key={idx}
                d={d}
                stroke={color}
                strokeWidth={inkPos.ink.strokeWidth}
                fill="none"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            ))}
          </svg>
        </div>
      ) : highlight.type === "area" ? (
        <AreaHighlight
          highlight={highlight}
          isScrolledTo={isScrolledTo}
          style={isScrolledTo ? undefined : { background: `${color}55`, border: `2px solid ${color}` }}
          onChange={(rect) => {
            if (!canModify) return;
            const scaled = viewportToScaled(rect);
            onMove(a, { boundingRect: scaled, rects: [scaled] });
          }}
        />
      ) : (
        <TextHighlight
          highlight={highlight}
          isScrolledTo={isScrolledTo}
          style={
            isScrolledTo
              ? undefined
              : a.kind === "underline"
                ? { background: "transparent", boxShadow: `inset 0 -2.5px 0 0 ${color}`, borderRadius: 0 }
                : { background: `${color}99` }
          }
        />
      )}
    </MonitoredHighlightContainer>
  );
}

/** 選んだ文章の翻訳を開くのに必要な情報（パネルの位置は PdfPane が決める） */
interface TranslateTrigger {
  text: string;
  page: number;
  tipRect: DOMRect;
}

function SelectionTip({
  canEdit,
  explainEnabled,
  translateEnabled,
  aiSetupHint,
  onCreate,
  onExplain,
  onTranslate,
}: {
  canEdit: boolean;
  explainEnabled: boolean;
  translateEnabled: boolean;
  aiSetupHint: boolean;
  onCreate: (d: AnnotationDraft) => void;
  onExplain: (c: RegionCapture, question: string) => void;
  onTranslate: (t: TranslateTrigger) => void;
}) {
  const { t } = useI18n();
  const utils = usePdfHighlighterContext();
  const [textKind, setTextKind] = useState<"highlight" | "underline">("highlight");
  const [color, setColor] = useState<string>(DEFAULT_COLOR);
  const [comment, setComment] = useState("");
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const tipRef = useRef<HTMLDivElement>(null);
  const selection = utils.getCurrentSelection();
  const isArea = selection?.type === "area";
  const isText = !!selection && !isArea && !!selection.content.text?.trim();
  // 解説は矩形だけ、翻訳は文章だけ。閲覧者には、使えるものがあるときだけツールチップを出す
  const showExplain = explainEnabled && isArea;
  const showTranslate = translateEnabled && isText;
  const showHint = aiSetupHint && isText;
  if (!canEdit && !showExplain && !showTranslate && !showHint) return null;

  function translate() {
    const current = utils.getCurrentSelection();
    const text = current?.content.text?.trim();
    if (!current || !text) return;
    const tipRect = (tipRef.current ?? document.body).getBoundingClientRect();
    utils.removeGhostHighlight();
    utils.setTip(null);
    onTranslate({ text, page: current.position.boundingRect.pageNumber, tipRect });
  }

  function save() {
    const current = utils.getCurrentSelection();
    if (!current) return;
    const ghost = current.makeGhostHighlight();
    utils.removeGhostHighlight();
    utils.setTip(null);
    onCreate({
      kind: ghost.type === "area" ? "area" : textKind,
      page_number: ghost.position.boundingRect.pageNumber,
      position: ghost.position,
      content_text: ghost.content.text ?? null,
      comment: comment.trim(),
      color,
    });
  }

  async function explain() {
    const current = utils.getCurrentSelection();
    if (!current || busy) return;
    const scaled = current.position.boundingRect;
    const pageView = utils.getViewer()?.getPageView(scaled.pageNumber - 1) as PageViewLike | undefined;
    setBusy(true);
    setFailed(false);
    try {
      const capture = pageView ? await captureRegion(pageView, scaled) : null;
      if (!capture) {
        setFailed(true);
        return;
      }
      utils.removeGhostHighlight();
      utils.setTip(null);
      onExplain(capture, question.trim());
    } finally {
      setBusy(false);
    }
  }

  return (
    <div ref={tipRef} className="w-60 space-y-2 rounded-md border bg-popover p-2 text-popover-foreground shadow-md">
      {canEdit && (
        <>
          {!isArea && (
            <div role="group" aria-label={t.reader.annotationKind} className="grid grid-cols-2 gap-1">
              <Button
                type="button"
                size="sm"
                variant={textKind === "highlight" ? "default" : "outline"}
                aria-pressed={textKind === "highlight"}
                className="h-7 px-2 text-xs"
                onClick={() => setTextKind("highlight")}
              >
                <Highlighter className="h-3.5 w-3.5" />
                {t.reader.textKind}
              </Button>
              <Button
                type="button"
                size="sm"
                variant={textKind === "underline" ? "default" : "outline"}
                aria-pressed={textKind === "underline"}
                className="h-7 px-2 text-xs"
                onClick={() => setTextKind("underline")}
              >
                <Underline className="h-3.5 w-3.5" />
                {t.reader.underlineKind}
              </Button>
            </div>
          )}
          <ColorSwatches value={color} onChange={setColor} />
          <Textarea
            className="min-h-[56px] text-xs"
            placeholder={t.reader.commentPlaceholder}
            value={comment}
            onChange={(e) => setComment(e.target.value)}
          />
        </>
      )}
      {showExplain && (
        <Input
          className="h-7 text-xs"
          maxLength={1000}
          aria-label={t.reader.explainQuestion}
          placeholder={t.reader.explainQuestion}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void explain();
            }
          }}
        />
      )}
      {failed && (
        <p role="alert" className="text-xs text-destructive">
          {t.reader.explainCaptureFailed}
        </p>
      )}
      {showHint && (
        <p className="text-xs text-muted-foreground">
          {t.translate.disabledHint}{" "}
          <a href={AI_SETUP_URL} target="_blank" rel="noopener noreferrer" className="text-primary underline">
            {t.ai.disabledAdminLink}
          </a>
        </p>
      )}
      <div className="flex flex-wrap justify-end gap-1">
        <Button size="sm" variant="outline" onClick={() => utils.setTip(null)}>
          {t.common.cancel}
        </Button>
        {showExplain && (
          <Button size="sm" variant={canEdit ? "outline" : "default"} disabled={busy} onClick={() => void explain()}>
            <Sparkles className="h-3.5 w-3.5" />
            {t.reader.explainWithAi}
          </Button>
        )}
        {showTranslate && (
          <Button size="sm" variant={canEdit ? "outline" : "default"} onClick={translate}>
            <Languages className="h-3.5 w-3.5" />
            {t.translate.button}
          </Button>
        )}
        {canEdit && (
          <Button size="sm" onClick={save}>
            {t.reader.saveHighlight}
          </Button>
        )}
      </div>
    </div>
  );
}

export interface PdfPaneProps {
  paperId: string;
  annotations: Annotation[];
  canEdit: boolean;
  myUserId: string | undefined;
  isOwner: boolean;
  focusRequest: { id: string; nonce: number } | null;
  citationRequest?: CitationRequest | null;
  /** AI で解説を使えるか（チャットが有効で、モデルが画像に対応している） */
  explainEnabled?: boolean;
  onExplain?: (c: RegionCapture, question: string) => void;
  /** 選んだ文章を翻訳できるか（チャットが有効） */
  translateEnabled?: boolean;
  /** AI が無効で、管理者に有効にする手順を案内する */
  aiSetupHint?: boolean;
  /** 訳を論文のノートに足す（編集できる人だけ。canEdit のときに呼ばれる） */
  onAddToNote?: (markdown: string) => void;
  onCreate: (d: AnnotationDraft) => void;
  onEdit: (a: Annotation) => void;
  onDelete: (a: Annotation) => void;
  onMove: (a: Annotation, p: ScaledPosition) => void;
}

interface ActiveStroke {
  pointerId: number;
  pageNumber: number;
  pageRect: { left: number; top: number; width: number; height: number };
  overlayRect: { left: number; top: number; width: number; height: number };
  normWidth: number;
  normHeight: number;
  points: InkPoint[];
}

export function PdfPane({ paperId, annotations, canEdit, myUserId, isOwner, focusRequest, citationRequest, explainEnabled = false, onExplain, translateEnabled = false, aiSetupHint = false, onAddToNote, onCreate, onEdit, onDelete, onMove }: PdfPaneProps) {
  const { t } = useI18n();
  const utilsRef = useRef<PdfHighlighterUtils | null>(null);
  const [scale, setScale] = useState<PdfScaleValue>("page-width");
  const [page, setPage] = useState(1);
  const [pageCount, setPageCount] = useState(0);
  const [pageInput, setPageInput] = useState("1");
  const [areaMode, setAreaMode] = useState(false);
  const [drawMode, setDrawMode] = useState(false);
  const [inkColor, setInkColor] = useState<string>(DEFAULT_INK_COLOR);
  const [inkStrokeWidth, setInkStrokeWidth] = useState<number>(DEFAULT_INK_STROKE_WIDTH);
  const activeStrokeRef = useRef<ActiveStroke | null>(null);
  const [liveStroke, setLiveStroke] = useState<ActiveStroke | null>(null);
  // ライブラリはマウスイベントの購読時に enableAreaSelection を閉じ込めて使い回すため、最新値は ref で読む
  const areaModeRef = useRef(areaMode);
  const drawModeRef = useRef(drawMode);
  useLayoutEffect(() => {
    areaModeRef.current = areaMode;
    drawModeRef.current = drawMode;
  }, [areaMode, drawMode]);
  const [loadError, setLoadError] = useState<{ cause: unknown } | null>(null);
  const [loadAttempt, setLoadAttempt] = useState(0);
  function retryLoad() {
    utilsRef.current = null;
    setLoadError(null);
    setPageCount(0);
    setPage(1);
    setPageInput("1");
    setLoadAttempt((n) => n + 1);
  }
  // 編集者は注釈か解説、閲覧者は解説だけのために範囲選択を使う
  const explainAvailable = explainEnabled && !!onExplain;
  const areaAvailable = canEdit || explainAvailable;
  // 文章を選んだときのツールチップは、注釈・翻訳・案内のどれかがあるときに出す
  const tipAvailable = areaAvailable || translateEnabled || aiSetupHint;
  const frame = useRef<HTMLDivElement>(null);
  const [translateReq, setTranslateReq] = useState<TranslateRequest | null>(null);
  const openTranslate = (trigger: TranslateTrigger) => {
    const box = frame.current?.getBoundingClientRect();
    if (!box) return;
    const width = Math.min(352, box.width - 16);
    const left = Math.max(8, Math.min(trigger.tipRect.left - box.left, box.width - width - 8));
    const top = Math.max(8, Math.min(trigger.tipRect.top - box.top, box.height - 160));
    setTranslateReq({ text: trigger.text, page: trigger.page, anchor: { left, top }, nonce: Date.now() });
  };

  const source = useMemo(() => ({ url: `/api/v1/papers/${paperId}/file`, withCredentials: true }), [paperId]);
  // 引用の一時ハイライトは、要求から導く。数秒たったら（nonce ごとに）消す
  const [expiredNonce, setExpiredNonce] = useState<number | null>(null);
  const citation = useMemo(
    () => (citationRequest && citationRequest.nonce !== expiredNonce ? citationHighlight(citationRequest) : null),
    [citationRequest, expiredNonce],
  );
  const highlights = useMemo(() => {
    const list = toHighlights(annotations);
    return citation ? [...list, citation] : list;
  }, [annotations, citation]);

  // ビューアの準備ができたらページ変更イベントを購読する
  useEffect(() => {
    if (loadError) return;
    let unsubscribe: (() => void) | null = null;
    const poll = setInterval(() => {
      const viewer = utilsRef.current?.getViewer();
      if (!viewer || viewer.pagesCount === 0) return;
      clearInterval(poll);
      setPageCount(viewer.pagesCount);
      const onChange = (e: { pageNumber: number }) => {
        setPage(e.pageNumber);
        setPageInput(String(e.pageNumber));
      };
      viewer.eventBus.on("pagechanging", onChange);
      unsubscribe = () => viewer.eventBus.off("pagechanging", onChange);
    }, 200);
    return () => {
      clearInterval(poll);
      unsubscribe?.();
    };
  }, [paperId, loadError]);

  // ズームはライブラリの再描画経路に頼らず直接ビューアへ反映する
  useEffect(() => {
    const viewer = utilsRef.current?.getViewer();
    if (viewer && viewer.pagesCount > 0) viewer.currentScaleValue = String(scale);
  }, [scale]);

  useEffect(() => {
    if (!focusRequest) return;
    const h = highlights.find((x) => x.id === focusRequest.id);
    if (h) utilsRef.current?.scrollToHighlight(h);
  }, [focusRequest, highlights]);

  // 引用のクリック: そのページへ移り、範囲を数秒だけハイライトする（保存しない）
  useEffect(() => {
    if (!citationRequest) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const apply = (): boolean => {
      // 別画面から開いた直後は、ビューアの準備ができるまで待つ
      const viewer = utilsRef.current?.getViewer();
      if (!viewer || viewer.pagesCount === 0) return false;
      const h = citationHighlight(citationRequest);
      if (h) {
        utilsRef.current?.scrollToHighlight(h);
      } else {
        viewer.currentPageNumber = Math.min(Math.max(1, citationRequest.pageNumber), viewer.pagesCount);
      }
      timer = setTimeout(() => setExpiredNonce(citationRequest.nonce), CITATION_MS);
      return true;
    };
    let poll: ReturnType<typeof setInterval> | undefined;
    if (!apply()) {
      let tries = 0;
      poll = setInterval(() => {
        if (apply() || ++tries > 100) clearInterval(poll);
      }, 200);
    }
    return () => {
      clearInterval(poll);
      clearTimeout(timer);
    };
  }, [citationRequest]);

  function goToPage(n: number) {
    const viewer = utilsRef.current?.getViewer();
    if (!viewer || !Number.isFinite(n)) return;
    viewer.currentPageNumber = Math.min(Math.max(1, Math.round(n)), viewer.pagesCount);
  }

  function zoom(factor: number) {
    const viewer = utilsRef.current?.getViewer();
    const base = typeof scale === "number" ? scale : (viewer?.currentScale ?? 1);
    setScale(Math.min(4, Math.max(0.3, Math.round(base * factor * 100) / 100)));
  }

  function toNormPoint(clientX: number, clientY: number, rect: { left: number; top: number; width: number; height: number }, normWidth: number, normHeight: number): InkPoint {
    const x = Math.min(normWidth, Math.max(0, ((clientX - rect.left) / rect.width) * normWidth));
    const y = Math.min(normHeight, Math.max(0, ((clientY - rect.top) / rect.height) * normHeight));
    return { x, y };
  }

  function onDrawPointerDown(e: React.PointerEvent<HTMLDivElement>) {
    if (!canEdit || !drawMode) return;
    if (!e.isPrimary || (e.pointerType === "mouse" && e.button !== 0)) return;
    const pageEl = (e.target as HTMLElement | null)?.closest<HTMLElement>(".page[data-page-number]");
    if (!pageEl || !frame.current) return;
    const pageNumber = Number(pageEl.dataset.pageNumber);
    if (!Number.isInteger(pageNumber) || pageNumber < 1) return;
    const rect = pageEl.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const frameRect = frame.current.getBoundingClientRect();

    e.preventDefault();
    e.stopPropagation();
    e.currentTarget.setPointerCapture(e.pointerId);

    const normWidth = INK_NORM_WIDTH;
    const normHeight = Math.round((rect.height / rect.width) * INK_NORM_WIDTH * 100) / 100;
    const pageRect = { left: rect.left, top: rect.top, width: rect.width, height: rect.height };
    const overlayRect = {
      left: rect.left - frameRect.left,
      top: rect.top - frameRect.top,
      width: rect.width,
      height: rect.height,
    };
    const stroke: ActiveStroke = {
      pointerId: e.pointerId,
      pageNumber,
      pageRect,
      overlayRect,
      normWidth,
      normHeight,
      points: [toNormPoint(e.clientX, e.clientY, pageRect, normWidth, normHeight)],
    };
    activeStrokeRef.current = stroke;
    setLiveStroke(stroke);
  }

  function onDrawPointerMove(e: React.PointerEvent<HTMLDivElement>) {
    const stroke = activeStrokeRef.current;
    if (!stroke || stroke.pointerId !== e.pointerId) return;
    e.preventDefault();
    e.stopPropagation();
    const pt = toNormPoint(e.clientX, e.clientY, stroke.pageRect, stroke.normWidth, stroke.normHeight);
    const last = stroke.points[stroke.points.length - 1];
    if (Math.hypot(pt.x - last.x, pt.y - last.y) < 2) return;
    const next: ActiveStroke = { ...stroke, points: [...stroke.points, pt] };
    activeStrokeRef.current = next;
    setLiveStroke(next);
  }

  function onDrawPointerUp(e: React.PointerEvent<HTMLDivElement>) {
    const stroke = activeStrokeRef.current;
    if (!stroke || stroke.pointerId !== e.pointerId) return;
    e.preventDefault();
    e.stopPropagation();
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    const pt = toNormPoint(e.clientX, e.clientY, stroke.pageRect, stroke.normWidth, stroke.normHeight);
    const last = stroke.points[stroke.points.length - 1];
    const points = Math.hypot(pt.x - last.x, pt.y - last.y) >= 0.5 ? [...stroke.points, pt] : stroke.points;
    activeStrokeRef.current = null;
    setLiveStroke(null);

    const position = buildInkPosition(points, stroke.normWidth, stroke.normHeight, stroke.pageNumber, inkStrokeWidth);
    if (!position) return;
    onCreate({
      kind: "area",
      page_number: stroke.pageNumber,
      position,
      content_text: null,
      comment: "",
      color: inkColor,
    });
  }

  function onDrawPointerCancel(e: React.PointerEvent<HTMLDivElement>) {
    const stroke = activeStrokeRef.current;
    if (!stroke || stroke.pointerId !== e.pointerId) return;
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    activeStrokeRef.current = null;
    setLiveStroke(null);
  }

  const widthLabels = [t.reader.inkWidthThin, t.reader.inkWidthMedium, t.reader.inkWidthThick];
  const labels: TipLabels = { noComment: t.reader.noComment, edit: t.common.edit, delete: t.common.delete };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex flex-wrap items-center gap-1 border-b px-2 py-1">
        <Button size="icon" variant="ghost" aria-label={t.reader.prevPage} onClick={() => goToPage(page - 1)} disabled={page <= 1}>
          <ChevronLeft className="h-4 w-4" />
        </Button>
        <form
          className="flex items-center gap-1 text-xs"
          onSubmit={(e) => {
            e.preventDefault();
            goToPage(Number(pageInput));
          }}
        >
          <Input
            aria-label={t.reader.jumpToPage}
            className="h-7 w-14 px-1 text-center text-xs"
            inputMode="numeric"
            value={pageInput}
            onChange={(e) => setPageInput(e.target.value)}
          />
          <span className="text-muted-foreground">/ {pageCount || "-"}</span>
        </form>
        <Button size="icon" variant="ghost" aria-label={t.reader.nextPage} onClick={() => goToPage(page + 1)} disabled={page >= pageCount}>
          <ChevronRight className="h-4 w-4" />
        </Button>
        <span className="mx-1 h-4 w-px bg-border" />
        <Button size="icon" variant="ghost" aria-label={t.reader.zoomOut} onClick={() => zoom(1 / 1.2)}>
          <Minus className="h-4 w-4" />
        </Button>
        <Button size="sm" variant="ghost" onClick={() => setScale("page-width")}>
          {typeof scale === "number" ? `${Math.round(scale * 100)}%` : t.reader.fitWidth}
        </Button>
        <Button size="icon" variant="ghost" aria-label={t.reader.zoomIn} onClick={() => zoom(1.2)}>
          <Plus className="h-4 w-4" />
        </Button>
        {areaAvailable && (
          <>
            <span className="mx-1 h-4 w-px bg-border" />
            <Button
              size="sm"
              variant={areaMode ? "default" : "ghost"}
              aria-pressed={areaMode}
              title={canEdit ? t.reader.areaModeHint : t.reader.areaModeHintExplain}
              onClick={() => {
                setAreaMode((v) => {
                  const next = !v;
                  if (next) setDrawMode(false);
                  return next;
                });
              }}
            >
              <BoxSelect className="h-4 w-4" />
              {t.reader.areaMode}
            </Button>
          </>
        )}
        {canEdit && (
          <>
            <Button
              size="sm"
              variant={drawMode ? "default" : "ghost"}
              aria-pressed={drawMode}
              title={t.reader.drawModeHint}
              onClick={() => {
                setDrawMode((v) => {
                  const next = !v;
                  if (next) setAreaMode(false);
                  return next;
                });
              }}
            >
              <Pencil className="h-4 w-4" />
              {t.reader.drawMode}
            </Button>
            {drawMode && (
              <div className="ml-1 flex items-center gap-2 border-l pl-2">
                <ColorSwatches value={inkColor} onChange={setInkColor} colors={INK_COLORS} />
                <div className="flex items-center gap-0.5">
                  {INK_STROKE_WIDTHS.map((w, idx) => (
                    <Button
                      key={w}
                      type="button"
                      size="icon"
                      variant={inkStrokeWidth === w ? "default" : "ghost"}
                      className="h-6 w-6"
                      aria-label={widthLabels[idx]}
                      aria-pressed={inkStrokeWidth === w}
                      onClick={() => setInkStrokeWidth(w)}
                    >
                      <span
                        aria-hidden
                        className="rounded-full bg-current"
                        style={{ width: Math.min(12, w + 3), height: Math.min(12, w + 3) }}
                      />
                    </Button>
                  ))}
                </div>
              </div>
            )}
          </>
        )}
      </div>
      <div
        ref={frame}
        onPointerDownCapture={onDrawPointerDown}
        onPointerMoveCapture={onDrawPointerMove}
        onPointerUpCapture={onDrawPointerUp}
        onPointerCancelCapture={onDrawPointerCancel}
        className={cn(
          "relative min-h-0 flex-1",
          (areaMode || drawMode) && "cursor-crosshair",
          drawMode && "touch-none select-none",
        )}
      >
        {loadError ? (
          <PdfLoadError error={loadError.cause} onRetry={retryLoad} />
        ) : (
          <PdfLoader
            key={loadAttempt}
            document={source}
            workerSrc={WORKER_SRC}
            beforeLoad={() => <p className="p-4 text-sm text-muted-foreground">{t.reader.loadingPdf}</p>}
            errorMessage={(err) => <PdfLoadError error={err} onRetry={retryLoad} />}
            onError={(err) => setLoadError({ cause: err })}
          >
            {(pdfDocument) => (
              <PdfHighlighter
                pdfDocument={pdfDocument}
                highlights={highlights}
                pdfScaleValue={scale}
                utilsRef={(u) => {
                  utilsRef.current = u;
                }}
                enableAreaSelection={areaAvailable ? (e) => !drawModeRef.current && (areaModeRef.current || e.altKey) : undefined}
                mouseSelectionStyle={{ border: "2px dashed hsl(221 83% 53%)", background: "rgba(59,130,246,0.15)" }}
                // 新しい要素を渡し続けることで、ライブラリ側のイベント購読が毎回張り直される（ズーム値の追従に必要）
                selectionTip={
                  tipAvailable ? (
                    <SelectionTip
                      canEdit={canEdit}
                      explainEnabled={explainAvailable}
                      translateEnabled={translateEnabled}
                      aiSetupHint={aiSetupHint}
                      onCreate={onCreate}
                      onExplain={(c, q) => onExplain?.(c, q)}
                      onTranslate={openTranslate}
                    />
                  ) : (
                    <></>
                  )
                }
              >
                <HighlightContainer
                  labels={labels}
                  canEdit={canEdit}
                  myUserId={myUserId}
                  isOwner={isOwner}
                  onEdit={onEdit}
                  onDelete={onDelete}
                  onMove={onMove}
                />
              </PdfHighlighter>
            )}
          </PdfLoader>
        )}
        {liveStroke && liveStroke.points.length > 0 && (
          <svg
            aria-hidden
            className="pointer-events-none absolute z-20 overflow-visible"
            style={{
              left: liveStroke.overlayRect.left,
              top: liveStroke.overlayRect.top,
              width: liveStroke.overlayRect.width,
              height: liveStroke.overlayRect.height,
            }}
            viewBox={`0 0 ${liveStroke.normWidth} ${liveStroke.normHeight}`}
            preserveAspectRatio="none"
          >
            <path
              d={pointsToSvgPath(liveStroke.points)}
              stroke={inkColor}
              strokeWidth={inkStrokeWidth}
              fill="none"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        )}
        {translateReq && translateEnabled && (
          <TranslatePanel
            key={translateReq.nonce}
            paperId={paperId}
            request={translateReq}
            canEdit={canEdit && !!onAddToNote}
            onAddToNote={(md) => onAddToNote?.(md)}
            onClose={() => setTranslateReq(null)}
          />
        )}
      </div>
    </div>
  );
}
