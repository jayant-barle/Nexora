"""Regression tests for the reusable Confirmation Dialog system."""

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


def test_confirmation_dialog_accessibility_and_no_native_dialogs(tmp_path: Path) -> None:
    api = NexoraBridgeApi(runs_dir=tmp_path / "runs")
    wsgi = create_web_app(api)

    html = _wsgi_get(wsgi, "/")
    base_css = _wsgi_get(wsgi, "/static/css/base.css")
    garden_js = _wsgi_get(wsgi, "/static/js/garden.js")
    router_js = _wsgi_get(wsgi, "/static/js/router.js")
    library_js = _wsgi_get(wsgi, "/static/js/library.js")

    assert 'id="garden-confirm-modal"' in html
    assert 'role="dialog"' in html
    assert 'aria-modal="true"' in html
    assert 'aria-labelledby="garden-modal-title"' in html
    assert 'aria-describedby="garden-modal-body"' in html

    assert ".nx-btn-danger" in base_css
    assert ".nx-modal-dialog.is-danger" in base_css

    assert "global.NexoraConfirm" in garden_js
    assert "state.modalTrigger" in garden_js
    assert 'ev.key === "Escape"' in garden_js
    assert 'ev.key === "Tab"' in garden_js
    assert "ev.target === el(\"garden-confirm-modal\")" in garden_js
    assert "state.modalAction = null;" in garden_js

    assert "NexoraConfirm.close()" in router_js

    # Ensure zero browser-native alert()/confirm()/prompt() calls in static JS
    for js in (garden_js, router_js, library_js):
        assert re.search(r"(?<![.\w])(alert|confirm|prompt)\s*\(", js) is None


def test_file_organizer_has_single_approval_confirmation(tmp_path: Path) -> None:
    api = NexoraBridgeApi(runs_dir=tmp_path / "runs")
    wsgi = create_web_app(api)
    router_js = _wsgi_get(wsgi, "/static/js/router.js")

    # Approve & Move uses a single NexoraGarden.confirm; Preview Plan has none
    assert router_js.count('title: "Approve & Move Files"') == 1
    preview_idx = router_js.index('el("org-preview-btn").addEventListener')
    approve_idx = router_js.index('el("org-approve-btn").addEventListener')
    assert "NexoraGarden.confirm" not in router_js[preview_idx:approve_idx]
