# LOOP

開発ループ（`.claude/skills/dev-loop/SKILL.md`、`/loop dev-loop スキルでループを 1 周回して` で回す）のキュー。上から順に処理する。体制は `specs/agent-workflow.md`。

状態:
- `ready` — ユーザーが計画を承認済み。ループが実装 → PR → CI green → マージまで進める
- `spec` — 計画がまだない。ループは spec を書いて PR を出し、承認を待つ（マージしない）
- `waiting` — ユーザーの判断・操作待ち（理由を書く）。ループは飛ばす
- `done` — 完了（PR 番号）

項目を足す・順番を変える・`spec` を `ready` にするのはユーザー（または、ユーザーの承認を受けた親セッション）。ループ自身は `ready` を作らない。

## キュー
| ID | 内容 | 状態 | メモ |
|---|---|---|---|
| security-baseline | セキュリティの基盤（SECURITY.md、CodeQL、イメージの脆弱性検査、audit.yml の extension ジョブ、Actions の SHA 固定と zizmor、RELEASING のセキュリティの節、任意の更新通知） | done | #65・#66・#68・#69・#71（ヘルスチェック・更新通知の境界テストと `update-status` 500 修正は #233） |
| community | コミュニティのファイル（CONTRIBUTING・CODE_OF_CONDUCT・issue / PR テンプレート）と README の刷新 | done | #72（Code of Conduct はユーザーの連絡先待ち） |
| d-csl | トラック D: 引用スタイル（CSL）での参考文献の出力のみ | done | #74（参考文献・CSL の境界テスト強化は #212） |
| translate | PDF の翻訳: 選んだ文章の翻訳のみ | done | #76（翻訳を含む AI 境界テスト強化・chat/explain の NUL 500 修正は #210、保存済みチャット会話の境界テストと削除済み会話への追送 404 修正は #239） |
| v1-compat | v1 の基準 3（互換性の約束）: リリースごとに OpenAPI（`openapi.json`）を Release に添えて公開し、API の破壊的変更を検出する（前のタグとの差分）。CI で前のリリースタグを入れてから今の版にアップグレードし、`restore.sh --check` まで通す | done | #131（R1〜R4）・#136（R5〜R7）。`specs/v1-compat.md` |
| dep-pypdf7 | pypdf 6 → 7（Dependabot #61） | done | #128（pypdf 7.1.0） |
| dep-bibtexparser2 | bibtexparser 1.x → 2（Dependabot #62） | done | #128（bibtexparser 2.1.0） |
| dist-clients | v1 の基準 6（クライアントの配布）の準備: biblioflow-mcp を PyPI に出せる形にする（パッケージの中身・版・trusted publishing の手順）と、拡張のストア掲載の文面・スクリーンショット・権限の説明。公開そのものはしない | waiting | spec のドラフト（#133）とリポジトリ側の準備 R1〜R4・R7・R9（#134）、R8 の `web-ext lint` 記録（#163）、spec / `mcp/README.md` 同期（#164）、PyPI 公開前点検（#166；`zizmor` 再確認は #182、MCP `Config` 秘密マスク修正は #199 でマージ済み）、R10 スクリーンショット（#168）、Chrome 提出用 zip 検証記録（#173）、Firefox R11 事前確認手順書（#179）は済み。spec の承認（「承認時に決めること」）、#134 で足した `publish-mcp.yml` の承認、R5・R6・R8（`strict_min_version` の判断）・R11 の実機確認は保守者の判断・操作待ち。公開・新しいワークフロー・アカウントの作成は毎回ユーザーの承認 |
| d-rest | トラック D の残り（重複・OA の PDF・注釈の書き出し・ゴミ箱・保存した検索・下線・撤回の警告・本（ISBN）・関連文献・モバイル・RSS・Web のスナップショット・学位論文と章・EPUB・手書き） | done | #135・#137〜#139・#141〜#147・#149・#151・#153・#154（ゴミ箱・重複統合の境界テスト強化は #189・#215・#254、RSS/Atom フィード・保存した検索は #229・#245、本・章・学位論文は #230、関連文献の `item_type` 返却修正と境界テストは #232・`retraction_status`/`retraction_dismissed` 返却修正と境界テストは #235、撤回警告・OA PDF の境界テストと Crossref 通知内 NUL 除去は #234、注釈の境界テストと深いネスト `position` 422・編集/削除競合 500 修正は #241、Web スナップショット・EPUB 添付の追加境界テストは #248・#249）。プラグインの仕組みは設計 spec（#156）と段階 0・段階 1（送信 webhook MVP、#169；配送・API 境界テスト強化と作成上限直列化・不正 IDNA ホスト 422 化修正は #220・#258）まで完了。段階 2 以降と Q4・Q5 は下の「ユーザー待ち」 |

## ユーザー待ち（ループの対象外）
- CODE_OF_CONDUCT.md の連絡先（専用のアドレス）。届いたら小さな PR で足し（Contributor Covenant 2.1 を参照する短い文面と、そのアドレスで受ける「Reporting」の節）、CONTRIBUTING からリンクする
- GitHub Sponsors の tier（文案は `specs/community.md` の末尾）
- Dependabot の minor・patch は自動マージ（保守者の判断 2026-12-08；直近は #223〜#226 の `codeql-action`・frontend・mcp `ruff`・backend `fastapi`/`citeproc-py` をマージ済み）。メジャー更新はユーザーの承認が要る
- Dependabot のメジャー更新（TypeScript 7、tailwind-merge 3、Tailwind 4、mcp SDK 2.x、eslint 10〔#129、上流のプラグイン待ち〕）: v1 の基準を終えてから 1 つずつ spec（ユーザー判断 2026-11-12）
- v1 の基準 5（本番での常用 4 週間・実際の復元・外の利用者 3 人）はユーザーの運用（5-1 の記録案・デプロイ論点は #177 で整理済み・起点と定義は判断待ち、5-2 の復元手順書 `specs/prod-restore-runbook.md` は #167 で用意・一時インスタンスのリハーサル記録は #184 で済み・運用スクリプト境界テスト強化は #204・#262・本番での実施日と実施は未、5-3 の初回導入・報告経路点検は #174 で済み・外部利用者は未）
- 次リリース（v0.5.0 予定）とサイト公開に向けた判断・確認待ち: #139（ゴミ箱）の CHANGELOG `Breaking` 扱い（CHANGELOG 棚卸しは #181、MINOR 最終事前点検は #186 で済み）、`specs/release-smoke.md`（#176・#186）で未実施の手動ブラウザ確認、`specs/security-baseline.md`（#187・#216）で記録した旧カテゴリアラート（タグ付き SARIF 残存分）・第三者イメージ上流タグ確認および gateway 新規 Go high 4 件の `.grype.yaml` ignore（#198、再確認期限 2026-12-22）の扱い、#189 で判明し `specs/duplicate-merge.md`（#190）に扱い案（A〜D）を記録した重複統合時の添付（EPUB / Web スナップショット）孤児化の扱い、#206 で確認された最上位コレクション（`parent_id IS NULL`）同名の扱い、`biblioflow-web` #6 のマージ判断
- 開発環境の `EMBEDDING_PROVIDER`
- トラック D の「プラグインの仕組み」（`specs/roadmap.md`、`specs/plugin-system.md`）: 段階 0・段階 1（送信 webhook MVP）は #169 で完了（配送・API 境界テスト強化と作成上限直列化・不正 IDNA ホスト 422 化修正は #220・#258）。未決の論点 Q4・Q5 と、段階 2 以降（別 spec 承認制）をキューに入れるかはユーザーの判断
