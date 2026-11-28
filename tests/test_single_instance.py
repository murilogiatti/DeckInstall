"""Regression tests for Stage 3: SingleInstanceGuard (real 2-process activation + updater handoff)."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtWidgets import QApplication

from deckinstall.single_instance import SingleInstanceGuard


def test_single_instance_real_two_process_activation_and_idempotent_release(tmp_path: Path) -> None:
    flag = tmp_path / "activated.txt"
    ready = tmp_path / "ready.txt"
    p1_code = f"""
import os
from pathlib import Path
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from deckinstall.single_instance import SingleInstanceGuard

app = QApplication([])
g = SingleInstanceGuard("di-test", runtime_dir=Path({str(tmp_path)!r}))
assert g.try_acquire() is True
def on_act():
    Path({str(flag)!r}).write_text("ACTIVATED")
    QTimer.singleShot(100, app.quit)
g.set_on_activate(on_act)
Path({str(ready)!r}).write_text("READY")
QTimer.singleShot(5000, app.quit)
app.exec()
g.release()
"""
    p2_code = f"""
import os
from pathlib import Path
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication
from deckinstall.single_instance import SingleInstanceGuard

app = QApplication([])
g = SingleInstanceGuard("di-test", runtime_dir=Path({str(tmp_path)!r}))
acquired = g.try_acquire(ack_timeout_ms=2000)
print("P2_ACQUIRED=" + str(acquired))
"""
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parent.parent / "src"))
    p1 = subprocess.Popen([sys.executable, "-c", p1_code], env=env)
    try:
        for _ in range(100):
            if ready.exists():
                break
            time.sleep(0.05)
        assert ready.exists(), "Primary instance did not start"
        p2 = subprocess.run([sys.executable, "-c", p2_code], env=env, capture_output=True, text=True, timeout=10)
        p1.wait(timeout=10)
    finally:
        if p1.poll() is None:
            p1.kill()
            p1.wait(timeout=5)
    assert p1.returncode == 0
    assert "P2_ACQUIRED=False" in p2.stdout
    assert flag.exists() and flag.read_text() == "ACTIVATED"

    # Idempotent release: a second release() on old guard must NOT delete a new guard's socket
    _app = QApplication.instance() or QApplication([])
    old_g = SingleInstanceGuard("di-handoff", runtime_dir=tmp_path)
    assert old_g.try_acquire() is True
    old_g.release()  # released before relaunch_appimage
    new_g = SingleInstanceGuard("di-handoff", runtime_dir=tmp_path)
    assert new_g.try_acquire() is True
    old_g.release()  # second release in finally block must be a no-op
    assert Path(new_g.socket_path).exists()
    new_g.release()
