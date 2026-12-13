# BiblioFlow Clipper — ストア掲載文面（日本語）

Chrome Web Store および Firefox Add-ons (AMO) 向けの日本語掲載文案です。

## 基本情報

- **拡張機能名**: BiblioFlow Clipper
- **短い説明 / 概要**（53 文字、CWS 上限 132 文字・AMO 上限 250 文字以内）:
  > 読んでいる論文の書誌情報と PDF を、自分の BiblioFlow サーバーに 1 クリックで保存します。
- **カテゴリ案**:
  - Chrome Web Store: `生産性`（Productivity）
  - Firefox AMO: `リサーチ・参考資料`（Research & Reference）
- **ホームページ URL**: `https://biblioflow.pathvector.dev`
- **サポート URL**: `https://github.com/pathvector-studio/biblioflow/issues`
- **ソースコード**: `https://github.com/pathvector-studio/biblioflow`（MIT ライセンス）

## 詳細説明

BiblioFlow Clipper は、ブラウザで開いている論文ページから、自己ホスト型の論文管理サーバー [BiblioFlow](https://biblioflow.pathvector.dev) へ書誌情報と PDF を 1 クリックで保存する拡張機能です。

### 主な機能

1. arXiv・各出版社の論文ページ・機関リポジトリ・PDF 直リンクを開いた状態で、ツールバーの **BiblioFlow Clipper** アイコンをクリックします。
2. 開いているタブの書誌メタデータ（`citation_*`、`dc.*`、`prism.*`、DOI、arXiv ID、PDF リンク）を読み取り、ポップアップに表示します。
3. 保存先のワークスペースを選んで **保存** を押します。
   - 大学や所属機関の購読を含め、そのブラウザのセッションで PDF を取得できる場合は PDF ごと BiblioFlow サーバーへアップロードします。
   - 未購読などで PDF が取得できない場合は、書誌情報だけを **読みたいリスト（Wishlist）** に保存します。
   - すでに読みたいリストにある論文の PDF を後から保存した場合は、既存の論文に自動で紐付きます。

### 特徴とプライバシー

- **完全な自己ホスト向け**: 通信先は設定画面で指定したあなた自身の BiblioFlow サーバーのみです。利用には BiblioFlow サーバーと Personal Access Token（`read:papers`、`write:papers`）が必要です。
- **Cloudflare Access 対応**: ブラウザで Cloudflare Access にログイン済みならそのまま動作し、必要に応じて設定画面でサービストークンも指定できます。
- **最小限・クリック時のみの権限**: 常駐コンテンツスクリプトやインストール時のホスト権限はありません。ページを読み取るのはツールバーボタンを押したときだけで、ホスト権限も設定した BiblioFlow サーバー 1 オリジンに対してのみ実行時に要求します。
- **追跡なし・依存ライブラリなし**: 外部ライブラリ・アナリティクス・テレメトリを一切含まないオープンソース（MIT）の拡張機能です。
