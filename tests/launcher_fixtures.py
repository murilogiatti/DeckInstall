"""Minimal Windows executable and fake umu-run for tests that execute launch.sh."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

PE = b"MZ" + b"\x00" * 58 + (64).to_bytes(4, "little") + b"PE\x00\x00"


@contextmanager
def fake_umu_run(directory: Path, body: str) -> Iterator[None]:
    runner = directory / "umu-run"
    runner.write_text(
        '#!/bin/sh\ncase "$1" in *.exe) [ -f "$1" ] || exit 125;; *) exit 125;; esac\n' + body,
        encoding="utf-8",
    )
    runner.chmod(0o755)
    with mock.patch.dict(os.environ, {"PATH": f"{directory}{os.pathsep}{os.environ.get('PATH', os.defpath)}"}):
        yield
