# デモ環境セットアップ・実演手順書（JANOG 等向け）

> 目的: v1.0 基準 5-3（「保守者以外の利用者 3 人」）の前倒しとして、JANOG 等の勉強会・ブース・LT で初めての人に見せられる BiblioFlow デモ環境を数分で用意し、実演後にきれいに片付けるための手順書。
>
> **データ方針**: 投入するデータは `scripts/demo-seed.py` が生成する **100% 合成データ**（架空の著者・タイトル・学会名・ISBN `9780000000019`・最小構成の合成 PDF）のみ。実在の論文・個人情報・外部 API 呼び出しは一切使わない。

---

## 1. 所要時間の目安

| フェーズ | 所要時間 | 備考 |
|---|---|---|
| 一時インスタンス起動 | 1〜4 分 | イメージキャッシュ済みなら約 1 分、初回ビルド込みで 3〜4 分 |
| ユーザー作成・シード投入 | 15〜30 秒 | 合成 PDF 4 本のテキスト索引（worker）完了待ちを含む |
| デモ実演 | 5〜8 分 | 下記 4 章の順番で見せる（MCP 省略時は 4〜5 分） |
| 片付け | 30 秒 | コンテナ・ボリューム・一時ディレクトリ・一時 PAT を完全削除 |

---

## 2. 前提と安全上のルール

- 必要ツール: Docker（Compose v2）、`git`、`python3`（3.9 以上、標準ライブラリのみ・追加依存なし）、`curl`、`openssl`。
- **本番・開発インスタンスに触れない**: 必ず別のディレクトリと別の `BF_INSTANCE` / `COMPOSE_PROJECT_NAME` / `FRONTEND_PORT`（例: `biblioflow-demo` / `3195`）を使う。
- **秘密を画面やコマンド履歴に残さない**: パスワードは環境変数経由で渡し、MCP 用 PAT は `--pat-out` で `0600` ファイルに書き出す（標準出力には出さない）。
- **外部通信不要**: 既定（`EMBEDDING_PROVIDER=none`, `LLM_PROVIDER=none`）のまま起動でき、会場 Wi-Fi が不安定でもオフラインで完結する。

---

## 3. 一時インスタンスの起動とシード（手順）

### 3.1 一時ディレクトリの準備と起動

リポジトリのチェックアウト（`$REPO`）からローカル clone し、`BF_INSTANCE` とポートを分けた `.env` を作成して起動する。

```bash
REPO="$(pwd)"
DEMO_DIR="/tmp/biblioflow-demo"
DEMO_PORT="3195"
DEMO_INSTANCE="biblioflow-demo"

rm -rf "$DEMO_DIR"
git clone -q "$REPO" "$DEMO_DIR"
cd "$DEMO_DIR"

cp .env.example .env
# 必須シークレットをランダム生成して .env に設定
PG_PASS="$(openssl rand -hex 24)"
RD_PASS="$(openssl rand -hex 24)"
JWT_SEC="$(openssl rand -hex 32)"

python3 - "$DEMO_DIR/.env" "$PG_PASS" "$RD_PASS" "$JWT_SEC" "$DEMO_INSTANCE" "$DEMO_PORT" <<'PY'
import pathlib, re, sys

env_path, pg, rd, jwt, inst, port = sys.argv[1:7]
text = pathlib.Path(env_path).read_text(encoding="utf-8")
updates = {
    "POSTGRES_PASSWORD": pg,
    "REDIS_PASSWORD": rd,
    "JWT_SECRET": jwt,
    "BIND_ADDRESS": "127.0.0.1",
    "FRONTEND_PORT": port,
    "CORS_ALLOWED_ORIGINS": f"http://localhost:{port},http://127.0.0.1:{port}",
    "EMBEDDING_PROVIDER": "none",
    "LLM_PROVIDER": "none",
}
for k, v in updates.items():
    if re.search(rf"^{k}=", text, re.M):
        text = re.sub(rf"^{k}=.*$", f"{k}={v}", text, flags=re.M)
    else:
        text += f"\n{k}={v}\n"
text += f"\nBF_INSTANCE={inst}\nCOMPOSE_PROJECT_NAME={inst}\n"
pathlib.Path(env_path).write_text(text, encoding="utf-8")
PY
chmod 600 "$DEMO_DIR/.env"

docker compose up -d --build --wait
curl -fsS "http://127.0.0.1:${DEMO_PORT}/api/v1/readyz"
```

> 確認ポイント: `docker compose ps` で `db` / `redis` / `api` / `worker` / `frontend` / `gateway` がすべて `healthy` であり、`readyz` が 200 を返すこと。

### 3.2 デモ用ユーザー作成と合成データのシード

```bash
export BF_DEMO_PASSWORD="$(openssl rand -hex 16)"

# 1. デモ用管理者ユーザーを作成（パスワードは環境変数経由）
docker compose exec -T -e BF_PASSWORD="$BF_DEMO_PASSWORD" biblioflow-api \
  python -m app.cli create-user --email demo@example.com --display-name "Demo Operator" --admin

# 2. 合成データを投入（冪等・再実行しても重複しない）
python3 scripts/demo-seed.py \
  --url "http://127.0.0.1:${DEMO_PORT}" \
  --email demo@example.com \
  --pat-out "$DEMO_DIR/demo-mcp.env"
```

投入される合成データ（共有ワークスペース `JANOG Demo Lab`）:
- 階層コレクション 4 件: `Routing & BGP`（配下に `RPKI & Security`）、`Data Center Fabrics`、`Operations & Telemetry`
- アイテム 6 件（すべて架空の著者・学会名・内容）:
  - 合成 PDF あり論文 3 件（`read` / `reading` / `unread`）＋ 学位論文（`@phdthesis`, `read`）1 件
  - PDF なし Wishlist 書籍章（`@incollection`, `wishlist`）1 件
  - ISBN 登録書籍（`@book`, ISBN `9780000000019`, `reading`）1 件
- PDF 注釈 4 件（ハイライト 2・下線 1・エリア 1）、Markdown ノート、関連文献リンク 3 組、保存した検索 3 件（`BGP & RPKI`, `Reading Queue`, `2025 Papers`）
- 読み取り専用 PAT（`read:papers`, 7 日有効）を `$DEMO_DIR/demo-mcp.env`（mode `0600`）に保存

ブラウザで `http://localhost:3195` を開き、`demo@example.com` でログインして事前確認する。
（再実行の冪等性確認が必要な場合は `scripts/demo-seed.py` をもう一度実行し、`+0 created` になることを確認できる。）

---

## 4. デモで見せる順番（5〜8 分）

実在する機能だけを、初見の人に価値が伝わりやすい順番で見せる。

1. **ライブラリ一覧・整理機能（1 分）**
   - ヘッダーからワークスペース `JANOG Demo Lab` を開く。
   - 論文・学位論文（`Thesis`）・章（`Chapter`）・書籍（`Book`）・Wishlist（PDF なし）が 1 つの画面で管理でき、階層コレクション（`Routing & BGP` → `RPKI & Security`）、タグ、保存した検索（`BGP & RPKI`, `Reading Queue`, `2025 Papers`）で即座に絞り込めることを見せる。
2. **全文検索（1 分）**
   - 検索欄で以下の合成キーワードを検索する（worker により抽出済みの PDF 本文にヒットする）:
     - `bgp-evpn-fabric`（EVPN 収束論文の 1 ページ目）
     - `rpki-rov-fallback`（RPKI ROV 論文の 1 ページ目）
     - `telemetry-ringbuffer`（ストリーミングテレメトリ論文）
     - `anycast-drain-window`（Anycast ドレイン学位論文）
   - 検索結果から該当ページへ直接開けることを見せる。
3. **Web PDF ビューア・注釈・ノート・関連文献（1.5 分）**
   - `Synthetic Study of BGP EVPN Fabric Convergence Under Link Flap` または `Evaluating RPKI Route Origin Validation Fallback in Regional IXPs` を開く。
   - 左ペインの PDF 上にハイライト・下線・エリア注釈が表示されること、右ペインの「注釈」タブから Markdown ノートへ出力できること（「ノートに出力」）、および「関連文献」タブで相互リンクされた論文・書籍へ移動できることを見せる。
4. **透過ファイルストレージとエクスポート／参考文献（1 分）**
   - 端末で `ls -R "$DEMO_DIR/data/library"` を実行し、PDF が `{Year}/{Identifier}_{SlugTitle}.pdf` の平文ファイルとしてそのままホストに置かれていること（Obsidian やバックアップと相性が良い点）を見せる。
   - ライブラリ画面の「エクスポート」から BibTeX 出力や「参考文献（引用スタイル）」の IEEE / APA フォーマット（HTML / テキストコピー）を見せる。
5. **MCP サーバー連携（任意・1.5 分）**
   - `demo-seed.py --pat-out` で作った読み取り専用 PAT（`$DEMO_DIR/demo-mcp.env`）を使い、Claude Code 等の MCP クライアントから `biblioflow-mcp`（`uvx biblioflow-mcp`）経由でライブラリ検索・ページ閲覧・参考文献整形ができることを紹介する。
   - 接続例（秘密は `scripts/with-env.sh` 経由で渡し、コマンドラインに書かない）:
     ```bash
     # 例: HTTP API の軽量一覧を PAT で確認（MCP が内部で叩くのと同じ API）
     scripts/with-env.sh "$DEMO_DIR/demo-mcp.env" -- sh -c \
       'curl -fsS -H "Authorization: Bearer $BIBLIOFLOW_TOKEN" "$BIBLIOFLOW_URL/api/v1/papers/light" | python3 -m json.tool | head -n 30'
     ```
   - 実際の MCP 登録コマンド（README 記載どおり）:
     ```bash
     claude mcp add biblioflow \
       -e BIBLIOFLOW_URL=http://127.0.0.1:3195 \
       -e BIBLIOFLOW_TOKEN=<demo-mcp.env の値> \
       -- uvx biblioflow-mcp
     ```
6. **補足（画面で見せない任意機能の案内・30 秒）**
   - セマンティック検索（ローカル `bge-m3`）や AI チャット・矩形選択解説・翻訳は既定で OFF（外部送信なし）。必要なときだけ `.env` で有効化できることを説明する。
   - ブラウザ拡張（`extension/`）で閲覧中の論文ページからワンクリック保存できることも口頭で紹介する。

---

## 5. 片付け（デモ終了後）

一時インスタンスのコンテナ・ボリューム・合成データ・一時 PAT をすべて削除する。

```bash
cd /tmp/biblioflow-demo
docker compose down -v --remove-orphans
cd /
rm -rf /tmp/biblioflow-demo
unset BF_DEMO_PASSWORD
```

確認: `docker ps --format '{{.Names}}' | grep biblioflow-demo` が空であり、既存の本番・開発コンテナに影響がないこと。

---

## 6. 失敗時の切り分け

| 症状 | 原因の候補 | 対処 |
|---|---|---|
| `docker compose up` でポート競合エラー | `FRONTEND_PORT`（例 `3195`）が別プロセスと重複 | `.env` の `FRONTEND_PORT` と `CORS_ALLOWED_ORIGINS` を別の空きポートに変更して再起動 |
| 既存インスタンスとコンテナ名が衝突 | `BF_INSTANCE` または `COMPOSE_PROJECT_NAME` の未設定 | `.env` に `BF_INSTANCE=biblioflow-demo` と `COMPOSE_PROJECT_NAME=biblioflow-demo` があるか確認 |
| `demo-seed.py` でログインまたは書き込みが `HTTP 403` | `Origin` ヘッダーが `.env` の `CORS_ALLOWED_ORIGINS` に含まれていない | `.env` に `http://localhost:<port>,http://127.0.0.1:<port>` を設定して `api` を再起動するか、`--origin` で一致するオリジンを指定 |
| `demo-seed.py` で `Cannot create workspace ... HTTP 403` | PAT 認証で新規ワークスペース作成を試みた（仕様上、ワークスペース作成はセッション認証限定） | `--email` と `BF_DEMO_PASSWORD` を使うか、既存ワークスペースの UUID を `--workspace-id` で指定 |
| `Timed out waiting for PDF indexing` | `biblioflow-worker` が起動していない・異常終了している | `docker compose logs --tail=100 biblioflow-worker` を確認し、復旧後に `demo-seed.py` を再実行（冪等なので安全） |
| 検索でヒットしない | worker の索引が未完了、または別ワークスペースを選択中 | 画面左上のワークスペース切替で `JANOG Demo Lab` を選択し、`demo-seed.py --wait-index 60` で `4 ready` を確認 |
| MCP クライアントが 401 を返す | `demo-mcp.env` の期限切れ・URL のポート違い | `demo-seed.py --pat-out ...` を再実行して新しい PAT を発行する |
