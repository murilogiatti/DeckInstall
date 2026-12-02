"""One game, one prefix: Steam's compatdata/<appid> is a link to the game's own prefix."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from unittest.mock import patch

import pytest

from deckinstall import save_sync, standalone, steam_vdf
from deckinstall.cleanup import find_cleanup_candidates
from deckinstall.manifest import MANIFEST_V2
from deckinstall.steam_paths import SteamPaths
from deckinstall.steam_vdf import migrate_compatdata_to_microsd, restore_compatdata_from_microsd

APPID = 3000000001


def _steam(root: Path) -> SteamPaths:
    userdata = root / "userdata" / "42"
    for d in (userdata / "config" / "grid", root / "config", root / "steamapps" / "compatdata"):
        d.mkdir(parents=True, exist_ok=True)
    return SteamPaths(
        steam_root=root,
        user_id="42",
        userdata_dir=userdata,
        shortcuts_vdf=userdata / "config" / "shortcuts.vdf",
        grid_dir=userdata / "config" / "grid",
        config_vdf=root / "config" / "config.vdf",
        compatdata_dir=root / "steamapps" / "compatdata",
    )


def _steam_prefix(compat: Path, save: str = "steam-save") -> None:
    """A compatdata folder as Steam's Proton creates it."""
    saves = compat / "pfx" / "drive_c" / "users" / "steamuser" / "Saved Games"
    saves.mkdir(parents=True)
    (saves / "slot1.sav").write_text(save, encoding="utf-8")
    (compat / "version").write_text("10.0-1\n", encoding="utf-8")


def test_missing_compatdata_becomes_link_with_umu_pfx(tmp_path: Path) -> None:
    prefix = tmp_path / "Prefixes" / "uid"
    compat = tmp_path / "compatdata" / str(APPID)
    assert standalone.link_compatdata_to_prefix(compat, prefix) is None
    assert compat.is_symlink() and compat.resolve() == prefix.resolve()
    assert os.readlink(prefix / "pfx") == "."
    # Proton opens <compatdata>/pfx: it must land on the game prefix itself.
    assert (compat / "pfx").resolve() == prefix.resolve()
    assert standalone.link_compatdata_to_prefix(compat, prefix) is None  # idempotent


def test_steam_prefix_is_adopted_when_game_prefix_is_empty(tmp_path: Path) -> None:
    prefix = tmp_path / "Prefixes" / "uid"
    prefix.mkdir(parents=True)
    compat = tmp_path / "compatdata" / str(APPID)
    _steam_prefix(compat)

    assert standalone.link_compatdata_to_prefix(compat, prefix) is None

    assert (prefix / "drive_c" / "users" / "steamuser" / "Saved Games" / "slot1.sav").read_text() == "steam-save"
    assert (prefix / "version").is_file()
    assert compat.is_symlink()
    assert (compat / "pfx" / "drive_c").is_dir()


def test_both_prefixes_with_data_keep_steam_one_as_backup(tmp_path: Path) -> None:
    prefix = tmp_path / "Prefixes" / "uid"
    (prefix / "drive_c").mkdir(parents=True)
    (prefix / "drive_c" / "game.sav").write_text("game-save", encoding="utf-8")
    compat = tmp_path / "compatdata" / str(APPID)
    _steam_prefix(compat)

    backup = standalone.link_compatdata_to_prefix(compat, prefix)

    assert backup == compat.with_name(f"{APPID}.deckinstall.bak")
    assert (backup / "pfx" / "drive_c" / "users" / "steamuser" / "Saved Games" / "slot1.sav").read_text() == "steam-save"
    assert (prefix / "drive_c" / "game.sav").read_text() == "game-save"
    assert compat.is_symlink()


def test_link_to_another_prefix_is_refused(tmp_path: Path) -> None:
    other = tmp_path / "microsd" / "compatdata" / str(APPID)
    _steam_prefix(other)
    compat = tmp_path / "compatdata" / str(APPID)
    compat.parent.mkdir(parents=True)
    compat.symlink_to(other)
    with pytest.raises(RuntimeError):
        standalone.link_compatdata_to_prefix(compat, tmp_path / "Prefixes" / "uid")
    assert compat.resolve() == other.resolve()


def test_import_links_records_and_uninstall_unlinks(tmp_path: Path) -> None:
    paths = _steam(tmp_path / "Steam")
    src = tmp_path / "Downloads" / "Indie"
    src.mkdir(parents=True)
    (src / "game.exe").write_bytes(b"MZ")
    with (
        mock.patch.object(standalone, "APPLICATIONS_DIR", tmp_path / "applications"),
        mock.patch.object(standalone, "resolve_game_icon", return_value=None),
    ):
        game = standalone.install_standalone_game("Indie", src / "game.exe", src, proton_name="GE-Proton11-1")
        with (
            mock.patch.object(standalone, "add_or_update_shortcut", return_value=APPID),
            mock.patch.object(standalone, "set_shortcut_proton"),
            mock.patch.object(standalone, "sync_prefix_symlinks"),
        ):
            assert standalone.import_standalone_to_steam(paths, game) == APPID

        compat = paths.compatdata_dir / str(APPID)
        assert compat.is_symlink() and compat.resolve() == game.prefix_dir.resolve()
        data = json.loads((game.game_dir / MANIFEST_V2).read_text(encoding="utf-8"))
        steam = data["created"]["steam"]
        assert steam["shortcut_appid"] == APPID
        assert steam["user_id"] == "42"
        assert steam["compat_tool"] == "GE-Proton11-1"
        loaded = standalone._load_manifest(game.game_dir / MANIFEST_V2)
        assert loaded is not None

        # The linked compatdata is never offered as an orphan, even without a shortcut.
        found = {c.path for c in find_cleanup_candidates(paths, extra_external_roots=[], home_dir=tmp_path / "home")}
        assert compat not in found

        standalone.remove_standalone_game(loaded, delete_files=True)
    assert not compat.is_symlink() and not compat.exists()
    assert not game.prefix_dir.exists()


def test_v1_game_keeps_copy_behavior(tmp_path: Path) -> None:
    paths = _steam(tmp_path / "Steam")
    game_dir = tmp_path / "Games" / "Old"
    game_dir.mkdir(parents=True)
    (game_dir / "game.exe").write_bytes(b"MZ")
    prefix = tmp_path / "Games" / ".prefixes" / "Old"
    (prefix / "drive_c").mkdir(parents=True)
    game = standalone.StandaloneGame(
        name="Old",
        game_dir=game_dir,
        exe_path=game_dir / "game.exe",
        prefix_dir=prefix,
        proton_name="",
        steam_appid=None,
        winedlloverrides="",
        launch_options="",
        launch_script=game_dir / "launch.sh",
        desktop_file=tmp_path / "x.desktop",
    )
    with (
        mock.patch.object(standalone, "resolve_game_icon", return_value=None),
        mock.patch.object(standalone, "add_or_update_shortcut", return_value=APPID),
        mock.patch.object(standalone, "set_shortcut_proton"),
        mock.patch.object(standalone, "sync_prefix_symlinks"),
    ):
        standalone.import_standalone_to_steam(paths, game)
    compat = paths.compatdata_dir / str(APPID)
    assert not compat.is_symlink()
    assert (compat / "pfx" / "drive_c").is_dir()
    assert (prefix / "drive_c").is_dir()


def test_restore_and_sync_work_with_pfx_dot_and_compatdata_symlink(tmp_path: Path) -> None:
    paths = _steam(tmp_path)
    prefix = tmp_path / "DeckInstall" / "Prefixes" / "uid123"
    save_file = prefix / "drive_c" / "users" / "steamuser" / "Documents" / "save.dat"
    save_file.parent.mkdir(parents=True)
    save_file.write_bytes(b"BEFORE")
    compat = paths.compatdata_dir / "3100000001"
    standalone.link_compatdata_to_prefix(compat, prefix)
    assert (prefix / "pfx").is_symlink() and compat.is_symlink()

    # an old all-saves zip is checked through symlinked compatdata and pfx -> .
    entry = steam_vdf.ShortcutEntry("0", 3100000001, "MyGame", '"/g/a.exe"', '"/g"', "", "")
    zpath = tmp_path / "saves-old.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("3100000001/users/steamuser/Documents/save.dat", b"BEFORE")
    with mock.patch("deckinstall.steam_vdf.load_shortcuts", return_value=[entry]):
        assert steam_vdf.save_backup_matches_installed_games(paths, zpath)
        save_file.write_bytes(b"CHANGED")
        assert not steam_vdf.save_backup_matches_installed_games(paths, zpath)

    # save_sync push/pull and snapshot restore on compatdata symlink with pfx -> .
    sync_root = tmp_path / "sync"
    save_file.write_bytes(b"SYNCED")
    save_sync.push_game_saves("MyGame", compat, sync_root)
    save_file.write_bytes(b"LOCAL_OLD")
    pulled, snap = save_sync.pull_game_saves(
        "MyGame", compat, sync_root, snapshots_root=tmp_path / "snaps"
    )
    assert pulled == 1 and snap is not None
    assert save_file.read_bytes() == b"SYNCED"
    restored, safety = save_sync.restore_snapshot_safely(snap, compat, "MyGame", dest_root=tmp_path / "snaps")
    assert restored == 1 and safety is not None
    assert save_file.read_bytes() == b"LOCAL_OLD"


def _make_steam_paths_nf(tmp_path: Path) -> SteamPaths:
    steam_root = tmp_path / "Steam"
    userdata = steam_root / "userdata" / "123456"
    (userdata / "config").mkdir(parents=True, exist_ok=True)
    (steam_root / "config").mkdir(parents=True, exist_ok=True)
    (steam_root / "steamapps" / "compatdata").mkdir(parents=True, exist_ok=True)
    return SteamPaths(
        steam_root=steam_root,
        user_id="123456",
        userdata_dir=userdata,
        shortcuts_vdf=userdata / "config" / "shortcuts.vdf",
        grid_dir=userdata / "config" / "grid",
        config_vdf=steam_root / "config" / "config.vdf",
        compatdata_dir=steam_root / "steamapps" / "compatdata",
    )


class TestCompatdataLinkNewFeatures(unittest.TestCase):
    # 7. migrate_compatdata_to_microsd & restore_compatdata_from_microsd
    def test_migrate_and_restore_compatdata_microsd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            paths = _make_steam_paths_nf(tmp_path)
            appid = 777888
            src_compat = paths.compatdata_dir / str(appid)
            save_file = src_compat / "pfx" / "drive_c" / "users" / "steamuser" / "save.dat"
            save_file.parent.mkdir(parents=True)
            save_file.write_bytes(b"compat-save-data")

            microsd_compat = tmp_path / "microsd" / "compatdata"
            microsd_compat.mkdir(parents=True)

            with patch("deckinstall.steam_vdf._is_path_on_mounted_volume", return_value=True):
                migrated = migrate_compatdata_to_microsd(
                    paths, appid, microsd_compat, verify_mounted=True
                )

            self.assertEqual(migrated, microsd_compat / str(appid))
            self.assertTrue(src_compat.is_symlink())
            self.assertEqual(src_compat.resolve(), migrated.resolve())
            self.assertEqual(
                (migrated / "pfx" / "drive_c" / "users" / "steamuser" / "save.dat").read_bytes(),
                b"compat-save-data",
            )

            restored = restore_compatdata_from_microsd(paths, appid, remove_microsd_copy=True)
            self.assertEqual(restored, src_compat)
            self.assertFalse(src_compat.is_symlink())
            self.assertTrue(src_compat.is_dir())
            self.assertFalse(migrated.exists())
            self.assertEqual(
                (src_compat / "pfx" / "drive_c" / "users" / "steamuser" / "save.dat").read_bytes(),
                b"compat-save-data",
            )


def _make_steam_paths_pc(root: Path, user_id: str = "12345") -> SteamPaths:
    userdata = root / "userdata" / user_id
    cfg = root / "config"
    (userdata / "config" / "grid").mkdir(parents=True, exist_ok=True)
    cfg.mkdir(parents=True, exist_ok=True)
    (root / "steamapps" / "compatdata").mkdir(parents=True, exist_ok=True)
    (cfg / "loginusers.vdf").write_text('"users" {}\n', encoding="utf-8")
    shortcuts = userdata / "config" / "shortcuts.vdf"
    if not shortcuts.exists():
        import vdf

        shortcuts.write_bytes(vdf.binary_dumps({"shortcuts": {}}))
    config_vdf = cfg / "config.vdf"
    if not config_vdf.exists():
        config_vdf.write_text('"InstallConfigStore"\n{\n}\n', encoding="utf-8")
    localconfig = userdata / "config" / "localconfig.vdf"
    if not localconfig.exists():
        localconfig.write_text('"UserLocalConfigStore"\n{\n}\n', encoding="utf-8")
    return SteamPaths(
        steam_root=root,
        user_id=user_id,
        userdata_dir=userdata,
        shortcuts_vdf=shortcuts,
        grid_dir=userdata / "config" / "grid",
        config_vdf=config_vdf,
        compatdata_dir=root / "steamapps" / "compatdata",
    )


def test_microsd_compatdata_rejects_non_unix_fs_and_keeps_existing_dst(tmp_path: Path) -> None:
    paths = _make_steam_paths_pc(tmp_path / "steam")
    ext_mnt = tmp_path / "mnt" / "sd_ext4"
    exfat_mnt = tmp_path / "mnt" / "sd_exfat"
    ext_mnt.mkdir(parents=True)
    exfat_mnt.mkdir(parents=True)

    with (
        mock.patch.object(steam_vdf, "read_library_paths", return_value=[]),
        mock.patch.object(steam_vdf, "fs_type_of", side_effect=lambda p: "exfat" if "exfat" in str(p) else "ext4"),
        mock.patch.object(steam_vdf, "_is_path_on_mounted_volume", return_value=True),
    ):
        targets = steam_vdf.list_microsd_compatdata_targets(media_root=ext_mnt.parent, steam_root=paths.steam_root)
    assert len(targets) == 1 and "sd_ext4" in str(targets[0])

    appid = 998877
    src_compat = paths.compatdata_dir / str(appid)
    (src_compat / "drive_c").mkdir(parents=True)

    with mock.patch.object(steam_vdf, "fs_type_of", return_value="exfat"):
        with pytest.raises(ValueError, match="exfat"):
            steam_vdf.migrate_compatdata_to_microsd(
                paths, appid, exfat_mnt / "DeckInstall" / "compatdata", verify_mounted=False
            )

    existing_dst = ext_mnt / "DeckInstall" / "compatdata" / str(appid)
    (existing_dst / "keep").mkdir(parents=True)
    (existing_dst / "keep" / "important.sav").write_text("keep", encoding="utf-8")
    with mock.patch.object(steam_vdf, "fs_type_of", return_value="ext4"):
        with pytest.raises(FileExistsError):
            steam_vdf.migrate_compatdata_to_microsd(
                paths, appid, ext_mnt / "DeckInstall" / "compatdata", verify_mounted=False
            )
    assert (existing_dst / "keep" / "important.sav").read_text(encoding="utf-8") == "keep"
