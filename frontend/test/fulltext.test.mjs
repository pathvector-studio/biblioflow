import { describe, it } from "node:test";
import assert from "node:assert/strict";
import React from "react";
import { ApiError } from "@/lib/api";
import { groupHitsByPaper, highlightParts, hitHref } from "@/lib/search";
import { FulltextResults } from "@/components/library/fulltext-results";
import { fmt } from "../lib/i18n/index.tsx";
import { en } from "../lib/i18n/en.ts";
import { makeQueryClient, renderWithProviders } from "./render-helper.mjs";

const WS = "00000000-0000-0000-0000-0000000000aa";

function hit(paper, chunk, page = 1, extra = {}) {
  return {
    paper_id: paper,
    workspace_id: WS,
    title: `Paper ${paper}`,
    year: 2024,
    citekey: null,
    chunk_id: chunk,
    page_number: page,
    section: null,
    snippet: "BGP routing in Clos fabrics",
    score: 1,
    matched: ["keyword"],
    ...extra,
  };
}

describe("groupHitsByPaper", () => {
  it("keeps the order of each paper's best hit and caps hits per paper", () => {
    const hits = [hit("a", "1"), hit("b", "2"), hit("a", "3"), hit("a", "4"), hit("a", "5"), hit("b", "6")];
    const groups = groupHitsByPaper(hits);
    assert.deepEqual(
      groups.map((g) => [g.paperId, g.hits.map((h) => h.chunk_id)]),
      [
        ["a", ["1", "3", "4"]],
        ["b", ["2", "6"]],
      ],
    );
    assert.deepEqual(groupHitsByPaper([]), []);
    assert.equal(groupHitsByPaper(hits, 1)[0].hits.length, 1);
  });
});

describe("hitHref", () => {
  it("links to the page and the chunk that the paper view highlights", () => {
    assert.equal(hitHref({ paper_id: "p1", page_number: 4, chunk_id: "c9" }), "/papers/p1?page=4&hl=c9");
  });
});

describe("highlightParts", () => {
  it("marks every case-insensitive occurrence of the query words", () => {
    assert.deepEqual(highlightParts("BGP and bgp in Clos", "bgp clos"), [
      { text: "BGP", match: true },
      { text: " and ", match: false },
      { text: "bgp", match: true },
      { text: " in ", match: false },
      { text: "Clos", match: true },
    ]);
  });

  it("treats regex characters literally and ignores 1-character words", () => {
    assert.deepEqual(highlightParts("cost is O(n) here", "O(n) a"), [
      { text: "cost is ", match: false },
      { text: "O(n)", match: true },
      { text: " here", match: false },
    ]);
    assert.deepEqual(highlightParts("abc", "x"), [{ text: "abc", match: false }]);
    assert.deepEqual(highlightParts("", "abc"), []);
  });

  it("prefers the longer word when two words overlap", () => {
    assert.deepEqual(highlightParts("routing", "rout routing"), [{ text: "routing", match: true }]);
  });
});

describe("FulltextResults", () => {
  const key = (q) => JSON.stringify(["fulltext", WS, q]);

  it("renders nothing for queries shorter than 2 characters", () => {
    assert.equal(renderWithProviders(React.createElement(FulltextResults, { workspaceId: WS, q: " a " })), "");
  });

  it("groups hits per paper with page links that jump to the chunk", () => {
    const html = renderWithProviders(React.createElement(FulltextResults, { workspaceId: WS, q: "clos" }), {
      queryClient: makeQueryClient({ [key("clos")]: [hit("p1", "c1", 4), hit("p1", "c2", 7), hit("p2", "c3", 2)] }),
    });
    assert.ok(html.includes(en.library.fulltextTitle));
    assert.ok(html.includes('href="/papers/p1?page=4&amp;hl=c1"'));
    assert.ok(html.includes('href="/papers/p1?page=7&amp;hl=c2"'));
    assert.ok(html.includes('href="/papers/p2"'));
    assert.ok(html.includes(fmt(en.library.fulltextPage, { n: 4 })));
    assert.ok(html.includes("<mark"));
    assert.equal(html.split("Paper p1").length - 1, 1);
  });

  it("says when nothing matched and how indexing delays new PDFs", () => {
    const html = renderWithProviders(React.createElement(FulltextResults, { workspaceId: WS, q: "zzz" }), {
      queryClient: makeQueryClient({ [key("zzz")]: [] }),
    });
    assert.ok(html.includes(en.library.fulltextNone));
  });

  it("shows the error instead of the list when the search fails", () => {
    const html = renderWithProviders(React.createElement(FulltextResults, { workspaceId: WS, q: "clos" }), {
      queryClient: makeQueryClient({ [key("clos")]: { error: new ApiError(429, "rate_limited") } }),
    });
    assert.ok(!html.includes("<mark"));
    assert.ok(html.includes(en.errors.e429));
  });

  it("escapes snippet text from papers", () => {
    const html = renderWithProviders(React.createElement(FulltextResults, { workspaceId: WS, q: "clos" }), {
      queryClient: makeQueryClient({ [key("clos")]: [hit("p1", "c1", 1, { snippet: "<script>x</script> clos" })] }),
    });
    assert.ok(!html.includes("<script>"));
    assert.ok(html.includes("&lt;script&gt;"));
  });
});
