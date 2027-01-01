"""Servido de la SPA modular V4 (frontend/dist) con fallback seguro a UI legacy."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse, Response

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
SPA_DIST_DIR = ROOT_DIR / "frontend" / "dist"
SPA_INDEX_FILE = SPA_DIST_DIR / "index.html"
LEGACY_INDEX_FILE = ROOT_DIR / "static" / "index.html"

_SPA_CLIENT_ROUTES = (
    "/login",
    "/dashboard",
    "/picks",
    "/historial",
    "/clasificacion",
    "/resultados",
    "/analista",
    "/chat-analista",
    "/admin",
)


def is_legacy_ui_enabled() -> bool:
    """Permite rollback instantáneo a static/index.html vía FPL_UI_LEGACY=1."""
    return (os.environ.get("FPL_UI_LEGACY") or "").strip().lower() in ("1", "true", "yes", "on")


def has_spa_build() -> bool:
    """Indica si existe un build compilado de Vite en frontend/dist/index.html."""
    return SPA_INDEX_FILE.is_file()


def _render_html_file(path: Path) -> HTMLResponse:
    return HTMLResponse(
        content=path.read_text(encoding="utf-8"),
        headers={"Cache-Control": "no-cache"},
    )


def _serve_active_ui() -> HTMLResponse:
    if not is_legacy_ui_enabled() and has_spa_build():
        return _render_html_file(SPA_INDEX_FILE)
    return _render_html_file(LEGACY_INDEX_FILE)


def register_spa_routes(app: FastAPI) -> None:
    """Registra la ruta raíz, /legacy, assets inmutables y fallback SPA en FastAPI."""

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def serve_root_ui() -> HTMLResponse:
        return _serve_active_ui()

    @app.get("/legacy", response_class=HTMLResponse, include_in_schema=False)
    def serve_legacy_ui() -> HTMLResponse:
        return _render_html_file(LEGACY_INDEX_FILE)

    @app.get("/assets/{asset_path:path}", include_in_schema=False)
    def serve_spa_asset(asset_path: str) -> Response:
        assets_root = (SPA_DIST_DIR / "assets").resolve()
        candidate = (assets_root / asset_path).resolve()
        if not candidate.is_file() or assets_root not in candidate.parents:
            return Response(status_code=404)
        return FileResponse(
            path=candidate,
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    for route_path in _SPA_CLIENT_ROUTES:

        @app.get(route_path, response_class=HTMLResponse, include_in_schema=False)
        def _serve_spa_route() -> HTMLResponse:
            return _serve_active_ui()

    @app.get("/partido/{game_id:path}", response_class=HTMLResponse, include_in_schema=False)
    def serve_spa_match_detail(game_id: str) -> HTMLResponse:
        _ = game_id
        return _serve_active_ui()

    @app.get("/admin/{subpath:path}", response_class=HTMLResponse, include_in_schema=False)
    def serve_spa_admin_subpath(subpath: str) -> HTMLResponse:
        _ = subpath
        return _serve_active_ui()
