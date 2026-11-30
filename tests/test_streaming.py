import json
from pathlib import Path

import pytest

from deckinstall import streaming
from deckinstall.streaming import (
    build_sunshine_entry,
    detect_moonlight,
    export_to_sunshine,
    find_sunshine_apps_json,
    format_sunshine_snippet,
)


def _user_apps() -> dict:
    return {
        "env": {"PATH": "$(PATH):$(HOME)/.local/bin"},
        "apps": [
            {"name": "Desktop", "image-path": "desktop.png"},
            {"name": "Steam Big Picture", "detached": ["setsid steam steam://open/bigpicture"]},
        ],
    }


def test_find_sunshine_none(tmp_path: Path) -> None:
    assert find_sunshine_apps_json(tmp_path) is None


def test_find_sunshine_existing_apps_json(tmp_path: Path) -> None:
    apps = tmp_path / ".config" / "sunshine" / "apps.json"
    apps.parent.mkdir(parents=True)
    apps.write_text("{}")
    assert find_sunshine_apps_json(tmp_path) == apps


def test_find_sunshine_config_dir_without_apps(tmp_path: Path) -> None:
    cfg = tmp_path / ".var" / "app" / streaming.SUNSHINE_FLATPAK_ID / "config" / "sunshine"
    cfg.mkdir(parents=True)
    assert find_sunshine_apps_json(tmp_path) == cfg / "apps.json"


def test_detect_moonlight_binary(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(streaming.shutil, "which", lambda n: "/usr/bin/moonlight-qt" if n == "moonlight-qt" else None)
    assert detect_moonlight(tmp_path) == "moonlight-qt"


def test_detect_moonlight_user_flatpak(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(streaming.shutil, "which", lambda _n: None)
    (tmp_path / ".local" / "share" / "flatpak" / "app" / streaming.MOONLIGHT_FLATPAK_ID).mkdir(parents=True)
    assert detect_moonlight(tmp_path) == streaming.MOONLIGHT_FLATPAK_ID


def test_snippet_is_clean_json() -> None:
    text = format_sunshine_snippet(42, "Hollow Café", "/games/hc/launch.sh", "/covers/hc.png")
    assert json.loads(text) == {
        "name": "Hollow Café",
        "cmd": "/games/hc/launch.sh",
        "image-path": "/covers/hc.png",
        "deckinstall_id": "42",
    }
    assert "Café" in text  # not \u-escaped
    assert text.startswith("{\n  ")


def test_entry_without_cover_has_no_image_path() -> None:
    assert "image-path" not in build_sunshine_entry("g", "Game", "run.sh")
    with pytest.raises(ValueError):
        build_sunshine_entry("", "Game", "run.sh")


def test_export_creates_new_file(tmp_path: Path) -> None:
    apps = tmp_path / "sunshine" / "apps.json"
    count, backup = export_to_sunshine(apps, [build_sunshine_entry("a", "A", "a.sh")])
    assert (count, backup) == (1, None)
    assert json.loads(apps.read_text())["apps"][0]["deckinstall_id"] == "a"


def test_export_merge_preserves_user_apps(tmp_path: Path) -> None:
    apps = tmp_path / "apps.json"
    original = _user_apps()
    original["apps"].insert(1, build_sunshine_entry("a", "Old A", "old.sh"))
    apps.write_text(json.dumps(original))
    apps.chmod(0o600)

    count, backup = export_to_sunshine(
        apps, [build_sunshine_entry("a", "New A", "new.sh"), build_sunshine_entry("b", "B", "b.sh")]
    )

    assert count == 2
    assert backup == tmp_path / "apps.json.bak"
    assert json.loads(backup.read_text()) == original
    data = json.loads(apps.read_text())
    assert data["env"] == original["env"]
    assert [a["name"] for a in data["apps"]] == ["Desktop", "New A", "Steam Big Picture", "B"]
    assert data["apps"][0] == original["apps"][0]
    assert data["apps"][2] == original["apps"][2]
    assert apps.stat().st_mode & 0o777 == 0o600
    assert not list(tmp_path.glob(".apps.json.*.tmp"))


def test_export_is_idempotent(tmp_path: Path) -> None:
    apps = tmp_path / "apps.json"
    apps.write_text(json.dumps(_user_apps()))
    entry = build_sunshine_entry("a", "A", "a.sh")
    export_to_sunshine(apps, [entry])
    export_to_sunshine(apps, [entry])
    assert len(json.loads(apps.read_text())["apps"]) == 3


def test_export_refuses_symlink(tmp_path: Path) -> None:
    real = tmp_path / "real.json"
    real.write_text(json.dumps(_user_apps()))
    link = tmp_path / "apps.json"
    link.symlink_to(real)
    with pytest.raises(ValueError, match="symlink"):
        export_to_sunshine(link, [build_sunshine_entry("a", "A", "a.sh")])
    assert json.loads(real.read_text()) == _user_apps()
    assert not (tmp_path / "apps.json.bak").exists()


def test_export_refuses_symlinked_backup(tmp_path: Path) -> None:
    apps = tmp_path / "apps.json"
    apps.write_text(json.dumps(_user_apps()))
    victim = tmp_path / "victim"
    victim.write_text("keep")
    (tmp_path / "apps.json.bak").symlink_to(victim)
    with pytest.raises(ValueError):
        export_to_sunshine(apps, [build_sunshine_entry("a", "A", "a.sh")])
    assert victim.read_text() == "keep"


def test_export_rejects_entry_without_id(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        export_to_sunshine(tmp_path / "apps.json", [{"name": "x", "cmd": "y"}])


def test_export_rejects_bad_layout_without_writing(tmp_path: Path) -> None:
    apps = tmp_path / "apps.json"
    apps.write_text('{"apps": "nope"}')
    with pytest.raises(ValueError):
        export_to_sunshine(apps, [build_sunshine_entry("a", "A", "a.sh")])
    assert apps.read_text() == '{"apps": "nope"}'
