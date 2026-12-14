# ゴミ箱と復元

## 目的
ロードマップのトラック D「ゴミ箱と復元」（Zotero との機能差、重要度「中」）。今の `DELETE /papers/{id}` はその場で行・注釈・チャンク・（どこからも参照されなければ）PDF を消し、取り消せない。誤って消した論文を戻せるよう、削除をいったんゴミ箱に入れる操作（ソフトデリート）にし、ゴミ箱の一覧・復元・完全削除を用意する。

## 要件
- [x] R1: `papers` に `deleted_at`（timestamptz、NULL＝ゴミ箱にない）と `deleted_by`（users、`ON DELETE SET NULL`）を足す（マイグレーション `0010`）。ゴミ箱の一覧用に `(workspace_id, deleted_at) WHERE deleted_at IS NOT NULL` の部分インデックスを張る。
- [x] R2: `DELETE /api/v1/papers/{id}` はゴミ箱に入れる操作にする（`write:papers`、editor 以上、204 のまま）。行・注釈・タグ・コレクション・チャンク・PDF・会話は**何も消さない**。すでにゴミ箱にある論文は 404。
- [x] R3: ゴミ箱の論文は、ゴミ箱の API 以外からは**存在しないもの**として扱う。
  - `get_paper_for_user` は既定でゴミ箱の論文を 404 にする（詳細・チャンク・ファイル・PATCH・ノート追記・注釈・チャット・Vision 解説・OA 取得・検索の `paper_id`・統合がまとめて 404 になる）。注釈 ID からたどる経路（`_owned_annotation`）も同じ。
  - 一覧（`/papers/light`）・エクスポート・自動エクスポート・参考文献リスト（`paper_filter` / `auto_export._where`）、検索（キーワード・部分一致・ベクトルの 3 つの候補すべて）と `/search/status` の件数、重複の候補、タグ・コレクションの件数から除く。
  - worker の埋め直しの cron（`backfill_embeddings`）はゴミ箱の論文に `embed_paper` を積まない（復元すれば次の周回で拾う）。
- [x] R4: 識別子（`identifier`）と citekey はゴミ箱の論文が持ったままにする（一意制約はそのまま）。同じワークスペースに同じ識別子の論文を足そうとしたときは、ゴミ箱の論文を黙って使わず **409 `detail: "paper_in_trash"`**（`paper_id` つき）を返す（upload・metadata-only・Watch Folder・ブラウザ拡張。Watch Folder は従来どおり `_rejected/` に移す）。`upload` の `paper_id` にゴミ箱の論文を指定したら 404。書誌ファイルの取り込みで DOI・arXiv ID・識別子がゴミ箱の論文に一致した項目は、`unreadable`（理由 `in trash`）にして触らない。
- [x] R5: `GET /api/v1/papers/trash?workspace_id=&limit=&offset=`（`read:papers`、viewer 以上、`workspace_id` を省くと personal、権限がなければ 404）。消した新しい順に、`PaperLight` の欄に `deleted_at` と `deleted_by_name`（表示名。ユーザーが消えていれば null）を足して返す。総数は `X-Total-Count`。
- [x] R6: `POST /api/v1/papers/{id}/restore`（`write:papers`、editor 以上）。ゴミ箱にない・見えない・権限が足りなければ 404。`deleted_at` / `deleted_by` を消して `PaperDetail` を返す。識別子と citekey はゴミ箱でも予約されているので、復元が衝突することはない。
- [x] R7: `DELETE /api/v1/papers/{id}/permanent`（`write:papers`、editor 以上）で完全に削除する。**ゴミ箱にある論文だけ**が対象で、それ以外は 404（いきなりの完全削除はできない）。今までの削除と同じく行を消し（注釈・タグ・コレクション・チャンクは `ON DELETE CASCADE`）、PDF はほかのどの論文（ゴミ箱の論文を含む）からも参照されなくなったときだけ、コミットの後に消す。
- [x] R8: `DELETE /api/v1/papers/trash?workspace_id=`（`write:papers`、editor 以上）でゴミ箱を空にする。1 トランザクションで消し、消した件数を `{"deleted": n}` で返す。PDF の扱いは R7 と同じ。ゴミ箱の操作はどれも `biblioflow.trash` のロガーに ID だけを記録する。
- [x] R9: 重複の統合（`POST /papers/merge`）は今までどおり duplicate を**完全に**削除する（中身は primary に移っているため、ゴミ箱には入れない）。ファイルを消すかどうかの判定はゴミ箱の論文の参照も数える（今の実装のまま）。
- [x] R10: ライブラリ画面に「ゴミ箱」タブを足す。消した日時・消した人・タイトル・著者を並べ、editor 以上には「復元」「完全に削除」と「ゴミ箱を空にする」を出す。完全削除と空にするは確認ダイアログで「元に戻せない」ことと対象（タイトル / 件数）を示してから実行する。一覧の削除の確認文は「ゴミ箱に移動します（あとで復元できます）」に変え、成功の通知に「元に戻す」（復元 API）を付ける。ja / en の辞書を用意する。

## スコープ外
- 一定期間後に自動で完全削除する定期処理（ゴミ箱は利用者が空にするまで残る）
- 複数選択でのまとめてゴミ箱へ・まとめて復元
- ゴミ箱の論文の詳細画面（開くと 404。復元してから開く）
- MCP のツール（MCP は API を通すので、ゴミ箱の論文は自動的に見えなくなる）
- ワークスペースの削除（論文はワークスペースと一緒に `CASCADE` で消える。今までどおり）

## 受け入れ基準
- backend の pytest が全件通る。`tests/test_trash.py` で次を確認する。
  - 削除で一覧・詳細・ファイル・検索・エクスポート・重複候補・タグ / コレクションの件数から消え、注釈・PDF・チャンクは残る。2 回目の削除は 404。
  - ゴミ箱の一覧に `deleted_at` と消した人が出る。別のワークスペースの論文は出ない。viewer は見られるが復元・完全削除・空にするは 404。
  - 復元で元に戻り（タグ・注釈・PDF つき）、ゴミ箱にない論文の復元・完全削除は 404。
  - 完全削除で行とファイルが消える。別の論文（ゴミ箱の論文を含む）が同じファイルを参照していれば消さない。空にするは自分のワークスペースのゴミ箱だけを消す。
  - ゴミ箱の論文と同じ識別子の metadata-only / upload は 409 `paper_in_trash`。取り込みで一致した項目は `unreadable`。
  - `read:papers` だけの PAT は復元・完全削除で 403。
- `tests/test_migration.py` がモデルとマイグレーションの差分を出さない。
- `docs/api/openapi.json` を作り直す（エンドポイントと応答の追加だけ。`DELETE /papers/{id}` の形は変えない）。
- frontend の lint / typecheck / build が通る。

## 決めたこと
- ソフトデリートは別テーブルに移さず、`papers` の列で表す（外部キーでつながる注釈・チャンク・会話をそのまま残せるため）。
- 除外は `get_paper_for_user`（既定 `include_trashed=False`）と一覧の WHERE で行う。ゴミ箱の API だけが `include_trashed=True` を使う。
- ゴミ箱の論文と識別子がぶつかったら、自動で復元せず 409 で知らせる。誤って消した論文が別の取り込みで黙って戻る、または黙って別の行になる、のどちらも避けるため。
- 完全削除はゴミ箱を経由したものだけにする（1 回の誤操作で消えないように）。権限は今の削除と同じ editor 以上。
- 統合は「中身を移した後の空の行」を消すだけなので、ゴミ箱を通さない。
