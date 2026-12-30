# BiblioFlow — JANOG 配布用 1ページ資料（ドラフト）

> **印刷・レイアウト想定**: A4 縦 1枚（モノクロ・カラー両対応）。印刷前に `[QR PLACEHOLDER]` を実 QR 画像に差し替えて使用する。

---

## BiblioFlow — 手元で完結する論文・技術資料マネージャー

**Docker Compose 1 つで動く、セルフホスト型の論文管理・PDF リーダー・検索基盤（MIT License）**

---

### 3つの特長

1. **ブラウザだけで完結、ファイルは素の PDF のまま手元に保存**
   専用クライアント不要。ブラウザ拡張で論文ページからメタデータ＋PDF をワンクリック保存でき、実ファイルは `data/library/{Year}/{Identifier}_{SlugTitle}.pdf` のままホストに残るため、Obsidian や運用スクリプトからも直接扱えます。
2. **高速検索・関連文献リンク・チーム共有に対応**
   タイトル・著者・全文検索・タグ・保存した検索に加え、論文どうしの双方向「関連文献」リンクや研究室・チーム向けの共有ワークスペース（閲覧/編集/オーナー権限）を備えています。オプションでローカルモデルによる意味検索・AI 解説・MCP 連携も利用可能です。
3. **外部送信ゼロ＆検証付きバックアップで安心して長期運用**
   テレメトリなし・外部 API 通信はすべてオプトイン。DB とキャッシュは内部ネットワークに隔離し、公開ポートはゲートウェイ 1 つだけ（LAN / Tailscale / Cloudflare Tunnel 対応）。`scripts/backup.sh` と `scripts/restore.sh --check` で復元可能性まで検証できます。

---

### クイックスタート（Docker Compose v2）

```bash
curl -sSL https://biblioflow.pathvector.dev/install.sh | bash
cd ~/biblioflow && docker compose exec biblioflow-api python -m app.cli create-user --email you@example.com --admin
# ブラウザで http://localhost:3000 を開いてログイン
```

---

### リンク・QR コード

| 公式サイト・導入ガイド | BOOTH（解説本・資料） | 開発支援（GitHub Sponsors） |
| :---: | :---: | :---: |
| `[QR PLACEHOLDER: Site]`<br>**公式サイト**<br>`https://biblioflow.pathvector.dev` | `[QR PLACEHOLDER: BOOTH]`<br>**BOOTH ページ**<br>`https://[booth-url-placeholder]` | `[QR PLACEHOLDER: Sponsors]`<br>**GitHub Sponsors**<br>`https://github.com/sponsors/pathvector-studio` |

- **GitHub**: `https://github.com/pathvector-studio/biblioflow`（Issues / Discussions 歓迎）
- **デモ動画**: 会場でライブデモできない時間帯も、約 4 分のウォークスルー動画で全体像をご覧いただけます

---

<!-- 制作メモ（配布版では削除）:
- BOOTH URL が確定したら `[booth-url-placeholder]` と QR プレースホルダを差し替える。
- A4 1枚に収まる分量に抑えている。HTML/PDF 化する場合は余白 15mm・本文 10.5pt 目安。
-->
