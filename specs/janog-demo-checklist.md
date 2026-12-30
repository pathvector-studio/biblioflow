# JANOG 現地運用チェックリスト・最終ガイド

> **目的**: 保守者が会場で多忙・離席中でも迷わずデモ一式（ライブデモ・自動録画動画・配布ハンドアウト）を運用できるよう、3 資材の入口・事前確認・再生手順・所要時間の整合を 1 ページにまとめた最終ガイド。
>
> 前提 PR: `#341`（`specs/demo-runbook.md`, `scripts/demo-seed.py`）、`#342`（`specs/janog-demo-storyboard.md`, `specs/janog-handout.md`, `scripts/record-janog-demo.sh`）。

---

## 1. 状況別の使い分け（入口）

| 状況 | 使う資材 | 所要時間 | 参照先 |
|---|---|---:|---|
| 離席中・多忙（無人で流す／手短に渡す） | 録画動画（ループ再生）＋ A4 ハンドアウト | 動画 約 1 分 20 秒〜4 分 15 秒（※下記 4 節） | `specs/janog-demo-storyboard.md` / `specs/janog-handout.md` |
| 対話できる（ブース・懇親会・LT） | 合成データ入り一時インスタンスでライブ実演 | 5〜8 分（MCP 省略時 4〜5 分） | `specs/demo-runbook.md` |

---

## 2. 出発前・印刷前チェックリスト（必読）

### 2.1 リンク先 URL の実在確認結果と BOOTH の扱い

| 対象 | URL | 状態（2026-12-31 確認） | 印刷・配布前の対応 |
|---|---|---|---|
| 公式サイト | `https://biblioflow.pathvector.dev` | 200 OK（実在） | そのまま使用可 |
| 1 コマンド導入 | `https://biblioflow.pathvector.dev/install.sh` | 200 OK（実在） | そのまま使用可 |
| GitHub リポジトリ | `https://github.com/pathvector-studio/biblioflow` | 200 OK（実在） | そのまま使用可 |
| GitHub Sponsors | `https://github.com/sponsors/pathvector-studio` | 200 OK（実在） | そのまま使用可 |
| `biblioflow-mcp` (PyPI) | `uvx biblioflow-mcp` | 200 OK（PyPI 実在） | ライブデモ §4-5 で使用可 |
| **BOOTH** | `https://[booth-url-placeholder]` | **未確定（プレースホルダ）** | **印刷前に確定 URL へ差し替え必須** |

### 2.2 QR プレースホルダの扱い（`specs/janog-handout.md`）

`specs/janog-handout.md` には 3 つのプレースホルダ（`[QR PLACEHOLDER: Site]` / `[QR PLACEHOLDER: BOOTH]` / `[QR PLACEHOLDER: Sponsors]`）と `https://[booth-url-placeholder]` が残っている。印刷前に必ず以下を完了する:

- [ ] **Site**（`https://biblioflow.pathvector.dev`）と **Sponsors**（`https://github.com/sponsors/pathvector-studio`）の実 QR 画像を生成し差し替え、スマホで読み取りテストする。
- [ ] **BOOTH URL が確定している場合**: `[booth-url-placeholder]` と `[QR PLACEHOLDER: BOOTH]` を実 URL・実 QR に差し替え、読み取りテストする。
- [ ] **BOOTH URL が印刷締切に間に合わない場合（フォールバック）**: 未確定のまま印刷せず、BOOTH 列を **GitHub リポジトリ**（`https://github.com/pathvector-studio/biblioflow`）の QR に差し替えるか、2 列構成（公式サイト / GitHub Sponsors）へ縮めて印刷する。
- [ ] 印刷用 PDF / HTML に `PLACEHOLDER` や `[booth-url-placeholder]` の文字列および末尾の HTML コメント（制作メモ）が残っていないことを目視確認する。

---

## 3. 動画ファイルの置き場所とオフライン再生手順

### 3.1 置き場所と事前持ち出し

- `scripts/record-janog-demo.sh` の既定出力先はリポジトリ直下の `.demo-output/`（`.gitignore` 対象）:
  - 動画: `.demo-output/janog-demo.webm`（ホストに `ffmpeg` + `libx264` がある場合のみ `.demo-output/janog-demo.mp4` も同時生成）
  - 静止画: `.demo-output/screenshots/00-problem.png` 〜 `06-closing.png`
- **注意**: `.demo-output/` は Git 管理外のため、ブランチ切替・worktree 削除・別端末への `git clone` で引き継がれない。出発前に会場用フォルダ（例: `~/Desktop/janog-demo/`）へコピーしておく。
  ```bash
  mkdir -p ~/Desktop/janog-demo
  cp .demo-output/janog-demo.* ~/Desktop/janog-demo/
  cp -R .demo-output/screenshots ~/Desktop/janog-demo/
  ```

### 3.2 現地でのオフライン再生・ループ再生手順

- **重要（macOS）**: `.webm` は macOS 標準の **QuickTime Player では再生できない**。以下のいずれかを使う。
  1. **ブラウザ再生（追加ソフト不要・最速）**:
     - Chrome / Firefox / Edge の新しいタブに `~/Desktop/janog-demo/janog-demo.webm` をドラッグ＆ドロップして開く。
     - 動画上で右クリック → **「ループ」** を有効化し、全画面表示する（オフライン・無音でそのまま垂れ流し可能）。
  2. **VLC 再生**:
     - VLC で `janog-demo.webm` を開き、リピート（1 曲リピート）＋全画面表示にする。
  3. **QuickTime / Keynote / iPad 等で再生したい場合（事前変換）**:
     - `ffmpeg` のある環境で事前に MP4 化しておく:
       ```bash
       ffmpeg -i janog-demo.webm -c:v libx264 -pix_fmt yuv420p -movflags +faststart janog-demo.mp4
       ```

---

## 4. 所要時間の整合（既知の差分と運用判断）

3 資材の所要時間を突合した結果は次のとおり。

| 対象 | ドキュメント記載 | 実測・内訳 | 整合状況と対処 |
|---|---|---|---|
| ライブデモ実演（`demo-runbook.md`） | 5〜8 分（MCP 省略時 4〜5 分） | §4 の 6 項目合計 **6.5 分**（1 + 1 + 1.5 + 1 + 1.5 + 0.5 分、MCP 省略時 **5 分**） | **整合**（表の「下記 4 章」は §4 全体を指す） |
| 絵コンテ・ナレーション台本（`janog-demo-storyboard.md`） | 約 4 分 15 秒（255 秒） | Scene 0〜6 合計 **255 秒**（30+45+45+40+40+30+25 秒） | 台本内は整合 |
| **自動録画動画**（`record-janog-demo.sh` / `DEMO_PACE=1.0`） | スライド内タイムスタンプは `0:00 – 4:15`、ハンドアウトは「約 4 分」 | 実録画 `janog-demo.webm` は **約 1 分 20 秒（77 秒）** | **不整合あり（要選択）** |

### 動画尺の運用判断（出発前にどちらかを選ぶ）

- **案 A（ブース垂れ流し向き・現状の約 1 分 20 秒をそのまま使う）**:
  - 無音ループ視聴では 1 分 20 秒のほうが立ち止まりやすい。この場合、ハンドアウトの「約 4 分のウォークスルー動画」を「約 1.5 分のウォークスルー動画」に直すと実物と一致する（スライド内バッジの `0:00 – 4:15` はナレーション版タイムスタンプと割り切るか、再録画時に外す）。
- **案 B（絵コンテどおり約 4 分に揃える）**:
  - `DEMO_PACE=3.0 scripts/record-janog-demo.sh` のようにペース倍率を上げて再録画すると、約 3.5〜4 分の尺になり、ハンドアウトおよびスライド表記と整合する。

---

## 5. 当日の片付け補足（ライブデモ後）

`specs/demo-runbook.md` §5 の片付け（`docker compose down -v --remove-orphans`、`/tmp/biblioflow-demo` 削除、`unset BF_DEMO_PASSWORD`）に加え、§4-5 で Claude Code にデモ用 MCP サーバーを登録した場合は以下も忘れずに削除する:

```bash
claude mcp remove biblioflow
```
