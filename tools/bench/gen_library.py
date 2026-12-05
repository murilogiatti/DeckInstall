"""Build a synthetic library in a throwaway $HOME: N/2 Standalone games and N/2 Steam shortcuts with covers.

Mix: long names, ~5% games whose exe is missing, ~10% Standalone games on a "removable" library.
Run only through tools/bench/run.sh (HOME and XDG_* point inside a folder named di-bench).

usage: gen_library.py N
"""

from __future__ import annotations

import os
import random
import sys
import time
from pathlib import Path
from unittest import mock

N = int(sys.argv[1])
home = Path(os.environ["HOME"])
if "di-bench" not in str(home):
    sys.exit("refusing to write outside the throwaway HOME (must contain 'di-bench')")
random.seed(7)

import vdf  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QImage  # noqa: E402

app = QGuiApplication([])

from deckinstall import library, standalone  # noqa: E402

PE = b"MZ" + b"\x00" * 58 + (64).to_bytes(4, "little") + b"PE\x00\x00" + (0x8664).to_bytes(2, "little") + b"\x00" * 200
WORDS = ["Shadow", "Legends", "Chronicles", "Of", "The", "Ancient", "Kingdom", "Remastered", "Definitive", "Edition"]

t0 = time.time()
half = N // 2
ext = home / "media" / "sd"
ext.mkdir(parents=True, exist_ok=True)
lib_ext = library.ensure_library(ext, "SD")
with mock.patch.object(standalone, "resolve_game_icon", return_value=None):
    for i in range(half):
        name = f"{random.choice(WORDS)} {random.choice(WORDS)} {i}"
        if i % 7 == 0:
            name += " — " + " ".join(random.sample(WORDS, 6))
        src = home / "Downloads" / f"g{i}"
        src.mkdir(parents=True, exist_ok=True)
        exe = src / "Game.exe"
        exe.write_bytes(PE)
        standalone.install_standalone_game(
            name, exe, src, keep_in_place=True, create_menu_shortcut=False,
            library=lib_ext if i % 10 == 0 else None,
        )
        if i % 20 == 0:
            exe.unlink()  # a game whose exe is gone
t1 = time.time()

steam = home / ".local/share/Steam"
user = steam / "userdata" / "1234567"
(user / "config" / "grid").mkdir(parents=True, exist_ok=True)
(steam / "config").mkdir(parents=True, exist_ok=True)
(steam / "steamapps" / "compatdata").mkdir(parents=True, exist_ok=True)
(steam / "config" / "config.vdf").write_text('"InstallConfigStore"\n{\n}\n', encoding="utf-8")
(steam / "config" / "loginusers.vdf").write_text('"users"\n{\n}\n', encoding="utf-8")
shortcuts = {}
for i in range(N - half):
    appid = 3_000_000_000 + i
    shortcuts[str(i)] = {
        "appid": appid - (1 << 32), "AppName": f"Steam Shortcut {random.choice(WORDS)} {i}",
        "Exe": f'"/games/s{i}/game.exe"', "StartDir": '"/games"', "LaunchOptions": "",
    }
    img = QImage(60, 90, QImage.Format.Format_RGB32)
    img.fill(QColor(i % 255, (i * 7) % 255, 90))
    img.save(str(user / "config" / "grid" / f"{appid}p.png"))
(user / "config" / "shortcuts.vdf").write_bytes(vdf.binary_dumps({"shortcuts": shortcuts}))
print(f"generated {N}: standalone {half} in {t1 - t0:.1f}s, steam {N - half} in {time.time() - t1:.1f}s")
