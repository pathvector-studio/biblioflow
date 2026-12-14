# PDF 以外の文献: 本（ISBN）

## 目的
ロードマップのトラック D「PDF 以外の文献」（Zotero との機能差、重要度「高」）のうち、**本（ISBN）** だけを先に入れる。今は PDF か DOI / arXiv ID を持つ論文しか登録できず、教科書・専門書を参考文献に入れるには、手で書誌を書いて「論文」として登録するしかない（BibTeX は `@misc`、出版社の欄もない）。

ISBN を入れると書誌（タイトル・著者・出版社・出版年）を取得して本として登録でき、一覧・詳細・絞り込み・タグ・コレクション・ノート・エクスポート・参考文献リストなど、既存の機能でそのまま扱えるようにする。

外への通信が増えるので、**ISBN からの書誌の取得は既定で無効**にする（`specs/oa-pdf-fetch.md` と同じ作法）。管理者が `.env` で有効にし、さらに利用者が「取得」ボタンを押したときだけ問い合わせる。無効でも、ISBN と書誌を手で入れれば本として登録できる。

## 要件
- [x] R1: マイグレーション `0014`。
  - enum `identifier_type` に `isbn` を足す。本の `identifier` は **ISBN-13 の数字 13 桁**（ハイフンなし）。`(workspace_id, identifier)` の一意制約がそのまま「同じワークスペースに同じ ISBN の本は 1 冊」になる。
  - enum `item_type`（`article` | `book`）と列 `papers.item_type`（NOT NULL、既定 `article`）。既存の行はすべて `article`。
  - 列 `papers.publisher`（text、NULL 可）。
  - downgrade は本の行（`item_type = 'book'` か `identifier_type = 'isbn'`）を消してから列と型を戻す（PostgreSQL は enum の値を消せないので、`identifier_type` は作り直す）。
- [x] R2: ISBN の正規化 `app/services/metadata/isbn.py`。ISBN-10 / ISBN-13 を受け付け、空白・ハイフン・先頭の `ISBN`（`ISBN-13:` なども）を落として検査数字を確かめ、ISBN-13 に揃える。ISBN-10 の `X` は大文字小文字を問わない。検査数字が合わない・桁数が違えば無効。979 で始まる ISBN-13 は ISBN-10 に戻せない。
- [x] R3: 設定 `BOOK_LOOKUP_ENABLED`（既定 `false`）。`GET /api/v1/books/lookup/status`（`read:papers`、ログインしていれば誰でも）は `{enabled, problem}` を返す。`problem` は無効の理由（設定名だけ）か `null`。外へは通信しない。
- [x] R4: `POST /api/v1/books/lookup`（`read:papers`）。本文 `{"isbn": "..."}`。DB には書かない。
  - 機能が無効: 404（無効な機能の存在を見せない。`import-url`・OA と同じ）
  - ISBN が無効: 422
  - レートリミット超過: 429（1 ユーザー 20 回/分、インスタンス全体で 60 回/分。どちらも `enforce_rate_limit`）
  - 問い合わせの結果は 200 で返し、`outcome` で区別する: `found`（`book` に `isbn`〔ISBN-13〕・`title`・`authors`・`year`・`publisher`・`source: "openlibrary"`）、`not_found`、`failed`（`reason`: `lookup_failed`〔HTTP の失敗・2xx 以外・不正な応答〕・`blocked`〔SSRF の検査で拒否〕・`timeout`〔全体 15 秒〕）。応答には正規化した `isbn` も入れる。
- [x] R5: 取得元は **Open Library の Books API** だけ: `GET https://openlibrary.org/api/books?bibkeys=ISBN:<13桁>[,ISBN:<10桁>]&format=json&jscmd=data`。`safe_client(allowed_hosts={"openlibrary.org"})`（リダイレクトは openlibrary.org の中だけ。各ホップを再検証）・応答 2 MiB まで（`fetch_json`）。User-Agent は既定の `BiblioFlow/...` だけにし、`CROSSREF_MAILTO` は付けない（送り先が別のサービスなので）。
  - 対応表: `title`（`subtitle` があれば `タイトル: サブタイトル`）、`authors[].name`（ラテン文字は最後の語を姓にする `split_name`。CJK を含む名前は分けずに全体を姓にする）、`publishers[0].name`、`publish_date` の中の最初の 4 桁の年（1000〜2999）。
  - ISBN-13 と ISBN-10 のどちらのキーで返ってきても使う（Open Library は古い本を ISBN-10 で持っていることがある）。返ってきたレコードに `title` がなければ `not_found`。
- [x] R6: `POST /api/v1/books`（`write:papers`、ワークスペースの editor 以上、201、`PaperDetail`）。本文は `isbn`（必須）・`title`（必須）・`authors`・`year`・`publisher`・`status`（既定 `unread`）・`tags`・`workspace_id`（省略時は personal）。**外へは通信しない**（取得は R4 で利用者が先に行い、結果を確かめてから送る）。ISBN が無効なら 422。同じワークスペースに同じ ISBN があれば 409（`paper_id` 付き）、ゴミ箱にあれば 409 `paper_in_trash`（`metadata-only` と同じ）。`item_type=book`、`identifier_type=isbn`、`identifier` は ISBN-13、citekey と BibTeX は登録時に作る。
- [x] R7: 既存の API での扱い。
  - `PaperLight`（`/papers/light`・ゴミ箱の一覧）と `PaperDetail` に `item_type` を、`PaperDetail` に `publisher` を足す（追加だけ）。`PATCH /papers/{id}` で `publisher` を変えられる（BibTeX を作り直す）。ISBN（`identifier`）は変えられない。
  - 一覧の `q` は、ISBN として正しい文字列（ハイフン付き・ISBN-10 でも）なら、その ISBN-13 の本にも一致する。
  - 本にも PDF を後から付けられる（スキャンなど。`upload` の `paper_id`）。保存先は `{Year}/{ISBN-13}_{SlugTitle}.pdf`。
- [x] R8: 出力。BibTeX は `@book`（`title`・`author`・`year`・`publisher`・`isbn`。`venue` があれば `series`）、RIS は `TY  - BOOK`（`PB`・`SN`、`venue` は `T3`）、CSL JSON は `type: "book"`（`publisher`・`ISBN`、`venue` は `collection-title`）。参考文献リスト（CSL）は CSL JSON を通るので本の書式になる。
- [x] R9: ログ（`biblioflow.books`）には結果と理由だけを書く。ISBN・タイトルは書かない。
- [x] R10: 画面。
  - 追加の画面（`/add`）に「本（ISBN）」の欄: ISBN の入力、機能が有効なときだけ「Open Library から取得」ボタン（押している間は無効、結果を下のフォームに入れる。見つからない・失敗は短い説明）、タイトル・著者（1 行に 1 人、`姓, 名` か そのまま）・出版年・出版社・状態のフォーム、「本を登録」。無効のときは「ISBN からの書誌の取得は無効です（管理者が `BOOK_LOOKUP_ENABLED` で有効にできます）。手で入力して登録できます」と出す。登録したら本を開くリンクを出す（論文の追加の欄と同じ）。同じ ISBN の本があれば（409）その本へのリンクを出す（ゴミ箱にあるときはリンクを出さず、ゴミ箱から戻すよう伝える）。
  - ライブラリの一覧で本に「本」のバッジを付ける。
  - 論文の画面の書誌タブで、本なら ISBN（ハイフンなしの 13 桁）と出版社を表示し、出版社を編集できる。
  - ja / en の辞書を用意する。
- [x] R11: `.env.example` と README に、有効にすると何を誰に送るか（ボタンを押した ISBN を openlibrary.org に。メールアドレス等は送らない）を書く。

## スコープ外
- EPUB・本の章・学位論文・Web ページのスナップショット（ロードマップの残り）。`item_type` の値を足す形で後から入れる
- Open Library 以外の取得元（日本の本は Open Library の収録が少ないので、国立国会図書館サーチ〔キー不要〕が次の候補。Google Books は利用条件と割り当てがあるので選ばない）
- 書誌ファイルの取り込み（BibTeX の `@book`・RIS の `BOOK`）で本として登録すること。今までどおり論文として取り込む
- 論文と本の相互変換、ISBN の変更、ISBN のない本の登録
- `/papers/light` の `item_type` での絞り込み、保存した検索・自動エクスポートでの種類の条件
- 表紙画像、ページ数、版、MCP のツール、ブラウザ拡張
- 取得結果のキャッシュ（ボタンを押したときだけ、1 回 1 リクエストなので要らない）

## 受け入れ基準
- backend の pytest が全件通る。`tests/test_books.py`（HTTP はすべて `httpx.MockTransport`、実ネットワークなし）で次を確認する。
  - ISBN の正規化: ハイフン付き ISBN-13・ISBN-10（`X` 含む）→ ISBN-13、検査数字の誤り・桁違い → 無効。
  - 既定で無効（`Settings` の既定値）。無効なら lookup が 404、status が `problem` に `BOOK_LOOKUP_ENABLED` を返し、どちらも外へ通信しない。
  - 有効なら、ISBN-13 と ISBN-10 の両方のキーで問い合わせ、`found` の対応（サブタイトル、著者の分け方、CJK の著者、出版社、年）。`{}` → `not_found`、5xx・不正な JSON → `failed`/`lookup_failed`、別のホストへのリダイレクト → `failed`/`blocked`、無効な ISBN → 422。User-Agent に `mailto` を付けない。
  - `POST /books` が外へ通信せずに本を作る（`item_type=book`、`identifier` は ISBN-13、`publisher`、`@book` の BibTeX）。同じ ISBN（ISBN-10 で送っても）は 409、ゴミ箱にあれば 409 `paper_in_trash`、viewer・別のワークスペースは 404、`read:papers` だけの PAT は 403。
  - 本が `/papers/light` に `item_type: "book"` で出て、ハイフン付きの ISBN の `q` で見つかる。タグ・コレクション・ノートが付けられ、`PATCH` で出版社を変えると BibTeX が変わる。
  - エクスポートの BibTeX / RIS / CSL JSON が本の形になる。
- `tests/test_migration.py` がモデルとマイグレーションの差分を出さない。
- `docs/api/openapi.json` を作り直す（追加だけで破壊的な変更はない）。
- frontend の lint / typecheck / build が通る。

## 決めたこと
- **取得元は Open Library**。キーも登録も要らず（Internet Archive の運営、データは CC0）、1 回の GET（`jscmd=data`）でタイトル・著者名・出版社・出版日がそろう（`/isbn/{isbn}.json` は著者がキーだけで、著者ごとに追加の問い合わせとリダイレクトが要る）。Google Books はキーなしでも使えるが割り当てと利用条件（表示の要件）があり、国立国会図書館サーチは日本の本に強いが XML で、まずは 1 か所に絞る。
- **失敗時の挙動**: 取得の失敗は登録の失敗にしない。lookup は 200 + `outcome` で `not_found` / `failed` を返し、画面はフォームを空のまま（入力済みの値は消さない）にして手入力を促す。登録（`POST /books`）は外へ通信しないので Open Library の状態に左右されない。再試行は自動ではしない（利用者がもう一度押す）。
- **取得と登録を分ける**。`metadata-only` は登録時に外へ問い合わせるが、本は「既定で外へ問い合わせない」を守るため、問い合わせはボタンの lookup だけにし、登録は利用者が確かめた値を送る。結果として取得が無効でも、取得が失敗しても、手入力で登録できる。
- 既定で無効にするのは OA の取得と同じ理由（外への通信は管理者の同意を取ってから）。有効でも、ボタンを押した ISBN についてだけ問い合わせる。Open Library はメールアドレスを求めないので、設定は 1 つだけ。
- 本は `papers` の行として持つ（別のテーブルにしない）。タグ・コレクション・ノート・注釈・ゴミ箱・エクスポート・権限がすべて `papers` に付いているので、別にすると全部を二重に持つことになる。種類は `item_type` で持ち、`identifier_type=isbn` とは分ける（後で ISBN のない本や章を足せるように）。
- `publisher` は列を足す。`venue`（雑誌名・会議名）に入れると CSL・BibTeX・RIS で雑誌として出てしまうため。
- `item_type` の enum の名前は `item_type`（`identifier_type`・`paper_status` と同じく単数形）。
