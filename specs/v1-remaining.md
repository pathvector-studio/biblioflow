# v1.0 の残り: 基準 5（本番での常用）と基準 6（クライアントの配布）のチェックリスト

> 作成: 2026-12-15（最終同期: 2026-12-18、`main` = `d4644dd`）。基準の定義は `RELEASING.md` の「1.0.0 when all of these hold」、基準 6 の設計は `specs/dist-clients.md`。基準 1〜4 は `RELEASING.md` で Done。5-1 記録案とデプロイ論点整理（#177）・5-2 手順書（#167）と一時インスタンスでの復元リハーサル記録（#184、本番復元ではない）・5-3 初回利用者点検（#174）・6-1 公開前点検（#166；`publish-mcp.yml` の `zizmor` 再確認は #182、MCP `Config` 秘密マスク修正は #199 でマージ済み）・6-2 R10 スクリーンショット（#168）と zip 検証（#173）・6-3 R8 検証（#163）と R11 事前確認手順書（#179）・`dist-clients` 同期（#164）・リリース前スモーク記録と次 MINOR リリース最終事前点検（`specs/release-smoke.md`、#176・#186）・code scanning 読み取り点検・第三者イメージ上流タグ確認（`specs/security-baseline.md`、#187・#216；gateway 新規 Go high 4 件の `.grype.yaml` ignore 追加は #198、再確認期限 2026-12-22・扱いは保守者判断待ち）・CHANGELOG 棚卸し（#181）・重複統合の添付孤児化の扱い案（`specs/duplicate-merge.md`、#190；保守者判断待ち）・ドキュメント同期（#188・#191・#195・#200・#203・#207・#211・#218・#219・#227・#231・#236・#242・#243・#247・#251・#255・#260）・境界テスト強化と最小修正（#180・#183・#185・#189・#192〔非 ASCII ISBN と注釈 `page_number` 上限の最小修正含む〕・#193・#194〔MCP・`read_pages` 不正 bbox の最小修正含む〕・#196〔インポート／エクスポート・NUL 文字の最小修正含む〕・#197〔認証・PAT・CSRF・権限〕・#201〔検索・クエリ内 NUL 文字の空白扱い最小修正含む〕・#202〔メタデータ取得クライアント・識別子・SSRF〕・#204〔運用スクリプト・`backup.sh`/`version.py` の最小修正含む〕・#205〔フロントエンド・CI への `npm test` 追加含む〕・#206〔ノート・タグ・コレクション・NUL 500 とタグ大小文字双子等の最小修正含む、最上位コレクション同名の扱いは保守者判断待ち〕・#208〔ワークスペース・メンバー・招待・空白/NUL 名拒否の最小修正含む〕・#209〔一覧クエリ・メタデータ入力の残り NUL 500 修正〕・#210〔AI チャット・矩形解説・翻訳・status・NUL 500 修正含む〕・#212〔参考文献・CSL〕・#213〔チャンク化・埋め込み・制御文字のみ行の最小修正含む〕・#214〔注釈・トークン名・表示名・webhook 説明の NUL 500 修正、schemas 全数点検〕・#215〔ゴミ箱・重複統合〕・#217〔メタデータ lookup クエリの NUL 422 修正〕・#220〔送信 webhook 配送〕・#221〔アップロード・ストレージ・画像・`identifier` NUL 422 化とシンボリックリンク再利用防止の最小修正含む〕・#222〔Watch Folder・フォルダ取り込み・ロールバック後 `MissingGreenlet` の最小修正含む〕・#228〔自動エクスポート・定期ジョブ〕・#229〔RSS/Atom フィード・保存した検索〕・#230〔本・章・学位論文〕・#232〔関連文献の `item_type` 返却修正と境界テスト〕・#233〔ヘルスチェック・更新通知・`update-status` 500 の最小修正含む〕・#234〔撤回警告・OA PDF・Crossref 通知内 NUL 除去の最小修正含む〕・#235〔関連文献の `retraction_status`/`retraction_dismissed` 返却修正と境界テスト〕・#237〔ワークスペース招待〕・#238〔インポートジョブ・実行中にワークスペース削除されたジョブの skip 最小修正含む〕・#239〔チャット保存済み会話・削除済み会話への追送 404 の最小修正含む〕・#240〔論文 API〕・#241〔注釈・深いネスト `position` の 422 拒否と編集/削除競合 500 修正含む〕・#244〔エクスポート・自動エクスポート境界・書き込み中行ロックによる孤児ファイル防止の最小修正含む〕・#245〔ワークスペース RSS/Atom フィード追加境界〕・#246〔コレクション境界・移動/削除/親指定作成のワークスペース単位直列化と循環検出停止の最小修正含む〕・#248〔Web スナップショット追加境界〕・#249〔EPUB 添付追加境界〕・#250〔PAT・トークン API 境界〕・#252〔書誌ファイルインポート追加境界〕・#253〔検索追加境界〕・#254〔重複検出・統合追加境界〕・#256〔ユーザー・認証・管理境界〕・#257〔タグ境界・点付き I の大文字小文字統一と同時タグ編集の行ロック直列化修正含む〕・#258〔送信 webhook 追加境界・作成上限のワークスペース行ロック直列化と不正 IDNA ホスト 422 化修正含む〕・#259〔認証の空白のみ表示名 422 拒否とパスワード変更中の削除済みユーザー 401 修正・#256 xfail 解消〕・#261〔メタデータ取得クライアント・識別子・SSRF 追加境界・不正リダイレクト/過深ネスト JSON/不正 CrossRef ペイロード 500 修正含む〕・#262〔運用スクリプト追加境界テスト〕）・Dependabot patch/minor 自動マージ（#223〜#226: `codeql-action`・frontend・mcp `ruff`・backend `fastapi`/`citeproc-py`）はマージ済み。本番復元の実施・PyPI 公開・ストア申請・手動ブラウザ確認・リリースはいずれも未実施。

担当の区別:
- **かおる必須**: 保守者のアカウント・本番データ・公開の判断が要るもの。エージェントは実施しない（`AGENTS.md` 6.2「体制」: タグ・リリース・デプロイ・秘密・外部への送信は毎回承認）。
- **うみ・エージェントで準備可**: リポジトリ内の作業（文書・CI・テスト・検証の手順）で、公開や外部アカウントを伴わないもの。PR までで、公開系のマージ判断は従来どおり。

## 裏取りした現状（2026-12-18、`main` = `d4644dd`）
- `RELEASING.md`: 基準 5・6 とも Status は「Not yet」。基準 5 の確認方法は「`STATUS.md` に記録、復元は本番データで `scripts/restore.sh --yes`」、基準 6 は「ストアと PyPI のページ」。
- `STATUS.md`（最終更新 2026-12-15 夕）: v0.4.0 のリリースと本番への反映（2026-12-10）が完了。基準 5 の常用日数・復元・外部利用者の記録はまだない。「予定」に基準 5・6 が残りとして書かれている。
- `LOOP.md`: `dist-clients` は状態 `waiting`（#155 で同期済み）。基準 5 は「ユーザーの運用（ループの対象外）」。
- `specs/dist-clients.md`: #164 で「一部実装済み・承認待ち」に同期済み。準備の PR #134（`43f13e6`）に加え、#163・#164・#166・#168・#173・#179 がマージ済み。実ファイルで以下を確認した:
  - `mcp/LICENSE`、`mcp/pyproject.toml` の `license-files`・`authors`・`classifiers`・`[project.urls]`・sdist の対象、`mcp/README.md`（PyPI 公開前のため #164 で `git+` 導入コマンドに統一）、`scripts/check-mcp-dist.py`、`ci.yml` の sdist / wheel のビルドと隔離環境での起動確認（R1〜R4）、2026-12-15 の公開前点検記録（#166；`publish-mcp.yml` の `zizmor` 再確認は #182 でマージ済み）
  - `.github/workflows/publish-mcp.yml`（`workflow_dispatch` のみ、`vX.Y.Z` 以外は拒否。spec の R5 の承認と PyPI / GitHub Environment `pypi` の設定は未）
  - `extension/icons/icon-{16,48,96,128}.png`、`manifest.mjs` の `icons`・`homepage_url`・Firefox の `data_collection_permissions: { required: ["none"] }`（`strict_min_version` は 2026-12-30 に `140.0`、Android は `gecko_android` で `142.0`。ESR 128 以前は対象外）（R7）
  - `extension/store/` の `listing-en.md`・`listing-ja.md`・`privacy.md`・`reviewer-notes.md`（R9）。`extension/store/screenshots/`（R10）は #168 でマージ済み、Chrome 提出用 zip（0.4.0）のビルドと検証は #173 で記録済み
- `specs/prod-restore-runbook.md`（#167・#184）: 基準 5-2 の本番復元手順書を追加済み（#167）。一時インスタンス（偽データ）での復元リハーサル（`restore.sh --check` → `--yes`、API 確認まで）は実施・記録済み（#184、7 章）。本番データでの `restore.sh --yes` とブラウザ確認は未実施。
- 基準 5-3 の初回導入・報告経路の読み取り点検（#174）: 壊れたリンク・矛盾した手順・テンプレート欠落がないことを確認・記録済み（公開文面・運用判断に関わる論点は未修正のまま）。
- `specs/release-smoke.md`（#176・#186）: 次リリース（v0.5.0 予定）に向けた一時インスタンスでの新規インストールと v0.4.0 からのアップグレード（`0010`〜`0016`、`restore.sh --check`、#176）、および `main` の MINOR 最終事前点検（CI・code scanning・Dependabot・`version.py check`・`[Unreleased]`、#186）を記録済み。手動ブラウザ確認・モデル取得・LLM は未実施、#139（ゴミ箱）の `Breaking` 扱い・旧カテゴリアラート整理は保守者判断待ち。また backend 実行イメージから `pip` を除去済み（#175、image-scan alert 272 解消）。
- `specs/security-baseline.md`（#187・#216）: 2026-12-16 の code scanning 読み取り専用点検と gateway `.grype.yaml` ignore 再確認（期限 2026-12-22 前に上流 Caddy `v2.11.9` 後継未公開）を記録済み。その後 2026-12-16 の grype DB 更新で検出された gateway の新規 Go high 4 件（`GO-2026-7051` / `GO-2026-7052` / `GO-2026-7037` / `GO-2026-7038`、上流 `caddy:2.11.9-alpine` 内包）を `.grype.yaml` に期限付き ignore として追記済み（#198、再確認期限 2026-12-22・扱いは保守者判断待ち）。さらに 2026-12-17 に第三者イメージ（`cloudflared`・`pgvector`・`tailscale`）および `gateway`（`caddy:2.11.9-alpine`）の上流タグ確認を読み取り専用で記録済み（#216。イメージタグ・`.grype.yaml` は未変更、上流 `caddy` 後継未公開を再確認）。CodeQL・自前イメージの open high/critical は 0 件でリリース条件を充足。残る他者イメージ（pinned 系）および旧タグ付きカテゴリアラート（111 件）の整理は保守者判断待ち。
- リリース前の文書・テスト点検: `CHANGELOG.md` `[Unreleased]` 棚卸し（#181）、ドキュメント現状同期（#188・#191・#195・#200・#203・#207・#211・#218・#219・#227・#231・#236・#242・#243・#247・#251・#255・#260）、関連文献・保存した検索の境界テスト（#180）、webhook 受け手例の実署名検証テストと堅牢性修正（#183）、EPUB・Web スナップショットの境界テストと symlink チェック修正（#185）、ワークスペース RSS/Atom フィードとゴミ箱・重複統合の境界テスト（#189）、本（ISBN）・学位論文/章・手書き/通常注釈の境界テストと最小修正（非 ASCII 数字 ISBN の 422 拒否・注釈 `page_number` 上限の 422 化、#192）、ブラウザ拡張（extract・flow・manifest・zip 再現性・ロケール整合）の境界テスト（#193）、MCP 境界テストと `read_pages` 不正 bbox スキップの最小修正（#194）、MCP `Config` 秘密マスク修正（`token`・`cf_client_secret` を `repr=False` 化、#199）、インポート／エクスポート境界テストと NUL 文字除去の最小修正（#196）、認証・PAT・CSRF・ワークスペース権限の境界テスト（#197）、検索境界テストとクエリ内 NUL 文字の空白扱い最小修正（#201）、メタデータ取得クライアント・識別子・SSRF の境界テスト（#202）、運用スクリプト（`backup.sh`・`restore.sh`・`deploy.sh`・`with-env.sh`・`version.py`）の境界テストと最小修正（同秒バックアップ世代削除の防止・`version.py set` の事前ファイル検査、#204）、フロントエンド（API・ヘルパー・AI・各画面）の境界テストと CI への `npm test` 追加（#205）、ノート・タグ・コレクションの境界テストと最小修正（NUL 文字 500 の 422 化・空白コレクション名の拒否・タグ大小文字双子の解消・`tag` フィルタ空白正規化、#206）、ワークスペース・メンバー・招待の境界テストと最小修正（空白ワークスペース名・NUL 文字名の 422 拒否、#208）、一覧クエリ（`q` フィルタの空白扱い）およびメタデータ・本・保存した検索・自動エクスポート入力の残り NUL 500 修正（#209）、AI（チャット・矩形選択解説・翻訳・status）の境界テストと最小修正（チャット・矩形解説の質問内 NUL 500 の 422 化、#210）、参考文献・CSL の境界テスト（#212）、チャンク化・埋め込みの境界テストと最小修正（制御文字のみの行の除去、#213）、注釈・トークン名・表示名・webhook 説明の NUL 500 修正（schemas 全数点検、#214）、ゴミ箱・重複統合の境界テスト（#215）、メタデータ lookup クエリの NUL 422 修正（#217）、送信 webhook 配送の境界テスト（#220）、アップロード・ストレージ・画像の境界テストと最小修正（`identifier` フォーム欄 NUL の 422 拒否・`place_file` のライブラリ内シンボリックリンク再利用防止、#221）、Watch Folder・フォルダ取り込みの境界テストと最小修正（PDF 取り込み失敗ロールバック後の `MissingGreenlet` 修正、#222）、Dependabot patch/minor 自動マージ（#223 `codeql-action`・#224 frontend・#225 mcp `ruff`・#226 backend `fastapi`/`citeproc-py`）、自動エクスポート・定期ジョブの境界テスト（#228）、ワークスペース RSS/Atom フィード・保存した検索の境界テスト（#229）、本（ISBN）・章・学位論文の境界テスト（#230）、関連文献の `item_type` 返却修正と境界テスト（#232）、ヘルスチェック・更新通知の境界テストと `GET /api/v1/system/update-status` 500 の最小修正（#233）、撤回警告・OA PDF 取得の境界テストと Crossref 通知内 NUL 除去の最小修正（#234）、関連文献の `retraction_status`/`retraction_dismissed` 返却修正と境界テスト（#235）、ワークスペース招待の境界テスト（#237）、サーバーフォルダからのインポートジョブ境界テストと実行中にワークスペース削除されたジョブの skip 最小修正（#238）、チャット保存済み会話の境界テストと削除済み会話への追送 404 の最小修正（#239）、論文 API の境界テスト（#240）、注釈の境界テストと深いネスト `position`（32 階層超）の 422 拒否・編集/削除競合 500 の最小修正（#241）、エクスポート・自動エクスポートの追加境界テストと書き込み中行ロックによる孤児ファイル防止の最小修正（#244）、ワークスペース RSS/Atom フィードの追加境界テスト（#245）、コレクションの境界テストと移動/削除/親指定作成のワークスペース単位直列化・循環検出停止の最小修正（#246）、Web ページスナップショットの追加境界テスト（#248）、EPUB 添付の追加境界テスト（#249）、PAT・`/api/v1/tokens` の境界テスト（#250）、書誌ファイルインポート（`/api/v1/imports`）の追加境界テスト（#252）、検索（`/api/v1/search`・`/search/status`）の追加境界テスト（#253）、重複検出・統合の追加境界テスト（#254）、ユーザー・認証・管理の境界テスト（#256）、タグの境界テストと最小修正（大文字点付き I の PostgreSQL 側 `lower()` 統一と同時タグ編集の論文行ロック直列化、#257）、送信 webhook の追加境界テストと最小修正（作成上限チェックのワークスペース行ロック直列化と不正 IDNA ホストの 422 拒否、#258）、認証の空白のみ表示名 422 拒否・パスワード変更中の削除済みユーザー 401 修正（#256 の xfail 解消、#259）、メタデータ取得クライアント・識別子・SSRF の追加境界テストと最小修正（不正リダイレクト `Location` の `BlockedDestination` 化・過深ネスト JSON の `UpstreamError` 化・不正 CrossRef ペイロードの 500 回避、#261）、運用スクリプト（`backup.sh`・`restore.sh`・`deploy.sh`・`with-env.sh`・`version.py`・`check-access.sh`・`migrate-redis-to-valkey.sh`）の追加境界テスト（#262）がマージ済み。なお #189 の点検で判明した、重複統合時に削除される duplicate 論文の EPUB / Web スナップショット添付がディスク上に孤児として残る挙動については、#190 で `specs/duplicate-merge.md` に扱い案（選択肢 A〜D とデータ損失リスク）を記録済みで、決定は保守者判断待ち。また #206 で確認された最上位コレクション（`parent_id IS NULL`）の同名許可の扱いも保守者判断待ち。
- Firefox `web-ext lint`（#163、`specs/dist-clients.md` R8）: `data_collection_permissions` 宣言後にエラー 0・通知 0・警告 2（`strict_min_version` 128 によるもの）を記録済み。2026-12-30 に `strict_min_version` を `140.0`（Android `142.0`）へ上げて警告 0 を確認し、R8 は完了。R11 の事前確認手順書（自動化／手動の切り分け・手順・記録テンプレート）は `specs/dist-clients.md` に整理済み（#179）。Firefox 実機での動作・ホスト権限のダイアログ・出版社のサイトでの PDF の取得と保存・Cloudflare Access の内側は未確認（R11 未実施）。
- `README.md`・`mcp/README.md` の MCP 導入はどちらも `git+` 形式（#164 で統一済み。PyPI 公開後に R6 で `uvx biblioflow-mcp` へ切替）。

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
  - （提案済み #177）`STATUS.md` に書く記録の形（開始日、週ごとの件数、障害の有無、デプロイした版）の案を下に整理済み（`STATUS.md` は親だけが書くため未変更）。
  - （整理済み #177）期間中にデプロイが挟まる場合の扱い（論点 A〜D）を下に整理済み（決定はかおる）。
- **記録の形の案**（2026-12-15。案のみ。`STATUS.md` は変更していない。親セッションが採用するときに書く）:
  - 置き場所: `STATUS.md` の「進行中」に 1 項目「基準 5-1 の常用」を置き、週の行を足していく。28 日を満たしたら「直近の完了」へ移し、`RELEASING.md` の基準 5 の Status 更新 PR から参照する。
  - 書く形（本番のホスト名・パス・ユーザー名・論文名は書かない。件数だけ）:
    ```
    - 基準 5-1 の常用: 開始 YYYY-MM-DD（版 vX.Y.Z）、終了予定 YYYY-MM-DD（+27 日）
      - 週 1（MM-DD〜MM-DD）: 論文 N（+n）・PDF N・注釈 N・ユーザー N／障害 なし|あり（概要と復旧、データ損失の有無）／デプロイ なし|vX.Y.Z（MM-DD、ロールバック なし|あり）／確認 backup.sh の MANIFEST（YYYYMMDDTHHMMSSZ）
      - 週 2 …
    ```
  - 週ごとの件数: 毎週同じ曜日に本番の clone で `scripts/backup.sh` を実行し、その `MANIFEST` の `papers`・`annotations`・`users`・`workspaces`・`pdf_files`（必要なら `epub_files`・`snapshot_files`）を写す。デプロイした週は `deploy.sh` が直前に取るバックアップの `MANIFEST` も使える。
  - データ喪失なしの確認方法: (1) 週ごとの `MANIFEST` の件数が前週から減っていない、または減った分が利用者自身の操作（ゴミ箱からの完全削除・重複の統合）で説明できる。`MANIFEST` の `papers` はゴミ箱の論文も数え、ノートは数えないので、ノートは画面で数件を開いて中身が残っていることを見る。(2) 毎週、前週に足した論文から数件を選び、PDF が開けて注釈が残っていることを画面で確かめる。(3) 期間中に 1 回、`scripts/restore.sh --check` を最新のバックアップに対して通す（5-2 の `--yes` と同じ回にしてもよい）。
  - 障害: 「アクセスできない・操作が失敗する」が利用者から見えたものを書く（自分で直したものも含む）。データ損失を伴う障害と伴わない障害を分けて書く。
- **期間中のデプロイの扱い（論点の整理。決めるのはかおる）**:
  - 論点 A（継続とみなすか）: `deploy.sh` は更新の直前にバックアップを取り、ref を切り替えて `up -d --wait` と readyz まで確かめるので、短い停止はある。案は「`deploy.sh` で更新し、その週の件数が減っていなければ常用の継続とみなす（停止は障害に数えない）」。対案は「期間中はデプロイしない（版を固定する）」で、v1 の基準を満たした版がどれかは明確になるが、セキュリティ修正の反映を 4 週間止めることになる。
  - 論点 B（ロールバック・マイグレーション）: デプロイが失敗してロールバックしたとき、特にマイグレーション後に `restore.sh --yes` で直前のバックアップへ戻したときは、その間に足したデータが戻る可能性がある。これを「障害（データ損失なし）」「データ損失（起点をやり直す）」のどちらに数えるか。
  - 論点 C（どの版で満たしたとするか）: 期間中に複数の版が動いた場合、`RELEASING.md` の基準 5 は「最後に動いていた版」で満たしたと書くか、期間中の版をすべて列挙するか。
  - 論点 D（デプロイしてよいもの）: 期間中のデプロイを、リリースタグ（`vX.Y.Z`）だけに限るか、`main` の任意のコミットも許すか。
- **かおるが決める論点（エージェントは決めない）**: 起点の日付（v0.4.0 の反映日 2026-12-10 か、記録を始めた日か）、「常用」の定義（毎日何をしたら 1 日と数えるか、使わなかった日があっても連続とみなすか）、上の論点 A〜D、障害・データ損失があったときに起点をやり直すかどうか。
- **次の一手**: かおるが起点の日付・「常用」の定義・論点 A〜D を決め、親セッションが上の形で `STATUS.md` に「基準 5-1 の常用: 開始 YYYY-MM-DD」の項目を足す。

### 5-2. 実際のバックアップからの復元（本番データで `scripts/restore.sh --yes`）
- **現状**: `scripts/backup.sh`・`scripts/restore.sh`（`--check` / `--yes`）と、本番復元手順書 `specs/prod-restore-runbook.md`（#167）を用意済み（運用スクリプトの境界テストと `backup.sh` の同秒世代削除防止の最小修正は #204、追加境界テストは #262 でマージ済み）。CI の compose ジョブと `upgrade` ジョブ（#136）が往復と `restore.sh --check` を検査している。一時インスタンス（偽データ）での事前リハーサル（`restore.sh --check` → `--yes`、件数・ファイル sha256・Cookie・PAT・検索の API 確認まで。ブラウザ表示確認は未）は 2026-12-16 に実施・記録済み（#184、`specs/prod-restore-runbook.md` 7 章）。本番データでの `--yes` の実施記録はない。2026-12-30: 2027 年 2 月に 1 回で通すための実施票 `specs/v1-restore-drill.md` と、一時インスタンスで「バックアップ → 全消去 → 復元 → 全テーブル・全ファイルの一致確認」を自動で行う `scripts/restore-drill.sh`（v0.5.1 で 2 回合格）、読み取り専用の `scripts/fingerprint.sh` を用意した。2026-12-31: 旧版のバックアップ → 全消去 → 旧版で復元 → `deploy.sh` で現行版へ、を自動で行う `scripts/restore-drill.sh cross` を追加（v0.4.0 → main で合格。旧スナップショットを現行版へ直接 `--yes` すると壊さずに失敗することも確認。`specs/v1-restore-drill.md` H 章）。
- **未充足**: 本番データで 1 回、実際に `restore.sh --yes` で置き換え、復元後に件数・PDF・ログインが元どおりであることの確認と記録。
- **かおる必須**:
  - 実施の日時を決める（`--yes` は API / worker を止めるので、短い停止がある）。
  - 本番の clone で `scripts/backup.sh` → `scripts/restore.sh --check <backup>` → `scripts/restore.sh --yes <backup>` を実行する（`--yes` は直前に自動でもう 1 つバックアップを取る）。
  - 復元後に、ブラウザでのログイン・PAT での `/api/v1/papers/light`・PDF の表示・キーワード検索を確かめる。
- **うみ・エージェントで準備可**:
  - （用意済み #167）本番での手順書（`specs/prod-restore-runbook.md`、ホスト名やパスを書かず `RELEASING.md` の Rolling back と整合）。
  - （実施・記録済み #184）`BF_INSTANCE` を分けた一時インスタンス（偽データ）で同じ手順を事前に通し、結果を `specs/prod-restore-runbook.md` 7 章に記録済み（本番には触れていない）。
- **次の一手**: 手順書（#167）と一時インスタンスでの事前リハーサル記録（#184）は用意済み（`specs/prod-restore-runbook.md`）。かおるが本番での実施日を決め、手順書に沿って本番データで実施・記録する。

### 5-3. 保守者以外の利用者 3 人
- **現状**: 外部利用者の記録はない。`SUPPORT.md`（#120）、Discussions、`install.sh` の配信はある。
  - 2026-12-15 の初回導入・報告経路の読み取り点検（#174）: `install.sh`、`README.md` 導入部（Quick start / Setup / Create a user）、`.github/ISSUE_TEMPLATE/`（`bug.yml`・`feature.yml`・`config.yml`）、GitHub Discussions カテゴリ（`gh api` で確認: 有効、既定 6 種 `Announcements` / `General` / `Ideas` / `Polls` / `Q&A` [回答可] / `Show and tell`）、`SUPPORT.md` を確認。壊れたリンク・矛盾した手順・テンプレートの欠落は**なし**（ラベル `bug` / `enhancement` も存在）。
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
  - （点検済み #174）初回導入手順（`install.sh`・`README.md` 導入部）と報告経路（Discussions のカテゴリ、issue テンプレート、`SUPPORT.md`）の読み取り点検は完了（見つけた論点の反映は公開文面・運用判断に関わるため保守者判断待ち）。
  - 初めての人がつまずく所を減らす作業（点検で見つかった論点の修正 PR）は保守者の判断後に提案する。
  - 初回導線の自動スモーク（`scripts/first-success-smoke.sh`、CI の `first-success` ジョブ）: 検証対象のコミットを `install.sh` で入れて起動し、表示された `create-user` の手順で最初のユーザーを作成する。ブラウザと同じセッション（Cookie と Origin）でログインし、空のライブラリ（件数 0、#358 の案内が出る条件）と案内のリンク先（`/library`・`/add`・`/settings`）を確認する。最初の PDF を「追加」画面と同じ形でアップロードし、索引が付いた後にライブラリの検索欄（タイトルは `/papers/light`、PDF 本文は `/search`）で見つかること、論文の画面で同じ PDF が返ることまで確認する。前の版から上げる経路（`upgrade-test.sh`）と復元の経路（`restore-drill.sh`）は PAT で別に検証している。実際のブラウザでの表示と外部利用者は対象外。
  - 基準 6 の公開（ストア・PyPI）が済むと導入の手間が減るので、5-3 と 6 を並行で進める。
- **次の一手**: かおるが「利用者」の定義と記録の形を決める。

---

## 基準 6: Installable clients

### 6-0. `specs/dist-clients.md` の承認と状態の整理（前提）
- **現状**: #164 で `specs/dist-clients.md` を「一部実装済み・承認待ち」に、#155 で `LOOP.md` の `dist-clients` を `waiting` に同期済み。準備の実装（#134）はマージ済みだが、「承認時に決めること」1〜5 は未決定（#134 で `publish-mcp.yml` は `workflow_dispatch` のみ＝案 B 相当、`strict_min_version` は `128.0`＝案 A 相当で配置されている）。2026-12-30 に保守者が推奨案で確定: トリガーはタグ push 自動＋ Environment `pypi` の承認ゲート（Environment の作成と Pending Publisher の登録は保守者の残作業）、プライバシーポリシーは `https://biblioflow.pathvector.dev/privacy`（公開済み）、`strict_min_version` は `140.0`（Android `142.0`）、デモ環境なし、CWS のデータ使用の申告は案 A。
- **かおる必須**: ~~承認時に決めること 1〜5~~（2026-12-30 に確定、`specs/dist-clients.md`）。残る判断は PyPI に最初に出す版と、公開済みプライバシーページへの追記の反映（理由と推奨案は `specs/dist-clients.md` の「まだ保守者の判断が要るもの」）。
- **うみ・エージェントで準備可**: 決定を受けて、`specs/dist-clients.md` と `LOOP.md` のチェック・状態を確定させる PR。
- **次の一手**: かおるが 5 項目を決める。

### 6-1. PyPI（`biblioflow-mcp` → `biblitide-mcp`）
- **状態（2027-01-01 同期）: 完了。** `biblioflow-mcp` 0.5.1（2026-12-30、初回）・0.5.2 と、改名後の `biblitide-mcp` 0.5.3（2026-12-31）を、`publish-mcp.yml` のタグ push（3 回とも成功）と Environment `pypi`（`required_reviewers`、タグ `v*.*.*` だけ）の承認で公開済み。一般環境からの `uvx biblitide-mcp` の起動（環境変数なしで終了コード 2）は #386 で確認した。`README.md`・`mcp/README.md` は `uvx biblitide-mcp` を案内し、`RELEASING.md` には公開の承認と公開後の確認の手順、基準 6 の PyPI 分が済んだことを足した（`specs/dist-clients.md` R5・R6、`specs/mcp-pypi-publishing.md`）。基準 6 の残りは 6-2・6-3（ストア）。旧名 `biblioflow-mcp` の Archive などは `specs/rename-channels.md` で扱う。以下は公開前の記録。
- **現状（公開前の記録）**: パッケージの中身・CI のビルド検査（R1〜R4）と `publish-mcp.yml`（手動起動のみ）はリポジトリにある。PyPI 側の登録と公開はしていない。`README.md`・`mcp/README.md` の導入はまだ `git+`（#164 で統一）。
  - 2026-12-15 の公開前点検（#166）: `uv build --directory mcp`、`python3 scripts/check-mcp-dist.py`、`python3 scripts/version.py check`、`python3 -m tarfile -l` / `python3 -m zipfile -l` を実施し、**問題なし**（版は `VERSION` = `0.4.0` と一致）。
  - 中身とワークフロー確認（#166）: sdist（10 ファイル: `src/biblioflow_mcp/*.py`、`LICENSE`、`README.md`、`pyproject.toml`、`PKG-INFO`、hatchling 既定の `.gitignore`。`uv.lock`・`tests/` なし）と wheel（10 ファイル: `biblioflow_mcp/*.py`、`dist-info/{METADATA,WHEEL,entry_points.txt,licenses/LICENSE,RECORD}`）に秘密・個人情報・不要ファイルはなし。`.github/workflows/publish-mcp.yml` も手動トリガー（`workflow_dispatch`）のみ・最小権限・全 5 Action の SHA 固定を再確認した。
  - 2026-12-16 の `zizmor` 再確認と全ワークフロー読み取り点検（#182）: 既存 CI の `zizmor` ジョブ（`.github/workflows/ci.yml`、`uvx zizmor@1.31.1 --format github .github/workflows`）が直近 `main`（`963406f`、CI run `49686545333` / job `153049348436`）で成功し、`publish-mcp.yml` を含む全 8 ワークフローを検査して指摘 0・`zizmor: ignore` 0・設定ファイルによる抑止なしを確認（ローカルに `zizmor` 未導入のため新規インストールは行わず、直近 `main` の CI オンライン監査結果と全ワークフローの読み取り点検で代替確認）。全 8 ワークフロー（`api-compat.yml` / `audit.yml` / `changelog.yml` / `ci.yml` / `codeql.yml` / `image-scan.yml` / `model-artifact.yml` / `publish-mcp.yml`）の点検でも、最小権限（`publish-mcp.yml` は top-level `{}`・`build` が `contents: read`・`publish` が `id-token: write` + `environment: pypi`、他も読み取り専用または最小限の書き込み権限。`model-artifact.yml` は手動単一ジョブで top-level 宣言）、全 40 件の Action `uses:` が 40 桁コミット SHA 固定・全 21 件の `actions/checkout` が `persist-credentials: false`、`pull_request_target` なし、カスタム秘密なし（`publish-mcp.yml` は OIDC Trusted Publishing のみ、`ci.yml` / `model-artifact.yml` は標準トークンのみ）を確認し、**問題なし**。
- **未充足**: PyPI に公開されていて、一般の環境で `uvx biblioflow-mcp` が動くこと（R5 の運用、R6）。
- **かおる必須**:
  - PyPI のアカウント（2FA）と、`biblioflow-mcp` の名前の空きの確認。
  - PyPI の Pending Publisher の登録（リポジトリ `storydrift/biblioflow`、ワークフロー `publish-mcp.yml`、環境 `pypi`）。
  - GitHub の Environment `pypi` の作成と Required reviewers の設定。
  - 公開する版の決定（今の最新タグか、次のリリースか）と、`publish-mcp.yml` の起動・承認。
  - 公開後、一般の環境で `uvx biblioflow-mcp` の起動確認。
- **うみ・エージェントで準備可**:
  - （点検済み #166）公開前の点検: `uv build --directory mcp` と `scripts/check-mcp-dist.py` をローカルで通し、sdist / wheel の中身（秘密・個人情報・不要ファイルがないこと）と `publish-mcp.yml` を確認済み。
  - （確認済み #182）`publish-mcp.yml` が `zizmor` を通っていることの再確認と、全 8 ワークフローの権限・SHA 固定・`pull_request_target`・秘密の扱いの読み取り点検。
  - 公開後の R6: `README.md`・`mcp/README.md` の MCP 導入を `uvx biblioflow-mcp` に変え、`git+` を「未リリースの main を試す」として残す PR。`RELEASING.md` に PyPI 公開の手順と基準 6 の状態を足す PR（公開の後で）。
- **次の一手**: かおるが PyPI のアカウントと Pending Publisher を用意する。

### 6-2. Chrome Web Store（BiblioFlow Clipper）
- **現状**: manifest の要件（アイコン・`homepage_url`）、掲載文面（EN/JA）・プライバシー開示文案・審査メモはある。R10 のスクリーンショット（`1280×800` PNG 3 枚）と小プロモタイル（`440×280` PNG）は #168 でマージ済み。ストアのアカウント・提出はしていない。
  - 2026-12-15 の提出用 zip 作成・検証（版 `0.4.0`、#173）: `node extension/build.mjs`（`biblitide-clipper-chrome-0.4.0.zip` 23,302 B、`extension/dist/` は `.gitignore` 対象で未コミット）、`node scripts/check-extension.mjs`（20 ファイル、依存ゼロ・ホワイトリスト通過）、`node --test 'extension/test/*.test.js'`（30/30 成功；その後 #193 で extract・flow・manifest の境界テストを追加済み）、`python3 -m zipfile -l`（計 20 ファイル・非圧縮計 48,602 B: `manifest.json`、`_locales/` 2、`icons/` 4、UI 5、`src/*.js` 8。秘密・個人情報・テスト・ソースマップ・`store/` なし）を確認済み（詳細は `specs/dist-clients.md`）。
- **未充足**: デベロッパー登録、提出と審査の通過（プライバシーポリシーは 2026-12-30 に公開済み。`privacy.md` への追記の反映は提出前に要る）。
- **かおる必須**:
  - Chrome Web Store のデベロッパー登録（初回の登録料・本人確認・EU DSA の Trader 区分の選択）。
  - ~~プライバシーポリシーの公開先の決定と公開~~（2026-12-30 に `https://biblioflow.pathvector.dev/privacy` で公開済み）。`privacy.md` を変えたら公開ページへ反映する（biblioflow-web のマージは本番公開なので毎回承認）。
  - zip のアップロード、掲載文面・権限の理由・プライバシーの入力、提出、差し戻しへの対応。
  - 掲載文面の最終確認（`extension/store/` の文案は下書き。公開してよい文面かはかおるが決める）。
- **うみ・エージェントで準備可**:
  - （#168 でマージ済み）R10 のスクリーンショットと小プロモタイル: `BF_INSTANCE` を分けた一時インスタンス（偽データ・オープンアクセス論文）で撮影し、`extension/store/screenshots/` に配置済み。
  - （検証・記録済み #173）提出用 zip の作成（`node extension/build.mjs`）と `node scripts/check-extension.mjs`・`node --test 'extension/test/*.test.js'`・zip 中身の確認（版 `0.4.0`）。提出前の最新版での再ビルドは公開時に実施。
  - 保存フローの通し検証: 拡張側（フィクスチャ → ページの読み取り → inspect → save、API はメモリ上の偽物）は `extension/test/publisher-flow.test.js`（#356）。API 側は `backend/tests/test_extension_clip_flow.py` で、拡張と同じ形のリクエスト（PAT のみ・Cookie と Origin なし、multipart の `file`=`paper.pdf`・`workspace_id`・`identifier`、metadata-only の識別子 → タイトルへの切り替え）を実際の API に送り、拡張が読む応答（`id`・`has_pdf`・`created_at`、409 の `paper_id`、`paper_in_trash`、401/403/404）と、保存した論文がライブラリの検索（`/papers/light` の `q`・`status=wishlist`）で見つかることまでを確認する。実際のブラウザ・出版社サイト・ストア版は対象外。
- **次の一手**: 6-0 の決定は 2026-12-30 に確定（プライバシーポリシーは `https://biblioflow.pathvector.dev/privacy` で公開済み、データ使用の申告は案 A＝`extension/store/cws-privacy-form.md`、デモ環境なし＝`extension/store/reviewer-notes.md`）。残りはかおるのデベロッパー登録・掲載文面の最終確認・提出。

### 6-3. Firefox Add-ons（AMO）
- **現状**: `data_collection_permissions` の宣言は入った。宣言後の `web-ext lint`（2026-12-15、web-ext 10.10.0、#163）はエラー 0・警告 2。警告はどちらも `strict_min_version` 128 がこのキーに対応する版（Firefox 140、Android 142）より古いというもの（詳細は `specs/dist-clients.md` の R8）。R11 の事前確認手順書は #179 で `specs/dist-clients.md` に追加済み。Firefox 実機での動作（R11）は未実施・未記録。2026-12-30 に `strict_min_version` を `140.0`（Android は `gecko_android` で `142.0`）へ上げ、`web-ext lint` 警告 0 を確認した（R8 完了）。
- **未充足**: R11（Firefox でのホスト権限のダイアログ、OA 論文の PDF つき保存、未購読ページの wishlist 保存、接続テスト）、AMO のアカウントと提出・審査の通過。
- **かおる必須**:
  - AMO のデベロッパーアカウントの作成。
  - zip のアップロード、掲載文面・プライバシーポリシー・審査メモの入力、提出、差し戻しへの対応。
  - R11 のうち実際の Firefox で権限のダイアログを見る確認（自動操作では実際のダイアログを確かめられないため、かおるの操作が要る可能性が高い）。
- **うみ・エージェントで準備可**:
  - （実施・記録済み #163）R8: Firefox 用のビルドに `web-ext lint` をかけて結果を `specs/dist-clients.md` に記録済み（`extension/` に依存は足していない）。
  - （整理済み #179）R11 の事前確認手順書（自動化できる部分と手動確認が必須な部分の切り分け・手順・記録テンプレート）は `specs/dist-clients.md` の「Firefox R11 事前確認の手順」に整理済み。残る任意準備は一時インスタンス＋自動ブラウザでの疎通確認など。
- **次の一手**: ~~`strict_min_version` の判断~~（2026-12-30 に `140.0`／Android `142.0` で決定、R8 完了）。残りは Firefox 140 以降での R11 の実機確認と AMO への提出（保守者の操作）。

---

## 順番の提案
1. かおる: 6-0 の 5 項目の決定、5-1 の起点の日付、5-3 の「利用者」の定義（どれも判断だけで、すぐ決められる）。
2. うみ・エージェント（並行）: 5-1 の記録案・デプロイ論点整理（#177 済み）、5-2 の手順書（#167 済み）と一時インスタンス事前リハーサル（#184 済み）、5-3 の初回導入・報告経路点検（#174 済み）、6-1 の公開前点検（#166 済み；`zizmor` 再確認は #182 でマージ済み）、6-2 の R10（#168 済み）と zip 検証（#173 済み）、6-3 の R8（#163 済み）と R11 事前確認手順書（#179 済み）。リポジトリ側で事前に準備できる主な項目はほぼ完了しており、残りは保守者の判断・操作待ち（6-3 の R11 の一時インスタンス＋自動ブラウザ疎通などの任意準備を除く）。
3. かおる: PyPI の Pending Publisher → 公開。続けて CWS・AMO の登録と提出（審査に日数がかかるので早めに）。
4. かおる: 5-2 の本番での復元（常用期間の中で 1 回）。
5. 4 週間の経過と外部利用者 3 人がそろったら、`RELEASING.md` の基準 5・6 の Status を更新する PR → 1.0.0 のリリース PR。

## リスク・注意
- `mcp/README.md` の導入コマンドは #164 で `git+` 形式に統一済みだが、PyPI 公開まで `biblioflow-mcp` の名前を第三者に取られる可能性がある（名前の確保はかおるの判断）。
- `specs/dist-clients.md` と `LOOP.md` の状態の表記は #155・#164 で実態に同期済み。6-0 の 5 項目の決定後に最終確定する。
- 本番での `restore.sh --yes` は停止を伴う。マイグレーションをまたぐ版のバックアップを戻すときは `RELEASING.md` の Rolling back の順（先に版を戻す）に従う。
- ストアの審査は差し戻しがありうる（広い `optional_host_permissions`、審査担当者がサーバーを持たないこと）。対策は `specs/dist-clients.md` の「審査リスクと対策」。
- 外部利用者の記録に個人情報を書かない（`scripts/check-private-info.py` の対象）。
