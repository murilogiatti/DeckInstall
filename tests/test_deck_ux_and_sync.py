"""Tests for Deck 1280x800 library layout, details label, accessibility, sync reason codes, mount polling, and offline runtime checks."""

from __future__ import annotations

from pathlib import Path
from unittest import mock

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QScrollArea, QTableWidgetItem, QWidget

from deckinstall import i18n, library_extras, save_sync, ui
from deckinstall.standalone import StandaloneGame
from deckinstall.ui_cards import _SortableTableItem
from deckinstall.ui_dialogs import save_sync_dialog


def _make_offscreen_window(tmp_path: Path, monkeypatch) -> ui.MainWindow:
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(ui.MainWindow, "_maybe_start_initial_scan", lambda self: None)
    monkeypatch.setattr(ui.MainWindow, "_refresh_shortcuts", lambda self, on_done=None: None)
    monkeypatch.setattr(ui.MainWindow, "_refresh_libraries", lambda self: None)
    win = ui.MainWindow(app)
    win._closing_pending = False
    return win


def test_library_action_buttons_visible_at_1024x640(tmp_path: Path, monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    win = _make_offscreen_window(tmp_path, monkeypatch)
    try:
        win.resize(1024, 640)
        win.nav_tabs.setCurrentIndex(ui.NAV_PAGES.index(ui.PAGE_LIBRARY))
        win.shortcuts_list.setRowCount(1)
        win.shortcuts_list.setItem(0, 0, QTableWidgetItem("Test Game"))
        win.shortcuts_list.setItem(0, 1, QTableWidgetItem("Standalone"))
        win.shortcuts_list.setItem(0, 2, QTableWidgetItem("UMU-Proton"))
        win.shortcuts_list.setItem(0, 3, QTableWidgetItem("DirectX 11"))
        win.shortcuts_list.setItem(0, 6, QTableWidgetItem("/games/test.exe"))
        win.shortcuts_list.setCurrentCell(0, 0)
        win._filter_library_list()
        win._update_library_action_states()
        win.show()
        app.processEvents()
        app.processEvents()

        scroll_area: QScrollArea | None = None
        parent = win.btn_play_game.parentWidget()
        while parent is not None:
            if isinstance(parent, QScrollArea):
                scroll_area = parent
                break
            parent = parent.parentWidget()
        assert scroll_area is not None
        assert scroll_area.verticalScrollBar().value() == 0

        viewport = scroll_area.viewport()
        vp_rect = viewport.rect()
        action_buttons = [
            win.btn_play_game,
            win.btn_configure_game,
            win.game_action_buttons[win.act_remove_game],
        ]
        for btn in action_buttons:
            assert btn.isVisible()
            top_left = btn.mapTo(viewport, QPoint(0, 0))
            bottom_right = btn.mapTo(viewport, QPoint(btn.width() - 1, btn.height() - 1))
            assert top_left.y() >= 0, f"{btn.text()} clipped above viewport"
            vis = [(type(c).__name__, c.objectName(), c.y(), c.height()) for c in win.btn_play_game.parentWidget().children() if isinstance(c, QWidget) and not c.isHidden()]
            assert bottom_right.y() <= vp_rect.height(), (
                f"{btn.text()} pushed below viewport fold ({bottom_right.y()} > {vp_rect.height()}); "
                f"vis={vis} card_h={win.btn_play_game.parentWidget().height()}"
            )
    finally:
        win.close()


def test_library_selected_game_details_label(tmp_path: Path, monkeypatch) -> None:
    _ = QApplication.instance() or QApplication([])
    win = _make_offscreen_window(tmp_path, monkeypatch)
    try:
        exe = tmp_path / "Games" / "CoolGame" / "CoolGame.exe"
        game = StandaloneGame(
            name="Cool Game",
            game_dir=exe.parent,
            exe_path=exe,
            prefix_dir=exe.parent / "pfx",
            proton_name="UMU-Proton",
            steam_appid=None,
            winedlloverrides="",
            launch_options="",
            launch_script=exe.parent / "launch.sh",
            desktop_file=exe.parent / "cool.desktop",
        )
        key = f"standalone:{game.game_dir}"
        library_extras.add_session(win.settings, win._play_key("standalone", game), 3660.0)

        table = win.shortcuts_list
        table.setRowCount(1)
        item0 = QTableWidgetItem("Cool Game")
        item0.setData(Qt.ItemDataRole.UserRole, ("standalone", game))
        item0.setData(Qt.ItemDataRole.UserRole + 1, key)
        table.setItem(0, 0, item0)
        table.setItem(0, 1, QTableWidgetItem("Standalone"))
        table.setItem(0, 2, QTableWidgetItem("UMU-Proton"))
        table.setItem(0, 3, QTableWidgetItem("DirectX 11"))
        table.setItem(0, 4, QTableWidgetItem("Unreal Engine 4"))
        table.setItem(0, 5, _SortableTableItem("1.0 GB", 1024))
        table.setItem(0, 6, QTableWidgetItem(str(exe)))

        table.setCurrentCell(0, 0)
        win._update_library_action_states()

        assert not win.lbl_library_details.isHidden()
        details = win.lbl_library_details.text()
        assert "DirectX 11" in details
        assert "Unreal Engine 4" in details
        assert str(exe) in details
        assert "1 h 01 min" in details

        table.setCurrentCell(-1, -1)
        win._update_library_action_states()
        assert win.lbl_library_details.isHidden()
        assert win.lbl_library_details.text() == ""
    finally:
        win.close()


def test_accessibility_names_and_descriptions(tmp_path: Path, monkeypatch) -> None:
    _ = QApplication.instance() or QApplication([])
    win = _make_offscreen_window(tmp_path, monkeypatch)
    try:
        assert win.nav_tabs.accessibleName()
        assert win.nav_tabs.accessibleDescription()
        for idx in range(win.nav_tabs.count()):
            assert win.nav_tabs.accessibleTabName(idx)

        for pill in win._lib_filter_group.buttons():
            assert pill.accessibleName()
            assert pill.accessibleDescription()

        for btn in (win.btn_view_list, win.btn_view_grid):
            assert btn.accessibleName()
            assert btn.accessibleDescription()

        assert win.shortcuts_list.accessibleName()
        assert win.library_grid.accessibleName()
        assert win.shortcuts_list.accessibleName() != win.library_grid.accessibleName()
        assert win.shortcuts_list.accessibleName() != i18n.tr("nav.library")
        assert win.shortcuts_list.accessibleDescription()
        assert win.library_grid.accessibleDescription()

        for w in (
            win.btn_reload,
            win.btn_play_game,
            win.btn_configure_game,
            *win.game_action_buttons.values(),
            win.extract_src,
            win.btn_extract,
            win.games_list,
            win.add_exe_combo,
            win.add_name,
            win.steam_match_combo,
            win.steam_search_input,
            win.add_library_combo,
            win.chk_keep_in_place,
            win.btn_mode_steam,
            win.btn_mode_standalone,
            win.btn_shortcut_menu,
            win.btn_shortcut_desktop,
            win.chk_restart,
            win.btn_install,
        ):
            assert w.accessibleName(), f"Missing accessibleName on {w}"
            assert w.accessibleDescription(), f"Missing accessibleDescription on {w}"
    finally:
        win.close()


def test_save_sync_reason_codes_have_translations_in_both_languages(tmp_path: Path) -> None:
    orig_lang = i18n.get_language()
    sample_params: dict[str, tuple[tuple[str, str], ...]] = {
        "multi_heads": (("count", "3"),),
        "identity_appid": (("appids", "100"), ("steam_appid", "200")),
        "sync_root_unavailable": (("detail", "missing marker"),),
    }
    try:
        for lang in ("en", "pt_BR"):
            i18n.set_language(lang)
            for code in save_sync.SYNC_REASON_CODES:
                item = save_sync.SyncPlanItem(
                    game_name="TestGame",
                    slug="testgame",
                    prefix_dir=tmp_path / "pfx",
                    action="CONFLICT",
                    reason="ENGLISH_FALLBACK_SENTINEL",
                    reason_code=code,
                    reason_params=sample_params.get(code, ()),
                )
                translated = save_sync_dialog._localize_sync_reason(item)
                assert translated
                assert translated != "ENGLISH_FALLBACK_SENTINEL", f"{code} untranslated in {lang}"

        sync_root = tmp_path / "sync"
        pfx = tmp_path / "pfx"
        pfx.mkdir()
        plan = save_sync.plan_sync_all([("EmptyGame", pfx)], sync_root)
        assert len(plan) == 1
        assert plan[0].action == "NO_SAVES"
        assert plan[0].reason_code == "none"
        assert "No local or remote saves found" in plan[0].reason
    finally:
        i18n.set_language(orig_lang)


def test_mount_poll_refreshes_and_notifies_when_library_disappears_or_returns(
    tmp_path: Path, monkeypatch
) -> None:
    _ = QApplication.instance() or QApplication([])
    sd_mount = tmp_path / "sd"
    sd_lib_root = sd_mount / "DeckInstallLibrary"
    fake_lib = mock.MagicMock(internal=False, available=True, root=sd_lib_root)

    disks_state = [[sd_mount]]
    libs_state = [[fake_lib]]

    monkeypatch.setattr(ui, "mounted_disks", lambda: list(disks_state[0]))
    monkeypatch.setattr(ui, "discover_libraries", lambda _roots=None: list(libs_state[0]))
    win = _make_offscreen_window(tmp_path, monkeypatch)
    try:
        refreshes = []
        notices = []
        monkeypatch.setattr(win, "_refresh_shortcuts", lambda on_done=None: refreshes.append(True))
        monkeypatch.setattr(win, "notify", lambda msg, kind="info": notices.append((msg, kind)))

        # Unchanged mounts: no refresh, no notice
        win._poll_mounted_disks()
        assert refreshes == []
        assert notices == []

        # SD card removed
        disks_state[0] = []
        libs_state[0] = []
        win._poll_mounted_disks()
        assert len(refreshes) == 1
        assert len(notices) == 1
        assert notices[0][1] == "warning"

        # SD card re-inserted
        disks_state[0] = [sd_mount]
        libs_state[0] = [fake_lib]
        win._poll_mounted_disks()
        assert len(refreshes) == 2
        assert len(notices) == 2
        assert notices[1][1] == "info"
    finally:
        win.close()


def test_standalone_offline_warns_before_starting_install_or_play(
    tmp_path: Path, monkeypatch
) -> None:
    _ = QApplication.instance() or QApplication([])
    win = _make_offscreen_window(tmp_path, monkeypatch)
    try:
        monkeypatch.setattr(ui, "list_umu_proton_dirs", lambda: [])
        monkeypatch.setattr(ui, "list_default_proton_dirs", lambda: [])
        monkeypatch.setattr(ui, "get_umu_run_path", lambda: tmp_path / "missing-umu-run")
        monkeypatch.setattr("deckinstall.runtime_manager.find_system_umu_run", lambda: None)
        monkeypatch.setattr(ui, "is_network_available", lambda timeout=2.5: False)

        warnings: list[str] = []
        monkeypatch.setattr(
            QMessageBox,
            "warning",
            lambda _parent, _title, text, *_a, **_kw: warnings.append(text) or QMessageBox.StandardButton.Ok,
        )

        # Direct check returns False and warns about UMU-Proton
        assert win._check_standalone_runtime_online() is False
        assert len(warnings) == 1
        assert "UMU-Proton" in warnings[0]

        # Play standalone game offline aborts before LaunchPrepWorker
        exe = tmp_path / "Games" / "OfflineGame" / "game.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"MZ")
        sg = StandaloneGame(
            name="OfflineGame",
            game_dir=exe.parent,
            exe_path=exe,
            prefix_dir=exe.parent / "pfx",
            proton_name="UMU-Proton",
            steam_appid=None,
            winedlloverrides="",
            launch_options="",
            launch_script=exe.parent / "launch.sh",
            desktop_file=exe.parent / "offline.desktop",
        )
        launched = []
        monkeypatch.setattr(win, "_selected_library_item", lambda: ("standalone", sg))
        monkeypatch.setattr(win, "_launch_library_game", lambda *a: launched.append(a))
        win._play_selected_game()
        assert launched == []
        assert len(warnings) == 2
    finally:
        win.close()
