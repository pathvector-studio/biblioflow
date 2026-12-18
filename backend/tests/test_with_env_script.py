"""scripts/with-env.sh: argument, file and permission boundaries; nothing from the file is printed."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "with-env.sh"
if not SCRIPT.exists():  # the docker test run mounts only backend/; CI runs from the checkout
    pytest.skip("scripts/with-env.sh is not in this checkout", allow_module_level=True)

SENTINEL = "sentinel-value-for-with-env-test"
PRINT_VAR = [sys.executable, "-c", "import os; print(os.environ.get('BF_WITH_ENV_TEST', '<unset>'))"]


def _env_file(tmp_path: Path, body: str, mode: int = 0o600) -> Path:
    path = tmp_path / "test.env"
    path.write_text(body)
    path.chmod(mode)
    return path


def _env_without_op(tmp_path: Path) -> dict[str, str]:
    """PATH with only the tools the script needs, so a 1Password CLI on the machine is never found."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for tool in ("stat", "grep", "bash", "env"):
        for d in ("/usr/bin", "/bin"):
            if (Path(d) / tool).exists() and not (bin_dir / tool).exists():
                (bin_dir / tool).symlink_to(Path(d) / tool)
    env = {k: v for k, v in os.environ.items() if k != "BF_WITH_ENV_TEST"}
    env["PATH"] = str(bin_dir)
    return env


def _run(args: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, check=False, env=env)


@pytest.mark.parametrize(
    "args",
    [[], ["only-file"], ["file", "--"], ["file", "cmd", "arg"], ["file", "-", "true"], ["file", "---", "true"]],
)
def test_usage_errors(args: list[str]) -> None:
    res = _run(args)
    assert res.returncode == 1
    assert "usage:" in res.stderr
    assert res.stdout == ""


def test_missing_file(tmp_path: Path) -> None:
    res = _run([str(tmp_path / "absent.env"), "--", "true"])
    assert res.returncode == 1
    assert "not found" in res.stderr


def test_directory_is_not_a_file(tmp_path: Path) -> None:
    res = _run([str(tmp_path), "--", "true"])
    assert res.returncode == 1
    assert "not found" in res.stderr


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o604, 0o700, 0o660])
def test_rejects_modes_other_than_600_and_400(tmp_path: Path, mode: int) -> None:
    path = _env_file(tmp_path, f"BF_WITH_ENV_TEST={SENTINEL}\n", mode)
    res = _run([str(path), "--", *PRINT_VAR])
    assert res.returncode == 1
    assert f"has mode {mode:o}" in res.stderr
    assert SENTINEL not in res.stdout + res.stderr  # the command never ran


@pytest.mark.parametrize("mode", [0o600, 0o400])
def test_plain_file_is_exported_to_the_command(tmp_path: Path, mode: int) -> None:
    path = _env_file(tmp_path, f"# comment\n\nBF_WITH_ENV_TEST={SENTINEL}\n", mode)
    res = _run([str(path), "--", *PRINT_VAR])
    assert res.returncode == 0, res.stderr
    assert res.stdout == f"{SENTINEL}\n"  # only the command's own output
    assert res.stderr == ""


def test_command_exit_status_and_arguments_pass_through(tmp_path: Path) -> None:
    path = _env_file(tmp_path, "BF_WITH_ENV_TEST=x\n")
    res = _run([str(path), "--", sys.executable, "-c", "import sys; print(sys.argv[1:]); sys.exit(7)", "a b", "--", ""])
    assert res.returncode == 7
    assert res.stdout == "['a b', '--', '']\n"


def test_op_reference_without_op_cli_fails_before_running(tmp_path: Path) -> None:
    path = _env_file(tmp_path, "BF_WITH_ENV_TEST=op://vault/item/field\n")
    marker = tmp_path / "ran"
    res = _run([str(path), "--", "touch", str(marker)], env=_env_without_op(tmp_path))
    assert res.returncode == 1
    assert "1Password CLI (op) is not installed" in res.stderr
    assert "vault/item" not in res.stderr  # the reference itself is not echoed
    assert not marker.exists()


def test_quoted_op_reference_is_detected(tmp_path: Path) -> None:
    path = _env_file(tmp_path, "BF_WITH_ENV_TEST='op://vault/item/field'\n")
    res = _run([str(path), "--", "true"], env=_env_without_op(tmp_path))
    assert res.returncode == 1
    assert "op) is not installed" in res.stderr


def test_op_lookalike_in_a_comment_is_read_as_plain(tmp_path: Path) -> None:
    path = _env_file(tmp_path, f"# BF_X=op://not/a/ref\nBF_WITH_ENV_TEST={SENTINEL}\n")
    res = _run([str(path), "--", *PRINT_VAR], env=_env_without_op(tmp_path) | {"PATH": f"{tmp_path / 'bin'}:{Path(sys.executable).parent}"})
    assert res.returncode == 0, res.stderr
    assert res.stdout == f"{SENTINEL}\n"


def test_missing_command_fails(tmp_path: Path) -> None:
    path = _env_file(tmp_path, "BF_WITH_ENV_TEST=x\n")
    res = _run([str(path), "--", str(tmp_path / "no-such-command")])
    assert res.returncode != 0


@pytest.mark.parametrize("mode", [0o000, 0o444, 0o404, 0o602])
def test_rejects_additional_unsafe_or_unreadable_modes(tmp_path: Path, mode: int) -> None:
    path = _env_file(tmp_path, f"BF_WITH_ENV_TEST={SENTINEL}\n", mode)
    try:
        res = _run([str(path), "--", *PRINT_VAR])
        assert res.returncode == 1
        assert "has mode" in res.stderr
        assert SENTINEL not in res.stdout + res.stderr
    finally:
        path.chmod(0o600)


def test_symlink_env_file_is_rejected_for_permissions(tmp_path: Path) -> None:
    target = _env_file(tmp_path, f"BF_WITH_ENV_TEST={SENTINEL}\n", 0o600)
    link = tmp_path / "link.env"
    link.symlink_to(target)
    res = _run([str(link), "--", *PRINT_VAR])
    assert res.returncode == 1
    assert "has mode" in res.stderr
    assert SENTINEL not in res.stdout + res.stderr


@pytest.mark.parametrize(
    "line",
    [
        "BF_WITH_ENV_TEST=op://vault/item/field\n",
        'BF_WITH_ENV_TEST="op://vault/item/field"\n',
        "BF_WITH_ENV_TEST='op://vault/item/field'\n",
    ],
)
def test_op_reference_delegates_to_op_run_with_exact_args_and_exit_code(tmp_path: Path, line: str) -> None:
    path = _env_file(tmp_path, line, 0o600)
    env = _env_without_op(tmp_path)
    fake_op = tmp_path / "bin" / "op"
    fake_op.write_text(
        """#!/usr/bin/env bash
printf '%s\\n' "$@"
exit 19
"""
    )
    fake_op.chmod(0o755)

    res = _run([str(path), "--", "my-cmd", "arg with spaces", "--flag"], env=env)
    assert res.returncode == 19
    assert res.stdout.splitlines() == ["run", f"--env-file={path}", "--", "my-cmd", "arg with spaces", "--flag"]
    assert res.stderr == ""


def test_op_substring_not_at_value_start_runs_as_plain(tmp_path: Path) -> None:
    value = "https://example.invalid/op://not-a-ref"
    path = _env_file(tmp_path, f"BF_WITH_ENV_TEST={value}\n", 0o600)
    env = _env_without_op(tmp_path) | {"PATH": f"{tmp_path / 'bin'}:{Path(sys.executable).parent}"}
    res = _run([str(path), "--", *PRINT_VAR], env=env)
    assert res.returncode == 0, res.stderr
    assert res.stdout == f"{value}\n"


def test_empty_env_file_runs_command_cleanly(tmp_path: Path) -> None:
    path = _env_file(tmp_path, "", 0o600)
    env = {k: v for k, v in os.environ.items() if k != "BF_WITH_ENV_TEST"}
    res = _run([str(path), "--", *PRINT_VAR], env=env)
    assert res.returncode == 0, res.stderr
    assert res.stdout == "<unset>\n"
    assert res.stderr == ""


def test_syntax_error_in_env_file_aborts_before_running_command(tmp_path: Path) -> None:
    path = _env_file(tmp_path, 'BF_WITH_ENV_TEST="unterminated\n', 0o600)
    marker = tmp_path / "should-not-run"
    res = _run([str(path), "--", "touch", str(marker)])
    assert res.returncode != 0
    assert not marker.exists()


def test_env_file_in_path_with_spaces_and_overrides_parent_env(tmp_path: Path) -> None:
    spaced = tmp_path / "dir with spaces"
    spaced.mkdir()
    path = spaced / "my vars.env"
    expected = "val-" + "with spaces"
    path.write_text(f'BF_WITH_ENV_TEST="{expected}"\n')
    path.chmod(0o600)

    env = os.environ.copy()
    env["BF_WITH_ENV_TEST"] = "parent-value"
    res = _run([str(path), "--", *PRINT_VAR], env=env)
    assert res.returncode == 0, res.stderr
    assert res.stdout == f"{expected}\n"
    assert res.stderr == ""
