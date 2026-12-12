"""Suite de pruebas obligatorias Bloque 5 — Frontend, Endpoints API, Editor CSV, Seguridad y Tickets Multipartido.
100% determinista en local (cero llamadas a APIs externas y cero créditos reales consumidos).
Ejecución: python tests/test_bloque5_frontend.py
"""
import datetime as dt
import json
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

import auth_service as AUTH
import fuentes as F
import historial as H
import main as P
import motor as M
import server as S

HTML_PATH = ROOT / "static" / "index.html"


def _auth_client() -> TestClient:
    H.migrar_esquema(H.DB)
    try:
        usr = AUTH.registrar_usuario(
            email="test_admin_b5@parley.local",
            nombre="Admin Test",
            password="TestPassword123",
            role="admin",
            status="ACTIVE",
        )
    except ValueError:
        with H._conn() as c:
            r = c.execute("SELECT id FROM users WHERE email='test_admin_b5@parley.local'").fetchone()
            usr = AUTH.obtener_usuario_completo(int(r["id"]))
    tok = AUTH.crear_access_token(usr)
    return TestClient(S.app, headers={"Authorization": f"Bearer {tok}"})


def _mock_analisis_jornada(fecha):
    g1 = {
        "id": "9001", "liga": "eng.1", "liga_nombre": "Premier League", "hora": "04:00 PM",
        "inicio_iso": "2099-11-24T20:00:00Z", "partido": "ARS vs CHE", "estado": "Scheduled",
        "home": {"id": "359", "abbr": "ARS", "nombre": "Arsenal", "logo": ""},
        "away": {"id": "363", "abbr": "CHE", "nombre": "Chelsea", "logo": ""},
        "dk": {"total": 2.5, "ml_home": 1.95, "ml_draw": 3.50, "ml_away": 4.00},
    }
    g2 = {
        "id": "9002", "liga": "esp.1", "liga_nombre": "LaLiga", "hora": "06:00 PM",
        "inicio_iso": "2099-11-24T22:00:00Z", "partido": "RMA vs BAR", "estado": "Scheduled",
        "home": {"id": "86", "abbr": "RMA", "nombre": "Real Madrid", "logo": ""},
        "away": {"id": "83", "abbr": "BAR", "nombre": "Barcelona", "logo": ""},
        "dk": {"total": 2.5, "ml_home": 2.10, "ml_draw": 3.50, "ml_away": 3.40},
    }
    s_aut = {
        "tipo": "Total OVER 2.5", "seleccion": "Over 2.5 Goles", "linea_alt": 2.5,
        "prob_modelo_esc1": 0.58, "prob_modelo_esc2": 0.58, "prob_modelo_conservadora": 0.58,
        "prob_mercado_novig": 0.51, "probabilidad_final": 0.56, "prob": 0.56,
        "cuota_referencia": 1.92, "mejor_cuota_ejecutable": 2.10, "cuota": 2.10,
        "bookmaker_referencia": "pinnacle", "bookmaker_ejecutable": "bet365",
        "ev_real": 0.176, "ev_ajustado": 0.12, "autorizado": True, "motivo_rechazo": None,
        "tipo_cuota": "DIRECTA", "cuota_directa": True, "cuota_sintetica": False, "cuota_fresca": True, "cuota_obsoleta": False,
        "mercado_completo": True, "event_id_cuota": "ev_9001", "fuente_cuota": "oddsapi",
        "autorizado_operativamente": True, "motivos_bloqueo": [], "kelly_completo": 0.16, "kelly_fraccionado": 0.04,
        "stake_teorico": 4.0, "stake_aprobado": 4.0, "porcentaje_banca": 4.0, "metodo_kelly": "kelly_binario_25pct",
        "estado": "LUZ VERDE", "cuota_est": False, "w_mod": 0.55,
    }
    s_sint = {
        "tipo": "Doble Oportunidad", "seleccion": "Real Madrid o Empate (1X)", "linea_alt": None,
        "prob_modelo_esc1": 0.75, "prob_modelo_esc2": 0.74, "prob_modelo_conservadora": 0.74,
        "prob_mercado_novig": 0.72, "probabilidad_final": 0.73, "prob": 0.73,
        "cuota_referencia": None, "mejor_cuota_ejecutable": None, "cuota": 0.0,
        "bookmaker_referencia": "pinnacle", "bookmaker_ejecutable": None,
        "ev_real": None, "ev_ajustado": None, "autorizado": False, "motivo_rechazo": "CUOTA_SINTETICA_NO_EJECUTABLE",
        "tipo_cuota": "SINTETICA", "cuota_directa": False, "cuota_sintetica": True, "cuota_fresca": True, "cuota_obsoleta": False,
        "mercado_completo": True, "event_id_cuota": "ev_9002", "fuente_cuota": "bzzoiro",
        "autorizado_operativamente": False, "motivos_bloqueo": ["CUOTA_SINTETICA_NO_EJECUTABLE"],
        "kelly_completo": 0.0, "kelly_fraccionado": 0.0, "stake_teorico": 0.0, "stake_aprobado": 0.0,
        "porcentaje_banca": 0.0, "metodo_kelly": "kelly_binario_25pct",
        "estado": "AVISO: CUOTA_SINTETICA_NO_EJECUTABLE", "cuota_est": True, "w_mod": 0.55,
    }
    return {
        "fecha": str(fecha),
        "partidos": [
            {"g": g1, "sh": {"pj": 12, "gf_pg": 2.1, "gc_pg": 0.9}, "sa": {"pj": 12, "gf_pg": 1.5, "gc_pg": 1.3}, "proy": {"cal_h": 1.8, "cal_a": 1.1, "total": 2.9}, "sel": [s_aut], "dias_h": 5, "dias_a": 5},
            {"g": g2, "sh": {"pj": 12, "gf_pg": 2.0, "gc_pg": 1.0}, "sa": {"pj": 12, "gf_pg": 1.9, "gc_pg": 1.1}, "proy": {"cal_h": 1.7, "cal_a": 1.5, "total": 3.2}, "sel": [s_sint], "dias_h": 4, "dias_a": 4},
        ],
        "top_parley": [], "menu_apuestas": {},
        "ingesta_meta": {"bzzoiro": {"completo": True, "paginas": 3}, "creditos_oddsapi": {"remaining": 400, "periodo": "2026-11"}, "errores_csv": []},
    }


def test_01_carga_dashboard_y_seguridad_html_xss():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert "Fútbol Parley Lab V3" in html
    for vista in ("Universo Analítico", "Autorizados", "Apostados", "Liquidados", "Módulo CLV", "Editor CSV", "Diagnóstico"):
        assert vista in html
    # Seguridad: función esc() presente, sin eval(), sin claves API en JS, sin 0.00 para cuota faltante
    assert "function esc(v)" in html
    assert "eval(" not in html
    assert "ODDS_API_KEY" not in html and "BZZOIRO_API_KEY" not in html
    assert 'return "SIN CUOTA"' in html
    assert 'return "NO DISPONIBLE"' in html
    assert "Heurística de ordenamiento" in html
    assert "SINTÉTICA (No ejecutable)" in html
    assert "if (BUSY) return;" in html
    assert "@media (max-width:" in html  # Diseño responsivo móvil y escritorio


def test_02_api_jornada_datos_vacios_y_completos():
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp, orig_correr = H.DB, H.BACKUPS, S._correr
        try:
            H.DB = Path(tmp) / "web.db"
            H.BACKUPS = Path(tmp) / "backups"
            S.CACHE.clear()
            client = _auth_client()

            # 1. Respuesta vacía sin errores
            S._correr = lambda f, bankroll=100.0: {"res": {"fecha": str(f), "partidos": [], "ingesta_meta": {}}, "path": "", "hora": "12:00 PM", "bankroll": bankroll}
            r_vac = client.get("/api/jornada?fecha=2026-11-29&bankroll=100")
            assert r_vac.status_code == 200
            jv = r_vac.json()
            assert jv["partidos"] == [] and jv["riesgo"]["riesgo_maximo_diario"] == 5.0

            # 2. Respuesta completa con autorizada y sintética
            S._correr = lambda f, bankroll=100.0: {"res": _mock_analisis_jornada(f), "path": "", "hora": "12:05 PM", "bankroll": bankroll}
            r_ok = client.get("/api/jornada?fecha=2026-11-24&bankroll=100")
            assert r_ok.status_code == 200
            j = r_ok.json()
            assert j["servidor_estado"] == "ONLINE"
            assert j["riesgo"]["autorizados_count"] == 1
            assert j["partidos"][1]["sel"][0]["mejor_cuota_ejecutable"] is None
        finally:
            S._correr = orig_correr
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_03_api_historial_clv_resumen_y_liquidacion_estados():
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "hist_web.db"
            H.BACKUPS = Path(tmp) / "backups"
            with H._conn() as c:
                c.execute(
                    """INSERT INTO picks (fecha, game_id, liga, partido, mercado, seleccion, cuota, prob_real,
                       resultado, marcador, clv_cuota_pct, clv_prob, clv_estado)
                       VALUES ('2026-11-24','1','eng.1','ARS vs CHE','Total OVER 2.25','Over 2.25',1.95,0.55,
                       'MEDIA_PERDIDA','1-1 (2)',4.5,0.015,'CALCULADO')"""
                )
            client = _auth_client()
            r = client.get("/api/historial?verificar=false&incluir_bloqueados=true")
            assert r.status_code == 200
            d = r.json()
            assert d["clv_resumen"]["clv_cuota"]["n"] == 1
            assert d["clv_resumen"]["clv_prob"]["n"] == 1
            assert d["picks"][0]["resultado"] == "MEDIA_PERDIDA"
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_04_editor_csv_validaciones_completas_y_confirmacion():
    with tempfile.TemporaryDirectory() as tmp:
        orig_ent, orig_db, orig_bkp, orig_correr = P.ENTRADA, H.DB, H.BACKUPS, S._correr
        try:
            P.ENTRADA = Path(tmp)
            H.DB = Path(tmp) / "csv.db"
            H.BACKUPS = Path(tmp) / "backups"
            S.CACHE.clear()
            S.CACHE["2026-11-24"] = {"res": _mock_analisis_jornada(dt.date(2026, 11, 24)), "path": "", "hora": "12:00 PM", "bankroll": 100.0}
            S._correr = lambda f, bankroll=100.0: S.CACHE["2026-11-24"]
            client = _auth_client()

            # 1. CSV correcto con coma decimal y ah_*
            r_ok = client.post("/api/cuotas/validar_csv?fecha=2026-11-24", json={
                "csv_texto": "partido;over25;under25;ah_away_+1.5\nARS vs CHE;1,92;1,95;1,68"
            })
            assert r_ok.status_code == 200 and r_ok.json()["ok"] is True

            # 2. CSV incompleto (falta under25) -> reportado en faltantes
            r_inc = client.post("/api/cuotas/validar_csv?fecha=2026-11-24", json={
                "csv_texto": "partido;over25;under25\nARS vs CHE;1.92;"
            })
            assert any("under25" in f for f in r_inc.json()["faltantes"])

            # 3. Cuota inválida (<=1.0), mercado desconocido, partido no identificado, duplicado
            r_bad = client.post("/api/cuotas/validar_csv?fecha=2026-11-24", json={
                "csv_texto": "partido;over25;mercado_inventado\nARS vs CHE;0.95;2.0\nARS vs CHE;1.90;2.0\nFANTASMA vs NADA;1.80;2.0"
            })
            errs = r_bad.json()["errores"]
            mots = " ".join(e["motivo"] for e in errs)
            assert "MERCADO_DESCONOCIDO" in mots
            assert "CUOTA_INVALIDA" in mots
            assert "REGISTRO_DUPLICADO" in mots
            assert "PARTIDO_NO_IDENTIFICADO" in mots

            # 4. Importación sin confirmación -> HTTP 400
            r_noconf = client.post("/api/cuotas/importar_csv?fecha=2026-11-24", json={
                "csv_texto": "partido;over25;under25\nARS vs CHE;1.92;1.95", "confirmado": False
            })
            assert r_noconf.status_code == 400

            # 5. Importación con confirmación + errores -> HTTP 400 sin guardar parcialmente
            r_bad_imp = client.post("/api/cuotas/importar_csv?fecha=2026-11-24", json={
                "csv_texto": "partido;over25\nARS vs CHE;0.50", "confirmado": True
            })
            assert r_bad_imp.status_code == 400

            # 6. Importación válida confirmada + exportación
            r_imp = client.post("/api/cuotas/importar_csv?fecha=2026-11-24", json={
                "csv_texto": "partido;over25;under25\nARS vs CHE;1,92;1,95", "confirmado": True
            })
            assert r_imp.status_code == 200 and r_imp.json()["importados"] == 1
            r_exp = client.get("/api/cuotas/exportar?fecha=2026-11-24")
            assert r_exp.status_code == 200 and "ARS vs CHE" in r_exp.text
        finally:
            P.ENTRADA = orig_ent
            S._correr = orig_correr
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_05_comprobacion_tickets_multipartido_seccion_15():
    """Sección 15: Ticket con 2 partidos distintos impide apuesta simple en AMBAS piernas y libera exposición una sola vez."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp, orig_correr = H.DB, H.BACKUPS, S._correr
        try:
            H.DB = Path(tmp) / "multi.db"
            H.BACKUPS = Path(tmp) / "backups"
            S.CACHE.clear()
            an = _mock_analisis_jornada(dt.date(2026, 11, 24))
            # Hacer la segunda selección también autorizada para poder intentar apuesta simple en ambas piernas
            an["partidos"][1]["sel"][0].update({
                "autorizado": True, "autorizado_operativamente": True, "motivo_rechazo": None, "motivos_bloqueo": [],
                "tipo_cuota": "DIRECTA", "cuota_directa": True, "cuota_sintetica": False, "mejor_cuota_ejecutable": 1.45,
                "cuota": 1.45, "ev_real": 0.0585, "stake_teorico": 2.0, "stake_aprobado": 2.0, "porcentaje_banca": 2.0,
            })
            S.CACHE["2026-11-24"] = {"res": an, "path": "", "hora": "12:00 PM", "bankroll": 100.0}
            S._correr = lambda f, bankroll=100.0: S.CACHE["2026-11-24"]

            client = _auth_client()
            # 1. Registrar ticket con 2 partidos diferentes (ARS vs CHE y RMA vs BAR)
            r_tk = client.post("/api/tickets", json={
                "fecha": "2026-11-24", "bankroll": 100.0, "stake": 2.0, "cuota_total": 3.04, "prob_conjunta": 0.40,
                "patas": [
                    {"game_id": "9001", "partido": "ARS vs CHE", "mercado": "Total OVER 2.5", "seleccion": "Over 2.5", "cuota": 2.10},
                    {"game_id": "9002", "partido": "RMA vs BAR", "mercado": "Doble Oportunidad", "seleccion": "1X", "cuota": 1.45},
                ],
            })
            assert r_tk.status_code == 200
            tid = r_tk.json()["id"]
            assert H.exposicion_diaria("2026-11-24") == 2.0

            # 2. Intento de apuesta simple sobre pierna 1 (ARS vs CHE) -> bloqueado (HTTP 400)
            r_p1 = client.post("/api/apuestas/simple", json={
                "fecha": "2026-11-24", "bankroll": 100.0, "partido": "ARS vs CHE", "mercado": "Total OVER 2.5"
            })
            assert r_p1.status_code == 400 and "EXPOSICION_DUPLICADA" in r_p1.text

            # 3. Intento de apuesta simple sobre pierna 2 (RMA vs BAR) -> bloqueado (HTTP 400)
            r_p2 = client.post("/api/apuestas/simple", json={
                "fecha": "2026-11-24", "bankroll": 100.0, "partido": "RMA vs BAR", "mercado": "Doble Oportunidad"
            })
            assert r_p2.status_code == 400 and "EXPOSICION_DUPLICADA" in r_p2.text
            assert H.exposicion_diaria("2026-11-24") == 2.0

            # 4. Al liquidar/anular el ticket, la exposición se libera una sola vez (0.00)
            r_liq = client.patch(f"/api/tickets/{tid}", json={"resultado": "ANULADA"})
            assert r_liq.status_code == 200
            assert H.exposicion_diaria("2026-11-24") == 0.0
        finally:
            S._correr = orig_correr
            H.DB, H.BACKUPS = orig_db, orig_bkp


if __name__ == "__main__":
    pruebas = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    ok, fail = 0, 0
    for fn in pruebas:
        try:
            fn()
            print(f"  [PASS] {fn.__name__}")
            ok += 1
        except Exception as e:
            print(f"  [FAIL] {fn.__name__}: {e}")
            traceback.print_exc()
            fail += 1
    print(f"\nRESULTADO BLOQUE 5 FRONTEND: {ok}/{ok + fail} PASS, {fail} FAIL")
    sys.exit(1 if fail else 0)
