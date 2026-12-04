"""Regression tests for File Explorer Persistent View Preferences and Remember Last Folder isolation."""

from __future__ import annotations

import os
from pathlib import Path

from nexora.settings import (
    get_explorer_last_folder,
    get_explorer_view_preferences,
    is_remember_last_folder_enabled,
    load_settings,
    save_settings,
    set_explorer_view_preferences,
)
from nexora.web.app import create_web_app
from nexora.web.bridge import NexoraBridgeApi


def test_default_view_preferences_first_launch(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    api = NexoraBridgeApi(runs_dir=runs)

    assert load_settings(runs) == {"face_recognition_enabled": True}
    res = api.get_explorer_view_preferences()
    assert res == {"ok": True, "preferences": {"file_type": "all"}}


def test_persistence_across_restart_and_module_isolation(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    cwd_before = os.getcwd()

    api1 = NexoraBridgeApi(runs_dir=runs)
    saved = api1.set_explorer_view_preferences({"file_type": "video"})
    assert saved == {"ok": True, "preferences": {"file_type": "video"}}

    api2 = NexoraBridgeApi(runs_dir=runs)
    assert api2.get_explorer_view_preferences() == {"ok": True, "preferences": {"file_type": "video"}}
    assert os.getcwd() == cwd_before
    assert api2.get_app_state()["source_dir"] == ""
    assert api2._dest_dir is None


def test_invalid_or_malformed_preferences_fallback_without_affecting_folder(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    folder = tmp_path / "photos"
    folder.mkdir()

    api = NexoraBridgeApi(runs_dir=runs)
    assert api.open_explorer_folder(str(folder))["ok"] is True

    # Invalid type in bridge call
    assert api.set_explorer_view_preferences("invalid")["ok"] is False  # type: ignore[arg-type]

    # Unsupported file_type value falls back to "all" without clearing remembered folder
    res = api.set_explorer_view_preferences({"file_type": "nonexistent_mode"})
    assert res == {"ok": True, "preferences": {"file_type": "all"}}
    assert Path(get_explorer_last_folder(runs)) == folder.resolve()

    # Corrupt settings.json in explorer_view_preferences
    save_settings(
        {
            "remember_last_folder": True,
            "explorer_last_folder": str(folder),
            "explorer_view_preferences": ["bad"],
        },
        runs_dir=runs,
    )
    assert get_explorer_view_preferences(runs) == {"file_type": "all"}
    api2 = NexoraBridgeApi(runs_dir=runs)
    assert api2.restore_explorer_folder()["restored"] is True


def test_strict_independence_from_remember_last_folder(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    dir_a.mkdir()
    dir_b.mkdir()

    api1 = NexoraBridgeApi(runs_dir=runs)
    assert api1.open_explorer_folder(str(dir_a))["ok"] is True
    assert api1.set_explorer_view_preferences({"file_type": "image"})["ok"] is True

    # Changing remembered folder does NOT modify view preferences
    assert api1.open_explorer_folder(str(dir_b))["ok"] is True
    assert get_explorer_view_preferences(runs) == {"file_type": "image"}

    # Changing view preferences does NOT modify remembered folder
    assert api1.set_explorer_view_preferences({"file_type": "other"})["ok"] is True
    assert Path(get_explorer_last_folder(runs)) == dir_b.resolve()
    assert is_remember_last_folder_enabled(runs) is True

    # Restart restores both independently
    api2 = NexoraBridgeApi(runs_dir=runs)
    assert api2.restore_explorer_folder()["restored"] is True
    assert Path(api2._explorer_dir) == dir_b.resolve()
    assert api2.get_explorer_view_preferences()["preferences"] == {"file_type": "other"}

    # Disabling Remember Last Folder clears only explorer_last_folder, preserving view preferences
    assert api2.set_remember_last_folder(False)["ok"] is True
    assert get_explorer_last_folder(runs) == ""
    assert get_explorer_view_preferences(runs) == {"file_type": "other"}

    # Resetting view preferences does NOT clear remembered folder
    assert api2.set_remember_last_folder(True)["ok"] is True
    assert api2.open_explorer_folder(str(dir_a))["ok"] is True
    set_explorer_view_preferences(None, runs_dir=runs)
    assert get_explorer_view_preferences(runs) == {"file_type": "all"}
    assert Path(get_explorer_last_folder(runs)) == dir_a.resolve()


def test_rapid_preference_changes_and_ui_wiring(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    api = NexoraBridgeApi(runs_dir=runs)
    for ft in ("all", "image", "video", "other"):
        assert api.set_explorer_view_preferences({"file_type": ft})["ok"] is True
    assert api.get_explorer_view_preferences()["preferences"] == {"file_type": "other"}

    wsgi = create_web_app(api)
    env = {
        "REQUEST_METHOD": "GET",
        "PATH_INFO": "/static/js/library.js",
        "QUERY_STRING": "",
        "SERVER_NAME": "127.0.0.1",
        "SERVER_PORT": "80",
        "wsgi.url_scheme": "http",
        "wsgi.input": None,
        "wsgi.errors": None,
        "wsgi.multithread": False,
        "wsgi.multiprocess": False,
        "wsgi.run_once": False,
    }
    library_js = b"".join(wsgi(env, lambda *_a: None)).decode("utf-8")
    assert "get_explorer_view_preferences" in library_js
    assert "set_explorer_view_preferences" in library_js
    assert "viewPrefsSeq" in library_js
    assert "isValidFileType" in library_js
