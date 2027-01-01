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
      [ "${BF_FAKE_DUMP_PARTIAL_FAIL:-0}" = 1 ] && { printf 'PGDMP-partial\n'; exit 1; }
      [ "${BF_FAKE_DUMP_EMPTY:-0}" = 1 ] || printf 'PGDMP-fake-dump\n'
      ;;
    *pg_restore*-t\ alembic_version*)
      cat >/dev/null
      [ "${BF_FAKE_SNAP_ALEMBIC_FAIL:-0}" = 1 ] && exit 1
      printf 'COPY public.alembic_version (version_num) FROM stdin;\n'
      if [ -n "${BF_FAKE_SNAP_ALEMBIC_REV:-}" ]; then
        printf '%b\n' "$BF_FAKE_SNAP_ALEMBIC_REV"
      fi
      printf '\\.\n'
      ;;
    *pg_restore*)
      if [ -n "${BF_FAKE_RESTORE_OUT:-}" ]; then
        cat > "$BF_FAKE_RESTORE_OUT"
      else
        cat >/dev/null
      fi
      [ "${BF_FAKE_PG_RESTORE_FAIL:-0}" = 1 ] && exit 1
      case "$cmd" in
        *biblioflow_restore_check*) [ "${BF_FAKE_CHECK_RESTORE_FAIL:-0}" = 1 ] && exit 1 ;;
        *) [ "${BF_FAKE_LIVE_RESTORE_FAIL:-0}" = 1 ] && exit 1 ;;
      esac
      ;;
    *dropdb*|*createdb*)
      ;;
    *"select distinct relative_file_path"*)
      if [ "${BF_FAKE_PDF_PATHS+set}" = set ]; then
        printf '%b' "$BF_FAKE_PDF_PATHS"
      else
        printf '2026/sample.pdf\n'
      fi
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
    for key in [k for k in env if k.startswith("BF_FAKE_") and k != "BF_FAKE_LOG"] + ["BACKUP_KEEP", "BACKUP_PROTECT_SNAPSHOT"]:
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
    assert not any("pg_restore" in c and "biblioflow_restore_check" not in c for c in calls)  # live DB untouched
    assert _tree(repo / "data" / "library") == live_before
    assert sorted(p.name for p in backup_dir.iterdir()) == [STAMP]


def _damage_snapshot(snap: Path, env: dict[str, str], damage: str) -> str:
    """Break a snapshot the way a failed copy or a bad disk would; return the expected error."""
    if damage == "missing-pdf":
        (snap / "library" / "2026" / "sample.pdf").unlink()
        return "PDF(s) referenced by the database are missing"
    if damage == "truncated-dump":
        dump = snap / "db.dump"
        dump.write_bytes(dump.read_bytes()[:3])
        env["BF_FAKE_CHECK_RESTORE_FAIL"] = "1"  # pg_restore rejects the cut-off archive
        return ""
    if damage == "row-counts":
        manifest = snap / "MANIFEST"
        manifest.write_text(manifest.read_text().replace("papers=1\n", "papers=5\n"))
        return "row counts differ from MANIFEST"
    if damage == "epub-pair":
        d = snap / "library" / "epubs" / "abc"
        d.mkdir(parents=True)
        (d / "book.epub").write_bytes(b"PK\x03\x04")
        return "EPUB file(s) are missing or invalid"
    raise AssertionError(damage)


@pytest.mark.parametrize("damage", ["missing-pdf", "truncated-dump", "row-counts", "epub-pair"])
def test_restore_yes_refuses_a_snapshot_that_fails_the_check_before_touching_anything(
    tmp_path: Path, damage: str
) -> None:
    # A snapshot that --check rejects must not replace live data: rsync --delete would otherwise remove
    # live PDFs the snapshot lacks, and the API would come back pointing at files that are gone.
    repo, backup_dir, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)
    (repo / "data" / "library" / "2026" / "newer.pdf").write_bytes(b"%PDF-1.4\nnewer\n")
    live_before = _tree(repo / "data" / "library")
    expected_err = _damage_snapshot(snap, env, damage)

    res = _restore(repo, env, "--yes", str(snap))
    assert res.returncode != 0
    assert expected_err in res.stderr
    assert "snapshot failed the restore check; live data was not touched" in res.stderr
    calls = _docker_calls(env)
    assert not any(c.startswith(("compose stop", "compose start")) for c in calls)
    restores = [c for c in calls if "pg_restore" in c]
    assert restores and all("biblioflow_restore_check" in c for c in restores)  # only the throwaway DB
    assert "dropdb" in calls[-1] and "biblioflow_restore_check" in calls[-1]
    assert _tree(repo / "data" / "library") == live_before
    assert sorted(p.name for p in backup_dir.iterdir()) == [STAMP]  # no pre-restore backup either


def test_restore_yes_checks_the_snapshot_before_the_pre_restore_backup(tmp_path: Path) -> None:
    repo, backup_dir, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)

    res = _restore(repo, env, "--yes", str(snap))
    assert res.returncode == 0, res.stderr
    assert res.stdout.index(f"snapshot {snap} is restorable") < res.stdout.index("current state saved before restoring")
    calls = _docker_calls(env)
    check = next(i for i, c in enumerate(calls) if "pg_restore" in c and "biblioflow_restore_check" in c)
    dump = next(i for i, c in enumerate(calls) if "pg_dump" in c)
    live = next(i for i, c in enumerate(calls) if "pg_restore" in c and "--clean" in c)
    assert check < dump < calls.index("compose stop biblioflow-api biblioflow-worker") < live


def test_restore_yes_db_failure_restarts_services_and_keeps_the_library(tmp_path: Path) -> None:
    repo, _, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)
    (repo / "data" / "library" / "2026" / "newer.pdf").write_bytes(b"%PDF-1.4\nnewer\n")
    live_before = _tree(repo / "data" / "library")
    env["BF_FAKE_LIVE_RESTORE_FAIL"] = "1"  # the snapshot verifies; the live restore itself fails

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


# --- additional boundaries: missing rsync, retention/date/octal edges, spaces, traps -----------


def _env_without_rsync(tmp_path: Path, env: dict[str, str]) -> dict[str, str]:
    """PATH containing our fake docker/date and core tools, but no rsync."""
    no_rsync_bin = tmp_path / "no-rsync-bin"
    no_rsync_bin.mkdir(exist_ok=True)
    for name in ("docker", "date"):
        (no_rsync_bin / name).symlink_to(tmp_path / "bin" / name)
    for tool in ("bash", "sh", "grep", "mkdir", "rm", "mv", "cat", "tr", "sed", "awk", "find", "wc", "sort", "tail", "head", "du", "cut", "mktemp", "sleep"):
        for d in ("/usr/bin", "/bin"):
            src = Path(d) / tool
            if src.exists() and not (no_rsync_bin / tool).exists():
                (no_rsync_bin / tool).symlink_to(src)
    out = env.copy()
    out["PATH"] = str(no_rsync_bin)
    return out


def test_backup_and_restore_fail_cleanly_when_rsync_is_missing(tmp_path: Path) -> None:
    repo, backup_dir, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)
    no_rsync = _env_without_rsync(tmp_path, env)

    res_backup = _backup(repo, no_rsync)
    assert res_backup.returncode == 1
    assert "rsync is required" in res_backup.stderr
    assert _docker_calls(no_rsync) == []

    res_restore = _restore(repo, no_rsync, "--check", str(snap))
    assert res_restore.returncode == 1
    assert "rsync is required" in res_restore.stderr
    assert _docker_calls(no_rsync) == []


@pytest.mark.parametrize("keep", ["00", "000"])
def test_backup_rejects_multi_zero_backup_keep(tmp_path: Path, keep: str) -> None:
    repo, backup_dir, env = _sandbox(tmp_path)
    env["BACKUP_KEEP"] = keep
    res = _backup(repo, env)
    assert res.returncode == 1
    assert "BACKUP_KEEP must be a positive integer" in res.stderr
    assert not backup_dir.exists()


def test_backup_partial_pg_dump_failure_leaves_no_partial_snapshot(tmp_path: Path) -> None:
    # Even when pg_dump writes bytes before exiting non-zero, pipefail + EXIT trap must clean up.
    repo, backup_dir, env = _sandbox(tmp_path)
    env["BF_FAKE_DUMP_PARTIAL_FAIL"] = "1"
    res = _backup(repo, env)
    assert res.returncode != 0
    assert backup_dir.is_dir()
    assert list(backup_dir.iterdir()) == []


def test_backup_default_retention_boundary_at_14_and_15_snapshots(tmp_path: Path) -> None:
    repo, backup_dir, env = _sandbox(tmp_path)
    backup_dir.mkdir()
    # 13 existing snapshots across a year boundary + 1 new = 14 (default BACKUP_KEEP): none pruned.
    existing = [f"202512{day:02d}T030000Z" for day in range(19, 32)]
    assert len(existing) == 13
    for name in existing:
        (backup_dir / name).mkdir()

    res = _backup(repo, env)
    assert res.returncode == 0, res.stderr
    assert "removed old snapshot" not in res.stdout
    assert sorted(p.name for p in backup_dir.iterdir()) == [*existing, STAMP]

    # One more backup -> 15 total -> oldest (20251219T030000Z) is pruned, 14 remain.
    res2 = _backup(repo, env)
    assert res2.returncode == 0, res2.stderr
    assert f"removed old snapshot {backup_dir}/20251219T030000Z" in res2.stdout
    assert sorted(p.name for p in backup_dir.iterdir()) == [*existing[1:], STAMP, f"{STAMP}-01"]


def test_backup_same_second_suffix_past_08_and_09_avoids_octal_error(tmp_path: Path) -> None:
    # Regression guard for 10#$n arithmetic: -08 and -09 must not fail bash octal parsing.
    repo, backup_dir, env = _sandbox(tmp_path)
    backup_dir.mkdir()
    (backup_dir / f"{STAMP}-08").mkdir()
    (backup_dir / f"{STAMP}-09").mkdir()

    res = _backup(repo, env)
    assert res.returncode == 0, res.stderr
    assert (backup_dir / f"{STAMP}-10" / "MANIFEST").is_file()


def test_backup_ignores_non_matching_names_and_broken_prev_library(tmp_path: Path) -> None:
    repo, backup_dir, env = _sandbox(tmp_path)
    backup_dir.mkdir()
    # Previous snapshot directory without a library/ subdirectory must not break --link-dest.
    (backup_dir / "20261215T000000Z").mkdir()
    # Non-snapshot entries that must be ignored by listing and retention.
    (backup_dir / "19991231T235959Z").mkdir()
    (backup_dir / "20261214T000000Z-").mkdir()
    (backup_dir / "20261214T000000Z-01").write_text("file not dir\n")

    env["BACKUP_KEEP"] = "1"
    res = _backup(repo, env)
    assert res.returncode == 0, res.stderr
    assert sorted(p.name for p in backup_dir.iterdir()) == [
        "19991231T235959Z",
        "20261214T000000Z-",
        "20261214T000000Z-01",
        STAMP,
    ]


def test_backup_empty_library_and_wrong_depth_attachments(tmp_path: Path) -> None:
    repo, _, env = _sandbox(tmp_path)
    lib = repo / "data" / "library"
    shutil.rmtree(lib)
    lib.mkdir(parents=True)
    # Attachments at wrong depths (depth 1 and depth 3) must not be counted.
    (lib / "epubs").mkdir()
    (lib / "epubs" / "top.epub").write_bytes(b"x")
    (lib / "epubs" / "p1" / "nested").mkdir(parents=True)
    (lib / "epubs" / "p1" / "nested" / "deep.epub").write_bytes(b"x")
    (lib / "snapshots").mkdir()
    (lib / "snapshots" / "top.html").write_text("<html/>")

    snap = _make_snapshot(repo, env)
    manifest = (snap / "MANIFEST").read_text()
    assert "pdf_files=0\n" in manifest
    assert "epub_files=0\n" in manifest
    assert "snapshot_files=0\n" in manifest

    env["BF_FAKE_PDF_PATHS"] = ""
    res = _restore(repo, env, "--check", str(snap))
    assert res.returncode == 0, res.stderr


def test_backup_and_restore_handle_spaces_in_backup_dir(tmp_path: Path) -> None:
    repo, _, env = _sandbox(tmp_path)
    spaced_dir = tmp_path / "my backups" / "dir with spaces"
    env["BACKUP_DIR"] = str(spaced_dir)

    res1 = _backup(repo, env)
    assert res1.returncode == 0, res1.stderr
    res2 = _backup(repo, env)  # exercises --link-dest with spaces
    assert res2.returncode == 0, res2.stderr
    snap = spaced_dir / f"{STAMP}-01"
    assert snap.is_dir()

    chk = _restore(repo, env, "--check", str(snap))
    assert chk.returncode == 0, chk.stderr

    yes = _restore(repo, env, "--yes", str(snap))
    assert yes.returncode == 0, yes.stderr
    assert (spaced_dir / f"{STAMP}-02").is_dir()


@pytest.mark.parametrize("bad_part", ["library", "MANIFEST"])
def test_restore_rejects_library_file_or_manifest_dir(tmp_path: Path, bad_part: str) -> None:
    repo, _, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)
    target = snap / bad_part
    if target.is_dir():
        shutil.rmtree(target)
        target.write_text("not a dir\n")
    else:
        target.unlink()
        target.mkdir()
    res = _restore(repo, env, "--check", str(snap))
    assert res.returncode == 1
    assert "is not a backup snapshot" in res.stderr
    assert _docker_calls(env) == []


def test_restore_check_pg_restore_failure_still_drops_throwaway_db(tmp_path: Path) -> None:
    repo, _, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)
    live_before = _tree(repo / "data" / "library")
    env["BF_FAKE_PG_RESTORE_FAIL"] = "1"

    res = _restore(repo, env, "--check", str(snap))
    assert res.returncode != 0
    calls = _docker_calls(env)
    assert "dropdb" in calls[-1] and "biblioflow_restore_check" in calls[-1]
    assert _tree(repo / "data" / "library") == live_before


def test_restore_check_empty_manifest_fails_and_drops_throwaway_db(tmp_path: Path) -> None:
    repo, _, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)
    (snap / "MANIFEST").write_text("")

    res = _restore(repo, env, "--check", str(snap))
    assert res.returncode != 0
    calls = _docker_calls(env)
    assert "dropdb" in calls[-1] and "biblioflow_restore_check" in calls[-1]


def test_restore_check_reports_multiple_missing_pdfs(tmp_path: Path) -> None:
    repo, _, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)
    env["BF_FAKE_PDF_PATHS"] = "2026/sample.pdf\\n2026/missing-a.pdf\\n2026/missing-b.pdf\\n"

    res = _restore(repo, env, "--check", str(snap))
    assert res.returncode == 1
    assert "2 PDF(s) referenced by the database are missing" in res.stderr
    assert "missing: 2026/missing-a.pdf" in res.stderr
    assert "missing: 2026/missing-b.pdf" in res.stderr


@pytest.mark.parametrize(
    ("kind_dir", "broken_name", "expected_err"),
    [
        ("epubs", "meta", "EPUB file(s) are missing or invalid"),
        ("snapshots", "html", "snapshot file(s) are missing or invalid"),
        ("snapshots", "meta", "snapshot file(s) are missing or invalid"),
    ],
)
def test_restore_check_rejects_symlinked_attachment_and_metadata_files(
    tmp_path: Path, kind_dir: str, broken_name: str, expected_err: str
) -> None:
    repo, _, env = _sandbox(tmp_path)
    paper_dir = repo / "data" / "library" / kind_dir / "11111111-1111-4111-8111-111111111111"
    paper_dir.mkdir(parents=True)
    ext = "epub" if kind_dir == "epubs" else "html"
    item_id = "22222222-2222-4222-8222-222222222222"
    (paper_dir / f"{item_id}.{ext}").write_bytes(b"content")
    (paper_dir / f"{item_id}.meta.json").write_text('{"id": "22222222-2222-4222-8222-222222222222"}\n')

    snap = _make_snapshot(repo, env)
    outside = tmp_path / "outside.dat"
    outside.write_text("outside\n")
    target_dir = snap / "library" / kind_dir / "11111111-1111-4111-8111-111111111111"
    target = target_dir / (f"{item_id}.meta.json" if broken_name == "meta" else f"{item_id}.{ext}")
    target.unlink()
    target.symlink_to(outside)

    res = _restore(repo, env, "--check", str(snap))
    assert res.returncode == 1
    assert expected_err in res.stderr


def test_restore_check_snapshot_count_mismatch_fails(tmp_path: Path) -> None:
    repo, _, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)
    manifest = snap / "MANIFEST"
    manifest.write_text(manifest.read_text().replace("snapshot_files=0\n", "snapshot_files=2\n"))

    res = _restore(repo, env, "--check", str(snap))
    assert res.returncode == 1
    assert "snapshot file count differs from MANIFEST: found 0, manifest has 2" in res.stderr


def test_restore_yes_rsync_failure_still_restarts_services(tmp_path: Path) -> None:
    repo, _, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)
    # Replace rsync with a stub that fails only on the --delete restore call (so pre-restore backup succeeds).
    real_rsync = shutil.which("rsync")
    assert real_rsync is not None
    fake_rsync = tmp_path / "bin" / "rsync"
    fake_rsync.write_text(
        f"""#!/usr/bin/env bash
for arg in "$@"; do
  if [ "$arg" = "--delete" ]; then
    echo "simulated rsync restore failure" >&2
    exit 23
  fi
done
exec "{real_rsync}" "$@"
"""
    )
    fake_rsync.chmod(0o755)

    res = _restore(repo, env, "--yes", str(snap))
    assert res.returncode == 23
    assert "simulated rsync restore failure" in res.stderr
    calls = _docker_calls(env)
    assert "compose stop biblioflow-api biblioflow-worker" in calls
    assert calls[-1] == "compose start biblioflow-api biblioflow-worker"


def _write_snapshot(backup_dir: Path, name: str, pdf_bytes: bytes, dump_bytes: bytes) -> Path:
    snap = backup_dir / name
    (snap / "library" / "2026").mkdir(parents=True)
    (snap / "library" / "2026" / "sample.pdf").write_bytes(pdf_bytes)
    (snap / "db.dump").write_bytes(dump_bytes)
    (snap / "MANIFEST").write_text(
        f"created={name}\nusers=1\nworkspaces=1\npapers=1\nannotations=0\npdf_files=1\nepub_files=0\nsnapshot_files=0\n"
    )
    return snap


def test_restore_yes_preserves_oldest_snapshot_when_at_backup_keep_limit(tmp_path: Path) -> None:
    # Regression for #319: with BACKUP_KEEP=2 and 2 snapshots in BACKUP_DIR, restoring the oldest
    # snapshot used to have the pre-restore backup's retention prune the restore target itself.
    repo, backup_dir, env = _sandbox(tmp_path)
    snap1 = _write_snapshot(backup_dir, "20261215T010000Z", b"%PDF-1.4\nsnap1\n", b"PGDMP-snap1\n")
    snap2 = _write_snapshot(backup_dir, "20261215T020000Z", b"%PDF-1.4\nsnap2\n", b"PGDMP-snap2\n")
    snap1_before = _tree(snap1)

    live_pdf = repo / "data" / "library" / "2026" / "sample.pdf"
    live_pdf.write_bytes(b"%PDF-1.4\ncurrent\n")

    restored_dump = tmp_path / "restored.dump"
    env["BACKUP_KEEP"] = "2"
    env["BF_FAKE_RESTORE_OUT"] = str(restored_dump)

    res = _restore(repo, env, "--yes", str(snap1))
    assert res.returncode == 0, res.stderr

    assert snap1.is_dir()
    assert _tree(snap1) == snap1_before
    assert snap2.is_dir()
    pre_restore = backup_dir / STAMP
    assert pre_restore.is_dir()
    assert (pre_restore / "library" / "2026" / "sample.pdf").read_bytes() == b"%PDF-1.4\ncurrent\n"

    assert live_pdf.read_bytes() == b"%PDF-1.4\nsnap1\n"
    assert restored_dump.read_bytes() == b"PGDMP-snap1\n"
    calls = _docker_calls(env)
    assert "compose stop biblioflow-api biblioflow-worker" in calls
    assert calls[-1] == "compose start biblioflow-api biblioflow-worker"


def test_restore_yes_preserves_target_with_backup_keep_one_and_relative_path(tmp_path: Path) -> None:
    repo, _, env = _sandbox(tmp_path)
    default_backups = repo / "backups"
    env["BACKUP_DIR"] = "./backups"
    env["BACKUP_KEEP"] = "1"
    snap1 = _write_snapshot(default_backups, "20261215T010000Z", b"%PDF-1.4\nonly-snap\n", b"PGDMP-only\n")

    live_pdf = repo / "data" / "library" / "2026" / "sample.pdf"
    live_pdf.write_bytes(b"%PDF-1.4\ncurrent\n")

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    res = _restore(repo, env, "--yes", "./backups/20261215T010000Z/", cwd=elsewhere)
    assert res.returncode == 0, res.stderr

    assert sorted(p.name for p in default_backups.iterdir()) == ["20261215T010000Z", STAMP]
    assert snap1.is_dir()
    assert live_pdf.read_bytes() == b"%PDF-1.4\nonly-snap\n"
    assert (default_backups / STAMP / "library" / "2026" / "sample.pdf").read_bytes() == b"%PDF-1.4\ncurrent\n"


def test_restore_yes_keeps_backup_keep_policy_for_other_old_snapshots(tmp_path: Path) -> None:
    # Protecting the restore target must not disable retention for other old snapshots.
    repo, backup_dir, env = _sandbox(tmp_path)
    snap1 = _write_snapshot(backup_dir, "20261215T010000Z", b"%PDF-1.4\ns1\n", b"PGDMP-1\n")
    _write_snapshot(backup_dir, "20261215T020000Z", b"%PDF-1.4\ns2\n", b"PGDMP-2\n")
    _write_snapshot(backup_dir, "20261215T030000Z", b"%PDF-1.4\ns3\n", b"PGDMP-3\n")
    env["BACKUP_KEEP"] = "2"

    # Restoring snap1 (in the prune window): snap1 is spared, snap2 is pruned, snap3 + new pre-restore are kept.
    res = _restore(repo, env, "--yes", str(snap1))
    assert res.returncode == 0, res.stderr
    assert sorted(p.name for p in backup_dir.iterdir()) == [
        "20261215T010000Z",
        "20261215T030000Z",
        STAMP,
    ]

    # Restoring a newer snapshot outside the prune window keeps exactly BACKUP_KEEP snapshots.
    res2 = _restore(repo, env, "--yes", str(backup_dir / STAMP))
    assert res2.returncode == 0, res2.stderr
    assert sorted(p.name for p in backup_dir.iterdir()) == [
        STAMP,
        f"{STAMP}-01",
    ]


# --- restore.sh --yes: alembic_version mismatch detection ----------------------------------------


def _copy_real_migrations(repo: Path) -> str:
    """Copy the repository's real backend/alembic/versions into the sandbox and return its head rev."""
    src = ROOT / "backend" / "alembic" / "versions"
    dst = repo / "backend" / "alembic" / "versions"
    shutil.copytree(src, dst)
    versions = sorted(p.name for p in dst.glob("*.py") if not p.name.startswith("__"))
    assert versions
    return versions[-1].split("_", 1)[0]


@pytest.mark.parametrize("snap_rev", ["0009", "0099"])
def test_restore_yes_refuses_snapshot_with_different_alembic_revision(tmp_path: Path, snap_rev: str) -> None:
    repo, backup_dir, env = _sandbox(tmp_path)
    expected_rev = _copy_real_migrations(repo)
    assert snap_rev != expected_rev
    snap = _make_snapshot(repo, env)
    (repo / "data" / "library" / "2026" / "newer.pdf").write_bytes(b"%PDF-1.4\nnewer\n")
    live_before = _tree(repo / "data" / "library")
    env["BF_FAKE_SNAP_ALEMBIC_REV"] = snap_rev

    # --check still accepts older/other-release snapshots (used by upgrade-test.sh and restore-drill.sh).
    chk = _restore(repo, env, "--check", str(snap))
    assert chk.returncode == 0, chk.stderr

    Path(env["BF_FAKE_LOG"]).unlink()
    res = _restore(repo, env, "--yes", str(snap))
    assert res.returncode == 1
    assert f"snapshot schema revision ({snap_rev}) does not match this checkout's migration head ({expected_rev})" in res.stderr
    assert "live data was not touched" in res.stderr
    assert "scripts/deploy.sh" in res.stderr
    assert "git checkout --detach" in res.stderr

    calls = _docker_calls(env)
    assert not any("pg_dump" in c for c in calls)
    assert not any(c.startswith(("compose stop", "compose start")) for c in calls)
    assert not any("pg_restore" in c and "--clean" in c for c in calls)
    assert _tree(repo / "data" / "library") == live_before
    assert sorted(p.name for p in backup_dir.iterdir()) == [STAMP]


def test_restore_yes_succeeds_when_snapshot_alembic_revision_matches_checkout(tmp_path: Path) -> None:
    repo, backup_dir, env = _sandbox(tmp_path)
    expected_rev = _copy_real_migrations(repo)
    snap = _make_snapshot(repo, env)
    env["BF_FAKE_SNAP_ALEMBIC_REV"] = expected_rev

    res = _restore(repo, env, "--yes", str(snap))
    assert res.returncode == 0, res.stderr
    assert f"snapshot schema revision matches checkout ({expected_rev})" in res.stdout
    calls = _docker_calls(env)
    check = next(i for i, c in enumerate(calls) if "pg_restore" in c and "biblioflow_restore_check" in c)
    rev_check = next(i for i, c in enumerate(calls) if "pg_restore" in c and "-t alembic_version" in c)
    dump = next(i for i, c in enumerate(calls) if "pg_dump" in c)
    live = next(i for i, c in enumerate(calls) if "pg_restore" in c and "--clean" in c)
    assert check < rev_check < dump < calls.index("compose stop biblioflow-api biblioflow-worker") < live
    assert (backup_dir / f"{STAMP}-01").is_dir()


@pytest.mark.parametrize("mode", ["empty", "error"])
def test_restore_yes_refuses_when_snapshot_alembic_version_cannot_be_read(tmp_path: Path, mode: str) -> None:
    repo, backup_dir, env = _sandbox(tmp_path)
    _copy_real_migrations(repo)
    snap = _make_snapshot(repo, env)
    if mode == "empty":
        env["BF_FAKE_SNAP_ALEMBIC_REV"] = ""
    else:
        env["BF_FAKE_SNAP_ALEMBIC_FAIL"] = "1"

    res = _restore(repo, env, "--yes", str(snap))
    assert res.returncode == 1
    assert "could not read alembic_version" in res.stderr
    assert "live data was not touched" in res.stderr
    calls = _docker_calls(env)
    assert not any("pg_dump" in c for c in calls)
    assert not any(c.startswith(("compose stop", "compose start")) for c in calls)
    assert sorted(p.name for p in backup_dir.iterdir()) == [STAMP]


def test_restore_yes_resolves_merge_migration_head(tmp_path: Path) -> None:
    repo, _, env = _sandbox(tmp_path)
    versions = repo / "backend" / "alembic" / "versions"
    versions.mkdir(parents=True)
    (versions / "__init__.py").write_text("")
    (versions / "0001_base.py").write_text("revision = '0001'\ndown_revision = None\n")
    (versions / "0002a_left.py").write_text('revision: str = "0002a"\ndown_revision = "0001"\n')
    (versions / "0002b_right.py").write_text("revision = '0002b'\ndown_revision = '0001'\n")
    (versions / "0003_merge.py").write_text('revision = "0003"\ndown_revision = ("0002a", "0002b")\n')

    snap = _make_snapshot(repo, env)
    env["BF_FAKE_SNAP_ALEMBIC_REV"] = "0002a"
    bad = _restore(repo, env, "--yes", str(snap))
    assert bad.returncode == 1
    assert "snapshot schema revision (0002a) does not match this checkout's migration head (0003)" in bad.stderr

    env["BF_FAKE_SNAP_ALEMBIC_REV"] = "0003"
    good = _restore(repo, env, "--yes", str(snap))
    assert good.returncode == 0, good.stderr
    assert "snapshot schema revision matches checkout (0003)" in good.stdout


# --- restore.sh --check: report the schema revision before anyone runs --yes ---------------------


def test_restore_check_reports_matching_schema_revision(tmp_path: Path) -> None:
    repo, _, env = _sandbox(tmp_path)
    expected_rev = _copy_real_migrations(repo)
    snap = _make_snapshot(repo, env)
    env["BF_FAKE_SNAP_ALEMBIC_REV"] = expected_rev

    res = _restore(repo, env, "--check", str(snap))
    assert res.returncode == 0, res.stderr
    assert f"snapshot schema revision matches checkout ({expected_rev})" in res.stdout
    assert res.stdout.rstrip().endswith(f"snapshot {snap} is restorable")
    assert " ! " not in res.stderr


@pytest.mark.parametrize("snap_rev", ["0009", "0099"])
def test_restore_check_warns_on_schema_revision_mismatch_without_failing(tmp_path: Path, snap_rev: str) -> None:
    repo, _, env = _sandbox(tmp_path)
    expected_rev = _copy_real_migrations(repo)
    snap = _make_snapshot(repo, env)
    live_before = _tree(repo / "data" / "library")
    env["BF_FAKE_SNAP_ALEMBIC_REV"] = snap_rev

    res = _restore(repo, env, "--check", str(snap))
    # Old-release snapshots are still intact: upgrade-test.sh and restore-drill.sh rely on exit 0.
    assert res.returncode == 0, res.stderr
    assert f"snapshot schema revision ({snap_rev}) does not match this checkout's migration head ({expected_rev})" in res.stderr
    assert "--yes from this checkout will refuse it" in res.stderr
    assert "scripts/deploy.sh" in res.stderr
    # It must not claim the snapshot is restorable from this checkout.
    assert "is restorable" not in res.stdout
    assert f"restorable only with the release at schema revision {snap_rev}" in res.stdout
    # The integrity checks still ran, and live data is untouched.
    assert "row counts match MANIFEST" in res.stdout
    assert "every PDF referenced by the database is in the snapshot" in res.stdout
    calls = _docker_calls(env)
    assert not any("pg_restore" in c and "--clean" in c for c in calls)
    assert not any(c.startswith(("compose stop", "compose start")) for c in calls)
    assert "dropdb" in calls[-1] and "biblioflow_restore_check" in calls[-1]
    assert _tree(repo / "data" / "library") == live_before


@pytest.mark.parametrize("mode", ["empty", "error"])
def test_restore_check_warns_when_schema_revision_cannot_be_read(tmp_path: Path, mode: str) -> None:
    repo, _, env = _sandbox(tmp_path)
    _copy_real_migrations(repo)
    snap = _make_snapshot(repo, env)
    if mode == "empty":
        env["BF_FAKE_SNAP_ALEMBIC_REV"] = ""
    else:
        env["BF_FAKE_SNAP_ALEMBIC_FAIL"] = "1"

    res = _restore(repo, env, "--check", str(snap))
    assert res.returncode == 0, res.stderr
    assert "could not read alembic_version" in res.stderr
    assert "is restorable" not in res.stdout
    assert "schema revision is unknown" in res.stdout


def test_restore_check_without_migrations_in_checkout_skips_the_revision_report(tmp_path: Path) -> None:
    repo, _, env = _sandbox(tmp_path)
    snap = _make_snapshot(repo, env)

    res = _restore(repo, env, "--check", str(snap))
    assert res.returncode == 0, res.stderr
    assert "schema revision" not in res.stdout + res.stderr
    assert not any("-t alembic_version" in c for c in _docker_calls(env))
    assert res.stdout.rstrip().endswith(f"snapshot {snap} is restorable")


def test_restore_check_integrity_failure_is_reported_before_the_revision(tmp_path: Path) -> None:
    repo, _, env = _sandbox(tmp_path)
    _copy_real_migrations(repo)
    snap = _make_snapshot(repo, env)
    (snap / "library" / "2026" / "sample.pdf").unlink()
    env["BF_FAKE_SNAP_ALEMBIC_REV"] = "0009"

    res = _restore(repo, env, "--check", str(snap))
    assert res.returncode == 1
    assert "missing from" in res.stderr
    assert "schema revision" not in res.stderr
