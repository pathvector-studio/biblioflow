#!/usr/bin/env python3
"""The /api/v1 OpenAPI snapshot (docs/api/openapi.json) and the breaking-change check (specs/v1-compat.md).

  cd backend && uv run python ../scripts/openapi.py           # print the snapshot built from the code
  cd backend && uv run python ../scripts/openapi.py write     # rewrite docs/api/openapi.json
  cd backend && uv run python ../scripts/openapi.py check     # the file matches the code (CI)
  python3 scripts/openapi.py diff OLD.json NEW.json           # 1 if NEW breaks clients of OLD
  python3 scripts/openapi.py breaking-noted CHANGELOG.md SECTION...   # 0 if a section has a "### Breaking" line

Building the snapshot needs the backend's dependencies (uv) but no database, Valkey or network: the settings
get placeholder values and nothing connects. `diff` and `breaking-noted` use the standard library only, so CI
can compare two snapshots (one from `git show <tag>:docs/api/openapi.json`) without installing anything.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT = ROOT / "docs" / "api" / "openapi.json"
REGENERATE = "cd backend && uv run python ../scripts/openapi.py write"
PREFIX = "/api/v1"
METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")

# ---------------------------------------------------------------------------------------------------------------
# Snapshot


def placeholder_settings() -> None:
    """Put the backend on sys.path and give it placeholder settings, so the environment cannot change a snapshot."""
    sys.path.insert(0, str(ROOT / "backend"))
    from app.core.config import Settings  # noqa: PLC0415 (needs the backend on sys.path)

    # The environment must not change the snapshot: drop every setting and supply only the required ones.
    fields = {name.upper() for name in Settings.model_fields}
    for key in list(os.environ):
        if key.upper() in fields:
            del os.environ[key]
    placeholder = "openapi-snapshot-" * 4  # never used to sign anything; only satisfies the settings' validation
    os.environ.update(
        DATABASE_URL="postgresql+asyncpg://localhost:5432/openapi",
        REDIS_URL="redis://localhost:6379/0",
        JWT_SECRET=placeholder,
    )


def build() -> dict[str, Any]:
    """The OpenAPI document of /api/v1, built from the code with placeholder settings (no connection is made)."""
    placeholder_settings()
    from app.main import create_app  # noqa: PLC0415

    spec = create_app().openapi()  # independent of ENABLE_DOCS (which only decides whether it is served)
    spec["paths"] = {p: v for p, v in spec.get("paths", {}).items() if p == PREFIX or p.startswith(PREFIX + "/")}
    # Outgoing webhook events (specs/plugin-system.md): kept so that `diff` covers their shape.
    spec["webhooks"] = spec.get("webhooks") or {}
    return spec


def dumps(spec: dict[str, Any]) -> str:
    return json.dumps(spec, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def cmd_check() -> int:
    want = dumps(build())
    have = SNAPSHOT.read_text(encoding="utf-8") if SNAPSHOT.exists() else ""
    if have == want:
        print(f"{SNAPSHOT.relative_to(ROOT)} matches the code.")
        return 0
    print(f"::error::{SNAPSHOT.relative_to(ROOT)} does not match the API in the code. Regenerate it: {REGENERATE}")
    return 1


# ---------------------------------------------------------------------------------------------------------------
# Diff. Covers what FastAPI emits: $ref only into #/components/schemas, nullability as anyOf [..., {type: null}].


class Differ:
    """Directions of `schema`: "request" (the client sends it, the server reads it), "response" (the server sends
    it, the client reads it) and "sent" (like "response", but also a removed enum value and a new required property
    are breaking: scripts/plugin_protocol.py uses it for the plugin request, specs/plugin-stage2-metadata.md 7).

    `strict_bounds` (off for /api/v1) also treats a tighter length / range / pattern or newly forbidden extra
    properties in "request" schemas as breaking."""

    ref_prefix = "#/components/schemas/"

    def __init__(self, old: dict[str, Any], new: dict[str, Any], *, strict_bounds: bool = False) -> None:
        self.old, self.new = old, new
        self.strict_bounds = strict_bounds
        self.breaking: list[str] = []
        self.compatible: list[str] = []

    # -- helpers ------------------------------------------------------------------------------------------------

    def _resolve(self, doc: dict[str, Any], schema: Any) -> tuple[dict[str, Any], str | None]:
        """Follow $ref (also a lone $ref inside allOf, which older FastAPI emits for fields with a description)."""
        seen: set[str] = set()
        name = None
        prefix = self.ref_prefix
        while isinstance(schema, dict):
            ref = schema.get("$ref")
            if ref is None and len(schema.get("allOf") or []) == 1:
                ref = schema["allOf"][0].get("$ref") if isinstance(schema["allOf"][0], dict) else None
            if not ref or ref in seen:
                break
            seen.add(ref)
            if not ref.startswith(prefix):
                raise ValueError(f"unsupported $ref {ref!r} (only {prefix}...)")
            name = ref[len(prefix) :]
            defs: Any = doc
            for key in prefix[2:].strip("/").split("/"):
                defs = defs.get(key, {}) if isinstance(defs, dict) else {}
            schema = defs.get(name, {}) if isinstance(defs, dict) else {}
        return (schema if isinstance(schema, dict) else {}), name

    def _types(self, doc: dict[str, Any], schema: Any, depth: int = 0) -> set[str]:
        """The JSON types a value may have; empty set = anything (no constraint)."""
        schema, _ = self._resolve(doc, schema)
        members = schema.get("anyOf") or schema.get("oneOf")
        if members and depth < 20:
            out: set[str] = set()
            for m in members:
                t = self._types(doc, m, depth + 1)
                if not t:
                    return set()
                out |= t
            return out
        t = schema.get("type")
        if isinstance(t, list):
            return set(t)
        if isinstance(t, str):
            return {t}
        if "properties" in schema or "additionalProperties" in schema:
            return {"object"}
        if "enum" in schema:
            return {_json_type(v) for v in schema["enum"]}
        if "const" in schema:
            return {_json_type(schema["const"])}
        return set()

    def _unwrap(self, doc: dict[str, Any], schema: Any) -> tuple[dict[str, Any], str | None]:
        """The single non-null member of an anyOf/oneOf (Optional[X] -> X), resolved."""
        schema, name = self._resolve(doc, schema)
        members = schema.get("anyOf") or schema.get("oneOf")
        if members:
            rest = [m for m in members if not (isinstance(m, dict) and m.get("type") == "null")]
            if len(rest) == 1:
                return self._resolve(doc, rest[0])
        return schema, name

    def _enum(self, doc: dict[str, Any], schema: Any) -> list[Any] | None:
        schema, _ = self._resolve(doc, schema)
        if "enum" in schema:
            return list(schema["enum"])
        if "const" in schema:
            return [schema["const"]]
        members = schema.get("anyOf") or schema.get("oneOf")
        if members:
            values: list[Any] = []
            for m in members:
                if isinstance(m, dict) and m.get("type") == "null":
                    continue
                e = self._enum(doc, m)
                if e is None:
                    return None
                values += e
            return values
        return None

    # -- schemas ------------------------------------------------------------------------------------------------

    def schema(self, where: str, old: Any, new: Any, direction: str, seen: frozenset[tuple[str, str]] = frozenset()) -> None:
        """direction: "request" (the client sends it), "response" (the client reads it) or "sent" (see the class)."""
        old_types, new_types = self._types(self.old, old), self._types(self.new, new)
        if direction in ("response", "sent"):
            # A client reading the field must still understand every value: no new type (e.g. becoming nullable).
            if old_types and (not new_types or not new_types <= old_types):
                self.breaking.append(f"{where}: {direction} type changed from {_fmt(old_types)} to {_fmt(new_types)}")
                return
            if direction == "sent":
                # The reader may rely on getting a value it got before (e.g. a `kind`); adding one is compatible.
                old_enum, new_enum = self._enum(self.old, old), self._enum(self.new, new)
                if old_enum is not None and new_enum is not None:
                    gone = [v for v in old_enum if v not in new_enum]
                    if gone:
                        self.breaking.append(f"{where}: enum value(s) {', '.join(map(json.dumps, gone))} no longer sent")
        else:
            # Every value a client sent before must still be accepted.
            if new_types and (not old_types or not old_types <= new_types):
                self.breaking.append(f"{where}: request type changed from {_fmt(old_types)} to {_fmt(new_types)}")
                return
            old_enum, new_enum = self._enum(self.old, old), self._enum(self.new, new)
            if old_enum is not None and new_enum is not None:
                gone = [v for v in old_enum if v not in new_enum]
                if gone:
                    self.breaking.append(f"{where}: enum value(s) {', '.join(map(json.dumps, gone))} no longer accepted")

        o, oname = self._unwrap(self.old, old)
        n, nname = self._unwrap(self.new, new)
        if self.strict_bounds and direction == "request":
            self._bounds(where, o, n)
        if oname and nname:
            key = (oname, nname)
            if key in seen:
                return
            seen = seen | {key}

        if "items" in o and "items" in n:
            self.schema(f"{where}[]", o["items"], n["items"], direction, seen)
        if isinstance(o.get("additionalProperties"), dict) and isinstance(n.get("additionalProperties"), dict):
            self.schema(f"{where}{{*}}", o["additionalProperties"], n["additionalProperties"], direction, seen)
        if "properties" in o or "properties" in n:
            self._properties(where, o, n, direction, seen)

    def _properties(self, where: str, o: dict[str, Any], n: dict[str, Any], direction: str, seen: frozenset[tuple[str, str]]) -> None:
        op, np_ = o.get("properties") or {}, n.get("properties") or {}
        oreq, nreq = set(o.get("required") or []), set(n.get("required") or [])
        for name in sorted(op.keys() | np_.keys()):
            at = f"{where}.{name}"
            if direction in ("response", "sent"):
                if name not in np_:
                    self.breaking.append(f"{at}: {direction} property removed")
                    continue
                if name not in op:
                    if direction == "sent" and name in nreq:
                        self.breaking.append(f"{at}: new required sent property")
                    else:
                        self.compatible.append(f"{at}: {direction} property added")
                    continue
                if name in oreq and name not in nreq:
                    self.breaking.append(f"{at}: {direction} property no longer required (may be missing)")
            else:
                if name not in op:
                    if name in nreq:
                        self.breaking.append(f"{at}: new required request property")
                    else:
                        self.compatible.append(f"{at}: optional request property added")
                    continue
                if name not in np_:
                    self.compatible.append(f"{at}: request property removed")
                    continue
                if name not in oreq and name in nreq:
                    self.breaking.append(f"{at}: request property became required")
            self.schema(at, op[name], np_[name], direction, seen)

    _LOWER = ("minLength", "minItems", "minimum", "exclusiveMinimum")
    _UPPER = ("maxLength", "maxItems", "maximum", "exclusiveMaximum")

    def _bounds(self, where: str, o: dict[str, Any], n: dict[str, Any]) -> None:
        """A value accepted before must still be accepted (only with strict_bounds, for "request" schemas)."""
        for key in self._LOWER + self._UPPER:
            ov, nv = o.get(key), n.get(key)
            if nv is None or ov == nv:
                continue
            if ov is None or (nv > ov if key in self._LOWER else nv < ov):
                self.breaking.append(f"{where}: {key} tightened from {ov} to {nv}")
        if n.get("pattern") is not None and n.get("pattern") != o.get("pattern"):
            self.breaking.append(f"{where}: pattern changed")
        if n.get("additionalProperties") is False and o.get("additionalProperties") is not False:
            self.breaking.append(f"{where}: unknown properties no longer accepted")

    # -- operations ---------------------------------------------------------------------------------------------

    def run(self) -> Differ:
        self._webhooks(self.old.get("webhooks") or {}, self.new.get("webhooks") or {})
        opaths, npaths = self.old.get("paths") or {}, self.new.get("paths") or {}
        for path in sorted(opaths.keys() | npaths.keys()):
            oops, nops = opaths.get(path) or {}, npaths.get(path) or {}
            for method in METHODS:
                op, np_ = oops.get(method), nops.get(method)
                label = f"{method.upper()} {path}"
                if op is not None and np_ is None:
                    self.breaking.append(f"{label}: removed")
                elif op is None and np_ is not None:
                    self.compatible.append(f"{label}: added")
                elif op is not None and np_ is not None:
                    self._operation(label, op, np_, oops.get("parameters") or [], nops.get("parameters") or [])
        return self

    def _webhooks(self, old: dict[str, Any], new: dict[str, Any]) -> None:
        """Outgoing events: BiblioFlow sends the body and the receiver reads it, so it is compared like a response
        (removing an event type or a property, or widening a type, breaks receivers; adding either does not)."""
        for name in sorted(old.keys() | new.keys()):
            label = f"webhook {name}"
            if name not in new:
                self.breaking.append(f"{label}: event type removed")
                continue
            if name not in old:
                self.compatible.append(f"{label}: event type added")
                continue
            for method in METHODS:
                op, np_ = (old[name] or {}).get(method), (new[name] or {}).get(method)
                if op is None or np_ is None:
                    if op is not None:
                        self.breaking.append(f"{label} ({method.upper()}): removed")
                    continue
                ob, _ = self._resolve(self.old, op.get("requestBody") or {})
                nb, _ = self._resolve(self.new, np_.get("requestBody") or {})
                ocontent, ncontent = ob.get("content") or {}, nb.get("content") or {}
                for media in sorted(ocontent.keys() | ncontent.keys()):
                    if media not in ncontent:
                        self.breaking.append(f"{label} body ({media}): content type removed")
                    elif media in ocontent:
                        old_schema, new_schema = ocontent[media].get("schema", {}), ncontent[media].get("schema", {})
                        self.schema(f"{label} body ({media})", old_schema, new_schema, "response")

    def _operation(self, label: str, op: dict[str, Any], np_: dict[str, Any], opar: list[Any], npar: list[Any]) -> None:
        self._parameters(label, opar + (op.get("parameters") or []), npar + (np_.get("parameters") or []))
        self._request_body(label, op.get("requestBody"), np_.get("requestBody"))
        self._responses(label, op.get("responses") or {}, np_.get("responses") or {})

    def _parameters(self, label: str, old: list[Any], new: list[Any]) -> None:
        def index(doc: dict[str, Any], params: list[Any]) -> dict[tuple[str, str], dict[str, Any]]:
            out = {}
            for p in params:
                p, _ = self._resolve(doc, p)
                out[(p.get("in", ""), p.get("name", ""))] = p
            return out

        o, n = index(self.old, old), index(self.new, new)
        for key in sorted(o.keys() | n.keys()):
            where = f"{label} {key[0]} parameter {key[1]!r}"
            if key not in n:
                self.compatible.append(f"{where}: removed")
            elif key not in o:
                if n[key].get("required"):
                    self.breaking.append(f"{where}: new required parameter")
                else:
                    self.compatible.append(f"{where}: optional parameter added")
            else:
                if not o[key].get("required") and n[key].get("required"):
                    self.breaking.append(f"{where}: became required")
                self.schema(where, o[key].get("schema", {}), n[key].get("schema", {}), "request")

    def _request_body(self, label: str, old: Any, new: Any) -> None:
        old, _ = self._resolve(self.old, old or {})
        new, _ = self._resolve(self.new, new or {})
        if not new:
            return
        if not old:
            if new.get("required"):
                self.breaking.append(f"{label} request body: new required body")
            else:
                self.compatible.append(f"{label} request body: optional body added")
            return
        if not old.get("required") and new.get("required"):
            self.breaking.append(f"{label} request body: became required")
        ocontent, ncontent = old.get("content") or {}, new.get("content") or {}
        for media in sorted(ocontent.keys() & ncontent.keys()):
            self.schema(f"{label} request body ({media})", ocontent[media].get("schema", {}), ncontent[media].get("schema", {}), "request")

    def _responses(self, label: str, old: dict[str, Any], new: dict[str, Any]) -> None:
        for code in sorted(old.keys() | new.keys()):
            if not str(code).startswith("2"):
                continue
            where = f"{label} response {code}"
            if code not in new:
                self.breaking.append(f"{where}: success status code removed")
                continue
            if code not in old:
                self.compatible.append(f"{where}: success status code added")
                continue
            o, _ = self._resolve(self.old, old[code])
            n, _ = self._resolve(self.new, new[code])
            ocontent, ncontent = o.get("content") or {}, n.get("content") or {}
            for media in sorted(ocontent.keys() | ncontent.keys()):
                if media not in ncontent:
                    self.breaking.append(f"{where} ({media}): content type removed")
                elif media not in ocontent:
                    self.compatible.append(f"{where} ({media}): content type added")
                else:
                    self.schema(f"{where} ({media})", ocontent[media].get("schema", {}), ncontent[media].get("schema", {}), "response")


def _json_type(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, int):
        return "integer"
    if isinstance(v, float):
        return "number"
    if isinstance(v, str):
        return "string"
    return "array" if isinstance(v, list) else "object"


def _fmt(types: set[str]) -> str:
    return "|".join(sorted(types)) if types else "any"


def diff(old: dict[str, Any], new: dict[str, Any]) -> tuple[list[str], list[str]]:
    d = Differ(old, new).run()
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


# ---------------------------------------------------------------------------------------------------------------
# Changelog


def breaking_noted(changelog: str, sections: list[str]) -> bool:
    """True when one of the sections (`Unreleased`, `1.2.3`) has a `### Breaking` heading with at least one item."""
    current: str | None = None
    in_breaking = False
    for line in changelog.splitlines():
        m = re.match(r"^## \[([^\]]+)\]", line)
        if m:
            current, in_breaking = m.group(1), False
            continue
        if line.startswith("### "):
            in_breaking = current in sections and line[4:].strip().lower() == "breaking"
            continue
        if in_breaking and re.match(r"^\s*[-*] \S", line):
            return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("generate", help="print the snapshot (default)")
    sub.add_parser("write", help=f"rewrite {SNAPSHOT.relative_to(ROOT)}")
    sub.add_parser("check", help="fail when the file does not match the code")
    d = sub.add_parser("diff", help="list breaking and compatible changes from OLD to NEW")
    d.add_argument("old")
    d.add_argument("new")
    b = sub.add_parser("breaking-noted", help="0 when a changelog section has a ### Breaking item")
    b.add_argument("changelog")
    b.add_argument("sections", nargs="+")
    a = ap.parse_args()

    if a.cmd in (None, "generate"):
        sys.stdout.write(dumps(build()))
        return 0
    if a.cmd == "write":
        SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
        SNAPSHOT.write_text(dumps(build()), encoding="utf-8")
        print(f"wrote {SNAPSHOT.relative_to(ROOT)}")
        return 0
    if a.cmd == "check":
        return cmd_check()
    if a.cmd == "diff":
        return cmd_diff(a.old, a.new)
    return 0 if breaking_noted(Path(a.changelog).read_text(encoding="utf-8"), a.sections) else 1


if __name__ == "__main__":
    sys.exit(main())
