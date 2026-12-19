#!/usr/bin/env python3
"""Check the metadata plugin override example in docs/integrations.md ("Adding a plugin" and "The network and
SSRF") with the egress network added: it renders together with docker-compose.yml, and the plugin ends up on
`biblioflow-plugins` and `biblioflow-plugins-egress` only, never next to the database, Valkey, the API or the
gateway.

    python3 scripts/check-plugin-egress.py

Runs `docker compose config` only: nothing is built, pulled or started, and no network is used. It renders in a
scratch project directory with an empty `.env` and placeholder values, so the real `.env` is not read (and need not
exist); it prints names only, never the rendered config.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "integrations.md"
BASE_COMPOSE = ROOT / "docker-compose.yml"
PLUGINS = "biblioflow-plugins"
EGRESS = "biblioflow-plugins-egress"
WORKER = "biblioflow-worker"
# The networks docker-compose.yml defines, and the one the docs' override adds.
BASE_NETWORKS = {"biblioflow-internal": "internal", "biblioflow-edge": "edge", PLUGINS: "plugins"}
# Instances to render: the default one and a second one on the same machine (AGENTS.md, BF_INSTANCE).
INSTANCES = ("biblioflow", "biblioflow-prod")

_YAML_BLOCK = re.compile(r"^( *)```yaml\n(.*?)^\1```", re.M | re.S)
_SERVICE_NETWORKS = re.compile(rf"^(\s+networks: )\[{PLUGINS}\](.*)$", re.M)
_ENV_FILE = re.compile(r"^(\s+env_file: )(\S+)(.*)$", re.M)
_IMAGE = re.compile(r"^(\s+image: )(\S+)(.*)$", re.M)
_REQUIRED_VAR = re.compile(r"\$\{([A-Z][A-Z0-9_]*):\?")
PLACEHOLDER = "config-check-placeholder"


def doc_blocks(doc: str) -> tuple[str, str]:
    """The override example's service block and its egress network block, dedented."""
    blocks = [textwrap.dedent(m.group(2)) for m in _YAML_BLOCK.finditer(doc)]
    services = [b for b in blocks if b.startswith("services:\n  biblioflow-plugin-")]
    networks = [b for b in blocks if b.startswith(f"networks:\n  {EGRESS}:")]
    if len(services) != 1 or len(networks) != 1:
        raise ValueError(
            f"{DOC.name}: expected one plugin service example and one {EGRESS} example, "
            f"found {len(services)} and {len(networks)}"
        )
    return services[0], networks[0]


def build_override(doc: str, env_file: Path) -> tuple[str, str]:
    """The override the docs describe for a plugin that must reach the internet.

    Returns (override YAML, the env_file path the docs use). The service's `networks: [biblioflow-plugins]` gets
    the egress network the docs tell administrators to add; the env_file is pointed at an empty file and the
    digest placeholder at a well-formed digest, so that compose can render it.
    """
    service, networks = doc_blocks(doc)
    if len(_SERVICE_NETWORKS.findall(service)) != 1:
        raise ValueError(f"{DOC.name}: the plugin service example does not have `networks: [{PLUGINS}]`")
    if EGRESS not in _SERVICE_NETWORKS.search(service).group(2):  # type: ignore[union-attr]
        raise ValueError(f"{DOC.name}: the plugin service's networks line does not say to add {EGRESS}")
    service = _SERVICE_NETWORKS.sub(rf"\1[{PLUGINS}, {EGRESS}]", service)
    m = _ENV_FILE.search(service)
    if not m:
        raise ValueError(f"{DOC.name}: the plugin service example has no env_file")
    doc_env_file = m.group(2)
    service = _ENV_FILE.sub(lambda m: f"{m.group(1)}{json.dumps(str(env_file))}", service)
    image = _IMAGE.search(service)
    if not image or "@sha256:" not in image.group(2):
        raise ValueError(f"{DOC.name}: the plugin image is not pinned by digest")
    pinned = image.group(2).split("@sha256:", 1)[0] + "@sha256:" + "0" * 64
    service = _IMAGE.sub(lambda m: f"{m.group(1)}{pinned}", service)
    return service + networks, doc_env_file


def check(compose: dict[str, Any], *, instance: str, doc_env_file: str) -> list[str]:
    """Return the problems found in the rendered base + override config (empty when it is as the docs say)."""
    errors: list[str] = []
    services = compose.get("services") or {}
    nets = compose.get("networks") or {}
    plugins = sorted(s for s in services if s.startswith("biblioflow-plugin-"))
    if len(plugins) != 1:
        return [f"expected one plugin service from the docs, got {plugins}"]
    plugin = plugins[0]
    svc = services[plugin]

    # The networks: names follow BF_INSTANCE, egress is a plain bridge, the plugin network stays internal.
    expected_names = {key: f"{instance}-{suffix}" for key, suffix in BASE_NETWORKS.items()}
    expected_names[EGRESS] = f"{instance}-plugins-egress"
    for key, name in expected_names.items():
        net = nets.get(key)
        if net is None:
            errors.append(f"network {key} is not defined")
            continue
        if net.get("name") != name:
            errors.append(f"network {key} is not named {name}")
        if net.get("external"):
            errors.append(f"network {key} must not be external")
    names = [str(n.get("name")) for n in nets.values()]
    if len(names) != len(set(names)):
        errors.append("two networks share a name (the egress network would merge with another)")
    if not (nets.get(PLUGINS) or {}).get("internal"):
        errors.append(f"network {PLUGINS} must be internal")
    if (nets.get(EGRESS) or {}).get("internal"):
        errors.append(f"network {EGRESS} is internal, so the plugin could not reach the internet")
    if (nets.get(EGRESS) or {}).get("driver") != "bridge":
        errors.append(f"network {EGRESS} must use the bridge driver")

    # The plugin: on the plugin network and its egress network only.
    plugin_nets = set(svc.get("networks") or {})
    if plugin_nets != {PLUGINS, EGRESS}:
        errors.append(f"{plugin} must be on {PLUGINS} and {EGRESS} only, got {sorted(plugin_nets)}")
    if svc.get("network_mode"):
        errors.append(f"{plugin} must not set network_mode")
    if svc.get("ports"):
        errors.append(f"{plugin} must not publish ports")
    if svc.get("read_only") is not True:
        errors.append(f"{plugin}: read_only must be true")
    if svc.get("cap_drop") != ["ALL"]:
        errors.append(f"{plugin}: cap_drop must be [ALL]")
    if "no-new-privileges:true" not in (svc.get("security_opt") or []):
        errors.append(f"{plugin}: security_opt must include no-new-privileges:true")
    if not str(svc.get("container_name", "")).startswith(f"{instance}-plugin-"):
        errors.append(f"{plugin}: container_name does not follow BF_INSTANCE")
    if Path(doc_env_file).name == ".env" or not doc_env_file.startswith("plugins/"):
        errors.append(
            f"{plugin}: the docs' env_file must be the plugin's own plugins/<name>.env, not BiblioFlow's .env"
        )

    # BiblioFlow's own services: none joins the egress network, only the worker joins the plugin network.
    for name, s in sorted(services.items()):
        if name == plugin:
            continue
        joined = set(s.get("networks") or {})
        if EGRESS in joined:
            errors.append(f"{name} must not be on {EGRESS}")
        if PLUGINS in joined and name != WORKER:
            errors.append(f"{name} must not be on {PLUGINS} (only the worker is)")
        if s.get("network_mode"):
            errors.append(f"{name} sets network_mode, so its networks cannot be checked")
    if PLUGINS not in set((services.get(WORKER) or {}).get("networks") or {}):
        errors.append(f"{WORKER} must be on {PLUGINS}")
    return errors


def render(project: Path, override: Path, instance: str, profiles: str = "") -> subprocess.CompletedProcess[str]:
    """`docker compose config` for docker-compose.yml + ``override``, in the scratch ``project`` directory.

    The project directory holds an empty `.env`, and the variables docker-compose.yml requires (`${VAR:?}`) get a
    placeholder, so the real `.env` is never read and the render needs no secrets.
    """
    base = BASE_COMPOSE.read_text(encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("COMPOSE_") and k != "BF_INSTANCE"}
    env.update(dict.fromkeys(_REQUIRED_VAR.findall(base), PLACEHOLDER))
    env.update(BF_INSTANCE=instance, COMPOSE_PROJECT_NAME=instance, COMPOSE_PROFILES=profiles)
    return subprocess.run(
        [
            "docker",
            "compose",
            "--project-directory",
            str(project),
            "-f",
            str(BASE_COMPOSE),
            "-f",
            str(override),
            "config",
            "--format",
            "json",
        ],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def main() -> int:
    if shutil.which("docker") is None:
        print("docker is not installed", file=sys.stderr)
        return 1
    doc = DOC.read_text(encoding="utf-8")
    errors: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)
        (project / ".env").write_text("", encoding="utf-8")
        env_file = project / "plugin.env"
        env_file.write_text("", encoding="utf-8")
        try:
            text, doc_env_file = build_override(doc, env_file)
        except ValueError as e:
            print(e, file=sys.stderr)
            return 1
        override = project / "override.yml"
        override.write_text(text, encoding="utf-8")
        for instance in INSTANCES:
            # With every profile, so the cloudflared and tailscale sidecars are checked as well.
            done = render(project, override, instance, profiles="cloudflare,tailscale")
            if done.returncode != 0:
                # stderr can quote values from the environment; print only the exit code.
                print(f"{instance}: docker compose config failed (exit {done.returncode})", file=sys.stderr)
                return 1
            errors += [
                f"{instance}: {e}" for e in check(json.loads(done.stdout), instance=instance, doc_env_file=doc_env_file)
            ]
    for e in errors:
        print(e, file=sys.stderr)
    if errors:
        return 1
    print(
        f"{DOC.relative_to(ROOT)}: the plugin override with {EGRESS} renders, "
        f"and the plugin joins only {PLUGINS} and {EGRESS}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
