"""Unit tests for on-demand TLS 1.3 LAN/Tailscale P2P save repository sync."""

from __future__ import annotations

import io
import json
import re
import zipfile
from collections.abc import Callable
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
    with lan_sync.LanSyncServer(repo_cli, "Dell", bind_host="127.0.0.1", broadcast=False, trusted_path=t_cli) as srv_rev:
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
    local_dev = "Dell G15 5515"

    assert _format_save_origin(rows["stellar-blade"], sync_origins, local_dev)[0] == "Valve Galileo"
    assert _format_save_origin(rows["hollow-knight"], sync_origins, local_dev)[0] == "Ludusavi"
    assert _format_save_origin(rows["old-game"], sync_origins, local_dev)[0] == "Ludusavi"
    assert _format_save_origin(rows["kiborg"], sync_origins, local_dev)[0] == "Dell G15 5515"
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
            for _ in range(lan_sync.MAX_CONNS_PER_IP):
                s = ctx.wrap_socket(socket.create_connection(("127.0.0.1", srv.port), timeout=2.0))
                s.sendall(b"GET /info HTTP/1.1\r\nHost: localhost\r\n\r\n")
                assert b"200 OK" in s.recv(4096)
                held.append(s)

            # 5th simultaneous connection from 127.0.0.1 should be rejected/closed immediately
            fifth_raw = socket.create_connection(("127.0.0.1", srv.port), timeout=2.0)
            fifth: socket.socket | None = None
            try:
                try:
                    fifth = ctx.wrap_socket(fifth_raw)
                    data = fifth.recv(1024)
                    assert data == b""
                except (OSError, TimeoutError):
                    pass
            finally:
                if fifth is not None:
                    fifth.close()
                fifth_raw.close()
        finally:
            for s in held:
                s.close()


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
        with pytest.raises(lan_sync.LanSyncError, match="507"):
            lan_sync.sync_with_peer(peer, "", repo_cli, trusted_path=t_cli)

        # Restore disk space, test per-peer session quota
        monkeypatch.setattr(lan_sync, "_free_disk_bytes", lambda _p: 10 * 1024 * 1024 * 1024)
        monkeypatch.setattr(lan_sync, "MAX_PEER_SESSION_BYTES", len(zip_bytes))
        with pytest.raises(lan_sync.LanSyncError, match="507"):
            lan_sync.sync_with_peer(peer, "", repo_cli, trusted_path=t_cli)
        assert (repo_host / "kiborg" / "revs" / "rev-cli-1.zip").is_file()
        assert not (repo_host / "kiborg" / "revs" / "rev-cli-2.zip").exists()



def test_put_body_that_differs_from_its_signed_sha256_is_rejected(tmp_path: Path) -> None:
    """The signature covers the declared SHA-256; a body swapped behind it must not be stored."""
    import hashlib
    import http.client
    import secrets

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

    calls: list[tuple[str, bool]] = []
    monkeypatch.setattr(save_sync_repo, "_fsync_path", lambda p, directory=False: calls.append((p.name, directory)))
    target, created = lan_sync._atomic_write_rev(tmp_path, "kiborg", "rev-1", b"zip-bytes")
    assert created and target.read_bytes() == b"zip-bytes"
    assert calls[0][0].endswith(".tmp") and not calls[0][1]  # the data, before the link
    assert calls[-1] == ("revs", True)  # then the folder entry
    calls.clear()
    assert lan_sync._atomic_write_rev(tmp_path, "kiborg", "rev-1", b"other") == (target, False)
    assert target.read_bytes() == b"zip-bytes"  # never overwritten
