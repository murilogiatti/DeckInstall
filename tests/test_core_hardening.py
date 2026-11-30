"""Regressions for save conflicts and interrupted writes in core operations."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from deckinstall import optiscaler, proton_policy, save_sync, save_sync_repo, vdf_queue


def _save(prefix: Path, content: bytes) -> Path:
    path = prefix / "drive_c/users/steamuser/Documents/TestGame/save.dat"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def test_save_sync_requires_all_current_head_ids(tmp_path: Path) -> None:
    game = "Test Game"
    shared, offline = tmp_path / "shared", tmp_path / "offline"
    shared.mkdir()
    offline.mkdir()
    local, other = tmp_path / "local", tmp_path / "other"
    save = _save(local, b"reviewed")
    first = save_sync.push_game_saves(game, local, shared, expected_heads=set())
    assert first is not None
    reviewed = save_sync_repo.read_revision(first).rev_id

    _save(other, b"unseen")
    branch = save_sync.push_game_saves(game, other, offline)
    assert branch is not None
    shutil.copy2(branch, first.parent / branch.name)
    current = frozenset({reviewed, save_sync_repo.read_revision(branch).rev_id})
    assert len(current) == 2
    save.write_bytes(b"local edits")
    snapshots = tmp_path / "snapshots"

    with pytest.raises(save_sync.SyncRemoteChangedError):
        save_sync.pull_game_saves(
            game, local, shared, snapshots_root=snapshots, rev_id=reviewed, expected_heads={reviewed},
        )
    assert save.read_bytes() == b"local edits"
    assert not snapshots.exists()

    with pytest.raises(save_sync.SyncRemoteChangedError):
        save_sync.push_game_saves(game, local, shared, resolve_heads=True, expected_heads={reviewed})
    assert {path.name for path in first.parent.glob("*.zip")} == {first.name, branch.name}

    restored, _ = save_sync.pull_game_saves(
        game, local, shared, snapshots_root=snapshots, rev_id=reviewed, expected_heads=current,
    )
    assert restored == 1
    assert save.read_bytes() == b"reviewed"
    merged = save_sync.push_game_saves(game, local, shared, resolve_heads=True, expected_heads=current)
    assert merged is not None
    assert set(save_sync_repo.read_revision(merged).parents) == current


def test_optiscaler_journals_backups_before_removing_previous_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    game_dir, payload = tmp_path / "game", tmp_path / "payload"
    game_dir.mkdir()
    payload.mkdir()
    exe = game_dir / "Game.exe"
    exe.write_bytes(b"MZ")
    (payload / "OptiScaler.dll").write_bytes(b"old proxy")
    optiscaler.install_optiscaler_for_game(exe, payload_dir=payload)
    proxy = game_dir / "dxgi.dll"
    manifest = game_dir / optiscaler.OPTISCALER_MANIFEST
    old_manifest = manifest.read_bytes()
    unlink = Path.unlink

    def interrupt_after_unlink(path: Path, missing_ok: bool = False) -> None:
        unlink(path, missing_ok=missing_ok)
        if path == proxy:
            raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", interrupt_after_unlink)
        # A hard crash skips the installer exception handler's file restoration.
        patch.setattr(optiscaler, "_restore_install_files", lambda *_: False)
        with pytest.raises(KeyboardInterrupt):
            optiscaler.install_optiscaler_for_game(exe, payload_dir=payload)

    assert not proxy.exists()
    journal = json.loads(manifest.read_bytes())
    assert journal["complete"] is False
    originals = journal["rollback_originals"]
    assert (game_dir / originals[proxy.name]).read_bytes() == b"old proxy"
    assert (game_dir / originals[manifest.name]).read_bytes() == old_manifest


@pytest.mark.parametrize("legacy", [False, True], ids=["apply", "legacy"])
def test_proton_launcher_is_written_before_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, legacy: bool,
) -> None:
    old = tmp_path / "GE-Proton11-14"
    new = tmp_path / "UMU-Proton-11.0-2e-x86_64"
    old.mkdir()
    launch_script = tmp_path / "launch.sh"
    launch_script.write_text(f"export PROTONPATH='{old}'\n", encoding="utf-8")
    game = Mock(native_linux=False, proton_name="", meta={}, launch_script=launch_script)
    writes = Mock()
    monkeypatch.setattr(proton_policy, "newest_default_proton", lambda: new)
    monkeypatch.setattr(proton_policy, "refresh_integration_files", writes.launcher)
    monkeypatch.setattr(proton_policy, "_write_manifest", writes.manifest)

    if legacy:
        assert proton_policy.retarget_stale_default_games([game]) == 1
    else:
        proton_policy._apply(game, "", before=old.name)

    assert writes.mock_calls == [call.launcher(game), call.manifest(game)]
    assert game.meta["proton_previous"] == old.name


def test_vdf_clear_failure_keeps_latest_on_disk_edits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = tmp_path / "queue.json"
    stale = vdf_queue.VdfEditQueue(store)
    writer = vdf_queue.VdfEditQueue(store)
    edit = vdf_queue.QueuedVdfEdit("recent", "set_launch_options", 42, "Game", {})
    writer.enqueue(edit)
    assert stale.list_pending() == []
    unlink = Path.unlink

    def fail_queue_unlink(path: Path, missing_ok: bool = False) -> None:
        if path == store:
            raise PermissionError("read-only queue")
        unlink(path, missing_ok=missing_ok)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", fail_queue_unlink)
        with pytest.raises(vdf_queue.VdfQueueSaveError):
            stale.clear()

    assert stale.list_pending() == [edit]
    assert vdf_queue.VdfEditQueue(store).list_pending() == [edit]
    stale.clear()
    assert not store.exists()
    assert not stale.list_pending()


def test_vdf_clear_preserves_queue_with_invalid_utf8(tmp_path: Path) -> None:
    store = tmp_path / "queue.json"
    queue = vdf_queue.VdfEditQueue(store)
    malformed = b'{"version": 1, "edits": ["\xff"]}'
    store.write_bytes(malformed)

    queue.clear()

    assert not queue.list_pending()
    assert not store.exists()
    problem = queue.load_problem
    assert problem is not None and problem.kind == "unreadable"
    assert problem.preserved is not None and problem.preserved.read_bytes() == malformed
