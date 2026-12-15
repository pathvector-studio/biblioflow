# v1.0 の残り: 基準 5（本番での常用）と基準 6（クライアントの配布）のチェックリスト

> 作成: 2026-12-15。参照のみで作った一覧で、ここに書いた作業はまだ何もしていない。基準の定義は `RELEASING.md` の「1.0.0 when all of these hold」、基準 6 の設計は `specs/dist-clients.md`。基準 1〜4 は `RELEASING.md` で Done。

担当の区別:
- **かおる必須**: 保守者のアカウント・本番データ・公開の判断が要るもの。エージェントは実施しない（`AGENTS.md` 6.2「体制」: タグ・リリース・デプロイ・秘密・外部への送信は毎回承認）。
- **うみ・エージェントで準備可**: リポジトリ内の作業（文書・CI・テスト・検証の手順）で、公開や外部アカウントを伴わないもの。PR までで、公開系のマージ判断は従来どおり。

## 裏取りした現状（2026-12-15、`main` = `c96992b`）
- `RELEASING.md`: 基準 5・6 とも Status は「Not yet」。基準 5 の確認方法は「`STATUS.md` に記録、復元は本番データで `scripts/restore.sh --yes`」、基準 6 は「ストアと PyPI のページ」。
- `STATUS.md`（最終更新 2026-12-12）: v0.4.0 のリリースと本番への反映（2026-12-10）が完了。基準 5 の常用日数・復元・外部利用者の記録はまだない。「予定」に基準 5・6 が残りとして書かれている。
- `LOOP.md`: `dist-clients` は状態 `spec` のまま。基準 5 は「ユーザーの運用（ループの対象外）」。
- `specs/dist-clients.md`: 見出しは「ドラフト（承認待ち）」のままだが、準備の PR #134（`43f13e6`）がマージ済み。実ファイルで以下を確認した:
  - `mcp/LICENSE`、`mcp/pyproject.toml` の `license-files`・`authors`・`classifiers`・`[project.urls]`・sdist の対象、`mcp/README.md`（73 行、PyPI 向け）、`scripts/check-mcp-dist.py`、`ci.yml` の sdist / wheel のビルドと隔離環境での起動確認（R1〜R4）
  - `.github/workflows/publish-mcp.yml`（`workflow_dispatch` のみ、`vX.Y.Z` 以外は拒否。spec の R5 のチェックは未だが、ファイルはある）
  - `extension/icons/icon-{16,48,96,128}.png`、`manifest.mjs` の `icons`・`homepage_url`・Firefox の `data_collection_permissions: { required: ["none"] }`（`strict_min_version` は `128.0`）（R7）
  - `extension/store/` の `listing-en.md`・`listing-ja.md`・`privacy.md`・`reviewer-notes.md`（R9）。`extension/store/screenshots/` は**ない**（R10 未）
- `specs/browser-extension.md` の最後の記録（2026-11-10）: `web-ext lint` はエラー 0・通知 1（`data_collection_permissions`）。宣言を足した後の `web-ext lint` の結果は記録がない（R8 未）。Firefox での実動作・ホスト権限のダイアログ・出版社のサイトでの PDF の取得と保存・Cloudflare Access の内側は未確認（R11 未）。
- `README.md:382` の MCP の導入は `uvx --from "git+…#subdirectory=mcp"`（R6 未。PyPI 公開後に更新する）。一方 `mcp/README.md` は `uvx biblioflow-mcp` を「recommended」としており、PyPI 公開前の今はこのコマンドが動かない（後述のリスク）。

---

## 基準 5: Proven in use

### 5-1. 本番インスタンスでの 4 週間の常用（データ損失なし）
- **現状**: 本番は v0.4.0（2026-12-10 反映）。常用の開始日・日々の記録は `STATUS.md` にない。
- **未充足**: 4 週間（28 日）連続の常用と「データを失っていない」ことの記録。
- **かおる必須**:
  - 本番を実際に毎日使う（論文の追加・読書・注釈・検索）。
  - 開始日を決めて宣言する（例: v0.4.0 の反映日 2026-12-10 を起点にするか、記録を始めた日にするか）。途中でデータ損失や重大な障害があれば起点をやり直すかどうかの判断も。
  - 期間の終わりに、件数（論文・PDF・注釈・ノート）と `scripts/backup.sh` の `MANIFEST` を前回と比べて減っていないことを確かめる（本番の場所はリポジトリに書かない）。
- **うみ・エージェントで準備可**:
  - `STATUS.md` に書く記録の形（開始日、週ごとの件数、障害の有無、デプロイした版）を決める案を出す（`STATUS.md` は親だけが書くので、案は PR か handoff で渡す）。
  - 期間中にデプロイが挟まる場合の扱い（`scripts/deploy.sh` での更新は常用の継続とみなすか）を論点として整理する。
- **次の一手**: かおるが起点の日付を決め、`STATUS.md` に「基準 5 の常用: 開始 YYYY-MM-DD」の 1 行を足す（親セッション経由）。

### 5-2. 実際のバックアップからの復元（本番データで `scripts/restore.sh --yes`）
- **現状**: `scripts/backup.sh`・`scripts/restore.sh`（`--check` / `--yes`）はある。CI の compose ジョブと `upgrade` ジョブ（#136）が往復と `restore.sh --check` を検査している。本番データでの `--yes` の実施記録はない。
- **未充足**: 本番データで 1 回、実際に `restore.sh --yes` で置き換え、復元後に件数・PDF・ログインが元どおりであることの確認と記録。
- **かおる必須**:
  - 実施の日時を決める（`--yes` は API / worker を止めるので、短い停止がある）。
  - 本番の clone で `scripts/backup.sh` → `scripts/restore.sh --check <backup>` → `scripts/restore.sh --yes <backup>` を実行する（`--yes` は直前に自動でもう 1 つバックアップを取る）。
  - 復元後に、ブラウザでのログイン・PAT での `/api/v1/papers/light`・PDF の表示・キーワード検索を確かめる。
- **うみ・エージェントで準備可**:
  - 本番での手順書（実行前の確認、止まる時間の目安、確かめる項目、失敗したときの戻し方＝`--yes` が直前に取ったバックアップから戻す）を、ホスト名やパスを書かずに用意する（`RELEASING.md` の Rolling back と矛盾させない）。
  - 開発環境か `BF_INSTANCE` を分けた一時インスタンスで、同じ手順を事前に通しておく（本番には触れない）。
- **次の一手**: 手順書は用意済み（`specs/prod-restore-runbook.md`）。かおるが本番での実施日を決め、手順書に沿って実施・記録する（必要なら一時インスタンスで事前リハーサルを行う）。

### 5-3. 保守者以外の利用者 3 人
- **現状**: 外部利用者の記録はない。`SUPPORT.md`（#120）、Discussions、`install.sh` の配信はある。
  - 2026-12-15 の初回導入・報告経路の読み取り点検: `install.sh`、`README.md` 導入部（Quick start / Setup / Create a user）、`.github/ISSUE_TEMPLATE/`（`bug.yml`・`feature.yml`・`config.yml`）、GitHub Discussions カテゴリ（`gh api` で確認: 有効、既定 6 種 `Announcements` / `General` / `Ideas` / `Polls` / `Q&A` [回答可] / `Show and tell`）、`SUPPORT.md` を確認。壊れたリンク・矛盾した手順・テンプレートの欠落は**なし**（ラベル `bug` / `enhancement` も存在）。
  - 見つけた論点（公開文面・運用判断に関わるため今回は未修正）:
    - 前提条件: `README.md` Quick start は「Docker with Compose v2」のみ記載で、`install.sh` が必須とする `git`（およびワンライナーの `curl`）は未記載。手動手順（Or by hand）は `git clone` と Linux の `APP_UID`/`data/` 権限を省略。
    - 失敗時の次の一手: `install.sh` の別インスタンス競合エラーに `CORS_ALLOWED_ORIGINS` の変更案内がない（ポート競合エラーにはあり）。起動失敗時の出力や `README.md` 導入部から `SUPPORT.md`・Discussions / Issues への導線がない（`README.md` の `SUPPORT.md` リンクは末尾の Sponsoring 節のみ）。
    - 報告テンプレート・経路: `bug.yml` は版・到達方法・手順・ログ・環境を集める構成だが、`Version` の placeholder が `0.3.0` のまま（現行 `0.4.0`）、ログ例は `biblioflow-api` / `biblioflow-worker` のみで起動失敗時の `docker compose ps` や gateway / frontend には未言及。Discussions は既定カテゴリのままで、スポット導入支援の相談先も含め構成は保守者判断。
- **未充足**: 保守者以外の 3 人が実際に使っていること（誰が数えるか・何をもって「使っている」とするかの定義も未定）。
- **かおる必須**:
  - 「利用者」の定義を決める（例: 自分でインストールして 1 週間以上使った人、または研究室の共有ワークスペースのメンバー）。
  - 声をかける・告知する（外部への送信・公開文面はかおるの判断）。
  - 本人の同意を得た上で、個人を特定しない形（例: 「利用者 A: 研究室、2026-12〜」）で記録する。名前やメールはリポジトリに書かない。
- **うみ・エージェントで準備可**:
  - 初めての人がつまずく所を減らす作業（インストールの手順の確認、`install.sh` のメッセージ、README の導入部）を、リポジトリ内の PR として提案する。
  - 利用者からの報告を受ける経路（Discussions のカテゴリ、issue テンプレート）が足りているかの点検。
  - 基準 6 の公開（ストア・PyPI）が済むと導入の手間が減るので、5-3 と 6 を並行で進める。
- **次の一手**: かおるが「利用者」の定義と記録の形を決める。

---

## 基準 6: Installable clients

### 6-0. `specs/dist-clients.md` の承認と状態の整理（前提）
- **現状**: spec は「ドラフト（承認待ち）」の表記のまま、準備の実装（#134）はマージ済み。`LOOP.md` の `dist-clients` は `spec` のまま。「承認時に決めること」1〜5 は未決定（ただし #134 で `publish-mcp.yml` は `workflow_dispatch` のみ＝案 B 相当、`strict_min_version` は `128.0`＝案 A 相当で実装されている）。
- **かおる必須**: 承認時に決めること 1〜5（PyPI のトリガー、プライバシーポリシーの公開 URL、Firefox の最小版、アイコンのデザイン、審査用のデモ環境）を決める。特に 2（プライバシーポリシーの URL）は CWS・AMO の両方の提出に要る。
- **うみ・エージェントで準備可**: 決定を受けて、spec の見出し・チェックと `LOOP.md` の状態を実態に合わせる PR（この PR では既存ファイルを書き換えない）。
- **次の一手**: かおるが 5 項目を決める。

### 6-1. PyPI（`biblioflow-mcp`）
- **現状**: パッケージの中身・CI のビルド検査（R1〜R4）と `publish-mcp.yml`（手動起動のみ）はリポジトリにある。PyPI 側の登録と公開はしていない。`README.md` の導入はまだ `git+`。
  - 2026-12-15 の公開前点検: `uv build --directory mcp`、`python3 scripts/check-mcp-dist.py`、`python3 scripts/version.py check`、`python3 -m tarfile -l` / `python3 -m zipfile -l` を実施し、**問題なし**（版は `VERSION` = `0.4.0` と一致）。
  - 中身とワークフロー確認: sdist（10 ファイル: `src/biblioflow_mcp/*.py`、`LICENSE`、`README.md`、`pyproject.toml`、`PKG-INFO`、hatchling 既定の `.gitignore`。`uv.lock`・`tests/` なし）と wheel（10 ファイル: `biblioflow_mcp/*.py`、`dist-info/{METADATA,WHEEL,entry_points.txt,licenses/LICENSE,RECORD}`）に秘密・個人情報・不要ファイルはなし。`.github/workflows/publish-mcp.yml` も手動トリガー（`workflow_dispatch`）のみ・最小権限・全 5 Action の SHA 固定を再確認した。
- **未充足**: PyPI に公開されていて、一般の環境で `uvx biblioflow-mcp` が動くこと（R5 の運用、R6）。
- **かおる必須**:
  - PyPI のアカウント（2FA）と、`biblioflow-mcp` の名前の空きの確認。
  - PyPI の Pending Publisher の登録（リポジトリ `pathvector-studio/biblioflow`、ワークフロー `publish-mcp.yml`、環境 `pypi`）。
  - GitHub の Environment `pypi` の作成と Required reviewers の設定。
  - 公開する版の決定（今の最新タグか、次のリリースか）と、`publish-mcp.yml` の起動・承認。
  - 公開後、一般の環境で `uvx biblioflow-mcp` の起動確認。
- **うみ・エージェントで準備可**:
  - 公開前の点検: `cd mcp && uv build` と `scripts/check-mcp-dist.py` をローカルで通し、sdist / wheel の中身（秘密・個人情報・不要なファイルがないこと）を確認する。
  - `publish-mcp.yml` が `zizmor` を通っていることの再確認。
  - 公開後の R6: `README.md` の MCP の導入を `uvx biblioflow-mcp` に変え、`git+` を「未リリースの main を試す」として残す PR。`RELEASING.md` に PyPI 公開の手順と基準 6 の状態を足す PR（公開の後で）。
- **次の一手**: かおるが PyPI のアカウントと Pending Publisher を用意する。

### 6-2. Chrome Web Store（BiblioFlow Clipper）
- **現状**: manifest の要件（アイコン・`homepage_url`）、掲載文面（EN/JA）・プライバシー開示文案・審査メモはある。スクリーンショットとプロモ画像（R10）はない。ストアのアカウント・提出はしていない。
- **未充足**: R10（`1280×800` のスクリーンショット 2〜3 枚、`440×280` の小プロモタイル）、プライバシーポリシーの公開 URL、デベロッパー登録、提出と審査の通過。
- **かおる必須**:
  - Chrome Web Store のデベロッパー登録（初回の登録料・本人確認・EU DSA の Trader 区分の選択）。
  - プライバシーポリシーの公開先の決定と公開（biblioflow-web に置く場合、そのマージは本番公開なので毎回承認）。
  - zip のアップロード、掲載文面・権限の理由・プライバシーの入力、提出、差し戻しへの対応。
  - 掲載文面の最終確認（`extension/store/` の文案は下書き。公開してよい文面かはかおるが決める）。
- **うみ・エージェントで準備可**:
  - R10 のスクリーンショット: `BF_INSTANCE` を分けた一時インスタンス（偽データ・オープンアクセス論文）で撮り、`scripts/check-private-info.py` と目視で個人の URL・IP・メール・トークンの写り込みがないことを確かめて PR にする。
  - 提出用 zip の作成（`node extension/build.mjs`）と `node scripts/check-extension.mjs`・`node --test 'extension/test/*.test.js'` の確認。
- **次の一手**: うみ・エージェントが R10 のスクリーンショットを用意する（かおるの決定 6-0 の 4・5 とは独立に進められる）。

### 6-3. Firefox Add-ons（AMO）
- **現状**: `data_collection_permissions` の宣言は入った。宣言後の `web-ext lint`（2026-12-15、web-ext 10.10.0）はエラー 0・警告 2。警告はどちらも `strict_min_version` 128 がこのキーに対応する版（Firefox 140、Android 142）より古いというもの（詳細は `specs/dist-clients.md` の R8）。Firefox 実機での動作（R11）は未記録。
- **未充足**: R8（エラー 0・警告 0）、R11（Firefox でのホスト権限のダイアログ、OA 論文の PDF つき保存、未購読ページの wishlist 保存、接続テスト）、AMO のアカウントと提出・審査の通過。
- **かおる必須**:
  - AMO のデベロッパーアカウントの作成。
  - zip のアップロード、掲載文面・プライバシーポリシー・審査メモの入力、提出、差し戻しへの対応。
  - R11 のうち実際の Firefox で権限のダイアログを見る確認（自動操作では実際のダイアログを確かめられないため、かおるの操作が要る可能性が高い）。
- **うみ・エージェントで準備可**:
  - R8: Firefox 用のビルドに `web-ext lint` をかけて結果を記録する（`extension/` に依存を足さない。CI に入れるなら依存なしで済む形か、手順として残すかを先に提案する）。
  - R11 の事前確認のうち自動化できる部分（一時インスタンスと Firefox の自動操作で、接続テストと OA 論文の保存）と、確認の手順書。
- **次の一手**: かおるが `strict_min_version`（`specs/dist-clients.md` の「承認時に決めること」3）を決める。140.0 以上（Android も含めるなら 142.0）にすれば R8 の警告 0 を確認できる。128 のままなら警告 2 を許容して R8 の基準を直す。

---

## 順番の提案
1. かおる: 6-0 の 5 項目の決定、5-1 の起点の日付、5-3 の「利用者」の定義（どれも判断だけで、すぐ決められる）。
2. うみ・エージェント（並行）: 6-3 の R8、6-2 の R10、5-2 の手順書、6-1 の公開前の点検。
3. かおる: PyPI の Pending Publisher → 公開。続けて CWS・AMO の登録と提出（審査に日数がかかるので早めに）。
4. かおる: 5-2 の本番での復元（常用期間の中で 1 回）。
5. 4 週間の経過と外部利用者 3 人がそろったら、`RELEASING.md` の基準 5・6 の Status を更新する PR → 1.0.0 のリリース PR。

## リスク・注意
- `mcp/README.md` は PyPI 公開前から `uvx biblioflow-mcp` を推奨しているため、今リポジトリから読んだ人はそのコマンドで失敗する。また PyPI 公開まで `biblioflow-mcp` の名前を第三者に取られる可能性がある（名前の確保はかおるの判断）。
- `specs/dist-clients.md` と `LOOP.md` の状態の表記が実態（#134 マージ済み）より古い。ループが `dist-clients` を `spec` とみなして重ねて spec を書かないよう、6-0 で整理する。
- 本番での `restore.sh --yes` は停止を伴う。マイグレーションをまたぐ版のバックアップを戻すときは `RELEASING.md` の Rolling back の順（先に版を戻す）に従う。
- ストアの審査は差し戻しがありうる（広い `optional_host_permissions`、審査担当者がサーバーを持たないこと）。対策は `specs/dist-clients.md` の「審査リスクと対策」。
- 外部利用者の記録に個人情報を書かない（`scripts/check-private-info.py` の対象）。
