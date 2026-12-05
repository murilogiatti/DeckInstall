"""Safe in-place AppImage self-updating for DeckInstall."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from . import __version__
from .fsutil import clean_child_env, file_lock
from .i18n import tr

GITHUB_REPO = "murilogiatti/DeckInstall"
GITHUB_RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
GITHUB_RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases"
GITHUB_RELEASE_DOWNLOAD_PREFIX = f"https://github.com/{GITHUB_REPO}/releases/download/"

RELEASE_SIGNING_PUBLIC_KEY = (
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAICzxaLnAqYnH2TJe2bgkF3G5f4dcXa/Vv1W4XvGGmIrF deckinstall-release"
)
MANIFEST_REQUIRED_SINCE = (0, 48, 0)
_SIGNER_IDENTITY = "release"
_SIGNER_NAMESPACE = "deckinstall-release"
_VERIFY_TIMEOUT_SECONDS = 15

_CHUNK_SIZE = 65536
_MAX_CHECKSUM_BYTES = 512 * 1024
_MAX_RELEASE_MANIFEST_BYTES = 512 * 1024
_MAX_SIGNATURE_BYTES = 64 * 1024
_MAX_APPIMAGE_BYTES = 512 * 1024 * 1024  # 512 MiB hard cap on downloaded AppImage stream
_ALLOWED_URL_HOSTS = frozenset(
    {
        "api.github.com",
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "github-releases.githubusercontent.com",
    }
)
_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_RELEASE_VERSION_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")


def _validate_github_url(url: str) -> str:
    """Validate that url uses HTTPS and points to an allowlisted GitHub/CDN host."""
    cleaned = url.strip()
    parsed = urllib.parse.urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    if parsed.scheme.lower() != "https" or host not in _ALLOWED_URL_HOSTS:
        raise ValueError(f"Disallowed update URL (must be HTTPS on GitHub): {url!r}")
    return cleaned


def _validate_release_asset_url(url: str) -> str:
    """Validate that an asset download URL points to this repository's GitHub releases."""
    cleaned = _validate_github_url(url)
    parsed = urllib.parse.urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    if (
        host != "github.com"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port is not None
        or not cleaned.startswith(GITHUB_RELEASE_DOWNLOAD_PREFIX)
        or ".." in parsed.path.split("/")
    ):
        raise ValueError(f"Disallowed asset download URL (must belong to {GITHUB_REPO}): {url!r}")
    return cleaned


def _request_github_with_validated_redirects(
    url: str,
    *,
    headers: dict[str, str],
    timeout: float,
    stream: bool = False,
    max_redirects: int = 5,
) -> requests.Response:
    """GET with every redirect hop checked against _ALLOWED_URL_HOSTS (the runtime downloader's rules)."""
    from .runtime_manager import _request_with_validated_redirects

    return _request_with_validated_redirects(
        _validate_github_url(url), allowed_hosts=_ALLOWED_URL_HOSTS, headers=headers,
        timeout=timeout, stream=stream, max_redirects=max_redirects, label="GitHub",
    )


@dataclass(frozen=True)
class AppUpdateInfo:
    """Metadata and eligibility details for an AppImage self-update."""

    current_version: str
    latest_version: str
    has_update: bool
    download_url: str
    asset_name: str
    expected_sha256: str
    release_notes: str
    html_url: str
    is_appimage: bool
    appimage_path: Path | None
    can_self_update: bool
    cannot_update_reason: str
    release_manifest: tuple[bytes, bytes] | None = None


def parse_semver(version_str: str) -> tuple[int, ...]:
    """Parse a version string into a tuple of integers for comparison."""
    cleaned = version_str.strip().lstrip("vV")
    core = cleaned.split("-", 1)[0].split("+", 1)[0]
    return tuple(int(part) for part in re.findall(r"\d+", core))


def get_running_appimage() -> Path | None:
    """Return the path to the currently running AppImage, or None."""
    val = os.environ.get("APPIMAGE", "").strip()
    appdir_val = os.environ.get("APPDIR", "").strip()
    if not val or not appdir_val:
        return None
    path = Path(val)
    appdir = Path(appdir_val)
    if not path.is_absolute() or not appdir.is_absolute() or path.is_symlink() or not path.is_file():
        return None
    try:
        mounted = appdir.resolve(strict=True)
        if not (mounted / "AppRun").is_file():
            return None
        entrypoints = (Path(sys.executable).resolve(), Path(__file__).resolve())
        if not any(entry.is_relative_to(mounted) for entry in entrypoints):
            return None
        if path.resolve().is_relative_to(mounted):
            return None
    except (OSError, RuntimeError):
        return None
    return path


def can_replace_appimage(appimage_path: Path | None) -> tuple[bool, str]:
    """Check whether the running AppImage file and its parent directory are writable."""
    if appimage_path is None:
        return False, "not_appimage"
    if not os.access(appimage_path, os.W_OK) or not os.access(appimage_path.parent, os.W_OK):
        return False, "not_writable"
    return True, ""


def _normalize_arch(machine: str | None = None) -> str:
    """Normalize a machine architecture string (e.g. amd64 -> x86_64, arm64 -> aarch64)."""
    raw = (machine if machine is not None else platform.machine()).strip().lower()
    if raw in ("x86_64", "amd64"):
        return "x86_64"
    if raw in ("aarch64", "arm64"):
        return "aarch64"
    return raw


def _select_appimage_asset(assets: list[dict], arch: str) -> dict | None:
    """Pick the architecture-matching AppImage asset, or None if unavailable."""
    normalized_arch = _normalize_arch(arch)
    arch_prefix = "DeckInstall-"
    arch_suffix = f"-{normalized_arch}.AppImage"

    for asset in assets:
        name = str(asset.get("name") or "")
        if name.startswith(arch_prefix) and name.endswith(arch_suffix):
            return asset

    for asset in assets:
        name = str(asset.get("name") or "")
        if name.endswith(arch_suffix):
            return asset

    return None


def _extract_sha256(asset: dict) -> str:
    """Extract a normalized SHA-256 hex digest from a GitHub release asset."""
    digest = str(asset.get("digest") or "").strip()
    if digest.lower().startswith("sha256:"):
        digest = digest.split(":", 1)[1].strip()
    if not digest:
        return ""
    if not _SHA256_HEX_RE.match(digest):
        raise ValueError(f"Invalid SHA-256 digest format: {digest!r}")
    return digest.lower()


def _download_small_asset(
    assets: list[dict],
    asset_name: str,
    headers: dict[str, str],
    timeout: float,
    max_bytes: int,
) -> bytes | None:
    """Download a small release metadata asset within max_bytes."""
    url = next((str(a.get("browser_download_url") or "") for a in assets if a.get("name") == asset_name), "")
    if not url:
        return None
    data = bytearray()
    try:
        url = _validate_release_asset_url(url)
        with _request_github_with_validated_redirects(url, headers=headers, timeout=timeout, stream=True) as response:
            response.raise_for_status()
            for chunk in response.iter_content(chunk_size=_CHUNK_SIZE):
                if len(data) + len(chunk) > max_bytes:
                    return None
                data.extend(chunk)
        return bytes(data)
    except (requests.RequestException, OSError, ValueError, RuntimeError):
        return None


def _write_private_file(path: Path, data: bytes) -> None:
    """Create or overwrite a file with 0600 permissions."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


def _verify_release_signature(payload: bytes, sig_bytes: bytes) -> str:
    """Verify signed release metadata using ssh-keygen -Y verify.

    Returns "" on success, or a cannot_update_reason ("no_verifier" or "bad_signature").
    """
    ssh_keygen = shutil.which("ssh-keygen")
    if not ssh_keygen:
        return "no_verifier"

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        allowed_path = tmp_path / "allowed_signers"
        sig_path = tmp_path / "release.sig"
        _write_private_file(
            allowed_path,
            f"{_SIGNER_IDENTITY} {RELEASE_SIGNING_PUBLIC_KEY}\n".encode(),
        )
        _write_private_file(sig_path, sig_bytes)
        try:
            proc = subprocess.run(
                [
                    ssh_keygen,
                    "-Y",
                    "verify",
                    "-f",
                    str(allowed_path),
                    "-I",
                    _SIGNER_IDENTITY,
                    "-n",
                    _SIGNER_NAMESPACE,
                    "-s",
                    str(sig_path),
                ],
                input=payload,
                capture_output=True,
                timeout=_VERIFY_TIMEOUT_SECONDS,
                check=False,
                env=clean_child_env(),
            )
        except FileNotFoundError:
            return "no_verifier"
        except (subprocess.TimeoutExpired, OSError):
            return "bad_signature"
    return "" if proc.returncode == 0 else "bad_signature"


def _parse_sha256sums(sums_bytes: bytes, name: str) -> str:
    """Extract the unique SHA-256 hex digest for name from verified SHA256SUMS bytes."""
    try:
        text = sums_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return ""
    matches = set()
    for line in text.splitlines():
        fields = line.split(maxsplit=1)
        if len(fields) == 2 and fields[1].removeprefix("*") == name and _SHA256_HEX_RE.fullmatch(fields[0]):
            matches.add(fields[0].lower())
    return next(iter(matches)) if len(matches) == 1 else ""


def _resolve_signed_checksum(
    assets: list[dict], name: str, headers: dict[str, str], timeout: float,
) -> tuple[str, str]:
    """Fetch and verify SHA256SUMS + SHA256SUMS.sig, returning (sha256, cannot_update_reason)."""
    sums_bytes = _download_small_asset(assets, "SHA256SUMS", headers, timeout, _MAX_CHECKSUM_BYTES)
    if sums_bytes is None:
        return "", "no_checksum"
    sig_bytes = _download_small_asset(assets, "SHA256SUMS.sig", headers, timeout, _MAX_SIGNATURE_BYTES)
    if sig_bytes is None:
        return "", "no_signature"
    verify_err = _verify_release_signature(sums_bytes, sig_bytes)
    if verify_err:
        return "", verify_err
    sha256 = _parse_sha256sums(sums_bytes, name)
    if not sha256:
        return "", "no_checksum"
    return sha256, ""


def _verify_release_manifest(info: AppUpdateInfo, payload: bytes, signature: bytes, actual_sha256: str) -> None:
    verify_err = _verify_release_signature(payload, signature)
    if verify_err == "no_verifier":
        raise RuntimeError(tr("updates.reason_no_verifier"))
    if verify_err:
        raise RuntimeError(tr("updates.reason_bad_signature"))
    try:
        manifest = json.loads(payload)
    except (ValueError, RecursionError) as exc:
        raise RuntimeError(tr("updates.invalid_release_manifest")) from exc
    if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), list):
        raise RuntimeError(tr("updates.invalid_release_manifest"))
    version = manifest.get("version")
    if (
        not isinstance(version, str)
        or not _RELEASE_VERSION_RE.fullmatch(version)
        or version != info.latest_version
        or parse_semver(version) <= parse_semver(__version__)
    ):
        raise RuntimeError(tr("updates.release_version_mismatch"))

    entries = [entry for entry in manifest["files"] if isinstance(entry, dict) and entry.get("name") == info.asset_name]
    if len(entries) != 1:
        raise RuntimeError(tr("updates.invalid_release_manifest"))
    entry = entries[0]
    if entry.get("arch") != _normalize_arch():
        raise RuntimeError(tr("updates.release_arch_mismatch"))
    digest = entry.get("sha256")
    if (
        not isinstance(digest, str)
        or digest.lower() != actual_sha256
        or (info.expected_sha256 and info.expected_sha256.lower() != actual_sha256)
    ):
        raise RuntimeError(tr("updates.release_hash_mismatch"))


def check_app_update(
    timeout: float = 10.0, fetch_json: Callable[[str], Any] | None = None,
) -> AppUpdateInfo:
    """Query GitHub Releases for a newer DeckInstall AppImage release.

    fetch_json(url): optional fetcher for the release JSON (the Updates card passes the runtime
    one, which sends the cached ETag and falls back to the cached answer when offline/limited).
    """
    current_version = __version__
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"DeckInstall/{current_version}",
    }
    api_url = _validate_github_url(GITHUB_RELEASES_API)
    if fetch_json is not None:
        data = fetch_json(api_url)
        if not isinstance(data, dict):
            raise RuntimeError("Unexpected GitHub release response for DeckInstall.")
    else:
        response = _request_github_with_validated_redirects(api_url, headers=headers, timeout=timeout)
        try:
            response.raise_for_status()
            data = response.json()
        finally:
            if hasattr(response, "close"):
                response.close()

    tag_name = str(data.get("tag_name") or "")
    latest_version = tag_name.removeprefix("v")
    current_semver = parse_semver(current_version)
    has_update = bool(_RELEASE_VERSION_RE.fullmatch(latest_version)) and parse_semver(latest_version) > current_semver

    assets = data.get("assets") or []
    asset = _select_appimage_asset(assets, _normalize_arch())
    download_url = str(asset.get("browser_download_url") or "") if asset else ""
    if has_update and download_url:
        download_url = _validate_release_asset_url(download_url)
    asset_name = str(asset.get("name") or "") if asset else ""
    expected_sha256 = ""
    release_manifest = None

    release_notes = str(data.get("body") or "")
    raw_html_url = str(data.get("html_url") or GITHUB_RELEASES_URL)
    try:
        html_url = _validate_github_url(raw_html_url)
    except ValueError:
        html_url = GITHUB_RELEASES_URL

    appimage_path = get_running_appimage()
    is_appimage = appimage_path is not None
    can_replace, reason = can_replace_appimage(appimage_path)

    if not can_replace:
        can_self_update = False
        cannot_update_reason = reason
    elif has_update and not download_url:
        can_self_update = False
        cannot_update_reason = "no_asset"
    elif has_update and (
        current_semver >= MANIFEST_REQUIRED_SINCE
        or any(a.get("name") in ("release.json", "release.json.sig") for a in assets)
    ):
        payload = _download_small_asset(assets, "release.json", headers, timeout, _MAX_RELEASE_MANIFEST_BYTES)
        signature = _download_small_asset(assets, "release.json.sig", headers, timeout, _MAX_SIGNATURE_BYTES)
        cannot_update_reason = "no_release_manifest"
        if payload and signature and asset is not None:
            try:
                expected_sha256 = _extract_sha256(asset)
            except ValueError:
                cannot_update_reason = "bad_signature"
            else:
                release_manifest = (payload, signature)
                cannot_update_reason = ""
        can_self_update = release_manifest is not None
    elif has_update:
        expected_sha256, cannot_update_reason = _resolve_signed_checksum(assets, asset_name, headers, timeout)
        if expected_sha256 and asset is not None:
            try:
                api_digest = _extract_sha256(asset)
            except ValueError:
                expected_sha256 = ""
                cannot_update_reason = "bad_signature"
            else:
                if api_digest and api_digest != expected_sha256:
                    expected_sha256 = ""
                    cannot_update_reason = "bad_signature"
        can_self_update = bool(expected_sha256) and not cannot_update_reason
    else:
        can_self_update = False
        cannot_update_reason = ""

    return AppUpdateInfo(
        current_version=current_version,
        latest_version=latest_version,
        has_update=has_update,
        download_url=download_url,
        asset_name=asset_name,
        expected_sha256=expected_sha256,
        release_notes=release_notes,
        html_url=html_url,
        is_appimage=is_appimage,
        appimage_path=appimage_path,
        can_self_update=can_self_update,
        cannot_update_reason=cannot_update_reason,
        release_manifest=release_manifest,
    )


class AppUpdateCancelledError(InterruptedError):
    """Raised when the user cancels an AppImage update download."""


def download_and_replace_appimage(
    info: AppUpdateInfo,
    progress_cb: Callable[[int], None] | None = None,
    cancel_cb: Callable[[], bool] | None = None,
) -> Path:
    """Download the new AppImage, verify its SHA-256, and atomically replace the current one."""
    if not info.can_self_update or not info.download_url or info.appimage_path is None:
        raise ValueError("Self-update is not available for the provided AppUpdateInfo.")
    if info.release_manifest is None:
        if parse_semver(__version__) >= MANIFEST_REQUIRED_SINCE:
            raise RuntimeError(tr("updates.reason_no_release_manifest"))
        if not info.expected_sha256:
            raise RuntimeError("Missing expected SHA-256 digest")
    if info.expected_sha256 and not _SHA256_HEX_RE.match(info.expected_sha256):
        raise RuntimeError("Invalid expected SHA-256 digest")
    download_url = _validate_release_asset_url(info.download_url)

    target_path = info.appimage_path
    if target_path != get_running_appimage():
        raise RuntimeError("The update target is not the running DeckInstall AppImage")
    with file_lock(target_path.with_name(f".{target_path.name}.update.lock")):
        return _replace_appimage(info, target_path, download_url, progress_cb, cancel_cb)


def _replace_appimage(
    info: AppUpdateInfo,
    target_path: Path,
    download_url: str,
    progress_cb: Callable[[int], None] | None,
    cancel_cb: Callable[[], bool] | None = None,
) -> Path:
    original = target_path.lstat()
    tmp_path: Path | None = None

    try:
        if cancel_cb is not None and cancel_cb():
            raise AppUpdateCancelledError("Download cancelled")
        headers = {"User-Agent": f"DeckInstall/{info.current_version}"}
        with _request_github_with_validated_redirects(
            download_url, headers=headers, stream=True, timeout=60.0
        ) as resp:
            resp.raise_for_status()
            length = (resp.headers.get("Content-Length") or "").strip()
            total_size = int(length) if length.isascii() and length.isdecimal() and len(length) <= 20 else 0
            downloaded = 0
            last_percent = -1
            hasher = hashlib.sha256()

            with tempfile.NamedTemporaryFile(
                dir=target_path.parent,
                prefix=".deckinstall-update-",
                suffix=".AppImage.tmp",
                delete=False,
            ) as tmp_file:
                tmp_path = Path(tmp_file.name)
                for chunk in resp.iter_content(chunk_size=_CHUNK_SIZE):
                    if cancel_cb is not None and cancel_cb():
                        raise AppUpdateCancelledError("Download cancelled")
                    if not chunk:
                        continue
                    downloaded += len(chunk)
                    if downloaded > _MAX_APPIMAGE_BYTES:
                        raise RuntimeError(f"AppImage download exceeds {_MAX_APPIMAGE_BYTES} bytes limit")
                    tmp_file.write(chunk)
                    hasher.update(chunk)
                    if progress_cb is not None and total_size > 0:
                        percent = min(100, int(downloaded * 100 / total_size))
                        if percent != last_percent:
                            last_percent = percent
                            progress_cb(percent)

                tmp_file.flush()
                os.fsync(tmp_file.fileno())

        if cancel_cb is not None and cancel_cb():
            raise AppUpdateCancelledError("Download cancelled")

        if progress_cb is not None and last_percent < 100:
            progress_cb(100)

        actual_sha256 = hasher.hexdigest()
        if info.release_manifest is None and actual_sha256 != info.expected_sha256.lower():
            raise RuntimeError("SHA256 mismatch")

        if info.release_manifest is not None:
            _verify_release_manifest(info, *info.release_manifest, actual_sha256)

        current = target_path.lstat()
        if (
            not stat.S_ISREG(current.st_mode)
            or (current.st_dev, current.st_ino, current.st_ctime_ns)
            != (original.st_dev, original.st_ino, original.st_ctime_ns)
        ):
            raise RuntimeError("The AppImage changed during the download")
        new_mode = (original.st_mode & 0o777) | stat.S_IXUSR
        os.chmod(tmp_path, new_mode)

        os.replace(tmp_path, target_path)
        return target_path
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


def build_clean_relaunch_env() -> dict[str, str]:
    """Build an environment dict stripped of the current AppImage's mount paths."""
    return clean_child_env()


def relaunch_appimage(appimage_path: Path) -> None:
    """Spawn the updated AppImage in a new session with a clean environment."""
    subprocess.Popen(
        [str(appimage_path), *sys.argv[1:]],
        start_new_session=True,
        env=build_clean_relaunch_env(),
    )
