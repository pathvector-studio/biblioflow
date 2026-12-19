#!/usr/bin/env python3
"""The metadata plugin protocol snapshot (docs/api/plugin-protocol.json) and its breaking-change check
(specs/plugin-stage2-metadata.md 7, specs/plugin-system.md 5).

  cd backend && uv run python ../scripts/plugin_protocol.py           # print the snapshot built from the code
  cd backend && uv run python ../scripts/plugin_protocol.py write     # rewrite docs/api/plugin-protocol.json
  cd backend && uv run python ../scripts/plugin_protocol.py check     # the file matches the code (CI)
  python3 scripts/plugin_protocol.py diff OLD.json NEW.json           # 1 if NEW breaks plugins or BiblioFlow

The snapshot is a JSON Schema (2020-12) document: `$defs` holds every model, `request` points at the body
BiblioFlow sends to `POST /resolve` and `response` at the body it accepts back. The directions differ:
- request (BiblioFlow sends, plugins read): removing a property, changing a type, making a property optional,
  removing an enum value (e.g. a `kind`) or adding a required property is breaking.
- response (plugins send, BiblioFlow reads): requiring a new property, narrowing a type or a bound, rejecting a
  value accepted before or rejecting unknown properties is breaking.
A breaking change needs the `breaking-api` label, a `### Breaking` item in CHANGELOG.md and a new protocol
`version`. `diff` uses the standard library only (it shares the comparison with scripts/openapi.py).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT = ROOT / "docs" / "api" / "plugin-protocol.json"
REGENERATE = "cd backend && uv run python ../scripts/plugin_protocol.py write"
REF_PREFIX = "#/$defs/"


def _openapi() -> Any:
    """scripts/openapi.py as a module (the scripts directory is not a package)."""
    spec = importlib.util.spec_from_file_location("biblioflow_openapi_script", Path(__file__).resolve().parent / "openapi.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


oa = _openapi()


# ---------------------------------------------------------------------------------------------------------------
# Snapshot


def build() -> dict[str, Any]:
    oa.placeholder_settings()
    from pydantic.json_schema import models_json_schema  # noqa: PLC0415

    from app.schemas.metadata_plugin import (  # noqa: PLC0415
        PROTOCOL_VERSION,
        MetadataPluginRequest,
        MetadataPluginResponse,
    )

    # The request is what BiblioFlow serializes (every field present), the response what it validates.
    keys, defs = models_json_schema(
        [(MetadataPluginRequest, "serialization"), (MetadataPluginResponse, "validation")],
        ref_template=REF_PREFIX + "{model}",
    )
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "BiblioFlow metadata plugin protocol",
        "description": (
            "POST {base_url}/resolve: BiblioFlow sends `request` and accepts `response` (HTTP 200, application/json). "
            "Each side ignores properties it does not know. specs/plugin-stage2-metadata.md"
        ),
        "version": PROTOCOL_VERSION,
        "$defs": defs.get("$defs", {}),
        "request": keys[(MetadataPluginRequest, "serialization")],
        "response": keys[(MetadataPluginResponse, "validation")],
    }


def cmd_check() -> int:
    want = oa.dumps(build())
    have = SNAPSHOT.read_text(encoding="utf-8") if SNAPSHOT.exists() else ""
    if have == want:
        print(f"{SNAPSHOT.relative_to(ROOT)} matches the code.")
        return 0
    print(f"::error::{SNAPSHOT.relative_to(ROOT)} does not match the plugin protocol in the code. Regenerate it: {REGENERATE}")
    return 1


# ---------------------------------------------------------------------------------------------------------------
# Diff


class ProtocolDiffer(oa.Differ):
    ref_prefix = REF_PREFIX

    def __init__(self, old: dict[str, Any], new: dict[str, Any]) -> None:
        super().__init__(old, new, strict_bounds=True)

    def run(self) -> ProtocolDiffer:  # type: ignore[override]
        for part, direction in (("request", "sent"), ("response", "request")):
            old, new = self.old.get(part), self.new.get(part)
            if old is None:
                if new is not None:
                    self.compatible.append(f"{part}: added")
                continue
            if new is None:
                self.breaking.append(f"{part}: removed")
                continue
            self.schema(part, old, new, direction)
        return self


def diff(old: dict[str, Any], new: dict[str, Any]) -> tuple[list[str], list[str]]:
    d = ProtocolDiffer(old, new).run()
    return d.breaking, d.compatible


def cmd_diff(old_path: str, new_path: str) -> int:
    """0 = compatible, 1 = breaking, 2 = could not compare (so CI does not mistake a crash for a breaking change)."""
    try:
        old = json.loads(Path(old_path).read_text(encoding="utf-8"))
        new = json.loads(Path(new_path).read_text(encoding="utf-8"))
        breaking, compatible = diff(old, new)
    except Exception as exc:  # noqa: BLE001
        print(f"::error::cannot compare {old_path} and {new_path}: {exc!r}", file=sys.stderr)
        return 2
    print(f"Breaking changes: {len(breaking)}")
    for line in breaking:
        print(f"  - {line}")
    print(f"Compatible changes: {len(compatible)}")
    for line in compatible:
        print(f"  + {line}")
    return 1 if breaking else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("generate", help="print the snapshot (default)")
    sub.add_parser("write", help=f"rewrite {SNAPSHOT.relative_to(ROOT)}")
    sub.add_parser("check", help="fail when the file does not match the code")
    d = sub.add_parser("diff", help="list breaking and compatible changes from OLD to NEW")
    d.add_argument("old")
    d.add_argument("new")
    a = ap.parse_args()

    if a.cmd in (None, "generate"):
        sys.stdout.write(oa.dumps(build()))
        return 0
    if a.cmd == "write":
        SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
        SNAPSHOT.write_text(oa.dumps(build()), encoding="utf-8")
        print(f"wrote {SNAPSHOT.relative_to(ROOT)}")
        return 0
    if a.cmd == "check":
        return cmd_check()
    return cmd_diff(a.old, a.new)


if __name__ == "__main__":
    sys.exit(main())
