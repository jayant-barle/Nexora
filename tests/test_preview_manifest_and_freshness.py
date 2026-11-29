"""Regression tests for Patch 1: Preview Manifest, Freshness & Conflicting Journal Rejection."""

from __future__ import annotations

import json
from pathlib import Path
import pytest

import nexora.plan
from nexora.mover import run_plan
from nexora.plan import PlannedMove, build_plan
from nexora.undo import inspect_run_journal
from nexora.web.bridge import NexoraBridgeApi


def test_preview_manifest_persisted_and_cleared_on_reject(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    (src / "nyc.jpg").write_bytes(b"photo-bytes")

    api = NexoraBridgeApi(runs_dir=runs)
    api.set_folders(str(src), str(dst))
    prev = api.build_preview()
    assert prev["ok"] is True
    assert prev["preview_id"]

    manifest_path = runs / "preview_manifest.json"
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["preview_id"] == prev["preview_id"]
    assert len(manifest["entries"]) == 1
    assert manifest["entries"][0]["expected_sha256"]

    assert api.reject_preview()["ok"] is True
    assert not manifest_path.exists()
    assert api.get_app_state()["preview_id"] is None


def test_run_plan_halts_when_source_modified_after_preview(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    f = src / "nyc.jpg"
    f.write_bytes(b"original-content")

    api = NexoraBridgeApi(runs_dir=runs)
    api.set_folders(str(src), str(dst))
    api.build_preview()

    # Mutate source file after preview
    f.write_bytes(b"tampered-content")
    res = run_plan(api._current_plan, runs / "run_1" / "run.log")
    assert res["stopped"] is True
    assert "changed since preview" in res["reason"]
    assert res["moved"] == 0
    assert f.exists()


def test_run_plan_revalidates_same_drive_before_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    f = src / "nyc.jpg"
    f.write_bytes(b"data")

    move = PlannedMove(source=f, target=dst / "nyc" / "nyc.jpg", folder="nyc", matched_by="name", size=4, status="ready")
    monkeypatch.setattr(nexora.plan, "is_same_drive", lambda _a, _b: False)

    res = run_plan([move], tmp_path / "runs" / "run.log")
    assert res["stopped"] is True
    assert "cross-drive" in res["reason"].lower()
    assert f.exists()


def test_stale_preview_id_and_group_mutation_block_approve(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    runs.mkdir()
    src.mkdir()
    dst.mkdir()
    f = src / "nyc.jpg"
    f.write_bytes(b"data")

    (runs / "faces.json").write_text(
        json.dumps({
            "schema_version": 3,
            "cache": {},
            "groups": [{"id": "g1", "name": "", "display_name": "Unnamed person 1", "faces": ["a:0", "a:1"]}],
            "unreadable": [],
            "dismissed_merges": [],
        }),
        encoding="utf-8",
    )

    api = NexoraBridgeApi(runs_dir=runs)
    api.set_folders(str(src), str(dst))
    prev = api.build_preview()

    # Wrong/stale preview_id is rejected cleanly
    bad = api.approve_move(confirmed=True, preview_id="stale_id")
    assert bad["ok"] is False
    assert "out of date" in bad["error"].lower()

    # Naming a person group invalidates the active preview
    assert api.name_group("g1", "Alice")["ok"] is True
    assert api.get_app_state()["has_active_plan"] is False
    assert api.approve_move(confirmed=True, preview_id=prev["preview_id"])["ok"] is False


def test_inspect_run_journal_rejects_conflicting_tx_id_records(tmp_path: Path) -> None:
    run_dir = tmp_path / "runs" / "run_conflict"
    run_dir.mkdir(parents=True)
    orig1 = str((tmp_path / "a.jpg").resolve())
    dest1 = str((tmp_path / "b.jpg").resolve())
    dest2 = str((tmp_path / "evil.jpg").resolve())

    lines = [
        json.dumps({"tx_id": "tx_1", "state": "intent_recorded", "original": orig1, "moved_to": dest1, "sha256": "aaa"}),
        json.dumps({"tx_id": "tx_1", "state": "moved", "original": orig1, "moved_to": dest2, "sha256": "bbb"}),
    ]
    (run_dir / "run.journal.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    info = inspect_run_journal(run_dir)
    assert info["corrupt_lines"] == 1
    assert len(info["conflicts"]) == 1
    assert info["transactions"][0]["moved_to"] == dest1
    assert info["transactions"][0]["sha256"] == "aaa"
