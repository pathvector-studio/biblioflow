# プラグイン段階 2: 別コンテナのメタデータ補完（設計）

> 状態: **S1〜S5 は実装済み**（S1 #270・S2 #276・S3 #279・S5 #283・S4 #284。完了条件との突き合わせと残るリスク・未確認事項は 12 章、2026-12-19）。S6 は作っていない（8 章）。2026-12-31 時点で、Q4・Q5・P2〜P6 の判断なしに進められる実装スライスは残っていない（監査の後の追加は 12 章）。**P1 は承認済み**（2026-12-18 作成、2026-12-19 にかおるが P1 の非同期 worker 案を承認）。`specs/plugin-system.md` の段階 2 を実装できる粒度まで具体化したもの。同書 9 章の決定（Q1・Q2・Q3・Q6・Q7）と段階 0・1 の実装（#169）はそのままにする。**Q4（ワークスペースに絞った PAT）と Q5（公式プラグイン）は未決のまま**で、本書は両方を決めない（10 章）。本書の P2〜P6（10 章）は推奨を書いたが、承認までは決定ではない。

## 目的
- 管理者が compose に足した別コンテナ（プラグイン）から、arXiv / Crossref / Semantic Scholar 以外の書誌（研究室の内部 DB、DBLP・INSPIRE・CiNii など）を取り、**空の書誌の欄だけ**を補えるようにする（`plugin-system.md` の E2、G1）。
- プラグインのコードは本体のプロセスで動かさず（N1）、プラグインが侵害されても DB・Valkey・API・秘密・ほかのワークスペースに届かない構造にする（G2）。
- 本体とプラグインの間の約束（プロトコル）を JSON Schema のスナップショットにして、CI で互換性を比べる（G3、`plugin-system.md` 5 章）。

## 前提（実際のファイルで確認したこと）
| 領域 | 確認したこと | 根拠 |
|---|---|---|
| resolver の形 | `MetadataResolver` は `resolve(query, *, limit) -> LookupResult` だけ。`LookupResult` は `query`・`kind`（`arxiv`/`doi`/`title`）・`results`（`PaperMetadata` + `bibtex`）。`PaperMetadata.source` は Literal（`arxiv`/`crossref`/`semantic_scholar`/`pdf`/`manual`）で、`papers` テーブルには保存しない | `backend/app/schemas/metadata.py` |
| 解決の呼び出し元 | `get_resolver()` は API（`papers.py` の lookup・metadata-only・upload・import-url、`open_access.py`）と worker（`tasks.py` の Watch Folder・取り込みジョブ）の両方から使われる。`ingest_pdf` は API のプロセスでも動く | `backend/app/api/v1/papers.py`、`backend/app/api/v1/open_access.py`、`backend/app/workers/tasks.py` |
| 取り込み時の照合 | 識別子で解決した結果は `_belongs_to_pdf`（1 ページ目・PDF のタイトル・ファイル名にタイトルの語が 6 割）で確かめ、タイトル検索は 4 語以上で `_same_title`（類似度 0.9）だけ採用 | `backend/app/services/ingest.py` |
| 空欄の補い方の前例 | 重複の統合は `FILL_FIELDS = ("doi", "arxiv_id", "year", "venue", "abstract", "authors")` のうち primary が空（`None`・`""`・`[]`）の欄だけを埋め、埋めたら `regenerate_bibtex` | `backend/app/services/duplicates.py` |
| 欄の上限 | `PATCH` の検証: title 1000 字、authors 500 人（family / given は各 200 字）、year 1〜9999、venue・publisher 500 字、abstract 50,000 字 | `backend/app/schemas/paper.py`、`backend/app/schemas/metadata.py` |
| 一意制約 | `papers` は `(workspace_id, identifier)` と `(workspace_id, citekey)` だけが一意。DOI・arXiv ID の列に一意制約はない | `backend/app/models/paper.py` |
| `paper.created` を出す場所 | 変更のコミット後に `webhooks.emit(..., "paper.created", ...)`（upload・metadata-only・本・Watch Folder・書誌ファイルの取り込み・サーバーのフォルダからの取り込み）。`emit` は 2 秒で打ち切り、例外を飲み込む | `backend/app/services/webhooks.py`、`backend/app/services/ingest.py`、`specs/plugin-system.md` 9 章 |
| worker | Arq、`max_jobs = 4`、ジョブごとに `timeout`・`max_tries`・`keep_result=0`。決定的な job id の前例は `embed:<paper_id>`・`webhook:<event id>:<webhook id>` | `backend/app/workers/settings.py`、`AGENTS.md` 6.2 |
| ネットワーク | `biblioflow-internal`（`internal: true`。DB・Valkey・api・worker・embedder）と `biblioflow-edge`（api・worker・frontend・gateway・sidecar）。API は `--proxy-headers --forwarded-allow-ips=*` で動き、「公開しないから安全」という前提がある | `docker-compose.yml`、`backend/Dockerfile` |
| 隔離の前例 | embedder は `env_file` なし、`read_only`・`cap_drop: [ALL]`・`no-new-privileges`・`mem_limit`/`cpus`、`biblioflow-internal` だけ。remote の宛先は管理者設定なので `safe_client` を通さない | `docker-compose.yml`、`AGENTS.md` 6.2「embedder の隔離」「embedding」 |
| webhook の権限と署名 | 設定はワークスペースの owner・session 限定。秘密（`bfwh_…`）は webhook ごとに DB に平文、`timestamp.body` の HMAC-SHA256 | `backend/app/api/v1/webhooks.py`、`backend/app/services/webhooks.py`、`docs/integrations.md` |

## `plugin-system.md` 6 章の段階 2 の案からの変更（P1、2026-12-19 承認済み）
`plugin-system.md` 6 章は段階 2 を「既定の resolver の**後**に問い合わせる合成 resolver（`MetadataResolver` を満たす）を取り込みの経路に入れる」と書いていた。本書は次のとおり変える（P1。2026-12-19 にかおるが非同期 worker 案を承認し、同期の合成 resolver 案は採らない）。プロトコル（`POST /resolve`・`GET /healthz`、応答は `LookupResult` と同じ形）と「既定の結果で続く」「`_belongs_to_pdf` の考え方を適用する」はそのまま引き継ぐ。

| 案（6 章） | 本書 | 理由 |
|---|---|---|
| `get_resolver()` を合成 resolver にして、API と worker の同期の解決（lookup・metadata-only・upload・Watch Folder・取り込みジョブ）でプラグインを呼ぶ | 同期の解決は**今の既定の resolver のまま**にする。論文を作った**後**に worker のジョブ `enrich_paper` がプラグインを呼び、**空の欄だけ**を埋める | (1) 同期の経路で呼ぶには **API もプラグインのネットワークに入れる**必要がある。API は `--forwarded-allow-ips=*` で、ゲートウェイを通らない接続を想定していない（`backend/Dockerfile` のコメント）。プラグインから API の 8000 番に直接届くと、`X-Forwarded-For` を偽ってレートリミットの IP 単位の制限を外せる。worker だけなら待ち受けるポートがない (2) 取り込みと `/papers/lookup` の応答時間にプラグインの遅延が入らない (3) 「既定の resolver の後」（既定が決めた識別子・タイトルを変えずに足す）という順序は保てる |
| `_belongs_to_pdf` をプラグインの結果にもそのまま適用 | 照合の考え方（結果が本当にその論文のものか確かめる）を、作成後の論文に合わせて適用する（2.4） | 作成後は 1 ページ目の本文を持っていない（もう一度 PDF を解析するのは重い）。代わりに、問い合わせた識別子との一致、タイトル検索では `_same_title` を使う |

`/papers/lookup`（保存前の外部解決）にはプラグインの結果が出ない。これは 9 章のスコープ外に書く。

## 1. 全体の流れ
1. 論文が作られる（`paper.created` を出すすべての場所）。コミットの後で、`METADATA_PLUGINS` が空でなければ、`request_enrichment(paper_ids)` が Arq の `enrich_paper` を論文ごとに 1 つ積む（job id は `enrich:<paper_id>`）。`emit` と同じく 2 秒で打ち切り、例外を出さない。設定が空なら何もしない（DB も Valkey も触らない）。
2. worker の `enrich_paper(paper_id, attempt)` が、論文を（ロックなしで）読み、補える欄（2.5）が 1 つも空でなければ終わる。空があれば問い合わせ（2.1）を作る。
3. 設定の順にプラグインへ `POST /resolve` を送る（2.2）。DB の接続は持たない。
4. 応答をスキーマで検証し（2.3）、その論文のものか照合する（2.4）。
5. 論文の行を `SELECT … FOR UPDATE` でロックし、変わっていないことを確かめて（4 章「順序の逆転」）、まだ空の欄だけを、設定の順に先に答えたプラグインの値で埋めてコミットする（2.5・2.6）。
6. 結果をログに残す（プラグイン名・論文 id・結果・埋めた欄の名前。値・問い合わせの文字列は出さない）。

## 2. 補完の契約

### 2.1 入力イベント（いつ動くか、何を問い合わせるか）
- **起動点は `paper.created` だけ**（P2）。ここでの `paper.created` は、webhook の購読の有無とは関係なく、本体が論文を作った時点のこと（webhook のテーブルは見ない）。`paper.pdf_attached`・`paper.indexed`・`PATCH` では動かない（PDF を付けても書誌は変わらない。利用者が空にした欄を後から埋め戻さないため）。
- 対象外: ゴミ箱の論文、補える欄がすべて埋まっている論文。書誌ファイルの取り込みで一致した既存の論文（`paper.created` が出ないため）。
- 問い合わせは 1 回の試行・1 つのプラグインにつき 1 つで、次の順に最初に使えるものを使う:
  1. `doi` があれば DOI（`kind: "doi"`）
  2. `arxiv_id` があれば arXiv ID（`kind: "arxiv"`）
  3. タイトルが `ingest.py` のタイトル検索と同じ条件（3 文字以上の語が 4 語以上）を満たせば、先頭 300 字（`TITLE_SEARCH_MAX_LEN`）（`kind: "title"`）
  4. どれもなければ呼ばない（`no_query`）
- 内部 ID（`BF-…`）・citekey・ワークスペース・ユーザー・論文の id・タグ・ノートは問い合わせに入れない。

### 2.2 プラグインへの要求（プロトコル `version: "1"`）
- `POST {base_url}/resolve`、`Content-Type: application/json`、本文:

  ```json
  {"version": "1", "query": "10.1145/3651890", "kind": "doi", "limit": 1}
  ```

  - `version`: プロトコルの版（文字列、今は `"1"`）。
  - `query`: 2.1 で作った文字列（最大 500 字。`resolver.py` の `MAX_QUERY_LEN` と同じ）。
  - `kind`: `doi` | `arxiv` | `title`（`LookupKind` と同じ値）。
  - `limit`: 段階 2 では常に 1（プロトコルとしては 1〜20 を許す）。
- ヘッダー: `User-Agent: BiblioFlow-Plugin/<版>`、`X-BiblioFlow-Request-Id: <試行ごとの乱数 UUID>`（プラグインのログの突き合わせ用。論文の id ではない）。`Authorization`・Cookie・`CROSSREF_MAILTO`・webhook の署名ヘッダーは送らない（3 章）。
- `GET {base_url}/healthz` はプラグインのコンテナのヘルスチェックと CI のスモークテストが使う（200 を返すこと）。本体は配送の前に `/healthz` を呼ばない（1 往復を増やさない。落ちていれば `/resolve` の失敗で分かる）。
- **プラグインの義務**: `/resolve` は副作用を持たない読み取りで、同じ要求を何度受けてもよいこと（4 章のとおり本体は同じ問い合わせを再試行・重複で送りうる）。知らない要求のプロパティは無視すること。

### 2.3 補完結果の返し方（応答）
- 結果は **`/resolve` の HTTP 応答の本文で同期に返す**（本体から取りに行く形）。プラグインから本体を呼ぶ入口（コールバック・受信 webhook）は作らない（`plugin-system.md` 7 章）。
- 成功は `200` と `Content-Type: application/json`、本文は `LookupResult` と同じ形:

  ```json
  {
    "query": "10.1145/3651890",
    "kind": "doi",
    "results": [
      {
        "doi": "10.1145/3651890",
        "arxiv_id": null,
        "title": "An Example Paper Title",
        "authors": [{"family": "Example", "given": "Ada"}],
        "year": 2024,
        "venue": "Proceedings of an Example Conference",
        "abstract": null,
        "publisher": "Example Publisher"
      }
    ]
  }
  ```

  - `results` が必須で、空の配列は「見つからない」（失敗ではない）。使うのは先頭の 1 件だけ。
  - 各要素の `title` は必須（照合に使う）。ほかはすべて任意。
  - `query`・`kind`・`bibtex`・`source`・`identifier`・`identifier_type`・`item_type`、知らないプロパティは**受け取っても無視する**（BibTeX は本体が作る。出所はプラグイン名で記録する。識別子と種類は変えない）。`LookupResult` の形をそのまま返す実装（既存の resolver の出力を流すだけのもの）でも通るようにするため、拒否はしない。
- 失敗の分類（4 章で使う）:

  | 応答 | 分類 |
  |---|---|
  | 200 で、スキーマに合う | 成功（`found` か `not_found`） |
  | 200 で、JSON でない・スキーマに合わない・256 KiB を超える・`Content-Type` が JSON でない | `invalid`（再試行しない） |
  | 3xx（リダイレクトは追わない）・400・401・403・404・405・422 などほかの 4xx | `http_error`（再試行しない） |
  | 408・425・429・5xx・接続できない・タイムアウト | 一時的な失敗（再試行する） |

### 2.4 結果の検証と照合
- **スキーマの検証**（Pydantic、`extra="ignore"`）: 長さ・範囲は `PATCH` と同じ（title 1000 字、authors 500 人・family 1〜200 字・given 200 字、year 1〜9999、venue・publisher 500 字、abstract 50,000 字）。文字列に NUL・C0 制御文字（abstract の改行・タブを除く）があれば応答全体を `invalid` にする（#209・#214 と同じく 500 にしない）。`doi` は `identifiers.parse_query` が `doi` と判定し、正規化した値（小文字・`https://doi.org/` なし）と一致するもの、`arxiv_id` は同じく `arxiv` と判定し、版の接尾辞を除いた値と一致するものだけを受け付ける。正規化できなければ応答全体を `invalid` にする。
- **照合**（合わなければ `mismatch` で、その結果を捨てる。再試行しない）:
  - `kind: "doi"`: 結果の `doi` があり、論文の `doi` と一致すること。
  - `kind: "arxiv"`: 結果の `arxiv_id` があり、論文の `arxiv_id` と一致すること。
  - `kind: "title"`: `_same_title`（類似度 0.9）で論文のタイトルと一致し、両方に年があれば差が 1 以下であること（プレプリントと出版の年のずれを許す）。
  - どの `kind` でも、論文と結果の両方に `doi`（または `arxiv_id`）があって値が違えば `mismatch`。

### 2.5 対象フィールドと上書き可否
「空」は `None`、空白だけの文字列、空の配列。**空でない欄はどのプラグインの値でも上書きしない**（P4）。

| 欄 | 補完 | 備考 |
|---|---|---|
| `doi` | 空なら埋める | 識別子（`identifier`）は変えない。`BF-…` の論文に DOI が入っても、ファイルのパス・citekey はそのまま（`PATCH` でリネームしないのと同じ）。同じワークスペースに同じ DOI の論文があっても埋め、重複のタブに出るだけで自動の統合はしない |
| `arxiv_id` | 空なら埋める | `doi` と同じ |
| `year` | 空なら埋める | |
| `venue` | 空なら埋める | |
| `publisher` | 空なら埋める | |
| `abstract` | 空なら埋める | 論文由来の文字列と同じ扱い（5.5） |
| `authors` | 空の配列なら埋める | 一部の著者だけを足すことはしない |
| `title`・`identifier`・`identifier_type`・`citekey`・`item_type` | 変えない | タイトルは照合に使う。`item_type` は既定の `paper` と「空」を区別できない |
| `bibtex` | 条件つきで作り直す | 欄を 1 つでも埋め、**今の `bibtex` が補完前の欄から作ったものと同じとき**だけ `regenerate_bibtex`。書誌ファイルの取り込みで保存した手書きの BibTeX は残す |
| `status`・タグ・コレクション・ノート・注釈・`retraction_*`・PDF とファイルの列・`index_status` | 変えない | |

- `updated_at` は通常どおり進む（自動エクスポートの指紋が拾う）。
- webhook のイベントは出さない（`paper.updated` という種類は今はない。P5）。

### 2.6 競合時の扱い
- **プラグインどうし**: `METADATA_PLUGINS` に書いた順が優先順位。同じ試行の中で、欄ごとに、順が先のプラグインの値を使う。後のプラグインは、まだ空の欄だけを埋める。値が違っても警告はしない（ログに欄の名前と「別の値があった」ことだけを残す）。
- **既定の resolver との関係**: 補完は作成の後なので、既定の resolver が埋めた欄は空ではなく、上書きされない（「既定の resolver の後」）。
- **利用者の編集（`PATCH`）**: 適用は行ロックの中で空かどうかを**もう一度**確かめるので、先にコミットされた編集が勝つ。補完の後の編集は普通に上書きする。問い合わせの元（`doi`・`arxiv_id`・`title`）が、読んだ時から変わっていれば、結果を全部捨てる（4 章「順序の逆転」）。
- **重複の統合**: 統合で論文が消えていれば何もしない（4 章）。primary に移った欄は空でなくなっているので上書きしない。

## 3. 認証と資格情報の範囲
- **権限の違い**: webhook（段階 1）はワークスペースの owner が session で設定し、ワークスペースのイベントだけを外に出す。プラグイン（段階 2）は**インスタンスの管理者が compose と `.env` で**足すもので、ワークスペースの owner は追加・選択・無効化ができない。どのワークスペースの論文にも同じ設定が効く（`plugin-system.md` 4.2 の「呼び出し型プラグインはワークスペースの権限を持たない」）。画面・`/api/v1` からプラグインを登録する API は作らない。
- **プラグインが持つ BiblioFlow の資格情報: なし**。PAT・session の Cookie・Cloudflare Access のサービストークン・DB / Valkey のパスワード・`jwt_secret`・LLM / embedding のキー・webhook の秘密（`bfwh_…`）のどれも渡さない。プラグインは本体の API を呼ばない（呼べない: 5.1）。補完の結果は応答で返すだけなので、書き込みの権限も要らない。
  - このため Q4（ワークスペースに絞った PAT）は段階 2 の前提にならない。プラグインが API に書き戻す形（PAT が要る）は 9 章のスコープ外で、必要になったら Q4 と一緒に別の spec で扱う。
- **本体からプラグインへの要求の認証: しない**（P3）。プラグインのネットワーク（5.1）に参加する BiblioFlow のコンテナは worker だけで、要求には秘密も個人を特定する情報も入らず、`/resolve` は副作用のない読み取り。応答は信用しないデータとして検証する（2.4）。webhook の HMAC 署名の秘密はワークスペースごとの値なので、プラグインの要求の署名に流用しない。
- **プラグイン自身の外部 API のキー**: そのプラグインのコンテナだけに、プラグイン専用の env ファイル（例: `plugins/<name>.env`、git に入れない）で渡す。本体の `.env` には書かない（`.env` は api / worker の `env_file` なので、本体のコンテナにも入ってしまう。逆に本体の `.env` はプラグインに渡さない）。本体の `Settings` は `PLUGIN_*` を読まない。

## 4. 失敗・再試行・冪等性
| 場面 | 扱い |
|---|---|
| **重複の要求（同じ論文の補完が 2 回積まれる）** | job id `enrich:<paper_id>` が決定的なので、待ち・実行中の間は二重に積まれない。`keep_result=0` なので終わった後にもう一度積まれることはありうるが、適用は「空の欄だけ埋める」ので 2 回目は何も変えない（冪等）。プラグインには同じ問い合わせが何度か届きうる（2.2 の義務） |
| **タイムアウト** | 1 回の呼び出し: 接続 2 秒・読み取り 5 秒、全体の上限 8 秒（`asyncio.timeout`。webhook の `ATTEMPT_DEADLINE` と同じ理由で、少しずつ返す応答も打ち切る）。ジョブの timeout は プラグイン数の上限 4 × 8 秒 + 余裕 = 60 秒。Arq に打ち切られる前に、自分で打ち切って記録する |
| **一時的な失敗と再試行** | 1 つでも一時的な失敗（2.3）があれば、その試行の結果は適用せず、ジョブ全体を再試行する（全 3 回、30 秒・120 秒後。Arq の `Retry(defer=…)`、`max_tries=3`）。全体をやり直すのは、優先順位（2.6）を試行をまたいでも保つため。プラグインの `/resolve` は読み取りなので、成功したプラグインへの再度の問い合わせは許容する |
| **部分失敗** | **最後の試行**では、一時的な失敗が残っていても、成功したプラグインの結果だけで適用する（失敗したプラグインを飛ばして続ける。`plugin-system.md` 4.1）。`invalid`・`http_error`・`mismatch` は再試行しない失敗で、そのプラグインの結果を捨てて、ほかで続ける |
| **プラグインが落ち続ける** | プラグインごとに、一時的な失敗が 5 回続いたら 5 分間そのプラグインを呼ばない（Valkey のキー `bf:plugin:<name>:open`、TTL 300 秒。成功で数を 0 に戻す）。呼ばなかった分は一時的な失敗として数える。大量の取り込み（書誌ファイル）で、落ちたプラグインに worker の枠（`max_jobs=4`）を取られ続けないため。Valkey に届かなければこの仕組みは働かず、毎回呼ぶ（補完は止めない） |
| **順序の逆転（要求の後に論文が変わった）** | 手順 2 で読んだ `doi`・`arxiv_id`・`title` を覚えておき、手順 5 のロックの中で比べる。どれかが変わっていれば `stale` として結果を全部捨てる（再試行しない。問い合わせがもうその論文を表していないため）。欄が空でなくなっていれば、その欄だけ飛ばす（2.6） |
| **論文がゴミ箱・完全削除・統合で消えた** | ロックの中で、行がない・`deleted_at` がある場合は何もしない（`skipped`）。ゴミ箱から戻しても補完はしない（起動点は `paper.created` だけ） |
| **ワークスペースが消えた** | `papers` は `ON DELETE CASCADE` で消えるので、行がない場合と同じ |
| **worker の再起動** | Arq のジョブは Valkey に残る。再開した試行も同じ手順なので結果は同じ。DB の接続はプラグインへの要求の間は持たない |
| **`request_enrichment` が積めない**（Valkey が落ちている） | 例外を飲み込み、ログに残して、元の変更は成功のまま（`emit` と同じ）。その論文は補完されない（埋め直しの cron は作らない。9 章） |

## 5. セキュリティ境界

### 5.1 ネットワーク
- `docker-compose.yml` にネットワーク `biblioflow-plugins`（`name: ${BF_INSTANCE:-biblioflow}-plugins`、`internal: true`）を足し、**worker だけ**を参加させる。api・frontend・gateway・db・redis・embedder は参加させない。worker は待ち受けるポートを持たないので、プラグインから本体に届く入口はない。
- 外への通信が要るプラグインは、override で定義する egress 用のネットワーク（例: `biblioflow-plugins-egress`、通常の bridge）にも参加させる。**`biblioflow-edge` には参加させない**（edge には api・frontend・gateway がいて、api の 8000 番に直接届いてしまう）。`biblioflow-internal` にも参加させない（DB・Valkey）。
- egress のネットワークからは、ホストや LAN のアドレスに届きうる。プラグイン自身の外への通信は本体の `safe_client` の外になる（`plugin-system.md` 4.4）。管理者が選んだコードの責任として文書に書き、ダイジェストで固定することを手順に書く（4.5）。
- override の例（S5 で文書に載せる。YAML のアンカーはファイルをまたげないので `logging` は直接書く）:

  ```yaml
  services:
    biblioflow-plugin-labdb:
      image: registry.example.com/labdb-resolver@sha256:<digest>
      container_name: ${BF_INSTANCE:-biblioflow}-plugin-labdb
      env_file: plugins/labdb.env          # このプラグインの変数だけ。本体の .env は渡さない
      user: "1000:1000"
      read_only: true
      tmpfs: [/tmp]
      cap_drop: [ALL]
      security_opt: [no-new-privileges:true]
      mem_limit: 256m
      cpus: 0.5
      networks: [biblioflow-plugins]       # 外に出るなら biblioflow-plugins-egress も
      logging:
        driver: json-file
        options: {max-size: "10m", max-file: "5"}
      restart: unless-stopped
  ```

### 5.2 SSRF
- 本体からプラグインへの要求の宛先は、`.env` の `METADATA_PLUGINS` に**管理者が書いた URL だけ**。利用者・ワークスペースの owner・プラグインの応答が宛先を決めることはない。embedder の remote の宛先と同じく、内部のアドレスに送ること自体が目的なので `safe_client` は通さない。代わりに:
  - 起動時の静的な検査: スキームは `http` か `https`、ホストがある、userinfo・クエリ・フラグメントなし。ホストが IP リテラルなら、ループバック・リンクローカル（`169.254.169.254` を含む）・未指定のアドレスは拒否する。不正なら設定のエラーで起動しない（`EMBEDDING_DIM` と同じ）。
  - httpx は `trust_env=False`（プロキシの環境変数を使わない）、`follow_redirects=False`（3xx は `http_error`）、応答はストリームで読んで 256 KiB で打ち切る。
- 問い合わせの文字列から URL を作らない（`query` は本文の JSON に入れるだけで、パスやホストにしない）。

### 5.3 秘密を受け渡さない
- 本体 → プラグイン: 要求は 2.2 のとおり `version`・`query`・`kind`・`limit` と固定のヘッダーだけ。秘密・Cookie・`Authorization`・`CROSSREF_MAILTO` を送らない。テストで、要求の本文とヘッダーの鍵の集合を固定して検査する。
- プラグイン → 本体: プラグインの env ファイルは本体のコンテナに入らない（3 章）。
- ログ: プラグイン名・論文 id・結果の分類・ステータスコード・所要時間・埋めた欄の名前だけ。問い合わせの文字列（タイトルは利用者の非公開の文書のこともある）・応答の値・`METADATA_PLUGINS` の URL のパス（トークンが入りうる）は出さない（webhook の `url_host` と同じ考え方）。httpx の URL つきのログは、webhook の配送と同じ方法で呼び出しの間だけ抑える。
- Arq のジョブの引数は論文 id と試行の番号だけ。

### 5.4 ワークスペース境界
- 要求にワークスペース・ユーザー・論文の id を入れないので、プラグインはどのワークスペースの問い合わせかを知らない。
- `enrich_paper` は引数の論文 id の 1 行だけを読み書きする。埋め直しの cron と同じく「システムの仕事」で、ワークスペースの権限は使わないが、別の論文・別のワークスペースの行には触れない（テストで検査）。
- プラグインの応答をキャッシュしない（段階 2）。ワークスペースをまたいで結果を使い回す経路を作らない。

### 5.5 信用しないデータ
- プラグインの応答は信用しない入力として 2.4 で検証する。保存した `abstract`・`venue` などは、ほかの取得元から来た論文の書誌と同じ扱いで、LLM に渡るときは既存の経路どおり `wrap()` の `<paper_context>` に入る（MCP の `get_paper` は abstract を `wrap` で囲む）。新しく LLM に渡す経路は作らない。
- 本体はプラグインの BibTeX を使わない（2.3）。BibTeX は `make_bibtex` で作る。

### 5.6 外に送られるもの（利用者への説明）
- プラグインを設定すると、新しい論文の DOI・arXiv ID・タイトルのどれか 1 つが、そのプラグインに（egress があればその先にも）送られる。既定の resolver が取り込みのときに arXiv / Crossref / Semantic Scholar に送るものと同じ種類。設定が空（既定）なら何も送らない。S5 の文書と `.env.example` に書く。

## 6. 設定（`.env`）
| キー | 既定 | 内容 |
|---|---|---|
| `METADATA_PLUGINS` | 空（無効） | `name=url` をカンマ区切りで最大 4 つ。順が優先順位。`name` は `^[a-z][a-z0-9-]{0,31}$`（ログと Valkey のキーに使う）。例: `METADATA_PLUGINS=labdb=http://biblioflow-plugin-labdb:8080` |

- 新しいキーは 1 つだけ（MINOR）。タイムアウト・再試行・上限は定数にする（必要が出たら設定にする）。
- api も設定を読む（空かどうかでジョブを積むか決めるため）が、プラグインには接続しない。

## 7. 互換性
- プロトコルは `/api/v1` の外なので、`docs/api/plugin-protocol.json`（JSON Schema。要求と応答の 2 つ）を Pydantic のモデルから作り、CI の backend ジョブで一致を検査する（`plugin-system.md` 5 章）。
- 前のリリースタグのスナップショットと比べる（タグにファイルがない間は比べずに通す。`specs/v1-compat.md` R3 と同じ）。向き:
  - **要求（本体が送り、プラグインが読む）**: webhook のイベントと同じ向き。プロパティの削除・型の変更・必須から任意への変更・`kind` の値の削除は破壊的。`plugin-system.md` 5 章のとおり、必須のプロパティを足すのも破壊的。任意のプロパティ・`kind` の値の追加は互換（プラグインは知らないものを無視する義務、2.2）。
  - **応答（プラグインが返し、本体が読む）**: API の要求と同じ向き。本体が新しく必須にするプロパティ、型を狭めること、受け付けていた値をやめることは破壊的。受け付けるものを増やすのは互換。
  - 破壊的なら `breaking-api` ラベルと CHANGELOG の `### Breaking`、加えてプロトコルの `version` を上げる。
- `RELEASING.md` の public interface に「メタデータのプラグインのプロトコル」と `METADATA_PLUGINS` を足す（S5）。
- DB のスキーマは変えない（マイグレーションなし、`MANIFEST` と `upgrade-test.sh` も変えない）。

## 8. 実装スライス
どのスライスも新しい依存を足さない（httpx・Pydantic・標準ライブラリ）。各スライスは 1 PR で、CI green でマージする。テストは backend の pytest（`AGENTS.md` 6.3 の手順。共有のテスト DB を使う並行作業があるときは専用の DB 名を使う）。テストで「秘密が渡らない」ことを確かめる番兵の値には、`plain-sentinel-value` のような、**秘密の形をしていない**文字列を使う（`scripts/check-private-info.py` がトークンの形の値を拒否するため）。

### S1: プロトコルのスキーマとスナップショット
- 内容: 要求・応答の Pydantic のモデル（`backend/app/schemas/metadata_plugin.py` など）、`docs/api/plugin-protocol.json` を作る・比べるスクリプト（`scripts/openapi.py` と同じ `write` / `check` / `diff` の形）、CI の backend ジョブでの一致の検査と、`api-compat.yml` での前のタグとの比較。振る舞いは変わらない。
- 完了条件: スナップショットとモデルが一致しないと CI が落ちる。`diff` のテストに、要求・応答それぞれの破壊的と互換の例（7 章の向き）がある。
- テスト方針: スキーマのテスト（NUL・制御文字・長さ・年の範囲・DOI と arXiv の正規化・知らないプロパティの無視・`bibtex` と `source` の無視）と `diff` の単体テスト。

### S2: プラグインのクライアントと照合
- 内容: `METADATA_PLUGINS` の解析と起動時の検査（5.2）、1 つのプラグインへの呼び出し（2.2・タイムアウト・256 KiB・リダイレクトなし・`trust_env=False`・ログの抑制）、応答の分類（2.3）、照合（2.4）、問い合わせの組み立て（2.1）。DB には触らない。
- 完了条件: 呼び出しの結果が `found` / `not_found` / `invalid` / `http_error` / `mismatch` / 一時的な失敗に分かれ、どれも例外を外に出さない。
- テスト方針: httpx の `MockTransport` で、遅い（8 秒の上限で打ち切る、少しずつ返す応答も）・接続できない・5xx / 429 / 408・404・3xx・JSON でない・巨大・スキーマ違反・DOI 違い・タイトル違い・年の差・空の結果。要求の本文とヘッダーの鍵の集合が固定であること（`Authorization`・Cookie・mailto がない）。番兵の値を本体の環境変数と設定に入れても要求に出ないこと。不正な `METADATA_PLUGINS`（userinfo・リンクローカルの IP・名前の形・5 つ以上）が起動エラーになること。ログに問い合わせの文字列・URL のパスが出ないこと。

### S3: 適用と worker のジョブ
- 内容: `enrich_paper`（job id `enrich:<paper_id>`、`max_tries=3`、timeout 60 秒、`keep_result=0`）。手順 2〜6、優先順位（2.6）、空の欄だけの適用と BibTeX の条件つきの作り直し（2.5）、`stale`・ゴミ箱・削除のスキップ、再試行と最後の試行での部分適用、Valkey での一時停止（4 章）。
- 完了条件: 4 章の表のすべての行にテストがある。
- テスト方針（DB を使う統合テスト）: 空の欄だけが埋まり空でない欄は変わらない／2 回実行しても結果が同じ／2 つのプラグインの優先順位／一方が一時的な失敗のとき再試行し、最後の試行で成功した分だけ適用／`invalid` と `mismatch` は再試行しない／ロックの前に `PATCH` で欄が埋まったら上書きしない、`title` / `doi` が変わったら `stale`／ゴミ箱・完全削除・統合の後は何もしない／手書きの BibTeX が残り、自動の BibTeX は作り直される／別の論文・別のワークスペースの行が変わらない／`identifier` と citekey とファイルのパスが変わらない／5 回の失敗で 5 分止まり、成功で戻る。

### S4: 起動点の配線
- 内容: `request_enrichment(paper_ids, pool=...)`（設定が空なら即座に戻る。2 秒で打ち切り、例外を出さない）を、`paper.created` を出すすべての場所で、コミットの後に呼ぶ。
- 完了条件: `paper.created` を出す場所の一覧と `request_enrichment` を呼ぶ場所が一致する（`tests/test_webhooks.py` の順番の検査と同じやり方で、作成の経路ごとに積まれることを確かめる）。
- テスト方針: 経路ごと（upload・metadata-only・本・Watch Folder・書誌ファイルの取り込み・サーバーのフォルダからの取り込み）にジョブが 1 つ積まれる／設定が空なら何も積まず DB も Valkey も触らない／キューが落ちていても元の要求が成功し、2 秒以内に返る／プラグインが遅い・落ちているときに upload・metadata-only・`/papers/lookup` の応答と結果が今と同じ（既定の結果で続く）。

### S5: compose・スモークテスト・文書
- 内容: `docker-compose.yml` に `biblioflow-plugins`（`internal: true`）を足して worker だけを参加させる。CI の compose ジョブに、テスト用のスタブ（backend のイメージで標準ライブラリの HTTP サーバーを動かす。公式プラグインではない）を override でプラグインのネットワークだけに参加させる段階を足す。`docs/integrations.md` にプラグインの節（プロトコル・override の例・ダイジェストでの固定・外に送られるもの・優先順位と上書きしない規則）、`.env.example` に `METADATA_PLUGINS`、`RELEASING.md` の public interface、CHANGELOG の Added。
- 完了条件:
  - スタブのコンテナから `biblioflow-db`・`biblioflow-redis`・`biblioflow-api`・`biblioflow-gateway`・`biblioflow-frontend`・`biblioflow-embedder` に接続できない（名前が引けない、または接続できない）ことを compose のスモークテストで確かめる（公開ポートがゲートウェイだけである検査と同じ場所）。
  - スタブを `METADATA_PLUGINS` に設定し、ゲートウェイ経由で `metadata-only` で作った論文の空の欄（例: `venue`）が埋まり、空でない欄が変わらないことを確かめる。
  - 公開ポートはゲートウェイだけのまま。`upgrade` ジョブは緑（スキーマを変えないので変更はないはず）。
- テスト方針: compose のジョブ（スタブはテスト用のファイルとして置き、配布物にしない）。`docker compose config -q` を override つきでも通す。

### S6（Q5 が決まった場合だけ）: 参考実装
- Q5 が (a) に決まったら、`plugins/` に参考実装を 1 つ置くスライスを足す。Q5 が決まるまでは作らない。S1〜S5 は参考実装なしで完了できる（S5 はテスト用のスタブで確かめる）。

## 9. スコープ外（段階 2 ではやらない）
- 同期の解決（`/papers/lookup`・取り込み時の識別子の決定）へのプラグインの組み込み（P1 の理由）。
- 空でない欄の上書き、欄ごとの出所（provenance）の記録（マイグレーションが要る）。
- 既存の論文の一括の補完、手動の「プラグインで補完」ボタン、失敗した補完を拾う cron。
- プラグインの状態・結果を見る画面や API（ログだけ）。
- プラグインが本体の API に書き戻す形（PAT が要る。Q4 と一緒に検討）。
- ワークスペースごとのプラグインの有効・無効。
- 補完で webhook のイベントを出すこと（P5）。
- 書き出しの形式（E4）・UI パネル（E5）。
- 公式プラグイン・公式イメージ（Q5）。

## 10. 判断が要る論点

### 未決のまま残すもの（本書では決めない）
| # | 論点 | 段階 2 との関係 |
|---|---|---|
| Q4 | 1 つのワークスペースに絞った PAT を足すか（`plugin-system.md` 8・9 章） | **未決**。段階 2 のプラグインは PAT を使わない（3 章）ので、S1〜S5 は Q4 に依存しない |
| Q5 | 公式のプラグイン（参考実装）をこのリポジトリから出すか（同上） | **未決**。S1〜S5 はテスト用のスタブで確かめ、参考実装に依存しない。決まったら S6 を足す |

### 本書の論点（P1 は決定。P2〜P6 は推奨で、承認までは決定ではない）
| # | 論点 | 選択肢 | 推奨 |
|---|---|---|---|
| P1 | プラグインをどこで呼ぶか | (a) 作成の後に worker の非同期ジョブで、空の欄だけ (b) `plugin-system.md` 6 章の案のとおり、同期の解決（API と worker）の合成 resolver | **(a) に決定（2026-12-19 かおる承認）**。(b) は API をプラグインのネットワークに入れる必要があり、`--forwarded-allow-ips=*` の API にゲートウェイを通らない入口ができる。同期の経路に遅延も入る |
| P2 | 補完を起動するイベント | (a) `paper.created` だけ (b) `paper.pdf_attached` も (c) 手動のボタンも | **(a)**。PDF の添付で書誌は変わらず、(b) は利用者が空にした欄を埋め戻す。(c) は需要が見えてから |
| P3 | 本体 → プラグインの要求の認証 | (a) しない（ネットワークの隔離が境界） (b) プラグインごとの共有の秘密で HMAC 署名 | **(a)**。要求に秘密も個人の情報もなく、副作用もない。(b) は秘密の管理が増える割に守るものが少ない。プラグインが副作用を持つ形になるなら見直す |
| P4 | 上書きの方針 | (a) 空の欄だけ (b) プラグインの値を優先して上書き (c) 利用者が編集していない欄だけ上書き | **(a)**。(b) は既定の resolver・利用者の値を壊す。(c) は欄ごとの出所の記録（マイグレーション）が要る |
| P5 | 補完したときに webhook のイベントを出すか | (a) 出さない (b) 新しい種類 `paper.updated` を足す | **(a)**。`paper.updated` は補完以外の編集（`PATCH`）にも要る種類で、別の spec で決めるのがよい |
| P6 | 私設 CA・自己署名の証明書の https プラグインを使えるようにするか（2026-12-31 追記） | (a) 足さない。公開 CA の証明書だけを信用し、プラグインのネットワーク（`internal: true`、worker だけ）では `http` の URL を使う。研究室の私設 CA のサーバーに届く必要があるのはプラグインの側なので、CA はプラグインのコンテナに渡す (b) `.env` に CA ファイルのキー（例: `METADATA_PLUGINS_CA_FILE`、worker にマウント）を足し、プラグインの呼び出しだけで使う (c) `trust_env=True` にして `SSL_CERT_FILE` を効かせる | **(a)**。本体からプラグインまでは内部ネットワークで、TLS で守るものが少ない（要求に秘密がなく、応答は検証する。P3 と同じ理由）。(b) は新しい設定・マウント・テストが増える割に、(a) の http で足りる。(c) はプロキシの環境変数まで効いて 5.2 を崩すので採らない。需要が見えたら (b) を別のスライスにする。(a) の間は、証明書で失敗したことをログで分かるようにし（12 章）、文書に書く |

## 11. 残るリスク
- **worker の共有**: プラグインが遅いと、1 回 8 秒 × プラグイン数で worker の 4 つの枠を占め、解析・embedding・webhook の配送を遅らせる。大量の取り込みで目立つ。5 回の失敗での一時停止（4 章）で、落ちたプラグインについては抑えるが、「遅いが成功する」プラグインは止めない。問題になったら専用のキュー（別の worker）を検討する（webhook と同じ残りのリスク）。
- **誤った一致**: タイトル検索の結果は類似度 0.9 と年の差 1 以下で確かめるが、同じタイトルの別の論文（短いタイトル・版の違い）を拾う可能性は残る。上書きはしないので、影響は空だった欄に限られ、利用者が `PATCH` で直せる。
- **プラグインの外への通信**: egress のネットワークからはホストや LAN に届く。本体は制限できないので、管理者が選ぶイメージの責任になる（ダイジェストでの固定を文書に書く）。
- **外に送られる文字列**: 非公開の文書のタイトルもプラグインに送られる（5.6）。ワークスペースごとに止める手段は段階 2 にはない。
- **補完されないまま残る論文**: Valkey が落ちていた・再試行を使い切ったなどで補完されなかった論文を後から拾う仕組みはない（9 章）。

## 12. 実装の記録と完了の監査（2026-12-19）
S1〜S5 のマージ後（`main` の 31fa0e1 時点）に、8 章の完了条件を実際のファイルと各 PR の CI で突き合わせた。各 PR の CI（backend・compose・`upgrade` を含む）は緑。

### 完了条件との突き合わせ
| スライス | 完了条件 | 確かめたこと | 判定 |
|---|---|---|---|
| S1 #270 | スナップショットとモデルが一致しないと CI が落ちる。`diff` のテストに要求・応答それぞれの破壊的と互換の例 | `backend/app/schemas/metadata_plugin.py` → `docs/api/plugin-protocol.json`（`scripts/plugin_protocol.py`）。`ci.yml` の backend ジョブ「Plugin protocol snapshot matches the code」が `check` を実行。`api-compat.yml` が前のタグと比べる。`tests/test_plugin_protocol_script.py` に要求（プロパティの削除・型の変更・任意化・`kind` の削除・必須の追加・`version` の変更）と応答（必須の追加・型を狭める・上限を締める・知らないプロパティの拒否）の破壊的な例と、互換の例がある。スキーマのテスト（NUL・制御文字・長さ・年・DOI / arXiv の正規化・余分なプロパティの無視）は `tests/test_metadata_plugin_schema.py` | 満たす |
| S2 #276 | 結果が `found` / `not_found` / `invalid` / `http_error` / `mismatch` / 一時的な失敗に分かれ、例外を外に出さない | `services/metadata_plugins/client.py` の `call_plugin`（取り消し以外は例外を出さない）と `config.py`（起動時の検査。エラーに値を出さない）。`tests/test_metadata_plugin_client.py` に 8 章のテスト方針の各項目（遅い・少しずつ返す応答の 8 秒の打ち切り、接続できない、5xx / 429 / 408、404、3xx、JSON でない、巨大、スキーマ違反、DOI 違い・タイトル違い・年の差、空の結果、要求の本文とヘッダーの鍵の集合、番兵の値が要求に出ないこと、不正な `METADATA_PLUGINS`、ログに問い合わせと URL のパスが出ないこと）がある | 満たす |
| S3 #279 | 4 章の表のすべての行にテストがある | `services/metadata_plugins/enrich.py` と `workers/tasks.py` の `enrich_paper`（`workers/settings.py` で timeout 60 秒・`max_tries=3`・`keep_result=0`）。`tests/test_metadata_plugin_enrich.py`（テスト DB と Valkey を使う統合テスト）に、重複（2 回実行で同じ結果）、タイムアウト（試行の時間の上限）、一時的な失敗と再試行、部分失敗、落ち続ける（5 回で 5 分止まる・成功で戻る・Valkey がなくても呼ぶ）、順序の逆転（`PATCH` が勝つ・`title` / 識別子の変更で `stale`）、ゴミ箱・完全削除・統合、ワークスペースの削除、別の論文・ワークスペースが変わらないこと、BibTeX の条件つきの作り直しがある。job id による重複の抑止は `tests/test_metadata_plugin_trigger.py`。「worker の再起動」の行は、Arq が Valkey にジョブを残すことと、2 回実行しても結果が同じこと（冪等）で代えており、再起動そのものを起こすテストはない | 満たす（再起動は冪等性のテストで代替） |
| S4 #284 | `paper.created` を出す場所と `request_enrichment` を呼ぶ場所が一致する | `paper.created` を出すのは `services/ingest.py`（`ingest_pdf` が新しく作ったとき＝upload・import-url・Watch Folder・取り込みジョブの添付、と `create_metadata_only`＝metadata-only・本）、`api/v1/imports.py`、`services/import_job.py` の 4 か所で、どれも `emit` の直後に `request_enrichment` を呼ぶ（`services/metadata_plugins/trigger.py`）。`Paper(` を作るのは `ingest.py` の 3 か所だけで、`stage_wishlist_paper` は書誌ファイルの取り込み（上の 2 経路）からだけ使われる。`tests/test_metadata_plugin_trigger.py` が経路ごと（metadata-only・本・upload・書誌ファイル・Watch Folder・サーバーのフォルダ）に `paper.created` の論文の列と積んだジョブの列が一致することを確かめ、PDF の添付・ゴミ箱・復元では積まない、設定が空なら DB も Valkey も触らない、キューが遅い・落ちていても作成は成功し 2 秒で戻る、プラグインを設定しても API の応答が同じ、を確かめる | 満たす |
| S5 #283 | スタブから各サービスに接続できない／ゲートウェイ経由の metadata-only で空の欄が埋まり空でない欄は変わらない／公開ポートはゲートウェイだけ・`upgrade` が緑 | `docker-compose.yml` の `biblioflow-plugins`（`internal: true`、worker だけ）。`.github/plugin-stub/`（backend のイメージで標準ライブラリの HTTP サーバー。`env_file` なし・`read_only`・`cap_drop`）。`ci.yml` の compose ジョブが、worker だけがプラグインのネットワークにいること、スタブが `biblioflow-plugins` だけにいて本体の秘密の変数を持たないこと、db / redis / api / gateway（3 つのリスナー）/ frontend / embedder に接続できないこと、`venue`・`publisher` が埋まり `year`・`authors`・`title` が変わらないこと、worker のログにタイトルが出ないこと、公開ポートがゲートウェイだけであることを確かめる。`docker compose config -q` を override つきでも通す。`.env.example`・`docs/integrations.md` の「Metadata plugins」・`RELEASING.md` の public interface・CHANGELOG を確認した | 満たす（下の最小修正のあと） |

### この監査で直したもの
- compose のスモークテストは、S5（#283）が S4（#284）より先にマージされたため、論文を作った後に `enrich_paper` を手で積んでいた。そのため、API が作成の後にジョブを積む経路（S4）を実際のスタックでは確かめていなかった。手で積む処理を外し、ゲートウェイ経由の `metadata-only` だけで欄が埋まることを確かめるようにした（`.github/workflows/ci.yml`）。

### 実装で決めた細部（本書に書いていなかったこと）
- 1 回の試行でプラグインを呼ぶ時間の合計に 45 秒の上限（`CALLS_BUDGET`）を置き、超えた分は呼ばずに一時的な失敗（`deadline`）として扱う。Arq の 60 秒の timeout より先に自分で打ち切って記録するため（4 章「タイムアウト」）。
- 一時停止中のプラグインを呼ばなかった分は、その試行の一時的な失敗（再試行の対象）として数えるが、Valkey の連続失敗の数には足さない。連続失敗の数は 1 時間（`FAILURE_TTL`）で忘れる。一時停止が明けた後は、また 5 回続けて失敗したら止まる。
- 後のプラグインの結果が、同じ試行で先のプラグインが埋めた DOI / arXiv ID と別のものを指していたら、その結果は使わない（ログに残すだけ）。
- 要求のヘッダーには `Accept: application/json` も付ける。`Content-Type` が `application/*+json` の応答も JSON として受け付ける。

### P2〜P5 の扱い
実装は 10 章の推奨（P2〜P5 の (a)）に沿って作った。推奨は承認されておらず、決定ではない。どれかを別の選択肢にするなら、その論点の実装を変える必要がある（例: P5 を (b) にするなら補完の後にイベントを出す処理を足す）。

### 監査の後に足したもの（2026-12-31 時点）
- 実際の TLS の接続: `tests/test_metadata_plugin_https.py`（#291）。テストの中で作る CA とローカルの https サーバーで、証明書の検証・ホスト名・リダイレクト・タイムアウト・送るヘッダーを確かめる。私設 CA・自己署名・`SSL_CERT_FILE` は拒否される（一時的な失敗）。
- 証明書で拒否したときの分かりやすさ（P6 の (a) の間の手当て、2026-12-31）: 分類は一時的な失敗のまま（2.3 を変えない）で、`call_plugin` が `ssl.SSLCertVerificationError` を原因とする失敗だけ `the TLS certificate was not trusted` の警告をプラグイン名つきで出す（URL・問い合わせは出さない）。`docs/integrations.md` の「The network and SSRF」に、公開 CA だけを信用すること・内部ネットワークでは `http` を使うことを書いた。テストは同じファイル（未知の CA・自己署名・ホスト名違いで 1 回だけ出る、接続拒否・http への https では出ない）。
- worker の再起動: `tests/test_metadata_plugin_worker_restart.py`（#297）。
- 受け手を実際に動かす確認: CI のスタブをループバックで動かすテストと、例のプラグインをプロセスとして動かすテスト（#299）。
- `METADATA_PLUGINS` の起動時の検査の補強（ループバックの短縮形の IPv4・不正なポート・エンコードされた制御文字、#300）。
- 前のリリースとのプロトコルの比較: v0.5.0 以降のタグには `docs/api/plugin-protocol.json` があり（v0.5.2 と `main` で同じ内容）、`api-compat.yml` は比較を飛ばさずに実行する。

### 残るリスク・未確認事項
- **実際の https の受け手への通し確認**: 上のとおりローカルの TLS サーバーでは確かめた。外部の実際のサーバー（公開 CA の証明書）を通した確認はない。私設 CA の受け手は使えない（P6、推奨 (a)、未承認）。
- **egress つきの実際のプラグインの確認は未実施**。`biblioflow-plugins-egress` を足す override の例（`docs/integrations.md`）は CI で起動しておらず、外に出るプラグイン（DBLP など）が実際の外部サービスから書誌を取って埋める流れは確かめていない。参考実装はない（S6 は作っていない）。
  - 構成だけは継続して確かめる（2026-12-19 追記）: `scripts/check-plugin-egress.py`（CI の compose ジョブ「Metadata plugin egress override」、単体テストは `backend/tests/test_plugin_egress_script.py`）が、文書の 2 つの YAML 例（サービスとネットワーク）から、サービスの `networks` に `biblioflow-plugins-egress` を足した override を作り、`docker-compose.yml` と合わせて `docker compose config` だけで描画する（cloudflare・tailscale の profile つき、既定と `BF_INSTANCE=biblioflow-prod` の 2 インスタンス。実際の `.env` は読まず、一時ディレクトリの空の `.env` と仮の値を使う）。プラグインが `biblioflow-plugins` と `biblioflow-plugins-egress` だけにいて `network_mode`・公開ポートを持たないこと、本体のサービス（db・redis・api・worker・frontend・gateway・embedder・model-init・cloudflared・tailscale）がどれも egress に参加せず、`biblioflow-plugins` には worker だけがいること、egress が internal でない bridge で、名前が `BF_INSTANCE` に従い他のネットワークと重ならないこと、文書の `env_file` が本体の `.env` でないこと・イメージがダイジェスト固定であることを検査する。文書の例が変わって override が作れなくなった場合も落ちる。起動・外部への送信・egress から先の到達範囲（ホストや LAN に届くこと）は確かめておらず、引き続き未確認。
- 本番のインスタンスでの動作は確かめていない（既定では `METADATA_PLUGINS` が空で、何も積まない）。
- 11 章のリスク（worker の共有、誤った一致、プラグインの外への通信、外に送られる文字列、補完されないまま残る論文）は変わらない。
