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

import pytest

from deckinstall import app_updater
from deckinstall.i18n import tr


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

    def test_download_and_replace_appimage_fails_closed_without_manifest(self) -> None:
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
        ("wrong_api_digest", "updates.release_hash_mismatch"),
        ("invalid_signature", "updates.reason_bad_signature"),
        ("missing_verifier", "updates.reason_no_verifier"),
        ("missing_signature", ""),
        ("missing_manifest", ""),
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
    target.chmod(0o644)
    data = b"downloaded AppImage"
    digest = hashlib.sha256(data).hexdigest()
    latest = "0.49.0"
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
    legacy = case == "legacy_release_rejected"
    if not legacy and case != "missing_manifest":
        assets["release.json"] = manifest + b"\n" if case == "invalid_signature" else manifest
    if not legacy and case != "missing_signature":
        assets["release.json.sig"] = manifest_path.with_suffix(".json.sig").read_bytes()

    base_url = f"{app_updater.GITHUB_RELEASE_DOWNLOAD_PREFIX}v{latest}/"
    request = mock.Mock(side_effect=lambda url, **_: _make_raw_response(assets[url.removeprefix(base_url)]))
    monkeypatch.setattr(app_updater, "__version__", "0.47.1" if legacy else "0.48.0")
    monkeypatch.setattr(app_updater, "RELEASE_SIGNING_PUBLIC_KEYS", (public_key,))
    monkeypatch.setattr(app_updater, "get_running_appimage", lambda: target)
    monkeypatch.setattr(app_updater.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(app_updater, "_request_github_with_validated_redirects", request)
    if case == "missing_verifier":
        monkeypatch.setattr(app_updater, "_verify_release_signature", lambda *_: "no_verifier")
    translate = mock.Mock(wraps=tr)
    monkeypatch.setattr(app_updater, "tr", translate)
    release_assets = [{"name": asset_name, "browser_download_url": base_url + asset_name} for asset_name in assets]
    if case == "wrong_api_digest":
        release_assets[0]["digest"] = "sha256:" + "0" * 64
    info = app_updater.check_app_update(fetch_json=lambda _: {"tag_name": f"v{latest}", "assets": release_assets})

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
            progress: list[int] = []
            assert app_updater.download_and_replace_appimage(info, progress_cb=progress.append) == target
            assert progress[-1] == 100
            assert stat.S_IMODE(target.stat().st_mode) & stat.S_IXUSR

    assert target.read_bytes() == (data if case == "valid" else b"installed AppImage")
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


def _sign(tmp_path: Path, payload: bytes, *, namespace: str = "deckinstall-release", extra: tuple[str, ...] = ()):
    if not shutil.which("ssh-keygen"):
        pytest.skip("ssh-keygen signs the test fixtures")
    key = tmp_path / f"key-{len(list(tmp_path.iterdir()))}"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    msg = tmp_path / "msg"
    msg.write_bytes(payload)
    subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key), "-n", namespace, *extra, str(msg)], check=True)
    sig = (tmp_path / "msg.sig").read_bytes()
    (tmp_path / "msg.sig").unlink()
    return key.with_suffix(".pub").read_text(encoding="utf-8").strip(), sig


@pytest.mark.parametrize("extra", [(), ("-O", "hashalg=sha256")])
def test_release_signature_verified_without_ssh_keygen(tmp_path, monkeypatch, extra) -> None:
    pub, sig = _sign(tmp_path, b'{"version": "9.9.9"}', extra=extra)
    monkeypatch.setattr(app_updater, "RELEASE_SIGNING_PUBLIC_KEYS", (pub,))
    monkeypatch.setenv("PATH", "")  # nothing external is run
    assert app_updater._verify_release_signature(b'{"version": "9.9.9"}', sig) == ""
    assert app_updater._verify_release_signature(b'{"version": "9.9.8"}', sig) == "bad_signature"


def test_release_signature_rejects_other_key_namespace_and_garbage(tmp_path, monkeypatch) -> None:
    payload = b"{}"
    pub, _sig = _sign(tmp_path, payload)
    _other_pub, other_key_sig = _sign(tmp_path, payload)
    _pub3, wrong_ns_sig = _sign(tmp_path, payload, namespace="other")
    monkeypatch.setattr(app_updater, "RELEASE_SIGNING_PUBLIC_KEYS", (pub,))
    assert app_updater._verify_release_signature(payload, other_key_sig) == "bad_signature"
    # A signature of the right key in another namespace: re-sign with the release key itself.
    pub_ns, ns_sig = _sign(tmp_path, payload, namespace="other")
    monkeypatch.setattr(app_updater, "RELEASE_SIGNING_PUBLIC_KEYS", (pub_ns,))
    assert app_updater._verify_release_signature(payload, ns_sig) == "bad_signature"
    for garbage in (b"", b"sig", wrong_ns_sig.replace(b"SSH SIGNATURE", b"SSH SIGNATUR"), b"\xff" * 10):
        assert app_updater._verify_release_signature(payload, garbage) == "bad_signature"


def test_release_signature_without_libcrypto_reports_no_verifier(tmp_path, monkeypatch) -> None:
    pub, sig = _sign(tmp_path, b"{}")
    monkeypatch.setattr(app_updater, "RELEASE_SIGNING_PUBLIC_KEYS", (pub,))
    monkeypatch.setattr(app_updater, "_libcrypto", lambda: None)
    assert app_updater._verify_release_signature(b"{}", sig) == "no_verifier"


def test_verifier_self_test_uses_the_loaded_openssl(monkeypatch) -> None:
    assert app_updater.verifier_self_test()
    monkeypatch.setattr(app_updater, "_libcrypto", lambda: None)
    assert not app_updater.verifier_self_test()


def test_release_signature_rejects_text_after_the_armor_and_openssl_errors(tmp_path, monkeypatch) -> None:
    pub, sig = _sign(tmp_path, b"{}")
    monkeypatch.setattr(app_updater, "RELEASE_SIGNING_PUBLIC_KEYS", (pub,))
    assert app_updater._verify_release_signature(b"{}", sig + b"extra line\n") == "bad_signature"

    def openssl_fails(*_args):
        raise OSError("internal error")

    monkeypatch.setattr(app_updater, "_ed25519_verify", openssl_fails)
    assert app_updater._verify_release_signature(b"{}", sig) == "no_verifier"


def test_libcrypto_skips_a_mapped_library_without_ed25519(monkeypatch) -> None:
    real = app_updater._libcrypto()
    assert real is not None

    class Old:  # an OpenSSL 1.0 libcrypto: no raw Ed25519 keys
        pass

    tried: list[str] = []

    def fake_cdll(name):
        tried.append(name)
        return Old() if name == "/old dir/libcrypto.so.1.0.0" else real

    maps = "7f00-7f01 r-xp 0 08:01 1 /old dir/libcrypto.so.1.0.0\n"
    monkeypatch.setattr(app_updater.ctypes, "CDLL", fake_cdll)
    monkeypatch.setattr("builtins.open", lambda *a, **k: __import__("io").StringIO(maps))
    assert app_updater._libcrypto() is real
    assert tried[0] == "/old dir/libcrypto.so.1.0.0"


def test_release_signature_accepts_any_trusted_key_during_rotation(tmp_path, monkeypatch) -> None:
    old_pub, old_sig = _sign(tmp_path, b"{}")
    new_pub, new_sig = _sign(tmp_path, b"{}")
    stranger_pub, stranger_sig = _sign(tmp_path, b"{}")
    monkeypatch.setattr(app_updater, "RELEASE_SIGNING_PUBLIC_KEYS", (old_pub, new_pub))
    assert app_updater._verify_release_signature(b"{}", old_sig) == ""
    assert app_updater._verify_release_signature(b"{}", new_sig) == ""
    assert app_updater._verify_release_signature(b"{}", stranger_sig) == "bad_signature"


def test_release_files_are_accepted_from_this_repository_under_either_name() -> None:
    """After the rename to home2play GitHub serves the same repository's releases from the new address."""
    for repo in ("murilogiatti/DeckInstall", "murilogiatti/home2play"):
        url = f"https://github.com/{repo}/releases/download/v0.52.0/home2play-0.52.0-x86_64.AppImage"
        assert app_updater._validate_release_asset_url(url) == url
    for bad in (
        "https://github.com/someone/home2play/releases/download/v0.52.0/x-x86_64.AppImage",
        "https://github.com/murilogiatti/home2play-evil/releases/download/v1/x-x86_64.AppImage",
        "https://github.com/murilogiatti/home2play/releases/download/../../other/x.AppImage",
        "http://github.com/murilogiatti/home2play/releases/download/v0.52.0/x-x86_64.AppImage",
        "https://github.com/murilogiatti/home2play/releases/download/%2e%2e/%2E%2E/other/x-x86_64.AppImage",
        "https://github.com/murilogiatti/HOME2PLAY-evil/releases/download/v1/x-x86_64.AppImage",
        "https://user@github.com/murilogiatti/home2play/releases/download/v1/x-x86_64.AppImage",
        "https://github.com:8443/murilogiatti/home2play/releases/download/v1/x-x86_64.AppImage",
        "https://github.com.evil.example/murilogiatti/home2play/releases/download/v1/x-x86_64.AppImage",
    ):
        with pytest.raises(ValueError):
            app_updater._validate_release_asset_url(bad)


def test_the_renamed_release_file_is_picked() -> None:
    assets = [{"name": "SHA256SUMS"}, {"name": "home2play-0.52.0-x86_64.AppImage"}, {"name": "release.json"}]
    assert app_updater._select_appimage_asset(assets, "x86_64") == {"name": "home2play-0.52.0-x86_64.AppImage"}
