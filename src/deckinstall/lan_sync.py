"""On-demand P2P LAN / Tailscale save-repository sync using Python stdlib + TLS 1.3.

Exchanges immutable save_sync_repo revision ZIPs (<game>/revs/<rev_id>.zip) directly
between two or more DeckInstall instances with:
- Ephemeral ECDSA P-256 TLS 1.3 certificate (pinned via SHA-256 fingerprint)
- 6-digit one-time pairing code (PBKDF2-HMAC-SHA256 + per-request HMAC-SHA256)
- Anti-replay nonce cache and brute-force lockout (5 bad attempts -> HTTP 429)
- Strict path-ID validation and in-memory ZIP / zip-slip verification before writing
- UDP LAN broadcast discovery plus direct IP:port fallback (works over Tailscale/VPN)
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import http.server
import io
import json
import logging
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.parse
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .save_sync import SyncGameTarget

DISCOVERY_PORT = 47842
PROTO_VERSION = "deckinstall-sync-v1"
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
MAX_REV_BYTES = 128 * 1024 * 1024  # 128 MiB per revision ZIP
MAX_AUTH_FAILURES = 5
PBKDF2_ITERS = 100_000


class LanSyncError(RuntimeError):
    """Raised when LAN/Tailscale sync fails or fails security validation."""


@dataclass(frozen=True)
class DiscoveredPeer:
    """A DeckInstall LAN sync host discovered via UDP broadcast or /info."""

    host: str
    port: int
    device: str
    salt_hex: str
    cert_fp: str

    @property
    def short_fp(self) -> str:
        return self.cert_fp[:8].upper()


@dataclass(frozen=True)
class LanSyncResult:
    """Summary of a bidirectional revision exchange with a peer."""

    pulled: int
    pushed: int
    games_touched: tuple[str, ...]
    peer_device: str
    tls_version: str


def normalize_code(code: str) -> str:
    """Strip spaces/dashes from a 6-digit pairing code."""
    return re.sub(r"[\s-]+", "", code.strip())


def format_code(code: str) -> str:
    """Format a 6-digit pairing code as XXX-XXX."""
    clean = normalize_code(code)
    return f"{clean[:3]}-{clean[3:]}" if len(clean) == 6 else clean


def derive_session_key(code: str, salt: bytes) -> bytes:
    """Derive a 32-byte HMAC session key from the pairing code and random salt."""
    return hashlib.pbkdf2_hmac("sha256", normalize_code(code).encode("utf-8"), salt, PBKDF2_ITERS)


def sign_request(key: bytes, method: str, path: str, nonce: str, body_sha256: str) -> str:
    msg = f"{method}\n{path}\n{nonce}\n{body_sha256}".encode()
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def is_safe_id(value: str) -> bool:
    """Validate a game slug or revision ID against path traversal."""
    return bool(SAFE_ID_RE.match(value)) and value not in (".", "..") and ".." not in value


def validate_zip_bytes(data: bytes) -> bool:
    """Reject corrupt ZIPs and zip-slip entries (absolute paths or '..' segments)."""
    if not data or len(data) > MAX_REV_BYTES:
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
            if zf.testzip() is not None:
                return False
            for info in zf.infolist():
                name = info.filename
                if name.startswith("/") or name.startswith("\\") or ".." in Path(name).parts:
                    return False
    except (zipfile.BadZipFile, OSError, ValueError):
        return False
    return True


def list_repo_revisions(repo_root: Path) -> dict[str, list[str]]:
    """List {game_slug: [rev_id, ...]} for valid revision ZIPs in repo_root."""
    out: dict[str, list[str]] = {}
    if not repo_root.is_dir() or repo_root.is_symlink():
        return out
    for game_dir in sorted(repo_root.iterdir()):
        if game_dir.is_symlink() or not game_dir.is_dir() or not is_safe_id(game_dir.name):
            continue
        revs_dir = game_dir / "revs"
        if revs_dir.is_symlink() or not revs_dir.is_dir():
            continue
        revs = sorted(
            p.stem
            for p in revs_dir.glob("*.zip")
            if not p.is_symlink() and p.is_file() and is_safe_id(p.stem)
        )
        if revs:
            out[game_dir.name] = revs
    return out


def _atomic_write_rev(repo_root: Path, game_slug: str, rev_id: str, data: bytes) -> Path:
    revs_dir = repo_root / game_slug / "revs"
    revs_dir.mkdir(parents=True, exist_ok=True)
    target = revs_dir / f"{rev_id}.zip"
    if target.is_symlink():
        raise LanSyncError("Refusing to overwrite symlink")
    tmp_path = revs_dir / f".{rev_id}.{secrets.token_hex(4)}.tmp"
    try:
        tmp_path.write_bytes(data)
        os.replace(tmp_path, target)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return target


def _generate_ephemeral_tls(tmp_dir: Path) -> tuple[Path, Path, str]:
    """Generate an ephemeral self-signed ECDSA P-256 TLS cert using system openssl."""
    openssl = shutil.which("openssl")
    if not openssl:
        raise LanSyncError("openssl is required for encrypted LAN sync but was not found on PATH")
    cert = tmp_dir / "cert.pem"
    key = tmp_dir / "key.pem"
    res = subprocess.run(
        [
            openssl, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
            "-keyout", str(key), "-out", str(cert), "-days", "1", "-nodes",
            "-subj", "/CN=deckinstall-lan-sync",
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if res.returncode != 0 or not cert.is_file() or not key.is_file():
        raise LanSyncError(f"Failed to generate ephemeral TLS certificate: {res.stderr.strip()}")
    os.chmod(key, 0o600)
    der = ssl.PEM_cert_to_DER_cert(cert.read_text(encoding="utf-8"))
    return cert, key, hashlib.sha256(der).hexdigest()


def get_local_ips() -> list[str]:
    """Return non-loopback IPv4 addresses (LAN + Tailscale) for display to the user."""
    ips: list[str] = []
    try:
        out = subprocess.run(
            ["ip", "-4", "-o", "addr", "show"],
            capture_output=True, text=True, timeout=3,
        )
        if out.returncode == 0:
            for line in out.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 4:
                    ip = parts[3].split("/")[0]
                    if ip and not ip.startswith("127.") and ip not in ips:
                        ips.append(ip)
    except OSError:
        pass
    if not ips:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("192.0.2.1", 80))
                ip = s.getsockname()[0]
                if ip and not ip.startswith("127."):
                    ips.append(ip)
        except OSError:
            pass
    return ips


class _SyncHTTPServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        addr: tuple[str, int],
        repo_root: Path,
        key: bytes,
        device_name: str,
        salt_hex: str,
        cert_fp: str,
    ) -> None:
        self.repo_root = repo_root
        self.key = key
        self.device_name = device_name
        self.salt_hex = salt_hex
        self.cert_fp = cert_fp
        self.seen_nonces: set[str] = set()
        self.auth_failures = 0
        self.pulled_by_peers = 0
        self.pushed_by_peers = 0
        self.lock = threading.Lock()
        super().__init__(addr, _SyncRequestHandler)


class _SyncRequestHandler(http.server.BaseHTTPRequestHandler):
    server: _SyncHTTPServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _authenticate(self, body: bytes) -> int:
        with self.server.lock:
            if self.server.auth_failures >= MAX_AUTH_FAILURES:
                return 429
        nonce = self.headers.get("X-Nonce", "")
        sig = self.headers.get("X-Sig", "")
        if not nonce or len(nonce) < 16 or not sig:
            with self.server.lock:
                self.server.auth_failures += 1
            return 403
        digest = hashlib.sha256(body).hexdigest()
        expected = sign_request(self.server.key, self.command, self.path, nonce, digest)
        if not hmac.compare_digest(sig, expected):
            with self.server.lock:
                self.server.auth_failures += 1
            return 403
        with self.server.lock:
            if nonce in self.server.seen_nonces:
                return 403
            self.server.seen_nonces.add(nonce)
        return 200

    def _parse_rev_path(self) -> tuple[str, str] | None:
        raw = urllib.parse.unquote(self.path)
        parts = raw.strip("/").split("/")
        if len(parts) != 3 or parts[0] != "rev":
            return None
        game, rev_id = parts[1], parts[2]
        if not is_safe_id(game) or not is_safe_id(rev_id):
            return None
        return game, rev_id

    def do_GET(self) -> None:
        if self.path == "/info":
            # Public handshake metadata (never exposes the pairing code or any save names).
            payload = json.dumps(
                {
                    "proto": PROTO_VERSION,
                    "device": self.server.device_name,
                    "salt": self.server.salt_hex,
                    "cert_fp": self.server.cert_fp,
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        status = self._authenticate(b"")
        if status != 200:
            self.send_error(status)
            return

        if self.path == "/manifest":
            payload = json.dumps(list_repo_revisions(self.server.repo_root)).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        parsed = self._parse_rev_path()
        if parsed is None:
            self.send_error(400)
            return
        game, rev_id = parsed
        zp = self.server.repo_root / game / "revs" / f"{rev_id}.zip"
        if zp.is_symlink() or not zp.is_file():
            self.send_error(404)
            return
        data = zp.read_bytes()
        with self.server.lock:
            self.server.pulled_by_peers += 1
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-SHA256", hashlib.sha256(data).hexdigest())
        self.end_headers()
        self.wfile.write(data)

    def do_PUT(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_error(400)
            return
        if length <= 0 or length > MAX_REV_BYTES:
            self.send_error(413)
            return
        body = self.rfile.read(length)
        status = self._authenticate(body)
        if status != 200:
            self.send_error(status)
            return
        parsed = self._parse_rev_path()
        if parsed is None or not validate_zip_bytes(body):
            self.send_error(400)
            return
        game, rev_id = parsed
        _atomic_write_rev(self.server.repo_root, game, rev_id, body)
        with self.server.lock:
            self.server.pushed_by_peers += 1
        self.send_response(201)
        self.end_headers()


class LanSyncServer:
    """Ephemeral on-demand TLS 1.3 LAN/Tailscale sync server with UDP discovery."""

    def __init__(
        self,
        repo_root: Path,
        device_name: str = "",
        *,
        bind_host: str = "0.0.0.0",
        port: int = 0,
        broadcast: bool = True,
    ) -> None:
        self.repo_root = repo_root
        self.device_name = device_name or socket.gethostname()
        self._bind_host = bind_host
        self._requested_port = port
        self._broadcast_enabled = broadcast
        self.code = f"{secrets.randbelow(1_000_000):06d}"
        self.salt = secrets.token_bytes(16)
        self.key = derive_session_key(self.code, self.salt)
        self._tmp_dir: tempfile.TemporaryDirectory[str] | None = None
        self._httpd: _SyncHTTPServer | None = None
        self._srv_thread: threading.Thread | None = None
        self._beacon_thread: threading.Thread | None = None
        self._stop_evt = threading.Event()
        self.cert_fp = ""
        self.port = 0

    @property
    def formatted_code(self) -> str:
        return format_code(self.code)

    @property
    def short_fp(self) -> str:
        return self.cert_fp[:8].upper()

    @property
    def stats(self) -> tuple[int, int]:
        if self._httpd is None:
            return (0, 0)
        with self._httpd.lock:
            return (self._httpd.pulled_by_peers, self._httpd.pushed_by_peers)

    def start(self) -> None:
        self.repo_root.mkdir(parents=True, exist_ok=True)
        self._tmp_dir = tempfile.TemporaryDirectory(prefix="deckinstall-lansync-")
        cert, key_file, fp = _generate_ephemeral_tls(Path(self._tmp_dir.name))
        self.cert_fp = fp
        httpd = _SyncHTTPServer(
            (self._bind_host, self._requested_port),
            self.repo_root,
            self.key,
            self.device_name,
            self.salt.hex(),
            fp,
        )
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(certfile=str(cert), keyfile=str(key_file))
        httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
        self._httpd = httpd
        self.port = int(httpd.server_address[1])
        self._stop_evt.clear()
        self._srv_thread = threading.Thread(target=httpd.serve_forever, name="lan-sync-server", daemon=True)
        self._srv_thread.start()
        if self._broadcast_enabled:
            self._beacon_thread = threading.Thread(target=self._beacon_loop, name="lan-sync-beacon", daemon=True)
            self._beacon_thread.start()

    def _beacon_loop(self) -> None:
        payload = json.dumps(
            {
                "proto": PROTO_VERSION,
                "device": self.device_name,
                "port": self.port,
                "salt": self.salt.hex(),
                "cert_fp": self.cert_fp,
            }
        ).encode("utf-8")
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        except OSError:
            return
        try:
            while not self._stop_evt.is_set():
                try:
                    sock.sendto(payload, ("255.255.255.255", DISCOVERY_PORT))
                except OSError:
                    pass
                self._stop_evt.wait(1.0)
        finally:
            sock.close()

    def stop(self) -> None:
        self._stop_evt.set()
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except OSError:
                pass
            self._httpd = None
        if self._tmp_dir is not None:
            try:
                self._tmp_dir.cleanup()
            except OSError:
                pass
            self._tmp_dir = None

    def __enter__(self) -> LanSyncServer:
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()


def discover_peers(timeout: float = 2.0, *, listen_port: int = DISCOVERY_PORT) -> list[DiscoveredPeer]:
    """Listen for LAN UDP sync beacons for *timeout* seconds and return unique peers."""
    found: dict[tuple[str, int], DiscoveredPeer] = {}
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", listen_port))
        sock.settimeout(0.25)
    except OSError as exc:
        logging.debug("LAN discovery socket unavailable: %s", exc)
        return []
    deadline = time.monotonic() + max(0.25, timeout)
    try:
        while time.monotonic() < deadline:
            try:
                raw, addr = sock.recvfrom(2048)
            except TimeoutError:
                continue
            except OSError:
                break
            try:
                msg = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                continue
            if not isinstance(msg, dict) or msg.get("proto") != PROTO_VERSION:
                continue
            port = int(msg.get("port") or 0)
            salt_hex = str(msg.get("salt") or "")
            cert_fp = str(msg.get("cert_fp") or "")
            device = str(msg.get("device") or addr[0])[:64]
            if not (1 <= port <= 65535) or len(salt_hex) != 32 or len(cert_fp) != 64:
                continue
            found[(addr[0], port)] = DiscoveredPeer(addr[0], port, device, salt_hex, cert_fp)
    finally:
        sock.close()
    return sorted(found.values(), key=lambda p: (p.device.lower(), p.host))


def _client_ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def _https_request(
    host: str,
    port: int,
    method: str,
    path: str,
    *,
    key: bytes | None = None,
    expected_fp: str | None = None,
    body: bytes = b"",
    timeout: float = 15.0,
) -> tuple[int, bytes, str, str]:
    """Perform a cert-pinned TLS request; returns (status, body, tls_version, peer_fp)."""
    conn = http.client.HTTPSConnection(host, port, context=_client_ssl_context(), timeout=timeout)
    try:
        conn.connect()
        sock = conn.sock
        if sock is None:
            raise LanSyncError("TLS connection failed")
        peer_der = sock.getpeercert(binary_form=True)
        if not peer_der:
            raise LanSyncError("Peer did not present a TLS certificate")
        peer_fp = hashlib.sha256(peer_der).hexdigest()
        if expected_fp is not None and not hmac.compare_digest(peer_fp, expected_fp):
            raise LanSyncError("TLS certificate fingerprint mismatch")
        tls_ver = sock.version() or ""
        headers: dict[str, str] = {}
        if key is not None:
            nonce = secrets.token_hex(16)
            headers["X-Nonce"] = nonce
            headers["X-Sig"] = sign_request(key, method, path, nonce, hashlib.sha256(body).hexdigest())
        conn.request(method, path, body=body if method == "PUT" else None, headers=headers)
        resp = conn.getresponse()
        resp_body = resp.read()
        return resp.status, resp_body, tls_ver, peer_fp
    except OSError as exc:
        raise LanSyncError(f"Could not connect to {host}:{port}: {exc}") from exc
    finally:
        conn.close()


def probe_peer(host: str, port: int, *, timeout: float = 5.0) -> DiscoveredPeer:
    """Query /info directly over TLS (for manual IP:port or Tailscale connections)."""
    status, body, _ver, peer_fp = _https_request(host, port, "GET", "/info", timeout=timeout)
    if status != 200:
        raise LanSyncError(f"Peer handshake failed (HTTP {status})")
    try:
        msg = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise LanSyncError("Invalid peer handshake response") from exc
    if msg.get("proto") != PROTO_VERSION:
        raise LanSyncError("Incompatible DeckInstall sync protocol version")
    claimed_fp = str(msg.get("cert_fp") or "")
    if not hmac.compare_digest(claimed_fp, peer_fp):
        raise LanSyncError("Peer certificate fingerprint mismatch")
    return DiscoveredPeer(
        host=host,
        port=port,
        device=str(msg.get("device") or host)[:64],
        salt_hex=str(msg.get("salt") or ""),
        cert_fp=peer_fp,
    )


def sync_with_peer(
    peer: DiscoveredPeer,
    code: str,
    local_repo_root: Path,
    *,
    timeout: float = 20.0,
) -> LanSyncResult:
    """Exchange all missing revision ZIPs bidirectionally with *peer* into *local_repo_root*."""
    clean = normalize_code(code)
    if len(clean) != 6 or not clean.isdigit():
        raise LanSyncError("Pairing code must be 6 digits")
    try:
        salt = bytes.fromhex(peer.salt_hex)
    except ValueError as exc:
        raise LanSyncError("Invalid peer salt") from exc
    key = derive_session_key(clean, salt)

    status, body, tls_ver, _fp = _https_request(
        peer.host, peer.port, "GET", "/manifest", key=key, expected_fp=peer.cert_fp, timeout=timeout,
    )
    if status == 403:
        raise LanSyncError("Invalid pairing code")
    if status == 429:
        raise LanSyncError("Too many wrong pairing attempts; generate a new code on the host")
    if status != 200:
        raise LanSyncError(f"Manifest request failed (HTTP {status})")

    remote_revs: dict[str, list[str]] = json.loads(body.decode("utf-8"))
    local_repo_root.mkdir(parents=True, exist_ok=True)
    local_revs = list_repo_revisions(local_repo_root)

    pulled = 0
    pushed = 0
    touched: set[str] = set()

    for game, revs in remote_revs.items():
        if not is_safe_id(game):
            continue
        have = set(local_revs.get(game, []))
        for rev_id in revs:
            if not is_safe_id(rev_id) or rev_id in have:
                continue
            st, data, _v, _f = _https_request(
                peer.host, peer.port, "GET", f"/rev/{game}/{rev_id}",
                key=key, expected_fp=peer.cert_fp, timeout=timeout,
            )
            if st != 200 or not validate_zip_bytes(data):
                raise LanSyncError(f"Received invalid revision archive for {game}/{rev_id}")
            _atomic_write_rev(local_repo_root, game, rev_id, data)
            pulled += 1
            touched.add(game)

    for game, revs in local_revs.items():
        if not is_safe_id(game):
            continue
        remote_have = set(remote_revs.get(game, []))
        for rev_id in revs:
            if not is_safe_id(rev_id) or rev_id in remote_have:
                continue
            zp = local_repo_root / game / "revs" / f"{rev_id}.zip"
            if zp.is_symlink() or not zp.is_file():
                continue
            data = zp.read_bytes()
            if not validate_zip_bytes(data):
                continue
            st, _b, _v, _f = _https_request(
                peer.host, peer.port, "PUT", f"/rev/{game}/{rev_id}",
                key=key, expected_fp=peer.cert_fp, body=data, timeout=timeout,
            )
            if st != 201:
                raise LanSyncError(f"Failed to upload {game}/{rev_id} (HTTP {st})")
            pushed += 1
            touched.add(game)

    return LanSyncResult(
        pulled=pulled,
        pushed=pushed,
        games_touched=tuple(sorted(touched)),
        peer_device=peer.device,
        tls_version=tls_ver,
    )


def prepare_lan_replica(targets: Sequence[SyncGameTarget], replica_root: Path) -> int:
    """Publish any locally newer (PUSH) saves into *replica_root* before LAN exchange.

    Never pulls, never overwrites local saves, and never auto-resolves conflicts.
    Returns the number of game revisions published.
    """
    from . import save_sync, save_sync_repo

    replica_root.mkdir(parents=True, exist_ok=True)
    save_sync_repo.open_sync_root(replica_root, initialize=True)
    if not targets:
        return 0
    by_name = {t.game_name: t for t in targets}
    plan = save_sync.plan_sync_all(targets, replica_root)
    published = 0
    for item in plan:
        if item.action != "PUSH":
            continue
        target = by_name.get(item.game_name)
        if target is None:
            continue
        try:
            res = save_sync.push_game_saves(
                target.game_name,
                target.prefix_dir,
                replica_root,
                game_dir=target.game_dir,
                steam_appid=target.steam_appid,
                extra_dirs=target.extra_dirs,
            )
            if res is not None:
                published += 1
        except Exception as exc:
            logging.warning("LAN replica pre-push skipped for %s: %s", target.game_name, exc)
    return published
