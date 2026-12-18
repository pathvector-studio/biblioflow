"""Boundary tests for scripts/check-access.sh and scripts/migrate-redis-to-valkey.sh.

Everything runs inside tmp_path with fake `curl` / `docker` stubs; no network or real containers are used.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHECK_ACCESS_SCRIPT = ROOT / "scripts" / "check-access.sh"
MIGRATE_SCRIPT = ROOT / "scripts" / "migrate-redis-to-valkey.sh"

if not CHECK_ACCESS_SCRIPT.exists() or not MIGRATE_SCRIPT.exists():
    pytest.skip("ops scripts are not in this checkout", allow_module_level=True)


def _make_executable(path: Path, content: str) -> None:
    path.write_text(content)
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


# --- scripts/check-access.sh -------------------------------------------------------------------


def _check_access_sandbox(tmp_path: Path, curl_body: str) -> tuple[dict[str, str], Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    log_file = tmp_path / "curl.log"
    _make_executable(bin_dir / "curl", curl_body.replace("__LOG__", str(log_file)))
    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
    return env, log_file


def _run_check_access(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(CHECK_ACCESS_SCRIPT), *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_check_access_syntax() -> None:
    res = subprocess.run(["bash", "-n", str(CHECK_ACCESS_SCRIPT)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr


@pytest.mark.parametrize("args", [[], ["a.example.com", "b.example.com"]])
def test_check_access_usage_errors_exit_2_without_calling_curl(tmp_path: Path, args: list[str]) -> None:
    env, log_file = _check_access_sandbox(tmp_path, "#!/usr/bin/env bash\necho called >> '__LOG__'\n")
    res = _run_check_access(args, env)
    assert res.returncode == 2
    assert "usage:" in res.stderr
    assert not log_file.exists()


@pytest.mark.parametrize(
    "host",
    ["", "https://papers.example.com", "papers.example.com/path", "bad host", "host;id", "papers.example.com:443"],
)
def test_check_access_rejects_invalid_hostnames_with_exit_2(tmp_path: Path, host: str) -> None:
    env, log_file = _check_access_sandbox(tmp_path, "#!/usr/bin/env bash\necho called >> '__LOG__'\n")
    res = _run_check_access([host], env)
    assert res.returncode == 2
    assert "invalid hostname:" in res.stderr
    assert not log_file.exists()


@pytest.mark.parametrize(
    "response",
    [
        "301 https://my-team.cloudflareaccess.com/cdn-cgi/access/login",
        "302 https://my-team.cloudflareaccess.com/cdn-cgi/access/login",
        "307 https://my-team.cloudflareaccess.com/cdn-cgi/access/login",
        "308 https://my-team.cloudflareaccess.com/cdn-cgi/access/login",
        "401 ",
        "403 ",
    ],
)
def test_check_access_passes_for_access_redirects_and_401_403(tmp_path: Path, response: str) -> None:
    env, log_file = _check_access_sandbox(
        tmp_path,
        f"""#!/usr/bin/env bash
printf '%s\\n' "${{@: -1}}" >> '__LOG__'
printf '%s' '{response}'
""",
    )
    res = _run_check_access(["papers.example.com"], env)
    assert res.returncode == 0, res.stderr
    assert "Cloudflare Access protects papers.example.com." in res.stdout
    assert log_file.read_text().splitlines() == [
        "https://papers.example.com/",
        "https://papers.example.com/login",
        "https://papers.example.com/api/v1/healthz",
        "https://papers.example.com/api/v1/papers/light",
        "https://papers.example.com/api/v1/search?q=test",
    ]


@pytest.mark.parametrize(
    "bad_response",
    [
        "200 ",
        "302 https://evil.cloudflareaccess.com.attacker.example/login",
        "302 http://my-team.cloudflareaccess.com/cdn-cgi/access/login",
        "302 https://papers.example.com/login",
        "303 https://my-team.cloudflareaccess.com/cdn-cgi/access/login",
        "000 ",
    ],
)
def test_check_access_exits_1_when_any_single_path_is_exposed_or_invalid_redirect(
    tmp_path: Path, bad_response: str
) -> None:
    # Four paths are protected, but /api/v1/healthz returns bad_response: script must still fail with exit 1.
    env, _ = _check_access_sandbox(
        tmp_path,
        f"""#!/usr/bin/env bash
url="${{@: -1}}"
printf '%s\\n' "$url" >> '__LOG__'
if [[ "$url" == *"/api/v1/healthz" ]]; then
  printf '%s' '{bad_response}'
else
  printf '302 https://my-team.cloudflareaccess.com/cdn-cgi/access/login'
fi
""",
    )
    res = _run_check_access(["papers.example.com"], env)
    assert res.returncode == 1
    assert "OPEN" in res.stdout
    assert "is reachable without Cloudflare Access" in res.stderr


def test_check_access_exits_1_when_curl_fails(tmp_path: Path) -> None:
    env, _ = _check_access_sandbox(
        tmp_path,
        """#!/usr/bin/env bash
printf '%s\\n' "${@: -1}" >> '__LOG__'
exit 28
""",
    )
    res = _run_check_access(["papers.example.com"], env)
    assert res.returncode == 1
    assert "no response" in res.stdout
    assert "is reachable without Cloudflare Access" in res.stderr


# --- scripts/migrate-redis-to-valkey.sh --------------------------------------------------------


FAKE_MIGRATE_DOCKER = r"""#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >> "$BF_MIGRATE_LOG"
case "$*" in
  "compose config")
    if [ "${BF_MIGRATE_NO_NAME:-0}" = 1 ]; then
      printf 'services:\n  biblioflow-redis: {}\n'
    else
      printf 'name: %s\nservices:\n  biblioflow-redis: {}\n' "${BF_MIGRATE_PROJECT:-biblioflow}"
    fi
    ;;
  "volume inspect "*)
    [ "${BF_MIGRATE_HAS_OLD_VOL:-1}" = 1 ]
    ;;
  *"compose exec -T biblioflow-redis"*"valkey-cli -v"*)
    [ "${BF_MIGRATE_VALKEY_OK:-1}" = 1 ] && echo "valkey-cli 8.0.0"
    ;;
  *"compose exec -T biblioflow-redis"*"valkey-cli -a"*)
    if [ "${BF_MIGRATE_VALKEY_SET_FAIL:-0}" = 1 ]; then exit 1; fi
    ;;
  "volume create "*|"run --rm "*|"run -d "*|"rm -f "*|"volume rm "*)
    ;;
  *"redis-cli ping"*)
    echo "PONG"
    ;;
  *"redis-cli --scan --pattern bf:jwt:deny:*"*)
    printf '%b' "${BF_MIGRATE_KEYS:-bf:jwt:deny:jti-1\nbf:jwt:deny:jti-expired\nbf:jwt:deny:jti-persist\nbf:jwt:deny:jti-2\n}"
    ;;
  *"redis-cli pttl bf:jwt:deny:jti-1"*)
    echo "60000"
    ;;
  *"redis-cli pttl bf:jwt:deny:jti-expired"*)
    echo "-2"
    ;;
  *"redis-cli pttl bf:jwt:deny:jti-persist"*)
    echo "-1"
    ;;
  *"redis-cli pttl bf:jwt:deny:jti-2"*)
    echo "12345"
    ;;
  *"redis-cli pttl "*)
    echo "0"
    ;;
  *)
    echo "unexpected docker args: $*" >&2
    exit 1
    ;;
esac
"""


def _migrate_sandbox(tmp_path: Path) -> tuple[Path, dict[str, str], Path]:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    dst = repo / "scripts" / MIGRATE_SCRIPT.name
    shutil.copy2(MIGRATE_SCRIPT, dst)
    dst.chmod(dst.stat().st_mode | stat.S_IXUSR)
    (repo / ".env").write_text("FRONTEND_PORT=3000\n")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _make_executable(bin_dir / "docker", FAKE_MIGRATE_DOCKER)

    log_file = tmp_path / "docker.log"
    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
    env["BF_MIGRATE_LOG"] = str(log_file)
    for k in [k for k in env if k.startswith("BF_MIGRATE_") and k != "BF_MIGRATE_LOG"]:
        env.pop(k, None)
    return repo, env, log_file


def _run_migrate(repo: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(repo / "scripts" / MIGRATE_SCRIPT.name)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_migrate_redis_script_syntax() -> None:
    res = subprocess.run(["bash", "-n", str(MIGRATE_SCRIPT)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr


def test_migrate_refuses_without_env_file(tmp_path: Path) -> None:
    repo, env, log_file = _migrate_sandbox(tmp_path)
    (repo / ".env").unlink()
    res = _run_migrate(repo, env)
    assert res.returncode == 1
    assert ".env not found" in res.stderr
    assert not log_file.exists()


def test_migrate_fails_when_compose_project_name_missing(tmp_path: Path) -> None:
    repo, env, _ = _migrate_sandbox(tmp_path)
    env["BF_MIGRATE_NO_NAME"] = "1"
    res = _run_migrate(repo, env)
    assert res.returncode == 1
    assert "could not determine the compose project name" in res.stderr


def test_migrate_exits_0_when_old_redis_volume_is_absent(tmp_path: Path) -> None:
    repo, env, log_file = _migrate_sandbox(tmp_path)
    env["BF_MIGRATE_HAS_OLD_VOL"] = "0"
    res = _run_migrate(repo, env)
    assert res.returncode == 0, res.stderr
    assert "no old Redis volume (biblioflow_redisdata): nothing to migrate" in res.stdout
    calls = log_file.read_text().splitlines()
    assert not any(c.startswith("volume create ") for c in calls)


def test_migrate_refuses_when_valkey_is_not_running(tmp_path: Path) -> None:
    repo, env, log_file = _migrate_sandbox(tmp_path)
    env["BF_MIGRATE_VALKEY_OK"] = "0"
    res = _run_migrate(repo, env)
    assert res.returncode == 1
    assert "biblioflow-redis is not running Valkey yet" in res.stderr
    calls = log_file.read_text().splitlines()
    assert not any(c.startswith("volume create ") for c in calls)


def test_migrate_copies_only_positive_ttl_keys_and_cleans_temp_resources(tmp_path: Path) -> None:
    repo, env, log_file = _migrate_sandbox(tmp_path)
    res = _run_migrate(repo, env)
    assert res.returncode == 0, res.stderr
    assert "copied 2 revoked session(s) from biblioflow_redisdata to Valkey" in res.stdout
    calls = log_file.read_text().splitlines()
    set_calls = [c for c in calls if "valkey-cli -a" in c]
    assert len(set_calls) == 2
    assert any("bf:jwt:deny:jti-1 60000" in c for c in set_calls)
    assert any("bf:jwt:deny:jti-2 12345" in c for c in set_calls)
    # Temporary container and volume are cleaned up; old volume is never deleted.
    assert any(c.startswith("rm -f bf-redis-migrate-") for c in calls)
    assert any(c.startswith("volume rm bf-redis-migrate-") for c in calls)
    assert not any("volume rm biblioflow_redisdata" in c for c in calls)


def test_migrate_cleans_up_temp_container_and_volume_on_valkey_write_failure(tmp_path: Path) -> None:
    repo, env, log_file = _migrate_sandbox(tmp_path)
    env["BF_MIGRATE_VALKEY_SET_FAIL"] = "1"
    res = _run_migrate(repo, env)
    assert res.returncode != 0
    calls = log_file.read_text().splitlines()
    assert any(c.startswith("rm -f bf-redis-migrate-") for c in calls)
    assert any(c.startswith("volume rm bf-redis-migrate-") for c in calls)
