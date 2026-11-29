"""Regression tests for Safety Audit Patch 001 (P0-A, P1-A, P1-B)."""

from __future__ import annotations

import json
from pathlib import Path
import pytest

import nexora.mover
import nexora.undo
from nexora.mover import atomic_move_no_replace, compute_sha256, run_plan
from nexora.plan import PlannedMove, build_plan
from nexora.undo import find_latest_active_run_log, inspect_run_journal, undo_run
from nexora.web.bridge import NexoraBridgeApi


# ---------------------------------------------------------------------------
# P0-A: Atomic no-overwrite move & race condition protection
# ---------------------------------------------------------------------------


def test_p0a_refuses_when_destination_exists_before_execution(tmp_path: Path) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    (dst / "nyc").mkdir(parents=True)

    src_file = src / "nyc.jpg"
    dst_file = dst / "nyc" / "nyc.jpg"
    src_file.write_bytes(b"new-source-bytes")
    dst_file.write_bytes(b"existing-dest-bytes")

    move = PlannedMove(source=src_file, target=dst_file, folder="nyc", matched_by="name", size=16, status="ready")
    summary = run_plan([move], tmp_path / "runs" / "run.log")

    assert summary["stopped"] is True
    assert summary["moved"] == 0
    assert dst_file.read_bytes() == b"existing-dest-bytes"
    assert src_file.read_bytes() == b"new-source-bytes"


def test_p0a_destination_created_after_preview_before_approval(tmp_path: Path) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()

    src_file = src / "nyc.jpg"
    src_file.write_bytes(b"source-content")
    plan = build_plan(src, dst)
    assert plan[0].status == "ready"

    # Another process creates the planned target before user approves
    plan[0].target.parent.mkdir(parents=True, exist_ok=True)
    plan[0].target.write_bytes(b"concurrent-external-file")

    summary = run_plan(plan, tmp_path / "runs" / "run.log")
    assert summary["stopped"] is True
    assert summary["moved"] == 0
    assert plan[0].target.read_bytes() == b"concurrent-external-file"
    assert src_file.read_bytes() == b"source-content"


def test_p0a_race_between_validation_and_atomic_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()

    src_file = src / "nyc.jpg"
    src_file.write_bytes(b"source-race-bytes")
    plan = build_plan(src, dst)

    real_atomic = atomic_move_no_replace

    def racing_move(s: Path | str, d: Path | str) -> None:
        # Simulate another process creating d right after move.target.exists() returned False
        Path(d).parent.mkdir(parents=True, exist_ok=True)
        Path(d).write_bytes(b"raced-dest-bytes")
        real_atomic(s, d)

    monkeypatch.setattr(nexora.mover, "atomic_move_no_replace", racing_move)

    summary = run_plan(plan, tmp_path / "runs" / "run.log")
    assert summary["stopped"] is True
    assert summary["moved"] == 0
    assert plan[0].target.read_bytes() == b"raced-dest-bytes"
    assert src_file.read_bytes() == b"source-race-bytes"


def test_p0a_failed_move_oserror_stops_safely(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()

    f1 = src / "nyc_1.jpg"
    f2 = src / "nyc_2.jpg"
    f1.write_bytes(b"one")
    f2.write_bytes(b"two")
    plan = build_plan(src, dst)

    def fail_move(_s: Path | str, _d: Path | str) -> None:
        raise OSError("Simulated disk failure")

    monkeypatch.setattr(nexora.mover, "atomic_move_no_replace", fail_move)

    summary = run_plan(plan, tmp_path / "runs" / "run.log")
    assert summary["stopped"] is True
    assert summary["moved"] == 0
    assert f1.read_bytes() == b"one"
    assert f2.read_bytes() == b"two"


# ---------------------------------------------------------------------------
# P1-A: Partial undo states & resumable recovery
# ---------------------------------------------------------------------------


def test_p1a_partial_undo_and_resumable_completion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    runs = tmp_path / "runs" / "run_001"
    src.mkdir()
    dst.mkdir()

    names = [f"nyc_{i}.jpg" for i in range(5)]
    for i, nm in enumerate(names):
        (src / nm).write_bytes(f"photo-{i}".encode("utf-8"))

    log_path = runs / "run.log"
    plan = build_plan(src, dst)
    run_res = run_plan(plan, log_path)
    assert run_res["moved"] == 5

    # Occupy nyc_0 original path, and temporarily move nyc_1 out of destination (missing)
    (src / "nyc_0.jpg").write_bytes(b"blocking-file")
    moved_1 = dst / "nyc" / "nyc_1.jpg"
    quarantine = tmp_path / "moved_1_backup.jpg"
    moved_1.replace(quarantine)

    # Attempt 1: 3 restored, 1 occupied, 1 missing -> status=partial, no undone.json
    u1 = undo_run(log_path)
    assert u1["status"] == "partial"
    assert u1["restored"] == 3
    assert u1["unresolved"] == 2
    assert u1["skipped"] == 1
    assert u1["missing"] == 1
    assert not (runs / "undone.json").exists()
    assert (runs / "undo_state.json").is_file()
    assert find_latest_active_run_log(tmp_path / "runs") == log_path

    # User resolves blocking file and restores missing file to expected location
    (src / "nyc_0.jpg").unlink()
    quarantine.replace(moved_1)

    # Count how many atomic moves occur on second undo (must only move the 2 unresolved)
    move_calls = 0
    real_atomic = nexora.undo.atomic_move_no_replace

    def counting_atomic(s: Path | str, d: Path | str) -> None:
        nonlocal move_calls
        move_calls += 1
        real_atomic(s, d)

    monkeypatch.setattr(nexora.undo, "atomic_move_no_replace", counting_atomic)

    u2 = undo_run(log_path)
    assert move_calls == 2
    assert u2["status"] == "completed"
    assert u2["restored"] == 2
    assert u2["previously_restored"] == 3
    assert u2["unresolved"] == 0
    assert (runs / "undone.json").is_file()
    assert find_latest_active_run_log(tmp_path / "runs") is None

    for i, nm in enumerate(names):
        assert (src / nm).read_bytes() == f"photo-{i}".encode("utf-8")

    with pytest.raises(RuntimeError, match="undone.json exists"):
        undo_run(log_path)


# ---------------------------------------------------------------------------
# P1-B: Durable journal, crash scenarios, and recovery inspection
# ---------------------------------------------------------------------------


def test_p1b_journal_lifecycle_and_crash_scenarios(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    runs = tmp_path / "runs" / "run_j"
    src.mkdir()
    dst.mkdir()

    f1 = src / "nyc_1.jpg"
    f1.write_bytes(b"journal-bytes")
    log_path = runs / "run.log"
    plan = build_plan(src, dst)

    # 1. Crash after intent_recorded but before move
    def crash_before_move(_s: Path | str, _d: Path | str) -> None:
        raise OSError("Simulated crash after intent")

    monkeypatch.setattr(nexora.mover, "atomic_move_no_replace", crash_before_move)
    res_crash = run_plan(plan, log_path)
    assert res_crash["stopped"] is True
    assert f1.exists()

    j_info = inspect_run_journal(runs)
    assert j_info["exists"] is True
    assert j_info["incomplete_count"] == 1
    assert j_info["incomplete"][0]["state"] == "failed"

    # 2. Startup bridge initialization must never auto-move or auto-undo
    bridge = NexoraBridgeApi(runs_dir=tmp_path / "runs")
    assert f1.exists()
    act = bridge.list_activity_logs()
    assert act["ok"] is True

    # 3. Corrupted trailing partial JSON line & invalid path entry are tolerated safely
    jpath = runs / "run.journal.jsonl"
    with open(jpath, "a", encoding="utf-8") as jf:
        jf.write('{"tx_id": "bad", "state": "intent_recorded", "original": "relative/path", "moved_to": "b"}\n')
        jf.write('{"tx_id": "trunc", "state": "int\n')
    j_info2 = inspect_run_journal(runs)
    assert j_info2["corrupt_lines"] == 2
    assert inspect_run_journal(runs) == j_info2  # idempotent


def test_p1b_crash_between_move_and_run_log_recovered_by_undo(tmp_path: Path) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    runs = tmp_path / "runs" / "run_crash_log"
    src.mkdir()
    dst.mkdir()
    runs.mkdir(parents=True)

    orig = src / "nyc.jpg"
    moved = dst / "nyc" / "nyc.jpg"
    moved.parent.mkdir(parents=True)
    moved.write_bytes(b"orphaned-move-bytes")
    sha = compute_sha256(moved)

    # Simulate run.log having 0 lines (crash before run.log write) while journal has "moved"
    log_path = runs / "run.log"
    log_path.write_text("", encoding="utf-8")
    (runs / "run.journal.jsonl").write_text(
        json.dumps({
            "tx_id": "tx_001",
            "state": "moved",
            "original": str(orig.resolve()),
            "moved_to": str(moved.resolve()),
            "sha256": sha,
            "timestamp": "2026-11-29T10:00:00+00:00",
        }) + "\n",
        encoding="utf-8",
    )

    u = undo_run(log_path)
    assert u["status"] == "completed"
    assert u["restored"] == 1
    assert orig.read_bytes() == b"orphaned-move-bytes"
    assert not moved.exists()


def test_p1b_posix_hardlink_unlink_failure_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    runs = tmp_path / "runs" / "run_posix_link"
    src.mkdir()
    dst.mkdir()

    orig = src / "nyc.jpg"
    orig.write_bytes(b"posix-hardlink-content")
    expected_sha = compute_sha256(orig)

    log_path = runs / "run.log"
    plan = build_plan(src, dst)
    target = plan[0].target

    # Simulate POSIX branch of atomic_move_no_replace where os.link succeeds and os.unlink fails
    real_atomic = atomic_move_no_replace

    def failing_unlink(_p: Path | str) -> None:
        raise OSError("Simulated crash/EPERM during os.unlink after os.link")

    monkeypatch.setattr(nexora.mover.os, "unlink", failing_unlink)
    monkeypatch.setattr(
        nexora.mover,
        "atomic_move_no_replace",
        lambda s, d: real_atomic(s, d, platform_name="posix"),
    )

    res = run_plan(plan, log_path)
    assert res["stopped"] is True
    assert res["moved"] == 0

    # Both paths exist and share the exact same inode & bytes; neither overwritten or lost
    assert orig.exists()
    assert target.exists()
    assert orig.read_bytes() == b"posix-hardlink-content"
    assert target.read_bytes() == b"posix-hardlink-content"
    assert orig.stat().st_ino == target.stat().st_ino

    # Journal has intent_recorded + failed (never moved/verified), and inspection recognizes hardlink state
    j1 = inspect_run_journal(runs)
    assert j1["incomplete_count"] == 1
    inc = j1["incomplete"][0]
    assert inc["original_exists"] is True
    assert inc["moved_to_exists"] is True
    assert inc["same_inode"] is True
    assert inc["checksum_matches"] is True
    assert inc["recovery_hint"] == "hardlink_unlink_incomplete"
    assert "duplicate link" in inc["manual_instruction"]
    assert inc["sha256"] == expected_sha
    assert inspect_run_journal(runs) == j1  # idempotent

    # Bridge surfaces incomplete journal state clearly without auto-deleting either path
    bridge = NexoraBridgeApi(runs_dir=tmp_path / "runs")
    ust = bridge.get_undo_status()
    assert ust["has_active_run"] is False  # 0-byte run.log, so no Undo button click needed
    assert ust["journal_status"]["incomplete_count"] == 1
    assert ust["journal_status"]["incomplete"][0]["recovery_hint"] == "hardlink_unlink_incomplete"
    act = bridge.list_activity_logs()
    assert act["entries"][0]["journal_incomplete_count"] == 1

    # Undo must NOT overwrite either path and must NOT mark run completed
    u1 = undo_run(log_path)
    assert u1["status"] != "completed"
    assert u1["unresolved"] >= 1
    assert not (runs / "undone.json").exists()
    assert orig.read_bytes() == b"posix-hardlink-content"
    assert target.read_bytes() == b"posix-hardlink-content"

    # Repeated recovery inspection & undo remains idempotent
    u2 = undo_run(log_path)
    assert u2["status"] != "completed"
    assert not (runs / "undone.json").exists()
    assert orig.read_bytes() == b"posix-hardlink-content"
    assert target.read_bytes() == b"posix-hardlink-content"

    # If the shared inode is modified/corrupted, checksum_matches becomes False and warns user
    target.write_bytes(b"corrupted-shared-inode")
    j_bad = inspect_run_journal(runs)
    assert j_bad["incomplete"][0]["checksum_matches"] is False
    assert "checksum verification failed" in j_bad["incomplete"][0]["manual_instruction"]
