"""Regression tests for critical Undo / Redo lifecycle, safety, and UI state."""

from __future__ import annotations

import json
import time
from pathlib import Path
import pytest

from nexora.mover import compute_sha256, run_plan
from nexora.plan import build_plan
from nexora.undo import (
    find_latest_active_run_log,
    find_latest_redo_run,
    get_run_lifecycle_state,
    redo_run,
    undo_run,
)
from nexora.web.app import create_web_app
from nexora.web.bridge import NexoraBridgeApi


def _wait_job(api: NexoraBridgeApi, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = api.get_job_status()
        if not st["running"]:
            return st
        time.sleep(0.02)
    raise AssertionError("Background job did not finish within timeout")


def _setup_run(tmp_path: Path, filenames: list[str], run_name: str = "run_20261130_010000") -> tuple[Path, Path, Path, Path]:
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    runs = tmp_path / "runs"
    src.mkdir(parents=True, exist_ok=True)
    dst.mkdir(parents=True, exist_ok=True)
    for fn in filenames:
        (src / fn).write_bytes(f"data-{fn}".encode("utf-8"))
    plan = build_plan(src, dst)
    log_path = runs / run_name / "run.log"
    summary = run_plan(plan, log_path)
    assert summary["stopped"] is False
    return src, dst, runs, log_path


def test_organize_then_undo(tmp_path: Path) -> None:
    src, dst, runs, log_path = _setup_run(tmp_path, ["nyc.jpg", "paris.jpg"])
    assert get_run_lifecycle_state(log_path.parent)["state"] == "completed"

    u = undo_run(log_path)
    assert u["status"] == "completed"
    assert u["restored"] == 2
    assert (src / "nyc.jpg").read_bytes() == b"data-nyc.jpg"
    assert (src / "paris.jpg").read_bytes() == b"data-paris.jpg"
    assert not (dst / "nyc" / "nyc.jpg").exists()
    assert (log_path.parent / "undo.journal.jsonl").is_file()
    assert get_run_lifecycle_state(log_path.parent)["state"] == "redo_available"


def test_organize_undo_redo(tmp_path: Path) -> None:
    _src, dst, _runs, log_path = _setup_run(tmp_path, ["nyc.jpg", "paris.jpg"])
    run_log = tmp_path / "runs" / "run_20261130_010000" / "run.log"
    orig_log = run_log.read_text(encoding="utf-8")

    assert undo_run(log_path)["status"] == "completed"
    r = redo_run(log_path)
    assert r["status"] == "completed"
    assert r["redone"] == 2
    assert (dst / "nyc" / "nyc.jpg").read_bytes() == b"data-nyc.jpg"
    assert (dst / "paris" / "paris.jpg").read_bytes() == b"data-paris.jpg"
    assert not (_src / "nyc.jpg").exists()
    assert (log_path.parent / "redo.journal.jsonl").is_file()
    assert (log_path.parent / "redone.json").is_file()
    assert run_log.read_text(encoding="utf-8") == orig_log
    assert get_run_lifecycle_state(log_path.parent)["state"] == "redone"


def test_organize_undo_redo_undo(tmp_path: Path) -> None:
    src, dst, _runs, log_path = _setup_run(tmp_path, ["nyc.jpg"])

    assert undo_run(log_path)["status"] == "completed"
    assert (src / "nyc.jpg").exists()

    assert redo_run(log_path)["status"] == "completed"
    assert (dst / "nyc" / "nyc.jpg").exists()

    u2 = undo_run(log_path)
    assert u2["status"] == "completed"
    assert u2["restored"] == 1
    assert (src / "nyc.jpg").read_bytes() == b"data-nyc.jpg"
    assert not (dst / "nyc" / "nyc.jpg").exists()
    assert get_run_lifecycle_state(log_path.parent)["state"] == "redo_available"


def test_multiple_organization_runs(tmp_path: Path) -> None:
    src, dst, runs, log1 = _setup_run(tmp_path, ["nyc.jpg"], "run_20261130_010000")
    (src / "paris.jpg").write_bytes(b"data-paris.jpg")
    log2 = runs / "run_20261130_020000" / "run.log"
    assert run_plan(build_plan(src, dst), log2)["moved"] == 1

    assert find_latest_active_run_log(runs) == log2
    assert undo_run(log2)["status"] == "completed"
    assert find_latest_redo_run(runs) == log2
    assert find_latest_active_run_log(runs) == log1

    assert redo_run(log2)["status"] == "completed"
    assert find_latest_active_run_log(runs) == log2


def test_missing_moved_and_missing_original_files(tmp_path: Path) -> None:
    src, dst, _runs, log_path = _setup_run(tmp_path, ["nyc.jpg", "paris.jpg"])
    (dst / "paris" / "paris.jpg").unlink()

    u = undo_run(log_path)
    assert u["status"] == "partial"
    assert u["restored"] == 1
    assert u["missing"] == 1
    assert not (log_path.parent / "undone.json").exists()

    # Now set up a clean undone run and remove original before redo
    src2, dst2, _runs2, log2 = _setup_run(tmp_path / "r2", ["tokyo.jpg"])
    assert undo_run(log2)["status"] == "completed"
    (src2 / "tokyo.jpg").unlink()
    r = redo_run(log2)
    assert r["status"] == "partial"
    assert r["missing"] == 1
    assert not (log2.parent / "redone.json").exists()


def test_original_path_occupied_during_undo(tmp_path: Path) -> None:
    src, dst, _runs, log_path = _setup_run(tmp_path, ["nyc.jpg"])
    (src / "nyc.jpg").write_bytes(b"new-user-file")

    u = undo_run(log_path)
    assert u["status"] == "partial"
    assert u["skipped"] == 1
    assert (src / "nyc.jpg").read_bytes() == b"new-user-file"
    assert (dst / "nyc" / "nyc.jpg").read_bytes() == b"data-nyc.jpg"


def test_destination_path_occupied_during_redo(tmp_path: Path) -> None:
    src, dst, _runs, log_path = _setup_run(tmp_path, ["nyc.jpg"])
    assert undo_run(log_path)["status"] == "completed"
    (dst / "nyc").mkdir(parents=True, exist_ok=True)
    (dst / "nyc" / "nyc.jpg").write_bytes(b"existing-dest-file")

    r = redo_run(log_path)
    assert r["status"] == "partial"
    assert r["skipped"] == 1
    assert (dst / "nyc" / "nyc.jpg").read_bytes() == b"existing-dest-file"
    assert (src / "nyc.jpg").read_bytes() == b"data-nyc.jpg"


def test_sha256_mismatch_undo_and_redo(tmp_path: Path) -> None:
    src, dst, _runs, log_path = _setup_run(tmp_path, ["nyc.jpg"])
    (dst / "nyc" / "nyc.jpg").write_bytes(b"tampered-moved")

    u = undo_run(log_path)
    assert u["status"] == "failed"
    assert u["stopped"] is True
    assert u["mismatched"] == 1
    assert not (log_path.parent / "undone.json").exists()

    # Clean run for Redo mismatch
    src2, _dst2, _runs2, log2 = _setup_run(tmp_path / "r2", ["paris.jpg"])
    assert undo_run(log2)["status"] == "completed"
    (src2 / "paris.jpg").write_bytes(b"tampered-original")

    r = redo_run(log2)
    assert r["status"] == "failed"
    assert r["stopped"] is True
    assert r["mismatched"] == 1
    assert not (log2.parent / "redone.json").exists()


def test_interrupted_undo_resumes_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src, _dst, _runs, log_path = _setup_run(tmp_path, ["nyc.jpg", "paris.jpg"])
    import nexora.undo as undo_mod

    real_move = undo_mod.atomic_move_no_replace
    calls = 0

    def flaky_move(s: Path | str, d: Path | str, **kw) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("simulated power loss")
        real_move(s, d, **kw)

    monkeypatch.setattr(undo_mod, "atomic_move_no_replace", flaky_move)
    u1 = undo_run(log_path)
    assert u1["status"] == "partial"
    assert u1["restored"] == 1
    assert not (log_path.parent / "undone.json").exists()

    monkeypatch.setattr(undo_mod, "atomic_move_no_replace", real_move)
    u2 = undo_run(log_path)
    assert u2["status"] == "completed"
    assert u2["previously_restored"] == 1
    assert u2["restored"] == 1
    assert (src / "nyc.jpg").exists() and (src / "paris.jpg").exists()


def test_interrupted_redo_resumes_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _src, dst, _runs, log_path = _setup_run(tmp_path, ["nyc.jpg", "paris.jpg"])
    assert undo_run(log_path)["status"] == "completed"

    import nexora.undo as undo_mod

    real_move = undo_mod.atomic_move_no_replace
    calls = 0

    def flaky_move(s: Path | str, d: Path | str, **kw) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("simulated redo power loss")
        real_move(s, d, **kw)

    monkeypatch.setattr(undo_mod, "atomic_move_no_replace", flaky_move)
    r1 = redo_run(log_path)
    assert r1["status"] == "partial"
    assert r1["redone"] == 1
    assert not (log_path.parent / "redone.json").exists()

    monkeypatch.setattr(undo_mod, "atomic_move_no_replace", real_move)
    r2 = redo_run(log_path)
    assert r2["status"] == "completed"
    assert r2["previously_redone"] == 1
    assert r2["redone"] == 1
    assert (dst / "nyc" / "nyc.jpg").exists() and (dst / "paris" / "paris.jpg").exists()


def test_repeated_undo_and_repeated_redo_refused(tmp_path: Path) -> None:
    _src, _dst, _runs, log_path = _setup_run(tmp_path, ["nyc.jpg"])

    assert undo_run(log_path)["status"] == "completed"
    with pytest.raises(RuntimeError, match="already been undone"):
        undo_run(log_path)

    assert redo_run(log_path)["status"] == "completed"
    with pytest.raises(RuntimeError, match="already been redone"):
        redo_run(log_path)


def test_app_restart_between_organize_undo_redo(tmp_path: Path) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    runs = tmp_path / "runs"
    src.mkdir()
    dst.mkdir()
    (src / "nyc.jpg").write_bytes(b"nyc-data")

    api1 = NexoraBridgeApi(runs_dir=runs)
    api1.set_folders(str(src), str(dst))
    assert api1.build_preview()["ok"] is True
    assert api1.approve_move(confirmed=True)["ok"] is True
    assert _wait_job(api1)["error"] is None
    assert (dst / "nyc" / "nyc.jpg").exists()

    # Restart 1: Undo
    api2 = NexoraBridgeApi(runs_dir=runs)
    st2 = api2.get_undo_status()
    assert st2["can_undo"] is True
    assert st2["can_redo"] is False
    assert st2["movable_count"] == 1
    assert st2["move_count"] == 1
    assert api2.execute_undo(confirmed=True)["ok"] is True
    assert _wait_job(api2)["error"] is None
    assert (src / "nyc.jpg").exists()

    # Restart 2: Redo
    api3 = NexoraBridgeApi(runs_dir=runs)
    st3 = api3.get_undo_status()
    assert st3["can_undo"] is False
    assert st3["can_redo"] is True
    assert st3["state"] == "redo_available"
    assert api3.execute_redo(confirmed=True)["ok"] is True
    assert _wait_job(api3)["error"] is None
    assert (dst / "nyc" / "nyc.jpg").exists()
    logs = api3.list_activity_logs()["entries"]
    assert logs[0]["state"] == "redone"


def test_legacy_run_log_without_journal_compatibility(tmp_path: Path) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    runs = tmp_path / "runs"
    src.mkdir()
    (dst / "nyc").mkdir(parents=True)
    moved_file = dst / "nyc" / "nyc.jpg"
    moved_file.write_bytes(b"legacy-bytes")
    sha = compute_sha256(moved_file)

    rdir = runs / "run_20250101_120000"
    rdir.mkdir(parents=True)
    log_path = rdir / "run.log"
    log_path.write_text(
        json.dumps({
            "original": str((src / "nyc.jpg").resolve()),
            "moved_to": str(moved_file.resolve()),
            "sha256": sha,
            "timestamp": "2025-01-01T12:00:00+00:00",
        }) + "\n",
        encoding="utf-8",
    )

    assert find_latest_active_run_log(runs) == log_path
    assert undo_run(log_path)["status"] == "completed"
    assert (src / "nyc.jpg").read_bytes() == b"legacy-bytes"
    assert redo_run(log_path)["status"] == "completed"
    assert moved_file.read_bytes() == b"legacy-bytes"


def test_activity_history_ui_wiring(tmp_path: Path) -> None:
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
    js = _get("/static/js/router.js")

    for elem_id in (
        'id="hist-undo-btn"',
        'id="hist-redo-btn"',
        'id="hist-summary-text"',
        'id="hist-progress-wrap"',
        'id="hist-progress-bar"',
        'id="hist-journal-warnings"',
        'id="redo-execute-btn"',
    ):
        assert elem_id in html

    assert "execute_redo" in js
    assert "data.movable_count || data.move_count || 0" in js
    assert 'bindHistoryAction("hist-undo-btn"' in js
    assert 'bindHistoryAction("hist-redo-btn"' in js
