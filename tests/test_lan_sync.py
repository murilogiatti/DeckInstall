"""Unit tests for on-demand TLS 1.3 LAN/Tailscale P2P save repository sync."""

from __future__ import annotations

import hashlib
import http.client
import io
import json
import os
import re
import secrets
import threading
import time
import tracemalloc
import warnings
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue
from unittest.mock import Mock

import pytest

from deckinstall import lan_sync, play_monitor, save_sync
from deckinstall.i18n import tr
from deckinstall.ui_dialogs import lan_sync_dialog, save_sync_dialog


def _make_rev(repo_root: Path, game: str, rev_id: str, payload: bytes) -> Path:
    revs = repo_root / game / "revs"
    revs.mkdir(parents=True, exist_ok=True)
    zp = revs / f"{rev_id}.zip"
    with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("save.dat", payload)
    return zp


def _confirm_codes(srv: lan_sync.LanSyncServer) -> Callable[[str, str], bool]:
    def confirm(device: str, sas: str) -> bool:
        activity = srv.activity
        assert activity.pending_pair_id and activity.pending_peer_device
        assert device == srv.device_name
        assert re.fullmatch(r"[0-9]{3} [0-9]{3}", sas)
        assert sas == activity.pending_sas
        assert srv.confirm_pairing(activity.pending_pair_id, True)
        return True

    return confirm


def _token_credentials(srv: lan_sync.LanSyncServer, client_path: Path) -> tuple[str, bytes]:
    token = lan_sync.list_trusted_peers(client_path)[srv.device_id]["token"]
    return lan_sync.get_self_device_id(client_path), bytes.fromhex(token)


def _pair_request(
    srv: lan_sync.LanSyncServer, action: str, payload: object
) -> tuple[int, bytes]:
    status, body, *_ = lan_sync._https_request(
        "127.0.0.1", srv.port, "POST", f"/pair/{action}", key=srv.key,
        expected_fp=srv.cert_fp, body=json.dumps(payload).encode(),
    )
    return status, body


def _start_pair(srv: lan_sync.LanSyncServer, client_fp: str = "a" * 64) -> dict[str, str]:
    status, body = _pair_request(
        srv, "start", {"device_id": "b" * 32, "device": "Cliente", "cert_fp": client_fp}
    )
    assert status == 200
    return json.loads(body)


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
        res = lan_sync.sync_with_peer(
            peer, srv.formatted_code, repo_deck, trusted_path=t_deck, confirm_sas=_confirm_codes(srv)
        )
        assert res.pulled == 1 and res.pushed == 1
        assert res.tls_version in ("TLSv1.3", "TLSv1.2")

    assert lan_sync.list_repo_revisions(repo_pc) == lan_sync.list_repo_revisions(repo_deck)

    # Deck <-> Laptop (3rd device converges with all 3 games)
    with lan_sync.LanSyncServer(repo_deck, "Deck", bind_host="127.0.0.1", broadcast=False, trusted_path=t_deck) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        res = lan_sync.sync_with_peer(
            peer, srv.code, repo_laptop, trusted_path=t_lap, confirm_sas=_confirm_codes(srv)
        )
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
        lan_sync.sync_with_peer(
            peer, srv.code, repo_client, trusted_path=t_cli, confirm_sas=_confirm_codes(srv)
        )
        client_id, token = _token_credentials(srv, t_cli)

        # Path traversal & zip-slip rejected
        st, *_ = lan_sync._https_request(
            "127.0.0.1", srv.port, "GET", "/rev/../../etc/passwd",
            key=token, peer_id=client_id, expected_fp=srv.cert_fp,
        )
        assert st == 400

        bad_zip = io.BytesIO()
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("../escape.txt", "evil")
        st_zip, *_ = lan_sync._https_request(
            "127.0.0.1", srv.port, "PUT", "/rev/kiborg/rev-bad",
            key=token, peer_id=client_id, expected_fp=srv.cert_fp, body=bad_zip.getvalue(),
        )
        assert st_zip == 400
        assert not (repo_host / "kiborg" / "revs" / "rev-bad.zip").exists()

        # Cert fingerprint mismatch rejected
        with pytest.raises(lan_sync.LanSyncError, match="fingerprint"):
            lan_sync._https_request(
                "127.0.0.1", srv.port, "GET", "/manifest",
                key=token, peer_id=client_id, expected_fp="0" * 64,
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
    assert first == (1, ())
    revs = lan_sync.list_repo_revisions(replica)
    assert "stellar-blade" in revs and len(revs["stellar-blade"]) == 1

    # Second call with unchanged saves publishes nothing new and preserves local save
    second = lan_sync.prepare_lan_replica(targets, replica)
    assert second == (0, ())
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
        res1 = lan_sync.sync_with_peer(
            peer, srv.formatted_code, repo_cli, trusted_path=t_cli, confirm_sas=_confirm_codes(srv)
        )
        assert res1.pulled == 1 and res1.paired is True

    assert (t_host.stat().st_mode & 0o777) == 0o600
    assert (t_cli.stat().st_mode & 0o777) == 0o600
    saved_on_cli = lan_sync.list_trusted_peers(t_cli)
    saved_on_host = lan_sync.list_trusted_peers(t_host)
    assert peer.device_id in saved_on_cli
    assert saved_on_cli[peer.device_id]["cert_fp"] == peer.cert_fp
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
    with lan_sync.LanSyncServer(repo_cli, "Laptop", bind_host="127.0.0.1", broadcast=False, trusted_path=t_cli) as srv_rev:
        peer_rev = lan_sync.probe_peer("127.0.0.1", srv_rev.port)
        res_rev = lan_sync.sync_with_peer(peer_rev, "", repo_host, trusted_path=t_host)
        assert res_rev.pushed == 1 and res_rev.pulled == 0 and res_rev.paired is True

    with lan_sync.LanSyncServer(repo_host, "SteamDeck", bind_host="127.0.0.1", broadcast=False, trusted_path=t_host) as srv2:
        peer2 = lan_sync.probe_peer("127.0.0.1", srv2.port)

        # 3. /pair/start requires the code key even for a trusted device.
        st_pair, *_ = lan_sync._https_request(
            "127.0.0.1",
            srv2.port,
            "POST",
            "/pair/start",
            key=token_bytes,
            expected_fp=srv2.cert_fp,
            body=json.dumps({"device_id": client_id, "device": "test", "cert_fp": "a" * 64}).encode(),
            peer_id=client_id,
        )
        assert st_pair == 403

        # 4. Revoking the peer on the host immediately blocks token reconnects
        assert lan_sync.forget_trusted_peer(client_id, path=t_host) is True
        with pytest.raises(lan_sync.LanSyncError):
            lan_sync.sync_with_peer(peer2, "", repo_cli, trusted_path=t_cli)


@pytest.mark.parametrize("rejecting_side", ["host", "client", "client-timeout"])
def test_pairing_rejection_saves_neither_peer(tmp_path: Path, rejecting_side: str) -> None:
    host_state, client_state = tmp_path / "host.json", tmp_path / "client.json"
    with lan_sync.LanSyncServer(
        tmp_path / "host", "Host", bind_host="127.0.0.1", broadcast=False, trusted_path=host_state
    ) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)

        def confirm(_device: str, sas: str) -> bool:
            activity = srv.activity
            assert activity.pending_sas == sas
            assert srv.confirm_pairing(activity.pending_pair_id, rejecting_side != "host")
            assert not lan_sync.list_trusted_peers(host_state)
            assert not lan_sync.list_trusted_peers(client_state)
            if rejecting_side == "client-timeout":
                raise TimeoutError
            return rejecting_side == "host"

        with pytest.raises(lan_sync.LanSyncError, match="Pairing cancelled"):
            lan_sync.sync_with_peer(
                peer, srv.code, tmp_path / "client", trusted_path=client_state, confirm_sas=confirm
            )
        assert not lan_sync.list_trusted_peers(host_state)
        assert not lan_sync.list_trusted_peers(client_state)
        assert srv.activity.state == "waiting"
        assert not srv.activity.pending_pair_id
        _start_pair(srv)


def test_pairing_polls_until_host_confirms(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    host_state, client_state = tmp_path / "host.json", tmp_path / "client.json"
    with lan_sync.LanSyncServer(
        tmp_path / "host", "Host", bind_host="127.0.0.1", broadcast=False, trusted_path=host_state
    ) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        _make_rev(srv.repo_root, "game", "rev-1", b"host")
        request = lan_sync._https_request
        confirm_statuses: list[int] = []
        confirmed_ids: list[str] = []

        def observe_request(host, port, method, path, **kwargs):
            result = request(host, port, method, path, **kwargs)
            if path == "/pair/confirm":
                confirm_statuses.append(result[0])
                if result[0] == 202:
                    assert not lan_sync.list_trusted_peers(host_state)
                    assert not lan_sync.list_trusted_peers(client_state)
                    assert srv.confirm_pairing(srv.activity.pending_pair_id, True)
                elif result[0] == 200:
                    confirmed_ids.append(json.loads(kwargs["body"])["pair_id"])
            return result

        monkeypatch.setattr(lan_sync, "_https_request", observe_request)
        monkeypatch.setattr(lan_sync, "PAIR_POLL_SECS", 0.01)
        result = lan_sync.sync_with_peer(
            peer, srv.code, tmp_path / "client", trusted_path=client_state,
            confirm_sas=lambda _device, sas: sas == srv.activity.pending_sas,
        )
        assert confirm_statuses == [202, 200]
        assert result.paired and result.pulled == 1
        client_id, token = _token_credentials(srv, client_state)
        new_pair_id = _start_pair(srv)["pair_id"]
        assert _pair_request(srv, "cancel", {"pair_id": confirmed_ids[0]})[0] == 409
        assert lan_sync.list_trusted_peers(host_state)[client_id]["token"] == token.hex()
        assert _pair_request(srv, "nonce", {"pair_id": new_pair_id, "nc": "c" * 64})[0] == 200


def test_client_rejects_wrong_host_nonce(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    host_state, client_state = tmp_path / "host.json", tmp_path / "client.json"
    pair_reply = lan_sync._SyncRequestHandler._pair_reply

    def reveal_different_nonce(handler, msg):
        status, payload = pair_reply(handler, msg)
        if handler.path == "/pair/nonce":
            nh = payload["nh"]
            payload["nh"] = ("1" if nh[0] == "0" else "0") + nh[1:]
        return status, payload

    monkeypatch.setattr(lan_sync._SyncRequestHandler, "_pair_reply", reveal_different_nonce)
    with lan_sync.LanSyncServer(
        tmp_path / "host", "Host", bind_host="127.0.0.1", broadcast=False, trusted_path=host_state
    ) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)

        def unexpected_prompt(_device: str, _sas: str) -> bool:
            pytest.fail("An invalid commitment must abort before the visual confirmation")

        with pytest.raises(lan_sync.LanSyncError, match="Invalid host nonce commitment"):
            lan_sync.sync_with_peer(
                peer, srv.code, tmp_path / "client", trusted_path=client_state, confirm_sas=unexpected_prompt
            )
        assert not lan_sync.list_trusted_peers(host_state)
        assert not lan_sync.list_trusted_peers(client_state)
        assert not srv.activity.pending_pair_id
        _start_pair(srv)


def test_host_can_cancel_after_accepting_sas(tmp_path: Path) -> None:
    host_state = tmp_path / "host.json"
    with lan_sync.LanSyncServer(
        tmp_path / "host", "Host", bind_host="127.0.0.1", broadcast=False, trusted_path=host_state
    ) as srv:
        pair_id = _start_pair(srv)["pair_id"]
        assert _pair_request(srv, "nonce", {"pair_id": pair_id, "nc": "c" * 64})[0] == 200
        assert srv.confirm_pairing(pair_id, True)
        assert srv.activity.pending_pair_accepted
        assert srv.confirm_pairing(pair_id, False)
        assert not srv.activity.pending_pair_id
        assert _pair_request(srv, "confirm", {"pair_id": pair_id})[0] == 403
        assert not lan_sync.list_trusted_peers(host_state)
        _start_pair(srv)


def test_pairing_order_body_validation_replay_and_expiry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with lan_sync.LanSyncServer(
        tmp_path / "host", "Host", bind_host="127.0.0.1", broadcast=False, trusted_path=tmp_path / "host.json"
    ) as srv:
        nonce_msg = {"pair_id": "b" * 32, "nc": "c" * 64}
        assert _pair_request(srv, "nonce", nonce_msg)[0] == 403
        assert _pair_request(srv, "start", [])[0] == 400
        assert _pair_request(srv, "start", "x" * 4096)[0] == 400
        assert _pair_request(srv, "nonce", {**nonce_msg, "nc": 123})[0] == 400
        assert _pair_request(srv, "nonce", {**nonce_msg, "pair_id": "00"})[0] == 400
        start = _start_pair(srv)
        pair_id = start["pair_id"]
        wrong_id = "d" * 32 if pair_id != "d" * 32 else "e" * 32
        assert _pair_request(srv, "cancel", {"pair_id": wrong_id})[0] == 403
        nonce_msg["pair_id"] = pair_id
        assert not srv.confirm_pairing(pair_id, True)
        assert _pair_request(srv, "confirm", {"pair_id": pair_id})[0] == 403
        assert _pair_request(
            srv, "start", {"device_id": "b" * 32, "device": "Cliente", "cert_fp": "a" * 64}
        )[0] == 409
        with monkeypatch.context() as fixed_nonce:
            fixed_nonce.setattr(lan_sync.secrets, "token_hex", lambda _n: "d" * 32)
            assert _pair_request(srv, "nonce", nonce_msg)[0] == 200
            assert _pair_request(srv, "nonce", nonce_msg)[0] == 403
        assert _pair_request(srv, "nonce", {**nonce_msg, "nc": "e" * 64})[0] == 403
        assert srv.activity.pending_pair_id == pair_id
        assert srv.confirm_pairing(pair_id, True)
        assert srv._httpd is not None
        with srv._httpd.lock:
            assert srv._httpd.pending_pair is not None
            srv._httpd.pending_pair.expires_at = 0
        assert _pair_request(srv, "confirm", {"pair_id": pair_id})[0] == 403
        assert _pair_request(srv, "nonce", nonce_msg)[0] == 403
        assert not lan_sync.list_trusted_peers(srv.trusted_path)
        assert _start_pair(srv)["pair_id"] != pair_id


def test_data_endpoints_reject_code_auth(tmp_path: Path) -> None:
    with lan_sync.LanSyncServer(
        tmp_path / "host", "Host", bind_host="127.0.0.1", broadcast=False, trusted_path=tmp_path / "host.json"
    ) as srv:
        for method, path, body in (
            ("GET", "/manifest", b""),
            ("GET", "/rev/game/rev-1", b""),
            ("PUT", "/rev/game/rev-1", b"zip"),
            ("POST", "/sync-complete", b"{}"),
        ):
            status, *_ = lan_sync._https_request(
                "127.0.0.1", srv.port, method, path, key=srv.key, expected_fp=srv.cert_fp, body=body
            )
            assert status == 403


def test_separate_handshakes_show_different_sas(tmp_path: Path) -> None:
    with (
        lan_sync.LanSyncServer(
            tmp_path / "host", "Host", bind_host="127.0.0.1", broadcast=False,
            trusted_path=tmp_path / "host.json",
        ) as host,
        lan_sync.LanSyncServer(
            tmp_path / "relay", "Host", bind_host="127.0.0.1", broadcast=False,
            trusted_path=tmp_path / "relay.json",
        ) as relay,
    ):
        assert host.cert_fp != relay.cert_fp
        # A relay terminates independent TLS and pairing exchanges on each side.
        # Retry the simulated comparison if two six-digit values coincide by chance.
        for _ in range(3):
            codes = []
            for srv, client_fp in ((host, relay.cert_fp), (relay, "a" * 64)):
                start = _start_pair(srv, client_fp)
                status, body = _pair_request(srv, "nonce", {"pair_id": start["pair_id"], "nc": "c" * 64})
                assert status == 200
                nh = json.loads(body)["nh"]
                assert start["commit"] == lan_sync._pair_commit(start["pair_id"], nh, srv.cert_fp)
                codes.append(srv.activity.pending_sas)
                assert srv.confirm_pairing(start["pair_id"], False)
            if codes[0] != codes[1]:
                break
        else:
            pytest.fail("Three independent pairs produced the same visual codes")


def test_probe_reports_incompatible_protocol(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        lan_sync, "_https_request", lambda *a, **kw: (200, b'{"proto":"deckinstall-sync-v1"}', "", "")
    )
    with pytest.raises(lan_sync.LanSyncError, match="Incompatible DeckInstall sync protocol version"):
        lan_sync.probe_peer("127.0.0.1", 1)


def test_security_impersonation_immutable_revs_and_restore_hardening(tmp_path: Path) -> None:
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
        lan_sync.sync_with_peer(
            real_peer, real_srv.formatted_code, repo_cli, trusted_path=t_cli,
            confirm_sas=_confirm_codes(real_srv),
        )
        client_id, token = _token_credentials(real_srv, t_cli)

        # Immutable revision protection: PUT to existing rev_id returns 409 and preserves original
        tampered = io.BytesIO()
        with zipfile.ZipFile(tampered, "w") as zf:
            zf.writestr("save.dat", b"tampered")
        st_conflict, *_ = lan_sync._https_request(
            "127.0.0.1",
            real_srv.port,
            "PUT",
            "/rev/stella/rev-1",
            key=token,
            peer_id=client_id,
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

    # 2. Startup folder and dangerous script/plugin suffixes are blocked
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

    with lan_sync.LanSyncServer(repo_host, "Laptop", bind_host="127.0.0.1", broadcast=False, trusted_path=t_host) as srv:
        assert srv.activity.state == "waiting"
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        res = lan_sync.sync_with_peer(
            peer, srv.formatted_code, repo_cli, trusted_path=t_cli, confirm_sas=_confirm_codes(srv)
        )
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
    local_dev = "ROG Strix G16"

    assert _format_save_origin(rows["stellar-blade"], sync_origins, local_dev)[0] == "Valve Galileo"
    assert _format_save_origin(rows["hollow-knight"], sync_origins, local_dev)[0] == "Ludusavi"
    assert _format_save_origin(rows["old-game"], sync_origins, local_dev)[0] == "Ludusavi"
    assert _format_save_origin(rows["kiborg"], sync_origins, local_dev)[0] == "ROG Strix G16"
    assert _format_save_origin(rows["returnal"], sync_origins, local_dev)[0] == "Steam"


def test_validate_zip_bytes_rejects_zip_bombs_and_accepts_normal_zip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    normal_buf = io.BytesIO()
    with zipfile.ZipFile(normal_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("save/slot1.sav", b"normal-save-payload-12345")
    assert lan_sync.validate_zip_bytes(normal_buf.getvalue()) is True

    # Zero-padded saves compress far beyond 200x and must still be accepted (no ratio cap).
    padded_buf = io.BytesIO()
    with zipfile.ZipFile(padded_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("save/zeros.bin", b"\x00" * (2 * 1024 * 1024))
    assert lan_sync.validate_zip_bytes(padded_buf.getvalue()) is True

    # Entry count limit (> MAX_ZIP_ENTRIES)
    monkeypatch.setattr(lan_sync, "MAX_ZIP_ENTRIES", 3)
    many_buf = io.BytesIO()
    with zipfile.ZipFile(many_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for i in range(4):
            zf.writestr(f"save/f{i}.txt", b"x")
    assert lan_sync.validate_zip_bytes(many_buf.getvalue()) is False

    # Total uncompressed limit (> MAX_ZIP_UNCOMPRESSED_BYTES)
    monkeypatch.setattr(lan_sync, "MAX_ZIP_ENTRIES", 20_000)
    monkeypatch.setattr(lan_sync, "MAX_ZIP_UNCOMPRESSED_BYTES", 100)
    big_buf = io.BytesIO()
    with zipfile.ZipFile(big_buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("save/a.bin", b"a" * 60)
        zf.writestr("save/b.bin", b"b" * 60)
    assert lan_sync.validate_zip_bytes(big_buf.getvalue()) is False


def test_slowloris_header_deadline_closes_slow_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import socket
    import time

    monkeypatch.setattr(lan_sync, "HEADER_DEADLINE_SECS", 0.3)
    repo_host = tmp_path / "host"
    repo_host.mkdir()
    t_host = tmp_path / "t_host.json"

    with lan_sync.LanSyncServer(
        repo_host, "Host", bind_host="127.0.0.1", broadcast=False, trusted_path=t_host
    ) as srv:
        ctx = lan_sync._client_ssl_context()
        raw = socket.create_connection(("127.0.0.1", srv.port), timeout=2.0)
        tls = ctx.wrap_socket(raw)
        try:
            tls.sendall(b"GET /info HTTP/1.1\r\n")
            closed = False
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                try:
                    tls.sendall(b"X-Slow: 1\r\n")
                    data = tls.recv(1024)
                    if data == b"":
                        closed = True
                        break
                except (OSError, TimeoutError):
                    closed = True
                    break
                time.sleep(0.1)
            assert closed is True
        finally:
            tls.close()


def test_per_ip_connection_limit_rejects_fifth_connection(tmp_path: Path) -> None:
    import socket

    repo_host = tmp_path / "host"
    repo_host.mkdir()
    t_host = tmp_path / "t_host.json"

    with lan_sync.LanSyncServer(
        repo_host, "Host", bind_host="127.0.0.1", broadcast=False, trusted_path=t_host
    ) as srv:
        ctx = lan_sync._client_ssl_context()
        held: list[socket.socket] = []
        try:
            for _ in range(4):
                s = ctx.wrap_socket(socket.create_connection(("127.0.0.1", srv.port), timeout=2.0))
                # Leave the request pending so the server keeps each connection open.
                held.append(s)

            # 5th simultaneous connection from 127.0.0.1 should be rejected/closed immediately
            fifth_raw = socket.create_connection(("127.0.0.1", srv.port), timeout=2.0)
            fifth: socket.socket | None = None
            try:
                try:
                    fifth = ctx.wrap_socket(fifth_raw)
                    data = fifth.recv(1024)
                    assert data == b""
                except TimeoutError:
                    pytest.fail("The fifth connection stayed open")
                except OSError:
                    pass
            finally:
                if fifth is not None:
                    fifth.close()
                fifth_raw.close()
        finally:
            for s in held:
                s.close()


def test_preauth_limit_preserves_token_capacity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reading_pair_body: Queue[int] = Queue()
    release_pair_bodies = threading.Event()
    trusted_path = tmp_path / "trusted.json"
    peer_id, token = "a" * 32, bytes.fromhex("b" * 64)
    lan_sync.save_trusted_peer(peer_id, "Peer", token.hex(), trusted_path)

    def init_http_server(server: lan_sync._SyncHTTPServer, _address: object, handler_class: type) -> None:
        server.RequestHandlerClass = handler_class

    def run_worker(server: lan_sync._SyncHTTPServer, sock: Mock, address: tuple[str, int]) -> None:
        server.process_request_thread(sock, address)

    # Exercise HTTP parsing, authentication and admission without opening a real socket.
    monkeypatch.setattr(lan_sync.http.server.ThreadingHTTPServer, "__init__", init_http_server)
    monkeypatch.setattr(lan_sync.http.server.ThreadingHTTPServer, "process_request", run_worker)
    tls = Mock()
    tls.wrap_socket.side_effect = lambda sock, **_: sock
    repo = tmp_path / "repo"
    repo.mkdir()
    pair_key = b"pairing key"
    server = lan_sync._SyncHTTPServer(
        ("127.0.0.1", 0), repo, pair_key, "Host", "c" * 32, "", "d" * 64, tls, trusted_path=trusted_path,
    )

    def request(path: str, source: int, *, slow_body: bool = False) -> int | None:
        method, body, key = ("POST", b"[]", pair_key) if path.startswith("/pair/") else ("GET", b"", token)
        nonce = secrets.token_hex(16)
        digest = hashlib.sha256(body).hexdigest()
        signature = lan_sync.sign_request(key, method, path, nonce, server.cert_fp, digest)
        headers = (
            f"{method} {path} HTTP/1.0\r\nContent-Length: {len(body)}\r\n"
            f"X-Nonce: {nonce}\r\nX-Sig: {signature}\r\nX-Body-SHA256: {digest}\r\nX-Peer-Id: {peer_id}\r\n\r\n"
        ).encode()

        def slow_stream():
            yield headers
            reading_pair_body.put(source)
            release_pair_bodies.wait(timeout=10)
            yield body
            yield b""

        response = io.BytesIO()
        sock = Mock()
        sock.sendall.side_effect = response.write
        if slow_body:
            sock.makefile.return_value.read1.side_effect = slow_stream()
        else:
            sock.makefile.return_value = io.BytesIO(headers + body)
        server.process_request(sock, (f"127.0.0.{source}", 12345))
        wire = response.getvalue()
        return int(wire.split(maxsplit=2)[1]) if wire else None

    with ThreadPoolExecutor(max_workers=8) as pool:
        pending = []
        try:
            for index in range(8):
                source = 2 + index // 4
                pending.append(pool.submit(request, "/pair/start", source, slow_body=True))
                assert reading_pair_body.get(timeout=3) == source
            assert request("/pair/start", 4) == 503
            assert request("/info", 4) == 503
            assert request("/manifest", 4) == 200
        finally:
            release_pair_bodies.set()
        assert all(future.result(timeout=5) == 400 for future in pending)
        assert request("/info", 4) == 200


def test_put_returns_507_on_low_disk_or_session_quota(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_host = tmp_path / "host"
    repo_cli = tmp_path / "cli"
    repo_host.mkdir()
    _make_rev(repo_cli, "kiborg", "rev-cli-1", b"payload-1")
    _make_rev(repo_cli, "kiborg", "rev-cli-2", b"payload-2")

    t_host, t_cli = tmp_path / "t_host.json", tmp_path / "t_cli.json"
    with lan_sync.LanSyncServer(
        repo_host, "Host", bind_host="127.0.0.1", broadcast=False, trusted_path=t_host
    ) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        zip_bytes = (repo_cli / "kiborg" / "revs" / "rev-cli-1.zip").read_bytes()
        lan_sync.sync_with_peer(
            peer, srv.code, tmp_path / "empty", trusted_path=t_cli, confirm_sas=_confirm_codes(srv)
        )
        client_id, token = _token_credentials(srv, t_cli)

        # Simulate disk below MIN_FREE_DISK_BYTES
        monkeypatch.setattr(lan_sync, "_free_disk_bytes", lambda _p: lan_sync.MIN_FREE_DISK_BYTES)
        st, *_ = lan_sync._https_request(
            "127.0.0.1", srv.port, "PUT", "/rev/kiborg/rev-cli-1",
            key=token, peer_id=client_id, expected_fp=srv.cert_fp, body=zip_bytes,
        )
        assert st == 507
        result = lan_sync.sync_with_peer(peer, "", repo_cli, trusted_path=t_cli)
        assert result.failures == (("kiborg", "disk_full"),)
        assert srv.activity.failures == result.failures

        # Restore disk space, test per-peer session quota
        monkeypatch.setattr(lan_sync, "_free_disk_bytes", lambda _p: 10 * 1024 * 1024 * 1024)
        monkeypatch.setattr(lan_sync, "MAX_PEER_SESSION_BYTES", len(zip_bytes))
        result = lan_sync.sync_with_peer(peer, "", repo_cli, trusted_path=t_cli)
        assert result.pushed == 1
        assert result.failures == (("kiborg", "quota"),)
        assert srv.activity.state == "completed"
        assert srv.activity.failures == result.failures
        assert (repo_host / "kiborg" / "revs" / "rev-cli-1.zip").is_file()
        assert not (repo_host / "kiborg" / "revs" / "rev-cli-2.zip").exists()



def test_put_body_that_differs_from_its_signed_sha256_is_rejected(tmp_path: Path) -> None:
    """The signature covers the declared SHA-256; a body swapped behind it must not be stored."""
    repo_host, repo_client = tmp_path / "host", tmp_path / "client"
    _make_rev(repo_host, "kiborg", "rev-1", b"ok")
    t_host, t_cli = tmp_path / "t_host.json", tmp_path / "t_cli.json"
    with lan_sync.LanSyncServer(repo_host, "Host", bind_host="127.0.0.1", broadcast=False, trusted_path=t_host) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        lan_sync.sync_with_peer(peer, srv.code, repo_client, trusted_path=t_cli, confirm_sas=_confirm_codes(srv))
        client_id, token = _token_credentials(srv, t_cli)

        def _zip(payload: bytes) -> bytes:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr("save.dat", payload)
            return buf.getvalue()

        signed, swapped = _zip(b"AAAA"), _zip(b"BBBB")
        assert len(signed) == len(swapped) and signed != swapped
        path, nonce = "/rev/kiborg/rev-swap", secrets.token_hex(16)
        declared = hashlib.sha256(signed).hexdigest()
        conn = http.client.HTTPSConnection("127.0.0.1", srv.port, context=lan_sync._client_ssl_context(), timeout=15)
        try:
            conn.request("PUT", path, body=swapped, headers={
                "X-Nonce": nonce, "X-Body-SHA256": declared, "X-Peer-Id": client_id,
                "X-Sig": lan_sync.sign_request(token, "PUT", path, nonce, srv.cert_fp, declared),
                "Content-Length": str(len(swapped)),
            })
            status = conn.getresponse().status
        finally:
            conn.close()
        assert status == 400
        assert not (repo_host / "kiborg" / "revs" / "rev-swap.zip").exists()


def test_received_revision_is_flushed_before_and_after_it_appears(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from deckinstall import save_sync_repo

    source = _make_rev(tmp_path / "source", "kiborg", "rev-1", b"save")
    data = source.read_bytes()
    target = tmp_path / "dest" / "kiborg" / "revs" / "rev-1.zip"
    calls: list[str] = []

    def fsync(_fd: int) -> None:
        assert not target.exists()
        calls.append("file")

    def fsync_dir(path: Path, directory: bool = False) -> None:
        assert directory and target.read_bytes() == data
        calls.append(path.name)

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(save_sync_repo, "_fsync_path", fsync_dir)
    digest = hashlib.sha256(data).hexdigest()
    assert lan_sync._receive_revision(target, len(data), digest, io.BytesIO(data).read)
    assert calls == ["file", "revs", "kiborg"]
    assert not lan_sync._receive_revision(target, 5, "", io.BytesIO(b"other").read)
    assert target.read_bytes() == data


def test_duplicate_revision_manifests_cannot_dodge_the_entry_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    from deckinstall import save_sync_repo

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf, warnings.catch_warnings():
        warnings.simplefilter("ignore")  # duplicate names
        for _ in range(5):
            zf.writestr(save_sync_repo.REV_MANIFEST, b"{}")
    monkeypatch.setattr(lan_sync, "MAX_ZIP_ENTRIES", 10)
    assert lan_sync.validate_zip_bytes(buf.getvalue()) is False
    one = io.BytesIO()
    with zipfile.ZipFile(one, "w") as zf:
        zf.writestr(save_sync_repo.REV_MANIFEST, b"{}")
        zf.writestr("users/steamuser/Documents/a.sav", b"x")
    assert lan_sync.validate_zip_bytes(one.getvalue()) is True


def _make_stored_rev(repo: Path, game: str, size: int) -> Path:
    path = repo / game / "revs" / "rev-1.zip"
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as zf, zf.open("save.dat", "w") as save:
        while size:
            count = min(size, 1024 * 1024)
            save.write(os.urandom(count))
            size -= count
    return path


def test_large_revisions_stream_both_ways_with_bounded_memory(tmp_path: Path) -> None:
    from deckinstall.fsutil import file_sha256

    host, client = tmp_path / "host", tmp_path / "client"
    size = 300 * 1024 * 1024
    host_rev = _make_stored_rev(host, "host-game", size)
    client_rev = _make_stored_rev(client, "client-game", size)
    with lan_sync.LanSyncServer(
        host, bind_host="127.0.0.1", broadcast=False, trusted_path=tmp_path / "host.json",
    ) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        tracemalloc.start()
        try:
            result = lan_sync.sync_with_peer(
                peer, srv.code, client, trusted_path=tmp_path / "client.json", confirm_sas=_confirm_codes(srv),
            )
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
    assert not result.failures
    assert result.pulled == result.pushed == 1
    assert peak < size // 3
    assert file_sha256(client / host_rev.relative_to(host)) == file_sha256(host_rev)
    assert file_sha256(host / client_rev.relative_to(client)) == file_sha256(client_rev)


@pytest.mark.parametrize("large_first", [True, False])
@pytest.mark.parametrize("limit", ["MAX_REV_BYTES", "MAX_ZIP_UNCOMPRESSED_BYTES", "MAX_ZIP_FILE_BYTES"])
def test_oversize_game_does_not_block_other_games(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, large_first: bool, limit: str,
) -> None:
    host, client = tmp_path / "host", tmp_path / "client"
    large, small = ("a-large", "z-small") if large_first else ("z-large", "a-small")
    _make_stored_rev(host, f"{large}-host", 4096)
    _make_stored_rev(client, f"{large}-client", 4096)
    _make_rev(host, f"{small}-host", "rev-1", b"host save")
    _make_rev(client, f"{small}-client", "rev-1", b"client save")
    monkeypatch.setattr(lan_sync, limit, 2048)

    with lan_sync.LanSyncServer(
        host, bind_host="127.0.0.1", broadcast=False, trusted_path=tmp_path / "host.json",
    ) as srv:
        result = lan_sync.sync_with_peer(
            lan_sync.probe_peer("127.0.0.1", srv.port), srv.code, client,
            trusted_path=tmp_path / "client.json", confirm_sas=_confirm_codes(srv),
        )
        assert srv.activity.state == "completed"
        assert set(srv.activity.failures) == set(result.failures)
    assert set(result.failures) == {(f"{large}-host", "too_large"), (f"{large}-client", "too_large")}
    assert result.pulled == result.pushed == 1
    assert list(lan_sync.list_repo_revisions(host)) == sorted([
        f"{large}-host", f"{small}-client", f"{small}-host",
    ])
    assert list(lan_sync.list_repo_revisions(client)) == sorted([
        f"{large}-client", f"{small}-client", f"{small}-host",
    ])
    assert not list(tmp_path.rglob("*.tmp"))


def test_interrupted_put_discards_temporary_revision(tmp_path: Path) -> None:
    host, client = tmp_path / "host", tmp_path / "client"
    client_state = tmp_path / "client.json"
    data = _make_stored_rev(tmp_path / "source", "game", 2 * 1024 * 1024).read_bytes()

    with lan_sync.LanSyncServer(
        host, bind_host="127.0.0.1", broadcast=False, trusted_path=tmp_path / "host.json",
    ) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        lan_sync.sync_with_peer(peer, srv.code, client, trusted_path=client_state, confirm_sas=_confirm_codes(srv))
        client_id, token = _token_credentials(srv, client_state)
        path, nonce = "/rev/game/rev-1", secrets.token_hex(16)
        digest = hashlib.sha256(data).hexdigest()
        conn = http.client.HTTPSConnection(peer.host, peer.port, context=lan_sync._client_ssl_context(), timeout=5)
        revs_dir = host / "game" / "revs"
        try:
            conn.request("PUT", path, body=data[:len(data) // 2], headers={
                "X-Nonce": nonce, "X-Body-SHA256": digest, "X-Peer-Id": client_id,
                "X-Sig": lan_sync.sign_request(token, "PUT", path, nonce, srv.cert_fp, digest),
                "Content-Length": str(len(data)),
            })
            deadline = time.monotonic() + 5
            while not list(revs_dir.glob("*.tmp")) and time.monotonic() < deadline:
                time.sleep(0.01)
            assert list(revs_dir.glob("*.tmp"))
            assert not list(revs_dir.glob("*.zip"))
        finally:
            conn.close()
        deadline = time.monotonic() + 5
        while not srv.activity.failures and time.monotonic() < deadline:
            time.sleep(0.01)
        assert srv.activity.failures == (("game", "transfer"),)
        assert not list(revs_dir.iterdir())


@pytest.mark.parametrize("changed_body", [False, True], ids=["interrupted", "hash_mismatch"])
def test_failed_get_discards_temporary_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed_body: bool,
) -> None:
    host, client = tmp_path / "host", tmp_path / "client"
    _make_stored_rev(host, "broken", 4 * 1024)
    _make_rev(host, "working", "rev-1", b"works")
    send_signed = lan_sync._SyncRequestHandler._send_signed

    def send(handler, status, body, content_type, key, nonce, *, revision=None):
        if handler.path == "/rev/broken/rev-1":
            length, digest, source = revision
            data = source.read()
            altered = data[:-1] + bytes([data[-1] ^ 1]) if changed_body else data[:len(data) // 2]
            revision = (length, digest, io.BytesIO(altered))
        return send_signed(handler, status, body, content_type, key, nonce, revision=revision)

    monkeypatch.setattr(lan_sync._SyncRequestHandler, "_send_signed", send)
    with lan_sync.LanSyncServer(
        host, bind_host="127.0.0.1", broadcast=False, trusted_path=tmp_path / "host.json",
    ) as srv:
        result = lan_sync.sync_with_peer(
            lan_sync.probe_peer("127.0.0.1", srv.port), srv.code, client,
            trusted_path=tmp_path / "client.json", confirm_sas=_confirm_codes(srv),
        )
        assert srv.activity.state == "completed"
        assert srv.activity.failures == result.failures
    assert result.failures == (("broken", "hash_mismatch" if changed_body else "transfer"),)
    assert result.pulled == 1
    assert not list((client / "broken" / "revs").iterdir())
    assert (client / "working" / "revs" / "rev-1.zip").is_file()


@pytest.mark.parametrize("direction", ["pull", "push"])
def test_low_disk_space_only_fails_affected_game(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, direction: str,
) -> None:
    host, client = tmp_path / "host", tmp_path / "client"
    sender, receiver = (host, client) if direction == "pull" else (client, host)
    refused = _make_stored_rev(sender, "a-no-room", 8 * 1024 * 1024)
    with zipfile.ZipFile(refused, "a") as zf:
        zf.writestr("deckinstall-revision.json", json.dumps({"game_name": "A Game Without Room"}))
    _make_rev(sender, "small", "rev-1", b"fits")
    _make_rev(receiver, "return", "rev-1", b"still sends back")

    def free_disk(path: Path) -> int:
        if receiver in path.parents and "a-no-room" in path.parts:
            return lan_sync.MIN_FREE_DISK_BYTES
        return 16 * 1024**3

    monkeypatch.setattr(lan_sync, "_free_disk_bytes", free_disk)
    with lan_sync.LanSyncServer(
        host, bind_host="127.0.0.1", broadcast=False, trusted_path=tmp_path / "host.json",
    ) as srv:
        result = lan_sync.sync_with_peer(
            lan_sync.probe_peer("127.0.0.1", srv.port), srv.code, client,
            trusted_path=tmp_path / "client.json", confirm_sas=_confirm_codes(srv),
        )
        assert srv.activity.state == "completed"
        assert srv.activity.failures == (("a-no-room", "disk_full"),)
        assert dict(srv.activity.game_names)["a-no-room"] == "A Game Without Room"
    if direction == "pull":
        assert dict(result.peer_game_names)["a-no-room"] == "A Game Without Room"
    assert result.failures == (("a-no-room", "disk_full"),)
    assert result.pulled == result.pushed == 1
    assert set(lan_sync.list_repo_revisions(receiver)) == {"small", "return"}
    assert not list(receiver.rglob("*.tmp"))


def test_pull_session_quota_is_cumulative_and_does_not_block_push(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    host, client = tmp_path / "host", tmp_path / "client"
    _make_stored_rev(host, "a-too-big-for-budget", 4096)
    fits = _make_stored_rev(host, "b-fits", 1024)
    _make_rev(host, "c-no-budget-left", "rev-1", b"still over quota")
    _make_rev(client, "uploaded", "rev-1", b"push has a separate receive budget")
    monkeypatch.setattr(lan_sync, "MAX_PEER_SESSION_BYTES", fits.stat().st_size)
    with lan_sync.LanSyncServer(
        host, bind_host="127.0.0.1", broadcast=False, trusted_path=tmp_path / "host.json",
    ) as srv:
        result = lan_sync.sync_with_peer(
            lan_sync.probe_peer("127.0.0.1", srv.port), srv.code, client,
            trusted_path=tmp_path / "client.json", confirm_sas=_confirm_codes(srv),
        )
        assert srv.activity.failures == result.failures
    assert result.failures == (("a-too-big-for-budget", "quota"), ("c-no-budget-left", "quota"))
    assert result.pulled == result.pushed == 1
    assert set(lan_sync.list_repo_revisions(client)) == {"b-fits", "uploaded"}
    assert not list(client.rglob("*.tmp"))


def test_manifest_running_metadata_is_available_before_transfer_and_ignored_by_old_filter(tmp_path: Path) -> None:
    host, client = tmp_path / "host", tmp_path / "client"
    _make_rev(host, "playing", "rev-1", b"save")
    client_state = tmp_path / "client.json"
    seen: list[tuple[str, ...]] = []

    def before_transfer(running: tuple[str, ...]) -> None:
        assert not lan_sync.list_repo_revisions(client)
        seen.append(running)

    with lan_sync.LanSyncServer(
        host, bind_host="127.0.0.1", broadcast=False, trusted_path=tmp_path / "host.json",
        running_slugs=lambda: ["playing", "running-without-revision"],
    ) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        result = lan_sync.sync_with_peer(
            peer, srv.code, client, trusted_path=client_state, confirm_sas=_confirm_codes(srv),
            on_peer_running=before_transfer,
        )
        client_id, token = _token_credentials(srv, client_state)
        status, body, *_ = lan_sync._https_request(
            peer.host, peer.port, "GET", "/manifest", key=token, peer_id=client_id, expected_fp=srv.cert_fp,
        )
    assert result.peer_running == ("playing", "running-without-revision")
    assert seen == [result.peer_running]
    assert status == 200
    manifest = json.loads(body)
    assert manifest["_running"] == {"slugs": ["playing", "running-without-revision"]}
    assert {
        game: revisions for game, revisions in manifest.items()
        if isinstance(game, str) and isinstance(revisions, list)
    } == {"playing": ["rev-1"]}


def test_lan_running_linked_game_requires_confirmation_before_pull(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = tmp_path / "host"
    _make_rev(host, "original-game", "rev-1", b"save")
    prefix = tmp_path / "Prefixes" / "uid"
    prefix.mkdir(parents=True)
    save_sync._record_sync_link(prefix, host, None, "Renamed Game", "original-game", "save-id")
    target = save_sync.SyncGameTarget("Renamed Game", prefix)
    proc = tmp_path / "proc"
    (proc / "123").mkdir(parents=True)
    env = proc / "123" / "environ"
    env.write_bytes(b"WINEPREFIX=" + os.fsencode(prefix) + b"\0")
    monkeypatch.setattr(play_monitor, "_PROC_ROOT", str(proc))

    request = Mock(path="/manifest")
    request.server.repo_root = host
    request.server.running_slugs = lambda: lan_sync_dialog._running_target_slugs([target], host)
    request._authenticate_headers.return_value = (200, b"key", "nonce")
    lan_sync._SyncRequestHandler.do_GET(request)
    status, body, *_ = request._send_signed.call_args.args
    assert status == 200
    slugs = json.loads(body)["_running"]["slugs"]
    assert slugs == ["original-game"]
    env.unlink()
    item = save_sync.SyncPlanItem("Renamed Game", "original-game", prefix, "PULL", "")
    running = dict.fromkeys(slugs, "Other PC")
    messages: list[str] = []

    def decline(message: str) -> bool:
        messages.append(message)
        return False

    proceed, _ = save_sync_dialog._confirm_sync_game(
        item, sending=False, local_device="This PC", peer_running=running, confirm=decline,
    )
    assert not proceed
    assert messages == [tr("lan_sync.peer_running", name="Renamed Game", device="Other PC")]
    messages.clear()

    def accept_remote_then_launch_locally(message: str) -> bool:
        if not messages:
            env.write_bytes(b"WINEPREFIX=" + os.fsencode(prefix) + b"\0")
            messages.append(message)
            return True
        return decline(message)

    proceed, _ = save_sync_dialog._confirm_sync_game(
        item, sending=False, local_device="This PC", peer_running=running, confirm=accept_remote_then_launch_locally,
    )
    assert not proceed
    assert messages == [
        tr("lan_sync.peer_running", name="Renamed Game", device="Other PC"),
        tr("save_sync.local_running", name="Renamed Game", device="This PC"),
    ]


@pytest.mark.parametrize("refusal_status", [400, 413, 507])
def test_legacy_peer_limits_are_reported_per_game(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, refusal_status: int,
) -> None:
    host, client = tmp_path / "host", tmp_path / "client"
    _make_rev(host, "a-old-download-too-expanded", "rev-1", b"0" * 8192)
    _make_rev(host, "b-small-download", "rev-1", b"fits")
    _make_rev(client, "c-old-upload-too-expanded", "rev-1", b"0" * 8192)
    _make_rev(client, "d-old-session-full", "rev-1", b"refused")
    _make_rev(client, "e-small-upload", "rev-1", b"fits")
    monkeypatch.setattr(lan_sync, "LEGACY_MAX_EXPANDED_BYTES", 4096)
    send_signed = lan_sync._SyncRequestHandler._send_signed
    do_put = lan_sync._SyncRequestHandler.do_PUT

    def legacy_manifest(handler, status, body, content_type, key, nonce, *, revision=None):
        if handler.path == "/manifest":
            body = json.dumps(lan_sync.list_repo_revisions(host)).encode("utf-8")
        return send_signed(handler, status, body, content_type, key, nonce, revision=revision)

    def legacy_put(handler):
        if handler.path == "/rev/d-old-session-full/rev-1":
            handler.send_error(refusal_status)
        else:
            do_put(handler)

    monkeypatch.setattr(lan_sync._SyncRequestHandler, "_send_signed", legacy_manifest)
    monkeypatch.setattr(lan_sync._SyncRequestHandler, "do_PUT", legacy_put)
    with lan_sync.LanSyncServer(
        host, bind_host="127.0.0.1", broadcast=False, trusted_path=tmp_path / "host.json",
    ) as srv:
        result = lan_sync.sync_with_peer(
            lan_sync.probe_peer("127.0.0.1", srv.port), srv.code, client,
            trusted_path=tmp_path / "client.json", confirm_sas=_confirm_codes(srv),
        )
    assert result.peer_running == ()
    assert set(result.failures) == {
        ("a-old-download-too-expanded", "peer_limit"),
        ("c-old-upload-too-expanded", "peer_limit"),
        ("d-old-session-full", "peer_limit"),
    }
    assert result.pulled == result.pushed == 1


def test_lan_startup_removes_only_stale_revision_temps(tmp_path: Path) -> None:
    host, client = tmp_path / "host", tmp_path / "client"
    for root in (host, client):
        revs = root / "game" / "revs"
        revs.mkdir(parents=True)
        for name in (".lan-aaabbb00.tmp", ".lan-cccddd00.tmp", ".rev-1.aabbccdd.tmp", "unrelated.tmp"):
            (revs / name).touch()
        for name in (".lan-aaabbb00.tmp", ".rev-1.aabbccdd.tmp", "unrelated.tmp"):
            os.utime(revs / name, (0, 0))
    with lan_sync.LanSyncServer(
        host, bind_host="127.0.0.1", broadcast=False, trusted_path=tmp_path / "host.json",
    ) as srv:
        lan_sync.sync_with_peer(
            lan_sync.probe_peer("127.0.0.1", srv.port), srv.code, client,
            trusted_path=tmp_path / "client.json", confirm_sas=_confirm_codes(srv),
        )
    for root in (host, client):
        assert {file.name for file in (root / "game" / "revs").iterdir()} == {
            ".lan-cccddd00.tmp", "unrelated.tmp",
        }


def test_prepare_lan_replica_reports_push_failure_and_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from deckinstall import save_sync

    targets = [save_sync.SyncGameTarget(name, tmp_path / name) for name in ("Broken Game", "Other Game")]
    for target in targets:
        save = target.prefix_dir / "drive_c" / "users" / "steamuser" / "Documents" / "slot1.sav"
        save.parent.mkdir(parents=True)
        save.write_bytes(b"save")
    push = save_sync.push_game_saves

    def push_one(game_name, *args, **kwargs):
        if game_name == "Broken Game":
            raise RuntimeError("local save changed on disk")
        return push(game_name, *args, **kwargs)

    monkeypatch.setattr(save_sync, "push_game_saves", push_one)
    replica = tmp_path / "replica"
    assert lan_sync.prepare_lan_replica(targets, replica) == (1, (("broken-game", "prepare"),))
    assert set(lan_sync.list_repo_revisions(replica)) == {"other-game"}


def test_pull_budget_survives_restarts_and_prunes_expired_peers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    host, client = tmp_path / "host", tmp_path / "client"
    host_state, client_state = tmp_path / "host.json", tmp_path / "client.json"
    quota_entries: dict[tuple[str, str], lan_sync._PullQuota] = {}
    monkeypatch.setattr(lan_sync, "_pull_session_bytes", quota_entries)
    other_peer = ("1" * 32, "2" * 32)
    quota_entries[other_peer] = lan_sync._PullQuota(expires_at=time.monotonic() + 20 * 60, used=128)
    first = _make_stored_rev(host, "first-save", 1024)
    monkeypatch.setattr(lan_sync, "MAX_PEER_SESSION_BYTES", first.stat().st_size)
    with lan_sync.LanSyncServer(host, bind_host="127.0.0.1", broadcast=False, trusted_path=host_state) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        result = lan_sync.sync_with_peer(
            peer, srv.code, client, trusted_path=client_state, confirm_sas=_confirm_codes(srv),
        )
        assert result.pulled == 1 and not result.failures
        later = _make_stored_rev(host, "later-save", 128)
        result = lan_sync.sync_with_peer(peer, "", client, trusted_path=client_state)
        assert result.pulled == 0 and result.failures == (("later-save", "quota"),)
        assert not (client / later.relative_to(host)).exists()

    with lan_sync.LanSyncServer(host, bind_host="127.0.0.1", broadcast=False, trusted_path=host_state) as srv:
        restarted = lan_sync.probe_peer("127.0.0.1", srv.port)
        assert restarted.salt_hex != peer.salt_hex
        result = lan_sync.sync_with_peer(restarted, "", client, trusted_path=client_state)
        assert result.pulled == 0 and result.failures == (("later-save", "quota"),)
        assert other_peer in quota_entries

        monotonic = time.monotonic
        monkeypatch.setattr(lan_sync.time, "monotonic", lambda: monotonic() + 6 * 60 * 60 + 1)
        result = lan_sync.sync_with_peer(restarted, "", client, trusted_path=client_state)
        assert result.pulled == 1 and not result.failures
        assert len(quota_entries) == 1 and other_peer not in quota_entries
    assert (client / later.relative_to(host)).is_file()


def test_revision_work_and_continuous_transfer_can_outlast_control_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    host, client = tmp_path / "host", tmp_path / "client"
    _make_stored_rev(host, "host-game", 12 * 1024)
    _make_stored_rev(client, "client-game", 12 * 1024)
    revision_hash = lan_sync._revision_hash
    check_zip = lan_sync._check_revision_zip
    monkeypatch.setattr(lan_sync, "TRANSFER_IDLE_SECS", 0.8)

    def slow_hash(source):
        time.sleep(0.9)
        return revision_hash(source)

    def slow_check(source, **kwargs):
        time.sleep(0.9)
        check_zip(source, **kwargs)

    def gradual_send(source, length, sock):
        while length:
            chunk = source.read(min(length, 1024))
            assert chunk
            sock.sendall(chunk)
            length -= len(chunk)
            if length:
                time.sleep(0.1)

    monkeypatch.setattr(lan_sync, "_revision_hash", slow_hash)
    monkeypatch.setattr(lan_sync, "_check_revision_zip", slow_check)
    monkeypatch.setattr(lan_sync, "_send_revision", gradual_send)
    with lan_sync.LanSyncServer(
        host, bind_host="127.0.0.1", broadcast=False, trusted_path=tmp_path / "host.json",
    ) as srv:
        result = lan_sync.sync_with_peer(
            lan_sync.probe_peer("127.0.0.1", srv.port), srv.code, client, timeout=0.8,
            trusted_path=tmp_path / "client.json", confirm_sas=_confirm_codes(srv),
        )
    assert not result.failures
    assert result.pulled == result.pushed == 1


def test_revision_requests_resume_activity_and_keep_totals_from_all_peers(tmp_path: Path) -> None:
    host, client_a = tmp_path / "host", tmp_path / "client-a"
    host_state, a_state = tmp_path / "host.json", tmp_path / "a.json"
    _make_rev(host, "host-game", "rev-1", b"from host")
    upload = _make_rev(tmp_path / "client-b", "client-game", "rev-1", b"from client").read_bytes()

    with lan_sync.LanSyncServer(host, bind_host="127.0.0.1", broadcast=False, trusted_path=host_state) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        result = lan_sync.sync_with_peer(
            peer, srv.code, client_a, trusted_path=a_state, confirm_sas=_confirm_codes(srv),
        )
        assert result.pulled == 1 and srv.activity.state == "completed"
        a_id, a_token = _token_credentials(srv, a_state)
        client_b_id = lan_sync.get_self_device_id(tmp_path / "b.json")
        client_b_token = secrets.token_hex(32)
        lan_sync.save_trusted_peer(client_b_id, "Client B", client_b_token, host_state)

        status, *_ = lan_sync._https_request(
            peer.host, peer.port, "GET", "/rev/missing-game/rev-1",
            key=a_token, peer_id=a_id, expected_fp=srv.cert_fp,
        )
        assert status == 404
        assert srv.activity.state == "syncing"

        status, *_ = lan_sync._https_request(
            peer.host, peer.port, "POST", "/sync-complete", body=b"{}",
            key=bytes.fromhex(client_b_token), peer_id=client_b_id, expected_fp=srv.cert_fp,
        )
        assert status == 200 and srv.activity.state == "completed"

        status, *_ = lan_sync._https_request(
            peer.host, peer.port, "PUT", "/rev/client-game/rev-1", body=upload,
            key=bytes.fromhex(client_b_token), peer_id=client_b_id, expected_fp=srv.cert_fp,
        )
        activity = srv.activity
        assert status == 201 and activity.state == "syncing"
        assert activity.failures == (("missing-game", "missing"),)
        assert (activity.sent, activity.recv) == (1, 1)
        assert activity.games_sent == ("host-game",)
        assert activity.games_received == ("client-game",)


@pytest.mark.parametrize(
    "manifests",
    [(b"{}", b"{}"), (b"{invalid JSON",), (b" " * (64 * 1024) + b"{}",)],
    ids=["duplicate", "malformed-json", "oversize-manifest"],
)
def test_invalid_revision_manifest_is_not_a_legacy_peer_limit(manifests: tuple[bytes, ...]) -> None:
    from deckinstall.save_sync_repo import REV_MANIFEST

    source = io.BytesIO()
    with zipfile.ZipFile(source, "w") as zf, warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)  # Duplicate revision manifest.
        zf.writestr("save.dat", b"save")
        for manifest in manifests:
            zf.writestr(REV_MANIFEST, manifest)
    for legacy in (True, False):
        with pytest.raises(lan_sync._RevisionError) as exc:
            lan_sync._check_revision_zip(source, legacy=legacy)
        assert exc.value.reason == "invalid_zip"


def test_sync_complete_bounds_report_size_and_preserves_local_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from deckinstall.save_sync_repo import REV_MANIFEST

    host, client = tmp_path / "host", tmp_path / "client"
    client_state = tmp_path / "client.json"
    for i in range(205):
        path = _make_rev(client, f"{i:03d}-" + "x" * 124, "rev-1", b"too large")
        with zipfile.ZipFile(path, "a") as zf:
            zf.writestr(REV_MANIFEST, json.dumps({"game_name": "🂡" * 256}, ensure_ascii=False))
    monkeypatch.setattr(lan_sync, "MAX_REV_BYTES", 256)

    reports: list[bytes] = []
    request = lan_sync._https_request

    def observe(host, port, method, path, **kwargs):
        if path == "/sync-complete":
            reports.append(kwargs["body"])
        return request(host, port, method, path, **kwargs)

    monkeypatch.setattr(lan_sync, "_https_request", observe)
    with lan_sync.LanSyncServer(
        host, bind_host="127.0.0.1", broadcast=False, trusted_path=tmp_path / "host.json",
    ) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        result = lan_sync.sync_with_peer(
            peer, srv.code, client, trusted_path=client_state, confirm_sas=_confirm_codes(srv),
        )
        assert len(result.failures) == 205
        assert len(reports) == 1 and len(reports[0]) <= 256 * 1024
        report = json.loads(reports[0])
        expected = result.failures[:200]
        assert report["failures"] == [list(pair) for pair in expected]
        assert "game_names" not in report
        assert srv.activity.state == "completed" and srv.activity.failures == expected

        # An oversized declared body must be rejected immediately, even with no body bytes arriving.
        conn = http.client.HTTPSConnection(
            peer.host, peer.port, context=lan_sync._client_ssl_context(), timeout=2.0,
        )
        try:
            conn.request("POST", "/sync-complete", headers={"Content-Length": str(256 * 1024 + 1)})
            assert conn.getresponse().status == 400
        finally:
            conn.close()


def _raw_get(
    peer: lan_sync.DiscoveredPeer, srv: lan_sync.LanSyncServer, client_id: str, token: bytes, path: str,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, bytes]:
    nonce, digest = secrets.token_hex(16), hashlib.sha256(b"").hexdigest()
    conn = http.client.HTTPSConnection(peer.host, peer.port, context=lan_sync._client_ssl_context(), timeout=5)
    try:
        conn.request("GET", path, headers={
            "X-Nonce": nonce, "X-Body-SHA256": digest, "X-Peer-Id": client_id,
            "X-Sig": lan_sync.sign_request(token, "GET", path, nonce, srv.cert_fp, digest),
            **(extra_headers or {}),
        })
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


def _wait_for(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert condition()


def test_old_client_without_rev_limit_header_does_not_get_revisions_above_128_mib(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    host, client, client_state = tmp_path / "host", tmp_path / "client", tmp_path / "client.json"
    _make_stored_rev(host, "big-game", 8192)
    _make_rev(host, "small-game", "rev-1", b"fits")
    monkeypatch.setattr(lan_sync, "LEGACY_MAX_REV_BYTES", 4096)
    with lan_sync.LanSyncServer(
        host, bind_host="127.0.0.1", broadcast=False, trusted_path=tmp_path / "host.json",
    ) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        result = lan_sync.sync_with_peer(
            peer, srv.code, client, trusted_path=client_state, confirm_sas=_confirm_codes(srv),
        )
        # The current client announces its limit, so nothing is hidden from it.
        assert result.pulled == 2 and not result.failures
        assert not srv.activity.failures

        client_id, token = _token_credentials(srv, client_state)
        status, body = _raw_get(peer, srv, client_id, token, "/manifest")
        manifest = json.loads(body)
        assert status == 200
        assert {g: r for g, r in manifest.items() if isinstance(r, list)} == {"small-game": ["rev-1"]}
        assert srv.activity.failures == (("big-game", "legacy_size"),)

        status, body = _raw_get(
            peer, srv, client_id, token, "/manifest", {"X-Max-Rev-Bytes": str(lan_sync.MAX_REV_BYTES)},
        )
        manifest = json.loads(body)
        assert {g: r for g, r in manifest.items() if isinstance(r, list)} == {
            "big-game": ["rev-1"], "small-game": ["rev-1"],
        }
        assert not srv.activity.failures


def test_manifest_survives_running_slugs_and_game_name_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    host, client = tmp_path / "host", tmp_path / "client"
    _make_rev(host, "game", "rev-1", b"save")

    def broken_running() -> list[str]:
        raise RuntimeError("proc scan failed")

    def broken_names(*_args: object) -> dict[str, str]:
        raise RuntimeError("zip exploded")

    monkeypatch.setattr(lan_sync, "_game_names", broken_names)
    with lan_sync.LanSyncServer(
        host, bind_host="127.0.0.1", broadcast=False, trusted_path=tmp_path / "host.json",
        running_slugs=broken_running,
    ) as srv:
        result = lan_sync.sync_with_peer(
            lan_sync.probe_peer("127.0.0.1", srv.port), srv.code, client,
            trusted_path=tmp_path / "client.json", confirm_sas=_confirm_codes(srv),
        )
    assert result.pulled == 1 and result.peer_running == () and result.peer_game_names == ()


def test_game_names_are_cached_per_revision_file_and_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from deckinstall.save_sync_repo import REV_MANIFEST

    def make(name: str) -> None:
        path = _make_rev(tmp_path, "game", "rev-1", b"save")
        with zipfile.ZipFile(path, "a") as zf:
            zf.writestr(REV_MANIFEST, json.dumps({"game_name": name}))

    reads: list[object] = []
    read_manifest = lan_sync.save_sync_repo._read_manifest

    def counting(zf: zipfile.ZipFile) -> dict[str, object]:
        reads.append(zf)
        return read_manifest(zf)

    monkeypatch.setattr(lan_sync.save_sync_repo, "_read_manifest", counting)
    make("Old Name")
    revs = {"game": ["rev-1"]}
    assert lan_sync._game_names(tmp_path, revs) == {"game": "Old Name"}
    assert lan_sync._game_names(tmp_path, revs) == {"game": "Old Name"}
    assert len(reads) == 1
    (tmp_path / "game" / "revs" / "rev-1.zip").unlink()
    make("N" * 500)
    assert lan_sync._game_names(tmp_path, revs) == {"game": "N" * 200}
    assert len(reads) == 2


def test_game_name_reports_are_capped_in_count_and_length(tmp_path: Path) -> None:
    raw = {f"game-{i}": "x" * 500 for i in range(6000)}
    names = lan_sync._read_game_names(raw)
    assert len(names) == 5000 and all(len(name) == 200 for name in names.values())
    with lan_sync.LanSyncServer(
        tmp_path / "host", bind_host="127.0.0.1", broadcast=False, trusted_path=tmp_path / "host.json",
    ) as srv:
        assert srv._httpd is not None
        srv._httpd.record_activity(game_names=raw)
        srv._httpd.record_activity(game_names={"late-game": "y" * 500, "game-1": "z" * 500})
        recorded = dict(srv.activity.game_names)
    assert len(recorded) == 5000 and "late-game" not in recorded
    assert recorded["game-1"] == "z" * 200 and all(len(name) <= 200 for name in recorded.values())


def test_revision_hash_is_cached_until_the_file_changes_and_cache_is_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    host, client = tmp_path / "host", tmp_path / "client"
    client_state = tmp_path / "client.json"
    rev = _make_rev(host, "game", "rev-1", b"save")
    for i in range(2, 5):
        _make_rev(host, f"extra-{i}", "rev-1", b"save %d" % i)
    hashed: list[object] = []
    revision_hash = lan_sync._revision_hash

    def counting(source):
        hashed.append(source)
        return revision_hash(source)

    monkeypatch.setattr(lan_sync, "_revision_hash", counting)
    monkeypatch.setattr(lan_sync, "REVISION_CACHE_ENTRIES", 3)
    with lan_sync.LanSyncServer(
        host, bind_host="127.0.0.1", broadcast=False, trusted_path=tmp_path / "host.json",
    ) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        lan_sync.sync_with_peer(peer, srv.code, client, trusted_path=client_state, confirm_sas=_confirm_codes(srv))
        assert len(hashed) == 4  # one per revision pulled by the first client
        client_id, token = _token_credentials(srv, client_state)
        assert srv._httpd is not None and len(srv._httpd.revision_hashes) == 3
        before = len(hashed)
        for _ in range(2):
            status, _body = _raw_get(peer, srv, client_id, token, "/rev/extra-4/rev-1")
            assert status == 200
        assert len(hashed) == before  # extra-4 was the newest cached entry

        rev.unlink()
        _make_rev(host, "game", "rev-1", b"changed save contents")
        status, _body = _raw_get(peer, srv, client_id, token, "/rev/game/rev-1")
        assert status == 200 and len(hashed) == before + 1


def test_upload_total_deadline_aborts_trickling_put_and_releases_quota(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    host, client = tmp_path / "host", tmp_path / "client"
    client_state = tmp_path / "client.json"
    data = _make_stored_rev(tmp_path / "source", "game", 2 * 1024 * 1024).read_bytes()
    monkeypatch.setattr(lan_sync, "TRANSFER_BASE_SECS", 0.6)
    monkeypatch.setattr(lan_sync, "TRANSFER_MIN_BYTES_PER_SEC", 10**12)
    with lan_sync.LanSyncServer(
        host, bind_host="127.0.0.1", broadcast=False, trusted_path=tmp_path / "host.json",
    ) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        lan_sync.sync_with_peer(peer, srv.code, client, trusted_path=client_state, confirm_sas=_confirm_codes(srv))
        client_id, token = _token_credentials(srv, client_state)
        path, nonce = "/rev/game/rev-1", secrets.token_hex(16)
        digest = hashlib.sha256(data).hexdigest()

        def trickle() -> object:
            for i in range(30):  # Each pause is far below the idle limit; only the total deadline can stop it.
                yield data[i * 100:(i + 1) * 100]
                time.sleep(0.1)

        conn = http.client.HTTPSConnection(peer.host, peer.port, context=lan_sync._client_ssl_context(), timeout=5)
        try:
            conn.request("PUT", path, body=trickle(), headers={
                "X-Nonce": nonce, "X-Body-SHA256": digest, "X-Peer-Id": client_id,
                "X-Sig": lan_sync.sign_request(token, "PUT", path, nonce, srv.cert_fp, digest),
                "Content-Length": str(len(data)),
            })
        except OSError:
            pass  # The host hangs up once the deadline passes.
        finally:
            conn.close()
        _wait_for(lambda: bool(srv.activity.failures))
        assert srv.activity.failures == (("game", "transfer"),)
        assert not list((host / "game" / "revs").iterdir())
        assert srv._httpd is not None and srv._httpd.peer_bytes_uploaded[client_id] == 0


def test_active_requests_count_open_transfers(tmp_path: Path) -> None:
    host, client = tmp_path / "host", tmp_path / "client"
    client_state = tmp_path / "client.json"
    data = _make_stored_rev(tmp_path / "source", "game", 2 * 1024 * 1024).read_bytes()
    with lan_sync.LanSyncServer(
        host, bind_host="127.0.0.1", broadcast=False, trusted_path=tmp_path / "host.json",
    ) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        lan_sync.sync_with_peer(peer, srv.code, client, trusted_path=client_state, confirm_sas=_confirm_codes(srv))
        # The server thread decrements after the client already has the response: wait for it.
        deadline = time.monotonic() + 5
        while srv.activity.active_requests and time.monotonic() < deadline:
            time.sleep(0.01)
        assert srv.activity.active_requests == 0
        client_id, token = _token_credentials(srv, client_state)
        path, nonce = "/rev/game/rev-1", secrets.token_hex(16)
        digest = hashlib.sha256(data).hexdigest()
        conn = http.client.HTTPSConnection(peer.host, peer.port, context=lan_sync._client_ssl_context(), timeout=5)
        try:
            conn.request("PUT", path, body=data[:1000], headers={
                "X-Nonce": nonce, "X-Body-SHA256": digest, "X-Peer-Id": client_id,
                "X-Sig": lan_sync.sign_request(token, "PUT", path, nonce, srv.cert_fp, digest),
                "Content-Length": str(len(data)),
            })
            _wait_for(lambda: srv.activity.active_requests == 1)
            assert srv.activity.state == "syncing"
        finally:
            conn.close()
        _wait_for(lambda: srv.activity.active_requests == 0)
        assert srv.activity.state == "syncing"


@pytest.mark.parametrize("failing", ["iterdir", "glob"])
def test_revision_temp_cleanup_errors_never_block_the_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: str,
) -> None:
    host, client = tmp_path / "host", tmp_path / "client"
    _make_rev(host, "game", "rev-1", b"save")
    original = getattr(Path, failing)

    def guarded(self: Path, *args: object):
        if (failing == "iterdir" and self == host) or (failing == "glob" and self.name == "revs"):
            raise PermissionError("denied")
        return original(self, *args)

    monkeypatch.setattr(Path, failing, guarded)
    lan_sync._clean_revision_temps(host)
    with lan_sync.LanSyncServer(
        host, bind_host="127.0.0.1", broadcast=False, trusted_path=tmp_path / "host.json",
    ) as srv:
        monkeypatch.undo()
        result = lan_sync.sync_with_peer(
            lan_sync.probe_peer("127.0.0.1", srv.port), srv.code, client,
            trusted_path=tmp_path / "client.json", confirm_sas=_confirm_codes(srv),
        )
    assert result.pulled == 1
