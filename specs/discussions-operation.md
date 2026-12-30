# GitHub Discussions Operation Guide

> **Status: draft / ready for maintainer use.** Nothing in this document has been posted to GitHub, and no repository settings or categories have been modified. The maintainer reviews, optionally adjusts categories, and posts/pins the drafts below when ready.

This document defines how `pathvector-studio/biblioflow` operates GitHub Discussions for external users. It aligns with [`SUPPORT.md`](../SUPPORT.md), [`SECURITY.md`](../SECURITY.md), [`CONTRIBUTING.md`](../CONTRIBUTING.md), [`CODE_OF_CONDUCT.md`](../CODE_OF_CONDUCT.md), and the launch runbook in [`specs/v0.5-launch-runbook.md`](v0.5-launch-runbook.md).

---

## 1. Recommended Categories

GitHub Discussions is already enabled on `pathvector-studio/biblioflow` with GitHub's six default categories (`Announcements`, `General`, `Ideas`, `Polls`, `Q&A`, `Show and tell`).

### Categories to keep and use

| Category | GitHub format | Who can start a thread | Purpose | Pinned thread |
|---|---|---|---|---|
| **Announcements** | Announcement | Maintainer only (anyone can reply) | Releases, release candidates, breaking-change notices, operational updates | *Welcome to BiblioFlow Discussions* (§2) |
| **Q&A** | Question / Answer (`isAnswerable: true`) | Anyone | Install & first-run help, configuration (`.env`, deployment modes, AI/embeddings), "how do I…?" questions | *Install & first-run help — start here* (§3) |
| **Ideas** | Open-ended discussion | Anyone | Workflow problems and feature ideas before they become scoped feature requests | — |
| **Show and tell** | Open-ended discussion | Anyone | Lab setups, reading workflows, MCP/API scripts, custom webhooks or plugins | — |

### Default categories to trim (`General`, `Polls`)

- **Recommendation:** Remove or retire **`General`** and **`Polls`**, keeping only the four categories above.
  - A single-maintainer project benefits from clear routing: `General` tends to collect unanswerable support questions that belong in `Q&A`, and `Polls` is unused until explicitly needed.
  - Keeping the exact four categories matches the Welcome post (§2) and the public docs drafts (`specs/v0.5-public-docs-pages.md` P12).
- The final decision to remove or keep `General` and `Polls` belongs to the maintainer.

### Maintainer verification command (run on GitHub setup day, not by automation)

```bash
gh api graphql -f query='query{repository(owner:"pathvector-studio",name:"biblioflow"){discussionCategories(first:20){nodes{name isAnswerable}}}}'
```

Confirm that `Announcements`, `Q&A` (`isAnswerable: true`), `Ideas`, and `Show and tell` are present.

---

## 2. Pinned Welcome Post Draft

- **Category:** `Announcements`
- **Action:** Post and pin in `Announcements`.
- **Title:** `Welcome to BiblioFlow Discussions`

```markdown
Welcome! This is the place to ask questions, share ideas, and show how you use BiblioFlow.

BiblioFlow is free and MIT-licensed, built and maintained by one person. Help here is best-effort, so there is no promised response time. Posts in English or Japanese are both welcome; replies may be in English or Japanese.

## Where to post

- **Q&A**: how to install, configure, or use BiblioFlow. When a reply solves your question, mark it as the answer so others can find it.
- **Ideas**: a problem you have and an idea for it. Ideas are welcome from everyone, though there is no promise of whether or when an idea will be built.
- **Show and tell**: how you use BiblioFlow in your lab, reading workflow, or scripts.
- **Announcements**: releases and notices from the maintainer. Anyone can reply.

Somewhere else:

- **Reproducible bugs** and concrete, scoped feature requests go to [Issues](https://github.com/pathvector-studio/biblioflow/issues/new/choose).
- **Security vulnerabilities** must never be posted here. Report them privately as described in [SECURITY.md](https://github.com/pathvector-studio/biblioflow/blob/main/SECURITY.md).

## Before you post

- Check the [README](https://github.com/pathvector-studio/biblioflow/blob/main/README.md#quick-start) and [FAQ](https://github.com/pathvector-studio/biblioflow/blob/main/README.md#faq).
- Search existing discussions first; if someone asked the same thing, add to that thread.
- **Do not post secrets or personal data**: no `.env` values, passwords, tokens (`bf_pat_...`), cookies, private e-mail addresses, internal hostnames/IPs, or paper titles you want to keep private.
- Be respectful and welcoming. The [Code of Conduct](https://github.com/pathvector-studio/biblioflow/blob/main/CODE_OF_CONDUCT.md) applies here.

## Supporting the project

If BiblioFlow is useful to you or your lab, you can support its maintenance through [GitHub Sponsors](https://github.com/sponsors/pathvector-studio). Sponsorship is a contribution to the project, not a support contract: it does not include priority support, response-time guarantees, or feature-request priority. Paid setup or onboarding support is not currently offered. See [SUPPORT.md](https://github.com/pathvector-studio/biblioflow/blob/main/SUPPORT.md).

---

### 日本語での要約

BiblioFlow の Discussions へようこそ。BiblioFlow は MIT ライセンスの無料 OSS で、1人で開発・運用しています。ここでのコミュニティサポートはベストエフォートで、応答時間の保証はありません。日本語・英語のどちらで投稿しても構いません（返答は日本語または英語で行います）。

- **Q&A**: インストール・設定・使い方の質問（解決したら回答の印を付けてください）。
- **Ideas**: 困りごとや機能の案（実装の有無や時期の約束はありません）。
- **Show and tell**: 研究室での運用やスクリプト連携などの紹介。
- **Announcements**: メンテナからのお知らせ（返信は誰でも可能です）。
- **再現できるバグ**は [Issues](https://github.com/pathvector-studio/biblioflow/issues/new/choose) へ、**セキュリティ上の問題**はここに書かず [SECURITY.md](https://github.com/pathvector-studio/biblioflow/blob/main/SECURITY.md) の非公開の方法で報告してください。
- 投稿前に [README](https://github.com/pathvector-studio/biblioflow/blob/main/README.md#quick-start) と [FAQ](https://github.com/pathvector-studio/biblioflow/blob/main/README.md#faq) を確認し、`.env` の値・トークン・パスワード・メールアドレス・内部アドレス・伏せたい論文題名などの秘密や個人情報は必ず消してから投稿してください。
- 継続開発への支援は [GitHub Sponsors](https://github.com/sponsors/pathvector-studio) から受け付けていますが、優先サポートや要望の優先は含みません。有償の導入支援は現在受け付けていません（詳しくは [SUPPORT.md](https://github.com/pathvector-studio/biblioflow/blob/main/SUPPORT.md)）。
```

---

## 3. Pinned Install Help Thread Draft

- **Category:** `Q&A`
- **Action:** Post and pin in `Q&A`.
- **Title:** `Install & first-run help — start here`

```markdown
Stuck during installation or first-run setup? Check the quick list below first, and if you still need help, open a new Q&A thread (or reply here for quick first-run checks) with the details in the template.

## Quick checks before posting

1. **Port 3000 is already in use:** install on another port with `BIBLIOFLOW_PORT=3100` (see [Setup](https://github.com/pathvector-studio/biblioflow/blob/main/README.md#setup)), or set `BF_INSTANCE`, `COMPOSE_PROJECT_NAME`, and `FRONTEND_PORT` for a second instance.
2. **Docker daemon not reachable:** make sure Docker Engine, Docker Desktop, or OrbStack is running and `docker compose version` succeeds. Note that Windows / WSL2 is not currently a tested host environment.
3. **`create-user` fails or does not ask for a password:** self-registration is off by default (`ALLOW_REGISTRATION=false`). Run `docker compose exec biblioflow-api python -m app.cli create-user --email you@example.com --admin` from your install folder in an interactive terminal (TTY).
4. **Cannot open from another device on your LAN, or writes return 403:** set `BIND_ADDRESS=0.0.0.0` and add every browser URL you use to `CORS_ALLOWED_ORIGINS` in `.env`, then run `docker compose up -d --build`. For access outside your LAN, use Tailscale or Cloudflare Tunnel instead of exposing HTTP directly.
5. **Search is keyword-only, or AI chat returns `503 llm_disabled`:** both semantic search (`EMBEDDING_PROVIDER=none`) and AI chat (`LLM_PROVIDER=none`) are off by default until you opt in. See the [FAQ](https://github.com/pathvector-studio/biblioflow/blob/main/README.md#faq) for how to enable them.

## What to include in your question

Copy and fill in what applies:

- **What you want to do, and what happens instead:**
- **BiblioFlow version:** output of `cat VERSION` in the install directory (or the commit hash)
- **Host OS & Docker version:** e.g. Ubuntu 24.04 / macOS 15, plus `docker compose version`
- **Deployment mode:** `localhost` / LAN / Tailscale / Cloudflare Tunnel / other reverse proxy
- **What you tried:** commands run, relevant `.env` keys (names/modes only, never values), and `docker compose ps`
- **Logs:** the last 50–100 lines of `docker compose logs --no-color biblioflow-gateway biblioflow-api`

> **Redact before posting:** Never paste `.env` contents, `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `JWT_SECRET`, API tokens (`bf_pat_...`), LLM/Cloudflare/Tailscale keys, cookies, private hostnames/LAN IPs, or private paper titles.

When a reply solves your problem, please **mark it as the answer**. If you solve it yourself, posting what worked helps the next person.

- Confirmed bug? Open a [Bug report](https://github.com/pathvector-studio/biblioflow/issues/new/choose) instead.
- Security issue? Report it privately via [SECURITY.md](https://github.com/pathvector-studio/biblioflow/blob/main/SECURITY.md).

---

### 日本語での要約

インストールや初回起動で詰まったら、まず以下を確認してください（詳しくは [README の FAQ](https://github.com/pathvector-studio/biblioflow/blob/main/README.md#faq)）。

- **3000 番ポート使用中**: `BIBLIOFLOW_PORT=3100` を指定してインストールする（2 台目は `BF_INSTANCE`・`COMPOSE_PROJECT_NAME`・`FRONTEND_PORT` を分ける）。
- **Docker に接続できない**: Docker Desktop / OrbStack / Docker サービスが起動していて `docker compose version` が通るか確認する（Windows / WSL2 は現時点で未検証）。
- **`create-user` が通らない**: 自己登録は既定で無効です。インストール先のフォルダで、対話的な端末（TTY）から `docker compose exec biblioflow-api python -m app.cli create-user --email you@example.com --admin` を実行する。
- **LAN 内の別端末から開けない・書き込みが 403 になる**: `.env` で `BIND_ADDRESS=0.0.0.0` にし、ブラウザで開く URL をすべて `CORS_ALLOWED_ORIGINS` に追加して `docker compose up -d --build` する。外部公開には Tailscale または Cloudflare Tunnel を利用する。
- **検索がキーワードのみ / AI チャットが `503 llm_disabled`**: どちらも既定で無効です（`.env` で `EMBEDDING_PROVIDER` / `LLM_PROVIDER` を設定して有効化）。

質問を投稿するときは、**やりたいことと実際の症状・版（`cat VERSION`）・OS と `docker compose version`・公開形態（localhost / LAN / Tailscale / Cloudflare Tunnel 等）・`docker compose ps` と関係するログ末尾**を添えてください。`.env` の値・トークン・パスワード・秘密鍵・内部アドレス・伏せたい論文題名は必ず消してから貼ってください。解決したら回答の印を付けてください。再現できるバグは Issues、脆弱性は SECURITY.md の非公開窓口へ。
```

---

## 4. Response-Time Policy

Consistent with [`SUPPORT.md`](../SUPPORT.md) and [`SECURITY.md`](../SECURITY.md):

1. **Free, best-effort community support:** BiblioFlow is MIT-licensed and maintained by one person. There is **no response-time guarantee or SLA** for Discussions or Issues.
2. **Sponsorship does not change response priority:** GitHub Sponsors contributions fund maintenance, security fixes, and release testing. They are **not** a support contract and do not include priority support, faster replies, or feature-request priority. Paid setup or onboarding support is not currently offered.
3. **Languages:** Posts in English or Japanese are welcome; replies may be written in English or Japanese.
4. **Security reports are separate:** Vulnerabilities must never be posted in Discussions. Private reports submitted via GitHub Security Advisories follow the best-effort timeline in [`SECURITY.md`](../SECURITY.md) (acknowledgement within 7 days, assessment within 14 days, high/critical fix within 30 days).
5. **Maintainer operating rhythm (internal guidance, not a public SLA):**
   - Check Discussions and Issues in batches on a sustainable cadence rather than reacting immediately to every notification.
   - When the same first-run question appears more than twice in Q&A, add or clarify the answer in `README.md#faq` and link to it in future replies.
   - Encourage community members to answer each other and mark accepted answers in Q&A.

---

## 5. Issues vs. Discussions Triage Guide

### Routing table

| Incoming topic | Correct place | Notes |
|---|---|---|
| Install / Docker / `.env` / reverse-proxy / "how do I…?" question | **Discussions → Q&A** | Check `README.md#faq` first; mark accepted answer when solved. |
| Unconfirmed problem where setup vs. bug is unclear | **Discussions → Q&A** | Convert to an Issue once a reproducible BiblioFlow defect is confirmed. |
| Open-ended idea, workflow pain point, Zotero parity brainstorming, plugin idea | **Discussions → Ideas** | No commitment on implementation timing; move to a Feature request Issue once scoped. |
| Lab workflow, MCP/script example, custom webhook or metadata plugin | **Discussions → Show and tell** | Community sharing. |
| Release / RC / upgrade / policy notice | **Discussions → Announcements** | Maintainer-only thread creation; anyone can reply. |
| Reproducible defect (app does not behave as documented) | **Issues → Bug report** | Requires version, deployment mode, steps to reproduce, and redacted logs. |
| Concrete, scoped enhancement or pre-PR design agreement | **Issues → Feature request** | Per `CONTRIBUTING.md`, agree on approach in an Issue before writing larger PRs. |
| Security vulnerability or exposed credentials/private data | **Private Security Advisory** | Follow `SECURITY.md`; never discuss vulnerability details publicly. |

### Triage actions

- **Issue → Discussion (convert):**
  - If someone opens a Bug report or Feature request that is actually a setup/configuration question, environment mismatch (e.g. missing `CORS_ALLOWED_ORIGINS`, Docker not running), or an open-ended idea, use GitHub's **Convert to discussion** action into `Q&A` or `Ideas`.
  - Leave a short, polite comment explaining why it was moved and linking the relevant `README.md` or `FAQ` section.
- **Discussion → Issue (promote):**
  - When a `Q&A` thread uncovers a reproducible bug in BiblioFlow, use GitHub's **Create issue from discussion** (or ask the author to submit the Bug report form) and cross-link the threads so the Q&A thread can be marked answered once fixed or tracked.
  - When an `Ideas` thread converges on a concrete, scoped change that the maintainer or a contributor plans to implement, open a Feature request Issue referencing the discussion.
- **Duplicate questions:**
  - Link the existing answered `Q&A` thread or `README.md#faq` entry and lock/close only if needed to keep replies in one place.
- **Accidental secret or vulnerability disclosure in Discussions:**
  - Do not discuss vulnerability details in the public thread. Direct the reporter to [`SECURITY.md`](../SECURITY.md) (same handling as `specs/v0.5-public-docs-pages.md` P14 RC06).
  - If a user pasted live tokens, passwords, or `.env` values, advise them immediately to rotate/revoke those credentials and edit/hide the sensitive comment.
- **Code of Conduct violations:**
  - Follow [`CODE_OF_CONDUCT.md`](../CODE_OF_CONDUCT.md) enforcement guidelines (private reporting contact is listed there).
