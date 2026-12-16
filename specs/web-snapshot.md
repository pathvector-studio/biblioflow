# Web ページのスナップショット保存

## 目的
ロードマップのトラック D「PDF 以外の文献」（Zotero との機能差、重要度「高」）のうち、Web ページのスナップショット保存を最小構成で実装する。利用者が URL を明示的に指定して実行したときだけ、そのページの HTML を取得して文献の添付として保存し、後から BiblioFlow 上で閲覧できるようにする。

**既定で外部に通信しない作法**に従い、文献登録時の自動取得や定期的な再取得は行わない。利用者が明示的に保存操作を実行したときだけ取得する。

## 設計方針

### マイグレーション不要のストレージ設計
DB スキーマへの列・テーブル追加（Alembic マイグレーション）は行わず、既存の永続ストレージ `LIBRARY_ROOT`（既定 `/data/library`）配下に文献単位のディレクトリで保存する。

- 保存先: `{LIBRARY_ROOT}/snapshots/{paper_id}/`
  - `{snapshot_id}.html`: 取得した HTML の生バイト列
  - `{snapshot_id}.meta.json`: メタデータ（`id`, `url`, `final_url`, `title`, `content_type`, `charset`, `size`, `sha256`, `captured_at`）
- `paper_id`・`snapshot_id` はともに UUID とし、すべてのファイルパスを `resolve_in_library` で検証してパストラバーサルを防ぐ。
- `scripts/backup.sh` は `.incoming/` を除く `data/library/` 全体をコピーするため、スナップショットも自動的にバックアップ対象となる。
- 文献をゴミ箱へ移動（ソフト削除）してもスナップショットは保持し、復元時にそのまま利用できる。完全削除（`_purge`）時に `{LIBRARY_ROOT}/snapshots/{paper_id}/` を削除する（ベストエフォート）。
- 1 文献あたりの保存上限は 20 件（`MAX_SNAPSHOTS_PER_PAPER = 20`）。上限超過時は `409` を返す。

### SSRF 対策（既存の OA PDF 取得 #137 と同じ作法）
外部取得には必ず `app.core.net` の `safe_client`・`safe_stream`・`validate_url` を使用する。

- スキームは `http` / `https` のみ、ポートは `80` / `443` のみ、URL 内の認証情報（userinfo）は拒否。
- プライベート IP・localhost・ループバック・リンクローカル・CGNAT・ULA・IPv4 射影 IPv6・NAT64・6to4 を、URL 検証時および接続時（`SafeNetworkBackend` が DNS 解決後に全 IP を検証し、検証済み IP へ直接接続して DNS リバインディングを防止）の両方で拒否。
- リダイレクトは自動追従せず `safe_stream` で最大 3 ホップまで手動追従し、各ホップで宛先と接続先 IP を再検証する。
- Content-Type は `text/html` または `application/xhtml+xml` のみ許可する（それ以外は `415`）。
- 取得サイズ上限は **5 MiB**（`MAX_SNAPSHOT_BYTES = 5 * 1024 * 1024`）。`Content-Length` ヘッダの事前検査と、`receive_stream` によるストリーミング中の実サイズ打ち切りの両方を実施する（超過時は `413`）。空レスポンスは `422`。
- タイムアウト: 個々の HTTP 通信は `EXTERNAL_HTTP_TIMEOUT`、取得全体の上限は **30 秒**（`SNAPSHOT_TOTAL_TIMEOUT = 30.0`、超過時は `504`）。
- 失敗時は `.incoming/` や `snapshots/{paper_id}/` に一時ファイル・不完全ファイルを残さない。

### 保存済み HTML の閲覧時セキュリティ（XSS 対策）
保存した HTML を同一オリジンでそのまま実行させると、セッション Cookie を利用した API 呼び出し（Stored XSS）のリスクがある。多層防御として以下を必須とする。

1. `GET /api/v1/papers/{paper_id}/snapshots/{snapshot_id}/content` のレスポンスに `Content-Security-Policy: sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:` を付与する。直接 URL を開いた場合も不透明オリジンに隔離され、スクリプト実行・外部リソース読み込み・フォーム送信がすべて遮断される。
2. フロントエンドの閲覧表示には `<iframe sandbox="" srcDoc={...} />`（空の `sandbox` 属性＝最大制限）を使用する。

## 要件
- [x] R1: `GET /api/v1/papers/{paper_id}/snapshots`（`read:papers`、論文のワークスペースで viewer 以上）: 保存済みスナップショットの一覧を `captured_at` 降順で返す（`list[WebSnapshot]`）。論文が見えない・ゴミ箱にある場合は 404。
- [x] R2: `POST /api/v1/papers/{paper_id}/snapshots`（`write:papers`、editor 以上、ステータス 201）: リクエストボディ `{"url": "..."}`（1〜2000 文字）を受け取り、SSRF 検証付きで HTML を取得・保存し、`WebSnapshot` を返す。
  - 論文が見えない・viewer・ゴミ箱: 404
  - 権限スコープ不足（`read:papers` のみの PAT）: 403
  - 宛先が SSRF 検証で拒否（プライベート IP・localhost・不正スキーム/ポート・認証情報付き URL・プライベート IP へのリダイレクト・リダイレクト超過）: 400
  - 1 文献の上限（20 件）超過: 409
  - サイズ上限（5 MiB）超過: 413
  - HTML 以外の Content-Type: 415
  - 空のレスポンス / 不正なリクエスト: 422
  - レートリミット超過（1 ユーザー 10 回/分）: 429
  - 取得先が 2xx 以外・ネットワークエラー: 502
  - タイムアウト: 504
- [x] R3: `GET /api/v1/papers/{paper_id}/snapshots/{snapshot_id}/content`（`read:papers`、viewer 以上）: 保存済み HTML を `text/html` と厳格な `Content-Security-Policy`（`sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:`）および `ETag` / 304 対応付きで返す。論文またはスナップショットが存在しない場合は 404。
- [x] R4: `DELETE /api/v1/papers/{paper_id}/snapshots/{snapshot_id}`（`write:papers`、editor 以上、ステータス 204）: 指定したスナップショットの HTML とメタデータを削除する。存在しない場合は 404。
- [x] R5: 論文の完全削除（`_purge`）時に当該論文の `snapshots/{paper_id}/` を削除する。
- [x] R6: ログ（`biblioflow.snapshots`）には論文 ID・スナップショット ID・結果・取得先ホスト名のみを出力し、URL のクエリや HTML 本文は書かない。
- [x] R7: OpenAPI スナップショット（`docs/api/openapi.json`）を再生成し、既存の API との破壊的変更がないことを確認する。
- [x] R8: フロントエンド（en / ja 辞書対応）: 論文詳細画面（`PaperView`）に「スナップショット / Snapshots」タブを追加する。
  - editor 以上には URL 入力欄と「スナップショットを保存」ボタンを表示し、明示的な送信で保存できる。
  - 全メンバー（viewer を含む）が保存済みスナップショット一覧を確認し、「閲覧」ボタンで sandbox 化された iframe 内に HTML を表示できる。
  - editor 以上は確認ダイアログ付きでスナップショットを削除できる。

## スコープ外
- 登録時の自動取得・定期的な再取得・複数文献の一括取得
- CSS / 画像 / フォント等の外部サブリソースのインライン化（SingleFile 相当の完全アーカイブ）
- スナップショット本文の全文検索・RAG チャンク化・注釈機能
- 重複統合時のスナップショット自動移動（統合後に duplicate の添付が孤児になる件の扱いは未決。判断材料は `specs/duplicate-merge.md` の「未決: duplicate の Web スナップショット・EPUB 添付」）
- MCP ツール、ブラウザ拡張からのスナップショット送信
- DB マイグレーション（既存テーブル・列の変更）

## 受け入れ基準
- `backend/tests/test_snapshots.py`（HTTP は `httpx.MockTransport` で実ネットワークなし）で次を確認する。
  - 正常系: HTML の取得・`<title>` 抽出・保存・一覧（降順）・本文取得（CSP サンドボックスヘッダ・ETag 304）・削除。
  - SSRF ブロック: `http://127.0.0.1/...`, `http://localhost/...`, `http://169.254.169.254/...`, `http://192.168.1.10/...`, `http://[::1]/...`, `file:///etc/passwd`, 非標準ポート (`:8080`), 認証情報付き URL, 公開 URL からプライベート IP / localhost へのリダイレクト, リダイレクト回数超過 → すべて 400 でブロックされ、ファイルが残らない。
  - 制限: Content-Type が `application/json` / `application/pdf` → 415、5 MiB 超過（ヘッダ申告・実ストリーム両方）→ 413、空ボディ → 422、2xx 以外 → 502、タイムアウト → 504、20 件超過 → 409。
  - 認可・テナント分離: viewer は閲覧可・作成/削除は 404、別ワークスペースのユーザーは 404、`read:papers` のみの PAT は作成/削除で 403。
  - 完全削除（`_purge`）時にスナップショットディレクトリも削除される。
- `docs/api/openapi.json` がコードと一致し、`scripts/openapi.py diff` で破壊的変更がない。
- フロントエンドの型チェック・lint・ビルドが通る。

## 決めたこと
- 既存の DB スキーマを変更せず `LIBRARY_ROOT/snapshots/{paper_id}/` に HTML と `.meta.json` を保存する方式を採用した。マイグレーション不要でバックアップ（`scripts/backup.sh`）にも自動的に含まれる。
- 閲覧時の Stored XSS を防ぐため、API 側の `CSP: sandbox` とフロントエンド側の `<iframe sandbox="" srcDoc=...>` の二重隔離を行う。
- 同期の POST API とし、全体タイムアウトは 30 秒に制限する（ユーザーがボタンを押した結果をその場で確認できる）。
