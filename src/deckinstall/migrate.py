"""Migrate schema-v1 games (~/Games layout) into the internal library, with a journal for rollback.

For each v1 game the migration:
  1. snapshots the prefix saves (ZIP, see save_sync.auto_snapshot);
  2. moves the game folder (only when it lives under ~/Games), its prefix and its shader cache
     into ~/DeckInstall/{Games,Prefixes/<id>,Caches/<id>};
  3. rewrites launch.sh and the .desktop launchers, writes the v2 manifest and registers the game.

Every step is written to a journal before it runs. A failure undoes that game at once (files
moved back, original launch.sh/.desktop/manifest restored). Games referenced by a Steam shortcut are skipped,
because moving them would break the shortcut.
"""

from __future__ import annotations

import json
import logging
import os
import stat
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import library as _lib
from . import save_sync, standalone
from .extractor import check_disk_space
from .fsutil import _safe_chmod, atomic_write_text, is_within, move_dir_safely, unique_dir
from .manifest import MANIFEST_V1, MANIFEST_V2, new_uid, now_iso
from .standalone import StandaloneGame
from .steam_paths import SteamPaths, dir_size_bytes

JOURNAL_SCHEMA = 1


@dataclass
class MigrationItem:
    """One v1 game and what the migration will do with it."""

    game: StandaloneGame
    action: str  # "migrate" or "skip"
    reason: str = ""
    new_game_dir: Path | None = None
    moves: list[tuple[Path, Path]] = field(default_factory=list)


@dataclass
class MigrationResult:
    journal: Path | None
    migrated: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)


def journal_dir() -> Path:
    """Folder holding migration journals (next to the library registry)."""
    return _lib.registry_path().parent / "migrations"


def _shortcut_paths(paths: SteamPaths | None) -> list[str]:
    if paths is None:
        return []
    from .steam_vdf import _all_user_shortcuts, _strip_vdf_quotes

    try:
        _, entries = _all_user_shortcuts(paths)
    except Exception as exc:
        logging.warning("Could not read Steam shortcuts for migration: %s", exc)
        return []
    out: list[str] = []
    for e in entries:
        for raw in (e.exe, e.start_dir, e.icon):
            val = _strip_vdf_quotes(raw)
            if val:
                expanded = os.path.expanduser(val)
                abs_p = os.path.abspath(expanded)
                out.append(abs_p)
                real_p = os.path.realpath(expanded)
                if real_p != abs_p:
                    out.append(real_p)
        if e.launch_options:
            out.append(e.launch_options)
    return out


def _referenced(path: Path, refs: list[str]) -> bool:
    keys = {os.path.abspath(path), os.path.realpath(path)}
    for ref in refs:
        if any(key in ref for key in keys):
            return True
        if os.path.isabs(ref):
            resolved = os.path.realpath(ref)
            if any(resolved == key or resolved.startswith(key + os.sep) for key in keys):
                return True
    return False


def plan_migration(paths: SteamPaths | None = None, lib_root: Path | None = None) -> list[MigrationItem]:
    """List every v1 game and whether it can be migrated (no changes are made).

    lib_root: the library that receives the games in the old folder (default: the internal one);
    v1 games elsewhere stay where they are and only get the current format.
    """
    if not standalone.uses_library_layout():
        return []
    lib_root = lib_root or _lib.internal_library_root()
    games_dir = lib_root / _lib.GAMES
    legacy_games = standalone.get_legacy_games_dir()
    legacy_prefixes = standalone.get_legacy_prefixes_dir()
    legacy_caches = legacy_games / ".caches"
    refs = _shortcut_paths(paths)
    all_games = standalone.list_standalone_games()
    v1 = [g for g in all_games if g.schema < 2]
    prefix_users: dict[Path, int] = {}
    for g in all_games:
        try:
            key = g.prefix_dir.resolve()
        except OSError:
            continue
        prefix_users[key] = prefix_users.get(key, 0) + 1

    items: list[MigrationItem] = []
    planned_dirs: set[Path] = set()
    for game in v1:
        if _referenced(game.game_dir, refs) or _referenced(game.prefix_dir, refs):
            items.append(MigrationItem(game, "skip", "steam_shortcut"))
            continue
        if game.game_dir.is_symlink() or game.prefix_dir.is_symlink():
            items.append(MigrationItem(game, "skip", "symlink"))
            continue
        item = MigrationItem(game, "migrate")
        if is_within(game.game_dir, legacy_games, strict=True):
            rel = game.game_dir.resolve().relative_to(legacy_games.resolve())
            target = unique_dir(games_dir / rel)
            while target in planned_dirs:
                target = unique_dir(target.with_name(target.name + " (migrated)"))
            planned_dirs.add(target)
            item.new_game_dir = target
            item.moves.append((game.game_dir, target))
        else:
            item.new_game_dir = game.game_dir  # kept in place by the user
        try:
            shared = prefix_users.get(game.prefix_dir.resolve(), 0) > 1
        except OSError:
            shared = True
        if game.prefix_dir.is_dir() and is_within(game.prefix_dir, legacy_prefixes, strict=True) and not shared:
            item.moves.append((game.prefix_dir, lib_root / _lib.PREFIXES / "<uid>"))
        if (
            game.cache_dir is not None
            and game.cache_dir.is_dir()
            and is_within(game.cache_dir, legacy_caches, strict=True)
        ):
            item.moves.append((game.cache_dir, lib_root / _lib.CACHES / "<uid>"))
        items.append(item)
    return items


class _Journal:
    def __init__(self, path: Path, data: dict[str, Any]) -> None:
        self.path = path
        self.data = data

    def save(self) -> None:
        atomic_write_text(self.path, json.dumps(self.data, indent=2, ensure_ascii=False) + "\n")


def _new_journal(lib_root: Path) -> _Journal:
    folder = journal_dir()
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = folder / f"{stamp}.json"
    idx = 2
    while path.exists():
        path = folder / f"{stamp}-{idx}.json"
        idx += 1
    return _Journal(path, {
        "schema": JOURNAL_SCHEMA,
        "created_at": now_iso(),
        "library_root": str(lib_root),
        "undone": False,
        "games": [],
    })


def _read_text(path: Path) -> str | None:
    try:
        if path.is_file() and not path.is_symlink():
            return path.read_text(encoding="utf-8")
    except OSError:
        pass
    return None


def _move(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() or dst.is_symlink():
        raise FileExistsError(f"Migration target already exists: {dst}")
    try:
        same_fs = src.stat().st_dev == dst.parent.stat().st_dev
    except OSError:
        same_fs = False
    if not same_fs:
        check_disk_space(dst.parent, dir_size_bytes(src))
    move_dir_safely(src, dst)


def _remove_empty_parents(path: Path, stop: Path) -> None:
    cur = path
    while cur != stop and is_within(cur, stop, strict=True):
        try:
            cur.rmdir()
        except OSError:
            return
        cur = cur.parent


def _undo_entry(entry: dict[str, Any]) -> list[str]:
    """Undo one game's journal entry. Returns problems that need the user's attention."""
    problems: list[str] = []
    lib_root = Path(str(entry.get("library_root") or ""))
    uid = str(entry.get("uid") or "")
    if uid and str(lib_root):
        try:
            _lib.forget_game(lib_root, uid)
        except OSError as exc:
            problems.append(f"library.json: {exc}")
    for raw in reversed(entry.get("created") or []):
        p = Path(str(raw))
        try:
            if p.is_file() and not p.is_symlink():
                p.unlink()
        except OSError as exc:
            problems.append(f"{p}: {exc}")
    for move in reversed(entry.get("moves") or []):
        src, dst = Path(str(move["src"])), Path(str(move["dst"]))
        if not move.get("done"):
            continue
        if not dst.exists():
            problems.append(f"missing {dst} (expected to move back to {src})")
            continue
        if src.exists() or src.is_symlink():
            problems.append(f"{src} already exists; left {dst} in place")
            continue
        try:
            src.parent.mkdir(parents=True, exist_ok=True)
            move_dir_safely(dst, src)
            _remove_empty_parents(dst.parent, Path(str(move.get("dst_stop") or dst.parent)))
        except OSError as exc:
            problems.append(f"{dst} -> {src}: {exc}")
    file_modes = entry.get("file_modes") or {}
    for raw_path, content in (entry.get("files") or {}).items():
        p = Path(raw_path)
        try:
            if content is None:
                if p.is_file() and not p.is_symlink():
                    p.unlink()
            else:
                atomic_write_text(p, content)
                mode = file_modes.get(raw_path)
                if mode is None and p.name == "launch.sh":
                    mode = 0o755
                if isinstance(mode, int):
                    _safe_chmod(p, mode)
        except OSError as exc:
            problems.append(f"{p}: {exc}")
    return problems


def _migrate_one(item: MigrationItem, journal: _Journal, lib: _lib.Library) -> StandaloneGame:
    game = item.game
    uid = new_uid()
    entry: dict[str, Any] = {
        "name": game.name,
        "uid": uid,
        "library_root": str(lib.root),
        "status": "running",
        "snapshot": "",
        "files": {},
        "file_modes": {},
        "moves": [],
        "created": [],
    }
    journal.data["games"].append(entry)

    # 1. Save snapshot before touching anything.
    if game.prefix_dir.is_dir() and not game.native_linux:
        snap = save_sync.auto_snapshot(
            game.prefix_dir,
            game.name,
            "migration",
            game_dir=game.game_dir,
            steam_appid=game.steam_appid,
        )
        entry["snapshot"] = str(snap) if snap is not None else ""

    # 2. Remember the files that will be rewritten (restored on undo).
    index_entry = standalone._library_index_path(game.game_dir)
    originals = [game.game_dir / MANIFEST_V1, game.launch_script, game.desktop_file, index_entry]
    if game.desktop_shortcut is not None:
        originals.append(game.desktop_shortcut)
    for p in originals:
        content = _read_text(p)
        if content is not None:  # absent files are never deleted on undo
            entry["files"][str(p)] = content
            try:
                entry["file_modes"][str(p)] = stat.S_IMODE(p.stat().st_mode)
            except OSError:
                pass
    journal.save()

    # 3. Move folders, journaling each move before it runs.
    new_game_dir = item.new_game_dir or game.game_dir
    new_prefix = lib.prefixes_dir / uid
    new_cache = lib.caches_dir / uid
    for src, planned in item.moves:
        if planned.name == "<uid>":
            dst = new_prefix if planned.parent.name == _lib.PREFIXES else new_cache
            dst_stop = dst.parent
        else:
            dst = planned
            dst_stop = lib.games_dir
        move = {"src": str(src), "dst": str(dst), "dst_stop": str(dst_stop), "done": False}
        entry["moves"].append(move)
        journal.save()
        _move(src, dst)
        move["done"] = True
        journal.save()
        _remove_empty_parents(src.parent, standalone.get_legacy_games_dir())

    moved_prefix = any(Path(m["dst"]) == new_prefix for m in entry["moves"])
    moved_cache = any(Path(m["dst"]) == new_cache for m in entry["moves"])

    keep_new_cache = moved_cache or game.cache_dir is None or not game.cache_dir.is_dir()

    try:
        old_resolved = game.game_dir.resolve()
    except OSError:
        old_resolved = game.game_dir

    def rebase(p: Path) -> Path:
        if not is_within(p, game.game_dir):
            return p
        try:
            return new_game_dir / p.relative_to(game.game_dir)
        except ValueError:
            pass
        try:
            return new_game_dir / p.resolve().relative_to(old_resolved)
        except (OSError, ValueError):
            return p

    migrated = StandaloneGame(
        name=game.name,
        game_dir=new_game_dir,
        exe_path=rebase(game.exe_path),
        prefix_dir=new_prefix if (moved_prefix or game.native_linux) else game.prefix_dir,
        proton_name=game.proton_name,
        steam_appid=game.steam_appid,
        winedlloverrides=game.winedlloverrides,
        launch_options=game.launch_options,
        launch_script=rebase(game.launch_script),
        desktop_file=game.desktop_file,
        desktop_shortcut=game.desktop_shortcut,
        native_linux=game.native_linux,
        cache_dir=new_cache if keep_new_cache else game.cache_dir,
        uid=uid,
        schema=2,
        meta={
            "created_at": now_iso(),
            "source": {"kind": "migrated", "origin": str(game.game_dir)},
            "proton_mode": "pinned" if game.proton_name.strip() else "default",
            **({"proton_previous": game.meta["proton_previous"]} if game.meta.get("proton_previous") else {}),
            "prefix_location": "library",
            "icons": [],
        },
    )

    # 4. New integration files, manifest and registration.
    new_v1 = new_game_dir / MANIFEST_V1
    new_v2 = new_game_dir / MANIFEST_V2
    try:
        moved_game_dir = new_game_dir.resolve() != old_resolved
    except OSError:
        moved_game_dir = new_game_dir != game.game_dir
    if moved_game_dir:
        entry["files"][str(new_v1)] = None  # moved copy of the v1 manifest; restored at the old path
    entry["created"].extend([str(new_v2), str(standalone._library_index_path(new_game_dir))])
    if migrated.launch_script != game.launch_script:
        entry["created"].append(str(migrated.launch_script))
    journal.save()
    standalone.refresh_integration_files(migrated)
    manifest_path = standalone._write_manifest(migrated)
    if new_v1.is_file() and not new_v1.is_symlink():
        new_v1.unlink()
    if index_entry.is_file() and not index_entry.is_symlink():
        index_entry.unlink()
    standalone._register_standalone_game(migrated, manifest_path)
    if is_within(new_game_dir, lib.games_dir, strict=True):
        _lib.record_game(lib.root, uid, migrated.name, new_game_dir)
    entry["status"] = "done"
    journal.save()
    return migrated


def migrate_legacy_games(
    items: list[MigrationItem] | None = None,
    paths: SteamPaths | None = None,
    lib_root: Path | None = None,
) -> MigrationResult:
    """Migrate the planned v1 games into a library (default: the internal one; use the same
    lib_root as plan_migration). Safe to call when nothing is pending."""
    plan = items if items is not None else plan_migration(paths, lib_root)
    result = MigrationResult(journal=None)
    todo = [i for i in plan if i.action == "migrate"]
    result.skipped = [(i.game.name, i.reason) for i in plan if i.action != "migrate"]
    if not todo:
        return result
    internal = _lib.internal_library_root()
    root = lib_root or internal
    lib = _lib.ensure_library(root, label="" if root == internal else root.parent.name, internal=root == internal)
    if not lib.unix_fs:
        raise RuntimeError(f"The library {lib.root} is on {lib.fs_type}, which cannot hold Wine prefixes.")
    journal = _new_journal(lib.root)
    result.journal = journal.path
    for item in todo:
        try:
            _migrate_one(item, journal, lib)
            result.migrated.append(item.game.name)
        except Exception as exc:
            logging.exception("Migration of %s failed; undoing it", item.game.name)
            entry = journal.data["games"][-1] if journal.data["games"] else None
            problems = _undo_entry(entry) if entry is not None else []
            if entry is not None:
                entry["status"] = "rolled_back" if not problems else "rollback_incomplete"
                entry["error"] = str(exc)
                entry["problems"] = problems
            journal.save()
            msg = str(exc) if not problems else f"{exc} (undo problems: {'; '.join(problems)})"
            result.failed.append((item.game.name, msg))
    journal.save()
    return result
