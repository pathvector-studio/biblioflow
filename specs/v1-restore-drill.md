# v1.0 基準 5-2: 本番復元ドリルの実施票（2027 年 2 月、1 回で終える）

> 作成: 2026-12-30。`specs/prod-restore-runbook.md`（手順の詳細・失敗時の戻し方・記録テンプレート）を、**1 回の作業で最後まで通せる順番**に並べ直し、一時インスタンスでの自動ドリル（`scripts/restore-drill.sh`）と、復元の前後でデータが同じだったことを示す証跡（`scripts/fingerprint.sh`）を足したもの。
> 本番での操作は保守者だけが行う。ホスト名・本番ディレクトリの実パス・メールアドレス・トークン・論文タイトルは、本書にも記録にも書かない（以下 `<PROD_DIR>` などのプレースホルダで書く）。

## 0. 全体像と所要時間

| 段階 | 内容 | 目安 | 本番の停止 |
|---|---|---|---|
| A. 前日まで | 一時インスタンスでの自動ドリル（`scripts/restore-drill.sh run`）、確認用アカウント・PAT・空き容量の準備 | 15 分（大半はビルド待ち） | なし |
| B. 直前の安全確認 | 本番の clone・プロジェクト名・稼働状態・マイグレーション・空き容量・保持数 | 10 分 | なし |
| C. 復元 | API / worker 停止（約 10 秒、G.1）→ `backup.sh` → 指紋（前）→ `restore.sh --check` → `restore.sh --yes` → 指紋（後） | 5〜10 分 | **あり**（API / worker） |
| D. 復元後の確認 | 指紋の差分・件数・ブラウザ・PAT・PDF・注釈・検索 | 15〜20 分 | なし |
| E. 記録 | 証跡を記入して `STATUS.md` / `specs/v1-remaining.md` へ | 10 分 | なし |

- **合計: 約 1 時間**（C の停止は、論文数千本・ローカルディスクで数分の見込み。2026-12-30 の一時インスタンスでは `restore.sh --yes` が約 12 秒、そのうち API が応答しなかった時間は約 2〜3 秒。G 章）。
- C では、`restore.sh --yes` が API / worker を止める前に、こちらで先に止める。止めている間はだれも書き込めないので、復元の前後の指紋を「完全一致」で比べられる（runbook の 3 章の手順より停止は数分長いが、証跡が強くなる）。
- ライブラリが大きい（数 GB 以上）・NAS 上にある場合は、`backup.sh` の `rsync` と指紋の sha256 計算に時間がかかる。B で `du -sh data/library` を見て見積もりを直す（目安: sha256 はローカル SSD で 1 GB あたり数秒）。

---

## A. 前日まで（本番に触れない）

1. **一時インスタンスで自動ドリルを通す**（開発機の clone で。本番の clone では実行しない）:
   ```bash
   scripts/restore-drill.sh run            # 既定: 最新のリリースタグ。本番と同じタグを入れる
   scripts/restore-drill.sh down           # 終わったら削除（.restore-drill/ は手で消す）
   ```
   - 本番で動いているタグと同じ版で通すこと（引数でタグを指定できる: `scripts/restore-drill.sh run vX.Y.Z`）。
   - 中身: `install.sh` で別インスタンス（既定 `biblioflow-drill`、ポート 3097。`DRILL_INSTANCE`・`DRILL_PORT`・`DRILL_WORK` で変更）を立て、ユーザー 2 人・共有ワークスペース・PDF 3 本・書誌のみ 1 件・注釈・タグ・ノート・PAT を入れ、そのインスタンス自身の `scripts/backup.sh` でバックアップ → **DB のボリューム・Valkey・`data/library` を消して空で起動し直す** → そのインスタンス自身の `scripts/restore.sh --check` と `--yes` で戻し、全テーブルの行のチェックサム・全ファイルの sha256・両ユーザーの API での見え方・復元前の Cookie と PAT・パスワードでのログイン・キーワード検索が元どおりかを確かめる。結果と所要時間は `.restore-drill/report.md`。
   - 安全装置: インスタンス名が `biblioflow`・`*prod*` のとき、ポートが使用中のとき、同名のコンテナがあるとき、作業ディレクトリが `~/srv` の下のときは何もせずに止まる。`docker compose` は毎回、プロジェクト名がドリルのものかを確かめてから呼ぶ。gateway のイメージは `compose.drill.yml` で別のタグにする（標準の compose は `biblioflow-gateway:local` をインスタンス間で共有するため、ビルドし直すと開発環境・本番が次に作り直されたときに影響する。runbook 7.2）。
   - **失敗したら本番の作業はしない**。原因を直して PR にするのが先。
   - 本番のスナップショットがいま動いている版より古いスキーマのもの（版を上げる前のバックアップ）なら、そのまま `--yes` せず、H 章の `scripts/restore-drill.sh cross <その版>` で手順を通してから、runbook 5 章 E の順（旧版で戻す → `deploy.sh` で上げる）で行う。
2. **確認に使うものを用意する**（runbook 1 章の 4）:
   - ブラウザでログインできる本番のアカウント（パスワードマネージャから）。
   - 既存の `read:papers` 付き PAT を、ヘッダーファイル（mode 600、`Authorization: Bearer ...` の 1 行）として本番の clone の**外**に置く（例: `<EVIDENCE_DIR>/pat.header`）。**これから取るスナップショットより前に作られた PAT** であること。
   - 既知の論文 2〜3 件（最近のもの・古いもの・注釈やノートがあるもの）と、それぞれの本文にだけ出る検索語。記録には書かない。
   - `.env` の控えが安全な場所にあること（`backup.sh` の対象外。中身は表示しない）。
3. **`scripts/fingerprint.sh` を用意する**: 本番の clone の版にまだ入っていなければ、開発機の `main` の clone から本番のディレクトリを引数にして呼ぶ（読み取りだけ。`SELECT` とファイルの読み込みだけ）。
4. 実施日時を決め、ほかの利用者がいれば停止時間（最大 15 分程度と案内）を知らせる。

---

## B. 直前の安全確認（本番の clone で。ここまでは何も変えない）

```bash
cd <PROD_DIR>
EV=<EVIDENCE_DIR>                     # 本番の clone の外、mode 700。証跡はここに置き、リポジトリに入れない
mkdir -p "$EV" && chmod 700 "$EV"
date -u +%FT%TZ | tee "$EV/00-start.txt"

git status --porcelain                # 空であること（deploy.sh と同じ前提）
git describe --tags --always --dirty | tee "$EV/01-version.txt"
docker compose config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])'
                                      # 本番のプロジェクト名（.env の COMPOSE_PROJECT_NAME）であること。
                                      # 開発環境（biblioflow）やドリル（biblioflow-drill）なら中止
docker compose ps                     # 全サービスが healthy / running（model-init は Up のみでもよい）
docker compose exec -T biblioflow-api alembic current | tee "$EV/02-alembic.txt"   # (head) であること
df -h . "${BACKUP_DIR:-./backups}"; du -sh data/library   # バックアップ 2 つ分 + 余裕
ls "${BACKUP_DIR:-./backups}" | grep -c '^2'               # BACKUP_KEEP（既定 14）未満か、新しく取る snapshot を戻すので影響なし
```

- **止める条件**: `git status` が空でない、プロジェクト名が本番のものでない、unhealthy のサービスがある、`alembic current` が `(head)` でない、空き容量が足りない。
- `BACKUP_DIR` を既定以外で使っているなら、以降のコマンドすべてに同じ `BACKUP_DIR=...` を付ける（`restore.sh --yes` の直前バックアップも実行時の環境変数で決まり、`.env` からは読まない。runbook 7.2）。

---

## C. 復元（ここから本番が止まる）

```bash
date -u +%FT%TZ | tee "$EV/10-stop.txt"
docker compose stop biblioflow-api biblioflow-worker     # 書き込みを止める（停止の開始）

scripts/backup.sh 2>&1 | tee "$EV/11-backup.log"
SNAP=<出力最後の ✓ snapshot のパス>
cp "$SNAP/MANIFEST" "$EV/12-manifest.txt"

<DEV_CLONE>/scripts/fingerprint.sh "$PWD" > "$EV/13-fingerprint-before.txt"   # 本番の clone に入っていれば scripts/fingerprint.sh

scripts/restore.sh --check "$SNAP" 2>&1 | tee "$EV/14-check.log"
#   最後が「✓ snapshot ... is restorable」で終了コード 0 でなければ中止 →
#   docker compose start biblioflow-api biblioflow-worker で戻して終わり（何も変わっていない）

date -u +%FT%TZ | tee "$EV/15-yes-start.txt"
scripts/restore.sh --yes "$SNAP" 2>&1 | tee "$EV/16-yes.log"
#   最初に出る「✓ snapshot <PRE_RESTORE_BACKUP>」を控える（失敗時の戻し先）
<DEV_CLONE>/scripts/fingerprint.sh "$PWD" > "$EV/17-fingerprint-after.txt"     # --yes の直後、だれかが使う前に

until curl -fsS -o /dev/null "http://127.0.0.1:<FRONTEND_PORT>/api/v1/readyz"; do sleep 1; done
date -u +%FT%TZ | tee "$EV/18-ready.txt"                  # 停止の終わり
```

- `restore.sh --yes` は最後に API / worker を起動する。指紋（後）はそのすぐ後に取る。一時インスタンスでは起動直後の書き込みはなかった（G 章）。本番で `EMBEDDING_PROVIDER=local` を使っていて、ベクトルのないチャンクが残っていると、worker 起動時の `backfill_embeddings` が `paper_chunks` を書き換えることがある。D-1 で `paper_chunks` だけが違うときはこれを疑う（`papers` やファイルは一致しているはず）。
- `restore.sh` の止め方・中身・止まる時間の内訳は runbook 2・3 章。

---

## D. 復元後の確認

1. **指紋の差分**（最重要の証跡）:
   ```bash
   diff "$EV/13-fingerprint-before.txt" "$EV/17-fingerprint-after.txt" && echo IDENTICAL | tee "$EV/20-diff.txt"
   grep -c '^db|' "$EV/17-fingerprint-after.txt"; grep -c '^lib|' "$EV/17-fingerprint-after.txt"
   ```
   全テーブルの行数とチェックサム、`data/library` の全ファイルのパスと sha256 が一致すること。差分が出たら、出た行のテーブル名・件数だけを控える（ファイル名・行の中身は記録に書かない）。F の表で判断する。
2. **件数と MANIFEST**: runbook 4.1 のコマンド（または `13-fingerprint-before.txt` の `db|users|`・`db|papers|` などの行）が `12-manifest.txt` と一致すること。
3. **稼働状態**: `docker compose ps` が全部 healthy、`alembic current` が `(head)`。
4. **ブラウザ**（runbook 4.2・4.4）: 普段の経路（Cloudflare Access 経由など）でログイン済みのタブを再読み込みしてそのまま使えること（スナップショットにあるセッションは残る）、ログアウト → パスワードで再ログイン、ライブラリの件数、用意した論文 2〜3 件の PDF 表示・注釈・ノート、EPUB / Web スナップショットを使っていれば 1 件。
5. **PAT**（runbook 4.3）: `curl -fsS -H @"$EV/pat.header" "http://127.0.0.1:<FRONTEND_PORT>/api/v1/papers/light?limit=5"` が 200。
6. **検索**（runbook 4.5）: 用意した語でキーワード検索、`/api/v1/search/status`（semantic を使っていれば `model_state` が `ready` に戻ること。embedder は止めていないので変わらないはず）。
7. **MCP・自動エクスポート**（使っていれば）: MCP の `list_papers` が返ること、`data/exports` が 1 分以内に作り直されること。

---

## F. 失敗したときの戻し方（どこで止まったかで決める）

runbook 5 章が正。要点だけ:

| 止まった所 | 本番の状態 | すること |
|---|---|---|
| B の確認 | 何も変えていない | 中止。原因を直して別の日に |
| C の `backup.sh` / 指紋（前）/ `--check` | API / worker を止めただけ | `docker compose start biblioflow-api biblioflow-worker` → readyz。中止して原因を調べる |
| `--yes` の直前バックアップ | 同上（`--yes` はまだ何も変えていない） | 同上 |
| `--yes` の `pg_restore` | トランザクションごと取り消し、API / worker は trap で再起動 | `docker compose ps`・readyz で元どおりか確かめ、ログを読む |
| `--yes` の `rsync` 中、または D で異常 | DB は置き換え済み、ファイルは途中かも | `scripts/restore.sh --check <PRE_RESTORE_BACKUP>` → `--yes <PRE_RESTORE_BACKUP>` → `docker compose up -d --wait`（runbook 5 章 D） |
| D-1 の差分が `paper_chunks` だけ | C の注記のとおり embedding の埋め直しの可能性 | `papers`・ファイル・件数が一致していれば合格扱いにし、所見に書く。ほかのテーブルが違えば調べる |
| 起動しない・`Can't locate revision` | 版の食い違い | runbook 5 章 E と `RELEASING.md` の Rolling back（版を戻してから復元） |

- 戻した後も同じ `EV` に `30-rollback.log` として残し、記録の「所見」に書く。
- 直前に取ったスナップショットを戻すので、成功しても失敗しても、失うデータは最大で「停止してから」の 0 件（C で書き込みを止めているため）。

---

## E. 記録する証跡（v1.0 基準 5-2）

runbook 6 章のテンプレートに、次を足して `STATUS.md`（親セッション経由）と `specs/v1-remaining.md` の 5-2 に書く。**値は件数・時刻・版・ハッシュの一致/不一致だけ**。ファイル名・テーブルの中身・パス・ホスト名は書かない。

```markdown
- **指紋の一致**: テーブル N 個（行数・行のチェックサム）、data/library のファイル M 個（sha256）が復元前後で一致（`scripts/fingerprint.sh`、diff なし）
- **停止時間**: 停止 HH:MM:SS → readyz 200 HH:MM:SS（約 X 分）。うち `restore.sh --yes` は Y 秒
- **事前ドリル**: `scripts/restore-drill.sh run vX.Y.Z` を YYYY-MM-DD に一時インスタンスで実施、合格
- **ブラウザ確認**: ログイン継続・再ログイン・PDF/注釈/ノート N 件・検索（済/未）
```

- `$EV` の中身（指紋のファイル・ログ・`pat.header`）はリポジトリに入れない。`pat.header` は作業後に消す。指紋のファイルは次のバックアップと一緒に保管するか消す。

---

## G. 一時インスタンスでの自動ドリルの結果（本番の記録ではない）

### G.1 2026-12-30（`scripts/restore-drill.sh run`、v0.5.1 = `dd3b614`、macOS arm64・Docker 29.8.2、2 回実施）
- **偽データ**: ユーザー 2（owner・member）、ワークスペース 3（personal 2・共有 1、member は招待を承諾した editor）、論文 4（PDF 3、うち 1 本は member が共有ワークスペースへ、書誌のみ 1）、注釈 3、タグ 2、ノート・状態、PAT 1、索引済みチャンク 3。
- **シナリオ**: バックアップの後に **DB のボリューム・Valkey・`data/library` をすべて消し**、空で起動し直した状態（マイグレーションだけ済んだ空の DB、ユーザー 0、ファイル 0、古い Cookie は 401）から戻した。2026-12-16 のリハーサル（runbook 7 章、一部を壊して戻す）より厳しい、ディスクを失った想定。
- **MANIFEST**: users 2、workspaces 3、papers 4、annotations 3、pdf_files 3、epub_files 0、snapshot_files 0。`restore.sh --check` は通過。
- **結果（2 回とも合格）**:
  - [x] 全 21 テーブルの行数と行のチェックサム（`scripts/fingerprint.sh`）が、バックアップの直後と復元の直後で一致（API / worker の起動直後にも書き込みはなかった）
  - [x] `data/library` の全 4 ファイル（PDF 3 と `.gitkeep`）のパスと sha256 が一致
  - [x] `alembic current` が `0016 (head)`、全サービスが healthy（model-init は Up のみ、embedder は `none`）
  - [x] バックアップより前に取った 2 人の Cookie と PAT がそのまま使えた（`.env` の JWT 鍵は残したため。本番でも `.env` は復元しない）
  - [x] 両ユーザーの API での見え方（論文・項目・タグ・ノート・注釈・配信される PDF の sha256・ワークスペース・キーワード検索・member から personal の論文が見えないこと）が一致
  - [x] パスワードでのログイン → ログアウト（その Cookie は 401）→ member のログイン
  - [x] `--yes` が直前のバックアップ（空の状態）を取っていた（失敗時の戻し先がある）
  - [ ] ブラウザでの表示（API だけで確認）
- **時間**（2 回目。1 回目もほぼ同じ）: `backup.sh` 0.5 秒、`restore.sh --check` 1.1 秒、`restore.sh --yes` 11.8 秒、`--yes` の終了から readyz 200 まで 2.1 秒。ゲートウェイの readyz を 0.25 秒ごとに見ると、**応答しなかったのは 2.4 秒**だけだった。
- **分かったこと（未修正、保守者の判断）**: `--yes` の 11.8 秒のうち約 10 秒は `docker compose stop biblioflow-api` の待ち時間で、その間 API は応答を続けていた。API のイメージの `CMD` が `sh -c "alembic upgrade head && uvicorn ..."` で、`uvicorn` を `exec` していないため、PID 1 の `sh` が SIGTERM を渡さず、compose の猶予 10 秒の後に kill される（一時インスタンスで `stop` を計ると api 10.3 秒、worker 0.4 秒）。データの正しさには影響しない（その間の書き込みも直前のバックアップに入り、その後で置き換えられる）が、停止のたびに 10 秒余分にかかり、終了処理なしで kill される。`exec uvicorn` にすれば直る見込み（別の PR で）。本書の C では先に API / worker を止めるので、この 10 秒は C の最初の `stop` にかかる。

---

## H. 旧版のバックアップから現行版への復元（`scripts/restore-drill.sh cross`）

本番のディスクを失い（または新しいマシンに移し）、手元に**古いリリースで取ったバックアップ**しかないまま、現行版で動かしたい場合のドリル。G 章のドリルは同じ版での往復、`scripts/upgrade-test.sh`・`scripts/verify-upgrade-paths.sh` はデータを残したままのアップグレードと巻き戻しを検査する。どちらも「古い版のスナップショット → 全消去 → 現行版で稼働」の組み合わせは通していなかった。

```bash
scripts/restore-drill.sh cross            # 既定: HEAD とマイグレーションが違う最新のリリースタグ（2026-12-31 時点で v0.4.0 = 0009）
scripts/restore-drill.sh cross v0.4.0     # 旧版を指定
DRILL_PROBE=0 scripts/restore-drill.sh cross   # 近道の試行（下の 2）を飛ばす
scripts/restore-drill.sh down
```

- 終点は**このチェックアウトの HEAD のコミット**（コミット済みの内容だけ。未コミットの変更は report に注記される）。旧版のインスタンスにはこのチェックアウトから fetch し、**旧版自身の `scripts/deploy.sh`** で上げる（利用者が実際に通る経路）。インスタンス名・ポート・作業ディレクトリ・安全装置は G 章のドリルと同じ。
- 流れ:
  1. 旧版を入れ、G 章と同じ偽データ（ユーザー 2・共有ワークスペース・PDF 3・書誌のみ 1・注釈・タグ・ノート・PAT）を入れ、旧版の `backup.sh` で取る。スナップショットの中の `alembic_version` が旧版の head であることを確かめる。
  2. **近道の試行**: 全消去 → 現行版で空のまま起動（head まで移行済み）→ 現行版の `restore.sh --yes <旧スナップショット>`。手順書では推奨していない操作なので、失敗してよい。ただし、失敗したなら API が起動し、DB が head のまま空であること（壊していないこと）、成功したなら API の見え方が元どおりであることを確かめる。どちらでもなければドリルは失敗。
  3. **文書の手順**（`RELEASING.md` の Rolling back、runbook 5 章 E）: 全消去 → 旧版で空のまま起動 → 旧版の `restore.sh --check`・`--yes` → 全テーブルの行のチェックサムと全ファイルの sha256 がバックアップ直後と一致 → 旧版の `deploy.sh <HEAD>`。
  4. 確認: ファイルの sha256 が一致、`alembic current` が HEAD の head、バックアップより前の Cookie 2 つと PAT、両ユーザーの API での見え方（論文・項目・タグ・ノート・注釈・配信される PDF・ワークスペース・キーワード検索・ワークスペースの分離）、パスワードでのログイン・ログアウト・member のログイン、現行版の `restore.sh --check` が旧スナップショットを通すこと、上げた後に取ったバックアップが HEAD の版で `--check` を通ること。

### H.1 2026-12-31（`scripts/restore-drill.sh cross`、v0.4.0 → `86a6b49`〔main、v0.5.2 と同じスキーマ〕、macOS arm64・Docker 29.10.2）
- **スナップショット**: v0.4.0 の `backup.sh`、`alembic_version` = `0009`。MANIFEST: users 2、workspaces 3、papers 4、annotations 3、pdf_files 3。全 17 テーブル・ライブラリの 4 ファイルの指紋を記録。
- **近道の試行（推奨しない操作）**: 現行版で空のまま起動（`0016 (head)`）→ 現行版の `restore.sh --yes <旧スナップショット>` は **exit 1 で止まった**（`pg_restore: ... cannot drop constraint pk_workspaces on table public.workspaces because other objects depend on it`。スナップショットにない新しいテーブルの外部キーが残っているため）。`--single-transaction` なので DB は空・`0016 (head)` のまま、API は trap で再起動して readyz 200。**壊さずに止まるが、メッセージからは「旧版で戻してから上げる」ことが分からない**（下の「分かったこと」）。
- **文書の手順（合格）**:
  - [x] 全消去 → v0.4.0 で空のまま起動 → v0.4.0 の `restore.sh --check`（1.0 秒）・`--yes`（11.2 秒、API が応答しなかったのは 1.6 秒）→ 全 17 テーブルの行数とチェックサム・全 4 ファイルの sha256 がバックアップ直後と一致
  - [x] v0.4.0 の `deploy.sh 86a6b49`（42.4 秒、直前バックアップ込み）→ `alembic current` が `0016 (head)`、8 サービス稼働
  - [x] 上げた後もライブラリの全 4 ファイルのパスと sha256 が一致
  - [x] バックアップより前に取った 2 人の Cookie と PAT がそのまま使えた
  - [x] 両ユーザーの API での見え方（論文・項目・タグ・ノート・注釈・配信される PDF の sha256・ワークスペース・キーワード検索・member から personal の論文が見えないこと）が v0.4.0 でのバックアップ前と一致
  - [x] パスワードでのログイン → ログアウト（その Cookie は 401）→ member のログイン
  - [x] 現行版の `restore.sh --check` が旧スナップショットを通し、上げた後に取ったバックアップ（`0016`）も `--check` を通した
- **分かったこと（未修正、保守者の判断）**:
  1. 近道（旧スナップショットを現行版へ直接 `--yes`）は安全に失敗するが、エラーが `pg_restore` の制約の話で、対処（runbook 5 章 E）に結び付かない。`restore.sh --yes` の最初（直前バックアップの前）で、スナップショットの `alembic_version`（`pg_restore -a -t alembic_version -f -` で読める）とチェックアウトの head を比べ、違えば手順を示して止める案がある。MANIFEST に版を書く案もある（古いスナップショットには無いので、ダンプから読む方が確実）。
  2. 1 回目の実行は、ドリル自身の `umask 077` のまま `git checkout` したため、変わったファイル（`backend/pyproject.toml`）が mode 600 になり、イメージ内の非 root ユーザーが読めず、API が `alembic upgrade` で `PermissionError` になった（ドリルは修正済み）。`backend/Dockerfile` の `COPY` はホストのファイルのモードをそのまま持ち込むので、**umask 077 のホストで clone / deploy すると同じことが起きる**（今の alembic は起動時に `pyproject.toml` を読む。checkout で書き直された `.py` が 600 になっても同じく読めない）。`COPY --chmod` か、install.sh / deploy.sh での umask の確認で防げる（別の PR で）。→ 対応済み（2027-01-01）: `backend/Dockerfile` のビルドコンテキストからの `COPY` に `--chmod=u=rwX,go=rX`（`backend/tests/test_dockerfile.py` が検査）、`install.sh` の clone / checkout と `deploy.sh` の checkout だけを umask 022 で実行（`test_deploy_under_umask_077_keeps_checked_out_files_world_readable`）。600/700 にしたチェックアウトからイメージを作り、非 root で `import app` と `alembic heads` が通ることを手で確認した。既に umask 077 で作った clone の、変更されないファイル（`deploy/Caddyfile`・`db/init`）のモードは直さない（`APP_UID` がホストのユーザーと同じなら Caddyfile は読める。必要なら `chmod -R a+rX deploy db/init`）。

## I. 保守者が手で行うこと（自動化していない・できないもの）
- 本番での B〜E の実施そのもの（`restore.sh --yes` を本番で走らせる判断と操作）。
- ブラウザでの確認（ドリルは API だけで確かめている。PDF の描画・注釈の表示は目で見る）。
- Cloudflare Access 経由・Tailscale 経由での確認（ドリルは `127.0.0.1` のゲートウェイだけ）。
- semantic 検索（`EMBEDDING_PROVIDER=local`）を使っている場合の embedder の状態の確認（ドリルは既定の `none`）。
- EPUB・Web スナップショット・webhook・自動エクスポートのある状態での復元（ドリルの偽データには入っていない。`restore.sh --check` は EPUB / スナップショットの対を検査する）。
- 結果を `STATUS.md`・`specs/v1-remaining.md` に反映する PR。
