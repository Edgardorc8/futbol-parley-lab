"""Suite de pruebas obligatorias Bloque 4 (Sección 9.2): Liquidación Multiestado, Asiáticos, Tickets y Transacciones.
Ejecución: python tests/test_bloque4_liquidacion.py
"""
import datetime as dt
import sqlite3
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


def test_01_victoria_completa():
    r = GR.liquidar_mercado_asiatico(mercado="Total OVER 2.5", seleccion="Over 2.5", linea=2.5, marcador_final=(2, 1), cuota=1.90, stake=10.0)
    assert r["estado_liquidacion"] == "GANADA"
    assert r["fraccion_ganada"] == 1.0 and r["beneficio_neto"] == 9.0 and r["importe_devuelto"] == 19.0


def test_02_derrota_completa():
    r = GR.liquidar_mercado_asiatico(mercado="Total OVER 2.5", seleccion="Over 2.5", linea=2.5, marcador_final=(1, 1), cuota=1.90, stake=10.0)
    assert r["estado_liquidacion"] == "PERDIDA"
    assert r["fraccion_perdida"] == 1.0 and r["beneficio_neto"] == -10.0 and r["importe_devuelto"] == 0.0


def test_03_push_linea_entera():
    r = GR.liquidar_mercado_asiatico(mercado="Total OVER 2", seleccion="Over 2.0", linea=2.0, marcador_final=(1, 1), cuota=1.85, stake=10.0)
    assert r["estado_liquidacion"] == "PUSH"
    assert r["fraccion_devuelta"] == 1.0 and r["beneficio_neto"] == 0.0 and r["importe_devuelto"] == 10.0


def test_04_media_victoria():
    # Over 2.75 con 3 goles -> 50% Over 2.5 (GANADA) + 50% Over 3.0 (PUSH)
    r = GR.liquidar_mercado_asiatico(mercado="Total OVER 2.75", seleccion="Over 2.75", linea=2.75, marcador_final=(2, 1), cuota=2.00, stake=10.0)
    assert r["estado_liquidacion"] == "MEDIA_GANADA"
    assert r["fraccion_ganada"] == 0.5 and r["fraccion_devuelta"] == 0.5
    assert r["beneficio_neto"] == 5.0 and r["importe_devuelto"] == 15.0


def test_05_media_derrota():
    # Under 2.75 con 3 goles -> 50% Under 2.5 (PERDIDA) + 50% Under 3.0 (PUSH)
    r = GR.liquidar_mercado_asiatico(mercado="Total UNDER 2.75", seleccion="Under 2.75", linea=2.75, marcador_final=(2, 1), cuota=1.90, stake=10.0)
    assert r["estado_liquidacion"] == "MEDIA_PERDIDA"
    assert r["fraccion_perdida"] == 0.5 and r["fraccion_devuelta"] == 0.5
    assert r["beneficio_neto"] == -5.0 and r["importe_devuelto"] == 5.0


def test_06_over_225_con_exactamente_dos_goles():
    # Over 2.25 con 2 goles -> 50% Over 2.0 (PUSH) + 50% Over 2.5 (PERDIDA) = MEDIA_PERDIDA
    r = GR.liquidar_mercado_asiatico(mercado="Total OVER 2.25", seleccion="Over 2.25", linea=2.25, marcador_final=(1, 1), cuota=1.95, stake=20.0)
    assert r["estado_liquidacion"] == "MEDIA_PERDIDA"
    assert r["fraccion_perdida"] == 0.5 and r["fraccion_devuelta"] == 0.5
    assert r["beneficio_neto"] == -10.0 and r["importe_devuelto"] == 10.0


def test_07_under_225_con_exactamente_dos_goles():
    # Under 2.25 con 2 goles -> 50% Under 2.0 (PUSH) + 50% Under 2.5 (GANADA) = MEDIA_GANADA
    r = GR.liquidar_mercado_asiatico(mercado="Total UNDER 2.25", seleccion="Under 2.25", linea=2.25, marcador_final=(1, 1), cuota=2.00, stake=20.0)
    assert r["estado_liquidacion"] == "MEDIA_GANADA"
    assert r["fraccion_ganada"] == 0.5 and r["fraccion_devuelta"] == 0.5
    assert r["beneficio_neto"] == 10.0 and r["importe_devuelto"] == 30.0


def test_08_handicap_asiatico_entero():
    # Local -1.0 con marcador 2-1 -> margen = +1 + (-1.0) = 0 -> PUSH
    r_push = GR.liquidar_mercado_asiatico(mercado="Hándicap -1", seleccion="Arsenal -1.0", linea=-1.0, marcador_final=(2, 1), cuota=2.10, stake=10.0, home_nombre="Arsenal")
    assert r_push["estado_liquidacion"] == "PUSH" and r_push["importe_devuelto"] == 10.0
    # Local -1.0 con marcador 3-1 -> GANADA
    r_gan = GR.liquidar_mercado_asiatico(mercado="Hándicap -1", seleccion="Arsenal -1.0", linea=-1.0, marcador_final=(3, 1), cuota=2.10, stake=10.0, home_nombre="Arsenal")
    assert r_gan["estado_liquidacion"] == "GANADA" and r_gan["beneficio_neto"] == 11.0


def test_09_handicap_asiatico_cuarto():
    # Visita +0.25 con marcador 1-1 (diff_visita = 0) -> 50% +0.0 (PUSH) + 50% +0.5 (GANADA) = MEDIA_GANADA
    r = GR.liquidar_mercado_asiatico(mercado="Hándicap +0.25", seleccion="Chelsea +0.25", linea=0.25, marcador_final=(1, 1), cuota=1.90, stake=10.0, away_nombre="Chelsea")
    assert r["estado_liquidacion"] == "MEDIA_GANADA" and r["beneficio_neto"] == 4.5 and r["importe_devuelto"] == 14.5


def test_10_evento_sin_marcador_final():
    r = GR.liquidar_mercado_asiatico(mercado="Total OVER 2.5", seleccion="Over 2.5", linea=2.5, marcador_final=None, cuota=1.90, stake=10.0, estado_evento="completed")
    assert r["estado_liquidacion"] == "REVISION_MANUAL"


def test_11_evento_aplazado():
    r = GR.liquidar_mercado_asiatico(mercado="Doble Oportunidad", seleccion="Arsenal o Empate (1X)", linea=None, marcador_final=None, cuota=1.40, stake=10.0, estado_evento="Postponed")
    assert r["estado_liquidacion"] == "REVISION_MANUAL"


def test_12_evento_no_identificable_en_scoreboard():
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp, orig_http = H.DB, H.BACKUPS, F.http
        try:
            H.DB = Path(tmp) / "noid.db"
            H.BACKUPS = Path(tmp) / "backups"
            with H._conn() as c:
                c.execute(
                    """INSERT INTO picks (fecha, game_id, liga, partido, mercado, seleccion, cuota, prob_real, home_nombre, away_nombre, estado)
                       VALUES ('2026-11-24','999888','eng.1','X vs Y','Doble Oportunidad','X o Empate (1X)',1.50,0.70,'X','Y','LUZ VERDE')"""
                )
            F.http = lambda url, ttl=300: {"events": [{"id": "111", "competitions": [{"status": {"type": {"completed": True}}, "competitors": [{"homeAway": "home", "score": "1"}, {"homeAway": "away", "score": "0"}]}]}]}
            liq = H.verificar_resultados()
            assert liq == 1
            with H._conn() as c:
                res = c.execute("SELECT resultado FROM picks WHERE game_id='999888'").fetchone()[0]
                assert res == "REVISION_MANUAL"
        finally:
            H.DB, H.BACKUPS, F.http = orig_db, orig_bkp, orig_http


def test_13_ticket_todas_piernas_ganadas():
    piernas = [
        {"cuota": 1.50, "estado_liquidacion": "GANADA"},
        {"cuota": 2.00, "estado_liquidacion": "GANADA"},
    ]
    r = GR.liquidar_ticket_por_piernas(piernas, stake=10.0)
    assert r["estado_liquidacion"] == "GANADA" and r["cuota_efectiva"] == 3.0
    assert r["importe_devuelto"] == 30.0 and r["beneficio_neto"] == 20.0


def test_14_ticket_con_una_pierna_perdida():
    piernas = [
        {"cuota": 1.80, "estado_liquidacion": "GANADA"},
        {"cuota": 2.00, "estado_liquidacion": "PERDIDA"},
    ]
    r = GR.liquidar_ticket_por_piernas(piernas, stake=10.0)
    assert r["estado_liquidacion"] == "PERDIDA" and r["importe_devuelto"] == 0.0 and r["beneficio_neto"] == -10.0


def test_15_ticket_con_una_pierna_anulada():
    piernas = [
        {"cuota": 1.80, "estado_liquidacion": "GANADA"},
        {"cuota": 2.10, "estado_liquidacion": "ANULADA"},
    ]
    r = GR.liquidar_ticket_por_piernas(piernas, stake=10.0)
    assert r["estado_liquidacion"] == "GANADA" and r["cuota_efectiva"] == 1.8
    assert r["importe_devuelto"] == 18.0 and r["beneficio_neto"] == 8.0


def test_16_ticket_con_una_pierna_push():
    piernas = [
        {"cuota": 2.00, "estado_liquidacion": "GANADA"},
        {"cuota": 1.90, "estado_liquidacion": "PUSH"},
    ]
    r = GR.liquidar_ticket_por_piernas(piernas, stake=10.0)
    assert r["estado_liquidacion"] == "GANADA" and r["cuota_efectiva"] == 2.0
    assert r["beneficio_neto"] == 10.0


def test_17_ticket_con_liquidacion_asiatica_parcial():
    # Pierna 1 GANADA @2.00 (fp=2.0), Pierna 2 MEDIA_GANADA @1.80 (fp=(1.80+1)/2=1.40) -> cuota_ef=2.80
    piernas = [
        {"cuota": 2.00, "estado_liquidacion": "GANADA"},
        {"cuota": 1.80, "estado_liquidacion": "MEDIA_GANADA"},
    ]
    r = GR.liquidar_ticket_por_piernas(piernas, stake=10.0)
    assert r["estado_liquidacion"] == "GANADA" and r["cuota_efectiva"] == 2.8
    assert r["importe_devuelto"] == 28.0 and r["beneficio_neto"] == 18.0


def test_18_ticket_todas_piernas_anuladas():
    piernas = [
        {"cuota": 1.90, "estado_liquidacion": "ANULADA"},
        {"cuota": 2.10, "estado_liquidacion": "ANULADA"},
    ]
    r = GR.liquidar_ticket_por_piernas(piernas, stake=15.0)
    assert r["estado_liquidacion"] == "ANULADA" and r["importe_devuelto"] == 15.0 and r["beneficio_neto"] == 0.0


def test_19_idempotencia_liquidacion_y_liberacion_exposicion():
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "idemp_liq.db"
            H.BACKUPS = Path(tmp) / "backups"
            tid = H.guardar_ticket({
                "fecha": "2026-11-24", "bankroll": 100.0, "stake": 4.0, "cuota_total": 3.0, "prob_conjunta": 0.40,
                "patas": [
                    {"game_id": "g1", "mercado": "Doble Oportunidad", "seleccion": "Arsenal o Empate (1X)", "cuota": 1.50},
                    {"game_id": "g2", "mercado": "Total OVER 2", "seleccion": "Over 2.0", "linea": 2.0, "cuota": 2.00},
                ],
            })
            assert H.exposicion_diaria("2026-11-24") == 4.0
            ev = {
                "g1": {"completed": True, "estado_texto": "Final", "marcador": (2, 0)},  # 1X GANADA @1.50
                "g2": {"completed": True, "estado_texto": "Final", "marcador": (1, 1)},  # Over 2.0 PUSH -> fp=1.0
            }
            n1 = H.liquidar_tickets_pendientes(ev)
            n2 = H.liquidar_tickets_pendientes(ev)
            assert n1 == 1 and n2 == 0, "La segunda liquidación no debe reprocesar ni duplicar"
            tks = H.listar_tickets()
            assert tks["tickets"][0]["resultado"] == "GANADA"
            assert tks["tickets"][0]["beneficio"] == 2.0  # 4 * 1.50 - 4 = +2.00
            assert H.exposicion_diaria("2026-11-24") == 0.0, "La exposición debe liberarse exactamente una vez"
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


def test_20_recuperacion_tras_error_transaccion():
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "rollback_liq.db"
            H.BACKUPS = Path(tmp) / "backups"
            tid = H.guardar_ticket({"fecha": "2026-11-24", "bankroll": 100.0, "stake": 3.0, "cuota_total": 2.0, "prob_conjunta": 0.55, "patas": []})
            try:
                with H._conn() as c:
                    c.execute("BEGIN IMMEDIATE")
                    c.execute("UPDATE tickets SET resultado='GANADA', beneficio=3.0, es_activo=0 WHERE id=?", (tid,))
                    raise RuntimeError("fallo antes de liberar reserva")
            except RuntimeError:
                pass
            assert H.exposicion_diaria("2026-11-24") == 3.0
            assert H.listar_tickets()["tickets"][0]["resultado"] == "PENDIENTE"
        finally:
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
    print(f"\nRESULTADO BLOQUE 4 LIQUIDACION: {ok}/{ok + fail} PASS, {fail} FAIL")
    sys.exit(1 if fail else 0)
