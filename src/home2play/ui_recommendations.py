"""Detect and show applicable launch suggestions in the game editor."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QVBoxLayout, QWidget
from shiboken6 import isValid

from .hardware import hardware
from .i18n import tr
from .ui_cards import note_label, section_card

if TYPE_CHECKING:
    from .ui import MainWindow
    from .ui_dialogs.launch_presets_dialog import LaunchOptions


@dataclass
class Target:
    """The game the recommendations are for (installed or about to be)."""

    title: str
    steam_appid: int | None
    game_dir: Path | None
    mode: str  # "steam", "standalone" or "external"
    proton: str  # "umu", "ge" or ""
    proton_dir: Path | None
    opts: str
    winedll: str
    store: str = ""
    codename: str = ""
    exe: Path | None = None  # to read which upscalers the game ships
    dll_in_opts: bool = False  # Steam shortcuts and launchers keep WINEDLLOVERRIDES in the line


@dataclass
class Found:
    suggest_optiscaler: bool = False


def gather(target: Target) -> Found:
    """Everything to recommend that the game does not have yet (runs in a worker)."""
    profile = hardware()
    upscalers = _game_upscalers(target)  # upscalers are OptiScaler's: suggested below, never a preset
    return Found(suggest_optiscaler=_optiscaler_helps(target, upscalers, profile.game_gpu()))


def _game_upscalers(target: Target) -> tuple[str, ...] | None:
    """Upscalers the game ships ("DLSS", "FSR", "XeSS"), None when the game is not on disk yet."""
    if target.exe is None or not target.exe.is_file():
        return None
    from .optiscaler import check_optiscaler_compatibility

    return check_optiscaler_compatibility(target.exe, target.game_dir).upscalers


def _optiscaler_helps(target: Target, upscalers: tuple[str, ...] | None, gpu: object) -> bool:
    """Only DLSS inside and a GPU that cannot run it: OptiScaler gives it FSR/XeSS instead.
    Never with an anti-cheat (it would see OptiScaler's DLL as cheating)."""
    if not upscalers or upscalers != ("DLSS",) or getattr(gpu, "generation", "") == "rtx":
        return False
    from .classify import detect_anticheat

    return not (target.game_dir is not None and detect_anticheat(target.game_dir))


def add_game_recommendations(
    win: MainWindow,
    parent: QWidget,
    layout: QVBoxLayout,
    editor: LaunchOptions,
    target: Target,
) -> None:
    """Load suggestions when More options is opened. Each change is explicit."""
    del editor
    from .ui_workers import SteamOpWorker

    card, actions, _ = section_card(tr("rec.fixes_title"))
    layout.insertWidget(0, card)
    status = note_label(tr("rec.loading"))
    actions.addWidget(status)
    empty_count = actions.count()

    def loaded(found: object) -> None:
        if not isValid(parent) or not isinstance(found, Found):
            return
        status.hide()
        if found.suggest_optiscaler:
            actions.addWidget(note_label(tr("rec.optiscaler")))
        card.setVisible(actions.count() > empty_count)  # no suggestion: no card

    def failed(err: str) -> None:
        if isValid(parent):
            status.setText(tr("rec.error", err=err))

    worker = SteamOpWorker(lambda: gather(target))
    worker.read_only = True  # type: ignore[attr-defined]
    win._track_worker(worker)
    worker.finished_ok.connect(loaded)
    worker.failed.connect(failed)
    worker.start()
