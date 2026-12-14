# 学位論文・章（book chapter）の文献タイプ対応

## 目的
ロードマップのトラック D「PDF 以外の文献: 本（ISBN 検索）、章、学位論文、Web ページのスナップショット、EPUB」のうち、**章（book chapter）** と **学位論文（博士論文・修士論文）** の文献タイプに対応する（本と ISBN 検索は #144 で別に対応）。

現在の `papers` テーブルには文献タイプ専用の列や enum はなく、書誌タイプは `papers.bibtex` のエントリ種別（`@article` / `@misc` 等）としてのみ保持されている。本仕様では **DB マイグレーションを追加せず**、`papers.bibtex` のエントリ種別を永続化の基準として、取り込み・外部検索・手動登録・編集・エクスポート（BibTeX / RIS / CSL JSON）・CSL 参考文献整形・フロントエンド表示を一貫して対応する。

## 設計方針（マイグレーションなしの永続化）
### 正規化した文献タイプ（`ItemType`）
API・フロントエンド・エクスポートで扱う文献タイプを次の 4 種類とする。

| `item_type` | 意味 | 生成する BibTeX | RIS (`TY` / 媒体タグ) | CSL JSON (`type` / 媒体・種別) |
|---|---|---|---|---|
| `paper` | 論文・その他（既定） | `@article`（`journal`）または `@misc`（arXiv・掲載誌なし） | `JOUR` / `JO`（arXiv・掲載誌なしは `GEN`） | `article-journal` / `article`（`container-title`） |
| `chapter` | 章（book chapter） | `@incollection`（`booktitle`） | `CHAP` / `T2` | `chapter`（`container-title`） |
| `phdthesis` | 博士論文 | `@phdthesis`（`school`） | `THES` / `PB` | `thesis`（`publisher`、`genre: "Doctoral dissertation"`） |
| `mastersthesis` | 修士論文 | `@mastersthesis`（`school`） | `THES` / `PB` | `thesis`（`publisher`、`genre: "Master's thesis"`） |

- BibTeX は古典的な `bibtex` と `biber` の両方で通る標準エントリ種別（`@incollection` / `@phdthesis` / `@mastersthesis`）を使う（`@thesis` は BibLaTeX 固有のため生成には使わず、取り込み時のみ受け付ける）。
- `papers` テーブルには新規列・enum を足さず、既存の `papers.bibtex` の先頭エントリ（`@string` 定義を除く最初の `@<type>{` または `@<type>(`）から `item_type` を導出する。
  - `incollection` / `inbook` → `chapter`
  - `phdthesis` / `thesis` → `phdthesis`
  - `mastersthesis` → `mastersthesis`
  - それ以外または `bibtex` が `null` → `paper`
- 論文の書誌編集（`PATCH /api/v1/papers/{id}`）で `title` 等を更新して BibTeX を再生成するときも、既存の `item_type` を引き継ぐ（`item_type` を明示的に変更した場合は新しい種別で再生成する）。

### 取り込み・外部解決時のタイプ判定と媒体（`venue`）の抽出
| 入力元 | `chapter` 判定 | `phdthesis` 判定 | `mastersthesis` 判定 | `venue` の補完 |
|---|---|---|---|---|
| BibTeX | `@incollection`, `@inbook` | `@phdthesis`, `@thesis`（`type` が修士でない場合） | `@mastersthesis`, `@thesis`（`type` に `master`/`mathesis` を含む場合） | `_VENUE_FIELDS` に `school`, `institution` を追加 |
| RIS | `TY` が `CHAP`, `SECT` | `TY` が `THES`（`M3` が修士でない場合） | `TY` が `THES` かつ `M3` に `master` を含む場合 | `THES` で `JO`/`T2` 等が空なら `PB` を使う |
| CSL JSON | `type` が `chapter` | `type` が `thesis`（`genre` が修士でない場合） | `type` が `thesis` かつ `genre` に `master` を含む場合 | `thesis` で `container-title`/`event-title` が空なら `publisher` を使う |
| Zotero RDF | `z:itemType` が `bookSection` | `z:itemType` が `thesis`（`z:type` が修士でない場合） | `z:itemType` が `thesis` かつ `z:type` に `master` を含む場合 | `dcterms:isPartOf` 等が空なら `dc:publisher//foaf:name` を使う |
| Crossref API | `type` が `book-chapter`, `book-section`, `book-part` | `type` が `dissertation` | — | `dissertation` で `container-title` が空なら `institution[0].name` または `publisher` を使う |

## 要件
- [x] R1: 共通の文献タイプ判定・正規化モジュール（`backend/app/services/metadata/item_types.py`）を用意する。
  - `ItemType = Literal["paper", "chapter", "phdthesis", "mastersthesis"]`
  - `normalize_item_type(raw, *, hint=None) -> ItemType`: BibTeX / RIS / CSL JSON / Zotero RDF / Crossref の種別文字列（と任意の学位ヒント文字列）を正規化する。
  - `item_type_from_bibtex(bibtex) -> ItemType`: 保存済みの `Paper.bibtex` から文献タイプを導出する（`@string` 定義をスキップする）。
- [x] R2: BibTeX 生成（`backend/app/services/metadata/bibtex.py`）を `PaperMetadata.item_type` に対応させる。
  - `chapter` → `@incollection`（`venue` を `booktitle` に出力）
  - `phdthesis` → `@phdthesis`（`venue` を `school` に出力）
  - `mastersthesis` → `@mastersthesis`（`venue` を `school` に出力）
  - `paper` → 既存どおり（arXiv または `venue` なしは `@misc`、それ以外は `@article` + `journal`）
- [x] R3: エクスポート（`backend/app/services/export.py`）と CSL 参考文献整形（`GET /api/v1/bibliography`）を対応させる。
  - `ExportRecord` に `item_type` を持たせ、`record_from_paper` で `item_type_from_bibtex(p.bibtex)` を設定する。
  - `to_bibtex`: 保存済み `bibtex` があれば既存どおり保持し、生成時は `item_type` を反映する。
  - `to_ris`: `chapter` → `TY - CHAP` / `T2`、`phdthesis` / `mastersthesis` → `TY - THES` / `PB`。
  - `to_csl_items`: `chapter` → `type: "chapter"` / `container-title`、`phdthesis` → `type: "thesis"` / `publisher` / `genre: "Doctoral dissertation"`、`mastersthesis` → `type: "thesis"` / `publisher` / `genre: "Master's thesis"`。
- [x] R4: インポータ（`bibtex.py`, `ris.py`, `csljson.py`, `zotero_rdf.py`）、`import_apply.py`、Crossref クライアント（`crossref.py`）で文献タイプと `venue`（大学・機関名等）を取り込む。
- [x] R5: API スキーマ・エンドポイントに後方互換な `item_type` フィールドを追加する（DB マイグレーションなし）。
  - `PaperLight` / `PaperDetail` / `PaperMetadata` / `LookupItem`: `item_type: ItemType = "paper"`
  - `MetadataOnlyIn` / `PaperPatch`: `item_type: ItemType | None = None`（`PaperPatch` で明示指定された場合は null 不可。`PATCH` で `_BIB_FIELDS` を更新すると現在の `item_type` を維持したまま BibTeX を再生成し、`item_type` を変更すると新しい種別で再生成する）
  - `docs/api/openapi.json` を再生成し、`scripts/openapi.py check` と `scripts/openapi.py diff` で破壊的変更がないことを確認する。
- [x] R6: フロントエンドと i18n（en / ja）を対応させる。
  - `chapter` / `phdthesis` / `mastersthesis` のバッジコンポーネント（`ItemTypeBadge`）を作成し、一覧（`LibraryView`）・論文詳細ヘッダー（`PaperView`）・検索候補（`LookupPanel`）に表示する（`paper` は既定のためバッジを出さない）。
  - 書誌タブ（`BibliographyTab`）で文献タイプを選択・保存でき、選んだタイプに応じて `venue` 欄のラベルを切り替える（論文: 掲載誌、章: 書籍タイトル、学位論文: 大学・機関）。
  - 手動登録フォーム（`LookupPanel`）で文献タイプと `venue` を指定できるようにする。
  - `frontend/lib/i18n/ja.ts` と `frontend/lib/i18n/en.ts` に全ラベルを追加する。

## スコープ外（今後の課題・マイグレーションが必要な範囲）
- `GET /api/v1/papers/light?item_type=...` によるサーバー側フィルタ（インデックス付き列が必要であり、`papers.bibtex` に対する正規表現スキャンは避けるため、将来の `item_type` 列追加マイグレーション時に対応）
- 章・学位論文固有の追加書誌項目（編者 `editor`、ページ範囲 `pages`、出版社 `publisher`、ISBN、学位種別の自由記述等）の個別列での保持（マイグレーションが必要）
- 本（ISBN 検索・`book` タイプ、#144）、Web ページのスナップショット、EPUB
- 重複統合時の文献タイプ引き継ぎ規則の高度化、MCP ツール、ブラウザ拡張

## 受け入れ基準
- DB マイグレーションを追加していないこと（`backend/alembic/versions/` に変更なし）。
- backend のユニットテスト（`test_thesis_chapter.py` および既存テスト）が全件通る。
  - BibTeX / RIS / CSL JSON / Zotero RDF の取り込みで `chapter` / `phdthesis` / `mastersthesis` と `venue`（`school` / `PB` / `publisher` / `dc:publisher`）が判定・保持されること
  - Crossref の `book-chapter` / `dissertation` が正しく判定されること
  - BibTeX / RIS / CSL JSON エクスポートおよび全 6 CSL スタイル（en-US / ja-JP）で章・学位論文がエラーなく整形されること
  - `PATCH` で書誌項目を更新しても `item_type` が失われず、`item_type` 変更で BibTeX が切り替わること
- `docs/api/openapi.json` を再生成し、`scripts/openapi.py check` と `scripts/openapi.py diff` が破壊的変更なしで通ること。
- frontend の `lint` / `typecheck` / `build` が通ること。
