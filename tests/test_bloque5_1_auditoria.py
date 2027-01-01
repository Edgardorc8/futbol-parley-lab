"""Suite de auditoría Bloque 5.1: idempotencia, 14 filas, beneficio legacy, protección de banca y fixtures."""
import datetime as dt
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

import auth_service as AUTH
import gestion_riesgo as GR
import historial as H
import main as P
import server as S


def _auth_client() -> TestClient:
    H.migrar_esquema(H.DB)
    try:
        usr = AUTH.registrar_usuario(
            email="test_admin_b51@parley.local",
            nombre="Admin B51",
            password="TestPassword123",
            role="admin",
            status="ACTIVE",
        )
    except ValueError:
        with H._conn() as c:
            r = c.execute("SELECT id FROM users WHERE email='test_admin_b51@parley.local'").fetchone()
            usr = AUTH.obtener_usuario_completo(int(r["id"]))
    tok = AUTH.crear_access_token(usr)
    return TestClient(S.app, headers={"Authorization": f"Bearer {tok}"})


def _mock_analisis_b51(fecha: dt.date) -> dict:
    f_str = str(fecha)
    return {
        "fecha": f_str,
        "partidos": [
            {
                "g": {
                    "id": "9101", "partido": "ARS vs CHE", "liga": "eng.1", "liga_nombre": "Premier League",
                    "hora": "15:00", "home": {"nombre": "Arsenal"}, "away": {"nombre": "Chelsea"},
                },
                "proy": {"cal_h": 1.85, "cal_a": 0.95, "total": 2.80},
                "sh": {"pj": 12, "gf_pg": 2.1, "gc_pg": 0.8},
                "sa": {"pj": 12, "gf_pg": 1.3, "gc_pg": 1.1},
                "dias_h": 5, "dias_a": 4,
                "sel": [
                    {
                        "tipo": "Total OVER 2.5", "seleccion": "Over 2.5 Goles", "linea_alt": 2.5,
                        "prob_modelo_esc1": 0.57, "prob_modelo_esc2": 0.55, "prob_modelo_conservadora": 0.55,
                        "prob_mercado_novig": 0.51, "probabilidad_final": 0.535, "prob": 0.535,
                        "cuota_referencia": 1.98, "mejor_cuota_ejecutable": 2.10, "cuota": 2.10,
                        "bookmaker_referencia": "Pinnacle", "bookmaker_ejecutable": "Bet365",
                        "tipo_cuota": "DIRECTA", "cuota_directa": True, "cuota_sintetica": False,
                        "cuota_fresca": True, "mercado_completo": True, "cuota_est": False,
                        "ev_real": 0.1235, "ev_ajustado": 0.08, "w_mod": 0.35, "metodo_devig": "multiplicativo",
                        "autorizado": True, "autorizado_operativamente": True, "estado": "LUZ VERDE",
                        "motivo_rechazo": None, "motivos_bloqueo": [],
                        "kelly_full_pct": 11.23, "kelly_fraccionado": 0.0281,
                        "stake_teorico": 2.80, "stake_aprobado": 2.80, "porcentaje_banca": 2.80,
                    },
                    {
                        "tipo": "Ambos Marcan", "seleccion": "Ambos Marcan — SÍ", "linea_alt": None,
                        "prob_modelo_esc1": 0.50, "prob_modelo_esc2": 0.49, "prob_modelo_conservadora": 0.49,
                        "prob_mercado_novig": 0.52, "probabilidad_final": 0.50, "prob": 0.50,
                        "cuota_referencia": 1.85, "mejor_cuota_ejecutable": 1.85, "cuota": 1.85,
                        "bookmaker_referencia": "Bet365", "bookmaker_ejecutable": "Bet365",
                        "tipo_cuota": "DIRECTA", "cuota_directa": True, "cuota_sintetica": False,
                        "cuota_fresca": True, "mercado_completo": True, "cuota_est": False,
                        "ev_real": -0.075, "ev_ajustado": -0.075, "w_mod": 0.30, "metodo_devig": "multiplicativo",
                        "autorizado": False, "autorizado_operativamente": False, "estado": "AVISO: sin +EV",
                        "motivo_rechazo": "EV_NO_POSITIVO", "motivos_bloqueo": ["EV_NO_POSITIVO"],
                        "stake_teorico": 0.0, "stake_aprobado": 0.0, "porcentaje_banca": 0.0,
                    },
                ],
            },
            {
                "g": {
                    "id": "9102", "partido": "RMA vs BAR", "liga": "esp.1", "liga_nombre": "LaLiga",
                    "hora": "16:00", "home": {"nombre": "Real Madrid"}, "away": {"nombre": "Barcelona"},
                },
                "proy": {"cal_h": 1.60, "cal_a": 1.25, "total": 2.85},
                "sh": {"pj": 12, "gf_pg": 2.0, "gc_pg": 0.9},
                "sa": {"pj": 12, "gf_pg": 1.8, "gc_pg": 1.0},
                "dias_h": 6, "dias_a": 6,
                "sel": [
                    {
                        "tipo": "Doble Oportunidad", "seleccion": "Real Madrid o Empate (1X)", "linea_alt": None,
                        "prob_modelo_esc1": 0.74, "prob_modelo_esc2": 0.72, "prob_modelo_conservadora": 0.72,
                        "prob_mercado_novig": 0.70, "probabilidad_final": 0.73, "prob": 0.73,
                        "cuota_referencia": 1.44, "mejor_cuota_ejecutable": 1.45, "cuota": 1.45,
                        "bookmaker_referencia": "Pinnacle", "bookmaker_ejecutable": "Bet365",
                        "tipo_cuota": "DIRECTA", "cuota_directa": True, "cuota_sintetica": False,
                        "cuota_fresca": True, "mercado_completo": True, "cuota_est": False,
                        "ev_real": 0.0585, "ev_ajustado": 0.04, "w_mod": 0.35, "metodo_devig": "multiplicativo",
                        "autorizado": True, "autorizado_operativamente": True, "estado": "LUZ VERDE",
                        "motivo_rechazo": None, "motivos_bloqueo": [],
                        "kelly_full_pct": 13.0, "kelly_fraccionado": 0.0325,
                        "stake_teorico": 3.25, "stake_aprobado": 3.25, "porcentaje_banca": 3.25,
                    },
                ],
            },
        ],
        "ingesta_meta": {
            "bzzoiro": {"completo": True, "paginas": 2, "truncado": False},
            "creditos_oddsapi": {"remaining": 450, "periodo": "2026-11"},
            "errores_csv": [],
        },
    }


def test_01_idempotencia_get_jornada_triple_llamada():
    """GET /api/jornada llamado 3 veces seguidas (incluso con refrescar=true) no duplica picks ni cambia rechazados."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp, orig_analizar, orig_excel = H.DB, H.BACKUPS, P.analizar, S.EX.generar_excel
        try:
            H.DB = Path(tmp) / "idemp.db"
            H.BACKUPS = Path(tmp) / "backups"
            S.CACHE.clear()

            # Pre-cargar un pick histórico ya liquidado que no debe ser alterado
            with H._conn() as c:
                c.execute(
                    """INSERT INTO picks (fecha, game_id, liga, partido, hora, mercado, seleccion, cuota, prob_real,
                                          estado, resultado, marcador, is_legacy, categoria, es_recomendado)
                       VALUES ('2026-11-20','8000','eng.1','LIV vs MCI','12:00','Total OVER 2.5','Over 2.5',1.90,0.55,
                               'LUZ VERDE','GANADA','2-1',1,'RECOMENDADO',1)"""
                )

            P.analizar = lambda fecha, log=None, bankroll=100.0: _mock_analisis_b51(fecha)
            S.EX.generar_excel = lambda partidos, fecha, path: None
            client = _auth_client()

            r1 = client.get("/api/jornada?fecha=2026-11-24")
            r2 = client.get("/api/jornada?fecha=2026-11-24&refrescar=true")
            r3 = client.get("/api/jornada?fecha=2026-11-24&refrescar=true")
            assert r1.status_code == 200 and r2.status_code == 200 and r3.status_code == 200

            with H._conn() as c:
                total = c.execute("SELECT COUNT(*) FROM picks").fetchone()[0]
                hoy_n = c.execute("SELECT COUNT(*) FROM picks WHERE fecha='2026-11-24'").fetchone()[0]
                rech = c.execute(
                    "SELECT es_recomendado, categoria FROM picks WHERE fecha='2026-11-24' AND mercado='Ambos Marcan'"
                ).fetchone()
                hist = c.execute("SELECT resultado, marcador, cuota FROM picks WHERE game_id='8000'").fetchone()

            assert total == 4 and hoy_n == 3, f"Se esperaban 3 picks de jornada + 1 histórico, hay {total}/{hoy_n}"
            assert rech["es_recomendado"] == 0 and rech["categoria"] == "RECHAZADO"
            assert hist["resultado"] == "GANADA" and hist["marcador"] == "2-1" and hist["cuota"] == 1.90
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp
            P.analizar = orig_analizar
            S.EX.generar_excel = orig_excel
            S.CACHE.clear()


def test_02_conciliacion_14_filas_y_beneficio_historico_real_db():
    """Verifica en modo solo lectura la foto histórica pre-B62 (538 filas, -13.27u) y la integridad de historial.db viva."""
    root = Path(__file__).resolve().parent.parent
    db_prod = root / "historial.db"
    if db_prod.exists():
        c_live = sqlite3.connect(f"file:{db_prod.as_posix()}?mode=ro", uri=True)
        try:
            assert c_live.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert c_live.execute("SELECT COUNT(*) FROM picks").fetchone()[0] >= 538
        finally:
            c_live.close()

    bkp_pre = root / "backups" / "historial_v3_pre_b62.db"
    if not bkp_pre.exists():
        return
    uri = f"file:{bkp_pre.as_posix()}?mode=ro"
    c = sqlite3.connect(uri, uri=True)
    c.row_factory = sqlite3.Row
    try:
        tot = c.execute("SELECT COUNT(*) FROM picks").fetchone()[0]
        ests = dict(c.execute("SELECT resultado, COUNT(*) FROM picks GROUP BY resultado").fetchall())
        assert tot == 538, f"Esperado 538, obtenido {tot}"
        assert ests.get("GANADA") == 252 and ests.get("PERDIDA") == 125 and ests.get("PENDIENTE") == 161

        nuevas = [dict(r) for r in c.execute("SELECT * FROM picks WHERE id > 10274 ORDER BY id").fetchall()]
        assert len(nuevas) == 14
        assert all(r["fecha"] == "2026-11-24" for r in nuevas)
        assert all(r["categoria"] == "RECHAZADO" and r["es_recomendado"] == 0 and r["resultado"] == "PENDIENTE" for r in nuevas)

        # Beneficio legacy exacto sin sobrescribir beneficio_neto
        sum_legacy = c.execute(
            """SELECT ROUND(SUM(CASE WHEN resultado='GANADA' THEN (cuota - 1.0)
                                     WHEN resultado='PERDIDA' THEN -1.0 ELSE 0.0 END), 4)
               FROM picks WHERE resultado != 'PENDIENTE'"""
        ).fetchone()[0]
        bn_no_nulos = c.execute("SELECT COUNT(*) FROM picks WHERE resultado != 'PENDIENTE' AND beneficio_neto IS NOT NULL").fetchone()[0]
        assert sum_legacy == -13.267, f"Esperado -13.267, obtenido {sum_legacy}"
        assert bn_no_nulos == 0
    finally:
        c.close()

    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "copy_pre_b62.db"
            H.BACKUPS = Path(tmp) / "backups"
            shutil.copy2(bkp_pre, H.DB)
            res = H.resumen(incluir_bloqueados=True)
            assert res["universo_analitico"]["beneficio_u"] == -13.27
            assert res["liquidados"]["beneficio_u"] == -13.27
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_03_proteccion_banca_y_manipulacion_cliente():
    """El backend ignora bankroll/stake/kelly/cuota/exposición enviados por el cliente y usa configuración canónica."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp, orig_correr = H.DB, H.BACKUPS, S._correr
        try:
            H.DB = Path(tmp) / "sec.db"
            H.BACKUPS = Path(tmp) / "backups"
            S.CACHE.clear()
            an = _mock_analisis_b51(dt.date(2026, 11, 24))
            S.CACHE["2026-11-24"] = {"res": an, "path": "", "hora": "12:00 PM", "bankroll": 100.0}
            S._correr = lambda f, bankroll=None: S.CACHE["2026-11-24"]

            client = _auth_client()
            raw_client = TestClient(S.app)
            # 1. Intentar forzar bankroll=999999 en GET /api/jornada -> devuelve 100.0 canónica
            rj = client.get("/api/jornada?fecha=2026-11-24&bankroll=999999")
            assert rj.status_code == 200
            assert rj.json()["riesgo"]["bankroll"] == 100.0
            assert rj.json()["riesgo"]["riesgo_maximo_diario"] == 5.0

            # 2. Intentar manipular bankroll, stake_aprobado, kelly_completo, cuota_ejecutable y exposicion_disponible
            rs = client.post("/api/apuestas/simple", json={
                "fecha": "2026-11-24",
                "partido": "ARS vs CHE",
                "mercado": "Total OVER 2.5",
                "bankroll": 999999.0,
                "stake_aprobado": 500.0,
                "kelly_completo": 95.0,
                "cuota_ejecutable": 25.0,
                "exposicion_disponible": 50000.0,
            })
            assert rs.status_code == 200
            body_s = rs.json()
            assert body_s["bankroll_aplicado"] == 100.0
            assert body_s["stake_reservado"] <= 5.0 and body_s["stake_reservado"] != 500.0

            # 3. Intentar manipular cuota inventada=50.0 / cuota_total=999.0 en ticket libre -> backend ignora cuotas del cliente y aplica cuotas reales (2.10 * 1.45 = 3.045)
            rt_free = client.post("/api/tickets", json={
                "fecha": "2026-11-24", "bankroll": 999999.0, "stake": 10.0, "cuota_total": 999.0,
                "patas": [
                    {"partido": "ARS vs CHE", "mercado": "Total OVER 2.5", "cuota": 50.0},
                    {"partido": "RMA vs BAR", "mercado": "Doble Oportunidad", "cuota": 50.0},
                ],
            })
            assert rt_free.status_code == 200
            assert abs(rt_free.json()["cuota_total"] - round(2.10 * 1.45, 4)) < 1e-3

            # 4. Endpoint administrativo controlado de banca con autenticación, validación y auditoría
            import os
            orig_tok = os.environ.get("FPL_ADMIN_TOKEN")
            os.environ["FPL_ADMIN_TOKEN"] = "tok_test_b51_seguro"
            try:
                r_unauth = raw_client.post("/api/config/banca", json={"bankroll": 200.0, "confirmado": True})
                assert r_unauth.status_code == 401
                hdrs = {"Authorization": "Bearer tok_test_b51_seguro"}
                r_no = raw_client.post("/api/config/banca", json={"bankroll": 200.0, "confirmado": False}, headers=hdrs)
                assert r_no.status_code == 400
                r_adm = raw_client.post("/api/config/banca", json={"bankroll": 200.0, "confirmado": True, "motivo": "Audit test"}, headers=hdrs)
                assert r_adm.status_code == 200 and r_adm.json()["banca_nueva"] == 200.0
            finally:
                if orig_tok is None:
                    os.environ.pop("FPL_ADMIN_TOKEN", None)
                else:
                    os.environ["FPL_ADMIN_TOKEN"] = orig_tok
            with H._conn() as c:
                aud = c.execute("SELECT banca_anterior, banca_nueva, motivo FROM auditoria_banca ORDER BY id DESC LIMIT 1").fetchone()
                assert aud["banca_anterior"] == 100.0 and aud["banca_nueva"] == 200.0 and aud["motivo"] == "Audit test"
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp
            S._correr = orig_correr
            S.CACHE.clear()


def test_04_distincion_exposicion_proyectada_y_reservada_y_layout_css():
    """Verifica distinción proyectada vs reservada y reglas CSS contra desbordamiento horizontal."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp, orig_correr, orig_diag = H.DB, H.BACKUPS, S._correr, S.D.generar_diagnostico
        try:
            H.DB = Path(tmp) / "proj.db"
            H.BACKUPS = Path(tmp) / "backups"
            S.CACHE.clear()
            an = _mock_analisis_b51(dt.date(2026, 11, 24))
            S.CACHE["2026-11-24"] = {"res": an, "path": "", "hora": "12:00 PM", "bankroll": 100.0}
            S._correr = lambda f, bankroll=None: S.CACHE["2026-11-24"]
            S.D.generar_diagnostico = lambda fecha, bankroll=100.0: {
                "fecha": str(fecha),
                "picks": [{
                    "partido": "ARS vs CHE", "mercado": "Total OVER 2.5", "seleccion": "Over 2.5 Goles",
                    "autorizado_operativamente": True, "stake_aprobado": 2.80, "stake_teorico": 2.80,
                    "porcentaje_banca": 2.80, "exposicion_acumulada": 0.0, "exposicion_disponible": 5.0,
                    "prob_final": 0.535, "ev_real": 0.1235, "mejor_cuota_ejecutable": 2.10,
                }],
            }
            client = _auth_client()
            rj = client.get("/api/jornada?fecha=2026-11-24").json()
            rd = client.get("/api/diagnostico?fecha=2026-11-24").json()
            assert rj["riesgo"]["exposicion_comprometida"] == 0.0
            assert rj["riesgo"]["stakes_aprobados_total"] > 0.0
            p0 = rd["picks"][0]
            assert p0["exposicion_reservada_real"] == 0.0
            assert p0["exposicion_proyectada"] == 2.80
            assert p0["cap_diario_restante"] == 5.0

            html = client.get("/legacy").text
            assert "overflow-x:clip" in html
            assert "minmax(0, 1fr)" in html
            assert "Mi Boleta" in html
            assert "getBankrollInput" not in html
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp
            S._correr = orig_correr
            S.D.generar_diagnostico = orig_diag
            S.CACHE.clear()


def test_05_fixtures_temporales_estados_poblados_y_limpieza():
    """Puebla una BD temporal aislada con los 8 escenarios multiestado y valida /api/historial sin duplicación."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "fixtures_b51.db"
            H.BACKUPS = Path(tmp) / "backups"
            with H._conn() as c:
                # 1. Apuesta simple pendiente (reserva)
                H.reservar_exposicion_atomica(
                    idempotency_key="fix:simple:1", fecha="2026-11-24", partido_key="ARS vs CHE",
                    stake=1.50, bankroll=100.0, tipo_apuesta="SIMPLE", game_id="9101",
                )
                # 2. Picks liquidados: PUSH, MEDIA_GANADA, MEDIA_PERDIDA, REVISION_MANUAL
                estados = [
                    ("9201", "P1 vs P2", "PUSH", 2.00, 2.00, 0.00, 0.0, 0.0, 1.0, "1-1"),
                    ("9202", "P3 vs P4", "MEDIA_GANADA", 2.00, 3.10, 1.10, 0.5, 0.0, 0.5, "2-1"),
                    ("9203", "P5 vs P6", "MEDIA_PERDIDA", 2.00, 1.00, -1.00, 0.0, 0.5, 0.5, "1-1"),
                    ("9204", "P7 vs P8", "REVISION_MANUAL", 2.00, None, None, None, None, None, ""),
                ]
                for gid, p, res_est, stk, imp, ben, fg, fp, fd, marc in estados:
                    c.execute(
                        """INSERT INTO picks (fecha, game_id, liga, partido, hora, mercado, seleccion, cuota, prob_real,
                                              estado, resultado, marcador, categoria, es_recomendado, stake_asignado,
                                              importe_devuelto, beneficio_neto, fraccion_ganada, fraccion_perdida,
                                              fraccion_devuelta, fuente_resultado, liquidado_at, regla_liquidacion_version,
                                              cuota_es_real, cuota_apertura, cuota_tomada, cuota_cierre, clv_cuota_pct, clv_prob, clv_estado)
                           VALUES ('2026-11-23',?,?,?,?,?,?,2.10,0.55,'LUZ VERDE',?,?,'RECOMENDADO',1,?,?,?,?,?,?,'espn','2026-11-23T22:00:00Z','v4_multiestado',1,2.00,2.10,1.95,7.69,0.0366,'DISPONIBLE')""",
                        (gid, "eng.1", p, "15:00", "AH -0.25", "Local -0.25", res_est, marc, stk, imp, ben, fg, fp, fd),
                    )
            # 3. Tickets: 2 piernas pendiente, 1 pierna anulada, ticket liquidado GANADA
            H.guardar_ticket({
                "fecha": "2026-11-24", "bankroll": 100.0, "stake": 1.50, "cuota_total": 3.05, "prob_conjunta": 0.39,
                "patas": [
                    {"game_id": "9301", "partido": "BAY vs BVB", "mercado": "Total OVER 2.5", "seleccion": "Over 2.5", "cuota": 1.80},
                    {"game_id": "9302", "partido": "PSG vs OL", "mercado": "Ambos Marcan", "seleccion": "Sí", "cuota": 1.69},
                ],
            })
            H.guardar_ticket({
                "fecha": "2026-11-24", "bankroll": 100.0, "stake": 1.00, "cuota_total": 1.85, "prob_conjunta": 0.50,
                "patas": [
                    {"game_id": "9303", "partido": "INT vs MIL", "mercado": "Total OVER 2.5", "seleccion": "Over 2.5", "cuota": 1.85, "estado_liquidacion": "GANADA"},
                    {"game_id": "9304", "partido": "JUV vs NAP", "mercado": "Doble Oportunidad", "seleccion": "1X", "cuota": 1.40, "estado_liquidacion": "ANULADA"},
                ],
            })
            H.guardar_ticket({
                "fecha": "2026-11-23", "bankroll": 100.0, "stake": 1.50, "cuota_total": 2.40, "prob_conjunta": 0.45,
                "resultado": "GANADA",
                "patas": [
                    {"game_id": "9305", "partido": "ATM vs SEV", "mercado": "Total OVER 1.5", "seleccion": "Over 1.5", "cuota": 1.50},
                    {"game_id": "9306", "partido": "VAL vs BET", "mercado": "Doble Oportunidad", "seleccion": "1X", "cuota": 1.60},
                ],
            })

            client = _auth_client()
            rh = client.get("/api/historial?verificar=false&incluir_bloqueados=true").json()
            picks_res = {p["resultado"] for p in rh["picks"]}
            assert {"PUSH", "MEDIA_GANADA", "MEDIA_PERDIDA", "REVISION_MANUAL"}.issubset(picks_res)
            tks = rh["tickets_resumen"]["tickets"]
            assert len(tks) == 3
            assert H.exposicion_diaria("2026-11-24") == 4.00  # 1.50 simple + 1.50 tk1 + 1.00 tk2 (sin duplicar)
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp
    assert not Path(tmp).exists()


if __name__ == "__main__":
    tests = [
        test_01_idempotencia_get_jornada_triple_llamada,
        test_02_conciliacion_14_filas_y_beneficio_historico_real_db,
        test_03_proteccion_banca_y_manipulacion_cliente,
        test_04_distincion_exposicion_proyectada_y_reservada_y_layout_css,
        test_05_fixtures_temporales_estados_poblados_y_limpieza,
    ]
    for t in tests:
        t()
        print(f"  [PASS] {t.__name__}")
    print(f"\nRESULTADO BLOQUE 5.1 AUDITORIA: {len(tests)}/{len(tests)} PASS, 0 FAIL")
