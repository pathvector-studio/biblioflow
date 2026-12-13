# 重複の検出と統合

## 目的
ロードマップのトラック D「重複の検出と統合」（Zotero との機能差、重要度「中」）。取り込みは同じワークスペースの同じ `identifier` を 1 件にまとめるが、次の経路で同じ論文が 2 件になる。
- arXiv 版（`identifier` が arXiv ID）と出版版（`identifier` が DOI）を別々に登録し、後から両方に同じ DOI / arXiv ID が入る。
- BibTeX / RIS の取り込みで DOI のない項目が `BF-` 識別子になり、別の経路で入れた同じ論文と重なる。
- 同じ PDF をタイトルの違う wishlist に紐付ける、手入力のタイトルだけの登録など。

重複を候補として見せ、利用者が選んだ 1 件（primary）に、もう 1 件（duplicate）の関連データを移してから duplicate を消せるようにする。**自動では統合しない**。

## 要件
- [x] R1: `GET /api/v1/papers/duplicates?workspace_id=` で、1 つのワークスペースの中の重複候補を**グループ**で返す（`workspace_id` を省くと personal。`read:papers`、viewer 以上、権限がなければ 404）。グループは次の一致を辺にした連結成分で、各グループに一致の理由（`reasons`）を付ける。
  - `doi`: 正規化した DOI が同じ（小文字、`https://doi.org/`・`doi:` などの接頭辞と末尾の句読点を外す。`10.48550/arXiv.<id>` は arXiv ID として扱う）。
  - `arxiv`: 正規化した arXiv ID が同じ（版 `vN` を外し、小文字）。
  - `file`: PDF の SHA-256 が同じ。
  - `title_year`: 正規化したタイトル（NFKC、casefold、英数字以外を空白に、空白を 1 つに）と発行年が同じ。年は**両方にあって等しいとき**だけ。タイトルは 4 語以上か 20 文字以上のときだけ（「Introduction」のような短いタイトルを拾わない）。
- [x] R2: 候補の各論文には、統合先を選ぶための情報を付ける: `id`・`identifier`・`citekey`・`title`・`authors`・`year`・`venue`・`doi`・`arxiv_id`・`status`・`has_pdf`・`file_sha256`・`page_count`・`tags`・`annotation_count`・`notes_length`・`created_at`。グループは最大 200 件（超えたら `truncated: true`）。グループ内は古い順。
- [x] R3: `POST /api/v1/papers/merge {primary_id, duplicate_id, discard_duplicate_pdf?}` で統合する（`write:papers`、両方の論文に editor 以上。どちらかが見えない・権限が足りなければ 404）。`primary_id` と `duplicate_id` は**どちらも必須**。同じ ID は 422、別のワークスペースの論文どうしは 422（両方とも見える場合だけ。見えなければ 404 で、存在は漏らさない）。
- [x] R4: 統合は **1 トランザクション**で行い、2 件の行を ID 順に `FOR UPDATE` でロックする。途中で失敗したら何も変わらない。duplicate から primary へ次を移す。
  - **PDF**: primary に PDF がなく duplicate にあれば、ファイルの参照（パス・SHA-256・サイズ・ページ数・`index_status`）とチャンク（embedding を含む。作り直さない）を primary に移す。両方にあって SHA-256 が同じなら primary のものを残す。SHA-256 が違えば **409**（`detail: "pdf_conflict"`）。`discard_duplicate_pdf: true` のときだけ duplicate の PDF を捨てる。
  - **注釈**: duplicate の注釈は、その座標が primary の PDF でも正しいとき（PDF が移った・SHA-256 が同じ・duplicate に PDF がない）だけ移す。PDF を捨てたときは注釈も捨て、件数を応答に入れる。
  - **タグ・コレクション**: 和集合。
  - **ノート**: 両方にあれば primary の後に区切り（`---`）を挟んで足す（duplicate のノートが primary にすでに含まれていれば足さない）。上限（50 万文字）を超えるなら 422。
  - **読書状態**: `read` > `reading` > `unread` > `wishlist` の順で進んでいる方。
  - **書誌**: primary の空の欄（`doi`・`arxiv_id`・`year`・`venue`・`abstract`・`authors`）だけを duplicate の値で埋める。埋めたら BibTeX を作り直す。`identifier`・`citekey`・タイトル・ファイル名は変えない。
  - **チャット**: duplicate に紐付いた会話を primary に付け替え、メッセージの引用（`citations[].paper_id`）も primary に書き換える。PDF を捨てたときの引用の `chunk_id` は残る（開くとページへの移動だけになる）。
- [x] R5: duplicate を消す。PDF を移さなかった場合、duplicate のチャンクと embedding は `ON DELETE CASCADE` で消える。duplicate のファイルは、ほかのどの論文からも参照されなくなったときだけ、コミットの後に消す（`DELETE /papers/{id}` と同じ）。
- [x] R6: 応答は統合後の primary（`PaperDetail`）と、何をしたか（`pdf`: `none` | `kept_primary` | `moved_from_duplicate` | `discarded_duplicate`、移した・捨てた注釈の件数、付け替えた会話の件数）。統合は `biblioflow.duplicates` のロガーに ID だけを記録する（タイトルは出さない）。
- [x] R7: 統合のレートリミットは 1 ユーザー 30 回/分（`enforce_rate_limit`）。
- [x] R8: ライブラリ画面に「重複」タブを足す。グループごとに論文と一致の理由を並べ、editor 以上には残す論文をラジオで選んで「統合」を出す。確認ダイアログで、消える論文のタイトルと「元に戻せない」ことを示してから実行する。PDF が食い違うグループでは、確認ダイアログで「統合する論文の PDF と注釈は捨てる」ことを示し、`discard_duplicate_pdf: true` を送る。3 件以上のグループは 1 件ずつ統合する。ja / en の辞書を用意する。

## スコープ外
- 自動の統合、取り込み時の重複の警告
- 「重複ではない」の記録（候補から外す）。タイトルと年での一致を間違いと判断した場合も、候補には出続ける
- ワークスペースをまたぐ重複
- 似たタイトル（あいまい一致）。完全一致（正規化後）だけ
- 統合の取り消し（消した論文はバックアップから戻す）と監査ログのテーブル
- MCP のツール

## 受け入れ基準
- backend の pytest が全件通る。`tests/test_duplicates.py` で次を確認する。
  - DOI（大文字小文字・`https://doi.org/` の違い）、arXiv（版の違い、arXiv の DOI）、SHA-256、タイトル + 年で候補になる。年が違う・短いタイトルは候補にならない。別のワークスペースの論文は混ざらない。
  - 統合でタグ・コレクション・ノート・注釈・読書状態・書誌の空欄・会話と引用が移り、duplicate が消える。
  - PDF を移したときにチャンクが primary に移る。SHA-256 が違えば 409、`discard_duplicate_pdf` でファイルとチャンクと注釈が消える。ほかの論文が参照するファイルは消さない。
  - viewer は 403 ではなく 404、別のワークスペースの論文は 404、両方見えるが別ワークスペースなら 422、同じ ID は 422。`read:papers` だけの PAT は 403。
- `docs/api/openapi.json` を作り直す（追加だけで破壊的な変更はない）。
- frontend の lint / typecheck / build が通る。

## 決めたこと
- マイグレーションは足さない（既存の列だけで判定する）。判定はワークスペースの論文の軽い列だけを読み、Python で正規化して union-find でまとめる（正規化を `identifiers` と揃えるため。ワークスペースあたり数千件を想定）。
- 権限のない論文は、統合でも一覧でも 404（`get_paper_for_user` / `get_workspace_for_user`）。PAT でも `write:papers` があれば統合できる（`DELETE /papers/{id}` と同じ）。
- 2 つの PDF が違うときに既定で拒否するのは、注釈の座標と本文の引用が別の PDF を指すことになるため。
- チャットの引用の書き換えは、会話の持ち主にかかわらず行う（論文の削除と同じくシステムの整合性の処理。読む側の権限は今までどおり）。
