"""Regression tests for the accessible icon-button tooltip system."""

from __future__ import annotations

from pathlib import Path

from nexora.web.app import create_web_app
from nexora.web.bridge import NexoraBridgeApi


def _wsgi_get(wsgi, path: str) -> str:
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


def test_tooltip_assets_and_icon_button_accessibility(tmp_path: Path) -> None:
    api = NexoraBridgeApi(runs_dir=tmp_path / "runs")
    wsgi = create_web_app(api)

    html = _wsgi_get(wsgi, "/")
    base_css = _wsgi_get(wsgi, "/static/css/base.css")
    tooltip_js = _wsgi_get(wsgi, "/static/js/tooltip.js")
    router_js = _wsgi_get(wsgi, "/static/js/router.js")

    assert '/static/js/tooltip.js' in html
    assert 'data-nx-tooltip="Settings &amp; Privacy"' in html
    assert 'aria-label="Settings and Privacy"' in html
    assert 'data-room-target="secret-vault" title=' not in html

    assert 'data-nx-tooltip", "Dismiss message"' in router_js
    assert 'aria-label", "Dismiss message"' in router_js

    assert ".nx-tooltip" in base_css
    assert "pointer-events: none;" in base_css
    assert "prefers-reduced-motion: reduce" in base_css

    for token in (
        'role", "tooltip"',
        "HOVER_DELAY_MS",
        "focusin",
        "focusout",
        'ev.key === "Escape"',
        "positionTooltip",
    ):
        assert token in tooltip_js
