"""Measure the Library with the real MainWindow (offscreen) on the synthetic $HOME from gen_library.py.

Prints one JSON line: time to a usable library, warm refreshes, UI stalls, memory, filter and cover grid.
usage: bench_library.py N LABEL
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

N = int(sys.argv[1])
LABEL = sys.argv[2]
if "di-bench" not in os.environ["HOME"]:
    sys.exit("run through tools/bench/run.sh")


def rss_mib() -> int:
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("VmRSS:"):
            return round(int(line.split()[1]) / 1024)
    return 0


t_import = time.perf_counter()
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
from deckinstall import ui  # noqa: E402
from deckinstall import ui_library_grid as grid  # noqa: E402

STALLS: list[float] = []


def pump(cond, timeout: float = 180) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        t = time.perf_counter()
        app.processEvents()
        STALLS.append(time.perf_counter() - t)
        if cond():
            return True
        time.sleep(0.002)
    return False


t0 = time.perf_counter()
win = ui.MainWindow(app)
win.show()
expected = N - (N // 2 + 9) // 10  # the fake "removable" library is not a mounted disk: not listed
ok = pump(lambda: getattr(win, "_library_loaded", False) and win.shortcuts_list.rowCount() >= expected)
res: dict[str, object] = {
    "label": LABEL, "games": N, "rows": win.shortcuts_list.rowCount(), "expected": expected, "ok": ok,
    "first_usable_s": round(time.perf_counter() - t0, 2),
    "since_process_start_s": round(time.perf_counter() - t_import, 2),
    "rss_after_load_mib": rss_mib(), "startup_stall_max_ms": round(max(STALLS) * 1000),
}
times = []
STALLS.clear()
for _ in range(3):
    t = time.perf_counter()
    done: list[int] = []
    win._refresh_shortcuts(on_done=lambda done=done: done.append(1))
    pump(lambda done=done: bool(done))
    times.append(round(time.perf_counter() - t, 2))
res["refresh_s"] = times
res["ui_stall_max_ms"] = round(max(STALLS) * 1000)
res["ui_stalls_over_250ms"] = sum(1 for x in STALLS if x > 0.25)
res["rss_after_3_refresh_mib"] = rss_mib()
filter_ms = []
for q in ("legends", "steam shortcut 14", "zzzz-nothing", ""):
    t = time.perf_counter()
    win.library_search_input.setText(q)
    win._filter_library_list()
    app.processEvents()
    filter_ms.append(round((time.perf_counter() - t) * 1000))
res["filter_ms"] = filter_ms
t = time.perf_counter()
grid.rebuild_grid(win)
res["grid_build_ms"] = round((time.perf_counter() - t) * 1000)
model = win.library_grid._grid_model
n = model.rowCount()
t = time.perf_counter()
for r in range(n):
    model.data(model.index(r, 0), Qt.ItemDataRole.DecorationRole)
    if r % 64 == 0:
        pump(lambda: not model._pending, 30)
pump(lambda: not model._pending, 60)
res["grid_walk_s"] = round(time.perf_counter() - t, 2)
covered = [r for r in range(n) if model._resolved_cache_key.get(model.entry_at(r).key) is not None]
early = covered[:40]
for r in early:
    model.data(model.index(r, 0), Qt.ItemDataRole.DecorationRole)
pump(lambda: not model._pending, 30)
back = sum(1 for r in early if model._resolved_cache_key[model.entry_at(r).key] in grid._cache)
res["early_covers_back"] = f"{back}/{len(early)}"
res["rss_end_mib"] = rss_mib()
print(json.dumps(res), flush=True)
win._closing_pending = True
os._exit(0)
