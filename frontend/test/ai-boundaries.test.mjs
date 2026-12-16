import { describe, it, afterEach } from "node:test";
import assert from "node:assert/strict";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { CITE_HREF_PREFIX, citeRefOf, linkCitations } from "@/lib/ai/citations";
import { SseParser } from "@/lib/ai/sse";
import { postEventStream } from "@/lib/ai/stream";
import { pdfBoxToScaled, unionScaled } from "@/lib/ai/geometry";
import { ApiError } from "@/lib/api";
import { MarkdownAnswer } from "@/components/ai/markdown-answer";

const origFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = origFetch;
});

function makeCitation(overrides = {}) {
  return {
    ref: 1,
    paper_id: "paper-1",
    page_number: 4,
    section: "Sec 3.2",
    label: "p.4, Sec 3.2",
    title: "Scalable Routing",
    bbox: null,
    ...overrides,
  };
}

describe("ai/citations.ts boundaries", () => {
  it("links known citations, ignores unknown/3-digit/code spans, and escapes brackets in labels", () => {
    assert.equal(linkCitations("See [1].", []), "See [1].");
    assert.equal(linkCitations("", [makeCitation()]), "");

    const c1 = makeCitation({ ref: 1, label: "p.4 [Fig\\1]" });
    const c12 = makeCitation({ ref: 12, label: "p.12" });
    const input = [
      "Fact [1] and [12] and unknown [9] and three-digit [100].",
      "Inline code `[1]` stays literal.",
      "```",
      "Fenced [1] and [12] stay literal.",
      "```",
      "After fence [1].",
    ].join("\n");

    const out = linkCitations(input, [c1, c12]);
    assert.ok(out.includes(`[p.4 \\[Fig\\\\1\\]](${CITE_HREF_PREFIX}1)`));
    assert.ok(out.includes(`[p.12](${CITE_HREF_PREFIX}12)`));
    assert.ok(out.includes("unknown [9] and three-digit [100]"));
    assert.ok(out.includes("Inline code `[1]` stays literal."));
    assert.ok(out.includes("Fenced [1] and [12] stay literal."));
    assert.ok(out.endsWith(`After fence [p.4 \\[Fig\\\\1\\]](${CITE_HREF_PREFIX}1).`));
  });

  it("parses citeRefOf only for integer citation anchors", () => {
    assert.equal(citeRefOf(undefined), null);
    assert.equal(citeRefOf("https://example.com"), null);
    assert.equal(citeRefOf("#other-1"), null);
    assert.equal(citeRefOf(`${CITE_HREF_PREFIX}1`), 1);
    assert.equal(citeRefOf(`${CITE_HREF_PREFIX}42`), 42);
    assert.equal(citeRefOf(`${CITE_HREF_PREFIX}abc`), null);
    assert.equal(citeRefOf(`${CITE_HREF_PREFIX}1.5`), null);
  });
});

describe("ai/sse.ts SseParser boundaries", () => {
  it("handles chunk splits mid-line, CRLF split across chunks, bare CR, comments, and multi-line data", () => {
    const parser = new SseParser();
    assert.deepEqual(parser.push(": keepalive ping\r\n\r\n"), []);

    // Split CRLF across chunk boundary and split event across 3 chunks
    assert.deepEqual(parser.push("event: delta\r"), []);
    assert.deepEqual(parser.push("\ndata:  two leading spaces\rdata: line2\n"), []);
    assert.deepEqual(parser.push("\n"), [{ event: "delta", data: " two leading spaces\nline2" }]);

    // Empty event resets event name; missing event defaults to "message"
    assert.deepEqual(parser.push("event: stale\n\ndata: hello\n\n"), [{ event: "message", data: "hello" }]);

    // Field without colon pushes empty data; unknown fields ignored; multiple events in one chunk
    assert.deepEqual(
      parser.push("id: 99\nretry: 1000\ndata\n\nevent: done\ndata: ok\n\n"),
      [
        { event: "message", data: "" },
        { event: "done", data: "ok" },
      ],
    );
  });

  it("handles large payloads without truncation", () => {
    const parser = new SseParser();
    const big = "x".repeat(50_000);
    const events = parser.push(`event: delta\ndata: ${big}\n\n`);
    assert.equal(events.length, 1);
    assert.equal(events[0].data.length, 50_000);
  });
});

describe("ai/stream.ts postEventStream boundaries", () => {
  function streamFromChunks(chunks) {
    const enc = new TextEncoder();
    return new ReadableStream({
      start(controller) {
        for (const c of chunks) controller.enqueue(enc.encode(c));
        controller.close();
      },
    });
  }

  it("dispatches meta/delta/done/error, skips malformed JSON, and flushes trailing event", async () => {
    const seen = [];
    globalThis.fetch = async () =>
      new Response(
        streamFromChunks([
          'event: meta\ndata: {"conversation_id":"c1","message_id":"m1","degraded":true,"sources":[]}\n\n',
          "event: delta\ndata: {not-json}\n\n",
          'event: delta\ndata: {"text":"Hello "}\n\n',
          'event: error\ndata: {"code":"limit","message":"daily"}\n\n',
          'event: done\ndata: {"message_id":"m1","content":"Hello world","citations":[]}',
        ]),
        { status: 200, headers: { "Content-Type": "text/event-stream" } },
      );

    await postEventStream(
      "/chat",
      { message: "hi" },
      {
        onMeta: (m) => seen.push(["meta", m.conversation_id, m.degraded]),
        onDelta: (t) => seen.push(["delta", t]),
        onError: (e) => seen.push(["error", e.code]),
        onDone: (d) => seen.push(["done", d.content]),
      },
      new AbortController().signal,
    );

    assert.deepEqual(seen, [
      ["meta", "c1", true],
      ["delta", "Hello "],
      ["error", "limit"],
      ["done", "Hello world"],
    ]);
  });

  it("throws ApiError on HTTP error, network failure, or null body, and rethrows AbortError when aborted", async () => {
    globalThis.fetch = async () =>
      new Response(JSON.stringify({ detail: "llm_disabled" }), {
        status: 503,
        headers: { "Content-Type": "application/json" },
      });
    await assert.rejects(
      () => postEventStream("/chat", {}, {}, new AbortController().signal),
      (err) => err instanceof ApiError && err.status === 503 && err.detail === "llm_disabled",
    );

    globalThis.fetch = async () => new Response("gateway html", { status: 502 });
    await assert.rejects(
      () => postEventStream("/chat", {}, {}, new AbortController().signal),
      (err) => err instanceof ApiError && err.status === 502 && err.detail === null,
    );

    globalThis.fetch = async () => {
      throw new TypeError("network down");
    };
    await assert.rejects(
      () => postEventStream("/chat", {}, {}, new AbortController().signal),
      (err) => err instanceof ApiError && err.status === 0,
    );

    const ac = new AbortController();
    globalThis.fetch = async () => {
      ac.abort();
      const err = new Error("Aborted");
      err.name = "AbortError";
      throw err;
    };
    await assert.rejects(
      () => postEventStream("/chat", {}, {}, ac.signal),
      (err) => err.name === "AbortError" && !(err instanceof ApiError),
    );

    globalThis.fetch = async () => ({ ok: true, status: 200, body: null });
    await assert.rejects(
      () => postEventStream("/chat", {}, {}, new AbortController().signal),
      (err) => err instanceof ApiError && err.status === 0,
    );
  });
});

describe("ai/geometry.ts boundaries", () => {
  it("flips PDF bottom-left coordinates to viewer top-left and computes unions", () => {
    const s1 = pdfBoxToScaled({ x1: 10, y1: 20, x2: 110, y2: 120, width: 600, height: 800 }, 3);
    assert.deepEqual(s1, { x1: 10, x2: 110, y1: 680, y2: 780, width: 600, height: 800, pageNumber: 3 });

    const s2 = pdfBoxToScaled({ x1: 0, y1: 0, x2: 600, y2: 800, width: 600, height: 800 }, 3);
    assert.deepEqual(s2, { x1: 0, x2: 600, y1: 0, y2: 800, width: 600, height: 800, pageNumber: 3 });

    assert.deepEqual(unionScaled([s1]), s1);
    const s3 = { x1: 50, x2: 200, y1: 600, y2: 700, width: 600, height: 800, pageNumber: 3 };
    assert.deepEqual(unionScaled([s1, s3]), {
      x1: 10,
      x2: 200,
      y1: 600,
      y2: 780,
      width: 600,
      height: 800,
      pageNumber: 3,
    });
  });
});

describe("MarkdownAnswer sanitization and citation rendering boundaries", () => {
  const citeTitle = (c) => `Jump to ${c.label}`;

  it("strips raw HTML, script, iframe, and markdown images, and neutralizes external & javascript links", () => {
    const hostile = [
      '<script>alert("xss")</script>',
      '<img src="https://evil.example/pixel.png" onerror="alert(1)" />',
      '<iframe src="https://evil.example"></iframe>',
      "![exfil](https://evil.example/leak?q=secret)",
      "[Click here](https://example.com/path)",
      "[https://example.com/same](https://example.com/same)",
      "[Bad](javascript:alert(1))",
    ].join("\n\n");

    const html = renderToStaticMarkup(
      React.createElement(MarkdownAnswer, { content: hostile, citations: [], citeTitle }),
    );

    assert.ok(!html.includes("<script"));
    assert.ok(!html.includes("<img"));
    assert.ok(!html.includes("<iframe"));
    assert.ok(!html.includes("onerror"));
    assert.ok(!html.includes("<a "));
    assert.ok(!html.includes("javascript:"));
    // External link text + URL shown as plain text, deduplicated when identical
    assert.ok(html.includes("Click here"));
    assert.ok(html.includes("(https://example.com/path)"));
    assert.equal(html.split("https://example.com/same").length - 1, 1);
  });

  it("renders citation badges with optional title, preserves code spans, and handles empty/huge input", () => {
    const citations = [makeCitation({ ref: 1, label: "p.4", title: "Paper <Alpha> & Beta" })];
    const html = renderToStaticMarkup(
      React.createElement(MarkdownAnswer, {
        content: "Result [1], code `[1]`, unknown [9].",
        citations,
        citeTitle,
        showTitle: true,
      }),
    );
    assert.ok(html.includes('<button type="button"'));
    assert.ok(html.includes('aria-label="Jump to p.4"'));
    assert.ok(html.includes("Paper &lt;Alpha&gt; &amp; Beta"));
    assert.ok(html.includes("<code>[1]</code>"));
    assert.ok(html.includes("unknown [9]."));

    const emptyHtml = renderToStaticMarkup(
      React.createElement(MarkdownAnswer, { content: "", citations: [], citeTitle }),
    );
    assert.equal(emptyHtml, '<div class="markdown"></div>');

    const hugeHtml = renderToStaticMarkup(
      React.createElement(MarkdownAnswer, { content: "word ".repeat(4000) + "[1]", citations, citeTitle }),
    );
    assert.ok(hugeHtml.includes('<button type="button"'));
  });
});
