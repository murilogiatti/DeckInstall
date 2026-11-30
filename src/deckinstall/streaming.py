"""Game streaming helpers: detect Sunshine/Apollo and Moonlight, export games to Sunshine.

DeckInstall only touches Sunshine apps it created itself (entries carrying ``deckinstall_id``);
every other app in ``apps.json`` is kept exactly as the user left it.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from collections.abc import Iterable
from pathlib import Path

DECKINSTALL_ID_KEY = "deckinstall_id"
MOONLIGHT_FLATPAK_ID = "com.moonlight_stream.Moonlight"
SUNSHINE_FLATPAK_ID = "dev.lizardbyte.app.Sunshine"
_MOONLIGHT_BINARIES = ("moonlight", "moonlight-qt")


def sunshine_apps_json_candidates(home: Path | None = None) -> list[Path]:
    """Where Sunshine (and its fork Apollo) keep apps.json: native first, then Flatpak."""
    home = home or Path.home()
    return [
        home / ".config" / "sunshine" / "apps.json",
        home / ".var" / "app" / SUNSHINE_FLATPAK_ID / "config" / "sunshine" / "apps.json",
    ]


def find_sunshine_apps_json(home: Path | None = None) -> Path | None:
    """The apps.json of an installed Sunshine/Apollo, or None.

    An existing apps.json wins; otherwise an existing config dir (Sunshine installed but
    no apps saved yet) gives the path where apps.json would be created.
    """
    candidates = sunshine_apps_json_candidates(home)
    for path in candidates:
        if path.is_file():
            return path
    for path in candidates:
        if path.parent.is_dir():
            return path
    return None


def detect_moonlight(home: Path | None = None) -> str | None:
    """How Moonlight is installed: a binary name on PATH, the Flatpak id, or None."""
    for name in _MOONLIGHT_BINARIES:
        if shutil.which(name):
            return name
    home = home or Path.home()
    flatpak_roots = (
        home / ".local" / "share" / "flatpak" / "app",
        Path("/var/lib/flatpak/app"),
    )
    if any((root / MOONLIGHT_FLATPAK_ID).is_dir() for root in flatpak_roots):
        return MOONLIGHT_FLATPAK_ID
    return None


def build_sunshine_entry(
    game_id: str | int, name: str, command: str, cover_path: str | Path = ""
) -> dict[str, str]:
    """One Sunshine app entry, tagged with ``deckinstall_id`` so later exports can update it."""
    game_key = str(game_id).strip()
    if not game_key:
        raise ValueError("game_id must not be empty")
    if not str(name).strip() or not str(command).strip():
        raise ValueError("name and command must not be empty")
    entry = {"name": str(name), "cmd": str(command)}
    if str(cover_path):
        entry["image-path"] = str(cover_path)
    entry[DECKINSTALL_ID_KEY] = game_key
    return entry


def format_sunshine_snippet(
    game_id: str | int, name: str, command: str, cover_path: str | Path = ""
) -> str:
    """A ready-to-paste JSON object for Sunshine's apps.json (or its web UI)."""
    entry = build_sunshine_entry(game_id, name, command, cover_path)
    return json.dumps(entry, indent=2, ensure_ascii=False)


def _atomic_write_text(path: Path, text: str, mode: int | None) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def export_to_sunshine(
    apps_json_path: str | Path, entries: Iterable[dict[str, str]]
) -> tuple[int, Path | None]:
    """Merge DeckInstall entries into Sunshine's apps.json.

    Returns (entries written, backup path or None when there was no apps.json yet).
    Refuses symlinks, backs up to ``apps.json.bak``, keeps every app without
    ``deckinstall_id`` untouched and in place, replaces DeckInstall apps with the same id
    and appends new ones. The file is written atomically (temp file + ``os.replace``).
    """
    path = Path(apps_json_path)
    backup_path = path.with_name(path.name + ".bak")
    for p in (path, backup_path):
        if p.is_symlink():
            raise ValueError(f"Refusing to write through a symlink: {p}")

    new_entries: dict[str, dict[str, str]] = {}
    for entry in entries:
        game_key = str(entry.get(DECKINSTALL_ID_KEY, "")).strip()
        if not game_key:
            raise ValueError(f"Entry without {DECKINSTALL_ID_KEY}: {entry!r}")
        new_entries[game_key] = dict(entry)
    if not new_entries:
        return 0, None

    mode: int | None = None
    backup: Path | None = None
    if path.exists():
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data.get("apps", []), list):
            raise ValueError(f"Unexpected Sunshine apps.json layout: {path}")
        mode = path.stat().st_mode & 0o7777
        _atomic_write_text(backup_path, raw, mode)
        backup = backup_path
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"env": {}, "apps": []}

    apps: list[object] = list(data.get("apps", []))
    pending = dict(new_entries)
    merged: list[object] = []
    for app in apps:
        key = str(app.get(DECKINSTALL_ID_KEY, "")).strip() if isinstance(app, dict) else ""
        if key and key in pending:
            merged.append(pending.pop(key))
        elif key and key in new_entries:
            continue  # duplicate DeckInstall entry for an id already written above
        else:
            merged.append(app)
    merged.extend(pending.values())
    data["apps"] = merged

    _atomic_write_text(path, json.dumps(data, indent=4, ensure_ascii=False) + "\n", mode)
    return len(new_entries), backup
