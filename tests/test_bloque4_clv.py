"""Suite de pruebas obligatorias Bloque 4 (Sección 9.3): Captura Histórica de Cuotas, CLV y Refresco Multi-Día.
100% simulada en local (cero llamadas HTTP externas y cero créditos reales consumidos).
Ejecución: python tests/test_bloque4_clv.py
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

import fuentes as F
import gestion_riesgo as GR
import historial as H
import server as S


def _snap_partido(gid="g500", cuota_over=2.00, cuota_under=1.90, bm="pinnacle", linea=2.5,
                  cap_iso="2026-11-24T12:00:00Z", ini_iso="2026-11-24T20:00:00Z", estado="Scheduled"):
    lados = {"over": cuota_over, "under": cuota_under}
    cot = F.construir_cotizacion(
        valor=cuota_over, fuente="oddsapi", bookmaker=bm, mercado="totals", clave="over25",
        linea=linea, seleccion="Over 2.5 Goles", captured_at=cap_iso, es_directa=True, es_sintetica=False,
        ahora_utc=dt.datetime.fromisoformat(cap_iso.replace("Z", "+00:00")),
        event_id="ev_500", mercado_completo=True, lados_operador=lados,
    )
    return {
        "g": {
            "id": gid, "liga": "eng.1", "partido": "ARS vs CHE", "hora": "04:00 PM",
            "inicio_iso": ini_iso, "estado": estado,
            "home": {"nombre": "Arsenal"}, "away": {"nombre": "Chelsea"},
        },
        "catalogo_cuotas": {"over25": cot},
    }


def _registrar_pick_base(gid="g500", cuota_tomada=2.05, prob_novig=0.50):
    g = {
        "id": gid, "liga": "eng.1", "partido": "ARS vs CHE", "hora": "04:00 PM",
        "inicio_iso": "2026-11-24T20:00:00Z", "estado": "Scheduled",
        "home": {"nombre": "Arsenal"}, "away": {"nombre": "Chelsea"}, "dk": {"total": 2.5},
    }
    sel = [{
        "tipo": "Total OVER 2.5", "seleccion": "Over 2.5 Goles", "linea_alt": 2.5,
        "cuota": cuota_tomada, "cuota_est": False, "prob": 0.54, "prob_novig": prob_novig,
        "ev_real": round(0.54 * cuota_tomada - 1.0, 4), "ev_ajustado": 0.05,
        "tipo_cuota": "DIRECTA", "cuota_directa": True, "cuota_fresca": True, "cuota_obsoleta": False,
        "fuente_cuota": "oddsapi", "bookmaker": "pinnacle", "cuota_captured_at": "2026-11-24T14:00:00Z",
        "event_id_cuota": "ev_500", "estado": "LUZ VERDE",
    }]
    H.registrar_jornada("2026-11-24", [{"g": g, "sh": {"pj": 10}, "sa": {"pj": 10}, "sel": sel}])


# 1, 2, 3, 4 y 9: Apertura, cuota tomada, cierre prepartido, exclusión post-inicio y CLV positivo
def test_01_apertura_tomada_cierre_y_exclusion_en_directo():
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "clv1.db"
            H.BACKUPS = Path(tmp) / "backups"
            _registrar_pick_base(cuota_tomada=2.10, prob_novig=0.4902)

            # Apertura 12:00 UTC @ 2.05; intermedia 16:00 @ 1.95; cierre válido 19:50 @ 1.85;
            # y observación EN DIRECTO 20:15 @ 1.40 (posterior al inicio 20:00 -> DEBE excluirse del cierre)
            H.registrar_snapshots_clv("2026-11-24", [_snap_partido(cuota_over=2.05, cuota_under=1.85, cap_iso="2026-11-24T12:00:00Z")])
            H.registrar_snapshots_clv("2026-11-24", [_snap_partido(cuota_over=1.95, cuota_under=1.95, cap_iso="2026-11-24T16:00:00Z")])
            H.registrar_snapshots_clv("2026-11-24", [_snap_partido(cuota_over=1.85, cuota_under=2.05, cap_iso="2026-11-24T19:50:00Z")])
            H.registrar_snapshots_clv("2026-11-24", [_snap_partido(cuota_over=1.40, cuota_under=3.10, cap_iso="2026-11-24T20:15:00Z", estado="In Progress")])

            H.actualizar_clv_picks("2026-11-24")
            with H._conn() as c:
                r = dict(c.execute("SELECT * FROM picks WHERE game_id='g500'").fetchone())
            assert r["cuota_apertura"] == 2.05 and r["cuota_apertura_at"] == "2026-11-24T12:00:00+00:00"
            assert r["cuota_tomada"] == 2.10
            assert r["cuota_cierre"] == 1.85 and r["cuota_cierre_at"] == "2026-11-24T19:50:00+00:00"
            # CLV cuota = ((2.10 / 1.85) - 1) * 100 = +13.51%
            assert abs(r["clv_cuota_pct"] - 13.51) < 0.05
            # Convención Bloque 4.1: CLV_prob = P_cierre_novig - P_entrada_novig > 0 (cierre ~0.525 > entrada 0.4902)
            assert r["prob_cierre_novig"] > 0.50
            assert r["clv_prob"] == round(r["prob_cierre_novig"] - 0.4902, 4) and r["clv_prob"] > 0
            assert r["clv_estado"] == "CALCULADO"
            fuentes = json.loads(r["clv_fuentes_json"])
            assert fuentes["version"] == "clv_v4_1"
            assert fuentes["referencia_clv_prob"] == "pinnacle"
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


# 5 y 11: Evento sin cierre prepartido disponible -> CLV NO_DISPONIBLE (no fabrica datos)
def test_02_sin_cierre_disponible_no_fabrica_clv():
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "clv_nocierre.db"
            H.BACKUPS = Path(tmp) / "backups"
            _registrar_pick_base(cuota_tomada=2.00)
            # Solo llega snapshot en directo posterior al inicio -> no es válido para cierre
            H.registrar_snapshots_clv("2026-11-24", [_snap_partido(cuota_over=1.50, cap_iso="2026-11-24T20:10:00Z", estado="In Progress")])
            H.actualizar_clv_picks("2026-11-24")
            with H._conn() as c:
                r = dict(c.execute("SELECT * FROM picks WHERE game_id='g500'").fetchone())
            assert r["clv_estado"] == "NO_DISPONIBLE"
            assert r["clv_cuota_pct"] is None and r["clv_prob"] is None
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


# 6 y 7: Mercado incompleto en cierre -> sin devigging; casas diferentes no mezcladas
def test_03_mercado_incompleto_sin_devigging_y_casas_no_mezcladas():
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "clv_inc.db"
            H.BACKUPS = Path(tmp) / "backups"
            with H._conn() as c:
                c.execute(
                    """INSERT INTO odds_snapshots
                       (fecha, game_id, liga, partido, captured_at, mercado, seleccion, linea, bookmaker,
                        fuente, cuota, captured_at_utc, estado_mercado, capture_id, es_valida_clv, lados_json, inicio_iso)
                       VALUES ('2026-11-24','g1','eng.1','A vs B','2026-11-24T18:00:00+00:00','totals',
                       'Over 2.5 Goles',2.5,'pinnacle','oddsapi',1.92,'2026-11-24T18:00:00+00:00',
                       'PREPARTIDO','cap_inc_1',1,NULL,'2026-11-24T20:00:00+00:00')"""
                )
                res = H.calcular_clv_desde_snapshots(
                    c, game_id="g1", mercado="Total OVER 2.5", seleccion="Over 2.5 Goles",
                    linea=2.5, cuota_tomada=2.00, prob_entrada_novig=0.51, inicio_iso="2026-11-24T20:00:00Z",
                )
            assert res["clv_cuota_pct"] is not None
            assert res["prob_cierre_novig"] is None and res["clv_prob"] is None
            assert res["clv_metodo"] == "clv_v4_1:solo_cuota_directa"
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


# 8: Línea distinta en cierre no se compara silenciosamente como equivalente
def test_04_linea_distinta_no_comparada():
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "clv_ln.db"
            H.BACKUPS = Path(tmp) / "backups"
            _registrar_pick_base(cuota_tomada=2.00)
            H.registrar_snapshots_clv("2026-11-24", [_snap_partido(cuota_over=2.00, linea=2.5, cap_iso="2026-11-24T12:00:00Z")])
            H.registrar_snapshots_clv("2026-11-24", [_snap_partido(cuota_over=1.75, linea=2.25, cap_iso="2026-11-24T19:30:00Z")])
            H.actualizar_clv_picks("2026-11-24")
            with H._conn() as c:
                r = dict(c.execute("SELECT * FROM picks WHERE game_id='g500'").fetchone())
            assert r["clv_estado"] == "LINEA_MODIFICADA"
            assert r["movimiento_linea"] == -0.25
            assert r["clv_cuota_pct"] is None and r["clv_prob"] is None
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


# 10: CLV_prob positivo, negativo, cero y rechazo de operadores mezclados (Bloque 4.1)
def test_05_clv_positivo_negativo_cero_y_operadores_mezclados():
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "clv_signos.db"
            H.BACKUPS = Path(tmp) / "backups"
            with H._conn() as c:
                # Caso 1: cierre Pinnacle {"over": 1.72, "under": 2.20} -> P_cierre_novig = 0.5612 (con 1.72/2.20 ~ 0.5612; ajustamos exacto 0.5600)
                # Con 1.70 y 2.1636 -> P_cierre_novig = (1/1.70)/(1/1.70 + 1/2.1636) = 0.5600
                c.execute(
                    """INSERT INTO odds_snapshots
                       (fecha, game_id, liga, partido, captured_at, mercado, seleccion, linea, bookmaker,
                        fuente, cuota, captured_at_utc, estado_mercado, capture_id, es_valida_clv, lados_json, inicio_iso)
                       VALUES ('2026-11-24','g_fav','eng.1','A vs B','2026-11-24T19:45:00+00:00','totals',
                       'Over 2.5 Goles',2.5,'pinnacle','oddsapi',1.70,'2026-11-24T19:45:00+00:00',
                       'PREPARTIDO','cap_fav',1,'{"over":1.70,"under":2.1636}','2026-11-24T20:00:00+00:00')"""
                )
                # Caso favorable obligatorio: P_entrada=0.5385, P_cierre=0.5600 -> CLV_prob = +0.0215 (y O_tom=1.87 vs 1.70 -> +10.0%)
                r_pos = H.calcular_clv_desde_snapshots(
                    c, game_id="g_fav", mercado="Total OVER 2.5", seleccion="Over 2.5 Goles",
                    linea=2.5, cuota_tomada=1.87, prob_entrada_novig=0.5385,
                    inicio_iso="2026-11-24T20:00:00Z", bookmaker_referencia="pinnacle",
                )
                assert r_pos["prob_cierre_novig"] == 0.5600
                assert r_pos["clv_prob"] == 0.0215
                assert r_pos["clv_cuota_pct"] == 10.0

                # Caso 2: cierre Pinnacle {"over": 1.80, "under": 2.10} -> P_cierre_novig = 0.5385
                c.execute(
                    """INSERT INTO odds_snapshots
                       (fecha, game_id, liga, partido, captured_at, mercado, seleccion, linea, bookmaker,
                        fuente, cuota, captured_at_utc, estado_mercado, capture_id, es_valida_clv, lados_json, inicio_iso)
                       VALUES ('2026-11-24','g_desf','eng.1','A vs B','2026-11-24T19:45:00+00:00','totals',
                       'Over 2.5 Goles',2.5,'pinnacle','oddsapi',1.80,'2026-11-24T19:45:00+00:00',
                       'PREPARTIDO','cap_desf',1,'{"over":1.80,"under":2.10}','2026-11-24T20:00:00+00:00')"""
                )
                # Caso desfavorable obligatorio: P_entrada=0.5600, P_cierre=0.5385 -> CLV_prob = -0.0215 (y O_tom=1.71 vs 1.80 -> -5.0%)
                r_neg = H.calcular_clv_desde_snapshots(
                    c, game_id="g_desf", mercado="Total OVER 2.5", seleccion="Over 2.5 Goles",
                    linea=2.5, cuota_tomada=1.71, prob_entrada_novig=0.5600,
                    inicio_iso="2026-11-24T20:00:00Z", bookmaker_referencia="pinnacle",
                )
                assert r_neg["prob_cierre_novig"] == 0.5385
                assert r_neg["clv_prob"] == -0.0215
                assert r_neg["clv_cuota_pct"] == -5.0

                # Caso 3: CLV_prob == 0 cuando no hubo movimiento
                r_cero = H.calcular_clv_desde_snapshots(
                    c, game_id="g_desf", mercado="Total OVER 2.5", seleccion="Over 2.5 Goles",
                    linea=2.5, cuota_tomada=1.80, prob_entrada_novig=0.5385,
                    inicio_iso="2026-11-24T20:00:00Z", bookmaker_referencia="pinnacle",
                )
                assert r_cero["clv_prob"] == 0.0 and r_cero["clv_cuota_pct"] == 0.0

                # Caso 4: Operadores mezclados (apertura bet365 vs cierre pinnacle) -> rechaza clv_prob sin inventar
                c.execute(
                    """INSERT INTO odds_snapshots
                       (fecha, game_id, liga, partido, captured_at, mercado, seleccion, linea, bookmaker,
                        fuente, cuota, captured_at_utc, estado_mercado, capture_id, es_valida_clv, lados_json, inicio_iso)
                       VALUES ('2026-11-24','g_mix','eng.1','A vs B','2026-11-24T12:00:00+00:00','totals',
                       'Over 2.5 Goles',2.5,'bet365','oddsapi',1.90,'2026-11-24T12:00:00+00:00',
                       'PREPARTIDO','cap_mix1',1,'{"over":1.90,"under":1.95}','2026-11-24T20:00:00+00:00')"""
                )
                c.execute(
                    """INSERT INTO odds_snapshots
                       (fecha, game_id, liga, partido, captured_at, mercado, seleccion, linea, bookmaker,
                        fuente, cuota, captured_at_utc, estado_mercado, capture_id, es_valida_clv, lados_json, inicio_iso)
                       VALUES ('2026-11-24','g_mix','eng.1','A vs B','2026-11-24T19:45:00+00:00','totals',
                       'Over 2.5 Goles',2.5,'pinnacle','oddsapi',1.80,'2026-11-24T19:45:00+00:00',
                       'PREPARTIDO','cap_mix2',1,'{"over":1.80,"under":2.10}','2026-11-24T20:00:00+00:00')"""
                )
                r_mix = H.calcular_clv_desde_snapshots(
                    c, game_id="g_mix", mercado="Total OVER 2.5", seleccion="Over 2.5 Goles",
                    linea=2.5, cuota_tomada=1.90, prob_entrada_novig=0.51, inicio_iso="2026-11-24T20:00:00Z",
                )
                assert r_mix["clv_prob"] is None
                assert r_mix["clv_metodo"] == "clv_v4_1:operadores_distintos_sin_clv_prob"
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


# 12, 13 y 14: Timestamps UTC coherentes, deduplicación de snapshots y repetición idempotente
def test_06_timestamps_utc_y_deduplicacion_snapshots():
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "clv_dedup.db"
            H.BACKUPS = Path(tmp) / "backups"
            part = [_snap_partido(cap_iso="2026-11-24T14:00:00-04:00")]  # 18:00 UTC
            n1 = H.registrar_snapshots_clv("2026-11-24", part)
            n2 = H.registrar_snapshots_clv("2026-11-24", part)
            assert n1 == 1 and n2 == 0
            with H._conn() as c:
                row = c.execute("SELECT captured_at_utc, estado_mercado FROM odds_snapshots").fetchone()
                assert row["captured_at_utc"] == "2026-11-24T18:00:00+00:00"
                assert row["estado_mercado"] == "PREPARTIDO"
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


# 15, 16, 17, 18 y 19: Refresco hoy + mañana, cambio de fecha, TTL, error de API y 0 créditos reales
def test_07_refresco_multidia_server_cambio_fecha_y_errores():
    S.CACHE.clear()
    S.ULTIMA_EJECUCION_FECHA.clear()
    llamadas = []

    def _fake_correr(fecha):
        f_s = str(fecha)
        llamadas.append(f_s)
        if f_s == "2026-11-25":
            raise RuntimeError("Fallo simulado con apiKey=NO_EXPONER_JAMAS")
        S.CACHE[f_s] = {"res": {}, "path": "", "hora": "12:00 PM"}
        return S.CACHE[f_s]

    # Ciclo 1: refresca hoy (2026-11-24) y mañana (2026-11-25). Mañana falla, pero hoy sobrevive y clave no se filtra.
    r1 = S.refrescar_ciclo_multidia(
        dt.date(2026, 11, 24), ttl_minimo_seg=600.0, correr_fn=_fake_correr, verificar_fn=lambda: 0, ahora_monotonic=1000.0,
    )
    assert r1["fechas"] == ["2026-11-24", "2026-11-25"]
    assert r1["resultados"]["2026-11-24"]["estado"] == "REFRESCADO"
    assert r1["resultados"]["2026-11-25"]["estado"] == "ERROR"
    assert "NO_EXPONER_JAMAS" not in r1["resultados"]["2026-11-25"]["error"]

    # Ciclo 2 a los +100s (<600s TTL): hoy se omite por política de actualización, no re-descarga innecesariamente
    r2 = S.refrescar_ciclo_multidia(
        dt.date(2026, 11, 24), ttl_minimo_seg=600.0, correr_fn=_fake_correr, verificar_fn=lambda: 0, ahora_monotonic=1100.0,
    )
    assert r2["resultados"]["2026-11-24"]["estado"] == "OMITIDO_POR_TTL"

    # Cambio de fecha por zona horaria VET (2026-11-25 02:00 UTC son 22:00 VET del 2026-11-24; 04:05 UTC ya es 2026-11-25 VET)
    assert GR.fecha_operativa_hoy(dt.datetime(2026, 11, 25, 2, 0, tzinfo=dt.timezone.utc)) == dt.date(2026, 11, 24)
    assert GR.fecha_operativa_hoy(dt.datetime(2026, 11, 25, 4, 5, tzinfo=dt.timezone.utc)) == dt.date(2026, 11, 25)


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
    print(f"\nRESULTADO BLOQUE 4 CLV: {ok}/{ok + fail} PASS, {fail} FAIL")
    sys.exit(1 if fail else 0)
