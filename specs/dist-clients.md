# v1 の基準 6: クライアントの配布準備（PyPI・Chrome Web Store・Firefox AMO）

> 状態: **一部実装済み・判断済み（2026-12-30 同期）**。2026-12-30 に保守者が「承認時に決めること」1〜3・5 を推奨案で確定した（下記）。リポジトリ側の準備のうち R1〜R4・R7・R9 は #134 で実装済み（2026-12-13）、R10（スクリーンショット・小プロモタイル）は #168 で実装済み、PyPI 公開前点検（#166；`zizmor` 再確認は #182 でマージ済み）・Chrome 提出用 zip 検証（#173）・R8 の `web-ext lint` 記録（#163）・R11 事前確認手順書（#179）もマージ済み。#134 は `.github/workflows/publish-mcp.yml`（手動トリガー `workflow_dispatch` のみ）も足したが、R5 はワークフローと Action の承認・PyPI 側設定待ちのため未完了のまま。R5・R6 は 2027-01-01 に完了を確認（PyPI に `biblioflow-mcp` 0.5.1〜0.5.2・`biblitide-mcp` 0.5.3 を公開済み。下記 R5・R6）。R8 は 2026-12-30 に `strict_min_version` を `140.0`（Android は `gecko_android` で `142.0`）へ上げて `web-ext lint` 警告 0 を確認し完了。R11 の Firefox 実機確認は未実施。`LOOP.md` の `dist-clients` 項目（状態 `waiting`）・`RELEASING.md` の v1.0 基準 6 に対応する。この計画は**配布のためのパッケージ整備・ワークフロー案・ストア提出資料の準備まで**を扱い、**実際の公開・アカウント作成・ストア提出はスコープ外（毎回保守者の承認と操作が必須）**とする。

## 目的
v1.0 の基準 6（`RELEASING.md`）は「ブラウザ拡張が Chrome Web Store と Firefox Add-ons (AMO) に公開されており、`biblioflow-mcp` が PyPI に公開されていること」。現状はいずれもリポジトリからの手動導入（`uvx --from git+...` / 開発者モードでの zip 読み込み）にとどまり、一般の利用者が 1 コマンド・1 クリックで導入できない。

この spec では、保守者が安全に公開できる状態までリポジトリ側の準備を整える範囲と手順、公開時に保守者が行う判断・アカウント操作を整理する。

## 現状の確認（リポジトリ内の状態、2026-12-16 確認）

### `mcp/`（`biblioflow-mcp`）
- `mcp/pyproject.toml`（#134 で整備済み）:
  - `name = "biblioflow-mcp"`、`version = "0.4.0"`、`requires-python = ">=3.11"`、`license = "MIT"`、`license-files = ["LICENSE"]`、`authors = [{ name = "storydrift" }]`、`keywords`、`classifiers`、`[project.urls]`（`Homepage`, `Repository`, `Issues`, `Changelog`）、ビルドバックエンドは `hatchling`（`[tool.hatch.build.targets.sdist]` の `only-include` で配布対象を明示、`packages = ["src/biblioflow_mcp"]`）、エントリポイントは `biblioflow-mcp = "biblioflow_mcp.__main__:main"`。
  - `mcp/LICENSE`（ルート `LICENSE` と同一）を同梱済み。
  - 実行時依存は `mcp>=1.2,<2` と `httpx>=0.27` の 2 つのみ。
- `mcp/README.md`: #134 で単体完結の説明に拡充済み。PyPI 公開前のため、導入コマンドは `README.md` 本体と同じ `git+https://github.com/storydrift/biblioflow#subdirectory=mcp` 形式を案内し、PyPI 公開後に `uvx biblioflow-mcp` へ切り替える（R6）。
- 版の同期: `scripts/version.py` の `COPIES` に `mcp/pyproject.toml` と `mcp/uv.lock` が含まれており、`VERSION` と同期・CI 検査されている。
- CI・ワークフロー:
  - `.github/workflows/ci.yml` の `mcp` ジョブは `uv sync --frozen`・`ruff check`・`pytest` に加え、`uv build`・`scripts/check-mcp-dist.py`・隔離 venv への wheel インストールとエントリポイントのスモーク確認まで実施済み（#134）。`audit.yml` の `audit-mcp` は `pip-audit` とライセンス検査を行う。
  - `.github/workflows/publish-mcp.yml` は #134 で追加し、#328 で安定タグ push（`v*.*.*`、`!*-*`）＋ `workflow_dispatch` の起動と GitHub Environment `pypi` 経由の公開に改めた。トリガーは 2026-12-30 に「タグ push 自動＋ Environment `pypi` の承認ゲート」で確定。PyPI の Pending Publisher 登録と GitHub Environment `pypi`（Required reviewers）の作成は保守者の残作業（R5、`specs/mcp-pypi-publishing.md`）。
- 2027-01-01 の PyPI 公開済み `biblitide-mcp` 実地検証（版 `0.5.3`、実サーバー接続・PAT 使用なし）:
  - 公開ページ: `https://pypi.org/project/biblitide-mcp/` が HTTP 200 で公開済み。PyPI JSON API（`/pypi/biblitide-mcp/json`）で最新版 `0.5.3`（`biblitide_mcp-0.5.3-py3-none-any.whl`・`biblitide_mcp-0.5.3.tar.gz`、`license_expression: MIT`、`requires_python: >=3.11`）を確認。
  - 一般環境からの起動確認: リポジトリ外の一時環境で `uvx --isolated --no-cache --no-config --directory /tmp biblitide-mcp`（`uvx 0.13.9`、Python 3.13）を実行し、PyPI から `biblitide-mcp 0.5.3`（依存含め 30 パッケージ）が取得・インストールされ、エントリポイントが起動して `stderr` に `biblitide-mcp: BIBLITIDE_URL and BIBLITIDE_TOKEN must be set ...` を出して期待どおり終了コード `2` で終了することを確認。
  - メタデータ備考: 公開済み `0.5.3` の `Project-URL: Homepage` は旧ドメイン（`https://biblioflow.pathvector.dev`、リダイレクトあり）のまま（`Repository` / `Issues` / `Documentation` / `Changelog` は `storydrift/biblitide`）。起動・利用への支障はない。

### `extension/`（BiblioFlow Clipper）
- `extension/manifest.mjs`（#134 で整備済み）:
  - Manifest V3、`default_locale: "en"`（`_locales/{en,ja}/messages.json` のキー一致をテスト済み）、`homepage_url: "https://biblitide.storydrift.dev"`（#380 で旧ドメインから変更）、`icons`（`16`/`48`/`96`/`128`、`extension/icons/icon-{16,48,96,128}.png` を配置済み）、`action.default_icon`、`permissions: ["activeTab", "scripting", "storage"]`、`optional_host_permissions: ["https://*/*", "http://*/*"]`。インストール時の `host_permissions` や常駐 `content_scripts` はない。
  - Chrome: `minimum_chrome_version: "110"`、`background: { service_worker: "src/background.js", type: "module" }`。
  - Firefox: `background: { scripts: ["src/background.js"], type: "module" }`、`browser_specific_settings.gecko: { id: "{6e3f1c52-8b7a-4d4e-9a55-3b1c0a7d2f10}", strict_min_version: "140.0", data_collection_permissions: { required: ["none"] } }`、`browser_specific_settings.gecko_android: { strict_min_version: "142.0" }`（2026-12-30、`data_collection_permissions` に対応する最初の版。Firefox ESR 128 以前は対象外）。
- ストア提出資料（#134 で文案を整備済み）:
  - `extension/store/` に `listing-en.md`・`listing-ja.md`・`privacy.md`・`reviewer-notes.md` を配置済み（R9）。
  - `extension/store/screenshots/` にスクリーンショット 3 枚（`1280×800`）と小プロモタイル（`440×280`）を配置済み（R10）。
  - **残っているもの**: Firefox 実機での動作確認（R11。事前確認手順書は #179 で本書に追加済み、実機確認は未実施）。
- ビルドと供給網検査:
  - `extension/package.json` は依存ゼロ。`extension/build.mjs` が `../VERSION` から `x.y.z` を読み取り（`-rc.N` を除去）、決定的な zip（`biblitide-clipper-{chrome,firefox}-{version}.zip`）を生成する。
  - `scripts/check-extension.mjs`（`audit.yml` の `audit-extension` で実行）は依存ゼロと zip 内ファイルのホワイトリスト（`ALLOWED`、`icons/icon-(16|48|96|128)\.png` を許可し `store/` は除外）を検証する。`scripts/check-extension.mjs` と `ci.yml` の `extension` ジョブも `readVersion()` を使うよう #134 で統一済み。
  - 2026-12-15 の CWS 提出用 zip 作成・検証（v1 基準 6-2 準備、版 `0.4.0`）: `node extension/build.mjs` で `extension/dist/biblitide-clipper-chrome-0.4.0.zip`（23,302 B、Firefox 版は 23,393 B）を生成し、`node scripts/check-extension.mjs`（Chrome/Firefox 各 20 ファイル、依存ゼロ・ホワイトリスト通過）と `node --test 'extension/test/*.test.js'`（30/30 成功）を通した。`python3 -m zipfile -l` で Chrome 版の中身（計 20 ファイル、非圧縮計 48,602 B: `manifest.json` 918 B、`_locales/{en,ja}/messages.json` 2 件、`icons/icon-{16,48,96,128}.png` 4 件、`popup.{html,js}`・`options.{html,js}`・`ui.css` 5 件、`src/{api,background,bytes,extract,page,save,settings,ui}.js` 8 件）を確認し、秘密・個人情報・不要ファイル（`test/`・`store/`・ソースマップ等）がないことを確かめた。zip は `extension/dist/`（`.gitignore` 対象）に残しコミットしない。
  - 2027-01-01 の AMO 提出用 zip 作成・検証（v1 基準 6-3 の前倒し準備、版 `0.5.3`、main `dfddda3` + 本 PR。**提出はしていない**）:
    - `node extension/build.mjs` で `extension/dist/biblitide-clipper-firefox-0.5.3.zip`（27,196 B、sha256 `4a30346675cb562de917f1e2cb921884077f0de0f1f66894f1d5cbc5648c48c6`。zip は決定的だが、中身を変えれば値も変わる）を生成。`node scripts/check-extension.mjs`（Chrome/Firefox 各 20 ファイル、依存ゼロ・ホワイトリスト通過）、`node --test 'extension/test/*.test.js'`（161/161 成功）。
    - `extension/dist/firefox/manifest.json`: `name`/`description` は `__MSG_ext_name__`/`__MSG_ext_description__`（en・ja とも「Biblitide Clipper」「… Biblitide サーバー …」）、`author: "Storydrift"`、`homepage_url: "https://biblitide.storydrift.dev"`、`version: "0.5.3"`、`gecko.id` は従来どおり、`strict_min_version: "140.0"`、`gecko_android.strict_min_version: "142.0"`、`data_collection_permissions: { required: ["none"] }`。
    - 同梱ファイル（`python3 -m zipfile -l`）: 20 ファイル（`manifest.json` 1,227 B、`_locales/{en,ja}/messages.json`、`icons/icon-{16,48,96,128}.png`、`popup.{html,js}`・`options.{html,js}`・`ui.css`、`src/{api,background,bytes,extract,page,save,settings,ui}.js`）。`test/`・`store/`・ソースマップなし。
    - `npx -y web-ext@10.10.0 lint --source-dir extension/dist/firefox`（Node 24.19.0、一時実行で依存は足さない）: **エラー 0・通知 0・警告 0**。`--self-hosted=false`（AMO 掲載の前提）でも同じ。メタデータの `unknownMinifiedFiles` に `src/settings.js`・`src/ui.js`（どちらも 15〜17 行・約 600 B の小さいファイル）が出るが、警告ではなく、ミニファイしていない素のソースであることは `reviewer-notes.md` の説明どおり。
    - 旧名・旧ドメイン: 展開したパッケージを `biblioflow|pathvector` で検索し、`src/api.js`・`src/background.js` のコメント 3 箇所と内部エラーメッセージ 1 箇所（`not a BiblioFlow API response`。UI はエラーコードから文言を出すので利用者には表示されない）に残っていたので Biblitide に直した。修正後はパッケージ内 0 件。掲載文面（`extension/store/listing-{en,ja}.md`・`privacy.md`・`reviewer-notes.md`）の旧名は「旧 BiblioFlow Clipper」の説明と、インストーラの実在する既定値（`~/biblioflow`、`BIBLIOFLOW_SEMANTIC_SEARCH`、コンテナ `biblioflow-api`）だけで、直さない。
    - 提出前に残るもの: スクリーンショットの撮り直し（`extension/store/screenshots/capture/CAPTURE.md`、旧名が写っている）、R11 の Firefox 実機確認、公開ページ `https://biblitide.storydrift.dev/privacy` の内容が `privacy.md` と一致していることの確認、提出時点の main で上の手順をやり直すこと。

---

## 要件

### Part A: `biblioflow-mcp` の PyPI パッケージ化

- [x] R1: **`mcp/pyproject.toml` と同梱ファイルの整備**:
  - `mcp/LICENSE`（ルート `LICENSE` と同一の MIT 本文）を配置し、`pyproject.toml` に `license = "MIT"`・`license-files = ["LICENSE"]` を明記する（sdist と wheel の `.dist-info/licenses/` の両方にライセンスが入るようにする）。
  - `[project.urls]`（`Homepage`, `Repository`, `Issues`, `Changelog`）、`keywords`、`classifiers`、`authors = [{ name = "storydrift" }]`（個人メールアドレスは入れない）を追記する。
  - `[tool.hatch.build.targets.sdist]` で配布対象を明示（`src/biblioflow_mcp`, `README.md`, `LICENSE`, `pyproject.toml`）し、`uv.lock` や開発用ファイルが不要に混入しないようにする（`tests/` を含めるかは保守者の判断に従う）。
- [x] R2: **PyPI 向け `mcp/README.md` の充実**:
  - 単体で導入できるよう、概要、`uvx` / `pipx` / Claude Code（`claude mcp add`）での登録例（PyPI 公開前は `README.md` と同じ `git+` 形式を案内し、公開後に R6 で `uvx biblioflow-mcp` へ切替）、必要な環境変数（`BIBLIOFLOW_URL`, `BIBLIOFLOW_TOKEN`, 任意の `CF_ACCESS_CLIENT_ID` / `CF_ACCESS_CLIENT_SECRET`）、提供ツール一覧、プライバシー・プロンプトインジェクション対策（`<paper_context>`）、リポジトリとセキュリティ報告先（`SECURITY.md`）へのリンクを英語で記載する。
- [x] R3: **CI でのパッケージビルド・スモーク検査（`ci.yml` の `mcp` ジョブ）**:
  - `uv build` で sdist と wheel を生成し、生成物のバージョンが `VERSION`（PEP 440 正規化後）と一致すること、wheel 内に `LICENSE` と `biblioflow_mcp` が含まれること、隔離環境への wheel インストール後に `biblioflow-mcp` エントリポイントが起動できること（環境変数未設定時に終了コード 2 で期待どおりエラー終了するスモーク確認）を検査する。
- [x] R4: **VERSION 同期とプレリリース（`-rc.N`）の扱い**:
  - 版の単一ソースは引き続きルートの `VERSION` と `scripts/version.py` とする（`mcp/pyproject.toml` と `mcp/uv.lock` はすでに同期済み）。
  - `-rc.N` タグは PyPI へ自動公開しない方針とする（安定版 `vX.Y.Z` のみを PyPI 公開対象とする）。
- [x] R5: **Trusted Publishing（OIDC）ワークフロー（`.github/workflows/publish-mcp.yml`）の設計・追加**:
  - 2027-01-01 の確認（読み取りだけ）: GitHub Environment `pypi` は保護ルール `required_reviewers` と `branch_policy`（許可はタグ `v*.*.*` だけ）付きで作成済み（`gh api repos/storydrift/biblitide/environments`）。`publish-mcp.yml` はタグ push で `v0.5.1`（run `52699978294`）・`v0.5.2`（`52909731049`）・`v0.5.3`（`52958879652`）の 3 回とも成功。PyPI JSON API では `biblioflow-mcp` に `0.5.1`（2026-12-30）・`0.5.2`（2026-12-31）、`biblitide-mcp` に `0.5.3`（2026-12-31）があり、Pending Publisher の登録と公開の承認は済んでいる。PyPI に最初に出した版は `v0.5.1`（`v0.5.0` は出していない。推奨案のとおり）。
  - 長期保存の PyPI API トークンは使わず、GitHub Actions の OIDC Trusted Publishing（`pypa/gh-action-pypi-publish`、コミット SHA 固定）を使う。
  - **トリガー（2026-12-30 確定）**: 安定タグの push（`v*.*.*` かつ `!*-*`、ワークフロー内でも `^vX.Y.Z$` を検証）で自動起動し、`publish` ジョブは GitHub Environment `pypi` の Required reviewers で保守者が承認したときだけ実行する。`workflow_dispatch`（対象タグを入力）は再実行・初回公開用の予備として残す（同じ承認ゲートを通る）。`release: published` は使わない（タグの push で始まり、承認が公開の唯一の関門になるため）。
  - **ジョブ分離とセキュリティ**（`specs/security-baseline.md`・`zizmor` 準拠）:
    1. `build` ジョブ（`permissions: contents: read`）: 指定タグをチェックアウト（`persist-credentials: false`）、`scripts/version.py check --tag` でタグと `VERSION` の一致を検証、`uv build` で sdist / wheel を生成してアーティファクトにアップロード。
    2. `publish` ジョブ（`needs: build`、`environment: name: pypi`、`permissions: id-token: write`）: アーティファクトを取得し、`pypa/gh-action-pypi-publish`（SHA 固定）で PyPI へ公開する（PEP 740 attestation 有効）。
  - **注意**: ワークフローと `pypa/gh-action-pypi-publish`（SHA 固定）の採用は 2026-12-30 に確定。PyPI の Pending Publisher 登録と GitHub Environment `pypi` の作成（Required reviewers）は保守者の残作業のため未チェック。Environment がない間にタグを push すると、`publish` ジョブは Environment を自動作成してしまい承認ゲートなしで走る（Pending Publisher も未登録なら OIDC で失敗する）ので、**Environment の作成と Pending Publisher の登録を、次の安定タグの push より先に**行う。
- [x] R6: **導入ドキュメントの更新（PyPI 公開後）**:
  - 2027-01-01 の確認: `README.md`（「Search, embeddings and MCP」）と `mcp/README.md` は `uvx biblitide-mcp` を案内し、未公開の `main` を試す手順として `uvx --from "git+https://github.com/storydrift/biblitide#subdirectory=mcp" biblitide-mcp` を併記済み。`RELEASING.md` には、タグ push 後の `pypi` Environment の承認（3 章）と公開後の PyPI ページ・`uvx` 起動の確認（4 章）、基準 6 のうち PyPI 分が済んだことを、この同期の PR で足した。
  - `README.md` と `mcp/README.md` の MCP 導入コマンドを `uvx biblioflow-mcp`（公開後に有効化）へ更新し、未公開の `main` を試す手順として `git+...` を併記する。`RELEASING.md` に PyPI 公開の確認手順と基準 6 の状態を追記する。

### Part B: ブラウザ拡張（`extension/`）の Chrome Web Store / Firefox AMO 提出準備

- [x] R7: **Manifest 要件の充足（Chrome / Firefox 共通 + Firefox 固有）**:
  - 拡張アイコン PNG（`16×16`, `48×48`, `128×128`。必要に応じ Firefox 用 `96×96`）を `extension/icons/` に配置し、`extension/manifest.mjs` に `icons` と `action.default_icon`、`homepage_url: "https://biblioflow.pathvector.dev"` を追加する。
  - `extension/manifest.mjs` の Firefox 用 `browser_specific_settings.gecko` に `data_collection_permissions: { required: ["none"] }` を追加する（開発者側へのデータ収集・テレメトリ送信は一切ないことを宣言。`strict_min_version` は 2026-12-30 に `"140.0"`、Android は `gecko_android.strict_min_version: "142.0"` に決定）。
  - `extension/build.mjs` の `FILES` に `"icons"` を追加し、`scripts/check-extension.mjs` の `ALLOWED` に `icons/*.png` の許可パターンを追加する（依存ゼロの制約は維持）。
  - `extension/test/manifest.test.js` にアイコンファイルの存在検証と Firefox の `data_collection_permissions` 検証を追加する。
  - `-rc.N` の版で `scripts/check-extension.mjs`・`ci.yml` と `extension/build.mjs` の zip ファイル名がずれないよう、zip 名の版表記を `readVersion()` 側に揃える。
- [x] R8: **`web-ext lint` による AMO 事前検証**:
  - Firefox 向けビルド（`extension/dist/firefox` または zip）に対して `web-ext lint` がエラー 0・警告 0（`data_collection_permissions` 通知の解消を含む）で通ることを確認する。CI に入れる場合は `extension/` に依存を足さず、手順または専用ステップとして扱う。
  - 2026-12-15 の結果: `node extension/build.mjs` の後、`npx -y web-ext@10.10.0 lint --source-dir extension/dist/firefox`（Node 24.19.0、`extension/` に依存は足さない一時実行）で**エラー 0・通知 0・警告 2**。宣言前の通知（`data_collection_permissions` 未宣言）は消えた。残る警告は `KEY_FIREFOX_UNSUPPORTED_BY_MIN_VERSION`（Firefox 140 から対応のキーに対して `strict_min_version` が 128）と `KEY_FIREFOX_ANDROID_UNSUPPORTED_BY_MIN_VERSION`（Firefox for Android は 142 から）の 2 件で、拡張のコードの問題ではなく「承認時に決めること」3 の `strict_min_version` の選択による。案 A（128 のまま）なら警告 2 が残り、128〜139 では未知のキーとして無視される。警告 0 にするには案 B（140.0 以上。Android も含めて 0 にするなら 142.0）が要る。判断が出るまで R8 は未完了のままにする。
  - 2026-12-30 の結果（案 B で確定）: `strict_min_version` を `"140.0"` にすると desktop の警告が消え、`KEY_FIREFOX_ANDROID_UNSUPPORTED_BY_MIN_VERSION` の 1 件が残った。`browser_specific_settings.gecko_android.strict_min_version: "142.0"` を足して、`npx -y web-ext@10.10.0 lint --source-dir extension/dist/firefox` で**エラー 0・通知 0・警告 0**。desktop の最小を 142 にせず 140 にしたのは、Firefox ESR 140 を対象に残すため。Firefox ESR 128 以前の利用者は対象外になる（`specs/browser-extension.md`・`extension/store/reviewer-notes.md` に明記）。
- [x] R9: **ストア提出用の掲載文面・プライバシー説明・審査メモの整備（`extension/store/`）**:
  - リポジトリ内の `extension/store/`（zip には含めない、`check-extension.mjs` で除外を担保）に以下を置く:
    - `listing-en.md` / `listing-ja.md`: 拡張名、短い説明（CWS 132 文字以内）、詳細説明、カテゴリ案、サポート URL・ホームページ URL。
    - `privacy.md`: Chrome Web Store「Privacy practices」および Firefox AMO プライバシーポリシー用の開示文案（単一目的、権限ごとの正当化、リモートコード不使用、データ収集なし、ユーザーの自己ホストサーバーへの送信のみであること）。
    - `reviewer-notes.md`: CWS / AMO 審査担当者向けメモ（自己ホスト型サーバーのためインストール時ホスト権限ではなく `optional_host_permissions` を使う理由、`scripting` がクリック時のみ実行され PAT をページへ渡さない設計、ビルド変換なしの素の JS であり追加のソースアーカイブ不要であること、サーバーなしでも arXiv ページ等で抽出 UI を確認できる手順）。
- [x] R10: **ストア掲載アセット（スクリーンショット・プロモ画像）の準備**:
  - 一時テストインスタンス（偽データ・オープンアクセス論文、ローカル LLM または未設定、`specs/community.md` R5 と同じ衛生基準）でスクリーンショットを撮影し、`extension/store/screenshots/` に置く（`1280×800` PNG、2〜3 枚: 論文ページ上のポップアップ、保存完了＋BiblioFlow で開くリンク、設定画面）。
  - CWS 用の小プロモタイル（`440×280` PNG、任意だが推奨）と `128×128` ストアアイコンを用意する。
  - 個人の URL・IP・メール・実トークンが一切写っていないことを目視と `scripts/check-private-info.py` で確認する。
  - 実施（2026-12-15）: `BF_INSTANCE=biblioflow-shots` の一時インスタンス（`127.0.0.1:3190`、`EMBEDDING_PROVIDER=none`・`LLM_PROVIDER=none`、偽ユーザー `demo@example.com`、7 日の PAT）に、ヘッドレス Chromium（Playwright の公式コンテナ。リポジトリの依存には入れていない）で `extension/dist/chrome` を読み込み、arXiv のオープンアクセス論文（1810.04805）を実際に PDF つきで保存して撮影した。`01-popup-on-paper.png`（検出結果のポップアップ）、`02-saved-open-in-biblioflow.png`（保存完了と「Open in BiblioFlow」）、`03-settings.png`（設定画面と接続テスト。PAT は保存後に空になる password 欄で、値は写っていない）、`promo-small-440x280.png`（アイコンと掲載文の短い説明だけ）。
  - 撮り方の制約: ヘッドレスではツールバーのポップアップを画面ごと撮れない（`chrome.action.openPopup()` は成功するがページとして取れない）ため、ポップアップは `popup.html` をタブで開き、撮影用のハーネスで `tabs.query` の「アクティブなタブ」を論文のタブに向けて動かした。権限ダイアログを出さないよう、撮影用のコピーの manifest にだけ `host_permissions`（一時インスタンスと arXiv）を足した（配布物の manifest は変えていない）。01・02 は論文ページとポップアップの実際のキャプチャを重ねたもので（背景を少し暗くし、影を付けただけ。UI は描いていない）、ブラウザのツールバーは写っていない。
  - ストアアイコン（`128×128`）は `extension/icons/icon-128.png` をそのまま使う。
  - `scripts/check-private-info.py` は `*.png` を検査しない（`SKIP_FILES`）ため、画像は目視で確認した（写るのは `http://localhost:3190`、ワークスペース名 `Personal`、arXiv の公開情報だけ）。PNG にテキストのチャンクがないことも確かめた。
- [ ] R11: **公開前の実機動作確認（未確認項目の解消）**:
  - `specs/browser-extension.md` で未確認となっていた **Firefox 実機での動作**（`optional_host_permissions` の許可ダイアログ、arXiv / PLOS 等の OA 論文の PDF つき保存、未購読ページの wishlist 保存、接続テスト）を確認し、結果を記録する（切り分け・手順・記録テンプレートは下の「Firefox R11 事前確認の手順」を参照）。

---

## Firefox R11 事前確認の手順（自動化／手動の切り分け）

v1.0 基準 6-3（Firefox AMO）に向けて、R11 のうちコマンドで自動検証できる範囲と Firefox 実機での手動確認が必須な範囲を切り分け、手動確認の手順と記録の形をまとめる。AMO への提出・アカウント操作は含まない。

### 自動化できる部分と手動でしかできない部分の切り分け

| 観点 | 自動化できる部分（既存コマンド・CI） | 手動でしかできない部分（Firefox 実機） |
|---|---|---|
| manifest・権限境界・秘密隔離・配布 zip | `node --test 'extension/test/*.test.js'`（30 件: MV3、`permissions`、インストール時 `host_permissions` なし、Firefox の `gecko.id` / `data_collection_permissions`、PAT 非露出、抽出・保存フロー）、`node extension/build.mjs`、`node scripts/check-extension.mjs`（依存ゼロ・zip 内 20 ファイルのホワイトリスト検査） | — |
| AMO 静的検証（R8） | `npx -y web-ext@10.10.0 lint --source-dir extension/dist/firefox`（依存を足さない一時実行） | — |
| ホスト権限ダイアログ（`optional_host_permissions`） | `options.js` で `permissions.request` を呼ぶ構造・manifest 宣言のみ | 実機 Firefox で許可ダイアログが対象 1 オリジンだけで出ること、拒否時に保存・通信せずエラー表示になること、許可後に通信できること |
| 接続テスト | API クライアントの正常・エラー分類テスト（`flow.test.js`）。一時インスタンス＋自動ブラウザでも一部疎通は可 | 実機 Firefox のオプション画面から「接続を試す」で正常 PAT / 誤った PAT（必要なら Cloudflare Access Cookie）を確認すること |
| OA 論文の PDF つき保存 | fixtures によるメタタグ抽出・保存ロジック（`extract.test.js` / `flow.test.js`） | 実機 Firefox のツールバーポップアップから arXiv / PLOS 等の実ページで PDF を取得し、`/api/v1/papers/upload` で保存して閲覧できること |
| 未購読ページの wishlist 保存 | PDF 取得失敗時の `metadata-only` フォールバック（`flow.test.js`） | 実機 Firefox で未購読の出版社ページを開き、PDF 取得失敗時に wishlist 保存＋理由表示になること |

### 手動確認の手順（Firefox 実機）

#### 前提
- リポジトリルートで以下がすべて通っており、`extension/dist/firefox/manifest.json` が生成されていること:
  - `node --test 'extension/test/*.test.js'`
  - `node extension/build.mjs`
  - `node scripts/check-extension.mjs`
- 検証用の BiblioFlow インスタンス（ローカルまたは `BF_INSTANCE` を分けた一時インスタンス、例: `http://127.0.0.1:<FRONTEND_PORT>`。本番データは使わない）が稼働しており、検証用ユーザーの PAT（スコープ `read:papers`・`write:papers`、短い有効期限）を発行済みであること。
- 実機の Firefox（できれば拡張未導入のプロファイル。確認に使った Firefox の版を控える）。

#### 操作と期待結果
1. **一時アドオンの読み込み**
   - 操作: Firefox で `about:debugging#/runtime/this-firefox` を開き、「一時的なアドオンを読み込む…」から `extension/dist/firefox/manifest.json` を選択する。
   - 期待結果: エラーなく「BiblioFlow Clipper」が読み込まれ、読み込み時点でサイトアクセス権限のダイアログは出ない。
2. **ホスト権限ダイアログ（拒否 → 許可）と設定保存**
   - 操作: 拡張の設定画面（`options.html`）を開き、検証用 BiblioFlow の URL と PAT を入力して「設定を保存」を押す。1 回目は権限ダイアログを**拒否**し、2 回目は**許可**する。
   - 期待結果:
     - ダイアログは入力した 1 オリジンのみのアクセス権限を求める。
     - 拒否時は「このサーバーへの通信が許可されませんでした。」（EN: `Permission to contact this server was not granted.`）が出て設定は保存されない。
     - 許可時は「保存しました。」（EN: `Saved.`）が出て、PAT 入力欄は空になり保存済みプレースホルダへ切り替わる。
3. **接続テスト（正常系・異常系）**
   - 操作: 設定画面で「接続を試す」を押す。次に誤った PAT を一時的に入力して「接続を試す」を押し、確認後に正しい PAT で再保存する。
   - 期待結果:
     - 正しい PAT で「接続できました。見えるワークスペースは N 件です。」（EN: `Connected. N workspace(s) visible.`）が出る。
     - 誤った PAT で「API トークンが拒否されました。」（EN: `The API token was rejected...`）が出る。
4. **OA 論文の PDF つき保存**
   - 操作: arXiv のアブストラクトページ（例: `https://arxiv.org/abs/1706.03762`）または PLOS 等の公開 OA 論文ページを開き、ツールバーボタンから検出情報（タイトル・著者・年・識別子・PDF 候補）と保存先ワークスペースを確認して「保存」を押す。
   - 期待結果: 「新しい論文として保存しました。」（EN: `Saved as a new paper.`）と「BiblioFlow で開く」リンクが出て、リンク先の BiblioFlow で PDF が表示できる。
5. **未購読ページの wishlist 保存**
   - 操作: 購読していない出版社の論文ページ（DOI メタタグはあるが PDF が取得できないページ）を開き、ツールバーボタンから「保存」を押す。
   - 期待結果: 識別子が抽出され、「読みたいリストに保存しました。 PDF は取れませんでした（…）。」（EN: `Saved to your wishlist. The PDF could not be fetched (...).`）と「BiblioFlow で開く」リンクが出て、リンク先で wishlist として登録されている。
6. **任意確認（環境がある場合）**
   - 既存 wishlist 論文の PDF 取得可能ページから保存し、「ライブラリにある論文と一致したので、PDF を紐付けました。」（`result_matched`）になること。
   - Cloudflare Access の内側にある環境を使う場合、Access にログイン済みの Firefox タブからそのまま接続テスト・保存が通ること。

#### 記録の形（個人情報・秘密値なし）

実施後、以下を埋めて本書の R11（および必要に応じ `specs/browser-extension.md` の「結果」）へ記録する。**実ホスト名・LAN IP・メールアドレス・PAT・本番データの情報は書かないこと。**

```markdown
- R11 実施記録（YYYY-MM-DD）:
  - 環境: Firefox <版> / <OS>、BiblioFlow Clipper <VERSION>（`extension/dist/firefox`）、接続先: ローカル一時インスタンス（または Cloudflare Access 検証環境）
  - ホスト権限ダイアログ: 1 オリジンのみ要求 / 拒否時エラー確認 / 許可後保存 OK
  - 接続テスト: 正しい PAT OK（ワークスペース N 件）/ 誤った PAT 拒否 OK
  - OA 論文の PDF つき保存: <サイト種別例: arXiv / PLOS> OK（PDF 閲覧確認）
  - 未購読ページの wishlist 保存: <サイト種別> OK（理由表示確認）
  - 所見・問題: なし（あれば個人情報・ホスト名を除いて記載）
```

### 残っている論点
- ~~`strict_min_version` の判断~~: 2026-12-30 に `"140.0"`（Android は `"142.0"`）で決定（R8）。R11 の実機確認は Firefox 140 以降で行う。

---

## 審査リスクと対策（Chrome Web Store / Firefox AMO）

| リスク | 該当ストア | 対策 |
|---|---|---|
| `optional_host_permissions: ["https://*/*", "http://*/*"]` が広範囲として追加審査・差し戻しになる | CWS / AMO | インストール時権限（`host_permissions`）ではなく実行時オプション権限であり、設定画面でユーザーが入力した**自己ホストサーバー 1 オリジンだけ**を要求する設計であることを、CWS の権限理由欄・AMO の Reviewer Notes に明記する。 |
| `scripting` + `activeTab` でページ内から PDF を `fetch` する挙動の審査質問 | CWS / AMO | 常駐 `content_scripts` はなく、ツールバーボタン押下時のみ単発実行されること、PAT や Cloudflare Access シークレットはページ側スクリプトへ一切渡さないこと（`manifest.test.js` で自動検証）を説明する。 |
| 審査担当者が手元に BiblioFlow サーバーを持たないため動作確認できない | CWS / AMO | デモ環境は用意しない（2026-12-30 決定）。`reviewer-notes.md` に、サーバーなしで確認できる範囲、ローカルにサーバーを立てる手順（`install.sh`・ユーザー作成・PAT 発行）、保存までのテスト手順、スクリーンショットとの対応表、権限の理由をまとめた。 |
| Firefox AMO の `data_collection_permissions` 未宣言によるリジェクト | AMO | R7 で `browser_specific_settings.gecko.data_collection_permissions: { required: ["none"] }` を宣言し、`web-ext lint` エラー 0・警告 0 を確認した（R8、2026-12-30）。ユーザーが指定した自身のサーバーへの送信は「開発者によるデータ収集」ではない旨をプライバシーポリシーと審査メモに明記する。 |
| 難読化・外部スクリプト疑い（AMO のソースコード提出要求 / CWS のリモートコード禁止） | CWS / AMO | 依存ゼロ・トランスパイルなし・ミニファイなしの素の ES modules であり、公開 GitHub リポジトリ（MIT）と同一であることを明記する。`scripts/check-extension.mjs` の存在も根拠になる。 |
| CWS のデベロッパー登録・本人確認・EU DSA（Trader 区分） | CWS | 保守者アカウント側の手続き。無料・非商用の個人／OSS 配布として適切な区分を選択する。 |
| プライバシーポリシーの公開 URL 必須 | CWS / AMO | `https://biblitide.storydrift.dev/privacy` に公開済み（2026-12-30。旧ドメインからはリダイレクト。掲載文面・審査メモは新ドメインを記載）。`extension/store/privacy.md` を変えたら公開ページも同じ内容に更新する。 |
| CWS「Privacy practices」のデータ使用の申告と挙動の不一致による差し戻し | CWS | 案 A で確定（2026-12-30）: 送信先は利用者自身のサーバーだけだが、`Website content` と `Authentication information`（PAT・Cloudflare Access のサービストークン）にチェックする。回答は `extension/store/cws-privacy-form.md`、同じ説明を `privacy.md` に書いた。 |

---

## 保守者のアカウント・承認が必須の作業（エージェントは実施しない）

以下は外部アカウント・課金・公開操作・新規ワークフロー追加を含むため、エージェントは実行せず、すべて保守者の明示承認または手動操作で行う。

1. **この spec の承認**（`LOOP.md` の `dist-clients` の `waiting` を解消する判断、および下記の「承認時に決めること」の確定）。
2. ~~新規ワークフロー・新規 Action の承認~~: `.github/workflows/publish-mcp.yml`（タグ push＋Environment `pypi` の承認ゲート）と `pypa/gh-action-pypi-publish`（SHA 固定）は 2026-12-30 に確定。
3. **PyPI 側の準備と公開**:
   - PyPI アカウント作成・2FA 有効化・パッケージ名 `biblioflow-mcp` の空き確認。
   - PyPI の Trusted Publishers（Pending Publisher）登録（リポジトリ `storydrift/biblioflow`、ワークフロー `publish-mcp.yml`、環境 `pypi`）。
   - GitHub リポジトリ設定での `pypi` Environment 作成と Required reviewers 設定。
   - 初回および各リリース時の公開承認（および公開後の `uvx biblioflow-mcp` 動作確認）。
4. **Chrome Web Store 側の準備と提出**:
   - Chrome Web Store デベロッパーアカウント登録（初回 $5・本人確認・EU DSA 設定）。
   - `biblitide-clipper-chrome-<version>.zip` のアップロード、掲載文面・プライバシー開示・アセットの入力、審査提出・差し戻し対応。
5. **Firefox AMO 側の準備と提出**:
   - Mozilla Add-ons (AMO) デベロッパーアカウント作成。
   - `biblitide-clipper-firefox-<version>.zip` のアップロード、掲載文面・プライバシーポリシー・審査メモの入力、審査提出・差し戻し対応。
6. **プライバシーポリシー公開ページ**: `https://biblitide.storydrift.dev/privacy` に公開済み（2026-12-30）。`extension/store/privacy.md` を変えたときの公開ページの更新（`biblioflow-web` の `main` マージ＝本番サイト公開）は毎回保守者承認。2026-12-30 の PR で「Data the Extension Handles on Your Behalf」節を足したので、提出前に公開ページへ反映が要る。

---

## スコープ外
- PyPI・Chrome Web Store・Firefox AMO への**実際の公開・提出・アカウント作成**（保守者の承認と手動操作で実施）。
- Chrome Web Store / Firefox AMO への CI からの自動アップロード（ストアの認証鍵管理・初回審査通過前の自動化は行わず、まずは手動アップロードで実績を作る）。
- TestPyPI への自動公開（必要なら後から追加）。
- Safari 拡張・モバイルブラウザ対応、拡張の機能追加（複数論文の一括保存など）。
- `biblioflow-web` 側のドキュメント更新（別リポジトリの PR として実施）。
- MCP SDK 2.x へのメジャー更新（`LOOP.md` の方針どおり v1 基準の後に別途検討）。

---

## 受け入れ基準

### 実装・準備 PR の完了条件（公開前）
- [x] `cd mcp && uv build` で sdist と wheel がエラーなく生成され、バージョンが `VERSION` と一致し、wheel 内に `LICENSE` と `biblioflow_mcp` が含まれる。
- [x] 生成した wheel を隔離環境にインストールし、`biblioflow-mcp` コマンドがエントリポイントとして実行できる（CI の `mcp` ジョブで自動検証）。
- [x] `mcp/README.md` に導入手順（PyPI 公開前は `git+` 形式、公開後に R6 で `uvx biblioflow-mcp` へ切替）・環境変数・ツール一覧・セキュリティ説明が単体で完結して書かれている。
- [x] `scripts/version.py check` が通る。
- [x] `.github/workflows/publish-mcp.yml` が `zizmor`（全 Action の SHA 固定、`persist-credentials: false`、ジョブ分離、最小権限）を通る（安定タグ push ＋ `workflow_dispatch`、Environment `pypi` の承認ゲート。2026-12-30 確定）。
- [x] `extension/manifest.mjs` にアイコン定義（16/48/128）、`homepage_url`、Firefox の `data_collection_permissions: { required: ["none"] }` が入り、`node --test 'extension/test/*.test.js'` が通る。
- [x] `node extension/build.mjs` で Chrome / Firefox の zip が生成され、`node scripts/check-extension.mjs`（依存ゼロ・zip 内ファイルホワイトリスト、store 素材の混入なし）が通る。
- [x] Firefox 向けビルドに対して `web-ext lint` がエラー 0・警告 0 で通る（2026-12-30、0.5.3 でも 2027-01-01 に再確認）。
- [x] `extension/store/` に EN/JA の掲載文面・プライバシー開示文案・審査担当者向けメモ・スクリーンショット（`1280×800`）が揃い、`scripts/check-private-info.py` が通る（個人情報・実ホスト名・トークンの写り込みなし）。
- [ ] Firefox 実機での動作確認（ホスト権限許可・OA 論文の PDF つき保存・未購読論文の wishlist 保存）が完了し、記録されている。

### v1.0 基準 6 の達成条件（保守者による公開後）
- [x] PyPI に `biblitide-mcp`（旧称 `biblioflow-mcp`）のページが公開されており、一般環境から `uvx biblitide-mcp` で起動できる（2027-01-01、版 `0.5.3`、`https://pypi.org/project/biblitide-mcp/` HTTP 200・隔離環境 `uvx --isolated --no-cache --no-config --directory /tmp biblitide-mcp` で環境変数未設定時の終了コード `2` 起動スモークを確認。実サーバー接続・PAT 使用なし）。
- [ ] Chrome Web Store に「BiblioFlow Clipper」が公開されており、ストアからインストールして保存できる。
- [ ] Firefox Add-ons (AMO) に「BiblioFlow Clipper」が公開されており、AMO からインストールして保存できる。
- [ ] `README.md` の導入手順（`uvx biblioflow-mcp`・各ストアのリンク）と `RELEASING.md` の基準 6 ステータスが更新されている。（2027-01-01: `uvx biblitide-mcp` と、`RELEASING.md` の基準 6 の PyPI 分は更新済み。残りは各ストアのリンクと、ストア公開後に基準 6 を Done にすること）

---

## 承認時に決めること（2026-12-30 に確定）
保守者指示（2026-12-30「通らない要因はどんどん排除して」、推奨案で進めてよい）により、次のとおり確定した。
1. **PyPI 公開ワークフローのトリガー**: 安定タグ（`vX.Y.Z`）の push で自動起動し、GitHub Environment `pypi` の Required reviewers の承認で公開する。`workflow_dispatch` は予備（R5）。Environment `pypi` の作成と PyPI の Pending Publisher 登録は保守者の残作業（`specs/mcp-pypi-publishing.md` Step B・C）。
2. **プライバシーポリシーの公開 URL**: `https://biblitide.storydrift.dev/privacy`（2026-12-30 公開済み）。
3. **Firefox の `strict_min_version`**: `"140.0"`、Android は `gecko_android.strict_min_version: "142.0"`（`web-ext lint` 警告 0。Firefox ESR 128 以前は対象外）。
4. **拡張のアイコンデザイン**: R7 で `extension/icons/` を用意済み。
5. **ストア審査時のデモ環境**: 用意しない。`extension/store/reviewer-notes.md`（サーバーなしの確認・ローカルでの立て方・テスト手順・スクリーンショットの対応表・権限の理由）で審査してもらう。
6. **CWS のデータ使用の申告**（追加の論点）: 案 A。`Website content` と `Authentication information` にチェックする（`extension/store/cws-privacy-form.md`）。

### まだ保守者の判断が要るもの
- ~~**PyPI に最初に出す版**~~（解決済み、2027-01-01 に確認: 推奨案どおり `v0.5.1` で初回公開し、`v0.5.0` は出していない）（`specs/mcp-pypi-publishing.md` Step A）: 既存タグ `v0.5.0` は PyPI 向けのメタデータ改善（#325）より前で、`mcp/README.md` に「not published to PyPI yet」の注記が残る。タグ push が公開の起点になったので、どのタグから公開するかで PyPI のページの内容が決まる。推奨: 次の安定タグ（`v0.5.1` など）で初回公開し、`v0.5.0` は workflow_dispatch で出さない。注記はそのタグの前に `uvx biblioflow-mcp` 向けに直す（R6 の前倒し）。
- **公開済みプライバシーページの更新**: `extension/store/privacy.md` に足した節（取り扱うデータの 2 区分）を `biblioflow-web` に反映するか。CWS の申告（案 A）と公開ポリシーの記述が揃っていないと差し戻しの理由になりうるため。推奨: 提出前に反映する（`biblioflow-web` のマージは本番公開なので保守者の承認が要る）。

---

## 付録: ストア掲載・プライバシー開示の文案（たたき台）

### 単一目的（Chrome Web Store "Single purpose" 欄）
> Save bibliographic metadata and PDFs of academic papers from the active browser tab to the user's own self-hosted BiblioFlow server when the user clicks the toolbar button.

### 短い説明（132 文字以内）
- **EN** (61 chars): `Save the paper you are reading to your own BiblioFlow server.`
- **JA**: `読んでいる論文の書誌情報と PDF を、自分の BiblioFlow サーバーに 1 クリックで保存します。`

### 権限の正当化（Chrome Web Store 申請フォーム用）
- **`activeTab`**: Reads the active tab's URL, title, and bibliographic meta tags (`citation_*`, `dc.*`, `prism.*`) only when the user explicitly clicks the extension toolbar button.
- **`scripting`**: Executes a one-shot script in the active tab on user click to extract bibliographic metadata and fetch the paper's PDF using the user's own browser session. No persistent content scripts are injected, and no credentials or API tokens are ever exposed to web pages.
- **`storage`**: Stores the user's BiblioFlow server URL, personal access token, optional Cloudflare Access service token, maximum PDF size, and last selected workspace locally in the extension's local storage area. Nothing is synced to external clouds.
- **`optional_host_permissions` (`https://*/*`, `http://*/*`)**: BiblioFlow is self-hosted, so each user's server URL is different and unknown at build time. The extension requests host permission at runtime only for the single origin entered by the user in Settings; no host permissions are requested at install time.
- **Remote code**: Not used. The extension consists solely of plain local JavaScript (ES modules) with zero third-party dependencies.

### プライバシー開示の要約（CWS / AMO 共通）
- **収集するデータ**: 開発者および第三者へ送信・収集するデータは一切ありません（アナリティクス、テレメトリ、閲覧履歴の送信なし）。
- **ローカル保存**: 設定画面で入力した BiblioFlow サーバー URL、Personal Access Token、任意の Cloudflare Access サービストークン、最大 PDF サイズ、前回選択したワークスペースのみをブラウザ拡張のローカル保存領域に保存します。
- **通信先**: ユーザーがツールバーボタンを押したときに限り、現在のタブの PDF 取得と、ユーザーが設定した自身の BiblioFlow サーバーへの送信（`/api/v1/workspaces`, `/api/v1/papers/upload`, `/api/v1/papers/metadata-only`）だけを行います。
