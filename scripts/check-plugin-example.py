#!/usr/bin/env python3
"""Check docs/examples/metadata-enrichment-plugin: the compose file renders, and its README, compose file,
Dockerfile and plugin.py agree with each other.

    python3 scripts/check-plugin-example.py

Runs `docker compose config` only: nothing is built, pulled or started, and no network is used. The required
variables get a placeholder value for the render; the script prints names, never values.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "docs" / "examples" / "metadata-enrichment-plugin"
COMPOSE_FILE = "compose.example.yml"
SERVICE = "biblioflow-metadata-plugin"
PLACEHOLDER = "config-check-placeholder"
IGNORED_FILES = {"__pycache__", ".DS_Store"}

_ENV_GET = re.compile(r'os\.environ\.get\(\s*"([A-Z][A-Z0-9_]*)"\s*(?:,\s*"([^"]*)"\s*)?\)')
_REQUIRED = re.compile(r'raise ValueError\(\s*"([A-Z][A-Z0-9_]*) is required"\s*\)')
_TABLE_ROW = re.compile(r"^\|\s*`([A-Z][A-Z0-9_]*)`\s*\|\s*(Yes|No)\s*\|\s*([^|]*?)\s*\|")
_FILES_ITEM = re.compile(r"^- `([^`]+)`")


def plugin_env(src: str) -> tuple[dict[str, str], set[str]]:
    """Variables plugin.py reads (name -> default, "" when none) and the ones it requires."""
    found: dict[str, str] = {}
    for name, default in _ENV_GET.findall(src):
        found.setdefault(name, default)
    return found, set(_REQUIRED.findall(src))


def readme_env(readme: str) -> dict[str, tuple[bool, str | None]]:
    """The README's configuration table: name -> (required, default). Default None means "—" (no default)."""
    rows: dict[str, tuple[bool, str | None]] = {}
    for line in readme.splitlines():
        m = _TABLE_ROW.match(line)
        if not m:
            continue
        name, required, cell = m.groups()
        if cell in ("—", "-"):
            default: str | None = None
        elif cell == "*(empty)*":
            default = ""
        else:
            default = cell.strip("`")
        rows[name] = (required == "Yes", default)
    return rows


def readme_files(readme: str) -> set[str]:
    section = readme.split("## Files", 1)[1].split("\n## ", 1)[0] if "## Files" in readme else ""
    return {m.group(1) for line in section.splitlines() if (m := _FILES_ITEM.match(line))}


def check(
    compose: dict[str, Any],
    *,
    readme: str,
    plugin_src: str,
    dockerfile: str,
    example_files: set[str],
    enrichment_maps: dict[str, str],
) -> list[str]:
    """Return the problems found (empty when everything agrees)."""
    errors: list[str] = []
    code_env, code_required = plugin_env(plugin_src)
    doc_env = readme_env(readme)

    # README configuration table vs plugin.py
    if not doc_env:
        errors.append("README: no configuration table found")
    for name in sorted(set(code_env) - set(doc_env)):
        errors.append(f"README: {name} is read by plugin.py but not in the configuration table")
    for name in sorted(set(doc_env) - set(code_env)):
        errors.append(f"README: {name} is in the configuration table but plugin.py does not read it")
    for name, (required, default) in sorted(doc_env.items()):
        if name not in code_env:
            continue
        if required != (name in code_required):
            errors.append(f"README: {name} is marked {'required' if required else 'optional'}, plugin.py disagrees")
        if not required and default != code_env[name]:
            errors.append(f"README: the default of {name} differs from plugin.py")

    # README file list vs the directory
    listed = readme_files(readme)
    for name in sorted(listed - example_files):
        errors.append(f"README: lists {name}, which does not exist")
    for name in sorted(example_files - listed - {"README.md"}):
        errors.append(f"README: {name} is not in the Files list")
    if f"docker compose -f {COMPOSE_FILE}" not in readme:
        errors.append(f"README: the compose command does not use {COMPOSE_FILE}")

    # compose: one service, outside BiblioFlow's networks and .env
    services = compose.get("services") or {}
    if set(services) != {SERVICE}:
        errors.append(f"compose: expected only the service {SERVICE}, got {sorted(services)}")
        return errors
    svc = services[SERVICE]
    env = svc.get("environment") or {}
    for name in sorted(set(env) - set(code_env)):
        errors.append(f"compose: sets {name}, which plugin.py does not read")
    for name in sorted(n for n, (req, _) in doc_env.items() if req):
        if name not in env:
            errors.append(f"compose: the required {name} is not passed to the container")
    if svc.get("env_file"):
        errors.append("compose: env_file must not be used (never BiblioFlow's .env)")
    if set(svc.get("networks") or {}) - {"default"}:
        errors.append("compose: the service must stay on its own default network")
    for key, net in (compose.get("networks") or {}).items():
        if key != "default" or net.get("external") or str(net.get("name", "")).startswith("biblioflow"):
            errors.append(f"compose: network {key} must be the project's own default network")
    for vol in svc.get("volumes") or []:
        if vol.get("type") != "volume":
            errors.append(f"compose: {vol.get('target')} must be a named volume, not a {vol.get('type')} mount")
    if svc.get("read_only") is not True:
        errors.append("compose: read_only must be true")
    if svc.get("cap_drop") != ["ALL"]:
        errors.append("compose: cap_drop must be [ALL]")
    if "no-new-privileges:true" not in (svc.get("security_opt") or []):
        errors.append("compose: security_opt must include no-new-privileges:true")
    port = str(env.get("PLUGIN_PORT", code_env.get("PLUGIN_PORT", "")))
    for p in svc.get("ports") or []:
        if p.get("host_ip") != "127.0.0.1":
            errors.append("compose: published ports must bind to 127.0.0.1 only")
        if str(p.get("target")) != port:
            errors.append("compose: the published port does not match PLUGIN_PORT")
    health = " ".join(str(x) for x in (svc.get("healthcheck") or {}).get("test") or [])
    if f"127.0.0.1:{port}/healthz" not in health:
        errors.append("compose: the healthcheck does not probe /healthz on PLUGIN_PORT")

    # STATE_DB_PATH on a named volume must be writable by the non-root user
    state = env.get("STATE_DB_PATH")
    if state:
        state_dir = str(Path(state).parent)
        targets = {v.get("target") for v in svc.get("volumes") or []}
        if state_dir not in targets:
            errors.append("compose: STATE_DB_PATH is not on a volume (the root filesystem is read-only)")
        elif not re.search(rf"install -d -o app -g app\b[^\n]*\s{re.escape(state_dir)}\b", dockerfile):
            errors.append(f"Dockerfile: {state_dir} is not created for the app user (the volume would be root-owned)")

    # ENRICHMENT_MAP_PATH points at a file the Dockerfile copies into /app
    emap = env.get("ENRICHMENT_MAP_PATH")
    if emap:
        name = Path(emap).name
        if str(Path(emap).parent) != "/app":
            errors.append("compose: ENRICHMENT_MAP_PATH must point into /app")
        if not re.search(rf"^COPY\b[^\n]*\s{re.escape(name)}\b", dockerfile, re.M):
            errors.append(f"Dockerfile: {name} (ENRICHMENT_MAP_PATH) is not copied into the image")
        if name not in enrichment_maps:
            errors.append(f"compose: ENRICHMENT_MAP_PATH names {name}, which does not exist")
        else:
            try:
                data = json.loads(enrichment_maps[name])
            except json.JSONDecodeError:
                data = None
            if not isinstance(data, dict) or not all(isinstance(v, dict) for v in data.values()):
                errors.append(f"{name}: must be a JSON object of objects")
    return errors


def render(env_values: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """`docker compose config` for the example, with only ``env_values`` set among the plugin's variables."""
    code_env, _ = plugin_env((EXAMPLE / "plugin.py").read_text(encoding="utf-8"))
    env = {k: v for k, v in os.environ.items() if k not in code_env and k not in ("APP_UID", "APP_GID")}
    env.update(env_values)
    return subprocess.run(
        ["docker", "compose", "-f", str(EXAMPLE / COMPOSE_FILE), "config", "--format", "json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def main() -> int:
    readme = (EXAMPLE / "README.md").read_text(encoding="utf-8")
    required = sorted(n for n, (req, _) in readme_env(readme).items() if req)
    errors: list[str] = []

    done = render(dict.fromkeys(required, PLACEHOLDER))
    if done.returncode != 0:
        print(f"{COMPOSE_FILE}: docker compose config failed (exit {done.returncode})", file=sys.stderr)
        return 1
    compose = json.loads(done.stdout)

    # Each required variable is enforced by compose (`${VAR:?...}`), so a missing one stops `up`.
    for name in required:
        missing = render({n: PLACEHOLDER for n in required if n != name})
        if missing.returncode == 0:
            errors.append(f"compose: renders without the required {name} (use ${{{name}:?...}})")

    files = {p.name for p in EXAMPLE.iterdir() if p.name not in IGNORED_FILES}
    errors += check(
        compose,
        readme=readme,
        plugin_src=(EXAMPLE / "plugin.py").read_text(encoding="utf-8"),
        dockerfile=(EXAMPLE / "Dockerfile").read_text(encoding="utf-8"),
        example_files=files,
        enrichment_maps={p.name: p.read_text(encoding="utf-8") for p in EXAMPLE.glob("*.json")},
    )
    for e in errors:
        print(e, file=sys.stderr)
    if errors:
        return 1
    print(f"{EXAMPLE.relative_to(ROOT)}: compose config and README agree")
    return 0


if __name__ == "__main__":
    sys.exit(main())
