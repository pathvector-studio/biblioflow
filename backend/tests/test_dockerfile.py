"""backend/Dockerfile must not depend on the build context's file modes (no Docker needed).

COPY keeps the host's modes, so a checkout made under umask 077 (files 600, dirs 700) left the code
unreadable for the image's non-root user: the API failed with PermissionError on `alembic upgrade`
(restore drill, #359). Every COPY from the build context therefore sets --chmod; COPY --from=<stage>
copies files made inside a build stage (normal umask) and needs none.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

DOCKERFILE = Path(__file__).resolve().parents[1] / "Dockerfile"
if not DOCKERFILE.exists():  # the docker test run mounts only backend/{app,tests,alembic}; CI runs from the checkout
    pytest.skip("backend/Dockerfile is not in this checkout", allow_module_level=True)

READABLE = "--chmod=u=rwX,go=rX"


def _runtime_copies() -> list[str]:
    stage = None
    copies: list[str] = []
    for line in DOCKERFILE.read_text().splitlines():
        line = line.strip()
        if m := re.match(r"FROM\s+\S+\s+AS\s+(\S+)", line, re.IGNORECASE):
            stage = m.group(1)
        elif stage == "runtime" and line.startswith("COPY "):
            copies.append(line)
    return copies


def test_runtime_stage_has_copies() -> None:
    assert any("app ./app" in c for c in _runtime_copies())


def test_every_copy_from_the_build_context_sets_readable_modes() -> None:
    missing = [c for c in _runtime_copies() if "--from=" not in c and READABLE not in c.split()]
    assert missing == []


def test_the_image_runs_as_the_non_root_user() -> None:
    users = [line.split()[1] for line in DOCKERFILE.read_text().splitlines() if line.startswith("USER ")]
    assert users == ["app"]
