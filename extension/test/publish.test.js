// Tests for scripts/publish-extension.mjs and .github/workflows/publish-extension.yml.
// Zero dependencies, no network, no secrets.
import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { build } from "../build.mjs";
import { amoJwt, readZipManifest, requireEnv, verify } from "../../scripts/publish-extension.mjs";

const repo = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const workflowText = readFileSync(join(repo, ".github/workflows/publish-extension.yml"), "utf8");
const version = readFileSync(join(repo, "VERSION"), "utf8").trim();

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

test("verify succeeds on built zips in dry-run mode (tag '-') and matching stable tag without secrets", () => {
  build();
  const dry = verify("-");
  assert.equal(dry.chrome.version, version);
  assert.equal(dry.firefox.version, version);
  assert.match(dry.firefox.gecko, /^\{[0-9a-f-]{36}\}$/);

  const chromeManifest = readZipManifest(readFileSync(dry.chrome.zip));
  assert.equal(chromeManifest.manifest_version, 3);
  assert.equal(chromeManifest.browser_specific_settings, undefined);

  const exact = verify(`v${version}`);
  assert.equal(exact.chrome.version, version);

  assert.throws(() => verify("v99.99.99"), /does not match VERSION/);
});

test("publish-extension workflow defaults to dry_run and blocks Firefox AMO on tag push", () => {
  // Dry-run defaults true; target defaults chrome-only.
  assert.match(workflowText, /dry_run:\s*\n(?:\s+.*\n)*?\s+default:\s*true\b/);
  assert.match(workflowText, /target:\s*\n(?:\s+.*\n)*?\s+default:\s*chrome-only\b/);

  // Extract job blocks by top-level 2-space indent under jobs:.
  const chromeBlock = workflowText.match(/^  chrome-web-store:\n([\s\S]*?)(?=^  firefox-amo:)/m)?.[1] ?? "";
  const firefoxBlock = workflowText.match(/^  firefox-amo:\n([\s\S]*)$/m)?.[1] ?? "";
  assert.ok(chromeBlock.length > 0, "chrome-web-store job block found");
  assert.ok(firefoxBlock.length > 0, "firefox-amo job block found");

  // Chrome runs on stable tag push or non-dry-run workflow_dispatch, behind chrome-web-store environment.
  const chromeIf = chromeBlock.match(/^\s+if:\s*(.+)$/m)?.[1] ?? "";
  assert.match(chromeIf, /github\.event_name == 'push'/);
  assert.match(chromeIf, /!inputs\.dry_run/);
  assert.match(chromeBlock, /environment:\s*\n\s+name:\s*chrome-web-store\b/);

  // Firefox AMO must NOT run on tag push; only explicit manual workflow_dispatch with dry_run=false.
  const firefoxIf = firefoxBlock.match(/^\s+if:\s*(.+)$/m)?.[1] ?? "";
  assert.ok(!firefoxIf.includes("github.event_name == 'push'"), "firefox-amo must never trigger on push");
  assert.match(firefoxIf, /github\.event_name == 'workflow_dispatch'/);
  assert.match(firefoxIf, /!inputs\.dry_run/);
  assert.match(firefoxIf, /inputs\.target == 'firefox-only'/);
  assert.match(firefoxBlock, /environment:\s*\n\s+name:\s*firefox-amo\b/);
});
