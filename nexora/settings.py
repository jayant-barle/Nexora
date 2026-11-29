"""Shared persistent settings for Nexora (stored in <runs dir>/settings.json)."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from nexora.faces.groups import get_runs_dir

DEFAULT_SETTINGS: dict[str, Any] = {
    "face_recognition_enabled": True,
}


def get_settings_path(runs_dir: Path | None = None) -> Path:
    """Return the path to settings.json inside runs_dir (default: get_runs_dir())."""
    base = Path(runs_dir) if runs_dir is not None else get_runs_dir()
    return base / "settings.json"


def load_settings(runs_dir: Path | None = None) -> dict[str, Any]:
    """Load settings from <runs dir>/settings.json, defaulting safely on any error."""
    result = dict(DEFAULT_SETTINGS)
    settings_path = get_settings_path(runs_dir)
    try:
        if not settings_path.is_file():
            return result
        raw = json.loads(settings_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("face_recognition_enabled"), bool):
            result["face_recognition_enabled"] = raw["face_recognition_enabled"]
    except Exception:
        return dict(DEFAULT_SETTINGS)
    return result


def save_settings(settings: dict[str, Any], runs_dir: Path | None = None) -> Path:
    """Atomically write settings to <runs dir>/settings.json using temp file + os.replace."""
    settings_path = get_settings_path(runs_dir)
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "face_recognition_enabled": bool(settings.get("face_recognition_enabled", True)),
    }

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(settings_path.parent),
            prefix="settings.",
            suffix=".tmp",
            delete=False,
        ) as tf:
            tmp_path = Path(tf.name)
            tf.write(json.dumps(payload, indent=2) + "\n")
            tf.flush()
            os.fsync(tf.fileno())
        os.replace(tmp_path, settings_path)
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return settings_path


def is_face_recognition_enabled(runs_dir: Path | None = None) -> bool:
    """Return True if face recognition is enabled in settings.json."""
    return bool(load_settings(runs_dir).get("face_recognition_enabled", True))


def set_face_recognition_enabled(enabled: bool, runs_dir: Path | None = None) -> bool:
    """Persist the face_recognition_enabled flag and return the saved boolean."""
    val = bool(enabled)
    data = load_settings(runs_dir)
    data["face_recognition_enabled"] = val
    save_settings(data, runs_dir=runs_dir)
    return val
