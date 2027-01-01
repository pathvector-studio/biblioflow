# 改名の告知文（下書き）: BiblioFlow → Biblitide（屋号 Storydrift）

> 状態: **下書き（投稿していない）**。文面の最終確認と投稿は保守者が行う。エージェントは投稿・外部への連絡をしない（`specs/agent-workflow.md`、`specs/rename-channels.md` §6）。
> 前提（2027-01-01 時点）: 屋号 Storydrift・製品名 Biblitide。v0.5.3 をリリース済み。GitHub は `storydrift/biblitide`（旧 `pathvector-studio/biblioflow` / `storydrift/biblioflow` は GitHub が転送）。サイトは https://biblitide.storydrift.dev を公開済みで、旧 https://biblioflow.pathvector.dev は 301 で転送。MCP は PyPI の `biblitide-mcp` 0.5.3 を公開済み。Chrome の拡張は審査を通って公開済みで、改名版（Biblitide Clipper）を再提出して審査中。Firefox（AMO）は審査中。BOOTH のショップ名は Storydrift。インストール先の `~/biblioflow`・コンテナ名（`biblioflow-*`）・サーバー側の環境変数・webhook の署名ヘッダーは旧名のまま。
> 価格・販売条件には触れない。`<…>` は仮置きで、投稿の直前に実際の値に差し替える。

## 0. 投稿前に確かめること

- [ ] 名前の由来（4.3）の言い回しが保守者の意図どおりか。下書きはエージェントの案なので、書き直してよい。
- [ ] 改名の理由（4.2）に、先行の名前の持ち主を特定できる情報（製品名の URL・会社名）を載せるか。下書きでは載せていない。
- [ ] `<ブログ URL>` を実際の URL に差し替えた。
- [ ] Chrome の改名版（Biblitide Clipper）の審査が通っていたら、拡張の行の「審査中」を「公開済み」に直した。
- [ ] Firefox（AMO）の審査が通っていたら、拡張の行に Firefox 版の公開を足した。通っていなければ今のまま。
- [ ] 更新の通知のリンク（4.4）: 新しい版で `update_check.py` のリポジトリ名が `storydrift/biblitide` に直っていたら、「次の版に上げると、リンクも出るようになります。」を足した。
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

サイト: https://biblitide.storydrift.dev
経緯: <ブログ URL>
```

スレッドの 2 投稿目（任意）:

```text
新しい名前: サイト biblitide.storydrift.dev、GitHub storydrift/biblitide、MCP は uvx biblitide-mcp（旧 biblioflow-mcp）。旧 URL は転送されます。

~/biblioflow、コンテナ名、サーバーの環境変数は当面そのまま。旧名から移すときは、旧名も動き続けるようにしてから段階的に進めます。
```

## 3. X 公式 `@storydrift_dev`（English）

```text
BiblioFlow is now Biblitide, made by Storydrift.

We renamed because another project was already using the name. Same self-hosted paper manager, same MIT license, and existing installs keep working with no changes.

Site: https://biblitide.storydrift.dev
Why: <blog URL>
```

Second post in the thread (optional):

```text
New names: site biblitide.storydrift.dev, GitHub storydrift/biblitide, MCP server uvx biblitide-mcp (was biblioflow-mcp). Old links redirect.

~/biblioflow, container names and server environment variables stay the same for now. Later renames will keep the old names working first.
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

## 変わったこと・旧 URL はどうなるか

- **サイト**: 新しいアドレスは https://biblitide.storydrift.dev です。旧アドレス（https://biblioflow.pathvector.dev）は新しいアドレスに転送されるので、ブックマークやリンクはそのまま使えます。インストーラは `curl -sSL https://biblitide.storydrift.dev/install.sh | bash` です（旧アドレスのコマンドも転送されて動きます）。
- **GitHub**: 組織名を `pathvector-studio` から `storydrift` に、リポジトリ名を `biblioflow` から `biblitide` に変えました。リポジトリは https://github.com/storydrift/biblitide です。旧 URL（`github.com/pathvector-studio/biblioflow/...`、`github.com/storydrift/biblioflow/...`）は GitHub が新しい URL に転送するので、`git clone` 済みのチェックアウト（`git pull` やアップデート）もそのまま使えます。気になる方は `git remote set-url origin https://github.com/storydrift/biblitide.git` で書き換えられます。
- **MCP サーバー**: PyPI に新しい名前の `biblitide-mcp` を公開しました（最新は 0.5.3）。MCP クライアントの設定のコマンドを `biblioflow-mcp` から `biblitide-mcp`（`uvx biblitide-mcp`）に変えてください。環境変数は新しい `BIBLITIDE_URL` / `BIBLITIDE_TOKEN` になりましたが、旧名の `BIBLIOFLOW_URL` / `BIBLIOFLOW_TOKEN` もそのまま読めます。サーバー・データ・トークンには影響しません。
- **ブラウザ拡張**: Chrome ウェブストアで公開中の拡張を、新しい名前の **Biblitide Clipper** として再提出し、審査を待っています。Firefox 版（AMO）も審査中です。設定（サーバーのアドレスと PAT）はそのまま使えます。
- **BOOTH**: ショップ名を Storydrift に変えました。
- **更新の通知**: v0.5.3 以前で更新の通知（`UPDATE_CHECK=true`）を有効にしている場合、新しい版があることは表示されますが、リリースのページへのリンクが出ないことがあります。リリースは https://github.com/storydrift/biblitide/releases にあります。<!-- 投稿前に確かめる: 新しい版でリンクが出るようになったら「次の版に上げると、リンクも出るようになります。」を足す。update_check.py の接頭辞が storydrift/biblioflow のままで、リポジトリ名の変更と一致しなくなっている -->

## 変わらないこと

- **中身**: Docker Compose で自分のマシンに置く論文管理、ブラウザだけで完結する PDF の閲覧・注釈、ライブラリ全体の検索、ページに飛べる引用つきの AI チャット。
- **ライセンス**: MIT のままです。
- **データ**: 論文の PDF（`{年}/{識別子}_{タイトル}.pdf` の実ファイル）、注釈、ノート、ワークスペース、アカウント、API トークン（PAT）は、そのまま使えます。
- **今のインストール**: インストール先の `~/biblioflow`、コンテナ名（`biblioflow-*`）、サーバーの環境変数（`BIBLIOFLOW_*` など）、`.env` は変わりません。更新も今までどおりです（最新は v0.5.3）。
- **webhook とプラグイン**: 署名のヘッダー（`X-BiblioFlow-*`）など、受け手が検証している名前は変えていません。

## これからのこと

インストール先やコンテナ名、サーバーの環境変数などに残っている旧名は、段階を分けて新しい名前に移していきます。どの段階でも、**旧名も同じように動く状態を先に作ってから**移します。旧名を受け付けなくするときは、前もってリリースノート（CHANGELOG）でお知らせします。

予定の詳細は GitHub の https://github.com/storydrift/biblitide/blob/main/specs/rename-biblitide.md にあります。

質問や困ったことがあれば、GitHub Discussions（https://github.com/storydrift/biblitide/discussions）でどうぞ。新しい名前でも、引き続きよろしくお願いします。
```

### 投稿の前に直すところ（ブログ）

- 拡張の審査の結果（Chrome の改名版・Firefox）に合わせて「ブラウザ拡張」の行を直す。
- 後の段階（インストール先・コンテナ名・環境変数の改名）が終わってから投稿するなら、「変わらないこと」の該当する行を `specs/rename-channels.md` §6.3 の「変わること」の書き方に移す。
- 読みがな（ビブリタイド・ストーリードリフト）を公式の読みとして出してよいか確かめる。
- 連絡先のメール（`info@storydrift.dev`）が受信できるようになっていれば、最後の段落に足す（`specs/rename-channels.md` §5）。
