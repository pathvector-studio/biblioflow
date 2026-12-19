"""scripts/check-plugin-egress.py: the metadata plugin override in docs/integrations.md, with the egress network
added, renders with docker-compose.yml and keeps the plugin off BiblioFlow's own networks. CI's compose job runs the
script against `docker compose config` (nothing is started)."""

from __future__ import annotations

import copy
import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check-plugin-egress.py"
if not SCRIPT.exists():  # the docker test run mounts only backend/; CI runs from the checkout
    pytest.skip("scripts/check-plugin-egress.py is not in this checkout", allow_module_level=True)

_spec = importlib.util.spec_from_file_location("check_plugin_egress", SCRIPT)
assert _spec and _spec.loader
cpe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cpe)

PLUGIN = "biblioflow-plugin-labdb"
DOC_ENV_FILE = "plugins/labdb.env"


def _net(name: str, internal: bool = False) -> dict:
    net = {"name": name, "driver": "bridge", "ipam": {}}
    if internal:
        net["internal"] = True
    return net


def _svc(*networks: str, **extra) -> dict:
    return {"networks": dict.fromkeys(networks), **extra}


# What `docker compose -f docker-compose.yml -f <override> config --format json` renders with every profile
# (the parts the check reads).
RENDERED = {
    "networks": {
        "biblioflow-edge": _net("biblioflow-edge"),
        "biblioflow-internal": _net("biblioflow-internal", internal=True),
        "biblioflow-plugins": _net("biblioflow-plugins", internal=True),
        "biblioflow-plugins-egress": _net("biblioflow-plugins-egress"),
    },
    "services": {
        "biblioflow-api": _svc("biblioflow-edge", "biblioflow-internal"),
        "biblioflow-cloudflared": _svc("biblioflow-edge"),
        "biblioflow-db": _svc("biblioflow-internal"),
        "biblioflow-embedder": _svc("biblioflow-internal"),
        "biblioflow-frontend": _svc("biblioflow-edge"),
        "biblioflow-gateway": _svc("biblioflow-edge", ports=[{"target": 8080, "published": "3000"}]),
        "biblioflow-model-init": _svc("biblioflow-edge"),
        "biblioflow-redis": _svc("biblioflow-internal"),
        "biblioflow-tailscale": _svc("biblioflow-edge"),
        "biblioflow-worker": _svc("biblioflow-edge", "biblioflow-internal", "biblioflow-plugins"),
        PLUGIN: _svc(
            "biblioflow-plugins",
            "biblioflow-plugins-egress",
            container_name=PLUGIN,
            read_only=True,
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
        ),
    },
}


def _run(compose=None, *, instance="biblioflow", doc_env_file=DOC_ENV_FILE) -> list[str]:
    return cpe.check(
        copy.deepcopy(RENDERED) if compose is None else compose, instance=instance, doc_env_file=doc_env_file
    )


def test_fixture_passes():
    assert _run() == []


def test_second_instance_names_must_follow_bf_instance():
    errors = _run(instance="biblioflow-prod")
    assert any("network biblioflow-plugins-egress is not named biblioflow-prod-plugins-egress" in e for e in errors)
    assert any("container_name does not follow BF_INSTANCE" in e for e in errors)


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        # The plugin joins a network with the API, the gateway, the database or Valkey.
        (
            lambda c: c["services"][PLUGIN]["networks"].__setitem__("biblioflow-edge", None),
            "must be on biblioflow-plugins and",
        ),
        (
            lambda c: c["services"][PLUGIN]["networks"].__setitem__("biblioflow-internal", None),
            "must be on biblioflow-plugins and",
        ),
        (
            lambda c: c["services"][PLUGIN].__setitem__("networks", {"biblioflow-plugins": None}),
            "must be on biblioflow-plugins and",
        ),
        (lambda c: c["services"][PLUGIN].__setitem__("network_mode", "host"), "must not set network_mode"),
        (lambda c: c["services"][PLUGIN].__setitem__("ports", [{"target": 8080}]), "must not publish ports"),
        (lambda c: c["services"][PLUGIN].__setitem__("read_only", False), "read_only"),
        (lambda c: c["services"][PLUGIN].__setitem__("cap_drop", []), "cap_drop"),
        (lambda c: c["services"][PLUGIN].__setitem__("security_opt", []), "no-new-privileges"),
        # A BiblioFlow service joins the egress or the plugin network.
        (
            lambda c: c["services"]["biblioflow-api"]["networks"].__setitem__("biblioflow-plugins-egress", None),
            "biblioflow-api must not be on biblioflow-plugins-egress",
        ),
        (
            lambda c: c["services"]["biblioflow-db"]["networks"].__setitem__("biblioflow-plugins", None),
            "biblioflow-db must not be on biblioflow-plugins",
        ),
        (
            lambda c: c["services"]["biblioflow-redis"].__setitem__("network_mode", "service:biblioflow-worker"),
            "biblioflow-redis sets network_mode",
        ),
        (
            lambda c: c["services"]["biblioflow-worker"]["networks"].pop("biblioflow-plugins"),
            "biblioflow-worker must be on biblioflow-plugins",
        ),
        # The networks themselves.
        (lambda c: c["networks"]["biblioflow-plugins-egress"].__setitem__("name", "biblioflow-edge"), "share a name"),
        (
            lambda c: c["networks"]["biblioflow-plugins-egress"].__setitem__("internal", True),
            "could not reach the internet",
        ),
        (lambda c: c["networks"]["biblioflow-plugins-egress"].__setitem__("external", True), "must not be external"),
        (lambda c: c["networks"]["biblioflow-plugins-egress"].__setitem__("driver", "host"), "bridge driver"),
        (lambda c: c["networks"]["biblioflow-plugins"].pop("internal"), "biblioflow-plugins must be internal"),
        (lambda c: c["networks"].pop("biblioflow-plugins-egress"), "biblioflow-plugins-egress is not defined"),
        (lambda c: c["services"].pop(PLUGIN), "expected one plugin service"),
    ],
)
def test_drift_is_reported(mutate, expected):
    compose = copy.deepcopy(RENDERED)
    mutate(compose)
    errors = _run(compose)
    assert any(expected in e for e in errors), errors


@pytest.mark.parametrize("env_file", [".env", "../.env", "/srv/biblioflow/.env"])
def test_docs_env_file_must_not_be_biblioflow_env(env_file):
    assert any("plugins/<name>.env" in e for e in _run(doc_env_file=env_file))


def _doc() -> str:
    return cpe.DOC.read_text(encoding="utf-8")


def test_override_is_built_from_the_docs(tmp_path):
    text, doc_env_file = cpe.build_override(_doc(), tmp_path / "plugin.env")
    assert doc_env_file == DOC_ENV_FILE
    assert "networks: [biblioflow-plugins, biblioflow-plugins-egress]" in text
    assert "networks:\n  biblioflow-plugins-egress:\n    name: ${BF_INSTANCE:-biblioflow}-plugins-egress" in text
    assert "@sha256:<digest>" not in text and "@sha256:" in text


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        (
            "networks: [biblioflow-plugins]       # add",
            "networks: [biblioflow-plugins, biblioflow-edge]       # add",
            "does not have",
        ),
        ("# add biblioflow-plugins-egress if", "# add an egress network if", "does not say to add"),
        ("labdb-resolver@sha256:<digest>", "labdb-resolver:latest", "not pinned by digest"),
        ("       env_file: plugins/labdb.env", "       # env_file", "no env_file"),
        (
            "    biblioflow-plugins-egress:\n      name:",
            "    plugin-egress:\n      name:",
            "expected one plugin service example",
        ),
    ],
)
def test_docs_drift_is_reported(tmp_path, old, new, expected):
    doc = _doc()
    assert old in doc
    with pytest.raises(ValueError, match=expected):
        cpe.build_override(doc.replace(old, new), tmp_path / "plugin.env")


def _has_compose() -> bool:
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "compose", "version"], capture_output=True, check=False).returncode == 0


@pytest.mark.skipif(not _has_compose(), reason="docker compose is not installed")
@pytest.mark.parametrize("instance", cpe.INSTANCES)
def test_rendered_compose_passes(tmp_path, instance):
    (tmp_path / ".env").write_text("", encoding="utf-8")
    text, doc_env_file = cpe.build_override(_doc(), tmp_path / "plugin.env")
    (tmp_path / "plugin.env").write_text("", encoding="utf-8")
    override = tmp_path / "override.yml"
    override.write_text(text, encoding="utf-8")
    done = cpe.render(tmp_path, override, instance, profiles="cloudflare,tailscale")
    assert done.returncode == 0  # stderr is not shown: it could quote environment values
    compose = json.loads(done.stdout)
    assert cpe.check(compose, instance=instance, doc_env_file=doc_env_file) == []
    assert set(compose["services"][PLUGIN]["networks"]) == {"biblioflow-plugins", "biblioflow-plugins-egress"}


@pytest.mark.skipif(not _has_compose(), reason="docker compose is not installed")
def test_script_passes():
    out = subprocess.run(["python3", str(SCRIPT)], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
