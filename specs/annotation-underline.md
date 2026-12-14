# 注釈の下線

## 目的
ロードマップのトラック D「注釈の種類（手書き・下線）」（Zotero との機能差、重要度「中」）のうち、**下線**を実装する（手書きはスコープ外）。既存のハイライト注釈と並ぶテキスト注釈の種類として下線を選んで付けられ、PDF ビューア・注釈一覧・注釈のノート書き出し（`specs/annotation-export.md`）のそれぞれで下線として区別できるようにする。既存データと既存 API の互換は壊さない。

## 要件
- [x] R1: `AnnotationKind`（および PostgreSQL の `annotation_kind` enum）に `underline` を追加する（マイグレーション `0012_annotation_underline.py`、`ALTER TYPE annotation_kind ADD VALUE IF NOT EXISTS 'underline'`）。既存の値（`highlight`・`area`・`note`）と既存行には一切触れない。
- [x] R2: 既存の注釈 API（`POST /api/v1/papers/{paper_id}/annotations`・`GET /api/v1/papers/{paper_id}/annotations`・`PATCH /api/v1/annotations/{annotation_id}`・`DELETE /api/v1/annotations/{annotation_id}`）で `kind: "underline"` をそのまま作成・取得・編集（コメント・色・位置）・削除できる。権限・バリデーション（ページ番号・色・位置のサイズ上限・ゴミ箱 404）は `highlight` と同じ。`docs/api/openapi.json` を再生成する（enum 値の追加のみで破壊的変更なし）。
- [x] R3: 注釈のノート書き出し（`app/services/annotation_export.py`、`GET /papers/{id}/annotations/export`・`POST /papers/{id}/annotations/export-to-notes`）で `kind == "underline"` をハイライトと区別して整形する。
  - `content_text` がある場合: 英語は `> *[Underline]* <escaped>`、日本語は `> *[下線]* <escaped>`（PDF 由来テキストの改行圧縮・Markdown エスケープはハイライトと同じ）。
  - `content_text` が空でコメントだけある場合はコメントのみ出力（ハイライトと同じ）。
  - 並び順・複数人時の作成者表示・`author=me` フィルタはハイライトと同じ。
- [x] R4: PDF ビューア（`frontend/components/paper/pdf-pane.tsx`）:
  - テキスト選択時のツールチップ（editor 以上）で、既存のハイライトと並べて「ハイライト / 下線」を選べる（既定はハイライト。矩形選択時は表示しない）。色スウォッチ・コメント欄は共通。
  - PDF 上の描画: `highlight` は半透明の塗り（`background`）、`underline` は背景を透明にして各矩形の下端に色のついた下線（`box-shadow: inset 0 -2.5px 0 0 <color>`）を引く。クリック／ホバーの当たり判定とツールチップ（コメント・編集・削除）・一覧からのスクロールジャンプはハイライトと同じ。
- [x] R5: 注釈一覧（`frontend/components/paper/annotations-tab.tsx`）:
  - 種別ラベルを `highlight` / `underline` / `area` / `note` で区別して表示する（ja: ハイライト・下線・エリア・メモ、en: Highlight・Underline・Area・Note）。
  - 下線は丸スウォッチの代わりに色のついた横線インジケータとし、引用テキストも指定色の下線付きで表示してハイライトと一目で区別できるようにする。
  - ja / en の辞書を用意する。

## スコープ外
- 手書き（インク / フリーハンド）注釈
- 取り消し線（strikethrough）や付箋（sticky note）の追加
- 作成後の注釈の種類（`highlight` ↔ `underline`）の切り替え（PATCH の `kind` 変更）
- 色のパレット変更・線種（波線・点線）の選択

## 受け入れ基準
- backend の pytest が全件通る。
  - `tests/test_migration.py` がモデルとマイグレーションの差分を出さない。
  - `tests/test_phase4_api.py`（または専用テスト）で `kind: "underline"` の作成・一覧・編集・削除・権限確認が通る。
  - `tests/test_annotation_export.py` で `underline` の整形（en / ja、エスケープ、空テキスト+コメント、ハイライトとの混在、API プレビュー・追記）が通る。
  - `tests/test_openapi_script.py` が通り、`scripts/openapi.py diff` で破壊的変更が 0 件。
- frontend の `npm run lint` / `npm run typecheck` / `npm run build` が通る。

## 決めたこと
- **最小マイグレーション**: `annotation_kind` は PostgreSQL のネイティブ enum なので、`ALTER TYPE annotation_kind ADD VALUE IF NOT EXISTS 'underline'` のみを追加する（テーブル構造や既存行の変更なし）。PostgreSQL 16 はトランザクション内の `ADD VALUE` に対応している。enum の定義順は末尾に追加し、モデル（`AnnotationKind`）と DB の並びを揃える。
- **ノート書き出しの表記**: `react-markdown` は生の HTML（`<u>`）をエスケープするため、生の HTML は使わず、既存の矩形表記（`> *[Area]*` / `> *[図・範囲]*`）と揃えた `> *[Underline]* …` / `> *[下線]* …` とする。
- **PDF 上の描画**: `react-pdf-highlighter-extended` の `TextHighlight` を共用し、`underline` は透明背景＋下端の `inset` シャドウで下線を描く。矩形全体がポインタ領域として残るため、細い線に正確にカーソルを合わせなくてもホバーでツールチップを開ける。
