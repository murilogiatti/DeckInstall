"""Regression tests for Stage 1 hardening fixes."""
from __future__ import annotations

import os
import shlex
import zipfile
from pathlib import Path
from unittest import mock

import pytest

from deckinstall import (
    cleanup,
    game_fixes,
    remove_all,
    save_sync,
    save_sync_repo,
    standalone,
    steam_appinfo,
    steam_paths,
    steam_vdf,
)


def test_appinfo_truncated_wstr_raises_instead_of_infinite_loop() -> None:
    # _T_WSTR (0x05), key "k\0", then unterminated UTF-16 bytes "A\0"
    payload = b"\x05k\x00A\x00"
    reader = steam_appinfo._Reader(payload, None)
    with pytest.raises(ValueError, match="Unterminated UTF-16"):
        reader.kv_map()


def test_format_launch_token_rejects_command_substitution_in_double_quotes() -> None:
    # Safe double-quoted strings and env var expansions stay preserved
    assert steam_vdf._format_launch_token('--opt="a b"') == '--opt="a b"'
    assert steam_vdf._format_launch_token('FOO="bar\\"baz"') == 'FOO="bar\\"baz"'
    assert steam_vdf._format_launch_token('FOO="$HOME/a b"') == 'FOO="$HOME/a b"'
    assert steam_vdf._format_launch_token('FOO="${HOME}/a b"') == 'FOO="${HOME}/a b"'

    # Command substitutions inside double quotes must be shell-quoted as literals
    for tricky in ('"$(id)"', 'FOO="$(id)"', '--x="`id`"', '>"$(id)"'):
        formatted = steam_vdf._format_launch_token(tricky)
        assert formatted != tricky


def test_game_fixes_quotes_external_tokens_and_rejects_shell_ops() -> None:
    fixes = [
        game_fixes.Fix("env", 'BAD_VAR="$(id)"', "umu"),
        game_fixes.Fix("arg", "|", "umu"),
        game_fixes.Fix("arg", "&&", "umu"),
        game_fixes.Fix("arg", ";", "umu"),
        game_fixes.Fix("arg", ">/tmp/pwn", "umu"),
        game_fixes.Fix("arg", '"$(whoami)"', "umu"),
        game_fixes.Fix("arg", "-windowed", "umu"),
    ]
    opts, _ = game_fixes.apply_fixes("", "", fixes)
    tokens = shlex.split(opts)
    assert "|" not in tokens
    assert "&&" not in tokens
    assert ";" not in tokens
    assert ">/tmp/pwn" not in tokens
    assert "-windowed" in tokens
    # External env value is single-quoted as a literal, never expanded
    assert 'BAD_VAR=\'"$(id)"\'' in opts
    assert '\'"$(whoami)"\'' in opts


def test_standalone_quote_game_arg_quotes_shell_operators() -> None:
    for op in (";", "&&", "||", "|", ">", ">>", "<", "2>&1"):
        quoted = standalone._quote_game_arg(op)
        assert quoted != op
        assert shlex.split(quoted) == [op]


def test_single_run_lines_uses_private_mktemp_dir() -> None:
    lines = standalone._single_run_lines("echo hi", "Test Game is running")
    script = "\n".join(lines)
    assert "mktemp -d " in script
    assert "$0.rc" not in script


def test_steam_paths_skips_zombie_processes(tmp_path: Path) -> None:
    uid = os.geteuid()
    z_dir = tmp_path / "12345"
    z_dir.mkdir()
    (z_dir / "status").write_text(f"Name:\tsteam\nState:\tZ (zombie)\nPPid:\t1\nUid:\t{uid} {uid}\n")
    procs = steam_paths._read_processes(tmp_path)
    assert 12345 not in procs


def test_cleanup_fails_closed_when_external_launcher_scan_raises(tmp_path: Path) -> None:
    ext_root = tmp_path / "ext_prefixes"
    pfx = ext_root / "my_active_game"
    (pfx / "drive_c" / "users" / "steamuser").mkdir(parents=True)
    with mock.patch("deckinstall.adopt._scan_hydra", side_effect=RuntimeError("db locked")):
        ctx = cleanup._ScanContext(
            paths=None,
            home_dir=tmp_path,
            extra_external_roots=[ext_root],
            selected_paths=None,
        )
        assert ctx.external_scan_failed is True
        found = list(cleanup._find_launcher_prefixes(ctx))
        assert found == []


def test_save_sync_c3_exact_entry_limit_push_and_pull_symmetry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(save_sync, "_RESTORE_MAX_ENTRIES", 3)
    pfx = tmp_path / "pfx"
    save_dir = pfx / "drive_c" / "users" / "steamuser" / "Documents" / "LimitGame"
    save_dir.mkdir(parents=True)
    for i in range(3):
        (save_dir / f"slot{i}.sav").write_bytes(f"data-{i}".encode())

    sync_root = tmp_path / "sync"
    sync_root.mkdir()
    save_sync_repo.open_sync_root(sync_root, initialize=True)

    rev_path = save_sync.push_game_saves("LimitGame", pfx, sync_root, extra_dirs=[("prefix", save_dir)])
    assert rev_path is not None
    # No .sync.lock inside the synced folder
    assert not (rev_path.parent.parent / ".sync.lock").exists()

    # Pull into a clean prefix must succeed at the exact same limit
    pfx2 = tmp_path / "pfx2"
    save_dir2 = pfx2 / "drive_c" / "users" / "steamuser" / "Documents" / "LimitGame"
    save_dir2.parent.mkdir(parents=True)
    restored, _ = save_sync.pull_game_saves(
        "LimitGame", pfx2, sync_root, snapshots_root=tmp_path / "snaps", extra_dirs=[("prefix", save_dir2)]
    )
    assert restored == 3


def test_save_sync_zero_byte_only_does_not_publish_or_loop_pull(tmp_path: Path) -> None:
    pfx = tmp_path / "pfx"
    save_dir = pfx / "drive_c" / "users" / "steamuser" / "Documents" / "ZeroGame"
    save_dir.mkdir(parents=True)
    (save_dir / "marker.sav").write_bytes(b"")

    sync_root = tmp_path / "sync"
    sync_root.mkdir()
    save_sync_repo.open_sync_root(sync_root, initialize=True)

    # New writer refuses to publish a 0-byte-only revision
    assert save_sync.push_game_saves("ZeroGame", pfx, sync_root, extra_dirs=[("prefix", save_dir)]) is None

    # Historical 0-byte-only revision already in sync folder must not trigger repeated PULL
    game_sync_dir = sync_root / "ZeroGame"
    revs_dir = game_sync_dir / save_sync_repo.REVS_DIR
    revs_dir.mkdir(parents=True)
    rev_id = save_sync_repo.new_rev_id()
    rev_zip = revs_dir / f"{rev_id}.zip"
    with zipfile.ZipFile(rev_zip, "w") as zf:
        zf.writestr("save/prefix/users/steamuser/Documents/ZeroGame/marker.sav", b"")
        digest, count, total = save_sync_repo.save_entries_digest(zf)
        zf.writestr(
            save_sync_repo.REV_MANIFEST,
            save_sync_repo.revision_manifest(rev_id, [], "sid-zero", digest, count, total, "ZeroGame", None),
        )
    target = save_sync.SyncGameTarget("ZeroGame", pfx, extra_dirs=(("prefix", save_dir),))
    items = save_sync.plan_sync_all([target], sync_root)
    assert items[0].action == "NO_SAVES"


def test_verified_local_copy_enforces_limits_before_testzip(tmp_path: Path) -> None:
    rev_zip = tmp_path / "bomb.zip"
    with zipfile.ZipFile(rev_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("save/prefix/a.sav", b"x" * 1024)
        zf.writestr("save/prefix/b.sav", b"y" * 1024)
        digest, count, total = save_sync_repo.save_entries_digest(zf)
        zf.writestr(
            save_sync_repo.REV_MANIFEST,
            save_sync_repo.revision_manifest("rev1", [], "sid1", digest, count, total, "G", None),
        )
    rev = save_sync_repo.Revision(
        rev_id="rev1",
        path=rev_zip,
        parents=(),
        save_id="sid1",
        content_digest=digest,
        file_count=count,
        uncompressed_bytes=total,
        created_at=1.0,
    )
    with pytest.raises(save_sync_repo.RevisionInvalid, match="maximum entry count"):
        save_sync_repo.verified_local_copy(rev, tmp_path / "staging", max_entries=1)
    with pytest.raises(save_sync_repo.RevisionInvalid, match="maximum uncompressed size"):
        save_sync_repo.verified_local_copy(rev, tmp_path / "staging", max_total_bytes=1024)


def test_remove_all_includes_rotated_faults_log() -> None:
    assert "deckinstall-faults.log.1" in remove_all._OWN_DATA_ENTRIES


def test_protonfixes_host_allowlist_includes_codeload() -> None:
    from urllib.parse import urlparse

    host = (urlparse(game_fixes.PROTONFIXES_URL).hostname or "").lower()
    assert host in game_fixes._ALLOWED_PROTONFIXES_HOSTS


def test_import_standalone_to_steam_preserves_dri_prime_not_nvidia(tmp_path: Path) -> None:
    from deckinstall import steam_paths as sp

    gdir = tmp_path / "Games" / "G"
    pdir = tmp_path / "Prefixes" / "G"
    gdir.mkdir(parents=True)
    pdir.mkdir(parents=True)
    exe = gdir / "game.exe"
    exe.write_bytes(b"MZ")
    game = standalone.StandaloneGame(
        name="G",
        game_dir=gdir,
        exe_path=exe,
        prefix_dir=pdir,
        proton_name="UMU-Proton-11.0-2e",
        steam_appid=None,
        winedlloverrides="",
        launch_options="DRI_PRIME=1 %command%",
        launch_script=gdir / "launch.sh",
        desktop_file=None,
        uid="g-prime",
    )
    paths = sp.SteamPaths(
        steam_root=tmp_path / "steam",
        user_id="1",
        userdata_dir=tmp_path / "steam" / "userdata" / "1",
        shortcuts_vdf=tmp_path / "steam" / "shortcuts.vdf",
        config_vdf=tmp_path / "steam" / "config.vdf",
        compatdata_dir=tmp_path / "steam" / "compatdata",
        grid_dir=tmp_path / "steam" / "grid",
    )
    captured: dict[str, str] = {}

    def fake_add(_vdf, *, launch_options="", **_kw):
        captured["launch_options"] = launch_options
        return 12345

    with (
        mock.patch.object(standalone, "resolve_game_icon", return_value=None),
        mock.patch.object(standalone, "add_or_update_shortcut", side_effect=fake_add),
        mock.patch.object(standalone, "set_shortcut_proton"),
    ):
        standalone.import_standalone_to_steam(paths, game)
    assert "DRI_PRIME=1" in captured["launch_options"]
    assert "__NV_PRIME_RENDER_OFFLOAD" not in captured["launch_options"]


def test_list_standalone_games_does_not_reparse_library_json_per_game(tmp_path: Path) -> None:
    import json

    from deckinstall import library as lib_mod

    lib_root = tmp_path / "DeckInstall"
    games_dir = lib_root / "Games"
    prefixes_dir = lib_root / "Prefixes"
    caches_dir = lib_root / "Caches"
    games_dir.mkdir(parents=True)
    prefixes_dir.mkdir(parents=True)
    caches_dir.mkdir(parents=True)
    entries = []
    for i in range(25):
        gdir = games_dir / f"Game_{i:02d}"
        pdir = prefixes_dir / f"Game_{i:02d}"
        cdir = caches_dir / f"Game_{i:02d}"
        gdir.mkdir()
        pdir.mkdir()
        cdir.mkdir()
        (gdir / "game.exe").write_bytes(b"MZ" + b"\x00" * 64)
        (gdir / "launch.sh").write_text("#!/usr/bin/env bash\nexit 0\n")
        (gdir / ".deckinstall.json").write_text(json.dumps({
            "schema": 2,
            "id": f"g-{i:02d}",
            "name": f"Game {i:02d}",
            "mode": "standalone",
            "game": {"dir": f"Games/Game_{i:02d}", "exe": "game.exe"},
            "prefix": {"path": f"Prefixes/Game_{i:02d}", "shared": False},
            "cache": {"path": f"Caches/Game_{i:02d}"},
            "launch": {"script": "launch.sh", "proton": "UMU-Proton-11.0-2e"},
        }))
        entries.append({"id": f"g-{i:02d}", "name": f"Game {i:02d}", "dir": f"Games/Game_{i:02d}"})
    (lib_root / "library.json").write_text(json.dumps({"schema": 1, "id": "lib-1", "games": entries}))

    calls = 0
    orig_read = lib_mod.read_library_file

    def counting_read(root: Path) -> dict | None:
        nonlocal calls
        calls += 1
        return orig_read(root)

    with (
        mock.patch.object(lib_mod, "read_library_file", side_effect=counting_read),
        mock.patch.object(standalone, "read_library_file", side_effect=counting_read),
        mock.patch.object(standalone, "_library_roots_on_disks", return_value=[lib_root]),
    ):
        loaded = standalone.list_standalone_games(games_dir=games_dir)
    assert len(loaded) == 25
    assert calls <= 2

