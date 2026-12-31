# 改名に伴う配布チャネルの移行準備（BiblioFlow → Biblitide、屋号 Storydrift）

> 作成: 2026-12-31。状態: **準備のみ（実行していない）**。
> 決定済み: 屋号（作者・販売者・ストアの開発者名）を **Storydrift**、製品名を **Biblitide** にする。
> この文書は、配布チャネルごとに「今どうなっているか」「何を変えるか」「保守者が手で行う手順」「決めること」をまとめる。**公開・提出・外部への連絡・投稿・価格の変更は、この文書の範囲外で、毎回保守者の承認と操作が必要**（`specs/agent-workflow.md`）。
> コード・リポジトリ内の名前（パッケージ名、コンテナ名 `biblioflow-*`、環境変数 `BIBLIOFLOW_*`、Cookie `bf_session`、PAT 接頭辞 `bf_pat_` 等）の改名は別の spec で扱う。ここでは、それらを前提にする箇所だけ書く。

---

## 0. 現状（2026-12-31 時点）

| チャネル | 現在の名前・場所 | 状態 |
|---|---|---|
| PyPI | `biblioflow-mcp`（コマンド `biblioflow-mcp`、モジュール `biblioflow_mcp`） | 公開済み。Trusted Publishing（`publish-mcp.yml`、Environment `pypi`）。`specs/mcp-pypi-publishing.md` |
| Chrome Web Store | **BiblioFlow Clipper** | 審査中（README・`docs/quickstart.md`）。`specs/extension-store-listing.md` |
| Firefox Add-ons (AMO) | **BiblioFlow Clipper**（`gecko.id` `{6e3f1c52-8b7a-4d4e-9a55-3b1c0a7d2f10}`） | 審査中 |
| BOOTH | `https://pathvector.booth.pm/items/9572186` | 公開中（JANOG の配布物から QR でリンク） |
| サイト | `https://biblioflow.pathvector.dev`（`install.sh` の配信、プライバシーポリシー `/privacy`） | 公開中。拡張の `homepage_url` とストアのプライバシーポリシー URL がここを指す |
| GitHub | 組織・リポジトリとも**改名済み**: `storydrift/biblitide`（旧 `pathvector-studio/biblioflow` / `storydrift/biblioflow` からは GitHub が転送する） | PyPI の既存の Trusted Publisher は旧 owner / repo 名で登録されている（§2.3） |
| 連絡先 | 屋号のドメインのメールはまだない。旧屋号の `info@pathvector.dev`（転送のみ）は移行後も転送を維持する（§5.4） | `CODE_OF_CONDUCT.md`・`SECURITY.md`・ストアの開発者連絡先は、新しいアドレスができたら差し替える |

---

## 1. 順番（依存関係）

1. **ドメインとメール**（§5）。ストアの開発者連絡先・PyPI のアカウントのメール・告知の問い合わせ先がこれに依存する。
2. **製品サイトの新 URL**を決めて用意する（§7 の決めること 1）。拡張の `homepage_url`・プライバシーポリシー URL・PyPI の `project.urls`・`install.sh` の配信元が依存する。旧サイトからはリダイレクトを残す。
3. **リポジトリ内の改名**（別 spec）を main に入れる。PyPI の新パッケージと拡張の新しい版は、このコミットからタグで作る。
4. **PyPI**（§2）→ **拡張**（§3）→ **BOOTH**（§4）。PyPI はタグの push で公開されるので、新しい名前の Pending Publisher を先に登録しておく。
5. **告知**（§6）は、新しい名前で入手できる状態（少なくとも PyPI とサイト）になってから。

---

## 2. PyPI: `biblitide-mcp` の公開と `biblioflow-mcp` からの移行

PyPI のプロジェクト名は変更できない。新しいプロジェクト `biblitide-mcp` を作り、旧 `biblioflow-mcp` は案内だけを出す最後の版を公開してから止める。

### 2.1 リポジトリ側（準備 PR で更新済み／未公開）
- `mcp/pyproject.toml`: `name = "biblitide-mcp"`、`description`・`keywords` を新名（旧名併記）へ、`[project.scripts]` に `biblitide-mcp`、モジュールは `biblitide_mcp`、`authors` を `Storydrift` に、`[project.urls]` の GitHub URL を `https://github.com/storydrift/biblitide` に更新済み（`Homepage` は新サイト公開まで `https://biblioflow.pathvector.dev` を据え置き）。
- 環境変数 `BIBLITIDE_URL` / `BIBLITIDE_TOKEN` を優先しつつ、旧名 `BIBLIOFLOW_URL` / `BIBLIOFLOW_TOKEN` も受け付けて `stderr` に 1 行の移行案内を出すように対応済み。
- `scripts/check-mcp-dist.py`・`scripts/version.py`・`.github/workflows/ci.yml`・`.github/workflows/publish-mcp.yml` のパッケージ名・成果物名（`biblitide_mcp-X.Y.Z-*`）・`environment.url`（`https://pypi.org/p/biblitide-mcp`）を更新済み。
- `README.md`・`mcp/README.md`・`docs/quickstart.md`・`LOCAL_DEV.md`・`scripts/with-env.sh`・`scripts/dev-setup.sh`・`.env.example` の参照を `biblitide-mcp` に更新済み。

### 2.2 保守者の手順: Trusted Publisher の登録（新プロジェクト）
- [ ] <https://pypi.org/project/biblitide-mcp/> が 404（未取得）であることを確認する。取られていたら名前を決め直す（タイポスクワット対策として、取得後すぐ公開まで進める）。
- [ ] PyPI の **Your account → Publishing → Add a new pending publisher** に登録する。API トークンは発行しない。
  - PyPI Project Name: `biblitide-mcp`
  - Owner: `storydrift`（改名後の組織名。OIDC のクレームは現在の owner / repository 名で発行されるので、旧名 `pathvector-studio` で登録すると交換に失敗する）
  - Repository name: `biblitide`（改名後のリポジトリ名。旧名 `biblioflow` のままだと OIDC 交換に失敗する）
  - Workflow name: `publish-mcp.yml`
  - Environment name: `pypi`
- [ ] GitHub の Environment `pypi`（Required reviewers・タグ `v*.*.*` のみ）はそのまま使える。名前を変える場合は、**タグを push する前に**新しい Environment を同じ保護ルールで作る（存在しない Environment は保護なしで自動作成されるため。`specs/mcp-pypi-publishing.md` Step C）。
- [ ] PyPI の組織（Organization）を `Storydrift` で作るか決める（決めること 5）。作るなら、公開後に `biblitide-mcp` を組織へ移す。
- [ ] 初回公開はタグの push → `build` の成果物確認 → `pypi` の承認。公開後、一般環境で `uvx biblitide-mcp`（環境変数なしで終了コード 2）と実インスタンスへの疎通を確かめる。

### 2.3 保守者の手順: 旧 `biblioflow-mcp` の扱い
推奨: **案内用の最後の版**を 1 つ出し、その後プロジェクトを Archive する。旧版は Yank しない（固定している利用者の環境を壊さないため）。

- [ ] 旧名で最後の版（例: 新パッケージと同じ版番号）を公開する。中身は次のどちらか（決めること 6）:
  - 案 A（推奨）: `dependencies = ["biblitide-mcp>=X.Y.Z"]` だけを持つ薄いパッケージ。`biblioflow-mcp` コマンドは起動時に stderr に移行の案内を 1 行出してから `biblitide_mcp` の `main` を呼ぶ。`uvx biblioflow-mcp` の利用者がそのまま動き続ける。
  - 案 B: 起動すると案内だけを出して終了コード 2 で止まる。確実に気づくが、設定を直すまで MCP が使えなくなる。
- [ ] **先に旧プロジェクトの Trusted Publisher を直す**: `biblioflow-mcp` の Publisher は Owner `pathvector-studio` で登録されているが、組織はすでに `storydrift` に改名済みなので、そのままでは旧名の版も公開できないおそれが高い（PyPI は owner 名で照合する）。`biblioflow-mcp` の **Manage → Publishing** で Owner `storydrift`（repo・workflow・Environment は実際の値）の Publisher を足し、旧い登録を消す。新旧どちらの版を出す前にも必要。
- [ ] 最後の版を出す経路を決める（改名後の `publish-mcp.yml` は `biblitide-mcp` を作るので、旧名の版は別のワークフローか、同じワークフローの入力で切り替える。実装は改名 spec）。
- [ ] 公開後、旧プロジェクトの Trusted Publisher を削除し、PyPI の **Settings → Archive project** で Archive する（新しい版を受け付けなくなり、ページに Archive の表示が出る）。Archive はあとから戻せる。
- [ ] `README.md` の PyPI リンク・`mcp/README.md`・`docs/` の `uvx biblioflow-mcp` を新名に直す（改名 spec）。

### 2.4 旧 `biblioflow-mcp` の README（PyPI のページ）に載せる案内文案
最後の版の `README.md` にする。英語を先に、日本語を後に置く。

```markdown
# biblioflow-mcp has moved to biblitide-mcp

BiblioFlow is now **Biblitide** (by Storydrift). This package will receive no further updates.

Install the new package instead:

    uvx biblitide-mcp

In your MCP client settings, change the command from `biblioflow-mcp` to `biblitide-mcp`.
The environment variables `BIBLIOFLOW_URL` and `BIBLIOFLOW_TOKEN` still work (a one-line deprecation notice on `stderr` asks you to rename them to `BIBLITIDE_URL` and `BIBLITIDE_TOKEN`).

This last release only installs `biblitide-mcp` and prints a notice when it starts. Your BiblioFlow / Biblitide server, its data and your tokens are not affected.

- New package: https://pypi.org/project/biblitide-mcp/
- Changelog: https://github.com/storydrift/biblitide/blob/main/CHANGELOG.md

---

## biblioflow-mcp は biblitide-mcp に移りました

BiblioFlow は **Biblitide**（Storydrift）に名前を変えました。このパッケージは今後更新しません。

    uvx biblitide-mcp

MCP クライアントの設定で、コマンドを `biblioflow-mcp` から `biblitide-mcp` に変えてください。サーバー・データ・トークンには影響ありません。
```

起動時の stderr の案内（案 A）:
```text
biblioflow-mcp is now biblitide-mcp. Change the command in your MCP client settings to "biblitide-mcp"; this package will not be updated.
```

---

## 3. ブラウザ拡張: 名前の変更と再審査

### 3.1 変えるもの（リポジトリ側、準備 PR で更新済み／未提出）
- `extension/_locales/{en,ja}/messages.json`: `ext_name` を **Biblitide Clipper**、`ext_description`・`action_title`・ポップアップ／設定画面の文言の「BiblioFlow」を「Biblitide」に更新済み。
- `extension/popup.html`・`extension/options.html`: タイトル・見出しを **Biblitide** に更新済み。
- `extension/manifest.mjs`: `author: "Storydrift"` を追加済み。`homepage_url` は新サイト URL が決まって公開されるまで `https://biblioflow.pathvector.dev` のまま据え置き（新サイト公開時に差し替える）。**Firefox の `gecko.id`（`{6e3f1c52-8b7a-4d4e-9a55-3b1c0a7d2f10}`）は変えない**（変えると AMO 上で別の拡張になり、既存の利用者に更新が届かない）。
- `extension/store/`（`listing-en.md`・`listing-ja.md`・`privacy.md`・`reviewer-notes.md`・`cws-privacy-form.md`・`assets/README.md`・`assets/src/promo-*.html`）を **Biblitide Clipper / Storydrift**・`https://github.com/storydrift/biblitide` へ更新済み。
- ストア画像（`extension/store/assets/promo-*.png` と `extension/store/screenshots/*.png`）は旧名 `BiblioFlow` のまま残しているため、提出前に `extension/store/assets/render.sh` での再生成とスクリーンショットの再撮影が必要。
- プライバシーポリシーは提出前に現行 URL（`https://biblioflow.pathvector.dev/privacy`）を新しい `extension/store/privacy.md` と同じ文面に更新し、新ドメイン移行後は新 URL で公開＋旧 URL からリダイレクトする。

### 3.2 再審査の要否と、再審査・再確認が要る変更点
| ストア | 名前を変えた版を出すと | 補足 |
|---|---|---|
| Chrome Web Store | **再審査あり**（新しい版のアップロードは、名前の変更の有無にかかわらず毎回審査を通る。名前・説明・権限が変わると審査が長くなることがある） | 拡張の ID（URL）は変わらない。開発者の表示名（屋号 Storydrift）はデベロッパーダッシュボードのアカウント設定で変える（版の審査とは別）。ストアの表示名は manifest の `name` から決まるので、ダッシュボードだけでは変えられない |
| Firefox AMO | **再審査あり**（新しい版は自動審査を通り、人の審査の対象にもなりうる） | 表示名は版の manifest から更新される。一覧の URL のスラッグ（`/addon/<slug>/`）は Developer Hub の「Edit Product Page」で変えられる（旧スラッグからのリダイレクトの有無は要確認）。著者名は AMO のプロフィールの表示名を Storydrift にする |

今回の準備で変更した項目と、ストア提出時に再審査・再確認の対象になる点:

| 区分 | 変更点 | 再審査・再確認への影響 |
|---|---|---|
| **manifest / ロケール** | `name`（`BiblioFlow Clipper` → `Biblitide Clipper`）、`description`、`action.default_title`、`author: "Storydrift"` 追加 | CWS / AMO とも新しい版（zip）のアップロードと**再審査が必須**。`version` は前回の提出版より上げる必要がある |
| **変更しない manifest 項目** | `permissions`（`activeTab` / `scripting` / `storage`）、`optional_host_permissions`、`gecko.id`、`data_collection_permissions`、`chrome.storage` のキー、`homepage_url`（据え置き） | 権限の追加・変更はないため、権限増加による追加の審査遅延や既存ユーザーへの再許可プロンプトは発生しない |
| **ストア掲載文面** | `listing-en.md` / `listing-ja.md`（拡張名・開発者 Storydrift・説明文・Support/Source URL を `storydrift/biblitide` へ） | CWS は掲載文面の変更だけでも審査対象。manifest の `name` と掲載文面・スクリーンショットの名称が一致している必要がある |
| **プライバシー開示と公開ページ** | `privacy.md` / `cws-privacy-form.md` / `reviewer-notes.md` の製品名・開発者名・GitHub URL 更新 | CWS「Privacy practices」のチェック項目（Website content / Authentication information）は変わらないが、**提出前に `https://biblioflow.pathvector.dev/privacy` の本文を `privacy.md` と一致させること**（不一致だと差し戻し対象） |
| **ストア画像（未再生成）** | プロモタイル HTML（`promo-small.html` / `promo-marquee.html`）のみ更新済み。PNG（プロモタイル 2 枚・スクリーンショット 3 枚）は旧名表示のまま | **提出前に必須**: `extension/store/assets/render.sh` でタイル PNG を再生成し、スクリーンショット 3 枚を新 UI（`Biblitide` / `Open in Biblitide`）で再撮影して `node extension/store/assets/verify.mjs` を通す（画像内の名称と拡張名の不一致は CWS 差し戻し要因） |
| **開発者アカウント設定** | CWS の開発者表示名・AMO のプロフィール表示名を `Storydrift` に変更 | 版の審査とは別手続き。連絡先メールを `storydrift.dev` へ変える場合は確認メールの受信が必須 |
| **将来のサイト新ドメイン移行時** | `manifest.mjs` の `homepage_url` とストアのプライバシーポリシー URL を新ドメインへ変更 | 新ドメインでの公開と旧 URL からのリダイレクト設置を先に終えた上で、再度 CWS / AMO へ版・掲載の更新を提出する必要がある |

### 3.3 今の審査中の版をどうするか（決めること 2）
- 案 A（推奨）: **審査中の版はそのまま通し、改名した版を次の更新として出す**。旧名で一度公開されるが、審査をやり直す回数は 1 回で済み、審査待ちを捨てずに済む。告知は改名版が公開されてから。
- 案 B: 審査中の提出を取り下げ（CWS は「Cancel review」、AMO は審査待ちの版を削除または無効化）、改名した版を出し直す。旧名で公開されることはないが、審査の待ち時間が最初からになる。
- どちらでも、`gecko.id` と CWS の item ID は同じものを使い続ける（新しい拡張として登録しない）。

### 3.4 保守者の手順
- [ ] 決めること 2 に従って、審査中の版を扱う。
- [ ] 改名した版を `node extension/build.mjs` → `node scripts/check-extension.mjs` で作り、`specs/extension-store-listing.md` の提出前チェックを新名でやり直す（`web-ext lint` 0 件、R11 の Firefox 実機確認）。
- [ ] CWS: アカウントの開発者名・連絡先メール（§5 の新アドレス、確認メールの受信が要る）を変え、新しい zip とストアの文面・画像・プライバシーポリシー URL を更新して審査に出す。
- [ ] AMO: プロフィールの表示名・連絡先を変え、新しい zip を出し、Product Page の名前・説明・スラッグ・ホームページ・プライバシーポリシー・サポートのメールを更新する。
- [ ] 公開後、両ストアで新しい名前が表示され、既存のインストールが更新で新しい名前になることをきれいなプロファイルで確かめる。

### 3.5 Chrome Web Store: 名前を変えた版の提出手順（保守者が行う。この PR では提出しない）

前提:
- ストアの表示名は manifest の `name`（`__MSG_ext_name__` → `_locales/{en,ja}/messages.json` の `ext_name`）から決まる。デベロッパーダッシュボードの「ストアの掲載情報」では名前を直接編集できないので、**新しいパッケージの提出が必須**。
- 審査中（Pending review）の item には新しいパッケージを上げられない。審査中の版を差し替えるなら「Cancel review」で取り下げてから上げる（§3.3 の案 B）。案 A なら、審査中の版が通って公開されてから次の手順に進む。ダッシュボードの表示は変わることがあるので、そのときの画面の文言で確かめる。
- 拡張の版はルートの `VERSION` から作られる（`extension/build.mjs` の `readVersion()`）。前回提出した `0.5.0` 以下の版は受け付けられないので、**`VERSION` を上げたリリースのコミット**から zip を作る（リリースの手順は `RELEASING.md`）。
- 開発者の連絡先メールを `dev@storydrift.dev` にするなら、§5 の転送が先に動いていること（確認メールを受け取る必要がある）。

手順:
1. [ ] リリースのコミットで `npm --prefix extension run build` → `npm --prefix extension run check` を実行し、`extension/dist/biblioflow-clipper-chrome-<version>.zip` を作る（zip のファイル名は改名 spec で変わる場合がある。ストアの表示には影響しない）。展開した `manifest.json` の `name` が `__MSG_ext_name__`、`_locales/en/messages.json` と `_locales/ja/messages.json` の `ext_name` が `Biblitide Clipper` であることを確かめる。
2. [ ] ストア画像を新しい名前で作り直す（§3.1: `extension/store/assets/render.sh` でプロモタイル、スクリーンショット 3 枚を再撮影し、`node extension/store/assets/verify.mjs` を通す）。
3. [ ] プライバシーポリシーの公開ページ（`https://biblioflow.pathvector.dev/privacy`）の本文を `extension/store/privacy.md` と同じにする。
4. [ ] [デベロッパーダッシュボード](https://chrome.google.com/webstore/devconsole) で**既存の item**（BiblioFlow Clipper）を開く。新しい item は作らない（item ID・ストアの URL・既存の利用者への自動更新を保つため）。
5. [ ] 「パッケージ」→「新しいパッケージをアップロード」で手順 1 の zip を上げる。アップロード後、item の名前の表示が **Biblitide Clipper** になり、版が上がっていることを確かめる。
6. [ ] 「ストアの掲載情報」を言語ごと（English・日本語）に更新する: 説明（`extension/store/listing-en.md` / `listing-ja.md`）、スクリーンショット、プロモタイル（小 440×280・マーキー 1400×560）、公式 URL・サポート URL（`https://github.com/storydrift/biblitide`）。カテゴリは変えない。
7. [ ] 「プライバシーへの取り組み」: 単一用途の説明・権限の理由・データの使用（`extension/store/cws-privacy-form.md`）の製品名を確かめる。権限は変えていないので、チェック項目は前回と同じ。プライバシーポリシー URL は手順 3 のページ。
8. [ ] 「アカウント」: 開発者の表示名（Publisher name）を **Storydrift** に、連絡先メールを新しいアドレスにする（確認メールのリンクを開く）。確認済みのウェブサイトを item に関連付けている場合は「提供元」がドメイン名で表示されるので、表示名の変更が反映されないことがある。
9. [ ] 「審査に提出」する。**審査通過後に自動で公開しない**（手動で公開する）設定を選び、告知（§6）と公開の時期を合わせられるようにする。
10. [ ] 審査を通ったら公開し、ストアのページ（英語・日本語）で名前・説明・画像・提供元を確かめる。既存のインストールで拡張を更新し、名前が変わり設定（サーバー URL・PAT）が残っていることを確かめる。
- 差し戻されたら、理由に応じて掲載情報か zip を直して出し直す。名前の変更が理由の差し戻し（名称と画像・説明の不一致など）は §3.2 の表を見直す。

### 3.6 提出物（v0.5.3）と掲載文面の最終形（2026-12-31、未提出）

**zip**（`main` の `e8b0a8e` 以降、`VERSION` = `0.5.3`。前回提出の `0.5.0` より上）:

| ストア | ビルドの出力（`extension/dist/`） | 提出用の名前（リポジトリ外の提出用フォルダ） | 大きさ | sha256 |
|---|---|---|---|---|
| Chrome Web Store | `biblioflow-clipper-chrome-0.5.3.zip` | `biblitide-clipper-chrome-0.5.3.zip` | 27,024 B（20 ファイル） | `c8a89b7bf564bf816dd1c9de892de2d07a7e8cc8243a3f5d99a0a042152b2341` |
| Firefox AMO | `biblioflow-clipper-firefox-0.5.3.zip` | `biblitide-clipper-firefox-0.5.3.zip` | 27,131 B（20 ファイル） | `f1e20cf06eef7b3194978eb413fda4ad500f44ce02a19a71ed2b44bf71861354` |

- zip のファイル名はビルドの出力のまま（`biblioflow-clipper-*`。CI・テスト・`check-extension.mjs` が参照しているため変えていない）。ストアの表示名は zip の名前ではなく manifest から決まるので、提出用にコピーするときだけ `biblitide-clipper-*` にする。中身は同じ（ビルドは決定的なので、同じコミットから作り直せば sha256 も一致する）。
- 確認したこと: `node extension/build.mjs`、`node --test 'extension/test/*.test.js'`（159/159 成功）、`node scripts/check-extension.mjs`（Chrome / Firefox 各 20 ファイル、依存ゼロ・許可したファイルだけ）、`python3 -m zipfile -l`（`manifest.json`・`_locales/{en,ja}`・`icons/` 4・UI 5・`src/*.js` 8。テスト・`store/`・ソースマップなし）。
- manifest: `name` `__MSG_ext_name__`（en / ja とも `Biblitide Clipper`）、`author` `Storydrift`、`version` `0.5.3`、権限は従来どおり（`activeTab`・`scripting`・`storage`、任意のホスト権限 `https://*/*`・`http://*/*`）、Firefox の `gecko.id` は `{6e3f1c52-8b7a-4d4e-9a55-3b1c0a7d2f10}` のまま、`homepage_url` は `https://biblioflow.pathvector.dev` のまま（§3.1）。
- 同梱ファイルに残る「BiblioFlow」はコードのコメントと、画面に出ない内部のエラー文（`src/api.js`）と `homepage_url` だけ。画面に出る文言はすべて Biblitide。
- まだやっていないこと（提出前に保守者が行う）: `web-ext lint`（依存を足さない方針なので、この作業では実行していない）、Firefox 実機での R11 確認、ストア画像の再生成・再撮影（§3.1。PNG は旧名のまま）、`/privacy` の公開ページを `extension/store/privacy.md` と揃えること。

**掲載文面**（`extension/store/listing-en.md` / `listing-ja.md` と同じ。両ストアの説明欄は Markdown を解釈しないので、下のプレーンテキストをそのまま貼る）:

| 項目 | English | 日本語 |
|---|---|---|
| 名前（manifest から自動） | Biblitide Clipper | Biblitide Clipper |
| 開発者 / 著者 | Storydrift | Storydrift |
| 短い説明（CWS は manifest から自動。AMO の Summary に貼る） | Save the paper you are reading to your own Biblitide server. | 読んでいる論文を、自分の Biblitide サーバーに保存します。 |
| カテゴリ | CWS: Workflow & Planning ／ AMO: Bookmarks | CWS: ワークフローとプランニング ／ AMO: ブックマーク |
| ホームページ | `https://biblioflow.pathvector.dev` | 同左 |
| サポート | `https://github.com/storydrift/biblitide/issues` | 同左 |
| ソースコード | `https://github.com/storydrift/biblitide`（MIT） | 同左 |
| プライバシーポリシー | `https://biblioflow.pathvector.dev/privacy` | 同左 |

詳細説明（English）:
```text
Biblitide Clipper (by Storydrift; formerly BiblioFlow Clipper) saves academic papers from your browser directly to your own self-hosted Biblitide server (https://biblioflow.pathvector.dev) with one click.

How it works:
1. Open an academic paper page (arXiv, publisher pages, institutional repositories, or direct PDF links).
2. Click the Biblitide Clipper toolbar button.
3. The extension reads the active tab's bibliographic metadata (citation_*, dc.*, prism.*, DOI, arXiv ID, or PDF link) and previews it in the popup.
4. Choose a Biblitide workspace and click Save:
   - If the PDF is accessible in your browser session (including via your university or institutional subscription), the extension fetches the PDF and uploads it to your Biblitide server.
   - If the PDF is not accessible (e.g., paywalled), the paper's bibliographic metadata is saved to your Biblitide Wishlist so you can attach the PDF later.
   - If the paper already exists in your wishlist, uploading the PDF automatically attaches it to the existing entry.

Key properties:
- Self-hosted only: Connects solely to the Biblitide server URL you configure. Requires a running Biblitide instance and a Personal Access Token (read:papers, write:papers).
- Cloudflare Access compatible: Works automatically with your browser's Cloudflare Access session cookie, or with an optional Cloudflare Access service token in Settings.
- Minimal, on-demand permissions: No persistent content scripts and no install-time host permissions. Pages are read only when you click the toolbar button, and host access is requested at runtime only for your own Biblitide server origin.
- No tracking, zero dependencies: Plain ES modules with no third-party libraries, no analytics, and no telemetry. Open source (MIT).
```

詳細説明（日本語）:
```text
Biblitide Clipper（開発: Storydrift、旧 BiblioFlow Clipper）は、ブラウザで開いている論文ページから、自己ホスト型の論文管理サーバー Biblitide (https://biblioflow.pathvector.dev) へ書誌情報と PDF を 1 クリックで保存する拡張機能です。

主な機能:
1. arXiv・各出版社の論文ページ・機関リポジトリ・PDF 直リンクを開いた状態で、ツールバーの Biblitide Clipper アイコンをクリックします。
2. 開いているタブの書誌メタデータ（citation_*、dc.*、prism.*、DOI、arXiv ID、PDF リンク）を読み取り、ポップアップに表示します。
3. 保存先のワークスペースを選んで「保存」を押します。
   - 大学や所属機関の購読を含め、そのブラウザのセッションで PDF を取得できる場合は PDF ごと Biblitide サーバーへアップロードします。
   - 未購読などで PDF が取得できない場合は、書誌情報だけを「読みたいリスト（Wishlist）」に保存します。
   - すでに読みたいリストにある論文の PDF を後から保存した場合は、既存の論文に自動で紐付きます。

特徴とプライバシー:
- 完全な自己ホスト向け: 通信先は設定画面で指定したあなた自身の Biblitide サーバーのみです。利用には Biblitide サーバーと Personal Access Token（read:papers、write:papers）が必要です。
- Cloudflare Access 対応: ブラウザで Cloudflare Access にログイン済みならそのまま動作し、必要に応じて設定画面でサービストークンも指定できます。
- 最小限・クリック時のみの権限: 常駐コンテンツスクリプトやインストール時のホスト権限はありません。ページを読み取るのはツールバーボタンを押したときだけで、ホスト権限も設定した Biblitide サーバー 1 オリジンに対してのみ実行時に要求します。
- 追跡なし・依存ライブラリなし: 外部ライブラリ・アナリティクス・テレメトリを一切含まないオープンソース（MIT）の拡張機能です。
```

- 文面を変えるときは `listing-en.md` / `listing-ja.md` を先に直し、ここを揃える（`extension/test/manifest.test.js` がストアの文書と manifest の名前・権限・ホームページの一致を検査する）。
- 新サイトのドメインに移ったら、ホームページ・プライバシーポリシーの URL と説明文中の URL を差し替えて、掲載情報を更新する（§3.2 の最後の行）。

---

## 4. BOOTH: ショップ URL と商品の表記

### 4.1 現状と変えるもの
- ショップ: `https://pathvector.booth.pm/`、商品: `https://pathvector.booth.pm/items/9572186`。
- 変えるもの: ショップ名（→ **Storydrift**）、ショップのプロフィール・アイコン、商品名・商品説明・画像の「BiblioFlow」→「Biblitide」、商品内のリンク（サイト・GitHub・連絡先）。
- **価格・販売形式は変えない**（この作業の範囲外）。

### 4.2 ショップ URL（サブドメイン）（決めること 8）
- 案 A（推奨）: **ショップ URL は当面変えず**、ショップ名と商品の表記だけ変える。印刷済みの JANOG 配布物の QR（`specs/janog-handout.md`）が `pathvector.booth.pm/items/9572186` を指しているため、URL を変えると QR が切れるおそれがある。
- 案 B: ショップ URL を `storydrift.booth.pm` に変える。**BOOTH のヘルプ（pixiv ヘルプセンター）によると、ショップ URL（サブドメイン）は一度でも公開したショップでは変更できない**（2026-12-31 時点の調べ。非公開に戻しても変えられない）。変えるにはショップ（pixiv アカウント）を作り直すしかなく、商品 ID `9572186`・販売履歴・フォロワーが引き継がれず、旧 URL からの転送もない。したがって**案 B は採らない**（案 A 一択）。実際に変える場合だけ、先にヘルプの現行の記述を確かめる。
- ショップ名（表示名）・アイコン・紹介文はショップ URL と別で、いつでも変えられる。商品名・説明を変えても商品の URL（商品 ID `9572186`）は変わらない。
- 配布物の QR を今後作り直すときは、ショップのサブドメインに依存しない `https://booth.pm/ja/items/9572186` も候補にする（開けることを確かめてから使う）。

### 4.3 商品の表記変更案（公開・価格変更はしない）

**変えないもの**: 価格・販売形式・バリエーション構成・商品 ID（`9572186`）・ライセンス（MIT）。

#### ショップ表記（案）
- **ショップ名**: `Storydrift`
- **ショッププロフィール冒頭（案）**:
  ```text
  Storydrift（旧 pathvector）の公式ショップです。自己ホスト型の論文管理・AI 読解支援ツール「Biblitide（旧 BiblioFlow）」などを配布しています。
  ```

#### 商品名（案）
- `Biblitide（旧 BiblioFlow）— 自己ホスト型の論文管理`
  - 旧名「BiblioFlow」は移行期間だけ併記し、既存の配布物や検索から見つけられるようにする。

#### 商品説明（案・貼り付け用ベース）
```text
※ BiblioFlow は「Biblitide」（開発・配布: Storydrift）に名前を変えました。中身・ライセンス・販売条件に変更はありません。

Biblitide は、Docker Compose 1 つで自分の PC やサーバーに置ける、自己ホスト型の論文管理・AI 読解支援ツールです。

・Web ブラウザだけで PDF の閲覧・ハイライト・注釈・Markdown ノートが完結
・PDF はホスト側に可読なファイル名（{Year}/{Identifier}_{SlugTitle}.pdf）で保存され、Obsidian 等からも直接参照可能
・全文検索＋ローカル埋め込みモデルによるセマンティック検索、図表・数式のマルチモーダル AI 解説、MCP サーバー・ブラウザ拡張（Biblitide Clipper）に対応

関連リンク:
・ソースコード / ドキュメント（MIT ライセンス）: https://github.com/storydrift/biblitide
・公式サイト: https://biblioflow.pathvector.dev（新ドメイン移行時に更新予定）
・お問い合わせ: <新メールアドレス準備後に記載>
```
- 現行の商品ページにある配布物の内容説明・ダウンロード手順・注意事項はそのまま残し、製品名（`BiblioFlow` → `Biblitide`）・屋号（`Storydrift`）・GitHub リンク（`https://github.com/storydrift/biblitide`）を差し替える。
- 価格や課金条件に関する記述は変更しない（価格変更はこの作業の範囲外）。

#### 商品画像・サムネイルの変更点（保守者作業）
- サムネイル・紹介画像に旧名 `BiblioFlow` や旧ショップ名 `pathvector`、旧 GitHub URL が入っている場合は `Biblitide` / `Storydrift` / `storydrift/biblitide` に差し替える。
- ブラウザ拡張の画面が写っている画像がある場合は、新名（`Biblitide Clipper`）のキャプチャに合わせる。

### 4.4 保守者の手順
- [ ] 決めること 8 を確定する（§4.2 のとおり、公開済みのショップは URL を変えられないので案 A）。
- [ ] 作業前に、現在のショップ・商品ページ（ログアウトした状態）を保存またはスクリーンショットしておく。戻すときに使う。
- [ ] **ショップ情報**: BOOTH にログイン →「ショップ管理」→ ショップの設定（ショップ情報の編集）で、ショップ名を **Storydrift** に、紹介文を §4.3 の案に、アイコン・ヘッダー画像を必要なら差し替えて保存する。ショップ URL の欄は触らない。
- [ ] **商品**: 「商品管理」→ 商品 `9572186` の編集で、次だけを変えて保存する。
  - 商品名・商品説明（§4.3 の案）・商品画像（§4.3 の変更点）・タグ（`Biblitide` を足す。`BiblioFlow` は移行期間は残す）。
  - **変えない**: 価格・販売形式・バリエーション・在庫・配布ファイル・公開状態。保存前に、価格欄とバリエーションが作業前と同じであることを見直す。
  - 配布ファイルの中身に旧名がある場合の差し替えは、この作業に含めない（必要なら別に判断する）。
- [ ] 保存後、ログアウトした状態（またはプライベートウィンドウ）で `https://pathvector.booth.pm/` と `https://pathvector.booth.pm/items/9572186` を開き、ショップ名・商品名・説明・画像・リンクが新しい表記になり、価格が作業前と同じであることを確かめる。印刷済みの QR からも開けることを確かめる。
- [ ] 連絡先を載せるなら `info@storydrift.dev`（§5 の転送が動いてから）。旧 `info@pathvector.dev` が載っていた場合も転送は残す（§5.4）。
- [ ] リポジトリ内の BOOTH の URL は変わらないので直さない（`specs/janog-*.md`・`CHANGELOG.md` の記録はそのまま）。

---

## 5. メール: `info@storydrift.dev` などの作成

### 5.1 作るアドレス（案）
| アドレス | 用途 | 置き換える場所 |
|---|---|---|
| `info@storydrift.dev` | 一般の問い合わせ、BOOTH・告知の連絡先 | サイト、BOOTH、告知 |
| `hello@storydrift.dev` | 一般の問い合わせ（`info@` の別名） | 必要になったら |
| `security@storydrift.dev` | 脆弱性の報告（`SECURITY.md`） | `SECURITY.md`（今は GitHub の非公開報告。メールを足すかは決めること 9） |
| `conduct@storydrift.dev` | 行動規範の報告 | `CODE_OF_CONDUCT.md`（今は個人のアドレス。差し替えると公開リポジトリから個人のアドレスを外せる） |
| `dev@storydrift.dev`（任意） | PyPI・CWS・AMO・GitHub の開発者連絡先 | 各アカウント設定 |

### 5.2 手順（保守者が行う）
- [ ] `storydrift.dev` の登録状況を確かめる（未登録なら取得。`.dev` は HSTS preload のため、サイトは https 必須）。
- [ ] 受信の方式を選ぶ（決めること 10）:
  - 案 A: Cloudflare Email Routing（無料、転送のみ）。ドメインを Cloudflare の DNS で管理しているなら最小の手間。転送先の既存の受信箱で確認メールを受ける。**送信はできない**ので、返信は別途（転送先のメールサービスの「別のアドレスとして送信」＋ SMTP 中継）か案 B。
  - 案 B: 送受信できるメールホスティング（Google Workspace、Fastmail など、有料）。返信を屋号のアドレスから出したいならこちら。
- [ ] DNS を設定する: MX（方式の指示どおり）、SPF（`v=spf1 include:<provider> -all`）、DKIM（送信する場合）、DMARC（最初は `v=DMARC1; p=none; rua=mailto:<報告先>` で様子を見て、問題がなければ `quarantine` 以上へ）。
- [ ] 各アドレスへ外部から送って受信を確かめ、送信するなら SPF / DKIM / DMARC が pass することをヘッダーで確かめる。
- [ ] 受信したメールの扱い（誰が・どこで読むか）を決め、`security@` は見落とさない受信箱に転送する。
- [ ] リポジトリ内のアドレスの差し替え（`CODE_OF_CONDUCT.md`・`SECURITY.md`・`extension/store/privacy.md`・ストアの文面）は別 PR で行う。屋号のアドレス（`info@` / `security@` / `conduct@` / `dev@storydrift.dev`）と旧 `info@pathvector.dev` は `scripts/check-private-info.py` の許可リストに入れてある。

### 5.3 Cloudflare Email Routing で作る手順（案 A のとき。保守者が行う）

Email Routing は受信したメールを確認済みの受信箱へ**転送するだけ**（送信はできない）。無料。ダッシュボードのメニュー名は変わることがあるので（「Email」→「Email Routing」、または「Compute」→「Email Service」→「Email Routing」）、そのときの画面と [Cloudflare のドキュメント](https://developers.cloudflare.com/email-routing/) で確かめる。

前提:
- [ ] `storydrift.dev` を取得し、Cloudflare にゾーンとして追加してネームサーバーを Cloudflare にしてある（Email Routing は Cloudflare の DNS で管理しているゾーンだけで使える）。
- [ ] `storydrift.dev` に既存の MX がない（ほかのメールサービスを使っていない）。ある場合、有効化のときに削除を求められる。

手順:
1. [ ] ダッシュボードで `storydrift.dev` を選び、Email Routing を開いて有効化（「Get started」/「Onboard Domain」）する。
2. [ ] **転送先（Destination addresses）**: 転送先の受信箱を追加し、届いた確認メールの「Verify email address」を開く。転送先はアカウント単位なので、`pathvector.dev` で確認済みの受信箱があればそのまま選べる（追加し直さない）。
3. [ ] **DNS**: 画面の案内に従ってレコードを自動で追加する（MX `route1/2/3.mx.cloudflare.net`、SPF の TXT `v=spf1 include:_spf.mx.cloudflare.net ~all`、DKIM の TXT。値は画面に出たものを使う）。追加後、Email Routing の設定画面で DNS の状態がすべて有効になっていることを確かめる。これらのレコードは手で編集しない。
4. [ ] **ルーティングルール（Custom addresses）**: 「Create address」で次を 1 つずつ作る。動作はすべて「Send to an email」、転送先は手順 2 の受信箱。

   | カスタムアドレス | 転送先 | 備考 |
   |---|---|---|
   | `info` | 普段読む受信箱 | 一般の問い合わせ |
   | `security` | 見落とさない受信箱（通知を有効にする） | `SECURITY.md` に載せるかは決めること 9 |
   | `conduct` | 保守者だけが読む受信箱 | 行動規範の報告 |
   | `dev`（任意） | 普段読む受信箱 | PyPI・CWS・AMO・GitHub の連絡先 |

5. [ ] **Catch-all**: 最初は無効（または「Drop」）にする。迷惑メールを受けないためで、タイプミスのアドレスは届かなくなる。必要になったら有効にする。
6. [ ] **DMARC**: `_dmarc.storydrift.dev` に TXT `v=DMARC1; p=none; rua=mailto:<報告先>` を足して様子を見る（§5.2）。屋号のアドレスから送信しない間は、なりすまし対策として、報告を見て問題がなければ `p=quarantine` 以上に上げる。
7. [ ] **受信の確認**: 外部のメールアカウントから 4 つのアドレスに 1 通ずつ送り、転送先に届くこと、Email Routing の概要（アクティビティのログ）に「転送済み」と出ることを確かめる。届かないときはログの理由（SPF・DMARC で拒否など）を見る。
8. [ ] 返信の方法を決める。Email Routing だけでは屋号のアドレスから送れないので、当面は転送先のアドレスから返信するか、送信できるサービス（案 B、または転送先のメールサービスの「別のアドレスから送信」＋ SMTP 中継）を別に用意する（決めること 10）。

### 5.4 旧 `info@pathvector.dev` の転送を維持する

旧アドレスは JANOG の配布物・BOOTH・過去のやり取りに残っているので、新しいアドレスを作った後も**転送を止めない**。

- [ ] `pathvector.dev` のゾーンの Email Routing（ルーティングルール `info`・MX・SPF・DKIM の DNS レコード）は**変更・削除しない**。`storydrift.dev` の作業は別のゾーンなので、`pathvector.dev` の設定には触れずに済む。
- [ ] 転送先は、新アドレスと同じ受信箱に**直接**向ける（推奨）。`info@pathvector.dev` → `info@storydrift.dev` → 受信箱 のように転送を重ねると、SPF・DMARC の失敗や遅延の原因になる。受信箱では宛先（To）でラベル・フィルタを分け、旧アドレス宛てに来たものが分かるようにする。
- [ ] 転送先の受信箱（Destination address）は両方のゾーンで共有しているので、片方の作業で**転送先を削除しない**（削除すると `pathvector.dev` 側のルールも止まる）。
- [ ] `pathvector.dev` のドメインの自動更新を有効にしておく。失効すると、第三者がドメインを取ってこのアドレス宛てのメールを受け取れてしまう。
- [ ] 維持する期間を決める（目安: 旧アドレスが載った配布物・ページが残っている間。少なくとも 1 年）。止める前に、旧アドレス宛てのメールが来ていないことを受信箱のラベルで確かめる。
- [ ] 公開している連絡先（サイト・BOOTH・ストア・各アカウント）は、新アドレスが受信できることを確かめてから `info@storydrift.dev` などに差し替える。旧アドレスは載せ直さない。
- [ ] 旧アドレスへの問い合わせに返信するときは、新アドレスを案内する。

### 5.5 作業記録（2026-12-31）

方式は案 A（Cloudflare Email Routing、転送のみ）。転送先は保守者の副業用の受信箱（アドレスは公開リポジトリに書かない。`AGENTS.local.md` に記録する）。

**エージェントが確認したこと**（公開 DNS の読み取りだけ）:
- `storydrift.dev` のネームサーバーは Cloudflare（`*.ns.cloudflare.com`）。§5.3 の前提 1 は満たしている。
- `storydrift.dev` には MX・TXT（SPF）・`_dmarc` の TXT がまだない。Email Routing は未有効で、既存のメールサービスとの衝突もない（前提 2 も満たしている）。
- `pathvector.dev` の MX は `route1/2/3.mx.cloudflare.net` のまま（旧アドレスの転送は動いている。今回は触れていない）。

**エージェントが行えなかったこと**: wrangler・Cloudflare API・1Password CLI は `.claude/hooks/guard.py` で毎回ユーザーの承認が要る操作で、委任のセッションでは承認を得られないため実行していない（ガードを迂回して API を直接叩くこともしていない）。Email Routing の有効化・ルールの作成は、次の手順を保守者がダッシュボードで行う。

保守者が押す手順（§5.3 の具体化）:
1. [ ] Cloudflare ダッシュボード →（アカウント）→ ドメイン一覧で `storydrift.dev` を選ぶ → 左メニューの「Email」→「Email Routing」（表記が「Compute」→「Email Service」の場合もある）→「Get started」/「Onboard Domain」。
2. [ ] 最初のアドレスの入力を求められたら、カスタムアドレス `info`、転送先に副業用の受信箱を入れる。受信箱が未確認なら確認メールが届くので「Verify email address」を開く（`pathvector.dev` で確認済みの受信箱を使う場合はその一覧から選ぶ）。
3. [ ] 「Add records and enable」で MX 3 件・SPF の TXT・DKIM の TXT を自動追加する。「Settings」で DNS の状態がすべて緑（Enabled）になっていることを確かめる。
4. [ ] 「Routing rules」→「Custom addresses」→「Create address」で `hello` と `security` を同じ転送先（動作「Send to an email」）で作る。`conduct`・`dev` は必要になったら同じ手順で足す。
5. [ ] 「Catch-all address」は無効（または「Drop」）のままにする。
6. [ ] 「DNS」→「Records」→「Add record」で `TXT` `_dmarc` `v=DMARC1; p=none; rua=mailto:info@storydrift.dev` を追加する（報告は `info@` 経由で同じ受信箱に届く）。
7. [ ] `pathvector.dev` のゾーンの Email Routing と、両ゾーンで共有している転送先（Destination addresses）は**変更・削除しない**（§5.4）。
8. [ ] 外部のアカウント（転送先とは別の Gmail など）から `info@`・`hello@`・`security@storydrift.dev` に 1 通ずつ送り、受信箱に届くこと・Email Routing の「Overview」のログに「Forwarded」と出ることを確かめる。`info@pathvector.dev` にも 1 通送り、旧アドレスがまだ届くことを確かめる。
9. [ ] 終わったら、エージェントに `dig +short MX storydrift.dev` と `_dmarc` の TXT を確かめさせ、この節のチェックを更新する。

---

## 6. 告知文の下書き（投稿しない）

- 投稿はすべて保守者が行う。**個人の X は下書きまで**（`specs/release-graph.md` の Personal X draft-only の規則と同じ）。
- 価格・販売条件には触れない。URL は `<…>` の仮置きのまま、公開直前に実 URL に差し替える。
- 告知は、新しい名前で入手できる状態（PyPI・サイト、ストアは公開済みなら）になってから。

### 6.1 X（公式アカウント、Storydrift または Biblitide）
アカウント名・ハンドルは決めること 11。

日本語:
```text
BiblioFlow は「Biblitide」に名前を変えました。開発・販売の屋号は Storydrift です。

自己ホスト型の論文管理と AI 読解支援という中身はそのまま。今のインストールは更新するだけで使えます。

・サイト: <site URL>
・MCP サーバー: uvx biblitide-mcp（旧 biblioflow-mcp）
・移行の説明: <blog URL>
```

English:
```text
BiblioFlow is now Biblitide, made by Storydrift.

Same self-hosted paper manager and AI reading assistant. Existing installs keep working after a normal update.

Site: <site URL>
MCP server: uvx biblitide-mcp (was biblioflow-mcp)
What changes: <blog URL>
```

### 6.2 X（個人アカウント、下書きのみ）
```text
作っている自己ホスト型の論文管理ツール BiblioFlow を「Biblitide」に改名しました。屋号も Storydrift にしています。

名前が変わるだけで、データや設定はそのまま使えます。移行で気をつけることはブログにまとめました。
<blog URL>
```

### 6.3 ブログ（日本語、英語版も同じ構成）
```markdown
# BiblioFlow は Biblitide になりました

BiblioFlow は今日から **Biblitide** という名前になります。開発・配布・販売の屋号は **Storydrift** です。

## 変わらないこと
- 中身: Docker Compose で自分のマシンに置く論文管理と、PDF を読みながらの AI 解説・ライブラリ横断の検索。
- ライセンス: MIT のまま。
- データ: 論文・注釈・ノート・トークンはそのまま使えます。更新は今までどおり `scripts/deploy.sh`（またはインストーラの更新）です。

## 変わること
- 名前とサイト: <site URL>（旧 https://biblioflow.pathvector.dev からは転送します）
- MCP サーバー: PyPI のパッケージが `biblitide-mcp` になりました。MCP クライアントの設定で、コマンドを `biblioflow-mcp` から `biblitide-mcp` に変えてください。<!-- 決めること 3・4 の結果を書く -->
- ブラウザ拡張: 「Biblitide Clipper」になります。Chrome Web Store・Firefox Add-ons からインストールした方は、自動更新で名前が変わります（設定はそのまま）。
- BOOTH: ショップ名が Storydrift になりました。<!-- 決めること 8 の結果を書く -->
- 連絡先: info@storydrift.dev

## 更新するときの注意
<!-- 改名 spec で決まった、運用者が行う手順（.env のキー、コンテナ名など）をここに書く。何もなければ「特にありません」 -->

## なぜ名前を変えたか
<!-- 保守者が書く（1〜2 段落） -->
```

---

## 7. 決めること（保守者）

1. 製品サイトの新 URL（例: `biblitide.storydrift.dev`、または製品用の別ドメイン）と、旧 `biblioflow.pathvector.dev` からの転送の期間。`install.sh` の配信元が変わるので、旧 URL の `install.sh` は転送ではなく同じ中身を配り続けるか（`curl | sh` の利用者が `-L` を付けていない場合がある）。
2. 審査中のストアの版を通すか取り下げるか（§3.3。推奨 案 A）。
3. 移行期間に `biblitide-mcp` が旧コマンド名 `biblioflow-mcp` も提供するか（旧 `biblioflow-mcp` の最後の版 案 A を出すなら不要）。
4. 環境変数 `BIBLIOFLOW_URL` / `BIBLIOFLOW_TOKEN` を新名にするか、旧名を受け付け続けるか。
5. PyPI に `Storydrift` の組織を作るか。
6. 旧 `biblioflow-mcp` の最後の版の中身（§2.3。推奨 案 A）。
7. 拡張の表示名（案: Biblitide Clipper）。
8. BOOTH のショップ URL を変えるか（§4.2。推奨 案 A）。
9. `SECURITY.md` に `security@` を足すか（GitHub の非公開報告だけにするか）。
10. メールの方式（§5.2。転送だけなら 案 A、手順は §5.3）と、旧 `info@pathvector.dev` の転送を維持する期間（§5.4）。
11. X の公式アカウントを屋号（Storydrift）で持つか、製品（Biblitide）で持つか。旧名のアカウントがあれば、改名か案内だけ残すか。
12. GitHub の組織は `storydrift` に改名済み。リポジトリ名（`biblioflow`）も変えるか（PyPI の Trusted Publisher、`install.sh` の取得元、README・`pyproject.toml` の URL、`api-compat.yml` 等の参照に影響する。旧 URL は GitHub が転送するが、同名のリポジトリを旧組織に作ると転送が切れる）。

## 8. 範囲外
- リポジトリ内のコード・設定・ドキュメントの改名（別 spec）。
- 公開・ストアへの提出・審査の取り下げ・アカウントの作成や変更・DNS の変更・投稿・外部への連絡・価格や販売条件の変更（すべて保守者が行う）。
