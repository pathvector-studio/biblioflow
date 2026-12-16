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
