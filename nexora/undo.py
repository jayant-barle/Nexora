"""Undo engine for Nexora run logs."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from nexora.mover import atomic_move_no_replace, compute_sha256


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


def find_latest_active_run_log(runs_dir: Path) -> Path | None:
    """Find newest non-empty run_<ts>/run.log that has not already been undone."""
    if not runs_dir.exists():
        return None
    run_dirs = sorted(
        (d for d in runs_dir.iterdir() if d.is_dir() and d.name.startswith("run_")),
        key=lambda d: d.name,
        reverse=True,
    )
    for rdir in run_dirs:
        log_file = rdir / "run.log"
        if log_file.is_file() and not (rdir / "undone.json").exists():
            try:
                if log_file.stat().st_size > 0:
                    return log_file
            except OSError:
                continue
    return None


def _entry_key(entry: dict[str, Any]) -> str:
    return f"{entry.get('original', '')}|{entry.get('moved_to', '')}|{entry.get('sha256', '')}"


def undo_run(log_path: Path | str) -> dict[str, Any]:
    """Reverse a previous run from its log file (and journal recovery if needed).

    Processes moves in reverse order using atomic no-overwrite moves.
    Tracks per-entry recovery state in ``undo_state.json`` and only writes
    ``undone.json`` when every entry is verified restored (``status == "completed"``).
    Never deletes or overwrites any user files or folders.
    """
    log_file_path = Path(log_path)
    if not log_file_path.exists():
        raise FileNotFoundError(f"Run log does not exist: {log_path}")

    undone_path = log_file_path.parent / "undone.json"
    if undone_path.exists():
        raise RuntimeError("Undo refused: this run has already been undone (undone.json exists).")

    entries: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    with open(log_file_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rec = json.loads(line)
                entries.append(rec)
                seen_pairs.add((str(rec.get("original", "")), str(rec.get("moved_to", ""))))

    # Recover any moved/verified journal entries if a crash occurred before run.log was written,
    # and track unresolved hardlink/intent journal entries so partial runs are never marked complete.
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

    state_path = log_file_path.parent / "undo_state.json"
    entry_states: dict[str, str] = {}
    if state_path.is_file():
        try:
            saved = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(saved, dict) and isinstance(saved.get("entries"), dict):
                entry_states = {str(k): str(v) for k, v in saved["entries"].items()}
        except (OSError, json.JSONDecodeError):
            entry_states = {}

    restored_count = 0
    previously_restored = 0
    skipped_entries: list[dict[str, str]] = []
    missing_entries: list[dict[str, str]] = []
    mismatched_entries: list[dict[str, str]] = []
    stopped = False
    stop_reason = ""

    # Process in reverse order
    for entry in reversed(entries):
        ekey = _entry_key(entry)
        if entry_states.get(ekey) == "restored":
            previously_restored += 1
            continue

        orig_path = Path(entry["original"])
        moved_path = Path(entry["moved_to"])
        expected_sha = entry["sha256"]

        if not moved_path.exists():
            entry_states[ekey] = "missing"
            missing_entries.append({
                "moved_to": str(moved_path),
                "original": str(orig_path),
                "reason": "Moved file is missing on disk",
            })
            continue

        if orig_path.exists():
            entry_states[ekey] = "occupied"
            skipped_entries.append({
                "moved_to": str(moved_path),
                "original": str(orig_path),
                "reason": "Original destination path is already occupied",
            })
            continue

        try:
            orig_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_move_no_replace(moved_path, orig_path)
            restored_sha = compute_sha256(orig_path)
        except OSError as err:
            entry_states[ekey] = "failed"
            stopped = True
            stop_reason = f"Cannot restore {moved_path} to {orig_path}: {err}"
            break

        if restored_sha != expected_sha:
            entry_states[ekey] = "mismatched"
            mismatched_entries.append({
                "original": str(orig_path),
                "expected": expected_sha,
                "actual": restored_sha,
            })
            stopped = True
            stop_reason = (
                f"SHA-256 mismatch for restored file {orig_path} "
                f"(expected {expected_sha}, got {restored_sha}). Undo halted."
            )
            break

        entry_states[ekey] = "restored"
        restored_count += 1

    # Ensure every entry has a recorded state; any untouched entry after early break is unresolved
    for entry in entries:
        entry_states.setdefault(_entry_key(entry), "pending")

    unresolved_count = sum(1 for st in entry_states.values() if st != "restored") + len(unresolved_journal_entries)
    if unresolved_count == 0 and not stopped:
        status = "completed"
    elif stopped and mismatched_entries:
        status = "failed"
    elif stopped and restored_count == 0 and previously_restored == 0:
        status = "interrupted"
    else:
        status = "partial"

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

    with open(state_path, "w", encoding="utf-8") as sf:
        sf.write(json.dumps({"status": status, "entries": entry_states, "summary": summary}, indent=2))
        sf.flush()
        os.fsync(sf.fileno())

    if status == "completed":
        with open(undone_path, "w", encoding="utf-8") as uf:
            uf.write(json.dumps(summary, indent=2))
            uf.flush()
            os.fsync(uf.fileno())
    return summary
