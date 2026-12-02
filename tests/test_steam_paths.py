"""Tests for deckinstall.steam_paths."""

from __future__ import annotations

import os
from pathlib import Path

import vdf

from deckinstall import steam_paths


def test_steam_paths_skips_zombie_processes(tmp_path: Path) -> None:
    uid = os.geteuid()
    z_dir = tmp_path / "12345"
    z_dir.mkdir()
    (z_dir / "status").write_text(f"Name:\tsteam\nState:\tZ (zombie)\nPPid:\t1\nUid:\t{uid} {uid}\n")
    procs = steam_paths._read_processes(tmp_path)
    assert 12345 not in procs


def test_multi_account_steam_detection_and_ordering(tmp_path: Path) -> None:
    root = tmp_path / "Steam"
    (root / "userdata" / "111111").mkdir(parents=True)
    (root / "userdata" / "222222").mkdir(parents=True)
    (root / "config").mkdir(parents=True)
    loginusers = {
        "users": {
            str(76561197960265728 + 111111): {
                "AccountName": "alice_acc",
                "PersonaName": "Alice",
                "MostRecent": "0",
                "AllowAutoLogin": "0",
                "Timestamp": "1700000000",
            },
            str(76561197960265728 + 222222): {
                "AccountName": "bob_acc",
                "PersonaName": "Bob",
                "MostRecent": "0",
                "AllowAutoLogin": "1",
                "Timestamp": "1700000500",
            },
        }
    }
    (root / "config" / "loginusers.vdf").write_text(vdf.dumps(loginusers), encoding="utf-8")

    accounts = steam_paths.list_steam_accounts(root)
    assert [a.user_id for a in accounts] == ["222222", "111111"]
    assert accounts[0].display_label == "Bob (222222)"
    assert accounts[1].display_label == "Alice (111111)"
