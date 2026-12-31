# JANOG 現地運用チェックリスト・最終ガイド

> **目的**: 保守者が会場で多忙・離席中でも迷わずデモ一式（ライブデモ・自動録画動画・配布ハンドアウト）を運用できるよう、3 資材の入口・事前確認・再生手順・所要時間の整合を 1 ページにまとめた最終ガイド。
>
> 前提 PR: `#341`（`specs/demo-runbook.md`, `scripts/demo-seed.py`）、`#342`（`specs/janog-demo-storyboard.md`, `specs/janog-handout.md`, `scripts/record-janog-demo.sh`）。

---

## 0. 出発前に必ず片付けること（2026-12-31 監査）

現地で詰まる点と、古くなりやすい事実。上から順に済ませる。

- [ ] **ライブデモの手順書とシーダーは `main` にまだない**: `specs/demo-runbook.md` と `scripts/demo-seed.py` は PR #341（未マージ、CI green）にある。出発前に #341 をマージするか、マージしない場合は手元で `git fetch origin feat/demo-seed-janog` してそのブランチの worktree から実行する。どちらもできなければ、ライブデモはやめて録画動画＋ハンドアウトで回す。
- [ ] **会場でネットワークに頼らない**: ライブデモの `docker compose up -d --build --wait` は、イメージがなければベースイメージ・pip・npm を取りにいく。出発前に、当日使うコミットで runbook 3.1 を一度最後まで通し（ビルドのキャッシュが残る）、5 章の片付けまでやっておく。MCP を見せるなら `uvx biblioflow-mcp --help` を一度実行して uv のキャッシュに入れておく。動画の録画は会場ではしない。
- [ ] **動画を作り直す**: 2026-12-31 に動画のスライドの文言と、架空の論文に付けていた arXiv 形式の ID を直した（`specs/janog-demo-storyboard.md` の「再録画が必要なとき」）。それより前に作った `janog-demo.webm` は使わない（実在の論文の書誌が混じっている可能性がある）。
- [ ] **版数**: `install.sh` は最新のリリースタグ（2026-12-31 時点で `v0.5.1`）を入れる。GitHub の Releases ページの最新は `v0.5.0` のまま（`v0.5.1` はタグだけ）。`main` には `0.5.2` のリリース準備が入っているがタグはまだなので、タグが打たれれば導入されるのは `v0.5.2` になる。「最新版は？」と聞かれたら、下のコマンドで出たタグを答える。1.0 はまだ（基準 5・6 が未達。`specs/v1-remaining.md`）。タグかリリースが増えていたら、ハンドアウトのクイックスタートの版数を直してから印刷する。
  ```bash
  gh api repos/pathvector-studio/biblioflow/tags --jq '.[0].name'
  ```
- [ ] **ブラウザ拡張のストア**: Chrome Web Store・Firefox Add-ons は審査中（README の「Browser extension」）。「ストアから入れられる」とは言わない。公開されていたら、ハンドアウト 1 の括弧書きと `record.mjs` の Scene 1 のキャプションを直す。`biblioflow-mcp` は PyPI に公開済み。
- [ ] **外部通信の言い方**: 「外部送信ゼロ」とは言わない。正しくは「開発者へのテレメトリなし。既定の外部通信は論文追加時の書誌情報の取得（arXiv・CrossRef・Semantic Scholar）だけで、AI・外部の埋め込み・Unpaywall・Open Library・更新通知・webhook は既定オフ」（README の「Privacy」）。デモの一時インスタンスでも PDF を入れるたびにタイトル検索の問い合わせが出る（オフラインなら失敗して `BF-` の内部 ID になるだけで、取り込みは止まらない）。会場の Wi-Fi なしで動くことは出発前のリハーサルで一度確かめる。
- [ ] **価格**: ハンドアウト・動画・台本に金額は書いていない（古くなるため）。BOOTH の価格や Sponsors の金額を聞かれたら、その場で各ページを開いて見せる。

---

## 1. 状況別の使い分け（入口）

| 状況 | 使う資材 | 所要時間 | 参照先 |
|---|---|---:|---|
| 離席中・多忙（無人で流す／手短に渡す） | 録画動画（ループ再生）＋ A4 ハンドアウト | 動画 約 1 分 20 秒（※下記 4 節） | `specs/janog-demo-storyboard.md` / `specs/janog-handout.md` |
| 対話できる（ブース・懇親会・LT） | 合成データ入り一時インスタンスでライブ実演 | 5〜8 分（MCP 省略時 4〜5 分） | `specs/demo-runbook.md`（PR #341。0 章を参照） |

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
| **BOOTH** | `https://pathvector.booth.pm/items/9572186` | **確定済み（実 URL 反映済み）** | 印刷時に QR 画像を生成して貼り付け |

### 2.2 QR プレースホルダの扱い（`specs/janog-handout.md`）

`specs/janog-handout.md` には印刷時差し替え用の 3 つの貼り付け位置（`[QR PLACEHOLDER: Site]` / `[QR PLACEHOLDER: BOOTH]` / `[QR PLACEHOLDER: Sponsors]`）が定義されている。印刷前に必ず以下を完了する:

- [ ] 以下のコマンド例で 3 種類の QR 画像を生成し、`specs/janog-handout.md` の「リンク・QR コード」表の対応列（`[QR PLACEHOLDER: ...]`）へ貼り付けて、スマホで読み取りテストする。
  ```bash
  qrencode -o qr-site.png     -s 8 "https://biblioflow.pathvector.dev"
  qrencode -o qr-booth.png    -s 8 "https://pathvector.booth.pm/items/9572186"
  qrencode -o qr-sponsors.png -s 8 "https://github.com/sponsors/pathvector-studio"
  ```
- [ ] 印刷用 PDF / HTML に `PLACEHOLDER` の文字列および末尾の HTML コメント（制作メモ）や印刷用手順ブロックが残っていないことを目視確認する。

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
| 絵コンテ・ナレーション台本（`janog-demo-storyboard.md`） | 実録画 約 1 分 20 秒（77 秒）／ナレーション版 約 4 分 15 秒（255 秒） | Scene 0〜6 合計 255 秒（音声収録時目安） | **整合**（実録画尺に統一済み） |
| **自動録画動画**（`record-janog-demo.sh` / `DEMO_PACE=1.0`） | 約 1 分 20 秒（ハンドアウト・台本とも約 1 分 20 秒に統一） | 実録画 `janog-demo.webm` は **約 1 分 20 秒（77 秒）** | **整合** |

### 動画尺の運用方針（既定: 約 1 分 20 秒）

- **既定（ブース垂れ流し向き・約 1 分 20 秒をそのまま使う）**:
  - 無音ループ視聴では 1 分 20 秒のほうが立ち止まりやすく、ハンドアウト・台本の表記も実録画（約 1 分 20 秒 / 約 77 秒）に統一済み。
- **再録画する場合の選択肢（ナレーション版 約 4 分に揃える）**:
  - `DEMO_PACE=3.0 scripts/record-janog-demo.sh` のようにペース倍率を上げて再録画すると、約 3.5〜4 分の尺になり、台本のナレーション版タイムスタンプ（`0:00 – 4:15`）と一致する。

---

## 5. 当日の片付け補足（ライブデモ後）

`specs/demo-runbook.md` §5 の片付け（`docker compose down -v --remove-orphans`、`/tmp/biblioflow-demo` 削除、`unset BF_DEMO_PASSWORD`）に加え、§4-5 で Claude Code にデモ用 MCP サーバーを登録した場合は以下も忘れずに削除する:

```bash
claude mcp remove biblioflow
```
