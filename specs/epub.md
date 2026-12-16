# EPUB 添付対応

## 目的
ロードマップのトラック D「PDF 以外の文献」（Zotero との機能差、重要度「高」）の残りである EPUB 対応を最小スコープで実装する。利用者が手元の EPUB ファイル（`.epub`）を文献にアップロードして添付し、EPUB 内の書誌メタデータ（タイトル・著者・ISBN）を確認したうえでダウンロードできるようにする。

## 設計方針

### マイグレーション不要のストレージ設計
DB スキーマへの列・テーブル追加（Alembic マイグレーション）は行わず、Web スナップショット（`specs/web-snapshot.md`）と同じく既存の永続ストレージ `LIBRARY_ROOT`（既定 `/data/library`）配下に文献単位のディレクトリで保存する。

- 保存先: `{LIBRARY_ROOT}/epubs/{paper_id}/`
  - `{epub_id}.epub`: アップロードされた EPUB ファイルの生バイト列
  - `{epub_id}.meta.json`: メタデータ（`id`, `filename`, `title`, `authors`, `isbn`, `size`, `sha256`, `uploaded_at`）
- `paper_id`・`epub_id` はともに UUID とし、すべてのファイルパスを `resolve_in_library` で検証してパストラバーサルを防ぐ。
- `scripts/backup.sh` は `.incoming/` を除く `data/library/` 全体をコピーするため、EPUB 添付も自動的にバックアップ対象となる。
- 文献をゴミ箱へ移動（ソフト削除）しても EPUB 添付は保持し、復元時にそのまま利用できる。完全削除（`_purge`）時に `{LIBRARY_ROOT}/epubs/{paper_id}/` を削除する（ベストエフォート）。
- 1 文献あたりの保存上限は 20 件（`MAX_EPUBS_PER_PAPER = 20`）。上限超過時は `409` を返す。
- ファイルサイズ上限は既存の `MAX_UPLOAD_MB`（既定 50 MiB）に揃える。`BodySizeLimitMiddleware` と `deploy/Caddyfile` の両方で `/api/v1/papers/*/epubs` に同じ上限を適用する。

### 標準ライブラリのみによる安全な検証・メタデータ抽出
新規依存は追加せず、Python 標準ライブラリの `zipfile` と `xml.etree.ElementTree` のみで検証とメタデータ抽出を行う。

- ZIP 構造の検証:
  - 壊れた ZIP・暗号化 ZIP・空ファイルは `422` で拒否する。
  - エントリ数上限（`MAX_ZIP_ENTRIES = 10_000`）を超える ZIP は `422` で拒否する。
  - すべてのエントリ名について、パストラバーサル（`..` セグメント、先頭 `/`、`\`、ヌルバイト、Windows ドライブ文字）およびシンボリックリンク（UNIX mode `0o120000`）を含むアーカイブは `422` で拒否する。
  - EPUB の必須エントリである `mimetype`（内容が `application/epub+zip`）と `META-INF/container.xml`、および `container.xml` が指す OPF ファイルの存在を検証する。`full-path` 属性にパストラバーサルが含まれる場合も `422` で拒否する。
- XML の安全な解析:
  - アーカイブをディスクに展開せず、`mimetype`（最大 64 B）と `container.xml` / OPF（各最大 512 KiB）のみをメモリ上で上限付き読み込みする。
  - `ET.XMLParser` の Expat ハンドラで `EntityDeclHandler` / `UnparsedEntityDeclHandler` / `ExternalEntityRefHandler` を禁止し、エンティティ展開攻撃（Billion Laughs 等）や外部エンティティ参照を遮断する。
- メタデータ抽出（Dublin Core）:
  - `dc:title`: 最初の非空要素（空白正規化・最大 500 文字）。
  - `dc:creator`: 非空要素のリスト（重複除去・最大 50 件・各最大 200 文字）。
  - `dc:identifier`: `opf:scheme="ISBN"` または `urn:isbn:`、もしくは妥当なチェックディジットを持つ ISBN-10 / ISBN-13 を抽出して正規化する。

### 配信時セキュリティ（XSS 対策）
EPUB 内の HTML をブラウザへ直接配信せず、**ダウンロード専用**（`Content-Disposition: attachment`、`Content-Type: application/epub+zip`、`Content-Security-Policy: sandbox; default-src 'none'`、`X-Content-Type-Options: nosniff`）に絞ることで、EPUB 内の悪意あるスクリプトによる Stored XSS リスクを排除する。

## 要件
- [x] R1: `GET /api/v1/papers/{paper_id}/epubs`（`read:papers`、論文のワークスペースで viewer 以上）: 添付済み EPUB の一覧を `uploaded_at` 降順で返す（`list[EpubAttachment]`）。論文が見えない・ゴミ箱にある場合は 404。
- [x] R2: `POST /api/v1/papers/{paper_id}/epubs`（`write:papers`、editor 以上、ステータス 201）: `multipart/form-data` の `file` を受け取り、検証・メタデータ抽出・保存して `EpubAttachment` を返す。
  - 論文が見えない・viewer・ゴミ箱: 404
  - 権限スコープ不足（`read:papers` のみの PAT）: 403
  - 1 文献の上限（20 件）超過: 409
  - サイズ上限（`MAX_UPLOAD_MB`）超過: 413
  - 空ファイル・壊れた ZIP/EPUB・パストラバーサル含む ZIP・必須ファイル欠落・不正な XML: 422
  - レートリミット超過（1 ユーザー 20 回/分）: 429
  - 失敗時は `.incoming/` や `epubs/{paper_id}/` に一時ファイル・不完全ファイルを残さない。
- [x] R3: `GET /api/v1/papers/{paper_id}/epubs/{epub_id}/download`（`read:papers`、viewer 以上）: 保存済み `.epub` ファイルを `application/epub+zip`、`Content-Disposition: attachment`、`Content-Security-Policy: sandbox; default-src 'none'`、`ETag` / 304 対応付きでダウンロード配信する。存在しない場合は 404。
- [x] R4: `DELETE /api/v1/papers/{paper_id}/epubs/{epub_id}`（`write:papers`、editor 以上、ステータス 204）: 指定した EPUB ファイルとメタデータを削除する。存在しない場合は 404。
- [x] R5: 論文の完全削除（`_purge`）時に当該論文の `epubs/{paper_id}/` を削除する。
- [x] R6: ログ（`biblioflow.epubs`）には論文 ID・EPUB ID・結果のみを出力し、ファイル内容や個人情報は書かない。
- [x] R7: OpenAPI スナップショット（`docs/api/openapi.json`）を再生成し、既存の API との破壊的変更がないことを確認する。
- [x] R8: フロントエンド（en / ja 辞書対応）: 論文詳細画面（`PaperView`）に「EPUB」タブを追加する。
  - editor 以上には `.epub` ファイル選択・アップロード導線を表示する。
  - 全メンバー（viewer を含む）が添付済み EPUB 一覧（タイトル・著者・ISBN・ファイル名・サイズ・日時）とダウンロードボタンを利用できる。
  - editor 以上は確認ダイアログ付きで削除できる。

## スコープ外
- ブラウザ内での EPUB リーダー表示（HTML のインライン描画）
- EPUB 本文の全文検索・RAG チャンク化・注釈機能
- EPUB 単体からの新規文献レコード自動作成（既存文献への添付に絞る）
- 重複統合時の EPUB 自動移動（統合後に duplicate の添付が孤児になる件の扱いは未決。判断材料は `specs/duplicate-merge.md` の「未決: duplicate の Web スナップショット・EPUB 添付」）
- Watch Folder・MCP ツール・ブラウザ拡張からの EPUB 取り込み
- DB マイグレーション（既存テーブル・列の変更）

## 受け入れ基準
- `backend/tests/test_epubs.py` で次を確認する。
  - 正常系: 有効な EPUB（EPUB 2 / EPUB 3）のアップロード・タイトル/著者/ISBN 抽出・一覧（降順）・ダウンロード（ヘッダ・ETag 304）・削除。
  - 壊れた EPUB: 非 ZIP・切り詰め ZIP・`mimetype` 欠落/不一致・`container.xml` 欠落・OPF 欠落・不正な XML・DTD/ENTITY 宣言付き XML・空ファイル → 422 かつ一時ファイルが残らない。
  - パストラバーサル含む ZIP: `../evil.txt`、`/etc/passwd`、`a/../../b`、バックスラッシュ、シンボリックリンク、`container.xml` の `full-path` に `../` → 422 かつファイルが残らない。
  - 制限: サイズ上限超過 → 413、20 件超過 → 409。
  - 認可・テナント分離: viewer は一覧/ダウンロード可・アップロード/削除は 404、別ワークスペースのユーザーは 404、`read:papers` のみの PAT はアップロード/削除で 403。
  - 完全削除（`_purge`）時に EPUB ディレクトリも削除される。
- `docs/api/openapi.json` がコードと一致し、`scripts/openapi.py diff` で破壊的変更がない。
- フロントエンドの lint・typecheck が通る。

## 決めたこと
- DB スキーマを変更せず `LIBRARY_ROOT/epubs/{paper_id}/` に `.epub` と `.meta.json` を保存する方式を採用した。
- XSS 対策として EPUB 内の HTML を直接配信せず、ダウンロード専用（`attachment` + `CSP: sandbox`）に絞った。
- 依存を増やさず標準ライブラリの `zipfile` + `xml.etree.ElementTree`（Expat のエンティティ宣言禁止付き）でメタデータ抽出と検証を行う。
