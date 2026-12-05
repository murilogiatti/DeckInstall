"""Tests for Install-tab scan budgets and non-game directory skipping."""

from __future__ import annotations

import struct
import time
from pathlib import Path

from deckinstall.gameinfo import detect_game_tech
from deckinstall.scanner import scan_all_games


def _make_pe_exe(path: Path, *, subsystem: int = 2) -> None:
    """Write a minimal valid x64 Windows PE executable (subsystem 2 = GUI)."""
    buf = bytearray(0x200)
    buf[0:2] = b"MZ"
    pe_off = 0x80
    struct.pack_into("<I", buf, 0x3C, pe_off)
    buf[pe_off : pe_off + 4] = b"PE\x00\x00"
    struct.pack_into("<H", buf, pe_off + 4, 0x8664)  # IMAGE_FILE_MACHINE_AMD64
    struct.pack_into("<H", buf, pe_off + 24, 0x20B)  # PE32+ optional header magic
    struct.pack_into("<H", buf, pe_off + 24 + 68, subsystem)
    path.write_bytes(bytes(buf))


def test_scan_large_synthetic_tree_finds_real_game_within_budget(tmp_path: Path) -> None:
    """A large node_modules + non-game program with an .exe stays within budget and finds a real game."""
    root = tmp_path / "disk"
    root.mkdir()

    # Huge node_modules tree at root (should be skipped).
    nm = root / "node_modules"
    for i in range(40):
        pkg = nm / f"pkg_{i}"
        pkg.mkdir(parents=True)
        for j in range(30):
            (pkg / f"file_{j}.js").write_text("export {};\n", encoding="utf-8")

    # Non-game program folder with a valid .exe and lots of files + nested node_modules.
    app_dir = root / "BigProgram"
    app_dir.mkdir()
    _make_pe_exe(app_dir / "tool.exe")
    nested_nm = app_dir / "node_modules" / "dep"
    nested_nm.mkdir(parents=True)
    for j in range(500):
        (nested_nm / f"chunk_{j}.js").write_text("x", encoding="utf-8")
    data_dir = app_dir / "assets"
    data_dir.mkdir()
    for j in range(1500):
        (data_dir / f"item_{j}.dat").write_bytes(b"0")

    # Real game placed alongside.
    game_dir = root / "RealGame"
    game_dir.mkdir()
    _make_pe_exe(game_dir / "RealGame.exe")
    (game_dir / "UnityPlayer.dll").write_bytes(b"MZ")

    start = time.monotonic()
    games = scan_all_games(roots=[root], root_timeout_s=5.0, total_timeout_s=5.0)
    elapsed = time.monotonic() - start

    assert elapsed < 3.0, f"scan took too long: {elapsed:.2f}s"
    real_games = [g for g in games if g.name == "RealGame"]
    assert len(real_games) == 1
    assert real_games[0].looks_like_game is True


def test_detect_game_tech_respects_entry_budget(tmp_path: Path, monkeypatch) -> None:
    """detect_game_tech shares one max_entries budget across BFS and must_list (scandir/iterdir)."""
    import os

    folder = tmp_path / "HugeTool"
    folder.mkdir()
    bin_dir = folder / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "tool.exe"
    _make_pe_exe(exe)
    sub = folder / "bulk"
    sub.mkdir()
    for i in range(400):
        (sub / f"f_{i}.txt").write_text("x", encoding="utf-8")
    for i in range(100):
        (bin_dir / f"b_{i}.txt").write_text("x", encoding="utf-8")

    real_scandir = os.scandir
    real_iterdir = Path.iterdir
    counts = {"entries": 0}

    class _CountingScandir:
        def __init__(self, ctx):
            self._ctx = ctx

        def __enter__(self):
            self._it = self._ctx.__enter__()
            return self

        def __exit__(self, *args):
            return self._ctx.__exit__(*args)

        def __iter__(self):
            return self

        def __next__(self):
            item = next(self._it)
            counts["entries"] += 1
            return item

    def _counting_scandir(path="."):
        return _CountingScandir(real_scandir(path))

    def _counting_iterdir(self):
        for item in real_iterdir(self):
            counts["entries"] += 1
            yield item

    monkeypatch.setattr(os, "scandir", _counting_scandir)
    monkeypatch.setattr(Path, "iterdir", _counting_iterdir)

    gfx, engine = detect_game_tech(exe, folder, max_entries=50)
    assert gfx == "-"
    assert engine in ("-", "Other")
    # One shared budget, plus a 25% reserve that only code folders (bin/) may use.
    assert counts["entries"] <= 50 + 50 // 4 + 5


def test_mounted_steam_library_game_is_found(tmp_path: Path, monkeypatch) -> None:
    """A mounted disk with SteamLibrary/steamapps/common/Jogo/Jogo.exe is discovered."""
    from deckinstall import scanner

    disk = tmp_path / "ext_disk"
    game_dir = disk / "SteamLibrary" / "steamapps" / "common" / "Jogo"
    game_dir.mkdir(parents=True)
    _make_pe_exe(game_dir / "Jogo.exe")
    (game_dir / "UnityPlayer.dll").write_bytes(b"MZ")

    monkeypatch.setattr(scanner, "mounted_disks", lambda: [disk])
    roots = scanner.default_scan_roots()
    assert (disk / "SteamLibrary" / "steamapps" / "common") in roots

    games = scanner.scan_all_games(roots=roots, root_timeout_s=5.0, total_timeout_s=5.0)
    assert any(g.name == "Jogo" and g.looks_like_game for g in games)


def test_later_root_timeout_keeps_earlier_games_and_marks_partial(tmp_path: Path) -> None:
    """If a later root times out, games found in earlier roots are kept and partial is flagged."""
    from unittest import mock

    from deckinstall import scanner

    root1 = tmp_path / "fast_root"
    g1 = root1 / "FastGame"
    g1.mkdir(parents=True)
    _make_pe_exe(g1 / "FastGame.exe")
    (g1 / "UnityPlayer.dll").write_bytes(b"MZ")

    root2 = tmp_path / "slow_root"
    g2 = root2 / "SlowGame"
    g2.mkdir(parents=True)
    _make_pe_exe(g2 / "SlowGame.exe")
    (g2 / "UnityPlayer.dll").write_bytes(b"MZ")

    orig_scan = scanner.scan_game_folder

    def _slow_second(folder: Path, should_stop=None, *, deadline=None):
        if folder == g2:
            time.sleep(0.35)
        return orig_scan(folder, should_stop, deadline=deadline)

    partial_calls: list[bool] = []
    with mock.patch.object(scanner, "scan_game_folder", side_effect=_slow_second):
        games = scanner.scan_all_games(
            roots=[root1, root2],
            root_timeout_s=0.15,
            total_timeout_s=5.0,
            on_partial=lambda: partial_calls.append(True),
        )

    assert [g.name for g in games] == ["FastGame"]
    assert partial_calls == [True]


def test_scan_worker_starts_deadline_before_roots_fn(tmp_path: Path, monkeypatch) -> None:
    """ScanWorker passes a deadline started before roots_fn runs and marks partial on expiry."""
    from deckinstall import ui_workers

    seen_deadlines: list[float] = []
    seen_scan_deadlines: list[float | None] = []

    def _roots_fn(_stop, deadline: float) -> list[Path]:
        seen_deadlines.append(deadline)
        time.sleep(0.05)
        return [tmp_path]

    def _scan_fn(roots=None, should_stop=None, deadline=None, on_partial=None):
        seen_scan_deadlines.append(deadline)
        if on_partial is not None:
            on_partial()
        return []

    monkeypatch.setattr(ui_workers, "scan_all_games", _scan_fn)
    worker = ui_workers.ScanWorker(roots_fn=_roots_fn)
    worker.run()

    assert len(seen_deadlines) == 1
    assert seen_scan_deadlines == seen_deadlines
    assert worker.partial is True


def test_initial_scan_runs_once_after_redetect_steam_in_smoke_mode(tmp_path: Path, monkeypatch) -> None:
    """MainWindow starts the initial game scan once after the first Library load (_redetect_steam)."""
    from PySide6.QtWidgets import QApplication

    from deckinstall import ui

    app = QApplication.instance() or QApplication([])
    assert app is not None

    scan_calls: list[int] = []
    orig_refresh = ui.MainWindow._refresh_games

    def _spy_refresh(self, *args, **kwargs):
        scan_calls.append(1)
        return orig_refresh(self, *args, **kwargs)

    monkeypatch.setattr(ui.MainWindow, "_refresh_games", _spy_refresh)
    win = ui.MainWindow(app, smoke=True)
    try:
        assert ui._wait_for_workers(app, win, 10.0)
        assert scan_calls == [1]
    finally:
        win.close()


def test_game_classification_keeps_unknown_after_deadline_or_cancellation(tmp_path: Path, monkeypatch) -> None:
    from deckinstall import scanner

    exe = tmp_path / "game.exe"
    _make_pe_exe(exe)
    (tmp_path / "other.dat").touch()
    game = scanner.scan_game_folder(tmp_path)
    assert game is not None
    assert not scanner.looks_like_game(game)
    assert scanner.looks_like_game(game, deadline=time.monotonic() - 1)
    assert scanner.looks_like_game(game, should_stop=lambda: True)

    stopped = False

    def detect(*_args, **_kwargs):
        nonlocal stopped
        stopped = True
        return "-", "Other"

    monkeypatch.setattr(scanner, "detect_game_tech", detect)
    assert scanner.looks_like_game(game, should_stop=lambda: stopped)


def test_scan_type_error_never_retries_without_bounds(tmp_path: Path, monkeypatch) -> None:
    from unittest.mock import Mock

    import pytest

    from deckinstall import scanner

    root = tmp_path / "disk"
    folder = root / "Game"
    folder.mkdir(parents=True)
    _make_pe_exe(folder / "game.exe")
    game = scanner.scan_game_folder(folder)
    assert game is not None
    detect = Mock(side_effect=TypeError("detector failure"))
    monkeypatch.setattr(scanner, "detect_game_tech", detect)
    deadline = time.monotonic() + 5
    with pytest.raises(TypeError, match="detector failure"):
        scanner.looks_like_game(game, deadline=deadline)
    detect.assert_called_once()
    assert detect.call_args.kwargs["deadline"] == deadline

    scan = Mock(side_effect=TypeError("scan failure"))
    monkeypatch.setattr(scanner, "scan_game_folder", scan)
    assert not scanner.scan_all_games([root])
    scan.assert_called_once()
    assert scan.call_args.kwargs["deadline"] > time.monotonic()


def test_tech_scans_executable_folder_before_budget_is_spent(tmp_path: Path) -> None:
    folder = tmp_path / "Game"
    exe_dir = folder / "assets" / "vendor" / "client" / "custom-bin"
    exe_dir.mkdir(parents=True)
    exe = exe_dir / "game.exe"
    _make_pe_exe(exe)
    (exe_dir / "UnityPlayer.dll").write_bytes(b"MZ")
    for index in range(30):
        (folder / f"bulk-{index}").touch()
    assert detect_game_tech(exe, folder, max_entries=8)[1].startswith("Unity")


def test_tech_scans_nested_code_before_bulk_content(tmp_path: Path) -> None:
    folder = tmp_path / "Game"
    binaries = folder / "Engine" / "Binaries"
    binaries.mkdir(parents=True)
    exe = folder / "game.exe"
    _make_pe_exe(exe)
    (binaries / "UnityPlayer.dll").write_bytes(b"MZ")
    content = folder / "Content"
    content.mkdir()
    for index in range(30):
        (content / f"data-{index}").touch()
    assert detect_game_tech(exe, folder, max_entries=10)[1].startswith("Unity")


def test_tech_budget_truncation_is_not_cached(tmp_path: Path) -> None:
    folder = tmp_path / "Game"
    content = folder / "assets"
    content.mkdir(parents=True)
    exe = folder / "game.exe"
    _make_pe_exe(exe)
    (content / "UnityPlayer.dll").write_bytes(b"MZ")
    assert detect_game_tech(exe, folder, max_entries=1)[1] == "Other"
    assert detect_game_tech(exe, folder)[1].startswith("Unity")
