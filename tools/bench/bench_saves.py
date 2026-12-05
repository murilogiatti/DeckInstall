"""Save sync at scale: push/pull through a shared folder, then LAN on loopback. One phase per process (peak RSS).

85% of the save is in big incompressible files (at most 500 MiB each), 15% in 2,000 small compressible files.
usage: bench_saves.py DATA_ROOT SIZE_MIB PHASE   (PHASE: make | push | pull | lan)
"""

from __future__ import annotations

import hashlib
import json
import os
import resource
import sys
import time
from pathlib import Path

root = Path(sys.argv[1])
size_mib = int(sys.argv[2])
phase = sys.argv[3]
if "di-bench" not in str(root) or "di-bench" not in os.environ["HOME"]:
    sys.exit("run through tools/bench/run.sh")
GAME = "Bench Game"
case = root / f"saves{size_mib}"
prefix_a, prefix_b = case / "prefixA", case / "prefixB"
folder = case / "folder"
SAVE_REL = Path("drive_c/users/steamuser/AppData/Local/BenchGame/Saved")
out: dict[str, object] = {"size_mib": size_mib, "phase": phase}


def tree_digest(base: Path) -> tuple[str, int, int]:
    h = hashlib.sha256()
    count = total = 0
    for p in sorted(x for x in base.rglob("*") if x.is_file()):
        h.update(str(p.relative_to(base)).encode())
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
                total += len(chunk)
        count += 1
    return h.hexdigest(), count, total


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def make_prefix(p: Path) -> None:
    for d in ("drive_c/users/steamuser/AppData/Local", "drive_c/windows"):
        (p / d).mkdir(parents=True, exist_ok=True)
    (p / "system.reg").write_text("WINE REGISTRY Version 2\n")


t0 = time.perf_counter()
if phase == "make":
    make_prefix(prefix_a)
    make_prefix(prefix_b)
    d = prefix_a / SAVE_REL
    d.mkdir(parents=True, exist_ok=True)
    big = size_mib * 85 // 100
    i = 0
    while big > 0:
        part = min(500, big)
        with open(d / f"world_{i}.sav", "wb") as f:
            for _ in range(part):
                f.write(os.urandom(1 << 20))
        big -= part
        i += 1
    per = max(1, size_mib * 15 // 100 * (1 << 20) // 2000)
    for j in range(2000):
        sub = d / f"slot{j % 20}"
        sub.mkdir(exist_ok=True)
        (sub / f"chunk{j}.dat").write_bytes((f"slot {j} ".encode() * (per // 8 + 1))[:per])
    out["files"] = tree_digest(d)[1:]
elif phase == "push":
    from deckinstall import save_sync

    folder.mkdir(parents=True, exist_ok=True)
    try:
        rev = save_sync.push_game_saves(GAME, prefix_a, folder)
        out["result"] = "ok"
        out["rev_mib"] = round(rev.stat().st_size / 2**20) if rev else None
    except Exception as exc:
        out["result"] = f"{type(exc).__name__}: {str(exc)[:160]}"
elif phase == "pull":
    from deckinstall import save_sync

    try:
        n, _snap = save_sync.pull_game_saves(GAME, prefix_b, folder)
        out["result"] = "ok"
        out["restored_files"] = n
        out["identical"] = tree_digest(prefix_a / SAVE_REL) == tree_digest(prefix_b / SAVE_REL)
    except Exception as exc:
        out["result"] = f"{type(exc).__name__}: {str(exc)[:160]}"
elif phase == "lan":
    from deckinstall import lan_sync

    dest = case / "lan_dest"
    dest.mkdir(parents=True, exist_ok=True)
    t_srv, t_cli = case / "t_srv.json", case / "t_cli.json"
    for p in (t_srv, t_cli):
        p.unlink(missing_ok=True)
    with lan_sync.LanSyncServer(folder, "PC", bind_host="127.0.0.1", port=0, trusted_path=t_srv) as srv:

        def confirm(_device: str, sas: str) -> bool:
            a = srv.activity
            return sas == a.pending_sas and srv.confirm_pairing(a.pending_pair_id, True)

        srv.open_pairing()
        try:
            peer_id = lan_sync.pair_with_peer(f"127.0.0.1:{srv.port}", confirm, trusted_path=t_cli)
            res = lan_sync.sync_with_peer(peer_id, dest, trusted_path=t_cli)
            out["result"] = "ok"
            out["pulled"] = res.pulled
            out["failures"] = [list(f) for f in getattr(res, "failures", ())]
        except Exception as exc:
            out["result"] = f"{type(exc).__name__}: {str(exc)[:160]}"
    received = list(dest.rglob("revs/*.zip"))
    out["zips_received"] = len(received)
    # peak RSS of the sync itself, before the check below reads anything
    out["peak_rss_sync_mib"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
    src_revs = sorted(folder.rglob("revs/*.zip"))
    if received and src_revs:
        out["zip_identical"] = file_sha256(received[0]) == file_sha256(src_revs[0])
out["secs"] = round(time.perf_counter() - t0, 1)
out["peak_rss_mib"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
print(json.dumps(out), flush=True)
