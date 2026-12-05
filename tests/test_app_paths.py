from __future__ import annotations

import errno
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from PySide6.QtCore import QSettings

from home2play import app_paths, cli, library

_DIRS = {
    "XDG_CONFIG_HOME": (".config", app_paths.config_dir),
    "XDG_DATA_HOME": (".local/share", app_paths.data_dir),
    "XDG_STATE_HOME": (".local/state", app_paths.state_dir),
    "XDG_CACHE_HOME": (".cache", app_paths.cache_dir),
}


@pytest.mark.parametrize("custom_xdg", [False, True])
def test_migrate_all_app_dirs_is_idempotent(tmp_path, monkeypatch, custom_xdg):
    dirs = []
    for env_name, (relative, app_dir) in _DIRS.items():
        if custom_xdg:
            base = tmp_path / env_name
            monkeypatch.setenv(env_name, str(base))
        else:
            base = Path.home() / relative
            monkeypatch.delenv(env_name)
        legacy, current = base / "DeckInstall", base / "home2play"
        legacy.mkdir(parents=True)
        (legacy / "payload").write_bytes(env_name.encode())
        dirs.append((legacy, current, app_dir, env_name.encode(), legacy.stat().st_ino))

    for _ in range(2):
        app_paths.migrate_legacy_dirs()
        for legacy, current, app_dir, payload, inode in dirs:
            assert app_dir() == current and current.stat().st_ino == inode
            assert legacy.is_symlink() and legacy.resolve() == current
            assert (current / "payload").read_bytes() == payload == (legacy / "payload").read_bytes()


def test_migration_leaves_existing_destination_and_legacy_symlink_untouched(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    legacy = tmp_path / "data" / "DeckInstall"
    current = tmp_path / "data" / "home2play"
    for folder in (legacy, current):
        folder.mkdir(parents=True)
        (folder / "payload").write_text(folder.name)
    other = tmp_path / "other"
    other.mkdir()
    cache_link = tmp_path / "cache" / "DeckInstall"
    cache_link.parent.mkdir()
    cache_link.symlink_to(other)

    app_paths.migrate_legacy_dirs()
    app_paths.migrate_legacy_dirs()

    assert len(caplog.records) == 1
    assert str(legacy) in caplog.text and str(current) in caplog.text

    assert app_paths.data_dir() == current
    assert not legacy.is_symlink()
    assert (legacy / "payload").read_text() == "DeckInstall"
    assert (current / "payload").read_text() == "home2play"
    assert cache_link.readlink() == other
    assert not app_paths.cache_dir().exists()


def test_migration_replaces_existing_empty_destination(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    legacy = tmp_path / "DeckInstall"
    current = tmp_path / "home2play"
    legacy.mkdir()
    current.mkdir()
    (legacy / "payload").write_text("preserved")
    source_inode = legacy.stat().st_ino

    app_paths.migrate_legacy_dirs()

    assert legacy.is_symlink() and legacy.resolve() == current
    assert current.stat().st_ino == source_inode
    assert (current / "payload").read_text() == "preserved"


def test_rename_failure_keeps_using_legacy_dir(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    legacy = tmp_path / "DeckInstall"
    legacy.mkdir()
    (legacy / "deckinstall.log").write_text("old log\n")

    def fail_rename(source, destination):
        raise OSError(errno.EXDEV, "cross-device link")

    monkeypatch.setattr(os, "rename", fail_rename)
    app_paths.migrate_legacy_dirs()

    assert cli._data_log_dir() == legacy
    assert not (tmp_path / "home2play").exists()
    assert (app_paths.data_dir() / "deckinstall.log").read_text() == "old log\n"
    assert "cross-device link" in caplog.text


def test_concurrent_directory_and_settings_migration(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    legacy = tmp_path / "DeckInstall"
    legacy.mkdir()
    payload = b"[General]\nlanguage=pt_BR\n"
    (legacy / "DeckInstall.conf").write_bytes(payload)

    rendezvous = Barrier(2)

    def migrate_together():
        rendezvous.wait(timeout=5)
        app_paths.migrate_legacy_dirs()

    (tmp_path / "home2play").mkdir()
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(migrate_together) for _ in range(2)]
        for attempt in attempts:
            attempt.result(timeout=10)

    current = tmp_path / "home2play"
    assert legacy.is_symlink() and legacy.resolve() == current
    assert (current / "DeckInstall.conf").read_bytes() == payload
    assert (current / "home2play.conf").read_bytes() == payload
    assert not caplog.records


def test_qsettings_are_copied_once_and_used_by_qt(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    legacy = tmp_path / "DeckInstall"
    legacy.mkdir()
    old = legacy / "DeckInstall.conf"
    old.write_text("[General]\nlanguage=pt_BR\n")

    app_paths.migrate_legacy_dirs()
    new = tmp_path / "home2play" / "home2play.conf"
    assert new.read_bytes() == old.read_bytes()
    settings = app_paths.open_settings(QSettings)
    assert Path(settings.fileName()) == new
    assert settings.value("language") == "pt_BR"
    settings.setValue("language", "en")
    settings.sync()
    app_paths.migrate_legacy_dirs()
    assert QSettings(str(new), QSettings.Format.NativeFormat).value("language") == "en"
    assert old.read_text() == "[General]\nlanguage=pt_BR\n"


def test_env_prefers_new_name_even_when_empty_and_warns_once(monkeypatch, caplog):
    monkeypatch.setattr(app_paths, "_warned_env", set())
    monkeypatch.setenv("DECKINSTALL_GAMES_DIR", "/old")
    monkeypatch.setenv("HOME2PLAY_GAMES_DIR", "/new")
    assert app_paths.env("GAMES_DIR") == "/new"
    monkeypatch.setenv("HOME2PLAY_GAMES_DIR", "")
    assert app_paths.env("GAMES_DIR") == ""
    assert not caplog.records
    monkeypatch.delenv("HOME2PLAY_GAMES_DIR")
    assert app_paths.env("GAMES_DIR") == app_paths.env("GAMES_DIR") == "/old"
    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [
        (logging.WARNING, "DECKINSTALL_GAMES_DIR is deprecated; use HOME2PLAY_GAMES_DIR"),
    ]


@pytest.mark.parametrize("managed", [True, False])
def test_migrate_installed_command_link(managed):
    bin_dir = Path.home() / ".local/bin"
    bin_dir.mkdir(parents=True)
    target = Path.home() / ("DeckInstall-1.0.AppImage" if managed else "other-tool")
    target.touch()
    legacy, current = bin_dir / "deckinstall", bin_dir / "home2play"
    legacy.symlink_to(target)

    for _ in range(2):
        app_paths.migrate_command_link(None)

    if managed:
        assert legacy.readlink() == Path("home2play")
        assert current.resolve() == legacy.resolve() == target
    else:
        assert legacy.readlink() == target
        assert not current.is_symlink()


@pytest.mark.parametrize("name", ["home2play", "DeckInstall"])
def test_discovers_libraries_with_both_names(tmp_path, name):
    disk = tmp_path / "disk"
    lib = library.ensure_library(disk / name)
    found = library.discover_libraries(mount_points=[disk])
    assert [(item.id, item.root) for item in found] == [(lib.id, disk / name)]


def test_creating_library_reuses_deckinstall_on_same_disk(tmp_path):
    disk = tmp_path / "disk"
    legacy = library.ensure_library(disk / "DeckInstall")
    requested = disk / "home2play"
    assert library.library_root_on_disk(disk) == legacy.root
    assert library.ensure_library(requested) == legacy
    assert not requested.exists()


def test_appimage_installs_command_without_creating_legacy_link(tmp_path):
    appimage = tmp_path / "My AppImage"
    appimage.touch()
    bin_dir = Path.home() / ".local/bin"

    app_paths.migrate_command_link(appimage)

    assert (bin_dir / "home2play").readlink() == appimage
    assert not (bin_dir / "deckinstall").is_symlink()


def test_cli_migrates_before_configuring_logging(monkeypatch):
    legacy = app_paths.data_dir().with_name("DeckInstall")
    legacy.mkdir(parents=True)
    (legacy / "old-data").touch()
    monkeypatch.setattr(cli, "_PATHS_INITIALIZED", False)

    def logging_after_migration():
        assert legacy.is_symlink()
        assert (app_paths.data_dir() / "old-data").is_file()
        raise SystemExit(0)

    monkeypatch.setattr(cli, "configure_logging", logging_after_migration)
    with pytest.raises(SystemExit) as error:
        cli.run([])
    assert error.value.code == 0


def test_discovers_both_internal_libraries_when_they_coexist(monkeypatch):
    monkeypatch.setattr(library, "INTERNAL_ROOT", None)
    home = Path.home()
    legacy = library.ensure_library(home / "DeckInstall", internal=True)
    current = library.ensure_library(home / "home2play", internal=True)

    assert library.internal_library_root() == current.root
    assert set(library.internal_library_roots()) == {legacy.root, current.root}
    assert set(library.discover_libraries(mount_points=[])) == {legacy, current}


@pytest.mark.parametrize("previous", ["home2play-1.0.AppImage", "DeckInstall-1.0.AppImage", "other-tool", None])
def test_appimage_replaces_only_an_existing_managed_command(tmp_path, previous):
    bin_dir = Path.home() / ".local/bin"
    bin_dir.mkdir(parents=True)
    current = bin_dir / "home2play"
    if previous is not None:
        (bin_dir / previous).touch()
        current.symlink_to(previous)
    else:
        current.write_text("my command")
    appimage = tmp_path / "home2play-2.0.AppImage"
    appimage.touch()

    app_paths.migrate_command_link(appimage)

    if previous is None:
        assert not current.is_symlink() and current.read_text() == "my command"
    elif previous == "other-tool":
        assert current.readlink() == Path(previous)
    else:
        assert current.readlink() == appimage


@pytest.mark.parametrize("is_appimage", [False, True])
def test_extensionless_command_target_requires_an_appimage_header(tmp_path, is_appimage):
    bin_dir = Path.home() / ".local/bin"
    bin_dir.mkdir(parents=True)
    previous = tmp_path / "home2play"
    previous.write_bytes(b"\x7fELF\x02\x01\x01\x00AI\x02" if is_appimage else b"#!/bin/sh\n")
    current = bin_dir / "home2play"
    current.symlink_to(previous)
    appimage = tmp_path / "home2play-2.0.AppImage"
    appimage.touch()

    app_paths.migrate_command_link(appimage)

    assert current.readlink() == (appimage if is_appimage else previous)


def test_conflicting_config_dirs_leave_legacy_settings_in_place(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    legacy = tmp_path / "DeckInstall"
    current = tmp_path / "home2play"
    legacy.mkdir()
    current.mkdir()
    old_settings = legacy / "DeckInstall.conf"
    old_settings.write_text("[General]\nlanguage=pt_BR\n")
    (current / "data").write_text("existing data")

    app_paths.migrate_legacy_dirs()

    assert not legacy.is_symlink()
    assert old_settings.read_text() == "[General]\nlanguage=pt_BR\n"
    assert [path.name for path in current.iterdir()] == ["data"]
