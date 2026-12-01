"""Security tests for save_sync restore: game/ save-root confinement and blocked code suffixes."""

from __future__ import annotations

import json
import os
import sys
import zipfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SRC = Path(__file__).resolve().parent.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import pytest  # noqa: E402

from deckinstall import save_sync  # noqa: E402
from deckinstall import save_sync_repo as repo  # noqa: E402
from deckinstall.steam_vdf import restore_entry_blocked  # noqa: E402


def _publish_crafted_revision(
    sync_root: Path,
    game_name: str,
    entries: dict[str, bytes],
    *,
    steam_appid: int | None = None,
) -> Path:
    repo.open_sync_root(sync_root, initialize=True)
    slug = save_sync._game_slug_hashed(game_name)
    game_sync_dir = sync_root / slug
    game_sync_dir.mkdir(parents=True, exist_ok=True)
    tmp_zip = repo.staging_file(game_sync_dir)
    with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, data in entries.items():
            zf.writestr(f"save/{arcname}", data)
        digest, count, total = repo.save_entries_digest(zf)
        rev_id = repo.new_rev_id()
        zf.writestr(
            repo.REV_MANIFEST,
            repo.revision_manifest(rev_id, (), repo.new_rev_id(), digest, count, total, game_name, steam_appid),
        )
    return repo.publish_revision(game_sync_dir, tmp_zip, rev_id)


def test_game_section_inside_known_save_root_restores(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps({"MyGame": {"steam": {"id": 101}, "files": {"<base>/saves": {}}}}),
        encoding="utf-8",
    )
    sync_root = tmp_path / "sync"
    snaps = tmp_path / "snaps"
    pfx = tmp_path / "pfx"
    (pfx / "drive_c" / "users" / "steamuser").mkdir(parents=True)
    game_dir = tmp_path / "game"
    game_dir.mkdir()

    _publish_crafted_revision(
        sync_root,
        "MyGame",
        {"game/saves/slot1.sl2": b"SL2DATA"},
        steam_appid=101,
    )

    with mock.patch.object(save_sync, "DEFAULT_LUDUSAVI_MANIFEST_PATH", manifest):
        restored, _ = save_sync.pull_game_saves(
            "MyGame", pfx, sync_root, snapshots_root=snaps, game_dir=game_dir, steam_appid=101,
        )

    assert restored == 1
    assert (game_dir / "saves" / "slot1.sl2").read_bytes() == b"SL2DATA"


@pytest.mark.parametrize(
    "bad_entry",
    [
        "game/renpy/main.py",
        "game/resources/app.asar",
    ],
)
def test_game_section_outside_save_root_rejects_entire_revision_without_writes(
    tmp_path: Path, bad_entry: str,
) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps({"MyGame": {"steam": {"id": 101}, "files": {"<base>/saves": {}}}}),
        encoding="utf-8",
    )
    sync_root = tmp_path / "sync"
    snaps = tmp_path / "snaps"
    pfx = tmp_path / "pfx"
    game_dir = tmp_path / "game"
    game_dir.mkdir()

    _publish_crafted_revision(
        sync_root,
        "MyGame",
        {
            "users/steamuser/Documents/valid.sav": b"VALID",
            "game/saves/slot1.sav": b"SLOT1",
            bad_entry: b"EVIL",
        },
        steam_appid=101,
    )

    with (
        mock.patch.object(save_sync, "DEFAULT_LUDUSAVI_MANIFEST_PATH", manifest),
        pytest.raises(RuntimeError, match="outside known save roots"),
    ):
        save_sync.pull_game_saves(
            "MyGame", pfx, sync_root, snapshots_root=snaps, game_dir=game_dir, steam_appid=101,
        )

    assert not pfx.exists()
    assert not snaps.exists()
    assert list(game_dir.iterdir()) == []


def test_game_section_rejected_when_no_known_game_save_roots(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps({"MyGame": {"steam": {"id": 101}, "files": {"<winDocuments>/MyGame": {}}}}),
        encoding="utf-8",
    )
    z = tmp_path / "rev.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("users/steamuser/Documents/MyGame/s.sav", b"OK")
        f.writestr("game/saves/slot1.sav", b"NOPE")

    pfx = tmp_path / "pfx"
    game_dir = tmp_path / "game"
    game_dir.mkdir()

    with (
        mock.patch.object(save_sync, "DEFAULT_LUDUSAVI_MANIFEST_PATH", manifest),
        pytest.raises(RuntimeError, match="outside known save roots"),
    ):
        save_sync._restore_saves_archive(z, pfx, game_dir, game_name="MyGame", steam_appid=101)

    assert not pfx.exists()
    assert list(game_dir.iterdir()) == []


def test_blocked_code_extensions_and_versioned_so_rejected_in_users(tmp_path: Path) -> None:
    pfx = tmp_path / "pfx"
    (pfx / "drive_c" / "users" / "steamuser" / "Documents").mkdir(parents=True)
    z = tmp_path / "mixed.zip"
    blocked_names = [
        "libx.so.1",
        "libx.so.1.2.3",
        "evil.ocx",
        "main.py",
        "app.asar",
        "mod.lua",
    ]
    with zipfile.ZipFile(z, "w") as f:
        for name in blocked_names:
            f.writestr(f"users/steamuser/Documents/{name}", b"BAD")
        f.writestr("users/steamuser/Documents/ER0000.sl2", b"SL2")
        f.writestr("users/steamuser/Documents/autosave.ess", b"ESS")
        f.writestr("users/steamuser/Documents/persistent", b"NOEXT")
        f.writestr("users/steamuser/Documents/user.cfg", b"CFG")
        f.writestr("users/steamuser/Documents/user.config", b"CONFIGDATA")

    restored = save_sync._restore_saves_archive(z, pfx, None)
    docs = pfx / "drive_c" / "users" / "steamuser" / "Documents"

    assert restored == 5
    for name in blocked_names:
        assert not (docs / name).exists(), f"{name} should have been blocked"
    assert (docs / "ER0000.sl2").read_bytes() == b"SL2"
    assert (docs / "autosave.ess").read_bytes() == b"ESS"
    assert (docs / "persistent").read_bytes() == b"NOEXT"
    assert (docs / "user.cfg").read_bytes() == b"CFG"
    assert (docs / "user.config").read_bytes() == b"CONFIGDATA"


def test_anchored_patterns_and_broad_pattern_filtering(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps({
            "G1": {"files": {"<base>/saves": {}}},
            "G2": {"files": {"<base>/saves/*.sav": {}}},
            "G3": {"files": {"<base>/*": {}, "<base>/**/*.sav": {}, "<base>": {}}},
            "G4": {"files": {"<base>/*.sav": {}}},
        }),
        encoding="utf-8",
    )
    with mock.patch.object(save_sync, "DEFAULT_LUDUSAVI_MANIFEST_PATH", manifest):
        p1 = save_sync._allowed_game_save_patterns("G1")
        p2 = save_sync._allowed_game_save_patterns("G2")
        p3 = save_sync._allowed_game_save_patterns("G3")
        p4 = save_sync._allowed_game_save_patterns("G4")

    assert save_sync._game_entry_allowed(("saves", "slot1.sav"), p1) is True
    assert save_sync._game_entry_allowed(("evil", "saves", "x.sav"), p1) is False
    assert save_sync._game_entry_allowed(("saves_evil", "x"), p1) is False

    assert save_sync._game_entry_allowed(("saves", "x.sav"), p2) is True
    assert save_sync._game_entry_allowed(("evil", "saves", "x.sav"), p2) is False
    assert save_sync._game_entry_allowed(("saves", "x.sav", "y"), p2) is False

    assert p3 == ()
    assert save_sync._game_entry_allowed(("renpy", "main.py"), p3) is False
    assert save_sync._game_entry_allowed(("renpy", "main.sav"), p3) is False

    assert save_sync._game_entry_allowed(("slot1.sav",), p4) is True
    assert save_sync._game_entry_allowed(("x.sav", "y"), p4) is False


def test_config_inside_saves_restores(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps({"MyGame": {"steam": {"id": 101}, "files": {"<base>/saves": {}}}}),
        encoding="utf-8",
    )
    pfx = tmp_path / "pfx"
    (pfx / "drive_c" / "users" / "steamuser").mkdir(parents=True)
    game_dir = tmp_path / "game"
    game_dir.mkdir()
    z = tmp_path / "cfg.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("game/saves/user.config", b"<config/>")

    with mock.patch.object(save_sync, "DEFAULT_LUDUSAVI_MANIFEST_PATH", manifest):
        restored = save_sync._restore_saves_archive(z, pfx, game_dir, game_name="MyGame", steam_appid=101)

    assert restored == 1
    assert (game_dir / "saves" / "user.config").read_bytes() == b"<config/>"


def test_local_snapshot_restores_and_verifies_even_if_manifest_changed(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps({"MyGame": {"steam": {"id": 101}, "files": {"<base>/saves": {}}}}),
        encoding="utf-8",
    )
    home = tmp_path / "home"
    snaps = home / "snapshots"
    snaps.mkdir(parents=True)
    pfx = tmp_path / "pfx"
    (pfx / "drive_c" / "users" / "steamuser").mkdir(parents=True)
    game_dir = tmp_path / "game"
    game_dir.mkdir()

    snap = snaps / "local.zip"
    with zipfile.ZipFile(snap, "w") as f:
        f.writestr("snap/game/old_root/slot1.sav", b"LOCAL_UNDO")
        f.writestr("snap/game/old_root/evil.exe", b"BLOCKED")

    clean_snap = snaps / "local_clean.zip"
    with zipfile.ZipFile(clean_snap, "w") as f:
        f.writestr("snap/game/old_root/slot1.sav", b"LOCAL_UNDO")

    with (
        mock.patch.object(save_sync, "DEFAULT_LUDUSAVI_MANIFEST_PATH", manifest),
        mock.patch.object(save_sync, "_home_root", return_value=home),
    ):
        restored, _ = save_sync.restore_snapshot_safely(
            snap, pfx, "MyGame", game_dir=game_dir, steam_appid=101, dest_root=snaps,
        )
        assert restored == 1
        assert (game_dir / "old_root" / "slot1.sav").read_bytes() == b"LOCAL_UNDO"
        assert not (game_dir / "old_root" / "evil.exe").exists()
        assert save_sync.restored_snapshot_matches(
            clean_snap, pfx, game_dir, steam_appid=101, game_name="MyGame",
        )
        assert save_sync.remove_restored_snapshot(
            clean_snap, pfx, game_dir, steam_appid=101, game_name="MyGame",
        )
        assert not clean_snap.exists()


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("libx.so.1", True),
        ("libx.so.1.2.3", True),
        ("ctrl.ocx", True),
        ("main.py", True),
        ("app.asar", True),
        ("save.sl2", False),
        ("save.ess", False),
        ("slot1", False),
        ("settings.cfg", False),
    ],
)
def test_restore_entry_blocked_unit(name: str, expected: bool) -> None:
    assert restore_entry_blocked(("users", "steamuser", "Documents", name), 0) is expected
