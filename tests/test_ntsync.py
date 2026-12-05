from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from deckinstall import doctor, system_changes
from deckinstall import runtime_manager as runtime
from deckinstall.launch_presets import apply_presets, parse_presets
from deckinstall.remove_all import SYSTEM_CHANGES, execute, plan
from deckinstall.standalone import _parse_launch_tokens


def test_ntsync_detection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    device = tmp_path / "dev/ntsync"
    loaded = tmp_path / "sys/module/ntsync"
    modules = tmp_path / "lib/modules"
    monkeypatch.setattr(runtime, "_NTSYNC_DEVICE", device)
    monkeypatch.setattr(runtime, "_NTSYNC_MODULE", loaded)
    monkeypatch.setattr(runtime, "_KERNEL_MODULES", modules)
    monkeypatch.setattr(runtime.platform, "release", lambda: "current")

    assert runtime.check_ntsync() == "unsupported"
    (modules / "current").mkdir(parents=True)
    (modules / "current/modules.dep").write_text("kernel/drivers/misc/ntsyncx.ko.zst:\n")
    assert runtime.check_ntsync() == "unsupported"  # another module whose name starts the same
    (modules / "current/modules.dep").write_text("kernel/drivers/misc/ntsync.ko.zst:\n")
    assert runtime.check_ntsync() == "available"
    report = {"system": doctor._system()}
    assert {"name": "ntsync", "status": "info", "detail": "available"} in report["system"]
    assert "ntsync: available" in doctor.format_text(report)
    (modules / "current/modules.dep").unlink()
    (modules / "current/modules.builtin").write_text("kernel/drivers/misc/ntsync.ko\n")
    assert runtime.check_ntsync() == "available"  # built into the kernel
    (modules / "current/modules.builtin").unlink()
    loaded.mkdir(parents=True)
    assert runtime.check_ntsync() == "available"  # loaded, but udev has not made the node

    device.parent.mkdir()
    device.touch()  # a regular file is not the device
    assert runtime.check_ntsync() == "available"
    monkeypatch.setattr(runtime.stat, "S_ISCHR", lambda _mode: True)

    access = False

    def can_access(path: Path, mode: int) -> bool:
        assert path == device
        assert mode == os.R_OK | os.W_OK
        return access

    monkeypatch.setattr(runtime.os, "access", can_access)
    assert runtime.check_ntsync() == "no_access"
    access = True
    assert runtime.check_ntsync() == "active"


@pytest.mark.parametrize("foreign", ["modules", "udev", "symlink", ""])
def test_enable_ntsync_script_and_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, foreign: str
) -> None:
    module_conf = tmp_path / "modules" / "deckinstall-ntsync.conf"
    udev_rule = tmp_path / "udev" / "60-deckinstall-ntsync.rules"
    module_conf.parent.mkdir()
    udev_rule.parent.mkdir()
    other = tmp_path / "other"
    other.write_text("# configuration by another app\n")
    if foreign == "modules":
        module_conf.write_text(other.read_text())
    elif foreign == "udev":
        udev_rule.write_text(other.read_text())
    elif foreign == "symlink":
        udev_rule.symlink_to(other)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(runtime, "_NTSYNC_MODULE_CONF", str(module_conf))
    monkeypatch.setattr(runtime, "_NTSYNC_UDEV_RULE", str(udev_rule))
    monkeypatch.setattr(runtime, "is_immutable_os", lambda: False)
    monkeypatch.setattr(runtime.shutil, "which", lambda name: "/fake/pkexec")

    real_run = subprocess.run
    commands = tmp_path / "commands"

    def run_shell(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        assert args[:3] == ["/fake/pkexec", "sh", "-c"]
        stub = (
            f'udevadm() {{ echo "udevadm $*" >> "{commands}"; }}\n'
            f'modprobe() {{ echo "modprobe $*" >> "{commands}"; }}\n'
        )
        return real_run(["sh", "-c", stub + args[3]], capture_output=True, text=True)

    monkeypatch.setattr(runtime.subprocess, "run", run_shell)
    ok, output = runtime.enable_ntsync(confirmed=True)
    changes = system_changes.list_changes()
    if foreign:
        assert not ok and "refusing to replace" in output
        assert other.read_text() == "# configuration by another app\n"
        assert not changes and not commands.exists()
        if foreign == "modules":
            assert module_conf.read_text() == other.read_text()
            assert not udev_rule.exists()
        else:
            assert not module_conf.exists()
            assert udev_rule.read_text() == other.read_text()
            assert udev_rule.is_symlink() == (foreign == "symlink")
        return

    assert ok, output
    assert module_conf.read_text() == "# Written by DeckInstall to enable NTSync\nntsync\n"
    assert udev_rule.read_text() == '# Written by DeckInstall to enable NTSync\nKERNEL=="ntsync", MODE="0666"\n'
    assert commands.read_text().splitlines() == [
        "udevadm control --reload",
        "modprobe ntsync",
        "udevadm trigger --action=add --sysname-match=ntsync --settle",
    ]
    assert runtime.enable_ntsync(confirmed=True)[0]  # DeckInstall's own files can be refreshed.
    changes = system_changes.list_changes()
    assert len(changes) == 1
    change = changes[0]
    assert change["kind"] == system_changes.KIND_NTSYNC
    assert change["needs_root"] is True
    assert change["target"] == f"{module_conf}, {udev_rule}"
    assert change["undo"] == f"sudo rm -f -- {module_conf} {udev_rule}"
    parts = [part for part in plan() if part.key == SYSTEM_CHANGES]
    assert execute(parts).root_commands == [change["undo"]]


def test_ntsync_preset_rewrites_steam_options_and_standalone_environment() -> None:
    options = "CUSTOM=1 %command% -dx11"
    disabled = apply_presets(options, no_ntsync=True)
    assert disabled.split().count("PROTON_NO_NTSYNC=1") == 1
    assert parse_presets(disabled)["no_ntsync"]
    assert dict(_parse_launch_tokens(disabled)[0])["PROTON_NO_NTSYNC"] == "1"

    enabled = apply_presets(disabled, no_ntsync=False)
    assert "PROTON_NO_NTSYNC=" not in enabled
    assert not parse_presets(enabled)["no_ntsync"]
    assert "PROTON_NO_NTSYNC" not in dict(_parse_launch_tokens(enabled)[0])
    assert "CUSTOM=1" in enabled and enabled.endswith("%command% -dx11")


def test_enable_ntsync_guards_and_partial_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    ran: list[list[str]] = []

    def fake_run(args: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        ran.append(args)
        return subprocess.CompletedProcess(args, 4, "", "modprobe: FATAL: Module ntsync not found")

    monkeypatch.setattr(runtime.subprocess, "run", fake_run)
    monkeypatch.setattr(runtime, "is_immutable_os", lambda: False)
    monkeypatch.setattr(runtime.shutil, "which", lambda name: "/fake/pkexec")
    assert runtime.enable_ntsync()[0] is False and not ran  # needs the user's confirmation

    monkeypatch.setattr(runtime, "is_immutable_os", lambda: True)
    assert runtime.enable_ntsync(confirmed=True)[0] is False and not ran

    monkeypatch.setattr(runtime, "is_immutable_os", lambda: False)
    monkeypatch.setattr(runtime.shutil, "which", lambda name: None)
    ok, message = runtime.enable_ntsync(confirmed=True)
    assert not ok and not ran and "sudo sh -c" in message and "modules-load.d" in message

    monkeypatch.setattr(runtime.shutil, "which", lambda name: "/fake/pkexec")
    ok, message = runtime.enable_ntsync(confirmed=True)
    assert not ok and "Module ntsync not found" in message
    # The files were written before the kernel step failed, so they stay listed for removal.
    assert [c["kind"] for c in system_changes.list_changes()] == [system_changes.KIND_NTSYNC]
