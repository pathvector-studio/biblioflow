import assert from "node:assert/strict";
import { describe, it } from "node:test";
import React from "react";

import { duplicateDiffs } from "@/lib/duplicate-diffs";
import { DuplicatesView } from "@/components/library/duplicates-view";
import { en } from "@/lib/i18n/en";
import { ja } from "@/lib/i18n/ja";
import { makeQueryClient, renderWithProviders } from "./render-helper.mjs";

const WS_OWNER = { id: "ws-1", name: "Personal", slug: "personal", is_personal: true, role: "owner" };
const WS_VIEWER = { id: "ws-2", name: "Lab", slug: "lab", is_personal: false, role: "viewer" };

function makeDupPaper(overrides = {}) {
  return {
    id: "p-1",
    identifier: "2405.12345",
    citekey: "smith2024",
    title: "Scalable BGP Routing in Clos Fabrics",
    authors: [{ family: "Smith", given: "Alice" }],
    year: 2024,
    venue: "SIGCOMM",
    doi: "10.1145/3651890",
    arxiv_id: "2405.12345v1",
    status: "unread",
    has_pdf: true,
    file_sha256: "abc123",
    page_count: 12,
    tags: [],
    annotation_count: 0,
    notes_length: 0,
    created_at: "2026-12-01T00:00:00Z",
    ...overrides,
  };
}

describe("duplicateDiffs helper", () => {
  it("returns empty array for fewer than 2 papers or identical papers (ignoring cosmetic formatting)", () => {
    const a = makeDupPaper({ id: "p-1" });
    assert.deepEqual(duplicateDiffs([]), []);
    assert.deepEqual(duplicateDiffs([a]), []);

    const b = makeDupPaper({
      id: "p-2",
      title: "  scalable   bgp routing in clos fabrics ",
      authors: [{ family: "smith", given: "  Alice " }],
      venue: " sigcomm  ",
      doi: "https://doi.org/10.1145/3651890.",
      arxiv_id: "arXiv:2405.12345V1",
      file_sha256: "ABC123",
    });
    assert.deepEqual(duplicateDiffs([a, b]), []);
  });

  it("detects year, venue, authors, title, doi, and pdf differences in stable order", () => {
    const a = makeDupPaper({
      id: "p-1",
      year: 2024,
      venue: "arXiv",
      authors: [{ family: "Smith", given: "Alice" }],
      title: "Scalable BGP Routing",
      doi: null,
      arxiv_id: "2405.12345v1",
      has_pdf: false,
      file_sha256: null,
      page_count: null,
    });
    const b = makeDupPaper({
      id: "p-2",
      year: 2025,
      venue: "SIGCOMM 2025",
      authors: [
        { family: "Smith", given: "Alice" },
        { family: "Lee", given: "Bob" },
      ],
      title: "Scalable BGP Routing: Extended Version",
      doi: "10.1145/3651890",
      arxiv_id: "2405.12345v1",
      has_pdf: true,
      file_sha256: "def456",
      page_count: 14,
    });

    assert.deepEqual(duplicateDiffs([a, b]), ["year", "venue", "authors", "title", "doi", "pdf"]);
  });

  it("distinguishes arXiv version differences from missing or distinct arXiv IDs", () => {
    const v1 = makeDupPaper({ id: "p-1", arxiv_id: "2405.12345v1" });
    const v2 = makeDupPaper({ id: "p-2", arxiv_id: "2405.12345v2" });
    assert.deepEqual(duplicateDiffs([v1, v2]), ["arxiv_version"]);

    const unversioned = makeDupPaper({ id: "p-3", arxiv_id: "2405.12345" });
    assert.deepEqual(duplicateDiffs([unversioned, v2]), ["arxiv_version"]);

    const oldV1 = makeDupPaper({ id: "p-4", arxiv_id: "hep-th/9901001v1" });
    const oldV2 = makeDupPaper({ id: "p-5", arxiv_id: "https://arxiv.org/abs/hep-th/9901001v2" });
    assert.deepEqual(duplicateDiffs([oldV1, oldV2]), ["arxiv_version"]);

    const noArxiv = makeDupPaper({ id: "p-6", arxiv_id: null });
    assert.deepEqual(duplicateDiffs([v1, noArxiv]), ["arxiv_id"]);
    assert.deepEqual(duplicateDiffs([v1, v2, noArxiv]), ["arxiv_id"]);

    const otherArxiv = makeDupPaper({ id: "p-7", arxiv_id: "2406.99999v1" });
    assert.deepEqual(duplicateDiffs([v1, otherArxiv]), ["arxiv_id"]);
  });

  it("detects PDF differences across SHA-256, presence, and page_count fallback", () => {
    const a = makeDupPaper({ id: "p-1", has_pdf: true, file_sha256: "sha-1" });
    const b = makeDupPaper({ id: "p-2", has_pdf: true, file_sha256: "sha-2" });
    assert.deepEqual(duplicateDiffs([a, b]), ["pdf"]);

    const c = makeDupPaper({ id: "p-3", has_pdf: true, file_sha256: null, page_count: 10 });
    const d = makeDupPaper({ id: "p-4", has_pdf: true, file_sha256: null, page_count: 12 });
    assert.deepEqual(duplicateDiffs([c, d]), ["pdf"]);

    const e = makeDupPaper({ id: "p-5", has_pdf: false, file_sha256: null, page_count: null });
    const f = makeDupPaper({ id: "p-6", has_pdf: false, file_sha256: null, page_count: null });
    assert.deepEqual(duplicateDiffs([e, f]), []);
  });
});

describe("DuplicatesView difference display", () => {
  it("renders differing field badges and DOI/arXiv values in en and ja for both editors and viewers", () => {
    const preprint = makeDupPaper({
      id: "p-1",
      identifier: "2405.12345v1",
      year: 2024,
      venue: "arXiv",
      doi: null,
      arxiv_id: "2405.12345v1",
      file_sha256: "sha-a",
    });
    const published = makeDupPaper({
      id: "p-2",
      identifier: "10.1145/3651890",
      year: 2025,
      venue: "SIGCOMM",
      doi: "10.1145/3651890",
      arxiv_id: "2405.12345v2",
      file_sha256: "sha-b",
    });
    const groupsData = { truncated: false, groups: [{ reasons: ["arxiv"], papers: [preprint, published] }] };

    const enEditorHtml = renderWithProviders(React.createElement(DuplicatesView), {
      locale: "en",
      workspaces: [WS_OWNER],
      queryClient: makeQueryClient({ [JSON.stringify(["duplicates", WS_OWNER.id])]: groupsData }),
    });
    assert.ok(enEditorHtml.includes(en.duplicates.diffLabel));
    assert.ok(enEditorHtml.includes(en.duplicates.diffs.year));
    assert.ok(enEditorHtml.includes(en.duplicates.diffs.venue));
    assert.ok(enEditorHtml.includes(en.duplicates.diffs.doi));
    assert.ok(enEditorHtml.includes(en.duplicates.diffs.arxiv_version));
    assert.ok(enEditorHtml.includes(en.duplicates.diffs.pdf));
    assert.ok(enEditorHtml.includes("DOI: 10.1145/3651890"));
    assert.ok(enEditorHtml.includes(`DOI: ${en.duplicates.missingValue}`));
    assert.ok(enEditorHtml.includes("arXiv: 2405.12345v1"));
    assert.ok(enEditorHtml.includes("arXiv: 2405.12345v2"));

    const jaViewerHtml = renderWithProviders(React.createElement(DuplicatesView), {
      locale: "ja",
      workspaces: [WS_VIEWER],
      queryClient: makeQueryClient({ [JSON.stringify(["duplicates", WS_VIEWER.id])]: groupsData }),
    });
    assert.ok(jaViewerHtml.includes(ja.duplicates.diffLabel));
    assert.ok(jaViewerHtml.includes(ja.duplicates.diffs.year));
    assert.ok(jaViewerHtml.includes(ja.duplicates.diffs.venue));
    assert.ok(jaViewerHtml.includes(ja.duplicates.diffs.arxiv_version));
    assert.ok(jaViewerHtml.includes(`DOI: ${ja.duplicates.missingValue}`));
    assert.ok(!jaViewerHtml.includes(ja.duplicates.mergeOne));
  });

  it("omits diff badges when candidate papers have identical fields and escapes HTML in differing values", () => {
    const identicalA = makeDupPaper({ id: "p-1" });
    const identicalB = makeDupPaper({ id: "p-2" });
    const identicalHtml = renderWithProviders(React.createElement(DuplicatesView), {
      locale: "en",
      workspaces: [WS_OWNER],
      queryClient: makeQueryClient({
        [JSON.stringify(["duplicates", WS_OWNER.id])]: {
          truncated: false,
          groups: [{ reasons: ["doi"], papers: [identicalA, identicalB] }],
        },
      }),
    });
    assert.ok(!identicalHtml.includes(en.duplicates.diffLabel));

    const xssA = makeDupPaper({ id: "p-3", venue: "<script>alert(1)</script>", doi: "10.1/<b>a</b>" });
    const xssB = makeDupPaper({ id: "p-4", venue: "SIGCOMM", doi: null });
    const xssHtml = renderWithProviders(React.createElement(DuplicatesView), {
      locale: "en",
      workspaces: [WS_OWNER],
      queryClient: makeQueryClient({
        [JSON.stringify(["duplicates", WS_OWNER.id])]: {
          truncated: false,
          groups: [{ reasons: ["arxiv"], papers: [xssA, xssB] }],
        },
      }),
    });
    assert.ok(!xssHtml.includes("<script>alert(1)</script>"));
    assert.ok(xssHtml.includes("&lt;script&gt;alert(1)&lt;/script&gt;"));
    assert.ok(!xssHtml.includes("<b>a</b>"));
    assert.ok(xssHtml.includes("&lt;b&gt;a&lt;/b&gt;"));
  });
});
