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


def run_plan_text(game) -> str:  # type: ignore[no-untyped-def]
    """What `deckinstall run` would start for this game, read back from its manifest on disk,
    as `export KEY=value` lines plus the command (the old launch.sh spelled it the same way)."""
    import shlex

    from deckinstall import game_runner, standalone
    from deckinstall.manifest import find_manifest

    manifest = find_manifest(game.game_dir)
    assert manifest is not None
    fresh = standalone._load_manifest(manifest)
    assert fresh is not None
    cmd, env, _header = game_runner.build_run_plan(fresh, base_env={})
    lines = [f"export {key}={shlex.quote(value)}" for key, value in sorted(env.items())]
    return "\n".join([*lines, shlex.join(cmd)])
