import { describe, it } from "node:test";
import assert from "node:assert/strict";
import React from "react";
import {
  displayAuthorName,
  libraryAuthorHref,
  libraryCollectionHref,
  libraryTagHref,
  resolvePaperCollections,
} from "@/lib/paper-links";
import { PaperMetaLinks } from "@/components/paper/paper-meta-links";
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
    tags: ["rag", "llm & agents"],
    status: "reading",
    has_pdf: true,
    relative_file_path: "2026/10.1000_main.pdf",
    item_type: "paper",
    collection_ids: ["col-2", "col-1"],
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

describe("paper-links.ts URL builders and collection resolver", () => {
  it("builds library filter URLs for authors, tags, and collections", () => {
    assert.equal(displayAuthorName({ family: "Smith", given: "Jane" }), "Jane Smith");
    assert.equal(displayAuthorName({ family: "Sato", given: null }), "Sato");
    assert.equal(displayAuthorName({ family: "  ", given: "  " }), "");

    assert.equal(libraryAuthorHref({ family: "Smith", given: "Jane" }), "/library?q=Jane+Smith");
    assert.equal(libraryAuthorHref({ family: "O'Connor & Co.", given: "A." }), "/library?q=A.+O%27Connor+%26+Co.");
    assert.equal(libraryAuthorHref({ family: "   ", given: "" }), null);

    const longName = "A".repeat(250);
    assert.equal(libraryAuthorHref({ family: longName, given: null }), `/library?q=${"A".repeat(200)}`);

    assert.equal(libraryTagHref("rag"), "/library?tag=rag");
    assert.equal(libraryTagHref("  llm & agents  "), "/library?tag=llm+%26+agents");
    assert.equal(libraryTagHref("   "), null);

    assert.equal(libraryCollectionHref("col-1"), "/library?collection=col-1");
    assert.equal(libraryCollectionHref("  "), null);
  });

  it("resolves paper collections in tree display order and ignores unknown IDs", () => {
    const all = [
      { id: "col-b", workspace_id: "ws-1", name: "Systems", parent_id: null, paper_count: 2 },
      { id: "col-a", workspace_id: "ws-1", name: "AI", parent_id: null, paper_count: 4 },
      { id: "col-a1", workspace_id: "ws-1", name: "RAG", parent_id: "col-a", paper_count: 1 },
    ];
    const resolved = resolvePaperCollections(["col-b", "col-missing", "col-a1"], all);
    assert.deepEqual(
      resolved.map((c) => c.id),
      ["col-a1", "col-b"],
    );
    assert.deepEqual(resolvePaperCollections([], all), []);
    assert.deepEqual(resolvePaperCollections(["col-a"], []), []);
  });
});

describe("PaperMetaLinks navigation rendering", () => {
  it("renders author, collection, and tag links to existing library filter URLs in en and ja", () => {
    const paper = makePaper();
    const collections = [
      { id: "col-1", workspace_id: "ws-1", name: "Reading List", parent_id: null, paper_count: 3 },
      { id: "col-2", workspace_id: "ws-1", name: "Survey", parent_id: "col-1", paper_count: 1 },
    ];
    const qc = makeQueryClient({
      '["collections","ws-1"]': collections,
    });

    const htmlEn = renderWithProviders(React.createElement(PaperMetaLinks, { paper }), {
      locale: "en",
      workspaces: [WS_OWNER],
      current: WS_OWNER,
      queryClient: qc,
    });
    assert.ok(htmlEn.includes('href="/library?q=Jane+Smith"'));
    assert.ok(htmlEn.includes('href="/library?q=Ken+Tanaka"'));
    assert.ok(htmlEn.includes('aria-label="Show papers by Jane Smith"'));
    assert.ok(htmlEn.includes("2026 · NeurIPS"));
    assert.ok(htmlEn.includes('href="/library?collection=col-1"'));
    assert.ok(htmlEn.includes('href="/library?collection=col-2"'));
    assert.ok(htmlEn.includes("Reading List"));
    assert.ok(htmlEn.includes("Survey"));
    assert.ok(htmlEn.includes('href="/library?tag=rag"'));
    assert.ok(htmlEn.includes('href="/library?tag=llm+%26+agents"'));

    const htmlJa = renderWithProviders(React.createElement(PaperMetaLinks, { paper }), {
      locale: "ja",
      workspaces: [WS_OWNER],
      current: WS_OWNER,
      queryClient: qc,
    });
    assert.ok(htmlJa.includes('aria-label="著者「Jane Smith」の論文一覧を見る"'));
    assert.ok(htmlJa.includes('aria-label="コレクション「Reading List」の論文一覧を見る"'));
    assert.ok(htmlJa.includes('aria-label="タグ「rag」の論文一覧を見る"'));
  });

  it("caps header author links at 3 with et al., deduplicates tags, escapes HTML, and works for viewers", () => {
    const paper = makePaper({
      workspace_id: WS_VIEWER.id,
      authors: [
        { family: "One", given: "A" },
        { family: "Two", given: "B" },
        { family: "Three", given: "C" },
        { family: "Four", given: "D" },
      ],
      tags: ["<script>x</script>", "<script>x</script>", "  "],
      collection_ids: ["col-x", "col-deleted"],
    });
    const qc = makeQueryClient({
      '["collections","ws-2"]': [
        { id: "col-x", workspace_id: "ws-2", name: "<b>Safe</b>", parent_id: null, paper_count: 1 },
      ],
    });

    const html = renderWithProviders(React.createElement(PaperMetaLinks, { paper }), {
      locale: "en",
      workspaces: [WS_VIEWER],
      current: WS_VIEWER,
      queryClient: qc,
    });
    assert.ok(html.includes('href="/library?q=A+One"'));
    assert.ok(html.includes('href="/library?q=B+Two"'));
    assert.ok(html.includes('href="/library?q=C+Three"'));
    assert.ok(!html.includes('href="/library?q=D+Four"'));
    assert.ok(html.includes(", et al."));
    assert.ok(!html.includes("<script>x</script>"));
    assert.ok(html.includes("&lt;script&gt;x&lt;/script&gt;"));
    assert.ok(html.includes("&lt;b&gt;Safe&lt;/b&gt;"));
    assert.ok(!html.includes("col-deleted"));
    assert.equal(html.match(/href="\/library\?tag=/g)?.length, 1);
  });

  it("renders empty markup when paper has no authors, year, venue, tags, or collections", () => {
    const empty = makePaper({
      authors: [],
      year: null,
      venue: null,
      tags: [],
      collection_ids: [],
    });
    const html = renderWithProviders(React.createElement(PaperMetaLinks, { paper: empty }), {
      locale: "en",
      workspaces: [WS_OWNER],
      current: WS_OWNER,
      queryClient: makeQueryClient(),
    });
    assert.equal(html, "");
  });
});
