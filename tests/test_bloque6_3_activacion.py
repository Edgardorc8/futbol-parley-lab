"""Suite de validación Bloque 6.3: activación operativa auditada, 10 escenarios de jornada y monitorización."""
import datetime as dt
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

import auth_service as AUTH
import fuentes as F
import historial as H
import main as P
import observacion_operativa as OO
import server as S


def _juego(gid="8801", partido="ARS vs CHE", ini="2026-11-24T19:00:00+00:00"):
    return {
        "id": gid, "liga": "eng.1", "liga_nombre": "Premier League", "partido": partido,
        "hora": "03:00 PM", "inicio_iso": ini, "estado": "Scheduled",
        "home": {"id": "1", "abbr": "ARS", "nombre": "Arsenal", "short_nombre": "Arsenal", "logo": "", "record": "8-2-1", "forma": "W"},
        "away": {"id": "2", "abbr": "CHE", "nombre": "Chelsea", "short_nombre": "Chelsea", "logo": "", "record": "6-3-2", "forma": "D"},
        "dk": {"total": 2.5, "ml_home": None, "ml_draw": None, "ml_away": None, "es_ejecutable_prepartido": False},
    }


def test_01_activacion_reactivacion_permisos_y_reinicio():
    """Activación protegida con FPL_ADMIN_TOKEN, timestamp UTC, no sobrescritura y persistencia tras reinicio."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        orig_tok = os.environ.get("FPL_ADMIN_TOKEN")
        try:
            H.DB = Path(tmp) / "act.db"
            H.BACKUPS = Path(tmp) / "backups"
            H.migrar_esquema(H.DB)
            client = TestClient(S.app)

            # Sin token -> 503
            os.environ.pop("FPL_ADMIN_TOKEN", None)
            assert client.post("/api/config/activar_capturas", json={"confirmado": True}).status_code == 503

            # Con token: sin header -> 401; token falso -> 403
            os.environ["FPL_ADMIN_TOKEN"] = "tok_b63_admin"
            assert client.post("/api/config/activar_capturas", json={"confirmado": True}).status_code == 401
            assert client.post("/api/config/activar_capturas", json={"confirmado": True}, headers={"Authorization": "Bearer mal"}).status_code == 403

            # Activación válida
            hdrs = {"Authorization": "Bearer tok_b63_admin"}
            r_act = client.post(
                "/api/config/activar_capturas",
                json={"confirmado": True, "motivo": "Inicio Bloque 6.3", "activacion_at": "2026-11-24T15:00:00+00:00"},
                headers=hdrs,
            )
            assert r_act.status_code == 200
            b = r_act.json()
            assert b["evento"] == "ACTIVACION" and b["activacion_capturas_at"].endswith("+00:00")
            assert b["code_version"] == H.MODEL_VERSION and b["config_version"] == H.CONFIG_VERSION

            # Segunda activación sin reactivar=True -> 400 (nunca sobrescribe silenciosamente)
            r_dup = client.post("/api/config/activar_capturas", json={"confirmado": True}, headers=hdrs)
            assert r_dup.status_code == 400

            # Reactivación explícita -> 200 y conserva auditoría previa
            r_re = client.post(
                "/api/config/activar_capturas",
                json={"confirmado": True, "reactivar": True, "motivo": "Reactivación controlada", "activacion_at": "2026-11-24T15:30:00+00:00"},
                headers=hdrs,
            )
            assert r_re.status_code == 200 and r_re.json()["evento"] == "REACTIVACION"
            assert r_re.json()["activacion_anterior"] == "2026-11-24T15:00:00+00:00"

            # Reinicio simulado (nuevo TestClient) conserva estado en SQLite
            adm = AUTH.registrar_usuario(
                email="adm_b63@parley.local", nombre="Admin B63", password="Password123", role="admin", status="ACTIVE"
            )
            client2 = TestClient(S.app, headers={"Authorization": f"Bearer {AUTH.crear_access_token(adm)}"})
            mon = client2.get("/api/observacion/monitor").json()
            assert mon["activacion"]["activa"] is True
            assert mon["activacion"]["activacion_capturas_at"] == "2026-11-24T15:30:00+00:00"
            assert len(H.obtener_estado_activacion()["auditoria"]) == 2
        finally:
            if orig_tok is None:
                os.environ.pop("FPL_ADMIN_TOKEN", None)
            else:
                os.environ["FPL_ADMIN_TOKEN"] = orig_tok
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_02_escenarios_jornada_cohortes_errores_y_monitorizacion():
    """Cubre los 10 escenarios de jornada (con/sin partidos, directa/estimada/sintética/postpartido/sin ts, repetición, error y monitor)."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp, orig_rep = H.DB, H.BACKUPS, P.REPORTES
        orig_part = F.partidos
        try:
            H.DB = Path(tmp) / "jornadas.db"
            H.BACKUPS = Path(tmp) / "backups"
            P.REPORTES = Path(tmp) / "rep"
            H.migrar_esquema(H.DB)
            H.activar_capturas_operativas(activacion_at="2026-11-24T15:00:00+00:00", motivo="Test B6.3")

            # Escenario 2: Jornada sin partidos
            F.partidos = lambda f: []
            res_empty, _ = P.generar(dt.date(2026, 11, 29), log=lambda *_: None)
            assert res_empty["partidos"] == []

            # Escenarios 1, 3, 4, 5, 6, 7 y 8
            g = _juego(gid="8801", ini="2026-11-24T19:00:00+00:00")
            s_dir = {
                "tipo": "Ambos Marcan", "seleccion": "Ambos Marcan — SÍ", "cuota": 1.95, "cuota_est": False,
                "prob": 0.58, "prob_novig": 0.51, "ventaja": 0.131, "estado": "LUZ VERDE",
                "cotizacion": {
                    "valor": 1.95, "fuente": "oddsapi", "bookmaker": "bet365",
                    "captured_at": "2026-11-24T16:00:00+00:00", "temporalidad_cuota": "CUOTA_PREPARTIDO_CAPTURADA",
                    "es_directa": True, "es_sintetica": False, "es_fresca": True, "mejor_ejecutable": 1.95,
                },
            }
            s_est = {"tipo": "Total OVER 2.5", "seleccion": "Over 2.5", "cuota": 1.85, "cuota_est": True, "prob": 0.55, "estado": "AVISO"}
            s_sint = {
                "tipo": "Doble Oportunidad", "seleccion": "1X", "cuota": 1.45, "cuota_est": False, "prob": 0.70, "prob_novig": 0.66, "estado": "AVISO",
                "cotizacion": {"valor": 1.45, "fuente": "bzzoiro", "bookmaker": "bzz", "captured_at": "2026-11-24T16:00:00+00:00", "temporalidad_cuota": "CUOTA_PREPARTIDO_CAPTURADA", "es_directa": False, "es_sintetica": True, "es_fresca": True, "mejor_ejecutable": None},
            }
            s_post = {
                "tipo": "Total UNDER 2.5", "seleccion": "Under 2.5", "cuota": 2.00, "cuota_est": False, "prob": 0.52, "prob_novig": 0.50, "estado": "AVISO",
                "cotizacion": {"valor": 2.00, "fuente": "oddsapi", "bookmaker": "bet365", "captured_at": "2026-11-24T19:30:00+00:00", "temporalidad_cuota": "CUOTA_POSTPARTIDO", "es_directa": True, "es_sintetica": False, "es_fresca": False, "mejor_ejecutable": None},
            }
            s_nots = {
                "tipo": "Total UNDER 3.5", "seleccion": "Under 3.5", "cuota": 1.40, "cuota_est": False, "prob": 0.72, "prob_novig": 0.70, "estado": "AVISO",
                "cotizacion": {"valor": 1.40, "fuente": "manual", "bookmaker": "casa", "captured_at": None, "temporalidad_cuota": "CUOTA_TEMPORALIDAD_DESCONOCIDA", "es_directa": True, "es_sintetica": False, "es_fresca": False, "mejor_ejecutable": None},
            }

            partido_data = [{"g": g, "sh": {"pj": 10}, "sa": {"pj": 10}, "proy": {"cal_h": 1.6, "cal_a": 1.2}, "sel": [s_dir, s_est, s_sint, s_post, s_nots]}]
            H.registrar_jornada("2026-11-24", partido_data)
            # Repetición de jornada (Escenario 8)
            H.registrar_jornada("2026-11-24", partido_data)

            caps = H.listar_capturas_prediccion(game_id="8801")
            assert len(caps) == 1 and caps[0]["mercado"] == "Ambos Marcan"

            coh = OO.clasificar_cohortes(H.DB)
            assert coh["cohortes"]["OPERATIVOS_ELEGIBLES"] == 1
            assert coh["cohortes"]["OPERATIVOS_NO_ELEGIBLES"] == 2
            assert coh["cohortes"]["TEMPORALIDAD_NO_VERIFICABLE"] == 2
            assert coh["cobertura_operativa_captura"]["valor_pct"] == 100.0

            # Escenario 9: Error sanitizado sin exponer secretos
            H.registrar_error_integracion("bzzoiro", "Fallo con apiKey=SECRET_XYZ_123", fecha="2026-11-24")
            mon = OO.obtener_monitorizacion_operativa(H.DB)
            assert mon["capturas_nuevas"] == 1
            assert mon["ultima_jornada_procesada"] == "2026-11-24"
            assert mon["errores_integracion"][0]["etapa"] == "bzzoiro"
            assert "SECRET_XYZ_123" not in mon["errores_integracion"][0]["mensaje_sanitizado"]
        finally:
            F.partidos = orig_part
            H.DB, H.BACKUPS, P.REPORTES = orig_db, orig_bkp, orig_rep


def test_03_preservacion_legacy_produccion():
    """Los registros legacy en backups/historial_v3_pre_b62.db permanecen intactos."""
    bkp = Path(__file__).resolve().parent.parent / "backups" / "historial_v3_pre_b62.db"
    if not bkp.exists():
        return
    c = sqlite3.connect(f"file:{bkp.as_posix()}?mode=ro", uri=True)
    assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert c.execute("SELECT COUNT(*) FROM picks WHERE resultado!='PENDIENTE'").fetchone()[0] == 377
    c.close()


if __name__ == "__main__":
    tests = [
        test_01_activacion_reactivacion_permisos_y_reinicio,
        test_02_escenarios_jornada_cohortes_errores_y_monitorizacion,
        test_03_preservacion_legacy_produccion,
    ]
    for t in tests:
        t()
        print(f"  [PASS] {t.__name__}")
    print(f"\nRESULTADO BLOQUE 6.3 ACTIVACION: {len(tests)}/{len(tests)} PASS, 0 FAIL")
