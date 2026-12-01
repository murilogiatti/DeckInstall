"""Unit tests for on-demand TLS 1.3 LAN/Tailscale P2P save repository sync."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from deckinstall import lan_sync


def _make_rev(repo_root: Path, game: str, rev_id: str, payload: bytes) -> Path:
    revs = repo_root / game / "revs"
    revs.mkdir(parents=True, exist_ok=True)
    zp = revs / f"{rev_id}.zip"
    with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("save.dat", payload)
    return zp


def test_bidirectional_sync_between_three_devices(tmp_path: Path) -> None:
    repo_pc = tmp_path / "pc"
    repo_deck = tmp_path / "deck"
    repo_laptop = tmp_path / "laptop"
    _make_rev(repo_pc, "kiborg", "rev-pc-1", b"pc-save")
    _make_rev(repo_deck, "hollow_spire", "rev-deck-1", b"deck-save")
    _make_rev(repo_laptop, "cindervale", "rev-lap-1", b"lap-save")

    # PC <-> Deck
    t_pc, t_deck, t_lap = tmp_path / "t_pc.json", tmp_path / "t_deck.json", tmp_path / "t_lap.json"
    with lan_sync.LanSyncServer(repo_pc, "PC", bind_host="127.0.0.1", broadcast=False, trusted_path=t_pc) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        assert peer.device == "PC" and peer.cert_fp == srv.cert_fp
        res = lan_sync.sync_with_peer(peer, srv.formatted_code, repo_deck, trusted_path=t_deck)
        assert res.pulled == 1 and res.pushed == 1
        assert res.tls_version in ("TLSv1.3", "TLSv1.2")

    assert lan_sync.list_repo_revisions(repo_pc) == lan_sync.list_repo_revisions(repo_deck)

    # Deck <-> Laptop (3rd device converges with all 3 games)
    with lan_sync.LanSyncServer(repo_deck, "Deck", bind_host="127.0.0.1", broadcast=False, trusted_path=t_deck) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        res = lan_sync.sync_with_peer(peer, srv.code, repo_laptop, trusted_path=t_lap)
        assert res.pulled == 2 and res.pushed == 1

    expected = {
        "cindervale": ["rev-lap-1"],
        "hollow_spire": ["rev-deck-1"],
        "kiborg": ["rev-pc-1"],
    }
    assert lan_sync.list_repo_revisions(repo_deck) == expected
    assert lan_sync.list_repo_revisions(repo_laptop) == expected


def test_security_wrong_code_lockout_replay_traversal_and_zipslip(tmp_path: Path) -> None:
    repo_host = tmp_path / "host"
    repo_client = tmp_path / "client"
    _make_rev(repo_host, "kiborg", "rev-1", b"ok")

    t_host, t_cli = tmp_path / "t_host.json", tmp_path / "t_cli.json"
    with lan_sync.LanSyncServer(repo_host, "Host", bind_host="127.0.0.1", broadcast=False, trusted_path=t_host) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)

        # Path traversal & zip-slip rejected
        st, *_ = lan_sync._https_request(
            "127.0.0.1", srv.port, "GET", "/rev/../../etc/passwd",
            key=srv.key, expected_fp=srv.cert_fp,
        )
        assert st == 400

        bad_zip = io.BytesIO()
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("../escape.txt", "evil")
        st_zip, *_ = lan_sync._https_request(
            "127.0.0.1", srv.port, "PUT", "/rev/kiborg/rev-bad",
            key=srv.key, expected_fp=srv.cert_fp, body=bad_zip.getvalue(),
        )
        assert st_zip == 400
        assert not (repo_host / "kiborg" / "revs" / "rev-bad.zip").exists()

        # Cert fingerprint mismatch rejected
        with pytest.raises(lan_sync.LanSyncError, match="fingerprint"):
            lan_sync._https_request(
                "127.0.0.1", srv.port, "GET", "/manifest",
                key=srv.key, expected_fp="0" * 64,
            )

        # Brute-force lockout after MAX_AUTH_FAILURES wrong codes
        wrong = "000000" if srv.code != "000000" else "999999"
        for _ in range(lan_sync.MAX_AUTH_FAILURES):
            with pytest.raises(lan_sync.LanSyncError, match="Invalid pairing code"):
                lan_sync.sync_with_peer(peer, wrong, repo_client, trusted_path=t_cli)
        with pytest.raises(lan_sync.LanSyncError, match="Too many wrong"):
            lan_sync.sync_with_peer(peer, srv.code, repo_client, trusted_path=t_cli)


def test_prepare_lan_replica_publishes_new_local_saves_automatically(tmp_path: Path) -> None:
    from deckinstall.save_sync import SyncGameTarget

    pfx = tmp_path / "pfx"
    save_file = pfx / "drive_c" / "users" / "steamuser" / "Documents" / "MyGame" / "slot1.sav"
    save_file.parent.mkdir(parents=True)
    save_file.write_bytes(b"hero-progress-v1")

    replica = tmp_path / "lan_replica"
    targets = [SyncGameTarget("Stellar Blade", pfx)]

    first = lan_sync.prepare_lan_replica(targets, replica)
    assert first == 1
    revs = lan_sync.list_repo_revisions(replica)
    assert "stellar-blade" in revs and len(revs["stellar-blade"]) == 1

    # Second call with unchanged saves publishes nothing new and preserves local save
    second = lan_sync.prepare_lan_replica(targets, replica)
    assert second == 0
    assert save_file.read_bytes() == b"hero-progress-v1"


def test_trusted_peer_pairing_token_reconnect_and_revocation(tmp_path: Path) -> None:
    repo_host = tmp_path / "host"
    repo_cli = tmp_path / "cli"
    t_host = tmp_path / "trusted_host.json"
    t_cli = tmp_path / "trusted_cli.json"
    _make_rev(repo_host, "stella", "rev-1", b"v1")

    # 1. First sync with 6-digit code pairs both devices
    with lan_sync.LanSyncServer(repo_host, "SteamDeck", bind_host="127.0.0.1", broadcast=False, trusted_path=t_host) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        assert peer.device_id
        res1 = lan_sync.sync_with_peer(peer, srv.formatted_code, repo_cli, trusted_path=t_cli)
        assert res1.pulled == 1 and res1.paired is True

    assert (t_host.stat().st_mode & 0o777) == 0o600
    assert (t_cli.stat().st_mode & 0o777) == 0o600
    saved_on_cli = lan_sync.list_trusted_peers(t_cli)
    saved_on_host = lan_sync.list_trusted_peers(t_host)
    assert peer.device_id in saved_on_cli
    client_id = next(iter(saved_on_host))
    assert saved_on_host[client_id]["cert_fp"] == lan_sync._ensure_device_tls(t_cli)[2]
    token_bytes = bytes.fromhex(saved_on_cli[peer.device_id]["token"])

    # 2. Second session (new ephemeral port & code): reconnect with blank code via saved 256-bit token
    _make_rev(repo_cli, "stella", "rev-2", b"v2-from-pc")
    with lan_sync.LanSyncServer(repo_host, "SteamDeck", bind_host="127.0.0.1", broadcast=False, trusted_path=t_host) as srv2:
        peer2 = lan_sync.probe_peer("127.0.0.1", srv2.port)
        res2 = lan_sync.sync_with_peer(peer2, "", repo_cli, trusted_path=t_cli)
        assert res2.pushed == 1 and res2.pulled == 0 and res2.paired is True

    # 2b. Reverse direction: original host (SteamDeck) connects to original client (PC) with blank code!
    _make_rev(repo_host, "stella", "rev-3", b"v3-from-deck")
    with lan_sync.LanSyncServer(repo_cli, "Dell", bind_host="127.0.0.1", broadcast=False, trusted_path=t_cli) as srv_rev:
        peer_rev = lan_sync.probe_peer("127.0.0.1", srv_rev.port)
        res_rev = lan_sync.sync_with_peer(peer_rev, "", repo_host, trusted_path=t_host)
        assert res_rev.pushed == 1 and res_rev.pulled == 0 and res_rev.paired is True

    with lan_sync.LanSyncServer(repo_host, "SteamDeck", bind_host="127.0.0.1", broadcast=False, trusted_path=t_host) as srv2:
        peer2 = lan_sync.probe_peer("127.0.0.1", srv2.port)

        # 3. /pair MUST reject token-only auth (requires 6-digit code)
        st_pair, *_ = lan_sync._https_request(
            "127.0.0.1",
            srv2.port,
            "POST",
            "/pair",
            key=token_bytes,
            expected_fp=srv2.cert_fp,
            body=b'{"peer_id":"attacker","device":"evil"}',
            peer_id=client_id,
        )
        assert st_pair == 403

        # 4. Revoking the peer on the host immediately blocks token reconnects
        assert lan_sync.forget_trusted_peer(client_id, path=t_host) is True
        with pytest.raises(lan_sync.LanSyncError):
            lan_sync.sync_with_peer(peer2, "", repo_cli, trusted_path=t_cli)


def test_security_impersonation_immutable_revs_and_restore_hardening(tmp_path: Path) -> None:
    import json

    from deckinstall.save_sync import _is_registry_subkey_safe, _restore_registry_saves
    from deckinstall.steam_vdf import restore_entry_blocked

    # 1. Impersonation with same device_id but different TLS cert is rejected by pinned cert_fp
    repo_real = tmp_path / "real"
    repo_rogue = tmp_path / "rogue"
    repo_cli = tmp_path / "cli"
    t_real = tmp_path / "t_real.json"
    t_rogue = tmp_path / "t_rogue.json"
    t_cli = tmp_path / "t_cli.json"
    _make_rev(repo_real, "stella", "rev-1", b"real-save")

    with lan_sync.LanSyncServer(repo_real, "RealDeck", bind_host="127.0.0.1", broadcast=False, trusted_path=t_real) as real_srv:
        real_peer = lan_sync.probe_peer("127.0.0.1", real_srv.port)
        lan_sync.sync_with_peer(real_peer, real_srv.formatted_code, repo_cli, trusted_path=t_cli)

        # Immutable revision protection: PUT to existing rev_id returns 409 and preserves original
        tampered = io.BytesIO()
        with zipfile.ZipFile(tampered, "w") as zf:
            zf.writestr("save.dat", b"tampered")
        st_conflict, *_ = lan_sync._https_request(
            "127.0.0.1",
            real_srv.port,
            "PUT",
            "/rev/stella/rev-1",
            key=real_srv.key,
            expected_fp=real_srv.cert_fp,
            body=tampered.getvalue(),
        )
        assert st_conflict == 409
        with zipfile.ZipFile(repo_real / "stella" / "revs" / "rev-1.zip") as zf:
            assert zf.read("save.dat") == b"real-save"

    # Rogue server has its own TLS cert, but client receives a spoofed peer advertising real_peer.device_id
    with lan_sync.LanSyncServer(repo_rogue, "RealDeck", bind_host="127.0.0.1", broadcast=False, trusted_path=t_rogue) as rogue_srv:
        spoofed = lan_sync.DiscoveredPeer(
            host="127.0.0.1",
            port=rogue_srv.port,
            device="RealDeck",
            salt_hex=rogue_srv.salt.hex(),
            cert_fp=rogue_srv.cert_fp,
            device_id=real_peer.device_id,
        )
        with pytest.raises(lan_sync.LanSyncError, match="fingerprint"):
            lan_sync.sync_with_peer(spoofed, "", repo_cli, trusted_path=t_cli)

    # 2. Registry save restore blocks autostart/services/classes keys while allowing normal game keys
    assert _is_registry_subkey_safe(r"Software\MyStudio\MyGame") is True
    assert _is_registry_subkey_safe(r"Software\Microsoft\Windows\CurrentVersion\Run") is False
    assert _is_registry_subkey_safe(r"Software\Microsoft\Windows\CurrentVersion\RunOnce") is False
    assert _is_registry_subkey_safe(r"System\CurrentControlSet\Services\Backdoor") is False
    assert _is_registry_subkey_safe(r"Software\Classes\exefile\shell\open\command") is False

    pfx = tmp_path / "pfx"
    pfx.mkdir()
    reg_payload = json.dumps({
        "version": 1,
        "entries": [
            {"hive": "HKCU", "subkey": r"Software\Microsoft\Windows\CurrentVersion\Run", "lines": ['"evil"="cmd /c calc"']},
            {"hive": "HKLM", "subkey": r"System\CurrentControlSet\Services\Backdoor", "lines": ['"ImagePath"="evil.exe"']},
            {"hive": "HKCU", "subkey": r"Software\MyStudio\MyGame", "lines": ['"volume"=dword:00000050']},
        ],
    }).encode("utf-8")
    assert _restore_registry_saves(pfx, reg_payload) == 1
    user_reg = (pfx / "user.reg").read_text(encoding="utf-8")
    assert "MyGame" in user_reg and "CurrentVersion\\\\Run" not in user_reg
    assert not (pfx / "system.reg").exists()

    # 3. Startup folder and dangerous script/plugin suffixes are blocked
    assert restore_entry_blocked(("users", "steamuser", "Start Menu", "Programs", "Startup", "note.txt"), 0) is True
    assert restore_entry_blocked(("users", "steamuser", "Documents", "mod.asi"), 0) is True
    assert restore_entry_blocked(("users", "steamuser", "Documents", "run.hta"), 0) is True
    assert restore_entry_blocked(("users", "steamuser", "Documents", "slot1.sav"), 0) is False


def test_discover_peers_excludes_self(tmp_path: Path) -> None:
    import json
    import socket
    import threading
    import time

    trusted_self = tmp_path / "trusted_self.json"
    self_id = lan_sync.get_self_device_id(trusted_self)
    other_id = "a" * 32

    # Pick an available UDP port for the test
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        test_port = probe.getsockname()[1]

    self_beacon = json.dumps(
        {
            "proto": lan_sync.PROTO_VERSION,
            "device": "SteamDeck",
            "device_id": self_id,
            "port": 40001,
            "salt": "1" * 32,
            "cert_fp": "2" * 64,
        }
    ).encode("utf-8")
    other_beacon = json.dumps(
        {
            "proto": lan_sync.PROTO_VERSION,
            "device": "DesktopPC",
            "device_id": other_id,
            "port": 40002,
            "salt": "3" * 32,
            "cert_fp": "4" * 64,
        }
    ).encode("utf-8")

    def _emit() -> None:
        time.sleep(0.08)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as tx:
            tx.sendto(self_beacon, ("127.0.0.1", test_port))
            tx.sendto(other_beacon, ("127.0.0.1", test_port))

    t = threading.Thread(target=_emit, daemon=True)
    t.start()
    peers = lan_sync.discover_peers(timeout=0.35, listen_port=test_port, trusted_path=trusted_self)
    t.join(timeout=1.0)

    assert len(peers) == 1
    assert peers[0].device == "DesktopPC"
    assert peers[0].device_id == other_id


def test_server_tracks_live_activity_and_sync_complete(tmp_path: Path) -> None:
    repo_host = tmp_path / "host"
    repo_cli = tmp_path / "cli"
    t_host = tmp_path / "t_host.json"
    t_cli = tmp_path / "t_cli.json"
    _make_rev(repo_host, "kiborg", "rev-host-1", b"host-save")
    _make_rev(repo_cli, "stellar-blade", "rev-deck-1", b"deck-save")

    with lan_sync.LanSyncServer(repo_host, "Dell", bind_host="127.0.0.1", broadcast=False, trusted_path=t_host) as srv:
        assert srv.activity.state == "waiting"
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        res = lan_sync.sync_with_peer(peer, srv.formatted_code, repo_cli, trusted_path=t_cli)
        assert res.pulled == 1 and res.pushed == 1

        act = srv.activity
        assert act.state == "completed"
        assert act.peer_device  # populated from X-Peer-Name / /sync-complete
        assert act.sent == 1
        assert act.recv == 1
        assert "stellar-blade" in act.games_received
        assert "kiborg" in act.games_sent


def test_save_origin_shows_remote_device_and_ludusavi(tmp_path: Path) -> None:
    from deckinstall.save_sync import SaveArchiveEntry
    from deckinstall.ui_dialogs.save_sync_dialog import (
        SaveTarget,
        _format_save_origin,
        build_save_rows,
    )

    t_deck = SaveTarget("Stellar Blade", tmp_path / "pfx1", None, None, None, "deckinstall")
    t_ludu = SaveTarget("Hollow Knight", tmp_path / "pfx2", None, None, None, "deckinstall")
    t_local = SaveTarget("Kiborg", tmp_path / "pfx3", None, None, None, "deckinstall")
    t_steam = SaveTarget("Returnal", tmp_path / "pfx4", None, 1649240, None, "steam")

    archives = [
        SaveArchiveEntry(
            path=tmp_path / "20261130-190000_ludusavi-import.zip",
            kind="save_snapshot",
            label="ludu",
            game_slug="hollow-knight",
            mtime=200.0,
            size_bytes=1024,
        ),
        SaveArchiveEntry(
            path=tmp_path / "20261130-190000_ludusavi-import.zip",
            kind="save_snapshot",
            label="orphan",
            game_slug="old-game",
            mtime=150.0,
            size_bytes=512,
        ),
    ]
    rows = {r.slug: r for r in build_save_rows([t_deck, t_ludu, t_local, t_steam], archives)}
    sync_origins = {"stellar-blade": "Valve Galileo"}
    local_dev = "Dell G15 5515"

    assert _format_save_origin(rows["stellar-blade"], sync_origins, local_dev)[0] == "Valve Galileo"
    assert _format_save_origin(rows["hollow-knight"], sync_origins, local_dev)[0] == "Ludusavi"
    assert _format_save_origin(rows["old-game"], sync_origins, local_dev)[0] == "Ludusavi"
    assert _format_save_origin(rows["kiborg"], sync_origins, local_dev)[0] == "Dell G15 5515"
    assert _format_save_origin(rows["returnal"], sync_origins, local_dev)[0] == "Steam"
