"""Suite de auditoría Bloque 6.1.1: integración operativa y atomicidad de capturas inmutables."""
import datetime as dt
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fuentes as F
import historial as H
import main as P


def _partido_fixture(gid="9950", partido="ARS vs CHE"):
    return {
        "id": gid, "liga": "eng.1", "liga_nombre": "Premier League", "partido": partido,
        "hora": "03:00 PM", "inicio_iso": "2026-11-24T19:00:00+00:00",
        "estado": "Scheduled",
        "home": {"id": "1", "abbr": "ARS", "nombre": "Arsenal", "short_nombre": "Arsenal", "logo": "", "record": "8-2-1", "forma": "WWWDW"},
        "away": {"id": "2", "abbr": "CHE", "nombre": "Chelsea", "short_nombre": "Chelsea", "logo": "", "record": "6-3-2", "forma": "WDLWW"},
        "dk": {"total": 2.5, "ml_home": None, "ml_draw": None, "ml_away": None, "es_ejecutable_prepartido": False},
    }


def _sel_prepartido(prob=0.58, cuota=1.95):
    return {
        "tipo": "Ambos Marcan", "seleccion": "Ambos Marcan — SÍ",
        "cuota": cuota, "cuota_est": False, "prob": prob, "prob_novig": 0.51,
        "ventaja": round(prob * cuota - 1.0, 4), "estado": "LUZ VERDE",
        "cotizacion": {
            "valor": cuota, "fuente": "oddsapi", "bookmaker": "bet365",
            "captured_at": "2026-11-24T16:00:00+00:00",
            "temporalidad_cuota": "CUOTA_PREPARTIDO_CAPTURADA",
            "es_directa": True, "es_sintetica": False, "es_fresca": True, "mejor_ejecutable": cuota,
        },
    }


def test_01_02_05_06_07_flujo_captura_vinculo_versiones_y_liquidacion():
    """Prueba captura prepartido válida, vínculo prediccion_captura_id, no duplicación, versionado y liquidación."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "integ.db"
            H.BACKUPS = Path(tmp) / "backups"
            H.migrar_esquema(H.DB)
            g = _partido_fixture()
            a = {"g": g, "sh": {"pj": 10}, "sa": {"pj": 10}, "proy": {"cal_h": 1.6, "cal_a": 1.2}, "sel": [_sel_prepartido(0.58, 1.95)]}

            # 1 y 2. Captura generada y vinculada en picks
            H.registrar_jornada("2026-11-24", [a])
            caps1 = H.listar_capturas_prediccion(game_id="9950")
            assert len(caps1) == 1 and caps1[0]["version_captura"] == 1
            with H._conn() as c:
                pk1 = c.execute("SELECT prediccion_captura_id, prediccion_at FROM picks WHERE game_id='9950'").fetchone()
                assert pk1["prediccion_captura_id"] == caps1[0]["id"]
                assert pk1["prediccion_at"] == caps1[0]["prediccion_at"]

            # 5. Repetir misma jornada idéntica -> NO duplica capturas
            H.registrar_jornada("2026-11-24", [a])
            assert len(H.listar_capturas_prediccion(game_id="9950")) == 1

            # 6. Predicción diferente -> nueva versión v2 sin sobrescribir v1
            a2 = {"g": g, "sh": {"pj": 10}, "sa": {"pj": 10}, "proy": {"cal_h": 1.75, "cal_a": 1.25}, "sel": [_sel_prepartido(0.62, 1.95)]}
            H.registrar_jornada("2026-11-24", [a2])
            caps2 = H.listar_capturas_prediccion(game_id="9950")
            assert len(caps2) == 2 and [x["version_captura"] for x in caps2] == [1, 2]
            assert caps2[0]["probabilidad_modelo"] == 0.58 and caps2[1]["probabilidad_modelo"] == 0.62

            # 7. Liquidar el pick no modifica la captura original ni su vínculo
            with H._conn() as c:
                c.execute("UPDATE picks SET resultado='GANADA', liquidado_at='2026-11-24T22:00:00Z' WHERE game_id='9950'")
                pk_liq = c.execute("SELECT prediccion_captura_id FROM picks WHERE game_id='9950'").fetchone()
                assert pk_liq["prediccion_captura_id"] == caps2[0]["id"]
            assert len(H.listar_capturas_prediccion(game_id="9950")) == 2
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_03_04_rechazo_postpartido_sintetica_y_sin_timestamp():
    """Cuotas postpartido, sin timestamp, sintéticas o de cierre no generan capturas ejecutables."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "excl.db"
            H.BACKUPS = Path(tmp) / "backups"
            H.migrar_esquema(H.DB)
            g = _partido_fixture()

            s_post = _sel_prepartido()
            s_post["tipo"] = "Total OVER 2.5"
            s_post["seleccion"] = "Over 2.5"
            s_post["cotizacion"] = dict(s_post["cotizacion"], captured_at="2026-11-24T20:00:00+00:00", temporalidad_cuota="CUOTA_POSTPARTIDO")

            s_notime = _sel_prepartido()
            s_notime["tipo"] = "Total UNDER 2.5"
            s_notime["seleccion"] = "Under 2.5"
            s_notime["cotizacion"] = dict(s_notime["cotizacion"], captured_at=None, temporalidad_cuota="CUOTA_TEMPORALIDAD_DESCONOCIDA")

            s_sint = _sel_prepartido()
            s_sint["tipo"] = "Doble Oportunidad"
            s_sint["seleccion"] = "1X"
            s_sint["cotizacion"] = dict(s_sint["cotizacion"], es_directa=False, es_sintetica=True, tipo_cuota="SINTETICA", mejor_ejecutable=None)

            H.registrar_jornada("2026-11-24", [{"g": g, "sh": {"pj": 10}, "sa": {"pj": 10}, "sel": [s_post, s_notime, s_sint]}])
            assert H.listar_capturas_prediccion(game_id="9950") == []
            with H._conn() as c:
                n_picks = c.execute("SELECT COUNT(*) FROM picks WHERE game_id='9950'").fetchone()[0]
                n_vinc = c.execute("SELECT COUNT(*) FROM picks WHERE game_id='9950' AND prediccion_captura_id IS NOT NULL").fetchone()[0]
                assert n_picks == 3 and n_vinc == 0
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_08_atomicidad_fallos_y_reintento_sin_huerfanos():
    """Fallos antes/después de insertar captura o al registrar pick revierten toda la transacción sin huérfanos."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        orig_ins = H._insertar_captura_inmutable_en_conn
        try:
            H.DB = Path(tmp) / "atom.db"
            H.BACKUPS = Path(tmp) / "backups"
            H.migrar_esquema(H.DB)
            g = _partido_fixture()
            a = {"g": g, "sh": {"pj": 10}, "sa": {"pj": 10}, "sel": [_sel_prepartido()]}

            # A. Fallo antes de insertar captura
            def _boom_antes(c, cap):
                raise RuntimeError("FALLO_ANTES_CAPTURA")
            H._insertar_captura_inmutable_en_conn = _boom_antes
            try:
                H.registrar_jornada("2026-11-24", [a])
                assert False
            except RuntimeError:
                pass
            assert H.listar_capturas_prediccion() == []

            # B. Fallo después de insertar captura (en segunda selección o al insertar pick)
            def _boom_despues(c, cap):
                orig_ins(c, cap)
                raise RuntimeError("FALLO_DESPUES_CAPTURA")
            H._insertar_captura_inmutable_en_conn = _boom_despues
            try:
                H.registrar_jornada("2026-11-24", [a])
                assert False
            except RuntimeError:
                pass
            # Rollback completo: 0 capturas huérfanas y 0 picks
            assert H.listar_capturas_prediccion() == []
            with H._conn() as c:
                assert c.execute("SELECT COUNT(*) FROM picks").fetchone()[0] == 0

            # C. Reintento exitoso tras transacción fallida
            H._insertar_captura_inmutable_en_conn = orig_ins
            H.registrar_jornada("2026-11-24", [a])
            caps = H.listar_capturas_prediccion(game_id="9950")
            assert len(caps) == 1
            with H._conn() as c:
                pk = c.execute("SELECT prediccion_captura_id FROM picks WHERE game_id='9950'").fetchone()
                assert pk["prediccion_captura_id"] == caps[0]["id"]
        finally:
            H._insertar_captura_inmutable_en_conn = orig_ins
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_09_flujo_real_main_generar_analizar_a_captura():
    """El flujo real main.generar -> main.analizar -> H.registrar_jornada genera capturas inmutables automáticamente."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp, orig_rep = H.DB, H.BACKUPS, P.REPORTES
        orig_part, orig_bzz, orig_odd, orig_tab, orig_l5, orig_pl, orig_ex = (
            F.partidos, F.obtener_cuotas_bzzoiro_detalladas, F.obtener_cuotas_oddsapi_detalladas,
            F.tabla_liga, F.ultimos5, F.plantilla, P.generar_excel,
        )
        orig_leer = P.leer_cuotas_detalladas
        try:
            H.DB = Path(tmp) / "real_flow.db"
            H.BACKUPS = Path(tmp) / "backups"
            P.REPORTES = Path(tmp) / "reportes"
            g = _partido_fixture(gid="9988")
            ahora_pre = "2026-11-24T16:00:00+00:00"
            cat_bzz = {
                "ARS vs CHE": {
                    "btts_si": F.construir_cotizacion(
                        valor=2.05, fuente="bzzoiro", bookmaker="bet365", mercado="btts", clave="btts_si",
                        linea=None, seleccion="Ambos Marcan — SÍ", captured_at=ahora_pre,
                        es_directa=True, es_sintetica=False, ahora_utc=dt.datetime(2026, 11, 24, 16, 5, tzinfo=dt.timezone.utc),
                        event_id="ev9988", mercado_completo=True, lados_operador={"si": 2.05, "no": 1.85},
                        inicio_iso=g["inicio_iso"],
                    ),
                    "btts_no": F.construir_cotizacion(
                        valor=1.85, fuente="bzzoiro", bookmaker="bet365", mercado="btts", clave="btts_no",
                        linea=None, seleccion="Ambos Marcan — NO", captured_at=ahora_pre,
                        es_directa=True, es_sintetica=False, ahora_utc=dt.datetime(2026, 11, 24, 16, 5, tzinfo=dt.timezone.utc),
                        event_id="ev9988", mercado_completo=True, lados_operador={"si": 2.05, "no": 1.85},
                        inicio_iso=g["inicio_iso"],
                    ),
                }
            }
            F.partidos = lambda f: [g]
            P.leer_cuotas_detalladas = lambda f, juegos=None: ({}, [])
            F.obtener_cuotas_bzzoiro_detalladas = lambda f, juegos: (cat_bzz, {"completo": True, "paginas": 1})
            F.obtener_cuotas_oddsapi_detalladas = lambda juegos, **kw: {}
            F.tabla_liga = lambda slug, **kw: ({"1": {"pj": 10, "gf_pg": 2.0, "gc_pg": 1.1}, "2": {"pj": 10, "gf_pg": 1.6, "gc_pg": 1.3}}, {"lg_home": 1.5, "lg_away": 1.2})
            F.ultimos5 = lambda slug, tid, **kw: [{"fecha": "2026-11-18", "pf": 2, "pa": 1}]
            F.plantilla = lambda slug, tid, **kw: []
            P.generar_excel = lambda *a, **kw: None

            P.generar(dt.date(2026, 11, 24), log=lambda *_: None)
            caps = H.listar_capturas_prediccion(game_id="9988")
            assert len(caps) >= 1
            assert all(c["estado_temporal"] == "PREPARTIDO_VERIFICADO" for c in caps)
            with H._conn() as c:
                vinc = c.execute("SELECT COUNT(*) FROM picks WHERE game_id='9988' AND prediccion_captura_id IS NOT NULL").fetchone()[0]
                assert vinc == len(caps)
        finally:
            F.partidos, F.obtener_cuotas_bzzoiro_detalladas, F.obtener_cuotas_oddsapi_detalladas = orig_part, orig_bzz, orig_odd
            F.tabla_liga, F.ultimos5, F.plantilla, P.generar_excel = orig_tab, orig_l5, orig_pl, orig_ex
            P.leer_cuotas_detalladas = orig_leer
            H.DB, H.BACKUPS, P.REPORTES = orig_db, orig_bkp, orig_rep


def test_10_preservacion_registros_legacy_sin_capturas_ficticias():
    """Los registros legacy de producción permanecen intactos sin capturas ficticias."""
    bkp = Path(__file__).resolve().parent.parent / "backups" / "historial_v3_pre_b611.db"
    if not bkp.exists():
        return
    c = sqlite3.connect(f"file:{bkp.as_posix()}?mode=ro", uri=True)
    assert c.execute("SELECT COUNT(*) FROM predicciones_capturas").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM picks WHERE resultado!='PENDIENTE' AND prediccion_captura_id IS NULL").fetchone()[0] == 377
    c.close()


if __name__ == "__main__":
    tests = [
        test_01_02_05_06_07_flujo_captura_vinculo_versiones_y_liquidacion,
        test_03_04_rechazo_postpartido_sintetica_y_sin_timestamp,
        test_08_atomicidad_fallos_y_reintento_sin_huerfanos,
        test_09_flujo_real_main_generar_analizar_a_captura,
        test_10_preservacion_registros_legacy_sin_capturas_ficticias,
    ]
    for t in tests:
        t()
        print(f"  [PASS] {t.__name__}")
    print(f"\nRESULTADO BLOQUE 6.1.1 INTEGRACION CAPTURAS: {len(tests)}/{len(tests)} PASS, 0 FAIL")
