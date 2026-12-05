"""Tests for deckinstall.vdf_queue."""

from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from unittest import mock
from unittest.mock import patch

import pytest
import vdf

from deckinstall import steam_compat, steam_vdf, vdf_queue
from deckinstall.steam_paths import SteamPaths
from deckinstall.vdf_queue import QueuedVdfEdit, VdfEditQueue


def _make_paths(tmp_path: Path) -> SteamPaths:
    steam_root = tmp_path / "Steam"
    userdata = steam_root / "userdata" / "123456"
    (userdata / "config").mkdir(parents=True, exist_ok=True)
    (steam_root / "config").mkdir(parents=True, exist_ok=True)
    (steam_root / "steamapps" / "compatdata").mkdir(parents=True, exist_ok=True)
    shortcuts_vdf = userdata / "config" / "shortcuts.vdf"
    config_vdf = steam_root / "config" / "config.vdf"
    shortcuts_vdf.write_bytes(b"shortcuts")
    config_vdf.write_text('"InstallConfigStore" {}', encoding="utf-8")
    return SteamPaths(
        steam_root=steam_root,
        user_id="123456",
        userdata_dir=userdata,
        shortcuts_vdf=shortcuts_vdf,
        grid_dir=userdata / "config" / "grid",
        config_vdf=config_vdf,
        compatdata_dir=steam_root / "steamapps" / "compatdata",
    )


def test_enqueue_coalescing_remove_clear_and_pending_count() -> None:
    queue = VdfEditQueue()
    assert queue.pending_count() == 0

    # set_proton coalesces by (op, appid_u32)
    queue.enqueue(
        QueuedVdfEdit(
            edit_id="p1",
            op="set_proton",
            appid_u32=1001,
            label="Game A Proton",
            payload={"tool_name": "GE-Proton9-1"},
        )
    )
    queue.enqueue(
        QueuedVdfEdit(
            edit_id="p2",
            op="set_proton",
            appid_u32=1001,
            label="Game A Proton",
            payload={"tool_name": "GE-Proton9-2"},
        )
    )
    # Different appid does not coalesce
    queue.enqueue(
        QueuedVdfEdit(
            edit_id="p3",
            op="set_proton",
            appid_u32=1002,
            label="Game B Proton",
            payload={"tool_name": "GE-Proton9-3"},
        )
    )
    # set_launch_options coalesces by (op, appid_u32), independent of set_proton
    queue.enqueue(
        QueuedVdfEdit(
            edit_id="l1",
            op="set_launch_options",
            appid_u32=1001,
            label="Game A Launch",
            payload={"launch_options": "MANGOHUD=1 %command%"},
        )
    )
    queue.enqueue(
        QueuedVdfEdit(
            edit_id="l2",
            op="set_launch_options",
            appid_u32=1001,
            label="Game A Launch",
            payload={"launch_options": "gamemoderun %command%"},
        )
    )

    assert queue.pending_count() == 3
    pending = queue.list_pending()
    assert [e.edit_id for e in pending] == ["p2", "p3", "l2"]
    assert pending[0].payload["tool_name"] == "GE-Proton9-2"
    assert pending[2].payload["launch_options"] == "gamemoderun %command%"

    # remove by edit_id
    assert queue.remove("p3") is True
    assert queue.remove("nonexistent") is False
    assert queue.pending_count() == 2

    # clear discards all
    queue.clear()
    assert queue.pending_count() == 0
    assert queue.list_pending() == []


def test_apply_all_uses_single_lock_and_mocked_writers(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    queue = VdfEditQueue()
    queue.enqueue(
        QueuedVdfEdit(
            edit_id="e1",
            op="set_proton",
            appid_u32=2001,
            label="Set Proton",
            payload={"tool_name": "GE-Proton9-5"},
        )
    )
    queue.enqueue(
        QueuedVdfEdit(
            edit_id="e2",
            op="set_launch_options",
            appid_u32=2001,
            label="Set Launch",
            payload={"launch_options": "ENABLE_LSFG=1 %command%"},
        )
    )
    queue.enqueue(
        QueuedVdfEdit(
            edit_id="e3",
            op="bulk_migrate_compat",
            appid_u32=0,
            label="Bulk Migrate",
            payload={"appids": [2001, 2002], "target_tool": "GE-Proton9-5"},
        )
    )
    queue.enqueue(
        QueuedVdfEdit(
            edit_id="e4",
            op="remove_compat",
            appid_u32=2003,
            label="Remove Compat",
            payload={},
        )
    )
    queue.enqueue(
        QueuedVdfEdit(
            edit_id="e5",
            op="remove_shortcut",
            appid_u32=2004,
            label="Remove Shortcut",
            payload={},
        )
    )

    lock_entries: list[Path] = []
    backups: list[Path] = []

    @contextmanager
    def fake_lock(path: Path):
        lock_entries.append(path)
        yield

    with (
        patch("deckinstall.vdf_queue._steam_transaction_lock", side_effect=fake_lock),
        patch("deckinstall.vdf_queue._backup_file", side_effect=lambda p: backups.append(p)),
        patch("deckinstall.vdf_queue.set_shortcut_proton") as mock_set_proton,
        patch(
            "deckinstall.vdf_queue.update_shortcut_launch_options", return_value=True
        ) as mock_update_launch,
        patch("deckinstall.vdf_queue.bulk_migrate_compat_tool") as mock_bulk_migrate,
        patch("deckinstall.vdf_queue.remove_orphan_shortcut_mappings") as mock_remove_compat,
        patch("deckinstall.vdf_queue.remove_shortcut", return_value=True) as mock_remove_shortcut,
    ):
        result = queue.apply_all(paths)

    assert result.applied == 5
    assert result.errors == []
    assert queue.pending_count() == 0
    assert set(lock_entries) == {paths.shortcuts_vdf, paths.config_vdf}
    assert lock_entries == sorted({paths.shortcuts_vdf, paths.config_vdf})
    assert backups == [paths.shortcuts_vdf, paths.config_vdf]

    mock_set_proton.assert_called_once_with(paths.config_vdf, 2001, "GE-Proton9-5")
    mock_update_launch.assert_called_once_with(paths, 2001, "ENABLE_LSFG=1 %command%")
    mock_bulk_migrate.assert_called_once_with(paths.config_vdf, [2001, 2002], "GE-Proton9-5")
    mock_remove_compat.assert_called_once_with(paths, [2003])
    mock_remove_shortcut.assert_called_once_with(paths, 2004)


def test_apply_all_retains_failed_edits(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    queue = VdfEditQueue()
    queue.enqueue(
        QueuedVdfEdit(
            edit_id="ok",
            op="set_proton",
            appid_u32=3001,
            label="Good Edit",
            payload={"tool_name": "GE-Proton9-5"},
        )
    )
    queue.enqueue(
        QueuedVdfEdit(
            edit_id="fail",
            op="remove_shortcut",
            appid_u32=3002,
            label="Missing Shortcut",
            payload={},
        )
    )

    @contextmanager
    def fake_lock(_path: Path):
        yield

    with (
        patch("deckinstall.vdf_queue._steam_transaction_lock", side_effect=fake_lock),
        patch("deckinstall.vdf_queue._backup_file"),
        patch("deckinstall.vdf_queue.set_shortcut_proton"),
        patch("deckinstall.vdf_queue.remove_shortcut", return_value=False),
    ):
        result = queue.apply_all(paths)

    assert result.applied == 1
    assert len(result.errors) == 1
    assert "Missing Shortcut" in result.errors[0]
    assert queue.pending_count() == 1
    assert queue.list_pending()[0].edit_id == "fail"


def _launch_edit(edit_id: str, appid: int, opts: str) -> QueuedVdfEdit:
    return QueuedVdfEdit(edit_id, "set_launch_options", appid, f"Game {appid}", {"launch_options": opts})


def test_saved_queue_survives_restart_and_keeps_coalescing(tmp_path: Path) -> None:
    store = tmp_path / "data" / "vdf_queue.json"
    queue = VdfEditQueue(store)
    queue.enqueue(_launch_edit("a", 1, "A=1 %command%"))
    queue.enqueue(_launch_edit("b", 2, "B=1 %command%"))
    assert store.is_file()
    data = json.loads(store.read_text(encoding="utf-8"))
    assert data["version"] == 1 and len(data["edits"]) == 2

    reopened = VdfEditQueue(store)  # the app was closed and opened again
    assert [e.edit_id for e in reopened.list_pending()] == ["a", "b"]
    reopened.enqueue(_launch_edit("a2", 1, "A=2 %command%"))  # same game: replaces the old edit
    assert VdfEditQueue(store).pending_count() == 2
    assert VdfEditQueue(store).list_pending()[-1].payload == {"launch_options": "A=2 %command%"}

    reopened.remove("b")
    reopened.clear()
    assert not store.exists()  # empty queue = no file


def test_saved_queue_ignores_unknown_version_and_bad_entries(tmp_path: Path) -> None:
    store = tmp_path / "vdf_queue.json"
    store.write_text(json.dumps({"version": 99, "edits": [{"edit_id": "x"}]}), encoding="utf-8")
    assert VdfEditQueue(store).pending_count() == 0
    store.write_text("{not json", encoding="utf-8")
    assert VdfEditQueue(store).pending_count() == 0
    good = {"edit_id": "ok", "op": "set_proton", "appid_u32": 5, "label": "G", "payload": {"tool_name": "X"}}
    bad = [{"edit_id": "e", "op": "rm_rf", "appid_u32": 1}, {"op": "set_proton"}, "junk"]
    store.write_text(json.dumps({"version": 1, "edits": [good, *bad]}), encoding="utf-8")
    assert [e.edit_id for e in VdfEditQueue(store).list_pending()] == ["ok"]


def test_apply_all_saves_only_failed_edits(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    store = tmp_path / "vdf_queue.json"
    queue = VdfEditQueue(store)
    queue.enqueue(_launch_edit("ok", 1, "A %command%"))
    queue.enqueue(_launch_edit("bad", 2, "B %command%"))

    @contextmanager
    def _lock(_path: Path):  # type: ignore[no-untyped-def]
        yield

    def _update(_paths: SteamPaths, appid: int, _opts: str) -> bool:
        return appid == 1

    with (
        patch("deckinstall.vdf_queue._steam_transaction_lock", _lock),
        patch("deckinstall.vdf_queue._backup_file"),
        patch("deckinstall.vdf_queue.update_shortcut_launch_options", _update),
    ):
        result = queue.apply_all(paths)
    assert result.applied == 1 and len(result.errors) == 1
    assert [e.edit_id for e in VdfEditQueue(store).list_pending()] == ["bad"]


def _make_steam_paths_pc(root: Path, user_id: str = "12345") -> SteamPaths:
    userdata = root / "userdata" / user_id
    cfg = root / "config"
    (userdata / "config" / "grid").mkdir(parents=True, exist_ok=True)
    cfg.mkdir(parents=True, exist_ok=True)
    (root / "steamapps" / "compatdata").mkdir(parents=True, exist_ok=True)
    (cfg / "loginusers.vdf").write_text('"users" {}\n', encoding="utf-8")
    shortcuts = userdata / "config" / "shortcuts.vdf"
    if not shortcuts.exists():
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


def test_vdf_queue_preserves_concurrent_enqueue_and_single_batch_backup(tmp_path: Path) -> None:
    paths = _make_steam_paths_pc(tmp_path / "steam")
    exe = tmp_path / "game" / "game.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    appid = steam_vdf.add_or_update_shortcut(paths, "Alpha", exe, launch_options="KEEP=1")

    q = vdf_queue.VdfEditQueue(tmp_path / "queue.json")
    for idx in range(6):
        q.enqueue(
            vdf_queue.QueuedVdfEdit(
                f"set_proton:{idx}",
                "set_proton",
                appid + idx,
                f"Alpha {idx}",
                {"proton_name": f"GE-Proton9-{idx}"},
            )
        )
    q.enqueue(
        vdf_queue.QueuedVdfEdit(
            "keep_launch",
            "add_or_update_shortcut",
            appid,
            "Alpha",
            {"app_name": "Alpha", "exe_path": str(exe), "launch_options": None},
        )
    )

    concurrent_edit = vdf_queue.QueuedVdfEdit(
        "late_edit", "set_proton", appid, "Late", {"proton_name": "GE-Proton9-99"}
    )
    second_queue = vdf_queue.VdfEditQueue(tmp_path / "queue.json")
    injected = {"done": False}
    real_dispatch = q._dispatch_edit

    def _dispatch_with_concurrent_enqueue(p: SteamPaths, edit: vdf_queue.QueuedVdfEdit) -> None:
        if not injected["done"]:
            injected["done"] = True
            vdf_queue.VdfEditQueue(tmp_path / "queue.json").enqueue(concurrent_edit)
        real_dispatch(p, edit)

    backups: list[Path] = []
    real_backup = steam_vdf._backup_file

    def _spy_backup(path: Path, *args: object, **kwargs: object) -> Path | None:
        res = real_backup(path, *args, **kwargs)
        if res is not None:
            backups.append(path)
        return res

    with (
        mock.patch.object(q, "_dispatch_edit", side_effect=_dispatch_with_concurrent_enqueue),
        mock.patch.object(vdf_queue, "_backup_file", side_effect=_spy_backup),
    ):
        res = q.apply_all(paths)

    assert res.applied == 7 and not res.errors
    assert backups == [paths.shortcuts_vdf, paths.config_vdf]
    assert [e.edit_id for e in q.list_pending()] == ["late_edit"]
    entries = steam_vdf.load_shortcuts(paths.shortcuts_vdf, strict=True)
    assert entries[0].launch_options == "KEEP=1"
    replay = second_queue.apply_all(paths)
    assert replay.applied == 1 and not replay.errors
    assert steam_compat.get_shortcut_proton(paths.config_vdf, appid) == "GE-Proton9-99"


def test_vdf_queue_rejects_mismatched_steam_root_or_unknown_user(tmp_path: Path) -> None:
    paths = _make_steam_paths_pc(tmp_path / "steam_a")
    other_root = tmp_path / "steam_b"
    other_root.mkdir()
    q = vdf_queue.VdfEditQueue(tmp_path / "queue.json")
    q.enqueue(
        vdf_queue.QueuedVdfEdit(
            "wrong_root",
            "set_proton",
            123,
            "Game",
            {"proton_name": "GE-Proton", "steam_root": str(other_root), "user_id": paths.user_id},
        )
    )
    q.enqueue(
        vdf_queue.QueuedVdfEdit(
            "missing_user",
            "set_launch_options",
            123,
            "Game",
            {"launch_options": "A=1", "steam_root": str(paths.steam_root), "user_id": "99999"},
        )
    )
    res = q.apply_all(paths)
    assert res.applied == 0 and len(res.errors) == 2
    assert q.pending_count() == 2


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
