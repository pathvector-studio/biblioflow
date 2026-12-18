# ロードマップ

> 最終更新: 2026-12-18（トラック D のプラグインの仕組みは段階 0・1〔送信 webhook MVP、#169〕まで完了、段階 2 以降は別 spec で承認制・Q4/Q5 未決。境界テスト・webhook 受け手例検証・NUL 500 修正〔#180・#183・#185・#189・#192〔非 ASCII ISBN・注釈 `page_number` 上限の最小修正含む〕・#193・#194〔MCP・`read_pages` 不正 bbox の最小修正含む〕・#196〔インポート／エクスポート・NUL 文字の最小修正含む〕・#197〔認証・PAT・CSRF・権限〕・#201〔検索・クエリ内 NUL 文字の空白扱い最小修正含む〕・#202〔メタデータ取得クライアント・識別子・SSRF〕・#204〔運用スクリプト・`backup.sh`/`version.py` の最小修正含む〕・#205〔フロントエンド・CI への `npm test` 追加含む〕・#206〔ノート・タグ・コレクション・NUL 500 とタグ大小文字双子等の最小修正含む、最上位コレクション同名の扱いは保守者判断待ち〕・#208〔ワークスペース・メンバー・招待・空白/NUL 名拒否の最小修正含む〕・#209〔一覧クエリ・メタデータ入力の残り NUL 500 修正〕・#210〔AI チャット・矩形解説・翻訳・status・NUL 500 修正含む〕・#212〔参考文献・CSL〕・#213〔チャンク化・埋め込み・制御文字のみ行の最小修正含む〕・#214〔注釈・トークン名・表示名・webhook 説明の NUL 500 修正、schemas 全数点検〕・#215〔ゴミ箱・重複統合〕・#217〔メタデータ lookup クエリの NUL 422 修正〕・#220〔送信 webhook 配送〕・#221〔アップロード・ストレージ・画像・`identifier` NUL 422 化とシンボリックリンク再利用防止の最小修正含む〕・#222〔Watch Folder・フォルダ取り込み・ロールバック後 `MissingGreenlet` の最小修正含む〕・#228〔自動エクスポート・定期ジョブ〕・#229〔RSS/Atom フィード・保存した検索〕・#230〔本・章・学位論文〕・#232〔関連文献の `item_type` 返却修正と境界テスト〕・#233〔ヘルスチェック・更新通知・`update-status` 500 の最小修正含む〕・#234〔撤回警告・OA PDF・Crossref 通知内 NUL 除去の最小修正含む〕・#235〔関連文献の `retraction_status`/`retraction_dismissed` 返却修正と境界テスト〕・#237〔ワークスペース招待〕・#238〔インポートジョブ・実行中にワークスペース削除されたジョブの skip 最小修正含む〕・#239〔チャット保存済み会話・削除済み会話への追送 404 の最小修正含む〕・#240〔論文 API〕・#241〔注釈・深いネスト `position` の 422 拒否と編集/削除競合 500 修正含む〕・#244〔エクスポート・自動エクスポート・書き込み中行ロックによる孤児ファイル防止の最小修正含む〕・#245〔ワークスペース RSS/Atom フィード追加境界〕・#246〔コレクション・移動/削除/親指定作成のワークスペース単位直列化と循環検出停止の最小修正含む〕；#189 で判明し #190 で `specs/duplicate-merge.md` に扱い案を記録した重複統合時の添付孤児化の扱いは保守者判断待ち〕と v1.0・リリース前準備記録・セキュリティ修正・Dependabot patch/minor 自動マージ〔#177・#179・#181・#182・#184・#186〜#188・#191・#195・#198〔gateway 新規 Go high 4 件の `.grype.yaml` ignore、再確認期限 2026-12-22・扱いは保守者判断待ち〕・#199〔MCP `Config` 秘密マスク修正〕・#200・#203・#207・#211・#216〔第三者イメージ・gateway 上流タグ確認記録〕・#218・#219・#223〜#226・#227・#231・#236・#242・#243〕を反映。v1.0 の残り準備は `specs/v1-remaining.md`、リリース前スモーク・最終事前点検は `specs/release-smoke.md`、code scanning 点検は `specs/security-baseline.md`）。順番と範囲はユーザーと合意済み。各項目は着手時に `specs/<name>.md` で要件を書いて承認をもらう。

## 目標
1. **AI 連携は MCP と API の両方**: MCP サーバー（Claude Code などのクライアント側 LLM が推論する。API キー不要）と、アプリ内で LLM を呼ぶチャット（LiteLLM で多プロバイダー）。MCP が先。
2. **出版社の網羅**: ScienceDirect / arXiv / DOI 付き PDF だけでなく、IEEE・ACM・Springer・Wiley などからも、書誌情報と PDF を手間なく取り込めるようにする。サーバーから出版社サイトを取りに行く方式（import-url）は 403 で拒否されるので、ブラウザ側から送る。
3. **Zotero と同等以上**: Zotero でできて BiblioFlow でできないことをなくす（下の機能差の表で管理する）。

## 進め方（並行トラック）
| トラック | 内容 | 状態 |
|---|---|---|
| A. Phase 3（AI） | `specs/phase3.md`。3c MCP（キーワード検索）→ 3a embedding（bge-m3 既定）+ 3b ハイブリッド検索 → 3d アプリ内チャット・矩形選択の Vision 解説 → Phase 4b の画面 | ✅ 完了（2026-11-08。MCP 境界テスト強化・`read_pages` 不正 bbox 最小修正 #194・MCP `Config` 秘密マスク修正 #199・検索境界テスト強化と NUL 文字最小修正 #201・AI〔チャット・矩形解説・翻訳・status〕境界テスト強化と NUL 500 修正 #210・チャンク化・埋め込み境界テスト強化と制御文字のみ行の最小修正 #213・チャット保存済み会話境界テスト強化と削除済み会話への追送 404 修正 #239 済み） |
| B. ブラウザ拡張 | 出版社のページから 1 クリックで保存。ページの DOI / arXiv / PII（`citation_*` メタタグ等）を拾って既存の API（PAT + Access のサービストークン）に送る。PDF はブラウザのセッションで取得して upload に送る。ブラウザが開いている PDF をそのまま送る経路も作る | ✅ 実装済み（2026-11-08、#42。`specs/browser-extension.md`。境界テスト強化 #193 済み。Firefox と実際の出版社のサイトは未確認） |
| C. エクスポート・インポート | BibTeX / RIS / CSL JSON の一括出力（コレクション・タグ・検索結果単位）と、自動更新される出力ファイル（Better BibTeX 相当）。Zotero（RDF / SQLite + storage）・Mendeley・BibTeX / RIS からの移行（添付 PDF・タグ・コレクション・ノートを含む） | ✅ 完了（2026-11-09、#41・#43〜#45。`specs/export-import.md`。インポート／エクスポート境界テスト強化・NUL 文字最小修正 #196、Watch Folder／フォルダ取り込み境界テスト強化・ロールバック後 `MissingGreenlet` 最小修正 #222、自動エクスポート・定期ジョブ境界テスト強化 #228、インポートジョブ境界テスト強化・実行中ワークスペース削除時の skip 最小修正 #238、エクスポート・自動エクスポート追加境界テスト強化・書き込み中行ロックによる孤児ファイル防止修正 #244 済み。Zotero の SQLite は読まない） |
| D. 残りの機能差 | 下の表の「中」「低」を順に | ✅ 完了（2026-12-15、#74・#135〜#154・#169。プラグインの仕組みは段階 0・1 の送信 webhook MVP まで完了、段階 2 以降は別 spec 承認制。境界テスト・受け手例検証・最小修正 #171・#180・#183・#185・#189・#192・#212・#215・#220・#229・#230・#232・#234・#235・#241・#245 済み） |

## Zotero との機能差
BiblioFlow にすでにあるもの: Web だけで完結、ファイル名の規則、コレクション（入れ子）、タグ、読書状態、ノート、ハイライトと矩形の注釈、共有ワークスペース、PAT と API、Watch Folder、論文ごとの BibTeX、Cloudflare Access 前提の公開。

| 重要度 | 機能 | トラック |
|---|---|---|
| 高 | ブラウザ拡張（Zotero Connector 相当）で出版社のページから保存 | B |
| 高 | BibTeX / RIS / CSL JSON の一括エクスポート、自動エクスポート | C |
| 高 | Zotero・Mendeley・BibTeX・RIS からのインポート | C |
| 高 | 引用スタイル（CSL）での参考文献の生成、Word / Google Docs / LibreOffice との連携（出力は実装済み #74、`specs/csl-bibliography.md`。Word / Google Docs / LibreOffice のアドインはスコープ外で、v1 の条件ではない） | D（C の後すぐ） |
| 高 | PDF 以外の文献: 本（ISBN 検索）、章、学位論文、Web ページのスナップショット、EPUB（すべて実装済み: 本 #144 `specs/book-isbn.md`、章・学位論文 #151 `specs/thesis-chapter.md`、スナップショット #149 `specs/web-snapshot.md`、EPUB #153 `specs/epub.md`） | D |
| 中 | 重複の検出と統合（実装済み #135、`specs/duplicate-merge.md`。#189 の点検で判明した統合時の EPUB / Web スナップショット添付孤児化の扱い案を #190 で同 spec に記録済み、決定は保守者判断待ち） | D |
| 中 | 全文検索 | A（3b） |
| 中 | オープンアクセスの PDF の自動取得（Unpaywall）（実装済み #137、既定オフ、`specs/oa-pdf-fetch.md`、境界テスト強化 #234） | D |
| 中 | ゴミ箱と復元、保存した検索、関連文献のリンク（すべて実装済み: ゴミ箱 #139 `specs/trash-restore.md`、保存した検索 #141 `specs/saved-searches.md`、関連文献 #145 `specs/related-papers.md`〔`item_type` 返却修正・境界テスト #232、`retraction_status`/`retraction_dismissed` 返却修正・境界テスト #235〕） | D |
| 中 | 注釈の種類（手書き・下線。下線は実装済み #142 `specs/annotation-underline.md`、手書きも実装済み #154 `specs/handwriting-annotation.md`）、注釈をノートへ書き出す（実装済み #138、`specs/annotation-export.md`）〔注釈境界テスト・深いネスト `position` 422・編集/削除競合 500 修正 #241〕 | D |
| 低 | モバイル対応、RSS フィード、撤回論文の警告、プラグインの仕組み（モバイル #146 `specs/mobile-responsive.md`、RSS #147 `specs/rss-feed.md`〔境界テスト強化 #229・#245〕、撤回の警告 #143 `specs/retraction-warning.md`〔境界テスト・Crossref 通知内 NUL 除去 #234〕は実装済み。プラグインの仕組みは設計 spec #156 `specs/plugin-system.md` と段階 0・1 の送信 webhook MVP #169 まで実装済み、段階 2 以降は別 spec 承認制・Q4/Q5 未決） | D |
