"""scripts/check-plugin-example.py: docs/examples/metadata-enrichment-plugin's README, compose file, Dockerfile and
plugin.py agree, and each kind of drift is reported. CI's compose job runs the script against `docker compose config`."""

from __future__ import annotations

import copy
import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check-plugin-example.py"
EXAMPLE = ROOT / "docs" / "examples" / "metadata-enrichment-plugin"
if not SCRIPT.exists():  # the docker test run mounts only backend/; CI runs from the checkout
    pytest.skip("scripts/check-plugin-example.py is not in this checkout", allow_module_level=True)

_spec = importlib.util.spec_from_file_location("check_plugin_example", SCRIPT)
assert _spec and _spec.loader
cpe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cpe)

SVC = cpe.SERVICE

# What `docker compose -f compose.example.yml config --format json` renders (the parts the check reads).
RENDERED = {
    "name": "metadata-enrichment-plugin",
    "networks": {"default": {"name": "metadata-enrichment-plugin_default", "ipam": {}}},
    "services": {
        SVC: {
            "cap_drop": ["ALL"],
            "container_name": SVC,
            "environment": {
                "BIBLIOFLOW_API_URL": cpe.PLACEHOLDER,
                "BIBLIOFLOW_PAT": cpe.PLACEHOLDER,
                "BIBLIOFLOW_WEBHOOK_SECRET": cpe.PLACEHOLDER,
                "ENRICHMENT_MAP_PATH": "/app/enrichment-map.example.json",
                "PLUGIN_EVENTS": "paper.created",
                "PLUGIN_PORT": "8080",
                "STATE_DB_PATH": "/state/plugin-state.db",
            },
            "healthcheck": {
                "test": [
                    "CMD",
                    "python",
                    "-c",
                    "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3)",
                ]
            },
            "networks": {"default": None},
            "ports": [{"host_ip": "127.0.0.1", "target": 8080, "published": "8080", "protocol": "tcp"}],
            "read_only": True,
            "security_opt": ["no-new-privileges:true"],
            "volumes": [{"type": "volume", "source": "metadata-plugin-state", "target": "/state"}],
        }
    },
    "volumes": {"metadata-plugin-state": {"name": "metadata-enrichment-plugin_metadata-plugin-state"}},
}


def _inputs() -> dict:
    return {
        "readme": (EXAMPLE / "README.md").read_text(encoding="utf-8"),
        "plugin_src": (EXAMPLE / "plugin.py").read_text(encoding="utf-8"),
        "dockerfile": (EXAMPLE / "Dockerfile").read_text(encoding="utf-8"),
        "example_files": {p.name for p in EXAMPLE.iterdir() if p.name not in cpe.IGNORED_FILES},
        "enrichment_maps": {p.name: p.read_text(encoding="utf-8") for p in EXAMPLE.glob("*.json")},
    }


def _run(compose=None, **overrides) -> list[str]:
    args = _inputs()
    args.update(overrides)
    return cpe.check(copy.deepcopy(RENDERED) if compose is None else compose, **args)


def _svc(compose):
    return compose["services"][SVC]


def test_current_example_passes():
    assert _run() == []


def test_readme_table_matches_plugin_env():
    code_env, required = cpe.plugin_env(_inputs()["plugin_src"])
    doc = cpe.readme_env(_inputs()["readme"])
    assert set(doc) == set(code_env)
    assert {n for n, (req, _) in doc.items() if req} == required == {
        "BIBLIOFLOW_WEBHOOK_SECRET",
        "BIBLIOFLOW_PAT",
        "BIBLIOFLOW_API_URL",
    }
    assert doc["ENRICHMENT_MAP_PATH"] == (False, "")
    assert doc["STATE_DB_PATH"] == (False, code_env["STATE_DB_PATH"])


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("| `PLUGIN_HOST` |", "| `PLUGIN_LISTEN` |", "PLUGIN_HOST is read by plugin.py"),
        ("| `PLUGIN_PORT` | No | `8080` |", "| `PLUGIN_PORT` | No | `9090` |", "default of PLUGIN_PORT"),
        ("| `BIBLIOFLOW_PAT` | Yes |", "| `BIBLIOFLOW_PAT` | No |", "BIBLIOFLOW_PAT is marked optional"),
        ("- `Dockerfile`", "- `Containerfile`", "lists Containerfile"),
        ("docker compose -f compose.example.yml", "docker compose -f compose.yml", "compose command"),
    ],
)
def test_readme_drift_is_reported(old, new, expected):
    readme = _inputs()["readme"]
    assert old in readme
    errors = _run(readme=readme.replace(old, new))
    assert any(expected in e for e in errors), errors


def test_unlisted_file_is_reported():
    files = _inputs()["example_files"] | {"extra.py"}
    assert any("extra.py is not in the Files list" in e for e in _run(example_files=files))


def test_state_dir_must_be_created_for_the_app_user():
    dockerfile = _inputs()["dockerfile"]
    assert "install -d -o app -g app -m 0700 /state" in dockerfile
    errors = _run(dockerfile=dockerfile.replace(" -o app -g app", ""))
    assert any("/state is not created for the app user" in e for e in errors), errors


def test_state_db_off_the_volume_is_reported():
    compose = copy.deepcopy(RENDERED)
    _svc(compose)["environment"]["STATE_DB_PATH"] = "/var/lib/plugin/state.db"
    assert any("STATE_DB_PATH is not on a volume" in e for e in _run(compose))


def test_enrichment_map_must_be_copied_and_valid():
    dockerfile = _inputs()["dockerfile"].replace(" enrichment-map.example.json", "")
    assert any("is not copied into the image" in e for e in _run(dockerfile=dockerfile))
    maps = {"enrichment-map.example.json": "[1, 2]"}
    assert any("JSON object of objects" in e for e in _run(enrichment_maps=maps))


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda s: s.__setitem__("env_file", [{"path": "../../../.env"}]), "env_file"),
        (lambda s: s.__setitem__("networks", {"default": None, "biblioflow-internal": None}), "own default network"),
        (lambda s: s["volumes"].append({"type": "bind", "source": "/data", "target": "/data"}), "bind mount"),
        (lambda s: s.__setitem__("read_only", False), "read_only"),
        (lambda s: s.__setitem__("cap_drop", []), "cap_drop"),
        (lambda s: s.__setitem__("security_opt", []), "no-new-privileges"),
        (lambda s: s["ports"][0].__setitem__("host_ip", "0.0.0.0"), "127.0.0.1 only"),
        (lambda s: s["environment"].__setitem__("PLUGIN_PORT", "9000"), "PLUGIN_PORT"),
        (lambda s: s["environment"].pop("BIBLIOFLOW_PAT"), "required BIBLIOFLOW_PAT"),
        (lambda s: s["environment"].__setitem__("UNKNOWN_SETTING", "x"), "UNKNOWN_SETTING"),
    ],
)
def test_compose_drift_is_reported(mutate, expected):
    compose = copy.deepcopy(RENDERED)
    mutate(_svc(compose))
    errors = _run(compose)
    assert any(expected in e for e in errors), errors


def test_external_biblioflow_network_is_reported():
    compose = copy.deepcopy(RENDERED)
    compose["networks"]["biblioflow-internal"] = {"name": "biblioflow-internal", "external": True}
    assert any("network biblioflow-internal" in e for e in _run(compose))


def test_extra_service_is_reported():
    compose = copy.deepcopy(RENDERED)
    compose["services"]["biblioflow-db"] = {}
    assert any("expected only the service" in e for e in _run(compose))


def _has_compose() -> bool:
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "compose", "version"], capture_output=True, check=False).returncode == 0


@pytest.mark.skipif(not _has_compose(), reason="docker compose is not installed")
def test_rendered_compose_matches_fixture_and_script_passes():
    required = sorted(n for n, (req, _) in cpe.readme_env(_inputs()["readme"]).items() if req)
    done = cpe.render(dict.fromkeys(required, cpe.PLACEHOLDER))
    assert done.returncode == 0
    svc = json.loads(done.stdout)["services"][SVC]
    for key in ("environment", "ports", "read_only", "cap_drop", "security_opt", "networks"):
        got = svc[key]
        want = _svc(RENDERED)[key]
        if key == "ports":
            got = [{k: p[k] for k in want[0]} for p in got]
        assert got == want, key
    assert cpe.render({}).returncode != 0  # the required variables are enforced
    out = subprocess.run(["python3", str(SCRIPT)], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
