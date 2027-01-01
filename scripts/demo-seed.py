#!/usr/bin/env python3
"""Idempotent synthetic demo seeder for Biblitide.

Populates a Biblitide instance with 100% fictional networking/operations research items
(synthetic multi-page PDFs, a wishlist book chapter, an ISBN book, nested collections, tags,
Markdown notes, PDF annotations, related-paper links, and saved searches) using only the
public HTTP API and Python's standard library. Makes no external network calls.

Usage (session auth, recommended — can create a shared demo workspace):
    BF_DEMO_PASSWORD='...' python3 scripts/demo-seed.py \\
        --url http://127.0.0.1:3195 --email demo@example.com

Usage (PAT auth against an existing workspace):
    BF_DEMO_PAT='...' python3 scripts/demo-seed.py \\
        --url http://127.0.0.1:3195 --pat-env BF_DEMO_PAT --workspace-id <uuid>
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import http.cookiejar
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request
import uuid

DEFAULT_WORKSPACE_NAME = "JANOG Demo Lab"
DEFAULT_SEARCH_KEYWORD = "bgp-evpn-fabric"


@dataclass(frozen=True)
class DemoAnnotation:
    kind: str  # "highlight" | "underline" | "area"
    page_number: int
    x1: float
    y1: float
    x2: float
    y2: float
    content_text: str | None
    comment: str
    color: str

    def to_payload(self) -> dict[str, Any]:
        rect = {
            "x1": self.x1,
            "y1": self.y1,
            "x2": self.x2,
            "y2": self.y2,
            "width": 612.0,
            "height": 792.0,
            "pageNumber": self.page_number,
        }
        return {
            "kind": self.kind,
            "page_number": self.page_number,
            "position": {"boundingRect": rect, "rects": [rect]},
            "content_text": self.content_text,
            "comment": self.comment,
            "color": self.color,
        }


@dataclass(frozen=True)
class DemoItem:
    key: str
    bibtex_type: str  # "article" | "phdthesis" | "incollection" | "book"
    title: str
    authors: tuple[tuple[str, str], ...]  # (family, given)
    year: int
    venue: str
    publisher: str | None
    abstract: str
    status: str  # "unread" | "reading" | "read" | "wishlist"
    tags: tuple[str, ...]
    collections: tuple[str, ...]
    notes_md: str
    isbn: str | None = None
    pdf_filename: str | None = None
    pdf_pages: tuple[tuple[tuple[int, str], ...], ...] = ()
    annotations: tuple[DemoAnnotation, ...] = ()


@dataclass(frozen=True)
class DemoCollection:
    name: str
    parent: str | None = None


@dataclass(frozen=True)
class DemoSavedSearch:
    name: str
    q: str | None = None
    tag: str | None = None
    year: int | None = None
    status: str | None = None


DEMO_COLLECTIONS: tuple[DemoCollection, ...] = (
    DemoCollection(name="Routing & BGP"),
    DemoCollection(name="RPKI & Security", parent="Routing & BGP"),
    DemoCollection(name="Data Center Fabrics"),
    DemoCollection(name="Operations & Telemetry"),
)

DEMO_ITEMS: tuple[DemoItem, ...] = (
    DemoItem(
        key="evpn-fabric",
        bibtex_type="article",
        title="Synthetic Study of BGP EVPN Fabric Convergence Under Link Flap",
        authors=(("Takahashi", "Aoi"), ("Kobayashi", "Ren")),
        year=2025,
        venue="Proceedings of the Fictional Network Operations Symposium (FNOS 2025)",
        publisher=None,
        abstract=(
            "We evaluate synthetic leaf-spine BGP EVPN topologies under controlled link flap "
            "events and measure route withdrawal latency with a graceful drain window."
        ),
        status="read",
        tags=("bgp", "evpn", "datacenter", "demo"),
        collections=("Data Center Fabrics", "Routing & BGP"),
        notes_md=(
            "## Key Takeaway (Demo Note)\n"
            "- Synthetic benchmark for `bgp-evpn-fabric` convergence in Clos topologies.\n"
            "- Maintenance drain window (`graceful-drain-window`) reduces blackhole duration.\n"
        ),
        pdf_filename="synthetic-evpn-fabric-convergence.pdf",
        pdf_pages=(
            (
                (16, "Synthetic Study of BGP EVPN Fabric Convergence Under Link Flap"),
                (11, "Aoi Takahashi, Ren Kobayashi - Fictional Network Operations Symposium (2025)"),
                (14, "Abstract"),
                (11, "This synthetic paper models a 2-tier clos-spine-leaf bgp-evpn-fabric under link flaps."),
                (11, "Controlled route withdrawal timers reduce transient packet loss during link maintenance."),
                (14, "1. Introduction"),
                (11, "Operators of large data center fabrics rely on BGP EVPN for tenant reachability."),
                (11, "During planned maintenance, abrupt interface shutdowns trigger unnecessary MAC mobility."),
                (11, "We analyze a deterministic graceful-drain-window before withdrawing Type-2 and Type-5 routes."),
            ),
            (
                (14, "2. Fabric Architecture"),
                (11, "Each synthetic pod connects 32 leaf switches to 4 spine routers using eBGP unnumbered."),
                (11, "BFD timers are tuned to 300ms x 3 while EVPN route reflectors enforce dampened updates."),
                (14, "3. Evaluation and Operational Checklist"),
                (11, "Applying graceful-drain-window before link isolation cut synthetic loss by 84 percent."),
                (11, "Checklist: verify BGP session hold timers, confirm ECMP rebalance, then drain traffic."),
            ),
        ),
        annotations=(
            DemoAnnotation(
                kind="highlight",
                page_number=1,
                x1=72.0,
                y1=160.0,
                x2=520.0,
                y2=196.0,
                content_text="Controlled route withdrawal timers reduce transient packet loss during link maintenance.",
                comment="EVPN route withdrawal timer comparison point (demo highlight)",
                color="#ffe066",
            ),
            DemoAnnotation(
                kind="underline",
                page_number=2,
                x1=72.0,
                y1=210.0,
                x2=520.0,
                y2=232.0,
                content_text="Applying graceful-drain-window before link isolation cut synthetic loss by 84 percent.",
                comment="Check graceful drain steps before maintenance (demo underline)",
                color="#74c0fc",
            ),
        ),
    ),
    DemoItem(
        key="rpki-rov",
        bibtex_type="article",
        title="Evaluating RPKI Route Origin Validation Fallback in Regional IXPs",
        authors=(("Sato", "Hana"), ("Watanabe", "Kaito"), ("Nakamura", "Mei")),
        year=2025,
        venue="Journal of Synthetic Internet Routing",
        publisher=None,
        abstract=(
            "A synthetic discrete-event study of RPKI-to-Router (RTR) cache outages at regional "
            "IXP route servers, comparing fail-open and hold-last-known policies."
        ),
        status="reading",
        tags=("bgp", "rpki", "security", "ixp", "demo"),
        collections=("RPKI & Security",),
        notes_md=(
            "## Reading Notes (Demo)\n"
            "- Compares `rpki-rov-fallback` policies when all RTR caches become unreachable.\n"
            "- Keep at least two independent validators per IXP route server.\n"
        ),
        pdf_filename="synthetic-rpki-rov-fallback.pdf",
        pdf_pages=(
            (
                (16, "Evaluating RPKI Route Origin Validation Fallback in Regional IXPs"),
                (11, "Hana Sato, Kaito Watanabe, Mei Nakamura - Journal of Synthetic Internet Routing (2025)"),
                (14, "Abstract"),
                (11, "We study rpki-rov-fallback behavior on an ixp-route-server when RTR caches disconnect."),
                (11, "Extending rtr-session-hold timers avoids premature invalidation during validator restarts."),
                (14, "1. Background"),
                (11, "Regional IXP route servers drop RPKI Invalid prefixes while preserving NotFound routes."),
                (11, "Operator runbooks require predictable failover when redundant RTR sessions flap."),
            ),
            (
                (14, "2. Cache Failover Model"),
                (11, "Two independent synthetic validators feed each route server over isolated management VLANs."),
                (11, "Stale cache retention for 3600 seconds bridges rolling validator upgrades safely."),
                (14, "3. Measurement Summary"),
                (11, "Zero false-positive prefix drops occurred under simulated 20-minute validator maintenance."),
            ),
        ),
        annotations=(
            DemoAnnotation(
                kind="highlight",
                page_number=1,
                x1=72.0,
                y1=160.0,
                x2=520.0,
                y2=196.0,
                content_text="Extending rtr-session-hold timers avoids premature invalidation during validator restarts.",
                comment="RTR cache expiry fail-open design note (demo highlight)",
                color="#ffe066",
            ),
            DemoAnnotation(
                kind="area",
                page_number=2,
                x1=72.0,
                y1=120.0,
                x2=480.0,
                y2=240.0,
                content_text=None,
                comment="Area annotation demo on failover model section",
                color="#b2f2bb",
            ),
        ),
    ),
    DemoItem(
        key="telemetry-ring",
        bibtex_type="article",
        title="Low-Overhead Streaming Telemetry with Ring-Buffer Sampling",
        authors=(("Ito", "Sora"), ("Yamamoto", "Yui")),
        year=2024,
        venue="Fictional Workshop on Network Observability",
        publisher=None,
        abstract=(
            "A synthetic evaluation of fixed-memory ring-buffer sampling for gNMI streaming "
            "telemetry collectors capturing sub-second microburst windows."
        ),
        status="unread",
        tags=("telemetry", "observability", "operations", "demo"),
        collections=("Operations & Telemetry",),
        notes_md=(
            "## To Read\n"
            "- Check `telemetry-ringbuffer` collector memory bounds under 100ms sampling intervals.\n"
        ),
        pdf_filename="synthetic-telemetry-ringbuffer.pdf",
        pdf_pages=(
            (
                (16, "Low-Overhead Streaming Telemetry with Ring-Buffer Sampling"),
                (11, "Sora Ito, Yui Yamamoto - Fictional Workshop on Network Observability (2024)"),
                (14, "Abstract"),
                (11, "High-frequency gnmi-collector pipelines risk drops during a microburst-window."),
                (11, "Our telemetry-ringbuffer sampler retains anomaly windows within a fixed 64MB heap."),
                (14, "1. Motivation"),
                (11, "SNMP 5-minute polling hides sub-second egress queue spikes on 400G uplinks."),
            ),
            (
                (14, "2. Ring-Buffer Design"),
                (11, "Interface counters stream into lock-free slots and flush to disk only on threshold crossings."),
                (14, "3. Queue Depth Results"),
                (11, "Synthetic traces captured 99.4 percent of microburst-window events with under 3 percent CPU."),
            ),
        ),
    ),
    DemoItem(
        key="anycast-drain",
        bibtex_type="phdthesis",
        title="Deterministic Anycast Drain Orchestration for Edge PoPs",
        authors=(("Suzuki", "Haruto"),),
        year=2024,
        venue="Department of Synthetic Network Engineering, Example Institute",
        publisher="Example Institute",
        abstract=(
            "Synthetic dissertation investigating BGP graceful shutdown communities and staged "
            "anycast drain windows for zero-downtime edge PoP migrations."
        ),
        status="read",
        tags=("anycast", "operations", "bgp", "demo"),
        collections=("Operations & Telemetry", "Routing & BGP"),
        notes_md=(
            "## Summary (Thesis Item Demo)\n"
            "- Demonstrates `@phdthesis` item type alongside standard papers.\n"
            "- Uses `gshut-community` (65535:0) before withdrawing anycast prefixes (`anycast-drain-window`).\n"
        ),
        pdf_filename="synthetic-anycast-drain-orchestration.pdf",
        pdf_pages=(
            (
                (16, "Deterministic Anycast Drain Orchestration for Edge PoPs"),
                (11, "Haruto Suzuki - Department of Synthetic Network Engineering, Example Institute (2024)"),
                (14, "Abstract"),
                (11, "Edge operators perform edge-pop-migration by combining gshut-community with staged timers."),
                (11, "An automated anycast-drain-window shifts long-lived TCP flows without resets."),
                (14, "1. Problem Statement"),
                (11, "Abruptly withdrawing an anycast /24 causes immediate mid-flow resets across upstream peers."),
            ),
            (
                (14, "2. Drain Protocol"),
                (11, "Step 1: advertise gshut-community 65535:0. Step 2: wait 180 seconds for flow decay."),
                (11, "Step 3: verify residual packet rate below threshold, then withdraw the prefix."),
                (14, "3. Field Replay"),
                (11, "Synthetic replay across 12 PoPs reduced connection resets by 97 percent."),
            ),
        ),
    ),
    DemoItem(
        key="optical-wishlist",
        bibtex_type="incollection",
        title="Packet Optical Integration Patterns for Metro Ring Operators",
        authors=(("Yoshida", "Nana"), ("Kato", "Toma")),
        year=2026,
        venue="Handbook of Fictional Transport Networks",
        publisher="Example Technical Press",
        abstract=(
            "Synthetic book chapter outlining coherent pluggable optics management and shared "
            "risk link group (SRLG) planning for metro transport rings."
        ),
        status="wishlist",
        tags=("optical", "metro", "wishlist", "demo"),
        collections=("Operations & Telemetry",),
        notes_md=(
            "## Wishlist Entry (No PDF)\n"
            "- Demonstrates metadata-only wishlist management and `@incollection` (chapter) item type.\n"
        ),
    ),
    DemoItem(
        key="as-ops-book",
        bibtex_type="book",
        title="Practical Autonomous System Operations (Synthetic Edition)",
        authors=(("Tanaka", "Kenji"), ("Mori", "Rina")),
        year=2023,
        venue="",
        publisher="Example Technical Press",
        abstract="",
        status="reading",
        tags=("bgp", "operations", "book", "demo"),
        collections=("Routing & BGP",),
        notes_md=(
            "## Book Entry (ISBN Demo)\n"
            "- Registered via `POST /api/v1/books` with synthetic ISBN `9780000000019`.\n"
            "- Exports as `@book` in BibTeX and formats cleanly in IEEE / APA bibliographies.\n"
        ),
        isbn="9780000000019",
    ),
)

DEMO_RELATIONS: tuple[tuple[str, str], ...] = (
    ("evpn-fabric", "anycast-drain"),
    ("rpki-rov", "anycast-drain"),
    ("rpki-rov", "as-ops-book"),
)

DEMO_SAVED_SEARCHES: tuple[DemoSavedSearch, ...] = (
    DemoSavedSearch(name="BGP & RPKI", tag="bgp"),
    DemoSavedSearch(name="Reading Queue", status="reading"),
    DemoSavedSearch(name="2025 Papers", year=2025),
)


class SeedError(RuntimeError):
    """Raised when seeding fails with a user-actionable message."""


def _pdf_escape(text: str) -> str:
    ascii_text = text.encode("ascii", "replace").decode("ascii")
    return ascii_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_synthetic_pdf(pages: tuple[tuple[tuple[int, str], ...], ...]) -> bytes:
    """Build a minimal valid multi-page PDF 1.4 using standard Helvetica (no external libs)."""
    if not pages:
        raise ValueError("at least one page is required")

    # Object 1: Catalog, Object 2: Pages, Object 3: Helvetica Font
    # Per page i (0-based): Page object = 4 + 2*i, Content stream object = 5 + 2*i
    page_obj_ids = [4 + 2 * i for i in range(len(pages))]
    kids = " ".join(f"{pid} 0 R" for pid in page_obj_ids)
    objs: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode("ascii"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]

    for idx, lines in enumerate(pages):
        content_id = 5 + 2 * idx
        stream_parts: list[str] = ["BT"]
        y = 740
        for font_size, line in lines:
            escaped = _pdf_escape(line)
            stream_parts.append(f"/F1 {font_size} Tf 1 0 0 1 72 {y} Tm ({escaped}) Tj")
            y -= max(18, font_size + 8)
            if y < 72:
                break
        stream_parts.append("ET")
        stream = ("\n".join(stream_parts) + "\n").encode("ascii")
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Contents {content_id} 0 R /Resources << /Font << /F1 3 0 R >> >> >>".encode("ascii")
        )
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"endstream")

    pdf = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for num, body in enumerate(objs, start=1):
        offsets.append(len(pdf))
        pdf += f"{num} 0 obj\n".encode("ascii") + body + b"\nendobj\n"
    xref_pos = len(pdf)
    pdf += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii")
    for off in offsets:
        pdf += f"{off:010d} 00000 n \n".encode("ascii")
    pdf += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    return bytes(pdf)


def _bib_escape(value: str) -> str:
    return value.replace("{", "(").replace("}", ")")


def build_demo_bibtex(items: tuple[DemoItem, ...] = DEMO_ITEMS) -> bytes:
    """Render all non-book synthetic items as BibTeX (no DOI/arXiv so Biblitide never queries upstream)."""
    entries: list[str] = []
    for item in items:
        if item.bibtex_type == "book":
            continue
        author_str = " and ".join(f"{family}, {given}" for family, given in item.authors)
        citekey = f"demo_{item.key.replace('-', '_')}_{item.year}"
        fields: list[tuple[str, str]] = [
            ("title", _bib_escape(item.title)),
            ("author", _bib_escape(author_str)),
            ("year", str(item.year)),
        ]
        if item.bibtex_type == "phdthesis":
            fields.append(("school", _bib_escape(item.venue)))
        elif item.bibtex_type == "incollection":
            fields.append(("booktitle", _bib_escape(item.venue)))
        else:
            fields.append(("journal", _bib_escape(item.venue)))
        if item.publisher:
            fields.append(("publisher", _bib_escape(item.publisher)))
        if item.abstract:
            fields.append(("abstract", _bib_escape(item.abstract)))
        if item.tags:
            fields.append(("keywords", ", ".join(item.tags)))
        body = ",\n".join(f"  {k} = {{{v}}}" for k, v in fields)
        entries.append(f"@{item.bibtex_type}{{{citekey},\n{body}\n}}")
    return ("\n\n".join(entries) + "\n").encode("utf-8")


def _default_origin(base_url: str) -> str:
    parsed = urllib.parse.urlsplit(base_url)
    host = parsed.hostname or "localhost"
    if host == "127.0.0.1":
        host = "localhost"
    port = f":{parsed.port}" if parsed.port else ""
    return f"{parsed.scheme}://{host}{port}"


def _encode_multipart(fields: dict[str, str], file_field: str, filename: str, content_type: str, data: bytes) -> tuple[bytes, str]:
    boundary = f"bf-demo-{uuid.uuid4().hex}"
    parts: list[bytes] = []
    for k, v in fields.items():
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8")
        )
    parts.append(
        (
            f"--{boundary}\r\n"
            f"Content-Disposition: form-data; name=\"{file_field}\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
        + data
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


class ApiClient:
    """Minimal HTTP client for Biblitide /api/v1 using only urllib + cookiejar."""

    def __init__(
        self,
        base_url: str,
        *,
        origin: str | None = None,
        pat: str | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_base = f"{self.base_url}/api/v1"
        self.origin = origin or _default_origin(self.base_url)
        self._pat = pat
        self.timeout = timeout
        self._cookies = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self._cookies))

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        raw_body: bytes | None = None,
        content_type: str | None = None,
    ) -> tuple[int, Any]:
        url = f"{self.api_base}{path}"
        headers: dict[str, str] = {"Accept": "application/json"}
        if self._pat:
            headers["Authorization"] = f"Bearer {self._pat}"
        else:
            headers["Origin"] = self.origin

        data: bytes | None = None
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif raw_body is not None:
            data = raw_body
            if content_type:
                headers["Content-Type"] = content_type

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                status = resp.status
                body = resp.read()
        except urllib.error.HTTPError as exc:
            status = exc.code
            body = exc.read()
        except urllib.error.URLError as exc:
            raise SeedError(f"Cannot reach {url}: {exc.reason}") from exc

        parsed: Any = None
        if body:
            try:
                parsed = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                parsed = body.decode("utf-8", "replace")
        return status, parsed

    def login(self, email: str, password: str) -> None:
        status, body = self.request("POST", "/auth/login", json_body={"email": email, "password": password})
        if status != 200:
            detail = body.get("detail") if isinstance(body, dict) else status
            raise SeedError(f"Login failed for {email} (HTTP {status}: {detail})")


@dataclass
class SeedReport:
    workspace_id: str
    workspace_name: str
    workspace_created: bool = False
    collections_created: int = 0
    collections_existing: int = 0
    papers_created: int = 0
    papers_existing: int = 0
    pdfs_uploaded: int = 0
    pdfs_existing: int = 0
    papers_patched: int = 0
    annotations_created: int = 0
    annotations_existing: int = 0
    relations_linked: int = 0
    saved_searches_created: int = 0
    saved_searches_existing: int = 0
    indexed_ready: int = 0
    search_hits: int | None = None
    pat_written: str | None = None
    warnings: list[str] = field(default_factory=list)


def _expect(status: int, expected: tuple[int, ...], action: str, body: Any) -> None:
    if status not in expected:
        detail = body.get("detail") if isinstance(body, dict) else str(body)[:200]
        raise SeedError(f"{action} failed (HTTP {status}: {detail})")


def _norm_title(title: str) -> str:
    return " ".join(title.split()).lower()


def _write_secret_file(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, content.encode("utf-8"))
    finally:
        os.close(fd)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def seed_demo(
    client: Any,
    *,
    workspace_name: str = DEFAULT_WORKSPACE_NAME,
    workspace_id: str | None = None,
    wait_index_seconds: float = 60.0,
    poll_interval: float = 1.0,
    create_pat_path: Path | None = None,
    pat_name: str = "demo-mcp",
    pat_days: int = 7,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> SeedReport:
    """Idempotently seed the synthetic JANOG demo dataset into a Biblitide instance."""
    # 1. Resolve or create workspace
    status, workspaces = client.request("GET", "/workspaces")
    _expect(status, (200,), "List workspaces", workspaces)
    if not isinstance(workspaces, list):
        raise SeedError("Unexpected /workspaces response")

    ws: dict[str, Any] | None = None
    ws_created = False
    if workspace_id:
        for w in workspaces:
            if w.get("id") == workspace_id:
                ws = w
                break
        if ws is None:
            raise SeedError(f"Workspace {workspace_id} not found or not accessible")
    else:
        for w in workspaces:
            if w.get("name") == workspace_name:
                ws = w
                break
        if ws is None:
            status, created_ws = client.request("POST", "/workspaces", json_body={"name": workspace_name})
            if status == 403:
                raise SeedError(
                    f"Cannot create workspace '{workspace_name}' with a PAT (HTTP 403). "
                    "Use session auth (--email + BF_DEMO_PASSWORD) or pass --workspace-id for an existing workspace."
                )
            _expect(status, (201,), f"Create workspace '{workspace_name}'", created_ws)
            ws = created_ws
            ws_created = True

    ws_id = str(ws["id"])
    report = SeedReport(
        workspace_id=ws_id,
        workspace_name=str(ws["name"]),
        workspace_created=ws_created,
    )

    # 2. Ensure nested collections
    status, existing_cols = client.request("GET", f"/collections?workspace_id={ws_id}")
    _expect(status, (200,), "List collections", existing_cols)
    col_by_key: dict[tuple[str, str | None], str] = {}
    for c in existing_cols:
        col_by_key[(c["name"], c.get("parent_id"))] = c["id"]

    col_id_by_name: dict[str, str] = {}
    for col in DEMO_COLLECTIONS:
        parent_id = col_id_by_name[col.parent] if col.parent else None
        key = (col.name, parent_id)
        if key in col_by_key:
            col_id_by_name[col.name] = col_by_key[key]
            report.collections_existing += 1
        else:
            payload: dict[str, Any] = {"workspace_id": ws_id, "name": col.name}
            if parent_id is not None:
                payload["parent_id"] = parent_id
            status, created_col = client.request("POST", "/collections", json_body=payload)
            _expect(status, (201,), f"Create collection '{col.name}'", created_col)
            col_id_by_name[col.name] = created_col["id"]
            col_by_key[key] = created_col["id"]
            report.collections_created += 1

    # 3. Import non-book items via BibTeX (idempotent, zero external network calls)
    bib_bytes = build_demo_bibtex(DEMO_ITEMS)
    body, ctype = _encode_multipart(
        {"workspace_id": ws_id},
        "file",
        "demo-seed.bib",
        "application/x-bibtex",
        bib_bytes,
    )
    status, import_res = client.request("POST", "/imports", raw_body=body, content_type=ctype)
    _expect(status, (200,), "Import synthetic BibTeX", import_res)
    report.papers_created += int(import_res.get("new", 0))
    report.papers_existing += int(import_res.get("matched", 0))

    # 4. Ensure synthetic book via POST /books (no external lookup)
    status, light_papers = client.request("GET", f"/papers/light?workspace_id={ws_id}&limit=200")
    _expect(status, (200,), "List papers", light_papers)
    by_title = {_norm_title(p["title"]): p for p in light_papers}
    by_identifier = {p.get("identifier"): p for p in light_papers}

    for item in DEMO_ITEMS:
        if item.bibtex_type != "book":
            continue
        if item.isbn in by_identifier or _norm_title(item.title) in by_title:
            report.papers_existing += 1
            continue
        book_payload = {
            "isbn": item.isbn,
            "title": item.title,
            "authors": [{"family": f, "given": g} for f, g in item.authors],
            "year": item.year,
            "publisher": item.publisher,
            "workspace_id": ws_id,
            "tags": list(item.tags),
            "status": item.status,
        }
        status, created_book = client.request("POST", "/books", json_body=book_payload)
        if status == 409:
            report.papers_existing += 1
        else:
            _expect(status, (201,), f"Create synthetic book '{item.title}'", created_book)
            report.papers_created += 1

    # Refresh paper list after BibTeX import + book creation
    status, light_papers = client.request("GET", f"/papers/light?workspace_id={ws_id}&limit=200")
    _expect(status, (200,), "Refresh paper list", light_papers)
    by_title = {_norm_title(p["title"]): p for p in light_papers}

    item_paper_ids: dict[str, str] = {}
    pdf_paper_ids: list[str] = []

    # 5. Attach synthetic PDFs where missing, then ensure status/tags/collections/notes
    for item in DEMO_ITEMS:
        light = by_title.get(_norm_title(item.title))
        if light is None:
            raise SeedError(f"Expected seeded paper '{item.title}' was not found in workspace {ws_id}")
        paper_id = str(light["id"])
        item_paper_ids[item.key] = paper_id

        if item.pdf_pages:
            pdf_paper_ids.append(paper_id)
            if light.get("has_pdf"):
                report.pdfs_existing += 1
            else:
                pdf_bytes = build_synthetic_pdf(item.pdf_pages)
                up_body, up_ctype = _encode_multipart(
                    {"workspace_id": ws_id, "paper_id": paper_id, "status": item.status},
                    "file",
                    item.pdf_filename or f"{item.key}.pdf",
                    "application/pdf",
                    pdf_bytes,
                )
                status, up_res = client.request("POST", "/papers/upload", raw_body=up_body, content_type=up_ctype)
                _expect(status, (201,), f"Upload synthetic PDF for '{item.key}'", up_res)
                report.pdfs_uploaded += 1

        # Fetch detail to patch only what differs (preserves idempotency)
        status, detail = client.request("GET", f"/papers/{paper_id}")
        _expect(status, (200,), f"Fetch detail for '{item.key}'", detail)

        desired_cols = sorted(col_id_by_name[name] for name in item.collections)
        current_cols = sorted(str(cid) for cid in detail.get("collection_ids", []))
        desired_tags = sorted(t.lower() for t in item.tags)
        current_tags = sorted(t.lower() for t in detail.get("tags", []))

        patch: dict[str, Any] = {}
        if detail.get("status") != item.status:
            patch["status"] = item.status
        if current_tags != desired_tags:
            patch["tags"] = list(item.tags)
        if current_cols != desired_cols:
            patch["collection_ids"] = desired_cols
        if (detail.get("notes_md") or "") != item.notes_md:
            patch["notes_md"] = item.notes_md

        if patch:
            status, patched = client.request("PATCH", f"/papers/{paper_id}", json_body=patch)
            _expect(status, (200,), f"Update demo fields for '{item.key}'", patched)
            report.papers_patched += 1

        # 6. Ensure annotations (deduped by kind, page_number, comment)
        if item.annotations:
            status, existing_anns = client.request("GET", f"/papers/{paper_id}/annotations")
            _expect(status, (200,), f"List annotations for '{item.key}'", existing_anns)
            have_anns = {
                (a.get("kind"), a.get("page_number"), a.get("comment") or "")
                for a in existing_anns
            }
            for ann in item.annotations:
                sig = (ann.kind, ann.page_number, ann.comment)
                if sig in have_anns:
                    report.annotations_existing += 1
                else:
                    status, created_ann = client.request(
                        "POST", f"/papers/{paper_id}/annotations", json_body=ann.to_payload()
                    )
                    _expect(status, (201,), f"Create annotation on '{item.key}'", created_ann)
                    have_anns.add(sig)
                    report.annotations_created += 1

    # 7. Link related papers (PUT is idempotent)
    for key_a, key_b in DEMO_RELATIONS:
        id_a, id_b = item_paper_ids[key_a], item_paper_ids[key_b]
        status, rel_res = client.request("PUT", f"/papers/{id_a}/related/{id_b}")
        _expect(status, (200, 201), f"Link related papers {key_a} <-> {key_b}", rel_res)
        report.relations_linked += 1

    # 8. Ensure saved searches (deduped by name)
    status, existing_ss = client.request("GET", f"/workspaces/{ws_id}/saved-searches")
    _expect(status, (200,), "List saved searches", existing_ss)
    have_ss = {s["name"] for s in existing_ss}
    for ss in DEMO_SAVED_SEARCHES:
        if ss.name in have_ss:
            report.saved_searches_existing += 1
            continue
        ss_payload: dict[str, Any] = {"name": ss.name}
        if ss.q is not None:
            ss_payload["q"] = ss.q
        if ss.tag is not None:
            ss_payload["tag"] = ss.tag
        if ss.year is not None:
            ss_payload["year"] = ss.year
        if ss.status is not None:
            ss_payload["status"] = ss.status
        status, created_ss = client.request("POST", f"/workspaces/{ws_id}/saved-searches", json_body=ss_payload)
        _expect(status, (201,), f"Create saved search '{ss.name}'", created_ss)
        report.saved_searches_created += 1

    # 9. Wait for worker indexing & verify keyword search
    if wait_index_seconds > 0 and pdf_paper_ids:
        deadline = time.monotonic() + wait_index_seconds
        pending = list(pdf_paper_ids)
        while pending:
            still_pending: list[str] = []
            for pid in pending:
                status, detail = client.request("GET", f"/papers/{pid}")
                _expect(status, (200,), f"Poll index status for {pid}", detail)
                state = detail.get("index_status")
                if state == "ready":
                    report.indexed_ready += 1
                elif state == "failed":
                    raise SeedError(f"PDF indexing failed for paper {pid}")
                else:
                    still_pending.append(pid)
            pending = still_pending
            if not pending:
                break
            if time.monotonic() >= deadline:
                raise SeedError(
                    f"Timed out waiting for PDF indexing after {wait_index_seconds:.0f}s "
                    f"({len(pending)} paper(s) still pending; check biblioflow-worker logs)"
                )
            sleep_fn(poll_interval)

        q = urllib.parse.quote(DEFAULT_SEARCH_KEYWORD)
        status, hits = client.request("GET", f"/search?q={q}&mode=keyword&workspace_id={ws_id}")
        _expect(status, (200,), "Verify keyword search", hits)
        report.search_hits = len(hits) if isinstance(hits, list) else 0

    # 10. Optionally create a read-only demo PAT and save to a 0600 file (never printed)
    if create_pat_path is not None:
        status, tok = client.request(
            "POST",
            "/tokens",
            json_body={"name": pat_name, "scopes": ["read:papers"], "expires_in_days": pat_days},
        )
        if status == 403:
            raise SeedError("Creating a PAT requires session authentication (--email + password env).")
        _expect(status, (201,), "Create demo PAT", tok)
        token_value = tok.get("token")
        if not isinstance(token_value, str) or not token_value:
            raise SeedError("Token endpoint did not return a token")
        _write_secret_file(
            create_pat_path,
            f"BIBLITIDE_URL={client.base_url}\nBIBLITIDE_TOKEN={token_value}\n",
        )
        report.pat_written = str(create_pat_path)

    return report


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description="Idempotently seed a Biblitide instance with synthetic JANOG demo data (no external network)."
    )
    ap.add_argument(
        "--url",
        default=os.environ.get("BIBLITIDE_URL") or os.environ.get("BIBLIOFLOW_URL") or "http://127.0.0.1:3000",
        help="Biblitide base URL (default: $BIBLITIDE_URL, $BIBLIOFLOW_URL, or http://127.0.0.1:3000)",
    )
    ap.add_argument("--origin", default=None, help="Origin header for cookie auth (default: derived from --url)")
    ap.add_argument("--email", default="demo@example.com", help="Demo user email for session login")
    ap.add_argument(
        "--password-env",
        dest="env_var_name",
        default="BF_DEMO_PASSWORD",
        help="Environment variable holding the demo user password (default: BF_DEMO_PASSWORD)",
    )
    ap.add_argument(
        "--pat-env",
        default=None,
        help="Use a Personal Access Token from this environment variable instead of session login",
    )
    ap.add_argument(
        "--workspace",
        default=DEFAULT_WORKSPACE_NAME,
        help=f"Target shared workspace name (default: {DEFAULT_WORKSPACE_NAME!r})",
    )
    ap.add_argument("--workspace-id", default=None, help="Existing workspace UUID (overrides --workspace)")
    ap.add_argument(
        "--wait-index",
        type=float,
        default=60.0,
        help="Seconds to wait for worker PDF indexing (0 to skip; default: 60)",
    )
    ap.add_argument(
        "--pat-out",
        type=Path,
        default=None,
        help="Optional path (written 0600) to store a freshly created read-only PAT for MCP demos",
    )
    ap.add_argument("--pat-name", default="demo-mcp", help="Name for the optional demo PAT (default: demo-mcp)")
    ap.add_argument("--pat-days", type=int, default=7, help="Expiry in days for the optional demo PAT (default: 7)")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.wait_index < 0:
        print("Error: --wait-index must be >= 0", file=sys.stderr)
        return 2
    if args.pat_days < 1 or args.pat_days > 3650:
        print("Error: --pat-days must be between 1 and 3650", file=sys.stderr)
        return 2

    pat: str | None = None
    password: str | None = None
    if args.pat_env:
        pat = os.environ.get(args.pat_env, "")
        if not pat:
            print(f"Error: environment variable {args.pat_env} is empty or unset", file=sys.stderr)
            return 2
    else:
        env_var_name = args.env_var_name
        password = os.environ.get(env_var_name, "")
        if not password:
            print(
                f"Error: environment variable {env_var_name} is empty or unset "
                "(set it or pass --pat-env)",
                file=sys.stderr,
            )
            return 2

    client = ApiClient(args.url, origin=args.origin, pat=pat)
    try:
        if pat is None:
            assert password is not None
            client.login(args.email, password)
        report = seed_demo(
            client,
            workspace_name=args.workspace,
            workspace_id=args.workspace_id,
            wait_index_seconds=args.wait_index,
            create_pat_path=args.pat_out,
            pat_name=args.pat_name,
            pat_days=args.pat_days,
        )
    except SeedError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(
        f"Demo seed complete for workspace '{report.workspace_name}' ({report.workspace_id})"
        f"{' [created]' if report.workspace_created else ' [existing]'}"
    )
    print(f"  Collections:    +{report.collections_created} created, {report.collections_existing} existing")
    print(f"  Items:          +{report.papers_created} created, {report.papers_existing} existing ({report.papers_patched} updated)")
    print(f"  Synthetic PDFs: +{report.pdfs_uploaded} uploaded, {report.pdfs_existing} existing")
    print(f"  Annotations:    +{report.annotations_created} created, {report.annotations_existing} existing")
    print(f"  Related links:  {report.relations_linked} ensured")
    print(f"  Saved searches: +{report.saved_searches_created} created, {report.saved_searches_existing} existing")
    if report.search_hits is not None:
        print(f"  Indexed PDFs:   {report.indexed_ready} ready (keyword '{DEFAULT_SEARCH_KEYWORD}': {report.search_hits} hit(s))")
    if report.pat_written:
        print(f"  Demo PAT env:   written to {report.pat_written} (mode 0600, value not printed)")
    print("  Try searching:  bgp-evpn-fabric | rpki-rov-fallback | telemetry-ringbuffer | anycast-drain-window")
    return 0


if __name__ == "__main__":
    sys.exit(main())
