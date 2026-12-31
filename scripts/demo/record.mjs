// Automated JANOG demo screen capture driven by Playwright.
// Runs inside mcr.microsoft.com/playwright:v1.57.0-noble via scripts/record-janog-demo.sh.
// Drives a throwaway seeded BiblioFlow instance through the 7 storyboard scenes,
// recording a continuous 1280x720 WebM video plus scene-by-scene PNG screenshots.
import { createServer } from "node:http";
import { mkdirSync, readFileSync, renameSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { chromium } from "playwright-core";

const BASE_URL = process.env.DEMO_BASE_URL || "http://biblioflow-gateway:8080";
const EMAIL = process.env.DEMO_EMAIL || "demo@example.com";
const PASSWORD = process.env.DEMO_PASSWORD || "";
const PAT = process.env.DEMO_PAT || "";
const WORKSPACE_ID = process.env.DEMO_WORKSPACE_ID || "";
const OUT_DIR = process.env.DEMO_OUT_DIR || "/out";
const BACKUP_LOG_PATH = process.env.DEMO_BACKUP_LOG || "/work/backup-check.txt";
const CLIPPER_PDF_PATH = process.env.DEMO_CLIPPER_PDF || "/work/clipper-paper.pdf";
const PACE = Number(process.env.DEMO_PACE || "1.0");

const SCREENSHOTS_DIR = join(OUT_DIR, "screenshots");
const VIDEO_TMP_DIR = join(OUT_DIR, "_video_tmp");
mkdirSync(SCREENSHOTS_DIR, { recursive: true });
mkdirSync(VIDEO_TMP_DIR, { recursive: true });

const pause = (ms) => new Promise((r) => setTimeout(r, Math.max(200, Math.round(ms * PACE))));

function escapeHtml(s) {
  return s.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
}

function slideHtml({ badge, title, subtitle, bodyHtml, footer }) {
  return `<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8" />
<style>
  * { box-sizing: border-box; }
  body {
    margin: 0;
    width: 1280px;
    height: 720px;
    font-family: "IPAPGothic", "IPAGothic", system-ui, -apple-system, sans-serif;
    background: linear-gradient(135deg, #0f172a 0%, #1e293b 55%, #0f172a 100%);
    color: #f8fafc;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    padding: 48px 64px;
    overflow: hidden;
  }
  .badge {
    display: inline-block;
    background: rgba(56, 189, 248, 0.16);
    border: 1px solid rgba(56, 189, 248, 0.45);
    color: #7dd3fc;
    font-size: 16px;
    font-weight: 700;
    padding: 6px 16px;
    border-radius: 999px;
    letter-spacing: 0.04em;
    margin-bottom: 18px;
  }
  h1 { margin: 0 0 12px; font-size: 40px; line-height: 1.25; font-weight: 800; }
  .subtitle { margin: 0 0 28px; font-size: 20px; color: #cbd5e1; line-height: 1.5; }
  .grid3 { display: grid; grid-template-columns: repeat(3, 1fr); gap: 20px; margin-top: 8px; }
  .card {
    background: rgba(30, 41, 59, 0.85);
    border: 1px solid rgba(148, 163, 184, 0.25);
    border-radius: 14px;
    padding: 22px;
  }
  .card h2 { margin: 0 0 10px; font-size: 20px; color: #38bdf8; }
  .card p { margin: 0; font-size: 16px; color: #e2e8f0; line-height: 1.6; }
  .terminal {
    background: #020617;
    border: 1px solid #334155;
    border-radius: 12px;
    padding: 20px 24px;
    font-family: "IPAGothic", ui-monospace, SFMono-Regular, monospace;
    font-size: 14px;
    line-height: 1.55;
    color: #e2e8f0;
    white-space: pre-wrap;
    overflow: hidden;
    max-height: 410px;
  }
  .terminal .ok { color: #4ade80; }
  .terminal .cmd { color: #38bdf8; font-weight: 700; }
  .install-box {
    background: #020617;
    border: 1px solid #38bdf8;
    border-radius: 12px;
    padding: 18px 24px;
    font-family: "IPAGothic", ui-monospace, monospace;
    font-size: 18px;
    color: #7dd3fc;
    margin: 14px 0 22px;
  }
  .links { display: grid; grid-template-columns: repeat(3, 1fr); gap: 18px; }
  .link-card {
    background: rgba(15, 23, 42, 0.85);
    border: 1px solid rgba(148, 163, 184, 0.3);
    border-radius: 12px;
    padding: 18px;
  }
  .link-card .k { font-size: 14px; color: #94a3b8; margin-bottom: 6px; }
  .link-card .v { font-size: 16px; color: #f8fafc; font-weight: 700; word-break: break-all; }
  .footer {
    display: flex;
    justify-content: space-between;
    align-items: center;
    border-top: 1px solid rgba(148, 163, 184, 0.2);
    padding-top: 16px;
    font-size: 15px;
    color: #94a3b8;
  }
</style>
</head>
<body>
  <div>
    <div class="badge">${escapeHtml(badge)}</div>
    <h1>${escapeHtml(title)}</h1>
    <p class="subtitle">${escapeHtml(subtitle)}</p>
    ${bodyHtml}
  </div>
  <div class="footer">
    <span>BiblioFlow — Self-Hosted Paper Manager (MIT License)</span>
    <span>${escapeHtml(footer)}</span>
  </div>
</body>
</html>`;
}

// Synthetic publisher page + interactive BiblioFlow extension popup overlay.
// Clicking "保存" actually uploads the fake PDF and metadata to the live throwaway instance.
function clipperPageHtml(mockServerUrl) {
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="citation_title" content="Scalable BGP EVPN Route Reflection in Multi-Tenant Clos Fabrics" />
<meta name="citation_author" content="Sato, Kenji" />
<meta name="citation_author" content="Takahashi, Miki" />
<meta name="citation_publication_date" content="2025/01/15" />
<meta name="citation_pdf_url" content="${mockServerUrl}/paper.pdf" />
<title>Scalable BGP EVPN Route Reflection in Multi-Tenant Clos Fabrics</title>
<style>
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: "IPAPGothic", system-ui, -apple-system, sans-serif;
    background: #f8fafc;
    color: #0f172a;
  }
  header {
    background: #7f1d1d;
    color: #fff;
    padding: 14px 32px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 15px;
  }
  .brand { font-weight: 800; font-size: 20px; letter-spacing: 0.02em; }
  main {
    max-width: 820px;
    margin: 32px 0 32px 48px;
    background: #fff;
    border: 1px solid #e2e8f0;
    border-radius: 10px;
    padding: 28px 34px;
    box-shadow: 0 1px 3px rgba(15, 23, 42, 0.06);
  }
  .tag { display: inline-block; background: #fee2e2; color: #991b1b; padding: 3px 10px; border-radius: 999px; font-size: 12px; font-weight: 700; }
  h1 { font-size: 26px; margin: 12px 0 8px; line-height: 1.3; }
  .authors { color: #334155; font-size: 15px; margin-bottom: 16px; }
  .meta { color: #64748b; font-size: 13px; margin-bottom: 20px; }
  .abstract { font-size: 15px; line-height: 1.7; color: #1e293b; border-top: 1px solid #e2e8f0; padding-top: 16px; }

  /* Floating BiblioFlow browser extension popup */
  .ext-popup {
    position: fixed;
    top: 56px;
    right: 28px;
    width: 360px;
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 12px;
    box-shadow: 0 18px 40px rgba(15, 23, 42, 0.25);
    padding: 18px 20px;
    font-family: "IPAPGothic", system-ui, sans-serif;
    z-index: 1000;
  }
  .ext-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 10px;
    padding-bottom: 8px;
    border-bottom: 1px solid #e2e8f0;
  }
  .ext-title { font-size: 16px; font-weight: 800; color: #0f172a; }
  .ext-badge { font-size: 11px; background: #e0f2fe; color: #0369a1; padding: 2px 8px; border-radius: 999px; font-weight: 700; }
  .ext-popup dl { margin: 0 0 12px; font-size: 13px; }
  .ext-popup dt { color: #64748b; font-weight: 700; margin-top: 6px; font-size: 11px; }
  .ext-popup dd { margin: 2px 0 0; color: #0f172a; line-height: 1.4; }
  .ext-btn {
    width: 100%;
    background: #0f172a;
    color: #fff;
    border: none;
    border-radius: 8px;
    padding: 10px 14px;
    font-size: 14px;
    font-weight: 700;
    cursor: pointer;
  }
  .ext-btn:disabled { opacity: 0.6; cursor: default; }
  .ext-status {
    margin-top: 10px;
    padding: 10px 12px;
    border-radius: 8px;
    font-size: 13px;
    background: #ecfdf5;
    border: 1px solid #a7f3d0;
    color: #065f46;
    display: none;
  }
  .ext-status a { color: #047857; font-weight: 700; text-decoration: underline; margin-left: 8px; }
</style>
</head>
<body>
  <header>
    <span class="brand">SyntheticPreprint.example</span>
    <span>Networking &amp; Internet Architecture (Fake Demo Paper)</span>
  </header>
  <main>
    <span class="tag">SYNTHETIC DEMO PAPER — cs.NI</span>
    <h1>Scalable BGP EVPN Route Reflection in Multi-Tenant Clos Fabrics</h1>
    <div class="authors">Kenji Sato, Miki Takahashi</div>
    <div class="meta">Submitted 15 Jan 2025 · Synthetic paper (no DOI / arXiv ID) · PDF Available</div>
    <div class="abstract">
      <strong>Abstract:</strong> Large multi-tenant Clos fabrics rely on BGP EVPN control planes to distribute MAC/IP reachability across thousands of leaf switches. This synthetic demonstration paper evaluates hierarchical route reflection topologies, convergence latency under link flaps, and memory overhead on commodity switch control planes. All numbers and author names are fictional for the BiblioFlow JANOG demonstration.
    </div>
  </main>

  <aside class="ext-popup" aria-label="BiblioFlow Extension Popup">
    <div class="ext-header">
      <span class="ext-title">BiblioFlow Clipper</span>
      <span class="ext-badge">拡張機能</span>
    </div>
    <dl>
      <dt>タイトル</dt>
      <dd>Scalable BGP EVPN Route Reflection in Multi-Tenant Clos Fabrics</dd>
      <dt>著者</dt>
      <dd>Sato, Kenji; Takahashi, Miki</dd>
      <dt>年 / 識別子</dt>
      <dd>2025 · なし（保存時に BF- で自動採番）</dd>
      <dt>PDF</dt>
      <dd>検出済み（paper.pdf を自動添付）</dd>
      <dt>保存先ワークスペース</dt>
      <dd>個人（JANOG Demo）</dd>
    </dl>
    <button id="ext-save-btn" class="ext-btn" type="button">BiblioFlow に保存</button>
    <div id="ext-result" class="ext-status" role="status">
      <span id="ext-result-text">保存しました（PDF 添付済み）</span>
      <a id="ext-open-link" href="#">BiblioFlow で開く →</a>
    </div>
  </aside>

  <script>
    const btn = document.getElementById("ext-save-btn");
    const res = document.getElementById("ext-result");
    const link = document.getElementById("ext-open-link");
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      btn.textContent = "保存中...";
      const r = await fetch("/api/clipper-save", { method: "POST" });
      const data = await r.json();
      if (!r.ok) {
        btn.textContent = "エラー: " + (data.error || r.status);
        return;
      }
      btn.textContent = "保存完了 ✓";
      link.href = data.paperUrl;
      res.style.display = "block";
    });
  </script>
</body>
</html>`;
}

async function injectCaption(page, sceneTag, text) {
  await page.evaluate(
    ({ sceneTag, text }) => {
      let el = document.getElementById("__demo_caption__");
      if (!el) {
        el = document.createElement("div");
        el.id = "__demo_caption__";
        Object.assign(el.style, {
          position: "fixed",
          left: "24px",
          right: "24px",
          bottom: "16px",
          zIndex: "2147483647",
          background: "rgba(15, 23, 42, 0.90)",
          color: "#f8fafc",
          border: "1px solid rgba(56, 189, 248, 0.45)",
          borderRadius: "10px",
          padding: "10px 18px",
          display: "flex",
          alignItems: "center",
          gap: "14px",
          fontFamily: '"IPAPGothic", "IPAGothic", system-ui, sans-serif',
          fontSize: "15px",
          lineHeight: "1.45",
          boxShadow: "0 10px 25px rgba(0,0,0,0.35)",
          pointerEvents: "none",
        });
        document.body.appendChild(el);
      }
      el.innerHTML = "";
      const tag = document.createElement("span");
      tag.textContent = sceneTag;
      Object.assign(tag.style, {
        background: "#0284c7",
        color: "#fff",
        fontWeight: "700",
        fontSize: "12px",
        padding: "3px 10px",
        borderRadius: "999px",
        whiteSpace: "nowrap",
      });
      const msg = document.createElement("span");
      msg.textContent = text;
      el.append(tag, msg);
    },
    { sceneTag, text },
  );
}

// Start a local HTTP server inside the Playwright container that serves the fake paper page
// and proxies the one-click extension save to the live BiblioFlow API using the throwaway PAT.
async function startMockPublisher() {
  const pdfBytes = readFileSync(CLIPPER_PDF_PATH);
  let savedPaperId = null;

  const server = createServer(async (req, res) => {
    if (req.url === "/paper") {
      res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
      res.end(clipperPageHtml("http://127.0.0.1:18999"));
      return;
    }
    if (req.url === "/paper.pdf") {
      res.writeHead(200, { "Content-Type": "application/pdf" });
      res.end(pdfBytes);
      return;
    }
    if (req.url === "/api/clipper-save" && req.method === "POST") {
      try {
        const form = new FormData();
        // No `identifier`: an explicit arXiv ID is resolved online and trusted, so a made-up one would
        // import the real paper that owns it. The fake paper gets an internal BF- identifier instead.
        form.append("file", new Blob([pdfBytes], { type: "application/pdf" }), "scalable-bgp-evpn-route-reflection.pdf");
        form.append("workspace_id", WORKSPACE_ID);
        const up = await fetch(`${BASE_URL}/api/v1/papers/upload`, {
          method: "POST",
          headers: { Authorization: `Bearer ${PAT}` },
          body: form,
        });
        if (!up.ok) {
          const detail = await up.text();
          res.writeHead(500, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ error: `upload ${up.status}: ${detail}` }));
          return;
        }
        const created = await up.json();
        savedPaperId = created.id;

        // Enrich with clean fake metadata (offline/deterministic, no external API needed).
        await fetch(`${BASE_URL}/api/v1/papers/${savedPaperId}`, {
          method: "PATCH",
          headers: {
            Authorization: `Bearer ${PAT}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            title: "Scalable BGP EVPN Route Reflection in Multi-Tenant Clos Fabrics",
            authors: [
              { family: "Sato", given: "Kenji" },
              { family: "Takahashi", given: "Miki" },
            ],
            year: 2025,
            venue: "Proc. Synthetic Networking Symposium",
            status: "reading",
            tags: ["BGP", "EVPN", "Clos"],
            abstract:
              "Synthetic demo paper evaluating hierarchical BGP EVPN route reflection topologies and control-plane convergence in multi-tenant Clos fabrics.",
            notes_md: "## メモ\n- Clos 構成での Route Reflector 階層設計と収束時間の比較（架空デモデータ）",
          }),
        });

        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ paperId: savedPaperId, paperUrl: `${BASE_URL}/papers/${savedPaperId}` }));
      } catch (err) {
        res.writeHead(500, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ error: String(err) }));
      }
      return;
    }
    res.writeHead(404);
    res.end("not found");
  });

  await new Promise((resolve) => server.listen(18999, "127.0.0.1", resolve));
  return { server, getSavedPaperId: () => savedPaperId };
}

async function showSlide(page, opts) {
  await page.goto("about:blank");
  await page.setContent(slideHtml(opts));
}

async function main() {
  const { server, getSavedPaperId } = await startMockPublisher();
  const browser = await chromium.launch({ headless: true });

  const context = await browser.newContext({
    viewport: { width: 1280, height: 720 },
    locale: "ja-JP",
    recordVideo: { dir: VIDEO_TMP_DIR, size: { width: 1280, height: 720 } },
  });
  const page = await context.newPage();

  // Pre-authenticate silently before Scene 0 so transitions into BiblioFlow are seamless.
  await page.goto(`${BASE_URL}/login`, { waitUntil: "networkidle" });
  await page.fill("#email", EMAIL);
  await page.fill("#password", PASSWORD);
  await page.click('button[type="submit"]');
  await page.waitForURL("**/library", { timeout: 15000 });
  // Dismiss semantic-search-off banner once so the library view stays clean.
  const dismissBtn = page.getByRole("button", { name: "閉じる" });
  if (await dismissBtn.isVisible().catch(() => false)) {
    await dismissBtn.click();
  }

  // --- Scene 0: Problem ---
  await showSlide(page, {
      badge: "JANOG デモ動画",
      title: "BiblioFlow — 手元で完結する論文・技術資料マネージャー",
      subtitle: "Docker Compose ひとつで起動。ブラウザだけで閲覧・検索・チーム共有まで完結する OSS。",
      bodyHtml: `
        <div class="grid3">
          <div class="card">
            <h2>1. PDF が散らばる</h2>
            <p>ダウンロードフォルダに <code>2501.xxxxx.pdf</code> が溜まり、必要なときに本文や出典を探し出せない。</p>
          </div>
          <div class="card">
            <h2>2. クラウド依存の壁</h2>
            <p>社外秘資料や未公開ドラフトを外部クラウドに預けにくく、チーム共有の統制も取りづらい。</p>
          </div>
          <div class="card">
            <h2>3. 独自形式への囲い込み</h2>
            <p>専用デスクトップアプリや独自 DB に閉じ込められ、Obsidian や運用スクリプトから直接触れない。</p>
          </div>
        </div>`,
      footer: "Scene 0 / 6 : 課題と BiblioFlow の解決策",
    });
  await pause(500);
  await page.screenshot({ path: join(SCREENSHOTS_DIR, "00-problem.png") });
  await pause(8000);

  // --- Scene 1: One-click save from browser extension ---
  await page.goto("http://127.0.0.1:18999/paper", { waitUntil: "networkidle" });
  await injectCaption(page, "Scene 1 · ブラウザ拡張", "論文ページからタイトル・著者・識別子・PDF を自動検出し、ワンクリックで保存します（拡張の画面は再現。ストアは審査中）。");
  await pause(3000);
  await page.click("#ext-save-btn");
  await page.waitForSelector("#ext-result", { state: "visible", timeout: 15000 });
  await pause(1200);
  await page.screenshot({ path: join(SCREENSHOTS_DIR, "01-extension-save.png") });
  await pause(3500);

  await injectCaption(page, "Scene 1 · BiblioFlow で開く", "保存完了後、そのままブラウザ上の 2 ペイン PDF リーダーへ移動します。");
  await page.click("#ext-open-link");
  await page.waitForURL("**/papers/**", { timeout: 15000 });
  await page.waitForLoadState("networkidle");
  await injectCaption(page, "Scene 1 · 保存された論文", "PDF が左ペイン、書誌情報・ノート・関連文献が右ペインに表示されます。");
  await pause(4000);

  // --- Scene 2: Library & Search ---
  await page.goto(`${BASE_URL}/library`, { waitUntil: "networkidle" });
  await injectCaption(page, "Scene 2 · ライブラリ一覧", "取り込んだ論文を一覧管理。タグ・ステータス・コレクション・保存した検索で整理できます。");
  await pause(3500);

  const searchInput = page.locator('input[type="search"]');
  await searchInput.click();
  await searchInput.fill("BGP");
  await pause(1500);
  await injectCaption(page, "Scene 2 · 高速検索", "キーワード「BGP」で即座に絞り込み。本文の全文検索やローカル意味検索（任意）にも対応。");
  await page.screenshot({ path: join(SCREENSHOTS_DIR, "02-library-search.png") });
  await pause(4500);

  await searchInput.fill("");
  await pause(1500);

  // --- Scene 3: Related Papers ---
  const savedId = getSavedPaperId();
  await page.goto(`${BASE_URL}/papers/${savedId}`, { waitUntil: "networkidle" });
  await injectCaption(page, "Scene 3 · 関連文献リンク", "右ペインの「関連文献」タブから、同じワークスペース内の関連論文を双方向リンクできます。");
  await page.getByRole("tab", { name: "関連文献" }).click();
  await pause(1500);

  const relSearch = page.getByPlaceholder("タイトル・著者・識別子で探す");
  await relSearch.fill("RPKI");
  await pause(1500);
  const linkBtn = page.getByRole("button", { name: "追加" }).first();
  await linkBtn.click();
  await pause(1500);
  await injectCaption(page, "Scene 3 · 双方向リンク完了", "関連論文をリンクしました。クリックすると相手側からも相互に参照できます。");
  await page.screenshot({ path: join(SCREENSHOTS_DIR, "03-related-papers.png") });
  await pause(4500);

  // Click through to the linked RPKI paper and show its Related tab.
  await page.getByRole("link", { name: /RPKI Route Origin Validation/ }).first().click();
  await page.waitForLoadState("networkidle");
  await page.getByRole("tab", { name: "関連文献" }).click();
  await injectCaption(page, "Scene 3 · 相手側にも自動反映", "リンク先の RPKI 論文側でも、先ほどの BGP EVPN 論文が関連文献に表示されます。");
  await pause(4000);

  // --- Scene 4: Backup & Restore Verification ---
  const backupLog = readFileSync(BACKUP_LOG_PATH, "utf8").trim();
  const formattedLog = backupLog
    .split("\n")
    .map((line) => {
      const esc = escapeHtml(line);
      if (line.startsWith("$ ")) return `<span class="cmd">${esc}</span>`;
      if (line.includes("✓")) return `<span class="ok">${esc}</span>`;
      return esc;
    })
    .join("\n");

  await showSlide(page, {
      badge: "Scene 4 · バックアップと復元検証",
      title: "復元できることまで検証する運用スクリプト標準付属",
      subtitle: "PostgreSQL ダンプ＋ハードリンク世代バックアップ。restore.sh --check で本番を触らず整合性を検証。",
      bodyHtml: `<div class="terminal">${formattedLog}</div>`,
      footer: "実際の使い捨てインスタンスに対する実行ログ",
    });
  await pause(600);
  await page.screenshot({ path: join(SCREENSHOTS_DIR, "04-backup-restore.png") });
  await pause(8000);

  // --- Scene 5: Self-hosted & Privacy ---
  await page.goto(`${BASE_URL}/settings`, { waitUntil: "networkidle" });
  await injectCaption(page, "Scene 5 · ワークスペース＆PAT 管理", "共有ワークスペースの権限管理と、スコープ付き Personal Access Token（PAT）を Web から管理。");
  await pause(4000);

  await showSlide(page, {
      badge: "Scene 5 · セルフホスト＆プライバシー",
      title: "データはすべて手元に。開発者へのテレメトリなし。",
      subtitle: "小規模研究室・ネットワーク運用チームでも安心して長く使える Security by Design。",
      bodyHtml: `
        <div class="grid3">
          <div class="card">
            <h2>平ファイルで保存</h2>
            <p><code>data/library/{Year}/{Identifier}_{SlugTitle}.pdf</code> として保存。Obsidian やスクリプトから直接参照可能。</p>
          </div>
          <div class="card">
            <h2>外部通信は最小限</h2>
            <p>既定の外部通信は書誌情報の取得（arXiv・CrossRef・Semantic Scholar）だけ。AI・更新通知・Open Library・Unpaywall は既定オフ。</p>
          </div>
          <div class="card">
            <h2>最小公開・隔離設計</h2>
            <p>非 root コンテナ。DB/Valkey は内部ネットワーク隔離。LAN / Tailscale / Cloudflare Tunnel 対応。</p>
          </div>
        </div>`,
      footer: "Scene 5 / 6 : セルフホスト＆プライバシー",
    });
  await pause(600);
  await page.screenshot({ path: join(SCREENSHOTS_DIR, "05-self-hosted-privacy.png") });
  await pause(7500);

  // --- Scene 6: Closing ---
  await showSlide(page, {
      badge: "Scene 6 · 導入とサポート",
      title: "Docker Compose があれば、1 コマンドですぐ試せます",
      subtitle: "MIT License のオープンソース。ご意見・Issue・GitHub Sponsors をお待ちしています。",
      bodyHtml: `
        <div class="install-box">curl -sSL https://biblioflow.pathvector.dev/install.sh | bash</div>
        <div class="links">
          <div class="link-card">
            <div class="k">公式サイト・ドキュメント</div>
            <div class="v">https://biblioflow.pathvector.dev</div>
          </div>
          <div class="link-card">
            <div class="k">GitHub リポジトリ（MIT）</div>
            <div class="v">github.com/pathvector-studio/biblioflow</div>
          </div>
          <div class="link-card">
            <div class="k">継続開発を支援（GitHub Sponsors）</div>
            <div class="v">github.com/sponsors/pathvector-studio</div>
          </div>
        </div>`,
      footer: "ご視聴ありがとうございました — BiblioFlow",
    });
  await pause(600);
  await page.screenshot({ path: join(SCREENSHOTS_DIR, "06-closing.png") });
  await pause(7000);

  const videoPath = await page.video()?.path();
  await context.close();
  await browser.close();
  server.close();

  // Move recorded webm to a stable filename.
  const finalWebm = join(OUT_DIR, "janog-demo.webm");
  if (videoPath) {
    renameSync(videoPath, finalWebm);
  } else {
    const found = readdirSync(VIDEO_TMP_DIR).find((f) => f.endsWith(".webm"));
    if (!found) throw new Error("Playwright did not produce a .webm recording");
    renameSync(join(VIDEO_TMP_DIR, found), finalWebm);
  }
  const size = statSync(finalWebm).size;
  console.log(`Recorded video: ${finalWebm} (${size} bytes)`);
  console.log(`Screenshots: ${SCREENSHOTS_DIR}`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
