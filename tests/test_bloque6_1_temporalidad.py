"""Suite de validación Bloque 6.1: corte temporal sin data leakage, separación de cuotas y capturas inmutables."""
import datetime as dt
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fuentes as F
import historial as H


def _ev_schedule(ev_id: str, fecha_iso_utc: str, home_id: str, away_id: str, gh: int, ga: int, completed: bool = True):
    return {
        "id": ev_id,
        "date": fecha_iso_utc,
        "competitions": [{
            "status": {"type": {"completed": completed}},
            "competitors": [
                {"homeAway": "home", "team": {"id": home_id, "abbreviation": "HOM", "displayName": "Home"}, "score": {"value": gh}},
                {"homeAway": "away", "team": {"id": away_id, "abbreviation": "AWY", "displayName": "Away"}, "score": {"value": ga}},
            ],
        }],
    }


def test_01_y_02_ultimos5_excluye_futuros_y_toma_5_previos():
    """Excluye partidos posteriores al corte y selecciona exactamente los 5 más recientes anteriores al corte."""
    eventos = [
        _ev_schedule("1", "2026-11-01T15:00:00Z", "10", "20", 1, 0),
        _ev_schedule("2", "2026-11-05T15:00:00Z", "10", "21", 2, 1),
        _ev_schedule("3", "2026-11-08T15:00:00Z", "10", "22", 0, 0),
        _ev_schedule("4", "2026-11-12T15:00:00Z", "10", "23", 3, 1),
        _ev_schedule("5", "2026-11-15T15:00:00Z", "10", "24", 1, 1),
        _ev_schedule("6", "2026-11-19T15:00:00Z", "10", "25", 2, 0),
        # Futuro respecto al corte 2026-11-22
        _ev_schedule("7", "2026-11-25T15:00:00Z", "10", "26", 4, 0),
    ]
    l5 = F.ultimos5("eng.1", "10", fecha_corte=dt.date(2026, 11, 22), schedule_data={"events": eventos})
    assert len(l5) == 5
    assert [x["fecha"] for x in l5] == ["2026-11-05", "2026-11-08", "2026-11-12", "2026-11-15", "2026-11-19"]


def test_03_exclusion_partido_mismo_dia_sin_garantia_de_fin():
    """Excluye partidos del mismo día cuando la hora de corte no demuestra que ya terminaron."""
    eventos = [
        _ev_schedule("1", "2026-11-20T15:00:00Z", "10", "20", 2, 0),
        # Mismo día 2026-11-24 a las 16:00Z (12:00 PM VET)
        _ev_schedule("2", "2026-11-24T16:00:00Z", "10", "21", 5, 0),
    ]
    # Corte por fecha (00:00 VET) -> excluye el del mismo día
    l5_d = F.ultimos5("eng.1", "10", fecha_corte=dt.date(2026, 11, 24), schedule_data={"events": eventos})
    assert [x["fecha"] for x in l5_d] == ["2026-11-20"]

    # Corte 1h después del inicio (17:00Z < 16:00Z + 3h) -> también excluye
    l5_1h = F.ultimos5("eng.1", "10", fecha_corte=dt.datetime(2026, 11, 24, 17, 0, tzinfo=dt.timezone.utc), schedule_data={"events": eventos})
    assert [x["fecha"] for x in l5_1h] == ["2026-11-20"]

    # Corte 4h después del inicio (20:00Z >= 16:00Z + 3h) -> ya terminó y sí es válido
    l5_4h = F.ultimos5("eng.1", "10", fecha_corte=dt.datetime(2026, 11, 24, 20, 0, tzinfo=dt.timezone.utc), schedule_data={"events": eventos})
    assert [x["fecha"] for x in l5_4h] == ["2026-11-20", "2026-11-24"]


def test_04_05_06_separacion_cuotas_postpartido_cierre_y_sin_timestamp():
    """Rechaza cuotas postpartido, distingue cierre vs prepartido y rechaza timestamps ausentes."""
    ini = "2026-11-24T19:00:00+00:00"
    ahora = dt.datetime(2026, 11, 24, 17, 0, tzinfo=dt.timezone.utc)

    # 1. Prepartido válida
    c_pre = F.construir_cotizacion(
        valor=2.05, fuente="oddsapi", bookmaker="pinnacle", mercado="totals", clave="over25",
        linea=2.5, seleccion="Over 2.5", captured_at="2026-11-24T16:30:00+00:00",
        es_directa=True, es_sintetica=False, ahora_utc=ahora, inicio_iso=ini,
    )
    assert c_pre["temporalidad_cuota"] == "CUOTA_PREPARTIDO_CAPTURADA"
    assert c_pre["mejor_ejecutable"] == 2.05 and c_pre["es_fresca"] is True

    # 2. Postpartido -> rechazada como ejecutable y marcada OBSOLETA
    c_post = F.construir_cotizacion(
        valor=2.05, fuente="oddsapi", bookmaker="pinnacle", mercado="totals", clave="over25",
        linea=2.5, seleccion="Over 2.5", captured_at="2026-11-24T19:30:00+00:00",
        es_directa=True, es_sintetica=False, ahora_utc=ahora, inicio_iso=ini,
    )
    assert c_post["temporalidad_cuota"] == "CUOTA_POSTPARTIDO"
    assert c_post["tipo_cuota"] == "OBSOLETA" and c_post["mejor_ejecutable"] is None

    # 3. Cuota de cierre -> distinguida expresamente y NO ejecutable para predicción previa
    c_cie = F.construir_cotizacion(
        valor=1.95, fuente="espn", bookmaker="dk", mercado="totals", clave="over25",
        linea=2.5, seleccion="Over 2.5", captured_at="2026-11-24T18:55:00+00:00",
        es_directa=True, es_sintetica=False, ahora_utc=ahora, inicio_iso=ini,
        tipo_temporal_hint="CUOTA_CIERRE",
    )
    assert c_cie["temporalidad_cuota"] == "CUOTA_CIERRE"
    assert c_cie["mejor_ejecutable"] is None

    # 4. Timestamp ausente -> CUOTA_TEMPORALIDAD_DESCONOCIDA y no ejecutable
    c_notime = F.construir_cotizacion(
        valor=2.05, fuente="manual", bookmaker="casa", mercado="totals", clave="over25",
        linea=2.5, seleccion="Over 2.5", captured_at=None,
        es_directa=True, es_sintetica=False, ahora_utc=ahora, inicio_iso=ini,
    )
    assert c_notime["temporalidad_cuota"] == "CUOTA_TEMPORALIDAD_DESCONOCIDA"
    assert c_notime["tipo_cuota"] == "OBSOLETA" and c_notime["mejor_ejecutable"] is None


def test_07_08_09_11_capturas_inmutables_versiones_liquidacion_y_reproducibilidad():
    """Prueba inmutabilidad por trigger SQLite, versionado, separación de liquidación y reproducibilidad."""
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "inmutable.db"
            H.BACKUPS = Path(tmp) / "backups"
            H.migrar_esquema(H.DB)

            g = {
                "id": "9901", "liga": "eng.1", "partido": "ARS vs CHE", "hora": "03:00 PM",
                "inicio_iso": "2026-11-24T19:00:00+00:00",
                "home": {"nombre": "Arsenal"}, "away": {"nombre": "Chelsea"},
                "dk": {"total": 2.5, "ml_home": 1.85, "ml_draw": 3.60, "ml_away": 4.20},
            }
            sel_v1 = [{
                "tipo": "Ambos Marcan", "seleccion": "Ambos Marcan — SÍ",
                "cuota": 1.92, "cuota_est": False, "prob": 0.58, "prob_novig": 0.51,
                "ventaja": 0.1136, "estado": "LUZ VERDE",
                "cotizacion": {
                    "valor": 1.92, "fuente": "oddsapi", "bookmaker": "bet365",
                    "captured_at": "2026-11-24T16:00:00+00:00",
                    "temporalidad_cuota": "CUOTA_PREPARTIDO_CAPTURADA",
                    "es_directa": True, "es_sintetica": False, "es_fresca": True, "mejor_ejecutable": 1.92,
                },
            }]
            H.registrar_jornada("2026-11-24", [{"g": g, "sh": {"pj": 10}, "sa": {"pj": 10}, "proy": {"cal_h": 1.6, "cal_a": 1.2}, "sel": sel_v1}])
            caps_v1 = H.listar_capturas_prediccion(game_id="9901")
            assert len(caps_v1) == 1 and caps_v1[0]["version_captura"] == 1
            assert caps_v1[0]["estado_temporal"] == "PREPARTIDO_VERIFICADO"
            payload = json.loads(caps_v1[0]["payload_reproducible_json"])
            assert payload["probabilidad_modelo"] == 0.58 and payload["proy"]["cal_h"] == 1.6

            # Intentar mutar o borrar captura inmutable -> bloqueado por triggers SQLite
            with H._conn() as c:
                for sql in (
                    "UPDATE predicciones_capturas SET probabilidad_modelo=0.99 WHERE id=1",
                    "DELETE FROM predicciones_capturas WHERE id=1",
                ):
                    try:
                        c.execute(sql)
                        assert False, f"Debió fallar por inmutabilidad: {sql}"
                    except sqlite3.DatabaseError as e:
                        assert "CAPTURA_PREDICCION_INMUTABLE" in str(e)

            # Nueva predicción con distinta probabilidad -> crea version_captura=2 sin sobrescribir v1
            sel_v2 = [dict(sel_v1[0], prob=0.61)]
            H.registrar_jornada("2026-11-24", [{"g": g, "sh": {"pj": 10}, "sa": {"pj": 10}, "proy": {"cal_h": 1.7, "cal_a": 1.2}, "sel": sel_v2}])
            caps_v2 = H.listar_capturas_prediccion(game_id="9901")
            assert len(caps_v2) == 2
            assert [x["version_captura"] for x in caps_v2] == [1, 2]
            assert caps_v2[0]["probabilidad_modelo"] == 0.58 and caps_v2[1]["probabilidad_modelo"] == 0.61

            # Liquidar el pick en picks NO altera predicciones_capturas y conserva prediccion_captura_id == 1
            with H._conn() as c:
                pk_antes = c.execute("SELECT prediccion_captura_id FROM picks WHERE game_id='9901'").fetchone()
                assert pk_antes["prediccion_captura_id"] == caps_v2[0]["id"]
                c.execute("UPDATE picks SET resultado='GANADA', liquidado_at='2026-11-24T22:00:00Z' WHERE game_id='9901'")
            caps_post = H.listar_capturas_prediccion(game_id="9901")
            assert len(caps_post) == 2 and caps_post[0]["probabilidad_modelo"] == 0.58
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_10_preservacion_registros_legacy_en_copia():
    """Migrar una copia del backup real preserva intactas las 377 filas legacy y sus métricas."""
    bkp = Path(__file__).resolve().parent.parent / "backups" / "historial_v3_pre_b61.db"
    if not bkp.exists():
        return
    with tempfile.TemporaryDirectory() as tmp:
        copia = Path(tmp) / "copia_b61.db"
        src = sqlite3.connect(f"file:{bkp.as_posix()}?mode=ro", uri=True)
        dst = sqlite3.connect(copia)
        src.backup(dst)
        dst.close()
        src.close()

        H.migrar_esquema(copia)
        H.migrar_esquema(copia)
        c = sqlite3.connect(copia)
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert c.execute("SELECT COUNT(*) FROM picks").fetchone()[0] == 538
        assert c.execute("SELECT COUNT(*) FROM picks WHERE is_legacy=1 AND prediccion_at IS NULL AND prediccion_captura_id IS NULL").fetchone()[0] >= 377
        assert c.execute("SELECT COUNT(*) FROM picks WHERE resultado!='PENDIENTE' AND beneficio_neto IS NULL").fetchone()[0] == 377
        c.close()


def test_12_tabla_liga_rechaza_datos_futuros():
    """tabla_liga reconstruye solo con partidos anteriores al corte y rechaza standings actuales en fechas pasadas."""
    hist = [
        {"fecha": "2026-11-01", "inicio_iso": "2026-11-01T15:00:00Z", "home_id": "1", "away_id": "2", "gf": 2, "ga": 0, "completed": True},
        {"fecha": "2026-11-10", "inicio_iso": "2026-11-10T15:00:00Z", "home_id": "2", "away_id": "1", "gf": 1, "ga": 3, "completed": True},
        # Partido futuro respecto al corte 2026-11-15
        {"fecha": "2026-11-20", "inicio_iso": "2026-11-20T15:00:00Z", "home_id": "1", "away_id": "2", "gf": 5, "ga": 5, "completed": True},
    ]
    eq, lg = F.tabla_liga("eng.1", fecha_corte=dt.date(2026, 11, 15), partidos_historicos=hist)
    assert lg["temporalidad"] == "RECONSTRUIDA_PRE_CORTE"
    assert eq["1"]["pj"] == 2 and eq["1"]["gf"] == 5.0 and eq["1"]["gc"] == 1.0

    # Sin partidos_historicos en fecha pasada -> NO_VERIFICABLE (nunca standings actuales)
    eq_nv, lg_nv = F.tabla_liga("eng.1", fecha_corte=dt.date(2020, 1, 1))
    assert eq_nv == {} and lg_nv["temporalidad"] == "NO_VERIFICABLE"


if __name__ == "__main__":
    tests = [
        test_01_y_02_ultimos5_excluye_futuros_y_toma_5_previos,
        test_03_exclusion_partido_mismo_dia_sin_garantia_de_fin,
        test_04_05_06_separacion_cuotas_postpartido_cierre_y_sin_timestamp,
        test_07_08_09_11_capturas_inmutables_versiones_liquidacion_y_reproducibilidad,
        test_10_preservacion_registros_legacy_en_copia,
        test_12_tabla_liga_rechaza_datos_futuros,
    ]
    for t in tests:
        t()
        print(f"  [PASS] {t.__name__}")
    print(f"\nRESULTADO BLOQUE 6.1 TEMPORALIDAD: {len(tests)}/{len(tests)} PASS, 0 FAIL")
