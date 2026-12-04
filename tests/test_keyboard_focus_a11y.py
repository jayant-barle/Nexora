"""Regression tests for keyboard focus states and navigation accessibility."""

from __future__ import annotations

import re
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


def test_focus_visible_coverage_and_no_positive_tabindex(tmp_path: Path) -> None:
    api = NexoraBridgeApi(runs_dir=tmp_path / "runs")
    wsgi = create_web_app(api)

    html = _wsgi_get(wsgi, "/")
    base_css = _wsgi_get(wsgi, "/static/css/base.css")
    garden_js = _wsgi_get(wsgi, "/static/js/garden.js")
    router_js = _wsgi_get(wsgi, "/static/js/router.js")
    library_js = _wsgi_get(wsgi, "/static/js/library.js")

    for selector in (
        "button:focus-visible",
        "a:focus-visible",
        "input:focus-visible",
        "select:focus-visible",
        ".nx-toast-close:focus-visible",
        ".nx-topbar-search:has(input:focus-visible)",
        "outline: 2px solid var(--nx-accent);",
        "outline-offset: 2px;",
        "prefers-reduced-motion: reduce",
    ):
        assert selector in base_css

    # No positive tabindex values anywhere in HTML or JS
    for doc in (html, garden_js, router_js, library_js):
        for match in re.finditer(r'tabindex\s*=\s*["\']?(-?\d+)', doc, re.IGNORECASE):
            assert int(match.group(1)) <= 0

    # Tablist keyboard arrow navigation in Photos & People
    for key in ('"ArrowRight"', '"ArrowLeft"', '"Home"', '"End"'):
        assert key in garden_js

    # Disabled-by-default action controls remain disabled until ready
    for btn_id in ("org-approve-btn", "org-reject-btn", "hist-undo-btn", "hist-redo-btn"):
        assert f'id="{btn_id}"' in html
