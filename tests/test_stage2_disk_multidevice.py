"""Regression tests for Stage 2a/2b: disk durability and multi-device microSD compatibility."""
from __future__ import annotations

import errno
import json
import os
from pathlib import Path
from unittest import mock

import pytest

from deckinstall import (
    fsutil,
    library,
    manifest,
    relocate,
    save_sync,
    save_sync_repo,
    standalone,
    system_changes,
)


def test_move_dir_safely_preserves_src_if_syncfs_fails(tmp_path: Path) -> None:
    src = tmp_path / "src_game"
    dst = tmp_path / "dst_game"
    src.mkdir()
    (src / "data.bin").write_bytes(b"precious")

    def fake_rename(_s: Path, _d: Path) -> None:
        raise OSError(errno.EXDEV, "Cross-device link")

    with (
        mock.patch("os.rename", side_effect=fake_rename),
        mock.patch.object(fsutil, "sync_filesystem", side_effect=OSError(errno.EIO, "I/O error")),
    ):
        with pytest.raises(OSError, match="I/O error"):
            fsutil.move_dir_safely(src, dst)

    # Both copies survive when flush fails: zero data loss
    assert (src / "data.bin").read_bytes() == b"precious"
    assert (dst / "data.bin").read_bytes() == b"precious"


def test_relocate_journal_kept_when_target_disk_unmounted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    old_dir = tmp_path / "internal" / "Games" / "G"
    old_dir.mkdir(parents=True)
    unmounted_target = tmp_path / "unmounted_sd" / "DeckInstall"
    new_dir = unmounted_target / "Games" / "G"

    jdir = tmp_path / "state" / "DeckInstall" / "relocations"
    jdir.mkdir(parents=True)
    jfile = jdir / "g1.json"
    jfile.write_text(json.dumps({
        "name": "G",
        "uid": "g1",
        "step": "game",
        "target_root": str(unmounted_target),
        "old_dir": str(old_dir),
        "new_dir": str(new_dir),
    }))

    moves = relocate.interrupted_moves()
    assert len(moves) == 1
    assert jfile.exists()


def test_manifest_future_schema_readable_and_protected_from_downgrade(tmp_path: Path) -> None:
    gdir = tmp_path / "Games" / "FutureGame"
    gdir.mkdir(parents=True)
    (gdir / "game.exe").write_bytes(b"MZ")
    mpath = gdir / manifest.MANIFEST_V2
    mpath.write_text(json.dumps({
        "schema": 3,
        "id": "fut-1",
        "name": "Future Game",
        "game": {"dir": "Games/FutureGame", "exe": "game.exe"},
        "prefix": {"path": "Prefixes/FutureGame", "location": "library"},
        "runtime": {"proton": {"mode": "default", "name": ""}},
        "created": {"desktop_files": ["a.desktop", "b.desktop"]},
        "future_feature": {"enabled": True},
    }))

    fields = manifest.read_manifest_fields(mpath)
    assert fields is not None
    assert fields["schema"] == 3
    assert fields["meta"]["read_only_future"] is True
    assert fields["meta"]["_extra_top"] == {"future_feature": {"enabled": True}}

    # Writing back must be refused so older DeckInstall never downgrades schema 3 -> 2
    with pytest.raises(ValueError, match="newer schema 3"):
        manifest.write_manifest_v2(fields, tmp_path)


def test_system_changes_preserves_corrupt_ledger_backup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    ledger = system_changes.ledger_path()
    ledger.parent.mkdir(parents=True)
    ledger.write_text("{corrupt json", encoding="utf-8")

    system_changes.record_change("system_package", "7zip", "sudo apt remove 7zip", needs_root=True)
    backups = list(ledger.parent.glob("system-changes.json.corrupt.*.bak"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{corrupt json"


def test_sync_base_is_device_scoped_on_shared_microsd(tmp_path: Path) -> None:
    pfx = tmp_path / "sd" / "Prefixes" / "Game1"
    pfx.mkdir(parents=True)
    sync_root = tmp_path / "sync"
    sync_root.mkdir()
    save_sync_repo.open_sync_root(sync_root, initialize=True)
    assert save_sync_repo.sync_root_id(sync_root) != ""

    with mock.patch.object(save_sync, "_device_scope_id", return_value="device-deck"):
        save_sync._record_sync_base(pfx, sync_root, "Game1", "aaa", rev_id="rev-a")
        assert save_sync._read_sync_base_rev(pfx, sync_root, "Game1") == "rev-a"

    # A second device mounting the exact same ext4 microSD prefix must NOT inherit Device A's base
    with mock.patch.object(save_sync, "_device_scope_id", return_value="device-machine"):
        assert save_sync._read_sync_base_rev(pfx, sync_root, "Game1") == ""
        assert save_sync._read_sync_base_pair(pfx, sync_root, "Game1") == ("", "")


def test_sync_link_survives_microsd_remount_at_new_mountpoint(tmp_path: Path) -> None:
    pfx = tmp_path / "pfx"
    pfx.mkdir()
    sync_root = tmp_path / "sync"
    sync_root.mkdir()
    save_sync_repo.open_sync_root(sync_root, initialize=True)

    mount_a_game = tmp_path / "mount_a" / "DeckInstall" / "Games" / "MyGame"
    mount_b_game = tmp_path / "mount_b" / "DeckInstall" / "Games" / "MyGame"
    for gdir in (mount_a_game, mount_b_game):
        gdir.mkdir(parents=True)
        (gdir / "game.exe").write_bytes(b"MZ")
        (gdir / manifest.MANIFEST_V2).write_text(json.dumps({
            "schema": 2,
            "id": "uid-portable-1",
            "name": "MyGame",
            "game": {"dir": "Games/MyGame", "exe": "game.exe"},
            "prefix": {"path": "Prefixes/MyGame"},
        }))
    save_sync._record_sync_link(pfx, sync_root, mount_a_game, "MyGame", "MyGame", "sid-123")

    slug, sid = save_sync._read_sync_link(pfx, sync_root, mount_b_game, "MyGame")
    assert (slug, sid) == ("MyGame", "sid-123")


def test_refresh_launcher_ignores_valid_subfolder_exe_and_rewrites_stale(tmp_path: Path) -> None:
    gdir = tmp_path / "new_mount" / "Games" / "G"
    sub = gdir / "Binaries" / "Win64"
    pdir = tmp_path / "new_mount" / "Prefixes" / "G"
    sub.mkdir(parents=True)
    pdir.mkdir(parents=True)
    exe = sub / "game.exe"
    exe.write_bytes(b"MZ")
    script = gdir / "launch.sh"
    # Valid launcher for subfolder exe must NOT be treated as stale
    script.write_text(
        f"#!/usr/bin/env bash\n{standalone.LAUNCHER_MARKER}\n{standalone._LAUNCHER_FORMAT_LINE}\n"
        f"cd {sub}\nexport WINEPREFIX={pdir}\n",
        encoding="utf-8",
    )
    os.chmod(script, 0o755)
    game = standalone.StandaloneGame(
        name="G",
        game_dir=gdir,
        exe_path=exe,
        prefix_dir=pdir,
        proton_name="UMU-Proton-11.0-2e",
        steam_appid=None,
        winedlloverrides="",
        launch_options="",
        launch_script=script,
        desktop_file=None,
        uid="g1",
    )
    assert standalone.refresh_launcher_if_outdated(game) is False

    # Stale mountpoint path MUST trigger rewrite
    script.write_text(
        f"#!/usr/bin/env bash\n{standalone.LAUNCHER_MARKER}\n{standalone._LAUNCHER_FORMAT_LINE}\n"
        "cd /run/media/deck/OLD/Games/G/Binaries/Win64\nexport WINEPREFIX=/run/media/deck/OLD/Prefixes/G\n",
        encoding="utf-8",
    )
    with mock.patch.object(standalone, "_write_game_launcher") as m_write, mock.patch.object(
        standalone, "_write_manifest"
    ):
        assert standalone.refresh_launcher_if_outdated(game) is True
        m_write.assert_called_once()


def test_sync_base_honors_n_minus_1_legacy_update(tmp_path: Path) -> None:
    pfx = tmp_path / "pfx"
    pfx.mkdir()
    sync_root = tmp_path / "sync"
    sync_root.mkdir()
    save_sync_repo.open_sync_root(sync_root, initialize=True)

    save_sync._record_sync_base(pfx, sync_root, "G", "digest-a", rev_id="rev-a")
    assert save_sync._read_sync_base_rev(pfx, sync_root, "G") == "rev-a"

    # Simulate v0.42.1 (N-1) updating only the legacy key to rev-b
    state_path = pfx / save_sync._SYNC_BASE_FILE
    data = json.loads(state_path.read_text(encoding="utf-8"))
    data[save_sync._sync_base_key(sync_root, "G")] = {"remote": "digest-b", "local": "digest-b", "rev": "rev-b"}
    state_path.write_text(json.dumps(data), encoding="utf-8")

    # N must see rev-b instead of stale rev-a
    assert save_sync._read_sync_base_rev(pfx, sync_root, "G") == "rev-b"


def test_library_record_game_preserves_extra_entry_fields(tmp_path: Path) -> None:
    lib_root = tmp_path / "DeckInstall"
    gdir = lib_root / "Games" / "G"
    gdir.mkdir(parents=True)
    (lib_root / library.LIBRARY_FILE).write_text(json.dumps({
        "schema": 1,
        "id": "lib-x",
        "games": [{"id": "g1", "name": "Old", "dir": "Games/G", "custom_tag": "keep-me"}],
    }))
    library.record_game(lib_root, "g1", "New Name", gdir)
    saved = library.read_library_file(lib_root)
    assert saved is not None
    assert saved["games"][0]["custom_tag"] == "keep-me"
    assert saved["games"][0]["name"] == "New Name"
