"""Regression tests for Safety-Preserving Improvements 002 (Issue A & Issue B)."""

from __future__ import annotations

from pathlib import Path
from PIL import Image
import pytest

import nexora.faces.groups as grp
from nexora.faces.groups import (
    CHECKPOINT_INTERVAL_IMAGES,
    CHECKPOINT_INTERVAL_SECONDS,
    FaceClusterManager,
)
from nexora.web.bridge import NexoraBridgeApi


def test_checkpoint_defaults_and_image_threshold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert CHECKPOINT_INTERVAL_IMAGES == 200
    assert CHECKPOINT_INTERVAL_SECONDS == 10.0

    src = tmp_path / "src"
    src.mkdir()
    for i in range(5):
        Image.new("RGB", (20, 20), color="blue").save(src / f"img_{i}.jpg")

    cm = FaceClusterManager(json_path=tmp_path / "runs" / "faces.json")
    monkeypatch.setattr(cm, "_process_image", lambda *_a, **_kw: [])
    monkeypatch.setattr(cm, "cluster_all_faces", lambda **_kw: None)

    save_calls = 0
    real_save = cm.save

    def counting_save() -> None:
        nonlocal save_calls
        save_calls += 1
        real_save()

    monkeypatch.setattr(cm, "save", counting_save)

    # With checkpoint_images=2 and large checkpoint_seconds, saves at 2, 4, plus final save = 3
    cm.scan_source(src, max_workers=1, checkpoint_images=2, checkpoint_seconds=9999.0)
    assert save_calls == 3


def test_checkpoint_time_threshold_triggers_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    src.mkdir()
    for i in range(3):
        Image.new("RGB", (20, 20), color="green").save(src / f"img_{i}.jpg")

    cm = FaceClusterManager(json_path=tmp_path / "runs" / "faces.json")
    monkeypatch.setattr(cm, "_process_image", lambda *_a, **_kw: [])
    monkeypatch.setattr(cm, "cluster_all_faces", lambda **_kw: None)

    # Advance monotonic clock past 10s on every call after initial baseline
    clock = iter([0.0, 11.0, 22.0, 33.0, 44.0])
    monkeypatch.setattr(grp.time, "monotonic", lambda: next(clock, 50.0))

    save_calls = 0
    real_save = cm.save

    def counting_save() -> None:
        nonlocal save_calls
        save_calls += 1
        real_save()

    monkeypatch.setattr(cm, "save", counting_save)
    cm.scan_source(src, max_workers=1, checkpoint_images=200, checkpoint_seconds=10.0)
    # 3 intermediate time-triggered saves + 1 final save = 4
    assert save_calls == 4


def test_router_js_contains_inflight_and_job_guards(tmp_path: Path) -> None:
    from nexora.web.app import create_web_app

    api = NexoraBridgeApi(runs_dir=tmp_path / "runs")
    wsgi = create_web_app(api)
    environ = {
        "REQUEST_METHOD": "GET",
        "PATH_INFO": "/static/js/router.js",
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
    router_js = b"".join(wsgi(environ, lambda *_a: None)).decode("utf-8")

    assert "var jobBusy = false;" in router_js
    assert "var actionInFlight = false;" in router_js
    assert "function syncJobControls(running)" in router_js
    assert "if (actionInFlight || jobBusy) return;" in router_js
    assert "syncJobControls(false);" in router_js


def test_bridge_rejects_concurrent_preview_move_undo(tmp_path: Path) -> None:
    api = NexoraBridgeApi(runs_dir=tmp_path / "runs")
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    (src / "nyc.jpg").write_bytes(b"img")
    api.set_folders(str(src), str(dst))
    api.build_preview()

    assert api._begin_job("move", "Moving") is True
    assert api.start_preview()["ok"] is False
    assert api.reject_preview()["ok"] is False
    assert api.approve_move(confirmed=True)["ok"] is False
    assert api.set_face_recognition(False)["ok"] is False
    api._finish_job("Done")
