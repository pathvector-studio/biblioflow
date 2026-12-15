"""scripts/openapi.py: the snapshot is deterministic and current, and `diff` classifies changes (specs/v1-compat.md)."""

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
SCRIPT = ROOT / "scripts" / "openapi.py"
if not SCRIPT.exists():  # the docker test run mounts only backend/; CI runs from the checkout
    pytest.skip("scripts/openapi.py is not in this checkout", allow_module_level=True)

_spec = importlib.util.spec_from_file_location("openapi_script", SCRIPT)
assert _spec and _spec.loader
oa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(oa)


# --------------------------------------------------------------------------------------------------------------
# A small FastAPI-shaped document to mutate.

BASE = {
    "openapi": "3.1.0",
    "info": {"title": "t", "version": "1"},
    "paths": {
        "/api/v1/papers/light": {
            "get": {
                "parameters": [
                    {"name": "q", "in": "query", "required": False, "schema": {"anyOf": [{"type": "string"}, {"type": "null"}]}},
                    {"name": "limit", "in": "query", "required": False, "schema": {"type": "integer"}},
                    {
                        "name": "status",
                        "in": "query",
                        "required": False,
                        "schema": {"anyOf": [{"$ref": "#/components/schemas/Status"}, {"type": "null"}]},
                    },
                ],
                "responses": {
                    "200": {
                        "content": {
                            "application/json": {"schema": {"type": "array", "items": {"$ref": "#/components/schemas/PaperLight"}}}
                        }
                    },
                    "422": {"content": {"application/json": {"schema": {"type": "object"}}}},
                },
            }
        },
        "/api/v1/papers": {
            "post": {
                "requestBody": {
                    "required": True,
                    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/PaperCreate"}}},
                },
                "responses": {
                    "201": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/PaperLight"}}}}
                },
            }
        },
    },
    "components": {
        "schemas": {
            "Status": {"type": "string", "enum": ["unread", "reading", "read", "wishlist"]},
            "PaperLight": {
                "type": "object",
                "required": ["id", "title", "year"],
                "properties": {
                    "id": {"type": "string", "format": "uuid"},
                    "title": {"type": "string"},
                    "year": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
                    "tags": {"type": "array", "items": {"$ref": "#/components/schemas/Tag"}},
                },
            },
            "Tag": {"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}}},
            "Event": {
                "type": "object",
                "required": ["id", "type", "subject_id"],
                "properties": {
                    "id": {"type": "string", "format": "uuid"},
                    "type": {"type": "string", "enum": ["paper.created", "paper.trashed"]},
                    "subject_id": {"type": "string", "format": "uuid"},
                },
            },
            "PaperCreate": {
                "type": "object",
                "required": ["title"],
                "properties": {
                    "title": {"type": "string"},
                    "year": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
                    "status": {"$ref": "#/components/schemas/Status"},
                },
            },
        }
    },
    "webhooks": {
        name: {
            "post": {
                "requestBody": {
                    "required": True,
                    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Event"}}},
                },
                "responses": {"204": {"description": "ok"}},
            }
        }
        for name in ("paper.created", "paper.trashed")
    },
}


def changed(mutate) -> tuple[list[str], list[str]]:
    new = copy.deepcopy(BASE)
    mutate(new)
    return oa.diff(BASE, new)


def light(doc):
    return doc["paths"]["/api/v1/papers/light"]["get"]


def schemas(doc):
    return doc["components"]["schemas"]


def assert_breaking(mutate, fragment: str) -> None:
    breaking, _ = changed(mutate)
    assert any(fragment in line for line in breaking), breaking


def test_identical_is_clean():
    assert oa.diff(BASE, copy.deepcopy(BASE)) == ([], [])


# --- breaking (one test per rule in R2) -----------------------------------------------------------------------


def test_path_removed():
    assert_breaking(lambda d: d["paths"].pop("/api/v1/papers/light"), "GET /api/v1/papers/light: removed")


def test_method_removed():
    def m(d):
        d["paths"]["/api/v1/papers"]["get"] = d["paths"]["/api/v1/papers"].pop("post")

    breaking, compatible = changed(m)
    assert "POST /api/v1/papers: removed" in breaking
    assert "GET /api/v1/papers: added" in compatible


def test_response_property_removed():
    assert_breaking(lambda d: schemas(d)["PaperLight"]["properties"].pop("title"), "[].title: response property removed")


def test_response_property_removed_in_nested_ref():
    assert_breaking(lambda d: schemas(d)["Tag"]["properties"].pop("name"), "[].tags[].name: response property removed")


def test_response_property_type_changed():
    def m(d):
        schemas(d)["PaperLight"]["properties"]["title"] = {"type": "array", "items": {"type": "string"}}

    assert_breaking(m, "[].title: response type changed from string to array")


def test_response_property_became_nullable():
    def m(d):
        schemas(d)["PaperLight"]["properties"]["title"] = {"anyOf": [{"type": "string"}, {"type": "null"}]}

    assert_breaking(m, "[].title: response type changed")


def test_response_property_required_to_optional():
    assert_breaking(lambda d: schemas(d)["PaperLight"]["required"].remove("year"), "[].year: response property no longer required")


def test_new_required_parameter():
    def m(d):
        light(d)["parameters"].append({"name": "workspace_id", "in": "query", "required": True, "schema": {"type": "string"}})

    assert_breaking(m, "query parameter 'workspace_id': new required parameter")


def test_new_required_request_property():
    def m(d):
        schemas(d)["PaperCreate"]["properties"]["doi"] = {"type": "string"}
        schemas(d)["PaperCreate"]["required"].append("doi")

    assert_breaking(m, "request body (application/json).doi: new required request property")


def test_new_required_request_body():
    def m(d):
        light(d)["requestBody"] = {"required": True, "content": {"application/json": {"schema": {"type": "object"}}}}

    assert_breaking(m, "GET /api/v1/papers/light request body: new required body")


def test_parameter_type_changed():
    assert_breaking(lambda d: light(d)["parameters"][1].update(schema={"type": "string"}), "'limit': request type changed")


def test_parameter_narrowed_drops_null():
    assert_breaking(lambda d: light(d)["parameters"][0].update(schema={"type": "string"}), "'q': request type changed")


def test_parameter_optional_to_required():
    assert_breaking(lambda d: light(d)["parameters"][1].update(required=True), "'limit': became required")


def test_request_property_type_changed():
    assert_breaking(lambda d: schemas(d)["PaperCreate"]["properties"].update(year={"type": "string"}), ".year: request type changed")


def test_request_property_optional_to_required():
    assert_breaking(lambda d: schemas(d)["PaperCreate"]["required"].append("year"), ".year: request property became required")


def test_request_enum_value_removed_in_parameter():
    assert_breaking(lambda d: schemas(d)["Status"]["enum"].remove("wishlist"), "'status': enum value(s) \"wishlist\" no longer accepted")


def test_request_enum_value_removed_in_body():
    def m(d):
        schemas(d)["Status"]["enum"].remove("reading")

    breaking, _ = changed(m)
    assert any(".status: enum value(s) \"reading\"" in line for line in breaking), breaking


def test_success_status_code_removed():
    def m(d):
        responses = d["paths"]["/api/v1/papers"]["post"]["responses"]
        responses["200"] = responses.pop("201")

    breaking, compatible = changed(m)
    assert "POST /api/v1/papers response 201: success status code removed" in breaking
    assert "POST /api/v1/papers response 200: success status code added" in compatible


def test_schema_renamed_with_same_shape_is_not_breaking():
    def m(d):
        schemas(d)["PaperSummary"] = schemas(d).pop("PaperLight")
        text = json.dumps(d).replace("#/components/schemas/PaperLight", "#/components/schemas/PaperSummary")
        d.clear()
        d.update(json.loads(text))

    assert changed(m) == ([], [])


# --- compatible -----------------------------------------------------------------------------------------------


def test_additions_are_compatible():
    def m(d):
        d["paths"]["/api/v1/papers/new"] = {"get": {"responses": {"200": {"content": {}}}}}
        light(d)["parameters"].append({"name": "sort", "in": "query", "required": False, "schema": {"type": "string"}})
        schemas(d)["PaperLight"]["properties"]["venue"] = {"type": "string"}
        schemas(d)["PaperCreate"]["properties"]["venue"] = {"type": "string"}
        schemas(d)["Status"]["enum"].append("archived")  # a new accepted value
        light(d)["parameters"][1]["schema"] = {"anyOf": [{"type": "integer"}, {"type": "null"}]}  # widened request type
        schemas(d)["PaperLight"]["required"].append("tags")  # response: optional -> required

    breaking, compatible = changed(m)
    assert breaking == []
    assert "GET /api/v1/papers/new: added" in compatible
    assert any("'sort': optional parameter added" in c for c in compatible)
    assert any("[].venue: response property added" in c for c in compatible)
    assert any(".venue: optional request property added" in c for c in compatible)


def test_webhook_event_type_removed():
    assert_breaking(lambda d: d["webhooks"].pop("paper.trashed"), "webhook paper.trashed: event type removed")


def test_webhook_property_removed():
    breaking, _ = changed(lambda d: schemas(d)["Event"]["properties"].pop("subject_id"))
    assert "webhook paper.created body (application/json).subject_id: response property removed" in breaking


def test_webhook_property_widened_or_optional_is_breaking():
    def m(d):
        schemas(d)["Event"]["properties"]["subject_id"] = {"anyOf": [{"type": "string"}, {"type": "null"}]}
        schemas(d)["Event"]["required"].remove("id")

    breaking, _ = changed(m)
    assert any(".subject_id: response type changed" in line for line in breaking), breaking
    assert any(".id: response property no longer required" in line for line in breaking), breaking


def test_webhook_additions_are_compatible():
    def m(d):
        d["webhooks"]["paper.indexed"] = copy.deepcopy(d["webhooks"]["paper.created"])
        schemas(d)["Event"]["properties"]["version"] = {"type": "string"}
        schemas(d)["Event"]["properties"]["type"]["enum"].append("paper.indexed")

    breaking, compatible = changed(m)
    assert breaking == []
    assert "webhook paper.indexed: event type added" in compatible
    assert any(".version: response property added" in c for c in compatible)


def test_snapshot_without_webhooks_to_one_with_them_is_compatible():
    old = copy.deepcopy(BASE)
    old.pop("webhooks")
    breaking, compatible = oa.diff(old, BASE)
    assert breaking == [] and "webhook paper.created: event type added" in compatible


def test_errors_responses_are_ignored():
    assert changed(lambda d: light(d)["responses"].pop("422")) == ([], [])


def test_cyclic_schema_terminates():
    def cyclic(d):
        schemas(d)["Tag"]["properties"]["parent"] = {"anyOf": [{"$ref": "#/components/schemas/Tag"}, {"type": "null"}]}

    old = copy.deepcopy(BASE)
    cyclic(old)
    new = copy.deepcopy(old)
    assert oa.diff(old, new) == ([], [])


def test_diff_command_exit_code(tmp_path):
    new = copy.deepcopy(BASE)
    schemas(new)["PaperLight"]["properties"].pop("title")
    (tmp_path / "old.json").write_text(json.dumps(BASE))
    (tmp_path / "new.json").write_text(json.dumps(new))
    run = [sys.executable, "-I", str(SCRIPT), "diff"]
    r = subprocess.run([*run, str(tmp_path / "old.json"), str(tmp_path / "new.json")], capture_output=True, text=True)
    assert r.returncode == 1 and "Breaking changes: 2" in r.stdout  # both operations return PaperLight
    r = subprocess.run([*run, str(tmp_path / "old.json"), str(tmp_path / "old.json")], capture_output=True, text=True)
    assert r.returncode == 0 and "Breaking changes: 0" in r.stdout


# --- changelog ------------------------------------------------------------------------------------------------

CHANGELOG = """# Changelog

## [Unreleased]

### Added
- Something.

### Breaking
- `/papers/light` no longer returns `venue`.

## [1.0.0] - 2026-01-01

### Breaking

### Fixed
- x
"""


def test_breaking_noted():
    assert oa.breaking_noted(CHANGELOG, ["Unreleased"])
    assert not oa.breaking_noted(CHANGELOG, ["1.0.0"])  # heading without an item
    assert not oa.breaking_noted(CHANGELOG.replace("### Breaking\n- `", "### Changed\n- `"), ["Unreleased"])


# --- the snapshot ---------------------------------------------------------------------------------------------


def test_snapshot_matches_code_regardless_of_environment():
    """The committed docs/api/openapi.json is what the code produces, whatever the local settings say."""
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "VIRTUAL_ENV", "SYSTEMROOT")}
    env.update(ENABLE_DOCS="true", MAX_UPLOAD_MB="7", LLM_PROVIDER="ollama", DATABASE_URL="postgresql+asyncpg://x:y@db/z")
    r = subprocess.run([sys.executable, str(SCRIPT), "check"], capture_output=True, text=True, env=env, cwd=ROOT / "backend")
    assert r.returncode == 0, r.stdout + r.stderr


def test_snapshot_is_v1_only_and_sorted():
    text = (ROOT / "docs" / "api" / "openapi.json").read_text(encoding="utf-8")
    doc = json.loads(text)
    assert doc["paths"] and all(p.startswith("/api/v1/") for p in doc["paths"])
    assert text == oa.dumps(doc)


@pytest.mark.parametrize("path", ["/api/v1/papers/light", "/api/v1/papers/upload", "/api/v1/search"])
def test_snapshot_has_public_endpoints(path):
    doc = json.loads((ROOT / "docs" / "api" / "openapi.json").read_text(encoding="utf-8"))
    assert path in doc["paths"]


def test_snapshot_has_webhook_events():
    doc = json.loads((ROOT / "docs" / "api" / "openapi.json").read_text(encoding="utf-8"))
    assert {"paper.created", "paper.indexed", "paper.deleted", "import_job.finished"} <= set(doc["webhooks"])
    body = doc["webhooks"]["paper.created"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    event = doc["components"]["schemas"][body["$ref"].rsplit("/", 1)[1]]
    assert set(event["properties"]) == {"id", "type", "version", "occurred_at", "workspace_id", "subject_id"}
