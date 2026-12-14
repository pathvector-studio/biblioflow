export interface InkPoint {
  x: number;
  y: number;
}

export interface InkData {
  version: 1;
  strokeWidth: number;
  paths: string[];
}

export interface InkScaledBoundingRect {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  width: number;
  height: number;
  pageNumber: number;
}

export interface InkPosition {
  boundingRect: InkScaledBoundingRect;
  rects: [];
  ink: InkData;
}

export const INK_NORM_WIDTH = 1000;
export const INK_COLORS = ["#ef4444", "#2563eb", "#16a34a", "#111827"] as const;
export const DEFAULT_INK_COLOR = INK_COLORS[0];
export const INK_STROKE_WIDTHS = [2, 4, 7] as const;
export const DEFAULT_INK_STROKE_WIDTH = INK_STROKE_WIDTHS[1];

function isFiniteNum(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v);
}

export function getInkPosition(position: unknown): InkPosition | null {
  if (!position || typeof position !== "object") return null;
  const obj = position as Record<string, unknown>;
  const br = obj.boundingRect as Record<string, unknown> | undefined;
  const ink = obj.ink as Record<string, unknown> | undefined;
  if (!br || typeof br !== "object" || !ink || typeof ink !== "object") return null;
  if (
    !isFiniteNum(br.x1) ||
    !isFiniteNum(br.y1) ||
    !isFiniteNum(br.x2) ||
    !isFiniteNum(br.y2) ||
    !isFiniteNum(br.width) ||
    !isFiniteNum(br.height) ||
    !isFiniteNum(br.pageNumber) ||
    br.x2 <= br.x1 ||
    br.y2 <= br.y1 ||
    br.width <= 0 ||
    br.height <= 0
  ) {
    return null;
  }
  if (
    ink.version !== 1 ||
    !isFiniteNum(ink.strokeWidth) ||
    !Array.isArray(ink.paths) ||
    ink.paths.length === 0 ||
    !ink.paths.every((p) => typeof p === "string" && p.length > 0)
  ) {
    return null;
  }
  return {
    boundingRect: {
      x1: br.x1,
      y1: br.y1,
      x2: br.x2,
      y2: br.y2,
      width: br.width,
      height: br.height,
      pageNumber: br.pageNumber,
    },
    rects: [],
    ink: {
      version: 1,
      strokeWidth: ink.strokeWidth,
      paths: ink.paths as string[],
    },
  };
}

export function isInkAnnotation(annotation: { kind: string; position: unknown }): boolean {
  return annotation.kind === "area" && getInkPosition(annotation.position) !== null;
}

function round1(n: number): number {
  return Math.round(n * 10) / 10;
}

export function pointsToSvgPath(points: InkPoint[]): string {
  if (points.length === 0) return "";
  const parts = [`M ${round1(points[0].x)} ${round1(points[0].y)}`];
  for (let i = 1; i < points.length; i++) {
    parts.push(`L ${round1(points[i].x)} ${round1(points[i].y)}`);
  }
  return parts.join(" ");
}

export function buildInkPosition(
  points: InkPoint[],
  normWidth: number,
  normHeight: number,
  pageNumber: number,
  strokeWidth: number,
): InkPosition | null {
  if (points.length < 2) return null;
  let totalDist = 0;
  let minX = points[0].x;
  let maxX = points[0].x;
  let minY = points[0].y;
  let maxY = points[0].y;
  for (let i = 1; i < points.length; i++) {
    const dx = points[i].x - points[i - 1].x;
    const dy = points[i].y - points[i - 1].y;
    totalDist += Math.hypot(dx, dy);
    if (points[i].x < minX) minX = points[i].x;
    if (points[i].x > maxX) maxX = points[i].x;
    if (points[i].y < minY) minY = points[i].y;
    if (points[i].y > maxY) maxY = points[i].y;
  }
  if (totalDist < 2) return null;

  const pad = Math.max(strokeWidth, 4);
  let x1 = round1(Math.max(0, minX - pad));
  let y1 = round1(Math.max(0, minY - pad));
  let x2 = round1(Math.min(normWidth, maxX + pad));
  let y2 = round1(Math.min(normHeight, maxY + pad));
  if (x2 <= x1) {
    x2 = Math.min(normWidth, x1 + 1);
    x1 = Math.max(0, x2 - 1);
  }
  if (y2 <= y1) {
    y2 = Math.min(normHeight, y1 + 1);
    y1 = Math.max(0, y2 - 1);
  }

  return {
    boundingRect: {
      x1,
      y1,
      x2,
      y2,
      width: normWidth,
      height: normHeight,
      pageNumber,
    },
    rects: [],
    ink: {
      version: 1,
      strokeWidth,
      paths: [pointsToSvgPath(points)],
    },
  };
}
