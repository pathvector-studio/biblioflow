# 改名の告知文（下書き）: BiblioFlow → Biblitide（屋号 Storydrift）

> 状態: **下書き（投稿していない）**。文面の最終確認と投稿は保守者が行う。エージェントは投稿・外部への連絡をしない（`specs/agent-workflow.md`、`specs/rename-channels.md` §6）。
> 前提: 2026-12-31 時点で終わっているのは段階 1（文書の製品名と GitHub の org の URL。`specs/rename-biblitide.md`）と、保守者による GitHub のリポジトリ名の変更（`storydrift/biblitide`、段階 7 の前半）だけ。リポジトリ内の URL はまだ `storydrift/biblioflow` のまま（GitHub が転送する）。コマンド・ディレクトリ・コンテナ名・環境変数・`biblioflow-mcp`・ブラウザ拡張の名前・サイトのアドレスは旧名のまま。下書きはこの状態に合わせてあり、後の段階が終わってから投稿するなら「投稿前に確かめること」に従って直す。
> 価格・販売条件には触れない。`<…>` は仮置きで、投稿の直前に実際の値に差し替える。

## 0. 投稿前に確かめること

- [ ] 名前の由来（4.3）の言い回しが保守者の意図どおりか。下書きはエージェントの案なので、書き直してよい。
- [ ] 改名の理由（4.2）に、先行の名前の持ち主を特定できる情報（製品名の URL・会社名）を載せるか。下書きでは載せていない。
- [ ] `<ブログ URL>` を実際の URL に差し替えた。
- [ ] サイトのアドレスが変わっていたら、`https://biblioflow.pathvector.dev` の記述と「サイトは今のまま」の行を直した（`specs/rename-biblitide.md` Q1）。
- [ ] `biblitide-mcp` を PyPI に公開済みなら、MCP の行を「`uvx biblitide-mcp`（旧 `biblioflow-mcp`）」に変えた（`specs/rename-channels.md` §2）。未公開なら今のまま。
- [ ] ブラウザ拡張がストアで公開済みか・名前が変わったかに合わせて、4.5 の拡張の行を直した。
- [ ] X の文字数: 日本語は全角 140 字相当（半角 280）、URL は 1 本 23（半角換算）。投稿画面の残り文字数で確かめる。
- [ ] 公式アカウント `@storydrift_dev` のプロフィール（名前・説明・リンク）を先に整えた。

---

## 1. X 個人アカウント（日本語、短く）

> 個人の X は下書きまで（`specs/release-graph.md` の Personal X draft-only）。

```text
作っている自己ホスト型の論文管理ツール BiblioFlow を「Biblitide」に改名しました。屋号は Storydrift です。

同じ名前が先に使われていたためで、中身は変わりません。データも設定もそのまま使えます。

経緯と名前の由来はブログに書きました。
<ブログ URL>
```

さらに短い版（引用 RT や返信用）:

```text
BiblioFlow は Biblitide になりました（屋号 Storydrift）。中身とデータはそのままです。
<ブログ URL>
```

---

## 2. X 公式 `@storydrift_dev`（日本語）

```text
BiblioFlow は「Biblitide」に名前を変えました。開発元の屋号は Storydrift です。

同じ名前が先に使われていたための改名で、中身・MIT ライセンスは同じ。今のインストールは何もしなくても動きます。

GitHub: https://github.com/storydrift/biblitide（旧 URL は転送）
経緯: <ブログ URL>
```

スレッドの 2 投稿目（任意）:

```text
今回変わったのは名前と GitHub の組織名・リポジトリ名だけです。

コマンド、~/biblioflow、コンテナ名、環境変数、MCP の biblioflow-mcp、ブラウザ拡張、サイトのアドレスは当面そのまま。旧名から移すときは、旧名も動き続けるようにしてから段階的に進めます。
```

## 3. X 公式 `@storydrift_dev`（English）

```text
BiblioFlow is now Biblitide, made by Storydrift.

We renamed because another project was already using the name. Same self-hosted paper manager, same MIT license, and existing installs keep working with no changes.

GitHub: https://github.com/storydrift/biblitide (old links redirect)
Why: <blog URL>
```

Second post in the thread (optional):

```text
Only the name and the GitHub organization and repository names have changed so far.

Commands, ~/biblioflow, container names, environment variables, the biblioflow-mcp package, the browser extension and the website address stay the same for now. Later renames will keep the old names working first.
```

---

## 4. はてなブログ（日本語）

タイトル案: `BiblioFlow は Biblitide になりました`

```markdown
自己ホスト型の論文管理・AI 読解支援ツール **BiblioFlow** は、今日から **Biblitide**（ビブリタイド）という名前になります。開発・配布の屋号は **Storydrift**（ストーリードリフト）です。

使っている方は、何もしなくてもこれまでどおり動きます。この記事では、改名の理由、名前の由来、旧 URL の扱い、変わらないことをまとめます。

## なぜ名前を変えたか

「BiblioFlow」という名前が、ほかのソフトウェア・サービスで先に使われていることがわかりました。同じ分野で同じ名前が並ぶと、検索したときや紹介されたときにどちらのことか分からなくなりますし、先に使っている方にも迷惑がかかります。利用者がまだ多くない今のうちに変えることにしました。

## 名前の由来

**Biblitide** は *biblio*（書物・文献）と *tide*（潮）を合わせた名前です。論文は読みたいときに一度に寄せてきて、読み終えると引いていき、またあとで別の論文と一緒に戻ってきます。そういう満ち引きを受け止めて、手元に残しておける場所でありたい、という意味を込めました。旧名の *flow*（流れ）からも、水の流れのイメージを引き継いでいます。

**Storydrift** は *story*（物語）と *drift*（漂流・流れに乗って進むこと）から付けました。最初から筋書きを決めるより、使う人の声や読んだものに流されながら、少しずつ形になっていくものを作りたい、という屋号です。

## 旧 URL はどうなるか

- **GitHub**: 組織名を `pathvector-studio` から `storydrift` に、リポジトリ名を `biblioflow` から `biblitide` に変えました。リポジトリは https://github.com/storydrift/biblitide です。旧 URL（`github.com/pathvector-studio/biblioflow/...`、`github.com/storydrift/biblioflow/...`）は GitHub が新しい URL に転送するので、ブックマーク・リンク・`git clone` 済みのチェックアウト（`git pull` やアップデート）はそのまま使えます。気になる方は `git remote set-url origin https://github.com/storydrift/biblitide.git` で書き換えられます。
- **サイト**: https://biblioflow.pathvector.dev は今のまま使えます。インストーラ（`curl -sSL https://biblioflow.pathvector.dev/install.sh | bash`）も同じです。新しいアドレスに移すときは、旧アドレスからの転送を先に用意してからにします。
- **更新の通知**: v0.5.2 以前で更新の通知（`UPDATE_CHECK=true`）を有効にしている場合、新しい版があることは表示されますが、リリースのページへのリンクが出なくなります。リリースは https://github.com/storydrift/biblitide/releases にあります。<!-- 投稿前に確かめる: 新しい版でリンクが出るようになったら「次の版に上げると、リンクも出るようになります。」を足す。リポジトリ名の変更で、update_check.py の接頭辞（storydrift/biblioflow）とも一致しなくなっている -->


## 変わらないこと

- **中身**: Docker Compose で自分のマシンに置く論文管理、ブラウザだけで完結する PDF の閲覧・注釈、ライブラリ全体の検索、ページに飛べる引用つきの AI チャット。
- **ライセンス**: MIT のままです。
- **データ**: 論文の PDF（`{年}/{識別子}_{タイトル}.pdf` の実ファイル）、注釈、ノート、ワークスペース、アカウント、API トークン（PAT）は、そのまま使えます。
- **今のインストール**: コマンド、インストール先の `~/biblioflow`、コンテナ名（`biblioflow-*`）、環境変数（`BIBLIOFLOW_*` など）、`.env` は変わりません。更新も今までどおりです。
- **MCP サーバー**: PyPI の `biblioflow-mcp` と、MCP クライアントの設定（`BIBLIOFLOW_URL` / `BIBLIOFLOW_TOKEN`）はそのまま使えます。
- **ブラウザ拡張**: 今のところ名前（BiblioFlow Clipper）も設定もそのままです。
- **webhook とプラグイン**: 署名のヘッダー（`X-BiblioFlow-*`）など、受け手が検証している名前は変えていません。

## これからのこと

画面の表示名、ブラウザ拡張、MCP のパッケージ名、環境変数などは、段階を分けて新しい名前に移していきます。どの段階でも、**旧名も同じように動く状態を先に作ってから**移します。旧名を受け付けなくするときは、前もってリリースノート（CHANGELOG）でお知らせします。

予定の詳細は GitHub の https://github.com/storydrift/biblitide/blob/main/specs/rename-biblitide.md にあります。

質問や困ったことがあれば、GitHub Discussions（https://github.com/storydrift/biblitide/discussions）でどうぞ。新しい名前でも、引き続きよろしくお願いします。
```

### 投稿の前に直すところ（ブログ）

- 後の段階（画面の表示名・拡張・`biblitide-mcp`・サイトの新アドレス）が終わってから投稿するなら、「変わらないこと」「旧 URL はどうなるか」の該当する行を `specs/rename-channels.md` §6.3 の「変わること」の書き方に移す。
- 読みがな（ビブリタイド・ストーリードリフト）を公式の読みとして出してよいか確かめる。
- 連絡先のメール（`info@storydrift.dev`）が受信できるようになっていれば、最後の段落に足す（`specs/rename-channels.md` §5）。
