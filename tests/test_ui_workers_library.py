"""Tests for deckinstall.ui_workers_library."""

from __future__ import annotations

from pathlib import Path
from unittest import mock

import vdf

from deckinstall import steam_vdf, ui_workers_library
from deckinstall.steam_paths import SteamPaths


def _steam_paths(tmp_path: Path) -> SteamPaths:
    root = tmp_path / "steam"
    user = root / "userdata" / "1"
    (user / "config").mkdir(parents=True)
    (root / "config").mkdir(parents=True)
    (root / "steamapps" / "compatdata").mkdir(parents=True)
    paths = SteamPaths(
        steam_root=root,
        user_id="1",
        userdata_dir=user,
        shortcuts_vdf=user / "config" / "shortcuts.vdf",
        grid_dir=user / "config" / "grid",
        config_vdf=root / "config" / "config.vdf",
        compatdata_dir=root / "steamapps" / "compatdata",
    )
    paths.shortcuts_vdf.write_bytes(vdf.binary_dumps({"shortcuts": {}}))
    return paths


def test_remove_shortcut_worker_restarts_before_done(tmp_path: Path) -> None:
    events: list[str] = []
    paths = _steam_paths(tmp_path)
    appid = steam_vdf.add_or_update_shortcut(paths, "RM", tmp_path / "rm.exe", tmp_path)
    sc = steam_vdf.load_shortcuts(paths.shortcuts_vdf)[0]
    worker = ui_workers_library.RemoveShortcutWorker(paths, sc)
    assert worker.restart_failed is False and worker.restart_if_was_running is True
    worker.done.connect(lambda ok: events.append(f"done:{ok}"))
    with (
        mock.patch.object(ui_workers_library, "is_steam_running", side_effect=[True, False]),
        mock.patch.object(ui_workers_library, "shutdown_steam", return_value=True),
        mock.patch.object(ui_workers_library, "start_steam", side_effect=lambda: (events.append("start"), False)[1]),
    ):
        worker.run()
    assert events == ["start", "done:True"]
    assert worker.restart_failed is True
    assert steam_vdf.load_shortcuts(paths.shortcuts_vdf) == []
    assert appid
