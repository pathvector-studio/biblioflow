# STATUS

親セッションだけが更新する（体制は `specs/agent-workflow.md`）。最終更新: 2026-12-15 夕（#155〜#176 のマージを反映）

## 進行中
- 開発ループ（`/loop dev-loop スキルでループを 1 周回して`、`LOOP.md`）。`ready` の項目は残っていない。トラック D のプラグインの仕組みは段階 0（`docs/integrations.md`）と段階 1（送信 webhook MVP）を #169 で実装完了。段階 2 以降は段階ごとに別 spec の承認制で、論点 Q4・Q5 は未決（`specs/plugin-system.md`）
- minor・patch の Dependabot の PR と、エージェントの PR の自動マージの規則が有効（保守者の判断 2026-12-08・2026-12-12）

## 承認待ち（ユーザー）
- dist-clients（`specs/dist-clients.md`、基準 6）: spec の「承認時に決めること」（公開のトリガー、Firefox の `strict_min_version`、プライバシーポリシーの URL など）と、#134 で足した `.github/workflows/publish-mcp.yml`（手動トリガーのみ）・`pypa/gh-action-pypi-publish` の承認。R8 の `web-ext lint` 記録（#163）・spec / `mcp/README.md` 同期（#164）・PyPI 公開前点検（#166）・R10 のスクリーンショット（#168）・Chrome 提出用 zip 検証記録（#173）は完了。PyPI・Chrome Web Store・AMO のアカウントと公開、Firefox の実機確認は保守者の操作
- 次リリース（v0.5.0 予定）とサイト公開に向けた判断・確認待ち: #139（ゴミ箱による `DELETE /papers/{id}` のソフトデリート化）を CHANGELOG の `Breaking` に書くかの判断、`specs/release-smoke.md`（#176）で未実施の手動ブラウザ確認（前の版でログインしたブラウザのアップグレード後確認・新タブ表示）、`biblioflow-web` #6 のマージ判断（本番公開は毎回承認）
- plugin-system（`specs/plugin-system.md`）: 段階 0・1（#169）は完了。未決の論点 Q4（ワークスペース限定 PAT）・Q5（公式プラグイン）と、段階 2 以降を別 spec で進めるかの判断
- CODE_OF_CONDUCT.md の連絡先（専用のアドレス。個人のメールは書かない）。文面は用意済み。ファイルはまだない
- GitHub Sponsors の tier（文案は `specs/community.md` の末尾）。SUPPORT.md（#120）は Sponsors にリンク済み
- model-distribution の D5（既存の環境の扱い）: 保守者の環境での確認が要る

## 予定
- v1.0 の基準（`RELEASING.md`、`specs/v1-remaining.md`）: 1 移行・2 CSL・3 互換性の約束（#131・#136）・4 セキュリティは完了。残りは 5 本番での常用（4 週間・実際の復元〔手順書 `specs/prod-restore-runbook.md` は #167 で用意済み、本番での実施は未〕・外の利用者 3 人〔初回導入・報告経路の点検は #174 で済み、外部利用者は未〕）と 6 クライアントの配布（Chrome Web Store・AMO・PyPI。リポジトリ側の準備 #134・R8 #163・点検 #166・R10 #168・Chrome zip 検証 #173 済み。公開・提出は毎回ユーザーの承認）
- 未確認の検証（ユーザーの操作が要る）: ブラウザ拡張（Firefox での実動作、実際の権限のダイアログ、出版社のサイトでの PDF の取得と保存、ScienceDirect、Cloudflare Access の内側）、CSL の出力を Word / Google Docs に実際に貼ること、長く使われた大きな Zotero のライブラリ
- 依存関係: メジャー更新（TypeScript 7、tailwind-merge 3、Tailwind 4）と mcp SDK 2.x は v1 の基準を終えてから 1 つずつ spec を書く（ユーザー判断 2026-11-12。`dependabot.yml` の ignore に記載）
- biblioflow-mcp を外部の MCP カタログ（HOL Guard）に登録する: v1.0 になってから（PyPI に出すのが前提）

## 詰まり
- なし（Remote Control 経由では子セッションを起動できないので、子は subagent を既定にした）

## 直近の完了
- リリース前スモーク確認の記録（`specs/release-smoke.md`、#176。一時インスタンスでの新規インストールと v0.4.0 → `main` のアップグレード、`0010`〜`0016` マイグレーション、Cookie・PAT・データ・`restore.sh --check` を確認。手動ブラウザ確認・モデル取得・LLM は未実施）
- backend 実行イメージから `pip` を除去（#175。image-scan の high 指摘 GHSA-wf93-45jw-7689 / alert 272 を解消）
- v1.0 基準 5-3 初回利用者導入・報告経路の読み取り点検（#174）、基準 6-2 Chrome Web Store 提出用 zip のビルド・検証記録（#173）、ドキュメント現状同期（#170）、webhook 境界テスト強化・配送タイムアウト修正（#171・#172）
- プラグインの仕組み（段階 0 + 段階 1）: 外部連携の文書（`docs/integrations.md`）と送信 webhook MVP（ワークスペース owner・session 限定、HMAC-SHA256 署名、薄いイベント、Arq 配送・再試行・自動停止、OpenAPI `webhooks` 互換検査、設定画面）（#169）
- v1.0 基準 5・6 の準備: 残りチェックリスト（`specs/v1-remaining.md`、#158）、本番復元手順書（`specs/prod-restore-runbook.md`、#167）、`biblioflow-mcp` PyPI 公開前点検記録（#166）、Firefox `web-ext lint` 結果記録（#163）、`specs/dist-clients.md`・`mcp/README.md` の同期（#164）（R10 スクリーンショットは #168 でマージ済み）
- CI・バックアップ・ドキュメントの整備: 独自イメージの `image-scan` SARIF アップロード修正（#165）、`deploy.sh` の同秒 `-NN` バックアップ名表示（#162）、`restore.sh --check` の EPUB・Web スナップショット検証（#161）、CHANGELOG の Upgrade notes 整備（#160）、`AGENTS.md` / spec チェックリスト同期（#159）、トラック D の境界・RBAC・SSRF テスト強化（#157）、プラグイン設計 spec（#156）、STATUS・LOOP・roadmap 同期（#155）
- トラック D（プラグインの仕組みを除く）: 重複の検出と統合（#135）、オープンアクセスの PDF の取得（#137、既定オフ）、注釈のノートへの書き出し（#138）、ゴミ箱と復元（#139）、保存した検索（#141）、下線（#142）、撤回論文の警告（#143）、本（ISBN、#144）、関連文献（#145）、モバイル（#146）、RSS / Atom フィード（#147）、Web ページのスナップショット（#149）、学位論文・章（#151）、EPUB（#153）、手書き注釈（#154）
- backup.sh で同じ秒のスナップショット名がぶつかる問題（`snapshot already exists`）を連番で回避し、upgrade-test.sh のバックアップ先を分けた（#148。upgrade ジョブのフレークの原因）
- レビューの指摘 4 件: deploy.sh のロールバックの案内、外部への通信の前に DB の接続を返す、0012 の downgrade、重複の統合とゴミ箱の競合（#152）
- CI の backend ジョブが `tee` で pytest の失敗を隠していたのを `set -o pipefail` で直し、隠れていた失敗 4 件（CSL・子プロセスの kill・取り込みのテスト）を直した（#150）
- CSL の CJK の正規表現の範囲の重なり（CodeQL）と image-scan の SARIF のカテゴリ（#140）
- v1-compat R5〜R7: 前のリリースタグからの `upgrade` ジョブ（#136）。基準 3 が完了
- dist-clients: spec のドラフト（#133）と、リポジトリ側の準備 R1〜R4・R7・R9（#134。MCP のパッケージ、拡張のアイコン・manifest・ストアの文面の下書き）
- STATUS・LOOP・RELEASING の同期（#132）、Dependabot の minor・patch（#124・#130）
- v1-compat R1〜R4（#131）: `docs/api/openapi.json` のスナップショットと CI の一致検査、`scripts/openapi.py diff`、`api-compat.yml` での前のリリースタグとの比較（`breaking-api` ラベル）、Release への `openapi.json` の添付手順
- eslint 10 を Dependabot の ignore で保留（#129。上流のプラグインの対応待ち）
- pypdf 7.1.0・bibtexparser 2.1.0（#128）
- tailscale/tailscale v1.106.5（#127）
- setup-uv 7 → 10（#123）
- codeql-action の sub-action を Dependabot でまとめ、v4.39.5 に揃える（#122）
- SUPPORT.md（#120。コミュニティでのサポート・Sponsors・固定料金のセットアップ支援）
- v0.4.0 のリリース（#118、2026-12-10）と本番への反映
- v0.3.0 のリリース（2026-11-12）
- 選んだ文章の翻訳（#76。ヘッドレスの Chromium と Ollama で、選択 → 翻訳 → 日本語 → ノートに追加まで確認）
- CodeQL の指摘: ScienceDirect のホストの判定を厳密に（#75）。残り 3 件は理由を書いて閉じた（誤検知 2・意図どおり 1）
- 引用スタイル（CSL）での参考文献（#74、v1 の基準 2）。citeproc-py、6 スタイル、citeproc-js との照合
- Zotero 7 以降の RDF の取り込み（#73、v1 の基準 1）。Zotero 10.0.9 の実際の書き出しで PDF が付かず DOI が落ちる不具合を見つけて直した
- コミュニティのファイル・README の刷新（#72）、Discussions の有効化、説明文とトピックの更新
- 更新の通知（#71、`UPDATE_CHECK`、既定オフ）
- セキュリティの基盤（v1 の基準 4）: SECURITY.md（#65）、private vulnerability reporting、Actions の SHA 固定と zizmor（#66）、CodeQL とイメージの検査（#68）、拡張の監査（#69）。Caddy 2.11.7 の悪用済みの脆弱性は 2.11.9 で解消
- v0.3.0 のリリース PR（#54）とインストーラのメッセージ（#63）
- v1.0 の基準を `RELEASING.md` に書く
- 拡張が実際の IEEE Xplore・ACM DL のページを読めるようにする（#51。arXiv・PLOS・Nature・Springer・Wiley も実ページで抽出を確認）
- BibTeX の書き出しを `biber` / `bibtex` で読める形にする（#50。CSL JSON は公式スキーマを通過）
- 書誌ファイルの解析を制限つきの子プロセスに移す。細工したファイルによる API の停止を防ぐ。拡張は URL を変えたらトークンを再入力させる（#49）
- frontend の minor・patch（#22）
- 論文の画面の編集可否を、ヘッダーのワークスペースではなく論文のワークスペースで決める（#47）
- B・C の締めのドキュメント（#46）
- C 完了: エクスポート・インポート（#41 まとめて書き出し、#43 自動エクスポート、#44 ファイルからの取り込み、#45 サーバーのフォルダからの PDF つきの移行）
- B 完了: ブラウザ拡張（#42。Chromium で確認、Firefox と実際の出版社のサイトは未確認）
- 4b 完了: AI タブ・引用ジャンプ・会話（#36）、横断の AI 画面（#37）、矩形選択の AI 解説（#38）
- 3d 完了（#27〜#34）。R13 は Ollama のみで完了とし、Claude での確認は行わない（費用のため。ユーザー判断 2026-11-07）
- LLM の設定が足りないときは起動を止めず、警告してチャットを無効にする（ユーザー判断 2026-11-07）
- 3d の R13: Ollama（qwen2.5vl:7b）で 3 つの API を確認
- 3d の 6: ドキュメント（#32）
- 3d の 5: 矩形選択の Vision 解説、Pillow 追加（#31）
- 3d の 4: 横断チャット（#30）
- 3d の 3: 単一論文のチャット（#29）
- 3d の 2: 会話の保存（#28）
- 3d の 1: LLM 層と設定（#27）
- 3d-1: LLM 層と設定（#27）
- 3d の spec（#26）
- PDF の SHA-256 を chunks・詳細 API と MCP で返す（#25）
- 開発体制の試行 1 回目（biblioflow #23・biblioflow-web #4）。ユーザーの中継 0 回
- v0.2.0 リリース（#21）
