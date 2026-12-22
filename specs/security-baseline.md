# セキュリティの基盤（v1 の基準 4）

> 状態: 完了（#65・#66・#68・#69・#71、2026-11-12 承認・private vulnerability reporting 有効化済み）

## 目的
v1 の基準 4（`RELEASING.md`）を満たすため。脆弱性の報告先と対応の約束を公開し、コード・コンテナイメージ・CI の設定の既知の問題を、PR と定期実行で自動的に見つける。今はどれもない（Dependabot・secret scanning・push protection・依存の監査 `audit.yml` だけ）。

## 要件
- [x] R1: `SECURITY.md`（英語）。対象の版（最新の minor だけ）、報告の方法（GitHub の private vulnerability reporting。公開 issue に書かない）、返事と修正の目安（受領 7 日以内、high 以上は 30 日以内に修正版、公開は修正版のあと）、対象外（利用者が自分で入れた LLM・外部サービスの問題、ゲートウェイを通さない公開など README で禁止している構成）、報告者の表記。README の目次とセキュリティの節からリンクする。
- [x] R2: リポジトリの設定で private vulnerability reporting を有効にする（**ユーザーの承認を得てから**、`gh api` で）。
- [x] R3: コードスキャン: CodeQL のワークフロー（`python`、`javascript-typescript`〔frontend・extension・mcp 以外の JS〕、`actions`）を PR・main・毎週で実行し、結果を GitHub の code scanning に出す。既定のクエリセット。初回に出た high 以上はこの PR か直後の PR で直すか、誤検知なら理由つきで閉じる。
- [x] R4: コンテナイメージのスキャン: CI で `biblioflow-api`（backend）と `biblioflow-frontend` のイメージをビルドし、compose に固定したイメージ（Caddy・pgvector・Valkey・cloudflared・tailscale）とあわせて既知の脆弱性を調べる。修正版がある high / critical で失敗。結果は SARIF で code scanning にも出す。毎週の定期実行でも回す（ベースイメージの新しい脆弱性に気づくため）。直せないものは理由と期限つきの許可リストに書く。
- [x] R5: ワークフローの固定と検査: 全ワークフローの `uses:` をコミットの SHA に固定し、版をコメントで残す（Dependabot は SHA 固定のまま更新できる）。CI で `zizmor`（固定版）を全ワークフローに対して実行し、警告で失敗させる。各ジョブの `permissions` を最小にする（既定 `contents: read`、code scanning に出すジョブだけ `security-events: write`）。
- [x] R6: ブラウザ拡張の監査: `audit.yml` に `extension` ジョブを足し、`extension/` に実行時の依存がないこと（`package.json` に `dependencies` がない、`npm ls` が空）と、配布 zip の中身が許可したファイルだけであることを確かめる。
- [x] R7: `RELEASING.md` に「Security」の節: 報告を受けたときの手順（Draft security advisory → 非公開の fork で修正 → PATCH リリース → advisory の公開と CVE の申請）、リリース前のチェック項目に「code scanning と image scan に open の high 以上がない」を足す。基準 4 の状態を更新する。
- [x] R8: 更新の通知（任意、既定オフ）: `.env` の `UPDATE_CHECK=true` のときだけ、API が 1 日 1 回 GitHub の最新リリースを取得し、新しい版があれば admin にだけ設定画面で知らせる（セキュリティ修正を含むかは changelog の `### Security` の有無で示す）。送るのは通常の HTTPS リクエストだけで、識別子や利用状況は送らない。取得は `safe_client` を通す。`install.sh` は聞かない（README に書く）。
- [x] R9: CHANGELOG・STATUS.md・README（セキュリティの節）。

## スコープ外
- 外部の診断・ペネトレーションテスト、バグバウンティ（報奨金）。
- SBOM の生成・署名つきイメージの配布（イメージをレジストリに公開していないため。公開するときに検討）。
- OSSF Scorecard のワークフロー（R5 の範囲で同等の指摘は拾える。必要なら後で）。
- 既存のコードの網羅的なセキュリティレビュー（スキャンが出したものだけ直す）。
- 更新の自動適用（通知だけ。更新はこれまでどおり利用者が installer / `deploy.sh` で行う）。
- CodeQL の default setup（リポジトリ設定。ワークフローにしてレビューできるようにする）。

## 受け入れ基準
- `gh api repos/pathvector-studio/biblioflow/private-vulnerability-reporting` が `{"enabled":true}`。
- PR で CodeQL（3 言語）・image scan・zizmor・extension のジョブが動いて green。`gh api .../code-scanning/alerts?state=open&severity=high` と critical が 0 件。
- わざと古いベースイメージ（既知の critical を含む）にした一時ブランチで image scan が落ちることを確かめる（確かめたら消す）。`uses:` をタグに戻した一時の変更で zizmor が落ちることも同様。
- `grep -rhE '^\s*-?\s*uses:' .github/workflows | grep -vE '@[0-9a-f]{40}'` が空（ローカルの `./` を除く）。
- R8: 偽の GitHub API のサーバー（テスト内）で、新しい版があれば admin の設定画面にだけ出る・`UPDATE_CHECK` 未設定なら外へ 1 回もリクエストしない・プライベート IP の宛先は拒否される、をテストで確かめる。

## 決めたこと
- **新しく入るもの（依存の追加として承認が要る）**: `github/codeql-action`（init / analyze / upload-sarif）、イメージスキャナ、`zizmor`（`uvx` で固定版。新しい action は足さない）。新しいワークフローは `codeql.yml` と `image-scan.yml` の 2 つ。
- **イメージスキャナは Grype（Anchore、Apache-2.0）**: Trivy は 2026 年 3 月に配布物（action のタグとリリース）の改ざん事件があったため避ける。Grype はコンテナイメージを SHA で固定して `docker run` で使い（gitleaks と同じ方式。action は足さない）、脆弱性 DB の取得は実行時に行う。
- **自前のイメージ（api・frontend）だけを失敗の条件にし、compose に固定した他者のイメージは報告だけ**（実装時に変更、2026-11-12）: 他者のイメージは作り直せず、最初の検査で 5 つすべてに修正版のある high 以上があった（ベースの zlib など）。失敗にすると、上流の再ビルドを待つ間 CI が止まり続ける。結果は code scanning に出し、Dependabot がタグを上げる PR で確かめる。最初の検査で見つけた Caddy 2.11.7 の悪用済み（KEV）の brotli は、Dependabot の 2.11.9（#59）で解消した。
- 自前のイメージは、ビルド時に OS のパッケージを更新する（`apt-get upgrade` / `apk upgrade`）。frontend の実行用イメージからは npm・corepack を消す（`node server.js` だけで動き、npm 同梱の undici・brace-expansion が検査に出るため）。
- **失敗の条件は「修正版がある high 以上」**: 修正版のないものまで落とすと、ベースイメージの更新待ちで CI が止まり続けるため。修正版のない high 以上は code scanning に残して見えるようにする。
- **更新の通知は既定オフ**: 自己ホストの利用者に、黙って外へ通信させないため（embedding・LLM と同じ「設定すること自体が同意」の方針）。
- **SECURITY.md の目安（7 日・30 日）**: 個人の保守なので、守れる数字にする。
- 対象の版は最新の minor だけ（0.x の間は古い minor に修正を戻さない）。

## 点検記録

### 2026-12-16 読み取り専用点検（`main` = `78fef8c`）
`gh api` で GitHub code scanning の open アラート（全 224 件、最新解析 `2026-12-16`）をカテゴリ別・severity 別に集計し、`RELEASING.md` のリリース条件と `.grype.yaml` の再確認期限を確認した（読み取り専用のため dismiss・修正・ignore 変更は実施していない）。

- **リリース条件の判定**: **充足**（CodeQL および自前イメージに open の high / critical は 0 件）。
- **カテゴリ別・severity 別の open 件数**:
  - **CodeQL**（`/language:python`・`/language:javascript-typescript`・`/language:actions`）: **0 件**（critical 0 / high 0 / medium 0 / low 0 / note 0）
  - **自前イメージ**（小計 **27 件**: critical 0 / high 0 / medium 16 / low 2 / note 9）:
    - `image-backend`: 14 件（medium 10 / low 2 / note 2）
    - `image-frontend`: 0 件
    - `image-gateway`: 13 件（medium 6 / note 7。`.grype.yaml` で上流 Caddy バイナリ由来の 3 エントリを期限付き除外中）
  - **他者イメージ（現行 pinned 系）**（小計 **86 件**: critical 0 / high 19 / medium 26 / low 12 / note 29）:
    - `image-pgvector-pgvector`（`pgvector/pgvector:pg16`）: 36 件（high 8 / medium 18 / low 10）
    - `image-valkey-valkey`（`valkey/valkey:9-alpine`）: 0 件
    - `image-cloudflare-cloudflared`（`cloudflare/cloudflared:2026.12.0`）: 28 件（high 11 / medium 8 / low 2 / note 7）
    - `image-tailscale-tailscale`（`tailscale/tailscale:v1.106.5`）: 22 件（note 22）
  - **旧カテゴリ（過去のタグ付き SARIF カテゴリ残存分）**（小計 **111 件**: critical 2 / high 60 / medium 42 / low 6 / note 1）:
    - `image-caddy-2.11.9-alpine`: 36 件（critical 1 / high 23 / medium 12）
    - `image-cloudflare-cloudflared-2026.10.7`: 42 件（high 14 / medium 21 / low 6 / note 1）
    - `image-tailscale-tailscale-v1.104.4`: 5 件（high 2 / medium 3）
    - `image-tailscale-tailscale-v1.106.4`: 28 件（critical 1 / high 21 / medium 6）
    - 補足: 現行 `image-scan.yml` はタグなしカテゴリへ移行済みだが、旧カテゴリのアラートが未解消のまま残っているため、リリース確認時に `severity=high` / `critical` を一括取得する場合はカテゴリで絞り込む必要がある。
- **gateway の `.grype.yaml` ignore 再確認（期限: 2026-12-22）**:
  - 対象: `gateway/Dockerfile` のベース `caddy:2.11.9-alpine` バイナリ組み込み Go モジュール（`golang.org/x/net`・`github.com/klauspost/compress`）に関する 3 エントリ。
  - 確認結果: 上流 `caddyserver/caddy` の最新リリース・タグは `v2.11.9`（2026-11-05 公開）のまま後継版は未公開。Docker Hub の `caddy:2.11.9-alpine`（linux/amd64）の最終 push も 2026-11-05 のままで、修正版は出ていない。`.grype.yaml` は変更せず維持し、2026-12-22 または Dependabot による新 `caddy` タグ提案時に再確認する。

### 2026-12-17 第三者イメージ・gateway イメージの上流タグ確認（`main` = `c36d9b6`）
code scanning の open high アラートと、`docker-compose.yml`・`gateway/Dockerfile`・`.github/workflows/ci.yml` に固定している各イメージの上流タグ（Docker Hub・GitHub Releases）を読み取り専用で確認した（イメージタグ自体や `.grype.yaml` の変更は未実施。タグ更新は Dependabot と保守者判断の範囲）。

- **code scanning の open high / critical の状況（`gh api --paginate` で全件取得）**:
  - **CodeQL** および **自前イメージ**（`image-backend`・`image-frontend`・`image-gateway`）: open high **0 件** / critical **0 件**（リリース条件は引き続き充足）。
  - **他者イメージ（現行 pinned 系）**: open critical **0 件** / open high **41 件**（すべて Grype 検出）:
    - `image-cloudflare-cloudflared`（`cloudflare/cloudflared:2026.12.0`）: **16 件**（Go stdlib `go1.27.4` 4 件 `GO-2026-7037`/`7038`/`7051`/`7052`、`golang.org/x/net v0.62.0` 1 件 `GO-2026-7051`、Debian 13 `libc6` 2 件、`libssl3t64` 9 件）
    - `image-pgvector-pgvector`（`pgvector/pgvector:pg16`）: **10 件**（Debian 13 `passwd`/`login.defs` 2 件 `CVE-2026-150246`、`libc6`/`locales`/`libc-l10n`/`libc-bin` 8 件 `CVE-2026-84243`・`CVE-2026-136270`）
    - `image-tailscale-tailscale`（`tailscale/tailscale:v1.106.5`）: **15 件**（`tailscale`・`tailscaled`・`containerboot` の 3 バイナリ共通で Go stdlib `go1.27.4` 4 件×3 = 12 件、`golang.org/x/net v0.62.0` 1 件×3 = 3 件）
    - `image-valkey-valkey`（`valkey/valkey:9-alpine`）: **0 件**
  - **旧カテゴリ（過去のタグ付き SARIF カテゴリ残存分）**: open critical **2 件** / open high **60 件**（`image-caddy-2.11.9-alpine` 23、`image-cloudflare-cloudflared-2026.10.7` 14、`image-tailscale-tailscale-v1.104.4` 2、`image-tailscale-tailscale-v1.106.4` 21）。注: ページングなし（既定 30 件）や途中ページまでの集計では件数が少なく見えるため、全件確認時は `--paginate` が必要。
- **各イメージの上流タグ・high 解消見込み・互換性確認**:
  - **`cloudflare/cloudflared`**（現在: `docker-compose.yml` で `2026.12.0`、Docker Hub push `2026-12-03`）:
    - **上流の新タグ**: Docker Hub・GitHub Releases ともに **`2026.12.1`**（`2026-12-16` 公開・push）が入手可能。
    - **high 解消の見込み**: `2026.12.1` の `go.mod` で `golang.org/x/net` が `v0.64.0` へ上がっており `GO-2026-7051`（`x/net` 側 1 件）は解消見込み。一方 `Dockerfile` のビルダーは引き続き `golang:1.27.4` のため、Go stdlib 由来の 4 件（修正は `go1.27.5`）は残る見込み。実行ベース `gcr.io/distroless/base-debian13:nonroot` の digest は更新されている（`sha256:7088bf1c...` → `sha256:90ec1ffe...`）ため `libc6`（2 件）・`libssl3t64`（9 件）の一部または全部が解消する可能性があるが、ローカルに `grype` がなく実スキャンは未実施のため確定は未確認（Dependabot の更新 PR 上の `image-scan.yml` で確認する）。
    - **互換性上の注意**: 同一月内のパッチ更新で `ENTRYPOINT`・`USER`（`65532:65532`）・`NO_AUTOUPDATE=true` の構成に変化はなく、破壊的変更は見当たらない。
  - **`pgvector/pgvector`**（現在: `docker-compose.yml`・`.github/workflows/ci.yml` で `pg16`、Docker Hub push `2026-12-08`）:
    - **上流の新タグ**: `pg16` は浮動タグで、最新の `1.0.0-pg16` / `pg16-trixie`（`2026-12-08` push、digest `sha256:e6d8e5e3...`）と同一であり、`pg16` 系列にこれより新しいビルドは未公開（`pg16-bookworm` も同日 `2026-12-08` push、alpine 系タグは上流提供なし）。新しいメジャー系列タグとして `pg17`・`pg18`・`pg19`（いずれも `2026-12-08` push）が存在する。
    - **high 解消の見込み**: 現行 10 件はすべて Debian 13（trixie）OS パッケージ由来であり、`pg17`〜`pg19` も同日ビルドの trixie ベースのため PG メジャー上げだけでは解消しない見込み（`pg16-bookworm` での実測はローカル `grype` 未導入のため未確認）。解消には上流の Debian ベース更新を伴う `pg16` 再ビルド待ちが必要。
    - **互換性上の注意**: `pg17` 以上への変更は **PostgreSQL のメジャーバージョン更新**となり既存 `pgdata` ボリュームとバイナリ互換性がない（`pg_dump`/`pg_restore` または `pg_upgrade` の移行手順と CI の同時変更が必要）。`pg16-bookworm` への切り替えも glibc / collation 差によるインデックス再構築リスクがあるため推奨しない。
  - **`tailscale/tailscale`**（現在: `docker-compose.yml` で `v1.106.5`、Docker Hub push `2026-12-11`）:
    - **上流の新タグ**: Docker Hub で入手可能な最新安定版は **`v1.106.6`**（`2026-12-15` push）。GitHub Releases では **`v1.106.7`**（`2026-12-16` 公開）が出ているが、2026-12-17 時点で Docker Hub の `v1.106.7` タグは 404（未公開。`unstable-v1.107.*` 系は不安定版のため対象外）。
    - **high 解消の見込み**: `v1.106.6`・`v1.106.7` ともに `go.mod` は `go 1.27.4`・`golang.org/x/net v0.62.0`、`go.toolchain.rev` も `v1.106.5` と同一（`ee691292343f9e120054d09de48b27f42af2af6c`）のため、現行 high 15 件は **いずれも解消しない見込み**（ローカル `grype` による実スキャンは未実施。Go `1.27.5+`・`x/net v0.64.0+` 採用の上流版待ち）。
    - **互換性上の注意**: `v1.106.5` → `v1.106.6` は同一マイナー内のパッチ更新で互換性リスクは低いが、high 解消目的で先行更新する効果は乏しい。
  - **`caddy`（gateway の `.grype.yaml` ignore 再確認、期限: `2026-12-22`）**（現在: `gateway/Dockerfile` で `caddy:2.11.9-alpine`）:
    - **上流の新タグ**: 2026-12-17 時点で `caddyserver/caddy` の最新リリースは引き続き `v2.11.9`（`2026-11-05` 公開）。Docker Hub の `caddy:2.11.9-alpine`（`linux/amd64`）最終 push も `2026-11-05` のままで、`2.11.10` / `2.12` 等の後継タグは未公開（直近 `2026-12-13` 更新は `builder-alpine` 系・Windows 系のみで、実行用 `2.11.9-alpine` の再ビルドはない）。
    - **対応**: `.grype.yaml` の gateway 向け期限付き ignore（`golang.org/x/net`・`github.com/klauspost/compress`・Go `stdlib` の計 8 エントリ、再確認期限 `2026-12-22`）は変更せず維持し、期限 `2026-12-22` または Dependabot による新 `caddy` タグ提案時に再確認する。

### 2026-12-19 gateway `.grype.yaml` ignore 再確認期限前の上流イメージタグ確認（`main` = `907fa67`）
gateway の `.grype.yaml` ignore 再確認期限（`2026-12-22`）が近いため、`gateway/Dockerfile`・`docker-compose.yml`・`.github/workflows/ci.yml` に固定している 5 イメージ（`caddy`・`cloudflared`・`pgvector`・`tailscale`・`valkey`）の上流タグを公開レジストリ（Docker Hub）および GitHub Releases / Tags の読み取りのみで再確認した（イメージタグ変更・`.grype.yaml` の ignore 延長や削除は保守者判断のため未実施）。

- **`caddy`**（現在: `gateway/Dockerfile` で `caddy:2.11.9-alpine`、`.grype.yaml` 再確認期限 `2026-12-22`）:
  - **上流の現状**: `caddyserver/caddy` の最新リリース・タグは引き続き **`v2.11.9`**（`2026-11-05` 公開）。Docker Hub の `caddy:2.11.9-alpine` も最終更新 `2026-11-13`（`linux/amd64` 最終 push `2026-11-05`、digest `sha256:003a9780...`）のままで、`2.11.10` / `2.12` 等の後継タグや実行用 `2.11.9-alpine` の再ビルドは未公開（直近 `2026-12-13` 更新は `builder-alpine` / `builder` 系のみ）。
  - **対応**: `.grype.yaml` の gateway 向け 8 エントリ（`golang.org/x/net v0.60.0`・`github.com/klauspost/compress v1.20.1`・Go `stdlib go1.27.3`、期限 `2026-12-22`）は変更せず維持。期限 `2026-12-22` 時点でなお後継版が未公開なら、保守者判断で期限延長または対応方針を決定する。
- **`cloudflare/cloudflared`**（現在: `docker-compose.yml` で `cloudflare/cloudflared:2026.12.0`、push `2026-12-03`）:
  - **上流の新タグ（後継候補）**: **`2026.12.2`**（`2026-12-17` GitHub Releases 公開・Docker Hub push、digest `sha256:1984c699...`）が新たに入手可能（`2026.12.1` は `2026-12-16` 公開）。
  - **補足**: `2026.12.2` は `Dockerfile` / `go.mod` が `golang:1.27.5`・`golang.org/x/net v0.64.0`・`github.com/klauspost/compress v1.20.3` へ更新され、実行ベース `gcr.io/distroless/base-debian13:nonroot` も更新済み（`sha256:90ec1ffe...`）のため、Go stdlib / `x/net` 由来を含む high の解消が期待できる（ローカル `grype` 実測は未実施。`ENTRYPOINT`・`USER 65532:65532`・`NO_AUTOUPDATE=true` は維持）。タグ変更は保守者判断待ち。
- **`pgvector/pgvector`**（現在: `docker-compose.yml`・`.github/workflows/ci.yml` で `pgvector/pgvector:pg16`、push `2026-12-08`）:
  - **上流の現状**: GitHub 最新タグは引き続き `v1.0.0`。Docker Hub の `pg16`（浮動タグ、`1.0.0-pg16` / `pg16-trixie` と同一 digest `sha256:e6d8e5e3...`）の最終 push も `2026-12-08` のままで、`pg16` 系列の新しい再ビルドは未公開。新メジャー系列 `pg17`〜`pg19`（同日 `2026-12-08` push）は PostgreSQL メジャー更新となり `pgdata` 互換性がない。
- **`tailscale/tailscale`**（現在: `docker-compose.yml` で `tailscale/tailscale:v1.106.5`、push `2026-12-11`）:
  - **上流の新タグ（後継候補）**: Docker Hub の安定版最新は引き続き **`v1.106.6`**（`2026-12-15` push、digest `sha256:b6f00ab1...`）。GitHub Releases 最新の **`v1.106.7`**（`2026-12-16` 公開）は 2026-12-19 時点でも Docker Hub では 404（未公開。`unstable-v1.107.297` 等は `2026-12-18` push だが不安定版のため対象外）。`v1.106.6` は 2026-12-17 確認のとおり Go `1.27.4` / `x/net v0.62.0` のままのため、タグ変更は保守者判断待ち。
- **`valkey/valkey`**（現在: `docker-compose.yml`・`.github/workflows/ci.yml` で `valkey/valkey:9-alpine`、push `2026-12-09`）:
  - **上流の現状**: GitHub Releases 最新は引き続き `9.2.2`（`2026-12-09` 公開）。Docker Hub の `9-alpine`（浮動タグ、`9.2.2-alpine` / `9.2-alpine` / `9-alpine3.25` / `alpine` と同一 digest `sha256:ae04a502...`）の最終 push も `2026-12-09` のままで、安定版の後継タグは未公開（`unstable` / `unstable-alpine` のみ `2026-12-18`〜`19` 更新だが不安定版のため対象外）。

### 2026-12-19 `valkey/valkey` イメージの Grype 実測比較（`main` = `b41d82d`、#275 追跡）
`specs/release-smoke.md` の 2026-12-19 事前点検（#275）で code scanning（`image-valkey-valkey`、`b41d82d` 時点）に high 9 件が出た既定起動サービス `biblioflow-redis`（`docker-compose.yml`・`.github/workflows/ci.yml` の `valkey/valkey:9-alpine`）について、安定版タグへの変更で解消できるかを CI と同じ Grype 固定イメージ（`anchore/grype:v0.121.0@sha256:621d56d1...`、`--platform linux/amd64 --only-fixed`）で実測比較した（`unstable*` 系は対象外。本 PR ではイメージタグ・`.grype.yaml` は変更していない）。

- **現行タグの code scanning high 9 件の内訳**: すべて Alpine 3.25 の `busybox` / `busybox-binsh` / `ssl_client`（`1.38.0-r9`）由来の 3 CVE（`CVE-2026-124747`〔修正 `1.38.0-r12`〕、`CVE-2026-38755`〔修正 `1.38.0-r13`〕、`CVE-2026-38753`〔修正 `1.38.0-r10`〕）× 3 パッケージ = 9 件（ほかに medium 3 件: `CVE-2025-60876`〔修正 `1.38.0-r11`〕× 3）。ローカル Grype 実測でも同一の 12 件を再現した。
- **現行タグと安定版候補の Grype 実測比較（`linux/amd64`、`--only-fixed`）**:

| イメージ / タグ | Docker Hub push | Index digest（先頭） | Critical | High | Medium | Low | 備考 |
|---|---|---|---:|---:|---:|---:|---|
| `valkey/valkey:9-alpine`（現行） | `2026-12-09` | `sha256:ae04a502...` | 0 | 9 | 3 | 0 | `9.2-alpine` / `9-alpine3.25` / `alpine` と同一 digest |
| `valkey/valkey:9.2.2-alpine` | `2026-12-09` | `sha256:ae04a502...` | 0 | 9 | 3 | 0 | 固定タグだが `9-alpine` と同一 digest・同一検出 |
| `valkey/valkey:9.2.2-trixie` | `2026-12-09` | `sha256:1789cb99...` | 0 | 6 | 10 | 5 | `9.2.2` / `9-trixie` / `9` / `latest` と同一 digest。Debian 13 の `login.defs`/`passwd`（`CVE-2026-150246` ×2）・`libc6`/`libc-bin`（`CVE-2026-84243` ×2、`CVE-2026-136270` ×2）で high 6 が残り、総件数も 21 件に増加 |
| `valkey/valkey:9.2.1-alpine3.24` | `2026-12-05` | `sha256:89a978da...` | 1 | 15 | 3 | 0 | 旧パッチ・Alpine 3.24。`zlib` `CVE-2026-4738`（Critical 1）と `busybox` 系 high 15 で悪化 |
| `valkey/valkey:8.1.13-alpine` | `2026-12-09` | `sha256:bed06242...` | 0 | 9 | 3 | 0 | Valkey 8.1 系（メジャーダウングレード）でも同じ Alpine 3.25 `busybox 1.38.0-r9` のため同一 |

- **結論と次の一手**:
  - **タグ変更だけでは直らない（上流の再ビルド・新安定版待ち）**。`2026-12-09` 時点で公開されている安定版 Alpine 系はすべて `busybox 1.38.0-r9` を含み high 9 件が同じ。Debian trixie 版（`9.2.2-trixie`）へ切り替えても Debian 13 OS パッケージ由来の high 6 件（総計 21 件）が残り、解消しない。
  - `docker-compose.yml`・`.github/workflows/ci.yml` の `valkey/valkey:9-alpine` は現行のまま維持し、`.grype.yaml` への ignore 追加もしない（他者イメージは `image-scan.yml` で報告のみでありリリースゲート外）。
  - Docker Hub の `valkey/valkey:9-alpine` が `busybox >= 1.38.0-r13` を含む Alpine 3.25 で再ビルド（digest が `sha256:ae04a502...` から更新）されるか、後継の安定版（`9.2.3-alpine` 等）が公開された時点で、`image-scan.yml` またはローカル Grype で high 0 件を確認し、必要に応じてタグ更新 PR を検討する。
### 2026-12-19 cloudflared・tailscale 後継候補の grype 実測とタグ更新（`main` = `b41d82d`）
上の再確認で挙げた後継候補 2 つを、`image-scan.yml` の `pinned` ジョブと同じ条件（`anchore/grype:v0.121.0@sha256:621d56d1...`、`registry:<image>`、`--only-fixed`、`linux/amd64`、grype DB ビルド `2026-12-18T06:20:06Z`）で現行タグと並べて実測した。方針は「候補で悪化せず、改善が確認できたものだけタグを更新する」。`caddy`・`valkey`・`pgvector` のタグと `.grype.yaml` の ignore（期限 `2026-12-22`）は対象外で変更していない。

| イメージ | digest（index） | critical | high | medium | low | unknown |
|---|---|---|---|---|---|---|
| `cloudflare/cloudflared:2026.12.0`（現行） | `sha256:cfe98613...` | 0 | **16** | 9 | 3 | 0 |
| `cloudflare/cloudflared:2026.12.2`（候補） | `sha256:1984c699...` | 0 | **0** | 0 | 0 | 0 |
| `tailscale/tailscale:v1.106.5`（現行） | `sha256:9119cc18...` | 0 | **27** | 6 | 3 | 1 |
| `tailscale/tailscale:v1.106.6`（候補） | `sha256:b6f00ab1...` | 0 | **27** | 6 | 3 | 1 |

- **cloudflared → `2026.12.2` に更新した**: 現行の high 16 件（Go stdlib `go1.27.4` 4 件、`golang.org/x/net v0.62.0` 1 件、Debian 13 `libssl3t64` 9 件・`libc6` 2 件）がすべて消え、修正版のある検出は 0 件になった。`linux/amd64`・`linux/arm64` の両方で `USER 65532:65532`・`ENTRYPOINT ["cloudflared"]`・`NO_AUTOUPDATE=true` が現行と同じで、healthcheck が使う `cloudflared tunnel ready` も存在する。compose の `command`・`profiles: ["cloudflare"]`・ネットワーク・`read_only` は変えていない。
- **tailscale は `v1.106.5` のまま（改善なし）**: digest は別だが、検出は件数・内容とも同一だった（3 バイナリ `tailscale`・`tailscaled`・`containerboot` の Go stdlib `go1.27.4` 4 件 + `x/net v0.62.0` 1 件 = 15 件と、Alpine の `busybox` / `busybox-binsh` / `ssl_client` `1.37.0-r32` の 4 件 × 3 = 12 件）。2026-12-17 時点の code scanning では 15 件だったが、grype DB の更新で busybox の 12 件が加わった。Go `1.27.5+` と新しい Alpine パッケージを含む上流版（`v1.106.7` 以降が Docker Hub に出たとき）を同じ方法で測り直す。

### 2026-12-19 `pgvector/pgvector` イメージの Grype 実測比較（`main` = `dbcfb85`）
code scanning（`image-pgvector-pgvector`）で high 10 件が報告されている既定起動サービス `biblioflow-db`（`docker-compose.yml`・`.github/workflows/ci.yml` の `pgvector/pgvector:pg16`）について、pg16 系の安定版タグへの変更で解消できるかを CI と同じ Grype 固定イメージ（`anchore/grype:v0.121.0@sha256:621d56d1...`、`--platform linux/amd64 --only-fixed`、Grype DB ビルド `2026-12-18T06:20:06Z`）で実測比較した（`unstable` 系は対象外。本 PR ではイメージタグ・`.grype.yaml` は変更していない）。

- **現行タグの code scanning high 10 件の内訳**: すべて Debian 13（trixie）の OS パッケージ由来で、ローカル Grype 実測でも同一の 10 件（総計 38 件: high 10 / medium 18 / low 10）を再現した。
  - shadow 系パッケージ（`login.defs` ほか、`1:4.17.4-2` → 修正 `1:4.17.5-0+deb13u1`）: `CVE-2026-150246` × 2
  - glibc 系パッケージ（`libc6`・`libc-bin`・`libc-l10n`・`locales`、`2.41-12+deb13u5` → 修正 `2.41-12+deb13u6`）: `CVE-2026-84243` × 4、`CVE-2026-136270` × 4
- **現行タグと安定版 pg16 候補の Grype 実測比較（`linux/amd64`、`--only-fixed`）**:

| イメージ / タグ | Docker Hub push | Index digest（先頭） | Critical | High | Medium | Low | 備考 |
|---|---|---|---:|---:|---:|---:|---|
| `pgvector/pgvector:pg16`（現行） | `2026-12-08` | `sha256:e6d8e5e3...` | 0 | 10 | 18 | 10 | `1.0.0-pg16` / `pg16-trixie` / `1.0.0-pg16-trixie` と同一 digest |
| `pgvector/pgvector:1.0.0-pg16` | `2026-12-08` | `sha256:e6d8e5e3...` | 0 | 10 | 18 | 10 | 固定タグだが `pg16` と同一 digest・同一検出 |
| `pgvector/pgvector:1.0.0-pg16-bookworm` | `2026-12-08` | `sha256:074426f8...` | 0 | 29 | 31 | 6 | `pg16-bookworm` と同一 digest。Debian 12 ベースで high が増加し collation 差リスクあり |
| `pgvector/pgvector:0.8.7-pg16-trixie` | `2026-11-12` | `sha256:c28c0b70...` | 0 | 74 | 112 | 22 | 旧版・旧 Debian 13 ベースで大幅に悪化 |
| `pgvector/pgvector:0.8.7-pg16-bookworm` | `2026-11-12` | `sha256:484e8380...` | 0 | 29 | 32 | 6 | `0.8.7-pg16` と同一 digest。旧版 Debian 12 ベースで悪化 |

- **bookworm 候補で増加した high 29 件の主な内訳**: Debian 12 の `util-linux` 系 9 パッケージ（`CVE-2026-53613`・`CVE-2026-53615` × 9 = 18 件）、`libpam` 系 4 パッケージ（`CVE-2025-6020` × 4）、glibc 系 4 パッケージ（`CVE-2026-136270` × 4）、shadow 系 2 パッケージ（`CVE-2026-150246` × 2）、`zlib1g`（`CVE-2026-85091` × 1）。なお、上流 `pgvector/pgvector` には Alpine 版タグの提供がなく、新メジャー系列（`pg17`〜`pg19`）も同日 `2026-12-08` ビルドの Debian 13 ベースかつ既存 `pgdata` との互換性がない。
- **結論と次の一手**:
  - **pg16 系のタグ変更では直らない（上流の再ビルド待ち）**。現行 `pg16` と最新固定タグ `1.0.0-pg16` / `pg16-trixie` は同一 digest・同一検出（high 10 件）であり、bookworm 候補（high 29 件）や旧 `0.8.7` 系（high 29〜74 件）へ切り替えると脆弱性件数が悪化し、bookworm への変更は glibc / collation 差によるインデックス再構築リスクも伴う。
  - `docker-compose.yml`・`.github/workflows/ci.yml` の `pgvector/pgvector:pg16` は現行のまま維持し、`.grype.yaml` への ignore 追加もしない（他者イメージは `image-scan.yml` で報告のみでありリリースゲート外）。
  - Docker Hub の `pgvector/pgvector:pg16` が修正済み Debian 13 パッケージ（shadow `1:4.17.5-0+deb13u1`・glibc `2.41-12+deb13u6` 以降）を取り込んで再ビルド（現行の digest から更新）された時点で、`image-scan.yml` またはローカル Grype で high 0 件を確認する（浮動タグ `pg16` のため再ビルド後は次回 pull / CI 実行で自動反映される）。

### 2026-12-19 gateway（`caddy`）イメージの上流再確認（`main` = `31fa0e1`）
`.grype.yaml` の gateway 向け ignore 再確認期限（`2026-12-22`）に向けて、`docker-compose.yml`（`biblioflow-gateway` は `./gateway` をビルド）・`gateway/Dockerfile`（`FROM caddy:2.11.9-alpine`、`apk upgrade --no-cache`）および `.grype.yaml`（上流 Caddy バイナリ組み込み Go モジュール由来の 8 エントリ）について、上流の後継安定版タグや実行イメージ再ビルドの有無を公開情報（GitHub Releases / Tags・`caddyserver/caddy-docker`・Docker Hub）で再確認した（本 PR ではイメージタグおよび `.grype.yaml` の ignore は変更していない）。

- **上流の確認結果（後継なし）**:
  - `caddyserver/caddy`（GitHub Releases / Tags）: 最新リリース・タグは引き続き `v2.11.9`（`2026-11-05` 公開）のままで、`v2.11.10` / `v2.12.0` 等の後継版やプレリリースは出ていない。
  - `caddyserver/caddy-docker`: 最新コミットは `2026-11-05`（`v2.11.9` 向け更新）のままで更新はない。
  - Docker Hub `library/caddy`: 現行 `caddy:2.11.9-alpine`（`2.11-alpine`・`2-alpine`・`alpine` と同一 index digest `sha256:003a9780...`）の最終更新は `2026-11-13`（`linux/amd64` の最終 push は `2026-11-05`）のまま。`2.11.10*`・`2.12*` タグは 0 件で、直近（`2026-12-11`〜`13`）の更新は `builder*` 系と Windows 系タグのみで、実行用 Alpine イメージの再ビルドはない。
- **Grype 比較と次の一手**:
  - 後継安定版タグが存在しないため、候補イメージとの Grype 実測比較は実施していない。現行 `gateway/Dockerfile` のベースタグおよび `.grype.yaml` の 8 エントリ（`golang.org/x/net v0.60.0`・`github.com/klauspost/compress v1.20.1`・Go `stdlib go1.27.3`、期限 `2026-12-22`）は本 PR ではそのまま維持する。
  - **次回再確認の目安**: 期限当日の **`2026-12-22`**（または Dependabot による新 `caddy` タグ提案時）に再度上流を確認する。`2026-12-22` までに後継版（`2.11.10-alpine` / `2.12.0-alpine` 等）が出れば現行と候補を Grype で実測比較した上でタグ更新と `.grype.yaml` 整理の PR を作り、なお未公開なら保守者判断で `.grype.yaml` の再確認期限延長（目安: 2〜4 週間後の `2027-01-05`〜`2027-01-19`）または別 PR での対応方針を決める。

### 2026-12-22 gateway（`caddy`）イメージの Grype 再実測・上流再確認（`main` = `d662fbb`）
`.grype.yaml` の gateway 向け ignore 再確認日（`2026-12-22`）にあたり、上流 `caddy` の後継有無を公式情報（GitHub Releases / Tags・`caddyserver/caddy-docker`・Docker Hub）で再確認し、`gateway/Dockerfile`（`FROM caddy:2.11.9-alpine`、`apk upgrade --no-cache`）から `linux/amd64` イメージを新規ビルドした上で CI と同じ Grype 固定イメージ（`anchore/grype:v0.121.0@sha256:621d56d1...`、`--only-fixed`、Grype DB ビルド `2026-12-21T06:26:26Z`）で実測した（イメージタグは変更していない）。

- **上流の確認結果（後継なし）**:
  - `caddyserver/caddy`（GitHub Releases / Tags）: 最新リリース・タグは引き続き `v2.11.9`（`2026-11-05` 公開）のままで、`v2.11.10` / `v2.12.0` 等の後継版やプレリリースは未公開。
  - `caddyserver/caddy-docker`: 最新コミットは引き続き `366249a1b4`（`2026-11-05`、`v2.11.9` 向け更新）のままで更新はない。
  - Docker Hub `library/caddy`: 現行 `caddy:2.11.9-alpine` の index は引き続き `sha256:003a9780...`（最終更新 `2026-11-13`、`linux/amd64` 最終 push `2026-11-05`、`linux/arm64` 最終 push `2026-11-05`）。`2.11.10` 系・`2.12` 系タグはいずれも 0 件で、直近更新（`2026-12-11`〜`13`）は `builder*` 系と Windows 系タグのみで実行用 Alpine イメージの再ビルドはない。
- **現行 gateway イメージの Grype 実測結果（`linux/amd64`、`--only-fixed`）**:
  - **`.grype.yaml` 適用あり（CI 同等 `--fail-on high`）**: **exit code 0**（Critical 0 / High 0 / Medium 7 / Low 1）。新規の修正可能な high / critical はなく、Alpine OS パッケージも `apk upgrade --no-cache` で解消済み。
  - **`.grype.yaml` 適用なし（生の結果）**: Critical 0 / **High 7** / Medium 7 / Low 1（計 15 件）。High 7 件はすべて上流 Caddy バイナリ組み込み Go モジュール由来で既存の `.grype.yaml` 対象内だった:
    - `golang.org/x/net v0.60.0`: `GO-2026-7051`（修正 `0.64.0`）・`GO-2026-6860`（修正 `0.62.0`）
    - `stdlib go1.27.3`: `GO-2026-7051`・`GO-2026-7052`・`GO-2026-7037`・`GO-2026-7038`（修正 `1.27.5` 等）
    - `github.com/klauspost/compress v1.20.1`: `GHSA-fpmh-frq8-7rj8`（修正 `1.20.2`）
    - 補足: `.grype.yaml` の 8 エントリのうち `GO-2026-6865`（`GHSA-fpmh-frq8-7rj8` と同一の `klauspost/compress v1.20.1` 問題）は今回の DB では重複出力されなかったが、本体パッケージは未修正のままのため 8 エントリすべてを維持した。
    - Medium 7 件（`stdlib` `GO-2026-7039`・`GO-2026-6859`、`go.opentelemetry.io/otel*` `GHSA-q7gw-24fr-5p69` ×3・`GO-2026-6975`、`golang.org/x/net` `GO-2026-6866`）と Low 1 件（`stdlib` `GO-2026-7049`）もすべて上流 Caddy バイナリ由来。
- **対応と次回再確認日**:
  - 上流の後継安定版・再ビルドが存在しないため、`gateway/Dockerfile` のベースタグ（`caddy:2.11.9-alpine`）と `.grype.yaml` の 8 エントリは維持し、`.grype.yaml` の再確認日を従来の約 2 週間間隔に合わせて **`2027-01-05`**（または Dependabot による新 `caddy` タグ提案時）へ更新した。
