import { describe, it } from "node:test";
import assert from "node:assert/strict";
import React from "react";
import { ApiError } from "@/lib/api";
import { fmt } from "../lib/i18n/index.tsx";
import { en } from "../lib/i18n/en.ts";
import { ja } from "../lib/i18n/ja.ts";
import { ItemTypeBadge } from "@/components/paper/item-type-badge";
import { RetractionBadge, isRetractionWarning } from "@/components/paper/retraction-badge";
import { RetractionPanel } from "@/components/paper/retraction-panel";
import { EpubsTab } from "@/components/paper/epubs-tab";
import { PdfLoadError, describePdfLoadError } from "@/components/paper/pdf-load-error";
import { UpdatesPanel } from "@/components/settings/updates-panel";
import { WebhooksPanel } from "@/components/settings/webhooks-panel";
import { AiDisabledNotice, AI_SETUP_URL } from "@/components/ai/status-notice";
import { LibraryView } from "@/components/library/library-view";
import { TrashView } from "@/components/library/trash-view";
import { DuplicatesView } from "@/components/library/duplicates-view";
import { SavedSearches, hasFilters } from "@/components/library/saved-searches";
import LoginPage from "@/app/login/page";
import { makeQueryClient, renderWithProviders } from "./render-helper.mjs";

const WS_OWNER = { id: "ws-1", name: "Personal", slug: "personal", kind: "personal", role: "owner" };
const WS_EDITOR = { id: "ws-2", name: "Lab", slug: "lab", kind: "shared", role: "editor" };
const WS_VIEWER = { id: "ws-3", name: "ReadOnly Lab", slug: "ro", kind: "shared", role: "viewer" };

function makePaper(overrides = {}) {
  return {
    id: "p-1",
    workspace_id: "ws-1",
    identifier: "10.1000/test",
    identifier_type: "doi",
    citekey: "smith2026",
    title: "Sample Paper",
    authors: [{ family: "Smith", given: "Jane" }],
    year: 2026,
    venue: "TestConf",
    publisher: null,
    doi: "10.1000/test",
    arxiv_id: null,
    abstract: null,
    bibtex: null,
    notes_md: "",
    tags: [],
    status: "unread",
    has_pdf: true,
    relative_file_path: "2026/10.1000_test_sample.pdf",
    item_type: "paper",
    collection_ids: [],
    page_count: 10,
    retraction_status: null,
    retraction_dismissed: false,
    retraction_checked_at: null,
    retraction_dismissed_at: null,
    retraction_notices: [],
    updated_at: "2026-12-01T00:00:00Z",
    ...overrides,
  };
}

describe("ItemTypeBadge and RetractionBadge boundaries", () => {
  it("renders nothing for paper/null/undefined and renders badges for special item types", () => {
    assert.equal(renderWithProviders(React.createElement(ItemTypeBadge, { type: "paper" })), "");
    assert.equal(renderWithProviders(React.createElement(ItemTypeBadge, { type: null })), "");
    assert.equal(renderWithProviders(React.createElement(ItemTypeBadge, { type: undefined })), "");

    for (const type of ["book", "chapter", "phdthesis", "mastersthesis"]) {
      const html = renderWithProviders(React.createElement(ItemTypeBadge, { type }));
      const expected = en.itemTypes[type].replaceAll("'", "&#x27;");
      assert.ok(html.includes(expected), `missing badge for ${type}`);
    }
  });

  it("hides RetractionBadge when none/null/undefined/dismissed and shows active warnings", () => {
    assert.equal(isRetractionWarning(null), false);
    assert.equal(isRetractionWarning(undefined), false);
    assert.equal(isRetractionWarning("none"), false);
    assert.equal(isRetractionWarning("retracted"), true);

    assert.equal(renderWithProviders(React.createElement(RetractionBadge, { status: "none" })), "");
    assert.equal(renderWithProviders(React.createElement(RetractionBadge, { status: null })), "");
    assert.equal(renderWithProviders(React.createElement(RetractionBadge, { status: "retracted", dismissed: true })), "");

    for (const status of ["retracted", "concern", "corrected"]) {
      const html = renderWithProviders(React.createElement(RetractionBadge, { status, dismissed: false }));
      assert.ok(html.includes(en.retraction.badge[status]), `missing badge for ${status}`);
    }
  });
});

describe("Admin-only UI boundaries (UpdatesPanel and AiDisabledNotice)", () => {
  const nonAdminMe = {
    data: { user: { id: "u-2", email: "member@example.com", display_name: "Member", is_admin: false }, auth_method: "session", scopes: [] },
  };
  const adminMe = {
    data: { user: { id: "u-1", email: "admin@example.com", display_name: "Admin", is_admin: true }, auth_method: "session", scopes: [] },
  };

  it("hides UpdatesPanel completely for non-admins and renders every UpdateStatus state for admins", () => {
    const qcDisabled = makeQueryClient({ '["update-status"]': { enabled: false, current: "0.4.0", latest: null, update_available: false, security: false, url: null, checked_at: null } });
    assert.equal(renderWithProviders(React.createElement(UpdatesPanel), { me: nonAdminMe, queryClient: qcDisabled }), "");

    const disabledHtml = renderWithProviders(React.createElement(UpdatesPanel), { me: adminMe, queryClient: qcDisabled });
    assert.ok(disabledHtml.includes(en.settings.updatesDisabled));

    const qcAvail = makeQueryClient({
      '["update-status"]': {
        enabled: true,
        current: "0.4.0",
        latest: "0.5.0",
        update_available: true,
        security: true,
        url: "https://github.com/storydrift/biblioflow/releases/tag/v0.5.0",
        checked_at: "2026-12-16T00:00:00Z",
      },
    });
    const availHtml = renderWithProviders(React.createElement(UpdatesPanel), { me: adminMe, queryClient: qcAvail });
    assert.ok(availHtml.includes("0.5.0"));
    assert.ok(availHtml.includes(en.settings.updatesSecurity));
    assert.ok(availHtml.includes("https://github.com/storydrift/biblioflow/releases/tag/v0.5.0"));

    const qcNotChecked = makeQueryClient({
      '["update-status"]': { enabled: true, current: "0.4.0", latest: null, update_available: false, security: false, url: null, checked_at: null },
    });
    assert.ok(
      renderWithProviders(React.createElement(UpdatesPanel), { me: adminMe, queryClient: qcNotChecked }).includes(
        en.settings.updatesNotChecked,
      ),
    );
  });

  it("shows setup link in AiDisabledNotice only to admins", () => {
    const memberHtml = renderWithProviders(React.createElement(AiDisabledNotice), { me: nonAdminMe });
    assert.ok(memberHtml.includes(en.ai.disabledMember));
    assert.ok(!memberHtml.includes(AI_SETUP_URL));

    const adminHtml = renderWithProviders(React.createElement(AiDisabledNotice), { me: adminMe });
    assert.ok(adminHtml.includes(AI_SETUP_URL));
  });
});

describe("RetractionPanel permission and display boundaries", () => {
  it("hides check, dismiss, and restore actions for viewers even when paper has DOI and warning", () => {
    const paper = makePaper({
      retraction_status: "retracted",
      retraction_dismissed: false,
      retraction_checked_at: "2026-12-10T00:00:00Z",
      retraction_notices: [{ kind: "retracted", type: null, label: "<Retraction & Note>", doi: "10.1000/ret", date: "2026-01-01", source: "Crossref" }],
    });

    const viewerHtml = renderWithProviders(React.createElement(RetractionPanel, { paper, canEdit: false }));
    assert.ok(viewerHtml.includes(en.retraction.badge.retracted));
    assert.ok(viewerHtml.includes("&lt;Retraction &amp; Note&gt;"));
    assert.ok(!viewerHtml.includes(en.retraction.recheck));
    assert.ok(!viewerHtml.includes(en.retraction.dismiss));

    const editorHtml = renderWithProviders(React.createElement(RetractionPanel, { paper, canEdit: true }));
    assert.ok(editorHtml.includes(en.retraction.recheck));
    assert.ok(editorHtml.includes(en.retraction.dismiss));
  });

  it("hides check button when paper has no DOI and shows restore when dismissed", () => {
    const noDoi = makePaper({ doi: null, retraction_status: null });
    const noDoiHtml = renderWithProviders(React.createElement(RetractionPanel, { paper: noDoi, canEdit: true }));
    assert.ok(noDoiHtml.includes(en.retraction.noDoi));
    assert.ok(!noDoiHtml.includes(en.retraction.check));

    const dismissed = makePaper({ retraction_status: "concern", retraction_dismissed: true });
    const dismissedHtml = renderWithProviders(React.createElement(RetractionPanel, { paper: dismissed, canEdit: true }));
    assert.ok(dismissedHtml.includes(en.retraction.restore));
    assert.ok(dismissedHtml.includes(en.retraction.dismissedNotice));
  });
});

describe("EpubsTab permission, empty, error, and formatting boundaries", () => {
  it("hides upload form and delete button for viewers while keeping download, and formats byte boundaries", () => {
    const items = [
      { id: "e-1", filename: "tiny.epub", title: null, authors: [], isbn: null, size: 0, sha256: "s1", uploaded_at: "2026-12-01T00:00:00Z" },
      { id: "e-2", filename: "kilo.epub", title: "<Book & Title>", authors: ["A", "B"], isbn: "9780000000002", size: 1024, sha256: "s2", uploaded_at: "2026-12-01T00:00:00Z" },
      { id: "e-3", filename: "mega.epub", title: "Big", authors: [], isbn: null, size: 1024 * 1024, sha256: "s3", uploaded_at: "2026-12-01T00:00:00Z" },
    ];
    const qc = makeQueryClient({ '["epubs","p-1"]': items });

    const viewerHtml = renderWithProviders(React.createElement(EpubsTab, { paperId: "p-1", canEdit: false }), { queryClient: qc });
    assert.ok(!viewerHtml.includes('id="epub-file"'));
    assert.ok(!viewerHtml.includes(`aria-label="${en.common.delete}"`));
    assert.ok(viewerHtml.includes(en.epubs.download));
    assert.ok(viewerHtml.includes("0 B"));
    assert.ok(viewerHtml.includes("1.0 KB"));
    assert.ok(viewerHtml.includes("1.00 MB"));
    assert.ok(viewerHtml.includes("&lt;Book &amp; Title&gt;"));

    const editorHtml = renderWithProviders(React.createElement(EpubsTab, { paperId: "p-1", canEdit: true }), { queryClient: qc });
    assert.ok(editorHtml.includes('id="epub-file"'));
    assert.ok(editorHtml.includes(`aria-label="${en.common.delete}"`));
  });

  it("renders empty state and API error messages", () => {
    const emptyQc = makeQueryClient({ '["epubs","p-1"]': [] });
    const emptyHtml = renderWithProviders(React.createElement(EpubsTab, { paperId: "p-1", canEdit: true }), { queryClient: emptyQc });
    assert.ok(emptyHtml.includes(en.epubs.empty));

    const errQc = makeQueryClient({ '["epubs","p-1"]': { error: new ApiError(500, null) } });
    const errHtml = renderWithProviders(React.createElement(EpubsTab, { paperId: "p-1", canEdit: true }), { queryClient: errQc });
    assert.ok(errHtml.includes(en.errors.e5xx));
  });
});

describe("LibraryView paging, filter, permission, special-char, and error boundaries", () => {
  function librarySeed(wsId, filters, papersEntry) {
    const key = JSON.stringify(["papers", wsId, filters]);
    return makeQueryClient({
      [key]: papersEntry,
      [JSON.stringify(["tags", wsId])]: [],
      [JSON.stringify(["collections", wsId])]: [],
      [JSON.stringify(["saved-searches", wsId])]: [],
    });
  }

  const baseFilters = { q: "", status: "", year: "", tag: "", collection: null, page: 0 };

  it("handles empty list (0-0 / 0) and exact 50-item vs 51-item paging boundaries", () => {
    const emptyHtml = renderWithProviders(React.createElement(LibraryView), {
      workspaces: [WS_OWNER],
      queryClient: librarySeed(WS_OWNER.id, baseFilters, { items: [], total: 0 }),
    });
    assert.ok(emptyHtml.includes(en.library.start.title));
    assert.ok(emptyHtml.includes(fmt(en.library.count, { from: 0, to: 0, total: 0 })));
    assert.ok(emptyHtml.includes(`aria-label="${en.library.prev}" disabled=""`));
    assert.ok(emptyHtml.includes(`aria-label="${en.library.next}" disabled=""`));

    const exact50Html = renderWithProviders(React.createElement(LibraryView), {
      workspaces: [WS_OWNER],
      queryClient: librarySeed(WS_OWNER.id, baseFilters, { items: [makePaper()], total: 50 }),
    });
    assert.ok(exact50Html.includes(fmt(en.library.count, { from: 1, to: 50, total: 50 })));
    assert.ok(exact50Html.includes(`aria-label="${en.library.prev}" disabled=""`));
    assert.ok(exact50Html.includes(`aria-label="${en.library.next}" disabled=""`));

    const page0of51 = renderWithProviders(React.createElement(LibraryView), {
      workspaces: [WS_OWNER],
      queryClient: librarySeed(WS_OWNER.id, baseFilters, { items: [makePaper()], total: 51 }),
    });
    assert.ok(page0of51.includes(fmt(en.library.count, { from: 1, to: 50, total: 51 })));
    assert.ok(page0of51.includes(`aria-label="${en.library.prev}" disabled=""`));
    assert.ok(!page0of51.includes(`aria-label="${en.library.next}" disabled=""`));

    const page1of51 = renderWithProviders(React.createElement(LibraryView), {
      workspaces: [WS_OWNER],
      nav: { pathname: "/library", search: "?page=1" },
      queryClient: librarySeed(WS_OWNER.id, { ...baseFilters, page: 1 }, { items: [makePaper()], total: 51 }),
    });
    assert.ok(page1of51.includes(fmt(en.library.count, { from: 51, to: 51, total: 51 })));
    assert.ok(!page1of51.includes(`aria-label="${en.library.prev}" disabled=""`));
    assert.ok(page1of51.includes(`aria-label="${en.library.next}" disabled=""`));
  });

  it("guides the first paper only when the whole workspace is empty, and not for viewers", () => {
    const editorHtml = renderWithProviders(React.createElement(LibraryView), {
      workspaces: [WS_EDITOR],
      queryClient: librarySeed(WS_EDITOR.id, baseFilters, { items: [], total: 0 }),
    });
    assert.ok(editorHtml.includes(en.library.start.addFirst));
    assert.ok(editorHtml.includes('href="/add"'));
    assert.ok(editorHtml.includes('href="/settings"'));
    assert.ok(!editorHtml.includes(en.library.empty));

    const viewerHtml = renderWithProviders(React.createElement(LibraryView), {
      workspaces: [WS_VIEWER],
      queryClient: librarySeed(WS_VIEWER.id, baseFilters, { items: [], total: 0 }),
    });
    assert.ok(viewerHtml.includes(en.library.start.viewerBody));
    assert.ok(!viewerHtml.includes(en.library.start.addFirst));
    assert.ok(!viewerHtml.includes('href="/add"'));

    // 絞り込み・Wishlist タブでの 0 件は「空のワークスペース」ではない
    const cases = [
      [{ pathname: "/library", search: "?q=bgp" }, { ...baseFilters, q: "bgp" }],
      [{ pathname: "/library", search: "?year=2024" }, { ...baseFilters, year: "2024" }],
      [{ pathname: "/library", search: "?tab=wishlist" }, { ...baseFilters, status: "wishlist" }],
    ];
    for (const [nav, filters] of cases) {
      const html = renderWithProviders(React.createElement(LibraryView), {
        workspaces: [WS_OWNER],
        nav,
        queryClient: librarySeed(WS_OWNER.id, filters, { items: [], total: 0 }),
      });
      assert.ok(html.includes(en.library.empty), `expected plain empty for ${nav.search}`);
      assert.ok(!html.includes(en.library.start.title), `unexpected guide for ${nav.search}`);
    }
  });

  it("shows a reset-filters action when search or filters match nothing, and hides it when no filter is active", () => {
    const filteredCases = [
      [{ pathname: "/library", search: "?q=bgp" }, { ...baseFilters, q: "bgp" }],
      [{ pathname: "/library", search: "?status=read" }, { ...baseFilters, status: "read" }],
      [{ pathname: "/library", search: "?year=2024" }, { ...baseFilters, year: "2024" }],
      [{ pathname: "/library", search: "?tag=net" }, { ...baseFilters, tag: "net" }],
      [{ pathname: "/library", search: "?collection=c-1" }, { ...baseFilters, collection: "c-1" }],
      [{ pathname: "/library", search: "?tab=wishlist&q=bgp" }, { ...baseFilters, status: "wishlist", q: "bgp" }],
    ];
    for (const [nav, filters] of filteredCases) {
      const html = renderWithProviders(React.createElement(LibraryView), {
        workspaces: [WS_OWNER],
        nav,
        queryClient: librarySeed(WS_OWNER.id, filters, { items: [], total: 0 }),
      });
      assert.ok(html.includes(en.library.empty), `missing empty message for ${nav.search}`);
      assert.ok(html.includes(en.library.resetFilters), `missing reset button for ${nav.search}`);
    }

    // Viewers can also filter and reset filters
    const viewerFilteredHtml = renderWithProviders(React.createElement(LibraryView), {
      workspaces: [WS_VIEWER],
      nav: { pathname: "/library", search: "?q=bgp" },
      queryClient: librarySeed(WS_VIEWER.id, { ...baseFilters, q: "bgp" }, { items: [], total: 0 }),
    });
    assert.ok(viewerFilteredHtml.includes(en.library.resetFilters));

    // Japanese locale renders localized empty text and reset button
    const jaHtml = renderWithProviders(React.createElement(LibraryView), {
      locale: "ja",
      workspaces: [WS_OWNER],
      nav: { pathname: "/library", search: "?q=bgp" },
      queryClient: librarySeed(WS_OWNER.id, { ...baseFilters, q: "bgp" }, { items: [], total: 0 }),
    });
    assert.ok(jaHtml.includes(ja.library.empty));
    assert.ok(jaHtml.includes(ja.library.resetFilters));

    // No reset button when no filter is active (empty workspace, unfiltered wishlist, or out-of-range page)
    const unfilteredCases = [
      [{ pathname: "/library", search: "" }, baseFilters, { items: [], total: 0 }],
      [{ pathname: "/library", search: "?tab=wishlist" }, { ...baseFilters, status: "wishlist" }, { items: [], total: 0 }],
      [{ pathname: "/library", search: "?page=2" }, { ...baseFilters, page: 2 }, { items: [], total: 1 }],
    ];
    for (const [nav, filters, entry] of unfilteredCases) {
      const html = renderWithProviders(React.createElement(LibraryView), {
        workspaces: [WS_OWNER],
        nav,
        queryClient: librarySeed(WS_OWNER.id, filters, entry),
      });
      assert.ok(!html.includes(en.library.resetFilters), `unexpected reset button for ${nav.search}`);
    }
  });

  it("clamps negative and non-numeric page query parameters to 0", () => {
    for (const search of ["?page=-5", "?page=abc", "?page=NaN"]) {
      const html = renderWithProviders(React.createElement(LibraryView), {
        workspaces: [WS_OWNER],
        nav: { pathname: "/library", search },
        queryClient: librarySeed(WS_OWNER.id, baseFilters, { items: [makePaper()], total: 1 }),
      });
      assert.ok(html.includes(fmt(en.library.count, { from: 1, to: 1, total: 1 })), `failed clamping for ${search}`);
      assert.ok(html.includes(`aria-label="${en.library.prev}" disabled=""`), `prev should be disabled for ${search}`);
    }
  });

  it("hides delete buttons and disables status selects for viewers, and escapes special/huge titles", () => {
    const specialPaper = makePaper({
      title: '<script>alert("x")</script> ' + "A".repeat(300) + " 日本語 📚",
      tags: ["<tag&1>", "very-long-tag-" + "t".repeat(120)],
    });

    const viewerHtml = renderWithProviders(React.createElement(LibraryView), {
      workspaces: [WS_VIEWER],
      queryClient: librarySeed(WS_VIEWER.id, baseFilters, { items: [specialPaper], total: 1 }),
    });
    assert.ok(!viewerHtml.includes(`aria-label="${en.common.delete}"`));
    assert.ok(viewerHtml.includes(`aria-label="${en.library.status}" disabled=""`));
    assert.ok(!viewerHtml.includes("<script>alert"));
    assert.ok(viewerHtml.includes("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;"));
    assert.ok(viewerHtml.includes("&lt;tag&amp;1&gt;"));

    const editorHtml = renderWithProviders(React.createElement(LibraryView), {
      workspaces: [WS_EDITOR],
      queryClient: librarySeed(WS_EDITOR.id, baseFilters, { items: [specialPaper], total: 1 }),
    });
    assert.ok(editorHtml.includes(`aria-label="${en.common.delete}"`));
  });

  it("renders API error message in LibraryView and hides status filter on wishlist tab", () => {
    const errHtml = renderWithProviders(React.createElement(LibraryView), {
      workspaces: [WS_OWNER],
      queryClient: librarySeed(WS_OWNER.id, baseFilters, { error: new ApiError(429, null) }),
    });
    assert.ok(errHtml.includes(en.errors.e429));

    const wishlistHtml = renderWithProviders(React.createElement(LibraryView), {
      workspaces: [WS_OWNER],
      nav: { pathname: "/library", search: "?tab=wishlist" },
      queryClient: librarySeed(WS_OWNER.id, { ...baseFilters, status: "wishlist" }, { items: [], total: 0 }),
    });
    assert.ok(!wishlistHtml.includes(en.library.anyStatus));
  });
});

describe("TrashView, DuplicatesView, SavedSearches, and WebhooksPanel boundaries", () => {
  it("enforces viewer restrictions, empty state, pagination threshold (>50), and errors in TrashView", () => {
    const trashed = { ...makePaper(), deleted_at: "2026-12-15T12:00:00Z", deleted_by_name: "Alice" };

    const viewerQc = makeQueryClient({ [JSON.stringify(["trash", WS_VIEWER.id, 0])]: { items: [trashed], total: 51 } });
    const viewerHtml = renderWithProviders(React.createElement(TrashView), { workspaces: [WS_VIEWER], queryClient: viewerQc });
    assert.ok(viewerHtml.includes(en.trash.viewOnly));
    assert.ok(!viewerHtml.includes(en.trash.emptyTrash));
    assert.ok(!viewerHtml.includes(en.trash.restore));
    assert.ok(!viewerHtml.includes(en.trash.deleteForever));
    // total=51 > PAGE_SIZE(50) renders pagination
    assert.ok(viewerHtml.includes(fmt(en.library.count, { from: 1, to: 50, total: 51 })));

    const editor50Qc = makeQueryClient({ [JSON.stringify(["trash", WS_OWNER.id, 0])]: { items: [trashed], total: 50 } });
    const editor50Html = renderWithProviders(React.createElement(TrashView), { workspaces: [WS_OWNER], queryClient: editor50Qc });
    assert.ok(editor50Html.includes(en.trash.emptyTrash));
    assert.ok(editor50Html.includes(en.trash.restore));
    assert.ok(!editor50Html.includes(`aria-label="${en.library.next}"`));

    const errQc = makeQueryClient({ [JSON.stringify(["trash", WS_OWNER.id, 0])]: { error: new ApiError(500, null) } });
    const errHtml = renderWithProviders(React.createElement(TrashView), { workspaces: [WS_OWNER], queryClient: errQc });
    assert.ok(errHtml.includes(en.errors.e5xx));
  });

  it("enforces viewer restrictions, PDF conflict warning, truncated notice, and errors in DuplicatesView", () => {
    const p1 = { ...makePaper({ id: "p-1", title: "Keep Me" }), file_sha256: "sha-a", annotation_count: 5, notes_length: 100 };
    const p2 = { ...makePaper({ id: "p-2", title: "Merge Me" }), file_sha256: "sha-b", annotation_count: 1, notes_length: 0 };
    const groupsData = { truncated: true, groups: [{ reasons: ["doi"], papers: [p1, p2] }] };

    const viewerQc = makeQueryClient({ [JSON.stringify(["duplicates", WS_VIEWER.id])]: groupsData });
    const viewerHtml = renderWithProviders(React.createElement(DuplicatesView), { workspaces: [WS_VIEWER], queryClient: viewerQc });
    assert.ok(viewerHtml.includes(en.duplicates.viewOnly));
    assert.ok(viewerHtml.includes(en.duplicates.truncated));
    assert.ok(viewerHtml.includes(en.duplicates.pdfConflict));
    assert.ok(!viewerHtml.includes('type="radio"'));
    assert.ok(!viewerHtml.includes(en.duplicates.mergeOne));

    const editorQc = makeQueryClient({ [JSON.stringify(["duplicates", WS_OWNER.id])]: groupsData });
    const editorHtml = renderWithProviders(React.createElement(DuplicatesView), { workspaces: [WS_OWNER], queryClient: editorQc });
    assert.ok(editorHtml.includes('type="radio"'));
    assert.ok(editorHtml.includes(en.duplicates.mergeOne));

    const errQc = makeQueryClient({ [JSON.stringify(["duplicates", WS_OWNER.id])]: { error: new ApiError(403, null) } });
    const errHtml = renderWithProviders(React.createElement(DuplicatesView), { workspaces: [WS_OWNER], queryClient: errQc });
    assert.ok(errHtml.includes(en.errors.e403));
  });

  it("checks SavedSearches hasFilters boundaries, viewer/canSave gating, and API error display", () => {
    const none = { q: "   ", status: "", year: "", tag: "", collection: null };
    assert.equal(hasFilters(none), false);
    assert.equal(hasFilters({ ...none, q: "bgp" }), true);
    assert.equal(hasFilters({ ...none, status: "unread" }), true);
    assert.equal(hasFilters({ ...none, year: "2026" }), true);
    assert.equal(hasFilters({ ...none, tag: "net" }), true);
    assert.equal(hasFilters({ ...none, collection: "c-1" }), true);

    const active = { ...none, q: "bgp" };
    const qc = makeQueryClient({
      [JSON.stringify(["saved-searches", WS_VIEWER.id])]: [],
      [JSON.stringify(["collections", WS_VIEWER.id])]: [],
    });
    const viewerHtml = renderWithProviders(
      React.createElement(SavedSearches, { filters: active, canSave: true, onApply: () => {} }),
      { workspaces: [WS_VIEWER], queryClient: qc },
    );
    assert.ok(!viewerHtml.includes(`aria-label="${en.savedSearches.save}"`));

    const ownerQc = makeQueryClient({
      [JSON.stringify(["saved-searches", WS_OWNER.id])]: { error: new ApiError(503, null) },
      [JSON.stringify(["collections", WS_OWNER.id])]: [],
    });
    const noSaveHtml = renderWithProviders(
      React.createElement(SavedSearches, { filters: active, canSave: false, onApply: () => {} }),
      { workspaces: [WS_OWNER], queryClient: ownerQc },
    );
    assert.ok(!noSaveHtml.includes(`aria-label="${en.savedSearches.save}"`));
    assert.ok(noSaveHtml.includes(en.errors.e5xx));

    const canSaveHtml = renderWithProviders(
      React.createElement(SavedSearches, { filters: active, canSave: true, onApply: () => {} }),
      { workspaces: [WS_OWNER], queryClient: ownerQc },
    );
    assert.ok(canSaveHtml.includes(`aria-label="${en.savedSearches.save}"`));
  });

  it("renders WebhooksPanel only for owned workspaces and shows empty notice when user owns none", () => {
    const noOwnerHtml = renderWithProviders(React.createElement(WebhooksPanel), {
      workspaces: [WS_EDITOR, WS_VIEWER],
    });
    assert.ok(noOwnerHtml.includes(en.settings.webhooksNoOwner));
    assert.ok(!noOwnerHtml.includes(WS_EDITOR.name));
    assert.ok(!noOwnerHtml.includes(WS_VIEWER.name));

    const mixedQc = makeQueryClient({ [JSON.stringify(["webhooks", WS_OWNER.id])]: [] });
    const mixedHtml = renderWithProviders(React.createElement(WebhooksPanel), {
      workspaces: [WS_OWNER, WS_EDITOR, WS_VIEWER],
      queryClient: mixedQc,
    });
    assert.ok(mixedHtml.includes(WS_OWNER.name));
    assert.ok(!mixedHtml.includes(WS_EDITOR.name));
    assert.ok(!mixedHtml.includes(WS_VIEWER.name));
    assert.ok(!mixedHtml.includes(en.settings.webhooksNoOwner));
  });
});

describe("LoginPage first-user hint", () => {
  const status = (needs) => makeQueryClient({ '["auth","setup-status"]': { needs_first_user: needs } });

  it("shows the create-user command only while the instance has no user", () => {
    const fresh = renderWithProviders(React.createElement(LoginPage), { queryClient: status(true) });
    assert.ok(fresh.includes(en.login.firstUserTitle));
    assert.ok(fresh.includes("python -m app.cli create-user --email you@example.com --admin"));
    assert.ok(fresh.includes("docs/quickstart.md"));

    const existing = renderWithProviders(React.createElement(LoginPage), { queryClient: status(false) });
    assert.ok(!existing.includes(en.login.firstUserTitle));
    assert.ok(existing.includes(en.login.submit));
  });

  it("stays quiet when the status request fails", () => {
    const qc = makeQueryClient({ '["auth","setup-status"]': { error: new ApiError(500, null) } });
    const html = renderWithProviders(React.createElement(LoginPage), { queryClient: qc });
    assert.ok(!html.includes(en.login.firstUserTitle));
  });
});

describe("PdfLoadError failure classification and recovery actions", () => {
  it("classifies corrupt PDF, fetch/HTTP errors, and unknown failures in en and ja", () => {
    for (const dict of [en, ja]) {
      assert.equal(describePdfLoadError(dict, { name: "InvalidPDFException", message: "Invalid PDF structure" }), dict.reader.pdfFailedCorrupt);
      assert.equal(describePdfLoadError(dict, { name: "FormatError", message: "Bad xref" }), dict.reader.pdfFailedCorrupt);
      assert.equal(describePdfLoadError(dict, { name: "MissingPDFException", message: "Missing PDF" }), dict.reader.pdfFailedFetch);
      assert.equal(
        describePdfLoadError(dict, { name: "UnexpectedResponseException", status: 502, message: "Bad Gateway" }),
        dict.reader.pdfFailedFetch,
      );
      assert.equal(describePdfLoadError(dict, { status: 404 }), dict.reader.pdfFailedFetch);
      assert.equal(describePdfLoadError(dict, new Error("boom")), dict.reader.pdfFailedHint);
      assert.equal(describePdfLoadError(dict, null), dict.reader.pdfFailedHint);
      assert.equal(describePdfLoadError(dict, undefined), dict.reader.pdfFailedHint);
    }
  });

  it("renders alert message, error-specific hint, retry button, and back-to-library link in en and ja", () => {
    const corruptHtml = renderWithProviders(
      React.createElement(PdfLoadError, { error: { name: "InvalidPDFException" }, onRetry: () => {} }),
    );
    assert.ok(corruptHtml.includes('role="alert"'));
    assert.ok(corruptHtml.includes(en.reader.pdfFailed));
    assert.ok(corruptHtml.includes(en.reader.pdfFailedCorrupt));
    assert.ok(corruptHtml.includes(en.common.retry));
    assert.ok(corruptHtml.includes('href="/library"'));
    assert.ok(corruptHtml.includes(en.reader.backToLibrary));

    const fetchJaHtml = renderWithProviders(
      React.createElement(PdfLoadError, { error: { name: "UnexpectedResponseException", status: 500 }, onRetry: () => {} }),
      { locale: "ja" },
    );
    assert.ok(fetchJaHtml.includes('role="alert"'));
    assert.ok(fetchJaHtml.includes(ja.reader.pdfFailed));
    assert.ok(fetchJaHtml.includes(ja.reader.pdfFailedFetch));
    assert.ok(fetchJaHtml.includes(ja.common.retry));
    assert.ok(fetchJaHtml.includes('href="/library"'));
    assert.ok(fetchJaHtml.includes(ja.reader.backToLibrary));
  });

  it("supports custom paper-fetch error titles, escapes HTML, and omits retry when not provided", () => {
    const paperErrHtml = renderWithProviders(
      React.createElement(PdfLoadError, { title: "<Error & Details>", onRetry: () => {} }),
    );
    assert.ok(paperErrHtml.includes('role="alert"'));
    assert.ok(paperErrHtml.includes("&lt;Error &amp; Details&gt;"));
    assert.ok(!paperErrHtml.includes(en.reader.pdfFailedHint));
    assert.ok(paperErrHtml.includes(en.common.retry));
    assert.ok(paperErrHtml.includes('href="/library"'));

    const noRetryHtml = renderWithProviders(React.createElement(PdfLoadError, {}));
    assert.ok(noRetryHtml.includes(en.reader.pdfFailed));
    assert.ok(noRetryHtml.includes(en.reader.pdfFailedHint));
    assert.ok(!noRetryHtml.includes(en.common.retry));
    assert.ok(noRetryHtml.includes('href="/library"'));
  });
});
