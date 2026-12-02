"""Fase 3.2: one presets module behind the single presets dialog (no LSFG)."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from deckinstall import app_updater, launch_presets
from deckinstall import launch_presets as lp
from deckinstall.steam_vdf import apply_launch_presets
from tests import dialog_hosts

FULL = (
    "PROTON_NO_FSYNC=1 PROTON_LOCAL_SHADER_CACHE=1 PROTON_NO_NTSYNC=1 "
    "MANGOHUD=1 MANGOHUD_CONFIG=preset=3,position=top-left "
    "gamemoderun %command% -dx11"
)


def test_reapply_keeps_presets_and_custom_args() -> None:
    once = lp.apply_presets(FULL)
    assert lp.apply_presets(once) == once  # idempotent
    st = lp.parse_presets(once)
    assert st["mangohud"] and st["no_fsync"] and st["local_shader_cache"] and st["no_ntsync"]
    assert (st["mh_level"], st["mh_position"]) == (3, "top-left")
    assert "gamemoderun" in once  # manual wrapper preserved untouched
    assert once.endswith("%command% -dx11")
    assert lp.active_flags(once) == ["mangohud", "no_fsync", "no_ntsync"]  # cache: on in every game


def test_shader_cache_is_on_by_default() -> None:
    """Every game has the shader cache: on unless =0, and every rewrite writes it out (Steam's Proton too)."""
    assert lp.parse_presets("%command%")["local_shader_cache"]
    off = lp.apply_presets("%command%", local_shader_cache=False)
    assert off == "PROTON_LOCAL_SHADER_CACHE=0 %command%"
    assert not lp.parse_presets(off)["local_shader_cache"]
    assert lp.apply_presets(off, local_shader_cache=True) == "PROTON_LOCAL_SHADER_CACHE=1 %command%"
    assert lp.active_flags("%command%") == [] and lp.active_flags(off) == []
    assert lp.turned_off_defaults("%command%") == [] and lp.turned_off_defaults(off) == ["local_shader_cache"]


def test_variables_umu_proton_does_not_read_are_dropped() -> None:
    """GE-Proton's upscaler upgrades, Wayland, HDR and SDL switches, the NVAPI/esync flags and the
    large-address flag (on by default) go whenever a line is rewritten; =0 of large address stays."""
    old = ("PROTON_DLSS_UPGRADE=1 PROTON_FSR4_UPGRADE=4.0.1 PROTON_ENABLE_WAYLAND=1 PROTON_ENABLE_HDR=1 "
           "PROTON_PREFER_SDL=1 PROTON_ENABLE_NVAPI=1 DXVK_ENABLE_NVAPI=1 PROTON_NO_ESYNC=1 "
           "PROTON_FORCE_LARGE_ADDRESS_AWARE=1 CUSTOM=1 %command%")
    assert lp.migrate_launch_options(old) == "CUSTOM=1 PROTON_LOCAL_SHADER_CACHE=1 %command%"
    assert lp.apply_presets(old, mangohud=True) == "CUSTOM=1 MANGOHUD=1 PROTON_LOCAL_SHADER_CACHE=1 %command%"
    keep = "PROTON_FORCE_LARGE_ADDRESS_AWARE=0 %command%"
    assert lp.migrate_launch_options(keep) == keep


def test_changes_override_state() -> None:
    out = lp.apply_presets(FULL, mangohud=False, wined3d=True)
    st = lp.parse_presets(out)
    assert not st["mangohud"] and "MANGOHUD_CONFIG" not in out
    assert st["wined3d"] and "gamemoderun" in out


def test_winedlloverrides_handling() -> None:
    opts = "WINEDLLOVERRIDES=dxgi=n,b %command%"
    assert "WINEDLLOVERRIDES" in lp.apply_presets(opts)  # None keeps it
    assert "WINEDLLOVERRIDES" not in lp.apply_presets(opts, winedlloverrides="")


def test_legacy_lsfg_tokens_are_left_alone() -> None:
    out = lp.apply_presets("ENABLE_LSFG=1 lsfg-vk %command%", mangohud=True)
    assert "ENABLE_LSFG=1" in out and "lsfg-vk" in out and "MANGOHUD=1" in out


def test_install_form_has_one_presets_button_with_summary(tmp_path: Path) -> None:
    from PySide6.QtWidgets import QApplication

    from deckinstall import ui
    from deckinstall.i18n import tr

    app = QApplication.instance() or QApplication([])
    with (
        mock.patch.object(ui, "resolve_steam_paths", return_value=None),
        mock.patch.object(ui, "find_steam_root", return_value=None),
        mock.patch.object(ui, "scan_all_games", return_value=[]),
        mock.patch.object(ui, "scan_external_launcher_games", return_value=[]),
    ):
        win = ui.MainWindow(app)
    try:
        assert not hasattr(win, "chk_add_gamemode") and not hasattr(win, "chk_add_dlss")
        win._add_launch_options = ""
        win._update_add_presets_summary()
        assert win.lbl_add_presets.text() == tr("add.presets_after", opts=tr("presets.none"))
        assert not hasattr(win, "btn_add_launch_adv")  # changed later in Configure, never twice

        win._add_launch_options = "MANGOHUD=1 %command%"  # what was used last
        win._update_add_presets_summary()
        assert win.lbl_add_presets.text() == tr("add.presets_after", opts=tr("opt.mangohud"))
        assert "MANGOHUD=1" in win._resolve_add_launch_options()
        win._add_launch_options = "PROTON_LOCAL_SHADER_CACHE=0 %command%"  # the default turned off shows
        win._update_add_presets_summary()
        assert win.lbl_add_presets.text() == tr("add.presets_after", opts=tr("presets.short_local_shader_cache_off"))
    finally:
        # Let the window's background workers finish: a QThread alive at interpreter exit segfaults.
        for w in list(win._active_workers):
            w.wait(2000)
        app.processEvents()
        win._active_workers.clear()
        win.close()


def test_toggle_presets_round_trip_and_keep_custom_values() -> None:
    from deckinstall.launch_presets import TOGGLES, apply_presets, parse_presets

    every = {toggle.key: True for toggle in TOGGLES}
    opts = apply_presets("CUSTOM=1 %command% -dx11", every, winedlloverrides="")
    state = parse_presets(opts)
    assert all(state[toggle.key] for toggle in TOGGLES)
    assert opts.startswith("CUSTOM=1 ") and opts.endswith("%command% -dx11")
    off = apply_presets(opts, {key: False for key in every}, winedlloverrides="")
    # turning them off leaves nothing behind but the default-on shader cache's =0
    assert off == "CUSTOM=1 PROTON_LOCAL_SHADER_CACHE=0 %command% -dx11"
    hand = "VKD3D_CONFIG=dxr %command%"  # a value typed by hand is not ours to drop
    assert apply_presets(hand) == "VKD3D_CONFIG=dxr PROTON_LOCAL_SHADER_CACHE=1 %command%" and not parse_presets(hand)["descriptor_heap"]


def test_presets_are_judged_for_the_game_gpu() -> None:
    from deckinstall.hardware import Gpu, HardwareProfile
    from deckinstall.launch_presets import HIDE, OFF, OK, availability, proton_kind

    vega = Gpu("amd", "amdgpu", "0000:06:00.0", "Vega", True, True, "gcn", 512)
    rtx = Gpu("nvidia", "nvidia", "0000:01:00.0", "RTX 3050", False, False, "rtx")
    laptop = HardwareProfile("amd", "Ryzen 5 5600H with Radeon Graphics", "", (rtx, vega), "wayland", "595.99")
    assert availability("descriptor_heap", rtx, laptop) == (OK, "")
    assert availability("disable_nvapi", vega, laptop)[0] == HIDE  # an NVIDIA option on the AMD GPU
    assert availability("prime", vega, laptop) == (OK, "")
    old_driver = HardwareProfile("amd", "", "", (rtx, vega), "x11", "580.1")
    assert availability("descriptor_heap", rtx, old_driver) == (OFF, "need_nvidia_595")
    assert availability("hide_nvidia_gpu", rtx, laptop) == (OK, "")
    assert availability("hide_nvidia_gpu", vega, laptop)[0] == HIDE
    from deckinstall.launch_presets import FLAGS
    for gone in ("nvapi", "no_esync", "hdr", "dlss_upgrade", "fsr4_upgrade", "wayland", "prefer_sdl"):
        assert gone not in FLAGS  # GE-Proton's and obsolete switches are gone for good
    deck = HardwareProfile("amd", "AMD Custom APU 0932", "Steam Deck", (vega,), "gamescope")
    assert availability("prime", vega, deck)[0] == HIDE  # one GPU: nothing to send elsewhere
    assert availability("vendor_amd", vega, deck)[0] == HIDE
    assert availability("descriptor_heap", None, None) == (OK, "")  # unknown hardware never blocks
    names = ("UMU-Proton-11.0-2e-x86_64", "GE-Proton11-14", "proton-cachyos-11", "proton_experimental", "")
    assert [proton_kind(n) for n in names] == ["umu", "ge", "", "", ""]


def test_recommended_for_this_pc() -> None:
    from deckinstall.hardware import Gpu, HardwareProfile
    from deckinstall.launch_presets import recommend, recommended_upscaler

    vega = Gpu("amd", "amdgpu", "a", "Vega", True, True, "gcn", 512)
    rtx = Gpu("nvidia", "nvidia", "b", "RTX 3050", False, False, "rtx")
    laptop = HardwareProfile("amd", "", "", (rtx, vega), "wayland", "595.99")
    assert recommend(laptop) == {"prime": True}  # the dedicated GPU; upscalers are OptiScaler's
    deck_gpu = Gpu("amd", "amdgpu", "c", "Custom GPU 0405", True, True, "rdna2", 1024)
    deck = HardwareProfile("amd", "AMD Custom APU 0932", "Steam Deck", (deck_gpu,), "gamescope")
    assert recommend(deck) == {}  # the frame cap is the user's choice, never recommended
    arc = Gpu("intel", "xe", "0000:03:00.0", "Arc B580", False, True, "arc")
    assert [recommended_upscaler(g) for g in (rtx, arc, deck_gpu, None)] == ["dlss", "xess", "fsr3", "auto"]


def test_presets_window_follows_the_gpu_the_game_runs_on() -> None:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QToolButton, QWidget

    from deckinstall.hardware import Gpu, HardwareProfile
    from deckinstall.i18n import tr
    from deckinstall.ui_dialogs import launch_presets_dialog as lpd

    app = QApplication.instance() or QApplication([])
    vega = Gpu("amd", "amdgpu", "a", "Radeon Vega", True, True, "gcn", 512)
    rtx = Gpu("nvidia", "nvidia", "b", "RTX 3050", False, False, "rtx")
    laptop = HardwareProfile("amd", "", "", (rtx, vega), "wayland", "595.99")
    parent = QWidget()
    seen: dict[str, object] = {}

    def inspect() -> None:
        dlg = QApplication.activeModalWidget()
        if dlg is None:
            QTimer.singleShot(10, inspect)
            return
        next(b for b in dlg.findChildren(QToolButton) if b.text() == tr("launch.more_options")).click()
        boxes = {c.text(): c for c in dlg.findChildren(QCheckBox)}
        nvapi_off, as_amd = boxes[tr("opt.disable_nvapi")], boxes[tr("opt.hide_nvidia_gpu")]
        assert tr("opt.wined3d") in boxes and not any("DLSS" in text for text in boxes)
        gpu = dlg.findChild(QComboBox, "gameGpu")
        seen["on_vega"] = (not nvapi_off.isHidden(), not as_amd.isHidden())
        gpu.setCurrentIndex(gpu.findData(True))
        seen["on_rtx"] = (not nvapi_off.isHidden(), nvapi_off.isEnabled(), not as_amd.isHidden())
        dlg.reject()

    try:
        with mock.patch.object(lpd, "hardware", return_value=laptop):
            QTimer.singleShot(0, inspect)
            res = dialog_hosts.open_launch_presets_dialog(
                mock.Mock(), "Game", "standalone", "", "", parent=parent
            )
        assert res is None
        assert seen["on_vega"] == (False, False)  # NVIDIA options on the AMD GPU: hidden
        assert seen["on_rtx"] == (True, True, True)  # sent to the RTX: the NVIDIA options appear
    finally:
        parent.deleteLater()
        app.processEvents()


def test_dxvk_config_preserves_custom_entries_and_toggles() -> None:
    from deckinstall.launch_presets import apply_presets, migrate_launch_options, parse_presets

    mine = "DXVK_CONFIG='dxgi.syncInterval=0' %command% -dx11"
    opts = apply_presets(mine, {}, winedlloverrides="", vendor_amd=True)
    assert opts == (
        "PROTON_LOCAL_SHADER_CACHE=1 DXVK_CONFIG='dxgi.syncInterval=0;dxgi.customVendorId=1002' %command% -dx11"
    )
    state = parse_presets(opts)
    assert state["vendor_amd"] and state["dxvk_custom"] == ["dxgi.syncInterval=0"]
    assert apply_presets(opts, vendor_amd=False) == (
        "PROTON_LOCAL_SHADER_CACHE=1 DXVK_CONFIG=dxgi.syncInterval=0 %command% -dx11"
    )
    old = "PROTON_ENABLE_NVAPI=1 DXVK_ENABLE_NVAPI=1 gamemoderun %command% -x"
    assert migrate_launch_options(old) == "PROTON_LOCAL_SHADER_CACHE=1 gamemoderun %command% -x"
    assert migrate_launch_options("gamemoderun %command%") == "gamemoderun %command%"
    old_cap = (
        "DXVK_CONFIG='dxgi.syncInterval=0;dxgi.maxFrameRate=60;d3d9.maxFrameRate=60' "
        "VKD3D_FRAME_RATE=60 DXVK_FRAME_RATE=60 MANGOHUD=1 MANGOHUD_CONFIG=fps_limit=60 %command%"
    )
    migrated = migrate_launch_options(old_cap)
    assert "maxFrameRate" not in migrated and "VKD3D_FRAME_RATE" not in migrated
    assert "DXVK_FRAME_RATE" not in migrated and "fps_limit=" not in migrated
    assert "dxgi.syncInterval=0" in migrated and "MANGOHUD=1" in migrated


def test_load_last_launch_prefs_strips_removed_fps_and_gamemode() -> None:
    from types import SimpleNamespace

    from deckinstall.ui import MainWindow

    saved = {
        "last_launch_opts/has_saved": True,
        "last_launch_opts/presets": (
            'DXVK_CONFIG="dxgi.maxFrameRate=40;d3d9.maxFrameRate=40" '
            "VKD3D_FRAME_RATE=40 MANGOHUD=1 gamemoderun %command%"
        ),
    }
    fake_win = SimpleNamespace(settings=SimpleNamespace(value=saved.get))
    opts = MainWindow._load_last_launch_prefs(fake_win)  # type: ignore[arg-type]
    assert "MANGOHUD=1" in opts
    assert "gamemoderun" not in opts
    assert "VKD3D_FRAME_RATE" not in opts
    assert "maxFrameRate" not in opts


def test_launch_presets_exact_mangohud_preset_and_app_updater_closes_response(tmp_path: Path) -> None:
    st10 = launch_presets.parse_presets("MANGOHUD=1 MANGOHUD_CONFIG=preset=10,position=top-right %command%")
    assert st10["mh_level"] == 0
    assert st10["mh_position"] == "top-right"

    st3 = launch_presets.parse_presets("MANGOHUD=1 MANGOHUD_CONFIG=preset=1 MANGOHUD_CONFIG=preset=3,position=top-left %command%")
    assert st3["mh_level"] == 3
    assert st3["mh_position"] == "top-left"

    fake_resp = mock.MagicMock()
    fake_resp.json.return_value = {"tag_name": "v0.0.1", "assets": [], "body": "", "html_url": "https://github.com/murilogiatti/DeckInstall/releases"}
    with (
        mock.patch.object(app_updater, "_request_github_with_validated_redirects", return_value=fake_resp),
        mock.patch.object(app_updater, "get_running_appimage", return_value=None),
    ):
        info = app_updater.check_app_update()
    fake_resp.close.assert_called_once()
    assert info.latest_version == "0.0.1"


def test_mangohud_wrapper_survives_preset_changes() -> None:
    options = "MANGOHUD_CONFIG=preset=3 mangohud %command%"
    assert launch_presets.parse_presets(options)["mangohud"]
    assert "mangohud %command%" in launch_presets.apply_presets(options, no_fsync=True)
    assert launch_presets.apply_presets(options, mangohud=False) == "PROTON_LOCAL_SHADER_CACHE=1 %command%"


class TestLaunchPresetsNewFeatures(unittest.TestCase):
    # 5. legacy LSFG tokens in existing launch options are preserved untouched
    def test_apply_launch_presets_preserves_legacy_lsfg_tokens(self) -> None:
        preserved = apply_launch_presets(
            "ENABLE_LSFG=1 LSFG_MULTIPLIER=2 lsfg-vk %command% -dx11",
            gamemode=False,
            mangohud=True,
            wined3d=False,
            no_fsync=False,
        )
        self.assertIn("ENABLE_LSFG=1", preserved)
        self.assertIn("LSFG_MULTIPLIER=2", preserved)
        self.assertIn("lsfg-vk", preserved)
        self.assertIn("MANGOHUD=1", preserved)
        self.assertTrue(preserved.endswith("%command% -dx11"))


class TestLaunchPresetsRegressions(unittest.TestCase):
    def test_apply_launch_presets_keeps_lsfg_vk_before_command_and_preserves_winedlloverrides_when_none(
        self,
    ) -> None:
        from deckinstall import steam_vdf

        res1 = steam_vdf.apply_launch_presets(
            "lsfg-vk --flag",
            gamemode=False,
            mangohud=False,
            wined3d=False,
            no_fsync=False,
            winedlloverrides=None,
        )
        self.assertEqual(res1, "lsfg-vk %command% --flag")

        res2 = steam_vdf.apply_launch_presets(
            "WINEDLLOVERRIDES=dxgi=n,b lsfg-vk %command% --flag",
            gamemode=True,
            mangohud=False,
            wined3d=False,
            no_fsync=False,
            winedlloverrides=None,
        )
        tokens = res2.split()
        cmd_idx = tokens.index("%command%")
        self.assertIn("WINEDLLOVERRIDES=dxgi=n,b", tokens[:cmd_idx])
        self.assertIn("lsfg-vk", tokens[:cmd_idx])
        self.assertIn("gamemoderun", tokens[:cmd_idx])
        self.assertEqual(tokens[cmd_idx + 1 :], ["--flag"])
