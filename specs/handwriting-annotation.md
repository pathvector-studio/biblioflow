# 手書き注釈（フリーハンド描画）

## 目的
ロードマップのトラック D「注釈の種類（手書き・下線）」（Zotero との機能差、重要度「中」）のうち、残りの**手書き注釈**を最小スコープで実装する（下線は #142 で実装済み）。

既存の `annotations` テーブル（`kind = "area"`、JSONB の `position` 列、`color` 列）をそのまま使い、**DB マイグレーションや新規依存を追加せず**に、PDF ページ上でのフリーハンド描画・保存・表示・削除・ノート書き出しに対応する。権限と API の互換性は既存の注釈と同じにする。

## 設計方針（マイグレーションなし）
- `annotations.kind`（PostgreSQL enum `annotation_kind`）には新規の値を追加せず、既存の `area` を使う。
- `annotations.position`（JSONB、既存の上限 64 KiB）に、既存の `ScaledPosition` 互換の `boundingRect` / `rects` と並べて `ink` オブジェクトを格納する。
  ```json
  {
    "boundingRect": {
      "x1": 120.5,
      "y1": 210.0,
      "x2": 340.2,
      "y2": 295.4,
      "width": 1000,
      "height": 1414,
      "pageNumber": 1
    },
    "rects": [],
    "ink": {
      "version": 1,
      "strokeWidth": 3,
      "paths": [
        "M 124.5 214.0 L 140.0 225.5 L 336.2 291.4"
      ]
    }
  }
  ```
- 座標系は `boundingRect` と同じページ正規化座標（横幅 `1000`、高さはページのアスペクト比に比例、原点左上）とする。SVG の `viewBox` を `boundingRect` に合わせることで、PDF のズーム変更に追従してベクター品質のまま表示できる。
- `boundingRect` は全ストロークの外接矩形に `max(strokeWidth, 4)` の余白を足し、ページ範囲 `[0, width] × [0, height]` に収めた値とする（直線や点でも幅・高さが正になり、線の端点が切れない）。

## 要件
- [x] R1: バックエンドのバリデーション（`backend/app/schemas/annotation.py`・`backend/app/api/v1/annotations.py`）:
  - `position` に `"ink"` キーが含まれる場合、`kind` は `"area"` のみ許可する（`highlight` / `underline` / `note` に `ink` を付けた作成、および `area` 以外の注釈に対する `ink` 付き `PATCH` は 422）。
  - `ink` は `{"version", "strokeWidth", "paths"}` のみを持つオブジェクトとし、未知キーは拒否する。
    - `version`: 整数 `1` のみ（`bool` 不可）。
    - `strokeWidth`: 有限数（`bool` 不可）、`0.5 <= strokeWidth <= 32`。
    - `paths`: 空でない文字列配列（1〜200 本）。各パスは最大 16,384 文字、全パス合計で最大 5,000 点。
  - 各 SVG パス文字列を厳格に検証する。
    - 許可するコマンドは絶対座標の `M`（2 数値）、`L`（2 数値）、`Q`（4 数値）のみ。先頭は必ず `M` で始める。
    - HTML / スクリプト断片や未知コマンド、引数不足・余剰、`NaN` / `Infinity`、ページ範囲外（`[0, width]` / `[0, height]` の外）の座標は 422 で拒否する。
  - `ink` を含む `position` では `boundingRect`（有限な `x1 < x2`, `y1 < y2`, `width > 0`, `height > 0`, `0 <= x1`, `x2 <= width`, `0 <= y1`, `y2 <= height`, 整数 `pageNumber >= 1`）を必須とし、作成時は `boundingRect.pageNumber == page_number` を検証する。
  - 権限・スコープ・ゴミ箱 404 は既存の注釈 API と同一（作成は editor 以上・`write:papers`、取得は viewer 以上・`read:papers`、編集・削除は editor 以上かつ作成者本人または workspace owner・`write:papers`）。
  - `docs/api/openapi.json` を再生成し、破壊的変更がないことを確認する。
- [x] R2: 注釈のノート書き出し（`backend/app/services/annotation_export.py`）:
  - `kind == "area"` かつ `position` に `ink` がある注釈は、英語は `> *[Handwriting]*`、日本語は `> *[手書き]*` として整形する（コメントがあれば続けて出力）。並び順・作成者表示・`author=me` フィルタは既存と同じ。
- [x] R3: PDF ビューア（`frontend/components/paper/pdf-pane.tsx`・`frontend/lib/ink.ts`）:
  - ツールバーに「手書き」モード切替ボタン（editor 以上のみ表示、`areaMode` と排他）を追加する。
  - 手書きモード中は最小限の色（赤・青・緑・黒の 4 色）と太さ（細・中・太の 3 段階）を選べる。
  - ブラウザ標準の Pointer Events（マウス・タッチ・ペン対応、新規描画ライブラリなし）で PDF ページ上にフリーハンド描画でき、描画中はライブプレビューを SVG で表示し、ポインタを離した時点で SVG path を生成して既存の `POST /api/v1/papers/{id}/annotations` で保存する。
  - 保存済みの手書き注釈は `HighlightContainer` 内で SVG として表示し、ズーム変更に追従する。クリック／ホバーのツールチップからコメント確認・編集・削除ができる（権限は既存注釈と同じ）。
- [x] R4: 注釈一覧・編集ダイアログ・i18n（`frontend/components/paper/annotations-tab.tsx`・`frontend/components/paper/annotation-edit-dialog.tsx`・`frontend/lib/i18n/{ja,en}.ts`）:
  - 注釈一覧で手書き注釈を通常のエリア注釈と区別して表示する（ja: `手書き`、en: `Handwriting`、ペンアイコン＋色表示）。クリックで該当箇所へスクロールジャンプでき、編集・削除は既存と同じ。
  - 編集ダイアログでは手書き注釈のときにペン色パレットを表示する。

## スコープ外
- DB マイグレーション（`annotation_kind` enum への値追加や専用カラム追加）
- 新規の描画ライブラリ・外部依存の追加
- 消しゴムツール・筆圧検知・複数ストロークの 1 注釈への結合・Undo/Redo スタック・手書きのドラッグ移動やリサイズ
- 作成後の注釈種別の変更

## 受け入れ基準
- DB マイグレーションを追加していないこと（`backend/alembic/versions/` に変更なし）。
- 新規依存を追加していないこと（`backend/pyproject.toml`・`backend/uv.lock`・`frontend/package.json`・`frontend/package-lock.json` に変更なし）。
- backend のテストが全件通る（保存・取得・編集・削除・認可・不正な `ink` / SVG path データの拒否・ノート書き出し・`test_migration.py`・`test_openapi_script.py`）。
- `docs/api/openapi.json` が一致し、`scripts/openapi.py diff` で破壊的変更が 0 件。
- frontend の `npm run lint` / `npm run typecheck` / `npm run build` が通る。
