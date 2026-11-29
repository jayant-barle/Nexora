"""Verified file mover for Nexora with SHA-256 verification and audit logging."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from nexora.plan import PlannedMove


def atomic_move_no_replace(
    src: Path | str,
    dst: Path | str,
    *,
    platform_name: str | None = None,
) -> None:
    """Atomically move `src` to `dst` without ever overwriting an existing destination.

    On Windows, calls ``MoveFileExW(src, dst, 0)`` (neither
    ``MOVEFILE_REPLACE_EXISTING`` nor ``MOVEFILE_COPY_ALLOWED`` is set), so an
    existing destination or cross-volume move fails atomically at the OS level.
    On POSIX, uses ``os.link`` + ``os.unlink`` so existing destinations fail
    atomically with ``FileExistsError`` instead of racing on ``exists()``.
    """
    src_path = Path(src)
    dst_path = Path(dst)
    active_os = platform_name if platform_name is not None else os.name
    if active_os == "nt":
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        move_file_ex = kernel32.MoveFileExW
        move_file_ex.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
        move_file_ex.restype = wintypes.BOOL
        ok = move_file_ex(str(src_path), str(dst_path), 0)
        if not ok:
            err_code = ctypes.get_last_error()
            raise ctypes.WinError(err_code)
        return

    # POSIX: atomic hard-link creation followed by unlinking original path.
    os.link(src_path, dst_path)
    os.unlink(src_path)


def _write_sync_jsonl(handle: Any, record: dict[str, Any]) -> None:
    """Append one JSON line, flush Python buffers, and fsync the file descriptor."""
    handle.write(json.dumps(record) + "\n")
    handle.flush()
    os.fsync(handle.fileno())


def compute_sha256(path: Path | str) -> str:
    """Compute the SHA-256 hash of a file reading in 1 MB chunks."""
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            hasher.update(chunk)
    return hasher.hexdigest()


def format_size(size_bytes: int) -> str:
    """Format byte size for human display (KB, MB, GB)."""
    kb = size_bytes / 1024.0
    if kb < 1024.0:
        return f"{kb:.1f} KB"
    mb = kb / 1024.0
    if mb < 1024.0:
        return f"{mb:.1f} MB"
    gb = mb / 1024.0
    return f"{gb:.1f} GB"


def create_unique_run_folder(runs_dir: Path) -> Path:
    """Create a unique run_<YYYYMMDD_HHMMSS>[_N] folder path under runs_dir."""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_folder = runs_dir / f"run_{timestamp}"
    suffix = 1
    while run_folder.exists():
        run_folder = runs_dir / f"run_{timestamp}_{suffix}"
        suffix += 1
    return run_folder


def run_plan(plan: list[PlannedMove], log_path: Path | str) -> dict[str, Any]:
    """Execute planned moves in order with a durable journal and atomic no-overwrite moves.

    Writes an append-only ``run.journal.jsonl`` alongside ``log_path`` with
    per-file states (``intent_recorded`` -> ``moved`` -> ``verified``), flushed
    and fsync-ed around every move. Never deletes or overwrites any file.
    """
    log_file_path = Path(log_path)
    log_file_path.parent.mkdir(parents=True, exist_ok=True)
    journal_path = log_file_path.parent / "run.journal.jsonl"

    moved_count = 0
    skipped_count = 0
    refused_count = 0

    with (
        open(log_file_path, "a", encoding="utf-8") as log_file,
        open(journal_path, "a", encoding="utf-8") as journal_file,
    ):
        for move in plan:
            if move.status == "skipped":
                skipped_count += 1
                continue
            if move.status == "refused":
                refused_count += 1
                continue
            if move.status != "ready":
                continue

            tx_id = uuid.uuid4().hex[:12]
            try:
                # a. Revalidate source, destination, and same-drive status immediately before moving
                from nexora.plan import is_same_drive

                if not move.source.is_file():
                    return {
                        "moved": moved_count,
                        "skipped": skipped_count,
                        "refused": refused_count,
                        "stopped": True,
                        "reason": f"Source file missing before move: {move.source}",
                    }
                if not is_same_drive(move.source, move.target):
                    return {
                        "moved": moved_count,
                        "skipped": skipped_count,
                        "refused": refused_count,
                        "stopped": True,
                        "reason": f"Refused cross-drive move before execution: {move.source} -> {move.target}",
                    }
                if move.target.exists():
                    return {
                        "moved": moved_count,
                        "skipped": skipped_count,
                        "refused": refused_count,
                        "stopped": True,
                        "reason": f"Destination already exists before move: {move.target}",
                    }

                # b. Compute the SHA-256 of the source and verify against preview expectation if set
                src_sha = compute_sha256(move.source)
                if move.expected_sha256 and src_sha != move.expected_sha256:
                    return {
                        "moved": moved_count,
                        "skipped": skipped_count,
                        "refused": refused_count,
                        "stopped": True,
                        "reason": (
                            f"Source file changed since preview for {move.source} "
                            f"(expected {move.expected_sha256}, got {src_sha}). Run halted."
                        ),
                    }
                orig_abs = str(move.source.resolve())
                target_abs = str(move.target.resolve())

                _write_sync_jsonl(
                    journal_file,
                    {
                        "tx_id": tx_id,
                        "state": "intent_recorded",
                        "original": orig_abs,
                        "moved_to": target_abs,
                        "sha256": src_sha,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    },
                )

                # c. Ensure target folder exists and move atomically without overwrite
                move.target.parent.mkdir(parents=True, exist_ok=True)
                atomic_move_no_replace(move.source, move.target)

                # d. Record movement in journal and run.log immediately (both fsynced)
                moved_ts = datetime.now(timezone.utc).isoformat()
                _write_sync_jsonl(
                    journal_file,
                    {
                        "tx_id": tx_id,
                        "state": "moved",
                        "original": orig_abs,
                        "moved_to": target_abs,
                        "sha256": src_sha,
                        "timestamp": moved_ts,
                    },
                )
                entry = {
                    "original": orig_abs,
                    "moved_to": target_abs,
                    "sha256": src_sha,
                    "timestamp": moved_ts,
                }
                _write_sync_jsonl(log_file, entry)
                moved_count += 1

                # e. Compute the SHA-256 of the target and verify integrity
                target_sha = compute_sha256(move.target)
                if target_sha != src_sha:
                    _write_sync_jsonl(
                        journal_file,
                        {
                            "tx_id": tx_id,
                            "state": "checksum_mismatch",
                            "original": orig_abs,
                            "moved_to": target_abs,
                            "expected_sha256": src_sha,
                            "actual_sha256": target_sha,
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                        },
                    )
                    return {
                        "moved": moved_count,
                        "skipped": skipped_count,
                        "refused": refused_count,
                        "stopped": True,
                        "reason": (
                            f"SHA-256 mismatch for moved file {move.target} "
                            f"(expected {src_sha}, got {target_sha}). Run halted."
                        ),
                    }

                _write_sync_jsonl(
                    journal_file,
                    {
                        "tx_id": tx_id,
                        "state": "verified",
                        "original": orig_abs,
                        "moved_to": target_abs,
                        "sha256": src_sha,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    },
                )
            except OSError as err:
                try:
                    _write_sync_jsonl(
                        journal_file,
                        {
                            "tx_id": tx_id,
                            "state": "failed",
                            "original": str(move.source),
                            "moved_to": str(move.target),
                            "error": str(err),
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                        },
                    )
                except OSError:
                    pass
                return {
                    "moved": moved_count,
                    "skipped": skipped_count,
                    "refused": refused_count,
                    "stopped": True,
                    "reason": f"Cannot move {move.source}: {err}",
                }

    return {
        "moved": moved_count,
        "skipped": skipped_count,
        "refused": refused_count,
        "stopped": False,
        "reason": "",
    }
