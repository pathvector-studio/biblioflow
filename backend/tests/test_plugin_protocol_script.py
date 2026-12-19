"""scripts/plugin_protocol.py: the snapshot is current, and `diff` follows the directions of
specs/plugin-stage2-metadata.md 7 (the request is read by plugins, the response by BiblioFlow)."""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "plugin_protocol.py"
SNAPSHOT = ROOT / "docs" / "api" / "plugin-protocol.json"
if not SCRIPT.exists():  # the docker test run mounts only backend/; CI runs from the checkout
    pytest.skip("scripts/plugin_protocol.py is not in this checkout", allow_module_level=True)

_spec = importlib.util.spec_from_file_location("plugin_protocol_script", SCRIPT)
assert _spec and _spec.loader
pp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pp)


@pytest.fixture
def base():
    return json.loads(SNAPSHOT.read_text(encoding="utf-8"))


def defs(doc):
    return doc["$defs"]


def req(doc):
    return defs(doc)["MetadataPluginRequest"]


def result(doc):
    return defs(doc)["MetadataPluginResult"]


def changed(base, mutate):
    new = copy.deepcopy(base)
    mutate(new)
    return pp.diff(base, new)


def test_identical_is_clean(base):
    assert pp.diff(base, copy.deepcopy(base)) == ([], [])


# --- request: BiblioFlow sends, plugins read ---------------------------------------------------------------------


def test_request_property_removed_is_breaking(base):
    def mutate(d):
        req(d)["properties"].pop("limit")
        req(d)["required"].remove("limit")

    breaking, _ = changed(base, mutate)
    assert any("request.limit" in b and "removed" in b for b in breaking)


def test_request_type_changed_is_breaking(base):
    breaking, _ = changed(base, lambda d: req(d)["properties"]["limit"].update(type="string"))
    assert any("request.limit" in b and "type changed" in b for b in breaking)


def test_request_property_becoming_optional_is_breaking(base):
    breaking, _ = changed(base, lambda d: req(d)["required"].remove("query"))
    assert any("request.query" in b and "no longer required" in b for b in breaking)


def test_request_kind_value_removed_is_breaking(base):
    breaking, _ = changed(base, lambda d: req(d)["properties"]["kind"]["enum"].remove("title"))
    assert any("request.kind" in b and '"title"' in b for b in breaking)


def test_request_new_required_property_is_breaking(base):
    def mutate(d):
        req(d)["properties"]["mailto"] = {"type": "string"}
        req(d)["required"].append("mailto")

    breaking, _ = changed(base, mutate)
    assert any("request.mailto" in b and "new required" in b for b in breaking)


def test_request_version_bump_is_breaking(base):
    breaking, _ = changed(base, lambda d: req(d)["properties"]["version"].update(const="2", default="2"))
    assert any("request.version" in b for b in breaking)


def test_request_optional_property_and_kind_value_added_are_compatible(base):
    def mutate(d):
        req(d)["properties"]["hint"] = {"anyOf": [{"type": "string"}, {"type": "null"}]}
        req(d)["properties"]["kind"]["enum"].append("isbn")

    breaking, compatible = changed(base, mutate)
    assert breaking == []
    assert any("request.hint" in c and "added" in c for c in compatible)


def test_request_bounds_widened_is_compatible(base):
    breaking, _ = changed(base, lambda d: req(d)["properties"]["query"].update(maxLength=1000))
    assert breaking == []


# --- response: plugins send, BiblioFlow reads -------------------------------------------------------------------


def test_response_new_required_property_is_breaking(base):
    def mutate(d):
        result(d)["properties"]["source_url"] = {"type": "string"}
        result(d)["required"].append("source_url")

    breaking, _ = changed(base, mutate)
    assert any("source_url" in b and "new required" in b for b in breaking)


def test_response_property_becoming_required_is_breaking(base):
    breaking, _ = changed(base, lambda d: result(d)["required"].append("doi"))
    assert any(".doi" in b and "became required" in b for b in breaking)


def test_response_type_narrowed_is_breaking(base):
    # year: integer | null -> integer (a plugin sending null is now rejected)
    breaking, _ = changed(base, lambda d: result(d)["properties"].update(year={"type": "integer", "minimum": 1, "maximum": 9999}))
    assert any(".year" in b and "type changed" in b for b in breaking)


def test_response_bound_tightened_is_breaking(base):
    def mutate(d):
        result(d)["properties"]["title"]["maxLength"] = 500
        result(d)["properties"]["year"]["anyOf"][0]["minimum"] = 1000
        result(d)["properties"]["authors"]["maxItems"] = 100

    breaking, _ = changed(base, mutate)
    for what in (".title: maxLength", ".year: minimum", ".authors: maxItems"):
        assert any(what in b for b in breaking), (what, breaking)


def test_response_pattern_added_is_breaking(base):
    breaking, _ = changed(base, lambda d: result(d)["properties"]["venue"]["anyOf"][0].update(pattern="^[A-Z]"))
    assert any(".venue" in b and "pattern" in b for b in breaking)


def test_response_unknown_properties_rejected_is_breaking(base):
    breaking, _ = changed(base, lambda d: result(d).update(additionalProperties=False))
    assert any("unknown properties" in b for b in breaking)


def test_response_optional_property_added_and_bounds_widened_are_compatible(base):
    def mutate(d):
        result(d)["properties"]["isbn"] = {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None}
        result(d)["properties"]["venue"]["anyOf"][0]["maxLength"] = 1000
        result(d)["required"] = []  # title no longer required: accepts more

    breaking, compatible = changed(base, mutate)
    assert breaking == []
    assert any(".isbn" in c for c in compatible)


def test_response_property_dropped_is_compatible(base):
    """BiblioFlow stops reading a field: plugins that send it are ignored, not rejected."""
    breaking, _ = changed(base, lambda d: result(d)["properties"].pop("publisher"))
    assert breaking == []


def test_request_or_response_removed_is_breaking(base):
    breaking, _ = changed(base, lambda d: d.pop("response"))
    assert breaking == ["response: removed"]


# --- the command and the snapshot -------------------------------------------------------------------------------


def test_diff_command_exit_code(tmp_path, base):
    new = copy.deepcopy(base)
    req(new)["required"].remove("kind")
    (tmp_path / "old.json").write_text(json.dumps(base))
    (tmp_path / "new.json").write_text(json.dumps(new))
    (tmp_path / "bad.json").write_text("not json")
    run = [sys.executable, "-I", str(SCRIPT), "diff"]
    r = subprocess.run([*run, str(tmp_path / "old.json"), str(tmp_path / "new.json")], capture_output=True, text=True)
    assert r.returncode == 1 and "Breaking changes: 1" in r.stdout
    r = subprocess.run([*run, str(tmp_path / "old.json"), str(tmp_path / "old.json")], capture_output=True, text=True)
    assert r.returncode == 0 and "Breaking changes: 0" in r.stdout
    r = subprocess.run([*run, str(tmp_path / "old.json"), str(tmp_path / "bad.json")], capture_output=True, text=True)
    assert r.returncode == 2


def test_snapshot_matches_code_regardless_of_environment():
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "VIRTUAL_ENV", "SYSTEMROOT")}
    env.update(ENABLE_DOCS="true", MAX_UPLOAD_MB="7", DATABASE_URL="postgresql+asyncpg://x:y@db/z")
    r = subprocess.run([sys.executable, str(SCRIPT), "check"], capture_output=True, text=True, env=env, cwd=ROOT / "backend")
    assert r.returncode == 0, r.stdout + r.stderr


def test_snapshot_shape(base):
    text = SNAPSHOT.read_text(encoding="utf-8")
    assert text == pp.oa.dumps(base)
    assert base["version"] == "1"
    assert base["request"] == {"$ref": "#/$defs/MetadataPluginRequest"}
    assert base["response"] == {"$ref": "#/$defs/MetadataPluginResponse"}
    assert set(req(base)["properties"]) == set(req(base)["required"]) == {"version", "query", "kind", "limit"}
    assert result(base)["required"] == ["title"]
    assert "additionalProperties" not in result(base)  # unknown properties are ignored, not rejected
