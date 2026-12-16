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

## 未決: duplicate の Web スナップショット・EPUB 添付（2026-12-16 記録、判断はメンテナ）
統合のあとに残る添付ファイルの扱いを決めるための材料。**まだ何も決めておらず、挙動も変えていない**。#189 のテストを足す中で見つかった。

### 今の挙動（2026-12-16 の main で確認）
- 添付は DB の行を持たず、ファイルだけで管理する。Web スナップショットは `LIBRARY_ROOT/snapshots/{paper_id}/{snapshot_id}.html` と `.meta.json`（`app/services/snapshots.py`）、EPUB は `LIBRARY_ROOT/epubs/{paper_id}/{epub_id}.epub` と `.meta.json`（`app/services/epubs.py`）。`.meta.json` に `paper_id` は入っていない（`id`・URL やファイル名・sha256 など）。添付の ID は `uuid4`。1 論文あたりの上限はどちらも 20 件（`MAX_SNAPSHOTS_PER_PAPER` / `MAX_EPUBS_PER_PAPER`、作成時に `list_*` の件数で判定）。
- `services/duplicates.merge_papers` は PDF・チャンク・注釈・タグ・コレクション・関連文献・ノート・書誌・会話を移して duplicate の行を消す。`api/v1/duplicates.merge_papers` はコミット後に、参照されなくなった duplicate の PDF だけを消す。**`snapshots/{duplicate_id}/` と `epubs/{duplicate_id}/` は移しも消しもしない。**
- 完全削除（`api/v1/papers._purge`、`/permanent` とゴミ箱を空にする）は、コミット後に `snapshots.purge_for_paper` / `epubs.purge_for_paper` でディレクトリごと消す。統合はこの経路を通らない。
- そのため統合後、duplicate の添付は API から届かなくなる（`/papers/{duplicate_id}/…` は論文が無いので 404、primary の一覧にも出ない）が、ディスクには残る。画面の確認ダイアログ（`frontend/lib/i18n/*.ts` の `confirmBody`）は移すものにも捨てるものにも添付を挙げていない。`specs/epub.md`・`specs/web-snapshot.md` のスコープ外に「重複統合時の自動移動」とある。
- バックアップ: `scripts/backup.sh` は `.incoming/` 以外の `data/library/` を丸ごとコピーするので、孤児になった添付もバックアップに入り続け、`MANIFEST` の `epub_files` / `snapshot_files` にも数えられる。`scripts/restore.sh --check` はファイルの対（本体と `.meta.json`）と件数を見るだけで、DB の論文との対応は見ないため、孤児を検出しない。`--yes` で戻しても孤児のまま。
- 統合の取り消しはスコープ外（バックアップから戻す）なので、今はディスクに残っていることが、利用者が手で取り出せる唯一の経路になっている。

### 選択肢
| 案 | 内容 | 利点 | 欠点・データ損失のリスク |
|---|---|---|---|
| A. primary へ移す | コミット後に `{duplicate_id}/` の各ファイルを `{primary_id}/` へ `os.replace`（どちらも `resolve_in_library` を通す）。ID は uuid4 なので衝突は実質ない。`.meta.json` の書き換えは不要 | 利用者のデータを失わない。PDF・注釈・会話を移すほかの項目と揃う。ダイアログの「移す」の一覧に足すだけで説明が一貫する | primary の件数が 20 件を超えうる（一覧は全件出るが、新規の追加は 409。移す前に打ち切るか、超過を許すかを決める必要がある）。DB のコミット後のファイル操作なので途中で失敗すると一部だけ移る（行は戻せない。残りは孤児のまま。失敗しても統合自体は成功扱いにするかを決める）。同じ内容（sha256 が同じ）の添付が二重になる |
| B. 統合時に消す | コミット後に `purge_for_paper(duplicate_id)` を呼ぶ（`_purge` と同じ）。確認ダイアログに「添付は削除される」と明記する | 実装が最小で、孤児が増えない。完全削除と同じ扱いで単純 | 利用者が気づかずに添付を失う（統合は取り消せない）。今までは少なくともディスクに残っていたので、今の挙動より**データ損失の方向に変わる**。ダイアログの文言が増える |
| C. 移さず、孤児を検出して管理者が片付ける | 統合は今のまま。`snapshots/`・`epubs/` の下で、DB に論文が無い `{paper_id}` ディレクトリを数える（例: `restore.sh --check` か別の管理スクリプトで報告、または管理 API）。消す・取り出すは管理者の手作業 | 自動では何も消えない。統合以外の原因（完全削除のファイル削除の失敗など）で残ったものも拾える | 利用者は画面から取り戻せない。管理者の作業が要る。孤児はバックアップを占め続ける。権限の判断（どのワークスペースの物か）はディレクトリ名からは分からず、DB に行が無いので推定できない |
| D. 統合を拒否する | duplicate に添付があれば 409（`pdf_conflict` と同様に、先に添付を消すか明示のフラグを要求） | 黙って失うことも、黙って増えることもない | 利用者の手間が増える。フラグを足すと API の追加（破壊的ではない）と画面の分岐が要る |

A〜D は組み合わせられる（例: A を既定にし、移せなかった分を C で拾う）。

### 移行・後方互換
- どの案も DB のマイグレーションは不要（添付は DB に無い）。API の形も変わらない（D だけ 409 の理由とリクエストの項目が増える。追加なので `api-compat` 上は非破壊だが、`MergeIn` の変更として openapi を作り直す）。
- **すでに統合済みで孤児になっている添付**は、A・B・D を入れても自動では直らない（どの primary に統合されたかの記録が無い。統合はロガーに ID を出すだけで、ログは json-file の 10m × 5 で回る）。直すなら C の検出か、ログが残っている間に管理者が手で移すしかない。リリースノートの Upgrade notes に書くかどうかも決める。
- B を選ぶ場合、今まで残っていたものが消える方向の変更なので、CHANGELOG で利用者に知らせる（`### Changed` か、挙動の変更として扱う）。
- 同じ扱いを完全削除（`_purge`）と揃えるか: 完全削除は今もディレクトリごと消しており、ここは変えない前提。

### 必要なテスト（どの案でも、決まった方の挙動を固定する）
- 統合後に `GET /papers/{primary}/snapshots`・`/epubs` に duplicate の添付が出る（A）／出ない（B・C）こと、`/papers/{duplicate}/…` が 404 であること。
- ディスク: `snapshots/{duplicate_id}/`・`epubs/{duplicate_id}/` が無くなる（A・B）こと。primary 側の既存の添付が消えないこと。
- 件数の上限: primary 15 件 + duplicate 10 件のときの挙動（A）。
- 統合が 409（`pdf_conflict`）・422・404 で失敗したときは、ファイルに一切触れないこと（ファイル操作はコミットの後だけ）。
- 別のワークスペースの論文の添付に触れないこと（統合は同じワークスペースどうしだけだが、パスは `paper_id` だけで決まるため）。
- C を選ぶ場合は、`restore.sh --check`（または管理スクリプト）が孤児の件数を報告し、DB に論文があるディレクトリを孤児と数えないこと。`upgrade-test.sh` と CI の compose ジョブの往復が通ること。
- 今の孤児化を「正しい挙動」として固定するテストは足さない（決めたあとで消すことになるため）。

### 推奨（参考。決定ではない）
**A（primary へ移す）を既定にし、上限は超過を許して新規の追加だけ 409 にする**のが、ほかの項目の扱いと揃い、利用者のデータを失わないので筋がよいと考える。根拠: 統合の目的は「duplicate の関連データを primary に移す」ことで（目的の節）、添付だけが例外になる理由は実装の都合（添付が DB の外にあること）しかない。B は取り消せない操作でデータを失う方向の変更で、C は利用者が画面から取り戻せない。すでに孤児になっている分は、A とは別に C の検出（`restore.sh --check` の報告など）で拾うかどうかを決める。いずれも、ユーザーのデータの扱いなのでメンテナの決裁を待つ。
