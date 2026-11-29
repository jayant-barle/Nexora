"""Tests for Feature: face recognition on/off switch (settings, Tkinter, and Web bridge)."""

from __future__ import annotations

import json
import tkinter as tk
from pathlib import Path
from PIL import Image
import pytest

import nexora.faces.detect
import nexora.faces.recognize
import nexora.ui
from nexora.mover import compute_sha256
from nexora.plan import build_plan
from nexora.settings import (
    get_settings_path,
    is_face_recognition_enabled,
    load_settings,
    save_settings,
    set_face_recognition_enabled,
)
from nexora.web.bridge import NexoraBridgeApi


def test_settings_default_true_when_missing(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    assert not get_settings_path(runs).exists()
    assert load_settings(runs) == {"face_recognition_enabled": True}
    assert is_face_recognition_enabled(runs) is True


def test_settings_corrupt_file_returns_true_without_raising(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir(parents=True)
    sp = get_settings_path(runs)
    sp.write_text("{corrupt json", encoding="utf-8")
    assert load_settings(runs) == {"face_recognition_enabled": True}
    assert is_face_recognition_enabled(runs) is True

    sp.write_text(json.dumps({"face_recognition_enabled": "not-a-bool"}), encoding="utf-8")
    assert is_face_recognition_enabled(runs) is True


def test_settings_save_load_round_trip(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    save_settings({"face_recognition_enabled": False}, runs_dir=runs)
    assert get_settings_path(runs).is_file()
    assert is_face_recognition_enabled(runs) is False

    set_face_recognition_enabled(True, runs_dir=runs)
    assert is_face_recognition_enabled(runs) is True


def test_build_preview_when_off_matches_no_face_plan(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    runs.mkdir()
    src.mkdir()
    dst.mkdir()

    # Put a face mapping in faces.json that would override nyc.jpg if face recognition were on
    img = src / "nyc.jpg"
    Image.new("RGB", (30, 30), color="blue").save(img)
    (src / "IMG_0001.jpg").write_bytes(b"no-name-no-exif")
    faces_file = runs / "faces.json"
    faces_file.write_text(
        json.dumps({
            "schema_version": 3,
            "cache": {str(img): {"sha256": "x", "faces": [{"box": [0, 0, 10, 10], "vec": [0.1] * 128}]}},
            "groups": [{"id": "g1", "name": "alice", "display_name": "Alice", "faces": [f"{img}:0"]}],
            "unreadable": [],
            "dismissed_merges": [],
        }),
        encoding="utf-8",
    )
    faces_sha_before = compute_sha256(faces_file)

    set_face_recognition_enabled(False, runs_dir=runs)
    api = NexoraBridgeApi(runs_dir=runs)
    api.set_folders(str(src), str(dst))
    prev = api.build_preview()
    assert prev["ok"] is True

    expected = build_plan(src, dst, face_map=None, face_data=None)
    assert [r["target_display"] for r in prev["rows"]] == [str(m.target) for m in expected]
    nyc_row = next(r for r in prev["rows"] if r["source_name"] == "nyc.jpg")
    assert nyc_row["matched_by"] == "Name: nyc"
    assert compute_sha256(faces_file) == faces_sha_before


def test_scan_and_detector_never_called_when_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = tmp_path / "runs"
    src = tmp_path / "src"
    src.mkdir()
    Image.new("RGB", (20, 20), color="green").save(src / "a.jpg")

    def fail_if_called(*_a, **_kw):
        raise AssertionError("Detector/scanner must never be called when face recognition is off")

    monkeypatch.setattr(nexora.faces.detect, "get_detector", fail_if_called)
    monkeypatch.setattr(nexora.faces.recognize, "get_recognizer", fail_if_called)

    set_face_recognition_enabled(False, runs_dir=runs)
    api = NexoraBridgeApi(runs_dir=runs)
    monkeypatch.setattr(api._cluster_manager, "scan_source", fail_if_called)
    api.set_folders(str(src), "")

    res = api.start_scan()
    assert res["ok"] is False
    assert "off" in res["error"].lower()


def test_turning_off_does_not_modify_or_delete_faces_json(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    faces_file = runs / "faces.json"
    faces_file.write_text('{"schema_version": 3, "cache": {}, "groups": []}', encoding="utf-8")
    before = faces_file.read_bytes()

    api = NexoraBridgeApi(runs_dir=runs)
    res = api.set_face_recognition(False)
    assert res["ok"] is True
    assert faces_file.is_file()
    assert faces_file.read_bytes() == before


def test_toggle_clears_preview_and_blocks_approve_bridge_and_tkinter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = tmp_path / "runs"
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    runs.mkdir()
    src.mkdir()
    dst.mkdir()
    (src / "nyc.jpg").write_bytes(b"img-data")

    # 1. Bridge: build preview, toggle off -> preview cleared, approve blocked
    api = NexoraBridgeApi(runs_dir=runs)
    api.set_folders(str(src), str(dst))
    assert api.build_preview()["counts"]["ready"] == 1
    assert api.get_app_state()["has_active_plan"] is True

    tog = api.set_face_recognition(False)
    assert tog["ok"] is True
    assert tog["preview_cleared"] is True
    assert "Preview is out of date" in tog["message"]
    assert api.get_app_state()["has_active_plan"] is False
    assert api.get_app_state()["face_recognition_enabled"] is False
    assert api.approve_move(confirmed=True)["ok"] is False

    ppl = api.get_people_state()
    assert ppl["face_recognition_enabled"] is False
    assert ppl["cards"] == []
    assert "Face recognition is off" in ppl["message"]

    # 2. Tkinter NexoraApp: toggle clears preview & disables Scan/Approve
    monkeypatch.setattr("nexora.ui.get_runs_dir", lambda: runs)
    monkeypatch.setattr("nexora.faces.groups.get_runs_dir", lambda: runs)
    root = tk.Tk()
    root.withdraw()
    try:
        app = nexora.ui.NexoraApp(root)
        app.cluster_manager.json_path = runs / "faces.json"
        app.source_dir.set(str(src))
        app.dest_dir.set(str(dst))
        app._preview_success(build_plan(src, dst))
        assert str(app.approve_btn["state"]) == "normal"

        app.face_recognition_var.set(False)
        app._on_face_recognition_toggle()
        assert app.current_plan == []
        assert str(app.approve_btn["state"]) == "disabled"
        assert str(app.scan_people_btn["state"]) == "disabled"
        assert "Preview is out of date" in app.count_var.get()
        assert is_face_recognition_enabled(runs) is False
    finally:
        root.destroy()
