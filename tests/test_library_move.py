"""The internal library moves from ~/DeckInstall to ~/home2play once, by renames on one disk."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from home2play import library


class _Settings:
    def __init__(self, values: dict[str, object]) -> None:
        self.values = dict(values)

    def value(self, key: str, default: object = None) -> object:
        return self.values.get(key, default)

    def setValue(self, key: str, value: object) -> None:  # noqa: N802
        self.values[key] = value


def _old_library(home: Path) -> Path:
    legacy = home / "DeckInstall"
    (legacy / "Games" / "Cool Game").mkdir(parents=True)
    (legacy / "Games" / "Cool Game" / "game.exe").write_bytes(b"MZ")
    (legacy / "Prefixes" / "uid-1").mkdir(parents=True)
    (legacy / "Caches").mkdir()
    (legacy / "library.json").write_text(json.dumps({"schema": 1, "id": "lib-1", "games": []}))
    return legacy


@pytest.fixture
def no_proc(tmp_path: Path) -> Path:
    proc = tmp_path / "proc"
    proc.mkdir()
    return proc


@pytest.mark.parametrize("saves_first", [False, True])
def test_library_moves_and_the_old_path_still_works(tmp_path: Path, no_proc: Path, saves_first: bool) -> None:
    home = tmp_path / "home"
    legacy = _old_library(home)
    current = home / "home2play"
    if saves_first:  # the saves folder moved there earlier
        (current / "saves" / "snapshots").mkdir(parents=True)

    assert library.migrate_library_dir(home, proc=no_proc)

    assert legacy.is_symlink() and os.readlink(legacy) == "home2play"
    assert (current / "Games" / "Cool Game" / "game.exe").read_bytes() == b"MZ"
    assert (legacy / "Prefixes" / "uid-1").is_dir()  # old absolute paths resolve through the link
    assert library.read_library_file(current)["id"] == "lib-1"
    assert (current / "saves").is_dir() == saves_first
    assert not (current / ".moving-from-DeckInstall").exists()
    assert not library.migrate_library_dir(home, proc=no_proc)  # once


def test_library_stays_when_home2play_holds_other_files(tmp_path: Path, no_proc: Path) -> None:
    home = tmp_path / "home"
    legacy = _old_library(home)
    (home / "home2play" / "notes.txt").parent.mkdir(parents=True)
    (home / "home2play" / "notes.txt").write_text("mine")
    assert not library.migrate_library_dir(home, proc=no_proc)
    assert not legacy.is_symlink() and (legacy / "Games" / "Cool Game").is_dir()


def test_library_stays_on_another_disk(tmp_path: Path, no_proc: Path, monkeypatch) -> None:
    home = tmp_path / "home"
    legacy = _old_library(home)
    (home / "home2play" / "saves").mkdir(parents=True)
    real_stat = os.stat

    def fake_stat(path, *args, **kwargs):
        st = real_stat(path, *args, **kwargs)
        if Path(path) == home / "home2play":
            return os.stat_result((st.st_mode, st.st_ino, st.st_dev + 1, *tuple(st)[3:]))
        return st

    monkeypatch.setattr(os, "stat", fake_stat)
    assert not library.migrate_library_dir(home, proc=no_proc)
    assert not legacy.is_symlink() and (legacy / "library.json").is_file()


def test_library_stays_while_a_game_from_it_runs(tmp_path: Path) -> None:
    home = tmp_path / "home"
    legacy = _old_library(home)
    proc = tmp_path / "proc"
    (proc / "4242").mkdir(parents=True)
    (proc / "4242" / "cwd").symlink_to(tmp_path)
    (proc / "4242" / "environ").write_bytes(b"HOME=/x\0WINEPREFIX=" + str(legacy / "Prefixes" / "uid-1").encode() + b"\0")
    assert not library.migrate_library_dir(home, proc=proc)
    assert not legacy.is_symlink()

    (proc / "4242" / "environ").write_bytes(b"WINEPREFIX=/elsewhere\0")
    assert library.migrate_library_dir(home, proc=proc)


def test_library_stays_when_the_old_folder_is_not_a_library(tmp_path: Path, no_proc: Path) -> None:
    home = tmp_path / "home"
    (home / "DeckInstall" / "stuff").mkdir(parents=True)
    assert not library.migrate_library_dir(home, proc=no_proc)
    assert not (home / "home2play").exists()


def test_an_interrupted_move_resumes(tmp_path: Path, no_proc: Path) -> None:
    home = tmp_path / "home"
    legacy = _old_library(home)
    current = home / "home2play"
    (current / "saves").mkdir(parents=True)
    (current / ".moving-from-DeckInstall").touch()
    os.rename(legacy / "Games", current / "Games")  # stopped after the first rename

    assert library.migrate_library_dir(home, proc=no_proc)
    assert legacy.is_symlink()
    assert {p.name for p in current.iterdir()} == {"saves", "Games", "Prefixes", "Caches", "library.json"}


def test_a_move_stopped_before_the_link_gets_its_link(tmp_path: Path, no_proc: Path) -> None:
    home = tmp_path / "home"
    legacy = _old_library(home)
    current = home / "home2play"
    (legacy / ".moving-from-DeckInstall").touch()
    os.rename(legacy, current)  # stopped right after the single rename

    assert library.migrate_library_dir(home, proc=no_proc)
    assert legacy.is_symlink() and (legacy / "Games" / "Cool Game").is_dir()
    assert not (current / ".moving-from-DeckInstall").exists()


def test_moved_library_is_listed_once_and_old_paths_belong_to_it(tmp_path: Path, no_proc: Path, monkeypatch) -> None:
    home = tmp_path / "home"
    _old_library(home)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(library, "INTERNAL_ROOT", None)
    assert library.migrate_library_dir(home, proc=no_proc)

    assert library.internal_library_roots() == [home / "home2play"]
    root = library.find_library_root(home / "DeckInstall" / "Games" / "Cool Game" / "game.exe")
    assert root == home / "home2play"


def test_saved_paths_follow_the_moved_library(tmp_path: Path, no_proc: Path) -> None:
    home = tmp_path / "home"
    _old_library(home)
    old, new = str(home / "DeckInstall"), str(home / "home2play")
    other = str(tmp_path / "SD" / "home2play" / "Games" / "Other")
    settings = _Settings({
        "install/library": f"lib:{old}",
        "library/favorites": [f"standalone:{old}/Games/Cool Game", f"standalone:{other}", "steam:123"],
        "library/playtime": json.dumps({f"standalone:{old}/Games/Cool Game": [60.0, 1.0], "steam:1": [5.0, 2.0]}),
    })
    library.migrate_library_settings(settings, home)  # not moved yet: nothing changes
    assert settings.values["install/library"] == f"lib:{old}"

    assert library.migrate_library_dir(home, proc=no_proc)
    library.migrate_library_settings(settings, home)
    assert settings.values["install/library"] == f"lib:{new}"
    assert settings.values["library/favorites"] == [f"standalone:{new}/Games/Cool Game", f"standalone:{other}", "steam:123"]
    assert json.loads(str(settings.values["library/playtime"])) == {
        f"standalone:{new}/Games/Cool Game": [60.0, 1.0], "steam:1": [5.0, 2.0],
    }
