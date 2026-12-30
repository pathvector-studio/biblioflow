# Release Graph Phase 1 Shadow Simulation: `v0.5.1`

> **Mode**: Phase 1 shadow simulation (read-only replay against `v0.5.1` actuals as of 2026-12-30).
> **No real notifications were sent**, no Issues were created, and no release, publish, post, deploy, or permission changes were executed.
>
> Graph specification: [`specs/release-graph.md`](release-graph.md)
> State schema: [`.github/ISSUE_TEMPLATE/release-state.yml`](../.github/ISSUE_TEMPLATE/release-state.yml)

---

## 1. Ground-Truth Inputs (`v0.5.1` Actuals, 2026-12-30)

Verified from git history, `CHANGELOG.md`, `specs/mcp-pypi-publishing.md`, and `specs/extension-store-listing.md`:

- **Previous stable tag**: `v0.5.0` (`2b423e2`, 2026-12-30)
- **Target release**: `v0.5.1` (`PATCH` bump)
- **Release PR**: `#330` (`chore(release): prepare v0.5.1`, commit `dd3b6148`, 12 files synced by `scripts/version.py` + `CHANGELOG.md` + `mcp/README.md`)
- **Tag push**: annotated tag `v0.5.1` pushed `2026-12-30 16:05:28 +0900` (`2026-12-30T07:05:28Z`) by maintainer
- **Change scope**:
  - `mcp/README.md` updated to `uvx biblioflow-mcp` / `pipx install biblioflow-mcp` for the first PyPI release
  - Browser extension store submission prep finalized (`#326`–`#329`: Firefox `strict_min_version` `140.0` / Android `142.0`, CWS privacy form, reviewer notes, reproducible promo/icon assets)
  - `.github/workflows/publish-mcp.yml` fixed to stable tag push (`v*.*.*`, `!*-*`) + GitHub Environment `pypi` Required Reviewers gate
  - **No** database migration, **no** breaking HTTP API change, **no** `.env` upgrade action
- **Post-tag actuals**:
  - **PyPI (`R9`)**: `publish-mcp.yml` triggered on `v0.5.1` tag push → `build` succeeded → paused at `pypi` environment gate → **approved by maintainer** → `biblioflow-mcp` `0.5.1` published to PyPI
  - **Browser extension stores (`R10`)**: Chrome Web Store and Firefox AMO packages/materials ready, manual upload & "Submit for review" **pending** maintainer action
  - **Announcements (`R11`–`R13`)**: not yet drafted/published in Phase 1 shadow mode

---

## 2. Step-by-Step Graph Walk (`R0` → `R14`)

| Step | Node | State Transition | Risk | Attempts | Cost | Guard Result & Actuals | Notice Fired? |
|---|---|---|---|---|---|---|---|
| 1 | **R0** (trigger) | `idle` → `running` | — | `R0=0/0` | `0/3, 0/1` | Maintainer initiated `v0.5.1` release cycle after `#325`–`#329` merged to `main`. | None (normal start) |
| 2 | **R1** (version/risk) | `running` | **Yellow** | `R1=0/1` | `0/3, 0/1` | `PATCH` bump (`0.5.0` → `0.5.1`), 0 DB migrations, 0 breaking API diffs. Classified **Yellow** (not Green) because `v0.5.1` is the **first-time PyPI publish** of `biblioflow-mcp` (`specs/release-graph.md` §2.2). | None |
| 3 | **R2** (release PR) | `running` | Yellow | `R2=0/2` | `0/3, 0/1` | PR `#330` opened on `release/v0.5.1`; `scripts/version.py set 0.5.1` synced all 10 versioned files; `CHANGELOG.md` `[0.5.1] - 2026-12-30` added; `mcp/README.md` switched to `uvx`/`pipx`. | None |
| 4 | **R3** (verification gate) | `running` | Yellow | `R3=0/2` | `0/3, 0/1` | Required CI checks (`ci.yml`, `api-compat.yml`, `changelog.yml`, `version`, `mcp`, `extension`, `private-info`) passed on `#330`. | None |
| 5 | **R4** (approval class) | `running` → **`waiting_human`** | Yellow | `R4=0/0` | `0/3, 0/1` | **Yellow** requires explicit maintainer sign-off before `R5` merge+tag (AUTONOMY level 3 preserved). | **YES — Immediate Stop #1** (`v0.5.1:R4:yellow_approval:1`) |
| 6 | **R4 → R5** (merge+tag) | `waiting_human` → `running` | Yellow | `R5=0/1` | `0/3, 0/1` | Maintainer merged `#330` (`dd3b6148`) and pushed annotated tag `v0.5.1` at `2026-12-30T07:05:28Z`. Tag CI (`version.py check --tag`) passed. | None (resume + normal progress) |
| 7 | **R6** (GitHub Release) | `running` | Yellow | `R6=0/1` | `0/3, 0/1` | GitHub Release `v0.5.1` created (`--latest`, attaching `install.sh` and `docs/api/openapi.json`). Fan-out to `R7`, `R8`, `R9`, `R10`. | None |
| 8 | **R9** (PyPI — gate hit) | `running` → **`waiting_human`** | Yellow | `R9=0/1` | `0/3, 0/1` | Tag push auto-started `publish-mcp.yml`; `build` job succeeded (`check-mcp-dist.py` passed); `publish` job paused at GitHub Environment `pypi` Required Reviewers gate. | **YES — Immediate Stop #2** (`v0.5.1:R9:pypi_env_approval:1`) |
| 9 | **R9** (PyPI — poll retry) | `waiting_human` (unchanged) | Yellow | `R9=0/1` | `0/3, 0/1` | Next periodic check observes `publish-mcp.yml` still waiting on `pypi` gate. `v0.5.1:R9:pypi_env_approval:1` already in `last_notified_keys`. | **Suppressed** (dedup rule §5.3) |
| 10 | **R9** (PyPI — approved) | `waiting_human` → `running` | Yellow | `R9=0/1` | `0/3, 0/1` | Maintainer clicked **Approve and deploy** on `pypi` environment; OIDC Trusted Publishing succeeded and `biblioflow-mcp` `0.5.1` went live on PyPI. | None (resolved) |
| 11 | **R7 / R8** (deploy & site) | `running` | Yellow | `R7=0/1`, `R8=0/2` | `0/3, 0/1` | `R7` (prod deploy + `/api/v1/readyz`) and `R8` (`biblioflow-web` `SITE.version` + `uvx` docs) tracked as maintainer-gated steps; if still open at end of day, rolled into the daily summary rather than firing separate chatter. | None (or single stop if blocked) |
| 12 | **R10** (store submit) | `running` → **`waiting_human`** | Yellow | `R10=0/2` | `0/3, 0/1` | Extension zips and store materials verified (`extension/store/`, `specs/extension-store-listing.md`), but manual upload & "Submit for review" on Chrome Web Store and Firefox AMO are **pending** maintainer action. | **YES — Immediate Stop #3** (`v0.5.1:R10:store_submit_pending:1`) |
| 13 | **R11** (announcement draft) | `running` *(simulated)* | Yellow | `R11=0/1` | `3/3, 0/1` | Once maintainer confirms whether to announce `v0.5.1` with stores noted as "pending" (or hold until `R10` submits), `R11` uses up to **3 LLM calls** (Discussions post, Official X post, Personal X draft-only pointer), checks links and `check-private-info.py` patterns, and passes to `R12`. | None |
| 14 | **R12** (approval) | `running` → **`waiting_human`** *(simulated)* | Yellow | `R12=0/1` | `3/3, 0/1` | Presents **one-tap approval** for Official X & GitHub Discussions, and **draft-only** copy for Personal X. | **YES — Immediate Stop #4** (`v0.5.1:R12:announcement_approval:1`) |
| 15 | **R13** (publish) | `waiting_human` → `running` *(simulated; no-op in Phase 1)* | Yellow | `R13=0/1` | `3/3, 0/1` | Would publish only one-tap-approved channels (Discussions / Official X). Personal X stays `draft_only_delivered` (never auto-posted). In Phase 1, strictly not executed. | None |
| 16 | **R14** (feedback routing) | `running` → `completed` *(simulated)* | Yellow | `R14=0/0` | `3/3, 0/1` | Routes post-release PyPI / install / store review feedback to Issues or Discussions Q&A; closes `release-state` Issue when post-release window ends. | None (final state in next daily 3-line summary) |

---

## 3. Simulated Notices That Would Have Fired

### 3.1 Immediate Stop Notices (max 5 lines each)

**Stop #1 — `R4` Yellow approval gate (before merge + tag):**
```text
[STOP][Release v0.5.1] node=R4 state=waiting_human risk=Yellow
Reason: First-time PyPI release (Yellow) requires maintainer sign-off before merge+tag.
Decision-needed: yes — approve merge of PR #330 and tag v0.5.1
Evidence: PR #330 (all required CI checks green)
Dedup-key: v0.5.1:R4:yellow_approval:1
```

**Stop #2 — `R9` PyPI `pypi` environment approval gate:**
```text
[STOP][Release v0.5.1] node=R9 state=waiting_human risk=Yellow
Reason: publish-mcp.yml build passed; publish job paused at GitHub Environment 'pypi' reviewer gate.
Decision-needed: yes — approve 'pypi' deployment in Actions for tag v0.5.1
Evidence: tag v0.5.1 (dd3b6148), publish-mcp.yml build=success
Dedup-key: v0.5.1:R9:pypi_env_approval:1
```

*(Subsequent periodic checks while awaiting PyPI approval: **0 notices** — suppressed by `Dedup-key: v0.5.1:R9:pypi_env_approval:1`.)*

**Stop #3 — `R10` Extension store submissions pending:**
```text
[STOP][Release v0.5.1] node=R10 state=waiting_human risk=Yellow
Reason: Chrome Web Store and Firefox AMO packages are verified, awaiting manual store upload and submit.
Decision-needed: yes — submit CWS/AMO packages or mark R10 deferred to proceed to R11
Evidence: specs/extension-store-listing.md, extension/store/ (lint/check/test green)
Dedup-key: v0.5.1:R10:store_submit_pending:1
```

**Stop #4 — `R12` Announcement approval (once `R11` runs):**
```text
[STOP][Release v0.5.1] node=R12 state=waiting_human risk=Yellow
Reason: Announcement drafts ready (budget 3/3+0/1); awaiting one-tap approval for official channels.
Decision-needed: yes — tap approve Official X / Discussions (or regenerate 1x / hold); Personal X is draft-only
Evidence: release-state Issue draft comment (private-info=pass, links=200)
Dedup-key: v0.5.1:R12:announcement_approval:1
```

### 3.2 Daily 3-Line Summary (end-of-day snapshot, 2026-12-30)

At the single daily report window on 2026-12-30 (after `v0.5.1` tag and PyPI approval, while CWS/AMO store submissions remain pending):

```text
[Release v0.5.1] state=waiting_human node=R10 risk=Yellow cost=0/3+0/1
Done/Evidence: PR #330 merged (dd3b6148), tag v0.5.1 pushed, PyPI biblioflow-mcp 0.5.1 approved & published
Next/Blocker: R10 -> R11 (CWS/AMO submit pending) | decision-needed=yes (submit stores or defer R10 to draft announcements)
```

---

## 4. Shadow Simulation Findings & Validation

| Check | Result | Notes |
|---|---|---|
| **Notice volume** | Pass | Across 16 steps (including repeated periodic polls), only **4** immediate stop notices (all genuinely requiring maintainer action) and **1** daily 3-line summary would have fired. Zero progress-spam notices. |
| **Deduplication** | Pass | Repeated polls during `R9` (`pypi` gate) and `R10` (store submission pending) produced 0 duplicate alerts. |
| **Channel policy (D3)** | Pass | Personal X remained strictly `draft_only_delivered`; Official X and Discussions paused at `R12` one-tap approval. |
| **LLM budget (D4)** | Pass | `R11` fit within `3/3` calls with `0/1` regeneration spare (`1` regeneration still available if `R12` requests a rewrite). |
| **AUTONOMY level 3 (D5)** | Pass | Existing merge, tag, Release, and `publish-mcp.yml` `pypi` environment approval flows operated unchanged; the graph only observed and structured state. |
| **Private info safety** | Pass | No hostnames, LAN IPs, local paths, emails, or secrets appear in any simulated Issue field or notice. |
