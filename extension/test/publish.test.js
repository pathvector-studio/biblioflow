// Tests for scripts/publish-extension.mjs and .github/workflows/publish-extension.yml.
// Zero dependencies, no network, no secrets, isolated temp dir (never races with extension/dist).
import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { buildManifest } from "../manifest.mjs";
import { amoJwt, readZipManifest, requireEnv, verify } from "../../scripts/publish-extension.mjs";

const repo = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const workflowLines = readFileSync(join(repo, ".github/workflows/publish-extension.yml"), "utf8").split("\n");
const version = readFileSync(join(repo, "VERSION"), "utf8").trim();

// Minimal store-only (method 0) zip containing a single manifest.json entry for readZipManifest/verify tests.
function makeManifestZip(manifest) {
  const name = Buffer.from("manifest.json", "utf8");
  const data = Buffer.from(JSON.stringify(manifest), "utf8");
  const lh = Buffer.alloc(30);
  lh.writeUInt32LE(0x04034b50, 0);
  lh.writeUInt16LE(20, 4);
  lh.writeUInt16LE(0, 8);
  lh.writeUInt32LE(data.length, 18);
  lh.writeUInt32LE(data.length, 22);
  lh.writeUInt16LE(name.length, 26);
  return Buffer.concat([lh, name, data]);
}

// Extracts lines belonging to an indented YAML block starting at a line matching exactKey.
function yamlBlock(lines, exactLine) {
  const start = lines.findIndex((l) => l === exactLine);
  assert.ok(start >= 0, `expected line "${exactLine}" in publish-extension.yml`);
  const indent = exactLine.length - exactLine.trimStart().length;
  const block = [];
  for (let i = start + 1; i < lines.length; i++) {
    const line = lines[i];
    if (line.trim() === "" || line.trimStart().startsWith("#")) continue;
    const curIndent = line.length - line.trimStart().length;
    if (curIndent <= indent) break;
    block.push(line);
  }
  return block;
}

test("requireEnv returns trimmed values and throws without echoing secrets", () => {
  const got = requireEnv(["A", "B"], { A: "  val-a ", B: "val-b" });
  assert.deepEqual(got, { A: "val-a", B: "val-b" });

  assert.throws(
    () => requireEnv(["A", "MISSING_ONE", "BLANK_ONE"], { A: "super-secret-value", BLANK_ONE: "   " }),
    (err) => {
      assert.match(err.message, /missing required secret\(s\): MISSING_ONE, BLANK_ONE/);
      assert.ok(!err.message.includes("super-secret-value"), "must not leak present secret values");
      return true;
    },
  );
});

test("amoJwt produces a valid HS256 JWT with 60s expiry", () => {
  const token = amoJwt("user:12345:678", "test-secret", 1_700_000_000);
  const parts = token.split(".");
  assert.equal(parts.length, 3);
  const head = JSON.parse(Buffer.from(parts[0], "base64url").toString("utf8"));
  const body = JSON.parse(Buffer.from(parts[1], "base64url").toString("utf8"));
  assert.deepEqual(head, { alg: "HS256", typ: "JWT" });
  assert.equal(body.iss, "user:12345:678");
  assert.equal(body.iat, 1_700_000_000);
  assert.equal(body.exp, 1_700_000_060);
  assert.match(body.jti, /^[0-9a-f-]{36}$/);
  const expectedSig = createHmac("sha256", "test-secret").update(`${parts[0]}.${parts[1]}`).digest("base64url");
  assert.equal(parts[2], expectedSig);
});

test("verify succeeds in dry-run mode (tag '-') and matching stable tag without secrets", () => {
  const dir = mkdtempSync(join(tmpdir(), "bf-publish-test-"));
  try {
    for (const browser of ["chrome", "firefox"]) {
      const zipPath = join(dir, `biblioflow-clipper-${browser}-${version}.zip`);
      writeFileSync(zipPath, makeManifestZip(buildManifest(browser, version)));
    }
    const dry = verify("-", dir);
    assert.equal(dry.chrome.version, version);
    assert.equal(dry.firefox.version, version);
    assert.match(dry.firefox.gecko, /^\{[0-9a-f-]{36}\}$/);

    const chromeManifest = readZipManifest(readFileSync(dry.chrome.zip));
    assert.equal(chromeManifest.manifest_version, 3);
    assert.equal(chromeManifest.browser_specific_settings, undefined);

    const exact = verify(`v${version}`, dir);
    assert.equal(exact.chrome.version, version);

    assert.throws(() => verify("v99.99.99", dir), /does not match VERSION/);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("publish-extension workflow defaults to dry_run and blocks Firefox AMO on tag push", () => {
  const dryRunBlock = yamlBlock(workflowLines, "      dry_run:");
  assert.ok(dryRunBlock.some((l) => l.trim() === "default: true"), "dry_run must default to true");

  const targetBlock = yamlBlock(workflowLines, "      target:");
  assert.ok(targetBlock.some((l) => l.trim() === "default: chrome-only"), "target must default to chrome-only");

  const chromeBlock = yamlBlock(workflowLines, "  chrome-web-store:");
  const chromeIf = chromeBlock.find((l) => l.trimStart().startsWith("if:")) ?? "";
  assert.ok(chromeIf.includes("github.event_name == 'push'"), "chrome-web-store runs on tag push");
  assert.ok(chromeIf.includes("!inputs.dry_run"), "chrome-web-store skips when dry_run is true");
  assert.ok(chromeBlock.some((l) => l.trim() === "name: chrome-web-store"), "chrome-web-store uses approval environment");

  const firefoxBlock = yamlBlock(workflowLines, "  firefox-amo:");
  const firefoxIf = firefoxBlock.find((l) => l.trimStart().startsWith("if:")) ?? "";
  assert.ok(!firefoxIf.includes("github.event_name == 'push'"), "firefox-amo must never trigger on push");
  assert.ok(firefoxIf.includes("github.event_name == 'workflow_dispatch'"), "firefox-amo is workflow_dispatch only");
  assert.ok(firefoxIf.includes("!inputs.dry_run"), "firefox-amo skips when dry_run is true");
  assert.ok(firefoxIf.includes("inputs.target == 'firefox-only'"), "firefox-amo requires explicit target selection");
  assert.ok(firefoxBlock.some((l) => l.trim() === "name: firefox-amo"), "firefox-amo uses approval environment");
});
