"""Unit tests for AppImage self-updating in deckinstall.app_updater."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock
from unittest.mock import Mock

import pytest

from deckinstall import app_updater
from deckinstall.i18n import tr


def _make_streaming_response(chunks: list[bytes], total_size: int | None = None) -> mock.MagicMock:
    """Build a mock requests.Response supporting context-manager streaming."""
    size = sum(len(c) for c in chunks) if total_size is None else total_size
    resp = mock.MagicMock()
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    resp.headers = {"Content-Length": str(size)}
    resp.iter_content.return_value = iter(chunks)
    return resp


def _generate_signing_key_and_sign(tmp_dir: Path, payload: bytes) -> tuple[str, bytes]:
    """Generate a temporary ed25519 keypair via ssh-keygen and sign payload."""
    if not shutil.which("ssh-keygen"):
        pytest.skip("ssh-keygen is required for signature verification tests")
    key_path = tmp_dir / "test_release_key"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key_path)],
        check=True,
    )
    pub_key = key_path.with_suffix(".pub").read_text(encoding="utf-8").strip()
    sums_path = tmp_dir / "SHA256SUMS"
    sums_path.write_bytes(payload)
    subprocess.run(
        ["ssh-keygen", "-q", "-Y", "sign", "-f", str(key_path), "-n", "deckinstall-release", str(sums_path)],
        check=True,
    )
    return pub_key, (tmp_dir / "SHA256SUMS.sig").read_bytes()


def _make_raw_response(payload: bytes) -> mock.MagicMock:
    resp = mock.MagicMock()
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    resp.iter_content.return_value = [payload]
    return resp


class AppUpdaterTests(unittest.TestCase):
    """Tests for semver parsing, writability, update checks, SHA-256 download, and relaunch."""

    def test_parse_semver(self) -> None:
        self.assertGreater(
            app_updater.parse_semver("v0.8.0"),
            app_updater.parse_semver("0.7.7"),
        )
        self.assertGreater(
            app_updater.parse_semver("0.7.10"),
            app_updater.parse_semver("0.7.7"),
        )
        self.assertEqual(
            app_updater.parse_semver("v0.7.7"),
            app_updater.parse_semver("0.7.7"),
        )

    def test_can_replace_appimage(self) -> None:
        self.assertEqual(app_updater.can_replace_appimage(None), (False, "not_appimage"))

        if os.geteuid() == 0:
            self.skipTest("root can write anywhere")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "DeckInstall.AppImage"
            target.write_bytes(b"appimage")
            self.assertEqual(app_updater.can_replace_appimage(target), (True, ""))
            os.chmod(tmp, 0o555)  # the update swaps the file in its folder
            try:
                self.assertEqual(app_updater.can_replace_appimage(target), (False, "not_writable"))
            finally:
                os.chmod(tmp, 0o755)

    def test_get_running_appimage_accepts_extensionless_and_rejects_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            extensionless = base / "DeckInstall"
            extensionless.write_bytes(b"appimage")
            symlink_path = base / "DeckInstallLink"
            symlink_path.symlink_to(extensionless)

            mounted = base / "appdir"
            mounted.mkdir()
            (mounted / "AppRun").touch()
            with mock.patch.dict(os.environ, {"APPIMAGE": str(extensionless), "APPDIR": str(mounted)}, clear=False):
                self.assertIsNone(app_updater.get_running_appimage())
                with mock.patch.object(sys, "executable", str(mounted / "deckinstall")):
                    self.assertEqual(app_updater.get_running_appimage(), extensionless)
                    with mock.patch.dict(os.environ, {"APPDIR": ""}):
                        self.assertIsNone(app_updater.get_running_appimage())
                    for invalid in (symlink_path, Path("DeckInstall"), base / "missing"):
                        with mock.patch.dict(os.environ, {"APPIMAGE": str(invalid)}):
                            self.assertIsNone(app_updater.get_running_appimage())


    def test_check_app_update_verifies_signed_sha256sums(self) -> None:
        valid_x64_sha = "a" * 64
        valid_arm_sha = "1" * 64
        asset_name = "DeckInstall-0.9.0-x86_64.AppImage"
        base_dl = f"https://github.com/{app_updater.GITHUB_REPO}/releases/download/v0.9.0/"
        sums_bytes = f"{valid_arm_sha}  DeckInstall-0.9.0-aarch64.AppImage\n{valid_x64_sha}  {asset_name}\n".encode()

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            pub_key, sig_bytes = _generate_signing_key_and_sign(tmp_dir, sums_bytes)
            appimage_path = tmp_dir / "DeckInstall.AppImage"
            appimage_path.write_bytes(b"current-appimage")

            release_payload = {
                "tag_name": "v0.9.0",
                "body": "Release notes for 0.9.0",
                "html_url": f"https://github.com/{app_updater.GITHUB_REPO}/releases/tag/v0.9.0",
                "assets": [
                    {
                        "name": "DeckInstall-0.9.0-aarch64.AppImage",
                        "browser_download_url": base_dl + "DeckInstall-0.9.0-aarch64.AppImage",
                    },
                    {
                        "name": asset_name,
                        "browser_download_url": base_dl + asset_name,
                        "digest": f"sha256:{valid_x64_sha}",
                    },
                    {
                        "name": "SHA256SUMS",
                        "browser_download_url": base_dl + "SHA256SUMS",
                    },
                    {
                        "name": "SHA256SUMS.sig",
                        "browser_download_url": base_dl + "SHA256SUMS.sig",
                    },
                ],
            }
            release_resp = mock.MagicMock()
            release_resp.json.return_value = release_payload

            with (
                mock.patch("deckinstall.app_updater.__version__", "0.8.0"),
                mock.patch("deckinstall.app_updater.RELEASE_SIGNING_PUBLIC_KEY", pub_key),
                mock.patch(
                    "deckinstall.app_updater._request_github_with_validated_redirects",
                    side_effect=[release_resp, _make_raw_response(sums_bytes), _make_raw_response(sig_bytes)],
                ),
                mock.patch("deckinstall.app_updater.platform.machine", return_value="x86_64"),
                mock.patch.object(app_updater, "get_running_appimage", return_value=appimage_path),
                mock.patch("deckinstall.app_updater.os.access", return_value=True),
            ):
                info = app_updater.check_app_update()

        self.assertEqual(info.current_version, "0.8.0")
        self.assertEqual(info.latest_version, "0.9.0")
        self.assertTrue(info.has_update)
        self.assertEqual(info.asset_name, asset_name)
        self.assertEqual(info.download_url, base_dl + asset_name)
        self.assertEqual(info.expected_sha256, valid_x64_sha)
        self.assertEqual(info.release_notes, "Release notes for 0.9.0")
        self.assertEqual(info.html_url, f"https://github.com/{app_updater.GITHUB_REPO}/releases/tag/v0.9.0")
        self.assertTrue(info.is_appimage)
        self.assertEqual(info.appimage_path, appimage_path)
        self.assertTrue(info.can_self_update)
        self.assertEqual(info.cannot_update_reason, "")

    def test_check_app_update_missing_sig_returns_no_signature(self) -> None:
        asset_name = "DeckInstall-0.9.0-x86_64.AppImage"
        base_dl = f"https://github.com/{app_updater.GITHUB_REPO}/releases/download/v0.9.0/"
        sums_bytes = f"{'a' * 64}  {asset_name}\n".encode()
        release_resp = mock.MagicMock()
        release_resp.json.return_value = {
            "tag_name": "v0.9.0",
            "assets": [
                {"name": asset_name, "browser_download_url": base_dl + asset_name},
                {"name": "SHA256SUMS", "browser_download_url": base_dl + "SHA256SUMS"},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            appimage_path = Path(tmp) / "DeckInstall.AppImage"
            appimage_path.write_bytes(b"current")
            with (
                mock.patch("deckinstall.app_updater.__version__", "0.8.0"),
                mock.patch(
                    "deckinstall.app_updater._request_github_with_validated_redirects",
                    side_effect=[release_resp, _make_raw_response(sums_bytes)],
                ),
                mock.patch("deckinstall.app_updater.platform.machine", return_value="x86_64"),
                mock.patch.object(app_updater, "get_running_appimage", return_value=appimage_path),
                mock.patch("deckinstall.app_updater.os.access", return_value=True),
            ):
                info = app_updater.check_app_update()

        self.assertFalse(info.can_self_update)
        self.assertEqual(info.expected_sha256, "")
        self.assertEqual(info.cannot_update_reason, "no_signature")

    def test_check_app_update_tampered_sha256sums_returns_bad_signature(self) -> None:
        asset_name = "DeckInstall-0.9.0-x86_64.AppImage"
        base_dl = f"https://github.com/{app_updater.GITHUB_REPO}/releases/download/v0.9.0/"
        orig_sums = f"{'a' * 64}  {asset_name}\n".encode()
        tampered_sums = f"{'b' * 64}  {asset_name}\n".encode()

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            pub_key, sig_bytes = _generate_signing_key_and_sign(tmp_dir, orig_sums)
            appimage_path = tmp_dir / "DeckInstall.AppImage"
            appimage_path.write_bytes(b"current")
            release_resp = mock.MagicMock()
            release_resp.json.return_value = {
                "tag_name": "v0.9.0",
                "assets": [
                    {"name": asset_name, "browser_download_url": base_dl + asset_name},
                    {"name": "SHA256SUMS", "browser_download_url": base_dl + "SHA256SUMS"},
                    {"name": "SHA256SUMS.sig", "browser_download_url": base_dl + "SHA256SUMS.sig"},
                ],
            }
            with (
                mock.patch("deckinstall.app_updater.__version__", "0.8.0"),
                mock.patch("deckinstall.app_updater.RELEASE_SIGNING_PUBLIC_KEY", pub_key),
                mock.patch(
                    "deckinstall.app_updater._request_github_with_validated_redirects",
                    side_effect=[release_resp, _make_raw_response(tampered_sums), _make_raw_response(sig_bytes)],
                ),
                mock.patch("deckinstall.app_updater.platform.machine", return_value="x86_64"),
                mock.patch.object(app_updater, "get_running_appimage", return_value=appimage_path),
                mock.patch("deckinstall.app_updater.os.access", return_value=True),
            ):
                info = app_updater.check_app_update()

        self.assertFalse(info.can_self_update)
        self.assertEqual(info.expected_sha256, "")
        self.assertEqual(info.cannot_update_reason, "bad_signature")

    def test_check_app_update_missing_ssh_keygen_returns_no_verifier(self) -> None:
        asset_name = "DeckInstall-0.9.0-x86_64.AppImage"
        base_dl = f"https://github.com/{app_updater.GITHUB_REPO}/releases/download/v0.9.0/"
        sums_bytes = f"{'a' * 64}  {asset_name}\n".encode()
        sig_bytes = b"fake-sig"
        release_resp = mock.MagicMock()
        release_resp.json.return_value = {
            "tag_name": "v0.9.0",
            "assets": [
                {"name": asset_name, "browser_download_url": base_dl + asset_name},
                {"name": "SHA256SUMS", "browser_download_url": base_dl + "SHA256SUMS"},
                {"name": "SHA256SUMS.sig", "browser_download_url": base_dl + "SHA256SUMS.sig"},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            appimage_path = Path(tmp) / "DeckInstall.AppImage"
            appimage_path.write_bytes(b"current")
            with (
                mock.patch("deckinstall.app_updater.__version__", "0.8.0"),
                mock.patch("deckinstall.app_updater.shutil.which", return_value=None),
                mock.patch(
                    "deckinstall.app_updater._request_github_with_validated_redirects",
                    side_effect=[release_resp, _make_raw_response(sums_bytes), _make_raw_response(sig_bytes)],
                ),
                mock.patch("deckinstall.app_updater.platform.machine", return_value="x86_64"),
                mock.patch.object(app_updater, "get_running_appimage", return_value=appimage_path),
                mock.patch("deckinstall.app_updater.os.access", return_value=True),
            ):
                info = app_updater.check_app_update()

            self.assertFalse(info.can_self_update)
            self.assertEqual(info.cannot_update_reason, "no_verifier")

            with (
                mock.patch("deckinstall.app_updater.__version__", "0.8.0"),
                mock.patch("deckinstall.app_updater.shutil.which", return_value="/usr/bin/ssh-keygen"),
                mock.patch("deckinstall.app_updater.subprocess.run", side_effect=FileNotFoundError),
                mock.patch(
                    "deckinstall.app_updater._request_github_with_validated_redirects",
                    side_effect=[release_resp, _make_raw_response(sums_bytes), _make_raw_response(sig_bytes)],
                ),
                mock.patch("deckinstall.app_updater.platform.machine", return_value="x86_64"),
                mock.patch.object(app_updater, "get_running_appimage", return_value=appimage_path),
                mock.patch("deckinstall.app_updater.os.access", return_value=True),
            ):
                info2 = app_updater.check_app_update()

            self.assertFalse(info2.can_self_update)
            self.assertEqual(info2.cannot_update_reason, "no_verifier")

    def test_check_app_update_rejects_asset_from_other_repo(self) -> None:
        release_resp = mock.MagicMock()
        release_resp.json.return_value = {
            "tag_name": "v0.9.0",
            "assets": [
                {
                    "name": "DeckInstall-0.9.0-x86_64.AppImage",
                    "browser_download_url": "https://github.com/attacker/DeckInstall/releases/download/v0.9.0/DeckInstall-0.9.0-x86_64.AppImage",
                },
            ],
        }
        with (
            mock.patch("deckinstall.app_updater.__version__", "0.8.0"),
            mock.patch("deckinstall.app_updater._request_github_with_validated_redirects", return_value=release_resp),
            mock.patch("deckinstall.app_updater.platform.machine", return_value="x86_64"),
        ):
            with self.assertRaises(ValueError):
                app_updater.check_app_update()

    def test_check_app_update_rejects_divergent_api_digest(self) -> None:
        signed_sha = "a" * 64
        api_sha = "b" * 64
        asset_name = "DeckInstall-0.9.0-x86_64.AppImage"
        base_dl = f"https://github.com/{app_updater.GITHUB_REPO}/releases/download/v0.9.0/"
        sums_bytes = f"{signed_sha}  {asset_name}\n".encode()

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            pub_key, sig_bytes = _generate_signing_key_and_sign(tmp_dir, sums_bytes)
            appimage_path = tmp_dir / "DeckInstall.AppImage"
            appimage_path.write_bytes(b"current")
            release_resp = mock.MagicMock()
            release_resp.json.return_value = {
                "tag_name": "v0.9.0",
                "assets": [
                    {
                        "name": asset_name,
                        "browser_download_url": base_dl + asset_name,
                        "digest": f"sha256:{api_sha}",
                    },
                    {"name": "SHA256SUMS", "browser_download_url": base_dl + "SHA256SUMS"},
                    {"name": "SHA256SUMS.sig", "browser_download_url": base_dl + "SHA256SUMS.sig"},
                ],
            }
            with (
                mock.patch("deckinstall.app_updater.__version__", "0.8.0"),
                mock.patch("deckinstall.app_updater.RELEASE_SIGNING_PUBLIC_KEY", pub_key),
                mock.patch(
                    "deckinstall.app_updater._request_github_with_validated_redirects",
                    side_effect=[release_resp, _make_raw_response(sums_bytes), _make_raw_response(sig_bytes)],
                ),
                mock.patch("deckinstall.app_updater.platform.machine", return_value="x86_64"),
                mock.patch.object(app_updater, "get_running_appimage", return_value=appimage_path),
                mock.patch("deckinstall.app_updater.os.access", return_value=True),
            ):
                info = app_updater.check_app_update()

        self.assertFalse(info.can_self_update)
        self.assertEqual(info.expected_sha256, "")
        self.assertEqual(info.cannot_update_reason, "bad_signature")

    @mock.patch.object(app_updater, "__version__", "0.47.1")
    def test_download_and_replace_appimage_sha256_verify_and_mismatch(self) -> None:
        old_bytes = b"old-appimage-bytes"
        new_chunks = [b"new-appimage-", b"payload-bytes"]
        new_bytes = b"".join(new_chunks)
        expected_sha = hashlib.sha256(new_bytes).hexdigest()

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            target = tmp_dir / "DeckInstall.AppImage"
            target.write_bytes(old_bytes)
            target.chmod(0o644)

            valid_info = app_updater.AppUpdateInfo(
                current_version="0.8.0",
                latest_version="0.9.0",
                has_update=True,
                download_url="https://github.com/murilogiatti/DeckInstall/releases/download/v0.9.0/DeckInstall-0.9.0-x86_64.AppImage",
                asset_name="DeckInstall-0.9.0-x86_64.AppImage",
                expected_sha256=expected_sha,
                release_notes="",
                html_url=app_updater.GITHUB_RELEASES_URL,
                is_appimage=True,
                appimage_path=target,
                can_self_update=True,
                cannot_update_reason="",
            )

            progress_events: list[int] = []
            valid_resp = _make_streaming_response(new_chunks)
            valid_resp.headers["Content-Length"] = "unavailable"
            with (
                mock.patch.object(app_updater, "get_running_appimage", return_value=target),
                mock.patch("deckinstall.app_updater.requests.get", return_value=valid_resp),
            ):
                result = app_updater.download_and_replace_appimage(
                    valid_info,
                    progress_cb=progress_events.append,
                )

            self.assertEqual(result, target)
            self.assertEqual(target.read_bytes(), new_bytes)
            self.assertTrue(stat.S_IMODE(target.stat().st_mode) & stat.S_IXUSR)
            self.assertEqual(progress_events[-1], 100)
            self.assertFalse(any(p.name.endswith(".tmp") for p in tmp_dir.iterdir()))

            # Mismatched SHA-256: must raise, keep existing file untouched, and clean up .tmp.
            target.write_bytes(old_bytes)
            bad_info = app_updater.AppUpdateInfo(
                current_version="0.8.0",
                latest_version="0.9.0",
                has_update=True,
                download_url="https://github.com/murilogiatti/DeckInstall/releases/download/v0.9.0/DeckInstall-0.9.0-x86_64.AppImage",
                asset_name="DeckInstall-0.9.0-x86_64.AppImage",
                expected_sha256="0" * 64,
                release_notes="",
                html_url=app_updater.GITHUB_RELEASES_URL,
                is_appimage=True,
                appimage_path=target,
                can_self_update=True,
                cannot_update_reason="",
            )
            bad_resp = _make_streaming_response(new_chunks)
            with (
                mock.patch.object(app_updater, "get_running_appimage", return_value=target),
                mock.patch("deckinstall.app_updater.requests.get", return_value=bad_resp),
            ):
                with self.assertRaisesRegex(RuntimeError, "SHA256 mismatch"):
                    app_updater.download_and_replace_appimage(bad_info)

            self.assertEqual(target.read_bytes(), old_bytes)
            self.assertFalse(any(p.name.endswith(".tmp") for p in tmp_dir.iterdir()))

    @mock.patch.object(app_updater, "__version__", "0.47.1")
    def test_download_and_replace_appimage_fails_closed_when_sha256_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "DeckInstall.AppImage"
            target.write_bytes(b"existing-appimage")
            info = app_updater.AppUpdateInfo(
                current_version="0.8.0",
                latest_version="0.9.0",
                has_update=True,
                download_url="https://github.com/murilogiatti/DeckInstall/releases/download/v0.9.0/DeckInstall-0.9.0-x86_64.AppImage",
                asset_name="DeckInstall-0.9.0-x86_64.AppImage",
                expected_sha256="",
                release_notes="",
                html_url=app_updater.GITHUB_RELEASES_URL,
                is_appimage=True,
                appimage_path=target,
                can_self_update=True,
                cannot_update_reason="",
            )
            with mock.patch("deckinstall.app_updater.requests.get") as mock_get:
                with self.assertRaises(RuntimeError):
                    app_updater.download_and_replace_appimage(info)
            mock_get.assert_not_called()
            self.assertEqual(target.read_bytes(), b"existing-appimage")

    def test_build_clean_relaunch_env_strips_appimage_vars_and_mount_paths(self) -> None:
        fake_env = {
            "APPIMAGE": "/home/deck/Applications/DeckInstall.AppImage",
            "APPDIR": "/tmp/.mount_Deck123",
            "ARGV0": "./DeckInstall.AppImage",
            "OWD": "/home/deck",
            "PATH": "/tmp/.mount_Deck123/usr/bin:/usr/bin",
            "LD_LIBRARY_PATH": "/tmp/.mount_Deck123/lib:/usr/lib",
            "HOME": "/home/deck",
        }
        with mock.patch.dict(os.environ, fake_env, clear=True):
            cleaned = app_updater.build_clean_relaunch_env()

        for key in ("APPIMAGE", "APPDIR", "ARGV0", "OWD"):
            self.assertNotIn(key, cleaned)
        self.assertEqual(cleaned["PATH"], "/usr/bin")
        self.assertEqual(cleaned["LD_LIBRARY_PATH"], "/usr/lib")
        self.assertEqual(cleaned["HOME"], "/home/deck")

    def test_relaunch_appimage_spawns_detached_process(self) -> None:
        target = Path("/home/deck/DeckInstall.AppImage")
        with (
            mock.patch.dict(os.environ, {"APPDIR": "/tmp/.mount_Deck123", "PATH": "/tmp/.mount_Deck123/usr/bin:/usr/bin"}, clear=True),
            mock.patch.object(sys, "argv", ["DeckInstall.AppImage", "--minimized"]),
            mock.patch("deckinstall.app_updater.subprocess.Popen") as mock_popen,
        ):
            app_updater.relaunch_appimage(target)

        mock_popen.assert_called_once()
        args, kwargs = mock_popen.call_args
        self.assertEqual(args[0], [str(target), "--minimized"])
        self.assertTrue(kwargs["start_new_session"])
        self.assertNotIn("APPDIR", kwargs["env"])
        self.assertEqual(kwargs["env"]["PATH"], "/usr/bin")


@pytest.mark.parametrize("valid", [True, False])
def test_appimage_resolves_checksum_only_for_selected_release_asset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, valid: bool,
) -> None:
    target = tmp_path / "DeckInstall.AppImage"
    target.touch()
    monkeypatch.setattr(app_updater, "__version__", "0.47.1")
    monkeypatch.setattr(app_updater, "get_running_appimage", lambda: target)
    monkeypatch.setattr(app_updater, "_normalize_arch", lambda *_: "x86_64")
    monkeypatch.setattr(app_updater, "_verify_release_signature", lambda *_: "")
    name = "DeckInstall-99.0.0-x86_64.AppImage"
    base_url = f"https://github.com/{app_updater.GITHUB_REPO}/releases/download/99.0.0/"
    release = Mock()
    release.json.return_value = {
        "tag_name": "v99.0.0",
        "assets": [{"name": n, "browser_download_url": base_url + n} for n in (name, "SHA256SUMS", "SHA256SUMS.sig")],
    }
    checksum = Mock()
    session = Mock()
    session.__enter__ = Mock(return_value=checksum)
    session.__exit__ = Mock(return_value=False)
    checksum.iter_content.return_value = [
        f"{'a' * 64}  unrelated.AppImage\n{'b' * 64}  {name if valid else name + '.old'}\n".encode()
    ]
    sig = Mock()
    sig_session = Mock()
    sig_session.__enter__ = Mock(return_value=sig)
    sig_session.__exit__ = Mock(return_value=False)
    sig.iter_content.return_value = [b"sig"]
    monkeypatch.setattr(
        app_updater, "_request_github_with_validated_redirects", Mock(side_effect=[release, session, sig_session])
    )
    info = app_updater.check_app_update()
    assert info.can_self_update == valid
    assert info.expected_sha256 == ("b" * 64 if valid else "")
    assert info.cannot_update_reason == ("" if valid else "no_checksum")


@pytest.mark.parametrize(
    ("tag", "has_update"),
    [
        ("v0.49.0", True), ("0.49.0", True), ("v0.49.0-rc1", False),
        ("v0.49.0+x", False), ("vv0.49.0", False), ("V0.49.0", False),
        (" v0.49.0", False), ("v0.49.0\n", False), ("0.49", False), ("0.49.0.1", False),
    ],
)
def test_update_check_requires_a_three_part_release_tag(
    monkeypatch: pytest.MonkeyPatch, tag: str, has_update: bool,
) -> None:
    monkeypatch.setattr(app_updater, "__version__", "0.48.0")
    assert app_updater.check_app_update(fetch_json=lambda _: {"tag_name": tag}).has_update is has_update


@pytest.mark.parametrize(
    ("case", "error_key"),
    [
        ("valid", ""),
        ("retagged_older_version", "updates.release_version_mismatch"),
        ("installed_is_newer", "updates.release_version_mismatch"),
        ("wrong_architecture", "updates.release_arch_mismatch"),
        ("wrong_hash", "updates.release_hash_mismatch"),
        ("invalid_signature", "updates.reason_bad_signature"),
        ("missing_signature", ""),
        ("missing_manifest", ""),
        ("legacy_release", ""),
        ("legacy_release_rejected", ""),
        ("manifest_prerelease", "updates.release_version_mismatch"),
        ("manifest_build", "updates.release_version_mismatch"),
        ("manifest_with_v", "updates.release_version_mismatch"),
    ],
)
def test_signed_release_manifest_controls_appimage_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str, error_key: str,
) -> None:
    target = tmp_path / "DeckInstall.AppImage"
    target.write_bytes(b"installed AppImage")
    data = b"downloaded AppImage"
    digest = hashlib.sha256(data).hexdigest()
    latest = "0.48.0" if case == "legacy_release" else "0.49.0"
    manifest_version = {
        "retagged_older_version": "0.46.0",
        "manifest_prerelease": f"{latest}-rc1",
        "manifest_build": f"{latest}+x",
        "manifest_with_v": f"v{latest}",
    }.get(case, latest)
    name = f"DeckInstall-{latest}-x86_64.AppImage"
    sums = f"{digest}  {name}\n".encode()
    signing_dir = tmp_path / "signing"
    signing_dir.mkdir()
    public_key, signature = _generate_signing_key_and_sign(signing_dir, sums)
    manifest = json.dumps({
        "version": manifest_version,
        "files": [{
            "name": name,
            "arch": "aarch64" if case == "wrong_architecture" else "x86_64",
            "sha256": "0" * 64 if case == "wrong_hash" else digest,
        }],
    }).encode()
    manifest_path = signing_dir / "release.json"
    manifest_path.write_bytes(manifest)
    subprocess.run(
        ["ssh-keygen", "-q", "-Y", "sign", "-f", str(signing_dir / "test_release_key"),
         "-n", "deckinstall-release", str(manifest_path)],
        check=True,
    )
    assets = {name: data, "SHA256SUMS": sums, "SHA256SUMS.sig": signature}
    legacy = case in ("legacy_release", "legacy_release_rejected")
    if not legacy and case != "missing_manifest":
        assets["release.json"] = manifest + b"\n" if case == "invalid_signature" else manifest
    if not legacy and case != "missing_signature":
        assets["release.json.sig"] = manifest_path.with_suffix(".json.sig").read_bytes()

    base_url = f"{app_updater.GITHUB_RELEASE_DOWNLOAD_PREFIX}v{latest}/"
    request = mock.Mock(side_effect=lambda url, **_: _make_raw_response(assets[url.removeprefix(base_url)]))
    monkeypatch.setattr(app_updater, "__version__", "0.48.0" if case == "legacy_release_rejected" else "0.47.1")
    monkeypatch.setattr(app_updater, "RELEASE_SIGNING_PUBLIC_KEY", public_key)
    monkeypatch.setattr(app_updater, "get_running_appimage", lambda: target)
    monkeypatch.setattr(app_updater.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(app_updater, "_request_github_with_validated_redirects", request)
    translate = mock.Mock(wraps=tr)
    monkeypatch.setattr(app_updater, "tr", translate)
    info = app_updater.check_app_update(fetch_json=lambda _: {
        "tag_name": f"v{latest}",
        "assets": [{"name": asset_name, "browser_download_url": base_url + asset_name} for asset_name in assets],
    })

    if case in ("missing_signature", "missing_manifest", "legacy_release_rejected"):
        assert not info.can_self_update
        assert info.cannot_update_reason == "no_release_manifest"
        if case == "legacy_release_rejected":
            request.assert_not_called()
    else:
        assert info.can_self_update
        if case == "installed_is_newer":
            monkeypatch.setattr(app_updater, "__version__", "0.50.0")
        if case.startswith("manifest_"):
            # Bypass the independent tag filter to exercise manifest validation at replacement time.
            info = replace(info, latest_version=manifest_version)
        if error_key:
            with pytest.raises(RuntimeError) as exc_info:
                app_updater.download_and_replace_appimage(info)
            translate.assert_called_once_with(error_key)
            assert str(exc_info.value) != error_key
        else:
            if case == "legacy_release":
                with mock.patch.object(app_updater, "__version__", "0.48.0"):
                    with pytest.raises(RuntimeError) as exc_info:
                        app_updater.download_and_replace_appimage(info)
                assert str(exc_info.value) == tr("updates.reason_no_release_manifest")
            assert app_updater.download_and_replace_appimage(info) == target

    assert target.read_bytes() == (data if case in ("valid", "legacy_release") else b"installed AppImage")
    assert not list(tmp_path.glob("*.AppImage.tmp"))


class TestAppUpdaterRegressions(unittest.TestCase):
    def test_redirect_validation_blocks_non_github_host(self) -> None:
        from deckinstall import app_updater, runtime_manager

        redir_resp = mock.Mock()
        redir_resp.status_code = 302
        redir_resp.is_redirect = True
        redir_resp.headers = {"Location": "https://evil.example.com/payload.AppImage"}

        with mock.patch("deckinstall.app_updater.requests.get", return_value=redir_resp):
            with self.assertRaises(ValueError):
                app_updater._request_github_with_validated_redirects(
                    "https://github.com/owner/repo/releases/download/v1/app.AppImage",
                    headers={},
                    timeout=5,
                )

        with mock.patch("deckinstall.runtime_manager.requests.get", return_value=redir_resp):
            with self.assertRaises(ValueError):
                runtime_manager._request_github_with_validated_redirects(
                    "https://github.com/owner/repo/releases/latest",
                    headers={},
                    timeout=5,
                )


if __name__ == "__main__":
    unittest.main()
