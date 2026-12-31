#!/usr/bin/env python3
"""Release-to-announcement graph: offline state-transition core (Phase 2 preparation).

See specs/release-graph.md (section 6). This module is pure: it takes a state and an event and returns the next
state plus at most one notice. It never calls GitHub, an LLM, X, PyPI or a store, never tags, deploys or posts.
R13 only produces a *publish plan* (which channels a maintainer approved); Personal X is always draft-only.

CLI (replay a recorded shadow run, print the notices that would be emitted):

    python3 scripts/release_graph.py replay events.json

events.json: {"version": "v0.5.2", "risk": "Green", "events": [{"type": "advance", "to": "R1"}, ...]}
Event types: advance(to), decide(key, value), stop(code, reason, evidence?, decision_needed?, rollback?),
retry, resume, llm(regen?), publish(channel), complete, daily(done?).
The parallel R7-R10 branches are linearized here (one current node); per-branch status stays in the Issue evidence.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

STATES = ("idle", "running", "waiting_human", "stopped", "completed", "rolled_back")
STOP_STATES = ("waiting_human", "stopped", "rolled_back")
TERMINAL_STATES = ("completed", "rolled_back")
RISKS = ("Green", "Yellow", "Red")
NODES = tuple(f"R{i}" for i in range(15))

# Section 3, "Next Edge(s)". R14 is terminal (a follow-up PATCH opens a new state Issue).
EDGES: dict[str, tuple[str, ...]] = {
    "R0": ("R1",),
    "R1": ("R2",),
    "R2": ("R3",),
    "R3": ("R4",),
    "R4": ("R5", "R2"),
    "R5": ("R6",),
    "R6": ("R7", "R8", "R9", "R10", "R11"),
    "R7": ("R11",),
    "R8": ("R11",),
    "R9": ("R11",),
    "R10": ("R11",),
    "R11": ("R12",),
    "R12": ("R13", "R11"),
    "R13": ("R14",),
    "R14": (),
}

# Section 3, "Retry Limit".
RETRY_LIMITS: dict[str, int] = {
    "R0": 0, "R1": 1, "R2": 2, "R3": 2, "R4": 0, "R5": 1, "R6": 1, "R7": 1,
    "R8": 2, "R9": 1, "R10": 2, "R11": 1, "R12": 1, "R13": 1, "R14": 0,
}

LLM_CALL_CAP = 3
LLM_REGEN_CAP = 1

# D3: channels a maintainer can one-tap approve. Personal X is never publishable.
APPROVABLE_CHANNELS = ("official_x", "discussions")
DRAFT_ONLY_CHANNELS = ("personal_x",)

VERSION_RE = re.compile(r"^v\d+\.\d+\.\d+(-rc\.\d+)?$")
STOP_CODE_RE = re.compile(r"^[a-z][a-z0-9_]{0,47}$")


class GraphError(ValueError):
    """An event that the graph refuses outright (malformed input, not a guard failure)."""


@dataclass(frozen=True)
class ReleaseState:
    version: str
    risk: str
    state: str = "idle"
    node: str = "R0"
    attempts: dict[str, int] = field(default_factory=dict)
    calls: int = 0
    regen: int = 0
    decisions: dict[str, str] = field(default_factory=dict)
    stop_code: str | None = None
    last_notified_keys: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not VERSION_RE.fullmatch(self.version):
            raise GraphError(f"version must look like vX.Y.Z or vX.Y.Z-rc.N: {self.version!r}")
        if self.risk not in RISKS:
            raise GraphError(f"risk must be one of {RISKS}: {self.risk!r}")
        if self.state not in STATES:
            raise GraphError(f"unknown state {self.state!r}")
        if self.node not in NODES:
            raise GraphError(f"unknown node {self.node!r}")

    def attempt(self) -> int:
        return self.attempts.get(self.node, 0) + 1


@dataclass(frozen=True)
class Notice:
    kind: str  # "stop" | "daily"
    text: str
    dedup_key: str | None = None


@dataclass(frozen=True)
class Step:
    state: ReleaseState
    notice: Notice | None = None


# --- notices -----------------------------------------------------------------------------------------------------


def _one_line(text: str) -> str:
    return " ".join(str(text).split())


def dedup_key(st: ReleaseState, stop_code: str) -> str:
    return f"{st.version}:{st.node}:{stop_code}:{st.attempt()}"


def render_stop(st: ReleaseState, stop_code: str, reason: str, decision: str | None, evidence: str) -> str:
    """Section 5.2: at most 5 lines."""
    needed = "yes" if decision else "no"
    action = decision or "no decision; auto-retry/investigate"
    lines = [
        f"[STOP][Release {st.version}] node={st.node} state={st.state} risk={st.risk}",
        f"Reason: {_one_line(reason)}",
        f"Decision-needed: {needed} — {_one_line(action)}",
        f"Evidence: {_one_line(evidence) or 'none'}",
        f"Dedup-key: {dedup_key(st, stop_code)}",
    ]
    return "\n".join(lines)


def render_daily(st: ReleaseState, done: str = "") -> str:
    """Section 5.1: exactly 3 lines."""
    nxt = EDGES[st.node]
    edge = f"{st.node} -> {'/'.join(nxt)}" if nxt and st.state not in TERMINAL_STATES else "terminal"
    pending = st.decisions.get("pending")
    waiting = st.state == "waiting_human"
    lines = [
        f"[Release {st.version}] state={st.state} node={st.node} risk={st.risk} "
        f"cost={st.calls}/{LLM_CALL_CAP}+{st.regen}/{LLM_REGEN_CAP}",
        f"Done/Evidence: {_one_line(done) or 'none'}",
        f"Next/Blocker: {edge} | decision-needed={'yes' if waiting else 'no'} "
        f"({_one_line(pending) if waiting and pending else 'none'})",
    ]
    return "\n".join(lines)


def _halt(
    st: ReleaseState,
    stop_code: str,
    reason: str,
    *,
    state: str = "stopped",
    decision: str | None = None,
    evidence: str = "",
) -> Step:
    """Enter a stop state and emit a stop notice unless the same dedup key was already notified (section 5.3)."""
    if not STOP_CODE_RE.fullmatch(stop_code):
        raise GraphError(f"stop_code must be a lowercase slug: {stop_code!r}")
    if state not in STOP_STATES:
        raise GraphError(f"stop state must be one of {STOP_STATES}: {state!r}")
    decisions = dict(st.decisions)
    if decision:
        decisions["pending"] = decision
    st = replace(st, state=state, stop_code=stop_code, decisions=decisions)
    key = dedup_key(st, stop_code)
    if key in st.last_notified_keys:
        return Step(st)
    text = render_stop(st, stop_code, reason, decision, evidence)
    st = replace(st, last_notified_keys=(*st.last_notified_keys, key))
    return Step(st, Notice("stop", text, key))


# --- guards ------------------------------------------------------------------------------------------------------


def _gate(st: ReleaseState, to: str) -> Step | None:
    """Approval gates and entry guards. Returns a stop Step if the edge may not be taken now."""
    d = st.decisions
    if st.node == "R4" and to == "R5":
        if d.get("R4") == "rejected":
            return _halt(st, "release_rejected", "maintainer rejected the release at R4",
                         state="waiting_human", decision="rework via R4 -> R2 or close the release")
        if st.risk != "Green" and d.get("R4") != "approved":
            return _halt(st, "release_approval", f"{st.risk} release needs explicit maintainer Go at R4",
                         state="waiting_human", decision=f"approve or reject {st.version} ({st.risk})")
        if st.risk == "Red" and d.get("R4_smoke") != "done":
            return _halt(st, "manual_smoke_missing", "Red release needs the manual smoke record (release-smoke.md)",
                         state="waiting_human", decision="record manual smoke in specs/release-smoke.md")
    if st.node == "R4" and to == "R2" and d.get("R4") not in ("rejected", "rework"):
        raise GraphError("R4 -> R2 needs decision R4=rejected or R4=rework")
    if to == "R11" and st.node != "R12" and st.calls >= LLM_CALL_CAP:
        return _halt(st, "budget_exhausted", "LLM budget exhausted before drafting announcements")
    if st.node == "R12" and to == "R11":
        if st.regen >= LLM_REGEN_CAP:
            return _halt(st, "budget_exhausted", "regeneration already used (3 calls + 1 regen cap)",
                         state="waiting_human", decision="approve the current drafts or hold")
    if st.node == "R12" and to == "R13":
        if d.get("R12") == "hold":
            return _halt(st, "announcement_hold", "maintainer put the announcements on hold")
        if not any(d.get(f"approve_{c}") == "approved" for c in APPROVABLE_CHANNELS):
            return _halt(st, "announcement_approval", "announcement drafts await one-tap approval",
                         state="waiting_human",
                         decision="approve official X and/or Discussions drafts, regenerate, or hold")
    return None


# --- events ------------------------------------------------------------------------------------------------------


def advance(st: ReleaseState, to: str) -> Step:
    if st.state in TERMINAL_STATES:
        raise GraphError(f"release is {st.state}; open a new state Issue instead")
    if st.state in ("waiting_human", "stopped"):
        raise GraphError(f"release is {st.state} at {st.node}; resolve it and send 'resume' first")
    if to not in EDGES.get(st.node, ()):
        raise GraphError(f"no edge {st.node} -> {to}")
    blocked = _gate(st, to)
    if blocked:
        return blocked
    decisions = {k: v for k, v in st.decisions.items() if k != "pending"}
    if st.node == "R12" and to == "R11":
        st = replace(st, regen=st.regen + 1)
    if st.node == "R4" and to == "R2":
        decisions.pop("R4", None)
    return Step(replace(st, node=to, state="running", stop_code=None, decisions=decisions))


def decide(st: ReleaseState, key: str, value: str) -> Step:
    if key.startswith("approve_") and key[len("approve_"):] in DRAFT_ONLY_CHANNELS:
        return _halt(st, "scope_violation", f"{key} is not allowed: personal X is draft-only")
    decisions = dict(st.decisions)
    decisions[key] = value
    return Step(replace(st, decisions=decisions))


def resume(st: ReleaseState) -> Step:
    """Leave waiting_human/stopped. Re-arms notices for this node (section 5.3 rule 3)."""
    if st.state not in ("waiting_human", "stopped"):
        raise GraphError(f"nothing to resume from {st.state}")
    prefix = f"{st.version}:{st.node}:"
    keys = tuple(k for k in st.last_notified_keys if not k.startswith(prefix))
    return Step(replace(st, state="running", stop_code=None, last_notified_keys=keys))


def retry(st: ReleaseState) -> Step:
    used = st.attempts.get(st.node, 0)
    if used >= RETRY_LIMITS[st.node]:
        return _halt(st, "retry_exhausted", f"retry limit {RETRY_LIMITS[st.node]} reached at {st.node}",
                     decision=f"investigate {st.node} manually")
    attempts = dict(st.attempts)
    attempts[st.node] = used + 1
    return Step(replace(st, attempts=attempts, state="running", stop_code=None))


def charge_llm(st: ReleaseState, *, regen: bool = False) -> Step:
    """Count one LLM call before it is made (D4). Over the cap, stop instead of calling."""
    if st.node != "R11":
        return _halt(st, "scope_violation", f"LLM call outside the drafting node ({st.node})")
    if regen:
        # A regeneration call is only possible after the single R12 -> R11 edge, and only once.
        if st.regen < 1 or st.calls >= LLM_CALL_CAP + st.regen:
            return _halt(st, "budget_exhausted", "LLM regeneration over the 3 calls + 1 regen cap")
        return Step(replace(st, calls=st.calls + 1))
    if st.calls >= LLM_CALL_CAP:
        return _halt(st, "budget_exhausted", "LLM calls over the 3 calls + 1 regen cap")
    return Step(replace(st, calls=st.calls + 1))


def publish_plan(st: ReleaseState) -> dict[str, str]:
    """R13 as a plan only: which channel *would* be published. Nothing is sent from this module."""
    if st.node != "R13" or st.state != "running":
        raise GraphError("publish plan exists only while running at R13")
    plan = {c: ("approved" if st.decisions.get(f"approve_{c}") == "approved" else "skip")
            for c in APPROVABLE_CHANNELS}
    plan.update(dict.fromkeys(DRAFT_ONLY_CHANNELS, "draft_only"))
    return plan


def request_publish(st: ReleaseState, channel: str) -> Step:
    if channel in DRAFT_ONLY_CHANNELS:
        return _halt(st, "scope_violation", f"attempt to publish to {channel} (draft-only)")
    if channel not in APPROVABLE_CHANNELS:
        raise GraphError(f"unknown channel {channel!r}")
    if publish_plan(st)[channel] != "approved":
        return _halt(st, "scope_violation", f"attempt to publish to {channel} without approval")
    return Step(st)


def apply(st: ReleaseState, event: dict) -> Step:
    kind = event.get("type")
    if kind == "advance":
        if st.state == "idle":
            st = replace(st, state="running")
        return advance(st, str(event["to"]))
    if kind == "decide":
        return decide(st, str(event["key"]), str(event["value"]))
    if kind == "stop":
        rollback = bool(event.get("rollback"))
        return _halt(st, str(event["code"]), str(event["reason"]),
                     state="rolled_back" if rollback else str(event.get("state", "stopped")),
                     decision=event.get("decision_needed"), evidence=str(event.get("evidence", "")))
    if kind == "resume":
        return resume(st)
    if kind == "retry":
        return retry(st)
    if kind == "llm":
        return charge_llm(st, regen=bool(event.get("regen")))
    if kind == "publish":
        return request_publish(st, str(event["channel"]))
    if kind == "complete":
        if st.node != "R14":
            raise GraphError("only R14 can complete the release")
        return Step(replace(st, state="completed"))
    if kind == "daily":
        return Step(st, Notice("daily", render_daily(st, str(event.get("done", "")))))
    raise GraphError(f"unknown event type {kind!r}")


def replay(doc: dict) -> tuple[ReleaseState, list[Notice]]:
    st = ReleaseState(version=str(doc["version"]), risk=str(doc["risk"]))
    notices: list[Notice] = []
    for event in doc.get("events", []):
        step = apply(st, event)
        st = step.state
        if step.notice:
            notices.append(step.notice)
    return st, notices


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("replay", help="replay a JSON event log and print the notices it would emit")
    rp.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    try:
        doc = json.loads(args.file.read_text(encoding="utf-8"))
        st, notices = replay(doc)
    except (OSError, json.JSONDecodeError, KeyError, GraphError) as exc:
        print(f"release_graph: {exc}", file=sys.stderr)
        return 2
    for n in notices:
        print(n.text)
        print()
    print(f"# final: state={st.state} node={st.node} cost={st.calls}/{LLM_CALL_CAP}+{st.regen}/{LLM_REGEN_CAP}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
