"""scripts/version.py: argument boundaries and no half-written state when a copy cannot be found."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
VERSION_SCRIPT = ROOT / "scripts" / "version.py"
if not VERSION_SCRIPT.exists():  # the docker test run mounts only backend/; CI runs from the checkout
    pytest.skip("scripts/version.py is not in this checkout", allow_module_level=True)

FILES = [
    "VERSION",
    "backend/pyproject.toml",
    "backend/uv.lock",
    "backend/app/__init__.py",
    "mcp/pyproject.toml",
    "mcp/uv.lock",
    "frontend/package.json",
    "frontend/package-lock.json",
    "README.md",
    "docs/api/openapi.json",
]


def _sandbox(tmp_path: Path) -> Path:
    """A copy of the script and every file it rewrites; the real checkout is never written."""
    repo = tmp_path / "repo"
    for rel in [*FILES, "scripts/version.py"]:
        dst = repo / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dst)
    return repo


def _snapshot(repo: Path) -> dict[str, bytes]:
    return {rel: (repo / rel).read_bytes() for rel in FILES}


def _run(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(repo / "scripts" / "version.py"), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def test_check_passes_on_the_checkout_copy(tmp_path: Path) -> None:
    repo = _sandbox(tmp_path)
    res = _run(repo, "check")
    assert res.returncode == 0, res.stderr


@pytest.mark.parametrize("bad", ["v1.2.3", "1.2", "1.2.3.4", "01.2.3", "1.2.3-beta", "1.2.3-rc.01", "", " 1.2.3"])
def test_set_rejects_invalid_version_without_writing(tmp_path: Path, bad: str) -> None:
    repo = _sandbox(tmp_path)
    before = _snapshot(repo)
    res = _run(repo, "set", bad)
    assert res.returncode != 0
    assert "is not X.Y.Z" in res.stderr
    assert _snapshot(repo) == before


def test_set_without_version_is_a_usage_error(tmp_path: Path) -> None:
    repo = _sandbox(tmp_path)
    before = _snapshot(repo)
    res = _run(repo, "set")
    assert res.returncode == 2
    assert _snapshot(repo) == before


def test_check_tag_mismatch_fails(tmp_path: Path) -> None:
    repo = _sandbox(tmp_path)
    version = (repo / "VERSION").read_text().strip()
    assert _run(repo, "check", "--tag", f"v{version}").returncode == 0
    res = _run(repo, "check", "--tag", version)  # tags carry a leading v
    assert res.returncode == 1
    assert "does not match VERSION" in res.stderr


def test_check_reports_a_copy_out_of_step(tmp_path: Path) -> None:
    repo = _sandbox(tmp_path)
    init = repo / "backend/app/__init__.py"
    init.write_text(init.read_text().replace('__version__ = "', '__version__ = "9', 1))
    res = _run(repo, "check")
    assert res.returncode == 1
    assert "backend/app/__init__.py" in res.stderr


@pytest.mark.parametrize("broken", ["README.md", "docs/api/openapi.json"])
def test_set_leaves_every_file_untouched_when_a_copy_is_missing(tmp_path: Path, broken: str) -> None:
    # A copy whose version line cannot be found must stop `set` before anything is written; otherwise
    # VERSION and the earlier copies are bumped and the later ones are not.
    repo = _sandbox(tmp_path)
    path = repo / broken
    path.write_text(path.read_text().replace('"version"', '"versio"').replace("**Status: early preview", "**Status:"))
    before = _snapshot(repo)
    res = _run(repo, "set", "99.0.0")
    assert res.returncode != 0
    assert f"{broken}: expected one version line" in res.stderr
    assert _snapshot(repo) == before


def test_set_writes_every_copy(tmp_path: Path) -> None:
    repo = _sandbox(tmp_path)
    res = _run(repo, "set", "99.1.2-rc.3")
    assert res.returncode == 0, res.stderr
    assert (repo / "VERSION").read_text() == "99.1.2-rc.3\n"
    assert _run(repo, "check", "--tag", "v99.1.2-rc.3").returncode == 0
