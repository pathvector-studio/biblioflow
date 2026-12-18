import json
import math
import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.annotation import AnnotationKind
from app.schemas.paper import reject_nul

MAX_POSITION_BYTES = 64 * 1024
MAX_POSITION_DEPTH = 32  # nested objects/arrays, counting position itself as 1
MAX_PAGE_NUMBER = 2**31 - 1  # annotations.page_number is INTEGER; larger values failed in the database (500)
COLOR_PATTERN = r"^#[0-9a-fA-F]{6}$"

INK_VERSION = 1
MIN_INK_STROKE_WIDTH = 0.5
MAX_INK_STROKE_WIDTH = 32.0
MAX_INK_PATHS = 200
MAX_INK_PATH_CHARS = 16 * 1024
MAX_INK_POINTS = 5_000
_INK_NUM = re.compile(r"^\d+(?:\.\d+)?$")
_INK_CMD_ARGS: dict[str, int] = {"M": 2, "L": 2, "Q": 4}
_INK_KEYS = frozenset({"version", "strokeWidth", "paths"})


def _is_finite_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _validate_ink_path(path: Any, width: float, height: float) -> int:
    if not isinstance(path, str) or not path.strip():
        raise ValueError("each ink path must be a non-empty string")
    if len(path) > MAX_INK_PATH_CHARS:
        raise ValueError(f"ink path must be at most {MAX_INK_PATH_CHARS} characters")
    tokens = path.split()
    if not tokens or tokens[0] != "M":
        raise ValueError("ink path must start with an M command")

    i = 0
    points = 0
    has_segment = False
    while i < len(tokens):
        cmd = tokens[i]
        arg_count = _INK_CMD_ARGS.get(cmd)
        if arg_count is None:
            raise ValueError(f"unsupported SVG path command: {cmd!r}")
        i += 1
        if i + arg_count > len(tokens):
            raise ValueError(f"incomplete arguments for SVG path command {cmd!r}")
        nums: list[float] = []
        for raw in tokens[i : i + arg_count]:
            if not _INK_NUM.fullmatch(raw):
                raise ValueError(f"invalid SVG path coordinate: {raw!r}")
            val = float(raw)
            if not math.isfinite(val):
                raise ValueError("SVG path coordinate must be finite")
            nums.append(val)
        i += arg_count
        for j in range(0, arg_count, 2):
            x, y = nums[j], nums[j + 1]
            if not (0.0 <= x <= width and 0.0 <= y <= height):
                raise ValueError("SVG path coordinate is outside page bounds")
            points += 1
        if cmd in ("L", "Q"):
            has_segment = True

    if not has_segment:
        raise ValueError("ink path must contain at least one drawing segment (L or Q)")
    return points


def _validate_ink_position(v: dict[str, Any]) -> None:
    rect = v.get("boundingRect")
    if not isinstance(rect, dict):
        raise ValueError("ink position requires a boundingRect object")
    for key in ("x1", "y1", "x2", "y2", "width", "height"):
        if not _is_finite_num(rect.get(key)):
            raise ValueError(f"boundingRect.{key} must be a finite number")
    width, height = float(rect["width"]), float(rect["height"])
    x1, y1, x2, y2 = float(rect["x1"]), float(rect["y1"]), float(rect["x2"]), float(rect["y2"])
    if width <= 0 or height <= 0:
        raise ValueError("boundingRect width and height must be positive")
    if not (0.0 <= x1 < x2 <= width and 0.0 <= y1 < y2 <= height):
        raise ValueError("boundingRect coordinates are out of range")
    page_num = rect.get("pageNumber")
    if not isinstance(page_num, int) or isinstance(page_num, bool) or page_num < 1:
        raise ValueError("boundingRect.pageNumber must be a positive integer")
    if "rects" in v and not isinstance(v["rects"], list):
        raise ValueError("position.rects must be a list")

    ink = v["ink"]
    if not isinstance(ink, dict):
        raise ValueError("position.ink must be an object")
    extra = set(ink) - _INK_KEYS
    if extra:
        raise ValueError(f"unexpected keys in position.ink: {sorted(extra)}")
    version = ink.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version != INK_VERSION:
        raise ValueError(f"position.ink.version must be {INK_VERSION}")
    stroke_width = ink.get("strokeWidth")
    if not _is_finite_num(stroke_width) or not (MIN_INK_STROKE_WIDTH <= float(stroke_width) <= MAX_INK_STROKE_WIDTH):
        raise ValueError(f"position.ink.strokeWidth must be between {MIN_INK_STROKE_WIDTH} and {MAX_INK_STROKE_WIDTH}")
    paths = ink.get("paths")
    if not isinstance(paths, list) or not (1 <= len(paths) <= MAX_INK_PATHS):
        raise ValueError(f"position.ink.paths must contain between 1 and {MAX_INK_PATHS} paths")
    total_points = 0
    for path in paths:
        total_points += _validate_ink_path(path, width, height)
        if total_points > MAX_INK_POINTS:
            raise ValueError(f"ink annotation exceeds maximum of {MAX_INK_POINTS} points")


def _reject_nul_in_json(v: Any) -> None:
    """jsonb cannot hold NUL (``\\u0000``) in any key or string value; reject it (422) instead of a database 500."""
    stack = [v]
    while stack:  # iterative: no recursion limit to hit on deeply nested input
        item = stack.pop()
        if isinstance(item, str):
            reject_nul(item)
        elif isinstance(item, dict):
            for key, value in item.items():
                reject_nul(key)
                stack.append(value)
        elif isinstance(item, list):
            stack.extend(item)


def _check_position_depth(v: dict[str, Any]) -> None:
    """Reject deeply nested ``position`` (422). Without this, ~255 levels were stored and then every response
    listing the annotation failed (pydantic's serialization depth limit, 500), and far deeper input hit
    ``RecursionError`` in ``json.dumps``. Real positions are at most ~3 levels deep."""
    stack: list[tuple[Any, int]] = [(v, 1)]
    while stack:  # iterative, and runs before json.dumps
        item, depth = stack.pop()
        if isinstance(item, (dict, list)):
            if depth > MAX_POSITION_DEPTH:
                raise ValueError(f"position must be nested at most {MAX_POSITION_DEPTH} levels deep")
            children = item.values() if isinstance(item, dict) else item
            stack.extend((child, depth + 1) for child in children)


def _check_position(v: dict[str, Any]) -> dict[str, Any]:
    _check_position_depth(v)
    if len(json.dumps(v, separators=(",", ":")).encode("utf-8")) > MAX_POSITION_BYTES:
        raise ValueError("position must be at most 64KB")
    _reject_nul_in_json(v)  # after the size check, so the walk is bounded by 64KB
    if "ink" in v:
        _validate_ink_position(v)
    return v


class AnnotationOut(BaseModel):
    id: uuid.UUID
    paper_id: uuid.UUID
    user_id: uuid.UUID
    user_display_name: str
    kind: AnnotationKind
    page_number: int
    position: dict[str, Any]
    content_text: str | None
    comment: str | None
    color: str
    created_at: datetime
    updated_at: datetime


class AnnotationCreate(BaseModel):
    kind: AnnotationKind
    page_number: int = Field(ge=1, le=MAX_PAGE_NUMBER)
    position: dict[str, Any]
    content_text: str | None = Field(default=None, max_length=20000)
    comment: str | None = Field(default=None, max_length=20000)
    color: str | None = Field(default=None, pattern=COLOR_PATTERN)

    _no_nul = field_validator("content_text", "comment")(reject_nul)

    @field_validator("position")
    @classmethod
    def _pos(cls, v: dict[str, Any]) -> dict[str, Any]:
        return _check_position(v)

    @model_validator(mode="after")
    def _check_ink_kind(self) -> "AnnotationCreate":
        if "ink" in self.position:
            if self.kind != AnnotationKind.area:
                raise ValueError("ink position is only allowed for area annotations")
            if self.position["boundingRect"]["pageNumber"] != self.page_number:
                raise ValueError("boundingRect.pageNumber must match page_number")
        return self


class AnnotationExportOut(BaseModel):
    """Preview of the Markdown that ``export-to-notes`` would append."""

    markdown: str
    count: int
    length: int
    already_in_notes: bool


class AnnotationExportIn(BaseModel):
    author: Literal["all", "me"] = "all"
    lang: Literal["en", "ja"] = "en"


class AnnotationExportResult(BaseModel):
    appended: bool
    count: int
    notes_length: int


class AnnotationPatch(BaseModel):
    comment: str | None = Field(default=None, max_length=20000)
    color: str | None = Field(default=None, pattern=COLOR_PATTERN)
    position: dict[str, Any] | None = None

    _no_nul = field_validator("comment")(reject_nul)

    @field_validator("position")
    @classmethod
    def _pos(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        return v if v is None else _check_position(v)
