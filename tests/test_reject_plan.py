"""Regression tests for the Reject Plan workflow."""

from __future__ import annotations

from pathlib import Path
import pytest

from nexora.web.app import create_web_app
from nexora.web.bridge import NexoraBridgeApi


def _wsgi_get(wsgi, path: str) -> str:
    environ = {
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
    return b"".join(wsgi(environ, lambda *_a: None)).decode("utf-8")


def test_reject_before_preview(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    photo = src / "nyc.jpg"
    photo.write_bytes(b"original-bytes")

    api = NexoraBridgeApi(runs_dir=runs)
    api.set_folders(str(src), str(dst))

    res = api.reject_preview()
    assert res == {"ok": True, "cleared": True}
    assert photo.exists() and photo.read_bytes() == b"original-bytes"
    assert list(dst.iterdir()) == []


def test_reject_after_successful_preview(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    ready_file = src / "nyc.jpg"
    skipped_file = src / "random.jpg"
    ready_file.write_bytes(b"nyc-bytes")
    skipped_file.write_bytes(b"random-bytes")

    api = NexoraBridgeApi(runs_dir=runs)
    api.set_folders(str(src), str(dst))
    preview = api.build_preview()

    assert preview["ok"] is True
    assert preview["counts"]["ready"] >= 1
    assert preview["counts"]["total"] >= 2
    assert (runs / "preview_manifest.json").exists()

    res = api.reject_preview()
    assert res == {"ok": True, "cleared": True}
    assert api._current_plan == []
    assert not (runs / "preview_manifest.json").exists()

    state = api.get_preview_state()
    assert state["preview_id"] is None
    assert state["counts"] == {"ready": 0, "skipped": 0, "refused": 0, "total": 0}
    assert state["rows"] == []

    approve = api.approve_move(confirmed=True)
    assert approve["ok"] is False

    assert ready_file.exists() and ready_file.read_bytes() == b"nyc-bytes"
    assert skipped_file.exists() and skipped_file.read_bytes() == b"random-bytes"
    assert list(dst.iterdir()) == []


def test_reject_with_empty_preview(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()

    api = NexoraBridgeApi(runs_dir=runs)
    api.set_folders(str(src), str(dst))
    preview = api.build_preview()

    assert preview["ok"] is True
    assert preview["counts"]["total"] == 0

    res = api.reject_preview()
    assert res == {"ok": True, "cleared": True}
    state = api.get_preview_state()
    assert state["counts"] == {"ready": 0, "skipped": 0, "refused": 0, "total": 0}


def test_repeated_rejection(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    photo = src / "nyc.jpg"
    photo.write_bytes(b"nyc-bytes")

    api = NexoraBridgeApi(runs_dir=runs)
    api.set_folders(str(src), str(dst))
    assert api.build_preview()["ok"] is True

    assert api.reject_preview() == {"ok": True, "cleared": True}
    assert api.reject_preview() == {"ok": True, "cleared": True}
    assert photo.exists() and photo.read_bytes() == b"nyc-bytes"


def test_reject_while_another_job_running(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    (src / "nyc.jpg").write_bytes(b"nyc-bytes")

    api = NexoraBridgeApi(runs_dir=runs)
    api.set_folders(str(src), str(dst))
    assert api.build_preview()["ok"] is True

    assert api._begin_job("scan", "Scanning") is True
    try:
        res = api.reject_preview()
        assert res["ok"] is False
        assert "running" in res["error"].lower()
        assert api._current_plan is not None
        assert (runs / "preview_manifest.json").exists()
    finally:
        api._finish_job("Done")

    assert api.reject_preview() == {"ok": True, "cleared": True}


def test_reject_bridge_error_and_ui_handler_wiring(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = tmp_path / "runs"
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    (src / "nyc.jpg").write_bytes(b"nyc-bytes")

    api = NexoraBridgeApi(runs_dir=runs)
    api.set_folders(str(src), str(dst))
    assert api.build_preview()["ok"] is True

    def failing_clear() -> None:
        raise OSError("disk locked")

    monkeypatch.setattr(api, "_clear_preview", failing_clear)
    with pytest.raises(OSError, match="disk locked"):
        api.reject_preview()

    wsgi = create_web_app(api)
    index_html = _wsgi_get(wsgi, "/")
    router_js = _wsgi_get(wsgi, "/static/js/router.js")

    assert 'id="org-reject-btn"' in index_html
    assert 'el("org-reject-btn").disabled = true;' in router_js
    assert 'el("org-reject-btn").disabled = jobBusy || total <= 0;' in router_js
    assert 'refreshRoomData("potion-workshop");' in router_js
    assert "syncJobControls(jobBusy);" in router_js
    assert "renderPreviewPlan({" in router_js
