"""scripts/backup.sh and scripts/restore.sh: same-second uniqueness and legacy snapshot compatibility."""

from __future__ import annotations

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


FAKE_DOCKER = """#!/usr/bin/env bash
set -euo pipefail
if [ "${1:-}" = "compose" ] && [ "${2:-}" = "ps" ]; then
  echo "biblioflow-db"
  exit 0
fi
if [ "${1:-}" = "compose" ] && { [ "${2:-}" = "stop" ] || [ "${2:-}" = "start" ]; }; then
  exit 0
fi
if [ "${1:-}" = "compose" ] && [ "${2:-}" = "exec" ]; then
  cmd="${@: -1}"
  case "$cmd" in
    *pg_dump*)
      printf 'PGDMP-fake-dump\\n'
      ;;
    *pg_restore*)
      cat >/dev/null
      ;;
    *dropdb*)
      ;;
    *"select distinct relative_file_path"*)
      printf '2026/sample.pdf\\n'
      ;;
    *psql*)
      printf 'users=1\\nworkspaces=1\\npapers=1\\nannotations=0\\n'
      ;;
  esac
  exit 0
fi
echo "unexpected docker args: $*" >&2
exit 1
"""


def _make_fake_date(stamp: str) -> str:
    return f"""#!/usr/bin/env bash
printf '%s\\n' '{stamp}'
"""


def _setup_sandbox(tmp_path: Path, fixed_stamp: str = "20261214T102030Z") -> tuple[Path, Path, dict[str, str]]:
    repo = tmp_path / "repo"
    scripts_dir = repo / "scripts"
    library_dir = repo / "data" / "library" / "2026"
    backup_dir = tmp_path / "backups"
    bin_dir = tmp_path / "bin"

    scripts_dir.mkdir(parents=True)
    library_dir.mkdir(parents=True)
    backup_dir.mkdir(parents=True)
    bin_dir.mkdir(parents=True)

    for src in (BACKUP_SCRIPT, RESTORE_SCRIPT):
        dst = scripts_dir / src.name
        shutil.copy2(src, dst)
        dst.chmod(dst.stat().st_mode | stat.S_IXUSR)

    sample_pdf = library_dir / "sample.pdf"
    sample_pdf.write_bytes(b"%PDF-1.4\n%fake\n")

    fake_docker = bin_dir / "docker"
    fake_docker.write_text(FAKE_DOCKER)
    fake_docker.chmod(0o755)

    fake_date = bin_dir / "date"
    fake_date.write_text(_make_fake_date(fixed_stamp))
    fake_date.chmod(0o755)

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
    env["BACKUP_DIR"] = str(backup_dir)
    return repo, backup_dir, env


def _create_legacy_snapshot(backup_dir: Path, name: str, sample_pdf: Path) -> Path:
    snap = backup_dir / name
    (snap / "library" / "2026").mkdir(parents=True)
    shutil.copy2(sample_pdf, snap / "library" / "2026" / "sample.pdf")
    (snap / "db.dump").write_bytes(b"PGDMP-legacy\n")
    (snap / "MANIFEST").write_text(
        f"created={name}\nusers=1\nworkspaces=1\npapers=1\nannotations=0\npdf_files=1\n"
    )
    return snap


def test_same_second_sequential_snapshots_are_unique(tmp_path: Path) -> None:
    repo, backup_dir, env = _setup_sandbox(tmp_path, "20261214T102030Z")

    for _ in range(3):
        res = subprocess.run(
            [str(repo / "scripts" / "backup.sh")],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr

    entries = sorted(p.name for p in backup_dir.iterdir())
    assert entries == [
        "20261214T102030Z",
        "20261214T102030Z-01",
        "20261214T102030Z-02",
    ]
    for name in entries:
        snap = backup_dir / name
        assert (snap / "db.dump").is_file()
        assert (snap / "MANIFEST").is_file()
        assert (snap / "library" / "2026" / "sample.pdf").is_file()

    # Unchanged PDFs are hard-linked to the previous snapshot.
    inodes = {
        (backup_dir / name / "library" / "2026" / "sample.pdf").stat().st_ino
        for name in entries
    }
    assert len(inodes) == 1


def test_same_second_concurrent_snapshots_are_unique(tmp_path: Path) -> None:
    repo, backup_dir, env = _setup_sandbox(tmp_path, "20261214T102030Z")

    procs = [
        subprocess.Popen(
            [str(repo / "scripts" / "backup.sh")],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(3)
    ]
    for proc in procs:
        _, err = proc.communicate(timeout=30)
        assert proc.returncode == 0, err

    entries = sorted(p.name for p in backup_dir.iterdir())
    assert entries == [
        "20261214T102030Z",
        "20261214T102030Z-01",
        "20261214T102030Z-02",
    ]
    for name in entries:
        snap = backup_dir / name
        assert (snap / "db.dump").is_file()
        assert (snap / "MANIFEST").is_file()
        assert (snap / "library" / "2026" / "sample.pdf").is_file()


def test_legacy_snapshot_listing_link_dest_and_retention(tmp_path: Path) -> None:
    repo, backup_dir, env = _setup_sandbox(tmp_path, "20261214T102030Z")
    sample_pdf = repo / "data" / "library" / "2026" / "sample.pdf"

    _create_legacy_snapshot(backup_dir, "20261101T030000Z", sample_pdf)
    legacy_newer = _create_legacy_snapshot(backup_dir, "20261102T030000Z", sample_pdf)
    (backup_dir / "notes").mkdir()
    (backup_dir / "20261101T030000Z-manual").mkdir()

    env["BACKUP_KEEP"] = "3"
    for _ in range(2):
        res = subprocess.run(
            [str(repo / "scripts" / "backup.sh")],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr

    # Oldest legacy snapshot pruned; newer legacy + two new same-second snapshots kept;
    # non-snapshot directories left untouched.
    assert sorted(p.name for p in backup_dir.iterdir()) == [
        "20261101T030000Z-manual",
        "20261102T030000Z",
        "20261214T102030Z",
        "20261214T102030Z-01",
        "notes",
    ]
    # First new snapshot hard-linked unchanged PDF from the legacy snapshot.
    assert (backup_dir / "20261214T102030Z" / "library" / "2026" / "sample.pdf").stat().st_ino == (
        legacy_newer / "library" / "2026" / "sample.pdf"
    ).stat().st_ino


def test_restore_reads_legacy_and_suffixed_snapshots_in_same_second(tmp_path: Path) -> None:
    repo, backup_dir, env = _setup_sandbox(tmp_path, "20261214T102030Z")
    sample_pdf = repo / "data" / "library" / "2026" / "sample.pdf"

    legacy = _create_legacy_snapshot(backup_dir, "20261102T030000Z", sample_pdf)
    for _ in range(2):
        res = subprocess.run(
            [str(repo / "scripts" / "backup.sh")],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr
    suffixed = backup_dir / "20261214T102030Z-01"
    assert suffixed.is_dir()

    # --check works on both legacy and suffixed snapshot names.
    for snap in (legacy, suffixed):
        res = subprocess.run(
            [str(repo / "scripts" / "restore.sh"), "--check", str(snap)],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr

    # --yes takes a fresh backup in the same frozen second without colliding.
    res = subprocess.run(
        [str(repo / "scripts" / "restore.sh"), "--yes", str(legacy)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert (backup_dir / "20261214T102030Z-02").is_dir()
