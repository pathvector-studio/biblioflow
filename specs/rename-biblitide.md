# 改名移行: BiblioFlow → Biblitide（屋号 Storydrift）

- 決定（保守者、2026-12-31）: 屋号を **Storydrift**、製品名を **Biblitide** にする。GitHub の org は `pathvector-studio` から `storydrift` に改名済み（GitHub が旧 URL をリダイレクトする）。
- このファイルの役割: リポジトリにある名前の参照を棚卸しし、どの段階で何を変えるか、旧名をどう動かし続けるかを決める。段階 1 は同じ PR で行う。段階 2 以降は、段階ごとに保守者の承認を得てから着手する。
- 守ること: 既存のインストール（`~/biblioflow`、`.env`、`data/`、DB、PAT、webhook の受け手、MCP の設定、ブラウザ拡張の設定）が、**何もしなくても動き続ける**こと。旧名を受け付けなくする（削除する）のは、廃止予定を MINOR の CHANGELOG の `### Deprecated` で告知した後、`RELEASING.md` の基準に従って削除のリリース（MAJOR）で `### Breaking` として行う。

## 1. 棚卸し（2026-12-31、`main` 7b8f71f 時点）

`git grep -i biblioflow` は約 230 ファイル、`git grep -i pathvector` は約 55 ファイルに出てくる。種類ごとの分類:

| 種類 | 例 | 箇所 | 扱い |
|---|---|---|---|
| 製品名（文章） | README・docs・SECURITY・SUPPORT・CONTRIBUTING・CODE_OF_CONDUCT・THIRD_PARTY_NOTICES・`mcp/README.md`・issue フォーム | 約 70 か所 | **段階 1** |
| GitHub org の URL | `github.com/pathvector-studio/biblioflow/...`、`sponsors/pathvector-studio`、`FUNDING.yml` | 約 50 ファイル（コード 5・テスト 5 を含む） | **段階 1**（全箇所。リダイレクトに頼らない） |
| 著作権表記 | `LICENSE`・`mcp/LICENSE` の `Copyright (c) 2026 pathvector-studio` | 2 | **段階 1**（`Storydrift` に。同じ権利者の屋号変更） |
| パッケージの作者 | `mcp/pyproject.toml` の `authors` | 1 | **段階 1**（次の PyPI 公開から反映） |
| サイトの URL | `https://biblioflow.pathvector.dev`（`install.sh` の配信元、拡張のホームページ、プライバシーポリシー、MCP の Homepage、`scripts/check-private-info.py` の許可） | 約 40 か所 | **据え置き**。新ドメインが未決定（下の Q1）。`/install.sh` と `/privacy` は既存の利用者・ストア審査が参照しているため、変えるときは旧ドメインからのリダイレクトを先に用意する |
| BOOTH | `pathvector.booth.pm` | specs のみ | 据え置き（Q4） |
| 画面の表示名 | `frontend/app/layout.tsx` の `title`、`frontend/lib/i18n/{ja,en}.ts`、ログイン画面 | 数か所 | 段階 2 |
| ブラウザ拡張の名前 | `extension/_locales/*/messages.json`（`BiblioFlow Clipper`）、`extension/store/*`、ストアの掲載 | 約 60 | 段階 3（ストアの再審査が要る） |
| HTTP の名前 | `User-Agent: BiblioFlow/0.2 (...)`、`BiblioFlow-Plugin/<version>`、webhook の `X-BiblioFlow-Signature` / `-Timestamp` / `-Event-Id` / `-Event`、プラグインの `X-BiblioFlow-Request-Id` | コード・`docs/integrations.md`・`docs/api/plugin-protocol.json`・例 | 段階 4（受け手が検証している公開プロトコル） |
| 環境変数 | 利用者向け: `BIBLIOFLOW_DIR` / `_PORT` / `_REF` / `_REPO` / `_NO_START` / `_SEMANTIC_SEARCH`（`install.sh`）、`BIBLIOFLOW_URL` / `_TOKEN`（MCP）、`BIBLIOFLOW_CONFIG_DIR`（開発）、例の `BIBLIOFLOW_API_URL` / `_PAT` / `_WEBHOOK_SECRET` | `install.sh`・`mcp/`・`scripts/`・docs | 段階 4 |
| コンテナ・compose | `name: biblioflow`、`container_name: ${BF_INSTANCE:-biblioflow}-*`、サービス名 `biblioflow-api` 等、ネットワーク `biblioflow-internal` / `-edge` / `-plugins`、ボリューム | `docker-compose.yml`・`deploy/`・`scripts/`・CI | 段階 5 |
| ディレクトリ・DB | 既定のインストール先 `~/biblioflow`、DB 名・ユーザー `biblioflow`、`~/.config/biblioflow/`、一時 DB `biblioflow_restore_check` | `install.sh`・`.env.example`・`scripts/` | 段階 5 |
| Python・npm のパッケージ | `biblioflow-mcp`（PyPI）、モジュール `biblioflow_mcp`、`backend/pyproject.toml`・`frontend/package.json`・`extension/package.json` の `name` | 数か所 | 段階 6 |
| MCP の識別子 | `claude mcp add biblioflow`、サーバー名 | `mcp/`・README | 段階 6 |
| 内部の識別子 | Cookie `bf_session`、PAT `bf_pat_`、webhook 秘密 `bfwh_`、`BF-` 識別子、`BF_INSTANCE`、Valkey のキー | コード・DB の値 | **変えない**（`bf` は新名でも意味が通らなくはないが、値が DB・クライアントに保存されている。変える利点がない） |
| リポジトリ名 | `storydrift/biblioflow` | — | 段階 7（このリポジトリの作業では実行しない） |
| 過去の記録 | `CHANGELOG.md` の公開済みの節、`specs/` の過去の議事・告知文・runbook | 多数 | 製品名は**書き換えない**（当時の記録）。URL だけ段階 1 で新しい org に揃えた |

## 2. 段階

### 段階 1: 文書と org の参照（この PR）

- 利用者が読む文書の製品名を Biblitide に、屋号を Storydrift にする。README の冒頭に改名の告知（何が変わり、何が変わらないか）を置く。
- リポジトリ全体の `pathvector-studio` を `storydrift` にする。コードでは次の 4 つが URL を持っていたので一緒に直す（識別子ではなく宛先）:
  - `backend/app/services/update_check.py`: `RELEASE_API_URL` と `RELEASE_URL_PREFIX`。旧 org のままだと、GitHub の API はリダイレクトで最新版を返すが、応答の `html_url` が `https://github.com/storydrift/...` になり接頭辞の検査で落ちるため、通知からリリースへのリンクが消える。v0.5.2 以前のインストールはこの状態になる（新しい版があることは出る）。
  - `backend/app/embedder/spec.py`: モデルの Release の URL（https のリダイレクトは許可しているので旧 URL でも取得できるが、リダイレクトに頼らない）。
  - `backend/app/core/net.py`: `User-Agent` の連絡先 URL（`BiblioFlow/0.2` の部分は段階 4）。
  - `install.sh` の既定の `BIBLIOFLOW_REPO` と案内の URL、`frontend` のヘルプリンク 2 つ。
- 変えないもの: 文書の中でも、コマンド・パス・環境変数・コンテナ名・パッケージ名・HTTP ヘッダー名・インストーラが実際に出す文言（`BiblioFlow is running`、`Another BiblioFlow (compose project …`）。文書と実際の表示を食い違わせないため。

### 段階 2: 画面の表示名

- ブラウザのタイトル、ログイン画面、ナビゲーション、i18n 辞書の製品名を Biblitide にする。
- `install.sh` が出す文言（`Biblitide is running …`）も変え、同時に `docs/quickstart.md` のトラブル表を直す。
- 互換: 表示だけなので API・データに影響しない。CHANGELOG は `### Changed`。

### 段階 3: ブラウザ拡張

- 拡張名を `Biblitide Clipper` にし、ストアの掲載文・スクリーンショット・プライバシーポリシー（`extension/store/*`、サイトの `/privacy`）を揃える。
- 互換: 拡張の ID（Chrome Web Store・AMO の item ID）は変えない（変えると別の拡張になり、利用者の設定が移らない）。`chrome.storage` のキーも変えない。
- ストアへの再申請は毎回保守者の承認が要る（AGENTS.md）。審査中の版があれば、その結果を待ってから出す。

### 段階 4: 環境変数・HTTP の名前（新旧の両方を受け付ける）

- 環境変数: `BIBLITIDE_*` を新しい名前として足し、`BIBLIOFLOW_*` も読み続ける。両方あれば新しい方を使い、旧名だけのときは警告を 1 回出す。対象は `install.sh`（`BIBLIOFLOW_DIR` 等）、MCP（`BIBLIOFLOW_URL` / `BIBLIOFLOW_TOKEN`）、`scripts/`。`.env` の既存のキー（`BF_INSTANCE` 等の `BF_` は対象外）は書き換えない。
- webhook の署名ヘッダー: `X-Biblitide-*` を**追加で**送り、`X-BiblioFlow-*` も同じ値で送り続ける（受け手は片方を検証すればよい）。`docs/examples/webhook_receiver.py`、`docs/integrations.md`、`tests/test_webhooks.py` を揃える。旧ヘッダーをやめるのは段階 8。
- プラグイン: `X-Biblitide-Request-Id` を足し、旧名も送る。`User-Agent` は `Biblitide/<version> (+https://github.com/storydrift/…)`、プラグイン宛ては `Biblitide-Plugin/<version>`（UA を見ているプラグインがあり得るので CHANGELOG に書く）。
- `docs/api/openapi.json` と `docs/api/plugin-protocol.json` を作り直す。追加だけなので `api-compat` では破壊的にならない想定。

### 段階 5: コンテナ・compose・ディレクトリ・DB（新規インストールだけ新名）

- 新規インストールの既定だけを変える: インストール先 `~/biblitide`、compose のプロジェクト名、`BF_INSTANCE` の既定、DB 名。
- 既存のインストールはそのまま動かす: `install.sh` と `deploy.sh` は、既存の `~/biblioflow` や `.env`、`biblioflow` のプロジェクト名・ボリューム・ネットワークを見つけたら、旧名のまま使う（コンテナ名やボリューム名が変わると、`up -d` が新しい空のボリュームで起動してしまうため）。`BF_INSTANCE=biblioflow` を `.env` に明示して固定する移行を検討する。
- サービス名（`biblioflow-api` 等）はコンテナ間の DNS 名・Caddyfile・cloudflared / tailscale の転送先・`scripts/` が参照しているので、変えるなら compose の `aliases` で旧名を残す。
- `scripts/upgrade-test.sh` と `scripts/restore-drill.sh` で「旧名のインストールから上げても、データ・Cookie・PAT がそのまま」を CI で確かめてから出す。
- `~/.config/biblioflow/` は開発者用。`BIBLIOFLOW_CONFIG_DIR` で場所を変えられるので、既定の変更は任意。

### 段階 6: パッケージ・MCP

- PyPI: 新しい `biblitide-mcp` を公開し、`biblioflow-mcp` は同じ版で中身が `biblitide-mcp` に依存するだけの互換パッケージにする（`uvx biblioflow-mcp` の設定が動き続けるように、コマンド名 `biblioflow-mcp` も残す）。PyPI の Trusted Publisher は新しい org の名前で登録し直す（下の 3 章）。
- MCP のサーバー名・`claude mcp add biblioflow` の例は、利用者の設定に入っているので README の例だけ変える。
- `backend` / `frontend` / `extension` の `package.json`・`pyproject.toml` の `name` は公開していないので、いつ変えてもよい（lock の差分が出るので単独の PR で）。

### 段階 7: リポジトリ名

- `storydrift/biblioflow` → `storydrift/biblitide` の改名は保守者が行う（GitHub がリダイレクトする）。その後、段階 1 と同じ方法で URL を揃える。
- 先に確かめること: `install.sh` の配信元（サイト）、`update_check.py` の 2 つの URL、`embedder/spec.py` の Release の URL（モデルの Release `model-bge-m3-int8-5617a9f-1` は改名後も同じリポジトリに残る）、PyPI の Trusted Publisher、Dependabot・code scanning・ルールセット（ID は変わらない）、`api-compat.yml` が前のタグを取りに行く先。

### 段階 8: 旧名の廃止

- 段階 4〜6 で残した旧名（環境変数、`X-BiblioFlow-*`、`biblioflow-mcp`、サービス名の別名）を、MINOR の `### Deprecated` で告知してから、削除のリリース（`RELEASING.md` の基準では MAJOR）で `### Breaking` として外す。v1.0 の前にやるか後にやるかは保守者が決める（Q3）。データに残る値（`bf_pat_`・`bfwh_`・`BF-` 識別子・Cookie 名・既存のボリューム名）は廃止しない。

## 3. 保守者が行うこと（エージェントはしない）

- サイト（`biblioflow-web`）の文言と、新しいドメインへの移行・リダイレクト（Q1）。
- GitHub Sponsors のプロフィール、org のプロフィール・説明・リポジトリの `homepage`（今は `https://biblioflow.pathvector.dev`）。
- PyPI の `biblioflow-mcp` の Trusted Publisher: GitHub の owner が変わったので、次の公開の前に PyPI 側の設定（owner `storydrift`）を確かめる（`.github/workflows/publish-mcp.yml` の手順）。
- Chrome Web Store・AMO のデベロッパー名・掲載（段階 3）、BOOTH の表記（Q4）。
- 告知（Discussions、サイト）。v0.5.2 以前で `UPDATE_CHECK=true` の利用者は、通知のリンクが消えるので、告知に新しいリリースの URL を載せる。

## 4. 未決定

- Q1: サイトの新しいドメイン（決まるまで `biblioflow.pathvector.dev` を使い続ける。`scripts/check-private-info.py` の `PUBLIC_HOSTS` / `OWN_DOMAIN` もそのとき足す）。
- Q2: 環境変数の新しい接頭辞（`BIBLITIDE_` を想定）と、`bf_` 系の内部の接頭辞を本当に据え置くか。
- Q3: 旧名の廃止の時期（v1.0 の前か後か）。
- Q4: BOOTH のショップ名・URL。
- Q5: 過去の `specs/` の製品名を書き換えるか（今は記録として残す）。

## 5. 検査

- 段階 1: backend の update check・embedding・health・users の境界テスト、frontend のテスト、`scripts/check-private-info.py`、CI 全体。
- 段階 4 以降: 新旧の名前の両方で動くことをテストで確かめる（環境変数は両方設定・片方だけ・どちらもなし、webhook は両ヘッダーの署名が一致）。段階 5 は `upgrade` ジョブと restore drill。
