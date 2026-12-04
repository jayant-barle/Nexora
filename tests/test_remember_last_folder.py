"""Regression tests for File Explorer-scoped Remember Last Folder."""

from __future__ import annotations

import os
from pathlib import Path
import pytest

from nexora.settings import (
    get_explorer_last_folder,
    is_face_recognition_enabled,
    is_remember_last_folder_enabled,
    load_settings,
    save_settings,
    set_face_recognition_enabled,
)
from nexora.web.app import create_web_app
from nexora.web.bridge import NexoraBridgeApi


def test_first_launch_no_remembered_folder(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    api = NexoraBridgeApi(runs_dir=runs)

    res = api.restore_explorer_folder()
    assert res["ok"] is True
    assert res["restored"] is False
    listed = api.list_source_files()
    assert listed["ok"] is True
    assert listed["has_source"] is False


def test_persistence_and_scoped_restoration_preserves_cwd_and_global_paths(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    dir_a = tmp_path / "folder_a"
    dir_a.mkdir()
    (dir_a / "sample.jpg").write_bytes(b"img")

    cwd_before = os.getcwd()
    api1 = NexoraBridgeApi(runs_dir=runs, folder_picker=lambda _role: str(dir_a))
    picked = api1.pick_explorer_folder()
    assert picked["ok"] is True
    assert picked["folder_name"] == "folder_a"
    assert api1.get_app_state()["source_dir"] == ""

    # Restart app
    api2 = NexoraBridgeApi(runs_dir=runs)
    assert api2.get_app_state()["source_dir"] == ""
    assert api2._dest_dir is None

    restored = api2.restore_explorer_folder()
    assert restored["ok"] is True
    assert restored["restored"] is True
    assert Path(restored["explorer_dir"]) == dir_a.resolve()

    # Mandatory isolation check: cwd and global source/dest remain untouched
    assert os.getcwd() == cwd_before
    assert api2.get_app_state()["source_dir"] == ""
    assert api2._dest_dir is None

    listed = api2.list_source_files()
    assert listed["has_source"] is True
    assert [f["name"] for f in listed["files"]] == ["sample.jpg"]
    assert api2.inspect_source_file(str(dir_a / "sample.jpg"))["ok"] is True


def test_switch_folders_cancelled_and_invalid_do_not_overwrite(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    dir_a.mkdir()
    dir_b.mkdir()

    api = NexoraBridgeApi(runs_dir=runs, folder_picker=lambda _role: None)
    assert api.open_explorer_folder(str(dir_a))["ok"] is True
    assert api.open_explorer_folder(str(dir_b))["ok"] is True

    # Cancelled picker and invalid path must not overwrite dir_b
    assert api.pick_explorer_folder()["cancelled"] is True
    assert api.open_explorer_folder(str(tmp_path / "missing"))["ok"] is False
    assert api.open_explorer_folder("bad\x00path")["ok"] is False
    assert Path(get_explorer_last_folder(runs)) == dir_b.resolve()


def test_deleted_or_malformed_folder_falls_back_gracefully(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    dir_a = tmp_path / "temp_dir"
    dir_a.mkdir()

    api1 = NexoraBridgeApi(runs_dir=runs)
    assert api1.open_explorer_folder(str(dir_a))["ok"] is True
    dir_a.rmdir()

    api2 = NexoraBridgeApi(runs_dir=runs)
    res = api2.restore_explorer_folder()
    assert res["ok"] is True
    assert res["restored"] is False
    assert res["fallback"] is True
    assert "unavailable" in res["notice"].lower()
    assert api2.list_source_files()["has_source"] is False

    # Malformed path in settings.json
    save_settings({"remember_last_folder": True, "explorer_last_folder": "bad\x00path"}, runs_dir=runs)
    api3 = NexoraBridgeApi(runs_dir=runs)
    assert api3.restore_explorer_folder()["restored"] is False


def test_permission_denied_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = tmp_path / "runs"
    dir_a = tmp_path / "locked"
    dir_a.mkdir()

    api1 = NexoraBridgeApi(runs_dir=runs)
    assert api1.open_explorer_folder(str(dir_a))["ok"] is True

    def deny_scandir(_p):
        raise PermissionError("access denied")

    monkeypatch.setattr(os, "scandir", deny_scandir)
    api2 = NexoraBridgeApi(runs_dir=runs)
    res = api2.restore_explorer_folder()
    assert res["ok"] is True
    assert res["restored"] is False
    assert res["fallback"] is True
    assert api2.open_explorer_folder(str(dir_a))["ok"] is False


def test_disabled_setting_clears_only_explorer_folder(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    dir_a = tmp_path / "a"
    dir_a.mkdir()

    set_face_recognition_enabled(False, runs_dir=runs)
    api = NexoraBridgeApi(runs_dir=runs)
    assert api.open_explorer_folder(str(dir_a))["ok"] is True
    assert Path(get_explorer_last_folder(runs)) == dir_a.resolve()

    res = api.set_remember_last_folder(False)
    assert res == {"ok": True, "remember_last_folder": False, "remembered_folder": ""}
    assert is_remember_last_folder_enabled(runs) is False
    assert is_face_recognition_enabled(runs) is False
    assert load_settings(runs)["explorer_last_folder"] == ""

    api_restarted = NexoraBridgeApi(runs_dir=runs)
    assert api_restarted.restore_explorer_folder()["restored"] is False

    # Re-enable and verify persistence works again
    assert api_restarted.set_remember_last_folder(True)["remember_last_folder"] is True
    assert api_restarted.open_explorer_folder(str(dir_a))["ok"] is True
    assert Path(get_explorer_last_folder(runs)) == dir_a.resolve()


def test_remember_last_folder_ui_wiring(tmp_path: Path) -> None:
    api = NexoraBridgeApi(runs_dir=tmp_path / "runs")
    wsgi = create_web_app(api)

    def _get(path: str) -> str:
        env = {
            "REQUEST_METHOD": "GET",
            "PATH_INFO": path,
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
        return b"".join(wsgi(env, lambda *_a: None)).decode("utf-8")

    html = _get("/")
    router_js = _get("/static/js/router.js")
    library_js = _get("/static/js/library.js")

    assert 'id="setting-remember-folder"' in html
    assert "set_remember_last_folder" in router_js
    assert "get_explorer_settings" in router_js
    assert "restore_explorer_folder" in library_js
    assert "pick_explorer_folder" in library_js
