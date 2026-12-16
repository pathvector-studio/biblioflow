# リリース前のスモーク確認の記録

`RELEASING.md` の「2. Checklist before tagging」のうち、**Fresh install** と **Upgrade** を一時インスタンスで手で確かめた記録。新しい確認は日付の節を上に足す。開発環境・本番のインスタンスには触れず、`BF_INSTANCE`・`COMPOSE_PROJECT_NAME`・ポート・ボリュームを分けた一時インスタンスだけを使い、終わったら片付ける。ホスト名・ホームのパス・秘密の値は書かない（パスはチェックアウトからの相対で書く）。

## 2026-12-16: v0.5.0（MINOR）判定前の最終点検（読み取りのみ）

- 対象: `main` = `78fef8c`（#177〜#181・#183〜#185 まで。#182 はオープンのままで未マージ）。リリース PR はまだないので、`RELEASING.md` の「On the merged release commit」の点検は、**リリース PR のマージ後のコミットでもう一度行う**前提の事前点検。
- やったこと: GitHub の CI・code scanning・Dependabot の状態を `gh` で読み、手元で `scripts/version.py check` を実行し、`CHANGELOG.md` と `git` の履歴・タグを読んだ。一時インスタンスの起動・ブラウザ・本番・タグ・リリース・デプロイには触れていない。
- 凡例: ✅ 充足 ／ ❌ 未充足 ／ ⏳ かおるの判断待ち ／ 🔁 リリースコミットで再確認

### チェックリスト（`RELEASING.md` の 2 と条件付きリリースの前提）

| # | 項目 | 確かめた方法 | 結果 |
|---|---|---|---|
| 1 | private-info | `78fef8c` の push の CI `private-info` ジョブ | ✅ success 🔁 |
| 2 | CI 全 pass | `78fef8c` の push: CI（zizmor・compose・extension・mcp・version・private-info・frontend・installer・backend・upgrade）、API compatibility、Audit（licenses を含む 4 ジョブ）、CodeQL（actions・JS/TS・python）、Image scan（own 3・pinned 4・`pinned-all`） | ✅ すべて success（下の「CI の結果」） 🔁 |
| 3 | CodeQL の open high/critical | `code-scanning/alerts?state=open&tool_name=CodeQL` | ✅ 0 件（open の CodeQL アラート自体が 0） |
| 4 | 自前イメージ（api・frontend・gateway）の open high/critical | `code-scanning/alerts?state=open&severity=high` / `critical` をカテゴリ別に集計 | ✅ 0 件（`image-backend` は medium 10・low 2・note 2、`image-gateway` は medium 6・note 7、`image-frontend` は open なし） |
| 5 | 他者のイメージ（compose に固定）の high/critical | 同上 | ⏳ 報告のみ（ゲートではない）。下の「code scanning の残り」 |
| 6 | Dependabot | オープン PR（`author:app/dependabot`）、`dependabot/alerts?state=open` | ✅ オープン PR 0・open アラート 0 |
| 7 | `VERSION` と `scripts/version.py check` | `cat VERSION`、`python3 scripts/version.py check` | ✅ `0.4.0`、check は出力なしで終了コード 0（全コピーが一致）。0.5.0 への変更はリリース PR で `scripts/version.py set 0.5.0`（本 PR では変えていない） |
| 8 | 新規インストール | 手動: 2026-12-15 の節（`bef68e3`）。自動: `78fef8c` の CI `installer`・`compose` | ✅ 自動は success。手動は `bef68e3` 以降の製品の差分が `backend/Dockerfile`（pip の除去 #175）と `services/{epubs,snapshots,webhooks}.py` の小さな修正（#171・#185）だけで、マイグレーション・`install.sh`・frontend・compose・Caddyfile の変更なし 🔁 |
| 9 | アップグレード | 手動: 2026-12-15 の節（v0.4.0 → `bef68e3`）。自動: `78fef8c` の CI `upgrade`（v0.4.0 → `78fef8c`） | ✅ CI の `upgrade` は success。手動は v0.4.0 → `bef68e3`（ブラウザは 11） 🔁 |
| 10 | 復元のチェック（`restore.sh --check`） | CI の `compose`・`upgrade` ジョブ、2026-12-15 の節、#184 のリハーサル | ✅（下の「復元」も参照） |
| 11 | 手動のブラウザ確認（前の版でログインしたブラウザがアップグレード後もログインしたままか、新しいタブの表示） | — | ❌ 未実施（2026-12-15 の節・#184 とも API だけ） |
| 12 | API の変更と CHANGELOG の `### Breaking` | `api-compat.yml` の `78fef8c` の実行ログ、`git cat-file -e v0.4.0:docs/api/openapi.json` | ⏳ 自動の比較は**働いていない**（下の「#139」） |
| 13 | CHANGELOG `[Unreleased]` が #182〜#185 を含むか | `CHANGELOG.md` を読んだ | ✅ #183（webhook の受け手の例、Fixed）・#184（復元リハーサル、Changed）・#185（EPUB / スナップショットの境界テスト、Changed）は載っている。#182 は未マージ（オープン）なので載っていないのが正しい。#182 は自分の PR の中で `[Unreleased]` に 1 行足している |
| 14 | リリースノートとして読めるか | `[Unreleased]` を通読 | ⏳ Added 22・Changed 16・Fixed 6・Security 4・Upgrade notes 5 行。Changed の多くは文書・テストだけの記録（「documentation only」）で、利用者向けのリリースノートとしては長い。整理するかはリリース PR でかおるが決める |

### CI の結果（`78fef8c` の push）

- CI（run `49691068645`）: 全ジョブ success（zizmor・compose・extension・mcp・version・private-info・frontend・installer・backend・**upgrade**〔v0.4.0 → `78fef8c`、`restore.sh --check` を含む〕）。
- API compatibility・Audit・CodeQL・Image scan: すべて success。
- 1 つ前のコミット `8dc587b`（#185）の push の実行は、`78fef8c` の push で取り消された（`cancelled`。concurrency の想定どおり）。その前の `975850b`（#183）は全ワークフロー success。

### #139（ゴミ箱のソフトデリート）を Breaking に書くか — 未決定

- **決めていない。かおるの判断待ち**（`STATUS.md`・`LOOP.md` にも判断待ちとして載っている）。
- 事実: `DELETE /api/v1/papers/{id}` は v0.4.0 も今も `204`・`write:papers` で、パス・メソッド・状態コード・スコープは同じ（`backend/app/api/v1/papers.py`）。変わったのは意味で、v0.4.0 では論文・PDF・注釈が消えたが、今はゴミ箱に入るだけ（`deleted_at`）。完全削除は `DELETE /papers/{id}/permanent` か `DELETE /papers/trash`。
- 既存のスクリプトから見える違い: (1) 削除しても識別子と citekey が予約されたままなので、**削除してから同じ識別子を足し直すと 409 `paper_in_trash`**（v0.4.0 では通った）。(2) 削除してもディスクの PDF とバックアップの件数（`MANIFEST` の `papers`）が減らない。
- 自動の検査は判断の材料にならない: `api-compat.yml` は `VERSION` と同じタグ（今は `v0.4.0`）を除いて前のタグを選ぶので、main では `v0.3.0` と比べようとし、`v0.3.0 has no docs/api/openapi.json … comparison skipped` で終わっている。リリース PR で `VERSION` を 0.5.0 にすると比較の相手は `v0.4.0` になるが、`v0.4.0` にもスナップショットがない（`scripts/openapi.py` 自体が v0.4.0 にない）ので、**v0.5.0 では比較が行われない**。また意味の変更は OpenAPI の差分には出ない。
- 選択肢（決めるのはかおる）: (A) `### Breaking` に 1 行足し、Upgrade notes に「削除はゴミ箱へ。完全に消すには `/permanent`」と書く（0.x なので版は MINOR のまま）。(B) 追加機能（Added の Trash の行）の説明で足りるとして Breaking にしない。
- **次の一手**: かおるが A / B を決める。A ならリリース PR の前に CHANGELOG だけの PR を出す（`breaking-api` ラベルは OpenAPI の比較が走らないので要らない）。

### 復元: #184 のリハーサルと本番の復元の違い

- #184（`specs/prod-restore-runbook.md` 7 章）は、`BF_INSTANCE` を分けた**一時インスタンスと偽データ**で `restore.sh --check` → `--yes` を通したリハーサル。本番データでの `--yes` ではないので、v1.0 の基準 5-2 は**未充足のまま**（`specs/v1-remaining.md` 5-2）。
- v0.5.0（MINOR）のリリース条件としての「復元チェック」は `restore.sh --check`（CI の `compose`・`upgrade` ジョブと 2026-12-15 の節）で満たす。本番での `--yes` は v0.5.0 のリリース条件ではない。
- リハーサルで分かった注意（同じマシンに一時インスタンスを置くとき `biblioflow-gateway:local` のイメージを共有する）は、新規インストールやアップグレードの手動確認を再実施するときにも当てはまる。

### code scanning の残り（他者のイメージ、ゲートではない）

- 今のカテゴリ（最新の解析が `78fef8c`）: `image-pgvector-pgvector` に high 8（glibc 系 `libc6` ほか、CVE-2026-84243・CVE-2026-136270）、`image-cloudflare-cloudflared`（`2026.12.0`）に high 11（`libc6`・`libssl3t64`）。`image-tailscale-tailscale`（`v1.106.5`）・`image-valkey-valkey` は high 0。Dependabot から新しいタグの PR は出ていない。cloudflared・tailscale は profile を選んだときだけ起動する。
- 古いカテゴリ（タグ入りの名前。最新の解析が `2f74965` で止まっていて、もう更新されない）: `image-caddy-2.11.9-alpine`（high 23・critical 1）、`image-cloudflare-cloudflared-2026.10.7`（high 14）、`image-tailscale-tailscale-v1.106.4`（high 21・critical 1）、`image-tailscale-tailscale-v1.104.4`（high 2）。カテゴリ名からタグを外した変更（CHANGELOG の Security）より前の解析の残りで、自動では閉じない。`RELEASING.md` の `gh api …severity=high` / `critical` をそのまま実行するとこれらが出るので、点検のたびに読み分けが要る。
- **次の一手**: かおるが古いカテゴリのアラートを dismiss するか、古い解析を削除するかを決める（どちらも GitHub 側の状態を変えるので、エージェントはしていない）。pgvector・cloudflared は新しいタグが出たら Dependabot の PR で取り込む。

### 未充足と次の一手（まとめ）

| 項目 | 次の一手 | 誰が |
|---|---|---|
| 手動のブラウザ確認（11） | v0.4.0 でログインしたブラウザを用意し、一時インスタンスを `scripts/upgrade-test.sh` の手順でリリースコミットに上げ、ログインが続くこと・一覧・PDF ビューア・注釈・ゴミ箱・関連・Webhooks のタブを見る | かおる（ブラウザの操作）。一時インスタンスの準備はエージェントでも可 |
| #139 の Breaking（12） | 上の A / B を決める | かおる |
| リリースノートの長さ（14） | Changed の文書・テストだけの行をまとめるか決める | かおる（整理はリリース PR で） |
| 古いカテゴリのアラート（5） | dismiss か解析の削除かを決める | かおる |
| #182 | マージするかを決める（マージすると CHANGELOG に 1 行増える） | かおる |
| リリースコミットでの再確認（🔁） | リリース PR のマージ後、`RELEASING.md` の 2 を上から通す（CI 全 pass・code scanning・`version.py check --tag` はタグの push で） | リリースを準備するセッション |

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
