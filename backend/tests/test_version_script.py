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


@pytest.mark.parametrize("valid", ["0.0.0", "0.0.0-rc.0", "10.20.30-rc.10"])
def test_set_accepts_zero_and_multidigit_semver_boundaries(tmp_path: Path, valid: str) -> None:
    repo = _sandbox(tmp_path)
    res = _run(repo, "set", valid)
    assert res.returncode == 0, res.stderr
    assert (repo / "VERSION").read_text() == f"{valid}\n"
    assert _run(repo, "check", "--tag", f"v{valid}").returncode == 0


@pytest.mark.parametrize(
    "bad",
    ["1.02.3", "1.2.03", "1.2.3+build1", "1.2.3-rc", "1.2.3-rc.", "1.2.3-rc.-1", "1.2.3 "],
)
def test_set_rejects_additional_invalid_semver_variants(tmp_path: Path, bad: str) -> None:
    repo = _sandbox(tmp_path)
    before = _snapshot(repo)
    res = _run(repo, "set", bad)
    assert res.returncode != 0
    assert "is not X.Y.Z" in res.stderr
    assert _snapshot(repo) == before


@pytest.mark.xfail(
    strict=True,
    reason="bug in scripts/version.py line 18: SEMVER uses '$' instead of '\\Z', so a trailing newline "
    "('1.2.3\\n') passes validation and writes a literal newline into VERSION and JSON files before "
    "check() crashes with JSONDecodeError, leaving files half-corrupted.",
)
def test_set_rejects_trailing_newline_in_version_without_writing(tmp_path: Path) -> None:
    repo = _sandbox(tmp_path)
    before = _snapshot(repo)
    res = _run(repo, "set", "1.2.3\n")
    assert res.returncode != 0
    assert "is not X.Y.Z" in res.stderr
    assert _snapshot(repo) == before


@pytest.mark.parametrize("args", [[], ["bump"], ["check", "extra"], ["set", "1.2.3", "extra"]])
def test_cli_usage_errors_exit_with_code_2(tmp_path: Path, args: list[str]) -> None:
    repo = _sandbox(tmp_path)
    before = _snapshot(repo)
    res = _run(repo, *args)
    assert res.returncode == 2
    assert _snapshot(repo) == before


@pytest.mark.parametrize("bad_tag", ["", "v99.99.99", "v0.0.0-rc.0"])
def test_check_rejects_empty_or_wrong_tag(tmp_path: Path, bad_tag: str) -> None:
    repo = _sandbox(tmp_path)
    res = _run(repo, "check", "--tag", bad_tag)
    assert res.returncode == 1
    assert "does not match VERSION" in res.stderr


def test_check_fails_when_version_file_has_invalid_semver(tmp_path: Path) -> None:
    repo = _sandbox(tmp_path)
    (repo / "VERSION").write_text("not-a-semver\n")
    res = _run(repo, "check")
    assert res.returncode == 1
    assert "is not X.Y.Z or X.Y.Z-rc.N" in res.stderr


def test_check_reports_all_out_of_step_copies(tmp_path: Path) -> None:
    repo = _sandbox(tmp_path)
    for rel, old, new in (
        ("backend/app/__init__.py", '__version__ = "', '__version__ = "9'),
        ("mcp/pyproject.toml", 'version = "', 'version = "9'),
    ):
        p = repo / rel
        p.write_text(p.read_text().replace(old, new, 1))
    res = _run(repo, "check")
    assert res.returncode == 1
    assert "backend/app/__init__.py" in res.stderr
    assert "mcp/pyproject.toml" in res.stderr


def test_set_and_check_fail_on_duplicate_version_line_without_writing(tmp_path: Path) -> None:
    repo = _sandbox(tmp_path)
    pyproj = repo / "backend/pyproject.toml"
    version = (repo / "VERSION").read_text().strip()
    pyproj.write_text(pyproj.read_text() + f'\nversion = "{version}"\n')
    before = _snapshot(repo)

    res_check = _run(repo, "check")
    assert res_check.returncode != 0
    assert "backend/pyproject.toml: expected one version line, found 2" in res_check.stderr

    res_set = _run(repo, "set", "99.0.0")
    assert res_set.returncode != 0
    assert "backend/pyproject.toml: expected one version line, found 2" in res_set.stderr
    assert _snapshot(repo) == before


def test_set_fails_without_modifying_other_files_when_a_copy_file_is_absent(tmp_path: Path) -> None:
    repo = _sandbox(tmp_path)
    (repo / "mcp/pyproject.toml").unlink()
    remaining = [rel for rel in FILES if rel != "mcp/pyproject.toml"]
    before = {rel: (repo / rel).read_bytes() for rel in remaining}

    res = _run(repo, "set", "99.0.0")
    assert res.returncode != 0
    assert {rel: (repo / rel).read_bytes() for rel in remaining} == before


def test_check_fails_when_json_copy_is_malformed(tmp_path: Path) -> None:
    repo = _sandbox(tmp_path)
    pkg = repo / "frontend/package.json"
    pkg.write_text(pkg.read_text() + "\n{broken json\n")
    res = _run(repo, "check")
    assert res.returncode != 0
