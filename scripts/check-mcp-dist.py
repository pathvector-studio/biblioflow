#!/usr/bin/env python3
"""Verify built biblitide-mcp sdist and wheel (specs/dist-clients.md R1, R3).

Checks:
- Exactly one wheel and one sdist matching VERSION (PEP 440 normalized).
- Wheel contains biblitide_mcp sources, entry_points.txt, and .dist-info/licenses/LICENSE matching root LICENSE.
- Wheel METADATA satisfies PyPI / PEP 639 requirements (no deprecated License:: classifier with License-Expression,
  required Project-URLs, Markdown README body).
- Sdist contains LICENSE, README.md, pyproject.toml, PKG-INFO, src/biblitide_mcp and excludes uv.lock / tests/.
"""

from __future__ import annotations

import email
import re
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def pep440_version(raw: str) -> str:
    # 1.0.0-rc.1 -> 1.0.0rc1; 0.4.0 -> 0.4.0
    return re.sub(r"-rc\.(\d+)$", r"rc\1", raw.strip())


def main(argv: list[str]) -> int:
    dist_dir = Path(argv[1]) if len(argv) > 1 else ROOT / "mcp" / "dist"
    raw_version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    expected = pep440_version(raw_version)
    root_license = (ROOT / "LICENSE").read_text(encoding="utf-8").strip()

    errors: list[str] = []
    wheels = sorted(dist_dir.glob("*.whl"))
    sdists = sorted(dist_dir.glob("*.tar.gz"))

    expected_whl = f"biblitide_mcp-{expected}-py3-none-any.whl"
    expected_sdist = f"biblitide_mcp-{expected}.tar.gz"

    if [p.name for p in wheels] != [expected_whl]:
        errors.append(f"expected wheel [{expected_whl}], found {[p.name for p in wheels]}")
    if [p.name for p in sdists] != [expected_sdist]:
        errors.append(f"expected sdist [{expected_sdist}], found {[p.name for p in sdists]}")

    if wheels:
        with zipfile.ZipFile(wheels[0]) as zf:
            names = set(zf.namelist())
            for req in (
                "biblitide_mcp/__init__.py",
                "biblitide_mcp/__main__.py",
                "biblitide_mcp/client.py",
                "biblitide_mcp/server.py",
                "biblitide_mcp/wrap.py",
            ):
                if req not in names:
                    errors.append(f"wheel missing {req}")

            dist_info = f"biblitide_mcp-{expected}.dist-info"
            lic_path = f"{dist_info}/licenses/LICENSE"
            if lic_path not in names:
                errors.append(f"wheel missing {lic_path}")
            elif zf.read(lic_path).decode("utf-8").strip() != root_license:
                errors.append("wheel LICENSE differs from repository LICENSE")

            ep_path = f"{dist_info}/entry_points.txt"
            if ep_path not in names:
                errors.append(f"wheel missing {ep_path}")
            else:
                ep = zf.read(ep_path).decode("utf-8")
                if "biblitide-mcp = biblitide_mcp.__main__:main" not in ep:
                    errors.append("wheel entry_points.txt missing biblitide-mcp console script")

            meta_path = f"{dist_info}/METADATA"
            if meta_path not in names:
                errors.append(f"wheel missing {meta_path}")
            else:
                msg = email.message_from_bytes(zf.read(meta_path))
                if msg.get("Name") != "biblitide-mcp":
                    errors.append(f"METADATA Name={msg.get('Name')!r}")
                if msg.get("Version") != expected:
                    errors.append(f"METADATA Version={msg.get('Version')!r}, expected {expected!r}")
                if not (msg.get("Summary") or "").strip():
                    errors.append("METADATA Summary is empty")
                if msg.get("License-Expression") != "MIT":
                    errors.append(f"METADATA License-Expression={msg.get('License-Expression')!r}")
                if "LICENSE" not in msg.get_all("License-File", []):
                    errors.append("METADATA missing License-File: LICENSE")
                if msg.get("Description-Content-Type") != "text/markdown":
                    errors.append(f"METADATA Description-Content-Type={msg.get('Description-Content-Type')!r}")
                if len((msg.get_payload() or "").strip()) < 200:
                    errors.append("METADATA long description (README) is unexpectedly short")
                for c in msg.get_all("Classifier", []):
                    if c.startswith("License ::"):
                        errors.append(f"METADATA has deprecated License classifier alongside License-Expression: {c}")
                urls = {u.split(",", 1)[0].strip() for u in msg.get_all("Project-URL", [])}
                for key in ("Homepage", "Repository", "Issues", "Changelog"):
                    if key not in urls:
                        errors.append(f"METADATA missing Project-URL: {key}")
                # The old site name must not come back into what PyPI shows (Project-URLs, README body).
                for u in msg.get_all("Project-URL", []):
                    if "pathvector.dev" in u:
                        errors.append(f"METADATA Project-URL uses the old domain: {u}")
                if "pathvector.dev" in (msg.get_payload() or ""):
                    errors.append("METADATA long description (README) mentions the old domain pathvector.dev")

    if sdists:
        prefix = f"biblitide_mcp-{expected}/"
        with tarfile.open(sdists[0], "r:gz") as tf:
            names = set(tf.getnames())
            for req in (
                f"{prefix}LICENSE",
                f"{prefix}README.md",
                f"{prefix}pyproject.toml",
                f"{prefix}PKG-INFO",
                f"{prefix}src/biblitide_mcp/__main__.py",
            ):
                if req not in names:
                    errors.append(f"sdist missing {req}")
            for bad in names:
                rel = bad[len(prefix) :] if bad.startswith(prefix) else bad
                if rel == "uv.lock" or rel.startswith("tests/") or rel == "tests":
                    errors.append(f"sdist must not include {rel}")

    if errors:
        for e in errors:
            print(f"::error::{e}", file=sys.stderr)
        return 1
    print(f"biblitide-mcp {expected}: sdist and wheel metadata/contents verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
