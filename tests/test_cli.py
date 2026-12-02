"""Tests for deckinstall.cli."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def test_cli_version_does_not_import_pyside6() -> None:
    code = (
        "import sys\n"
        "from deckinstall import cli\n"
        "try:\n"
        "    cli.run(['--version'])\n"
        "except SystemExit as e:\n"
        "    assert e.code == 0\n"
        "assert 'PySide6' not in sys.modules, 'PySide6 should not be imported for --version'\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent / "src")
    proc = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr + proc.stdout
