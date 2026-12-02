"""Test-only hosts for the launch-options editor and the OptiScaler panel.

The app embeds both in Configure; these wrap them in a plain dialog so tests can drive them alone.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from deckinstall import __app_name__
from deckinstall.i18n import tr
from deckinstall.launch_presets import proton_kind
from deckinstall.steam_vdf import ShortcutEntry
from deckinstall.ui_cards import (
    _BusyGuardedDialog,
    _dialog_parent,
    _is_native_linux_game,
    _resolve_game_exe_path,
    dialog_footer,
    section_card,
)
from deckinstall.ui_dialogs.launch_presets_dialog import LaunchOptions, build_launch_options
from deckinstall.ui_dialogs.prefix_tools_dialogs import build_optiscaler_panel, optiscaler_exe

MainWindow = Any


def open_launch_presets_dialog(
    win: MainWindow,
    title: str,
    kind: str,
    initial_opts: str,
    initial_winedll: str,
    game_obj: object | None = None,
    is_native_linux: bool = False,
    parent: QWidget | None = None,
    mode: str | None = None,
    proton: str = "",
    *,
    proton_picker: QComboBox | None = None,
    more: Callable[[QWidget, QVBoxLayout, LaunchOptions], None] | None = None,
) -> tuple[str, str] | None:
    """Edit the same launch controls before installing a game."""
    from deckinstall.ui_cards import clamp_dialog_size

    dlg = QDialog(parent if parent is not None else _dialog_parent(win))
    dlg.setWindowTitle(f"Launch options: {title}")
    clamp_dialog_size(dlg, 620, 265, parent)
    dlg_lay = QVBoxLayout(dlg)
    scroll = QScrollArea(dlg)
    scroll.setWidgetResizable(True)
    body = QWidget(scroll)
    layout = QVBoxLayout(body)
    editor = build_launch_options(
        win, dlg, kind, initial_opts, initial_winedll, game_obj, is_native_linux, mode, proton,
        proton_control=proton_picker, more=more,
    )
    layout.addWidget(editor.widget)
    layout.addStretch()
    scroll.setWidget(body)
    dlg_lay.addWidget(scroll, 1)
    if proton_picker is not None:
        proton_picker.currentIndexChanged.connect(
            lambda: editor.set_proton(proton_kind(str(proton_picker.currentData() or "")) or proton)
        )

    btns = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Cancel
    )
    apply = btns.button(QDialogButtonBox.StandardButton.Apply)
    apply.clicked.connect(dlg.accept)
    original = editor.values()
    original_proton = proton_picker.currentData() if proton_picker is not None else None

    def update_apply() -> None:
        apply.setEnabled(
            editor.values() != original
            or (proton_picker is not None and proton_picker.currentData() != original_proton)
        )

    editor.raw.textChanged.connect(update_apply)
    editor.dll.textChanged.connect(update_apply)
    if proton_picker is not None:
        proton_picker.currentIndexChanged.connect(update_apply)
    update_apply()
    btns.rejected.connect(dlg.reject)
    dlg_lay.addWidget(btns)

    try:
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        new_opts_out, new_dll_out = editor.values()
        win._save_last_launch_prefs(new_opts_out)
        return new_opts_out, new_dll_out
    finally:
        dlg.deleteLater()


def open_optiscaler_dialog(
    win: MainWindow, kind: str | None = None, obj: object | None = None, *,
    on_saved: Callable[[str], None] | None = None,
) -> None:
    """Open OptiScaler install/configure/uninstall dialog for the selected game."""
    if kind is None or obj is None:
        sel = win._selected_library_item()
        if not sel:
            return
        kind, obj = sel
    if _is_native_linux_game(kind, obj) or (kind == "steam" and not win.paths):
        return
    if optiscaler_exe(win, kind, obj) is None:
        exe_path = _resolve_game_exe_path(kind, obj)
        QMessageBox.warning(
            win,
            __app_name__,
            f"Invalid executable folder: {exe_path.parent if exe_path else ''}",
        )
        return
    title_name = obj.app_name if isinstance(obj, ShortcutEntry) else str(getattr(obj, "name", "") or "")
    operation = {"busy": False, "refresh_id": 0}
    dlg = _BusyGuardedDialog(_dialog_parent(win), lambda: bool(operation["busy"]))
    dlg.setWindowTitle(f"OptiScaler: {title_name}")
    dlg.resize(560, 460)
    lay = QVBoxLayout(dlg)
    lay.setSpacing(12)
    btn_close = QPushButton("Close")
    btn_close.clicked.connect(dlg.accept)
    card, card_lay, _top = section_card(tr("launch.optiscaler_title"))
    card_lay.addWidget(build_optiscaler_panel(
        win, dlg, kind, obj, on_saved=on_saved, operation=operation,
        on_busy=lambda busy: btn_close.setEnabled(not busy),
    ))
    lay.addWidget(card)
    lay.addStretch(1)
    lay.addLayout(dialog_footer(btn_close))
    dlg.exec()
    dlg.deleteLater()
