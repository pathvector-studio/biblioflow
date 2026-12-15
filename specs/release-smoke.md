# リリース前のスモーク確認の記録

`RELEASING.md` の「2. Checklist before tagging」のうち、**Fresh install** と **Upgrade** を一時インスタンスで手で確かめた記録。新しい確認は日付の節を上に足す。開発環境・本番のインスタンスには触れず、`BF_INSTANCE`・`COMPOSE_PROJECT_NAME`・ポート・ボリュームを分けた一時インスタンスだけを使い、終わったら片付ける。ホスト名・ホームのパス・秘密の値は書かない（パスはチェックアウトからの相対で書く）。

## 2026-12-15: v0.5.0（MINOR、12/17 ごろの予定）に向けた確認

- 対象: `main` = `bef68e3`（#172 まで）。アップグレード元は `scripts/upgrade-test.sh prev-tag` が返す `v0.4.0`。
- 環境: macOS、Docker 29.8.2、Compose 5.5.0。作業ディレクトリは gitignore 済みの `.upgrade-test/`。
- 一時インスタンス:

| 用途 | `BF_INSTANCE` / `COMPOSE_PROJECT_NAME` | ポート（127.0.0.1） |
|---|---|---|
| 新規インストール | `biblioflow-smoke-fresh` | 3191 |
| アップグレード | `biblioflow-smoke-up` | 3192 |
| 新規インストール（意味検索 yes、準備のみ） | 起動していない | 3193 |

### 結果の要約

| 項目 | 結果 |
|---|---|
| 新規インストール（意味検索 no）: 起動・`readyz`・ログイン・PAT・アップロード・検索・バックアップ・`restore.sh --check`・ログアウト | ✅ すべて通過 |
| 新規インストール（意味検索 yes）: `.env` の作成まで | ✅ `EMBEDDING_PROVIDER=local` で作られる（起動・モデルの取得はしていない） |
| v0.4.0 → `bef68e3` のアップグレード（`upgrade-test.sh` の install → seed → upgrade → verify） | ✅ すべて通過。`0009 (head)` → `0016 (head)` |
| アップグレード後の新機能（関連文献・保存した検索・ゴミ箱と復元・webhook の一覧）を既存のデータで | ✅ |
| アップグレード後のバックアップと `restore.sh --check` | ✅ |
| CI（`bef68e3` の push to main）: CI 全ジョブ（`upgrade`・`compose`・`installer` を含む）、API compatibility、Audit、CodeQL、Image scan | ✅ すべて success |
| ブラウザでの確認（前の版でログインしていたブラウザがアップグレード後もログインしたままか、など） | ⚠️ 未実施（下の「限界」） |

### 新規インストール（3191）

```bash
# 準備のみ（.env の作成まで）。BIBLIOFLOW_REPO はこのチェックアウト、REF は main と同じコミットのブランチ
BIBLIOFLOW_DIR=.upgrade-test/fresh/bf BIBLIOFLOW_REPO=<checkout> BIBLIOFLOW_REF=<branch at bef68e3> \
  BIBLIOFLOW_PORT=3191 BIBLIOFLOW_SEMANTIC_SEARCH=no BIBLIOFLOW_NO_START=1 bash install.sh
# インスタンス名は環境変数で渡して起動（compose の変数展開では .env より環境変数が優先される）
BF_INSTANCE=biblioflow-smoke-fresh COMPOSE_PROJECT_NAME=biblioflow-smoke-fresh \
  docker compose --project-directory .upgrade-test/fresh/bf up -d --build --wait
```

8 サービスがすべて healthy。続けて API を curl で叩いた（パスワードは `openssl rand` で作って `app.cli create-user` に環境変数で渡し、PAT はファイルから読むだけで、どちらも表示していない）。

| 確認 | 結果 |
|---|---|
| `GET /api/v1/readyz` | `{"status":"ok","checks":{"db":"ok","redis":"ok"}}` |
| `GET /api/v1/healthz` / フロントの `/login` | `{"status":"ok"}` / HTTP 200 |
| ホストに公開されたポート | ゲートウェイの `127.0.0.1:3191→8080` だけ |
| `alembic current` / `heads` | `0016 (head)` / `0016 (head)` |
| 未ログインで `/papers/light` | 401 |
| 誤ったパスワードでログイン | 401 |
| ログイン → `bf_session` Cookie → `/auth/me` | `session` |
| Cookie で別の Origin から `POST /tokens`（CSRF） | 403 |
| PAT の作成 → `/auth/me` | `pat` |
| PAT で session 限定の `/tokens` | 403 |
| 拡張子だけ `.pdf` のテキストのアップロード | 415 |
| PDF のアップロード → `index_status=ready` | `Unknown/BF-…_smoke.pdf`（識別子のない PDF は `BF-` 採番）、配信されたファイルはアップロードしたものとバイト一致 |
| キーワード検索 | 1 件 |
| `GET /search/status` | `provider=none`、`model_state=disabled`、`degraded=true`（意味検索 off の想定どおり） |
| BibTeX の取り込み 1 件 → `/papers/light` の件数 / BibTeX の書き出し | 2 / 2 項目 |
| `scripts/backup.sh` → `MANIFEST` | `users=1 workspaces=1 papers=2 annotations=0 pdf_files=1 epub_files=0 snapshot_files=0` |
| `scripts/restore.sh --check` | 件数が `MANIFEST` と一致、PDF・EPUB・スナップショットの照合を通過 |
| ログアウト後に同じ Cookie で `/auth/me` | 401 |

意味検索 yes（3193）は `BIBLIOFLOW_SEMANTIC_SEARCH=yes BIBLIOFLOW_NO_START=1` で準備だけ行い、インストーラが `Semantic search: on (EMBEDDING_PROVIDER=local; the model downloads in the background)` を出して `.env` を作ることを確かめた。モデルの取得（Release からの int8 の取得と sha256 の検証）と embedder の `ready` は確かめていない。

### アップグレード（3192）

```bash
export UPGRADE_WORK=.upgrade-test/up UPGRADE_INSTANCE=biblioflow-smoke-up UPGRADE_PORT=3192
scripts/upgrade-test.sh prev-tag          # v0.4.0
scripts/upgrade-test.sh install v0.4.0
scripts/upgrade-test.sh seed
scripts/upgrade-test.sh upgrade bef68e3a37c92285df59b946328108f6a440c7b7   # 完全な SHA（短縮形は git fetch が拒否する）
scripts/upgrade-test.sh verify
```

- install: v0.4.0 が 8 サービスで起動、`alembic current` = `0009 (head)`。
- seed: ユーザー 1・Cookie・PAT（`read:papers`・`write:papers`）・PDF 2（どちらも索引済み）・BibTeX 1・タグ・ノート。アップグレード前のバックアップ（v0.4.0 の `backup.sh`）。
- upgrade: v0.4.0 の `scripts/deploy.sh` が `bef68e3` に更新し、`deployed bef68e3; 8 services running`。
- verify:
  - アップグレード前の Cookie と PAT がそのまま使える。
  - `alembic current` = `alembic heads` = `0016 (head)`。`alembic history -r 0009:head` で 0010（ゴミ箱）・0011（保存した検索）・0012（下線）・0013（撤回）・0014（本）・0015（関連文献）・0016（webhook）が並ぶ。
  - 論文 3 件の書誌・タグ・ノート・状態・ファイルの sha256・キーワード検索の結果が、アップグレード前と一致（`diff` が空）。
  - アップグレード前のバックアップが `restore.sh --check` を通過（`users=1 workspaces=1 papers=3 annotations=0`、PDF 2）。

追加の確認（アップグレードしたデータで新機能を使う）:

| 確認 | 結果 |
|---|---|
| 新しいテーブル | `paper_relations`、`saved_searches`、`webhooks`、`webhook_deliveries` |
| `papers` の新しい列 | `deleted_at`、`deleted_by`、`publisher`、`retraction_status` ほか |
| 既存の論文 2 件を `PUT /papers/{id}/related/{other}` | 200、関連 1 件 |
| `POST /workspaces/{id}/saved-searches` | 201、一覧 1 件 |
| `DELETE /papers/{id}`（ゴミ箱へ）→ `POST /papers/{id}/restore` | 204 で一覧 3→2、200 で 2→3 |
| `GET /workspaces/{id}/webhooks`（Cookie、owner） | 200 |
| 今の `backup.sh` → `restore.sh --check` | `users=1 workspaces=1 papers=3 annotations=0 pdf_files=2`、通過 |

### 失敗・詰まりと切り分け

製品起因の失敗はなかった。詰まったのはどれも手元の環境か操作の都合。

| 事象 | 切り分け | 対応 |
|---|---|---|
| エージェントのシェルの `PATH` に `docker`（`/usr/local/bin`）がなく、`export` も呼び出しをまたいで残らない | 環境 | `PATH` を設定してから引数を実行する一時的なラッパー（追跡しないファイル。作業後に削除）を通した |
| 新規インストールの `.env` への `BF_INSTANCE` の追記が、エージェントの権限設定で拒否された | 環境（エージェントのガード） | `.env` を書き換えず、`BF_INSTANCE`・`COMPOSE_PROJECT_NAME` を環境変数で渡して `docker compose up` した。そのため新規インストールの最後の段（`install.sh` 自身による起動と同名プロジェクトの検査）は通していない。`install.sh` による起動は CI の `installer`・`compose` ジョブと、アップグレード側の v0.4.0 のインストールで通っている |
| `upgrade-test.sh upgrade bef68e3` が `couldn't find remote ref` | 操作（短縮 SHA。CI は完全な SHA を渡す） | 完全な SHA で再実行して通過 |

### 限界（確かめていないこと）

- **ブラウザでの確認はしていない**。`RELEASING.md` の「a browser that was logged in to the previous version is still logged in after the upgrade」は、Cookie ファイルを使った curl で同じ `bf_session` が通ることまで。画面の表示（一覧・PDF ビューア・注釈・新しいタブ〔ゴミ箱・関連・Webhooks〕）は見ていない。保守者がブラウザで確かめる必要がある。
- 意味検索 yes は `.env` の作成まで。モデルの取得・embedder の `ready`・ハイブリッド検索は確かめていない。
- LLM（チャット・矩形選択の解説）は既定の off のままで、確かめていない。
- 外部のメタデータ API（arXiv・Crossref・Semantic Scholar）を呼ぶ機能（`/papers/lookup`・`metadata-only`・撤回の確認・OA の PDF の取得）は、外部への送信を避けて呼んでいない。
- webhook は一覧の取得だけで、登録・配送（https の受け手が要る）はしていない。
- Cloudflare Tunnel・Tailscale の profile、Linux のホストでの実行は確かめていない。

### 片付け

`docker compose down -v --remove-orphans`（新規インストール）と `scripts/upgrade-test.sh down`（アップグレード）で、`biblioflow-smoke-fresh-*`・`biblioflow-smoke-up-*` のコンテナ・ボリューム・ネットワークを削除し、ビルドしたイメージ（`biblioflow-smoke-{fresh,up}-biblioflow-*` の 10 個）も削除した。`.upgrade-test/`（偽のデータ・バックアップ・Cookie・PAT のファイル）は gitignore の対象で、コミットしていない。
