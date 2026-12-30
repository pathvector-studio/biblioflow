# プラグインの仕組み（設計）

> 状態: 方向は承認済み（2026-12-15。MVP は送信 webhook、2 段目は別コンテナのメタデータ補完、UI 拡張は最後）。Q1・Q2・Q3・Q6・Q7 は推奨どおり決定、Q4・Q5 は未決（9 章）。**段階 0 と段階 1 は実装完了**（#169、`docs/integrations.md` と送信 webhook MVP）。段階 2 以降は段階ごとに `specs/<name>.md` で要件を書いて承認をもらう。段階 2 の詳細は `specs/plugin-stage2-metadata.md`（2026-12-18 作成。P1 の非同期 worker 案は 2026-12-19 承認済みで、6 章の同期の合成 resolver 案は採らない。変更点は同書の冒頭）。**段階 2 は S1〜S5 を実装済み**（#270・#276・#279・#283・#284。完了の監査と残るリスクは同書 12 章）。

## 背景
ロードマップのトラック D の「低」に残っている最後の項目（`specs/roadmap.md` の「Zotero との機能差」の表）。D のほかの項目はすべて実装済みで、2026-12-15 にユーザーが「プラグインの設計から始める」と決めた。本書は設計だけで、コードは含まない。

Zotero のプラグイン（同じプロセスで任意の JavaScript を実行する方式）と同じものを作ることは目標にしない。BiblioFlow は自己ホストの複数ユーザー向けのサーバーで、`AGENTS.md` 4 章のセキュリティ要件（ワークスペースの分離・SSRF 対策・秘密を外に出さない・非 root）を前提にしているため、拡張の仕組みもその境界を越えないことを最優先にする。

## 既存の構成（確認したファイル）
設計の前提として、次を実際のコードで確認した。ここに書いていない仕様は推測していない。

| 領域 | 確認したこと | 根拠 |
|---|---|---|
| 認証 | 主体は `Principal`（`session` か `pat`、`scopes`）。PAT は `Authorization: Bearer bf_pat_...` で、DB の `token_hash` と照合し、失効・期限切れ・無効ユーザーは 401。Cookie 認証の unsafe method にだけ Origin チェック（CSRF）。`get_session_principal` は PAT を 403 にする | `backend/app/api/deps.py` |
| スコープ | `read:papers`・`write:papers`・`use:ai` の 3 つ。session は全スコープを持つ | `backend/app/core/security.py`（`ALL_SCOPES`）、`backend/app/api/deps.py`（`require_scopes`） |
| PAT の範囲 | PAT はユーザーに紐付き、ワークスペースでは絞らない（そのユーザーが見られる全ワークスペースに届く） | `backend/app/models/api_key.py`（`scopes` はあるがワークスペースの列はない）、`deps.py` の `accessible_workspace_ids` |
| 権限 | ワークスペースの役割（viewer / editor / owner）は `get_workspace_for_user`・`get_paper_for_user` で検証し、足りなければ 404。ゴミ箱の論文は既定で 404 | `backend/app/api/deps.py` |
| 外部 HTTP | `safe_client`（`trust_env=False`、リダイレクトを追わない、`SafeTransport` が接続先 IP を検査、`allowed_hosts`）と `safe_stream`・`safe_get_bytes`・`safe_get_json` | `backend/app/core/net.py` |
| メタデータ解決 | `MetadataResolver` は `resolve(query, *, limit) -> LookupResult` だけの Protocol。既定の実装は arXiv / Crossref / Semantic Scholar を `ALLOWED_HOSTS` で固定し、Valkey に 24 時間キャッシュ | `backend/app/schemas/metadata.py`、`backend/app/services/metadata/__init__.py`、`backend/app/services/metadata/resolver.py` |
| 取り込み | upload / import-url / Watch Folder はすべて `ingest_pdf(db, *, staged, workspace, user_id, resolver, ...)` に集約。PDF の解析は `inspect_pdf_isolated`（子プロセス、`setrlimit` で CPU・メモリを制限、最小限の環境変数） | `backend/app/services/ingest.py`、`backend/app/services/pdf.py` |
| 書き出し | `export.render(fmt, records)` が bibtex / ris / csljson を出す。自動エクスポートは worker が `EXPORT_DIR/{workspace_slug}/{filename}` に一時ファイル → `os.replace` | `backend/app/services/export.py`、`backend/app/services/auto_export.py` |
| 取り込み（書誌ファイル） | 形式ごとのパーサ（BibTeX / RIS / CSL JSON / Zotero RDF）と、制限つきの子プロセスでの解析 | `backend/app/services/importers/`（`isolated.py`） |
| worker | Arq の `functions`（`process_paper`・`embed_paper`・`run_import_job`）と cron（Watch Folder・埋め直し・自動エクスポート・会話の削除・更新の確認） | `backend/app/workers/settings.py`、`backend/app/workers/tasks.py` |
| 通知に近いもの | ワークスペースの Atom / RSS（`GET /api/v1/workspaces/{id}/feed`、PAT は `read:papers`）。外への通知（push）はない | `backend/app/services/feed.py`、`CHANGELOG.md` の [Unreleased] |
| MCP | `mcp/`（独自の pyproject）。ツールは `search_library`・`list_papers`・`get_paper`・`read_pages`・`list_annotations`・`format_bibliography`・`add_note`。API を PAT で呼ぶクライアントで、論文由来の文字列は `<paper_context>` で囲む | `mcp/src/biblioflow_mcp/server.py`、`mcp/src/biblioflow_mcp/wrap.py` |
| ブラウザ拡張 | 依存なしの ES modules。PAT で既存の API を呼ぶ | `extension/manifest.mjs`、`specs/browser-extension.md` |
| フロント | 論文の右ペインはタブ（notes / bibliography / annotations / related / snapshots / epubs / ai）を `paper-view.tsx` に直書き。アプリ全体の CSP はなく、ヘッダーは `X-Content-Type-Options`・`X-Frame-Options: DENY`・`Referrer-Policy` だけ（CSP は snapshot・EPUB・bibliography の応答に個別に付けている） | `frontend/components/paper/paper-view.tsx`、`frontend/next.config.ts`、`backend/app/api/v1/snapshots.py` |
| 隔離の前例 | embedder は `biblioflow-internal` だけに接続し、`env_file` を持たず（`EMBEDDING_*` だけ渡す）、`read_only`・`no-new-privileges`・`mem_limit`。`biblioflow-internal` は `internal: true` | `docker-compose.yml`、`AGENTS.md` 6.2「embedder の隔離」 |
| 互換性 | `docs/api/openapi.json` のスナップショット、`scripts/openapi.py diff`（**`paths` だけ**を比べる）、`breaking-api` ラベル、`upgrade` ジョブ。public interface は `/api/v1`・PAT とスコープ・MCP のツール・`.env` のキー・保存の配置・DB・バックアップ・compose のサービスとボリューム・`install.sh` | `specs/v1-compat.md`、`scripts/openapi.py`（`build()` が `paths` を `/api/v1` で絞る）、`RELEASING.md` の Versioning |
| ライセンス | 本番依存に GPL / AGPL / SSPL などを入れない（`scripts/check-licenses.py`） | `scripts/check-licenses.py`、`AGENTS.md` 6.2「ライセンス」 |
| 承認 | 依存の追加・秘密・外部への送信は毎回ユーザーの承認が要る | `specs/agent-workflow.md` |

## 1. 目的と非目的

### 目的
- G1: 本体（このリポジトリ）を fork・改変せずに、利用者や研究室が自分の運用に合わせた処理を足せるようにする（例: 新しい論文が入ったら Slack / Matrix / メールに知らせる、研究室の内部 DB や DBLP・INSPIRE・CiNii から書誌を補う）。
- G2: 拡張がワークスペースの分離・秘密・SSRF 対策を**破れない**構造にする。拡張が侵害されても、渡した権限より先には届かない。
- G3: 拡張から見える約束（イベントの形・呼び出しの形・権限）を `/api/v1` と同じく semver で固定し、既存の互換性検査（`specs/v1-compat.md`）に載せる。
- G4: 本体の保守者が他人のコードを審査・配布する責任を負わない形にする。

### 非目的
- N1: Zotero のような「本体のプロセス内で任意のコードを動かす」プラグイン。
- N2: プラグインのストア・マーケット・公式の登録簿の運営。
- N3: 本体の UI を任意の JavaScript で書き換えること。
- N4: 拡張による DB スキーマの追加（マイグレーション）や、認証・権限の判定の差し替え。
- N5: 今ある「設定で切り替える提供元」（embedding の `EMBEDDING_PROVIDER`、LLM の LiteLLM）をプラグインに置き換えること。これらは管理者設定のままにする。

## 2. 拡張点の候補と優先度
「今でも外から作れるか」を先に見た。PAT つきの API・MCP・Watch Folder・フィード・自動エクスポートのファイルで、**外部のプログラムとして**作れるものは多い。仕組みを足す価値が大きいのは、外からでは作れないか、作るとポーリングや二重実装になるものに限る。

| 拡張点 | 今の代替 | 優先度 | 根拠 |
|---|---|---|---|
| **E1. イベント通知（送信 webhook）**: 論文の追加・PDF の添付・索引の完了・ゴミ箱・取り込みジョブの完了などを外に知らせる | フィード（`/workspaces/{id}/feed`）をポーリング。追加しか分からず、索引の完了・ゴミ箱・取り込みジョブは見えない | **高（MVP）** | 外からは作れない唯一の穴。これがあれば通知・自動化（n8n・自前のスクリプト・研究室のボット）の大半が外部プログラムで書ける。本体側の変更はイベントを出す箇所と配送だけで、他人のコードを本体で動かさない |
| **E2. メタデータの補完元（resolver の追加）**: arXiv / Crossref / Semantic Scholar 以外（DBLP・INSPIRE・CiNii・研究室の内部 DB）から書誌を解決する | なし（`ALLOWED_HOSTS` が固定。外部プログラムが `PATCH` で後から直すことはできるが、取り込みの時点の解決には入れない） | **中（段階 2）** | `MetadataResolver` が 1 メソッドの Protocol なので境界が作りやすい。ただし取り込みの経路（`ingest_pdf`）に入るため、遅延・誤った一致・応答の検証の設計が要る |
| **E3. 取り込み元**: 別のサービス（研究室の共有ドライブ、別のリファレンス管理）から論文を入れる | PAT で `/papers/upload`・`/papers/metadata-only`・`/imports`、または Watch Folder。ブラウザ拡張もこの方式 | **低（仕組みは作らない）** | 既に外部プログラムで作れる。必要なのは仕組みではなく、PAT の範囲を 1 つのワークスペースに絞る手段（論点 Q4）と、手順の文書 |
| **E4. 書き出しの形式**: BibTeX / RIS / CSL JSON 以外（例: 研究室の業績フォーマット、Hayagriva） | `GET /export?format=csljson` を外で変換。自動エクスポートのファイルを外で変換 | **低（段階 3 の候補）** | 外で変換すれば足りる。本体に入れるなら「CSL JSON を受け取ってテキストを返す」別プロセスで十分 |
| **E5. UI パネル**: 論文の右ペインに独自のタブを足す | なし | **低（段階 3 の候補、前提あり）** | アプリ全体に CSP がなく（`frontend/next.config.ts`）、同じオリジンの JavaScript は Cookie 付きで API を呼べる（Origin チェックも通る）。任意のコードは入れられない。入れるなら `sandbox` の iframe（別オリジン扱い）と postMessage に限り、その前にアプリの CSP を整える必要がある |
| **E6. AI の道具の追加** | MCP サーバーにクライアント側でほかの MCP サーバーを並べる | **対象外（今のまま）** | MCP クライアント（Claude Code など）が複数のサーバーを束ねられるので、BiblioFlow 側に仕組みは要らない。`mcp/` のツールを足すのは本体の変更として扱う |
| **E7. 取り込み時のフック（ファイル名の規則・タグの自動付与など）** | `FILENAME_TEMPLATE`。タグは E1 + `PATCH` で後から付けられる | **低** | 取り込みの同期経路に外部の処理を挟むと、遅延と失敗の扱いが複雑になる。E1 の後処理で足りる |

## 3. 実行形態の比較と推奨

| 観点 | A. 本体のプロセス内（Python の entry point で読み込む） | B. 別プロセス / 別コンテナ（本体が HTTP で呼ぶ） | C. 送信 webhook（本体が外に通知し、外部が API を呼ぶ） | D. MCP 経由（クライアント側で束ねる） |
|---|---|---|---|---|
| 分離 | なし。DB セッション・`get_settings()` の秘密（`jwt_secret`・DB / Valkey の URL・LLM のキー）・全ワークスペースに届く | コンテナで分けられる（embedder と同じく `env_file` なし・`read_only`・ネットワーク限定） | 完全に外。届くのは渡した PAT の権限だけ | 完全に外。PAT の権限だけ |
| 本体の安定性 | プラグインの例外・メモリ・ブロッキングが API / worker を止める | タイムアウトで切れる。落ちても本体は続く | 配送は worker の非同期ジョブ。受け手が落ちても本体は無関係 | 無関係 |
| できること | 何でも（同期のフック・UI 以外） | 決めたプロトコルの範囲（E2・E4） | 通知と、それをきっかけにした API 操作（E1・E3・E7） | 対話の中での操作 |
| 依存・ライセンス | プラグインの依存が本体の環境に入る。`check-licenses.py` の外で GPL などが同じプロセスに入りうる | 別イメージなので本体の依存・ライセンスに影響しない | 影響なし | 影響なし |
| 互換性の約束 | 内部の Python API（`ingest_pdf` の引数など）を固定することになり、リファクタが止まる | プロトコル（JSON）だけを固定 | イベントの形だけを固定 | 既存の `/api/v1` と MCP のツール |
| 運用 | イメージの作り直しが要る | compose の override でサービスを足す | 画面で URL を登録するだけ | クライアントの設定だけ |
| 遅延 | 最小 | HTTP 1 往復（内部ネットワーク） | 非同期（秒単位） | 対話の速度 |

**推奨: A は採らない。C（送信 webhook）を MVP にし、E2 のように本体の処理の途中で答えが要るものだけ B（内部ネットワーク上の別コンテナ、固定のプロトコル）で足す。D は今のまま「対話の拡張」の正式な手段として文書に書く。**

理由:
- A は G2 と両立しない。`get_settings()` は秘密を `SecretStr` で持つだけで、同じプロセスのコードからは読める。`inspect_pdf_isolated` のような子プロセスの隔離はファイルの解析には使えるが、DB や API を触る拡張には使えない。
- C は外から作れない唯一の穴（E1）を埋め、残り（E3・E7）を外部プログラムで書けるようにする。本体が動かす他人のコードはゼロ。
- B は embedder で前例がある（`biblioflow-internal` のみ、`env_file` なし、`read_only`、`no-new-privileges`）。同じ型をプラグイン用に作れば、本体のプロセスに他人のコードを入れずに E2・E4 を実現できる。

## 4. セキュリティ境界

### 4.1 サンドボックス
- 本体（api / worker / frontend）のプロセスでは、プラグインのコードを読み込まない・実行しない（N1）。
- B のプラグインコンテナは embedder の隔離にならう: `env_file` なし（そのプラグイン用に管理者が書いた変数だけを渡す）、`read_only: true`、`no-new-privileges`、`cap_drop: [ALL]`、`mem_limit`・`cpus`、非 root、ボリュームなし（ライブラリ・`data/` を見せない）。`logging: *logging` を付ける（`AGENTS.md` 6.2「ログ」）。
- ネットワーク: プラグインは `biblioflow-internal`（DB・Valkey がいる）に**接続しない**。API / worker とプラグインだけが参加する専用の内部ネットワーク（例: `${BF_INSTANCE:-biblioflow}-plugins`、`internal: true`）を足し、外への通信が要るプラグインはそれとは別に egress 用のネットワークにも参加させる（段階 2 で決める）。
- 本体からプラグインへの呼び出しは、固定のタイムアウト・応答サイズの上限・Pydantic のスキーマ検証を通し、失敗したらそのプラグインを飛ばして続ける（取り込みを止めない）。

### 4.2 権限モデル
- **送信 webhook（C）**: 設定はワークスペース単位で、owner だけ・session 認証だけ（PAT は 403）。ワークスペースのメンバー管理・招待が session 限定なのと同じ扱い（`AGENTS.md` 6.2「ワークスペースのメンバー」）。登録した URL に、そのワークスペースのイベントだけが届く。
- **イベントは「薄い」形にする**: 本文は種類・ワークスペース ID・対象の ID・時刻だけで、タイトル・著者・本文・ノートは入れない。受け手は詳細を自分の PAT で API から取る。こうすると (1) 受け手が読めるのは PAT の権限の範囲だけで、webhook 自体はデータを漏らさない、(2) 署名の秘密が漏れて偽のイベントを送られても、受け手は API で確かめるので被害が小さい、(3) 論文由来の文字列（プロンプトインジェクションの元）がイベントに入らない。
- **呼び出し型プラグイン（B）**: 管理者（compose を書く人）が登録するもので、ワークスペースの権限を持たない。本体はプラグインに必要最小限の入力だけを渡す（E2 なら解決したい識別子・タイトルだけで、ワークスペースやユーザーの情報は渡さない）。プラグインの応答は信用しないデータとして扱い、LLM に渡るときは `wrap()` の `<paper_context>` に入れる。
- **外部プログラム（E3 など）**: 新しい認可の仕組みは作らず PAT を使う。PAT は今はユーザーの全ワークスペースに届くため、プラグイン用には「1 つのワークスペースに絞った PAT」（`api_keys` に任意の `workspace_id`）を足す案がある（論点 Q4）。新しいスコープは、必要になった段階でそれぞれの spec で足す（足すのは MINOR、`RELEASING.md`）。

### 4.3 秘密の扱い
- webhook の署名には HMAC-SHA256（標準ライブラリの `hmac`。依存は増えない）を使い、`timestamp.body` に署名して `X-BiblioFlow-Signature`・`X-BiblioFlow-Timestamp`・イベント ID（重複の除去用）を付ける。秘密はサーバーが生成し、作成時と再生成時に**一度だけ**画面に出す（PAT と同じ見せ方）。
- HMAC の検証には元の値が要るので、PAT のようにハッシュだけを持つことはできない。保存の方法は論点 Q3。
- B のプラグインが外部 API のキーを要る場合は、そのプラグインのコンテナにだけ渡す（`.env` に `PLUGIN_<NAME>_*` を足すか、プラグイン用の env ファイル）。本体の `Settings` には入れない。本体の秘密（`jwt_secret`・`database_url`・`redis_url`・`llm_api_key` など）はプラグインに渡さない。
- 秘密の実値はログ・イベント・配送の記録に出さない。配送の記録には URL のホストと応答のステータスだけを残す。

### 4.4 ネットワークの egress
- webhook の配送は `safe_client`（`backend/app/core/net.py`）を通し、プライベート IP・リンクローカル・メタデータ IP への送信を拒否し、リダイレクトは追わない。登録時と配送時の両方で `validate_url` を通す（DNS の結果が変わる場合に備え、接続時に `SafeTransport` が IP を検査する）。
- 既定では `https` だけを許す。研究室の LAN の中のサービス（n8n など）に送りたい場合の例外は論点 Q2。
- 配送は worker の Arq ジョブで行い、タイムアウト・再試行（指数バックオフ、上限あり）・連続失敗での自動停止（owner に画面で知らせる）を持つ。応答の本文は読まない（大きな応答で worker を詰まらせない）。
- B のプラグインの外への通信は、本体の `safe_client` の外になる（別コンテナのため）。プラグインが内部 IP を叩かないことは、ネットワークの構成（`biblioflow-internal` に参加させない）で保証する。

### 4.5 署名・配布元
- webhook（段階 1）は配布物を持たないので、署名・配布の仕組みは要らない。
- B のプラグインは利用者が自分で選んだイメージを compose の override で足す。本体は署名を検査せず、**ダイジェストで固定すること**を手順に書く（Actions・`docker run` のイメージをダイジェストで固定している作法と同じ。`AGENTS.md` 6.3）。
- このリポジトリから公式のプラグインを出す場合（論点 Q5）は、Release に build provenance の証明を付ける（`specs/model-distribution.md` と同じ方式）。

## 5. API 互換性との関係
- 段階 1 で足すのは、webhook の管理 API（`/api/v1/workspaces/{id}/webhooks` など）と、送るイベントの形。管理 API は今の `docs/api/openapi.json` と `scripts/openapi.py diff` にそのまま載る（新しいパスは「互換」）。
- イベントの形は OpenAPI 3.1 の `webhooks` に書ける（FastAPI は `app.webhooks` で出せる）。ただし今の `scripts/openapi.py` は `build()` で `paths` だけを残し、`diff` も `paths` だけを比べるので、イベントは検査の外になる。段階 1 で次を足す:
  - `build()` が `webhooks` も残す。
  - `diff` が `webhooks` を比べる。向きは**応答と同じ**扱い（本体が送り、受け手が読む）: プロパティの削除・型の変更・必須から任意への変更、イベントの種類の削除が破壊的。プロパティ・種類の追加は互換。受け手は知らないイベントの種類・プロパティを無視する、という約束を文書に書く。
- イベントの本文に `version`（例: `"1"`）を持たせる。形を壊すときは `breaking-api` ラベルと CHANGELOG の `### Breaking`（`specs/v1-compat.md` の R3）に加えて、`version` を上げる。
- B のプロトコル（段階 2）は `/api/v1` の外なので、`docs/api/plugin-protocol.json`（JSON Schema）として別に置き、同じ規則（向きに注意: 本体が送る要求に必須の項目を足すのは破壊的、プラグインの応答から本体が要る項目を消すのも破壊的）で CI が比べる。
- `RELEASING.md` の public interface の列挙に「webhook のイベントの形・署名の方式」と（段階 2 で）「プラグインのプロトコル」を足す。
- テーブルを足すので、`scripts/backup.sh` の `MANIFEST` の件数と `scripts/upgrade-test.sh` の検査を必要に応じて直す（`AGENTS.md` 6.2「バックアップ」「API の互換性」）。

## 6. 段階導入案

### 段階 0: 外からの拡張の文書（コードなし）
- 内容: 今ある拡張の手段（PAT つきの API とスコープ、MCP、Watch Folder、フィード、自動エクスポートのファイル、ブラウザ拡張）を「外部連携」として 1 か所にまとめる（README か `docs/`）。外部プログラムの書き方（PAT の作り方・Cloudflare Access のサービストークン・論文由来の文字列を `<paper_context>` で扱う注意）。
- 完了条件: 文書がマージされ、`RELEASING.md` の public interface から参照される。コードと依存の変更なし。

### 段階 1（MVP）: 送信 webhook
- 内容: ワークスペース単位の webhook の登録・一覧・削除・秘密の再生成・テスト送信（owner、session 限定）、イベント（候補: `paper.created`、`paper.pdf_attached`、`paper.indexed`、`paper.trashed`、`paper.restored`、`paper.deleted`、`import_job.finished`。最終の一覧は段階 1 の spec で決める）、HMAC 署名、Arq での配送・再試行・自動停止、配送の記録（直近 N 件、本文なし）、設定画面（ja / en）。既定ではどのワークスペースにも webhook はない（何も外に送らない）。
- 完了条件:
  - backend の pytest: 権限（viewer / editor は 404、PAT は 403、別のワークスペースは 404）、SSRF（プライベート IP・リダイレクト・http の拒否）、署名の検証（受け手側の検証例と一致）、イベントに論文の本文・タイトルが入らないこと、ゴミ箱・完全削除・統合でのイベント、再試行と自動停止、受け手が遅い・落ちているときに API の応答が遅れないこと。
  - `tests/test_migration.py` が差分なし、`docs/api/openapi.json` に `webhooks` が入り、`scripts/openapi.py diff` のテストに webhooks の破壊的・互換の例がある。
  - `upgrade` ジョブが緑（`MANIFEST` を変えた場合はスクリプトも）。
  - 受け手の検証例（標準ライブラリだけの Python 数十行）を文書に載せ、手元の受け手で実際に受け取って検証できることを確認する。
  - CHANGELOG の Added と、Upgrade notes（新しい `.env` キーがあれば）。

### 段階 2: メタデータの補完元（別コンテナ）
> 詳細化: `specs/plugin-stage2-metadata.md`。同書の P1（下の「合成 resolver を取り込みの同期の経路に入れる」案を、「作成の後に worker が空の欄だけを補う」非同期 worker 形に変える）は 2026-12-19 に承認済みで、同期案は採らない。下の記述は元の案の記録として残す。
>
> **実装済み（2026-12-19）**: 同書の S1〜S5（プロトコルのスナップショットと CI の比較 #270、クライアントと照合 #276、worker のジョブ `enrich_paper` #279、compose の `biblioflow-plugins` ネットワーク・CI のスタブ・文書 #283、作成のすべての経路からの起動 #284）。既定では `METADATA_PLUGINS` が空で、何も送らない。下の元の案の完了条件のうち、「取り込みと `/papers/lookup` が既定の結果で続く」は、同期の経路でプラグインを呼ばない形（P1）と、プラグインを設定しても API の応答が変わらないテストで満たす。「プラグインのコンテナから DB・Valkey に届かない」は compose のスモークテスト（API・ゲートウェイ・フロント・embedder にも届かない）、「プロトコルのスナップショットと CI の比較」は backend ジョブと `api-compat.yml` で確かめる（前のリリースタグにはスナップショットがないので、前のタグとの比較はまだ飛ばされる）。参考実装はない。実際の https の受け手・egress つきのプラグインでの通し確認は未実施。詳細は同書 12 章。
- 内容: 管理者が `.env` で登録したプラグイン（名前と内部 URL）を、既定の resolver の**後**に問い合わせる合成 resolver（`MetadataResolver` を満たす）。プロトコルは `POST /resolve`（入力: クエリ文字列と `limit`。出力: `LookupResult` と同じ形）と `GET /healthz`。取り込みの「1 ページ目に解決結果のタイトルが出るか」の確認（`ingest.py` の `_belongs_to_pdf`）はプラグインの結果にもそのまま適用する。compose に専用の内部ネットワークと、override の例。参考実装を 1 つ（論点 Q5）。
- 完了条件: プラグインが遅い・落ちている・不正な応答・巨大な応答のときに、取り込みと `/papers/lookup` が既定の結果で続くことのテスト。プラグインのコンテナから DB・Valkey に届かないことを compose のスモークテストで確かめる（公開ポートがゲートウェイだけである検査と同じ場所）。プロトコルのスナップショットと CI の比較。

### 段階 3 以降（それぞれ別の spec、必要が出てから）
- E4 書き出しの形式（別コンテナ、CSL JSON → テキスト）。
- E5 UI パネル: 先にアプリ全体の CSP を入れる spec を通し、`sandbox`（`allow-same-origin` なし）の iframe と postMessage の狭い API に限る。プラグインの UI は Cookie を持たず、データは postMessage で本体が渡したものだけ。
- ワークスペースに絞った PAT（論点 Q4 で先にやると決めた場合は段階 1 と並べる）。

## 7. やらないこと
- 本体（api / worker / frontend）のプロセスへのプラグインの読み込み（Python の entry point、`importlib` での動的読み込み、Next のビルドへの組み込み）。
- 本体と同じオリジンで任意の JavaScript を動かす UI 拡張。
- プラグインのストア・登録簿・URL からの自動インストール・自動更新。
- プラグインによる DB のテーブル・マイグレーションの追加、認証・権限の判定の差し替え。
- イベントに論文の本文・タイトル・ノート・注釈・AI の会話を入れること（薄いイベントのみ）。
- 受信 webhook（外から本体を呼ぶ別の入口）。外からの操作は既存の API と PAT で行う。
- 出版社の bot 対策を回避するプラグインを公式に出すこと（`AGENTS.md` 6.2「import-url」と同じ方針）。
- 段階 1・2 での新しい依存の追加（HMAC・HTTP・スキーマ検証は標準ライブラリと既存の httpx / Pydantic で足りる）。

## 8. 判断が要る論点（ユーザー）

| # | 論点 | 選択肢 | 推奨 |
|---|---|---|---|
| Q1 | MVP の範囲 | (a) 段階 0 の文書 + 段階 1 の webhook (b) 段階 0 の文書だけで様子を見る (c) 段階 2 の resolver から | **(a)**。外から作れない唯一の穴が通知で、本体で他人のコードを動かさずに済む。(b) は利用者の要望がまだ見えない場合の代案 |
| Q2 | webhook の宛先にプライベート IP（研究室の LAN の n8n など）を許すか | (a) 許さない（`safe_client` のまま。LAN の受け手は Tailscale / Cloudflare Tunnel 越しの公開ホスト名で受ける） (b) 管理者が `.env` に書いたホスト名・CIDR だけを許す（例: `WEBHOOK_ALLOWED_PRIVATE_HOSTS`、既定は空） (c) http も含めて許す | **(b)**。既定は (a) と同じ安全側で、自己ホストの典型的な使い方（同じ LAN の自動化ツール）を管理者の明示の設定で通せる。許すのは管理者だけで、ワークスペースの owner には広げない。`.env` のキーが 1 つ増える（MINOR） |
| Q3 | webhook の署名の秘密の保存 | (a) DB に平文で持つ（バックアップに含まれる。復元後は再生成を推奨と文書化） (b) `.env` の新しい鍵で暗号化して持つ（暗号ライブラリの依存が増える。`cryptography` は今の uv.lock にない） (c) `jwt_secret` から導いた鍵で標準ライブラリだけで包む | **(a)**。イベントが薄いので、秘密が漏れても偽のイベントを送れるだけで、受け手は API で確かめる。(b) は依存の追加（承認が要る）、(c) は JWT 鍵の入れ替えで全 webhook が壊れる結合を生む |
| Q4 | 1 つのワークスペースに絞った PAT を足すか | (a) 段階 1 と同時に足す（`api_keys.workspace_id` 任意、絞った PAT は他のワークスペースを 404） (b) 必要が出てから別の spec (c) 足さない | **(a)**。webhook の受け手やボットには研究室の共有ワークスペースだけを触らせたいことが多く、今の PAT は個人のワークスペースまで届く。既存の PAT は今までどおり（列は NULL）なので互換 |
| Q5 | 公式のプラグイン（参考実装）をこのリポジトリから出すか | (a) 段階 2 で 1 つ（例: DBLP の resolver）を `plugins/` に置き、イメージは利用者がビルドする (b) 出さない（プロトコルの文書と受け手の例だけ） (c) 公式イメージを ghcr に公開する | **(a)**。プロトコルが実際に使えることを CI で確かめる手段になる。(c) はイメージの配布・脆弱性の追跡（`image-scan.yml`）・公開の承認が毎回要るので、需要が見えてから |
| Q6 | webhook を設定できる人 | (a) ワークスペースの owner（session 限定） (b) インスタンスの admin だけ (c) editor 以上 | **(a)**。ワークスペースの外にイベントを出す判断はメンバー管理と同じ重さ。個人のワークスペースは本人が owner なので、個人利用でもそのまま使える |
| Q7 | UI パネル（E5）をロードマップに残すか | (a) 残す（アプリの CSP を先に入れる spec の後） (b) 外す | **(a) ただし優先度は最後**。アプリの CSP はプラグインとは無関係にセキュリティの改善になるので、別の項目として先に検討してもよい |

## 9. 決定と段階 1 の実装（2026-12-15）

### 決定（ユーザーが方向を承認、推奨を採用）
| # | 決定 |
|---|---|
| Q1 | (a) 段階 0 の文書 + 段階 1 の webhook。段階 0 は最小限（`docs/integrations.md` に外部連携の手段を 1 か所にまとめ、`RELEASING.md` の public interface から参照） |
| Q2 | (b) 既定はプライベート IP を拒否。管理者が `.env` の `WEBHOOK_ALLOWED_PRIVATE_HOSTS`（既定は空）に書いたホスト名・CIDR だけ許可。https だけ。ループバック・リンクローカル（メタデータ IP）・未指定アドレスは書いても許可しない |
| Q3 | (a) 署名の秘密は DB に平文で保存。バックアップに含まれ、別の環境に復元したら再生成を推奨（`docs/integrations.md`）。作成時・再生成時に一度だけ表示 |
| Q6 | (a) ワークスペースの owner だけ、session 限定（PAT は 403、viewer / editor・非メンバーは 404） |
| Q7 | (a) 残すが最後。今回の UI は webhook の設定画面（ja / en）だけ |
| Q4 | **未決**（ワークスペースに絞った PAT）。今回は実装しない。`docs/integrations.md` には「共有のボットは共有ワークスペースだけのメンバーのユーザーを作る」と書いた |
| Q5 | **未決**（公式プラグイン）。段階 2 の時点で決める |

### 段階 1 で実装したもの
- テーブル `webhooks`（ワークスペース単位、`url`・`secret`・`events`・`enabled`・`disabled_reason`・`consecutive_failures`）と `webhook_deliveries`（1 試行 1 行、ホスト・ステータス・結果・所要時間だけ。webhook ごとに直近 50 件）。マイグレーション `0016`。
- API `/api/v1/workspaces/{id}/webhooks`: 一覧・作成（秘密を一度だけ返す）・`PATCH`（URL・説明・イベント・有効 / 無効。有効にすると失敗の数を 0 に戻す）・削除・`rotate-secret`・`test`（202、worker が `webhook.test` をその webhook にだけ 1 回送る。無効でも送れ、自動停止の数に入れない）・`deliveries`。1 ワークスペース 10 件まで。一覧の URL は `https://host/…`（パスやクエリにトークンが入ることが多いため、作成後は全体を返さない）。
- イベント（`version` は `"1"`）: `paper.created`（upload・metadata-only・本・Watch Folder・書誌ファイルの取り込み・サーバーのフォルダからの取り込み）、`paper.pdf_attached`（PDF のない論文に PDF が付いた。wishlist への upload、取り込みジョブの添付、オープンアクセスの PDF、重複の統合で PDF が移った場合）、`paper.indexed`（`process_paper` がチャンクを保存して `ready` にした時点）、`paper.trashed`・`paper.restored`・`paper.deleted`（完全削除・ゴミ箱を空にする・重複の統合で消えた側）、`import_job.finished`（`done` / `failed`）。本文は `id`・`type`・`version`・`occurred_at`・`workspace_id`・`subject_id` だけ。
- 流れ: 変更をコミットした後に `services/webhooks.emit` が、そのワークスペースにその種類を購読する有効な webhook があるかを 1 回のクエリで調べ、あるときだけ Arq の `dispatch_webhook_events` を 1 つ積む（2 秒で打ち切り、例外は飲み込む。API は受け手に接続しない）。worker が webhook ごとの `deliver_webhook`（job id は `webhook:<event id>:<webhook id>` で決定的）に分け、署名して `safe_client` で送る。
- 配送: タイムアウト 10 秒（接続 5 秒）、応答の本文は読まない、リダイレクトは追わない（3xx は失敗）。タイムアウト・ネットワークエラー・5xx・408・425・429 は再試行（全 5 回、10・40・160・640 秒後）。再試行を使い切った失敗（と再試行しない失敗）が 10 回続いたら `enabled=false`・`disabled_reason="failures"`。成功で 0 に戻す。
- SSRF: 登録時に URL の静的な検査（`validate_url` を再利用）と、その時点の DNS の結果の検査。配送時にも静的な検査をし、接続時は `SafeNetworkBackend` に webhook 用の IP 判定（`AddressPolicy.check`、管理者の許可リストの例外つき）を渡す。`net.py` には `ip_check` の差し込み口を足しただけで、既存の呼び出しの挙動は変わらない。
- 秘密を出さない: ログは webhook の id・ホスト・結果だけ。httpx が出す URL つきのログは配送中だけ抑える。`User-Agent` は `BiblioFlow-Webhook/<版>`（`CROSSREF_MAILTO` を受け手に送らない）。
- 互換性: `scripts/openapi.py` の `build()` が `webhooks` を残し、`diff` が応答と同じ向きで比べる（種類・プロパティの削除、型の拡大、必須から任意は破壊的）。
- 受け手の例: `docs/examples/webhook_receiver.py`（標準ライブラリだけ）。`tests/test_webhooks.py` がサーバーの署名をこの例の `verify` で検証する。
- `scripts/backup.sh` の `MANIFEST` と `scripts/upgrade-test.sh` は変えていない（`MANIFEST` は users・workspaces・papers・annotations だけを数えていて、これまで足したテーブルも数えていない。`webhooks` は `pg_dump` に入る）。

### 段階 1 で決めた細部（spec に書いていなかったこと）
- 受け手が知らない種類・プロパティは無視する約束（`docs/integrations.md`）。
- 新しい論文に最初から PDF が付いている場合は `paper.created` だけを出す（`paper.pdf_attached` は既存の論文に付いたときだけ）。続けて `paper.indexed` が来る。
- 書誌ファイルの取り込みは、新しく作った論文ごとに `paper.created` を出す（一致した既存の論文には出さない）。

### 段階 1 のセキュリティレビュー（2026-12-15、#169 の後）
#169 とは独立に、`api/v1/webhooks.py`・`services/webhooks.py`・`core/net.py` の差分・`schemas/webhook.py`・`webhooks-panel.tsx`・`tests/test_webhooks.py` を読んで確かめた。

直したもの（この節を足した PR）:
- 1 回の配送に全体の上限がなかった。httpx のタイムアウトは読み取り 1 回ごとなので、少しずつ応答を返す受け手は Arq の job timeout（30 秒）まで worker の枠（`max_jobs=4`）を占めた。Arq が job を打ち切ると、記録も再試行も失敗の数の加算もされず、自動停止が働かなかった。`ATTEMPT_DEADLINE`（20 秒。名前解決・全アドレスへの接続・TLS を含む）で打ち切り、`timeout` として記録・再試行・加算する。
- 登録時の 422 が、ホスト名の解決結果のアドレスを返していた。全ユーザーが個人ワークスペースの owner なので、内部の名前（compose のサービス・LAN のホスト）とアドレスの対応を調べられた。ホスト名のときはアドレスを出さない（IP リテラルは入力そのものなので従来どおり）。

問題なしと確かめたもの:
- 認可: 全エンドポイントが `get_session_principal`（PAT は 403）→ `get_workspace_for_user(..., owner)`（viewer / editor / 非メンバーは 404）→ webhook を `workspace_id` と組で引く（別のワークスペースの id は 404）。テストあり。
- SSRF: 登録時は静的な検査と DNS の結果の検査、配送時は静的な検査と `SafeNetworkBackend` の接続時の検査（検査したアドレスに接続するので DNS rebinding は効かない。SNI と証明書は元のホスト名）。リダイレクトは追わない。`_unwrap` で IPv4-mapped・6to4・NAT64 を戻してから判定し、許可リストに書いてもループバック・リンクローカル・未指定・予約済みは `_LIFTABLE`（RFC 1918・CGNAT・ULA）に入らないので通らない。https のみ、userinfo は拒否、許可リストにないときは 443 のみ。`trust_env=False` でプロキシの環境変数を使わない。
- 秘密: 一覧・PATCH・配送記録・ログに、秘密も URL のパスやクエリも出ない（`url_display`・`url_host`）。秘密を返すのは作成・再生成の応答だけ（画面も作成・再生成の直後だけ表示）。URL つきのログは logger `httpx` の INFO で、配送中は抑える（`httpcore.*` の DEBUG に出るのはホストとポートだけ）。Arq のログに出る job の引数は webhook の id と薄いイベントだけ。
- 薄いイベント: `make_event` が作る鍵は 6 つだけ。署名は `timestamp.body` の HMAC-SHA256。再試行は同じ event id で、タイムスタンプは試行ごとに付け直して署名する。
- 本体への影響: `emit` は 2 秒で打ち切り、例外を飲み込む（テストあり）。API は受け手に接続しない。

残るリスク（今回は変えない。必要になったら別の項目にする）:
- worker の共有: どのユーザーも 10 件の webhook を遅い受け手に向け、安いイベント（ゴミ箱に入れる・戻す）を繰り返せば、1 試行 20 秒・最大 5 回で worker の 4 つの枠を占め、他のワークスペースの解析・embedding を遅らせられる。自動停止までは再試行を使い切る約 14 分かかり、有効に戻すと数は 0 に戻る。研究室の中の信頼を前提にしている。問題になったら webhook 専用のキュー（別の worker）か、同時に配送する数の上限を入れる。
- 許可リストに CIDR を書くと、その範囲の IP リテラルにはどのポートにも送れる（例: `172.16.0.0/12` を書くと compose の内部ネットワークの Valkey・PostgreSQL のポートにも TLS の ClientHello が届く）。許可したホスト名は、その名前が指す許可範囲内のどのアドレスにも送れる。管理者にはなるべく狭いホスト名か小さい CIDR を書いてもらう。
- 登録時の応答（「解決できない」と「許可されないアドレス」の違い・所要時間）から、内部の名前が存在するかどうかは分かる。アドレスはもう分からない。
- 秘密は DB に平文（Q3 の決定どおり）。

### 段階 1 のローカル HTTPS 受け手への通し送信確認（2026-12-26）

本番コードを変更せず、使い捨てのローカル HTTPS サーバー（Python 標準ライブラリ `ThreadingHTTPServer` + `openssl` 生成の自己署名証明書および使い捨て CA 署名証明書）を立て、本番の `app.services.webhooks`（`check_destination`・`deliver`・`default_client_factory`・`AddressPolicy`）および `app.core.net`（`SafeTransport`・`SafeNetworkBackend`）から実 TLS 接続で送信した結果を記録する（Python 3.12.13 / httpx 0.29.0、外部通信なし、本番環境には未接触）。

| ケース | 宛先・条件 | 登録検査（`check_destination`） | 配送結果（`deliver`） | 受け手到達 / TLS | 切り分け |
|---|---|---|---|---|---|
| A | `https://127.0.0.1:<port>/hook`、自己署名、`WEBHOOK_ALLOWED_PRIVATE_HOSTS=""` | `BlockedDestination`（`port <port> is not allowed`） | `outcome=blocked` / `retry=False` | 0 件 / ハンドシェイク 0 | 静的 URL 検査（非 443 ポート）で遮断 |
| B | `https://127.0.0.1:<port>/hook`、自己署名、`WEBHOOK_ALLOWED_PRIVATE_HOSTS="127.0.0.1/32"` | `BlockedDestination`（`destination address 127.0.0.1 is not allowed`） | `outcome=blocked` / `retry=False` | 0 件 / ハンドシェイク 0 | ループバックは `_LIFTABLE` 外のため許可リストに書いても遮断（設計どおり） |
| C | `https://<RFC1918>:<port>/hook`、自己署名、`WEBHOOK_ALLOWED_PRIVATE_HOSTS=""` | `BlockedDestination`（`port <port> is not allowed`） | `outcome=blocked` / `retry=False` | 0 件 / ハンドシェイク 0 | 既定では非 443 ポート・プライベート IP を遮断 |
| C2 | `https://<RFC1918>/hook`（443）、`WEBHOOK_ALLOWED_PRIVATE_HOSTS=""` | `BlockedDestination`（`destination address ... is not allowed`） | `outcome=blocked` / `retry=False` | 0 件 / ハンドシェイク 0 | 既定では 443 でもプライベート IP を遮断 |
| D | `https://<RFC1918>:<port>/hook`、自己署名、`WEBHOOK_ALLOWED_PRIVATE_HOSTS="<RFC1918>/32"`、本番 `SafeTransport` | `ok` | `outcome=network_error` / `status=None` / `retry=True` | HTTP 0 件 / サーバー側 `SSLEOFError` | SSRF 通過・TCP 接続後、クライアント側で `CERTIFICATE_VERIFY_FAILED: self-signed certificate` により拒否 |
| D2 | `https://<RFC1918>:<port>/hook`、使い捨て CA 署名、`WEBHOOK_ALLOWED_PRIVATE_HOSTS="<RFC1918>/32"`、`SSL_CERT_FILE=<ca.pem>` 設定、本番 `SafeTransport` | `ok` | `outcome=network_error` / `status=None` / `retry=True` | HTTP 0 件 / サーバー側 `SSLEOFError` | `SafeTransport` が `httpx.create_ssl_context(verify=True, trust_env=False)` を使うため `SSL_CERT_FILE` を無視し、`unable to get local issuer certificate` で拒否 |
| E | `https://<RFC1918>:<port>/hook`、使い捨て CA 署名、`WEBHOOK_ALLOWED_PRIVATE_HOSTS="<RFC1918>/32"`、`SafeNetworkBackend` の `ssl_context` に使い捨て CA を信頼登録 | `ok` | `outcome=success` / `status=204` / `retry=False` | HTTP 1 件（`TLSv1.3`） / 失敗 0 | 実 TLS 経由で到達。`User-Agent: BiblioFlow-Webhook/0.4.0`、6 キーの薄い JSON 本文、`docs/examples/webhook_receiver.py` の `verify()` が `True` |

分かったこと・運用上の注意（本番コードは未変更）:
- **自己署名証明書・プライベート CA の受け手にはそのままでは届かない**: `WEBHOOK_ALLOWED_PRIVATE_HOSTS` で LAN 内のプライベート IP と任意ポートを許可しても、`SafeTransport` は `verify=True, trust_env=False`（同梱 `certifi` の公開 CA のみ信頼、`SSL_CERT_FILE` 等は無視）で固定されているため、自己署名証明書やプライベート CA 署名の HTTPS 受け手は TLS 検証で失敗する。LAN 内受け手を使う場合は公開 CA 証明書（Let's Encrypt の DNS-01、Tailscale HTTPS 証明書等）を用意する必要がある。
- **証明書エラーの再試行扱い**: `CERTIFICATE_VERIFY_FAILED` は `httpx.ConnectError` として `outcome="network_error"` に分類されるため、通常イベントでは一時障害と同じく最大 5 回再試行され、10 イベント連続失敗で自動停止する（`webhook.test` は 1 回のみ）。
- **未確認**: インターネット上の実公開 CA（Let's Encrypt 等）を持つ外部 HTTPS 受け手への実送信は未実施。
