"""Regression tests for complete pre-sync backups and verified prefix migration."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from deckinstall import save_sync, sdcard_compat
from deckinstall.steam_paths import SteamPaths


def _steam_paths(root: Path) -> SteamPaths:
    steam = root / "Steam"
    user = steam / "userdata" / "123"
    compat = steam / "steamapps" / "compatdata"
    compat.mkdir(parents=True)
    return SteamPaths(
        steam, "123", user, user / "config" / "shortcuts.vdf", user / "config" / "grid",
        steam / "config" / "config.vdf", compat,
    )


class SaveIntegrityTests(unittest.TestCase):
    def test_snapshot_restore_rejects_symlinked_prefix_components(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "snapshot.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("snap/users/steamuser/Documents/save.dat", b"save")
            outside = root / "outside"
            outside.mkdir()
            for component in ("drive_c", "pfx"):
                with self.subTest(component=component):
                    prefix = root / component
                    prefix.mkdir()
                    (prefix / component).symlink_to(outside, target_is_directory=True)
                    with self.assertRaisesRegex(OSError, "Unsafe target drive_c"):
                        save_sync._restore_saves_archive(archive, prefix, None)
                    self.assertEqual(list(outside.iterdir()), [])

    def test_migration_rejects_nested_destination_before_copying(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = _steam_paths(Path(tmp))
            source = paths.compatdata_dir / "42"
            (source / "pfx" / "drive_c").mkdir(parents=True)
            with self.assertRaisesRegex(ValueError, "inside the source"):
                sdcard_compat.migrate_compatdata_to_microsd(paths, 42, source / "nested", verify_mounted=False)
            self.assertFalse((source / "nested").exists())
            self.assertFalse(source.is_symlink())

    def test_restore_rejects_unrelated_symlink_target_without_deleting_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = _steam_paths(root)
            unrelated = root / "Documents"
            (unrelated / "drive_c").mkdir(parents=True)
            marker = unrelated / "important.txt"
            marker.write_bytes(b"keep-me")
            link = paths.compatdata_dir / "42"
            link.symlink_to(unrelated)
            with self.assertRaisesRegex(ValueError, "not a migrated game prefix"):
                sdcard_compat.restore_compatdata_from_microsd(paths, 42)
            self.assertTrue(link.is_symlink())
            self.assertEqual(marker.read_bytes(), b"keep-me")

    def test_migration_and_restore_verify_bytes_before_removing_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = _steam_paths(root)
            source = paths.compatdata_dir / "42"
            save_rel = Path("pfx/drive_c/users/steamuser/save.dat")
            save = source / save_rel
            save.parent.mkdir(parents=True)
            save.write_bytes(b"good")
            (source / "pfx" / "drive_c" / "link").symlink_to("users/steamuser/save.dat")
            copytree = shutil.copytree

            def corrupt_copy(src, dst, *args, **kwargs):
                result = copytree(src, dst, *args, **kwargs)
                if Path(src) in (source, target_root / "42"):
                    (Path(dst) / save_rel).write_bytes(b"evil")
                return result

            target_root = root / "microsd" / "compatdata"
            with mock.patch.object(sdcard_compat.shutil, "copytree", side_effect=corrupt_copy):
                with self.assertRaisesRegex(RuntimeError, "verification failed"):
                    sdcard_compat.migrate_compatdata_to_microsd(paths, 42, target_root, verify_mounted=False)
            self.assertEqual(save.read_bytes(), b"good")
            self.assertFalse(source.is_symlink())
            self.assertFalse((target_root / "42").exists())

            target = sdcard_compat.migrate_compatdata_to_microsd(paths, 42, target_root, verify_mounted=False)
            self.assertTrue(source.is_symlink())
            with mock.patch.object(sdcard_compat.shutil, "copytree", side_effect=corrupt_copy):
                with self.assertRaisesRegex(RuntimeError, "verification failed"):
                    sdcard_compat.restore_compatdata_from_microsd(paths, 42)
            self.assertTrue(source.is_symlink())
            self.assertEqual((target / save_rel).read_bytes(), b"good")
            sdcard_compat.restore_compatdata_from_microsd(paths, 42)
            self.assertFalse(source.is_symlink())
            self.assertEqual(save.read_bytes(), b"good")
            self.assertTrue((source / "pfx" / "drive_c" / "link").is_symlink())
            self.assertFalse(target.exists())

    def test_prune_all_snapshots_skips_old_root_protected_and_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            saves_dir = root / "saves"
            legacy_dir = root / "Backups" / "DeckInstall"
            cur_game = saves_dir / "snapshots" / "game"
            leg_game = legacy_dir / "snapshots" / "game"
            cur_game.mkdir(parents=True)
            leg_game.mkdir(parents=True)

            # The backup folder has a snapshot of its own.
            files = [
                (leg_game / "20261116-100001-install.zip", 100),
                (cur_game / "20261117-100004-migration.zip", 400),
                (cur_game / "20261122-100005-remove-game.zip", 500),
            ]
            for path, ts in files:
                path.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
                os.utime(path, (ts, ts))

            # Protected snapshot and symlinked target must never be deleted
            protected = cur_game / "20261115-090000-pre-restore.zip"
            protected.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
            os.utime(protected, (50, 50))
            outside = root / "outside.zip"
            outside.write_bytes(b"keep-me")
            symlink_zip = cur_game / "20261114-080000-symlink.zip"
            symlink_zip.symlink_to(outside)

            with mock.patch.object(Path, "home", return_value=root):
                removed = save_sync.prune_all_snapshots(1, saves_dir=saves_dir)
                listed = save_sync.list_save_archives(saves_dir=saves_dir)
            self.assertNotIn(files[0][0], {entry.path for entry in listed})
            self.assertEqual(removed, 1)
            self.assertTrue(files[0][0].exists())
            self.assertFalse(files[1][0].exists())
            self.assertTrue(files[2][0].exists())
            self.assertTrue(protected.exists())
            self.assertTrue(symlink_zip.is_symlink())
            self.assertTrue(outside.exists())


if __name__ == "__main__":
    unittest.main()
