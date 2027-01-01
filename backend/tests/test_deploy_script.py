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
    build_exit: int = 0,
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
printf '%s\\n' "$*" >> "{state}/docker.log"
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
    exit {build_exit}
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
printf '%s\\n' "$*" >> "{state}/curl.log"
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


# --- boundaries: refusals happen before anything changes; failures leave a usable state ---------


def _git(clone: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(clone), *args], check=True, capture_output=True, text=True).stdout.strip()


def _calls(tmp_path: Path, name: str) -> list[str]:
    log = tmp_path / "state" / name
    return log.read_text().splitlines() if log.exists() else []


def _deploy(clone: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", "scripts/deploy.sh", *args], cwd=clone, env=env, capture_output=True, text=True)


def test_deploy_refuses_without_env_file(tmp_path: Path) -> None:
    clone, env, before, _ = _setup_deploy_fixture(tmp_path)
    (clone / ".env").unlink()
    r = _deploy(clone, env, "origin/main")
    assert r.returncode == 1
    assert ".env not found" in r.stderr
    assert _git(clone, "rev-parse", "HEAD") == before
    assert _calls(tmp_path, "docker.log") == []
    assert not (clone / "backups").exists()


def test_deploy_refuses_a_dirty_tracked_file(tmp_path: Path) -> None:
    clone, env, before, _ = _setup_deploy_fixture(tmp_path)
    (clone / "README.md").write_text("local edit\n")
    r = _deploy(clone, env, "origin/main")
    assert r.returncode == 1
    assert "local changes" in r.stderr
    assert _git(clone, "rev-parse", "HEAD") == before
    assert (clone / "README.md").read_text() == "local edit\n"  # the edit is not thrown away
    assert _calls(tmp_path, "docker.log") == []
    assert not (clone / "backups").exists()


def test_deploy_refuses_a_staged_change(tmp_path: Path) -> None:
    clone, env, before, _ = _setup_deploy_fixture(tmp_path)
    (clone / "staged.txt").write_text("x\n")
    _git(clone, "add", "staged.txt")
    r = _deploy(clone, env, "origin/main")
    assert r.returncode == 1
    assert "local changes" in r.stderr
    assert _git(clone, "rev-parse", "HEAD") == before


def test_deploy_ignores_untracked_files(tmp_path: Path) -> None:
    # .env, data/ and backups/ are untracked in a real clone; they must not block a deploy.
    clone, env, _, target = _setup_deploy_fixture(tmp_path)
    (clone / "untracked.txt").write_text("x\n")
    r = _deploy(clone, env, "origin/main")
    assert r.returncode == 0, r.stderr
    assert _git(clone, "rev-parse", "HEAD") == target
    assert (clone / "untracked.txt").exists()


@pytest.mark.parametrize("ref", ["no-such-branch", "v99.99.99", "0" * 40, "origin/main~5", "HEAD:README.md"])
def test_deploy_unknown_ref_changes_nothing(tmp_path: Path, ref: str) -> None:
    clone, env, before, _ = _setup_deploy_fixture(tmp_path)
    r = _deploy(clone, env, ref)
    assert r.returncode == 1
    assert f"unknown ref: {ref}" in r.stderr
    assert _git(clone, "rev-parse", "HEAD") == before
    assert _calls(tmp_path, "docker.log") == []  # no backup, no build
    assert not (clone / "backups").exists()


def test_deploy_default_ref_is_origin_main(tmp_path: Path) -> None:
    clone, env, _, target = _setup_deploy_fixture(tmp_path)
    r = _deploy(clone, env)
    assert r.returncode == 0, r.stderr
    assert "deploying origin/main " in r.stdout
    assert _git(clone, "rev-parse", "HEAD") == target


def test_deploy_rolls_back_to_a_commit_hash(tmp_path: Path) -> None:
    clone, env, before, target = _setup_deploy_fixture(tmp_path)
    assert _deploy(clone, env, "origin/main").returncode == 0
    assert _git(clone, "rev-parse", "HEAD") == target
    r = _deploy(clone, env, before)
    assert r.returncode == 0, r.stderr
    assert _git(clone, "rev-parse", "HEAD") == before


def test_deploy_stops_before_checkout_when_backup_fails(tmp_path: Path) -> None:
    failing_backup = """#!/usr/bin/env bash
printf ' ✗ pg_dump produced an empty file.\\n' >&2
exit 1
"""
    clone, env, before, _ = _setup_deploy_fixture(tmp_path, backup_script=failing_backup)
    r = _deploy(clone, env, "origin/main")
    assert r.returncode != 0
    assert "pg_dump produced an empty file" in r.stderr
    assert _git(clone, "rev-parse", "HEAD") == before
    docker = _calls(tmp_path, "docker.log")
    assert not any("build" in c or "up -d" in c for c in docker)
    assert _calls(tmp_path, "curl.log") == []


def test_deploy_without_running_stack_takes_no_backup(tmp_path: Path) -> None:
    marker_backup = """#!/usr/bin/env bash
touch "$(dirname "$0")/../backup-ran"
"""
    clone, env, _, target = _setup_deploy_fixture(tmp_path, db_running_before=False, backup_script=marker_backup)
    r = _deploy(clone, env, "origin/main")
    assert r.returncode == 0, r.stderr
    assert "stack not running: no backup taken" in r.stdout
    assert not (clone / "backup-ran").exists()
    assert _git(clone, "rev-parse", "HEAD") == target


def test_deploy_build_failure_does_not_start_containers(tmp_path: Path) -> None:
    # A failed build exits before `up`, so the running containers stay on the old images. The checkout
    # is already at the target; the previous commit is printed first so it can be deployed again.
    clone, env, before, _ = _setup_deploy_fixture(tmp_path, build_exit=1)
    r = _deploy(clone, env, "origin/main")
    assert r.returncode != 0
    assert f"previous: {before[:7]}" in r.stdout
    docker = _calls(tmp_path, "docker.log")
    assert any("compose build" in c for c in docker)
    assert not any("up -d" in c for c in docker)
    assert _calls(tmp_path, "curl.log") == []


@pytest.mark.parametrize(
    ("env_text", "port"),
    [
        ("FRONTEND_PORT=3000\n", "3000"),
        ("FRONTEND_PORT=8443\nFRONTEND_PORT=9443\n", "9443"),  # the last line wins, as for compose
        ("OTHER=1\n", "3000"),
        ("FRONTEND_PORT=\n", "3000"),
        ("# FRONTEND_PORT=1111\nFRONTEND_PORT=4000\n", "4000"),
    ],
)
def test_deploy_health_check_uses_frontend_port_from_env(tmp_path: Path, env_text: str, port: str) -> None:
    clone, env, _, _ = _setup_deploy_fixture(tmp_path)
    (clone / ".env").write_text(env_text)
    r = _deploy(clone, env, "origin/main")
    assert r.returncode == 0, r.stderr
    assert _calls(tmp_path, "curl.log") == [f"-fsS http://127.0.0.1:{port}/api/v1/readyz"]


def test_deploy_failure_without_snapshot_line_uses_placeholder(tmp_path: Path) -> None:
    quiet_backup = """#!/usr/bin/env bash
exit 0
"""
    clone, env, _, _ = _setup_deploy_fixture(
        tmp_path, rev_before="0011", rev_after="0012", curl_exit=1, backup_script=quiet_backup
    )
    r = _deploy(clone, env, "origin/main")
    assert r.returncode != 0
    assert "scripts/restore.sh --yes <pre-deploy-backup>" in r.stderr


def test_deploy_refuses_when_env_is_a_directory(tmp_path: Path) -> None:
    clone, env, before, _ = _setup_deploy_fixture(tmp_path)
    (clone / ".env").unlink()
    (clone / ".env").mkdir()
    r = _deploy(clone, env, "origin/main")
    assert r.returncode == 1
    assert ".env not found" in r.stderr
    assert _git(clone, "rev-parse", "HEAD") == before
    assert _calls(tmp_path, "docker.log") == []


def test_deploy_fetches_and_checks_out_annotated_tag(tmp_path: Path) -> None:
    clone, env, _, target = _setup_deploy_fixture(tmp_path)
    # Create an annotated tag directly in origin (not yet present locally) to verify git fetch --tags
    # and `${ref}^{commit}` peeling.
    origin = tmp_path / "origin.git"
    subprocess.run(
        [
            "git",
            "-C",
            str(origin),
            "-c",
            "user.email=test@example.com",
            "-c",
            "user.name=Test",
            "tag",
            "-a",
            "v1.2.3",
            target,
            "-m",
            "release 1.2.3",
        ],
        check=True,
        capture_output=True,
    )
    r = _deploy(clone, env, "v1.2.3")
    assert r.returncode == 0, r.stderr
    assert "deploying v1.2.3 " in r.stdout
    assert _git(clone, "rev-parse", "HEAD") == target


def test_deploy_empty_ref_arg_falls_back_to_origin_main(tmp_path: Path) -> None:
    clone, env, _, target = _setup_deploy_fixture(tmp_path)
    r = _deploy(clone, env, "")
    assert r.returncode == 0, r.stderr
    assert "deploying origin/main " in r.stdout
    assert _git(clone, "rev-parse", "HEAD") == target


def test_deploy_git_fetch_failure_stops_before_backup_or_docker(tmp_path: Path) -> None:
    clone, env, before, _ = _setup_deploy_fixture(tmp_path)
    shutil.rmtree(tmp_path / "origin.git")
    r = _deploy(clone, env, "origin/main")
    assert r.returncode != 0
    assert _git(clone, "rev-parse", "HEAD") == before
    assert _calls(tmp_path, "docker.log") == []
    assert not (clone / "backups").exists()


def test_deploy_failure_when_db_stops_during_deploy_suggests_restore_and_rollback(tmp_path: Path) -> None:
    clone, env, before, _ = _setup_deploy_fixture(
        tmp_path, db_running_before=True, db_running_after=False, rev_before="0011", rev_after=None, up_exit=1
    )
    r = _deploy(clone, env, "origin/main")
    assert r.returncode == 1
    assert "could not read database revision before/after deploy" in r.stderr
    assert "scripts/restore.sh --yes ./backups/20261215T000000Z" in r.stderr
    assert f"scripts/deploy.sh {before}" in r.stderr


def test_deploy_failure_when_alembic_version_after_is_empty(tmp_path: Path) -> None:
    clone, env, before, _ = _setup_deploy_fixture(
        tmp_path, db_running_before=True, db_running_after=True, rev_before="0011", rev_after="", curl_exit=1
    )
    r = _deploy(clone, env, "origin/main")
    assert r.returncode == 1
    assert "could not read database revision before/after deploy" in r.stderr
    assert f"scripts/deploy.sh {before}" in r.stderr


def test_deploy_handles_multi_head_alembic_revision_output(tmp_path: Path) -> None:
    clone, env, before, _ = _setup_deploy_fixture(
        tmp_path,
        rev_before="0011\n0012",
        rev_after="0011\n0012",
        up_exit=1,
    )
    r = _deploy(clone, env, "origin/main")
    assert r.returncode == 1
    assert "Database revision unchanged (0011,0012)" in r.stderr
    assert f"Roll back: scripts/deploy.sh {before}" in r.stderr


def test_deploy_invoked_from_outside_directory_still_targets_repo_root(tmp_path: Path) -> None:
    clone, env, _, target = _setup_deploy_fixture(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    r = subprocess.run(
        ["bash", str(clone / "scripts" / "deploy.sh"), "origin/main"],
        cwd=elsewhere,
        env=env,
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr
    assert _git(clone, "rev-parse", "HEAD") == target


def test_deploy_ignores_similarly_prefixed_port_var_in_env(tmp_path: Path) -> None:
    clone, env, _, _ = _setup_deploy_fixture(tmp_path)
    (clone / ".env").write_text("FRONTEND_PORT_EXTRA=9999\n")
    r = _deploy(clone, env, "origin/main")
    assert r.returncode == 0, r.stderr
    assert _calls(tmp_path, "curl.log") == ["-fsS http://127.0.0.1:3000/api/v1/readyz"]


def test_deploy_under_umask_077_keeps_checked_out_files_world_readable(tmp_path: Path) -> None:
    # The containers read the checkout as other users (bind-mounted deploy/Caddyfile, db/init; the backend
    # COPY). Under the operator's umask 077 the files git rewrites became 600 (restore drill, #359).
    clone, env, _, target = _setup_deploy_fixture(tmp_path)
    (clone / ".env").chmod(0o600)
    r = subprocess.run(
        ["bash", "scripts/deploy.sh", "origin/main"], cwd=clone, env=env, capture_output=True, text=True, umask=0o077
    )
    assert r.returncode == 0, r.stderr
    assert _git(clone, "rev-parse", "HEAD") == target
    assert stat.S_IMODE((clone / "README.md").stat().st_mode) == 0o644  # rewritten by the checkout
    assert stat.S_IMODE((clone / ".env").stat().st_mode) == 0o600  # the secrets are left alone
