# BiblioFlow — JANOG 配布用 1ページ資料（ドラフト）

> **印刷・レイアウト想定**: A4 縦 1枚（モノクロ・カラー両対応）。印刷前に下記「QR コード生成・貼り付け手順」に従って各 QR 画像を生成し、表内の貼り付け位置に差し替えて使用する。

---

## BiblioFlow — 手元で完結する論文・技術資料マネージャー

**Docker Compose 1 つで動く、セルフホスト型の論文管理・PDF リーダー・検索基盤（MIT License）**

---

### 3つの特長

1. **ブラウザだけで完結、ファイルは素の PDF のまま手元に保存**
   専用クライアント不要。ブラウザ拡張で論文ページからメタデータ＋PDF をワンクリック保存でき（Chrome Web Store・Firefox Add-ons は審査中。公開までは導入先の `extension/` から読み込み）、実ファイルは `data/library/{Year}/{Identifier}_{SlugTitle}.pdf` のままホストに残るため、Obsidian や運用スクリプトからも直接扱えます。
2. **高速検索・関連文献リンク・チーム共有に対応**
   タイトル・著者・全文検索・タグ・保存した検索に加え、論文どうしの双方向「関連文献」リンクや研究室・チーム向けの共有ワークスペース（閲覧/編集/オーナー権限）を備えています。オプションでローカルモデルによる意味検索・AI 解説・MCP 連携も利用可能です。
3. **テレメトリなし＆検証付きバックアップで安心して長期運用**
   開発者へのテレメトリなし。既定の外部通信は論文追加時の書誌情報の取得（arXiv・CrossRef・Semantic Scholar に識別子かタイトルを問い合わせるだけ）で、AI・外部の埋め込み・OA PDF 取得・更新通知などはすべて既定オフ。DB とキャッシュは内部ネットワークに隔離し、公開ポートはゲートウェイ 1 つだけ（LAN / Tailscale / Cloudflare Tunnel 対応）。`scripts/backup.sh` と `scripts/restore.sh --check` で復元可能性まで検証できます。

---

### クイックスタート（Docker Compose v2）

```bash
curl -sSL https://biblioflow.pathvector.dev/install.sh | bash
cd ~/biblioflow && docker compose exec biblioflow-api python -m app.cli create-user --email you@example.com --admin
# ブラウザで http://localhost:3000 を開いてログイン（インストーラが最後に表示する URL）
```

最新のリリースタグ（2026-12-31 時点で `v0.5.1`）が入ります。手順の詳細とつまずいたときの対処は `docs/quickstart.md`。

---

### リンク・QR コード

| 公式サイト・導入ガイド | BOOTH（解説本・資料） | 開発支援（GitHub Sponsors） |
| :---: | :---: | :---: |
| `[QR PLACEHOLDER: Site]`<br>**公式サイト**<br>`https://biblioflow.pathvector.dev` | `[QR PLACEHOLDER: BOOTH]`<br>**BOOTH ページ**<br>`https://pathvector.booth.pm/items/9572186` | `[QR PLACEHOLDER: Sponsors]`<br>**GitHub Sponsors**<br>`https://github.com/sponsors/pathvector-studio` |

- **GitHub**: `https://github.com/pathvector-studio/biblioflow`（Issues / Discussions 歓迎）
- **デモ動画**: 会場でライブデモできない時間帯も、約 1 分 20 秒のウォークスルー動画で全体像をご覧いただけます

#### QR コード生成・貼り付け手順（印刷時）

印刷用 HTML / PDF を作成する際は、以下のコマンド例で 3 種類の QR 画像を生成し、上記「リンク・QR コード」表の対応する `[QR PLACEHOLDER: ...]` 位置に貼り付けてください（目安サイズ: 25〜30mm 四方）。

```bash
qrencode -o qr-site.png     -s 8 "https://biblioflow.pathvector.dev"
qrencode -o qr-booth.png    -s 8 "https://pathvector.booth.pm/items/9572186"
qrencode -o qr-sponsors.png -s 8 "https://github.com/sponsors/pathvector-studio"
```

---

<!-- 制作メモ（配布版では削除）:
- 印刷前に `QR PLACEHOLDER` 文字列およびこの HTML コメントを削除する。
- 版数（`v0.5.1`。`v0.5.2` のタグが打たれたら直す）とストアの状況（審査中）は印刷直前に `specs/janog-demo-checklist.md` の 0 章で確かめて直す。価格（BOOTH・Sponsors の金額）は古くなるので紙に書かない。
- A4 1枚に収まる分量に抑えている。HTML/PDF 化する場合は余白 15mm・本文 10.5pt 目安。
-->
