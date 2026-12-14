# 撤回論文の警告

## 目的
ロードマップのトラック D「撤回論文の警告」（Zotero との機能差、重要度「低」）。DOI を持つ論文について、利用者が明示的に確認を実行したときだけ外部の公開 API（Crossref）に問い合わせて撤回・懸念表明・訂正の有無を記録し、論文一覧・詳細画面に警告バッジを表示できるようにする。

**既定で外部に問い合わせない作法**に従い、論文登録時の自動問い合わせや定期的なバックグラウンド確認は行わない。利用者が明示的に確認ボタンを押したとき（または確認 API を呼んだとき）だけ、その論文の DOI を Crossref に問い合わせる。

## 取得元と判定条件
### 取得元
- Crossref REST API の `GET https://api.crossref.org/works/{doi}`（API キー不要の公開 API）。
- すでにメタデータ解決で利用している `CROSSREF_MAILTO` が設定されている場合は `mailto` クエリパラメータを付与する（未設定でも動作する）。
- HTTP 通信は `safe_client(allowed_hosts={"api.crossref.org"})` と `safe_get_json`（応答上限 2 MiB）を通し、タイムアウトは `EXTERNAL_HTTP_TIMEOUT`（全体上限 30 秒）とする。

### 判定条件
Crossref の `message` オブジェクトのうち、構造化された更新情報のみを参照する（論文タイトル等の自由記述からは推測しない。また、論文自身が他論文への通知であることを示す `update-to` は撤回扱いとしない）。

1. `message["updated-by"]`（出版社の Crossmark `update-to` の逆引き、および Crossref に統合された Retraction Watch データ `source: "retraction-watch"` を含む）
2. `message["relation"]["is-retracted-by"]`（一部の出版社が `updated-by` の代わりに設定する撤回関係）

検出した通知を以下の優先度で分類し、最も高いものを論文の `retraction_status` として記録する。

| 優先度 | `retraction_status` | 判定条件 |
|---|---|---|
| 1 | `retracted` | `updated-by` の `type` または `label`（小文字化・記号正規化後）が `retract` / `withdraw` / `removal` / `removed` を含む（部分撤回 `partial_retraction` を含む）、または `relation["is-retracted-by"]` にエントリがある |
| 2 | `concern` | `updated-by` の `type` または `label` が `expression of concern` / `concern` を含む |
| 3 | `corrected` | `updated-by` の `type` または `label` が `correction` / `erratum` / `corrigendum` / `correct` / `errat` / `corrigend` を含む |
| 4 | `none` | 上記のいずれも該当しない（確認済み・問題なし） |

- 未確認の論文は `retraction_status = null`。
- 該当した通知は最大 10 件まで `retraction_info`（JSONB）に保存する（各件に `kind`, `type`, `label`, `doi`, `date`, `source`。文字列長は上限を設けて切り詰める）。同じ DOI・種別の重複はまとめる。

### 誤判定時の扱い（手動での非表示・復元）
- 外部データの誤紐付けや、すでに訂正内容を確認済みで警告を消したい場合のため、editor 以上は警告を手動で非表示（dismiss）にできる（`retraction_dismissed_at` に日時を記録）。
- 非表示にした警告は、一覧画面および詳細画面ヘッダーの警告バッジに表示されない。
- ただし記録自体は消さず、書誌タブ内に「警告は非表示です」の表示と「警告を再表示」ボタンを残す（同じワークスペースの他メンバーも経緯を確認でき、誤操作時は戻せる）。
- 利用者が明示的に「再確認」を実行し Crossref から正常に応答を得た場合は、`retraction_dismissed_at` を `null` に戻して最新の判定を反映する。

## 要件
- [x] R1: `papers` テーブルに最小限の 4 列（すべて nullable、マイグレーション `0013_paper_retraction.py`）を追加する。
  - `retraction_status`: `String(32)`（`null` | `"none"` | `"retracted"` | `"concern"` | `"corrected"`）
  - `retraction_checked_at`: `DateTime(timezone=True)`
  - `retraction_info`: `JSONB`（`{"source": "crossref", "notices": [...]}`）
  - `retraction_dismissed_at`: `DateTime(timezone=True)`
- [x] R2: `POST /api/v1/papers/{paper_id}/retraction-check`（`write:papers`、論文のワークスペースで editor 以上）。リクエストボディなし。
  - 論文が見えない・viewer: 404（`get_paper_for_user`）
  - DOI がない: 422（`detail: "Paper has no DOI"`）
  - レートリミット超過: 429（1 ユーザー 20 回/分、インスタンス全体 60 回/分）
  - 問い合わせ結果は 200 で返し、`outcome` で区別する。
    - `checked`: Crossref から応答を得て DB を更新した（`retraction_dismissed_at` はクリア）。`status`・`notices`・`checked_at`・更新後の `paper`（`PaperDetail`）を返す。
    - `not_found`: Crossref が 404 を返した（`reason: "unknown_doi"`）。DB の既存記録は変更しない。
    - `failed`: 通信失敗・5xx・不正な応答（`reason: "lookup_failed"`）または時間切れ（`reason: "timeout"`）。DB の既存記録は変更しない。
- [x] R3: 誤判定時の非表示・復元 API（`write:papers`、editor 以上）。
  - `POST /api/v1/papers/{paper_id}/retraction-dismiss`: 警告がある論文の `retraction_dismissed_at` を現在時刻に設定して `PaperDetail` を返す。警告がない（未確認または `none`）場合は 409（`detail: "Paper has no retraction warning"`）。
  - `DELETE /api/v1/papers/{paper_id}/retraction-dismiss`: `retraction_dismissed_at` を `null` に戻して `PaperDetail` を返す（未非表示でも冪等に 200）。
- [x] R4: 既存のレスポンススキーマに後方互換なフィールドを追加する（`docs/api/openapi.json` を再生成し、`scripts/openapi.py diff` で破壊的変更がないことを確認する）。
  - `PaperLight`: `retraction_status`（既定 `null`）, `retraction_dismissed`（`bool`、既定 `false`）
  - `PaperDetail`: 上記に加え `retraction_checked_at`, `retraction_dismissed_at`, `retraction_notices`（既定 `[]`）
- [x] R5: ログ（`biblioflow.retraction`）には論文 ID・結果（`outcome`）・判定（`status`）だけを書く。DOI・タイトル・メールアドレスは書かない。
- [x] R6: フロントエンド（en / ja 辞書対応）。
  - 一覧画面（`LibraryView`）: アクティブな警告（`retraction_status` が `retracted` / `concern` / `corrected` かつ `!retraction_dismissed`）がある論文のタイトル横に警告バッジを表示する（`retracted` は赤系、`concern` は琥珀系、`corrected` は青系）。
  - 論文詳細画面（`PaperView`）: ヘッダーのタイトル横に同じ警告バッジを表示する。
  - 書誌タブ（`BibliographyTab`）: 「撤回・訂正の確認」セクションを設ける。
    - DOI があり editor 以上なら「撤回・訂正を確認」（確認済みなら「再確認」）ボタンを表示する。確認中はボタンを無効化する。
    - 確認結果・最終確認日時・検出した通知（種別ラベル・日付・取得元・通知 DOI）を表示する。
    - アクティブな警告があるとき editor 以上に「警告を非表示」ボタン、非表示中は「警告を再表示」ボタンを出す。
    - DOI がない論文や viewer には確認ボタンを出さない（記録済みの状態・警告は閲覧できる）。

## スコープ外
- 定期的な自動問い合わせ（cron ワーカーでの巡回）や論文登録時の自動問い合わせ
- ワークスペース全体・複数論文の一括確認
- DOI を持たない論文（arXiv ID のみ、内部 ID のみ）の確認
- Crossref 以外の情報源（Retraction Watch CSV の自前ダウンロード、PubPeer、OpenAlex 等）
- 重複統合時の撤回情報の自動マージや、一覧の撤回状態フィルタ
- MCP ツール、ブラウザ拡張

## 受け入れ基準
- backend の pytest が全件通る（`test_migration_matches_models` を含む）。`tests/test_retraction.py`（HTTP はすべて `httpx.MockTransport`、実ネットワークなし）で次を確認する。
  - `updated-by` の Retraction（publisher / retraction-watch）・Withdrawal・Partial Retraction → `retracted`
  - `relation.is-retracted-by` → `retracted`
  - `updated-by` の Expression of Concern → `concern`
  - `updated-by` の Correction / Erratum / Corrigendum → `corrected`
  - 複数通知の優先度（`retracted` > `concern` > `corrected`）と、`update-to` のみの論文が `none` になること
  - Crossref 404 → `not_found` / `unknown_doi`、5xx / ネットワークエラー → `failed` / `lookup_failed`（DB 未変更）
  - 一覧 (`GET /papers/light`) と詳細 (`GET /papers/{id}`) に状態が反映されること
  - dismiss / restore の動作、再確認で dismiss がクリアされること、警告なしでの dismiss が 409 になること
  - 権限・入力検証: DOI なし → 422、viewer → 404、別ワークスペース → 404、`read:papers` のみの PAT → 403
- `docs/api/openapi.json` を再生成し、`scripts/openapi.py check` と `scripts/openapi.py diff`（破壊的変更なし）が通る。
- frontend の lint / typecheck / build が通る。

## 決めたこと
- **新しい `.env` 設定を増やさない**: Crossref はすでに書誌検索（`GET /papers/lookup` 等）でキー不要の公開 API として利用しており、本機能も利用者が明示的にボタンを押したときしか通信しないため、追加の有効化フラグは不要とする。
- **Crossref のみを使う**: Crossref は 2023 年以降 Retraction Watch のデータを `updated-by` に統合しており、1 回のリクエストで出版社由来の Crossmark 更新情報と Retraction Watch 由来の撤回情報の両方を取得できる。
- **非表示は削除ではなくフラグで持つ**: 誤判定時に警告を消せるようにしつつ、同じワークスペースのメンバーが「確認した上で非表示にした」履歴を把握し、必要なら元に戻せるようにするため、`retraction_dismissed_at` 列を使う。
