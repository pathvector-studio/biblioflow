"""CLI version reporting: ``python -m app.cli version`` and ``--version`` (no infrastructure)."""

import subprocess
import sys
from pathlib import Path

from typer.testing import CliRunner

import app
from app import cli
from app.core import config
from app.db import session as db_session

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent


def test_cli_version_command_and_flag_match_single_source_of_truth(monkeypatch):
    def _forbidden(*args, **kwargs):
        raise AssertionError("version check must not load settings or touch the database")

    monkeypatch.setattr(config, "get_settings", _forbidden)
    monkeypatch.setattr(db_session, "get_sessionmaker", _forbidden)

    expected = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert app.__version__ == expected

    runner = CliRunner()
    for argv in (["version"], ["--version"]):
        res = runner.invoke(cli.cli, argv)
        assert res.exit_code == 0, (argv, res.output)
        assert res.output == f"{expected}\n"


def test_cli_version_reads_app_version_dynamically(monkeypatch):
    monkeypatch.setattr(app, "__version__", "9.8.7")
    runner = CliRunner()
    for argv in (["version"], ["--version"]):
        res = runner.invoke(cli.cli, argv)
        assert res.exit_code == 0, (argv, res.output)
        assert res.output == "9.8.7\n"


def test_cli_version_subprocess_needs_no_env_and_leaks_nothing():
    """Works inside a container without DB/Valkey/JWT env vars and prints only the version line."""
    for argv in (["version"], ["--version"]):
        proc = subprocess.run(
            [sys.executable, "-m", "app.cli", *argv],
            cwd=BACKEND_DIR,
            env={"PATH": ""},
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, (argv, proc.stdout, proc.stderr)
        assert proc.stdout == f"{app.__version__}\n"
        assert proc.stderr == ""
