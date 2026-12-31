"""scripts/release_graph.py: transitions, approval gates, LLM budget and deduplicated stop notices of the
release-to-announcement graph (specs/release-graph.md section 6). Pure and offline: nothing is posted or published."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "release_graph.py"
if not SCRIPT.exists():  # the docker test run mounts only backend/; CI runs from the checkout
    pytest.skip("scripts/release_graph.py is not in this checkout", allow_module_level=True)

_spec = importlib.util.spec_from_file_location("release_graph", SCRIPT)
assert _spec and _spec.loader
rg = importlib.util.module_from_spec(_spec)
sys.modules["release_graph"] = rg  # dataclasses resolve annotations through sys.modules
_spec.loader.exec_module(rg)

TO_R4 = [{"type": "advance", "to": n} for n in ("R1", "R2", "R3", "R4")]


def _at(node: str, risk: str = "Green", **kw) -> object:
    return rg.ReleaseState(version="v0.5.2", risk=risk, state="running", node=node, **kw)


def _run(st, *events):
    notices = []
    for e in events:
        step = rg.apply(st, e)
        st = step.state
        if step.notice:
            notices.append(step.notice)
    return st, notices


def test_edges_cover_every_node_and_point_to_known_nodes() -> None:
    assert set(rg.EDGES) == set(rg.NODES) == set(rg.RETRY_LIMITS)
    for targets in rg.EDGES.values():
        assert set(targets) <= set(rg.NODES)


def test_green_release_walks_to_completion_without_notices() -> None:
    st = rg.ReleaseState(version="v0.5.2", risk="Green")
    path = ["R1", "R2", "R3", "R4", "R5", "R6", "R9", "R11"]
    st, notices = _run(st, *[{"type": "advance", "to": n} for n in path])
    st, more = _run(
        st,
        {"type": "llm"}, {"type": "llm"}, {"type": "llm"},
        {"type": "advance", "to": "R12"},
        {"type": "decide", "key": "approve_discussions", "value": "approved"},
        {"type": "advance", "to": "R13"},
    )
    assert rg.publish_plan(st) == {"official_x": "skip", "discussions": "approved", "personal_x": "draft_only"}
    st, last = _run(st, {"type": "publish", "channel": "discussions"}, {"type": "advance", "to": "R14"},
                    {"type": "complete"})
    assert st.state == "completed" and st.calls == 3
    assert notices == more == last == []


@pytest.mark.parametrize("bad", [("R0", "R2"), ("R4", "R6"), ("R12", "R14"), ("R14", "R0")])
def test_unknown_edges_are_refused(bad) -> None:
    with pytest.raises(rg.GraphError):
        rg.advance(_at(bad[0]), bad[1])


@pytest.mark.parametrize("risk", ["Yellow", "Red"])
def test_r4_waits_for_maintainer_go_and_notifies_once(risk) -> None:
    st, notices = _run(rg.ReleaseState(version="v0.5.2", risk=risk), *TO_R4, {"type": "advance", "to": "R5"})
    assert st.state == "waiting_human" and st.node == "R4"
    assert len(notices) == 1
    text = notices[0].text
    assert len(text.splitlines()) == 5
    assert "Decision-needed: yes" in text
    assert notices[0].dedup_key == "v0.5.2:R4:release_approval:1"
    with pytest.raises(rg.GraphError):  # cannot move while waiting
        rg.advance(st, "R5")


def test_same_stop_is_not_notified_twice_until_resumed() -> None:
    st = _at("R4", "Yellow")
    first = rg.advance(st, "R5")
    again = rg.apply(first.state, {"type": "stop", "code": "release_approval", "reason": "poll",
                                    "state": "waiting_human"})
    assert first.notice and again.notice is None
    resumed = rg.resume(again.state).state
    assert resumed.last_notified_keys == ()
    assert rg.advance(resumed, "R5").notice is not None  # re-armed


def test_new_attempt_or_new_code_rearms_the_notice() -> None:
    st = _at("R3")
    a = rg.apply(st, {"type": "stop", "code": "ci_failed", "reason": "backend failed", "evidence": "run 1"})
    b = rg.apply(a.state, {"type": "stop", "code": "image_scan_high", "reason": "new high"})
    assert a.notice.dedup_key == "v0.5.2:R3:ci_failed:1" and b.notice.dedup_key == "v0.5.2:R3:image_scan_high:1"
    retried = rg.retry(rg.resume(b.state).state).state
    c = rg.apply(retried, {"type": "stop", "code": "ci_failed", "reason": "backend failed again"})
    assert c.notice.dedup_key == "v0.5.2:R3:ci_failed:2"


def test_red_needs_approval_and_manual_smoke() -> None:
    st = _at("R4", "Red", decisions={"R4": "approved"})
    step = rg.advance(st, "R5")
    assert step.state.state == "waiting_human" and step.state.stop_code == "manual_smoke_missing"
    ok = rg.advance(replace(st, decisions={"R4": "approved", "R4_smoke": "done"}), "R5")
    assert ok.state.node == "R5" and ok.notice is None and "pending" not in ok.state.decisions


def test_r4_rework_goes_back_to_r2_and_clears_the_decision() -> None:
    with pytest.raises(rg.GraphError):
        rg.advance(_at("R4", "Yellow"), "R2")
    step = rg.advance(_at("R4", "Yellow", decisions={"R4": "rejected"}), "R2")
    assert step.state.node == "R2" and "R4" not in step.state.decisions
    blocked = rg.advance(_at("R4", "Green", decisions={"R4": "rejected"}), "R5")
    assert blocked.state.stop_code == "release_rejected"


def test_retry_limits_stop_with_retry_exhausted() -> None:
    st = _at("R3")
    st = rg.retry(st).state
    st = rg.retry(st).state
    assert st.attempts == {"R3": 2}
    step = rg.retry(st)
    assert step.state.state == "stopped" and step.state.stop_code == "retry_exhausted"
    assert rg.retry(_at("R4")).state.stop_code == "retry_exhausted"  # R4 has 0 retries


def test_llm_budget_is_three_calls_plus_one_regeneration() -> None:
    st = _at("R11")
    for _ in range(3):
        st = rg.charge_llm(st).state
    over = rg.charge_llm(st)
    assert over.state.stop_code == "budget_exhausted" and over.notice
    assert rg.charge_llm(st, regen=True).state.stop_code == "budget_exhausted"  # no R12 -> R11 yet
    st = rg.advance(st, "R12").state
    st = rg.advance(st, "R11").state
    assert st.regen == 1
    st = rg.charge_llm(st, regen=True).state
    assert st.calls == 4 and st.state == "running"
    assert rg.charge_llm(st, regen=True).state.stop_code == "budget_exhausted"
    back = rg.advance(rg.advance(st, "R12").state, "R11")
    assert back.state.state == "waiting_human" and back.state.regen == 1  # second regeneration refused


def test_llm_outside_r11_and_entering_r11_over_budget_stop() -> None:
    assert rg.charge_llm(_at("R6")).state.stop_code == "scope_violation"
    assert rg.advance(_at("R6", calls=3), "R11").state.stop_code == "budget_exhausted"


def test_personal_x_is_draft_only() -> None:
    st = _at("R12")
    step = rg.decide(st, "approve_personal_x", "approved")
    assert step.state.stop_code == "scope_violation" and "approve_personal_x" not in step.state.decisions
    r13 = _at("R13", decisions={"approve_official_x": "approved"})
    assert rg.request_publish(r13, "personal_x").state.stop_code == "scope_violation"
    assert rg.request_publish(r13, "discussions").state.stop_code == "scope_violation"  # not approved
    assert rg.request_publish(r13, "official_x").notice is None


def test_r12_gates_hold_and_missing_approval() -> None:
    waiting = rg.advance(_at("R12"), "R13")
    assert waiting.state.state == "waiting_human" and waiting.state.stop_code == "announcement_approval"
    held = rg.advance(_at("R12", decisions={"R12": "hold"}), "R13")
    assert held.state.state == "stopped" and held.state.stop_code == "announcement_hold"


def test_rollback_is_terminal() -> None:
    step = rg.apply(_at("R7"), {"type": "stop", "code": "migration_failed", "reason": "deploy failed",
                                "rollback": True, "decision_needed": "follow RELEASING.md#rolling-back"})
    assert step.state.state == "rolled_back"
    assert "Decision-needed: yes — follow RELEASING.md#rolling-back" in step.notice.text
    with pytest.raises(rg.GraphError):
        rg.resume(step.state)
    with pytest.raises(rg.GraphError):
        rg.advance(step.state, "R11")


@pytest.mark.parametrize(
    "event",
    [
        {"type": "stop", "code": "Bad Code", "reason": "x"},
        {"type": "stop", "code": "ok", "reason": "x", "state": "running"},
        {"type": "nope"},
        {"type": "complete"},
    ],
)
def test_malformed_events_are_refused(event) -> None:
    with pytest.raises(rg.GraphError):
        rg.apply(_at("R3"), event)


@pytest.mark.parametrize("version", ["0.5.2", "v0.5", "v0.5.2-beta", "v0.5.2\n"])
def test_bad_versions_are_refused(version) -> None:
    with pytest.raises(rg.GraphError):
        rg.ReleaseState(version=version, risk="Green")


def test_notices_stay_within_line_limits_with_multiline_input() -> None:
    step = rg.apply(_at("R9"), {"type": "stop", "code": "pypi_env_approval", "reason": "a\nb\nc",
                                "evidence": "run\n123", "decision_needed": "approve\nthe pypi environment"})
    assert len(step.notice.text.splitlines()) == 5
    daily = rg.apply(step.state, {"type": "daily", "done": "tag\npushed"}).notice.text.splitlines()
    assert len(daily) == 3
    assert daily[0] == "[Release v0.5.2] state=stopped node=R9 risk=Green cost=0/3+0/1"
    assert daily[2] == "Next/Blocker: R9 -> R11 | decision-needed=no (none)"


def test_daily_shows_the_pending_decision_while_waiting() -> None:
    st = rg.advance(_at("R12"), "R13").state
    line3 = rg.render_daily(st).splitlines()[2]
    assert line3.startswith("Next/Blocker: R12 -> R13/R11 | decision-needed=yes (approve official X")


def test_replay_cli_prints_notices(tmp_path: Path) -> None:
    doc = {"version": "v0.5.2", "risk": "Yellow",
           "events": [*TO_R4, {"type": "advance", "to": "R5"}, {"type": "advance", "to": "R5"}]}
    f = tmp_path / "events.json"
    f.write_text(json.dumps(doc), encoding="utf-8")
    res = subprocess.run([sys.executable, str(SCRIPT), "replay", str(f)], capture_output=True, text=True, check=False)
    assert res.returncode == 2 and "resume" in res.stderr  # second advance while waiting is refused
    doc["events"].pop()
    f.write_text(json.dumps(doc), encoding="utf-8")
    res = subprocess.run([sys.executable, str(SCRIPT), "replay", str(f)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    assert res.stdout.count("[STOP]") == 1
    assert res.stdout.rstrip().endswith("# final: state=waiting_human node=R4 cost=0/3+0/1")
