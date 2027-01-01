# `biblioflow-mcp` PyPI 公開チェックリスト（保守者向け）

> 作成: 2026-12-30（対象パッケージ: `mcp/` → `biblioflow-mcp`、関連: `RELEASING.md` v1.0 基準 6、`specs/dist-clients.md` Part A）。
> このドキュメントは**提出直前までの準備状態の確認**と、**保守者が手動で行う残作業（アカウント・Trusted Publisher 登録・初回公開・公開後の切替）**をまとめたチェックリストである。
>
> **状態（2027-01-01 同期）: 完了。** `biblioflow-mcp` を `0.5.1`（2026-12-30、初回。`v0.5.0` は出していない）と `0.5.2`（2026-12-31）で公開し、改名後は `biblitide-mcp` を `0.5.3`（2026-12-31）で公開した。どれも `publish-mcp.yml` のタグ push（run `52699978294`・`52909731049`・`52958879652`、すべて成功）で、Environment `pypi`（`required_reviewers`、タグ `v*.*.*` だけ）を通っている。一般環境からの `uvx biblitide-mcp` の起動確認は `specs/dist-clients.md`（#386）に記録した。以下のチェックは、その結果から確認できた範囲で付けた。当時の名前 `biblioflow-mcp`・`BIBLIOFLOW_*` は記録として残してある。改名の残り（旧プロジェクトの Archive など）は `specs/rename-channels.md` で扱う。

---

## 1. リポジトリ側で準備・検証済みの項目

以下は `chore/mcp-pypi-prep`（および既存の `specs/dist-clients.md` R1〜R4）で確認済み:

- **パッケージメタデータ (`mcp/pyproject.toml`)**:
  - `name = "biblioflow-mcp"`、`version` は `VERSION`（`0.5.0`）と `scripts/version.py` で同期済み
  - `requires-python = ">=3.11"`、`license = "MIT"`、`license-files = ["LICENSE"]`（PEP 639 準拠、非推奨 `License ::` classifier なし）
  - `authors = [{ name = "storydrift" }]`（個人メールなし）
  - `classifiers`（`Development Status :: 4 - Beta`, `Environment :: Console`, `Intended Audience :: Science/Research`, `Operating System :: OS Independent`, Python 3 / 3.11〜3.13, `Topic :: Scientific/Engineering`）
  - `[project.urls]`（`Homepage`, `Documentation`, `Repository`, `Issues`, `Changelog`）
  - `[project.scripts]` に `biblioflow-mcp = "biblioflow_mcp.__main__:main"`
  - `[build-system]` に `requires = ["hatchling>=1.27"]`（PEP 639 の `license = "MIT"` / `license-files` を確実に解釈できる最小版を指定）
  - `hatchling` の `only-include` で sdist に `src/biblioflow_mcp`, `README.md`, `LICENSE`, `pyproject.toml` のみを含め、`uv.lock` / `tests/` を除外
- **同梱ファイル (`mcp/README.md`, `mcp/LICENSE`)**:
  - `mcp/LICENSE` はルート `LICENSE`（MIT）とバイト一致
  - `mcp/README.md` は PyPI 表示向け Markdown（相対リンクなし、環境変数・7 ツール一覧・セキュリティ説明・`SECURITY.md` への絶対リンク）
- **ローカルビルド＆起動スモーク（2026-12-30 確認、生成物は未コミット・`mcp/dist/` は `.gitignore` 対象）**:
  - `uv build --directory mcp` で `biblioflow_mcp-0.5.0.tar.gz` と `biblioflow_mcp-0.5.0-py3-none-any.whl` を生成
  - `python3 scripts/check-mcp-dist.py mcp/dist` で sdist / wheel の構成・`METADATA`・`LICENSE`・`entry_points.txt` を検証
  - `uv run --offline --no-project --with mcp/dist/biblioflow_mcp-0.5.0-py3-none-any.whl biblioflow-mcp` でローカル wheel からエントリポイントを起動し、環境変数未設定時に `BIBLIOFLOW_URL and BIBLIOFLOW_TOKEN must be set` を `stderr` に出して終了コード `2` で即終了することを確認
- **OIDC Trusted Publishing ワークフロー (`.github/workflows/publish-mcp.yml`、トリガーは 2026-12-30 に確定)**:
  - **最終形**: 安定タグ `vX.Y.Z` の push で自動起動 → `build` → GitHub Environment `pypi` の Required reviewers が承認したときだけ `publish`。`workflow_dispatch` は初回公開・再実行用の予備で、同じ承認ゲートを通る。`release: published` は使わない。
  - `push`（安定タグ `v*.*.*` かつ `!*-*`）と `workflow_dispatch`（手動タグ指定）の双方に対応し、`-rc.N` 等のプレリリースタグは正規表現でも拒否
  - 全 5 Action を 40 桁コミット SHA 固定、`permissions: {}`（`build`: `contents: read`、`publish`: `id-token: write` のみ）、`ref: refs/tags/...` によるタグ明示チェックアウト、`persist-credentials: false`、`enable-cache: false`、PEP 740 `attestations: true`、GitHub Environment `pypi` 経由

---

## 2. 保守者が実施する残作業チェックリスト

### Step A: 事前判断と PR マージ
- [x] **ワークフローのトリガー方式**（`specs/dist-clients.md`「承認時に決めること」1、2026-12-30 確定）: タグ push 自動起動（`v*.*.*`、`!*-*`）＋ GitHub Environment `pypi` の Required reviewers 承認ゲート。`workflow_dispatch` は予備として残す。
- [x] **公開する最初の版と README 切替タイミングを決める**（推奨案どおり `v0.5.1` で初回公開。`v0.5.0` は出していない）:
  - なぜ判断が要るか: 既存タグ `v0.5.0`（`2b423e2`）は #325 より前に切られているため、#325 のメタデータ改善（`Environment :: Console` / `Documentation` URL）と `hatchling>=1.27` は含まれず、`mcp/README.md` には `Pre-PyPI note`（「not published to PyPI yet」）が残っている。これをそのまま PyPI に出すとプロジェクトページに「未公開」注記が表示され、PyPI では同じ版を出し直せない。タグ push が公開の起点になったので、次にどのタグを切るかがそのまま初回公開の内容になる。
  - **推奨**: `v0.5.0` は公開しない（`workflow_dispatch` で過去タグを指定しない）。次の安定タグ（例: `v0.5.1`）の前に `mcp/README.md` の注記を `uvx biblioflow-mcp` 向けに直し（R6 の前倒し）、そのタグの push で初回公開する。
- [x] **ドラフト PR の CI（特に `mcp`, `version`, `zizmor`, `private-info`）がすべて緑であることを確認してマージする**。

### Step B: PyPI アカウントと Pending Publisher の登録
- [x] **PyPI アカウントの準備**:
  - <https://pypi.org/> の保守者（または組織）アカウントを作成／確認し、**2FA（TOTP または Passkey / セキュリティキー）** を有効化する。
- [x] **パッケージ名の空き確認**:
  - <https://pypi.org/project/biblioflow-mcp/> が未登録（404）であることを確認する。
- [x] **Pending Publisher（Trusted Publishing）の登録**:
  - PyPI の **Your account → Publishing → Add a new pending publisher** で以下を登録する（API トークンは発行・保存しない）:
    - **PyPI Project Name**: `biblioflow-mcp`
    - **Owner**: `storydrift`
    - **Repository name**: `biblioflow`
    - **Workflow name**: `publish-mcp.yml`
    - **Environment name**: `pypi`

### Step C: GitHub Repository Environment の設定（保守者の残作業）

> **順番が大事**: Environment `pypi` の作成（Step C）と Pending Publisher の登録（Step B）は、**次の安定タグを push する前に**済ませる。存在しない Environment をワークフローが参照すると GitHub が保護ルールなしで自動作成し、承認ゲートなしで `publish` が走る（Pending Publisher が未登録なら OIDC の交換で失敗して何も公開されないが、ゲートが効いていない状態になる）。

- [x] **GitHub Environment `pypi` を作成する**:
  - リポジトリの **Settings → Environments → New environment** で名前を `pypi`（PyPI 側登録と完全一致）にして作成する。
- [x] **保護ルール（Deployment protection rules）を設定する**（2027-01-01 確認: `required_reviewers` と、タグ `v*.*.*` だけを許可する `branch_policy`）:
  - **Required reviewers** を有効にし、保守者アカウントを登録する（タグ push 時でも保守者が承認するまで `publish` ジョブは実行されない）。
  - 保守者が 1 人だけのうちは **Prevent self-reviews を有効にしない**（自分が push したタグの公開を自分で承認できなくなる）。
  - **Deployment branches and tags（推奨: タグ `v*.*.*` のみ）**:
    - Selected branches and tags でタグパターン `v*.*.*` だけを許可する（タグ push の最終形に合わせる。ブランチからは公開できなくなる）。
    - **注意**: `main` ブランチから `workflow_dispatch` を実行すると、GitHub Actions は `github.ref = refs/heads/main` に対して Environment 保護ルールを評価するため、タグパターン `v*.*.*` のみ許可にしていると `publish` ジョブが環境保護ルールでブロックされる。予備の `workflow_dispatch` を使うときは、"Use workflow from" で対象タグ自身を選び、入力 `tag` にも同じタグを入れて起動する（`main` ブランチは許可しない）。

### Step D: 初回公開と動作確認
- [x] **ワークフローの実行と承認**:
  - 安定タグ `vX.Y.Z` を push する（通常の経路。タグの push とリリースの作成は `RELEASING.md` どおり保守者が行う）。予備として GitHub Actions の **Publish biblioflow-mcp to PyPI → Run workflow** から対象タグを指定して実行することもできる。
  - `build` ジョブの成功とアーティファクト（sdist / wheel）を確認し、`pypi` Environment の承認待ちで **Approve and deploy** を押す。
- [x] **PyPI ページの確認**（`biblitide-mcp` 0.5.3 のページは HTTP 200、JSON API で `MIT`・`>=3.11`・Project links を確認。`Homepage` は旧ドメインのまま〔リダイレクトあり〕で、次の版で直る）:
  - <https://pypi.org/project/biblioflow-mcp/> でメタデータ（説明、ライセンス `MIT`、classifiers、Project links、README の Markdown 表示、PEP 740 attestation バッジ）が崩れていないことを確認する。
- [x] **一般環境からの起動確認**（環境変数なしの終了コード 2 は `biblitide-mcp` 0.5.3 で確認済み、`specs/dist-clients.md`。実インスタンスへの疎通は、この同期では確かめていない）:
  - リポジトリ外の一般環境で以下を実行し、PyPI から取得・起動できることを確認する:
    - 環境変数なし: `uvx biblioflow-mcp` → `BIBLIOFLOW_URL and BIBLIOFLOW_TOKEN must be set` を出して終了コード `2`
    - 実インスタンス向け（テスト用 PAT 使用）: `BIBLIOFLOW_URL=... BIBLIOFLOW_TOKEN=... uvx biblioflow-mcp` または Claude Code 登録での疎通確認

### Step E: 公開後のドキュメント更新（`specs/dist-clients.md` R6）
- [x] `README.md` と `mcp/README.md` の導入手順を `uvx biblioflow-mcp` / `pipx install biblioflow-mcp` に更新し、`git+...` は未リリース版を試す手順として併記する。
- [x] `RELEASING.md` に PyPI 公開の確認手順を追記し、ブラウザ拡張（CWS / AMO）と揃った段階で v1.0 基準 6 の Status を更新する。
- [x] `specs/dist-clients.md` の R5・R6 および `specs/v1-remaining.md` の 6-1 を完了状態に同期する。

---

## 3. 公開後に問題が見つかった場合（ロールバック方針）

- **PyPI は一度公開したバージョン番号のファイル差し替え・再アップロードができない**（削除しても同一バージョンは再利用不可）。
- 重大な不具合がある場合は、PyPI 管理画面で該当バージョンを **Yank**（`pip`/`uv` の通常解決対象から除外）し、修正後に次の PATCH バージョン（例: `0.5.1`）としてタグ・公開を行う。
- 秘密情報や個人情報の混入が発覚した場合は、`RELEASING.md` の「If a secret or personal detail was published」に従い、まず秘密を失効・ローテーションした上で PyPI 側の削除・新バージョン公開を行う。
