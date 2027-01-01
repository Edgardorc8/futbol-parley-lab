"""Pruebas duales (SQLite + PostgreSQL 16) Sprint 2:
1) Migración 003 y persistencia idempotente en `evento_estadisticas_reales` + backfill desde caché Bzzoiro.
2) Extracción completa de stats Bzzoiro (córners, tarjetas, faltas, remates, posesión, xG).
3) Activación efectiva de `predicciones_capturas` inmutables (sin perder candados anti-fuga).
4) Motor reproducible de backtesting (`scripts/backtest_modelo.py`: Brier, Log-Loss, Flat 1u, Kelly 0.25x).
5) Verificación live en PostgreSQL 16 (migración 003, FK/CHECKs/índices, upsert + cleanup y backtest).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import db_adapter as DBA
import historial as H
from scripts import backtest_modelo as BT


def test_01_extraccion_completa_stats_bzzoiro():
    raw = {
        "event_id": 209655,
        "stats": {
            "home": {
                "corner_kicks": 9,
                "yellow_cards": 3,
                "red_cards": 0,
                "fouls": 11,
                "total_shots": 14,
                "shots_on_target": 5,
                "big_chances": 2,
                "ball_possession": 56,
                "expected_goals": 1.77,
            },
            "away": {
                "corner_kicks": 4,
                "yellow_cards": 2,
                "red_cards": 1,
                "fouls": 13,
                "total_shots": 8,
                "shots_on_target": 2,
                "big_chances": 1,
                "ball_possession": 44,
                "expected_goals": 0.85,
            },
        },
    }
    st = H._extraer_stats_bzzoiro(raw)
    assert st is not None
    assert st["corners_home"] == 9 and st["corners_away"] == 4
    assert st["yellow_home"] == 3 and st["red_away"] == 1
    assert st["fouls_home"] == 11 and st["shots_home"] == 14 and st["sot_home"] == 5
    assert st["big_chances_home"] == 2 and st["possession_home"] == 56.0
    assert st["xg_home"] == 1.77 and st["xg_away"] == 0.85


def test_02_estadisticas_reales_upsert_y_backfill_sqlite():
    orig_db = H.DB
    orig_dsn = os.environ.pop("DATABASE_URL", None)
    with tempfile.TemporaryDirectory() as td:
        H.DB = Path(td) / "test_s2_stats.db"
        cdir = Path(td) / "cache"
        cdir.mkdir()
        try:
            H.migrar_esquema(H.DB)
            ok = H.registrar_estadisticas_reales_partido(
                game_id="g_s2_1",
                fecha="2027-01-01",
                liga="eng.2",
                partido="MID vs PRE",
                home_nombre="Middlesbrough",
                away_nombre="Preston North End",
                marcador=(2, 1),
                stats={"corners_home": 7, "corners_away": 5, "xg_home": 1.65, "xg_away": 0.92},
                arbitro_nombre="M. Oliver",
            )
            assert ok is True
            # Segundo upsert parcial NO debe borrar corners/xG previos
            H.registrar_estadisticas_reales_partido(
                game_id="g_s2_1",
                fecha="2027-01-01",
                liga="eng.2",
                stats={"yellow_home": 2, "yellow_away": 3},
            )
            with H._conn() as c:
                row = c.execute("SELECT * FROM evento_estadisticas_reales WHERE game_id='g_s2_1'").fetchone()
                assert row["goles_home"] == 2 and row["goles_away"] == 1
                assert row["corners_home"] == 7 and row["corners_away"] == 5
                assert row["amarillas_home"] == 2 and row["amarillas_away"] == 3
                assert abs(float(row["xg_home"]) - 1.65) < 1e-6
                assert row["arbitro_nombre"] == "M. Oliver"

                # Preparar un pick para probar backfill desde caché JSON
                c.execute(
                    """INSERT INTO picks (fecha, game_id, liga, partido, mercado, seleccion, cuota, prob_real,
                                          home_nombre, away_nombre, odds_event_id, resultado, marcador, linea_clave)
                       VALUES ('2027-01-01', 'g_s2_bf', 'eng.1', 'ARS vs CHE', '1X2', 'Arsenal', 1.85, 0.58,
                               'Arsenal', 'Chelsea', '998877', 'GANADA', '2-0 (2)', '')"""
                )
            (cdir / "bzzoiro_stats_998877.json").write_text(
                json.dumps({"event_id": 998877, "stats": {"home": {"corner_kicks": 8, "expected_goals": 2.1}, "away": {"corner_kicks": 3, "expected_goals": 0.7}}}),
                encoding="utf-8",
            )
            n_bf = H.backfill_estadisticas_reales_desde_cache(cdir)
            assert n_bf == 1, n_bf
            with H._conn() as c:
                rbf = c.execute("SELECT * FROM evento_estadisticas_reales WHERE game_id='g_s2_bf'").fetchone()
                assert rbf["goles_home"] == 2 and rbf["goles_away"] == 0
                assert rbf["corners_home"] == 8 and rbf["corners_away"] == 3
        finally:
            if orig_dsn is not None:
                os.environ["DATABASE_URL"] = orig_dsn
            H.DB = orig_db


def test_03_predicciones_capturas_activacion_prepartido_sin_fugas():
    orig_db = H.DB
    orig_dsn = os.environ.pop("DATABASE_URL", None)
    with tempfile.TemporaryDirectory() as td:
        H.DB = Path(td) / "test_s2_caps.db"
        H.limpiar_cache_snapshots_clv()
        try:
            H.migrar_esquema(H.DB)
            partidos = [{
                "g": {
                    "id": "g_cap_ok",
                    "liga": "eng.1",
                    "partido": "ARS vs CHE",
                    "hora": "02:00 PM",
                    "estado": "PRE",
                    "inicio_iso": "2027-01-10T18:00:00+00:00",
                    "home": {"nombre": "Arsenal"},
                    "away": {"nombre": "Chelsea"},
                    "dk": {"total": 2.5},
                },
                "proy": {"cal_h": 1.7, "cal_a": 1.0, "total": 2.7},
                "contexto_ampliado": {"corners_total": 10.5, "tarjetas_esperadas": 4.3},
                "sh": {"pj": 20},
                "sa": {"pj": 20},
                "sel": [
                    {
                        "tipo": "Doble Oportunidad",
                        "seleccion": "Arsenal o Empate (1X)",
                        "cuota": 1.32,
                        "prob": 0.79,
                        "prob_novig": 0.74,
                        "estado": "VALOR",
                        "cuota_est": False,
                        "autorizado": True,
                        "tipo_cuota": "DIRECTA",
                        "cuota_directa": True,
                        "cuota_sintetica": False,
                        "cuota_obsoleta": False,
                        "cuota_captured_at": "2027-01-10T12:00:00+00:00",
                        # Caso real Bzzoiro legacy: temporalidad_cuota llegó desconocida pero captured_at < inicio_iso
                        "cotizacion": {"temporalidad_cuota": "CUOTA_TEMPORALIDAD_DESCONOCIDA", "bookmaker": "bzzoiro_market"},
                    },
                    {
                        "tipo": "Total OVER 2.5",
                        "seleccion": "Over 2.5 Goles",
                        "cuota": 1.85,
                        "prob": 0.57,
                        "prob_novig": 0.52,
                        "estado": "VALOR",
                        "cuota_est": False,
                        "autorizado": False,
                        "tipo_cuota": "DIRECTA",
                        "cuota_directa": True,
                        "cuota_sintetica": False,
                        "cuota_obsoleta": False,
                        # Sin captured_at -> NO debe capturar jamás (anti-fuga intacto)
                        "cuota_captured_at": None,
                        "cotizacion": {"temporalidad_cuota": "CUOTA_TEMPORALIDAD_DESCONOCIDA"},
                    },
                ],
                "catalogo_cuotas": {},
            }]
            H.registrar_jornada("2027-01-10", partidos)
            # Re-ejecutar con mismo payload NO debe duplicar versión
            H.registrar_jornada("2027-01-10", partidos)

            with H._conn() as c:
                caps = c.execute("SELECT * FROM predicciones_capturas").fetchall()
                assert len(caps) == 1, f"Esperada 1 captura prepartido verificada, obtenidas {len(caps)}"
                assert caps[0]["tipo_temporal_cuota"] == "CUOTA_PREPARTIDO_CAPTURADA"
                payload_j = json.loads(caps[0]["payload_reproducible_json"])
                assert payload_j["corners_total_proy"] == 10.5
                pk_ok = c.execute("SELECT prediccion_captura_id FROM picks WHERE game_id='g_cap_ok' AND mercado='Doble Oportunidad'").fetchone()
                pk_no = c.execute("SELECT prediccion_captura_id FROM picks WHERE game_id='g_cap_ok' AND mercado='Total OVER 2.5'").fetchone()
                assert pk_ok["prediccion_captura_id"] == caps[0]["id"]
                assert pk_no["prediccion_captura_id"] is None
        finally:
            if orig_dsn is not None:
                os.environ["DATABASE_URL"] = orig_dsn
            H.DB = orig_db
            H.limpiar_cache_snapshots_clv()


def test_04_backtest_metricas_brier_logloss_y_kelly():
    assert BT.calcular_brier_score([(0.8, 1), (0.2, 0)]) == 0.04
    ll = BT.calcular_log_loss([(0.8, 1), (0.2, 0)])
    assert ll is not None and 0.22 <= ll <= 0.23
    sim = BT.simular_curva_capital([
        {"resultado": "GANADA", "cuota": 2.0, "prob": 0.60},
        {"resultado": "PERDIDA", "cuota": 2.0, "prob": 0.60},
        {"resultado": "GANADA", "cuota": 2.0, "prob": 0.60},
    ])
    assert sim["n"] == 3 and sim["ganadas"] == 2
    assert sim["flat_1u_neto"] == 1.0 and sim["flat_max_drawdown_u"] == 1.0
    assert sim["kelly_banca_final"] > 100.0


def test_05_live_postgres_sprint2_migracion_stats_y_backtest():
    """Verifica migración 003, tabla evento_estadisticas_reales, upsert + limpieza y backtest en PG 16 en vivo."""
    if not DBA.es_postgres():
        return
    gid_pg = "__test_v22_stats_pg__"
    try:
        with H._conn() as c:
            chk = c.execute(
                "SELECT to_regclass('public.evento_estadisticas_reales') AS tbl"
            ).fetchone()
            assert chk and chk["tbl"] == "evento_estadisticas_reales"
        ok = H.registrar_estadisticas_reales_partido(
            game_id=gid_pg,
            fecha="2027-02-15",
            liga="eng.2",
            partido="TEST_H vs TEST_A",
            home_nombre="Test Home",
            away_nombre="Test Away",
            marcador=(1, 1),
            stats={"corners_home": 6, "corners_away": 5, "xg_home": 1.32, "xg_away": 1.11, "possession_home": 53.0},
            arbitro_nombre="Test Ref",
            fuente="test_v22",
        )
        assert ok is True
        with H._conn() as c:
            row = c.execute("SELECT * FROM evento_estadisticas_reales WHERE game_id = ?", (gid_pg,)).fetchone()
            assert row is not None and row["corners_home"] == 6 and row["goles_home"] == 1

        rep = BT.ejecutar_backtest()
        assert rep["motor_bd"] == "postgresql"
        assert rep["cobertura"]["picks_liquidados"] > 0
        assert rep["global"]["brier_modelo"] is not None
    finally:
        with H._conn() as c:
            c.execute("DELETE FROM evento_estadisticas_reales WHERE game_id = ?", (gid_pg,))
            c.execute("DELETE FROM eventos_partidos WHERE game_id = ?", (gid_pg,))
