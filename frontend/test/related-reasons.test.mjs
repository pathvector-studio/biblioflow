import { describe, it } from "node:test";
import assert from "node:assert/strict";
import React from "react";
import { formatReasonList, relatedReasons } from "@/lib/related-reasons";
import { RelatedTab } from "@/components/paper/related-tab";
import { makeQueryClient, renderWithProviders } from "./render-helper.mjs";

const WS_OWNER = { id: "ws-1", name: "Personal", slug: "personal", kind: "personal", role: "owner" };
const WS_VIEWER = { id: "ws-2", name: "Lab", slug: "lab", kind: "shared", role: "viewer" };

function makePaper(overrides = {}) {
  return {
    id: "p-1",
    workspace_id: "ws-1",
    identifier: "10.1000/main",
    identifier_type: "doi",
    citekey: "smith2026",
    title: "Main Paper",
    authors: [
      { family: "Smith", given: "Jane" },
      { family: "Tanaka", given: "Ken" },
    ],
    year: 2026,
    venue: "NeurIPS",
    publisher: null,
    doi: "10.1000/main",
    arxiv_id: null,
    abstract: null,
    bibtex: null,
    notes_md: "",
    tags: ["rag", "llm"],
    status: "reading",
    has_pdf: true,
    relative_file_path: "2026/10.1000_main.pdf",
    item_type: "paper",
    collection_ids: [],
    page_count: 12,
    retraction_status: null,
    retraction_dismissed: false,
    retraction_checked_at: null,
    retraction_dismissed_at: null,
    retraction_notices: [],
    updated_at: "2026-12-01T00:00:00Z",
    ...overrides,
  };
}

function makeRelated(overrides = {}) {
  return {
    id: "p-2",
    identifier: "10.1000/rel",
    citekey: "smith2025",
    title: "Related Paper",
    authors: [{ family: "Smith", given: "Jane" }],
    year: 2025,
    venue: "NeurIPS",
    tags: ["rag"],
    status: "read",
    has_pdf: true,
    relative_file_path: "2025/10.1000_rel.pdf",
    item_type: "paper",
    retraction_status: null,
    retraction_dismissed: false,
    related_at: "2026-12-02T00:00:00Z",
    ...overrides,
  };
}

describe("related-reasons.ts derivation", () => {
  it("detects shared authors, same venue, and shared tags case- and whitespace-insensitively", () => {
    const current = {
      authors: [
        { family: "Smith", given: "Jane" },
        { family: "Sato", given: null },
        { family: "Lee", given: "Min" },
      ],
      venue: "  NeurIPS  ",
      tags: ["RAG", "Graphs"],
    };
    const other = {
      authors: [
        { family: "  smith ", given: "jane" },
        { family: "sato", given: "" },
        { family: "Lee", given: "Jin" },
      ],
      venue: "neurips",
      tags: ["rag", "vision"],
    };
    assert.deepEqual(relatedReasons(current, other), [
      { kind: "shared_authors", authors: ["Jane Smith", "Sato"] },
      { kind: "same_venue", venue: "NeurIPS" },
      { kind: "shared_tags", tags: ["RAG"] },
    ]);
  });

  it("falls back to manual only when includeManual is true and no metadata overlaps", () => {
    const a = { authors: [{ family: "Alice", given: "A" }], venue: "ICML", tags: ["ml"] };
    const b = { authors: [{ family: "Bob", given: "B" }], venue: "ACL", tags: ["nlp"] };
    assert.deepEqual(relatedReasons(a, b), [{ kind: "manual" }]);
    assert.deepEqual(relatedReasons(a, b, { includeManual: false }), []);
  });

  it("ignores blank venues, blank tags, and deduplicates repeated authors/tags", () => {
    const a = {
      authors: [
        { family: "Smith", given: "Jane" },
        { family: "smith", given: "Jane" },
      ],
      venue: "   ",
      tags: ["rag", "RAG", "  "],
    };
    const b = {
      authors: [{ family: "Smith", given: "Jane" }],
      venue: " ",
      tags: ["rag"],
    };
    assert.deepEqual(relatedReasons(a, b), [
      { kind: "shared_authors", authors: ["Jane Smith"] },
      { kind: "shared_tags", tags: ["rag"] },
    ]);
  });

  it("formats capped lists cleanly", () => {
    assert.equal(formatReasonList(["A"]), "A");
    assert.equal(formatReasonList(["A", "B"]), "A, B");
    assert.equal(formatReasonList(["A", "B", "C", "D"]), "A, B +2");
  });
});

describe("RelatedTab reason display", () => {
  it("renders metadata-derived reasons and manual fallback in en and ja", () => {
    const paper = makePaper();
    const withOverlap = makeRelated({
      id: "p-2",
      title: "Overlap Paper",
      authors: [
        { family: "Smith", given: "Jane" },
        { family: "Tanaka", given: "Ken" },
      ],
      venue: "neurips",
      tags: ["RAG", "llm"],
    });
    const manualOnly = makeRelated({
      id: "p-3",
      title: "Manual Only Paper",
      authors: [{ family: "Other", given: "Pat" }],
      venue: "SIGCOMM",
      tags: ["networks"],
    });
    const qc = makeQueryClient({
      '["related","p-1"]': [withOverlap, manualOnly],
    });

    const htmlEn = renderWithProviders(React.createElement(RelatedTab, { paper }), {
      locale: "en",
      workspaces: [WS_OWNER],
      current: WS_OWNER,
      queryClient: qc,
    });
    assert.ok(htmlEn.includes("Shared author: Jane Smith, Ken Tanaka"));
    assert.ok(htmlEn.includes("Same venue: NeurIPS"));
    assert.ok(htmlEn.includes("Shared tag: rag, llm"));
    assert.ok(htmlEn.includes("Manually linked"));

    const htmlJa = renderWithProviders(React.createElement(RelatedTab, { paper }), {
      locale: "ja",
      workspaces: [WS_OWNER],
      current: WS_OWNER,
      queryClient: qc,
    });
    assert.ok(htmlJa.includes("共通著者: Jane Smith, Ken Tanaka"));
    assert.ok(htmlJa.includes("同じ掲載先: NeurIPS"));
    assert.ok(htmlJa.includes("共通タグ: rag, llm"));
    assert.ok(htmlJa.includes("手動で関連付け"));
  });

  it("caps long author/tag lists, escapes HTML, and respects viewer permissions", () => {
    const paper = makePaper({
      workspace_id: WS_VIEWER.id,
      authors: [
        { family: "A", given: "One" },
        { family: "B", given: "Two" },
        { family: "C", given: "Three" },
      ],
      venue: "<script>alert(1)</script>",
      tags: ["t1", "t2", "t3"],
    });
    const rel = makeRelated({
      authors: paper.authors,
      venue: "<script>alert(1)</script>",
      tags: ["t1", "t2", "t3"],
    });
    const qc = makeQueryClient({
      '["related","p-1"]': [rel],
    });

    const html = renderWithProviders(React.createElement(RelatedTab, { paper }), {
      locale: "en",
      workspaces: [WS_VIEWER],
      current: WS_VIEWER,
      queryClient: qc,
    });
    assert.ok(html.includes("Shared author: One A, Two B +1"));
    assert.ok(html.includes("Shared tag: t1, t2 +1"));
    assert.ok(!html.includes("<script>alert(1)</script>"));
    assert.ok(html.includes("&lt;script&gt;alert(1)&lt;/script&gt;"));
    assert.ok(!html.includes("Add a related paper"));
  });
});
