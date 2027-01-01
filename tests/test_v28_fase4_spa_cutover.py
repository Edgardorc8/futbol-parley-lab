"""Pruebas de cutover SPA V4, assets inmutables, rutas cliente y rollback FPL_UI_LEGACY (Fase 4)."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient

import server as S
from app.core.spa import SPA_DIST_DIR, has_spa_build

ROOT = Path(__file__).resolve().parent.parent


def test_01_spa_cutover_y_fallback_rutas_cliente() -> None:
    """Si existe frontend/dist, / y las rutas SPA sirven la app React V4 con Cache-Control: no-cache."""
    assert has_spa_build(), "Se requiere frontend/dist compilado (npm --prefix frontend run build)"
    prev_flag = os.environ.pop("FPL_UI_LEGACY", None)
    try:
        with TestClient(S.app) as client:
            for route in (
                "/",
                "/login",
                "/dashboard",
                "/picks",
                "/historial",
                "/clasificacion",
                "/resultados",
                "/analista",
                "/chat-analista",
                "/partido/eng1_123",
                "/admin",
                "/admin/users",
            ):
                resp = client.get(route)
                assert resp.status_code == 200, f"Ruta SPA falló: {route}"
                assert '<div id="root"></div>' in resp.text
                assert resp.headers.get("cache-control") == "no-cache"
    finally:
        if prev_flag is not None:
            os.environ["FPL_UI_LEGACY"] = prev_flag


def test_02_assets_inmutables_y_bloqueo_path_traversal() -> None:
    assets_dir = SPA_DIST_DIR / "assets"
    js_files = sorted(assets_dir.glob("index-*.js"))
    assert js_files, "Falta bundle principal index-*.js en frontend/dist/assets"
    asset_name = js_files[0].name

    with TestClient(S.app) as client:
        r_ok = client.get(f"/assets/{asset_name}")
        assert r_ok.status_code == 200
        assert "immutable" in (r_ok.headers.get("cache-control") or "")

        r_missing = client.get("/assets/no_existe_123.js")
        assert r_missing.status_code == 404

        r_trav = client.get("/assets/../../server.py")
        assert r_trav.status_code == 404


def test_03_rollback_instantaneo_legacy_y_ruta_legacy() -> None:
    """FPL_UI_LEGACY=1 devuelve static/index.html en / sin redeploy; /legacy siempre funciona."""
    prev_flag = os.environ.get("FPL_UI_LEGACY")
    try:
        with TestClient(S.app) as client:
            r_leg_route = client.get("/legacy")
            assert r_leg_route.status_code == 200
            assert "function ti(name" in r_leg_route.text

            os.environ["FPL_UI_LEGACY"] = "1"
            r_rb = client.get("/")
            assert r_rb.status_code == 200
            assert "function ti(name" in r_rb.text
    finally:
        if prev_flag is None:
            os.environ.pop("FPL_UI_LEGACY", None)
        else:
            os.environ["FPL_UI_LEGACY"] = prev_flag


def test_04_dockerfile_multistage_y_dockerignore() -> None:
    df = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "AS frontend-builder" in df
    assert "npm run build" in df
    assert "COPY --from=frontend-builder /frontend/dist /app/frontend/dist" in df

    di = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    for ignored in ("backups/", "cache/", "frontend/node_modules/", "*.db", ".env"):
        assert ignored in di
