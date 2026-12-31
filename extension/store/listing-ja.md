# Biblitide Clipper — ストア掲載文面（日本語）

Chrome Web Store および Firefox Add-ons (AMO) 向けの日本語掲載文案です。

## 基本情報

- **拡張機能名**: Biblitide Clipper
- **開発者 / 著者**: Storydrift
- **短い説明 / 概要**（34 文字、`_locales/ja/messages.json` の `ext_description` と一致。CWS 上限 132 文字・manifest から自動反映、AMO 上限 250 文字）:
  > 読んでいる論文を、自分の Biblitide サーバーに保存します。
- **カテゴリ案**:
  - Chrome Web Store: `ワークフローとプランニング`（Workflow & Planning / Productivity グループ）
  - Firefox AMO: `ブックマーク`（Bookmarks。任意の第 2 カテゴリ: `その他` / Other）
- **ホームページ URL**: `https://biblioflow.pathvector.dev`
- **サポート URL**: `https://github.com/storydrift/biblitide/issues`
- **ソースコード**: `https://github.com/storydrift/biblitide`（MIT ライセンス）

## 詳細説明（プレーンテキスト — 貼り付け用）

> 注意: Chrome Web Store および Firefox AMO の詳細説明欄は Markdown を解釈しません。以下のプレーンテキストをそのまま貼り付けてください。

```text
Biblitide Clipper（開発: Storydrift、旧 BiblioFlow Clipper）は、ブラウザで開いている論文ページから、自己ホスト型の論文管理サーバー Biblitide (https://biblioflow.pathvector.dev) へ書誌情報と PDF を 1 クリックで保存する拡張機能です。

主な機能:
1. arXiv・各出版社の論文ページ・機関リポジトリ・PDF 直リンクを開いた状態で、ツールバーの Biblitide Clipper アイコンをクリックします。
2. 開いているタブの書誌メタデータ（citation_*、dc.*、prism.*、DOI、arXiv ID、PDF リンク）を読み取り、ポップアップに表示します。
3. 保存先のワークスペースを選んで「保存」を押します。
   - 大学や所属機関の購読を含め、そのブラウザのセッションで PDF を取得できる場合は PDF ごと Biblitide サーバーへアップロードします。
   - 未購読などで PDF が取得できない場合は、書誌情報だけを「読みたいリスト（Wishlist）」に保存します。
   - すでに読みたいリストにある論文の PDF を後から保存した場合は、既存の論文に自動で紐付きます。

特徴とプライバシー:
- 完全な自己ホスト向け: 通信先は設定画面で指定したあなた自身の Biblitide サーバーのみです。利用には Biblitide サーバーと Personal Access Token（read:papers、write:papers）が必要です。
- Cloudflare Access 対応: ブラウザで Cloudflare Access にログイン済みならそのまま動作し、必要に応じて設定画面でサービストークンも指定できます。
- 最小限・クリック時のみの権限: 常駐コンテンツスクリプトやインストール時のホスト権限はありません。ページを読み取るのはツールバーボタンを押したときだけで、ホスト権限も設定した Biblitide サーバー 1 オリジンに対してのみ実行時に要求します。
- 追跡なし・依存ライブラリなし: 外部ライブラリ・アナリティクス・テレメトリを一切含まないオープンソース（MIT）の拡張機能です。
```
