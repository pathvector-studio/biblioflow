# Release-to-Announcement Graph — Phase 1 (Shadow Operation)

> **Status**: Phase 1 — Shadow Operation (spec and state schema only, 2026-12-30).
> **Non-goals / hard boundaries**:
> - **No behavior change to existing conditional auto-release (`AUTONOMY` level 3)**: existing PR merge rules, `RELEASING.md` procedures, and `publish-mcp.yml` environment gates remain untouched.
> - **No new side effects or permissions**: Phase 1 executes **no** release, tag, GitHub Release, production deploy, site deploy, PyPI publish, store submission, social post, payment, or new GitHub Actions / token permissions.
> - Shadow operation observes existing artifacts and records what transitions and notices *would* occur, validating the graph before any Phase 2 wiring.

Related documents:
- [`RELEASING.md`](../RELEASING.md) — authoritative release, rollback, and security procedures (if anything here conflicts with `RELEASING.md`, `RELEASING.md` wins).
- [`.github/ISSUE_TEMPLATE/release-state.yml`](../.github/ISSUE_TEMPLATE/release-state.yml) — per-release state Issue schema.
- [`specs/release-graph-shadow-v0.5.1.md`](release-graph-shadow-v0.5.1.md) — Phase 1 shadow simulation walked against `v0.5.1` actuals.
- [`specs/v0.5-launch-runbook.md`](v0.5-launch-runbook.md) — manual launch-day runbook for `v0.5.0`.
- [`specs/mcp-pypi-publishing.md`](mcp-pypi-publishing.md) — `biblioflow-mcp` PyPI OIDC publishing checklist.
- [`specs/extension-store-listing.md`](extension-store-listing.md) — Chrome Web Store & Firefox AMO submission prep.

---

## 1. Maintainer Design Decisions (2026-12-30)

These decisions are fixed for Phase 1 and constrain all nodes, templates, and output contracts below:

| # | Decision | Rule |
|---|---|---|
| D1 | **State store** | All release graph state lives in a single **per-release GitHub Issue** created from `.github/ISSUE_TEMPLATE/release-state.yml` (one Issue per `vX.Y.Z` release). No external database or new secret store. |
| D2 | **Notification cadence** | **Daily report once** (3-line summary) while a release is active. **Immediate notice only when stopped** (max 5 lines, with `decision-needed` flag and deduplication). No per-node chatter on normal progress. |
| D3 | **Announcement channels** | **Personal X**: draft-only (agent never posts; maintainer copies/edits manually). **Official X** and **GitHub Discussions**: one-tap approval gate before any publish (still draft-only / unexecuted in Phase 1). |
| D4 | **LLM budget** | Hard cap of **3 LLM calls per release + 1 regeneration** (`cost` tracked in the release state Issue). Hitting the cap stops the drafting node cleanly rather than retrying or overspending. |
| D5 | **Autonomy preservation** | Existing conditional auto-release (**AUTONOMY level 3**: Dependabot patch/minor auto-merge, approved-plan PR squash-merge, manual tag/publish/deploy/site-merge gates) is **unchanged**. |
| D6 | **Phase 1 shadow boundary** | No release, publish, post, payment, or new permissions are added or exercised in Phase 1. Every external-facing edge terminates in a recorded shadow transition or `waiting_human` stop. |

---

## 2. State Machine Overview

### 2.1 Issue Lifecycle States (`state`)

| `state` | Meaning | Triggers immediate notice? | Included in daily summary? |
|---|---|---|---|
| `idle` | Issue created before `R0` fires | No | No |
| `running` | Active node executing or advancing automatically | No | Yes |
| `waiting_human` | Paused at a required human approval or manual action gate | Yes (once per stop key) | Yes |
| `stopped` | Halted by a guard failure, retry exhaustion, budget cap, or security/rollback condition | Yes (once per stop key) | Yes |
| `completed` | `R14` closed and post-release window finished | No | Final day only (once) |
| `rolled_back` | Release aborted or rolled back per `RELEASING.md#rolling-back` | Yes (once per stop key) | Final day only (once) |

### 2.2 Approval Classes (`risk`)

Computed in `R1` and enforced in `R4` (and downstream publish/deploy gates):

| Class | Criteria | Gate behavior |
|---|---|---|
| **Green** | `PATCH` bump; no DB migration; no breaking API/OpenAPI/webhook/plugin change; no `.env` upgrade action; CI + `audit` + `image-scan` + `private-info` all green; 0 open high/critical CodeQL or own-image alerts | Eligible for fast-track review; tag/Release/deploy/PyPI/publish still require maintainer action per `RELEASING.md` and D5 |
| **Yellow** | `MINOR` bump in `0.x` (non-breaking) **or** `PATCH` with first-time client distribution (e.g., initial PyPI/store publish), new `.env` keys with defaults, or upstream-only third-party image alerts awaiting rebuild | Explicit maintainer sign-off at `R4` before `R5`; per-channel gates at `R7`/`R8`/`R9`/`R10`/`R12` |
| **Red** | Breaking change (`### Breaking`), DB migration / install-flow change (requiring `-rc.N` per `RELEASING.md`), `MAJOR` / `1.0.0`, security advisory release, or unresolved high/critical own-image/CodeQL/audit finding | Hard stop at `R4`; full checklist + manual smoke (`specs/release-smoke.md`) + explicit maintainer Go required before `R5` |

---

## 3. Node Table (`R0`–`R14`)

> **Phase 1 note**: In Phase 1 shadow operation, every node is **observed and simulated** against GitHub/git evidence; no node mutates external state, tags, deploys, publishes, or posts.

| Node | Name | Purpose & Inputs | Phase 1 Role | Guards (Entry / Exit) | Stop Conditions | Retry Limit | Next Edge(s) |
|---|---|---|---|---|---|---|---|
| **R0** | **Trigger** | Start a release cycle from an explicit maintainer request, scheduled release window, or eligible `[Unreleased]` queue on `main`. Inputs: `main` HEAD SHA, `VERSION`, `CHANGELOG.md`. | Shadow observe | **Entry**: `main` clean; no other open `release-state` Issue for the same version. **Exit**: `release-state` Issue opened (`state: running`, `node: R0`). | Duplicate active release Issue for same target; `main` branch protection failing; `[Unreleased]` empty. | 0 (re-trigger manually) | `R0 -> R1` |
| **R1** | **Version & Risk** | Classify SemVer bump (`PATCH`/`MINOR`/`MAJOR` or `-rc.N`) from `CHANGELOG.md`, `docs/api/openapi.json` diff, `backend/alembic/versions/`, and `.env.example` diff; assign `risk` (`Green`/`Yellow`/`Red`). | Shadow compute | **Entry**: `R0` complete. **Exit**: Target version `vX.Y.Z` and `risk` recorded in Issue `risk` + `evidence`. | Breaking API diff without `### Breaking`; migration change without `-rc.N` decision; ambiguous SemVer bump. | 1 (re-evaluate after `main` update) | `R1 -> R2` |
| **R2** | **Release PR** | Open `release/vX.Y.Z` PR running `scripts/version.py set X.Y.Z`, moving `[Unreleased]` to `[X.Y.Z] - YYYY-MM-DD`, updating compare links, and verifying Upgrade notes (`RELEASING.md` §1). | Shadow observe existing PR | **Entry**: `R1` complete; target version > current `VERSION`. **Exit**: Release PR opened; `scripts/version.py check` passes; `CHANGELOG.md` formatted. | Version drift across manifests/lockfiles; merge conflict on `CHANGELOG.md`; `check-private-info.py` failure. | 2 (rebase/fix PR commits) | `R2 -> R3` |
| **R3** | **Verification Gate** | Confirm all required CI and pre-tag checks on the release PR / merged commit (`RELEASING.md` §2): `ci.yml` (backend, frontend, extension, mcp, compose, installer, version, upgrade, zizmor, private-info), `api-compat.yml`, `audit.yml`, `codeql.yml`, `image-scan.yml`, plus smoke record in `specs/release-smoke.md`. | Shadow read CI runs | **Entry**: Release PR exists (`R2`). **Exit**: All required workflows `success`; 0 open high/critical CodeQL or own-image alerts; `private-info` green. | Any required workflow `failure`/`cancelled`; new high/critical own-image, CodeQL, or `pip-audit`/`npm audit` finding; missing smoke evidence for `Yellow`/`Red`. | 2 (re-run flaky CI job only; 0 retries on security/private-info failures) | `R3 -> R4` |
| **R4** | **Approval Class (`Green`/`Yellow`/`Red`)** | Evaluate `risk` + `R3` evidence against approval policy; determine whether the release can proceed to merge+tag or requires explicit maintainer Go. | Shadow gate (always records decision) | **Entry**: `R3` green. **Exit**: `human_decision` recorded as `approved` (with class and timestamp) for `Yellow`/`Red`, or confirmed against `RELEASING.md` §3 for `Green`. | `risk` escalated to `Red` without manual Go; unresolved maintainer decision items (e.g., `audit` exception, Breaking wording); `human_decision: rejected`. | 0 (waits in `waiting_human`) | `R4 -> R5` (approved); `R4 -> R2` (rework requested) |
| **R5** | **Merge + Tag** | Merge release PR to `main` (squash), push annotated tag `vX.Y.Z`, and verify tag-triggered CI (`version.py check --tag`). **Maintainer-only action** (`RELEASING.md` §3; AUTONOMY level 3 preserved). | Shadow observe tag & CI | **Entry**: `R4` approved; PR head matches `R3` verified SHA. **Exit**: Release commit on `main`; annotated tag `vX.Y.Z` pushed; tag CI `success`. | Tag mismatch (`v$(cat VERSION)`); tag CI failure; attempt to move/delete an already-pushed tag (forbidden — must fix in next `PATCH`). | 1 (re-run tag CI only; never re-tag) | `R5 -> R6` (and triggers `R9` build on stable tag) |
| **R6** | **GitHub Release** | Create GitHub Release `vX.Y.Z` with `CHANGELOG.md` notes, attaching `install.sh` and `docs/api/openapi.json` (`--latest` for stable, `--prerelease --latest=false` for `-rc.N`). **Maintainer-only action**. | Shadow observe release | **Entry**: `R5` tag CI green. **Exit**: GitHub Release published with both assets (`install.sh`, `openapi.json`) and expected `isLatest`/`isPrerelease` flags. | Missing asset (`install.sh` or `openapi.json`); wrong `isLatest` flag on `-rc.N`; `install.sh` `latest_tag` check does not match `vX.Y.Z`. | 1 (re-upload missing asset / edit release notes) | `R6 -> R7`, `R6 -> R8`, `R6 -> R9`, `R6 -> R10` (parallel fan-out; `R11` waits on `R6` + channel status) |
| **R7** | **Prod Deploy + Smoke** | Maintainer runs `scripts/deploy.sh vX.Y.Z` on production instance and confirms `/api/v1/readyz` through gateway + post-deploy smoke (`RELEASING.md` §4). | Shadow observe / manual attestation | **Entry**: `R6` complete. **Exit**: Maintainer records deploy success & `/api/v1/readyz` OK (no local hostnames/paths recorded in Issue). | `deploy.sh` failure; `/api/v1/readyz` non-200; DB migration error (triggers `RELEASING.md#rolling-back`, sets `state: rolled_back`). | 1 (retry health check once; rollback immediately on migration/runtime fault) | `R7 -> R11` (contributes readiness) |
| **R8** | **Site Update** | Update `biblioflow-web` (`SITE.version`, release page, "Coming soon" flags, privacy/docs sync) via PR; maintainer approves merge to `main` (which deploys the site). Verify `install.sh` SHA-256 parity and HTTP 200 link check. | Shadow observe `biblioflow-web` PR/deploy | **Entry**: `R6` complete. **Exit**: Site PR merged by maintainer; live site returns 200 on release/upgrade/support links; `install.sh` matches Release asset. | `biblioflow-web` build or `check-private-info.py` failure; broken link (non-200); `install.sh` checksum mismatch; PR unapproved (`waiting_human`). | 2 (fix site PR / re-check links) | `R8 -> R11` (contributes live URLs) |
| **R9** | **PyPI (`biblioflow-mcp`)** | Stable tag push auto-runs `.github/workflows/publish-mcp.yml` `build` job; `publish` job pauses at GitHub Environment `pypi` Required Reviewers gate until maintainer clicks **Approve and deploy**; verify PyPI page & `uvx biblioflow-mcp` smoke (`specs/mcp-pypi-publishing.md`). | Shadow observe workflow & env gate | **Entry**: `R5` stable tag (`v*.*.*`, `!*-*`). **Exit**: `build` green, maintainer approved `pypi` environment, `publish` green, package live on PyPI (or explicitly `skipped` if `mcp/` unchanged and maintainer declines). | `-rc.N` tag (auto-skipped); `build`/`check-mcp-dist.py` failure; `pypi` environment awaiting approval (`waiting_human`); OIDC publish failure (never re-upload same version — Yank + next `PATCH`). | 1 (`build` transient retry only; 0 retries on published version conflict) | `R9 -> R11` (records PyPI live/pending status) |
| **R10** | **Store Submit (CWS & AMO)** | Package extension zips (`npm --prefix extension run build && check && test`) and submit to Chrome Web Store & Firefox AMO (**manual maintainer upload & submit**; `specs/extension-store-listing.md`). Track review status (`pending_submit` → `in_review` → `published`). | Shadow track status | **Entry**: `R6` complete (only when extension changed or initial submission pending). **Exit**: CWS & AMO submitted and recorded (or `not_applicable` / `deferred` by maintainer). | `check-extension.mjs` / `web-ext lint` / `verify.mjs` failure; privacy policy URL out of sync; maintainer upload pending (`waiting_human`). | 2 (packaging check retry); 0 auto-retries on store rejection (requires human fix) | `R10 -> R11` (does **not** hard-block `R11` if maintainer marks store status as "pending" in announcement) |
| **R11** | **Announcement Draft** | Draft release announcements within **LLM budget (max 3 calls/release + 1 regeneration)**: (1) GitHub Discussions Announcements post, (2) Official X post, (3) Personal X short pointer draft (**draft-only**, link + short note, never duplicating full official text per `specs/v0.5-launch-runbook.md` §9). Run `check-private-info.py` rules on all draft text. | Shadow draft contract / budget check | **Entry**: `R6` complete + channel statuses (`R7`–`R10`) known; `cost.calls < 3` (or `cost.regen < 1` on regeneration). **Exit**: All 3 drafts attached in Issue comment; links verified HTTP 200; no private info; `cost` updated. | LLM budget exhausted (`calls >= 3` and `regen >= 1`); broken/unverified target URL; private-info pattern detected in draft; claim contradicts `CHANGELOG.md` or actual `R9`/`R10` status. | 1 regeneration (hard budget ceiling: `3 calls + 1 regen` total per release) | `R11 -> R12` |
| **R12** | **Announcement Approval** | Present drafts for maintainer review per D3: **Official X** and **GitHub Discussions** use **one-tap approval** (`human_decision: approve_official_x`, `approve_discussions`, `regenerate`, or `hold`); **Personal X** is **draft-only** (no publish button; maintainer posts manually if desired). | Shadow gate (`waiting_human`) | **Entry**: `R11` drafts valid and link-checked. **Exit**: Maintainer decision recorded in Issue `human_decision` for each channel. | Unapproved (`waiting_human`); maintainer selects `hold`; underlying release rolled back (`R7` fault). | 1 (routes back to `R11` only if `cost.regen == 0`) | `R12 -> R13` (approved); `R12 -> R11` (1 regen allowed); `R12 -> stopped` (hold) |
| **R13** | **Publish Announcements** | Execute **only** the approved channels: post to GitHub Discussions (Announcements) and Official X (one-tap approved). **Never** auto-post to Personal X (draft-only). Verify published URLs return HTTP 200. *(In Phase 1, strictly no-op / shadow only.)* | Shadow only (no posting) | **Entry**: `R12` explicit channel approval recorded; release not rolled back. **Exit**: Approved channel URLs recorded in Issue `evidence`; Personal X marked `draft_only_delivered`. | Missing channel approval; API/auth error; rate limit; release rollback detected before send (abort immediately). | 1 (idempotent retry only if no post ID was created; never double-post) | `R13 -> R14` |
| **R14** | **Feedback Routing** | Monitor post-release feedback window (Issues, Discussions, security advisories, store review responses) and route items: bug/regression → triage Issue (or `PATCH` trigger `R0`), question → Discussions Q&A, security → private advisory (`RELEASING.md#security`), store review note → `R10` follow-up. Close release state Issue when window ends. | Shadow observe & classify | **Entry**: `R13` complete (or `R6` complete if announcement skipped). **Exit**: Initial feedback triaged; remaining follow-ups linked as Issues; release state Issue closed (`state: completed`). | Critical regression or secret leak reported (triggers immediate stop notice + `RELEASING.md` rollback/rotation runbook); store rejection requiring code change. | 0 (routes to new Issue or new `PATCH` release `R0`) | Terminal (`state: completed`), or spawns new `R0` (`PATCH`) |

### 3.1 Global Hard-Stop Invariants

Regardless of the active node, the graph immediately transitions to `stopped` (or `rolled_back`) and emits an immediate stop notice if any of the following occur:

1. **Private info or secret detected** in any tracked file, draft announcement, or Issue body (`scripts/check-private-info.py` patterns).
2. **Tag integrity violation**: attempting to re-tag, move, or delete a pushed `vX.Y.Z` tag.
3. **LLM budget breach**: attempted call when `calls == 3` and `regen == 1` (hard cap).
4. **Scope / permission violation**: any step requesting new GitHub permissions, payment, or unapproved external publish/post (including any attempt to auto-post to Personal X).
5. **Production rollback**: `R7` deploy fails after a DB migration and enters `RELEASING.md#rolling-back`.

---

## 4. Release State Schema

State is stored in the per-release GitHub Issue opened from [`.github/ISSUE_TEMPLATE/release-state.yml`](../.github/ISSUE_TEMPLATE/release-state.yml). Every field below is mandatory in the Issue body (and updated in-place or via a canonical state comment during Phase 2+):

| Field | Type / Format | Description |
|---|---|---|
| `state` | enum | `idle` \| `running` \| `waiting_human` \| `stopped` \| `completed` \| `rolled_back` |
| `node` | enum | Current node `R0`..`R14` (plus optional parallel status map for `R7`–`R10`) |
| `risk` | enum | `Green` \| `Yellow` \| `Red` |
| `attempts` | map / string | Retry counter for current node, e.g. `R3: 1/2` |
| `heartbeat` | ISO-8601 UTC + source | Last check timestamp and checker name, e.g. `2026-12-30T07:10:00Z (shadow-check)` |
| `evidence` | list of refs | Verifiable pointers only (PR #, commit SHA, workflow run ID, `specs/release-smoke.md` section, PyPI/Release URL). Never secrets, local paths, or private IPs. |
| `cost` | string | LLM call usage against budget: `calls=0/3, regen=0/1` |
| `next_edge` | string | Planned transition and guard, e.g. `R9 -> R11 (after pypi env approval)` |
| `human_decision` | string | Pending decision prompt or recorded decision (`pending: <question>` or `<decision> by maintainer @ <UTC>`) |

---

## 5. Output Contracts

### 5.1 Daily 3-Line Summary Format

Emitted **at most once per calendar day** (default: maintainer morning window, e.g. `09:00 +09:00` / `00:00 UTC`) while a release state Issue is open (`state` in `running`, `waiting_human`, `stopped`, or on the day it transitions to `completed`/`rolled_back`). Suppressed when no release is active.

**Exact format (strictly 3 lines):**

```text
[Release vX.Y.Z] state=<state> node=<R#> risk=<Green|Yellow|Red> cost=<calls>/3+<regen>/1
Done/Evidence: <concise completed milestones or key evidence refs>
Next/Blocker: <next_edge> | decision-needed=<yes|no> (<short action or "none">)
```

**Rules:**
- Line 1: Release tag, `state`, current `node` (or active parallel nodes like `R9(done)/R10(wait)`), `risk`, and `cost`.
- Line 2: Verified facts only (merged PR, tag, CI, PyPI, deploy). No speculation, no secrets, no local hostnames.
- Line 3: Next edge, explicit `decision-needed=yes|no`, and either the single pending maintainer action or `none`.
- Maximum length: 3 lines, no multi-paragraph prose, no trailing blank lines.

### 5.2 Immediate Stop Notice Format

Emitted **immediately** only when a node enters `waiting_human`, `stopped`, or `rolled_back` (never on normal green transitions).

**Exact format (maximum 5 lines):**

```text
[STOP][Release vX.Y.Z] node=<R#> state=<waiting_human|stopped|rolled_back> risk=<Green|Yellow|Red>
Reason: <one-line guard failure, approval gate, or halt condition>
Decision-needed: <yes|no> — <exact decision or action required, or "no decision; auto-retry/investigate">
Evidence: <PR/run/tag/workflow reference>
Dedup-key: <vX.Y.Z>:<R#>:<stop_code>:<attempt>
```

**Rules:**
- Strictly **≤ 5 lines** (lines 1–5 above; omit nothing, add no extra paragraphs).
- Must always include `Decision-needed: yes` or `Decision-needed: no`.
- `Dedup-key` uniquely identifies the stop instance: `<version>:<node>:<stop_code>:<attempt>` (for example `v0.5.1:R9:pypi_env_approval:1`).

### 5.3 Deduplication Rule

To prevent alert fatigue and duplicate pings:

1. **Key**: `dedup_key = "<version>:<node>:<stop_code>:<attempt>"` (where `stop_code` is a stable slug such as `ci_failed`, `pypi_env_approval`, `store_submit_pending`, `announcement_approval`, `budget_exhausted`, `private_info_hit`).
2. **Suppression**: Before sending an immediate stop notice, check the release state Issue's notification ledger (`last_notified_keys` recorded alongside `heartbeat`).
   - If `dedup_key` is already in `last_notified_keys`: **suppress** the immediate notice. Do **not** re-send on subsequent periodic polls.
3. **Re-arming**: A new immediate notice for the same node fires **only** when:
   - `attempt` increments (a retry ran and failed again), **or**
   - `stop_code` changes (a different failure/gate occurred), **or**
   - `state` left `stopped`/`waiting_human` (e.g. returned to `running`) and later stopped again.
4. **Pending reminder**: A still-open `waiting_human` stop is **not** re-sent as an immediate alert; it appears once a day in Line 3 of the daily 3-line summary (`Next/Blocker`) until resolved.

### 5.4 Plugging Stop Detection into Existing Periodic Checks Without Double Notification

BiblioFlow already runs periodic and event-driven checks:
- GitHub Actions schedules: `audit.yml` (`17 3 * * 1`), `image-scan.yml` (`23 4 * * 1`), `codeql.yml` (`41 4 * * 1`).
- Event-driven workflows: `ci.yml`, `api-compat.yml`, `changelog.yml`, `publish-mcp.yml`.
- Maintainer/agent periodic check loop (e.g. scheduled heartbeat or `/loop`).

To integrate stop detection **without** creating duplicate notifications or altering existing workflows:

1. **Single source of truth (Issue ledger)**:
   - Existing GitHub Actions workflows (`ci.yml`, `audit.yml`, `image-scan.yml`, `codeql.yml`, `publish-mcp.yml`) are **not modified** in Phase 1 and do not send graph notices themselves.
   - The shadow observer (invoked by the existing periodic check loop) reads workflow run statuses, tag/release state, and the open `release-state` Issue via read-only `gh` queries.
2. **Two-channel separation**:
   - **Periodic check (stop detector)**: evaluates guards for the current `node`, updates `heartbeat` in the release state Issue, and emits an **immediate stop notice** *only* if a new `dedup_key` (not in `last_notified_keys`) is produced. If nothing stopped (or the stop was already notified), it emits **0 notices**.
   - **Daily summary job (once/day)**: reads the same `release-state` Issue and emits the **3-line summary** once per day. If an immediate stop notice was already sent within the last 60 minutes for the exact same `dedup_key`, the daily summary still runs on schedule (once/day) as the consolidated status line, **never** duplicating the 5-line `[STOP]` block.
3. **No overlapping cron emitters**:
   - Only **one** observer owns writing `last_notified_keys` and emitting notices for a given `release-state` Issue (serialized by reading/updating the Issue's state block).
   - Existing GitHub native notifications (e.g., `pypi` environment review email/UI) remain GitHub's built-in approval UI; the graph's `[STOP]` notice points directly to that run/gate once per `dedup_key` and never loops.
4. **Zero-noise steady state**:
   - When no `release-state` Issue is open, the periodic check exits cleanly with **0** notices and **0** LLM calls.

---

## 6. Phase 2 Preparation: Offline Transition Core (`scripts/release_graph.py`)

The first Phase 2 building block is a **pure, offline** state-transition core. It has no network access, no `gh` calls, no LLM calls, and no publish path; nothing is wired into a workflow or schedule yet. Later Phase 2 pieces (Issue reader/writer, observer loop) call it; until then it is exercised only by tests and the `replay` CLI.

What it encodes (all from sections 2–5 above, tested in `backend/tests/test_release_graph_script.py`):

| Area | Rule in code |
|---|---|
| Edges | `EDGES` mirrors the section 3 "Next Edge(s)" column; any other move is refused. R7–R10 are linearized (one current node); per-branch status stays in Issue `evidence`. |
| Retries | `RETRY_LIMITS` mirrors the section 3 "Retry Limit" column; one more retry stops with `retry_exhausted`. |
| R4 gate | Green proceeds; Yellow/Red need `R4=approved`; Red also needs `R4_smoke=done`; `R4=rejected` blocks R5 and allows only `R4 -> R2` (which clears the decision). |
| R11/R12 budget | Max 3 LLM calls; one regeneration only after the single `R12 -> R11` edge; over the cap stops with `budget_exhausted` instead of calling. LLM calls outside R11 are `scope_violation`. |
| R12 gate | `R12=hold` stops (`announcement_hold`); no one-tap approval for Official X / Discussions waits (`announcement_approval`). |
| R13 | `publish_plan()` only returns which channels *would* be published. Personal X is always `draft_only`; approving or publishing it, or publishing an unapproved channel, stops with `scope_violation`. |
| Notices | Stop notices are 5 lines, daily summaries 3 lines (multi-line input is flattened). A stop is notified once per `dedup_key`; `resume` re-arms the node's keys; a new `attempt` or `stop_code` produces a new key. |
| Terminal | `completed` / `rolled_back` refuse `advance` and `resume`; a follow-up release opens a new state Issue. |

Replay a recorded shadow run (prints the notices it would emit, sends nothing):

```bash
python3 scripts/release_graph.py replay events.json
```

Not in this step (later Phase 2 PRs, each separately approved): reading/writing the `release-state` Issue, scheduling the observer, generating drafts with an LLM, and any real publish.
