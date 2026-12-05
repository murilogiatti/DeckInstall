"""Standalone game runner invoked by ``deckinstall run <uid> [args...]`` (no PySide6)."""

from __future__ import annotations

import logging
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import IO, Any

from . import standalone as _sa
from .fsutil import clean_child_env, is_within
from .i18n import tr
from .library import discover_libraries, find_library_root, read_library_file
from .manifest import find_manifest, sanitize_uid
from .runtime_manager import find_system_umu_run
from .standalone import (
    _HEADER_ENV_KEYS,
    StandaloneGame,
    _codename_of,
    _inhibit_why,
    _is_env_assignment,
    _load_manifest,
    _parse_launch_tokens,
    _resolve_proton_path,
    _safe_resolve,
    _store_of,
    _unquote_launch_token,
    list_standalone_games,
    resolve_umu_game_id,
)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _chmod_quiet(path: Path, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def find_game_by_uid(uid: str) -> StandaloneGame | None:
    """Locate a standalone game by uid via library.json indices, falling back to scanning manifests."""
    cleaned = sanitize_uid(uid)
    if not cleaned:
        return None
    for lib in discover_libraries():
        if not lib.available:
            continue
        data = read_library_file(lib.root)
        if not data:
            continue
        for entry in data.get("games") or []:
            if not isinstance(entry, dict) or entry.get("id") != cleaned:
                continue
            rel = entry.get("dir")
            if not isinstance(rel, str) or not rel.strip():
                continue
            game_dir = lib.root / rel
            if not is_within(game_dir, lib.root, strict=True):
                continue
            manifest = find_manifest(game_dir)
            if manifest is None:
                continue
            game = _load_manifest(manifest)
            if game is not None and game.uid == cleaned:
                return game

    for game in list_standalone_games():
        if game.uid == cleaned:
            return game
    return None


def build_run_plan(
    game: StandaloneGame,
    extra_args: Sequence[str] = (),
    *,
    log_dir: Path | None = None,
    base_env: dict[str, str] | None = None,
) -> tuple[list[str], dict[str, str], list[str]]:
    """Build (cmd, child_env, header_lines) for launching a standalone game."""
    env_pairs, wrappers, game_args, effective_dll = _parse_launch_tokens(
        game.launch_options, game.winedlloverrides,
    )
    user_env_keys = {k for k, _ in env_pairs}
    if game.winedlloverrides.strip():
        user_env_keys.add("WINEDLLOVERRIDES")

    child_env = clean_child_env(base_env)
    proton_path = _resolve_proton_path(game.proton_name)
    game_id, store = resolve_umu_game_id(
        game.steam_appid,
        store=_store_of(game),
        exe_path=game.exe_path,
        game_title=game.name,
        codename=_codename_of(game),
    )
    child_env["WINEPREFIX"] = str(game.prefix_dir)
    child_env["PROTONPATH"] = proton_path
    child_env["GAMEID"] = game_id
    child_env["STORE"] = store
    if effective_dll:
        child_env["WINEDLLOVERRIDES"] = effective_dll

    seen_keys = {"WINEPREFIX", "PROTONPATH", "GAMEID", "STORE", "WINEDLLOVERRIDES"}
    if "STEAM_COMPAT_LIBRARY_PATHS" not in user_env_keys:
        paths: list[str] = []
        for candidate in (find_library_root(game.exe_path), _safe_resolve(game.exe_path.parent)):
            if candidate is not None and str(candidate) not in paths:
                paths.append(str(candidate))
        child_env["STEAM_COMPAT_LIBRARY_PATHS"] = ":".join(paths)
    if "PROTON_LOCAL_SHADER_CACHE" not in user_env_keys:
        child_env["PROTON_LOCAL_SHADER_CACHE"] = "1"
    if log_dir is not None and "PROTON_LOG_DIR" not in user_env_keys:
        child_env["PROTON_LOG_DIR"] = str(log_dir)

    umu_update_set = False
    if "UMU_RUNTIME_UPDATE" not in user_env_keys:
        stamp_path = _sa.runtime_check_stamp()
        try:
            is_fresh = (
                stamp_path.exists()
                and not stamp_path.is_symlink()
                and (time.time() - stamp_path.stat().st_mtime) < _sa.RUNTIME_CHECK_MINUTES * 60
            )
        except OSError:
            is_fresh = False
        if is_fresh:
            child_env["UMU_RUNTIME_UPDATE"] = "0"
            umu_update_set = True
        else:
            try:
                stamp_path.parent.mkdir(parents=True, exist_ok=True)
                stamp_path.touch()
            except OSError:
                pass

    if game.cache_dir is not None and not game.cache_dir.is_symlink():
        dxvk_cache = game.cache_dir / "dxvk"
        mesa_cache = game.cache_dir / "mesa"
        dxvk_cache.mkdir(parents=True, exist_ok=True)
        mesa_cache.mkdir(parents=True, exist_ok=True)
        if "DXVK_STATE_CACHE_PATH" not in user_env_keys:
            child_env["DXVK_STATE_CACHE_PATH"] = str(dxvk_cache)
            seen_keys.add("DXVK_STATE_CACHE_PATH")
        if "MESA_SHADER_CACHE_DIR" not in user_env_keys:
            child_env["MESA_SHADER_CACHE_DIR"] = str(mesa_cache)
            seen_keys.add("MESA_SHADER_CACHE_DIR")

    for key, val in env_pairs:
        if key in seen_keys:
            continue
        seen_keys.add(key)
        child_env[key] = val

    umu_bin = find_system_umu_run() or _sa.UMU_RUN_PATH
    unquoted_args = [_unquote_launch_token(arg) for arg in game_args]
    cmd = [*wrappers, str(umu_bin), str(game.exe_path), *unquoted_args, *extra_args]

    marker = tr("launcher.env_defined")
    masked_env = [f"{key}={marker}" for key in sorted(user_env_keys)]
    shown_cmd = [  # KEY=value given to a wrapper (env FOO=bar ...) is masked like the user's env
        f"{part.partition('=')[0]}={marker}" if _is_env_assignment(part) else shlex.quote(part) for part in cmd
    ]
    shown = " ".join([*masked_env, *shown_cmd])
    # "== DeckInstall:" is the run-log line format earlier versions wrote and save_sync reads back.
    header_lines = [f"== DeckInstall: command: {shown}"]

    header_keys = seen_keys | {
        "STEAM_COMPAT_LIBRARY_PATHS",
        "PROTON_LOG_DIR",
        "PROTON_LOCAL_SHADER_CACHE",
    }
    if not effective_dll:
        header_keys.discard("WINEDLLOVERRIDES")
    keys_to_show = header_keys - user_env_keys
    ordered_keys = [k for k in _HEADER_ENV_KEYS if k in keys_to_show] + sorted(
        k for k in keys_to_show if k not in _HEADER_ENV_KEYS
    )
    for key in ordered_keys:
        if key in child_env:
            header_lines.append(f"   {key}={child_env[key]}")
    if "UMU_RUNTIME_UPDATE" not in user_env_keys and umu_update_set:
        header_lines.append("   UMU_RUNTIME_UPDATE=0")
    for assignment in masked_env:
        header_lines.append(f"   {assignment}")

    return cmd, child_env, header_lines


def _prepare_run_log(log_dir: Path) -> IO[bytes] | None:
    """Rotate run logs with 0600 permissions and open a fresh run.log."""
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    _chmod_quiet(log_dir, 0o700)

    try:
        for existing in log_dir.glob("run*.log"):
            if existing.is_file() and not existing.is_symlink():
                _chmod_quiet(existing, 0o600)
    except OSError:
        pass

    for idx in range(_sa.LOG_KEEP - 2, 0, -1):
        src = log_dir / f"run.{idx}.log"
        dst = log_dir / f"run.{idx + 1}.log"
        if src.is_file() and not src.is_symlink():
            try:
                os.replace(src, dst)
            except OSError:
                pass
    current = log_dir / "run.log"
    if current.is_file() or current.is_symlink():
        try:
            os.replace(current, log_dir / "run.1.log")
        except OSError:
            pass
    if current.is_symlink():  # never write through a link, even if the rotation above failed
        try:
            current.unlink()
        except OSError:
            return None

    try:
        fd = os.open(current, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        os.fchmod(fd, 0o600)
        return os.fdopen(fd, "wb")
    except OSError:
        return None


class _LogSink:
    """Capped log writer shared across child runs without blocking on lingering pipe holders."""

    def __init__(self, fh: IO[bytes] | None, max_bytes: int) -> None:
        self._fh = fh
        self._max_bytes = max_bytes
        self._written = 0
        self._truncated = False
        self._last_byte = b""
        self._lock = threading.Lock()

    def write_bytes(self, data: bytes) -> None:
        if not data or self._fh is None:
            return
        with self._lock:
            if self._fh is None or self._truncated:
                return
            remaining = self._max_bytes - self._written
            if remaining > 0:
                chunk = data[:remaining]
                try:
                    self._fh.write(chunk)
                    self._fh.flush()
                    self._written += len(chunk)
                    self._last_byte = chunk[-1:]
                except OSError:
                    return
            if len(data) > remaining:
                self._truncated = True
                note = f"\n== DeckInstall: log truncated at {self._max_bytes // (1024 * 1024)} MiB\n".encode(
                    "utf-8", errors="replace",
                )
                try:
                    self._fh.write(note)
                    self._fh.flush()
                    self._last_byte = b"\n"
                except OSError:
                    pass

    def write_line(self, text: str, *, force: bool = False) -> None:
        if self._fh is None:
            return
        data = (text + "\n").encode("utf-8", errors="replace")
        if not force:
            self.write_bytes(data)
            return
        with self._lock:
            if self._fh is None:
                return
            try:
                if self._written > 0 and self._last_byte and self._last_byte != b"\n":
                    self._fh.write(b"\n")
                self._fh.write(data)
                self._fh.flush()
                self._last_byte = b"\n"
            except OSError:
                pass

    def close(self) -> None:
        with self._lock:
            if self._fh is not None:
                try:
                    self._fh.close()
                except OSError:
                    pass
                self._fh = None


def _normalize_returncode(raw_rc: int) -> int:
    return 128 + (-raw_rc) if raw_rc < 0 else raw_rc


def _descendants(pid: int) -> list[int]:
    """Every process below pid (children first found through /proc)."""
    children: dict[int, list[int]] = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text(encoding="utf-8", errors="replace")
            ppid = int(stat.rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        children.setdefault(ppid, []).append(int(entry.name))
    found: list[int] = []
    todo = [pid]
    while todo:
        for child in children.get(todo.pop(), []):
            found.append(child)
            todo.append(child)
    return found


def _signal_tree(pid: int, signum: int) -> None:
    """Pass a stop signal to the child and everything it started (systemd-inhibit, bash and
    umu-run do not forward it), so the game can save and quit instead of being left running."""
    for target in [pid, *_descendants(pid)]:
        try:
            os.kill(target, signum)
        except OSError:
            pass


def _spawn_and_drain(
    cmd: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    sink: _LogSink,
) -> int:
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            umask=0o077,  # what the game writes (saves, logs, caches) stays private, as launch.sh did
        )
    except OSError as exc:
        msg = f"== DeckInstall: failed to start {cmd[0]}: {exc}"
        sink.write_line(msg)
        print(msg, file=sys.stderr)
        return 126 if isinstance(exc, PermissionError) else 127  # what bash returned

    assert proc.stdout is not None
    pipe = proc.stdout
    stop_writing = threading.Event()

    def _drain() -> None:
        try:
            while True:
                chunk = pipe.read(8192)
                if not chunk:
                    break
                if not stop_writing.is_set():
                    sink.write_bytes(chunk)
        except OSError:
            pass
        finally:
            try:
                pipe.close()
            except OSError:
                pass

    reader = threading.Thread(target=_drain, daemon=True)
    reader.start()
    # Stopping the launcher (Steam, a desktop menu, kill) stops the game too, not only this runner.
    forward: dict[int, Any] = {}
    if threading.current_thread() is threading.main_thread():  # signal handlers live there only
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            forward[sig] = signal.signal(sig, lambda signum, _frame: _signal_tree(proc.pid, signum))
    try:
        raw_rc = proc.wait()
    finally:
        for signum, previous in forward.items():
            signal.signal(signum, previous)
    reader.join(timeout=2.0)
    stop_writing.set()
    return _normalize_returncode(raw_rc)


def _run_with_inhibit(
    cmd: list[str],
    *,
    why: str,
    cwd: Path,
    env: dict[str, str],
    sink: _LogSink,
) -> int:
    inhibit_bin = shutil.which("systemd-inhibit", path=env.get("PATH"))
    if inhibit_bin is None:
        return _spawn_and_drain(cmd, cwd=cwd, env=env, sink=sink)

    runtime_dir = env.get("XDG_RUNTIME_DIR", "").strip()
    base_tmp = runtime_dir if runtime_dir and Path(runtime_dir).is_dir() else None
    try:
        tmp_ctx = tempfile.TemporaryDirectory(prefix="deckinstall-run.", dir=base_tmp)
    except OSError:
        return _spawn_and_drain(cmd, cwd=cwd, env=env, sink=sink)

    with tmp_ctx as tmp_str:
        tmp_path = Path(tmp_str)
        started = tmp_path / "started"
        rc_file = tmp_path / "rc"
        try:
            started.touch()
        except OSError:
            return _spawn_and_drain(cmd, cwd=cwd, env=env, sink=sink)

        inhibit_cmd = [
            inhibit_bin,
            "--what=idle",
            "--mode=block",
            "--who=home2play",
            f"--why={why}",
            "bash",
            "-c",
            'rm -f -- "$0/started"; "$@"; s=$?; printf %s "$s" > "$0/rc" 2>/dev/null; exit "$s"',
            tmp_str,
            *cmd,
        ]
        rc = _spawn_and_drain(inhibit_cmd, cwd=cwd, env=env, sink=sink)
        try:
            rc_text = rc_file.read_text(encoding="utf-8").strip()
            if rc_text:
                rc = int(rc_text)
        except (OSError, ValueError):
            pass

        if started.exists():
            notice = (
                "== DeckInstall: could not keep the PC awake while the game runs"
                " (systemd-inhibit refused, see above); starting the game without it"
            )
            sink.write_line(notice)
            print(notice, file=sys.stderr)
            return _spawn_and_drain(cmd, cwd=cwd, env=env, sink=sink)
        return rc


def run_game(uid: str, extra_args: Sequence[str] = ()) -> int:
    """Locate a standalone game by uid, run it via umu-run with logging, and return its exit code."""
    game = find_game_by_uid(uid)
    if game is None:
        print(f"home2play: game not found for uid {uid!r}", file=sys.stderr)
        return 2

    log_dir = _sa.game_log_dir(game)
    title = game.name or game.exe_path.stem
    safe_title = "".join(c for c in title if c.isprintable() and c not in '"$`\\')
    log_fh = _prepare_run_log(log_dir)
    sink = _LogSink(log_fh, _sa.LOG_MAX_BYTES)
    try:
        sink.write_line(f"== DeckInstall: starting {safe_title} at {_now_iso()}")
        cmd, child_env, header_lines = build_run_plan(game, extra_args, log_dir=log_dir)
        for line in header_lines:
            sink.write_line(line)

        cwd = game.exe_path.parent
        child_env["PWD"] = str(cwd)
        if not cwd.is_dir():
            msg = f"== DeckInstall: game directory not found: {cwd}"
            sink.write_line(msg)
            print(msg, file=sys.stderr)
            rc = 1  # what `cd` failing under set -e returned
        else:
            rc = _run_with_inhibit(
                cmd,
                why=_inhibit_why(title),
                cwd=cwd,
                env=child_env,
                sink=sink,
            )
        sink.write_line(f"== DeckInstall: exit code {rc} at {_now_iso()}", force=True)
        return rc
    except Exception as exc:
        logging.exception("Unexpected error running game %s", uid)
        sink.write_line(f"== DeckInstall: error: {exc}", force=True)
        sink.write_line(f"== DeckInstall: exit code 1 at {_now_iso()}", force=True)
        print(f"home2play: failed to run {uid}: {exc}", file=sys.stderr)
        return 1
    finally:
        sink.close()
