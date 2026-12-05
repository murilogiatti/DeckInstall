from __future__ import annotations

import errno
import hashlib
import os
import shutil
import stat
import subprocess
from pathlib import Path
from unittest import mock

import pytest

from deckinstall import fsutil, library, standalone  # noqa: E402
from deckinstall.fsutil import desktop_exec_quote, desktop_exec_tokens  # noqa: E402
from deckinstall.steam_paths import read_library_paths, resolve_proton_dir  # noqa: E402


def test_atomic_write_replaces_without_leftovers(tmp_path: Path) -> None:
    target = tmp_path / "sub" / "f.txt"
    fsutil.atomic_write_text(target, "one")
    fsutil.atomic_write_bytes(target, b"two")
    assert target.read_bytes() == b"two"
    assert [p.name for p in target.parent.iterdir()] == ["f.txt"]


def test_atomic_copy_and_sha256(tmp_path: Path) -> None:
    src = tmp_path / "a.bin"
    src.write_bytes(b"data")
    dst = tmp_path / "out" / "b.bin"
    fsutil.atomic_copy_file(src, dst)
    assert fsutil.file_sha256(dst) == hashlib.sha256(b"data").hexdigest()


def test_is_within_strict_and_symlink(tmp_path: Path) -> None:
    parent = tmp_path / "root"
    child = parent / "x"
    child.mkdir(parents=True)
    link = parent / "link"
    link.symlink_to(child)
    assert fsutil.is_within(child, parent)
    assert fsutil.is_within(parent, parent)
    assert not fsutil.is_within(parent, parent, strict=True)
    assert not fsutil.is_within(link, parent, strict=True)
    assert not fsutil.is_within(tmp_path, parent)


def test_slug_and_sanitize() -> None:
    assert fsutil.sanitize_dir_name("A:B/C") == "A B C"
    assert fsutil.sanitize_dir_name("***") == "Game"
    assert fsutil.slugify("Half-Life 2!") == "half-life-2"


def test_remove_path_or_tree_and_merge_copy(tmp_path: Path) -> None:
    src = tmp_path / "src"
    (src / "d").mkdir(parents=True)
    (src / "d" / "f").write_text("x")
    dst = tmp_path / "dst"
    (dst / "d").mkdir(parents=True)
    fsutil.copy_or_move_dir_contents(src, dst, move=False)
    assert (dst / "d" / "f").read_text() == "x"
    fsutil.remove_path_or_tree(dst)
    assert not dst.exists()


def test_read_library_paths_and_resolve_proton(tmp_path: Path) -> None:
    steam = tmp_path / "Steam"
    lib = tmp_path / "lib2"
    (steam / "steamapps").mkdir(parents=True)
    proton = lib / "steamapps" / "common" / "Proton 9.0"
    proton.mkdir(parents=True)
    (proton / "proton").write_text("")
    (steam / "steamapps" / "libraryfolders.vdf").write_text(
        f'"libraryfolders"\n{{\n"0"\n{{\n"path" "{steam}"\n}}\n"1"\n{{\n"path" "{lib}"\n}}\n}}\n'
    )
    assert read_library_paths(steam) == [steam, lib]
    assert resolve_proton_dir("proton_9", steam) == proton
    assert resolve_proton_dir("nope_1", steam) is None


NAMES = ["100% Orange Juice", "Game $HOME `x` back\\slash", 'Quote " game', "Plain Game", "NoSpace"]


@pytest.mark.parametrize("name", NAMES)
def test_desktop_exec_roundtrip(name: str) -> None:
    script = Path(f"/h/{name}/launch.sh")
    tokens = desktop_exec_tokens(f"Exec={desktop_exec_quote(script)}"[5:])
    assert tokens == [str(script)]
    assert standalone._desktop_quote(script) == desktop_exec_quote(script)


@pytest.mark.skipif(shutil.which("desktop-file-validate") is None, reason="desktop-file-validate missing")
@pytest.mark.parametrize("name", NAMES)
def test_desktop_exec_validates(tmp_path: Path, name: str) -> None:
    df = tmp_path / "t.desktop"
    df.write_text(
        "[Desktop Entry]\nType=Application\nName=T\nExec="
        + desktop_exec_quote(Path(f"/h/{name}/launch.sh")) + "\n"
    )
    r = subprocess.run(["desktop-file-validate", str(df)], capture_output=True, text=True)
    assert r.returncode == 0 and "invalid field code" not in r.stdout + r.stderr


def test_move_dir_safely_preserves_src_if_syncfs_fails(tmp_path: Path) -> None:
    src = tmp_path / "src_game"
    dst = tmp_path / "dst_game"
    src.mkdir()
    (src / "data.bin").write_bytes(b"precious")

    def fake_rename(_s: Path, _d: Path) -> None:
        raise OSError(errno.EXDEV, "Cross-device link")

    with (
        mock.patch("os.rename", side_effect=fake_rename),
        mock.patch.object(fsutil, "sync_filesystem", side_effect=OSError(errno.EIO, "I/O error")),
    ):
        with pytest.raises(OSError, match="I/O error"):
            fsutil.move_dir_safely(src, dst)

    # Both copies survive when flush fails: zero data loss
    assert (src / "data.bin").read_bytes() == b"precious"
    assert (dst / "data.bin").read_bytes() == b"precious"


def test_atomic_write_preserves_exec_mode_and_autofs_fstype(tmp_path: Path) -> None:
    script = tmp_path / "launch.sh"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    os.chmod(script, 0o755)
    fsutil.atomic_write_text(script, "#!/bin/sh\necho ok\n")
    assert stat.S_IMODE(script.stat().st_mode) == 0o755
    assert fsutil.sanitize_dir_name("..") == "Game"

    mounts = tmp_path / "mounts"
    mounts.write_text(
        "/dev/nvme / ext4 rw 0 0\n"
        "systemd-1 /run/media/mmcblk0p1 autofs rw 0 0\n"
        "/dev/mmcblk0p1 /run/media/mmcblk0p1 exfat rw 0 0\n",
        encoding="utf-8",
    )
    table = library.read_mount_table(mounts)
    assert library.fs_type_of(Path("/run/media/mmcblk0p1/DeckInstall"), table) == "exfat"


def test_clean_child_env_strips_api_tokens() -> None:
    env = fsutil.clean_child_env(
        {
            "PATH": "/usr/bin",
            "DECKINSTALL_STEAMGRIDDB_KEY": "secret-sgdb",
            "DECKINSTALL_GITHUB_TOKEN": "ghp_secret",
            "KEEP_ME": "1",
        }
    )
    assert "DECKINSTALL_STEAMGRIDDB_KEY" not in env
    assert "DECKINSTALL_GITHUB_TOKEN" not in env
    assert env["KEEP_ME"] == "1"


def test_fsutil_chmod_readonly_rmtree_portable_copytree_and_move_rollback(tmp_path: Path) -> None:
    # 1. atomic_write_bytes / atomic_copy_file tolerate EPERM on os.chmod
    dest = tmp_path / "data.txt"
    copied = tmp_path / "copy.txt"
    with mock.patch.object(fsutil.os, "chmod", side_effect=PermissionError(errno.EPERM, "eperm")):
        fsutil.atomic_write_bytes(dest, b"hello", mode=0o755)
        fsutil.atomic_copy_file(dest, copied)
    assert dest.read_bytes() == b"hello" and copied.read_bytes() == b"hello"

    # 2. remove_path_or_tree removes 0o555 read-only directories
    ro_root = tmp_path / "ro_tree"
    ro_sub = ro_root / "sub"
    ro_sub.mkdir(parents=True)
    ro_file = ro_sub / "lock.txt"
    ro_file.write_text("x", encoding="utf-8")
    os.chmod(ro_file, 0o444)
    os.chmod(ro_sub, 0o555)
    os.chmod(ro_root, 0o555)
    fsutil.remove_path_or_tree(ro_root)
    assert not ro_root.exists()

    # 3. move_dir_safely falls back to _copytree_portable across EXDEV when symlinks raise EPERM
    src_tree = tmp_path / "src_tree"
    src_tree.mkdir()
    (src_tree / "real.txt").write_text("content", encoding="utf-8")
    (src_tree / "in_link.txt").symlink_to("real.txt")
    (src_tree / "broken.txt").symlink_to("missing.txt")
    (src_tree / "escape.txt").symlink_to(tmp_path)
    dst_tree = tmp_path / "dst_tree"

    real_symlink = fsutil.os.symlink

    def _no_symlink(target: object, link_path: object, *a: object, **kw: object) -> None:
        raise PermissionError(errno.EPERM, "exfat no symlinks")

    with (
        mock.patch.object(fsutil.os, "rename", side_effect=OSError(errno.EXDEV, "exdev")),
        mock.patch.object(fsutil.shutil, "copytree", side_effect=PermissionError(errno.EPERM, "eperm")),
        mock.patch.object(fsutil.os, "symlink", side_effect=_no_symlink),
    ):
        fsutil.move_dir_safely(src_tree, dst_tree)
    assert callable(real_symlink)
    assert (dst_tree / "in_link.txt").read_text(encoding="utf-8") == "content"
    assert not (dst_tree / "broken.txt").exists() and not (dst_tree / "escape.txt").exists()
    assert not src_tree.exists()

    # 4. copy_or_move_dir_contents(move=True) restores target if move_dir_safely fails mid-flight
    src_merge = tmp_path / "merge_src"
    dst_merge = tmp_path / "merge_dst"
    (src_merge / "dir_a").mkdir(parents=True)
    (src_merge / "dir_a" / "f.bin").write_bytes(b"123")
    dst_merge.mkdir(parents=True)
    (dst_merge / "dir_a").write_bytes(b"existing")

    with mock.patch.object(fsutil, "move_dir_safely", side_effect=OSError(errno.ENOSPC, "no space")):
        with pytest.raises(OSError):
            fsutil.copy_or_move_dir_contents(src_merge, dst_merge, move=True)
    assert (dst_merge / "dir_a").read_bytes() == b"existing"
    assert not list(dst_merge.glob("*.movebak"))

def test_move_file_closes_temp_descriptor_when_source_open_fails(tmp_path: Path, monkeypatch) -> None:
    src, dst = tmp_path / "source", tmp_path / "destination"
    src.write_bytes(b"keep")
    real_mkstemp = fsutil.tempfile.mkstemp
    descriptors: list[int] = []

    def mkstemp(*args, **kwargs):
        fd, name = real_mkstemp(*args, **kwargs)
        descriptors.append(fd)
        return fd, name

    monkeypatch.setattr(fsutil.tempfile, "mkstemp", mkstemp)
    monkeypatch.setattr(fsutil.os, "rename", mock.Mock(side_effect=OSError(errno.EXDEV, "cross-device")))
    monkeypatch.setattr(fsutil, "open", mock.Mock(side_effect=PermissionError(errno.EACCES, "denied")), raising=False)
    try:
        with pytest.raises(PermissionError):
            fsutil.move_file_safely(src, dst)
        assert len(descriptors) == 1
        with pytest.raises(OSError) as exc:
            os.fstat(descriptors[0])
        assert exc.value.errno == errno.EBADF
        assert list(tmp_path.iterdir()) == [src]
    finally:
        for fd in descriptors:
            try:
                os.close(fd)
            except OSError:
                pass


def test_folder_key_follows_the_deepest_mount_and_survives_remount(tmp_path: Path) -> None:
    from deckinstall.fsutil import folder_key

    device = tmp_path / "device"
    device.touch()
    by_uuid = tmp_path / "by-uuid"
    by_uuid.mkdir()
    (by_uuid / "1234-ABCD").symlink_to(device)
    alias = tmp_path / "disk-alias"
    alias.symlink_to(device)
    first = tmp_path / "First Disk"
    second = tmp_path / "Second"
    first_mount = str(first).replace(" ", r"\040")
    info = (
        f"1 0 1:1 / {tmp_path} rw - ext4 /dev/unknown rw\n"
        f"2 1 1:2 / {first_mount} rw - ext4 {device} rw\n"
        f"3 1 1:2 / {second} rw - ext4 {alias} rw\n"
    )
    assert folder_key(first / "games" / "A", info, by_uuid) == "uuid:1234-ABCD:games/A"
    assert folder_key(second / "games" / "A", info, by_uuid) == "uuid:1234-ABCD:games/A"
    assert folder_key(tmp_path / "other", info, by_uuid) == f"path:{tmp_path}/other"
