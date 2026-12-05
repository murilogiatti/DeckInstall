"""On-demand P2P LAN / Tailscale save-repository sync using Python stdlib + TLS 1.3.

Exchanges immutable save_sync_repo revision ZIPs (<game>/revs/<rev_id>.zip) directly
between two or more DeckInstall instances with:
- Ephemeral ECDSA P-256 TLS 1.3 certificate (pinned via SHA-256 fingerprint)
- 6-digit one-time pairing code (PBKDF2-HMAC-SHA256 + per-request HMAC-SHA256)
- Nonce commitment and visual comparison before issuing a persistent sync token
- Anti-replay nonce cache and brute-force lockout (5 bad attempts -> HTTP 429)
- Strict path-ID validation and in-memory ZIP / zip-slip verification before writing
- UDP LAN broadcast discovery plus direct IP:port fallback (works over Tailscale/VPN)
"""

from __future__ import annotations

import errno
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
import zlib
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO

from . import save_sync_repo
from .fsutil import file_identity, file_lock, open_regular_fd
from .i18n import tr

if TYPE_CHECKING:
    from .save_sync import SyncGameTarget

DISCOVERY_PORT = 47842
PROTO_VERSION = "deckinstall-sync-v2"
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
PEER_ID_RE = re.compile(r"^[a-f0-9]{16,64}$")
CERT_FP_RE = re.compile(r"^[a-f0-9]{64}$")
PAIR_ID_RE = re.compile(r"[a-f0-9]{32}")
PAIR_TIMEOUT_SECS = 120.0
PAIR_POLL_SECS = 1.0
MAX_PAIR_BODY_BYTES = 4096
MAX_ZIP_ENTRIES = save_sync_repo._DEFAULT_MAX_ENTRIES
MAX_ZIP_UNCOMPRESSED_BYTES = save_sync_repo._DEFAULT_MAX_TOTAL_BYTES
MAX_ZIP_FILE_BYTES = save_sync_repo._DEFAULT_MAX_FILE_BYTES
# Allow for two copies of archive paths, ZIP64 headers, and deflate overhead.
MAX_ZIP_DIRECTORY_BYTES = 96 * 1024 * 1024
MAX_REV_BYTES = MAX_ZIP_UNCOMPRESSED_BYTES + 2 * MAX_ZIP_DIRECTORY_BYTES
LEGACY_MAX_REV_BYTES = 128 * 1024 * 1024
LEGACY_MAX_EXPANDED_BYTES = 1024 * 1024 * 1024
TRANSFER_CHUNK_BYTES = 1024 * 1024
TLS_RECORD_BYTES = 16 * 1024
TRANSFER_IDLE_SECS = 60.0
# Total upload deadline: fixed allowance plus the time at a slow-but-acceptable rate.
TRANSFER_BASE_SECS = 120.0
TRANSFER_MIN_BYTES_PER_SEC = 256 * 1024
MAX_GAME_NAMES = 5000
MAX_GAME_NAME_CHARS = 200
REVISION_CACHE_ENTRIES = 512
NAME_CACHE_ENTRIES = MAX_GAME_NAMES
# Hashing before GET headers and validating after PUT can take minutes on removable media.
REVISION_WORK_BYTES_PER_SEC = 2 * 1024 * 1024
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
MAX_COMPLETE_BYTES = 256 * 1024
MAX_COMPLETE_FAILURES = 200
PULL_QUOTA_WINDOW_SECS = 6 * 60 * 60
ORPHAN_TEMP_AGE_SECS = 24 * 60 * 60
LAN_TEMP_RE = re.compile(r"\.(?:lan-[a-z0-9_]{8}|[A-Za-z0-9._-]{1,128}\.[a-f0-9]{8})\.tmp")
MAX_AUTH_FAILURES = 5
MAX_CONCURRENT_CONNS = 16
MAX_CONNS_PER_IP = 4
MAX_PREAUTH_CONNS = 8
HEADER_DEADLINE_SECS = 30.0
MIN_FREE_DISK_BYTES = 1 * 1024 * 1024 * 1024  # 1 GiB minimum free space after PUT
MAX_PEER_SESSION_BYTES = 8 * 1024 * 1024 * 1024
PBKDF2_ITERS = 100_000
DEFAULT_TRUSTED_PEERS_PATH = Path.home() / ".config" / "DeckInstall" / "lan_trusted_peers.json"


class LanSyncError(RuntimeError):
    """Raised when LAN/Tailscale sync fails or fails security validation."""


class _ConnectionError(LanSyncError):
    pass


class _RevisionError(Exception):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


@dataclass
class _PullQuota:
    expires_at: float
    used: int = 0


_pull_quota_lock = threading.Lock()
_pull_session_bytes: dict[tuple[str, str], _PullQuota] = {}


def _reserve_pull_bytes(quota_key: tuple[str, str], length: int) -> _PullQuota:
    with _pull_quota_lock:
        now = time.monotonic()
        quota = _pull_session_bytes.get(quota_key)
        if quota is None or quota.expires_at <= now:
            if length > MAX_PEER_SESSION_BYTES:
                raise _RevisionError("quota")
            for key, entry in list(_pull_session_bytes.items()):
                if entry.expires_at <= now:
                    del _pull_session_bytes[key]
            quota = _PullQuota(expires_at=now + PULL_QUOTA_WINDOW_SECS)
            _pull_session_bytes[quota_key] = quota
        if quota.used + length > MAX_PEER_SESSION_BYTES:
            raise _RevisionError("quota")
        quota.used += length
        return quota


_REVISION_STATUS = {
    "too_large": 413,
    "invalid_zip": 400,
    "hash_mismatch": 400,
    "missing": 404,
    "disk_full": 507,
    "quota": 507,
    "transfer": 400,
}


@dataclass(frozen=True)
class DiscoveredPeer:
    """A DeckInstall LAN sync host discovered via UDP broadcast or /info."""

    host: str
    port: int
    device: str
    salt_hex: str
    cert_fp: str
    device_id: str = ""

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
    paired: bool = False
    failures: tuple[tuple[str, str], ...] = ()
    peer_running: tuple[str, ...] = ()
    peer_game_names: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class LanSyncActivity:
    """Live server-side session status for real-time feedback on the receiving device."""

    state: str = "waiting"  # "waiting" | "syncing" | "completed"
    peer_device: str = ""
    sent: int = 0
    recv: int = 0
    games_received: tuple[str, ...] = ()
    games_sent: tuple[str, ...] = ()
    updated_at: float = 0.0
    pending_pair_id: str = ""
    pending_peer_device: str = ""
    pending_sas: str = ""
    pending_pair_accepted: bool = False
    failures: tuple[tuple[str, str], ...] = ()
    game_names: tuple[tuple[str, str], ...] = ()
    active_requests: int = 0


@dataclass
class _PendingPair:
    pair_id: str
    peer_id: str
    device: str
    cert_fp: str
    nh: str
    expires_at: float
    nc: str = ""
    sas: str = ""
    accepted: bool | None = None
    token: str = ""


def _pair_commit(pair_id: str, nh: str, host_fp: str) -> str:
    return hashlib.sha256(b"DI-PAIR-COMMIT" + bytes.fromhex(pair_id + nh + host_fp)).hexdigest()


def _pair_sas(pair_id: str, nh: str, nc: str, host_fp: str, client_fp: str) -> str:
    digest = hashlib.sha256(b"DI-PAIR-SAS" + bytes.fromhex(pair_id + nh + nc + host_fp + client_fp))
    code = f"{int(digest.hexdigest(), 16) % 1_000_000:06d}"
    return f"{code[:3]} {code[3:]}"


def _pair_field(msg: dict[str, Any], field: str, pattern: re.Pattern[str]) -> str:
    value = msg.get(field)
    return value if isinstance(value, str) and pattern.fullmatch(value) else ""


def _pair_json(body: bytes) -> dict[str, Any]:
    msg = json.loads(body.decode("utf-8"))
    if not isinstance(msg, dict):
        raise ValueError("Expected a JSON object")
    return msg


def _trusted_path(path: Path | None = None) -> Path:
    return path if path is not None else DEFAULT_TRUSTED_PEERS_PATH


def _load_trusted_state(path: Path | None = None) -> dict[str, Any]:
    target = _trusted_path(path)
    if target.is_symlink() or not target.is_file():
        return {"self_id": "", "peers": {}}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return {"self_id": "", "peers": {}}
    if not isinstance(data, dict):
        return {"self_id": "", "peers": {}}
    self_id = str(data.get("self_id") or "")
    peers_raw = data.get("peers")
    peers = peers_raw if isinstance(peers_raw, dict) else {}
    return {"self_id": self_id if PEER_ID_RE.match(self_id) else "", "peers": dict(peers)}


def _save_trusted_state(state: dict[str, Any], path: Path | None = None) -> None:
    target = _trusted_path(path)
    if target.is_symlink():
        raise LanSyncError(tr("lan_sync.err.symlink_peers"))
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.parent / f".{target.name}.{secrets.token_hex(4)}.tmp"
    payload = json.dumps(state, indent=2, sort_keys=True).encode("utf-8")
    try:
        fd = os.open(str(tmp_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            os.write(fd, payload)
        finally:
            os.close(fd)
        os.replace(tmp_path, target)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _trusted_lock(path: Path | None = None) -> Path:
    target = _trusted_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    return target.with_suffix(".lock")


def get_self_device_id(path: Path | None = None) -> str:
    """Return this device's persistent LAN sync ID, creating it on first use."""
    with file_lock(_trusted_lock(path)):
        state = _load_trusted_state(path)
        if state["self_id"]:
            return str(state["self_id"])
        state["self_id"] = secrets.token_hex(16)
        _save_trusted_state(state, path)
        return str(state["self_id"])


def list_trusted_peers(path: Path | None = None) -> dict[str, dict[str, str]]:
    """Return {peer_device_id: {'device': name, 'token': hex, 'cert_fp': hex}} for paired devices."""
    state = _load_trusted_state(path)
    out: dict[str, dict[str, str]] = {}
    for pid, entry in state["peers"].items():
        if not isinstance(pid, str) or not PEER_ID_RE.match(pid) or not isinstance(entry, dict):
            continue
        tok = str(entry.get("token") or "")
        fp = str(entry.get("cert_fp") or "")
        if len(tok) == 64:
            out[pid] = {
                "device": str(entry.get("device") or pid[:8])[:64],
                "token": tok,
                "cert_fp": fp if CERT_FP_RE.match(fp) else "",
            }
    return out


def save_trusted_peer(
    peer_id: str,
    device_name: str,
    token_hex: str,
    path: Path | None = None,
    *,
    cert_fp: str = "",
) -> None:
    """Persist a 256-bit pairing token (and optional pinned TLS cert_fp) for *peer_id* (0600)."""
    if not PEER_ID_RE.match(peer_id) or len(token_hex) != 64:
        raise LanSyncError(tr("lan_sync.err.bad_peer_creds"))
    if cert_fp and not CERT_FP_RE.match(cert_fp):
        raise LanSyncError(tr("lan_sync.err.bad_peer_fp"))
    with file_lock(_trusted_lock(path)):
        state = _load_trusted_state(path)
        if not state["self_id"]:
            state["self_id"] = secrets.token_hex(16)
        state["peers"][peer_id] = {
            "device": device_name[:64],
            "token": token_hex,
            "cert_fp": cert_fp,
        }
        _save_trusted_state(state, path)


def forget_trusted_peer(peer_id: str, path: Path | None = None) -> bool:
    """Revoke a previously paired device so future syncs require a new 6-digit code."""
    with file_lock(_trusted_lock(path)):
        state = _load_trusted_state(path)
        if peer_id not in state["peers"]:
            return False
        del state["peers"][peer_id]
        _save_trusted_state(state, path)
        return True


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


def sign_request(
    key: bytes, method: str, path: str, nonce: str, cert_fp: str, body_sha256: str
) -> str:
    msg = f"REQ\n{method}\n{path}\n{nonce}\n{cert_fp}\n{body_sha256}".encode()
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def sign_response(key: bytes, nonce: str, cert_fp: str, status: int, body_sha256: str) -> str:
    msg = f"RESP\n{nonce}\n{cert_fp}\n{status}\n{body_sha256}".encode()
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def is_safe_id(value: str) -> bool:
    """Validate a game slug or revision ID against path traversal."""
    return bool(SAFE_ID_RE.fullmatch(value)) and value not in (".", "..") and ".." not in value


def _open_revision_zip(source: BinaryIO) -> zipfile.ZipFile:
    # ZipFile loads the entire central directory on open. Bound it before allocating.
    end = zipfile._EndRecData(source)  # type: ignore[attr-defined]
    if end is None:
        raise _RevisionError("invalid_zip")
    directory_bytes = end[zipfile._ECD_SIZE]  # type: ignore[attr-defined]
    entry_count = end[zipfile._ECD_ENTRIES_TOTAL]  # type: ignore[attr-defined]
    if directory_bytes > MAX_ZIP_DIRECTORY_BYTES or entry_count > MAX_ZIP_ENTRIES + 1:
        raise _RevisionError("too_large")
    return zipfile.ZipFile(source)


def _check_revision_zip(source: BinaryIO, *, legacy: bool = False) -> None:
    try:
        with _open_revision_zip(source) as zf:
            for info in zf.infolist():
                name = info.filename.replace("\\", "/")
                if name.startswith("/") or ".." in Path(name).parts:
                    raise _RevisionError("invalid_zip")
            if save_sync_repo.REV_MANIFEST in zf.NameToInfo:
                save_sync_repo._read_manifest(zf)
            if legacy:
                try:
                    save_sync_repo._check_zip_limits(
                        zf, max_file_bytes=LEGACY_MAX_EXPANDED_BYTES, max_total_bytes=LEGACY_MAX_EXPANDED_BYTES,
                    )
                except save_sync_repo._ZipLimitExceeded as exc:
                    raise _RevisionError("peer_limit") from exc
            try:
                save_sync_repo._check_zip_limits(
                    zf, max_entries=MAX_ZIP_ENTRIES, max_file_bytes=MAX_ZIP_FILE_BYTES,
                    max_total_bytes=MAX_ZIP_UNCOMPRESSED_BYTES,
                )
            except save_sync_repo._ZipLimitExceeded as exc:
                raise _RevisionError("too_large") from exc
            # Read by ZipInfo so even duplicate filenames get their individual CRC checked.
            for info in zf.infolist():
                with zf.open(info) as member:
                    while member.read(TRANSFER_CHUNK_BYTES):
                        pass
    except (zipfile.BadZipFile, EOFError, ValueError, RuntimeError, zlib.error) as exc:
        raise _RevisionError("invalid_zip") from exc


def validate_zip_bytes(data: bytes) -> bool:
    """Validate an in-memory ZIP. The LAN transfer paths use files."""
    if not 0 < len(data) <= MAX_REV_BYTES:
        return False
    try:
        _check_revision_zip(io.BytesIO(data))
    except (_RevisionError, OSError):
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


def _clean_game_name(name: str) -> str:
    return "".join(c for c in name[:MAX_GAME_NAME_CHARS] if c.isprintable())


# Revisions are immutable, so (path, size, mtime_ns) identifies the name inside the ZIP.
_name_cache: dict[tuple[str, int, int], str] = {}
_name_cache_lock = threading.Lock()


def _game_names(repo_root: Path, revisions: dict[str, list[str]]) -> dict[str, str]:
    names: dict[str, str] = {}
    for game, revs in revisions.items():
        if not revs:
            continue
        if len(names) >= MAX_GAME_NAMES:
            break
        try:
            path = _revision_path(repo_root, game, revs[-1])
            stat = path.stat()
            key = (str(path), stat.st_size, stat.st_mtime_ns)
            with _name_cache_lock:
                cached = _name_cache.get(key)
            if cached is None:
                with os.fdopen(open_regular_fd(path), "rb") as source, _open_revision_zip(source) as zf:
                    name = save_sync_repo._read_manifest(zf).get("game_name")
                cached = _clean_game_name(name) if isinstance(name, str) else ""
                with _name_cache_lock:
                    if len(_name_cache) >= NAME_CACHE_ENTRIES:
                        del _name_cache[next(iter(_name_cache))]
                    _name_cache[key] = cached
        except (_RevisionError, OSError, EOFError, ValueError, RuntimeError, zipfile.BadZipFile, zlib.error):
            continue
        if cached:
            names[game] = cached
    return names


def _read_game_names(raw: object) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    names: dict[str, str] = {}
    for game, name in raw.items():
        if len(names) >= MAX_GAME_NAMES:
            break
        if isinstance(game, str) and is_safe_id(game) and isinstance(name, str):
            names[game] = _clean_game_name(name)
    return names


def _split_oversize_revisions(
    repo_root: Path, revisions: dict[str, list[str]], limit: int,
) -> tuple[dict[str, list[str]], list[str]]:
    """Drop revisions whose ZIP exceeds *limit*; also return the games that lost any."""
    kept: dict[str, list[str]] = {}
    skipped: list[str] = []
    for game, revs in revisions.items():
        fits: list[str] = []
        for rev_id in revs:
            try:
                size = _revision_path(repo_root, game, rev_id).stat().st_size
            except (_RevisionError, OSError):
                size = 0  # Let the revision request report the real problem.
            if size > limit:
                if game not in skipped:
                    skipped.append(game)
            else:
                fits.append(rev_id)
        if fits:
            kept[game] = fits
    return kept, skipped


def _revision_path(repo_root: Path, game: str, rev_id: str) -> Path:
    game_dir = repo_root / game
    revs = game_dir / "revs"
    target = revs / f"{rev_id}.zip"
    if any(path.is_symlink() for path in (repo_root, game_dir, revs, target)):
        raise _RevisionError("transfer")
    return target


def _atomic_write_rev(tmp_path: Path, target: Path, *, new_dir: bool) -> bool:
    """Publish a validated, flushed revision without overwriting an existing one."""
    try:
        os.link(tmp_path, target)
    except FileExistsError:
        return False
    except OSError as exc:
        if exc.errno not in (errno.EPERM, errno.EOPNOTSUPP, errno.EXDEV, errno.EMLINK, errno.ENOSYS):
            raise
        # exFAT and other filesystems without hardlinks.
        with save_sync_repo.game_lock(target.parent.parent):
            if target.exists() or target.is_symlink():
                return False
            os.replace(tmp_path, target)
    save_sync_repo._fsync_path(target.parent, directory=True)
    if new_dir:
        save_sync_repo._fsync_path(target.parent.parent, directory=True)
    return True


def _revision_chunks(read_chunk: Callable[[int], bytes], length: int) -> Iterator[bytes]:
    while length:
        size = min(length, TRANSFER_CHUNK_BYTES)
        chunk = read_chunk(size)
        if not 0 < len(chunk) <= size:
            raise _RevisionError("transfer")
        yield chunk
        length -= len(chunk)


def _send_revision(source: BinaryIO, length: int, sock: ssl.SSLSocket) -> None:
    for chunk in _revision_chunks(source.read, length):
        # sendall's deadline is per call. Use one TLS record so progress renews it.
        data = memoryview(chunk)
        for offset in range(0, len(data), TLS_RECORD_BYTES):
            sock.sendall(data[offset:offset + TLS_RECORD_BYTES])


def _receive_revision(
    target: Path, length: int, declared_sha: str, read_chunk: Callable[[int], bytes],
    *, legacy: bool = False, ready: Callable[[], None] | None = None,
) -> bool:
    if target.exists():
        return False
    revs_dir = target.parent
    if _free_disk_bytes(revs_dir) < length + MIN_FREE_DISK_BYTES:
        raise _RevisionError("disk_full")
    new_dir = not revs_dir.is_dir()
    revs_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".lan-", suffix=".tmp", dir=revs_dir)
    tmp_path = Path(tmp)
    try:
        with os.fdopen(fd, "w+b") as stream:
            if ready is not None:
                ready()
            digest = hashlib.sha256()
            for chunk in _revision_chunks(read_chunk, length):
                stream.write(chunk)
                digest.update(chunk)
            if not hmac.compare_digest(digest.hexdigest(), declared_sha):
                raise _RevisionError("hash_mismatch")
            stream.flush()
            _check_revision_zip(stream, legacy=legacy)
            os.fsync(stream.fileno())
        return _atomic_write_rev(tmp_path, target, new_dir=new_dir)
    finally:
        tmp_path.unlink(missing_ok=True)


def _clean_revision_temps(repo_root: Path) -> None:
    try:
        if repo_root.is_symlink() or not repo_root.is_dir():
            return
    except OSError:
        logging.warning("Unable to check %s for LAN temporary files", repo_root, exc_info=True)
        return
    cutoff = time.time() - ORPHAN_TEMP_AGE_SECS
    try:
        game_dirs = list(repo_root.iterdir())
    except OSError:
        logging.warning("Unable to scan %s for LAN temporary files", repo_root, exc_info=True)
        return
    for game_dir in game_dirs:
        revs_dir = game_dir / "revs"
        try:
            if game_dir.is_symlink() or revs_dir.is_symlink() or not revs_dir.is_dir():
                continue
            temps = list(revs_dir.glob(".*.tmp"))
        except OSError:
            logging.warning("Unable to scan %s for LAN temporary files", revs_dir, exc_info=True)
            continue
        for path in temps:
            if LAN_TEMP_RE.fullmatch(path.name):
                try:
                    if not path.is_symlink() and path.stat().st_mtime < cutoff:
                        path.unlink(missing_ok=True)
                except OSError:
                    logging.warning("Unable to remove LAN temporary file %s", path, exc_info=True)


def _revision_hash(source: BinaryIO) -> tuple[int, str]:
    stat = os.fstat(source.fileno())
    if not 0 < stat.st_size <= MAX_REV_BYTES:
        raise _RevisionError("too_large")
    source.seek(0)
    digest = hashlib.sha256()
    for chunk in _revision_chunks(source.read, stat.st_size):
        digest.update(chunk)
    if file_identity(stat) != file_identity(os.fstat(source.fileno())):
        raise _RevisionError("transfer")
    source.seek(0)
    return stat.st_size, digest.hexdigest()


def _revision_io_reason(exc: OSError | http.client.HTTPException) -> str:
    if isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, errno.EDQUOT):
        return "disk_full"
    return "transfer"


def _ensure_device_tls(trusted_path: Path | None = None) -> tuple[Path, Path, str]:
    """Return a persistent per-device ECDSA P-256 TLS cert/key and SHA-256 fingerprint."""
    base = _trusted_path(trusted_path)
    base.parent.mkdir(parents=True, exist_ok=True)
    stem = "lan_device" if trusted_path is None else f"{base.stem}_tls"
    cert = base.parent / f"{stem}_cert.pem"
    key = base.parent / f"{stem}_key.pem"
    with file_lock(_trusted_lock(trusted_path)):
        if cert.is_file() and key.is_file() and not cert.is_symlink() and not key.is_symlink():
            try:
                der = ssl.PEM_cert_to_DER_cert(cert.read_text(encoding="utf-8"))
                return cert, key, hashlib.sha256(der).hexdigest()
            except (OSError, ValueError) as exc:
                logging.debug("Existing LAN sync certificate %s unreadable (%s); regenerating", cert, exc)
        openssl = shutil.which("openssl")
        if not openssl:
            raise LanSyncError(tr("lan_sync.err.no_openssl"))
        tmp_cert = base.parent / f".{stem}.{secrets.token_hex(4)}.cert.tmp"
        tmp_key = base.parent / f".{stem}.{secrets.token_hex(4)}.key.tmp"
        try:
            # Pre-create key with 0600 so private key is never world-readable
            fd = os.open(str(tmp_key), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
            res = subprocess.run(
                [
                    openssl, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    "-keyout", str(tmp_key), "-out", str(tmp_cert), "-days", "3650", "-nodes",
                    "-subj", "/CN=deckinstall-lan-sync",
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if res.returncode != 0 or not tmp_cert.is_file() or not tmp_key.is_file():
                raise LanSyncError(tr("lan_sync.err.cert_gen", detail=res.stderr.strip()))
            os.chmod(tmp_key, 0o600)
            der = ssl.PEM_cert_to_DER_cert(tmp_cert.read_text(encoding="utf-8"))
            os.replace(tmp_key, key)
            os.replace(tmp_cert, cert)
            return cert, key, hashlib.sha256(der).hexdigest()
        finally:
            for p in (tmp_cert, tmp_key):
                if p.exists():
                    try:
                        p.unlink()
                    except OSError:
                        pass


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
    except OSError as exc:
        logging.debug("Could not list local IPs via 'ip addr': %s", exc)
    if not ips:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("192.0.2.1", 80))
                ip = s.getsockname()[0]
                if ip and not ip.startswith("127."):
                    ips.append(ip)
        except OSError as exc:
            logging.debug("Fallback local IP detection failed: %s", exc)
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
        device_id: str,
        salt_hex: str,
        cert_fp: str,
        ssl_ctx: ssl.SSLContext,
        trusted_path: Path | None = None,
        running_slugs: Callable[[], Sequence[str]] | None = None,
    ) -> None:
        self.repo_root = repo_root
        self.key = key
        self.device_name = device_name
        self.device_id = device_id
        self.salt_hex = salt_hex
        self.cert_fp = cert_fp
        self.ssl_ctx = ssl_ctx
        self.trusted_path = trusted_path
        self.running_slugs = running_slugs
        self.seen_nonces: set[str] = set()
        self.auth_failures: dict[str, int] = {}
        self.pulled_by_peers = 0
        self.pushed_by_peers = 0
        self.activity_state = "waiting"
        self.activity_peer = ""
        self.activity_failures: dict[str, set[tuple[str, str]]] = {}
        self.activity_game_names: dict[str, str] = {}
        self.games_received: set[str] = set()
        self.games_sent: set[str] = set()
        self.activity_updated_at = 0.0
        self.active_requests = 0
        self.revision_hashes: dict[tuple[str, int, int, int, int], str] = {}
        self.lock = threading.Lock()
        self.pending_pair: _PendingPair | None = None
        self.completed_pair: _PendingPair | None = None
        self.pairing_closed = False
        self.conn_sem = threading.BoundedSemaphore(MAX_CONCURRENT_CONNS)
        self.preauth_sem = threading.BoundedSemaphore(MAX_PREAUTH_CONNS)
        self.active_ip_conns: dict[str, int] = {}
        self.peer_bytes_uploaded: dict[str, int] = {}
        super().__init__(addr, _SyncRequestHandler)

    def record_activity(
        self,
        *,
        state: str | None = None,
        peer_device: str = "",
        sent_game: str = "",
        recv_game: str = "",
        peer_id: str = "",
        reset_failures: bool = False,
        failures: Sequence[tuple[str, str]] = (),
        game_names: dict[str, str] | None = None,
    ) -> None:
        with self.lock:
            if state is not None:
                self.activity_state = state
            if peer_device:
                self.activity_peer = peer_device[:64]
            if peer_id:
                if reset_failures:
                    self.activity_failures.pop(peer_id, None)
                if failures:
                    self.activity_failures.setdefault(peer_id, set()).update(failures)
            if game_names is not None:
                for game, name in game_names.items():
                    if game in self.activity_game_names or len(self.activity_game_names) < MAX_GAME_NAMES:
                        self.activity_game_names[game] = name[:MAX_GAME_NAME_CHARS]
            if sent_game:
                self.pulled_by_peers += 1
                self.games_sent.add(sent_game)
            if recv_game:
                self.pushed_by_peers += 1
                self.games_received.add(recv_game)
            self.activity_updated_at = time.monotonic()

    def snapshot_activity(self) -> LanSyncActivity:
        with self.lock:
            pair = self.pending_pair
            if pair is not None and (
                not pair.sas or pair.accepted is False or pair.expires_at <= time.monotonic()
            ):
                pair = None
            return LanSyncActivity(
                state=self.activity_state,
                peer_device=self.activity_peer,
                sent=self.pulled_by_peers,
                recv=self.pushed_by_peers,
                games_received=tuple(sorted(self.games_received)),
                games_sent=tuple(sorted(self.games_sent)),
                updated_at=self.activity_updated_at,
                pending_pair_id=pair.pair_id if pair else "",
                pending_peer_device=pair.device if pair else "",
                pending_sas=pair.sas if pair else "",
                pending_pair_accepted=pair is not None and pair.accepted is True,
                failures=tuple(sorted({
                    failure for peer_failures in self.activity_failures.values() for failure in peer_failures
                })),
                game_names=tuple(self.activity_game_names.items()),
                active_requests=self.active_requests,
            )

    def request_started(self) -> None:
        with self.lock:
            self.active_requests += 1

    def request_finished(self, authenticated: bool) -> None:
        with self.lock:
            self.active_requests -= 1
            # Only the syncing peer's own requests count as activity: /info polls must not keep it "syncing".
            if authenticated and self.activity_state == "syncing":
                self.activity_updated_at = time.monotonic()

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        # Perform TLS handshake in the worker thread with a strict timeout so an idle TCP
        # connection can never freeze the accept() loop, and cap concurrent + per-IP connections.
        if not self.conn_sem.acquire(blocking=False):
            try:
                request.close()
            except OSError:
                pass
            return
        client_ip = str(client_address[0]) if client_address else ""
        ip_counted = False
        tls_sock: Any = request
        try:
            with self.lock:
                cur_ip = self.active_ip_conns.get(client_ip, 0)
                if cur_ip >= MAX_CONNS_PER_IP:
                    try:
                        request.close()
                    except OSError:
                        pass
                    return
                self.active_ip_conns[client_ip] = cur_ip + 1
                ip_counted = True
            request.settimeout(10.0)
            tls_sock = self.ssl_ctx.wrap_socket(request, server_side=True)
            tls_sock.settimeout(15.0)
            super().process_request_thread(tls_sock, client_address)
        except (OSError, ssl.SSLError):
            try:
                tls_sock.close()
            except OSError:
                pass
        finally:
            if ip_counted:
                with self.lock:
                    rem = self.active_ip_conns.get(client_ip, 1) - 1
                    if rem <= 0:
                        self.active_ip_conns.pop(client_ip, None)
                    else:
                        self.active_ip_conns[client_ip] = rem
            self.conn_sem.release()


def _free_disk_bytes(path: Path) -> int:
    """Return free bytes on the filesystem containing *path* (or its nearest existing ancestor)."""
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    return shutil.disk_usage(probe).free


class _DeadlineReader:
    """Buffered reader wrapper enforcing a total monotonic deadline across slow reads."""

    def __init__(self, rfile: Any, sock: Any, *, io_timeout: float = 15.0) -> None:
        self._rfile = rfile
        self._sock = sock
        self._io_timeout = io_timeout
        self._deadline = time.monotonic() + HEADER_DEADLINE_SECS
        self._buf = bytearray()

    def set_deadline(self, deadline: float) -> None:
        self._deadline = deadline

    def set_transfer_timeout(self, length: int) -> None:
        self._deadline = time.monotonic() + TRANSFER_BASE_SECS + length / TRANSFER_MIN_BYTES_PER_SEC
        self._io_timeout = TRANSFER_IDLE_SECS

    def read1(self, size: int) -> bytes:
        if self._buf:
            chunk = bytes(self._buf[:size])
            del self._buf[:size]
            return chunk
        return self._fill_chunk(size)

    def _fill_chunk(self, need: int) -> bytes:
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Request deadline exceeded")
        try:
            self._sock.settimeout(min(self._io_timeout, max(0.01, remaining)))
        except OSError:
            pass
        chunk: bytes = self._rfile.read1(need)
        if time.monotonic() > self._deadline:
            raise TimeoutError("Request deadline exceeded")
        return chunk

    def readline(self, limit: int = -1) -> bytes:
        while True:
            nl = self._buf.find(b"\n")
            if nl != -1:
                end = nl + 1 if limit < 0 else min(nl + 1, limit)
                out = bytes(self._buf[:end])
                del self._buf[:end]
                return out
            if limit >= 0 and len(self._buf) >= limit:
                out = bytes(self._buf[:limit])
                del self._buf[:limit]
                return out
            chunk = self._fill_chunk(4096)
            if not chunk:
                out = bytes(self._buf)
                self._buf.clear()
                return out
            self._buf.extend(chunk)

    def read(self, size: int = -1) -> bytes:
        if size == 0:
            return b""
        while size < 0 or len(self._buf) < size:
            need = 65536 if size < 0 else min(65536, size - len(self._buf))
            chunk = self._fill_chunk(need)
            if not chunk:
                break
            self._buf.extend(chunk)
        if size < 0:
            out = bytes(self._buf)
            self._buf.clear()
            return out
        out = bytes(self._buf[:size])
        del self._buf[:size]
        return out

    def __getattr__(self, name: str) -> Any:
        return getattr(self._rfile, name)


class _SyncRequestHandler(http.server.BaseHTTPRequestHandler):
    server: _SyncHTTPServer
    timeout = 15.0

    def setup(self) -> None:
        super().setup()
        self.rfile = _DeadlineReader(self.rfile, self.connection, io_timeout=self.timeout)  # type: ignore[assignment]

    def handle_one_request(self) -> None:
        if isinstance(self.rfile, _DeadlineReader):
            self.rfile.set_deadline(time.monotonic() + HEADER_DEADLINE_SECS)
        self._preauth_slot = False
        self._request_counted = False
        self._authenticated = False
        try:
            super().handle_one_request()
        finally:
            if self._request_counted:
                self.server.request_finished(self._authenticated)
            if self._preauth_slot:
                self.server.preauth_sem.release()

    def parse_request(self) -> bool:
        if not super().parse_request():
            return False
        if self.path == "/info" or self.path.startswith("/pair/"):
            self._preauth_slot = self.server.preauth_sem.acquire(blocking=False)
            if not self._preauth_slot:
                self.send_error(503)
                return False
        self._request_counted = True
        self.server.request_started()
        return True

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _authenticate_headers(
        self, declared_sha256: str, *, pairing: bool = False
    ) -> tuple[int, bytes, str]:
        """Verify request HMAC headers before reading large bodies.

        Returns (status_code, auth_key, nonce). Tracks brute-force lockouts per source IP
        for code-mode auth only, so junk from one host cannot lock out paired devices.
        """
        client_ip = str(self.client_address[0]) if self.client_address else ""
        nonce = self.headers.get("X-Nonce", "")
        sig = self.headers.get("X-Sig", "")
        peer_id = self.headers.get("X-Peer-Id", "").strip()
        if not pairing and not peer_id:
            return 403, b"", ""
        using_token = not pairing

        if not using_token:
            with self.server.lock:
                if self.server.auth_failures.get(client_ip, 0) >= MAX_AUTH_FAILURES:
                    return 429, b"", ""

        if not nonce or len(nonce) < 16 or not sig or len(declared_sha256) != 64:
            if not using_token:
                with self.server.lock:
                    self.server.auth_failures[client_ip] = self.server.auth_failures.get(client_ip, 0) + 1
            return 403, b"", ""

        auth_key = self.server.key
        peer_label = ""
        raw_peer_name = self.headers.get("X-Peer-Name", "").strip()
        if raw_peer_name:
            peer_label = "".join(c for c in urllib.parse.unquote(raw_peer_name) if c.isprintable())[:64]
        if using_token:
            trusted = list_trusted_peers(self.server.trusted_path).get(peer_id)
            if trusted is None:
                return 403, b"", ""
            auth_key = bytes.fromhex(trusted["token"])
            if not peer_label:
                peer_label = trusted.get("device", "")

        expected = sign_request(
            auth_key, self.command, self.path, nonce, self.server.cert_fp, declared_sha256
        )
        if not hmac.compare_digest(sig, expected):
            if not using_token:
                with self.server.lock:
                    self.server.auth_failures[client_ip] = self.server.auth_failures.get(client_ip, 0) + 1
            return 403, b"", ""

        with self.server.lock:
            if nonce in self.server.seen_nonces:
                return 403, b"", ""
            self.server.seen_nonces.add(nonce)
        self._peer_name = peer_label or client_ip
        self._peer_quota_key = peer_id if using_token else client_ip
        self._authenticated = True
        return 200, auth_key, nonce

    def _send_signed(
        self, status: int, body: bytes, content_type: str, auth_key: bytes, nonce: str,
        *, revision: tuple[int, str, BinaryIO] | None = None,
    ) -> None:
        length, body_sha = revision[:2] if revision else (len(body), hashlib.sha256(body).hexdigest())
        resp_sig = sign_response(auth_key, nonce, self.server.cert_fp, status, body_sha)
        self.send_response(status)
        if content_type:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("X-Resp-Sig", resp_sig)
        if revision:
            self.send_header("X-SHA256", body_sha)
        self.end_headers()
        if revision:
            _send_revision(revision[2], length, self.connection)
        elif body:
            self.wfile.write(body)

    def _client_sends_rev_limit(self) -> bool:
        try:
            return int(self.headers.get("X-Max-Rev-Bytes") or 0) > 0
        except (TypeError, ValueError):
            return False

    def _revision_hash(self, target: Path, source: BinaryIO) -> tuple[int, str]:
        stat = os.fstat(source.fileno())
        # Inode and ctime change when a file is replaced, even with the same size and preserved mtime.
        key = (str(target), stat.st_size, stat.st_mtime_ns, stat.st_ino, stat.st_ctime_ns)
        with self.server.lock:
            digest = self.server.revision_hashes.get(key)
        if digest is not None and 0 < stat.st_size <= MAX_REV_BYTES:
            source.seek(0)
            return stat.st_size, digest
        length, digest = _revision_hash(source)
        with self.server.lock:
            cache = self.server.revision_hashes
            cache.pop(key, None)
            while len(cache) >= REVISION_CACHE_ENTRIES:
                del cache[next(iter(cache))]
            cache[key] = digest
        return length, digest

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
                    "device_id": self.server.device_id,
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

        empty_sha = hashlib.sha256(b"").hexdigest()
        status, auth_key, nonce = self._authenticate_headers(empty_sha)
        if status != 200:
            self.send_error(status)
            return

        if self.path == "/manifest":
            revs = list_repo_revisions(self.server.repo_root)
            try:
                names = _game_names(self.server.repo_root, revs)
            except Exception:
                logging.exception("Could not read LAN game names")
                names = {}
            running: Sequence[str] = ()
            if self.server.running_slugs is not None:
                try:
                    running = self.server.running_slugs()
                except Exception:
                    logging.exception("Could not list running games for LAN manifest")
            skipped: list[str] = []
            if not self._client_sends_rev_limit():
                # A pre-0.48 client aborts the whole sync on a revision above 128 MiB.
                revs, skipped = _split_oversize_revisions(self.server.repo_root, revs, LEGACY_MAX_REV_BYTES)
            payload = json.dumps({
                **revs,
                "_running": {"slugs": [s for s in running if is_safe_id(s)]},
                "_names": names,
            }).encode("utf-8")
            self.server.record_activity(
                state="syncing", peer_device=self._peer_name, peer_id=self._peer_quota_key,
                reset_failures=True, game_names=names,
                failures=tuple((game, "legacy_size") for game in skipped),
            )
            self._send_signed(200, payload, "application/json", auth_key, nonce)
            return

        parsed = self._parse_rev_path()
        if parsed is None:
            self.send_error(400)
            return
        game, rev_id = parsed
        self.server.record_activity(state="syncing", peer_device=self._peer_name)
        sending = False
        try:
            target = _revision_path(self.server.repo_root, game, rev_id)
            if not target.is_file():
                raise _RevisionError("missing")
            with os.fdopen(open_regular_fd(target), "rb") as source:
                length, digest = self._revision_hash(target, source)
                self.connection.settimeout(TRANSFER_IDLE_SECS)
                sending = True
                self._send_signed(
                    200, b"", "application/zip", auth_key, nonce, revision=(length, digest, source),
                )
        except (_RevisionError, OSError) as exc:
            if not sending:
                reason = exc.reason if isinstance(exc, _RevisionError) else _revision_io_reason(exc)
                self._reject_revision(game, reason, auth_key, nonce)
            return
        self.server.record_activity(sent_game=game)

    def _reject_revision(
        self, game: str, reason: str, key: bytes, nonce: str,
    ) -> None:
        self.server.record_activity(
            peer_device=self._peer_name, peer_id=self._peer_quota_key, failures=((game, reason),),
        )
        try:
            self._send_signed(_REVISION_STATUS[reason], reason.encode("ascii"), "text/plain", key, nonce)
        except OSError:
            pass  # An interrupted upload can leave no connection to report the failure on.

    def do_PUT(self) -> None:
        declared_sha = self.headers.get("X-Body-SHA256", "").strip().lower()
        status, auth_key, nonce = self._authenticate_headers(declared_sha)
        if status != 200:
            self.send_error(status)
            return
        parsed = self._parse_rev_path()
        if parsed is None:
            self.send_error(400)
            return
        game, rev_id = parsed
        self.server.record_activity(state="syncing", peer_device=self._peer_name)
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if not 0 < length <= MAX_REV_BYTES:
            self._reject_revision(game, "too_large", auth_key, nonce)
            return

        quota_key = self._peer_quota_key
        with self.server.lock:
            used = self.server.peer_bytes_uploaded.get(quota_key, 0)
            reserved = used + length <= MAX_PEER_SESSION_BYTES
            if reserved:
                self.server.peer_bytes_uploaded[quota_key] = used + length
        if not reserved:
            self._reject_revision(game, "quota", auth_key, nonce)
            return
        created = False
        reason = ""
        try:
            target = _revision_path(self.server.repo_root, game, rev_id)
            if isinstance(self.rfile, _DeadlineReader):
                self.rfile.set_transfer_timeout(length)
            ready = self._continue_upload if self.headers.get("Expect") == "100-continue" else None
            created = _receive_revision(target, length, declared_sha, self.rfile.read1, ready=ready)
        except (_RevisionError, OSError) as exc:
            reason = exc.reason if isinstance(exc, _RevisionError) else _revision_io_reason(exc)
        finally:
            if not created:
                with self.server.lock:
                    self.server.peer_bytes_uploaded[quota_key] -= length
        if reason:
            self._reject_revision(game, reason, auth_key, nonce)
            return
        if not created:
            self._send_signed(409, b"", "", auth_key, nonce)
            return
        self.server.record_activity(recv_game=game)
        self._send_signed(201, b"", "", auth_key, nonce)

    def _continue_upload(self) -> None:
        self.wfile.write(b"HTTP/1.1 100 Continue\r\n\r\n")

    def do_POST(self) -> None:
        if self.path == "/sync-complete":
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self.send_error(400)
                return
            if length < 0 or length > MAX_COMPLETE_BYTES:
                self.send_error(400)
                return
            declared_sha = self.headers.get("X-Body-SHA256", "").strip().lower()
            status, auth_key, nonce = self._authenticate_headers(declared_sha)
            if status != 200:
                self.send_error(status)
                return
            if isinstance(self.rfile, _DeadlineReader):
                self.rfile.set_deadline(time.monotonic() + HEADER_DEADLINE_SECS)
            body = self.rfile.read(length) if length > 0 else b""
            if len(body) != length or not hmac.compare_digest(hashlib.sha256(body).hexdigest(), declared_sha):
                self.send_error(400)
                return
            peer_name = self._peer_name
            failures: list[tuple[str, str]] = []
            names: dict[str, str] = {}
            if body:
                try:
                    msg = json.loads(body.decode("utf-8"))
                    if isinstance(msg, dict):
                        raw = str(msg.get("device", ""))
                        peer_name = "".join(c for c in raw if c.isprintable())[:64] or peer_name
                        reported = msg.get("failures")
                        if isinstance(reported, list):
                            for pair in reported[:MAX_COMPLETE_FAILURES]:
                                if (
                                    isinstance(pair, list) and len(pair) == 2
                                    and isinstance(pair[0], str) and is_safe_id(pair[0])
                                    and isinstance(pair[1], str)
                                    and (pair[1] in _REVISION_STATUS or pair[1] == "peer_limit")
                                ):
                                    failures.append((pair[0], pair[1]))
                        names = _read_game_names(msg.get("game_names"))
                except (UnicodeDecodeError, ValueError, RecursionError) as exc:
                    logging.debug("Could not parse /sync-complete payload: %s", exc)
            self.server.record_activity(
                state="completed", peer_device=peer_name, peer_id=self._peer_quota_key,
                failures=failures, game_names=names,
            )
            self._send_signed(200, b"{}", "application/json", auth_key, nonce)
            return

        if self.path not in ("/pair/start", "/pair/nonce", "/pair/confirm", "/pair/cancel"):
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_error(400)
            return
        if length <= 0 or length > MAX_PAIR_BODY_BYTES:
            self.send_error(400)
            return
        declared_sha = self.headers.get("X-Body-SHA256", "").strip().lower()
        status, auth_key, nonce = self._authenticate_headers(declared_sha, pairing=True)
        if status != 200:
            self.send_error(status)
            return
        if isinstance(self.rfile, _DeadlineReader):
            self.rfile.set_deadline(time.monotonic() + HEADER_DEADLINE_SECS)
        body = self.rfile.read(length)
        if len(body) != length or not hmac.compare_digest(hashlib.sha256(body).hexdigest(), declared_sha):
            self.send_error(400)
            return
        try:
            msg = _pair_json(body)
        except (ValueError, RecursionError):
            self.send_error(400)
            return
        self._handle_pairing(msg, auth_key, nonce)

    def _handle_pairing(self, msg: dict[str, Any], auth_key: bytes, nonce: str) -> None:
        # Serialize transitions so each commitment can be opened for only one client nonce.
        with self.server.lock:
            status, payload = self._pair_reply(msg)
            if self.path == "/pair/start" and status == 200:
                # Keep /pair/nonce blocked until the commitment has been sent.
                self._send_pair_reply(status, payload, auth_key, nonce)
                return
        self._send_pair_reply(status, payload, auth_key, nonce)

    def _send_pair_reply(
        self, status: int, payload: dict[str, str], auth_key: bytes, nonce: str
    ) -> None:
        self._send_signed(status, json.dumps(payload).encode(), "application/json", auth_key, nonce)

    def _pair_reply(self, msg: dict[str, Any]) -> tuple[int, dict[str, str]]:
        now = time.monotonic()
        pair = self.server.pending_pair
        if self.server.pairing_closed:
            return 403, {}
        if self.path == "/pair/start":
            peer_id = _pair_field(msg, "device_id", PEER_ID_RE)
            peer_fp = _pair_field(msg, "cert_fp", CERT_FP_RE)
            device = msg.get("device")
            if not peer_id or not peer_fp or not isinstance(device, str) or not 1 <= len(device) <= 64:
                return 400, {}
            if pair is not None and pair.expires_at > now and pair.accepted is not False:
                return 409, {}
            pair = _PendingPair(
                secrets.token_hex(16), peer_id, "".join(c for c in device if c.isprintable()) or peer_id[:8],
                peer_fp, secrets.token_hex(32), now + PAIR_TIMEOUT_SECS,
            )
            self.server.pending_pair = pair
            return 200, {"pair_id": pair.pair_id, "commit": _pair_commit(pair.pair_id, pair.nh, self.server.cert_fp)}

        pair_id = _pair_field(msg, "pair_id", PAIR_ID_RE)
        if not pair_id:
            return 400, {}
        completed = self.server.completed_pair
        if self.path == "/pair/cancel":
            if completed is not None and completed.pair_id == pair_id and completed.token:
                return 409, {}
            if pair is None or pair.pair_id != pair_id or pair.expires_at <= now:
                return 403, {}
            pair.accepted = False
            return 200, {}
        if self.path == "/pair/nonce":
            nc = _pair_field(msg, "nc", CERT_FP_RE)
            if not nc:
                return 400, {}
            if pair is None or pair.pair_id != pair_id or pair.expires_at <= now or pair.accepted is False:
                return 403, {}
            if pair.nc and pair.nc != nc:
                return 403, {}
            pair.nc = nc
            pair.sas = _pair_sas(pair_id, pair.nh, nc, self.server.cert_fp, pair.cert_fp)
            return 200, {"nh": pair.nh}

        if completed is not None and completed.pair_id == pair_id and completed.expires_at > now:
            pair = completed
        elif pair is None or pair.pair_id != pair_id or pair.expires_at <= now or pair.accepted is False:
            return 403, {}
        if not pair.nc:
            return 403, {}
        if pair.accepted is None:
            return 202, {}
        if not pair.token:
            token = secrets.token_hex(32)
            try:
                save_trusted_peer(
                    pair.peer_id, pair.device, token, self.server.trusted_path, cert_fp=pair.cert_fp
                )
            except (OSError, LanSyncError):
                logging.exception("Could not save LAN sync pairing")
                return 500, {}
            pair.token = token
            self.server.completed_pair = pair
            self.server.pending_pair = None
        return 200, {"device_id": self.server.device_id, "device": self.server.device_name, "token": pair.token}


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
        trusted_path: Path | None = None,
        running_slugs: Callable[[], Sequence[str]] | None = None,
    ) -> None:
        self.repo_root = repo_root
        self.device_name = (device_name or socket.gethostname())[:64] or "DeckInstall"
        self.trusted_path = trusted_path
        self.running_slugs = running_slugs
        self.device_id = get_self_device_id(trusted_path)
        self._bind_host = bind_host
        self._requested_port = port
        self._broadcast_enabled = broadcast
        self.code = f"{secrets.randbelow(1_000_000):06d}"
        self.salt = secrets.token_bytes(16)
        self.key = derive_session_key(self.code, self.salt)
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

    @property
    def activity(self) -> LanSyncActivity:
        if self._httpd is None:
            return LanSyncActivity()
        return self._httpd.snapshot_activity()

    def confirm_pairing(self, pair_id: str, accepted: bool) -> bool:
        """Record the host's decision or cancel a pending exchange after accepting it."""
        httpd = self._httpd
        if httpd is None:
            return False
        with httpd.lock:
            pair = httpd.pending_pair
            if (
                pair is None or pair.pair_id != pair_id or not pair.sas
                or pair.accepted is False or (accepted and pair.accepted is True)
                or pair.expires_at <= time.monotonic()
            ):
                return False
            pair.accepted = accepted
            return True

    def start(self) -> None:
        self.repo_root.mkdir(parents=True, exist_ok=True)
        _clean_revision_temps(self.repo_root)
        cert, key_file, fp = _ensure_device_tls(self.trusted_path)
        self.cert_fp = fp
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(certfile=str(cert), keyfile=str(key_file))
        httpd = _SyncHTTPServer(
            (self._bind_host, self._requested_port),
            self.repo_root,
            self.key,
            self.device_name,
            self.device_id,
            self.salt.hex(),
            fp,
            ssl_ctx=ctx,
            trusted_path=self.trusted_path,
            running_slugs=self.running_slugs,
        )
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
                "device_id": self.device_id,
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
            with self._httpd.lock:
                self._httpd.pairing_closed = True
                self._httpd.pending_pair = None
                self._httpd.completed_pair = None
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except OSError:
                pass
            self._httpd = None

    def __enter__(self) -> LanSyncServer:
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()


def discover_peers(
    timeout: float = 2.0,
    *,
    listen_port: int = DISCOVERY_PORT,
    exclude_self: bool = True,
    exclude_device_ids: Sequence[str] = (),
    exclude_cert_fps: Sequence[str] = (),
    trusted_path: Path | None = None,
) -> list[DiscoveredPeer]:
    """Listen for LAN UDP sync beacons for *timeout* seconds and return unique peers."""
    skip_ids = {d for d in exclude_device_ids if d}
    skip_fps = {fp for fp in exclude_cert_fps if fp}
    if exclude_self:
        try:
            skip_ids.add(get_self_device_id(trusted_path))
        except OSError as exc:
            logging.debug("Could not read self device id for peer discovery: %s", exc)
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
            try:
                port = int(msg.get("port") or 0)
            except (TypeError, ValueError):
                continue
            salt_hex = str(msg.get("salt") or "")
            cert_fp = str(msg.get("cert_fp") or "")
            device = str(msg.get("device") or addr[0])[:64]
            device_id = str(msg.get("device_id") or "")
            if not (1 <= port <= 65535) or len(salt_hex) != 32 or not CERT_FP_RE.match(cert_fp):
                continue
            valid_device_id = device_id if PEER_ID_RE.match(device_id) else ""
            if (valid_device_id and valid_device_id in skip_ids) or (cert_fp in skip_fps):
                continue
            found[(addr[0], port)] = DiscoveredPeer(
                addr[0], port, device, salt_hex, cert_fp,
                device_id=valid_device_id,
            )
    finally:
        sock.close()
    return sorted(found.values(), key=lambda p: (p.device.lower(), p.host))


def _client_ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


@contextmanager
def _https_response(
    host: str,
    port: int,
    method: str,
    path: str,
    *,
    key: bytes | None,
    peer_id: str,
    expected_fp: str | None,
    body: bytes = b"",
    timeout: float,
    download: bool = False,
    upload: tuple[int, str, BinaryIO] | None = None,
    expect_continue: bool = False,
) -> Iterator[tuple[http.client.HTTPResponse, str, str, str]]:
    conn = http.client.HTTPSConnection(host, port, context=_client_ssl_context(), timeout=timeout)
    is_pairing = path.startswith("/pair/")
    deadline = time.monotonic() + timeout
    streaming = download or upload is not None
    try:
        try:
            conn.connect()
        except OSError as exc:
            error = LanSyncError if streaming or isinstance(exc, ssl.SSLError) else _ConnectionError
            raise error(tr("lan_sync.err.connect", host=host, port=port, detail=exc)) from exc
        sock = conn.sock
        if sock is None:
            raise LanSyncError(tr("lan_sync.err.tls_failed"))
        peer_der = sock.getpeercert(binary_form=True)
        if not peer_der:
            raise LanSyncError(tr("lan_sync.err.no_peer_cert"))
        peer_fp = hashlib.sha256(peer_der).hexdigest()
        if expected_fp is not None and not hmac.compare_digest(peer_fp, expected_fp):
            raise LanSyncError(tr("lan_sync.err.tls_fp_mismatch"))
        tls_ver = sock.version() or ""
        headers: dict[str, str] = {}
        nonce = ""
        if key is not None:
            if method == "GET" and path == "/manifest":
                # Lets the host know it may list revisions above the legacy 128 MiB limit.
                headers["X-Max-Rev-Bytes"] = str(MAX_REV_BYTES)
            nonce = secrets.token_hex(16)
            body_sha = upload[1] if upload is not None else hashlib.sha256(body).hexdigest()
            headers["X-Nonce"] = nonce
            headers["X-Body-SHA256"] = body_sha
            headers["X-Sig"] = sign_request(key, method, path, nonce, peer_fp, body_sha)
            headers["X-Peer-Name"] = urllib.parse.quote(socket.gethostname()[:64], safe="")
            if peer_id:
                headers["X-Peer-Id"] = peer_id
        send_body = body if method in ("PUT", "POST") and upload is None else None
        if upload is not None:
            headers["Content-Length"] = str(upload[0])
            if expect_continue:
                headers["Expect"] = "100-continue"
        elif send_body is not None:
            headers["Content-Length"] = str(len(send_body))
        if streaming:
            sock.settimeout(TRANSFER_IDLE_SECS)
        conn.request(method, path, body=send_body, headers=headers)
        if upload is not None:
            length, _digest, source = upload
            work_timeout = TRANSFER_IDLE_SECS + max(length, MAX_ZIP_UNCOMPRESSED_BYTES) / REVISION_WORK_BYTES_PER_SEC

            def send_upload() -> None:
                try:
                    _send_revision(source, length, sock)
                except (BrokenPipeError, ConnectionResetError, ssl.SSLEOFError) as exc:
                    # An older peer can refuse the request without reading the body.
                    logging.debug("Revision upload interrupted before completion: %s", exc)
                sock.settimeout(work_timeout)

            if expect_continue:
                class UploadResponse(http.client.HTTPResponse):
                    def _read_status(self) -> tuple[str, int, str]:
                        version, status, reason = super()._read_status()  # type: ignore[misc]
                        if status == 100 and source.tell() == 0:
                            send_upload()
                        return version, status, reason

                conn.response_class = UploadResponse
            else:
                send_upload()
        if is_pairing:
            class PairResponse(http.client.HTTPResponse):
                def __init__(self, *args: Any, **kwargs: Any) -> None:
                    super().__init__(*args, **kwargs)
                    reader = _DeadlineReader(self.fp, sock, io_timeout=timeout)
                    reader.set_deadline(deadline)
                    self.fp = reader  # type: ignore[assignment]

            conn.response_class = PairResponse
        if download:
            # A GET has no body bytes to read while the peer calculates its response hash.
            sock.settimeout(TRANSFER_IDLE_SECS + MAX_REV_BYTES / REVISION_WORK_BYTES_PER_SEC)
        with conn.getresponse() as resp:
            if streaming:
                sock.settimeout(TRANSFER_IDLE_SECS)
            yield resp, tls_ver, peer_fp, nonce
    except (OSError, http.client.HTTPException) as exc:
        if streaming and (not isinstance(exc, ssl.SSLError) or isinstance(exc, ssl.SSLEOFError)):
            raise _RevisionError(_revision_io_reason(exc)) from exc
        error = LanSyncError if isinstance(exc, ssl.SSLError) else _ConnectionError
        raise error(tr("lan_sync.err.connect", host=host, port=port, detail=exc)) from exc
    finally:
        conn.close()


def _verify_response(
    resp: http.client.HTTPResponse, body_sha: str, key: bytes, nonce: str, peer_fp: str,
) -> None:
    sig = resp.getheader("X-Resp-Sig") or ""
    if not CERT_FP_RE.fullmatch(sig) or not hmac.compare_digest(
        sig, sign_response(key, nonce, peer_fp, resp.status, body_sha),
    ):
        raise LanSyncError(tr("lan_sync.err.mutual_auth"))


def _read_response(
    resp: http.client.HTTPResponse, limit: int, key: bytes | None, nonce: str, peer_fp: str,
    *, revision: bool = False,
) -> bytes:
    body = resp.read(limit + 1)
    if len(body) > limit:
        if revision:
            raise _RevisionError("transfer")
        raise LanSyncError(tr("lan_sync.err.resp_too_big"))
    if key is not None and (resp.status in (200, 201, 202, 409) or resp.getheader("X-Resp-Sig")):
        _verify_response(resp, hashlib.sha256(body).hexdigest(), key, nonce, peer_fp)
    return body


def _https_request(
    host: str,
    port: int,
    method: str,
    path: str,
    *,
    key: bytes | None = None,
    peer_id: str = "",
    expected_fp: str | None = None,
    body: bytes = b"",
    timeout: float = 15.0,
) -> tuple[int, bytes, str, str]:
    """Perform a cert-pinned TLS control request; returns (status, body, tls_version, peer_fp)."""
    with _https_response(
        host, port, method, path, key=key, peer_id=peer_id, expected_fp=expected_fp, body=body, timeout=timeout,
    ) as (resp, tls_ver, peer_fp, nonce):
        limit = MAX_MANIFEST_BYTES if path == "/manifest" else MAX_PAIR_BODY_BYTES
        data = _read_response(resp, limit, key, nonce, peer_fp)
        return resp.status, data, tls_ver, peer_fp


def _revision_http_error(
    resp: http.client.HTTPResponse, key: bytes, nonce: str, peer_fp: str, *, legacy: bool, upload: bool = False,
) -> _RevisionError:
    if resp.status in (401, 403):
        raise LanSyncError(tr("lan_sync.err.revoked"))
    if resp.getheader("X-Resp-Sig"):
        data = _read_response(resp, MAX_PAIR_BODY_BYTES, key, nonce, peer_fp, revision=True)
        reason = data.decode("ascii", "replace")
        if _REVISION_STATUS.get(reason) == resp.status:
            return _RevisionError(reason)
    if legacy and (resp.status in (413, 507) or (upload and resp.status == 400)):
        return _RevisionError("peer_limit")
    reason = {400: "invalid_zip", 404: "missing", 413: "too_large", 507: "disk_full"}.get(
        resp.status, "transfer",
    )
    return _RevisionError(reason)


def probe_peer(host: str, port: int, *, timeout: float = 5.0) -> DiscoveredPeer:
    """Query /info directly over TLS (for manual IP:port or Tailscale connections)."""
    status, body, _ver, peer_fp = _https_request(host, port, "GET", "/info", timeout=timeout)
    if status != 200:
        raise LanSyncError(tr("lan_sync.err.handshake_http", status=status))
    try:
        msg = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise LanSyncError(tr("lan_sync.err.handshake_bad")) from exc
    if not isinstance(msg, dict):
        raise LanSyncError(tr("lan_sync.err.handshake_bad"))
    if msg.get("proto") != PROTO_VERSION:
        raise LanSyncError(tr("lan_sync.err.protocol"))
    claimed_fp = str(msg.get("cert_fp") or "")
    if not hmac.compare_digest(claimed_fp, peer_fp):
        raise LanSyncError(tr("lan_sync.err.peer_fp_mismatch"))
    device_id = str(msg.get("device_id") or "")
    return DiscoveredPeer(
        host=host,
        port=port,
        device=str(msg.get("device") or host)[:64],
        salt_hex=str(msg.get("salt") or ""),
        cert_fp=peer_fp,
        device_id=device_id if PEER_ID_RE.match(device_id) else "",
    )


def _pair_with_peer(
    peer: DiscoveredPeer,
    code: str,
    self_id: str,
    confirm_sas: Callable[[str, str], bool] | None,
    timeout: float,
    trusted_path: Path | None,
) -> tuple[bytes, str, str]:
    if not re.fullmatch(r"[0-9]{6}", code):
        raise LanSyncError(tr("lan_sync.err.code_digits"))
    if not re.fullmatch(r"[a-f0-9]{32}", peer.salt_hex) or not CERT_FP_RE.fullmatch(peer.cert_fp):
        raise LanSyncError(tr("lan_sync.err.pair_meta"))
    key = derive_session_key(code, bytes.fromhex(peer.salt_hex))
    _cert, _key_file, client_fp = _ensure_device_tls(trusted_path)

    def request(
        path: str, payload: dict[str, str], host_fp: str, request_timeout: float
    ) -> tuple[int, bytes, str]:
        status, body, _tls, actual_fp = _https_request(
            peer.host, peer.port, "POST", path, key=key, expected_fp=host_fp,
            body=json.dumps(payload).encode(), timeout=request_timeout,
        )
        if status == 429:
            raise LanSyncError(tr("lan_sync.err.too_many"))
        if status == 403:
            raise LanSyncError(tr("lan_sync.err.bad_code") if path == "/pair/start" else tr("lan_sync.pair_cancelled"))
        return status, body, actual_fp

    status, body, host_fp = request(
        "/pair/start",
        {"device_id": self_id, "device": socket.gethostname()[:64] or self_id[:8], "cert_fp": client_fp},
        peer.cert_fp,
        timeout,
    )
    if status == 404:
        raise LanSyncError(tr("lan_sync.err.protocol"))
    if status == 409:
        raise LanSyncError(tr("lan_sync.err.pair_busy"))
    if status != 200:
        raise LanSyncError(tr("lan_sync.err.pair_start_http", status=status))

    try:
        msg = _pair_json(body)
        pair_id = _pair_field(msg, "pair_id", PAIR_ID_RE)
        if not pair_id:
            raise ValueError
    except (ValueError, RecursionError) as exc:
        raise LanSyncError(tr("lan_sync.err.pair_resp")) from exc

    def cancel() -> None:
        try:
            request("/pair/cancel", {"pair_id": pair_id}, host_fp, min(timeout, 2.0))
        except LanSyncError as exc:
            logging.debug("Could not send /pair/cancel for %s: %s", pair_id, exc)

    try:
        commit = _pair_field(msg, "commit", CERT_FP_RE)
        if not commit:
            raise ValueError
        nc = secrets.token_hex(32)
        status, body, _fp = request("/pair/nonce", {"pair_id": pair_id, "nc": nc}, host_fp, timeout)
        if status != 200:
            raise LanSyncError(tr("lan_sync.err.pair_nonce_http", status=status))
        nh = _pair_field(_pair_json(body), "nh", CERT_FP_RE)
        if not nh:
            raise ValueError
    except (ValueError, RecursionError) as exc:
        cancel()
        raise LanSyncError(tr("lan_sync.err.pair_resp")) from exc
    if not hmac.compare_digest(commit, _pair_commit(pair_id, nh, host_fp)):
        cancel()
        raise LanSyncError(tr("lan_sync.err.pair_commit"))

    deadline = time.monotonic() + PAIR_TIMEOUT_SECS
    sas = _pair_sas(pair_id, nh, nc, host_fp, client_fp)
    try:
        accepted = confirm_sas is not None and confirm_sas(peer.device, sas)
    except TimeoutError:
        accepted = False
    if not accepted or time.monotonic() >= deadline:
        cancel()
        raise LanSyncError(tr("lan_sync.pair_cancelled"))

    while (remaining := deadline - time.monotonic()) > 0:
        try:
            status, body, _fp = request("/pair/confirm", {"pair_id": pair_id}, host_fp, min(timeout, remaining))
        except LanSyncError as exc:
            if time.monotonic() >= deadline:
                raise LanSyncError(tr("lan_sync.pair_cancelled")) from exc
            raise
        if status == 200:
            break
        if status != 202:
            raise LanSyncError(tr("lan_sync.err.pair_confirm_http", status=status))
        time.sleep(min(PAIR_POLL_SECS, max(0.0, deadline - time.monotonic())))
    else:
        raise LanSyncError(tr("lan_sync.pair_cancelled"))

    try:
        msg = _pair_json(body)
    except (ValueError, RecursionError) as exc:
        raise LanSyncError(tr("lan_sync.err.pair_resp")) from exc
    token = _pair_field(msg, "token", CERT_FP_RE)
    peer_id = _pair_field(msg, "device_id", PEER_ID_RE)
    device = msg.get("device")
    if (
        not token or not peer_id or (peer.device_id and peer_id != peer.device_id)
        or not isinstance(device, str) or not 1 <= len(device) <= 64
    ):
        raise LanSyncError(tr("lan_sync.err.pair_creds"))
    save_trusted_peer(peer_id, device, token, trusted_path, cert_fp=host_fp)
    return bytes.fromhex(token), host_fp, peer_id


def sync_with_peer(
    peer: DiscoveredPeer,
    code: str,
    local_repo_root: Path,
    *,
    timeout: float = 20.0,
    on_peer_running: Callable[[tuple[str, ...]], None] | None = None,
    trusted_path: Path | None = None,
    confirm_sas: Callable[[str, str], bool] | None = None,
) -> LanSyncResult:
    """Exchange all missing revision ZIPs bidirectionally with *peer* into *local_repo_root*.

    A supplied *code* starts visual pairing via *confirm_sas*. An empty code uses
    the saved token. Both paths exchange revisions using token authentication.
    If supplied, on_peer_running receives the authenticated running list before any transfer.
    """
    _clean_revision_temps(local_repo_root)
    clean = normalize_code(code)
    self_id = get_self_device_id(trusted_path)
    trusted_entry = list_trusted_peers(trusted_path).get(peer.device_id) if peer.device_id else None
    if clean:
        key, pinned_fp, peer_id = _pair_with_peer(peer, clean, self_id, confirm_sas, timeout, trusted_path)
    else:
        if trusted_entry is None:
            raise LanSyncError(tr("lan_sync.err.code_digits"))
        pinned_fp = trusted_entry["cert_fp"]
        if not pinned_fp:
            raise LanSyncError(tr("lan_sync.err.no_pinned"))
        key = bytes.fromhex(trusted_entry["token"])
        peer_id = peer.device_id

    status, body, tls_ver, verified_fp = _https_request(
        peer.host, peer.port, "GET", "/manifest",
        key=key, peer_id=self_id, expected_fp=pinned_fp, timeout=timeout,
    )
    if status == 403:
        raise LanSyncError(tr("lan_sync.err.revoked"))
    if status != 200:
        raise LanSyncError(tr("lan_sync.err.manifest_http", status=status))

    try:
        raw_revs = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise LanSyncError(tr("lan_sync.err.manifest_bad")) from exc
    if not isinstance(raw_revs, dict):
        raise LanSyncError(tr("lan_sync.err.manifest_struct"))
    remote_revs: dict[str, list[str]] = {
        str(g): [str(r) for r in rlist if isinstance(r, str)]
        for g, rlist in raw_revs.items()
        if isinstance(g, str) and isinstance(rlist, list)
    }
    running = raw_revs.get("_running")
    slugs = running.get("slugs") if isinstance(running, dict) else None
    peer_running = tuple(dict.fromkeys(
        slug for slug in slugs if isinstance(slug, str) and is_safe_id(slug)
    )) if isinstance(slugs, list) else ()
    legacy_peer = not isinstance(running, dict)
    peer_names = _read_game_names(raw_revs.get("_names"))
    if on_peer_running is not None:
        on_peer_running(peer_running)

    local_repo_root.mkdir(parents=True, exist_ok=True)
    local_revs = list_repo_revisions(local_repo_root)

    pulled = 0
    pushed = 0
    quota_key = (self_id, peer_id)
    touched: set[str] = set()
    failures: dict[tuple[str, str], None] = {}

    for game, revs in remote_revs.items():
        if not is_safe_id(game):
            continue
        have = set(local_revs.get(game, []))
        for rev_id in revs:
            if not is_safe_id(rev_id) or rev_id in have:
                continue
            try:
                target = _revision_path(local_repo_root, game, rev_id)
                with _https_response(
                    peer.host, peer.port, "GET", f"/rev/{game}/{rev_id}",
                    key=key, peer_id=self_id, expected_fp=verified_fp, timeout=timeout, download=True,
                ) as (resp, _tls, fp, nonce):
                    if resp.status != 200:
                        raise _revision_http_error(resp, key, nonce, fp, legacy=legacy_peer)
                    declared_sha = resp.getheader("X-SHA256") or ""
                    _verify_response(resp, declared_sha, key, nonce, fp)
                    length = resp.length
                    if length is None or length <= 0 or resp.chunked:
                        raise _RevisionError("transfer")
                    if legacy_peer and length > LEGACY_MAX_REV_BYTES:
                        raise _RevisionError("peer_limit")
                    if length > MAX_REV_BYTES:
                        raise _RevisionError("too_large")
                    quota = _reserve_pull_bytes(quota_key, length)
                    created = False
                    try:
                        created = _receive_revision(target, length, declared_sha, resp.read1, legacy=legacy_peer)
                    finally:
                        if not created:
                            with _pull_quota_lock:
                                quota.used -= length
                    if created:
                        pulled += 1
                        touched.add(game)
                    have.add(rev_id)
            except (_RevisionError, OSError) as exc:
                reason = exc.reason if isinstance(exc, _RevisionError) else _revision_io_reason(exc)
                failures[game, reason] = None

    for game, revs in local_revs.items():
        if not is_safe_id(game):
            continue
        remote_have = set(remote_revs.get(game, []))
        for rev_id in revs:
            if not is_safe_id(rev_id) or rev_id in remote_have:
                continue
            try:
                target = _revision_path(local_repo_root, game, rev_id)
                with os.fdopen(open_regular_fd(target), "rb") as source:
                    length = os.fstat(source.fileno()).st_size
                    if not 0 < length <= MAX_REV_BYTES:
                        raise _RevisionError("too_large")
                    if legacy_peer and length > LEGACY_MAX_REV_BYTES:
                        raise _RevisionError("peer_limit")
                    _check_revision_zip(source, legacy=legacy_peer)
                    length, digest = _revision_hash(source)
                    with _https_response(
                        peer.host, peer.port, "PUT", f"/rev/{game}/{rev_id}",
                        key=key, peer_id=self_id, expected_fp=verified_fp, timeout=timeout,
                        upload=(length, digest, source), expect_continue=not legacy_peer,
                    ) as (resp, _tls, fp, nonce):
                        if resp.status not in (201, 409):
                            raise _revision_http_error(resp, key, nonce, fp, legacy=legacy_peer, upload=True)
                        _read_response(resp, MAX_PAIR_BODY_BYTES, key, nonce, fp, revision=True)
                        if resp.status == 201:
                            pushed += 1
                            touched.add(game)
            except (_RevisionError, OSError) as exc:
                reason = exc.reason if isinstance(exc, _RevisionError) else _revision_io_reason(exc)
                failures[game, reason] = None

    try:
        done: dict[str, object] = {"device": socket.gethostname()[:64], "pulled": pulled, "pushed": pushed}
        if failures and not legacy_peer:
            reported = list(islice(failures, MAX_COMPLETE_FAILURES))
            done["failures"] = reported
            done["game_names"] = _game_names(
                local_repo_root, {game: local_revs[game] for game, _ in reported if game in local_revs},
            )
        done_body = json.dumps(done).encode("utf-8")
        if len(done_body) > MAX_COMPLETE_BYTES:
            # Keep the failure codes and slugs even if the optional display names are large.
            done.pop("game_names", None)
            done_body = json.dumps(done).encode("utf-8")
        status, _body, _tls, _fp = _https_request(
            peer.host, peer.port, "POST", "/sync-complete",
            key=key, peer_id=self_id, expected_fp=verified_fp, body=done_body, timeout=5.0,
        )
    except _ConnectionError as exc:
        logging.debug("Could not send /sync-complete to %s:%s: %s", peer.host, peer.port, exc)
    else:
        if status in (401, 403):
            raise LanSyncError(tr("lan_sync.err.revoked"))

    return LanSyncResult(
        pulled=pulled,
        pushed=pushed,
        games_touched=tuple(sorted(touched)),
        peer_device=peer.device,
        tls_version=tls_ver,
        paired=True,
        failures=tuple(failures),
        peer_running=peer_running,
        peer_game_names=tuple(peer_names.items()),
    )


def prepare_lan_replica(
    targets: Sequence[SyncGameTarget], replica_root: Path,
) -> tuple[int, tuple[tuple[str, str], ...]]:
    """Publish any locally newer (PUSH) saves into *replica_root* before LAN exchange.

    Never pulls, never overwrites local saves, and never auto-resolves conflicts.
    Returns the number of game revisions published and any per-game failures.
    """
    from . import save_sync

    replica_root.mkdir(parents=True, exist_ok=True)
    save_sync_repo.open_sync_root(replica_root, initialize=True)
    if not targets:
        return 0, ()
    by_name = {t.game_name: t for t in targets}
    plan = save_sync.plan_sync_all(targets, replica_root)
    published = 0
    failures: list[tuple[str, str]] = []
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
            reason = _revision_io_reason(exc) if isinstance(exc, OSError) else "prepare"
            failures.append((item.slug, "prepare" if reason == "transfer" else reason))
    return published, tuple(failures)
