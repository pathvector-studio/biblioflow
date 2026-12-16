"""scripts/backup.sh and scripts/restore.sh boundaries: bad arguments, missing paths, collisions,
`--check` leaving live data alone, and failures leaving no half-made snapshot or stopped services.

Everything runs in tmp_path with a fake `docker` that logs its arguments; no real container is touched.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BACKUP_SCRIPT = ROOT / "scripts" / "backup.sh"
RESTORE_SCRIPT = ROOT / "scripts" / "restore.sh"
if not BACKUP_SCRIPT.exists() or not RESTORE_SCRIPT.exists():
    pytest.skip("scripts/backup.sh is not in this checkout", allow_module_level=True)

STAMP = "20261216T010203Z"

# Behaviour is switched with BF_FAKE_* variables; every call is appended to $BF_FAKE_LOG.
FAKE_DOCKER = r"""#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >> "$BF_FAKE_LOG"
if [ "${1:-}" = "compose" ] && [ "${2:-}" = "ps" ]; then
  [ "${BF_FAKE_DB_DOWN:-0}" = 1 ] || echo "biblioflow-db"
  exit 0
fi
if [ "${1:-}" = "compose" ] && { [ "${2:-}" = "stop" ] || [ "${2:-}" = "start" ]; }; then
  exit 0
fi
if [ "${1:-}" = "compose" ] && [ "${2:-}" = "exec" ]; then
  cmd="${@: -1}"
  case "$cmd" in
    *pg_dump*)
      [ "${BF_FAKE_DUMP_EMPTY:-0}" = 1 ] || printf 'PGDMP-fake-dump\n'
      ;;
    *pg_restore*)
      cat >/dev/null
      [ "${BF_FAKE_PG_RESTORE_FAIL:-0}" = 1 ] && exit 1
      ;;
    *dropdb*|*createdb*)
      ;;
    *"select distinct relative_file_path"*)
      printf '2026/sample.pdf\n'
      ;;
    *psql*)
      [ "${BF_FAKE_PSQL_FAIL:-0}" = 1 ] && exit 1
      printf '%b' "${BF_FAKE_COUNTS:-users=1\nworkspaces=1\npapers=1\nannotations=0\n}"
      ;;
  esac
  exit 0
fi
echo "unexpected docker args: $*" >&2
exit 1
"""


def _sandbox(tmp_path: Path) -> tuple[Path, Path, dict[str, str]]:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    for src in (BACKUP_SCRIPT, RESTORE_SCRIPT):
        dst = repo / "scripts" / src.name
        shutil.copy2(src, dst)
        dst.chmod(dst.stat().st_mode | stat.S_IXUSR)
    lib = repo / "data" / "library"
    (lib / "2026").mkdir(parents=True)
    (lib / "2026" / "sample.pdf").write_bytes(b"%PDF-1.4\n%fake\n")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(FAKE_DOCKER)
    (bin_dir / "docker").chmod(0o755)
    (bin_dir / "date").write_text(f"#!/usr/bin/env bash\nprintf '%s\\n' '{STAMP}'\n")
    (bin_dir / "date").chmod(0o755)

    backup_dir = tmp_path / "backups"
    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
    env["BACKUP_DIR"] = str(backup_dir)
    env["BF_FAKE_LOG"] = str(tmp_path / "docker.log")
    for key in [k for k in env if k.startswith("BF_FAKE_") and k != "BF_FAKE_LOG"] + ["BACKUP_KEEP"]:
        env.pop(key, None)
    return repo, backup_dir, env


def _docker_calls(env: dict[str, str]) -> list[str]:
    log = Path(env["BF_FAKE_LOG"])
    return log.read_text().splitlines() if log.exists() else []


def _tree(path: Path) -> dict[str, str]:
    """Relative path -> sha256 of every file (and a marker for dirs and symlinks) under path."""
    out: dict[str, str] = {}
    for p in sorted(path.rglob("*")):
        rel = str(p.relative_to(path))
        if p.is_symlink():
            out[rel] = f"link:{os.readlink(p)}"
        elif p.is_dir():
            out[rel] = "dir"
        else:
            out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _run(script: Path, args: list[str], env: dict[str, str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(script), *args], env=env, cwd=cwd, capture_output=True, text=True, check=False)


def _backup(repo: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return _run(repo / "scripts" / "backup.sh", [], env)


def _restore(repo: Path, env: dict[str, str], *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return _run(repo / "scripts" / "restore.sh", list(args), env, cwd)


def _make_snapshot(repo: Path, env: dict[str, str]) -> Path:
    res = _backup(repo, env)
    assert res.returncode == 0, res.stderr
    snap = Path(env["BACKUP_DIR"]) / STAMP
    assert snap.is_dir()
    Path(env["BF_FAKE_LOG"]).unlink()
    return snap


# --- backup.sh ---------------------------------------------------------------------------------


@pytest.mark.parametrize("keep", ["0", "abc", "-1", "1.5", " 3", "3 ", "00x"])
def test_backup_rejects_invalid_backup_keep_before_creating_anything(tmp_path: Path, keep: str) -> None:
    repo, backup_dir, env = _sandbox(tmp_path)
    env["BACKUP_KEEP"] = keep
    res = _backup(repo, env)
    assert res.returncode == 1
    assert "BACKUP_KEEP must be a positive integer" in res.stderr
    assert not backup_dir.exists()
    assert not any("pg_dump" in c for c in _docker_calls(env))


def test_backup_empty_backup_keep_uses_the_default(tmp_path: Path) -> None:
    repo, backup_dir, env = _sandbox(tmp_path)
    env["BACKUP_KEEP"] = ""
    res = _backup(repo, env)
    assert res.returncode == 0, res.stderr
    assert (backup_dir / STAMP).is_dir()


def test_backup_refuses_when_db_is_not_running(tmp_path: Path) -> None:
    repo, backup_dir, env = _sandbox(tmp_path)
    env["BF_FAKE_DB_DOWN"] = "1"
    res = _backup(repo, env)
    assert res.returncode == 1
    assert "biblioflow-db is not running" in res.stderr
    assert not backup_dir.exists()
    assert not any(" exec " in f" {c} " for c in _docker_calls(env))


@pytest.mark.parametrize(
    ("setup", "expected_err"),
    [
        ("empty_dump", "pg_dump produced an empty file"),
        ("no_library", ""),
        ("psql_fails", ""),
    ],
)
def test_backup_failure_leaves_no_partial_snapshot_or_lock(tmp_path: Path, setup: str, expected_err: str) -> None:
    repo, backup_dir, env = _sandbox(tmp_path)
    if setup == "empty_dump":
        env["BF_FAKE_DUMP_EMPTY"] = "1"
    elif setup == "no_library":
        shutil.rmtree(repo / "data" / "library")
    else:
        env["BF_FAKE_PSQL_FAIL"] = "1"
    res = _backup(repo, env)
    assert res.returncode != 0
    assert expected_err in res.stderr
    assert backup_dir.is_dir()
    assert list(backup_dir.iterdir()) == []  # no .partial.*, no .snapshot.lock, no snapshot


def test_backup_failure_keeps_previous_snapshots(tmp_path: Path) -> None:
    repo, backup_dir, env = _sandbox(tmp_path)
    good = _make_snapshot(repo, env)
    before = _tree(good)
    env["BF_FAKE_DUMP_EMPTY"] = "1"
    env["BACKUP_KEEP"] = "1"
    assert _backup(repo, env).returncode != 0
    assert sorted(p.name for p in backup_dir.iterdir()) == [STAMP]
    assert _tree(good) == before


def test_backup_stale_lock_fails_cleanly_and_leaves_the_lock(tmp_path: Path) -> None:
    repo, backup_dir, env = _sandbox(tmp_path)
    backup_dir.mkdir()
    lock = backup_dir / ".snapshot.lock"
    lock.write_text("99999\n")
    res = _backup(repo, env)
    assert res.returncode == 1
    assert "could not acquire snapshot lock" in res.stderr
    # Only the lock that someone else holds remains; the partial copy is gone and no snapshot was named.
    assert sorted(p.name for p in backup_dir.iterdir()) == [".snapshot.lock"]
    assert lock.read_text() == "99999\n"


def test_backup_skips_a_non_directory_with_the_snapshot_name(tmp_path: Path) -> None:
    repo, backup_dir, env = _sandbox(tmp_path)
    backup_dir.mkdir()
    squatter = backup_dir / STAMP
    squatter.write_text("not a snapshot\n")
    res = _backup(repo, env)
    assert res.returncode == 0, res.stderr
    assert squatter.read_text() == "not a snapshot\n"
    assert (backup_dir / f"{STAMP}-01" / "MANIFEST").is_file()


def test_backup_keep_one_retains_the_snapshot_just_taken(tmp_path: Path) -> None:
    # Regression: the third same-second run used to reuse the unsuffixed name (pruned by the second run),
    # which sorts before -01, so retention deleted the snapshot it had just taken and kept the older one.
    repo, backup_dir, env = _sandbox(tmp_path)
    env["BACKUP_KEEP"] = "1"
    for i in range(3):
        res = _backup(repo, env)
        assert res.returncode == 0, res.stderr
        made = res.stdout.split(" ✓ snapshot ")[1].splitlines()[0]
        assert sorted(p.name for p in backup_dir.iterdir()) == [Path(made).name], i
    assert sorted(p.name for p in backup_dir.iterdir()) == [f"{STAMP}-02"]


def test_backup_numbers_past_the_highest_suffix_not_into_a_gap(tmp_path: Path) -> None:
    repo, backup_dir, env = _sandbox(tmp_path)
    backup_dir.mkdir()
    (backup_dir / f"{STAMP}-03").mkdir()
    (backup_dir / f"{STAMP}-manual").mkdir()  # not a snapshot name; ignored
    res = _backup(repo, env)
    assert res.returncode == 0, res.stderr
    assert (backup_dir / f"{STAMP}-04" / "MANIFEST").is_file()
    assert not (backup_dir / STAMP).exists()


def test_backup_excludes_incoming_and_is_private(tmp_path: Path) -> None:
    repo, _, env = _sandbox(tmp_path)
    incoming = repo / "data" / "library" / ".incoming"
    incoming.mkdir()
    (incoming / "upload.pdf").write_bytes(b"%PDF-1.4\n")
    snap = _make_snapshot(repo, env)
    assert not (snap / "library" / ".incoming").exists()
    assert "pdf_files=1\n" in (snap / "MANIFEST").read_text()
    assert stat.S_IMODE(snap.stat().st_mode) == 0o700
    assert stat.S_IMODE((snap / "MANIFEST").stat().st_mode) == 0o600
    assert stat.S_IMODE((snap / "db.dump").stat().st_mode) == 0o600


# --- restore.sh: arguments and paths -------------------------------------------------------------


@pytest.mark.parametrize(
    "args",
    [[], ["--check"], ["--yes"], ["--check", "a", "b"], ["--force", "x"], ["--CHECK", "x"], ["-c", "x"], ["x", "--check"]],
)
def test_restore_usage_errors_touch_nothing(tmp_path: Path, args: list[str]) -> None:
    repo, _, env = _sandbox(tmp_path)
    res = _restore(repo, env, *args)
    assert res.returncode == 1
    assert "usage:" in res.stderr
    assert _docker_calls(env) == []


@pytest.mark.parametrize("missing", ["", "db.dump", "MANIFEST", "library", "dir"])
@pytest.mark.parametrize("mode", ["--check", "--yes"])
def test_restore_rejects_incomplete_or_missing_snapshot(tmp_path: Path, missing: str, mode: str) -> None:
    repo, backup_dir, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)
    live_before = _tree(repo / "data" / "library")
    if missing == "dir":
        target = backup_dir / "20990101T000000Z"
    elif missing == "":
        target = tmp_path / "not-a-snapshot"
        target.mkdir()
    else:
        p = snap / missing
        shutil.rmtree(p) if p.is_dir() else p.unlink()
        target = snap
    res = _restore(repo, env, mode, str(target))
    assert res.returncode == 1
    assert "is not a backup snapshot" in res.stderr
    assert _docker_calls(env) == []
    assert _tree(repo / "data" / "library") == live_before
    assert sorted(p.name for p in backup_dir.iterdir()) == [STAMP]  # --yes took no pre-restore backup


def test_restore_rejects_snapshot_parts_of_the_wrong_type(tmp_path: Path) -> None:
    repo, _, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)
    (snap / "db.dump").unlink()
    (snap / "db.dump").mkdir()
    res = _restore(repo, env, "--check", str(snap))
    assert res.returncode == 1
    assert "is not a backup snapshot" in res.stderr


def test_restore_accepts_trailing_slash(tmp_path: Path) -> None:
    repo, _, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)
    res = _restore(repo, env, "--check", f"{snap}/")
    assert res.returncode == 0, res.stderr
    assert f"snapshot {snap} is restorable" in res.stdout


def test_restore_relative_path_is_taken_from_the_repository_root(tmp_path: Path) -> None:
    # The script changes to the repository root first, so the relative paths that backup.sh and
    # deploy.sh print (./backups/<stamp> with the default BACKUP_DIR) work from any directory.
    repo, _, env = _sandbox(tmp_path)
    env["BACKUP_DIR"] = "./backups"
    res = _backup(repo, env)
    assert res.returncode == 0, res.stderr
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    res = _restore(repo, env, "--check", f"./backups/{STAMP}", cwd=elsewhere)
    assert res.returncode == 0, res.stderr
    assert not (elsewhere / "backups").exists()


def test_restore_refuses_when_db_is_not_running(tmp_path: Path) -> None:
    repo, _, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)
    env["BF_FAKE_DB_DOWN"] = "1"
    for mode in ("--check", "--yes"):
        res = _restore(repo, env, mode, str(snap))
        assert res.returncode == 1
        assert "biblioflow-db is not running" in res.stderr
    assert not any(" exec " in f" {c} " or "stop" in c for c in _docker_calls(env))


# --- restore.sh --check: no side effects -------------------------------------------------------


def test_restore_check_has_no_side_effects_on_live_data(tmp_path: Path) -> None:
    repo, backup_dir, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)
    # Make the live library differ from the snapshot; --check must not "fix" it.
    (repo / "data" / "library" / "2026" / "newer.pdf").write_bytes(b"%PDF-1.4\nnewer\n")
    live_before = _tree(repo / "data" / "library")
    snap_before = _tree(snap)

    res = _restore(repo, env, "--check", str(snap))
    assert res.returncode == 0, res.stderr

    calls = _docker_calls(env)
    assert not any(c.startswith(("compose stop", "compose start")) for c in calls)
    restores = [c for c in calls if "pg_restore" in c]
    assert restores and all("biblioflow_restore_check" in c for c in restores)
    assert not any("--clean" in c or "POSTGRES_DB" in c for c in restores)
    assert "dropdb" in calls[-1] and "biblioflow_restore_check" in calls[-1]  # throwaway DB removed on exit
    assert _tree(repo / "data" / "library") == live_before
    assert _tree(snap) == snap_before
    assert sorted(p.name for p in backup_dir.iterdir()) == [STAMP]  # no pre-restore backup


@pytest.mark.parametrize(
    ("counts", "manifest_line", "expected_err"),
    [
        ("users=2\\nworkspaces=1\\npapers=1\\nannotations=0\\n", None, "row counts differ from MANIFEST"),
        (None, ("papers=1", "papers=x"), "row counts differ from MANIFEST"),
        (None, ("epub_files=0", "epub_files=x"), "invalid epub_files value"),
        (None, ("snapshot_files=0", "snapshot_files=-1"), "invalid snapshot_files value"),
        (None, ("epub_files=0", "epub_files=3"), "EPUB file count differs from MANIFEST"),
    ],
)
def test_restore_check_failures_still_drop_the_throwaway_db(
    tmp_path: Path, counts: str | None, manifest_line: tuple[str, str] | None, expected_err: str
) -> None:
    repo, _, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)
    if counts is not None:
        env["BF_FAKE_COUNTS"] = counts
    if manifest_line is not None:
        manifest = snap / "MANIFEST"
        text = manifest.read_text()
        assert manifest_line[0] + "\n" in text
        manifest.write_text(text.replace(manifest_line[0] + "\n", manifest_line[1] + "\n"))
    live_before = _tree(repo / "data" / "library")

    res = _restore(repo, env, "--check", str(snap))
    assert res.returncode == 1
    assert expected_err in res.stderr
    calls = _docker_calls(env)
    assert "dropdb" in calls[-1] and "biblioflow_restore_check" in calls[-1]
    assert not any(c.startswith(("compose stop", "compose start")) for c in calls)
    assert _tree(repo / "data" / "library") == live_before


def test_restore_check_attachment_dir_that_is_a_file_fails(tmp_path: Path) -> None:
    repo, _, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)
    (snap / "library" / "epubs").write_text("not a dir\n")
    res = _restore(repo, env, "--check", str(snap))
    assert res.returncode == 1
    assert "library/epubs is not a regular directory" in res.stderr


def test_restore_check_attachment_dir_symlink_fails(tmp_path: Path) -> None:
    repo, _, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)
    outside = tmp_path / "outside-snapshots"
    outside.mkdir()
    (snap / "library" / "snapshots").symlink_to(outside)
    res = _restore(repo, env, "--check", str(snap))
    assert res.returncode == 1
    assert "library/snapshots is not a regular directory" in res.stderr


# --- restore.sh --yes: failures leave the live state usable -------------------------------------


def test_restore_yes_stops_before_touching_anything_when_the_pre_restore_backup_fails(tmp_path: Path) -> None:
    repo, backup_dir, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)
    (repo / "data" / "library" / "2026" / "newer.pdf").write_bytes(b"%PDF-1.4\nnewer\n")
    live_before = _tree(repo / "data" / "library")
    env["BF_FAKE_DUMP_EMPTY"] = "1"

    res = _restore(repo, env, "--yes", str(snap))
    assert res.returncode != 0
    assert "pg_dump produced an empty file" in res.stderr
    calls = _docker_calls(env)
    assert not any(c.startswith(("compose stop", "compose start")) for c in calls)
    assert not any("pg_restore" in c for c in calls)
    assert _tree(repo / "data" / "library") == live_before
    assert sorted(p.name for p in backup_dir.iterdir()) == [STAMP]


def test_restore_yes_db_failure_restarts_services_and_keeps_the_library(tmp_path: Path) -> None:
    repo, _, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)
    (repo / "data" / "library" / "2026" / "newer.pdf").write_bytes(b"%PDF-1.4\nnewer\n")
    live_before = _tree(repo / "data" / "library")
    env["BF_FAKE_PG_RESTORE_FAIL"] = "1"

    res = _restore(repo, env, "--yes", str(snap))
    assert res.returncode != 0
    assert "library restored" not in res.stdout
    calls = _docker_calls(env)
    stop = calls.index("compose stop biblioflow-api biblioflow-worker")
    assert calls[-1] == "compose start biblioflow-api biblioflow-worker"  # the EXIT trap brought them back
    assert stop < len(calls) - 1
    assert _tree(repo / "data" / "library") == live_before


def test_restore_yes_replaces_library_but_keeps_incoming(tmp_path: Path) -> None:
    repo, backup_dir, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)
    snap_tree = _tree(snap / "library")
    live = repo / "data" / "library"
    (live / "2026" / "newer.pdf").write_bytes(b"%PDF-1.4\nnewer\n")
    (live / "2026" / "sample.pdf").write_bytes(b"%PDF-1.4\nchanged\n")
    (live / ".incoming").mkdir()
    (live / ".incoming" / "in-flight.pdf").write_bytes(b"%PDF-1.4\nin flight\n")

    res = _restore(repo, env, "--yes", str(snap))
    assert res.returncode == 0, res.stderr

    after = _tree(live)
    assert (live / ".incoming" / "in-flight.pdf").read_bytes() == b"%PDF-1.4\nin flight\n"
    assert {k: v for k, v in after.items() if not k.startswith(".incoming")} == snap_tree
    calls = _docker_calls(env)
    assert calls[-1] == "compose start biblioflow-api biblioflow-worker"
    assert calls.count("compose start biblioflow-api biblioflow-worker") == 1
    # The pre-restore backup holds the state that was replaced.
    pre = backup_dir / f"{STAMP}-01"
    assert (pre / "library" / "2026" / "newer.pdf").is_file()
    assert _tree(snap / "library") == snap_tree
