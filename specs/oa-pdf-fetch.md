# オープンアクセスの PDF の自動取得（Unpaywall）

## 目的
ロードマップのトラック D「オープンアクセスの PDF の自動取得（Unpaywall）」（Zotero との機能差、重要度「中」）。DOI だけで登録した論文（wishlist、`POST /papers/metadata-only`、書誌ファイルの取り込み）に、オープンアクセス（OA）の版があれば、ボタン 1 つで PDF を取ってきて紐付けられるようにする。

外への通信が増えるので、**既定では無効**にし、管理者が `.env` で有効にしたときだけ動く。有効でも、利用者がボタンを押した論文についてだけ問い合わせる（自動では問い合わせない）。

## 要件
- [x] R1: 設定 `OA_PDF_FETCH_ENABLED`（既定 `false`）と `UNPAYWALL_EMAIL`（既定は空）。Unpaywall は API の利用条件として連絡先のメールアドレスを `email` パラメータに求めるので、**両方がそろったときだけ有効**。片方だけなら無効のまま（起動は止めない。古い `.env` で API が止まらないように）、状態の API が設定名だけで理由を返す。`CROSSREF_MAILTO` は流用しない（送り先が別のサービスなので、送ることへの同意を分ける）。
- [x] R2: `GET /api/v1/papers/open-access/status`（`read:papers`、ログインしていれば誰でも）は `{enabled, problem}` を返す。`problem` は無効の理由（設定名だけ。値は返さない）か `null`。外へは通信しない。
- [x] R3: `POST /api/v1/papers/{paper_id}/open-access-pdf`（`write:papers`、論文のワークスペースで editor 以上）。リクエストのボディはない。リクエスト自体の誤りは HTTP のエラーで返す。
  - 機能が無効: 404（`import-url` と同じく、無効な機能の存在を見せない）
  - 論文が見えない・viewer: 404（`get_paper_for_user`）
  - すでに PDF がある: 409（`detail: "Paper already has a PDF"`）
  - DOI がない: 422（`detail: "Paper has no DOI"`）
  - レートリミット超過: 429
- [x] R4: 問い合わせと取得の結果は 200 で返し、`outcome` で区別する。
  - `attached`: PDF を取得して紐付けた。`paper`（`PaperDetail`）と、使った場所 `source`（`url`・`host_type`〔`publisher`|`repository`〕・`version`・`license`）を返す。
  - `not_found`: Unpaywall に記録がない（`reason: "unknown_doi"`）か、OA の版がない・PDF の場所がない（`reason: "not_open_access"`）。
  - `failed`: 問い合わせか取得に失敗した。`reason` は `lookup_failed`（Unpaywall の失敗・不正な応答）、`download_failed`（取得先が 2xx 以外・通信の失敗・PDF でないものを返した）、`blocked`（SSRF の検査で拒否）、`too_large`（`MAX_UPLOAD_MB` 超）、`invalid_pdf`（PDF として解析できない）、`timeout`（全体の時間切れ）。
  - 応答には `attempts`（PDF の取得を試みた場所の数）も入れる。
- [x] R5: 問い合わせは `GET https://api.unpaywall.org/v2/{doi}?email=…` だけ。`safe_client(allowed_hosts={"api.unpaywall.org"})` と `safe_get_json`（応答 2 MiB まで）を通す。404 は `unknown_doi`。
- [x] R6: PDF の候補は、`best_oa_location` を先頭に `oa_locations` の順で、`url_for_pdf` を重複なく並べ、その後に `url_for_pdf` のない場所のランディングページ（`url`）を並べる。**最大 3 か所**を順に試し、最初に取れたものを使う。取得は `remote_pdf.fetch_pdf`（`safe_stream` で各ホップ・リダイレクトを再検証、HTML なら `citation_pdf_url` を 1 回だけたどる、`MAX_UPLOAD_MB` で打ち切り）を通す。先頭が `%PDF-` でなければ捨てて次を試す。bot 対策の回避（UA の偽装、Cookie、再試行の連打）はしない。
- [x] R7: 取れた PDF は `ingest.ingest_pdf(paper_id=…)` で既存の論文に紐付ける（隔離した子プロセスでの解析、`{Year}/{Identifier}_{SlugTitle}.pdf` への配置、`process_paper` の投入は今までどおり）。書誌は上書きしない。状態が `wishlist` なら `unread` にする（`upload` と同じ）。
- [x] R8: 全体（問い合わせ + 取得）を 120 秒で打ち切る（`import-url` と同じ）。個々の HTTP は `EXTERNAL_HTTP_TIMEOUT`。
- [x] R9: レートリミットは 1 ユーザー 10 回/分、インスタンス全体で 60 回/分（Unpaywall への配慮。どちらも `enforce_rate_limit`）。
- [x] R10: ログ（`biblioflow.open_access`）には論文 ID・結果・取得先のホスト名だけを書く。メールアドレス・タイトル・DOI は書かない。
- [x] R11: 論文の画面の「PDF がありません」の欄（`UploadBox`）に、editor 以上で、論文に DOI があり、機能が有効なときだけ「オープンアクセスの PDF を探す」ボタンを出す。押している間は無効にし、結果を表示する（見つかった → 画面を更新して PDF を開く、見つからない・失敗 → 理由の短い説明）。ja / en の辞書を用意する。
- [x] R12: `.env.example` と README に、有効にすると何を誰に送るか（DOI とメールアドレスを Unpaywall に、取得先の出版社・リポジトリに通常の HTTPS リクエスト）を書く。

## スコープ外
- 登録時・定期的な自動取得、複数の論文の一括取得（必要になったら、この API を Arq のジョブから呼ぶ形で足す）
- DOI のない論文（arXiv ID だけの論文は arXiv の PDF を直接取れるが、ここでは扱わない。Unpaywall は arXiv の DataCite DOI を持たない）
- Unpaywall 以外の情報源（CORE、OpenAlex、Semantic Scholar の `openAccessPdf`）
- 結果の DB への記録（列を足さない。マイグレーションなし）
- MCP のツール、ブラウザ拡張

## 受け入れ基準
- backend の pytest が全件通る。`tests/test_open_access.py`（HTTP はすべて `httpx.MockTransport`、実ネットワークなし）で次を確認する。
  - 既定で無効（`Settings` の既定値）。無効なら 404、メールがなければ `status` が `problem` に `UNPAYWALL_EMAIL` を返す。
  - wishlist の論文に PDF が紐付き、状態が `unread` になり、`process_paper` が積まれ、Unpaywall への問い合わせに `email` が付く。
  - 先頭の候補が 403 / HTML で PDF でない場合に次の候補を使う。候補は 3 か所まで。
  - Unpaywall の 404 → `not_found`/`unknown_doi`、`is_oa: false` → `not_found`/`not_open_access`、5xx → `failed`/`lookup_failed`。
  - プライベート IP へのリダイレクト → `failed`/`blocked`、大きすぎる → `failed`/`too_large`、壊れた PDF → `failed`/`invalid_pdf`。いずれもライブラリにファイルが残らない。
  - PDF がある → 409、DOI がない → 422、viewer → 404、別のワークスペース → 404、`read:papers` だけの PAT → 403。
- `docs/api/openapi.json` を作り直す（追加だけで破壊的な変更はない）。
- frontend の lint / typecheck / build が通る。

## 決めたこと
- 同期の API にする（`import-url` と同じ。ボタンの結果をその場で返せる。全体 120 秒の上限がある）。Caddy の `/api/*` は API へ直接なので 30 秒のプロキシタイムアウトに当たらない。
- 問い合わせと取得の「結果」は 200 + `outcome`、リクエストの誤りは 4xx に分けた。クライアントが「見つからない」と「権限がない」を混同しないため。
- `import-url`（`URL_IMPORT_ENABLED`）とは別の設定にする。`import-url` は任意の URL を受け付けるが、こちらは取得先を Unpaywall が返したものに限るので、片方だけを有効にできるようにする。
- 取得先が出版社のサイトだと 403 で拒否されることが多い（`import-url` と同じ）。リポジトリ（PMC、arXiv、機関リポジトリ）の候補を順に試すので、1 か所目の失敗で諦めない。
