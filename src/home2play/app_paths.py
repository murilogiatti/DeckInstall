"""Per-user paths and compatibility with DeckInstall installations."""

from __future__ import annotations

import errno
import fcntl
import logging
import os
import shutil
import tempfile
from collections.abc import Mapping
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING

from . import __app_name__

if TYPE_CHECKING:
    from PySide6.QtCore import QSettings

_LEGACY_NAME = "DeckInstall"
_CONFIG = ("XDG_CONFIG_HOME", ".config")
_DATA = ("XDG_DATA_HOME", ".local/share")
_STATE = ("XDG_STATE_HOME", ".local/state")
_CACHE = ("XDG_CACHE_HOME", ".cache")
_warned_env: set[str] = set()
_warned_collisions: set[Path] = set()
_env_lock = Lock()
_LOG = logging.getLogger(__name__)


def _base(location: tuple[str, str], home: Path | None = None) -> Path:
    var, relative = location
    value = os.environ.get(var, "").strip() if home is None else ""
    return Path(value).expanduser() if value else (home or Path.home()) / relative


def _app_dir(base: Path) -> Path:
    legacy = base / _LEGACY_NAME
    current = base / __app_name__
    if not os.path.lexists(current) and not legacy.is_symlink() and legacy.is_dir():
        return legacy
    return current


def config_dir(*, home: Path | None = None) -> Path:
    return _app_dir(_base(_CONFIG, home))


def data_dir(*, home: Path | None = None) -> Path:
    return _app_dir(_base(_DATA, home))


def state_dir() -> Path:
    return _app_dir(_base(_STATE))


def cache_dir(*, home: Path | None = None) -> Path:
    return _app_dir(_base(_CACHE, home))


def runtime_dir(base: Path) -> Path:
    return base / __app_name__


def formerly_fixed_path(current: Path, default: Path) -> Path:
    """Keep finding resources that older releases stored under HOME even with custom XDG roots."""
    if current != default and not os.path.lexists(current) and os.path.lexists(default):
        return default
    return current


def settings_file() -> Path:
    return config_dir() / f"{__app_name__}.conf"


def open_settings(factory: type[QSettings]) -> QSettings:
    target = settings_file()
    if target.parent.name == __app_name__:
        return factory(__app_name__, __app_name__)
    from PySide6.QtCore import QSettings

    return factory(str(target), QSettings.Format.NativeFormat)


def _warn_directory_collision(legacy: Path, current: Path) -> None:
    if current not in _warned_collisions:
        _warned_collisions.add(current)
        _LOG.warning("Keeping %s and %s because the destination already contains data", legacy, current)


def _migrate_directory(base: Path) -> None:
    legacy = base / _LEGACY_NAME
    current = base / __app_name__
    if legacy.is_symlink() or not legacy.is_dir():
        return
    try:
        fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY)
        try:
            # Lock the parent so another startup cannot remove an already migrated empty directory.
            fcntl.flock(fd, fcntl.LOCK_EX)
            if legacy.is_symlink() or not legacy.is_dir():
                return
            try:
                current.rmdir()
            except FileNotFoundError:
                pass
            except OSError as exc:
                if exc.errno in (errno.ENOTEMPTY, errno.EEXIST, errno.ENOTDIR):
                    _warn_directory_collision(legacy, current)
                    return
                raise
            os.rename(legacy, current)
            try:
                legacy.symlink_to(current.name, target_is_directory=True)
            except OSError as exc:
                _LOG.warning("Could not link %s to %s: %s", legacy, current, exc)
        finally:
            os.close(fd)
    except OSError as exc:
        if not current.is_dir() or (legacy.is_dir() and not legacy.is_symlink()):
            _LOG.warning("Could not move %s to %s: %s", legacy, current, exc)


def _migrate_settings() -> None:
    target = settings_file()
    unmigrated = target.parent.with_name(_LEGACY_NAME)
    if os.path.lexists(target) or (
        target.parent.name == __app_name__ and not unmigrated.is_symlink() and unmigrated.is_dir()
    ):
        return
    old_name = f"{_LEGACY_NAME}.conf"
    for source in dict.fromkeys((
        target.with_name(old_name),
        _base(_CONFIG) / _LEGACY_NAME / old_name,
        config_dir(home=Path.home()) / old_name,
        _base(_CONFIG, Path.home()) / _LEGACY_NAME / old_name,
    )):
        if not source.is_file():
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=target.parent) as temporary:
                with source.open("rb") as old_file:
                    shutil.copyfileobj(old_file, temporary)
                temporary.flush()
                os.link(temporary.name, target)
        except FileExistsError:
            pass  # Another startup already published the settings.
        except OSError as exc:
            _LOG.warning("Could not copy settings from %s to %s: %s", source, target, exc)
        return


def app_dir_pairs(*, data_only: bool = False) -> list[tuple[Path, Path]]:
    """Return the legacy and current paths at every location the app used."""
    home = Path.home()
    locations = (_DATA,) if data_only else (_CONFIG, _DATA, _STATE, _CACHE)
    # Some older paths ignored the XDG overrides and were always relative to HOME.
    bases = dict.fromkeys(_base(location, root) for location in locations for root in (None, home))
    return [(base / _LEGACY_NAME, base / __app_name__) for base in bases]


def migrate_legacy_dirs() -> None:
    """Move each legacy directory and retain the original path as a symlink."""
    for _legacy, current in app_dir_pairs():
        _migrate_directory(current.parent)
    _migrate_settings()


def env(name: str, environ: Mapping[str, str] | None = None) -> str:
    """Get a HOME2PLAY_ setting, with a one-time warning when using its old name."""
    values = os.environ if environ is None else environ
    suffix = name.removeprefix("HOME2PLAY_")
    current = f"HOME2PLAY_{suffix}"
    legacy = f"DECKINSTALL_{suffix}"
    value = values.get(current)
    if value is not None:
        return value
    value = values.get(legacy)
    if value is None:
        return ""
    with _env_lock:
        if legacy not in _warned_env:
            _warned_env.add(legacy)
            _LOG.warning("%s is deprecated; use %s", legacy, current)
    return value


def _is_appimage_link(target: Path, appimage: Path | None, *, name: str) -> bool:
    filename = target.name.lower()
    if target == appimage or (
        filename.startswith((f"{name}-", f"{name}.")) and filename.endswith(".appimage")
    ):
        return True
    if filename != name or not target.is_file():
        return False
    # An extensionless AppImage is valid, but an unrelated script may have the same basename.
    try:
        with target.open("rb") as stream:
            header = stream.read(11)
    except OSError:
        return False
    return header.startswith(b"\x7fELF") and header[8:] in (b"AI\x01", b"AI\x02")


def _replace_command_link(link: Path, expected: Path, target: Path) -> None:
    with tempfile.TemporaryDirectory(dir=link.parent) as temporary:
        replacement = Path(temporary) / link.name
        replacement.symlink_to(target)
        if link.is_symlink() and link.readlink() == expected:
            os.replace(replacement, link)


def migrate_command_link(appimage: Path | None) -> None:
    """Install the AppImage command and retain an existing DeckInstall alias."""
    bin_dir = Path.home() / ".local" / "bin"
    legacy = bin_dir / "deckinstall"
    current = bin_dir / __app_name__
    try:
        target = legacy.readlink() if legacy.is_symlink() else None
        managed_legacy = target is not None and _is_appimage_link(bin_dir / target, appimage, name=legacy.name)
        install_target = appimage or (target if managed_legacy else None)
        if install_target is None:
            return
        bin_dir.mkdir(parents=True, exist_ok=True)
        try:
            current.symlink_to(install_target)
        except FileExistsError:
            if not current.is_symlink():
                return
            current_link = current.readlink()
            current_target = Path(os.path.abspath(bin_dir / current_link))
            if current_target != Path(os.path.abspath(bin_dir / install_target)):
                if not any(
                    _is_appimage_link(current_target, appimage, name=name) for name in (current.name, legacy.name)
                ):
                    return
                if appimage is not None:
                    _replace_command_link(current, current_link, appimage)
        if managed_legacy and target is not None:
            _replace_command_link(legacy, target, Path(current.name))
    except OSError as exc:
        _LOG.warning("Could not prepare command link %s: %s", current, exc)
