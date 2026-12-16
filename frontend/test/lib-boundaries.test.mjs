import { describe, it } from "node:test";
import assert from "node:assert/strict";
import { authorName, authorsToText, formatAuthors, textToAuthors } from "@/lib/format";
import { flattenCollections } from "@/lib/collections";
import { buildInkPosition, getInkPosition, isInkAnnotation, pointsToSvgPath } from "@/lib/ink";
import { htmlDocument } from "@/lib/bibliography";
import { fmt } from "../lib/i18n/index.tsx";
import { ja } from "../lib/i18n/ja.ts";
import { en } from "../lib/i18n/en.ts";

describe("format.ts author boundaries", () => {
  it("handles empty, exact max, max+1, max=0, and huge author lists", () => {
    assert.equal(formatAuthors([]), "");
    assert.equal(authorName({ family: "Aristotle" }), "Aristotle");
    assert.equal(authorName({ family: "Turing", given: "" }), "Turing");
    assert.equal(authorName({ family: "Turing", given: null }), "Turing");
    assert.equal(authorName({ family: "Turing", given: "Alan" }), "Alan Turing");

    const three = [
      { family: "A", given: "One" },
      { family: "B", given: "Two" },
      { family: "C", given: null },
    ];
    assert.equal(formatAuthors(three, 3), "One A, Two B, C");
    assert.equal(formatAuthors([...three, { family: "D", given: "Four" }], 3), "One A, Two B, C, et al.");
    assert.equal(formatAuthors(three, 1), "One A, et al.");
    assert.equal(formatAuthors(three, 0), ", et al.");

    const thousand = Array.from({ length: 1000 }, (_, i) => ({ family: `Author${i}`, given: `G${i}` }));
    assert.equal(formatAuthors(thousand), "G0 Author0, G1 Author1, G2 Author2, et al.");
  });

  it("round-trips authorsToText and textToAuthors across edge cases", () => {
    assert.deepEqual(textToAuthors(""), []);
    assert.deepEqual(textToAuthors("   \n\r\n\t\n  "), []);

    const parsed = textToAuthors(
      [
        "van der Waals, Johannes Diderik",
        "Smith, Jr., John",
        "Aristotle",
        "Ada   Augusta   Lovelace",
        "Solo,",
        ", GivenOnly",
        "山田, 太郎\r",
      ].join("\n"),
    );
    assert.deepEqual(parsed, [
      { family: "van der Waals", given: "Johannes Diderik" },
      { family: "Smith", given: "Jr., John" },
      { family: "Aristotle", given: null },
      { family: "Lovelace", given: "Ada Augusta" },
      { family: "Solo", given: null },
      { family: "", given: "GivenOnly" },
      { family: "山田", given: "太郎" },
    ]);

    const clean = [
      { family: "van der Waals", given: "Johannes" },
      { family: "Aristotle", given: null },
      { family: "佐藤", given: "花子" },
    ];
    assert.deepEqual(textToAuthors(authorsToText(clean)), clean);
  });
});

describe("collections.ts flattenCollections boundaries", () => {
  const col = (id, name, parent_id = null) => ({ id, name, parent_id, paper_count: 0 });

  it("handles empty list, alphabetical sibling sort, deep nesting, and orphan parent_id", () => {
    assert.deepEqual(flattenCollections([]), []);

    const list = [
      col("c-z", "Zeta"),
      col("c-a", "Alpha"),
      col("c-a-2", "Beta", "c-a"),
      col("c-a-1", "Aardvark", "c-a"),
      col("c-orphan", "Orphan", "missing-parent-id"),
      col("c-deep", "Deep", "c-a-1"),
    ];
    const flat = flattenCollections(list);
    assert.deepEqual(
      flat.map((x) => [x.collection.id, x.depth]),
      [
        ["c-a", 0],
        ["c-a-1", 1],
        ["c-deep", 2],
        ["c-a-2", 1],
        ["c-orphan", 0],
        ["c-z", 0],
      ],
    );
  });

  it("handles a 25-level deep chain without losing nodes", () => {
    const chain = Array.from({ length: 25 }, (_, i) => col(`n-${i}`, `Level ${String(i).padStart(2, "0")}`, i === 0 ? null : `n-${i - 1}`));
    const flat = flattenCollections(chain);
    assert.equal(flat.length, 25);
    assert.equal(flat[0].depth, 0);
    assert.equal(flat[24].depth, 24);
  });
});

describe("ink.ts handwriting annotation boundaries", () => {
  const validPos = {
    boundingRect: { x1: 10, y1: 20, x2: 100, y2: 200, width: 1000, height: 1400, pageNumber: 1 },
    rects: [],
    ink: { version: 1, strokeWidth: 4, paths: ["M 10 20 L 100 200"] },
  };

  it("rejects malformed, non-finite, degenerate, and wrong-version ink positions", () => {
    assert.equal(getInkPosition(null), null);
    assert.equal(getInkPosition(undefined), null);
    assert.equal(getInkPosition("str"), null);
    assert.equal(getInkPosition({}), null);
    assert.equal(getInkPosition({ ...validPos, boundingRect: { ...validPos.boundingRect, x1: Number.NaN } }), null);
    assert.equal(getInkPosition({ ...validPos, boundingRect: { ...validPos.boundingRect, x2: Number.POSITIVE_INFINITY } }), null);
    assert.equal(getInkPosition({ ...validPos, boundingRect: { ...validPos.boundingRect, x2: 10 } }), null);
    assert.equal(getInkPosition({ ...validPos, boundingRect: { ...validPos.boundingRect, y2: 19 } }), null);
    assert.equal(getInkPosition({ ...validPos, boundingRect: { ...validPos.boundingRect, width: 0 } }), null);
    assert.equal(getInkPosition({ ...validPos, boundingRect: { ...validPos.boundingRect, height: -5 } }), null);
    assert.equal(getInkPosition({ ...validPos, ink: { ...validPos.ink, version: 2 } }), null);
    assert.equal(getInkPosition({ ...validPos, ink: { ...validPos.ink, strokeWidth: Number.NaN } }), null);
    assert.equal(getInkPosition({ ...validPos, ink: { ...validPos.ink, paths: [] } }), null);
    assert.equal(getInkPosition({ ...validPos, ink: { ...validPos.ink, paths: [""] } }), null);

    assert.deepEqual(getInkPosition(validPos), validPos);
    assert.equal(isInkAnnotation({ kind: "area", position: validPos }), true);
    assert.equal(isInkAnnotation({ kind: "highlight", position: validPos }), false);
    assert.equal(isInkAnnotation({ kind: "underline", position: validPos }), false);
    assert.equal(isInkAnnotation({ kind: "area", position: {} }), false);
  });

  it("builds SVG paths and InkPosition with micro-stroke rejection, edge clamping, and large strokes", () => {
    assert.equal(pointsToSvgPath([]), "");
    assert.equal(pointsToSvgPath([{ x: 1.24, y: 2.76 }]), "M 1.2 2.8");
    assert.equal(
      pointsToSvgPath([
        { x: 0, y: 0 },
        { x: 10.05, y: 20.14 },
      ]),
      "M 0 0 L 10.1 20.1",
    );

    assert.equal(buildInkPosition([], 1000, 1400, 1, 4), null);
    assert.equal(buildInkPosition([{ x: 50, y: 50 }], 1000, 1400, 1, 4), null);
    // Total distance < 2px is ignored as accidental tap
    assert.equal(
      buildInkPosition(
        [
          { x: 50, y: 50 },
          { x: 51, y: 51 },
        ],
        1000,
        1400,
        1,
        4,
      ),
      null,
    );

    // Horizontal line near top-left edge is clamped to [0, normWidth] and has positive width/height
    const edge = buildInkPosition(
      [
        { x: 0, y: 0 },
        { x: 10, y: 0 },
      ],
      1000,
      1400,
      2,
      4,
    );
    assert.ok(edge !== null);
    assert.equal(edge.boundingRect.x1, 0);
    assert.equal(edge.boundingRect.y1, 0);
    assert.ok(edge.boundingRect.x2 > edge.boundingRect.x1);
    assert.ok(edge.boundingRect.y2 > edge.boundingRect.y1);
    assert.equal(edge.boundingRect.pageNumber, 2);

    // 1,000-point stroke succeeds and passes getInkPosition validation
    const many = Array.from({ length: 1000 }, (_, i) => ({ x: i, y: (i % 50) + 10 }));
    const built = buildInkPosition(many, 1000, 1400, 1, 2);
    assert.ok(built !== null);
    assert.ok(getInkPosition(built) !== null);
  });
});

describe("bibliography.ts htmlDocument escaping", () => {
  it("strips HTML-significant characters from title while preserving fragment and unicode", () => {
    const doc = htmlDocument("<div class='csl-entry'>Entry</div>", '<script>"A & B"</script> 参考文献');
    assert.ok(doc.includes("<title>scriptA  B/script 参考文献</title>"));
    assert.ok(!doc.includes("<title><script>"));
    assert.ok(doc.includes("<div class='csl-entry'>Entry</div>"));

    const empty = htmlDocument("", "");
    assert.ok(empty.includes("<title></title>"));
  });
});

describe("i18n fmt and ja/en dictionary parity", () => {
  it("replaces placeholders including 0, missing keys, repeats, and special replacement chars", () => {
    assert.equal(fmt("", { a: 1 }), "");
    assert.equal(fmt("{from}–{to} / {total}", { from: 0, to: 0, total: 0 }), "0–0 / 0");
    assert.equal(fmt("Hello {name}, {name}!", { name: "$& $1 $$" }), "Hello $& $1 $$, $& $1 $$!");
    assert.equal(fmt("Missing: {unknown}", {}), "Missing: ");
  });

  it("keeps identical nested keys, non-empty strings, and matching {placeholders} between ja and en", () => {
    const extractPlaceholders = (s) => [...new Set([...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]))].sort();

    function compare(jaNode, enNode, prefix) {
      assert.equal(typeof jaNode, typeof enNode, `type mismatch at ${prefix}`);
      if (typeof jaNode === "string") {
        assert.ok(jaNode.length > 0, `empty ja string at ${prefix}`);
        assert.ok(enNode.length > 0, `empty en string at ${prefix}`);
        assert.deepEqual(
          extractPlaceholders(jaNode),
          extractPlaceholders(enNode),
          `placeholder mismatch at ${prefix}`,
        );
        return;
      }
      const jaKeys = Object.keys(jaNode).sort();
      const enKeys = Object.keys(enNode).sort();
      assert.deepEqual(jaKeys, enKeys, `keys mismatch at ${prefix || "<root>"}`);
      for (const k of jaKeys) {
        compare(jaNode[k], enNode[k], prefix ? `${prefix}.${k}` : k);
      }
    }

    compare(ja, en, "");
  });
});
