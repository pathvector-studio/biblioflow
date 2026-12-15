"""Unit tests for scripts/deploy.sh rollback guidance (no real Docker or network)."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DEPLOY_SCRIPT = REPO_ROOT / "scripts" / "deploy.sh"
if not DEPLOY_SCRIPT.exists():  # the docker test run mounts only backend/; CI runs from the checkout
    pytest.skip("scripts/deploy.sh is not in this checkout", allow_module_level=True)


def _make_executable(path: Path, content: str) -> None:
    path.write_text(content)
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _setup_deploy_fixture(
    tmp_path: Path,
    *,
    db_running_before: bool = True,
    db_running_after: bool = True,
    rev_before: str | None = "0011",
    rev_after: str | None = "0011",
    up_exit: int = 0,
    curl_exit: int = 0,
    backup_script: str | None = None,
) -> tuple[Path, dict[str, str], str, str]:
    """Create a bare origin, a clean clone with deploy.sh, and fake docker/curl on PATH."""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(origin)], check=True, capture_output=True)

    clone = tmp_path / "prod"
    subprocess.run(["git", "clone", str(origin), str(clone)], check=True, capture_output=True)
    for key, val in (("user.email", "test@example.com"), ("user.name", "Test")):
        subprocess.run(["git", "-C", str(clone), "config", key, val], check=True, capture_output=True)

    (clone / "scripts").mkdir()
    shutil.copy2(DEPLOY_SCRIPT, clone / "scripts" / "deploy.sh")
    _make_executable(
        clone / "scripts" / "backup.sh",
        backup_script
        or """#!/usr/bin/env bash
set -euo pipefail
mkdir -p "${BACKUP_DIR:-./backups}/20261215T000000Z"
printf ' ✓ snapshot %s/20261215T000000Z\\n' "${BACKUP_DIR:-./backups}"
""",
    )
    (clone / "README.md").write_text("v1\n")
    subprocess.run(["git", "-C", str(clone), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(clone), "commit", "-m", "v1"], check=True, capture_output=True)
    before = subprocess.run(
        ["git", "-C", str(clone), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()

    (clone / "README.md").write_text("v2\n")
    subprocess.run(["git", "-C", str(clone), "add", "README.md"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(clone), "commit", "-m", "v2"], check=True, capture_output=True)
    target = subprocess.run(
        ["git", "-C", str(clone), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    subprocess.run(["git", "-C", str(clone), "push", "-u", "origin", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(clone), "checkout", "--quiet", "--detach", before], check=True, capture_output=True)

    (clone / ".env").write_text("FRONTEND_PORT=3000\n")

    state = tmp_path / "state"
    state.mkdir()
    (state / "phase").write_text("before")

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    _make_executable(
        fake_bin / "docker",
        f"""#!/usr/bin/env bash
set -euo pipefail
phase="$(cat "{state}/phase")"
case "$*" in
  *"compose ps --status running --services"*|*"compose ps --services --status running"*)
    if [ "$phase" = "before" ]; then
      {"echo biblioflow-db" if db_running_before else "true"}
    else
      {"echo biblioflow-db" if db_running_after else "true"}
    fi
    ;;
  *"compose exec -T biblioflow-db"*)
    if [ "$phase" = "before" ]; then
      {f'echo "{rev_before}"' if rev_before is not None else "exit 1"}
    else
      {f'echo "{rev_after}"' if rev_after is not None else "exit 1"}
    fi
    ;;
  *"compose build"*)
    exit 0
    ;;
  *"compose up -d --wait"*)
    printf 'after' > "{state}/phase"
    exit {up_exit}
    ;;
  *)
    exit 0
    ;;
esac
""",
    )
    _make_executable(
        fake_bin / "curl",
        f"""#!/usr/bin/env bash
exit {curl_exit}
""",
    )

    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
    return clone, env, before, target


def test_deploy_script_syntax() -> None:
    r = subprocess.run(["bash", "-n", str(DEPLOY_SCRIPT)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_deploy_failure_unchanged_revision_suggests_deploy_rollback(tmp_path: Path) -> None:
    clone, env, before, _ = _setup_deploy_fixture(tmp_path, rev_before="0012", rev_after="0012", up_exit=1)
    r = subprocess.run(["bash", "scripts/deploy.sh", "origin/main"], cwd=clone, env=env, capture_output=True, text=True)
    assert r.returncode != 0
    assert "Database revision unchanged (0012)" in r.stderr
    assert f"Roll back: scripts/deploy.sh {before}" in r.stderr
    assert "Can't locate revision" not in r.stderr


def test_deploy_failure_after_migration_requires_restore(tmp_path: Path) -> None:
    clone, env, before, _ = _setup_deploy_fixture(tmp_path, rev_before="0011", rev_after="0012", curl_exit=1)
    r = subprocess.run(["bash", "scripts/deploy.sh", "origin/main"], cwd=clone, env=env, capture_output=True, text=True)
    assert r.returncode != 0
    assert "Database migrated (0011 -> 0012)" in r.stderr
    assert "Can't locate revision" in r.stderr
    assert "scripts/restore.sh --yes ./backups/20261215T000000Z" in r.stderr
    assert f"git checkout --detach {before}" in r.stderr
    assert "docker compose up -d --no-start" in r.stderr


def test_deploy_failure_points_at_same_second_suffixed_backup(tmp_path: Path) -> None:
    # backup.sh names a same-second snapshot <stamp>-NN (#148). Earlier snapshots of the same second
    # (the base one and -01) already exist; this deploy's backup is -02 and the guidance must name it.
    backup_script = """#!/usr/bin/env bash
set -euo pipefail
dir="${BACKUP_DIR:-./backups}"
mkdir -p "$dir/20261215T000000Z" "$dir/20261215T000000Z-01" "$dir/20261215T000000Z-02"
printf ' ✓ database dumped (1K)\\n'
printf ' ✓ snapshot %s/20261215T000000Z-02\\n' "$dir"
printf ' ✓ removed old snapshot %s/20261214T000000Z\\n' "$dir"
"""
    clone, env, _, _ = _setup_deploy_fixture(
        tmp_path, rev_before="0011", rev_after="0012", curl_exit=1, backup_script=backup_script
    )
    r = subprocess.run(["bash", "scripts/deploy.sh", "origin/main"], cwd=clone, env=env, capture_output=True, text=True)
    assert r.returncode != 0
    assert "scripts/restore.sh --yes ./backups/20261215T000000Z-02 " in r.stderr
    assert " ✓ snapshot ./backups/20261215T000000Z-02" in r.stdout  # backup.sh output is still shown


def test_deploy_failure_when_revision_unavailable(tmp_path: Path) -> None:
    clone, env, before, _ = _setup_deploy_fixture(
        tmp_path, db_running_before=False, db_running_after=True, rev_before=None, rev_after="0012", up_exit=1
    )
    r = subprocess.run(["bash", "scripts/deploy.sh", "origin/main"], cwd=clone, env=env, capture_output=True, text=True)
    assert r.returncode != 0
    assert "database was not running before deploy" in r.stderr
    assert "scripts/restore.sh --yes" in r.stderr
    assert f"scripts/deploy.sh {before}" in r.stderr


def test_deploy_failure_when_alembic_query_fails(tmp_path: Path) -> None:
    clone, env, before, _ = _setup_deploy_fixture(
        tmp_path, db_running_before=True, db_running_after=True, rev_before=None, rev_after=None, up_exit=1
    )
    r = subprocess.run(["bash", "scripts/deploy.sh", "origin/main"], cwd=clone, env=env, capture_output=True, text=True)
    assert r.returncode != 0
    assert "could not read database revision before/after deploy" in r.stderr
    assert "scripts/restore.sh --yes ./backups/20261215T000000Z" in r.stderr
    assert f"scripts/deploy.sh {before}" in r.stderr


def test_deploy_success(tmp_path: Path) -> None:
    clone, env, _, target = _setup_deploy_fixture(tmp_path, rev_before="0011", rev_after="0012", up_exit=0, curl_exit=0)
    r = subprocess.run(["bash", "scripts/deploy.sh", "origin/main"], cwd=clone, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "deployed " in r.stdout
    head = subprocess.run(["git", "-C", str(clone), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    assert head == target
