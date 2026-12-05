"""Fase 3.4: every run writes a log from launch.sh; the log folder is recorded in the manifest."""

from __future__ import annotations

import json
import stat
import subprocess
from pathlib import Path
from unittest import mock

from launcher_fixtures import PE, fake_umu_run

from deckinstall import standalone
from deckinstall.i18n import tr
from deckinstall.manifest import MANIFEST_V2, decode_path


def _install(
    tmp_path: Path, name: str, runner_body: str = "exit 0\n",
) -> standalone.StandaloneGame:
    src = tmp_path / "Downloads" / name
    src.mkdir(parents=True)
    exe = src / "Game.exe"
    exe.write_bytes(PE)
    with (
        fake_umu_run(tmp_path, runner_body),
        mock.patch.object(standalone, "resolve_game_icon", return_value=None),
    ):
        return standalone.install_standalone_game(name, exe, src)


def test_windows_runs_are_logged_rotated_and_recorded(tmp_path: Path) -> None:
    game = _install(tmp_path, "Windows Game", 'echo "hello from $1"\necho oops >&2\nexit 3\n')
    script = game.launch_script.read_text(encoding="utf-8")
    assert "LOG_DIR=" in script and "exec " not in script.split("exec >", 1)[0]

    for _ in range(7):
        done = subprocess.run(["bash", str(game.launch_script)], capture_output=True, timeout=30)
        assert done.returncode == 3  # the game's exit code is passed through
    logs = standalone.game_run_logs(game)
    assert [p.name for p in logs] == ["run.log", "run.1.log", "run.2.log", "run.3.log", "run.4.log"]
    text = logs[0].read_text(encoding="utf-8")
    assert "== DeckInstall: starting Windows Game" in text
    assert "oops" in text and "exit code 3" in text

    data = json.loads((game.game_dir / MANIFEST_V2).read_text(encoding="utf-8"))
    assert data["logs"]["keep"] == standalone.LOG_KEEP
    assert decode_path(data["logs"]["dir"], None) == standalone.game_log_dir(game)
    assert standalone.game_log_dir(game).name == game.uid


def test_windows_launcher_logs_and_keeps_args(tmp_path: Path) -> None:
    game = _install(tmp_path, "Win Game")
    with fake_umu_run(tmp_path, "exit 0\n"):
        standalone.update_standalone_launch_options(game.game_dir, launch_options="%command% -dx11")
    script = game.launch_script.read_text(encoding="utf-8")
    assert subprocess.run(["bash", "-n", str(game.launch_script)]).returncode == 0
    run_lines = [line for line in script.splitlines() if "umu-run" in line and "|| rc=" in line]
    assert run_lines and all(not line.lstrip().startswith("exec ") for line in run_lines)
    assert all("-dx11" in line for line in run_lines)
    # The run log starts with the exact command and the environment umu-run gets.
    assert "== DeckInstall: command: " in script and "-dx11" in script.split("command: ", 1)[1].splitlines()[0]
    assert "export STEAM_COMPAT_LIBRARY_PATHS=" in script
    assert f"export PROTON_LOG_DIR={standalone.game_log_dir(game)}" in script
    assert "export PROTON_LOCAL_SHADER_CACHE=1" in script  # on by default
    off = _install(tmp_path, "Off Game")
    standalone.update_standalone_launch_options(off.game_dir, launch_options="PROTON_LOCAL_SHADER_CACHE=0 %command%")
    off_script = off.launch_script.read_text(encoding="utf-8")
    assert "export PROTON_LOCAL_SHADER_CACHE=0" in off_script and "PROTON_LOCAL_SHADER_CACHE=1" not in off_script
    assert "export UMU_RUNTIME_UPDATE=0" in script  # only once the weekly check stamp is fresh
    assert "systemd-inhibit --what=idle --mode=block --who=DeckInstall" in script
    assert script.rstrip().endswith('exit "$rc"')


def test_old_launcher_is_rewritten_once_and_foreign_one_kept(tmp_path: Path) -> None:
    game = _install(tmp_path, "Old Game")
    script = game.launch_script
    old = script.read_text(encoding="utf-8").replace(
        standalone._LAUNCHER_FORMAT_LINE, "# DeckInstall launcher format 7",
    )
    script.write_text(old, encoding="utf-8")
    assert standalone.refresh_launcher_if_outdated(game) is True
    assert "# DeckInstall launcher format 8" in script.read_text(encoding="utf-8")
    assert standalone.refresh_launcher_if_outdated(game) is False

    script.write_text("#!/bin/sh\nexec wine Game.exe\n", encoding="utf-8")  # the user's own launcher
    assert standalone.refresh_launcher_if_outdated(game) is False
    assert script.read_text(encoding="utf-8") == "#!/bin/sh\nexec wine Game.exe\n"


def test_format_8_launcher_with_public_mode_is_regenerated(tmp_path: Path) -> None:
    game = _install(tmp_path, "Public Launcher")
    script = game.launch_script
    script.chmod(0o755)
    assert "# DeckInstall launcher format 8" in script.read_text()

    assert standalone.refresh_launcher_if_outdated(game)
    assert stat.S_IMODE(script.stat().st_mode) == 0o700
    assert not standalone.refresh_launcher_if_outdated(game)


def test_format_8_launcher_without_log_permissions_is_regenerated(tmp_path: Path) -> None:
    game = _install(tmp_path, "Old Log Permissions")
    script = game.launch_script
    text = script.read_text().replace('  chmod 700 -- "$LOG_DIR"\n', "")
    script.write_text(text)
    script.chmod(0o700)

    assert standalone.refresh_launcher_if_outdated(game)
    assert 'chmod 700 -- "$LOG_DIR"' in script.read_text()
    assert not standalone.refresh_launcher_if_outdated(game)


def test_windows_launcher_makes_existing_logs_private_before_rotation(tmp_path: Path) -> None:
    game = _install(tmp_path, "Existing Logs")
    log_dir = standalone.game_log_dir(game)
    log_dir.mkdir(parents=True, exist_ok=True)
    log_dir.chmod(0o755)
    for name in ["run.log", "run.1.log", "run.old.log"]:
        path = log_dir / name
        path.write_text(name)
        path.chmod(0o644)

    subprocess.run(["bash", str(game.launch_script)], check=True, timeout=30)

    assert stat.S_IMODE(game.launch_script.stat().st_mode) == 0o700
    assert stat.S_IMODE(log_dir.stat().st_mode) == 0o700
    for name, previous in [("run.1.log", "run.log"), ("run.2.log", "run.1.log"), ("run.old.log", "run.old.log")]:
        path = log_dir / name
        assert path.read_text() == previous
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE((log_dir / "run.log").stat().st_mode) == 0o600


def test_windows_launcher_ignores_whitespace_only_dll_overrides(tmp_path: Path) -> None:
    game = _install(tmp_path, "Whitespace Overrides")
    standalone._write_launch_script(
        game.launch_script, game.exe_path, game.prefix_dir, game.proton_name, "   ", "",
        log_dir=standalone.game_log_dir(game),
    )
    script = game.launch_script.read_text()
    assert "WINEDLLOVERRIDES=" not in script


def test_windows_run_log_is_private_and_masks_launch_environment(tmp_path: Path) -> None:
    body = """[ "$MY_TOKEN" = 'a log secret' ] &&
[ "$PROTON_LOCAL_SHADER_CACHE" = 'custom-cache-value' ] &&
[ "$WINEDLLOVERRIDES" = 'special-dll=n' ] || exit 9
echo 'game received launch options'
"""
    game = _install(tmp_path, "Private Game", body)
    with fake_umu_run(tmp_path, body):
        standalone.update_standalone_launch_options(
            game.game_dir,
            launch_options="MY_TOKEN='a log secret' PROTON_LOCAL_SHADER_CACHE=custom-cache-value "
                           "WINEDLLOVERRIDES=special-dll=n %command% -dx11",
        )
    subprocess.run(
        ["bash", "-c", 'umask 000; exec bash "$1"', "bash", str(game.launch_script)], check=True, timeout=30,
    )
    log = standalone.game_log_dir(game) / "run.log"
    assert stat.S_IMODE(log.stat().st_mode) == 0o600
    text = log.read_text()
    command = next(line for line in text.splitlines() if line.startswith("== DeckInstall: command: "))
    for key in ["MY_TOKEN", "PROTON_LOCAL_SHADER_CACHE", "WINEDLLOVERRIDES"]:
        assignment = f"{key}={tr('launcher.env_defined')}"
        assert assignment in command
        assert f"   {assignment}" in text.splitlines()
    assert f"   WINEPREFIX={game.prefix_dir}" in text.splitlines()
    for secret in ["a log secret", "custom-cache-value", "special-dll=n"]:
        assert secret not in text
    assert "-dx11" in command and "game received launch options" in text
