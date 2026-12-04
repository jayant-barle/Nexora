"""Shared persistent settings for Nexora (stored in <runs dir>/settings.json)."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from nexora.faces.groups import get_runs_dir

_SETTINGS_LOCK = threading.RLock()

DEFAULT_SETTINGS: dict[str, Any] = {
    "face_recognition_enabled": True,
}

VALID_EXPLORER_FILE_TYPES: tuple[str, ...] = ("all", "image", "video", "other")
DEFAULT_EXPLORER_VIEW_PREFERENCES: dict[str, Any] = {
    "file_type": "all",
}


def _sanitize_explorer_view_prefs(raw: Any) -> dict[str, Any]:
    prefs = dict(DEFAULT_EXPLORER_VIEW_PREFERENCES)
    if isinstance(raw, dict):
        ft = raw.get("file_type")
        if isinstance(ft, str) and ft in VALID_EXPLORER_FILE_TYPES:
            prefs["file_type"] = ft
    return prefs


def get_settings_path(runs_dir: Path | None = None) -> Path:
    """Return the path to settings.json inside runs_dir (default: get_runs_dir())."""
    base = Path(runs_dir) if runs_dir is not None else get_runs_dir()
    return base / "settings.json"


def _clean_folder_string(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    cleaned = raw.strip()
    if not cleaned or "\x00" in cleaned:
        return ""
    return cleaned


def load_settings(runs_dir: Path | None = None) -> dict[str, Any]:
    """Load settings from <runs dir>/settings.json, defaulting safely on any error."""
    with _SETTINGS_LOCK:
        result = dict(DEFAULT_SETTINGS)
        settings_path = get_settings_path(runs_dir)
        try:
            if not settings_path.is_file():
                return result
            raw = json.loads(settings_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                if isinstance(raw.get("face_recognition_enabled"), bool):
                    result["face_recognition_enabled"] = raw["face_recognition_enabled"]
                if isinstance(raw.get("remember_last_folder"), bool):
                    result["remember_last_folder"] = raw["remember_last_folder"]
                if "explorer_last_folder" in raw:
                    result["explorer_last_folder"] = _clean_folder_string(raw.get("explorer_last_folder"))
                if "explorer_view_preferences" in raw:
                    result["explorer_view_preferences"] = _sanitize_explorer_view_prefs(
                        raw.get("explorer_view_preferences")
                    )
        except Exception:
            return dict(DEFAULT_SETTINGS)
        return result


def save_settings(settings: dict[str, Any], runs_dir: Path | None = None) -> Path:
    """Atomically write settings to <runs dir>/settings.json using temp file + os.replace."""
    with _SETTINGS_LOCK:
        settings_path = get_settings_path(runs_dir)
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        existing = load_settings(runs_dir)
        payload: dict[str, Any] = {
            "face_recognition_enabled": bool(settings.get("face_recognition_enabled", existing.get("face_recognition_enabled", True))),
        }
        if "remember_last_folder" in settings or "remember_last_folder" in existing:
            remember = bool(settings.get("remember_last_folder", existing.get("remember_last_folder", True)))
            payload["remember_last_folder"] = remember
            raw_folder = settings.get("explorer_last_folder", existing.get("explorer_last_folder", ""))
            payload["explorer_last_folder"] = _clean_folder_string(raw_folder) if remember else ""
        elif "explorer_last_folder" in settings:
            payload["remember_last_folder"] = True
            payload["explorer_last_folder"] = _clean_folder_string(settings.get("explorer_last_folder"))

        if "explorer_view_preferences" in settings or "explorer_view_preferences" in existing:
            raw_vp = settings.get("explorer_view_preferences", existing.get("explorer_view_preferences"))
            payload["explorer_view_preferences"] = _sanitize_explorer_view_prefs(raw_vp)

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
    with _SETTINGS_LOCK:
        val = bool(enabled)
        data = load_settings(runs_dir)
        data["face_recognition_enabled"] = val
        save_settings(data, runs_dir=runs_dir)
        return val


def is_remember_last_folder_enabled(runs_dir: Path | None = None) -> bool:
    """Return True if File Explorer Remember Last Folder is enabled."""
    return bool(load_settings(runs_dir).get("remember_last_folder", True))


def set_remember_last_folder_enabled(enabled: bool, runs_dir: Path | None = None) -> bool:
    """Persist remember_last_folder; clears explorer_last_folder when disabled."""
    with _SETTINGS_LOCK:
        val = bool(enabled)
        data = load_settings(runs_dir)
        data["remember_last_folder"] = val
        if not val:
            data["explorer_last_folder"] = ""
        save_settings(data, runs_dir=runs_dir)
        return val


def get_explorer_last_folder(runs_dir: Path | None = None) -> str:
    """Return the remembered File Explorer folder path if enabled, else ''."""
    data = load_settings(runs_dir)
    if not data.get("remember_last_folder", True):
        return ""
    return _clean_folder_string(data.get("explorer_last_folder"))


def set_explorer_last_folder(folder_path: str, runs_dir: Path | None = None) -> str:
    """Persist File Explorer's last opened folder only when remember_last_folder is ON."""
    with _SETTINGS_LOCK:
        data = load_settings(runs_dir)
        if not data.get("remember_last_folder", True):
            return ""
        cleaned = _clean_folder_string(folder_path)
        data["remember_last_folder"] = True
        data["explorer_last_folder"] = cleaned
        save_settings(data, runs_dir=runs_dir)
        return cleaned


def get_explorer_view_preferences(runs_dir: Path | None = None) -> dict[str, Any]:
    """Return sanitized File Explorer view preferences without modifying other settings."""
    data = load_settings(runs_dir)
    return _sanitize_explorer_view_prefs(data.get("explorer_view_preferences"))


def set_explorer_view_preferences(
    prefs: dict[str, Any] | None,
    runs_dir: Path | None = None,
) -> dict[str, Any]:
    """Persist File Explorer view preferences atomically without altering folder settings."""
    with _SETTINGS_LOCK:
        data = load_settings(runs_dir)
        sanitized = _sanitize_explorer_view_prefs(prefs)
        data["explorer_view_preferences"] = sanitized
        save_settings(data, runs_dir=runs_dir)
        return dict(sanitized)
