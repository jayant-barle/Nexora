"""Regression tests for consistent loading skeleton system and UI contracts."""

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


def test_skeleton_assets_served_and_reduced_motion_supported(tmp_path: Path) -> None:
    api = NexoraBridgeApi(runs_dir=tmp_path / "runs")
    wsgi = create_web_app(api)

    index_html = _wsgi_get(wsgi, "/")
    base_css = _wsgi_get(wsgi, "/static/css/base.css")
    skeleton_js = _wsgi_get(wsgi, "/static/js/skeleton.js")

    assert '/static/js/skeleton.js' in index_html
    assert ".nx-skel" in base_css
    assert "@keyframes nx-shimmer" in base_css
    assert "prefers-reduced-motion: reduce" in base_css
    assert ".nx-error-row" in base_css

    for fn in (
        "createLoader",
        "tableRows",
        "fileRows",
        "detailCard",
        "peopleCards",
        "galleryCards",
        "errorBanner",
        "tableError",
    ):
        assert fn in skeleton_js


def test_all_six_screens_use_skeleton_loaders_and_retry(tmp_path: Path) -> None:
    api = NexoraBridgeApi(runs_dir=tmp_path / "runs")
    wsgi = create_web_app(api)

    library_js = _wsgi_get(wsgi, "/static/js/library.js")
    garden_js = _wsgi_get(wsgi, "/static/js/garden.js")
    router_js = _wsgi_get(wsgi, "/static/js/router.js")

    assert "shelfLoader" in library_js and "deskLoader" in library_js
    assert "NexoraSkeleton.fileRows" in library_js
    assert "NexoraSkeleton.detailCard" in library_js
    assert "NexoraSkeleton.errorBanner" in library_js

    assert "peopleLoader" in garden_js and "galleryLoader" in garden_js
    assert "NexoraSkeleton.peopleCards" in garden_js
    assert "NexoraSkeleton.galleryCards" in garden_js
    assert "NexoraSkeleton.errorBanner" in garden_js

    for room in ('"dashboard"', '"potion-workshop"', '"memory-room"', '"secret-vault"'):
        assert room in router_js
    assert "roomLoaders" in router_js
    assert "tableError" in router_js
    assert "errorBanner" in router_js
