# 本番データでの復元手順書（v1.0 基準 5-2）

> 作成: 2026-12-15。v1.0 リリース基準 5-2（`RELEASING.md` の「Proven in use」および `specs/v1-remaining.md` の 5-2）で求める「本番データでの `scripts/restore.sh --yes` による復元確認」を実施するための手順書。
> 1 回の作業で通すための順番・証跡（`scripts/fingerprint.sh` による復元前後の完全一致）・一時インスタンスでの自動ドリル（`scripts/restore-drill.sh`）は `specs/v1-restore-drill.md`（2026-12-30）にまとめた。本書はその詳細（各段階の中身・失敗時の戻し方・記録テンプレート）。
> 本番環境の実操作は保守者が行う。ホスト名・本番パス・秘密値・個人情報は本書にも実施記録にも書かない。

## 対象と前提
- 目的: 本番インスタンスの最新バックアップから `scripts/restore.sh --yes` で実際に復元し、DB・ファイル・認証・検索が元どおり動くことを確かめ、記録を残す。
- 対象スクリプト:
  - `scripts/backup.sh`（PostgreSQL の `pg_dump -Fc`、`./data/library` の `rsync --link-dest`、件数入りの `MANIFEST` を作成）
  - `scripts/restore.sh --check <snapshot>`（一時 DB `biblioflow_restore_check` への復元・`MANIFEST` 照合・PDF / EPUB / Web スナップショットの整合性確認。稼働中のデータには触れない）
  - `scripts/restore.sh --yes <snapshot>`（最初に `--check` と同じ検査を行い、失敗したら何も変えずに止まる。通れば直前に自動で `scripts/backup.sh` を実行し、`biblioflow-api` と `biblioflow-worker` を止めて DB と `./data/library` を置き換え、両サービスを再起動する）
- **同一バージョンの前提**: この手順は「現在稼働中のイメージと同じマイグレーション版で取ったバックアップ」を戻す場合を想定している。マイグレーションをまたぐ古い版のバックアップを戻す場合は、そのまま `restore.sh --yes` を実行せず、`RELEASING.md` の **Rolling back**（先に該当タグへ切り替えて `docker compose build` → `docker compose up -d --no-start` → `scripts/restore.sh --yes <backup>` → `docker compose up -d --wait`）に従うこと。

---

## 1. 実行前の確認

作業を始める前に、本番クローン（リポジトリルート）で以下を確かめる。

1. **実施時間帯と利用者への周知**:
   - 復元中は `biblioflow-api` と `biblioflow-worker` が止まるため、API・ブラウザ画面が一時的に利用できなくなる（目安は「3. 止まる時間の目安」）。
   - 他の利用者がいる場合は、書き込み（論文アップロード・編集・注釈）が起きない時間帯を選ぶ。
2. **稼働状態とバージョン・マイグレーションの確認**:
   ```bash
   git describe --tags --always --dirty
   docker compose ps
   docker compose exec -T biblioflow-api alembic current
   ```
   - `biblioflow-db`・`biblioflow-redis`・`biblioflow-api`・`biblioflow-worker`・`biblioflow-frontend`・`biblioflow-gateway`（有効にしているプロファイルがあればそれらも含む）が稼働中（healthy / running）であること。
   - `alembic current` が `(head)` であること。
3. **空き容量とバックアップ先（`BACKUP_DIR`）の確認**:
   - `restore.sh --yes` は復元前に自動で `scripts/backup.sh` をもう 1 回実行する。手順全体でスナップショットが 2 つ増えるため、`BACKUP_DIR`（既定 `./backups`）に十分な空き容量があること（変更のないファイルはハードリンクで共有されるが、`db.dump` と一時ディレクトリ分の空きが要る）。
   - `BACKUP_DIR` と `BACKUP_KEEP`（既定 `14`）を確認する。もし既存スナップショットがすでに `BACKUP_KEEP` 世代に達していて、**最古のスナップショット**を復元対象に選ぶと、`restore.sh --yes` が直前に実行する `scripts/backup.sh` のローテーションでその復元対象が削除される恐れがある。本手順のように直前に新規取得したスナップショットを戻す場合は影響しないが、古いスナップショットを戻す場合は `BACKUP_KEEP` を十分に大きくするか別ディレクトリへ退避しておく。
4. **事前確認用の情報**:
   - `.env` は `scripts/backup.sh` の対象外。別の安全な場所に控えがあることを確かめておく（中身を画面やログに出さない）。
   - 復元後の確認に使うもの: ブラウザでログインできるアカウント、既存の `read:papers` 付き PAT（環境変数やファイルから渡す。コマンド履歴やログに残さない）、キーワード検索で必ずヒットする既知の語と PDF 付き論文 1〜2 件。

---

## 2. 実行コマンドの順（`backup` → `restore --check` → `restore --yes`）

以下は本番クローンのルートディレクトリで順番に実行する。`BACKUP_DIR` を既定（`./backups`）以外で運用している場合は、各コマンドで同じ `BACKUP_DIR` を指定する。

### ステップ 1: 復元元スナップショットを取得する（`scripts/backup.sh`）

```bash
# BACKUP_DIR を変えている場合は先頭に BACKUP_DIR=<バックアップ先> を付ける
scripts/backup.sh
```

- 出力の最後に出る ` ✓ snapshot <SNAPSHOT_DIR>` のパスを控える。
- `MANIFEST` の内容を確認し、復元前の件数として控える（時刻と件数だけで、個人情報やパスは含まれない）：
  ```bash
  cat "<SNAPSHOT_DIR>/MANIFEST"
  ```
  記録される項目: `created`, `users`, `workspaces`, `papers`, `annotations`, `pdf_files`, `epub_files`, `snapshot_files`。

### ステップ 2: 復元可能性を検証する（`scripts/restore.sh --check`）

```bash
scripts/restore.sh --check "<SNAPSHOT_DIR>"
```

- 一時 DB `biblioflow_restore_check` への `pg_restore`、`MANIFEST` との行数照合、DB が参照する全 PDF の存在確認、EPUB・Web スナップショット添付ファイル（本体と `.meta.json` の対および件数）の検査が行われる。稼働中のデータには触れない。
- スナップショットの `alembic_version` がこのチェックアウトのマイグレーションの head と一致するかも報告する（一致すれば ` ✓ snapshot schema revision matches checkout (<rev>)`）。一致しない・読めない場合は ` ! ` で始まる警告と ` ✓ snapshot <SNAPSHOT_DIR> is intact, but ...` で終わり、終了コードは `0` のまま（古いリリースのスナップショットとしては健全なため）。この場合、このチェックアウトからの `--yes` は拒否されるので、スナップショットを作ったリリースで復元してから `scripts/deploy.sh` で上げる。
- 最後に ` ✓ snapshot <SNAPSHOT_DIR> is restorable` が出て終了コード `0` であることを確認する。**ここで失敗したら先へ進まない。**

### ステップ 3: 実際に復元する（`scripts/restore.sh --yes`）

```bash
# BACKUP_DIR を変えている場合は同じ BACKUP_DIR を付ける（直前バックアップの保存先になる）
scripts/restore.sh --yes "<SNAPSHOT_DIR>"
```

スクリプト内部の実行順:
1. `scripts/backup.sh` を自動で実行し、復元直前の状態を別スナップショットとして保存する。
   - **出力の ` ✓ snapshot <PRE_RESTORE_BACKUP>` を必ず控えておく**（失敗時の戻し先になる）。
2. `docker compose stop biblioflow-api biblioflow-worker` で API とワーカーを停止する。
3. `pg_restore --clean --if-exists --no-owner --single-transaction --exit-on-error` で DB を単一トランザクション復元する。
4. `rsync -a --delete --exclude '.incoming/'` で `./data/library/` をスナップショットの内容へ同期する。
5. `docker compose start biblioflow-api biblioflow-worker` で API とワーカーを再起動し、` ✓ API and worker started; restored <SNAPSHOT_DIR>` を出して終了する。

### ステップ 4: サービスの復帰を待つ

API コンテナは起動直後に Alembic の確認と uvicorn の起動を行うため、数秒〜20 秒ほど待ってから復帰を確認する（`<FRONTEND_PORT>` は `.env` の設定値、既定 `3000`）：

```bash
docker compose ps
curl -fsS "http://127.0.0.1:<FRONTEND_PORT>/api/v1/readyz"
```

---

## 3. 止まる時間の目安

- **止まるサービス**: `biblioflow-api` と `biblioflow-worker` の 2 つだけ。
  - `biblioflow-db`・`biblioflow-redis`・`biblioflow-frontend`・`biblioflow-gateway`（および有効な場合は `biblioflow-embedder`・`biblioflow-model-init`・`biblioflow-cloudflared`・`biblioflow-tailscale`）は起動したままになる。
  - ただし API が止まっている間、ゲートウェイ経由の API 応答や画面の読み込み・ログインは一時的にエラー（502 等）になる。
- **停止時間の目安**:
  - 停止区間は `docker compose stop` から `docker compose start`＋`/api/v1/readyz` が 200 を返すまで。
  - 直前に取ったスナップショットをそのまま戻す場合（`rsync` の差分がほぼない状態）、小〜中規模（論文数百〜数千本、ローカルディスク上のスナップショット）で **おおむね 30 秒〜2 分程度**。
    - `pg_restore`: 数秒〜十数秒
    - `rsync -a --delete`: 差分がなければ数秒（ライブラリが大容量・NAS 越し・古いスナップショットで差分が多い場合は数分かかることがある）
    - API / worker の停止・再起動と `readyz` 復帰: 約 10〜30 秒
- **非同期の再生成（停止には含まれない）**:
  - 自動エクスポート（`data/exports/`）を使っている場合、`scripts/backup.sh` の対象外のため、復元後はワーカーの `auto_export_sync` が 1 分以内に DB から再生成する。
  - Valkey（`biblioflow-redis`）もバックアップ対象外だが、レートリミット・ログアウト済みセッションの denylist・ジョブキューのみなので、通常はそのまま継続できる。

---

## 4. 復元後に確かめる項目

`readyz` が 200 を返したら、以下を順に確認する。

### 4.1 件数（DB とファイルの一致）

DB の行数と `./data/library` のファイル数が、ステップ 1 で控えた `<SNAPSHOT_DIR>/MANIFEST` と一致することを確認する：

```bash
docker compose exec -T biblioflow-db sh -c \
  'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -F= -c "
     select '\''users'\'', count(*) from users union all
     select '\''workspaces'\'', count(*) from workspaces union all
     select '\''papers'\'', count(*) from papers union all
     select '\''annotations'\'', count(*) from annotations"'
```

```bash
find ./data/library -type f -name '*.pdf' | wc -l
```

EPUB や Web スナップショットを使っている場合は、それぞれの件数も `MANIFEST` の `epub_files` / `snapshot_files` と照合する：

```bash
# ディレクトリが存在する場合のみ
find ./data/library/epubs -mindepth 2 -maxdepth 2 -type f -name '*.epub' | wc -l
find ./data/library/snapshots -mindepth 2 -maxdepth 2 -type f -name '*.html' | wc -l
```

あわせてマイグレーション状態も確認する：

```bash
docker compose exec -T biblioflow-api alembic current
```

### 4.2 ブラウザでのログイン

- 通常の公開経路（ゲートウェイ経由）からブラウザでアクセスし、ログインしてライブラリ一覧が表示されることを確認する。
- 可能であれば、一度ログアウトしてから再ログインできることも確認する。

### 4.3 PAT（Personal Access Token）

- 既存の `read:papers` 付き PAT で `GET /api/v1/papers/light?limit=5` が HTTP 200 を返し、論文一覧の JSON が返ることを確認する。
- トークンはコマンド引数へ直書きせず、ヘッダーファイル（mode 600）等で渡す。Cloudflare Access を使っている環境では、普段どおり Access のサービストークンヘッダーも併せて渡す：
  ```bash
  # pat.header の中身は "Authorization: Bearer <PAT>"（作業後に削除するか安全な場所に保管）
  curl -fsS -H @pat.header "http://127.0.0.1:<FRONTEND_PORT>/api/v1/papers/light?limit=5" | jq 'length'
  ```

### 4.4 PDF 表示・注釈・ノート

- ライブラリから PDF 付き論文を複数（例: 最近追加したものと古いもの）開き、以下を確認する：
  - PDF ビューアでページが正しく描画されること。
  - 既存のハイライト・下線・手書き・矩形注釈・Markdown ノートが残っていること。
- EPUB や Web スナップショットを使っている場合は、1 件開いて表示またはダウンロードできることを確認する。

### 4.5 検索

- 画面の検索欄または API で、既知の論文に含まれる語をキーワード検索し、期待どおりヒットすることを確認する：
  ```bash
  curl -fsS -H @pat.header "http://127.0.0.1:<FRONTEND_PORT>/api/v1/search?q=<既知の語>&mode=keyword" | jq 'length'
  ```
- セマンティック検索を有効にしている環境では、`/api/v1/search/status` で `model_state` が `ready`（または想定の状態）であり、ハイブリッド検索も返ることを確認する。

---

## 5. 失敗したときの戻し方

失敗した段階に応じて対処する。

### A. `scripts/restore.sh --check` で失敗したとき
- 稼働中の DB・`./data/library` には一切触れていない。
- そのまま中断し、エラーメッセージ（`MANIFEST` の件数不一致、欠損ファイル、`pg_restore` エラー等）を確認する。`--yes` は実行しない（実行しても、`--yes` は最初に同じ検査をして `snapshot failed the restore check; live data was not touched` で止まる）。

### B. `scripts/restore.sh --yes` の「直前バックアップ（`scripts/backup.sh`）」で失敗したとき
- サービス停止も DB・ファイルの変更も起きていない。
- 原因（ディスク容量不足、`BACKUP_DIR` の書き込み権限、`biblioflow-db` の状態など）を解消してからやり直す。

### C. `pg_restore` の途中で失敗したとき
- `restore.sh --yes` は `pg_restore --single-transaction --exit-on-error` を使うため、途中でエラーになると DB の変更はロールバックされ、`rsync` も実行されない。
- スクリプト終了時の `trap` により `biblioflow-api` と `biblioflow-worker` が自動で再起動される。
- `docker compose ps` と `/api/v1/readyz` でサービスが元どおり動いていることを確かめ、ログで失敗原因を調べる。

### D. `rsync` 中に失敗した、または復元後にデータ異常・起動不良が見つかったとき
`restore.sh --yes` がステップ 3 の冒頭で自動取得した直前バックアップ（`<PRE_RESTORE_BACKUP>`）から元に戻す：

```bash
# 1. 直前バックアップが健全であることを先に確認
scripts/restore.sh --check "<PRE_RESTORE_BACKUP>"

# 2. 直前バックアップで置き戻す（BACKUP_DIR を変えている場合は同じ値を指定）
scripts/restore.sh --yes "<PRE_RESTORE_BACKUP>"

# 3. 復帰を確認
docker compose up -d --wait
curl -fsS "http://127.0.0.1:<FRONTEND_PORT>/api/v1/readyz"
```

- 起動しないサービスがある場合は `docker compose logs --tail=100 biblioflow-api biblioflow-worker` で原因を確認する。

### E. マイグレーションをまたぐ別バージョンのバックアップを戻す（または誤って戻そうとした）とき
`RELEASING.md` の **Rolling back** に従い、先にコードとイメージをバックアップ取得時のタグへ戻してから復元する（新しいイメージのままだと再起動時に新しいマイグレーションが再適用されるか `Can't locate revision` で起動できない）：

```bash
git checkout --detach <バックアップ取得時のタグまたはコミット>
docker compose build
docker compose up -d --no-start
scripts/restore.sh --yes "<SNAPSHOT_DIR>"
docker compose up -d --wait
```

---

## 6. 実施記録のテンプレート（個人情報なし）

本番での実施後、以下のテンプレートに結果を記入し、`STATUS.md`（親セッション経由）へ転記する。
**ホスト名・IP アドレス・本番ディレクトリの実パス・メールアドレス・ユーザー名・論文タイトル・トークン類は一切書かないこと。**

```markdown
### v1.0 基準 5-2: 本番データでの復元確認
- **実施日時**: YYYY-MM-DD HH:MM UTC（または JST）
- **対象バージョン**: vX.Y.Z（commit: `<短縮SHA>`, alembic: `<revision> (head)`）
- **復元元スナップショット**: 直前取得スナップショット（タイムスタンプ: `YYYYMMDDTHHMMSSZ`、`--check` 通過）
- **停止時間**: 約 X 分 YY 秒（`restore.sh --yes` 開始の停止〜`/api/v1/readyz` 200 復帰）
- **件数照合（復元前 MANIFEST → 復元後）**:
  - users: N → N
  - workspaces: N → N
  - papers: N → N
  - annotations: N → N
  - pdf_files: N → N
  - epub_files: N → N
  - snapshot_files: N → N
- **復元後の確認**:
  - [ ] `docker compose ps` 全サービス healthy / running、`/api/v1/readyz` 200
  - [ ] `alembic current` が `(head)`
  - [ ] ブラウザでのログイン・ライブラリ表示
  - [ ] 既存 PAT での `GET /api/v1/papers/light`（200）
  - [ ] PDF 表示・既存注釈・ノートの確認（複数件）
  - [ ] キーワード検索（および有効ならハイブリッド検索）
- **発生した問題・所見**: なし（あれば個人情報・ホスト名・パスを除いて記載）
```

---

## 7. 一時インスタンスでのリハーサル記録（本番の実施記録ではない）

> **これは本番データでの実施記録ではない。** 本番の前に、同じマシンに `BF_INSTANCE`・`COMPOSE_PROJECT_NAME`・`FRONTEND_PORT` を分けた一時インスタンスを立て、偽データで本書の手順を通したリハーサルの記録。v1.0 基準 5-2 の本番実施記録は、6 章のテンプレートで別に残す。

### 7.1 2026-12-16 リハーサル
- **対象**: 一時インスタンス（alembic `0016 (head)`）。偽データ: ユーザー 2・ワークスペース 3・論文 4（うち PDF 3）・タグ 3・注釈 4・ノート 2・PAT。
- **進め方**: 前回のリハーサルのパスワード・PAT・Cookie が残っていなかったため、**既存のスナップショットではなく、新しく取ったスナップショットを戻した**。
  1. 偽ユーザー 2 人のパスワードを既知の値に設定し直し、両者でログインして Cookie を保存、`read:papers` の PAT を 1 本発行してから `scripts/backup.sh` でスナップショットを取った。
  2. 基準値を控えた（各テーブルの件数、ユーザー・論文・注釈・PAT の行のハッシュ、タグの対応、ノートのハッシュ、`data/library` の全ファイルの sha256、`/papers/light` の応答、2 人分のキーワード検索の結果）。
  3. データを意図的に壊した: 論文 1 件の完全削除（ゴミ箱 → `/permanent`。PDF・注釈 2・タグの対応も消える）、別の PDF の末尾にバイトを追記、書誌ファイルの取り込みで論文を 1 件追加、ユーザーを 1 人追加、`data/library` に迷子ファイル 2 つ（PDF と txt）。
  4. 保守者が `scripts/restore.sh --check` → `--yes` を実行した（どちらも終了コード 0。`--yes` が直前に自動で取ったスナップショットには壊した状態が入っている）。
- **件数照合（MANIFEST → 復元後）**: users 2 → 2、workspaces 3 → 3、papers 4 → 4、annotations 4 → 4、pdf_files 3 → 3、epub_files 0 → 0、snapshot_files 0 → 0。
- **復元後の確認**（すべて基準値と一致）:
  - [x] API・worker が healthy、`/api/v1/readyz` 200、`alembic current` が `(head)`
  - [x] DB の基準値（件数・行のハッシュ・タグ・ノート・PAT）と `data/library` の全ファイルの sha256 が復元前と完全に一致。完全削除した論文・PDF・注釈が戻り、追記した PDF が元のバイト列に戻り、追加した論文・ユーザー・迷子ファイルが消えた
  - [x] 復元前に取った Cookie（2 人とも）で `/auth/me` 200
  - [x] PAT で `/papers/light` 200（応答が復元前と同一）、PDF 3 件を `/papers/{id}/file` で取得して sha256 が一致
  - [x] 注釈・ノート・タグを API で確認、キーワード検索の結果が 2 人とも復元前と同一（ワークスペースの分離も保たれている）
  - [x] パスワードでのログイン → ログアウト（ログアウトした Cookie は 401）→ 再ログイン、2 人目のログイン。追加して消えたユーザーはログイン 401
  - [ ] ブラウザでの表示確認（このリハーサルでは API だけで確認した）
- **停止時間**: 計測していない（`--yes` の終了から数十秒以内に readyz 200 と API・worker の healthy を確認した）。

### 7.2 手順書と実際の挙動の違い（リハーサルで分かったこと）
- **`biblioflow-model-init` には healthcheck がない**: `docker compose ps` では `Up` とだけ表示され、`(healthy)` は付かない。1 章の 2 の「healthy / running」は、model-init については running でよい。
- **ゲートウェイのイメージ名が `BF_INSTANCE` に連動しない**: compose の `biblioflow-gateway` は `image: biblioflow-gateway:local` に固定されているので、同じマシンの複数のインスタンスが同じタグを共有する。一時インスタンスで gateway をビルドし直すと、ほかのインスタンスが次に再作成されたときにそのイメージを使う。リハーサル用のインスタンスを立てるときは、同じコミットで作るか、gateway をビルドし直さないように注意する。
- **復元後のログイン・直前バックアップの置き場所・いちばん古いスナップショット**（2026-12-26 に一時インスタンスで確認、`specs/release-smoke.md` の同じ日付の節）: スナップショットにあるユーザーはログインし直さずに使える一方、スナップショットより後のパスワード変更と PAT の失効は取り消され、ログアウトした Cookie はログアウトしたまま。直前バックアップは実行時の `BACKUP_DIR`（`.env` からは読まない。未設定なら `./backups`）に入る。復元元と同じ `BACKUP_DIR` に `BACKUP_KEEP` 個のスナップショットがあると、いちばん古いものを戻そうとしたときに直前バックアップの保持数の処理がそれを消し、復元は失敗する（現在のデータは変わらない）。直すかどうかは保守者の判断（U267-1）。
- **認証情報を控えていない古いスナップショットは、ログインと PAT の確認に使えない**: 前回の値が手元に残っていなかったので、既知のパスワード・PAT・Cookie を用意してから新しいスナップショットを取った（7.1）。本番でも、4.2・4.3 の確認に使うアカウントと PAT は、戻すスナップショットを取る前から存在するものを使う。
