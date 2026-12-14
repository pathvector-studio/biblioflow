# RSS フィード

## 目的
ロードマップのトラック D「RSS フィード」（重要度「低」）。個人や研究室の共有ワークスペースに新しく追加された論文を、外部のフィードリーダーやスクリプトから購読・確認できるようにする。ワークスペース単位で最近追加された論文の Atom 1.0 / RSS 2.0 フィードを返す最小限の実装を行う。

## 要件
- [x] R1: `GET /api/v1/workspaces/{workspace_id}/feed` を追加する。
  - クエリパラメータ:
    - `format`: `"atom"` | `"rss"`（既定 `"atom"`）。それ以外は 422。
    - `limit`: 1〜100 の整数（既定 50）。
  - 認証・認可: 既存のセッション Cookie（`bf_session`）または PAT（`Authorization: Bearer bf_pat_...`、`read:papers` スコープ必須）を使う。URL クエリにトークンを載せる新しい認証方式は作らない。未認証は 401、スコープ不足は 403、見えない・存在しないワークスペースは 404（viewer 以上で閲覧可）。
  - レートリミット: `enforce_rate_limit` でユーザーあたり 60 回/分。
  - 応答ヘッダー:
    - `Content-Type`: `application/atom+xml; charset=utf-8`（Atom）または `application/rss+xml; charset=utf-8`（RSS）。
    - `Cache-Control: no-store`（非公開ワークスペースの情報が共有キャッシュに残らないようにする）。
    - `X-Total-Count`: 返した件数。
- [x] R2: 対象論文と並び順。
  - 指定されたワークスペースに属し、ゴミ箱に入っていない論文（`deleted_at IS NULL`）だけを返す。
  - 並び順は最近追加された順（`created_at DESC, id DESC`）、最大 `limit` 件。
  - 論文が 0 件でも有効な空の Atom / RSS フィードを 200 で返す。
- [x] R3: XML の生成とエスケープ（新規依存なし、Python 標準ライブラリ `xml.etree.ElementTree` のみ）。
  - ワークスペース名・タイトル・著者・掲載誌・アブストラクト・タグなどの文字列に含まれる XML 特殊文字（`<`, `>`, `&`, `"`, `'`）はすべて正しくエスケープする。
  - XML 1.0 で禁止される制御文字（`\x00`–`\x08`, `\x0b`, `\x0c`, `\x0e`–`\x1f`, `\ufffe`, `\uffff`）は出力前に除去し、細工されたデータや PDF 抽出由来の制御文字で XML が壊れないようにする。
  - Atom 1.0（RFC 4287）: `<feed xmlns="http://www.w3.org/2005/Atom">`、`<id>urn:uuid:{workspace_id}</id>`、`<title>`、`<updated>`（UTC の RFC 3339）、`<link rel="self">`、`<link rel="alternate">`、`<generator>BiblioFlow</generator>`。各 `<entry>` は `<id>urn:uuid:{paper_id}</id>`、`<title>`、`<link rel="alternate">`（`/papers/{paper_id}`）、`<published>`、`<updated>`、著者ごとの `<author><name>`、タグごとの `<category term="..." />`、およびプレーンテキストの `<summary type="text">`（年・掲載誌・識別子・アブストラクトの要約、あれば）。
  - RSS 2.0: `<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">`、`<channel>` に `<title>`、`<link>`、`<description>`、`<lastBuildDate>`（RFC 2822 UTC）、`<generator>BiblioFlow</generator>`、`<atom:link rel="self">`。各 `<item>` は `<title>`、`<link>`、`<guid isPermaLink="false">urn:uuid:{paper_id}</guid>`、`<pubDate>`、プレーンテキストの `<description>`、タグごとの `<category>`。
- [x] R4: OpenAPI スナップショット（`docs/api/openapi.json`）を再生成し、`scripts/openapi.py check` を通す。
- [x] R5: フロントエンドのライブラリ画面（エクスポートの隣）に、選択中ワークスペースの Atom フィードを開く最小限のリンク（アイコン付き、新しいタブで `/api/v1/workspaces/{id}/feed` を開く）を足す。`ja` / `en` の辞書を揃える。

## スコープ外
- URL クエリにトークンを載せる認証や、署名付き公開フィード URL の発行（URL はアクセスログ・リファラ・ブラウザ履歴に漏れるため、今回は既存認証のみとし DB マイグレーションも足さない）。
- コレクション・タグ・読書状態・保存した検索ごとの絞り込みフィード。
- 外部 RSS フィードの購読（BiblioFlow がフィードリーダーになる機能）。
- フィード本文への HTML 埋め込みや PDF 添付（enclosure）。

## 受け入れ基準
- 新規依存を追加しない。マイグレーションを追加しない。
- backend のユニットテスト（`tests/test_feed_service.py`）で以下を確認する:
  - Atom / RSS の構造、空フィード、著者・タグ・要約の出力、日時の書式。
  - XML エスケープ（`<script>&"']]>`, 引用符, 日本語・アクセント付き文字）と制御文字（`\x00`, `\x0b`, `\x1f`）の除去後に厳密な XML パーサで読めること。
- backend の API テスト（`tests/test_feed_api.py`）で以下を確認する:
  - セッション認証・`read:papers` PAT で Atom / RSS が 200 で返り、`Content-Type`・`Cache-Control: no-store`・`X-Total-Count` が期待どおり。
  - 並び順が新しい追加順、`limit` の上限・バリデーション（0 / 101 / 不正な format は 422）。
  - ゴミ箱の論文は含まれないこと、別ワークスペースの論文が混ざらないこと。
  - 未認証 401、別ユーザーや存在しないワークスペースは 404、`read:papers` のない PAT は 403、クエリにトークンを載せても認証されないこと（401）。
  - XML 特殊文字を含むワークスペース名・論文タイトル・著者・アブストラクト・タグが安全にエスケープされてパースできること。
- `scripts/openapi.py check` が通る。
- frontend の lint / typecheck / build が通る。

## 決めたこと
- **認証は既存のセッション / PAT のみ**: クエリ文字列にトークンを載せる方式はログやリファラに秘密が漏れるリスクが高く、専用のフィードトークン管理はテーブルとマイグレーション・失効 UI が必要になり最小範囲を超える。既存の `bf_session`（ブラウザ）と `Authorization: Bearer bf_pat_...`（PAT 対応のリーダーやスクリプト、Cloudflare Access 環境では既存のサービストークンと併用）に揃える。
- **マイグレーションなし**: 既存の `workspaces`・`papers`・`tags` テーブルだけで完結する。
- **HTML を生成しない**: 論文タイトルやアブストラクトに由来する文字列を HTML として組み立てると XSS やフィードリーダー側の描画崩れの原因になるため、Atom の `<summary type="text">` と RSS の `<description>` はどちらもプレーンテキストにする。
- **ID は `urn:uuid:...`**: サーバーのホスト名が変わってもフィードリーダーで既読状態が壊れないよう、フィードとエントリの識別子は UUID URN にする。
