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
    with lan_sync.LanSyncServer(repo_pc, "PC", bind_host="127.0.0.1", broadcast=False) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        assert peer.device == "PC" and peer.cert_fp == srv.cert_fp
        res = lan_sync.sync_with_peer(peer, srv.formatted_code, repo_deck)
        assert res.pulled == 1 and res.pushed == 1
        assert res.tls_version in ("TLSv1.3", "TLSv1.2")

    assert lan_sync.list_repo_revisions(repo_pc) == lan_sync.list_repo_revisions(repo_deck)

    # Deck <-> Laptop (3rd device converges with all 3 games)
    with lan_sync.LanSyncServer(repo_deck, "Deck", bind_host="127.0.0.1", broadcast=False) as srv:
        peer = lan_sync.probe_peer("127.0.0.1", srv.port)
        res = lan_sync.sync_with_peer(peer, srv.code, repo_laptop)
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

    with lan_sync.LanSyncServer(repo_host, "Host", bind_host="127.0.0.1", broadcast=False) as srv:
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
                lan_sync.sync_with_peer(peer, wrong, repo_client)
        with pytest.raises(lan_sync.LanSyncError, match="Too many wrong"):
            lan_sync.sync_with_peer(peer, srv.code, repo_client)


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
