"""Pruebas Plan V17: Prioridad a Hoy + Selector de fecha en Historial Agente IA + Silencio visual del cierre 30m."""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys
import tempfile
import traceback

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

import agente_ia as AI
import historial as H
import server as S


def _insertar_agente_pick(fecha: str, gid: str, liga: str, partido: str, resultado: str = "PENDIENTE", rol: str = "TOP_PICK"):
    with H._conn() as c:
        c.execute(
            """INSERT INTO agente_picks
               (fecha, game_id, liga, partido, mercado, seleccion, linea, cuota, probabilidad, ev_real,
                rol, perfil, consenso_estado, confianza, razon, resultado, marcador, beneficio_u, created_at)
               VALUES (?, ?, ?, ?, '1X2', 'Local', NULL, 1.80, 0.62, 0.08,
                       ?, 'seguro', 'CONSENSO_DOBLE_IA', 'ALTA', 'Test', ?, ?, ?, '2026-12-22T10:00:00Z')""",
            (
                fecha,
                gid,
                liga,
                partido,
                rol,
                resultado,
                "2-0" if resultado == "GANADA" else ("0-2" if resultado == "PERDIDA" else ""),
                0.80 if resultado == "GANADA" else (-1.0 if resultado == "PERDIDA" else 0.0),
            ),
        )


def _with_temp_db(fn):
    old_db = H.DB
    with tempfile.TemporaryDirectory() as td:
        H.DB = pathlib.Path(td) / "test_v17.db"
        try:
            H.migrar_esquema(H.DB)
            fn()
        finally:
            H.DB = old_db


def test_resumen_agente_prioriza_hoy_sobre_futuro_y_pasado():
    def _run():
        _insertar_agente_pick("2026-12-26", "g_fut1", "eng.1", "Stoke vs Wrexham", "PENDIENTE", "TOP_PICK")
        _insertar_agente_pick("2026-12-26", "g_fut2", "eng.1", "Fulham vs Brighton", "PENDIENTE", "PICK_ESTRELLA")
        _insertar_agente_pick("2026-12-21", "g_ayer", "esp.1", "Sevilla vs Betis", "PERDIDA", "TOP_PICK")
        _insertar_agente_pick("2026-12-22", "g_hoy1", "por.1", "Braga vs Viseu", "GANADA", "TOP_PICK")
        _insertar_agente_pick("2026-12-22", "g_hoy2", "por.1", "Sporting vs Estoril", "GANADA", "PICK_ESTRELLA")
        _insertar_agente_pick("2026-11-10", "g_old", "ita.1", "Milan vs Inter", "GANADA", "TOP_PICK")

        res = H.resumen_agente_ia(fecha_referencia="2026-12-22")
        fechas_orden = [f["fecha"] for f in res["fechas_disponibles"]]
        assert fechas_orden == ["2026-12-22", "2026-12-21", "2026-11-10", "2026-12-26"], fechas_orden

        rec = res["picks_recientes"]
        assert rec[0]["fecha"] == "2026-12-22"
        assert rec[0]["rol"] == "PICK_ESTRELLA"
        assert rec[1]["fecha"] == "2026-12-22"
        assert rec[-1]["fecha"] == "2026-12-26"

    _with_temp_db(_run)


def test_listar_picks_agente_por_fecha_sin_truncamiento_y_con_filtro_ligas():
    def _run():
        _insertar_agente_pick("2026-10-05", "g_old_e", "eng.1", "Arsenal vs Chelsea", "GANADA", "PICK_ESTRELLA")
        _insertar_agente_pick("2026-10-05", "g_old_u", "uefa.champions", "PSG vs Bayern", "PERDIDA", "TOP_PICK")

        all_day = H.listar_picks_agente_por_fecha("2026-10-05")
        assert all_day["fecha"] == "2026-10-05"
        assert len(all_day["picks"]) == 2
        assert all_day["picks"][0]["rol"] == "PICK_ESTRELLA"
        assert all_day["resumen"]["ganadas"] == 1
        assert all_day["resumen"]["perdidas"] == 1

        basic_day = H.listar_picks_agente_por_fecha("2026-10-05", ligas_permitidas={"eng.1", "esp.1"})
        assert len(basic_day["picks"]) == 1
        assert basic_day["picks"][0]["liga"] == "eng.1"

    _with_temp_db(_run)


def test_endpoint_historial_agente_por_fecha():
    def _run():
        _insertar_agente_pick("2026-12-22", "g_p1", "por.1", "Sporting vs Estoril", "GANADA", "PICK_ESTRELLA")
        _insertar_agente_pick("2026-12-22", "g_c1", "uefa.champions", "Real Madrid vs City", "GANADA", "TOP_PICK")

        client = TestClient(S.app)
        r_unauth = client.get("/api/historial/agente?fecha=2026-12-22")
        assert r_unauth.status_code == 401

        S.app.dependency_overrides[S.require_active_subscription] = lambda: {
            "id": 1,
            "role": "admin",
            "plan": "VIP",
            "status": "ACTIVE",
            "bankroll": 100.0,
        }
        try:
            r_vip = client.get("/api/historial/agente?fecha=2026-12-22")
            assert r_vip.status_code == 200
            body = r_vip.json()
            assert body["ok"] is True
            assert body["fecha"] == "2026-12-22"
            assert len(body["picks"]) == 2
            assert body["resumen"]["ganadas"] == 2
        finally:
            S.app.dependency_overrides.pop(S.require_active_subscription, None)

        S.app.dependency_overrides[S.require_active_subscription] = lambda: {
            "id": 2,
            "role": "user",
            "plan": "BASIC",
            "status": "ACTIVE",
            "bankroll": 100.0,
        }
        try:
            r_basic = client.get("/api/historial/agente?fecha=2026-12-22")
            assert r_basic.status_code == 200
            body_b = r_basic.json()
            ligas_b = {p["liga"] for p in body_b["picks"]}
            assert "uefa.champions" not in ligas_b
        finally:
            S.app.dependency_overrides.pop(S.require_active_subscription, None)

    _with_temp_db(_run)


def test_cierre_30m_activo_internamente_pero_invisible_al_usuario():
    assert callable(H.ids_partidos_congelados)
    assert callable(H.congelar_prediccion_partido)
    assert callable(AI.integrar_veredictos_congelados)

    src_ai = (ROOT / "agente_ia.py").read_text(encoding="utf-8")
    prohibidos_ai = [
        "ventana de cierre (30 min",
        "menos de 30 minutos o ya iniciados están cerrados",
        "Selecciones congeladas previas al cierre",
        "análisis congelado de la jornada",
        "cierre pre-partido.",
    ]
    for frase in prohibidos_ai:
        assert frase not in src_ai, f"Texto interno expuesto en agente_ia.py: {frase}"

    html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    assert 'id="hist-agente-fecha"' in html
    assert "seleccionarFechaHistorialAgente(" in html
    assert "ventana de cierre" not in html.lower()
    assert "30 min antes" not in html.lower()

    # Verificar sintaxis JS de static/index.html si node está disponible
    scripts = re.findall(r"<script[^>]*>([\s\S]*?)</script>", html)
    assert scripts
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
        tf.write("\n".join(scripts))
        js_path = tf.name
    try:
        proc = subprocess.run(["node", "--check", js_path], capture_output=True, text=True)
        assert proc.returncode == 0, f"Error de sintaxis JS:\n{proc.stderr}"
    except FileNotFoundError:
        pass
    finally:
        pathlib.Path(js_path).unlink(missing_ok=True)


def main():
    tests = [
        test_resumen_agente_prioriza_hoy_sobre_futuro_y_pasado,
        test_listar_picks_agente_por_fecha_sin_truncamiento_y_con_filtro_ligas,
        test_endpoint_historial_agente_por_fecha,
        test_cierre_30m_activo_internamente_pero_invisible_al_usuario,
    ]
    ok = 0
    for fn in tests:
        try:
            fn()
            print(f"  PASS  {fn.__name__}")
            ok += 1
        except Exception:
            print(f"  FAIL  {fn.__name__}")
            traceback.print_exc()
            sys.exit(1)
    print(f"OK V17 ({ok}/{len(tests)})")


if __name__ == "__main__":
    main()
