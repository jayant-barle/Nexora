"""Regression tests for subtle UI transitions and micro-interactions."""

from __future__ import annotations

from pathlib import Path

from nexora.web.app import create_web_app
from nexora.web.bridge import NexoraBridgeApi


def test_base_css_has_restrained_transitions_and_reduced_motion(tmp_path: Path) -> None:
    api = NexoraBridgeApi(runs_dir=tmp_path / "runs")
    wsgi = create_web_app(api)

    env = {
        "REQUEST_METHOD": "GET",
        "PATH_INFO": "/static/css/base.css",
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
    base_css = b"".join(wsgi(env, lambda *_a: None)).decode("utf-8")

    for token in (
        "@keyframes nx-room-enter",
        "@keyframes nx-modal-fade",
        "@keyframes nx-modal-enter",
        "@keyframes nx-toast-enter",
        ".nx-input:focus",
        ".nx-input:disabled",
        ".nx-input:invalid",
        "prefers-reduced-motion: reduce",
    ):
        assert token in base_css
