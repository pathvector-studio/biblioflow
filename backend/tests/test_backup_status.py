"""scripts/backup-status.sh: age of the newest snapshot, read from its MANIFEST `created=` line."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "backup-status.sh"
if not SCRIPT.exists():
    pytest.skip("scripts/backup-status.sh is not in this checkout", allow_module_level=True)

NOW = datetime(2027, 1, 2, 12, 0, 0, tzinfo=UTC)


def _stamp(dt: datetime) -> str:
    return dt.strftime("%Y%m%dT%H%M%SZ")


def _sandbox(tmp_path: Path, now: datetime = NOW) -> tuple[Path, Path, dict[str, str]]:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    dst = repo / "scripts" / SCRIPT.name
    shutil.copy2(SCRIPT, dst)
    dst.chmod(dst.stat().st_mode | stat.S_IXUSR)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_date = bin_dir / "date"
    fake_date.write_text(f"#!/usr/bin/env bash\nprintf '%s\\n' '{int(now.timestamp())}'\n")
    fake_date.chmod(0o755)
    backups = tmp_path / "backups"
    backups.mkdir()
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "BACKUP_DIR": str(backups)}
    env.pop("BACKUP_MAX_AGE_HOURS", None)
    return dst, backups, env


def _snapshot(backups: Path, created: datetime, name: str | None = None, *, manifest: str | None = None) -> Path:
    snap = backups / (name or _stamp(created))
    (snap / "library").mkdir(parents=True)
    (snap / "db.dump").write_bytes(b"PGDMP")
    body = manifest if manifest is not None else f"created={_stamp(created)}\nusers=1\npapers=3\npdf_files=2\n"
    (snap / "MANIFEST").write_text(body)
    return snap


def _run(script: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", str(script), *args], env=env, capture_output=True, text=True, timeout=30)


def test_fresh_snapshot_reports_age_and_counts(tmp_path: Path) -> None:
    script, backups, env = _sandbox(tmp_path)
    _snapshot(backups, NOW - timedelta(days=3))
    newest = _snapshot(backups, NOW - timedelta(hours=5, minutes=7))
    r = _run(script, env)
    assert r.returncode == 0, r.stderr
    assert "latest backup is 5h 7m old" in r.stdout
    assert _stamp(NOW - timedelta(hours=5, minutes=7)) in r.stdout
    assert str(newest) in r.stdout
    assert "users=1 papers=3 pdf_files=2" in r.stdout


def test_stale_snapshot_fails(tmp_path: Path) -> None:
    script, backups, env = _sandbox(tmp_path)
    _snapshot(backups, NOW - timedelta(hours=27))
    r = _run(script, env)
    assert r.returncode == 1
    assert "27h 0m old" in r.stderr
    assert "BACKUP_MAX_AGE_HOURS=26" in r.stderr


def test_max_age_is_configurable(tmp_path: Path) -> None:
    script, backups, env = _sandbox(tmp_path)
    _snapshot(backups, NOW - timedelta(hours=27))
    assert _run(script, {**env, "BACKUP_MAX_AGE_HOURS": "48"}).returncode == 0
    assert _run(script, {**env, "BACKUP_MAX_AGE_HOURS": "2"}).returncode == 1


def test_uses_manifest_created_not_directory_mtime(tmp_path: Path) -> None:
    script, backups, env = _sandbox(tmp_path)
    snap = _snapshot(backups, NOW - timedelta(days=10))
    os.utime(snap, (NOW.timestamp(), NOW.timestamp()))
    os.utime(snap / "MANIFEST", (NOW.timestamp(), NOW.timestamp()))
    r = _run(script, env)
    assert r.returncode == 1
    assert "240h 0m old" in r.stderr


def test_same_second_suffix_is_newest(tmp_path: Path) -> None:
    script, backups, env = _sandbox(tmp_path)
    created = NOW - timedelta(hours=1)
    _snapshot(backups, created)
    suffixed = _snapshot(backups, created, name=f"{_stamp(created)}-01")
    r = _run(script, env)
    assert r.returncode == 0, r.stderr
    assert str(suffixed) in r.stdout


def test_no_snapshot_or_no_directory_fails(tmp_path: Path) -> None:
    script, backups, env = _sandbox(tmp_path)
    (backups / ".20270102T110000Z.partial.abc").mkdir()
    (backups / "notes").mkdir()
    r = _run(script, env)
    assert r.returncode == 1
    assert "no backup snapshot" in r.stderr
    r = _run(script, {**env, "BACKUP_DIR": str(tmp_path / "missing")})
    assert r.returncode == 1
    assert "no backup directory" in r.stderr


@pytest.mark.parametrize(
    "manifest",
    ["users=1\n", "created=garbage\n", "created=20271399T000000Z\n", ""],
)
def test_newest_without_valid_created_falls_back_to_older(tmp_path: Path, manifest: str) -> None:
    script, backups, env = _sandbox(tmp_path)
    older = _snapshot(backups, NOW - timedelta(hours=2))
    _snapshot(backups, NOW - timedelta(hours=1), manifest=manifest)
    r = _run(script, env)
    assert r.returncode == 0, r.stderr
    assert str(older) in r.stdout
    assert "skipping" in r.stderr


def test_snapshot_without_dump_is_skipped(tmp_path: Path) -> None:
    script, backups, env = _sandbox(tmp_path)
    snap = _snapshot(backups, NOW - timedelta(hours=1))
    (snap / "db.dump").unlink()
    r = _run(script, env)
    assert r.returncode == 1
    assert "no backup snapshot" in r.stderr


def test_future_snapshot_warns_but_passes(tmp_path: Path) -> None:
    script, backups, env = _sandbox(tmp_path)
    _snapshot(backups, NOW + timedelta(hours=2))
    r = _run(script, env)
    assert r.returncode == 0
    assert "in the future" in r.stderr
    assert "0h 0m old" in r.stdout


@pytest.mark.parametrize("value", ["0", "00", "-1", "abc", "1.5", "", "9999999"])
def test_bad_max_age_is_rejected(tmp_path: Path, value: str) -> None:
    script, backups, env = _sandbox(tmp_path)
    _snapshot(backups, NOW - timedelta(hours=1))
    env = {**env, "BACKUP_MAX_AGE_HOURS": value}
    if value == "":
        # Empty means "not set": the default applies.
        assert _run(script, env).returncode == 0
        return
    r = _run(script, env)
    assert r.returncode == 2
    assert "BACKUP_MAX_AGE_HOURS" in r.stderr


def test_leading_zero_max_age_is_decimal(tmp_path: Path) -> None:
    script, backups, env = _sandbox(tmp_path)
    _snapshot(backups, NOW - timedelta(hours=9))
    assert _run(script, {**env, "BACKUP_MAX_AGE_HOURS": "010"}).returncode == 0


def test_arguments_are_rejected(tmp_path: Path) -> None:
    script, _, env = _sandbox(tmp_path)
    assert _run(script, env, "--json").returncode == 2


@pytest.mark.parametrize(
    "created",
    [
        datetime(2028, 2, 29, 23, 59, 59, tzinfo=UTC),
        datetime(2100, 3, 1, 0, 0, 0, tzinfo=UTC),
        datetime(2026, 12, 31, 12, 0, 0, tzinfo=UTC),
    ],
)
def test_epoch_conversion_matches_python(tmp_path: Path, created: datetime) -> None:
    now = created + timedelta(hours=3, minutes=4)
    script, backups, env = _sandbox(tmp_path, now=now)
    _snapshot(backups, created)
    r = _run(script, env)
    assert r.returncode == 0, r.stderr
    assert "3h 4m old" in r.stdout
