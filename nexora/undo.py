"""Undo engine for Nexora run logs."""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from nexora.mover import _write_sync_jsonl, atomic_move_no_replace, compute_sha256


def _write_sync_json(path: Path, payload: dict[str, Any]) -> None:
    """Write JSON atomically-flushed with os.fsync."""
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, indent=2))
        fh.flush()
        os.fsync(fh.fileno())


def _safe_unlink(path: Path) -> None:
    """Remove an internal state marker file if present (never used on user media)."""
    try:
        if path.is_file():
            path.unlink()
    except OSError:
        pass


def _is_valid_journal_path(raw: Any) -> bool:
    """Validate stored journal paths are non-empty absolute strings without null bytes."""
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        return False
    return Path(raw).is_absolute()


def inspect_run_journal(run_dir: Path | str) -> dict[str, Any]:
    """Read-only inspection of ``run.journal.jsonl`` for crash recovery diagnostics.

    Tolerates truncated trailing JSON lines (flagging ``corrupt_lines``),
    validates stored paths, and never automatically moves or deletes any file.
    """
    jpath = Path(run_dir) / "run.journal.jsonl"
    if not jpath.is_file():
        return {
            "exists": False,
            "transactions": [],
            "incomplete_count": 0,
            "corrupt_lines": 0,
            "conflicts": [],
            "incomplete": [],
        }

    tx_map: dict[str, dict[str, Any]] = {}
    corrupt_lines = 0
    conflicts: list[dict[str, Any]] = []
    for raw_line in jpath.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            corrupt_lines += 1
            continue
        if not isinstance(rec, dict) or not rec.get("tx_id") or not rec.get("state"):
            corrupt_lines += 1
            continue
        if not (_is_valid_journal_path(rec.get("original")) and _is_valid_journal_path(rec.get("moved_to"))):
            corrupt_lines += 1
            continue
        tx_id = str(rec["tx_id"])
        prev = tx_map.get(tx_id)
        if prev is not None:
            orig_conflict = rec.get("original") != prev.get("original")
            dest_conflict = rec.get("moved_to") != prev.get("moved_to")
            sha_conflict = bool(
                rec.get("sha256") and prev.get("sha256") and rec.get("sha256") != prev.get("sha256")
            )
            if orig_conflict or dest_conflict or sha_conflict:
                corrupt_lines += 1
                conflicts.append({"tx_id": tx_id, "reason": "conflicting_tx_id_record"})
                continue
        merged = {**(prev or {}), **rec}
        tx_map[tx_id] = merged

    incomplete: list[dict[str, Any]] = []
    for tx_id, rec in tx_map.items():
        state = rec.get("state")
        if state == "verified":
            continue
        orig_p = Path(rec["original"])
        moved_p = Path(rec["moved_to"])
        orig_exists = orig_p.exists()
        moved_exists = moved_p.exists()
        same_inode = False
        if orig_exists and moved_exists:
            try:
                same_inode = os.path.samefile(orig_p, moved_p)
            except OSError:
                same_inode = False

        checksum_matches = False
        manual_instruction = ""
        if orig_exists and moved_exists and same_inode:
            recovery_hint = "hardlink_unlink_incomplete"
            expected_sha = rec.get("sha256", "")
            if expected_sha:
                try:
                    checksum_matches = compute_sha256(moved_p) == expected_sha
                except OSError:
                    checksum_matches = False
            manual_instruction = (
                "Both paths share the same file data (hardlink). No data was lost. "
                "Verify the destination file, then manually remove one duplicate link before retrying."
                if checksum_matches
                else "Both paths share the same inode, but checksum verification failed or is missing. "
                "Inspect both files manually before removing either link."
            )
        elif orig_exists and moved_exists:
            recovery_hint = "both_exist_distinct"
            manual_instruction = "Both original and destination exist as separate files. Inspect manually."
        elif not orig_exists and moved_exists:
            recovery_hint = "moved_unlogged"
            manual_instruction = "File exists at destination only; run Undo to restore safely."
        elif orig_exists and not moved_exists:
            recovery_hint = "not_moved"
            manual_instruction = "File remained at original path; no move occurred."
        else:
            recovery_hint = "both_missing"
            manual_instruction = "Neither path exists on disk."

        incomplete.append({
            "tx_id": tx_id,
            "state": state,
            "original": rec["original"],
            "moved_to": rec["moved_to"],
            "sha256": rec.get("sha256", ""),
            "original_exists": orig_exists,
            "moved_to_exists": moved_exists,
            "same_inode": same_inode,
            "checksum_matches": checksum_matches,
            "recovery_hint": recovery_hint,
            "manual_instruction": manual_instruction,
        })

    return {
        "exists": True,
        "transactions": list(tx_map.values()),
        "incomplete_count": len(incomplete),
        "corrupt_lines": corrupt_lines,
        "conflicts": conflicts,
        "incomplete": incomplete,
    }


def _has_active_journal_moves(run_dir: Path) -> bool:
    """Return True if run.journal.jsonl records at least one moved/verified file."""
    jpath = run_dir / "run.journal.jsonl"
    if not jpath.is_file():
        return False
    info = inspect_run_journal(run_dir)
    return any(
        rec.get("state") in ("moved", "verified") and rec.get("sha256")
        for rec in info.get("transactions", [])
    )


def find_latest_active_run_log(runs_dir: Path) -> Path | None:
    """Find newest non-empty run_<ts>/run.log (or journal-recoverable run) not currently undone."""
    if not runs_dir.exists():
        return None
    run_dirs = sorted(
        (d for d in runs_dir.iterdir() if d.is_dir() and d.name.startswith("run_")),
        key=lambda d: d.name,
        reverse=True,
    )
    for rdir in run_dirs:
        if (rdir / "undone.json").exists():
            continue
        log_file = rdir / "run.log"
        if log_file.is_file():
            try:
                if log_file.stat().st_size > 0:
                    return log_file
            except OSError:
                continue
        if _has_active_journal_moves(rdir):
            return log_file
    return None


def find_latest_redo_run(runs_dir: Path) -> Path | None:
    """Find newest run_<ts>/run.log that is currently undone or has a resumable partial redo."""
    if not runs_dir.exists():
        return None
    run_dirs = sorted(
        (d for d in runs_dir.iterdir() if d.is_dir() and d.name.startswith("run_")),
        key=lambda d: d.name,
        reverse=True,
    )
    for rdir in run_dirs:
        redo_state_path = rdir / "redo_state.json"
        redo_resumable = False
        if redo_state_path.is_file():
            try:
                rdata = json.loads(redo_state_path.read_text(encoding="utf-8"))
                redo_resumable = rdata.get("status") in ("partial", "interrupted", "failed")
            except (OSError, json.JSONDecodeError):
                redo_resumable = False
        if (rdir / "undone.json").is_file() or redo_resumable:
            if not (rdir / "redone.json").is_file() or redo_resumable:
                return rdir / "run.log"
    return None


def _entry_key(entry: dict[str, Any]) -> str:
    return f"{entry.get('original', '')}|{entry.get('moved_to', '')}|{entry.get('sha256', '')}"


def _read_json_dict(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _load_run_entries(log_file_path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Load canonical move entries from run.log and run.journal.jsonl (legacy-compatible)."""
    entries: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    if log_file_path.is_file():
        with open(log_file_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    rec = json.loads(line)
                    entries.append(rec)
                    seen_pairs.add((str(rec.get("original", "")), str(rec.get("moved_to", ""))))

    journal_info = inspect_run_journal(log_file_path.parent)
    unresolved_journal_entries: list[dict[str, Any]] = []
    for jrec in journal_info.get("transactions", []):
        jstate = jrec.get("state")
        if jstate in ("moved", "verified") and jrec.get("sha256"):
            pair = (str(jrec["original"]), str(jrec["moved_to"]))
            if pair not in seen_pairs:
                entries.append({
                    "original": jrec["original"],
                    "moved_to": jrec["moved_to"],
                    "sha256": jrec["sha256"],
                    "timestamp": jrec.get("timestamp", ""),
                })
                seen_pairs.add(pair)
    for inc in journal_info.get("incomplete", []):
        if inc.get("recovery_hint") == "hardlink_unlink_incomplete":
            unresolved_journal_entries.append(inc)
    return entries, unresolved_journal_entries, journal_info


def get_run_lifecycle_state(run_dir: Path | str) -> dict[str, Any]:
    """Return explicit lifecycle state and capabilities for a run_<ts> directory.

    Possible ``state`` values:
    ``completed``, ``undone``, ``redo_available``, ``redone``,
    ``partial``, ``interrupted``, ``failed``.
    """
    rdir = Path(run_dir)
    undo_state = _read_json_dict(rdir / "undo_state.json")
    redo_state = _read_json_dict(rdir / "redo_state.json")
    undone_info = _read_json_dict(rdir / "undone.json")
    redone_info = _read_json_dict(rdir / "redone.json")
    j_info = inspect_run_journal(rdir)

    if undo_state and undo_state.get("status") in ("partial", "interrupted", "failed"):
        state = str(undo_state["status"])
        can_undo = True
        can_redo = False
        last_summary = undo_state.get("summary")
    elif redo_state and redo_state.get("status") in ("partial", "interrupted", "failed"):
        state = str(redo_state["status"])
        can_undo = False
        can_redo = True
        last_summary = redo_state.get("summary")
    elif undone_info is not None:
        state = "redo_available"
        can_undo = False
        can_redo = True
        last_summary = undone_info
    elif redone_info is not None:
        state = "redone"
        can_undo = True
        can_redo = False
        last_summary = redone_info
    else:
        state = "completed"
        can_undo = True
        can_redo = False
        last_summary = None

    return {
        "state": state,
        "can_undo": can_undo,
        "can_redo": can_redo,
        "undone": undone_info is not None,
        "redone": redone_info is not None,
        "restored_count": int((undone_info or {}).get("restored", 0) or (undo_state or {}).get("summary", {}).get("restored", 0)),
        "redone_count": int((redone_info or {}).get("redone", 0) or (redo_state or {}).get("summary", {}).get("redone", 0)),
        "journal_incomplete_count": j_info.get("incomplete_count", 0),
        "journal_corrupt_lines": j_info.get("corrupt_lines", 0),
        "last_summary": last_summary,
    }


def _compute_terminal_status(
    *,
    unresolved_count: int,
    stopped: bool,
    mismatched_entries: list[dict[str, str]],
    done_count: int,
    previously_done: int,
) -> str:
    if unresolved_count == 0 and not stopped:
        return "completed"
    if stopped and mismatched_entries:
        return "failed"
    if stopped and done_count == 0 and previously_done == 0:
        return "interrupted"
    return "partial"


def undo_run(
    log_path: Path | str,
    *,
    progress_cb: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Reverse a previous run from its log file (and journal recovery if needed).

    Processes moves in reverse order using atomic no-overwrite moves.
    Writes an append-only ``undo.journal.jsonl`` and updates ``undo_state.json``
    incrementally per file so interrupted runs resume safely. Only writes
    ``undone.json`` when every entry is verified restored (``status == "completed"``).
    Never deletes or overwrites any user files or folders.
    """
    log_file_path = Path(log_path)
    run_dir = log_file_path.parent
    if not log_file_path.exists() and not _has_active_journal_moves(run_dir):
        raise FileNotFoundError(f"Run log does not exist: {log_path}")

    undone_path = run_dir / "undone.json"
    if undone_path.exists():
        raise RuntimeError("Undo refused: this run has already been undone (undone.json exists).")

    entries, unresolved_journal_entries, _ = _load_run_entries(log_file_path)

    state_path = run_dir / "undo_state.json"
    undo_journal_path = run_dir / "undo.journal.jsonl"
    entry_states: dict[str, str] = {}
    saved = _read_json_dict(state_path)
    if saved and isinstance(saved.get("entries"), dict):
        entry_states = {str(k): str(v) for k, v in saved["entries"].items()}

    restored_count = 0
    previously_restored = 0
    skipped_entries: list[dict[str, str]] = []
    missing_entries: list[dict[str, str]] = []
    mismatched_entries: list[dict[str, str]] = []
    stopped = False
    stop_reason = ""
    total_entries = len(entries)

    def _persist_undo_state(cur_status: str, cur_summary: dict[str, Any]) -> None:
        _write_sync_json(state_path, {"status": cur_status, "entries": entry_states, "summary": cur_summary})

    with open(undo_journal_path, "a", encoding="utf-8") as ujournal:
        for idx, entry in enumerate(reversed(entries)):
            ekey = _entry_key(entry)
            if entry_states.get(ekey) == "restored":
                previously_restored += 1
                if progress_cb:
                    progress_cb(idx + 1, total_entries)
                continue

            orig_path = Path(entry["original"])
            moved_path = Path(entry["moved_to"])
            expected_sha = str(entry.get("sha256", ""))
            tx_id = uuid.uuid4().hex[:12]

            if not moved_path.exists():
                entry_states[ekey] = "missing"
                missing_entries.append({
                    "moved_to": str(moved_path),
                    "original": str(orig_path),
                    "reason": "Moved file is missing on disk",
                })
                if progress_cb:
                    progress_cb(idx + 1, total_entries)
                continue

            if orig_path.exists():
                entry_states[ekey] = "occupied"
                skipped_entries.append({
                    "moved_to": str(moved_path),
                    "original": str(orig_path),
                    "reason": "Original destination path is already occupied",
                })
                if progress_cb:
                    progress_cb(idx + 1, total_entries)
                continue

            try:
                if expected_sha:
                    pre_sha = compute_sha256(moved_path)
                    if pre_sha != expected_sha:
                        entry_states[ekey] = "mismatched"
                        mismatched_entries.append({
                            "original": str(orig_path),
                            "expected": expected_sha,
                            "actual": pre_sha,
                        })
                        _write_sync_jsonl(ujournal, {
                            "tx_id": tx_id,
                            "state": "checksum_mismatch",
                            "original": str(orig_path),
                            "moved_to": str(moved_path),
                            "expected_sha256": expected_sha,
                            "actual_sha256": pre_sha,
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                        })
                        stopped = True
                        stop_reason = (
                            f"SHA-256 mismatch before restoring {moved_path} "
                            f"(expected {expected_sha}, got {pre_sha}). Undo halted."
                        )
                        break

                _write_sync_jsonl(ujournal, {
                    "tx_id": tx_id,
                    "state": "intent_recorded",
                    "original": str(orig_path),
                    "moved_to": str(moved_path),
                    "sha256": expected_sha,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                })
                orig_path.parent.mkdir(parents=True, exist_ok=True)
                atomic_move_no_replace(moved_path, orig_path)
                restored_sha = compute_sha256(orig_path)
            except OSError as err:
                entry_states[ekey] = "failed"
                try:
                    _write_sync_jsonl(ujournal, {
                        "tx_id": tx_id,
                        "state": "failed",
                        "original": str(orig_path),
                        "moved_to": str(moved_path),
                        "error": str(err),
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    })
                except OSError:
                    pass
                stopped = True
                stop_reason = f"Cannot restore {moved_path} to {orig_path}: {err}"
                break

            if expected_sha and restored_sha != expected_sha:
                entry_states[ekey] = "mismatched"
                mismatched_entries.append({
                    "original": str(orig_path),
                    "expected": expected_sha,
                    "actual": restored_sha,
                })
                _write_sync_jsonl(ujournal, {
                    "tx_id": tx_id,
                    "state": "checksum_mismatch",
                    "original": str(orig_path),
                    "moved_to": str(moved_path),
                    "expected_sha256": expected_sha,
                    "actual_sha256": restored_sha,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                })
                stopped = True
                stop_reason = (
                    f"SHA-256 mismatch for restored file {orig_path} "
                    f"(expected {expected_sha}, got {restored_sha}). Undo halted."
                )
                break

            entry_states[ekey] = "restored"
            restored_count += 1
            _write_sync_jsonl(ujournal, {
                "tx_id": tx_id,
                "state": "restored",
                "original": str(orig_path),
                "moved_to": str(moved_path),
                "sha256": restored_sha,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })
            _persist_undo_state("partial", {"restored": restored_count, "previously_restored": previously_restored})
            if progress_cb:
                progress_cb(idx + 1, total_entries)

    for entry in entries:
        entry_states.setdefault(_entry_key(entry), "pending")

    unresolved_count = sum(1 for st in entry_states.values() if st != "restored") + len(unresolved_journal_entries)
    status = _compute_terminal_status(
        unresolved_count=unresolved_count,
        stopped=stopped,
        mismatched_entries=mismatched_entries,
        done_count=restored_count,
        previously_done=previously_restored,
    )

    summary = {
        "status": status,
        "undone_at": datetime.now(timezone.utc).isoformat(),
        "log_path": str(log_file_path.resolve()),
        "restored": restored_count,
        "previously_restored": previously_restored,
        "unresolved": unresolved_count,
        "skipped": len(skipped_entries),
        "missing": len(missing_entries),
        "mismatched": len(mismatched_entries),
        "stopped": stopped,
        "reason": stop_reason,
        "skipped_entries": skipped_entries,
        "missing_entries": missing_entries,
        "mismatched_entries": mismatched_entries,
    }

    _persist_undo_state(status, summary)

    if status == "completed":
        _write_sync_json(undone_path, summary)
        _safe_unlink(run_dir / "redone.json")
        _safe_unlink(run_dir / "redo_state.json")
    return summary


def redo_run(
    log_path: Path | str,
    *,
    progress_cb: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Re-apply an undone organization run using the original run log/journal as truth.

    Restores files from their original paths back to their organized destinations
    with same-drive validation, SHA-256 verification before and after moving,
    atomic no-overwrite moves, and a separate ``redo.journal.jsonl`` + ``redo_state.json``.
    """
    from nexora.plan import is_same_drive

    log_file_path = Path(log_path)
    run_dir = log_file_path.parent
    if not log_file_path.exists() and not _has_active_journal_moves(run_dir):
        raise FileNotFoundError(f"Run log does not exist: {log_path}")

    undone_path = run_dir / "undone.json"
    redone_path = run_dir / "redone.json"
    redo_state_path = run_dir / "redo_state.json"
    saved_redo = _read_json_dict(redo_state_path)
    redo_resumable = bool(saved_redo and saved_redo.get("status") in ("partial", "interrupted", "failed"))

    if redone_path.exists() and not undone_path.exists() and not redo_resumable:
        raise RuntimeError("Redo refused: this run has already been redone (redone.json exists).")
    if not undone_path.exists() and not redo_resumable:
        raise RuntimeError("Redo refused: this run has not been undone.")

    entries, unresolved_journal_entries, _ = _load_run_entries(log_file_path)
    redo_journal_path = run_dir / "redo.journal.jsonl"
    entry_states: dict[str, str] = {}
    if saved_redo and isinstance(saved_redo.get("entries"), dict):
        entry_states = {str(k): str(v) for k, v in saved_redo["entries"].items()}

    redone_count = 0
    previously_redone = 0
    skipped_entries: list[dict[str, str]] = []
    missing_entries: list[dict[str, str]] = []
    mismatched_entries: list[dict[str, str]] = []
    stopped = False
    stop_reason = ""
    total_entries = len(entries)

    def _persist_redo_state(cur_status: str, cur_summary: dict[str, Any]) -> None:
        _write_sync_json(redo_state_path, {"status": cur_status, "entries": entry_states, "summary": cur_summary})

    with open(redo_journal_path, "a", encoding="utf-8") as rjournal:
        for idx, entry in enumerate(entries):
            ekey = _entry_key(entry)
            if entry_states.get(ekey) == "redone":
                previously_redone += 1
                if progress_cb:
                    progress_cb(idx + 1, total_entries)
                continue

            orig_path = Path(entry["original"])
            moved_path = Path(entry["moved_to"])
            expected_sha = str(entry.get("sha256", ""))
            tx_id = uuid.uuid4().hex[:12]

            if not orig_path.exists():
                entry_states[ekey] = "missing"
                missing_entries.append({
                    "original": str(orig_path),
                    "moved_to": str(moved_path),
                    "reason": "Original source file is missing on disk",
                })
                if progress_cb:
                    progress_cb(idx + 1, total_entries)
                continue

            if moved_path.exists():
                entry_states[ekey] = "occupied"
                skipped_entries.append({
                    "original": str(orig_path),
                    "moved_to": str(moved_path),
                    "reason": "Organized destination path is already occupied",
                })
                if progress_cb:
                    progress_cb(idx + 1, total_entries)
                continue

            if not is_same_drive(orig_path, moved_path):
                entry_states[ekey] = "failed"
                stopped = True
                stop_reason = f"Refused cross-drive redo: {orig_path} -> {moved_path}"
                break

            try:
                src_sha = compute_sha256(orig_path)
                if expected_sha and src_sha != expected_sha:
                    entry_states[ekey] = "mismatched"
                    mismatched_entries.append({
                        "original": str(orig_path),
                        "expected": expected_sha,
                        "actual": src_sha,
                    })
                    _write_sync_jsonl(rjournal, {
                        "tx_id": tx_id,
                        "state": "checksum_mismatch",
                        "original": str(orig_path),
                        "moved_to": str(moved_path),
                        "expected_sha256": expected_sha,
                        "actual_sha256": src_sha,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    })
                    stopped = True
                    stop_reason = (
                        f"SHA-256 mismatch before redo for {orig_path} "
                        f"(expected {expected_sha}, got {src_sha}). Redo halted."
                    )
                    break

                _write_sync_jsonl(rjournal, {
                    "tx_id": tx_id,
                    "state": "intent_recorded",
                    "original": str(orig_path),
                    "moved_to": str(moved_path),
                    "sha256": src_sha,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                })
                moved_path.parent.mkdir(parents=True, exist_ok=True)
                atomic_move_no_replace(orig_path, moved_path)
                dst_sha = compute_sha256(moved_path)
            except OSError as err:
                entry_states[ekey] = "failed"
                try:
                    _write_sync_jsonl(rjournal, {
                        "tx_id": tx_id,
                        "state": "failed",
                        "original": str(orig_path),
                        "moved_to": str(moved_path),
                        "error": str(err),
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    })
                except OSError:
                    pass
                stopped = True
                stop_reason = f"Cannot redo move {orig_path} -> {moved_path}: {err}"
                break

            expected_check = expected_sha or src_sha
            if dst_sha != expected_check:
                entry_states[ekey] = "mismatched"
                mismatched_entries.append({
                    "moved_to": str(moved_path),
                    "expected": expected_check,
                    "actual": dst_sha,
                })
                _write_sync_jsonl(rjournal, {
                    "tx_id": tx_id,
                    "state": "checksum_mismatch",
                    "original": str(orig_path),
                    "moved_to": str(moved_path),
                    "expected_sha256": expected_check,
                    "actual_sha256": dst_sha,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                })
                stopped = True
                stop_reason = (
                    f"SHA-256 mismatch after redo for {moved_path} "
                    f"(expected {expected_check}, got {dst_sha}). Redo halted."
                )
                break

            entry_states[ekey] = "redone"
            redone_count += 1
            _write_sync_jsonl(rjournal, {
                "tx_id": tx_id,
                "state": "redone",
                "original": str(orig_path),
                "moved_to": str(moved_path),
                "sha256": dst_sha,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })
            _persist_redo_state("partial", {"redone": redone_count, "previously_redone": previously_redone})
            if progress_cb:
                progress_cb(idx + 1, total_entries)

    for entry in entries:
        entry_states.setdefault(_entry_key(entry), "pending")

    unresolved_count = sum(1 for st in entry_states.values() if st != "redone") + len(unresolved_journal_entries)
    status = _compute_terminal_status(
        unresolved_count=unresolved_count,
        stopped=stopped,
        mismatched_entries=mismatched_entries,
        done_count=redone_count,
        previously_done=previously_redone,
    )

    summary = {
        "status": status,
        "redone_at": datetime.now(timezone.utc).isoformat(),
        "log_path": str(log_file_path.resolve()),
        "redone": redone_count,
        "previously_redone": previously_redone,
        "unresolved": unresolved_count,
        "skipped": len(skipped_entries),
        "missing": len(missing_entries),
        "mismatched": len(mismatched_entries),
        "stopped": stopped,
        "reason": stop_reason,
        "skipped_entries": skipped_entries,
        "missing_entries": missing_entries,
        "mismatched_entries": mismatched_entries,
    }

    _persist_redo_state(status, summary)

    if status == "completed":
        _write_sync_json(redone_path, summary)
        _safe_unlink(undone_path)
        _safe_unlink(run_dir / "undo_state.json")
    return summary
